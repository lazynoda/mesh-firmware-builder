"""The compiler gets what the user asked for, and a factory reset keeps it.

Unit tests elsewhere check the userPrefs.jsonc the builder stages. These go one
step further, on the firmware code itself (tests/fixtures/firmware, see
compiler_chain.py): the -D flags the compiler receives for that file, and the
LoRa config the two factory-default functions install with those flags, after
applying the patches the worker stages for that version.

Run by `python3 -B -m unittest discover -s tests`; needs git, dash and g++.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compiler_chain import (
    CXX,
    compiler_argv,
    defines,
    factory_lora,
    fixture_index,
    radio_after_factory_reset,
)
from meshtastic_builder.builder import stage_patches
from meshtastic_builder.code_options import load_build_options, max_channels, validate_code_options
from meshtastic_builder.config import load_config
from meshtastic_builder.jsonc import prefs_for_compiler, validate_and_merge_userprefs

ROOT = Path(__file__).resolve().parent.parent
PRESET = "meshtastic_Config_LoRaConfig_ModemPreset_"
# The keys these tests use, as the firmware's userPrefs.jsonc lists them (all
# commented out there, so they only make keys allowed). The native OK-to-MQTT
# key exists from 2.8.0 on.
TEMPLATE_KEYS = [
    "USERPREFS_CONFIG_OWNER_LONG_NAME",
    "USERPREFS_CONFIG_OWNER_SHORT_NAME",
    "USERPREFS_CONFIG_LORA_REGION",
    "USERPREFS_LORACONFIG_MODEM_PRESET",
    "USERPREFS_LORACONFIG_CHANNEL_NUM",
    "USERPREFS_TZ_STRING",
]


def template_for(gate: str) -> str:
    keys = TEMPLATE_KEYS + (["USERPREFS_CONFIG_LORA_CONFIG_OK_TO_MQTT"] if not gate.startswith("v2.7.") else [])
    return "{\n" + "\n".join(f'  // "{key}": "x",' for key in keys) + "\n}\n"
# Deliberately not the defaults, so a default can never pass for the requested value.
CUSTOM = {"bandwidthKhz": 125, "spreadFactor": 9, "codingRate": 6, "channelNum": 7, "overrideFrequencyMhz": 869.525}
BASE_PREFS = {
    "USERPREFS_CONFIG_OWNER_LONG_NAME": "Nodo Azotea | Norte",
    "USERPREFS_CONFIG_OWNER_SHORT_NAME": "AZN",
    "USERPREFS_CONFIG_LORA_REGION": "meshtastic_Config_LoRaConfig_RegionCode_EU_868",
    "USERPREFS_TZ_STRING": "CET-1CEST,M3.5.0,M10.5.0/3",
}
TOOLS = all(shutil.which(tool) for tool in ("git", "dash")) and CXX is not None


def staged_build(fixture: str, prefs: dict[str, str], code_options: dict | None):
    """What the worker stages for this firmware version: the compiler-ready
    userPrefs.jsonc and the patch files, through the real submission code."""
    version = fixture_index()[fixture]["version"]
    gate = "v" + ".".join(version.lstrip("v").split(".")[:3])
    _canonical, macros = validate_code_options(ROOT, code_options, gate)
    text, merged = validate_and_merge_userprefs(
        json.dumps(prefs),
        template_for(gate),
        65536,
        extra_keys=macros,
        max_channels=max_channels(load_build_options(ROOT), gate),
    )
    with tempfile.TemporaryDirectory() as tmp:
        config = replace(load_config(), root_dir=ROOT)
        build = {
            "firmware_tag": version,
            "firmware_version": gate,
            "prefs_jsonc": text,
            "code_options": json.dumps(code_options) if code_options else None,
        }
        staged = stage_patches(config, build, Path(tmp))
        patches = [ROOT / "docker" / "patches" / name for name in staged]
    staged_prefs = json.loads(prefs_for_compiler(text))
    return merged, staged_prefs, patches


@unittest.skipUnless(TOOLS, "needs git, dash and a C++ compiler")
class CompilerFlagTests(unittest.TestCase):
    def test_every_staged_pref_reaches_the_compiler_with_its_value(self):
        for fixture in fixture_index():
            with self.subTest(fixture=fixture):
                merged, staged, _patches = staged_build(fixture, BASE_PREFS, {"customLora": CUSTOM})
                got = defines(compiler_argv(fixture, staged))
                self.assertEqual(set(got), set(merged))
                self.assertEqual(got["USERPREFS_CONFIG_OWNER_LONG_NAME"], '"Nodo Azotea | Norte"')
                self.assertEqual(got["USERPREFS_LORACONFIG_USE_PRESET"], "false")
                self.assertEqual(got["USERPREFS_LORACONFIG_BANDWIDTH"], "125")
                self.assertEqual(got["USERPREFS_LORACONFIG_SPREAD_FACTOR"], "9")
                self.assertEqual(got["USERPREFS_LORACONFIG_CODING_RATE"], "6")
                self.assertEqual(got["USERPREFS_LORACONFIG_CHANNEL_NUM"], "7")
                self.assertEqual(got["USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY"], "869.525")
                self.assertEqual(got["USERPREFS_CONFIG_LORA_REGION"], "meshtastic_Config_LoRaConfig_RegionCode_EU_868")

    def test_compiler_flags_preset_slot_51_on_2_8_3_and_2_7_26(self):
        prefs = dict(
            BASE_PREFS,
            USERPREFS_CONFIG_LORA_REGION="meshtastic_Config_LoRaConfig_RegionCode_US",
            USERPREFS_LORACONFIG_MODEM_PRESET=f"{PRESET}MEDIUM_FAST",
            USERPREFS_LORACONFIG_CHANNEL_NUM="51",
        )
        for fixture in ("meshtastic-v2.8.3", "meshtastic-v2.7.26"):
            with self.subTest(fixture=fixture):
                _merged, staged, _patches = staged_build(fixture, prefs, None)
                got = defines(compiler_argv(fixture, staged))
                self.assertEqual(got["USERPREFS_LORACONFIG_CHANNEL_NUM"], "51")
                self.assertEqual(got["USERPREFS_LORACONFIG_MODEM_PRESET"], f"{PRESET}MEDIUM_FAST")

    def test_spain_sfn_profile_values_reach_compiler_on_2_8_3(self):
        profile = json.loads((ROOT / "profiles" / "spain-sfn.json").read_text(encoding="utf-8"))
        template = (ROOT / "tests" / "fixtures" / "frontend" / "meshtastic-v2.8.3.65961e2.userPrefs.jsonc").read_text(
            encoding="utf-8"
        )
        cfg = dict(profile["config"])
        code_options = {
            "customLora": {
                "bandwidthKhz": int(cfg["USERPREFS_LORACONFIG_BANDWIDTH"]),
                "spreadFactor": int(cfg["USERPREFS_LORACONFIG_SPREAD_FACTOR"]),
                "codingRate": int(cfg["USERPREFS_LORACONFIG_CODING_RATE"]),
                "channelNum": 4,
                "overrideFrequencyMhz": float(cfg["USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY"]),
            },
        }
        submitted_prefs = {
            **cfg,
            "USERPREFS_MQTT_ADDRESS": f"'{cfg['USERPREFS_MQTT_ADDRESS']}'",
            "USERPREFS_LORACONFIG_CHANNEL_NUM": "4",
            "USERPREFS_CONFIG_OWNER_LONG_NAME": "Nodo Espana",
            "USERPREFS_CONFIG_OWNER_SHORT_NAME": "ESP",
            "USERPREFS_TZ_STRING": "CET-1CEST,M3.5.0,M10.5.0/3",
        }
        _canonical, macros = validate_code_options(ROOT, code_options, "v2.8.3")
        text, merged = validate_and_merge_userprefs(
            json.dumps(submitted_prefs),
            template,
            65536,
            extra_keys=macros,
            max_channels=max_channels(load_build_options(ROOT), "v2.8.3"),
        )
        staged = json.loads(prefs_for_compiler(text))
        argv = compiler_argv("meshtastic-v2.8.3", staged)
        got = defines(argv)
        self.assertEqual(set(got), set(merged))
        self.assertEqual(got["USERPREFS_CONFIG_LORA_REGION"], "meshtastic_Config_LoRaConfig_RegionCode_EU_868")
        self.assertEqual(got["USERPREFS_LORACONFIG_USE_PRESET"], "false")
        self.assertEqual(got["USERPREFS_LORACONFIG_BANDWIDTH"], "62")
        self.assertEqual(got["USERPREFS_LORACONFIG_SPREAD_FACTOR"], "7")
        self.assertEqual(got["USERPREFS_LORACONFIG_CODING_RATE"], "5")
        self.assertEqual(got["USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY"], "869.618")
        self.assertEqual(got["USERPREFS_CONFIG_LORA_CONFIG_OK_TO_MQTT"], "true")
        self.assertEqual(got["USERPREFS_CONFIG_LORA_IGNORE_MQTT"], "false")
        self.assertEqual(got["USERPREFS_CHANNELS_TO_WRITE"], "1")
        self.assertEqual(got["USERPREFS_CHANNEL_0_NAME"], '"SFNarrow"')
        self.assertEqual(got["USERPREFS_CHANNEL_0_PSK"], "{ 0x01 }")
        self.assertEqual(got["USERPREFS_CHANNEL_0_PRECISION"], "0")
        self.assertEqual(got["USERPREFS_CHANNEL_0_UPLINK_ENABLED"], "true")
        self.assertEqual(got["USERPREFS_CHANNEL_0_DOWNLINK_ENABLED"], "true")
        self.assertEqual(got["USERPREFS_MQTT_ENABLED"], "1")
        self.assertEqual(got["USERPREFS_MQTT_ADDRESS"], '"mqtt.meshtastic.es"')
        self.assertEqual(got["USERPREFS_MQTT_USERNAME"], '"meshdev"')
        self.assertEqual(got["USERPREFS_MQTT_PASSWORD"], '"large4cats"')
        self.assertEqual(got["USERPREFS_MQTT_ENCRYPTION_ENABLED"], "true")
        self.assertEqual(got["USERPREFS_MQTT_TLS_ENABLED"], "false")
        self.assertEqual(got["USERPREFS_MQTT_ROOT_TOPIC"], '"msh/EU_868"')
        radio = radio_after_factory_reset(factory_lora("meshtastic-v2.8.3", argv, []))
        self.assertEqual(radio["use_preset"], "false")
        self.assertEqual(radio["bandwidth"], "62")
        self.assertEqual(radio["spread_factor"], "7")
        self.assertEqual(radio["coding_rate"], "5")
        self.assertEqual(radio["override_frequency"], "869.618")
        self.assertEqual(radio["config_ok_to_mqtt"], "true")
        self.assertEqual(radio["region"], "meshtastic_Config_LoRaConfig_RegionCode_EU_868")


@unittest.skipUnless(TOOLS, "needs git, dash and a C++ compiler")
class FactoryResetLoraTests(unittest.TestCase):
    def radio(self, fixture, prefs, code_options):
        _merged, staged, patches = staged_build(fixture, prefs, code_options)
        lora = factory_lora(fixture, compiler_argv(fixture, staged), patches)
        return radio_after_factory_reset(lora), lora, patches

    def test_manual_lora_survives_a_factory_reset_on_every_firmware(self):
        for fixture in fixture_index():
            with self.subTest(fixture=fixture):
                radio, lora, _patches = self.radio(fixture, BASE_PREFS, {"customLora": CUSTOM})
                expected = {
                    "use_preset": "false",
                    "bandwidth": "125",
                    "spread_factor": "9",
                    "coding_rate": "6",
                    "channel_num": "7",
                    "override_frequency": "869.525",
                }
                for field, value in expected.items():
                    self.assertEqual(radio[field], value, f"{field} after a factory reset")
                # Both functions on their own, so neither can quietly undo the other.
                for name in ("installDefaultConfig", "initDefaultLoraConfig"):
                    self.assertEqual(lora[name]["use_preset"], "false", name)

    def test_preset_builds_keep_their_preset(self):
        prefs = dict(BASE_PREFS, USERPREFS_LORACONFIG_MODEM_PRESET=f"{PRESET}MEDIUM_FAST")
        for fixture in fixture_index():
            with self.subTest(fixture=fixture):
                radio, _lora, _patches = self.radio(fixture, prefs, None)
                self.assertEqual(radio["use_preset"], "true")
                self.assertEqual(radio["modem_preset"], f"{PRESET}MEDIUM_FAST")

    def test_ok_to_mqtt_reaches_the_config(self):
        for fixture in fixture_index():
            for value in (True, False):
                with self.subTest(fixture=fixture, ok_to_mqtt=value):
                    radio, _lora, _patches = self.radio(fixture, BASE_PREFS, {"okToMqtt": value})
                    self.assertEqual(radio["config_ok_to_mqtt"], "true" if value else "false")

    def test_patch_is_staged_below_2_8_only(self):
        for fixture, item in fixture_index().items():
            with self.subTest(fixture=fixture):
                _radio, _lora, patches = self.radio(fixture, BASE_PREFS, {"customLora": CUSTOM})
                names = [patch.name for patch in patches]
                below = item["version"].lstrip("v").startswith("2.7.")
                self.assertEqual("userprefs-ext.patch" in names, below)

    def test_without_the_channels_hunk_2_7_falls_back_to_the_preset(self):
        # The bug the Channels.cpp hunk fixes: on 2.7 initDefaultLoraConfig() runs
        # after installDefaultConfig() and sets use_preset = true again.
        patch = (ROOT / "docker/patches/userprefs-ext.patch").read_text(encoding="utf-8")
        nodedb_only = patch.split("diff --git a/src/mesh/Channels.cpp")[0]
        self.assertNotEqual(nodedb_only, patch, "the patch lost its Channels.cpp hunk")
        with tempfile.TemporaryDirectory() as tmp:
            old_patch = Path(tmp) / "userprefs-ext.patch"
            old_patch.write_text(nodedb_only, encoding="utf-8")
            _merged, staged, _patches = staged_build("meshtastic-v2.7.26", BASE_PREFS, {"customLora": CUSTOM})
            lora = factory_lora("meshtastic-v2.7.26", compiler_argv("meshtastic-v2.7.26", staged), [old_patch])
        self.assertEqual(radio_after_factory_reset(lora)["use_preset"], "true")


if __name__ == "__main__":
    unittest.main()
