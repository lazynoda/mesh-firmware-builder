from __future__ import annotations

import contextlib
import io
import json
import shutil
import struct
import sys
import tempfile
import unittest
import zlib
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path
from unittest import mock

from meshtastic_builder import profiles as profiles_module
from meshtastic_builder.__main__ import main as cli_main
from meshtastic_builder.app import MeshtasticBuilderHandler
from meshtastic_builder.config import load_config
from meshtastic_builder.jsonc import MAX_INT_DIGITS
from meshtastic_builder.profiles import (
    MAX_ICON_BYTES,
    ProfileIssue,
    _validate_code_option_value,
    always_written_keys,
    is_valid_profile_id,
    load_profile_icon,
    load_profiles,
    run_validate_profiles,
    template_keys_from_dir,
    validate_icon_bytes,
    validate_profiles,
)


ROOT = Path(__file__).resolve().parent.parent


def make_png(width: int, height: int) -> bytes:
    def chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_rows = b"".join(b"\x00" + (b"\xaa\x15\x1b" * width) for _ in range(height))
    idat = zlib.compress(raw_rows, 9)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def make_sandbox(tmp: Path, *, include_templates: bool = True) -> Path:
    (tmp / "data").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "data" / "build_options.json", tmp / "data" / "build_options.json")
    (tmp / "static").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "static" / "app.js", tmp / "static" / "app.js")
    shutil.copyfile(ROOT / "static" / "prefs-import.js", tmp / "static" / "prefs-import.js")
    (tmp / "profiles").mkdir(parents=True, exist_ok=True)
    if include_templates:
        tpl_dest = tmp / "tests" / "fixtures" / "frontend"
        tpl_dest.mkdir(parents=True, exist_ok=True)
        for src in (ROOT / "tests" / "fixtures" / "frontend").glob("*.jsonc"):
            shutil.copyfile(src, tpl_dest / src.name)
    return tmp


def valid_profile_dict(name: str = "Test Mesh") -> dict:
    return {
        "name": name,
        "tags": ["test", "EU_868"],
        "config": {
            "USERPREFS_CONFIG_LORA_REGION": "meshtastic_Config_LoRaConfig_RegionCode_EU_868",
            "USERPREFS_LORACONFIG_USE_PRESET": "false",
            "USERPREFS_LORACONFIG_BANDWIDTH": "62",
            "USERPREFS_LORACONFIG_SPREAD_FACTOR": "7",
            "USERPREFS_LORACONFIG_CODING_RATE": "5",
            "USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY": "869.618",
            "USERPREFS_CONFIG_LORA_CONFIG_OK_TO_MQTT": "true",
            "USERPREFS_MQTT_ADDRESS": None,
        },
    }


def write_profile(root: Path, stem: str, payload: object, icon_bytes: bytes | None = None) -> None:
    profiles_dir = root / "profiles"
    text = payload if isinstance(payload, str) else json.dumps(payload)
    (profiles_dir / f"{stem}.json").write_text(text, encoding="utf-8")
    if icon_bytes is not None:
        (profiles_dir / f"{stem}.png").write_bytes(icon_bytes)


class FakeHttpHandler(MeshtasticBuilderHandler):
    def __init__(self, root_dir: Path):  # noqa: D107
        self.config = replace(load_config(), root_dir=root_dir)
        self.status: int | None = None
        self.headers_sent: dict[str, str] = {}
        self.wfile = io.BytesIO()

    def send_response(self, code: int, message: str | None = None) -> None:
        self.status = int(code)

    def send_header(self, keyword: str, value: str) -> None:
        self.headers_sent[keyword] = value

    def end_headers(self) -> None:
        return None

    def request(self, method: str, path: str) -> FakeHttpHandler:
        self.path = path
        if method == "GET":
            self.do_GET()
        else:
            self.do_HEAD()
        return self


