"""Queue position and time estimates for the build page.

One worker builds one firmware at a time, in `created_at, id` order (see
`claim_next_build`). So a queued build waits for whatever is running plus every
build queued before it, and each of those takes about as long as that board
took the last few times — separating warm ccache builds (same firmware, commit
and PlatformIO env already built or marked warm) from cold ones.

Only counts and times leave this module: never which boards or whose builds are
ahead.
"""

from __future__ import annotations

import statistics
from datetime import datetime, timezone
from typing import Any, Iterable

from .config import Config
from .db import connection, initialize_database, parse_iso, utc_now
from .devices import load_devices

# Most recent successful builds of one board (per cache class) that feed its
# estimate. A short window lets a builder change show up within a few builds.
SAMPLE_SIZE = 10
# Successful builds read per request. The table is small; this only caps it.
HISTORY_LIMIT = 500
# Completed builds read per status poll to decide which (firmware, commit, env)
# triples are warm: an upper bound on the rows one poll reads, newest first by
# `finished_at, id`. Classification is exact within that window; a triple built
# only before it counts as cold (unless `mark-warm` recorded it).
WARM_HISTORY_LIMIT = 5000
# Used when this instance has never finished a build.
DEFAULT_SECONDS = 15 * 60
# A running build past this multiple of its estimate is probably stuck, so the
# times of the builds queued behind it would be fiction.
STALL_FACTOR = 2
# Builds queued with nothing running for this long mean the worker is not
# consuming the queue (it polls every few seconds).
WORKER_IDLE_SECONDS = 300

CACHE_WARM = "warm"
CACHE_COLD = "cold"

HISTORY_ROWS_SQL = """
            SELECT id, firmware_id, firmware_sha, platformio_env, started_at, finished_at
            FROM build_requests
            WHERE status IN ('succeeded', 'expired')
              AND started_at IS NOT NULL AND finished_at IS NOT NULL
            ORDER BY finished_at DESC, id DESC
            LIMIT ?
            """

COMPLETED_ROWS_SQL = """
            SELECT id, firmware_id, firmware_sha, platformio_env, finished_at
            FROM build_requests
            WHERE status IN ('succeeded', 'expired')
              AND finished_at IS NOT NULL
            ORDER BY finished_at DESC, id DESC
            LIMIT ?
            """


def _seconds_between(start: str | None, end: str | None) -> float | None:
    start_dt = _parse_time(start)
    end_dt = _parse_time(end)
    if start_dt is None or end_dt is None:
        return None
    seconds = (end_dt - start_dt).total_seconds()
    return seconds if seconds > 0 else None


