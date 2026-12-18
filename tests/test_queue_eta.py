import sqlite3
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from pathlib import Path
from unittest import mock

from meshtastic_builder import queue_eta
from meshtastic_builder.app import MeshtasticBuilderHandler
from meshtastic_builder.config import load_config
from meshtastic_builder.db import (
    connection,
    create_build_request,
    get_build_by_token,
    initialize_database,
    upsert_warm_mark,
    utc_now,
)
from meshtastic_builder.queue_eta import DEFAULT_SECONDS, queue_view

FAMILIES = {"nrf52": "nrf52840", "rak4631": "nrf52840", "heltec-v3": "esp32s3", "tbeam": "esp32"}


def temp_config(tmp_path: Path):
    return replace(
        load_config(),
        data_dir=tmp_path,
        db_path=tmp_path / "test.sqlite",
        artifact_dir=tmp_path / "artifacts",
        job_dir=tmp_path / "jobs",
        cache_dir=tmp_path / "cache",
    )


class QueueEtaTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.config = temp_config(Path(self._tmp.name))
        self.now = utc_now()
        self.minute = 0

    def tearDown(self):
        self._tmp.cleanup()

    def add(
        self,
        env,
        status,
        *,
        created_ago_min,
        started_ago_min=None,
        duration_min=None,
        firmware_id="meshtastic",
        firmware_sha="a" * 40,
    ):
        row = create_build_request(
            self.config,
            device_id=env,
            platformio_env=env,
            firmware_id=firmware_id,
            firmware_tag="v2.8.1",
            firmware_sha=firmware_sha,
            prefs_jsonc='{"USERPREFS_CONFIG_OWNER_LONG_NAME": "x"}\n',
        )
        created = self.now - timedelta(minutes=created_ago_min)
        started = self.now - timedelta(minutes=started_ago_min) if started_ago_min is not None else None
        finished = started + timedelta(minutes=duration_min) if started and duration_min else None
        with connection(self.config) as conn:
            conn.execute(
                "UPDATE build_requests SET status=?, created_at=?, started_at=?, finished_at=? WHERE id=?",
                (
                    status,
                    created.isoformat(),
                    started.isoformat() if started else None,
                    finished.isoformat() if finished else None,
                    row["id"],
                ),
            )
        return get_build_by_token(self.config, row["public_token"])

    def history(self, env, minutes, status="succeeded"):
        # Finished long ago, so they never count as queued or running.
        for m in minutes:
            self.add(env, status, created_ago_min=1000, started_ago_min=1000, duration_min=m)

    def view(self, row):
        return queue_view(self.config, row, now=self.now, families=FAMILIES)

    def test_finished_builds_have_no_queue(self):
        row = self.add("nrf52", "succeeded", created_ago_min=10, started_ago_min=9, duration_min=7)
        self.assertIsNone(self.view(row))

    def test_alone_in_queue_has_nobody_ahead(self):
        self.history("nrf52", [7])
        row = self.add("nrf52", "queued", created_ago_min=0)
        view = self.view(row)
        self.assertEqual(view["ahead"], 0)
        self.assertEqual(view["remainingSeconds"], 7 * 60)

    def test_counts_running_and_older_queued_but_not_newer(self):
        self.history("nrf52", [7, 6, 8])
        self.history("heltec-v3", [30])
        self.add("heltec-v3", "running", created_ago_min=12, started_ago_min=10)
        self.add("nrf52", "queued", created_ago_min=3)
        mine = self.add("nrf52", "queued", created_ago_min=2)
        self.add("heltec-v3", "queued", created_ago_min=1)
        view = self.view(mine)
        self.assertEqual(view["ahead"], 2)
        # 20 min left on the Heltec, 7 for the nRF52 ahead, 7 for this one.
        self.assertEqual(view["remainingSeconds"], (20 + 7 + 7) * 60)

    def test_same_created_at_orders_by_id_like_the_worker(self):
        self.history("nrf52", [7])
        first = self.add("nrf52", "queued", created_ago_min=2)
        second = self.add("nrf52", "queued", created_ago_min=2)
        self.assertEqual(self.view(first)["ahead"], 0)
        self.assertEqual(self.view(second)["ahead"], 1)

    def test_estimate_is_median_of_successes_only(self):
        self.history("nrf52", [6, 7, 20])
        self.history("nrf52", [1, 1, 1, 1], status="failed")
        row = self.add("nrf52", "queued", created_ago_min=0)
        view = self.view(row)
        self.assertEqual(view["estimateSeconds"], 7 * 60)
        self.assertEqual(view["estimateBasis"], "board")

    def test_expired_builds_still_count_as_history(self):
        self.history("nrf52", [7], status="expired")
        row = self.add("nrf52", "queued", created_ago_min=0)
        self.assertEqual(self.view(row)["estimateSeconds"], 7 * 60)

    def test_unknown_board_falls_back_to_family_then_all_then_default(self):
        row = self.add("rak4631", "queued", created_ago_min=0)
        self.assertEqual(self.view(row)["estimateSeconds"], DEFAULT_SECONDS)
        self.assertEqual(self.view(row)["estimateBasis"], "default")
        self.history("heltec-v3", [30])
        self.assertEqual(self.view(row)["estimateBasis"], "all")
        self.assertEqual(self.view(row)["estimateSeconds"], 30 * 60)
        self.history("nrf52", [7])
        self.assertEqual(self.view(row)["estimateBasis"], "family")
        self.assertEqual(self.view(row)["estimateSeconds"], 7 * 60)

    def test_uses_only_the_latest_samples(self):
        # Ten new 7-minute builds push the old 30-minute ones out of the window.
        for _ in range(10):
            self.add("nrf52", "succeeded", created_ago_min=100, started_ago_min=100, duration_min=7)
        for _ in range(10):
            self.add("nrf52", "succeeded", created_ago_min=2000, started_ago_min=2000, duration_min=30)
        row = self.add("nrf52", "queued", created_ago_min=0)
        self.assertEqual(self.view(row)["estimateSeconds"], 7 * 60)

    def test_running_build_counts_down_and_flags_overrun(self):
        self.history("nrf52", [7])
        row = self.add("nrf52", "running", created_ago_min=5, started_ago_min=3)
        view = self.view(row)
        self.assertEqual(view["ahead"], 0)
        self.assertEqual(view["remainingSeconds"], 4 * 60)
        self.assertFalse(view["overrun"])
        late = self.add("nrf52", "running", created_ago_min=12, started_ago_min=10)
        view = self.view(late)
        self.assertEqual(view["remainingSeconds"], 0)
        self.assertTrue(view["overrun"])

    def test_running_past_its_estimate_contributes_zero_not_negative(self):
        self.history("nrf52", [7])
        self.add("nrf52", "running", created_ago_min=10, started_ago_min=9)
        mine = self.add("nrf52", "queued", created_ago_min=1)
        self.assertEqual(self.view(mine)["remainingSeconds"], 7 * 60)

    def test_stuck_running_build_hides_the_time(self):
        self.history("nrf52", [7])
        self.add("nrf52", "running", created_ago_min=20, started_ago_min=15)
        mine = self.add("nrf52", "queued", created_ago_min=1)
        view = self.view(mine)
        self.assertEqual(view["ahead"], 1)
        self.assertIsNone(view["remainingSeconds"])

    def test_idle_worker_hides_the_time(self):
        self.history("nrf52", [7])
        self.add("nrf52", "queued", created_ago_min=30)
        mine = self.add("nrf52", "queued", created_ago_min=1)
        view = self.view(mine)
        self.assertEqual(view["ahead"], 1)
        self.assertIsNone(view["remainingSeconds"])

    def test_response_has_no_detail_about_other_builds(self):
        self.history("heltec-v3", [30])
        self.add("heltec-v3", "running", created_ago_min=5, started_ago_min=4)
        mine = self.add("nrf52", "queued", created_ago_min=1)
        view = self.view(mine)
        self.assertEqual(
            set(view),
            {"ahead", "estimateSeconds", "estimateBasis", "estimateCache", "remainingSeconds"},
        )

    def test_separates_cold_and_warm_estimates_by_firmware_sha_and_env(self):
        sha1 = "1" * 40
        sha2 = "2" * 40
        # Seed a cold build (24 min) followed by a warm build (4 min) on sha1.
        self.add("tbeam", "succeeded", created_ago_min=200, started_ago_min=200, duration_min=24, firmware_sha=sha1)
        self.add("tbeam", "succeeded", created_ago_min=150, started_ago_min=150, duration_min=4, firmware_sha=sha1)

        # Same triple again -> warm (4 min).
        warm_q = self.add("tbeam", "queued", created_ago_min=2, firmware_sha=sha1)
        warm_view = self.view(warm_q)
        self.assertEqual(warm_view["estimateCache"], "warm")
        self.assertEqual(warm_view["estimateSeconds"], 4 * 60)
        self.assertEqual(warm_view["estimateBasis"], "board")

        # Different SHA, firmware or board -> cold (24 min for tbeam).
        cold_sha = self.add("tbeam", "queued", created_ago_min=1, firmware_sha=sha2)
        self.assertEqual(self.view(cold_sha)["estimateCache"], "cold")
        self.assertEqual(self.view(cold_sha)["estimateSeconds"], 24 * 60)

        cold_fw = self.add("tbeam", "queued", created_ago_min=1, firmware_id="jentastic", firmware_sha=sha1)
        self.assertEqual(self.view(cold_fw)["estimateCache"], "cold")
        self.assertEqual(self.view(cold_fw)["estimateSeconds"], 24 * 60)

        # Expired builds of a triple also count as having warmed the cache.
        sha3 = "3" * 40
        self.add("tbeam", "expired", created_ago_min=90, started_ago_min=90, duration_min=26, firmware_sha=sha3)
        after_expired = self.add("tbeam", "queued", created_ago_min=0, firmware_sha=sha3)
        self.assertEqual(self.view(after_expired)["estimateCache"], "warm")
        self.assertEqual(self.view(after_expired)["estimateSeconds"], 4 * 60)

    def test_warm_marks_classify_queued_running_and_history_samples(self):
        sha_warm = "b" * 40
        sha_other = "c" * 40
        marked_time = (self.now - timedelta(minutes=100)).isoformat()
        upsert_warm_mark(self.config, "meshtastic", sha_warm, "tbeam", marked_at=marked_time)

        # A build started after the warm mark is itself a warm history sample (5 min),
        # while an unmarked triple's first build is a cold history sample (28 min).
        self.add("tbeam", "succeeded", created_ago_min=80, started_ago_min=80, duration_min=5, firmware_sha=sha_warm)
        self.add("tbeam", "succeeded", created_ago_min=60, started_ago_min=60, duration_min=28, firmware_sha=sha_other)

        sha_marked_only = "d" * 40
        upsert_warm_mark(
            self.config,
            "meshtastic",
            sha_marked_only,
            "tbeam",
            marked_at=(self.now - timedelta(minutes=10)).isoformat(),
        )
        queued = self.add("tbeam", "queued", created_ago_min=1, firmware_sha=sha_marked_only)
        self.assertEqual(self.view(queued)["estimateCache"], "warm")
        self.assertEqual(self.view(queued)["estimateSeconds"], 5 * 60)

        # A running build that started BEFORE its warm_mark was recorded stays cold.
        sha_late_mark = "e" * 40
        running = self.add("tbeam", "running", created_ago_min=15, started_ago_min=12, firmware_sha=sha_late_mark)
        upsert_warm_mark(
            self.config,
            "meshtastic",
            sha_late_mark,
            "tbeam",
            marked_at=(self.now - timedelta(minutes=2)).isoformat(),
        )
        self.assertEqual(self.view(running)["estimateCache"], "cold")
        self.assertEqual(self.view(running)["estimateSeconds"], 28 * 60)

    def test_queued_or_running_ahead_of_same_triple_makes_later_queued_build_warm(self):
        sha_known = "1" * 40
        sha_new = "f" * 40
        # Seed cold (25 min) and warm (4 min) samples for tbeam.
        self.add("tbeam", "succeeded", created_ago_min=200, started_ago_min=200, duration_min=25, firmware_sha=sha_known)
        self.add("tbeam", "succeeded", created_ago_min=150, started_ago_min=150, duration_min=4, firmware_sha=sha_known)

        first = self.add("tbeam", "queued", created_ago_min=3, firmware_sha=sha_new)
        second = self.add("tbeam", "queued", created_ago_min=2, firmware_sha=sha_new)

        v1 = self.view(first)
        v2 = self.view(second)
        self.assertEqual(v1["estimateCache"], "cold")
        self.assertEqual(v1["estimateSeconds"], 25 * 60)
        self.assertEqual(v2["estimateCache"], "warm")
        self.assertEqual(v2["estimateSeconds"], 4 * 60)
        self.assertEqual(v2["remainingSeconds"], (25 + 4) * 60)

        # A running build of a fresh triple is cold itself, and warms a queued build behind it.
        sha_run = "9" * 40
        run_row = self.add("tbeam", "running", created_ago_min=6, started_ago_min=5, firmware_sha=sha_run)
        behind_run = self.add("tbeam", "queued", created_ago_min=1, firmware_sha=sha_run)
        self.assertEqual(self.view(run_row)["estimateCache"], "cold")
        self.assertEqual(self.view(behind_run)["estimateCache"], "warm")

    def test_fallback_chain_prefers_same_cache_class_across_board_family_and_all_before_unclassified(self):
        sha_a = "a" * 40
        sha_b = "b" * 40
        # Empty DB -> cold default (15 min).
        target = self.add("rak4631", "queued", created_ago_min=0, firmware_sha=sha_b)
        self.assertEqual(self.view(target), {
            "ahead": 0,
            "estimateSeconds": DEFAULT_SECONDS,
            "estimateBasis": "default",
            "estimateCache": "cold",
            "remainingSeconds": DEFAULT_SECONDS,
        })

        # Seed ONLY warm samples by pre-marking sha_a warm before they ran:
        # rak4631 warm=3m, nrf52 warm=4m, heltec-v3 warm=9m.
        marked = (self.now - timedelta(minutes=500)).isoformat()
        for env in ("rak4631", "nrf52", "heltec-v3"):
            upsert_warm_mark(self.config, "meshtastic", sha_a, env, marked_at=marked)
        # Unclassified chain now has heltec-v3 (all=9m), then nrf52 (family=4m), then rak4631 (board=3m)
        # while target is COLD and zero cold samples exist anywhere!
        self.add("heltec-v3", "succeeded", created_ago_min=400, started_ago_min=400, duration_min=9, firmware_sha=sha_a)
        self.assertEqual((self.view(target)["estimateSeconds"], self.view(target)["estimateBasis"]), (9 * 60, "all"))
        self.add("nrf52", "succeeded", created_ago_min=390, started_ago_min=390, duration_min=4, firmware_sha=sha_a)
        self.assertEqual((self.view(target)["estimateSeconds"], self.view(target)["estimateBasis"]), (4 * 60, "family"))
        self.add("rak4631", "succeeded", created_ago_min=380, started_ago_min=380, duration_min=3, firmware_sha=sha_a)
        self.assertEqual((self.view(target)["estimateSeconds"], self.view(target)["estimateBasis"]), (3 * 60, "board"))

        # Now add a COLD sample on heltec-v3 (32m): cold `all` beats unclassified `board`!
        self.add("heltec-v3", "succeeded", created_ago_min=300, started_ago_min=300, duration_min=32, firmware_sha="1" * 40)
        self.assertEqual((self.view(target)["estimateSeconds"], self.view(target)["estimateBasis"]), (32 * 60, "all"))

        # Add a COLD sample on nrf52 (11m, same nrf52840 family as rak4631): cold `family` beats cold `all` and unclassified `board`!
        self.add("nrf52", "succeeded", created_ago_min=290, started_ago_min=290, duration_min=11, firmware_sha="2" * 40)
        self.assertEqual((self.view(target)["estimateSeconds"], self.view(target)["estimateBasis"]), (11 * 60, "family"))

        # Add a COLD sample on rak4631 itself (13m): cold `board` wins!
        self.add("rak4631", "succeeded", created_ago_min=280, started_ago_min=280, duration_min=13, firmware_sha="3" * 40)
        self.assertEqual((self.view(target)["estimateSeconds"], self.view(target)["estimateBasis"]), (13 * 60, "board"))

        # And a WARM target walks warm `all` -> warm `family` -> warm `board`:
        warm_only_board = self.add("unknown-fork-board", "queued", created_ago_min=0, firmware_sha="4" * 40)
        upsert_warm_mark(
            self.config,
            "meshtastic",
            "4" * 40,
            "unknown-fork-board",
            marked_at=(self.now - timedelta(minutes=10)).isoformat(),
        )
        # Warm samples are [3, 4, 9] -> median 4 min, basis "all".
        self.assertEqual(
            (self.view(warm_only_board)["estimateCache"], self.view(warm_only_board)["estimateSeconds"], self.view(warm_only_board)["estimateBasis"]),
            ("warm", 4 * 60, "all"),
        )

    def test_sample_window_is_kept_independently_per_cache_class(self):
        sha_first = "1" * 40
        # 1 cold build (22 min), followed by 12 warm builds (2 min) of the same board.
        self.add("nrf52", "succeeded", created_ago_min=500, started_ago_min=500, duration_min=22, firmware_sha=sha_first)
        for idx in range(12):
            ago = 400 - idx * 10
            self.add("nrf52", "succeeded", created_ago_min=ago, started_ago_min=ago, duration_min=2, firmware_sha=sha_first)

        # A new cold build still sees the cold sample (22 min), not evicted by the 12 warm ones.
        cold_next = self.add("nrf52", "queued", created_ago_min=0, firmware_sha="2" * 40)
        self.assertEqual(self.view(cold_next)["estimateCache"], "cold")
        self.assertEqual(self.view(cold_next)["estimateSeconds"], 22 * 60)

    def test_warm_history_reads_only_the_newest_completed_builds(self):
        self.assertEqual(queue_eta.WARM_HISTORY_LIMIT, 5000)
        sha_old = "1" * 40
        sha_mid = "2" * 40
        sha_new = "3" * 40
        # Oldest first: sha_old finished long before the other two.
        self.add("tbeam", "succeeded", created_ago_min=300, started_ago_min=300, duration_min=20, firmware_sha=sha_old)
        self.add("tbeam", "succeeded", created_ago_min=200, started_ago_min=200, duration_min=20, firmware_sha=sha_mid)
        self.add("tbeam", "succeeded", created_ago_min=100, started_ago_min=100, duration_min=20, firmware_sha=sha_new)
        queued_old = self.add("tbeam", "queued", created_ago_min=3, firmware_sha=sha_old)
        queued_mid = self.add("tbeam", "queued", created_ago_min=2, firmware_sha=sha_mid)
        queued_new = self.add("tbeam", "queued", created_ago_min=1, firmware_sha=sha_new)

        # Inside the default window every triple is warm.
        for row in (queued_old, queued_mid, queued_new):
            self.assertEqual(self.view(row)["estimateCache"], "warm")

        # With a window of two rows, only the two newest completions count: the
        # triple built only before the window is cold, the others stay warm.
        with mock.patch.object(queue_eta, "WARM_HISTORY_LIMIT", 2):
            self.assertEqual(self.view(queued_old)["estimateCache"], "cold")
            self.assertEqual(self.view(queued_mid)["estimateCache"], "warm")
            self.assertEqual(self.view(queued_new)["estimateCache"], "warm")
        with mock.patch.object(queue_eta, "WARM_HISTORY_LIMIT", 1):
            self.assertEqual(self.view(queued_mid)["estimateCache"], "cold")
            self.assertEqual(self.view(queued_new)["estimateCache"], "warm")


