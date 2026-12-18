"""Server half of the frontend option tests.

Reads a JSON list of build payloads (what the page would POST) on stdin, sends
each through the real submission path (validation, template merge, code
options) and the fake worker, and prints per case: the stored prefs, the
userPrefs.jsonc inside the ZIP, or the validation error. Network lookups are
replaced by the captured fixtures in tests/fixtures/frontend; nothing else is.

Run by tests/frontend/options.test.mjs; not a unittest module on its own.
"""

from __future__ import annotations

import json
import sys
import tempfile
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from meshtastic_builder import submissions  # noqa: E402
from meshtastic_builder.builder import run_build  # noqa: E402
from meshtastic_builder.config import load_config  # noqa: E402
from meshtastic_builder.db import get_build_by_token, initialize_database, upsert_firmware_versions  # noqa: E402
from meshtastic_builder.devices import Device  # noqa: E402
from meshtastic_builder.firmware import userprefs_cache_path  # noqa: E402
from meshtastic_builder.jsonc import parse_jsonc  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "frontend"


def make_config(tmp: Path):
    config = replace(
        load_config(),
        data_dir=tmp,
        db_path=tmp / "test.sqlite",
        artifact_dir=tmp / "artifacts",
        job_dir=tmp / "jobs",
        cache_dir=tmp / "cache",
        builder_mode="fake",
        base_url="http://builder.test",
    )
    initialize_database(config)
    api = json.loads((FIXTURES / "api.json").read_text(encoding="utf-8"))
    for firmware_id, payload in api["versions"].items():
        rows = [
            {
                "tag": row["tag"],
                "sha": row["sha"],
                "release_name": row.get("release_name") or row["tag"],
                "supported": 1,
                "revoked": int(bool(row.get("revoked"))),
            }
            for row in payload["versions"]
        ]
        upsert_firmware_versions(config, rows, firmware_id=firmware_id)
        for row in payload["versions"]:
            branch = firmware_id == "nodastic"
            template = FIXTURES / api["templates"][f"{firmware_id}@{'' if branch else row['tag']}"]
            ref = row["sha"] if branch else row["tag"]
            path = userprefs_cache_path(config, ref, firmware_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(template.read_text(encoding="utf-8"), encoding="utf-8")
    devices = {}
    for key, payload in api["devices"].items():
        for item in payload["devices"]:
            devices[(key.split("@")[0], item["id"])] = Device(
                id=item["id"],
                label=item["label"],
                platformio_env=item["platformioEnv"],
                family=item["family"],
                enabled=True,
            )
    return config, devices


def run(cases: list[dict]) -> list[dict]:
    results = []
    with tempfile.TemporaryDirectory() as tmp_name:
        config, devices = make_config(Path(tmp_name))

        def device_for_build(_config, source, _sha, device_id, **_kwargs):
            return devices[(source.id, device_id)]

        with mock.patch.object(submissions, "get_device_for_build", device_for_build):
            for case in cases:
                try:
                    created = submissions.create_build_submission(config, case)
                except ValueError as exc:
                    results.append({"error": str(exc)})
                    continue
                row = get_build_by_token(config, created["public"]["token"])
                assert row is not None
                artifact = run_build(config, row)
                with zipfile.ZipFile(artifact.path) as archive:
                    zip_raw = archive.read("userPrefs.jsonc").decode("utf-8")
                    shipped = parse_jsonc(zip_raw)
                results.append(
                    {
                        "stored": json.loads(row["prefs_jsonc"]),
                        "storedRaw": row["prefs_jsonc"],
                        "zip": shipped,
                        "zipRaw": zip_raw,
                        "codeOptions": json.loads(row["code_options"]) if row["code_options"] else None,
                    }
                )
    return results


if __name__ == "__main__":
    print(json.dumps(run(json.load(sys.stdin))))
