from __future__ import annotations

import io
import json
import tempfile
import unittest
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path
from unittest import mock

from meshtastic_builder import submissions
from meshtastic_builder.app import MeshtasticBuilderHandler
from meshtastic_builder.config import load_config
from meshtastic_builder.db import connection, initialize_database, upsert_firmware_versions
from meshtastic_builder.devices import Device
from meshtastic_builder.firmware import userprefs_cache_path
from meshtastic_builder.lora_slots import load_lora_slots, slot_max


ROOT = Path(__file__).resolve().parent.parent
TAG = "v2.8.3.65961e2"
REGION = "meshtastic_Config_LoRaConfig_RegionCode_"
PRESET = "meshtastic_Config_LoRaConfig_ModemPreset_"
SLOT_TEMPLATE = (
    '{\n'
    '  "USERPREFS_CONFIG_OWNER_LONG_NAME": "",\n'
    '  "USERPREFS_CONFIG_OWNER_SHORT_NAME": "",\n'
    '  // "USERPREFS_CONFIG_LORA_REGION": "x",\n'
    '  // "USERPREFS_LORACONFIG_MODEM_PRESET": "x",\n'
    '  // "USERPREFS_LORACONFIG_CHANNEL_NUM": "1"\n'
    '}\n'
)


def make_config(tmp_path: Path):
    config = replace(
        load_config(),
        data_dir=tmp_path,
        db_path=tmp_path / "test.sqlite",
        artifact_dir=tmp_path / "artifacts",
        job_dir=tmp_path / "jobs",
        cache_dir=tmp_path / "cache",
        base_url="http://builder.test",
    )
    initialize_database(config)
    upsert_firmware_versions(
        config,
        [{"tag": TAG, "sha": "a" * 40, "release_name": TAG, "supported": 1}],
        firmware_id="meshtastic",
    )
    path = userprefs_cache_path(config, TAG, firmware_id="meshtastic")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(SLOT_TEMPLATE, encoding="utf-8")
    return config


def payload_for(prefs: dict, code_options: dict | None = None) -> dict:
    payload = {
        "deviceId": "tbeam",
        "firmwareId": "meshtastic",
        "firmwareTag": TAG,
        "prefsJsonc": json.dumps(
            {
                "USERPREFS_CONFIG_OWNER_LONG_NAME": "Nodo Test",
                "USERPREFS_CONFIG_OWNER_SHORT_NAME": "TST",
                **prefs,
            }
        ),
    }
    if code_options is not None:
        payload["codeOptions"] = code_options
    return payload


def count_rows(config) -> int:
    with connection(config) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM build_requests").fetchone()[0])