class NaiveTimestampTests(unittest.TestCase):
    def test_parse_time_returns_aware_utc(self):
        self.assertEqual(
            queue_eta._parse_time("2026-12-17T10:00:00"),
            datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(
            queue_eta._parse_time("2026-12-17T11:00:00+01:00"),
            datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc),
        )
        self.assertIs(queue_eta._parse_time("2026-12-17T11:00:00+01:00").tzinfo, timezone.utc)
        self.assertIsNone(queue_eta._parse_time(None))
        self.assertIsNone(queue_eta._parse_time("not a date"))

    def test_naive_warm_mark_and_finished_build_classify_warm_on_status_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = temp_config(Path(tmp))
            now = utc_now()

            def naive(minutes_ago: int) -> str:
                # What a hand-written SQL row looks like: no offset.
                return (now - timedelta(minutes=minutes_ago)).replace(tzinfo=None).isoformat()

            sha_marked = "b" * 40
            sha_built = "c" * 40
            finished = create_build_request(
                config,
                device_id="nrf52",
                platformio_env="nrf52",
                firmware_tag="v2.8.1",
                firmware_sha=sha_built,
                prefs_jsonc="{}\n",
            )
            with connection(config) as conn:
                conn.execute(
                    "UPDATE build_requests SET status='succeeded', created_at=?, started_at=?, finished_at=? WHERE id=?",
                    (naive(60), naive(60), naive(40), finished["id"]),
                )
                conn.execute(
                    "INSERT INTO warm_marks (firmware_id, firmware_sha, platformio_env, marked_at) VALUES (?, ?, ?, ?)",
                    ("meshtastic", sha_marked, "nrf52", naive(30)),
                )

            for sha in (sha_built, sha_marked):
                with self.subTest(sha=sha):
                    queued = create_build_request(
                        config,
                        device_id="nrf52",
                        platformio_env="nrf52",
                        firmware_tag="v2.8.1",
                        firmware_sha=sha,
                        prefs_jsonc="{}\n",
                    )
                    handler = RecordingHandler(config)
                    handler.path = f"/api/builds/{queued['public_token']}"
                    handler.do_GET()
                    self.assertEqual(handler.status, HTTPStatus.OK)
                    self.assertEqual(handler.payload["queue"]["estimateCache"], "warm")
                    # Direct call too, with a naive `now`.
                    view = queue_view(
                        config,
                        get_build_by_token(config, queued["public_token"]),
                        now=now.replace(tzinfo=None),
                        families=FAMILIES,
                    )
                    self.assertEqual(view["estimateCache"], "warm")
                    with connection(config) as conn:
                        conn.execute("DELETE FROM build_requests WHERE id=?", (queued["id"],))


