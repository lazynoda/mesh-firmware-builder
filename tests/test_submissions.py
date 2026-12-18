import io
import json
import tempfile
import unittest
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path
from unittest import mock

from meshtastic_builder import submissions
from meshtastic_builder.app import RATE_LIMIT, MeshtasticBuilderHandler
from meshtastic_builder.config import load_config
from meshtastic_builder.db import (
    connection,
    get_build_by_token,
    initialize_database,
    public_build_view,
    upsert_firmware_versions,
)
from meshtastic_builder.devices import Device
from meshtastic_builder.firmware import userprefs_cache_path
from meshtastic_builder.submissions import JENTASTIC_EVENT_CHANNEL_PSK_ERROR, create_build_submission


class SubmissionTests(unittest.TestCase):
    def test_create_build_submission_resolves_tag_and_normalizes_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            config = replace(
                load_config(),
                data_dir=tmp_path,
                db_path=tmp_path / "test.sqlite",
                artifact_dir=tmp_path / "artifacts",
                job_dir=tmp_path / "jobs",
                cache_dir=tmp_path / "cache",
                base_url="http://example.test",
            )
            initialize_database(config)
            upsert_firmware_versions(
                config,
                [{"tag": "v-test", "sha": "abc123", "release_name": "v-test", "supported": 1}],
            )
            template_path = userprefs_cache_path(config, "v-test")
            template_path.parent.mkdir(parents=True, exist_ok=True)
            template_path.write_text(
                '{"USERPREFS_CONFIG_OWNER_LONG_NAME": "", "USERPREFS_CONFIG_OWNER_SHORT_NAME": "DEF", "USERPREFS_TZ_STRING": "CET-1CEST,M3.5.0,M10.5.0/3"}',
                encoding="utf-8",
            )

            result = create_build_submission(
                config,
                {
                    "deviceId": "tbeam",
                    "firmwareTag": "v-test",
                    "prefsJsonc": '{"USERPREFS_CONFIG_OWNER_LONG_NAME": "Test Node", "USERPREFS_CONFIG_OWNER_SHORT_NAME": "TST",}',
                },
            )

            self.assertEqual(result["public"]["firmwareTag"], "v-test")
            self.assertIn(result["public"]["token"], result["buildUrl"])
            self.assertIn(result["public"]["token"], result["downloadUrl"])
            self.assertIn('"USERPREFS_CONFIG_OWNER_SHORT_NAME": "TST"', result["row"]["prefs_jsonc"])
            self.assertIn('"USERPREFS_TZ_STRING": "CET-1CEST,M3.5.0,M10.5.0/3"', result["row"]["prefs_jsonc"])
            self.assertEqual(result["public"]["ownerShortName"], "TST")

    def test_owner_names_are_required(self):
        # The form used to prefill them and many nodes went out unnamed; the API
        # must refuse a build without both, including whitespace-only names.
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            config = replace(
                load_config(),
                data_dir=tmp_path,
                db_path=tmp_path / "test.sqlite",
                artifact_dir=tmp_path / "artifacts",
                job_dir=tmp_path / "jobs",
                cache_dir=tmp_path / "cache",
            )
            initialize_database(config)
            upsert_firmware_versions(config, [{"tag": "v-test", "sha": "abc123", "supported": 1}])
            template_path = userprefs_cache_path(config, "v-test")
            template_path.parent.mkdir(parents=True, exist_ok=True)
            template_path.write_text(
                '{"USERPREFS_CONFIG_OWNER_LONG_NAME": "", "USERPREFS_CONFIG_OWNER_SHORT_NAME": ""}',
                encoding="utf-8",
            )
            cases = [
                "{}",
                '{"USERPREFS_CONFIG_OWNER_LONG_NAME": "Nodo Azotea"}',
                '{"USERPREFS_CONFIG_OWNER_SHORT_NAME": "AZO"}',
                '{"USERPREFS_CONFIG_OWNER_LONG_NAME": "   ", "USERPREFS_CONFIG_OWNER_SHORT_NAME": "AZO"}',
            ]
            for prefs in cases:
                with self.subTest(prefs=prefs):
                    with self.assertRaises(ValueError):
                        create_build_submission(
                            config, {"deviceId": "tbeam", "firmwareTag": "v-test", "prefsJsonc": prefs}
                        )
            ok = create_build_submission(
                config,
                {
                    "deviceId": "tbeam",
                    "firmwareTag": "v-test",
                    "prefsJsonc": '{"USERPREFS_CONFIG_OWNER_LONG_NAME": "Nodo Azotea", "USERPREFS_CONFIG_OWNER_SHORT_NAME": "AZO"}',
                },
            )
            self.assertEqual(ok["public"]["ownerLongName"], "Nodo Azotea")

    def test_long_name_follows_the_firmware_byte_limit(self):
        # 2.8.0 clamps the long name to 24 bytes (39 before); a 29-byte name ending in
        # emoji reached the node as "lazynoda λ Base 🏡???".
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            config = replace(
                load_config(),
                data_dir=tmp_path,
                db_path=tmp_path / "test.sqlite",
                artifact_dir=tmp_path / "artifacts",
                job_dir=tmp_path / "jobs",
                cache_dir=tmp_path / "cache",
            )
            initialize_database(config)
            upsert_firmware_versions(
                config,
                [
                    {"tag": "v2.8.1.test", "sha": "abc281", "supported": 1},
                    {"tag": "v2.7.26.test", "sha": "abc272", "supported": 1},
                ],
            )
            for tag in ("v2.8.1.test", "v2.7.26.test"):
                template_path = userprefs_cache_path(config, tag)
                template_path.parent.mkdir(parents=True, exist_ok=True)
                template_path.write_text(
                    '{"USERPREFS_CONFIG_OWNER_LONG_NAME": "", "USERPREFS_CONFIG_OWNER_SHORT_NAME": ""}',
                    encoding="utf-8",
                )

            def submit(tag, long_name):
                prefs = json.dumps(
                    {"USERPREFS_CONFIG_OWNER_LONG_NAME": long_name, "USERPREFS_CONFIG_OWNER_SHORT_NAME": "AZO"},
                    ensure_ascii=False,
                )
                return create_build_submission(config, {"deviceId": "tbeam", "firmwareTag": tag, "prefsJsonc": prefs})

            name_29 = "lazynoda λ Base 🏡🌐🔌"
            name_24 = "x" * 20 + "🏡"
            self.assertEqual(len(name_29.encode("utf-8")), 29)
            self.assertEqual(len(name_24.encode("utf-8")), 24)
            with self.assertRaisesRegex(ValueError, "29 bytes.*24"):
                submit("v2.8.1.test", name_29)
            with self.assertRaises(ValueError):
                submit("v2.8.1.test", "x" * 25)
            self.assertEqual(submit("v2.8.1.test", name_24)["public"]["ownerLongName"], name_24)
            # Before 2.8.0 the firmware keeps 39 bytes.
            self.assertEqual(submit("v2.7.26.test", name_29)["public"]["ownerLongName"], name_29)
            submit("v2.7.26.test", "x" * 39)
            with self.assertRaises(ValueError):
                submit("v2.7.26.test", "x" * 40)

    def test_public_view_exposes_only_the_node_names_from_prefs(self):
        row = {
            "public_token": "t" * 32,
            "status": "queued",
            "device_id": "tbeam",
            "platformio_env": "tbeam",
            "firmware_tag": "v-test",
            "firmware_sha": "abc123",
            "code_options": None,
            "attempts": 0,
            "created_at": "now",
            "started_at": None,
            "finished_at": None,
            "expires_at": None,
            "artifact_sha256": None,
            "artifact_size_bytes": None,
            "error_message": None,
            "prefs_jsonc": (
                '{"USERPREFS_CONFIG_OWNER_LONG_NAME": "lazynoda builder",'
                ' "USERPREFS_CONFIG_OWNER_SHORT_NAME": "lazy",'
                ' "USERPREFS_NETWORK_WIFI_PSK": "hunter2"}'
            ),
        }

        view = public_build_view(row)

        self.assertEqual(view["ownerLongName"], "lazynoda builder")
        self.assertEqual(view["ownerShortName"], "lazy")
        # The ZIP behind the token carries the secrets; the JSON status must not.
        self.assertNotIn("hunter2", str(view))
        self.assertNotIn("prefs_jsonc", view)

    def test_public_view_survives_missing_or_unreadable_prefs(self):
        base = {key: None for key in (
            "public_token", "status", "device_id", "platformio_env", "firmware_tag",
            "firmware_sha", "code_options", "attempts", "created_at", "started_at",
            "finished_at", "expires_at", "artifact_sha256", "artifact_size_bytes",
            "error_message",
        )}
        for prefs in (None, "", "not json", '["a list"]', "{}"):
            with self.subTest(prefs=prefs):
                view = public_build_view({**base, "prefs_jsonc": prefs})
                self.assertIsNone(view["ownerLongName"])
                self.assertIsNone(view["ownerShortName"])

    def test_create_build_submission_rejects_unknown_userpref(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            config = replace(
                load_config(),
                data_dir=tmp_path,
                db_path=tmp_path / "test.sqlite",
                artifact_dir=tmp_path / "artifacts",
                job_dir=tmp_path / "jobs",
                cache_dir=tmp_path / "cache",
            )
            initialize_database(config)
            upsert_firmware_versions(
                config,
                [{"tag": "v-test", "sha": "abc123", "release_name": "v-test", "supported": 1}],
            )
            template_path = userprefs_cache_path(config, "v-test")
            template_path.parent.mkdir(parents=True, exist_ok=True)
            template_path.write_text('{"USERPREFS_ALLOWED": true}', encoding="utf-8")

            with self.assertRaises(ValueError):
                create_build_submission(
                    config,
                    {
                        "deviceId": "tbeam",
                        "firmwareTag": "v-test",
                        "prefsJsonc": '{"USERPREFS_UNKNOWN": true}',
                    },
                )

    def test_jentastic_event_channel_block_requires_16_or_32_byte_channel_0_psk(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            config = replace(
                load_config(),
                data_dir=tmp_path,
                db_path=tmp_path / "test.sqlite",
                artifact_dir=tmp_path / "artifacts",
                job_dir=tmp_path / "jobs",
                cache_dir=tmp_path / "cache",
            )
            initialize_database(config)
            sha = "68ffc0c90b5b5c97729539c803c7bf038511c71c"
            template_text = json.dumps(
                {
                    "USERPREFS_CONFIG_OWNER_LONG_NAME": "",
                    "USERPREFS_CONFIG_OWNER_SHORT_NAME": "",
                    "USERPREFS_BLOCK_POSITION_ON_EVENT_CHANNEL": "0",
                    "USERPREFS_CHANNEL_0_PSK": "{ 0x01 }",
                }
            )
            # Comment out the PSK and block keys in the template so omitted keys stay undefined.
            template_text = (
                '{\n'
                '  // "USERPREFS_CONFIG_OWNER_LONG_NAME": "",\n'
                '  // "USERPREFS_CONFIG_OWNER_SHORT_NAME": "",\n'
                '  // "USERPREFS_BLOCK_POSITION_ON_EVENT_CHANNEL": "1",\n'
                '  // "USERPREFS_CHANNEL_0_PSK": "{ 0x01 }"\n'
                '}\n'
            )
            for fw_id, tag in (("jentastic", "v2.8.301"), ("meshtastic", "v2.8.3.65961e2")):
                upsert_firmware_versions(
                    config,
                    [{"tag": tag, "sha": sha, "release_name": tag, "supported": 1}],
                    firmware_id=fw_id,
                )
                tpath = userprefs_cache_path(config, tag, firmware_id=fw_id)
                tpath.parent.mkdir(parents=True, exist_ok=True)
                tpath.write_text(template_text, encoding="utf-8")
            upsert_firmware_versions(
                config,
                [{"tag": "nodastic", "sha": sha, "release_name": "2.8.2", "supported": 1}],
                firmware_id="nodastic",
            )
            nod_tpath = userprefs_cache_path(config, sha, firmware_id="nodastic")
            nod_tpath.parent.mkdir(parents=True, exist_ok=True)
            nod_tpath.write_text(template_text, encoding="utf-8")

            device = Device(id="heltec-v4", label="Heltec V4", platformio_env="heltec-v4", family="esp32-s3", enabled=True)

            def count_rows() -> int:
                with connection(config) as conn:
                    return int(conn.execute("SELECT COUNT(*) FROM build_requests").fetchone()[0])

            def byte_array(n: int) -> str:
                if n == 0:
                    return "{ }"
                return "{ " + ", ".join(f"0x{(i + 1) & 0xff:02x}" for i in range(n)) + " }"

            def post_api(payload: dict) -> tuple[int, dict]:
                RATE_LIMIT.clear()
                body = json.dumps(payload).encode("utf-8")
                handler = MeshtasticBuilderHandler.__new__(MeshtasticBuilderHandler)
                handler.config = config
                handler.path = "/api/builds"
                handler.headers = {"Content-Length": str(len(body))}
                handler.client_address = ("127.0.0.1", 12345)
                handler.rfile = io.BytesIO(body)
                handler.wfile = io.BytesIO()
                sent: dict = {}
                handler.send_response = lambda code, message=None: sent.setdefault("status", int(code))
                handler.send_header = lambda k, v: None
                handler.end_headers = lambda: None
                handler.do_POST()
                return sent["status"], json.loads(handler.wfile.getvalue().decode("utf-8"))

            def make_payload(firmware_id: str, block: str | None, psk: str | None) -> dict:
                prefs: dict[str, str] = {
                    "USERPREFS_CONFIG_OWNER_LONG_NAME": "Nodo Test",
                    "USERPREFS_CONFIG_OWNER_SHORT_NAME": "TST",
                }
                if block is not None:
                    prefs["USERPREFS_BLOCK_POSITION_ON_EVENT_CHANNEL"] = block
                if psk is not None:
                    prefs["USERPREFS_CHANNEL_0_PSK"] = psk
                payload: dict[str, str] = {
                    "deviceId": "heltec-v4",
                    "firmwareId": firmware_id,
                    "prefsJsonc": json.dumps(prefs),
                }
                if firmware_id == "jentastic":
                    payload["firmwareTag"] = "v2.8.301"
                elif firmware_id == "meshtastic":
                    payload["firmwareTag"] = "v2.8.3.65961e2"
                return payload

            with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                # Refused on Jentastic when block=1 and PSK length is 0, 1 or 31 bytes; no row created.
                for bad_psk in ("{ }", "{}", byte_array(1), byte_array(31)):
                    with self.subTest(bad_psk=bad_psk):
                        before = count_rows()
                        status, resp = post_api(make_payload("jentastic", "1", bad_psk))
                        self.assertEqual(status, HTTPStatus.BAD_REQUEST)
                        self.assertEqual(resp, {"error": JENTASTIC_EVENT_CHANNEL_PSK_ERROR})
                        self.assertEqual(count_rows(), before)

                # Allowed on Jentastic with 16-byte and 32-byte keys, or when PSK is undefined.
                for good_psk in (byte_array(16), byte_array(32), None):
                    with self.subTest(good_psk=good_psk):
                        before = count_rows()
                        status, resp = post_api(make_payload("jentastic", "1", good_psk))
                        self.assertEqual(status, HTTPStatus.CREATED, resp)
                        self.assertEqual(count_rows(), before + 1)

                # Allowed on Jentastic when option is off (omitted or "0"), whatever the PSK.
                for block_off in (None, "0"):
                    for psk in ("{ }", byte_array(1), byte_array(31)):
                        with self.subTest(block=block_off, psk=psk):
                            before = count_rows()
                            status, resp = post_api(make_payload("jentastic", block_off, psk))
                            self.assertEqual(status, HTTPStatus.CREATED, resp)
                            self.assertEqual(count_rows(), before + 1)

                # Non-Jentastic firmwares with the exact same prefs -> allowed.
                for fw in ("meshtastic", "nodastic"):
                    for psk in ("{ }", byte_array(1), byte_array(31)):
                        with self.subTest(firmware=fw, psk=psk):
                            before = count_rows()
                            status, resp = post_api(make_payload(fw, "1", psk))
                            self.assertEqual(status, HTTPStatus.CREATED, resp)
                            self.assertEqual(count_rows(), before + 1)

                # The option is on iff the firmware sees a non-zero integer, each with a 1-byte key.
                for block_off in ("00", "0", 0, None):
                    with self.subTest(block_off=block_off):
                        before = count_rows()
                        status, resp = post_api(make_payload("jentastic", block_off, byte_array(1)))
                        self.assertEqual(status, HTTPStatus.CREATED, resp)
                        self.assertEqual(count_rows(), before + 1)
                for block_on in ("1", 1, "01"):
                    with self.subTest(block_on=block_on):
                        before = count_rows()
                        status, resp = post_api(make_payload("jentastic", block_on, byte_array(1)))
                        self.assertEqual(status, HTTPStatus.BAD_REQUEST)
                        self.assertEqual(resp, {"error": JENTASTIC_EVENT_CHANNEL_PSK_ERROR})
                        self.assertEqual(count_rows(), before)
                # "" is not an integer: the value check refuses it first, never the event-channel rule.
                before = count_rows()
                status, resp = post_api(make_payload("jentastic", "", byte_array(1)))
                self.assertEqual(status, HTTPStatus.BAD_REQUEST)
                self.assertNotEqual(resp, {"error": JENTASTIC_EVENT_CHANNEL_PSK_ERROR})
                self.assertEqual(count_rows(), before)

                # Non-ASCII digits (e.g. Arabic-Indic "١") are refused with the integer error, not the PSK rule.
                before = count_rows()
                status, resp = post_api(make_payload("jentastic", "١", byte_array(1)))
                self.assertEqual(status, HTTPStatus.BAD_REQUEST)
                self.assertEqual(
                    resp,
                    {"error": "La clave USERPREFS_BLOCK_POSITION_ON_EVENT_CHANNEL debe ser un numero entero."},
                )
                self.assertEqual(count_rows(), before)

    def test_event_channel_block_is_on_iff_the_firmware_sees_a_nonzero_integer(self):
        from meshtastic_builder.submissions import block_position_on_event_channel

        for value, expected in (
            ("00", False),
            ("0", False),
            (0, False),
            ("", False),
            (None, False),  # absent
            ("١", False),  # Arabic-Indic digit
            ("²", False),  # superscript digit
            ("１", False),  # fullwidth digit
            ("1", True),
            (1, True),
            ("01", True),
        ):
            with self.subTest(value=value):
                self.assertIs(block_position_on_event_channel(value), expected)

    def test_fixed_gps_non_ascii_digits_rejected_by_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            config = replace(
                load_config(),
                data_dir=tmp_path,
                db_path=tmp_path / "test.sqlite",
                artifact_dir=tmp_path / "artifacts",
                job_dir=tmp_path / "jobs",
                cache_dir=tmp_path / "cache",
            )
            initialize_database(config)
            sha = "a" * 40
            tag = "v2.8.3.65961e2"
            upsert_firmware_versions(
                config,
                [{"tag": tag, "sha": sha, "release_name": tag, "supported": 1}],
                firmware_id="meshtastic",
            )
            template_path = userprefs_cache_path(config, tag, firmware_id="meshtastic")
            template_path.parent.mkdir(parents=True, exist_ok=True)
            template_path.write_text(
                (
                    '{\n'
                    '  "USERPREFS_CONFIG_OWNER_LONG_NAME": "",\n'
                    '  "USERPREFS_CONFIG_OWNER_SHORT_NAME": "",\n'
                    '  // "USERPREFS_FIXED_GPS": "",\n'
                    '  // "USERPREFS_FIXED_GPS_LAT": "0",\n'
                    '  // "USERPREFS_FIXED_GPS_LON": "0",\n'
                    '  // "USERPREFS_FIXED_GPS_ALT": "0"\n'
                    '}\n'
                ),
                encoding="utf-8",
            )
            device = Device(id="tbeam", label="LILYGO T-Beam", platformio_env="tbeam", family="esp32", enabled=True)

            def count_rows() -> int:
                with connection(config) as conn:
                    return int(conn.execute("SELECT COUNT(*) FROM build_requests").fetchone()[0])

            def post_api(payload: dict) -> tuple[int, dict]:
                RATE_LIMIT.clear()
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                handler = MeshtasticBuilderHandler.__new__(MeshtasticBuilderHandler)
                handler.config = config
                handler.path = "/api/builds"
                handler.headers = {"Content-Length": str(len(body))}
                handler.client_address = ("127.0.0.1", 12345)
                handler.rfile = io.BytesIO(body)
                handler.wfile = io.BytesIO()
                sent: dict = {}
                handler.send_response = lambda code, message=None: sent.setdefault("status", int(code))
                handler.send_header = lambda k, v: None
                handler.end_headers = lambda: None
                handler.do_POST()
                return sent["status"], json.loads(handler.wfile.getvalue().decode("utf-8"))

            cases = (
                (
                    "USERPREFS_FIXED_GPS_LAT",
                    "٤١.٣",
                    "USERPREFS_FIXED_GPS_LAT debe ser un numero decimal simple, por ejemplo 41.3851.",
                ),
                (
                    "USERPREFS_FIXED_GPS_LON",
                    "-３.７",
                    "USERPREFS_FIXED_GPS_LON debe ser un numero decimal simple, por ejemplo 41.3851.",
                ),
                (
                    "USERPREFS_FIXED_GPS_ALT",
                    "١٠",
                    "USERPREFS_FIXED_GPS_ALT debe ser un numero entero.",
                ),
            )
            with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                for key, bad_value, expected_error in cases:
                    with self.subTest(key=key, value=bad_value):
                        before = count_rows()
                        prefs = {
                            "USERPREFS_CONFIG_OWNER_LONG_NAME": "Nodo Test",
                            "USERPREFS_CONFIG_OWNER_SHORT_NAME": "TST",
                            "USERPREFS_FIXED_GPS": "",
                            key: bad_value,
                        }
                        status, resp = post_api(
                            {
                                "deviceId": "tbeam",
                                "firmwareId": "meshtastic",
                                "firmwareTag": tag,
                                "prefsJsonc": json.dumps(prefs, ensure_ascii=False),
                            }
                        )
                        self.assertEqual(status, HTTPStatus.BAD_REQUEST)
                        self.assertEqual(resp, {"error": expected_error})
                        self.assertEqual(count_rows(), before)

    def _make_api_env(self, tmp: str, template_text: str):
        tmp_path = Path(tmp)
        config = replace(
            load_config(),
            data_dir=tmp_path,
            db_path=tmp_path / "test.sqlite",
            artifact_dir=tmp_path / "artifacts",
            job_dir=tmp_path / "jobs",
            cache_dir=tmp_path / "cache",
        )
        initialize_database(config)
        sha = "a" * 40
        tag = "v2.8.3.65961e2"
        upsert_firmware_versions(
            config,
            [{"tag": tag, "sha": sha, "release_name": tag, "supported": 1}],
            firmware_id="meshtastic",
        )
        template_path = userprefs_cache_path(config, tag, firmware_id="meshtastic")
        template_path.parent.mkdir(parents=True, exist_ok=True)
        template_path.write_text(template_text, encoding="utf-8")
        device = Device(id="tbeam", label="LILYGO T-Beam", platformio_env="tbeam", family="esp32", enabled=True)

        def count_rows() -> int:
            with connection(config) as conn:
                return int(conn.execute("SELECT COUNT(*) FROM build_requests").fetchone()[0])

        def post_api(payload: dict) -> tuple[int, dict]:
            RATE_LIMIT.clear()
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            handler = MeshtasticBuilderHandler.__new__(MeshtasticBuilderHandler)
            handler.config = config
            handler.path = "/api/builds"
            handler.headers = {"Content-Length": str(len(body))}
            handler.client_address = ("127.0.0.1", 12345)
            handler.rfile = io.BytesIO(body)
            handler.wfile = io.BytesIO()
            sent: dict = {}
            handler.send_response = lambda code, message=None: sent.setdefault("status", int(code))
            handler.send_header = lambda k, v: None
            handler.end_headers = lambda: None
            handler.do_POST()
            return sent["status"], json.loads(handler.wfile.getvalue().decode("utf-8"))

        return config, tag, device, count_rows, post_api

    def test_non_ascii_digits_on_unruled_key_rejected_by_api(self):
        template = (
            '{\n'
            '  "USERPREFS_CONFIG_OWNER_LONG_NAME": "",\n'
            '  "USERPREFS_CONFIG_OWNER_SHORT_NAME": "",\n'
            '  // "USERPREFS_LORACONFIG_CHANNEL_NUM": "31"\n'
            '}\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            _config, tag, device, count_rows, post_api = self._make_api_env(tmp, template)
            with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                before = count_rows()
                prefs = {
                    "USERPREFS_CONFIG_OWNER_LONG_NAME": "Nodo Test",
                    "USERPREFS_CONFIG_OWNER_SHORT_NAME": "TST",
                    "USERPREFS_LORACONFIG_CHANNEL_NUM": "٣١",
                }
                status, resp = post_api(
                    {
                        "deviceId": "tbeam",
                        "firmwareId": "meshtastic",
                        "firmwareTag": tag,
                        "prefsJsonc": json.dumps(prefs, ensure_ascii=False),
                    }
                )
                self.assertEqual(status, HTTPStatus.BAD_REQUEST)
                self.assertEqual(
                    resp,
                    {"error": "El valor de USERPREFS_LORACONFIG_CHANNEL_NUM solo puede usar digitos ASCII (0-9)."},
                )
                self.assertEqual(count_rows(), before)

    def test_fixed_gps_whitespace_trimmed_on_store_and_unicode_whitespace_rejected_by_api(self):
        template = (
            '{\n'
            '  "USERPREFS_CONFIG_OWNER_LONG_NAME": "",\n'
            '  "USERPREFS_CONFIG_OWNER_SHORT_NAME": "",\n'
            '  // "USERPREFS_FIXED_GPS": "",\n'
            '  // "USERPREFS_FIXED_GPS_LAT": "0",\n'
            '  // "USERPREFS_FIXED_GPS_LON": "0",\n'
            '  // "USERPREFS_FIXED_GPS_ALT": "0"\n'
            '}\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            config, tag, device, count_rows, post_api = self._make_api_env(tmp, template)
            with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                # Outer ASCII spaces and tabs are trimmed and stored trimmed in the DB row.
                before = count_rows()
                prefs = {
                    "USERPREFS_CONFIG_OWNER_LONG_NAME": "Nodo Test",
                    "USERPREFS_CONFIG_OWNER_SHORT_NAME": "TST",
                    "USERPREFS_FIXED_GPS": "",
                    "USERPREFS_FIXED_GPS_LAT": " 41.3851 ",
                    "USERPREFS_FIXED_GPS_LON": "\t-3.7\t",
                    "USERPREFS_FIXED_GPS_ALT": " 650 ",
                }
                status, resp = post_api(
                    {
                        "deviceId": "tbeam",
                        "firmwareId": "meshtastic",
                        "firmwareTag": tag,
                        "prefsJsonc": json.dumps(prefs, ensure_ascii=False),
                    }
                )
                self.assertEqual(status, HTTPStatus.CREATED, resp)
                self.assertEqual(count_rows(), before + 1)
                row = get_build_by_token(config, resp["build"]["token"])
                self.assertIsNotNone(row)
                stored_prefs = json.loads(row["prefs_jsonc"])
                self.assertEqual(stored_prefs["USERPREFS_FIXED_GPS_LAT"], "41.3851")
                self.assertEqual(stored_prefs["USERPREFS_FIXED_GPS_LON"], "-3.7")
                self.assertEqual(stored_prefs["USERPREFS_FIXED_GPS_ALT"], "650")

                # Non-ASCII whitespace gives 400 with the key's existing format message and no row.
                bad_cases = (
                    (
                        "USERPREFS_FIXED_GPS_LAT",
                        "\u300041.3851",
                        "USERPREFS_FIXED_GPS_LAT debe ser un numero decimal simple, por ejemplo 41.3851.",
                    ),
                    (
                        "USERPREFS_FIXED_GPS_LAT",
                        "41.3851\u2003",
                        "USERPREFS_FIXED_GPS_LAT debe ser un numero decimal simple, por ejemplo 41.3851.",
                    ),
                    (
                        "USERPREFS_FIXED_GPS_LON",
                        "\u00a0-3.7",
                        "USERPREFS_FIXED_GPS_LON debe ser un numero decimal simple, por ejemplo 41.3851.",
                    ),
                    (
                        "USERPREFS_FIXED_GPS_ALT",
                        "\u3000650",
                        "USERPREFS_FIXED_GPS_ALT debe ser un numero entero.",
                    ),
                    (
                        "USERPREFS_FIXED_GPS_ALT",
                        "650\u2003",
                        "USERPREFS_FIXED_GPS_ALT debe ser un numero entero.",
                    ),
                    (
                        "USERPREFS_FIXED_GPS_ALT",
                        "\u00a0650",
                        "USERPREFS_FIXED_GPS_ALT debe ser un numero entero.",
                    ),
                )
                for key, bad_value, expected_error in bad_cases:
                    with self.subTest(key=key, value=bad_value):
                        before = count_rows()
                        bad_prefs = {
                            "USERPREFS_CONFIG_OWNER_LONG_NAME": "Nodo Test",
                            "USERPREFS_CONFIG_OWNER_SHORT_NAME": "TST",
                            "USERPREFS_FIXED_GPS": "",
                            key: bad_value,
                        }
                        status, resp = post_api(
                            {
                                "deviceId": "tbeam",
                                "firmwareId": "meshtastic",
                                "firmwareTag": tag,
                                "prefsJsonc": json.dumps(bad_prefs, ensure_ascii=False),
                            }
                        )
                        self.assertEqual(status, HTTPStatus.BAD_REQUEST)
                        self.assertEqual(resp, {"error": expected_error})
                        self.assertEqual(count_rows(), before)

    def test_overlong_digit_strings_return_400_with_normal_message_by_api(self):
        template = (
            '{\n'
            '  "USERPREFS_CONFIG_OWNER_LONG_NAME": "",\n'
            '  "USERPREFS_CONFIG_OWNER_SHORT_NAME": "",\n'
            '  // "USERPREFS_FIXED_GPS": "",\n'
            '  // "USERPREFS_FIXED_GPS_ALT": "0",\n'
            '  // "USERPREFS_LORACONFIG_TX_POWER": "0",\n'
            '  // "USERPREFS_CHANNELS_TO_WRITE": "1"\n'
            '}\n'
        )
        long_digits = "9" * 5000
        with tempfile.TemporaryDirectory() as tmp:
            _config, tag, device, count_rows, post_api = self._make_api_env(tmp, template)
            with mock.patch.object(submissions, "get_device_for_build", return_value=device):
                cases = (
                    ("USERPREFS_FIXED_GPS_ALT", long_digits, "USERPREFS_FIXED_GPS_ALT debe estar entre -500 y 100000."),
                    ("USERPREFS_LORACONFIG_TX_POWER", long_digits, "USERPREFS_LORACONFIG_TX_POWER debe estar entre 0 y 30."),
                    ("USERPREFS_CHANNELS_TO_WRITE", long_digits, "USERPREFS_CHANNELS_TO_WRITE debe estar entre 1 y 8."),
                )
                for key, value, expected_error in cases:
                    with self.subTest(key=key):
                        before = count_rows()
                        prefs = {
                            "USERPREFS_CONFIG_OWNER_LONG_NAME": "Nodo Test",
                            "USERPREFS_CONFIG_OWNER_SHORT_NAME": "TST",
                            key: value,
                        }
                        status, resp = post_api(
                            {
                                "deviceId": "tbeam",
                                "firmwareId": "meshtastic",
                                "firmwareTag": tag,
                                "prefsJsonc": json.dumps(prefs),
                            }
                        )
                        self.assertEqual(status, HTTPStatus.BAD_REQUEST)
                        self.assertEqual(resp, {"error": expected_error})
                        self.assertNotIn("4300", resp["error"])
                        self.assertEqual(count_rows(), before)

                # Unquoted 5000-digit JSON integer in prefsJsonc also returns clean 400, no row.
                before = count_rows()
                raw_prefs = (
                    '{"USERPREFS_CONFIG_OWNER_LONG_NAME": "Nodo Test",'
                    ' "USERPREFS_CONFIG_OWNER_SHORT_NAME": "TST",'
                    ' "USERPREFS_FIXED_GPS_ALT": ' + long_digits + "}"
                )
                status, resp = post_api(
                    {
                        "deviceId": "tbeam",
                        "firmwareId": "meshtastic",
                        "firmwareTag": tag,
                        "prefsJsonc": raw_prefs,
                    }
                )
                self.assertEqual(status, HTTPStatus.BAD_REQUEST)
                self.assertEqual(resp, {"error": "JSONC invalido: numero fuera de rango."})
                self.assertNotIn("4300", resp["error"])
                self.assertNotIn("set_int_max_str_digits", resp["error"])
                self.assertEqual(count_rows(), before)


if __name__ == "__main__":
    unittest.main()
