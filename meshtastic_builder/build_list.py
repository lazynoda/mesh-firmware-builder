"""The /builds page: every build request, newest first, without personal data.

What a row carries is a whitelist, read column by column from build_requests.
Never add prefs_jsonc (owner names, WiFi and MQTT passwords, channel keys,
admin keys), public_token (the private download link), error_message (it quotes
build-log lines, and a shell error can echo a fragment of a pref value) or the
build log. The failure reason is the stable error code only; the page turns it
into a sentence.

The list is written into the page itself rather than served from a JSON
endpoint, so the page is the only path a proxy has to protect. The page is off
unless MB_BUILD_LIST_ENABLED=1: it has no login of its own.
"""

from __future__ import annotations

import json
from typing import Any

from .build_failures import KNOWN_CODES, CODE_UNKNOWN
from .config import Config
from .db import connection, initialize_database
from .firmwares import VERSIONING_BRANCH, load_firmware_catalog

# Suffixes get_device_for_build adds to the stored label when the user ticked
# the matching option in step 1. They are the record of that choice: an env
# name alone cannot tell a ticked option from a fork board that carries the
# same suffix as a board of its own (Jentastic 2.8.201+ "<Board> Hybrid").
MUI_SUFFIX = " (Meshtastic® UI)"
HYBRID_SUFFIX = " (JenCore + RNode)"

# succeeded and expired both produced a firmware; expiry only removed the ZIP.
STATUS_FOR_LIST = {
    "queued": "queued",
    "running": "running",
    "succeeded": "succeeded",
    "expired": "succeeded",
    "failed": "failed",
}

DATA_PLACEHOLDER = b"__MB_BUILDS_JSON__"


def _board_and_options(label: str | None, device_id: str) -> tuple[str, list[str]]:
    board = label or device_id
    options: list[str] = []
    if board.endswith(MUI_SUFFIX):
        board, options = board.removesuffix(MUI_SUFFIX), ["mui"]
    elif board.endswith(HYBRID_SUFFIX):
        board, options = board.removesuffix(HYBRID_SUFFIX), ["hybrid"]
    return board, options


def build_list(config: Config) -> list[dict[str, Any]]:
    """Every build, newest first, as the /builds page shows it."""
    _default, firmwares = load_firmware_catalog(config.root_dir)
    by_id = {item.id: item for item in firmwares}
    initialize_database(config)
    with connection(config) as conn:
        rows = conn.execute(
            """
            SELECT created_at, firmware_id, firmware_tag, firmware_sha, firmware_version,
                   device_id, device_label, status, error_code
            FROM build_requests
            ORDER BY created_at DESC, id DESC
            """
        ).fetchall()
    result = []
    for row in rows:
        firmware_id = row["firmware_id"] or "meshtastic"
        source = by_id.get(firmware_id)
        version = row["firmware_tag"]
        # A branch build has no version name of its own: show what was compiled.
        if (source is not None and source.versioning == VERSIONING_BRANCH) or version == firmware_id:
            version = f"{row['firmware_version'] or '?'} ({str(row['firmware_sha'])[:7]})"
        board, options = _board_and_options(row["device_label"], row["device_id"])
        status = STATUS_FOR_LIST.get(row["status"], row["status"])
        reason = None
        if status == "failed":
            reason = row["error_code"] if row["error_code"] in KNOWN_CODES else CODE_UNKNOWN
        result.append(
            {
                "createdAt": row["created_at"],
                "firmware": source.name if source is not None else firmware_id,
                "version": version,
                "board": board,
                "options": options,
                "status": status,
                "reason": reason,
            }
        )
    return result


def builds_json_for_html(builds: list[dict[str, Any]]) -> bytes:
    """JSON safe to place inside <script type="application/json">.

    Board labels come from forks' own ini files, so a label could hold
    `</script>`. Escaping `<`, `>` and `&` keeps it data.
    """
    text = json.dumps(builds, ensure_ascii=False, separators=(",", ":"))
    text = text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return text.encode("utf-8")