class RecordingHandler(MeshtasticBuilderHandler):
    def __init__(self, config):  # noqa: D107
        self.config = config
        self.status = None
        self.payload = None

    def json_response(self, payload, status=HTTPStatus.OK):
        self.status = status
        self.payload = payload


class StatusEndpointTests(unittest.TestCase):
    def test_status_endpoint_returns_queue_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = temp_config(Path(tmp))
            row = create_build_request(
                config,
                device_id="nrf52",
                platformio_env="nrf52",
                firmware_tag="v2.8.1",
                firmware_sha="a" * 40,
                prefs_jsonc="{}\n",
            )
            handler = RecordingHandler(config)
            handler.path = f"/api/builds/{row['public_token']}"
            handler.do_GET()
            self.assertEqual(handler.status, HTTPStatus.OK)
            self.assertEqual(handler.payload["queue"]["ahead"], 0)
            self.assertIn("remainingSeconds", handler.payload["queue"])
            self.assertNotIn("prefs", str(handler.payload["queue"]))


class HistoryIndexTests(unittest.TestCase):
    BASE_SCHEMA = """
    CREATE TABLE firmware_versions (
      firmware_id TEXT NOT NULL DEFAULT 'meshtastic',
      tag TEXT NOT NULL,
      sha TEXT NOT NULL,
      release_name TEXT,
      published_at TEXT,
      supported INTEGER NOT NULL DEFAULT 1,
      smoke_test_status TEXT NOT NULL DEFAULT 'untested',
      last_checked_at TEXT NOT NULL,
      revoked INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY (firmware_id, tag)
    );
    CREATE TABLE build_requests (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      public_token TEXT NOT NULL UNIQUE,
      device_id TEXT NOT NULL,
      platformio_env TEXT NOT NULL,
      firmware_tag TEXT NOT NULL,
      firmware_sha TEXT NOT NULL,
      prefs_jsonc TEXT NOT NULL,
      prefs_hash TEXT NOT NULL,
      code_options TEXT,
      firmware_id TEXT NOT NULL DEFAULT 'meshtastic',
      firmware_version TEXT,
      device_label TEXT,
      status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'expired')),
      attempts INTEGER NOT NULL DEFAULT 0,
      artifact_path TEXT,
      artifact_sha256 TEXT,
      artifact_size_bytes INTEGER,
      error_message TEXT,
      error_code TEXT,
      build_log TEXT,
      worker_id TEXT,
      ccache_hits INTEGER,
      ccache_total INTEGER,
      created_at TEXT NOT NULL,
      started_at TEXT,
      finished_at TEXT,
      expires_at TEXT
    );
    CREATE TABLE warm_marks (
      firmware_id TEXT NOT NULL,
      firmware_sha TEXT NOT NULL,
      platformio_env TEXT NOT NULL,
      marked_at TEXT NOT NULL,
      PRIMARY KEY (firmware_id, firmware_sha, platformio_env)
    );
    CREATE TABLE board_catalogs (
      firmware_id TEXT NOT NULL,
      sha TEXT NOT NULL,
      devices_json TEXT NOT NULL,
      created_at TEXT NOT NULL,
      PRIMARY KEY (firmware_id, sha)
    );
    CREATE INDEX idx_build_requests_status_created
      ON build_requests(status, created_at);
    CREATE INDEX idx_build_requests_expires
      ON build_requests(status, expires_at);
    """

    def test_fresh_database_has_status_finished_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = temp_config(Path(tmp))
            initialize_database(config)
            with connection(config) as conn:
                indexes = {
                    row["name"]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'build_requests'"
                    ).fetchall()
                }
                cols = [
                    row["name"]
                    for row in conn.execute("PRAGMA index_info(idx_build_requests_status_finished)").fetchall()
                ]
            self.assertIn("idx_build_requests_status_finished", indexes)
            self.assertEqual(cols, ["status", "finished_at", "id"])

    def test_existing_base_database_gets_status_finished_index_with_rows_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = temp_config(Path(tmp))
            config.db_path.parent.mkdir(parents=True, exist_ok=True)
            token = "base_token_" + ("a" * 32)
            conn = sqlite3.connect(config.db_path)
            conn.executescript(self.BASE_SCHEMA)
            conn.execute(
                """
                INSERT INTO build_requests
                  (public_token, device_id, platformio_env, firmware_tag, firmware_sha,
                   prefs_jsonc, prefs_hash, status, created_at, started_at, finished_at)
                VALUES (?, 'tbeam', 'tbeam', 'v2.8.3', ?, '{}', 'h', 'succeeded',
                        '2026-12-01T00:00:00+00:00', '2026-12-01T00:01:00+00:00', '2026-12-01T00:05:00+00:00')
                """,
                (token, "a" * 40),
            )
            conn.commit()
            conn.close()

            initialize_database(config)
            initialize_database(config)

            with connection(config) as db:
                indexes = {
                    row["name"]
                    for row in db.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'build_requests'"
                    ).fetchall()
                }
            self.assertIn("idx_build_requests_status_finished", indexes)

            row = get_build_by_token(config, token)
            self.assertIsNotNone(row)
            self.assertEqual(row["device_id"], "tbeam")
            self.assertEqual(row["status"], "succeeded")
            self.assertEqual(row["finished_at"], "2026-12-01T00:05:00+00:00")

    def test_completed_rows_explain_query_plan_uses_status_finished_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = temp_config(Path(tmp))
            initialize_database(config)
            with connection(config) as conn:
                conn.executemany(
                    """
                    INSERT INTO build_requests
                      (public_token, device_id, platformio_env, firmware_tag, firmware_sha,
                       prefs_jsonc, prefs_hash, status, created_at, started_at, finished_at)
                    VALUES (?, 'tbeam', 'tbeam', 'v2.8.3', ?, '{}', 'h', ?, ?, ?, ?)
                    """,
                    [
                        (
                            f"tok_{i:04d}",
                            "a" * 40,
                            "succeeded" if i % 2 == 0 else "expired",
                            f"2026-12-01T00:{i // 60:02d}:{i % 60:02d}+00:00",
                            f"2026-12-01T00:{i // 60:02d}:{i % 60:02d}+00:00",
                            f"2026-12-01T01:{i // 60:02d}:{i % 60:02d}+00:00",
                        )
                        for i in range(50)
                    ],
                )
                completed_plan = [
                    row["detail"]
                    for row in conn.execute(
                        """
                        EXPLAIN QUERY PLAN
                        SELECT id, firmware_id, firmware_sha, platformio_env, finished_at
                        FROM build_requests
                        WHERE status IN ('succeeded', 'expired')
                          AND finished_at IS NOT NULL
                        ORDER BY finished_at DESC, id DESC
                        LIMIT ?
                        """,
                        (queue_eta.WARM_HISTORY_LIMIT,),
                    ).fetchall()
                ]
                history_plan = [
                    row["detail"]
                    for row in conn.execute(
                        """
                        EXPLAIN QUERY PLAN
                        SELECT id, firmware_id, firmware_sha, platformio_env, started_at, finished_at
                        FROM build_requests
                        WHERE status IN ('succeeded', 'expired')
                          AND started_at IS NOT NULL AND finished_at IS NOT NULL
                        ORDER BY finished_at DESC, id DESC
                        LIMIT ?
                        """,
                        (queue_eta.HISTORY_LIMIT,),
                    ).fetchall()
                ]

            for label, plan in (("completed_rows", completed_plan), ("history_rows", history_plan)):
                joined = "\n".join(plan)
                self.assertIn("idx_build_requests_status_finished", joined, label)
                self.assertNotIn("SCAN build_requests", joined, label)


if __name__ == "__main__":
    unittest.main()
