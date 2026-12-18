from __future__ import annotations

import io
import json
import tempfile
import unittest
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path
from unittest import mock

from meshtastic_builder import app as app_module
from meshtastic_builder import submissions
from meshtastic_builder.app import RATE_LIMIT, MeshtasticBuilderHandler
from meshtastic_builder.code_options import validate_code_options
from meshtastic_builder.config import load_config
from meshtastic_builder.db import connection, initialize_database, upsert_firmware_versions
from meshtastic_builder.devices import Device
from meshtastic_builder.firmware import userprefs_cache_path
from meshtastic_builder.jsonc import (
    BOOL_KEYS,
    CHANNEL_BOOL_RE,
    CHANNEL_PRECISION_RE,
    ENUM_KEYS,
    FLOAT_RANGE_KEYS,
    INT_RANGE_KEYS,
    SIGNED_INT_RANGE_KEYS,
    JsoncValidationError,
    extract_userpref_keys,
    is_string_key,
    validate_userpref_value,
)


ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "frontend"
TAG = "v2.8.3.65961e2"
HARDENING_TEMPLATE = (
    '{\n'
    '  "USERPREFS_CONFIG_OWNER_LONG_NAME": "",\n'
    '  "USERPREFS_CONFIG_OWNER_SHORT_NAME": ""\n'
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
    path.write_text(HARDENING_TEMPLATE, encoding="utf-8")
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


class RegressionTests(unittest.TestCase):
    def test_v1_custom_lora_float_huge_int_is_400(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_config(Path(tmp))
            device = Device(id="tbeam", label="LILYBEAM", platformio_env="tbeam", family="esp32", enabled=True)
            body = json.dumps(payload_for({}, {"customLora": {"overrideFrequencyMhz": 10**399}})).encode("utf-8")
            RATE_LIMIT.clear()
            handler = ApiHandler(config, body=body)
            before = count_rows(config)
            with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                handler.post()
            self.assertEqual(handler.status, HTTPStatus.BAD_REQUEST)
            self.assertEqual(
                handler.payload(),
                {"error": "La opcion overrideFrequencyMhz debe estar entre 0 y 1000."},
            )
            self.assertEqual(count_rows(config), before)
        with self.assertRaises(ValueError) as ctx:
            validate_code_options(
                ROOT,
                {"customLora": {"overrideFrequencyMhz": float("nan")}},
                TAG,
            )
        self.assertEqual(str(ctx.exception), "La opcion overrideFrequencyMhz debe estar entre 0 y 1000.")

    def test_v1_prefs_jsonc_deep_nesting_is_400(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_config(Path(tmp))
            device = Device(id="tbeam", label="LILYBEAM", platformio_env="tbeam", family="esp32", enabled=True)
            payload = payload_for({})
            payload["prefsJsonc"] = "[" * 30000 + "]" * 30000
            RATE_LIMIT.clear()
            handler = ApiHandler(config, body=json.dumps(payload).encode("utf-8"))
            before = count_rows(config)
            with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                handler.post()
            self.assertEqual(handler.status, HTTPStatus.BAD_REQUEST)
            self.assertEqual(handler.payload(), {"error": "JSONC invalido."})
            self.assertEqual(count_rows(config), before)

    def test_v1_outer_body_huge_number_is_400(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_config(Path(tmp))
            handler = ApiHandler(config, body=b'{"deviceId": ' + b"9" * 5000 + b"}")
            RATE_LIMIT.clear()
            handler.post()
            self.assertEqual(handler.status, HTTPStatus.BAD_REQUEST)
            self.assertEqual(handler.payload(), {"error": "Cuerpo de peticion invalido."})
            self.assertNotIn("4300", handler.wfile.getvalue().decode("utf-8"))

            bad_length = ApiHandler(config, body=b"{}", content_length="abc")
            bad_length.post()
            self.assertEqual(bad_length.status, HTTPStatus.BAD_REQUEST)
            self.assertEqual(bad_length.payload(), {"error": "Cuerpo de peticion invalido."})

            bad_utf8 = ApiHandler(config, body=b"\xff\xfe")
            bad_utf8.post()
            self.assertEqual(bad_utf8.status, HTTPStatus.BAD_REQUEST)
            self.assertEqual(bad_utf8.payload(), {"error": "Cuerpo de peticion invalido."})

    def test_v1_internal_error_hides_exception_text_and_logs_traceback(self):
        handler = ApiHandler(load_config(), path="/api/build-options")
        with mock.patch.object(app_module, "load_build_options", side_effect=RuntimeError("SECRET boom")):
            with self.assertLogs("meshtastic_builder.app", level="ERROR") as captured:
                handler.get()
        self.assertEqual(handler.status, HTTPStatus.INTERNAL_SERVER_ERROR)
        self.assertEqual(handler.payload(), {"error": "Error interno."})
        self.assertNotIn("SECRET", handler.wfile.getvalue().decode("utf-8"))
        logs = "\n".join(captured.output)
        self.assertIn("Traceback", logs)
        self.assertIn("SECRET boom", logs)

    def test_v2_unruled_keys_digit_cap_from_real_templates(self):
        keys: set[str] = set()
        for name in (
            "meshtastic-v2.8.3.65961e2.userPrefs.jsonc",
            "jentastic-v2.8.301.userPrefs.jsonc",
            "nodastic-branch.userPrefs.jsonc",
        ):
            keys |= extract_userpref_keys((FIXTURES / name).read_text(encoding="utf-8"))
        unruled = sorted(
            key
            for key in keys
            if not is_string_key(key)
            and key not in INT_RANGE_KEYS
            and key not in FLOAT_RANGE_KEYS
            and key not in SIGNED_INT_RANGE_KEYS
            and key not in ENUM_KEYS
            and key not in BOOL_KEYS
            and not CHANNEL_BOOL_RE.match(key)
            and key != "USERPREFS_CHANNELS_TO_WRITE"
            and not CHANNEL_PRECISION_RE.match(key)
        )
        self.assertTrue(
            {
                "USERPREFS_LORACONFIG_CHANNEL_NUM",
                "USERPREFS_BUTTON_PIN",
                "USERPREFS_OEM_FONT_SIZE",
                "USERPREFS_EVENT_MODE_HOP_LIMIT",
                "USERPREFS_MESH_BEACON_INTERVAL_SECS",
                "USERPREFS_RINGTONE_NAG_SECS",
                "USERPREFS_LORACONFIG_BANDWIDTH",
                "USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY",
            }.issubset(unruled)
        )
        for key in unruled:
            with self.subTest(key=key):
                with self.assertRaises(JsoncValidationError) as ctx:
                    validate_userpref_value(key, "9" * 19)
                self.assertEqual(str(ctx.exception), f"{key} es demasiado grande.")
                validate_userpref_value(key, "9" * 18)
                validate_userpref_value(key, "9" * 18 if key == "USERPREFS_TZ_STRING" else int("9" * 18))
                with self.assertRaises(JsoncValidationError):
                    validate_userpref_value(key, 10**18)

    def test_v3_open_ended_interval_too_large_message(self):
        open_ended = [key for key, (_low, high) in INT_RANGE_KEYS.items() if high is None]
        self.assertEqual(len(open_ended), 5)
        for key in open_ended:
            with self.subTest(key=key):
                with self.assertRaises(JsoncValidationError) as ctx:
                    validate_userpref_value(key, "9" * 19)
                self.assertEqual(str(ctx.exception), f"{key} es demasiado grande.")
                validate_userpref_value(key, "9" * 18)
                with self.assertRaises(JsoncValidationError) as ctx:
                    validate_userpref_value(key, 10**18)
                self.assertEqual(str(ctx.exception), f"{key} es demasiado grande.")


if __name__ == "__main__":
    unittest.main()