class ProfileValidationTests(unittest.TestCase):
    def test_repo_profiles_pass_validation(self):
        self.assertEqual(validate_profiles(ROOT), [])
        self.assertEqual(run_validate_profiles(ROOT), 0)

    def test_validate_profiles_checks_slot_with_preset(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            root = make_sandbox(Path(tmp_name))
            shutil.copyfile(ROOT / "data" / "lora_slots.json", root / "data" / "lora_slots.json")
            png = make_png(64, 64)
            good = valid_profile_dict("Good Slot")
            good["config"].update(
                {
                    "USERPREFS_CONFIG_LORA_REGION": "meshtastic_Config_LoRaConfig_RegionCode_US",
                    "USERPREFS_LORACONFIG_MODEM_PRESET": "meshtastic_Config_LoRaConfig_ModemPreset_MEDIUM_FAST",
                    "USERPREFS_LORACONFIG_CHANNEL_NUM": "51",
                }
            )
            good["config"].pop("USERPREFS_LORACONFIG_USE_PRESET")
            write_profile(root, "good-slot", good, png)
            self.assertEqual(validate_profiles(root), [])

            bad = valid_profile_dict("Bad Slot")
            bad["config"].update(
                {
                    "USERPREFS_CONFIG_LORA_REGION": "meshtastic_Config_LoRaConfig_RegionCode_US",
                    "USERPREFS_LORACONFIG_MODEM_PRESET": "meshtastic_Config_LoRaConfig_ModemPreset_MEDIUM_FAST",
                    "USERPREFS_LORACONFIG_CHANNEL_NUM": "105",
                }
            )
            bad["config"].pop("USERPREFS_LORACONFIG_USE_PRESET")
            write_profile(root, "bad-slot", bad, png)
            issues = validate_profiles(root)
            self.assertIn(
                ProfileIssue(
                    "bad-slot.json",
                    "USERPREFS_LORACONFIG_CHANNEL_NUM",
                    "must be between 0 and 104 for US + MEDIUM_FAST",
                ),
                issues,
            )

            # Manual LoRa, absent region, unknown region/preset, non-string slot and
            # non-digit slot values take their expected paths.
            for stem, extra in (
                ("manual-slot", {"USERPREFS_LORACONFIG_USE_PRESET": "false"}),
                ("no-region-slot", {"USERPREFS_CONFIG_LORA_REGION": None}),
                ("unknown-region-slot", {"USERPREFS_CONFIG_LORA_REGION": "meshtastic_Config_LoRaConfig_RegionCode_NOPE"}),
                ("unknown-preset-slot", {"USERPREFS_LORACONFIG_MODEM_PRESET": "meshtastic_Config_LoRaConfig_ModemPreset_NOPE"}),
                ("int-slot", {"USERPREFS_LORACONFIG_CHANNEL_NUM": 51}),
                ("text-slot", {"USERPREFS_LORACONFIG_CHANNEL_NUM": "abc"}),
            ):
                payload = valid_profile_dict(stem)
                payload["config"].update(
                    {
                        "USERPREFS_CONFIG_LORA_REGION": "meshtastic_Config_LoRaConfig_RegionCode_US",
                        "USERPREFS_LORACONFIG_MODEM_PRESET": "meshtastic_Config_LoRaConfig_ModemPreset_MEDIUM_FAST",
                        "USERPREFS_LORACONFIG_CHANNEL_NUM": "51",
                    }
                )
                payload["config"].pop("USERPREFS_LORACONFIG_USE_PRESET")
                payload["config"].update(extra)
                write_profile(root, stem, payload, png)
            issues = validate_profiles(root)
            bad_reasons = {
                item.file: item.reason
                for item in issues
                if item.key == "USERPREFS_LORACONFIG_CHANNEL_NUM" and item.reason.startswith("must be between")
            }
            self.assertNotIn("manual-slot.json", bad_reasons)
            self.assertNotIn("no-region-slot.json", bad_reasons)
            self.assertNotIn("unknown-region-slot.json", bad_reasons)
            self.assertNotIn("unknown-preset-slot.json", bad_reasons)
            self.assertIn("text-slot.json", bad_reasons)
            self.assertNotIn("int-slot.json", bad_reasons)

            # Region present without a preset uses the LONG_FAST default; 2 > 104 invalid.
            default_preset = valid_profile_dict("Default Preset Slot")
            default_preset["config"].update(
                {
                    "USERPREFS_CONFIG_LORA_REGION": "meshtastic_Config_LoRaConfig_RegionCode_US",
                    "USERPREFS_LORACONFIG_CHANNEL_NUM": "51",
                }
            )
            default_preset["config"].pop("USERPREFS_LORACONFIG_USE_PRESET")
            write_profile(root, "default-preset-slot", default_preset, png)
            self.assertNotIn(
                "default-preset-slot.json",
                {item.file for item in validate_profiles(root) if item.key == "USERPREFS_LORACONFIG_CHANNEL_NUM"},
            )

    def test_issue_formatting_with_and_without_key(self):
        self.assertEqual(ProfileIssue("a.json", None, "bad").format(), "a.json: bad")
        self.assertEqual(ProfileIssue("a.json", "USERPREFS_X", "bad").format(), "a.json: USERPREFS_X: bad")

    def test_profile_id_regex_and_length(self):
        for good in ("spain-sfn", "a", "mesh-1-2", "a" * 40):
            self.assertTrue(is_valid_profile_id(good), good)
        for bad in ("", "-a", "a-", "a--b", "Espana", "a_b", "../x", "a/b", "a" * 41):
            self.assertFalse(is_valid_profile_id(bad), bad)

    def test_always_written_keys_derived_from_frontend_code(self):
        always = always_written_keys(ROOT)
        for expected in (
            "USERPREFS_CONFIG_LORA_REGION",
            "USERPREFS_CONFIG_LORA_IGNORE_MQTT",
            "USERPREFS_TZ_STRING",
            "USERPREFS_CONFIG_DEVICE_ROLE",
            "USERPREFS_LORACONFIG_MODEM_PRESET",
            "USERPREFS_CONFIG_LORA_CONFIG_OK_TO_MQTT",
            "USERPREFS_CONFIG_LORA_OK_TO_MQTT",
            "USERPREFS_CHANNELS_TO_WRITE",
            "USERPREFS_CHANNEL_0_NAME",
            "USERPREFS_CHANNEL_0_PRECISION",
            "USERPREFS_CHANNEL_0_UPLINK_ENABLED",
            "USERPREFS_CHANNEL_0_DOWNLINK_ENABLED",
        ):
            self.assertIn(expected, always)
        for optional in (
            "USERPREFS_MQTT_ADDRESS",
            "USERPREFS_MQTT_USERNAME",
            "USERPREFS_MQTT_PASSWORD",
            "USERPREFS_LORACONFIG_TX_POWER",
            "USERPREFS_CHANNEL_0_PSK",
            "USERPREFS_CONFIG_DEVICE_NODE_INFO_BROADCAST_SECS",
            "USERPREFS_FIXED_BLUETOOTH",
        ):
            self.assertNotIn(optional, always)

    def test_icon_box_96x64_accepts_inside_and_rejects_outside_and_bad_icons(self):
        # Inside the 96x64 box: 96x64, 64x64 and the smallest 1x1 are all accepted.
        self.assertIsNone(validate_icon_bytes(make_png(96, 64)))
        self.assertIsNone(validate_icon_bytes(make_png(64, 64)))
        self.assertIsNone(validate_icon_bytes(make_png(1, 1)))
        # Outside the box: width over 96, height over 64, or wider than the old formats.
        for width, height in ((97, 64), (96, 65), (128, 64)):
            with self.subTest(width=width, height=height):
                error = validate_icon_bytes(make_png(width, height))
                self.assertIn(f"{width}x{height}", error or "")
                self.assertIn("96x64", error or "")
        # JPEG renamed to .png, SVG, truncated bytes, bad IHDR chunk, and 16 KB + 1 byte.
        jpeg_bytes = b"\xff\xd8\xff\xe0" + b"\x00" * 60
        self.assertEqual(validate_icon_bytes(jpeg_bytes), "icon is not a valid PNG")
        self.assertEqual(validate_icon_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'/>"), "icon is not a valid PNG")
        self.assertEqual(validate_icon_bytes(b"\x89PNG\r\n\x1a\nshort"), "icon is not a valid PNG")
        bad_ihdr = b"\x89PNG\r\n\x1a\n" + struct.pack(">I4s", 13, b"TEXT") + b"\x00" * 20
        self.assertEqual(validate_icon_bytes(bad_ihdr), "PNG missing valid IHDR chunk")
        bad_ihdr_len = b"\x89PNG\r\n\x1a\n" + struct.pack(">I4s", 10, b"IHDR") + b"\x00" * 20
        self.assertEqual(validate_icon_bytes(bad_ihdr_len), "PNG missing valid IHDR chunk")
        oversized = make_png(96, 64) + b"\x00" * (MAX_ICON_BYTES + 1 - len(make_png(96, 64)))
        self.assertEqual(len(oversized), MAX_ICON_BYTES + 1)
        self.assertIn("exceeds", validate_icon_bytes(oversized) or "")

    def test_spain_sfn_profile_renamed_and_ships_96x64_icon(self):
        profiles = {profile["id"]: profile for profile in load_profiles(ROOT)}
        self.assertEqual(sorted(profiles), ["spain-sfn"])
        profile = profiles["spain-sfn"]
        self.assertEqual(profile["name"], "España SFN")
        self.assertEqual(profile["tags"], ["España", "Spain", "SFNarrow", "EU_868", "meshtastic.es"])
        self.assertEqual(profile["icon"], "/profiles/spain-sfn.png")
        icon = (ROOT / "profiles" / "spain-sfn.png").read_bytes()
        self.assertIsNone(validate_icon_bytes(icon))
        width, height = struct.unpack(">II", icon[16:24])
        self.assertEqual((width, height), (96, 64))

    def test_missing_templates_or_missing_and_empty_profiles_dir(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            self.assertEqual(template_keys_from_dir(tmp / "missing"), set())
            empty_tpl = tmp / "empty-tpl"
            empty_tpl.mkdir()
            self.assertEqual(template_keys_from_dir(empty_tpl), set())

            sandbox = make_sandbox(tmp / "box", include_templates=False)
            issues = validate_profiles(sandbox)
            self.assertEqual(len(issues), 1)
            self.assertIn("no userPrefs.jsonc templates found", issues[0].reason)

            # Empty profiles/ dir with templates present passes with 0 profiles.
            with_tpl = make_sandbox(tmp / "empty-profiles", include_templates=True)
            self.assertEqual(validate_profiles(with_tpl), [])
            self.assertEqual(load_profiles(with_tpl), [])

            # Missing profiles/ dir reports an issue on validate and returns [] at runtime.
            shutil.rmtree(with_tpl / "profiles")
            missing_issues = validate_profiles(with_tpl)
            self.assertEqual(len(missing_issues), 1)
            self.assertIn("profiles directory not found", missing_issues[0].reason)
            self.assertEqual(load_profiles(with_tpl), [])

    def test_directory_hygiene_unknown_files_orphans_and_case_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            root = make_sandbox(Path(tmp_name))
            png64 = make_png(64, 64)
            write_profile(root, "alpha", valid_profile_dict("Alpha"), png64)
            write_profile(root, "ALPHA", valid_profile_dict("Alpha Upper"), png64)
            write_profile(root, "no-icon", valid_profile_dict("No Icon"), None)
            (root / "profiles" / "orphan.png").write_bytes(png64)
            (root / "profiles" / "notes.svg").write_text("<svg/>", encoding="utf-8")
            (root / "profiles" / "subdir").mkdir()

            issues = validate_profiles(root)
            reasons = {(item.file, item.reason) for item in issues}
            self.assertIn(("notes.svg", "unexpected entry in profiles/"), reasons)
            self.assertIn(("subdir", "unexpected entry in profiles/"), reasons)
            self.assertIn(("orphan.png", "missing orphan.json"), reasons)
            self.assertIn(("no-icon.png", "missing icon file"), reasons)
            self.assertIn(("alpha.json", "duplicate profile id (case-insensitive)"), reasons)
            self.assertIn(("ALPHA.json", "duplicate profile id (case-insensitive)"), reasons)
            self.assertIn(("ALPHA.json", "invalid profile id"), reasons)

    def test_schema_fields_null_rules_and_value_rule_families(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            root = make_sandbox(Path(tmp_name))
            png96 = make_png(96, 64)
            png64 = make_png(64, 64)

            # Good profiles with 64x64, 96x64, optional nulls, channel 4 key, GPS floats/ints and 32-byte admin key.
            admin_bytes = "{ " + ", ".join(f"0x{i:02x}" for i in range(1, 33)) + " }"
            good = valid_profile_dict("Good 64")
            good["config"].update(
                {
                    "USERPREFS_CHANNEL_4_NAME": "ExtraChan",
                    "USERPREFS_CHANNEL_0_PSK": "{ 0x01 }",
                    "USERPREFS_USE_ADMIN_KEY_0": admin_bytes,
                    "USERPREFS_FIXED_GPS_LAT": " 40.4168 ",
                    "USERPREFS_FIXED_GPS_ALT": "-50",
                    "USERPREFS_LORACONFIG_TX_POWER": None,
                }
            )
            write_profile(root, "good-64", good, png64)
            write_profile(root, "good-96", valid_profile_dict("Good 96"), png96)
            self.assertEqual(validate_profiles(root), [])

            # Invalid JSON, non-object JSON, empty object (missing all 3 fields), and unknown field.
            write_profile(root, "bad-syntax", "{not json", png64)
            write_profile(root, "bad-array", "[]", png64)
            write_profile(root, "bad-empty-obj", {}, png64)
            write_profile(
                root,
                "bad-fields",
                {
                    "name": "   ",
                    "tags": [""],
                    "config": {},
                    "extraField": "nope",
                },
                make_png(64, 65),
            )
            write_profile(
                root,
                "bad-types",
                {
                    "name": 123,
                    "tags": "not-a-list",
                    "config": [],
                },
                png64,
            )
            write_profile(
                root,
                "bad-lengths",
                {
                    "name": "n" * 41,
                    "tags": [],
                    "config": {"USERPREFS_lower": "1"},
                },
                png64,
            )
            write_profile(
                root,
                "bad-tags-many",
                {
                    "name": "Too Many Tags",
                    "tags": [f"t{i}" for i in range(11)],
                    "config": {"USERPREFS_CONFIG_LORA_REGION": "meshtastic_Config_LoRaConfig_RegionCode_EU_868"},
                },
                png64,
            )
            write_profile(
                root,
                "bad-tag-items",
                {
                    "name": "Bad Tag Items",
                    "tags": ["ok", 123],
                    "config": {"USERPREFS_CONFIG_LORA_REGION": "meshtastic_Config_LoRaConfig_RegionCode_EU_868"},
                },
                png64,
            )
            write_profile(
                root,
                "bad-tag-long",
                {
                    "name": "Long Tag",
                    "tags": ["t" * 31],
                    "config": {"USERPREFS_CONFIG_LORA_REGION": "meshtastic_Config_LoRaConfig_RegionCode_EU_868"},
                },
                png64,
            )

            # Every config value rule family + null on always-written key + unknown key + bad key prefix + non-str value.
            write_profile(
                root,
                "bad-values",
                {
                    "name": "Bad Values",
                    "tags": ["bad"],
                    "config": {
                        "NOT_USERPREFS": "1",
                        "USERPREFS_DOES_NOT_EXIST": "1",
                        "USERPREFS_CONFIG_LORA_REGION": None,
                        "USERPREFS_CONFIG_LORA_IGNORE_MQTT": "not-a-bool",
                        "USERPREFS_CONFIG_DEVICE_ROLE": "SECRET_ROLE_VALUE",
                        "USERPREFS_LORACONFIG_TX_POWER": "99",
                        "USERPREFS_FIXED_GPS_LAT": "190.5",
                        "USERPREFS_FIXED_GPS_ALT": "-9999",
                        "USERPREFS_MQTT_PASSWORD": "123456",
                        "USERPREFS_MQTT_ROOT_TOPIC": "x" * 40,
                        "USERPREFS_MQTT_ADDRESS": 'bad"quote',
                        "USERPREFS_TZ_STRING": "Europe/Madrid",
                        "USERPREFS_CHANNELS_TO_WRITE": "9",
                        "USERPREFS_CHANNEL_0_PRECISION": "33",
                        "USERPREFS_CHANNEL_0_PSK": "AQ==",
                        "USERPREFS_USE_ADMIN_KEY_0": "{ 0x01 }",
                        "USERPREFS_CONFIG_LORA_CONFIG_OK_TO_MQTT": "maybe",
                        "USERPREFS_LORACONFIG_USE_PRESET": "true",
                        "USERPREFS_LORACONFIG_BANDWIDTH": "100",
                        "USERPREFS_LORACONFIG_SPREAD_FACTOR": "99",
                        "USERPREFS_LORACONFIG_CODING_RATE": "not-int",
                        "USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY": "1e5",
                        "USERPREFS_LORACONFIG_CHANNEL_NUM": 4,
                        "USERPREFS_MQTT_USERNAME": "a" * 8200,
                    },
                },
                png64,
            )
            write_profile(
                root,
                "bad-freq-range",
                {
                    "name": "Bad Freq Range",
                    "tags": ["freq"],
                    "config": {
                        "USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY": "1500.5",
                        "USERPREFS_LORACONFIG_SPREAD_FACTOR": "1",
                        "USERPREFS_LORACONFIG_CODING_RATE": "١",
                        "USERPREFS_CHANNEL_0_PSK": "{ " + ", ".join("0x01" for _ in range(33)) + " }",
                    },
                },
                png64,
            )
            write_profile(
                root,
                "bad-freq-low",
                {
                    "name": "Bad Freq Low",
                    "tags": ["freq"],
                    "config": {
                        "USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY": "-1.5",
                    },
                },
                png64,
            )

            issues = validate_profiles(root)
            by_file_key = {(item.file, item.key): item.reason for item in issues}

            self.assertEqual(by_file_key[("bad-syntax.json", None)], "invalid JSON")
            self.assertEqual(by_file_key[("bad-array.json", None)], "profile JSON must be an object")
            bad_empty_reasons = [item.reason for item in issues if item.file == "bad-empty-obj.json"]
            self.assertIn("missing required field 'config'", bad_empty_reasons)
            self.assertIn("missing required field 'name'", bad_empty_reasons)
            self.assertIn("missing required field 'tags'", bad_empty_reasons)

            bad_fields_reasons = [item.reason for item in issues if item.file == "bad-fields.json"]
            self.assertIn("unknown field 'extraField'", bad_fields_reasons)
            self.assertTrue(any("'name'" in r for r in bad_fields_reasons))
            self.assertTrue(any("'tags'" in r for r in bad_fields_reasons))
            self.assertTrue(any("'config'" in r for r in bad_fields_reasons))
            self.assertIn(("bad-fields.png", None), by_file_key)

            for expected_key in (
                "NOT_USERPREFS",
                "USERPREFS_DOES_NOT_EXIST",
                "USERPREFS_CONFIG_LORA_REGION",
                "USERPREFS_CONFIG_LORA_IGNORE_MQTT",
                "USERPREFS_CONFIG_DEVICE_ROLE",
                "USERPREFS_LORACONFIG_TX_POWER",
                "USERPREFS_FIXED_GPS_LAT",
                "USERPREFS_FIXED_GPS_ALT",
                "USERPREFS_MQTT_PASSWORD",
                "USERPREFS_MQTT_ROOT_TOPIC",
                "USERPREFS_MQTT_ADDRESS",
                "USERPREFS_TZ_STRING",
                "USERPREFS_CHANNELS_TO_WRITE",
                "USERPREFS_CHANNEL_0_PRECISION",
                "USERPREFS_CHANNEL_0_PSK",
                "USERPREFS_USE_ADMIN_KEY_0",
                "USERPREFS_CONFIG_LORA_CONFIG_OK_TO_MQTT",
                "USERPREFS_LORACONFIG_USE_PRESET",
                "USERPREFS_LORACONFIG_BANDWIDTH",
                "USERPREFS_LORACONFIG_SPREAD_FACTOR",
                "USERPREFS_LORACONFIG_CODING_RATE",
                "USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY",
                "USERPREFS_LORACONFIG_CHANNEL_NUM",
                "USERPREFS_MQTT_USERNAME",
            ):
                self.assertIn(("bad-values.json", expected_key), by_file_key)
            self.assertIn(("bad-freq-range.json", "USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY"), by_file_key)

            # No validation reason ever contains a rejected config value.
            for item in issues:
                self.assertNotIn("SECRET_ROLE_VALUE", item.format())

            # Minimal template dir without USERPREFS_CHANNELS_TO_WRITE rejects channel keys not in template.
            min_tpl = Path(tmp_name) / "min-tpl"
            min_tpl.mkdir()
            (min_tpl / "min.jsonc").write_text('{"USERPREFS_CONFIG_LORA_REGION": "x"}\n', encoding="utf-8")
            min_issues = validate_profiles(root, templates_dir=min_tpl)
            self.assertTrue(any(item.key == "USERPREFS_CHANNEL_4_NAME" for item in min_issues))

    def test_cli_validate_profiles_succeeds_and_fails_with_listed_problems(self):
        with mock.patch.object(sys, "argv", ["mesh-firmware-builder", "validate-profiles"]):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                cli_main()
            self.assertEqual(out.getvalue(), "")

        with tempfile.TemporaryDirectory() as tmp_name:
            root = make_sandbox(Path(tmp_name))
            write_profile(root, "broken", {"name": "Broken", "tags": ["x"], "config": {"USERPREFS_TZ_STRING": None}}, None)
            cfg = replace(load_config(), root_dir=root)
            tpl_dir = str(root / "tests" / "fixtures" / "frontend")
            out = io.StringIO()
            with (
                mock.patch("meshtastic_builder.__main__.load_config", return_value=cfg),
                mock.patch.object(sys, "argv", ["mesh-firmware-builder", "validate-profiles", "--templates", tpl_dir]),
                contextlib.redirect_stdout(out),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    cli_main()
            self.assertEqual(ctx.exception.code, 1)
            printed = out.getvalue()
            self.assertIn("broken.png: missing icon file", printed)
            self.assertIn("broken.json: USERPREFS_TZ_STRING:", printed)

    def test_x1_cli_reports_broken_files_without_traceback(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            root = make_sandbox(Path(tmp_name))
            png = (ROOT / "profiles" / "spain-sfn.png").read_bytes()
            (root / "profiles" / "deep.json").write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
            (root / "profiles" / "deep.png").write_bytes(png)
            long_value = valid_profile_dict("Long Value")
            long_value["config"]["USERPREFS_LORACONFIG_USE_PRESET"] = "false"
            long_value["config"]["USERPREFS_LORACONFIG_SPREAD_FACTOR"] = "9" * 4301
            write_profile(root, "long-value", long_value, png)
            (root / "profiles" / "big-number.json").write_text(
                '{"name": "Huge", "tags": ["x"], "config": {}, "extra": ' + "9" * 5000 + "}",
                encoding="utf-8",
            )
            (root / "profiles" / "big-number.png").write_bytes(png)
            write_profile(root, "unreadable-json", valid_profile_dict("Unreadable JSON"), png)
            (root / "profiles" / "unreadable-png.json").write_text(
                json.dumps(valid_profile_dict("Unreadable PNG")), encoding="utf-8"
            )
            (root / "profiles" / "unreadable-png.png").write_bytes(png)
            target_json = root / "profiles" / "unreadable-json.json"
            target_png = root / "profiles" / "unreadable-png.png"
            real_read_text = Path.read_text
            real_read_bytes = Path.read_bytes

            def fake_read_text(self, *args, **kwargs):
                if self == target_json:
                    raise OSError(13, "Permission denied", str(target_json))
                return real_read_text(self, *args, **kwargs)

            def fake_read_bytes(self, *args, **kwargs):
                if self == target_png:
                    raise OSError(13, "Permission denied", str(target_png))
                return real_read_bytes(self, *args, **kwargs)

            cfg = replace(load_config(), root_dir=root)
            out = io.StringIO()
            err = io.StringIO()
            with (
                mock.patch.object(Path, "read_text", fake_read_text),
                mock.patch.object(Path, "read_bytes", fake_read_bytes),
                mock.patch("meshtastic_builder.__main__.load_config", return_value=cfg),
                mock.patch.object(sys, "argv", ["mesh-firmware-builder", "validate-profiles"]),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    cli_main()
            self.assertEqual(ctx.exception.code, 1)
            printed = out.getvalue()
            self.assertIn("deep.json: invalid JSON", printed)
            self.assertIn("long-value.json: USERPREFS_LORACONFIG_SPREAD_FACTOR: invalid value", printed)
            self.assertIn("big-number.json: invalid JSON", printed)
            self.assertIn("unreadable-json.json: unreadable file", printed)
            self.assertIn("unreadable-png.png: unreadable file", printed)
            self.assertNotIn("Traceback", err.getvalue())
            self.assertNotIn("Traceback", printed)
            self.assertNotIn(str(root), printed)
            self.assertNotIn("Permission denied", printed)
            self.assertNotIn("9" * 20, printed)

    def test_x1_code_option_digit_cap_uses_max_int_digits(self):
        self.assertIs(profiles_module.MAX_INT_DIGITS, MAX_INT_DIGITS)
        int_spec = {"min": 5, "max": 12}
        float_spec = {"type": "float", "min": 0, "max": 1000}
        self.assertEqual(_validate_code_option_value("9" * (MAX_INT_DIGITS + 1), int_spec), "invalid value")
        self.assertEqual(_validate_code_option_value("9" * 4301, int_spec), "invalid value")
        self.assertEqual(
            _validate_code_option_value("-" + "9" * (MAX_INT_DIGITS + 1), int_spec), "invalid value"
        )
        self.assertEqual(
            _validate_code_option_value("9" * MAX_INT_DIGITS, int_spec), "must be between 5 and 12"
        )
        self.assertEqual(
            _validate_code_option_value("9" * (MAX_INT_DIGITS + 1) + ".5", float_spec), "invalid value"
        )
        self.assertEqual(_validate_code_option_value("9" * 4301 + ".25", float_spec), "invalid value")
        self.assertEqual(
            _validate_code_option_value("12." + "3" * (MAX_INT_DIGITS + 1), float_spec), None
        )


class ProfileServerAndRuntimeTests(unittest.TestCase):
    def test_runtime_skips_broken_profile_logs_without_values_and_sorts_case_insensitively(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            # Also test without tests/fixtures/frontend (as in the Docker image where tests/ is .dockerignored).
            root = make_sandbox(Path(tmp_name), include_templates=False)
            png = make_png(96, 64)
            write_profile(root, "zeta-mesh", valid_profile_dict("zeta mesh"), png)
            write_profile(root, "alpha-mesh", valid_profile_dict("Alpha Mesh"), png)
            broken = valid_profile_dict("Broken")
            broken["config"]["USERPREFS_CONFIG_LORA_REGION"] = "TOP_SECRET_VALUE_NEVER_LOG"
            write_profile(root, "broken-mesh", broken, png)
            write_profile(root, "syntax-bad", "{bad", png)

            with self.assertLogs("meshtastic_builder.profiles", level="WARNING") as captured:
                handler = FakeHttpHandler(root).request("GET", "/api/profiles")

            self.assertEqual(handler.status, HTTPStatus.OK)
            payload = json.loads(handler.wfile.getvalue().decode("utf-8"))
            self.assertEqual([item["id"] for item in payload["profiles"]], ["alpha-mesh", "zeta-mesh"])
            self.assertEqual(payload["profiles"][0]["icon"], "/profiles/alpha-mesh.png")
            # Explicit templates_dir argument to load_profiles:
            with self.assertNoLogs("meshtastic_builder.profiles", level="WARNING"):
                explicit = load_profiles(root, templates_dir=ROOT / "tests" / "fixtures" / "frontend")
            self.assertEqual([item["id"] for item in explicit], ["alpha-mesh", "zeta-mesh"])

            # Exactly one warning log line per skipped broken profile, naming file and reason only (no values).
            self.assertEqual(len(captured.output), 2)
            joined_logs = "\n".join(captured.output)
            self.assertIn("broken-mesh.json", joined_logs)
            self.assertIn("syntax-bad.json", joined_logs)
            self.assertNotIn("TOP_SECRET_VALUE_NEVER_LOG", joined_logs)

            # HEAD on /api/profiles is 405 Method Not Allowed like the other JSON catalog endpoints.
            head_api = FakeHttpHandler(root).request("HEAD", "/api/profiles")
            self.assertEqual(head_api.status, HTTPStatus.METHOD_NOT_ALLOWED)

    def test_icon_route_serves_png_supports_head_404s_unknown_and_blocks_traversal_before_fs(self):
        get_ok = FakeHttpHandler(ROOT).request("GET", "/profiles/spain-sfn.png")
        self.assertEqual(get_ok.status, HTTPStatus.OK)
        self.assertEqual(get_ok.headers_sent["Content-Type"], "image/png")
        expected_bytes = (ROOT / "profiles" / "spain-sfn.png").read_bytes()
        self.assertEqual(get_ok.wfile.getvalue(), expected_bytes)

        head_ok = FakeHttpHandler(ROOT).request("HEAD", "/profiles/spain-sfn.png")
        self.assertEqual(head_ok.status, HTTPStatus.OK)
        self.assertEqual(head_ok.headers_sent["Content-Type"], "image/png")
        self.assertEqual(int(head_ok.headers_sent["Content-Length"]), len(expected_bytes))
        self.assertEqual(head_ok.wfile.getvalue(), b"")

        # Unknown valid id -> 404.
        missing = FakeHttpHandler(ROOT).request("GET", "/profiles/no-such-profile.png")
        self.assertEqual(missing.status, HTTPStatus.NOT_FOUND)

        # Corrupt PNG on disk or orphan PNG without matching .json -> 404.
        with tempfile.TemporaryDirectory() as tmp_name:
            root = make_sandbox(Path(tmp_name), include_templates=False)
            write_profile(root, "corrupt-icon", valid_profile_dict("Corrupt"), b"not-a-png")
            (root / "profiles" / "orphan-only.png").write_bytes(make_png(64, 64))
            corrupt = FakeHttpHandler(root).request("GET", "/profiles/corrupt-icon.png")
            self.assertEqual(corrupt.status, HTTPStatus.NOT_FOUND)
            orphan = FakeHttpHandler(root).request("GET", "/profiles/orphan-only.png")
            self.assertEqual(orphan.status, HTTPStatus.NOT_FOUND)

        # Traversal and non-regex ids are rejected BEFORE any filesystem access.
        traversal_paths = (
            "/profiles/../data/devices.json",
            "/profiles/../data/devices.png",
            "/profiles/../../etc/passwd.png",
            "/profiles/..%2f..%2fetc%2fpasswd.png",
            "/profiles/Bad_Upper.png",
            "/profiles/spain-sfn.svg",
            "/profiles/.png",
        )
        with mock.patch.object(Path, "is_file", side_effect=AssertionError("filesystem accessed before regex check")):
            for bad_path in traversal_paths:
                with self.subTest(path=bad_path):
                    resp = FakeHttpHandler(ROOT).request("GET", bad_path)
                    self.assertEqual(resp.status, HTTPStatus.NOT_FOUND)
                    self.assertIsNone(load_profile_icon(ROOT, bad_path.removeprefix("/profiles/")))

    def test_x1_broken_profile_files_never_break_the_api(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            root = make_sandbox(Path(tmp_name))
            png = (ROOT / "profiles" / "spain-sfn.png").read_bytes()
            shutil.copyfile(ROOT / "profiles" / "spain-sfn.json", root / "profiles" / "spain-sfn.json")
            shutil.copyfile(ROOT / "profiles" / "spain-sfn.png", root / "profiles" / "spain-sfn.png")
            (root / "profiles" / "deep.json").write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
            (root / "profiles" / "deep.png").write_bytes(png)
            (root / "profiles" / "big-number.json").write_text(
                '{"name": "Huge", "tags": ["huge"], "config": {}, "extra": ' + "9" * 5000 + "}",
                encoding="utf-8",
            )
            (root / "profiles" / "big-number.png").write_bytes(png)
            long_value = valid_profile_dict("Long Value")
            long_value["config"]["USERPREFS_LORACONFIG_USE_PRESET"] = "false"
            long_value["config"]["USERPREFS_LORACONFIG_SPREAD_FACTOR"] = "9" * 4301
            write_profile(root, "long-value", long_value, png)
            write_profile(root, "unreadable-json", valid_profile_dict("Unreadable JSON"), png)
            (root / "profiles" / "unreadable-png.json").write_text(
                json.dumps(valid_profile_dict("Unreadable PNG")), encoding="utf-8"
            )
            (root / "profiles" / "unreadable-png.png").write_bytes(png)
            target_json = root / "profiles" / "unreadable-json.json"
            target_png = root / "profiles" / "unreadable-png.png"
            real_read_text = Path.read_text
            real_read_bytes = Path.read_bytes

            def fake_read_text(self, *args, **kwargs):
                if self == target_json:
                    raise OSError(13, "Permission denied", str(target_json))
                return real_read_text(self, *args, **kwargs)

            def fake_read_bytes(self, *args, **kwargs):
                if self == target_png:
                    raise OSError(13, "Permission denied", str(target_png))
                return real_read_bytes(self, *args, **kwargs)

            with (
                mock.patch.object(Path, "read_text", fake_read_text),
                mock.patch.object(Path, "read_bytes", fake_read_bytes),
            ):
                with self.assertLogs("meshtastic_builder.profiles", level="WARNING") as captured:
                    first = FakeHttpHandler(root).request("GET", "/api/profiles")
                self.assertEqual(first.status, HTTPStatus.OK)
                first_body = first.wfile.getvalue().decode("utf-8")
                self.assertEqual([item["id"] for item in json.loads(first_body)["profiles"]], ["spain-sfn"])
                for leak in (
                    "Permission denied",
                    str(root),
                    str(tmp_name),
                    "4300",
                    "Exceeds the limit",
                    "maximum recursion depth",
                    "Traceback",
                    "9" * 20,
                ):
                    self.assertNotIn(leak, first_body)

                with self.assertNoLogs("meshtastic_builder.profiles", level="WARNING"):
                    second = FakeHttpHandler(root).request("GET", "/api/profiles")
                self.assertEqual(second.status, HTTPStatus.OK)
                self.assertEqual(second.wfile.getvalue(), first.wfile.getvalue())

                skipped_icon = FakeHttpHandler(root).request("GET", "/profiles/deep.png")
                self.assertEqual(skipped_icon.status, HTTPStatus.NOT_FOUND)

            self.assertEqual(len(captured.output), 5, captured.output)
            logs = "\n".join(captured.output)
            for name in (
                "deep.json",
                "big-number.json",
                "long-value.json",
                "unreadable-json.json",
                "unreadable-png.png",
            ):
                self.assertEqual(logs.count(name), 1, name)
            self.assertIn("USERPREFS_LORACONFIG_SPREAD_FACTOR: invalid value", logs)
            for leak in ("Permission denied", str(root), "9" * 20, "Traceback"):
                self.assertNotIn(leak, logs)

        # An unexpected validation exception is reported as "invalid value" without its text or path.
        with tempfile.TemporaryDirectory() as tmp_name:
            root = make_sandbox(Path(tmp_name))
            shutil.copyfile(ROOT / "profiles" / "spain-sfn.json", root / "profiles" / "spain-sfn.json")
            shutil.copyfile(ROOT / "profiles" / "spain-sfn.png", root / "profiles" / "spain-sfn.png")
            with mock.patch.object(
                profiles_module, "validate_userpref_value", side_effect=RuntimeError("SECRET /secret/path")
            ):
                with self.assertLogs("meshtastic_builder.profiles", level="WARNING") as captured:
                    profiles = load_profiles(root)
            self.assertEqual(profiles, [])
            logs = "\n".join(captured.output)
            self.assertIn("spain-sfn.json: invalid value", logs)
            self.assertNotIn("SECRET", logs)
            self.assertNotIn("/secret/path", logs)

    def test_x4_2_profiles_routes_and_subcommand_are_wired(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            root = make_sandbox(Path(tmp_name))
            png = (ROOT / "profiles" / "spain-sfn.png").read_bytes()
            shutil.copyfile(ROOT / "profiles" / "spain-sfn.json", root / "profiles" / "spain-sfn.json")
            shutil.copyfile(ROOT / "profiles" / "spain-sfn.png", root / "profiles" / "spain-sfn.png")
            (root / "profiles" / "broken.json").write_text(
                '{"name": "Huge", "tags": ["x"], "config": {}, "extra": ' + "9" * 5000 + "}",
                encoding="utf-8",
            )
            (root / "profiles" / "broken.png").write_bytes(png)
            with mock.patch(
                "meshtastic_builder.app.serve_profiles_api",
                wraps=profiles_module.serve_profiles_api,
            ) as api_mock:
                handler = FakeHttpHandler(root).request("GET", "/api/profiles")
                api_mock.assert_called_once_with(handler, send_body=True)
            self.assertEqual(handler.status, HTTPStatus.OK)
            payload = json.loads(handler.wfile.getvalue().decode("utf-8"))
            self.assertEqual([item["id"] for item in payload["profiles"]], ["spain-sfn"])
            with mock.patch(
                "meshtastic_builder.app.serve_profile_icon",
                wraps=profiles_module.serve_profile_icon,
            ) as icon_mock:
                icon_handler = FakeHttpHandler(root).request("GET", "/profiles/spain-sfn.png")
                icon_mock.assert_called_once_with(icon_handler, "spain-sfn.png", send_body=True)
            self.assertEqual(icon_handler.status, HTTPStatus.OK)
            self.assertEqual(icon_handler.headers_sent["Content-Type"], "image/png")
            cfg = replace(load_config(), root_dir=root)
            with (
                mock.patch("meshtastic_builder.__main__.cli_validate_profiles") as cli_mock,
                mock.patch("meshtastic_builder.__main__.load_config", return_value=cfg),
                mock.patch.object(sys, "argv", ["mesh-firmware-builder", "validate-profiles"]),
            ):
                cli_main()
                cli_mock.assert_called_once_with(cfg.root_dir, None)

    def test_p1_icon_vanishing_after_scan_is_404(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            root = make_sandbox(Path(tmp_name))
            payload = json.loads((ROOT / "profiles" / "spain-sfn.json").read_text(encoding="utf-8"))
            write_profile(root, "spain-sfn", payload, (ROOT / "profiles" / "spain-sfn.png").read_bytes())
            target = root / "profiles" / "spain-sfn.png"
            real_read_bytes = Path.read_bytes
            target_reads = 0

            def fake_read_bytes(self, *args, **kwargs):
                nonlocal target_reads
                if self == target:
                    target_reads += 1
                    if target_reads % 2 == 0:
                        raise OSError(2, "No such file or directory", str(target))
                return real_read_bytes(self, *args, **kwargs)

            with mock.patch.object(Path, "read_bytes", fake_read_bytes):
                handler = FakeHttpHandler(root).request("GET", "/profiles/spain-sfn.png")
                self.assertEqual(handler.status, HTTPStatus.NOT_FOUND)
                body = handler.wfile.getvalue().decode("utf-8", errors="replace")
                self.assertNotIn("No such file", body)
                self.assertNotIn(str(target), body)
                self.assertNotIn(str(root), body)
                self.assertNotIn("Error interno", body)
                self.assertIsNone(load_profile_icon(root, "spain-sfn.png"))

    def test_x4_3_icon_of_skipped_profile_is_404(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            root = make_sandbox(Path(tmp_name), include_templates=False)
            png = (ROOT / "profiles" / "spain-sfn.png").read_bytes()
            write_profile(root, "skipped-json", "{not json", png)
            bad_value = valid_profile_dict("Bad Value")
            bad_value["config"]["USERPREFS_LORACONFIG_SPREAD_FACTOR"] = "99"
            write_profile(root, "skipped-value", bad_value, png)
            with self.assertLogs("meshtastic_builder.profiles", level="WARNING"):
                skipped_json = FakeHttpHandler(root).request("GET", "/profiles/skipped-json.png")
                skipped_value = FakeHttpHandler(root).request("GET", "/profiles/skipped-value.png")
            self.assertEqual(skipped_json.status, HTTPStatus.NOT_FOUND)
            self.assertEqual(skipped_value.status, HTTPStatus.NOT_FOUND)
            self.assertIsNone(load_profile_icon(root, "skipped-json.png"))
            self.assertIsNone(load_profile_icon(root, "skipped-value.png"))


if __name__ == "__main__":
    unittest.main()