def _parse_time(value: str | None) -> datetime | None:
    """Timezone-aware UTC, so rows written by hand (SQL, older code) without an
    offset compare with `utc_now()` instead of raising TypeError. A value
    without tzinfo is taken as UTC."""
    if not value:
        return None
    try:
        parsed = parse_iso(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _build_triple(item: Any) -> tuple[str, str, str]:
    keys = item.keys()
    firmware_id = (item["firmware_id"] if "firmware_id" in keys else None) or "meshtastic"
    firmware_sha = (item["firmware_sha"] if "firmware_sha" in keys else None) or ""
    return (str(firmware_id), str(firmware_sha), str(item["platformio_env"]))


class _SampleBucket:
    def __init__(self) -> None:
        self.by_env: dict[str, list[float]] = {}
        self.by_family: dict[str, list[float]] = {}
        self.overall: list[float] = []

    def add(self, env: str, seconds: float, family: str | None) -> None:
        env_samples = self.by_env.setdefault(env, [])
        if len(env_samples) < SAMPLE_SIZE:
            env_samples.append(seconds)
        if family:
            family_samples = self.by_family.setdefault(family, [])
            if len(family_samples) < SAMPLE_SIZE * 3:
                family_samples.append(seconds)
        if len(self.overall) < SAMPLE_SIZE * 5:
            self.overall.append(seconds)

    def lookup(self, env: str, family: str | None) -> tuple[int, str] | None:
        if self.by_env.get(env):
            return round(statistics.median(self.by_env[env])), "board"
        if family and self.by_family.get(family):
            return round(statistics.median(self.by_family[family])), "family"
        if self.overall:
            return round(statistics.median(self.overall)), "all"
        return None


class Estimator:
    """Median build time per board and cache class (`warm` / `cold`), falling
    back within that class (env -> family -> all) and then to the unclassified
    chain (env -> family -> all -> 15 min default)."""

    def __init__(
        self,
        history: Iterable[tuple[str, float] | tuple[str, float, str]],
        families: dict[str, str],
    ):
        self.families = families
        self.unclassified = _SampleBucket()
        self.by_cache: dict[str, _SampleBucket] = {
            CACHE_WARM: _SampleBucket(),
            CACHE_COLD: _SampleBucket(),
        }
        # `history` is newest first, so each bucket keeps the latest samples of its class.
        for entry in history:
            if len(entry) == 3:
                env, seconds, cache_class = entry
            else:
                env, seconds = entry
                cache_class = None
            family = families.get(env)
            if cache_class in self.by_cache:
                self.by_cache[cache_class].add(env, seconds, family)
            self.unclassified.add(env, seconds, family)
        # Keep existing attributes readable if inspected directly.
        self.by_env = self.unclassified.by_env
        self.by_family = self.unclassified.by_family
        self.overall = self.unclassified.overall

    def estimate(self, env: str, cache_class: str | None = None) -> tuple[int, str]:
        """Seconds a build of `env` is expected to take, and what it is based on."""
        family = self.families.get(env)
        if cache_class in self.by_cache:
            typed = self.by_cache[cache_class].lookup(env, family)
            if typed is not None:
                return typed
        untyped = self.unclassified.lookup(env, family)
        if untyped is not None:
            return untyped
        return DEFAULT_SECONDS, "default"


def board_families(config: Config) -> dict[str, str]:
    """PlatformIO env -> chip family, from the static catalogue. Fork-only boards
    are missing from it and fall through to the overall estimate."""
    families: dict[str, str] = {}
    try:
        devices = load_devices(config.root_dir)
    except (OSError, ValueError, TypeError):
        return families
    for device in devices:
        families[device.platformio_env] = device.family
        for variant in (device.mui_env, device.hybrid_env):
            if variant:
                families[variant] = device.family
    return families


def queue_view(
    config: Config,
    row: dict[str, Any],
    *,
    now: datetime | None = None,
    families: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Position and remaining time for a queued or running build, else None.

    Queued: `ahead` = builds the worker will finish first (the running one
    included); `remainingSeconds` = until this build is done, or None when the
    queue looks stuck. Running: `elapsedSeconds`, `remainingSeconds` (0 once
    past the estimate) and `overrun`. Both carry `estimateCache` (`warm` or
    `cold`).
    """
    status = row.get("status")
    if status not in ("queued", "running"):
        return None
    now = now or utc_now()
    now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    families = board_families(config) if families is None else families
    initialize_database(config)
    with connection(config) as conn:
        active = conn.execute(
            """
            SELECT id, firmware_id, firmware_sha, platformio_env, status, created_at, started_at
            FROM build_requests
            WHERE status IN ('queued', 'running')
            ORDER BY created_at ASC, id ASC
            """
        ).fetchall()
        history_rows = conn.execute(HISTORY_ROWS_SQL, (HISTORY_LIMIT,)).fetchall()
        completed_rows = conn.execute(COMPLETED_ROWS_SQL, (WARM_HISTORY_LIMIT,)).fetchall()
        warm_mark_rows = conn.execute(
            """
            SELECT firmware_id, firmware_sha, platformio_env, marked_at
            FROM warm_marks
            """
        ).fetchall()

    # Earliest two completions per triple are enough to answer whether another
    # build (`id != exclude_id`) finished before a given timestamp. The rows
    # come newest first (for the LIMIT), so walk them oldest first.
    earliest_finished: dict[tuple[str, str, str], list[tuple[datetime, int]]] = {}
    for item in reversed(completed_rows):
        fin_dt = _parse_time(item["finished_at"])
        if fin_dt is None:
            continue
        bucket = earliest_finished.setdefault(_build_triple(item), [])
        if len(bucket) < 2:
            bucket.append((fin_dt, int(item["id"])))

    warm_marks: dict[tuple[str, str, str], datetime] = {}
    for item in warm_mark_rows:
        mark_dt = _parse_time(item["marked_at"])
        if mark_dt is not None:
            warm_marks[(str(item["firmware_id"]), str(item["firmware_sha"]), str(item["platformio_env"]))] = mark_dt

    def is_warm_before(triple: tuple[str, str, str], start_dt: datetime, *, exclude_id: int | None = None) -> bool:
        mark_dt = warm_marks.get(triple)
        if mark_dt is not None and mark_dt <= start_dt:
            return True
        for fin_dt, fin_id in earliest_finished.get(triple, ()):
            if exclude_id is not None and fin_id == exclude_id:
                continue
            if fin_dt <= start_dt:
                return True
        return False

    def classify_build(item: Any) -> str:
        triple = _build_triple(item)
        item_id = int(item["id"]) if "id" in item.keys() and item["id"] is not None else None
        if item["status"] == "running":
            start_dt = _parse_time(item["started_at"]) or now
            return CACHE_WARM if is_warm_before(triple, start_dt, exclude_id=item_id) else CACHE_COLD
        if is_warm_before(triple, now, exclude_id=item_id):
            return CACHE_WARM
        own_order = (item["created_at"], item["id"])
        for other in active:
            if other["id"] == item["id"]:
                continue
            if _build_triple(other) != triple:
                continue
            if other["status"] == "running" or (other["created_at"], other["id"]) < own_order:
                return CACHE_WARM
        return CACHE_COLD

    history: list[tuple[str, float, str]] = []
    for item in history_rows:
        seconds = _seconds_between(item["started_at"], item["finished_at"])
        start_dt = _parse_time(item["started_at"])
        if seconds is not None and start_dt is not None:
            sample_class = (
                CACHE_WARM
                if is_warm_before(_build_triple(item), start_dt, exclude_id=int(item["id"]))
                else CACHE_COLD
            )
            history.append((item["platformio_env"], seconds, sample_class))

    estimator = Estimator(history, families)
    own_cache = classify_build(row)
    own_estimate, basis = estimator.estimate(row["platformio_env"], own_cache)

    def elapsed_since(start: str | None) -> float:
        start_dt = _parse_time(start)
        if start_dt is None:
            return 0.0
        return max((now - start_dt).total_seconds(), 0.0)

    if status == "running":
        elapsed = elapsed_since(row.get("started_at"))
        return {
            "ahead": 0,
            "estimateSeconds": own_estimate,
            "estimateBasis": basis,
            "estimateCache": own_cache,
            "elapsedSeconds": round(elapsed),
            "remainingSeconds": max(round(own_estimate - elapsed), 0),
            "overrun": elapsed > own_estimate,
        }

    own_key = (row["created_at"], row["id"])
    ahead = 0
    wait = 0.0
    stuck = False
    running_count = 0
    for item in active:
        if item["id"] == row["id"]:
            continue
        item_cache = classify_build(item)
        estimate, _ = estimator.estimate(item["platformio_env"], item_cache)
        if item["status"] == "running":
            running_count += 1
            ahead += 1
            elapsed = elapsed_since(item["started_at"])
            if elapsed > STALL_FACTOR * estimate:
                stuck = True
            wait += max(estimate - elapsed, 0.0)
        elif (item["created_at"], item["id"]) < own_key:
            ahead += 1
            wait += estimate

    oldest_queued = next((item for item in active if item["status"] == "queued"), None)
    if running_count == 0 and oldest_queued is not None:
        if elapsed_since(oldest_queued["created_at"]) > WORKER_IDLE_SECONDS:
            stuck = True

    return {
        "ahead": ahead,
        "estimateSeconds": own_estimate,
        "estimateBasis": basis,
        "estimateCache": own_cache,
        "remainingSeconds": None if stuck else round(wait + own_estimate),
    }
