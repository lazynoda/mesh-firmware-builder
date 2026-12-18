from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .code_options import parse_version


def load_lora_slots(root_dir: Path) -> dict[str, Any]:
    path = Path(root_dir) / "data" / "lora_slots.json"
    return json.loads(path.read_text(encoding="utf-8"))


def slot_max(table: dict[str, Any], version: str, region: str, key: str) -> int | None:
    """The slot count for a build version, region and preset/bandwidth key.

    The entry with the greatest `sinceFirmwareVersion` at or below `version`
    wins. Unknown versions, regions or keys have no table entry and return None.
    """
    target = parse_version(version)
    if target is None:
        return None
    best: dict[str, Any] | None = None
    best_version: tuple[int, int, int] | None = None
    for entry in table.get("entries", []):
        since = parse_version(str(entry.get("sinceFirmwareVersion", "")))
        if since is None or since > target:
            continue
        if best_version is None or since > best_version:
            best_version = since
            best = entry
    if best is None:
        return None
    slots = best.get("slots", {})
    region_slots = slots.get(region)
    if not isinstance(region_slots, dict):
        return None
    value = region_slots.get(key)
    if value is None:
        return None
    return int(value)