class ApiHandler(MeshtasticBuilderHandler):
    def __init__(self, config, *, path="/api/builds", body=b"", content_length=None):
        self.config = config
        self.path = path
        self.headers = {"Content-Length": str(len(body)) if content_length is None else str(content_length)}
        self.client_address = ("127.0.0.1", 12345)
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.status: int | None = None
        self.headers_sent: dict[str, str] = {}

    def send_response(self, code, message=None):
        self.status = int(code)

    def send_header(self, keyword, value):
        self.headers_sent[keyword] = value

    def end_headers(self):
        return None

    def get(self):
        self.do_GET()
        return self

    def post(self):
        self.do_POST()
        return self

    def payload(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


class LoraSlotLookupTests(unittest.TestCase):
    def test_lora_slots_lookup_picks_greatest_entry_not_above_version(self):
        table = {
            "entries": [
                {"sinceFirmwareVersion": "2.8.0", "slots": {"US": {"KEY": 7, "ONLY_NEW": 9}}},
                {"sinceFirmwareVersion": "2.6.4", "slots": {"US": {"KEY": 4}}},
                {"sinceFirmwareVersion": "3.0.0", "slots": {"US": {"KEY": 99}}},
            ]
        }
        self.assertEqual(slot_max(table, "v2.8.3.65961e2", "US", "KEY"), 7)
        self.assertEqual(slot_max(table, "2.6.4", "US", "KEY"), 4)
        self.assertEqual(slot_max(table, "2.9.0", "US", "KEY"), 7)
        self.assertIsNone(slot_max(table, "2.6.3", "US", "KEY"))
        self.assertIsNone(slot_max(table, "not-a-version", "US", "KEY"))
        self.assertIsNone(slot_max(table, "2.8.3", "EU_868", "KEY"))
        self.assertIsNone(slot_max(table, "2.8.3", "US", "MISSING"))
        bad = {"entries": [{"sinceFirmwareVersion": "bogus", "slots": {}}]}
        self.assertIsNone(slot_max(bad, "2.8.3", "US", "KEY"))
        self.assertEqual(slot_max({}, "2.8.3", "US", "KEY"), None)
        loaded = load_lora_slots(ROOT)
        self.assertIn("entries", loaded)
        self.assertEqual(slot_max(loaded, "v2.8.3", "US", "MEDIUM_FAST"), 104)


class SlotRuleTests(unittest.TestCase):
    def _with_config(self, tmp, prefs, code_options=None):
        config = make_config(Path(tmp))
        device = Device(id="tbeam", label="LILYBEAM", platformio_env="tbeam", family="esp32", enabled=True)
        with mock.patch.object(submissions, "get_device_for_build", return_value=device):
            return config, submissions.create_build_submission(config, payload_for(prefs, code_options))

    def test_slot_rule_us_medium_fast_51_and_104_ok_105_refused_without_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            for value in ("51", "104"):
                with self.subTest(value=value):
                    config = make_config(Path(tmp))
                    device = Device(id="tbeam", label="LILYBEAM", platformio_env="tbeam", family="esp32", enabled=True)
                    before = count_rows(config)
                    with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                        result = submissions.create_build_submission(
                            config,
                            payload_for(
                                {
                                    "USERPREFS_CONFIG_LORA_REGION": REGION + "US",
                                    "USERPREFS_LORACONFIG_MODEM_PRESET": PRESET + "MEDIUM_FAST",
                                    "USERPREFS_LORACONFIG_CHANNEL_NUM": value,
                                }
                            ),
                        )
                    self.assertEqual(result["public"]["status"], "queued")
                    self.assertEqual(count_rows(config), before + 1)
            config = make_config(Path(tmp))
            device = Device(id="tbeam", label="LILYBEAM", platformio_env="tbeam", family="esp32", enabled=True)
            before = count_rows(config)
            with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                with self.assertRaises(ValueError) as ctx:
                    submissions.create_build_submission(
                        config,
                        payload_for(
                            {
                                "USERPREFS_CONFIG_LORA_REGION": REGION + "US",
                                "USERPREFS_LORACONFIG_MODEM_PRESET": PRESET + "MEDIUM_FAST",
                                "USERPREFS_LORACONFIG_CHANNEL_NUM": "105",
                            }
                        ),
                    )
            self.assertEqual(str(ctx.exception), "El slot de frecuencia debe estar entre 0 y 104 para US + MEDIUM_FAST.")
            self.assertEqual(count_rows(config), before)

    def test_slot_rule_eu868_long_fast_1_ok_2_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_config(Path(tmp))
            device = Device(id="tbeam", label="LILYBEAM", platformio_env="tbeam", family="esp32", enabled=True)
            with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                submissions.create_build_submission(
                    config,
                    payload_for(
                        {
                            "USERPREFS_CONFIG_LORA_REGION": REGION + "EU_868",
                            "USERPREFS_LORACONFIG_MODEM_PRESET": PRESET + "LONG_FAST",
                            "USERPREFS_LORACONFIG_CHANNEL_NUM": "1",
                        }
                    ),
                )
                before = count_rows(config)
                with self.assertRaises(ValueError) as ctx:
                    submissions.create_build_submission(
                        config,
                        payload_for(
                            {
                                "USERPREFS_CONFIG_LORA_REGION": REGION + "EU_868",
                                "USERPREFS_LORACONFIG_MODEM_PRESET": PRESET + "LONG_FAST",
                                "USERPREFS_LORACONFIG_CHANNEL_NUM": "2",
                            }
                        ),
                    )
            self.assertEqual(str(ctx.exception), "El slot de frecuencia debe estar entre 0 y 1 para EU_868 + LONG_FAST.")
            self.assertEqual(count_rows(config), before)

    def test_slot_rule_zero_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_config(Path(tmp))
            device = Device(id="tbeam", label="LILYBEAM", platformio_env="tbeam", family="esp32", enabled=True)
            with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                result = submissions.create_build_submission(
                    config,
                    payload_for(
                        {
                            "USERPREFS_CONFIG_LORA_REGION": REGION + "US",
                            "USERPREFS_LORACONFIG_MODEM_PRESET": PRESET + "MEDIUM_FAST",
                            "USERPREFS_LORACONFIG_CHANNEL_NUM": "0",
                        }
                    ),
                )
            self.assertEqual(result["public"]["status"], "queued")
            self.assertEqual(json.loads(result["row"]["prefs_jsonc"])["USERPREFS_LORACONFIG_CHANNEL_NUM"], "0")

    def test_slot_rule_custom_lora_channel_num_200_still_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_config(Path(tmp))
            device = Device(id="tbeam", label="LILYBEAM", platformio_env="tbeam", family="esp32", enabled=True)
            with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                result = submissions.create_build_submission(
                    config,
                    payload_for(
                        {"USERPREFS_CONFIG_LORA_REGION": REGION + "EU_868"},
                        {"customLora": {"channelNum": 200}},
                    ),
                )
            self.assertEqual(result["public"]["status"], "queued")
            self.assertEqual(json.loads(result["row"]["code_options"])["customLora"]["channelNum"], 200)

    def test_slot_rule_skips_missing_region_and_unknown_table_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_config(Path(tmp))
            device = Device(id="tbeam", label="LILYBEAM", platformio_env="tbeam", family="esp32", enabled=True)
            with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                result = submissions.create_build_submission(
                    config, payload_for({"USERPREFS_LORACONFIG_CHANNEL_NUM": "999"})
                )
                self.assertEqual(result["public"]["status"], "queued")
            # A small fixture table where this region/preset is absent: no check runs.
            fixture_table = {
                "entries": [{"sinceFirmwareVersion": "2.6.4", "slots": {"US": {"LONG_FAST": 1}}}]
            }
            with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                with mock.patch.object(submissions, "load_lora_slots", return_value=fixture_table):
                    result = submissions.create_build_submission(
                        config,
                        payload_for(
                            {
                                "USERPREFS_CONFIG_LORA_REGION": REGION + "US",
                                "USERPREFS_LORACONFIG_MODEM_PRESET": PRESET + "SHORT_FAST",
                                "USERPREFS_LORACONFIG_CHANNEL_NUM": "999",
                            }
                        ),
                    )
            self.assertEqual(result["public"]["status"], "queued")
            # A build version older than every table entry also has no maximum.
            with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                with mock.patch.object(
                    submissions,
                    "load_lora_slots",
                    return_value={"entries": [{"sinceFirmwareVersion": "9.0.0", "slots": {}}]},
                ):
                    result = submissions.create_build_submission(
                        config,
                        payload_for(
                            {
                                "USERPREFS_CONFIG_LORA_REGION": REGION + "US",
                                "USERPREFS_LORACONFIG_MODEM_PRESET": PRESET + "SHORT_FAST",
                                "USERPREFS_LORACONFIG_CHANNEL_NUM": "999",
                            }
                        ),
                    )
            self.assertEqual(result["public"]["status"], "queued")


class BuildOptionsApiTests(unittest.TestCase):
    def test_build_options_api_serves_lora_slots(self):
        handler = ApiHandler(load_config(), path="/api/build-options").get()
        self.assertEqual(handler.status, HTTPStatus.OK)
        body = handler.payload()
        self.assertEqual(body["loraSlots"], load_lora_slots(ROOT))
        self.assertEqual(body["loraSlots"]["entries"], load_lora_slots(ROOT)["entries"])


if __name__ == "__main__":
    unittest.main()
