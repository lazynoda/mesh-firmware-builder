from __future__ import annotations

import contextlib
import io
import json
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import gen_lora_slots as gen  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "lora_slots"


def fixture_text(tag: str, path: str) -> str:
    base = FIXTURES / tag
    name = "RadioInterface.cpp" if path.endswith("RadioInterface.cpp") else "MeshRadio.h"
    return (base / name).read_text(encoding="utf-8")


def fixture_fetch(ref_map: dict[str, str] | None = None, properties: dict[str, str] | None = None):
    mapping = ref_map or {}
    props = properties or {}

    def fetch(repo: str, ref: str, path: str) -> str:
        if path == "version.properties":
            return props[ref]
        tag = mapping.get(ref, ref)
        return fixture_text(tag, path)

    return fetch


def table_for(tag: str) -> dict:
    base = FIXTURES / tag
    return gen.build_table(
        (base / "RadioInterface.cpp").read_text(encoding="utf-8"),
        (base / "MeshRadio.h").read_text(encoding="utf-8"),
        gen.version_from_ref(tag),
        gen.bandwidth_choices(),
        tag,
    )


class GeneratorFixtureTests(unittest.TestCase):
    def test_gen_float32_pinned_counts_old_formula(self):
        tag = "v2.7.26.54e0d8d"
        with mock.patch.object(gen, "fetch_text", side_effect=fixture_fetch()):
            slots = gen.compute_for_ref(gen.REPO, tag, gen.version_from_ref(tag), gen.bandwidth_choices(), tag)
        self.assertEqual(slots["US"]["MEDIUM_FAST"], 104)
        self.assertEqual(slots["US"]["bw125"], 208)
        self.assertEqual(slots["EU_868"]["LONG_FAST"], 1)
        self.assertEqual(slots["EU_868"]["bw500"], 0)
        self.assertEqual(slots["ANZ_433"]["bw250"], 6)

    def test_gen_float32_pinned_counts_new_formula(self):
        tag = "v2.8.3.65961e2"
        with mock.patch.object(gen, "fetch_text", side_effect=fixture_fetch()):
            slots = gen.compute_for_ref(gen.REPO, tag, gen.version_from_ref(tag), gen.bandwidth_choices(), tag)
        self.assertEqual(slots["US"]["MEDIUM_FAST"], 104)
        self.assertEqual(slots["US"]["bw125"], 208)
        self.assertEqual(slots["EU_868"]["LONG_FAST"], 1)
        self.assertEqual(slots["EU_868"]["bw500"], 0)
        self.assertEqual(slots["ANZ_433"]["bw250"], 7)

    def test_old_inline_fixtures_also_parse(self):
        for tag in ("v2.6.4.b89355f", "v2.7.18.fb3bf78"):
            with self.subTest(tag=tag):
                slots = table_for(tag)
                self.assertEqual(slots["US"]["MEDIUM_FAST"], 104)
                self.assertIn("bw125", slots["US"])

    def test_gen_write_dedupes_identical_tables(self):
        tags = ["v2.8.3.65961e2", "v2.7.26.54e0d8d", "v2.8.0.47db0e3"]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "lora_slots.json"
            with mock.patch.object(gen, "fetch_text", side_effect=fixture_fetch()):
                gen.write_slots(tags, out, gen.bandwidth_choices())
            text = out.read_text(encoding="utf-8")
            doc = json.loads(text)
        self.assertEqual(doc["generatedBy"], "python3 scripts/gen_lora_slots.py --write " + " ".join(tags))
        self.assertEqual([entry["sinceFirmwareVersion"] for entry in doc["entries"]], ["2.7.26", "2.8.0"])
        self.assertEqual(doc["entries"][0]["slots"], table_for("v2.7.26.54e0d8d"))
        self.assertEqual(doc["entries"][1]["slots"], table_for("v2.8.3.65961e2"))
        self.assertEqual(text, json.dumps(doc, indent=2, sort_keys=True) + "\n")

    def test_write_duplicate_version_and_bad_tag_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "slots.json"
            mapping = {"v2.8.0.a": "v2.8.0.47db0e3", "v2.8.0.b": "v2.8.0.47db0e3"}
            with mock.patch.object(gen, "fetch_text", side_effect=fixture_fetch(mapping)):
                gen.write_slots(["v2.8.0.a", "v2.8.0.b"], out, gen.bandwidth_choices())
            self.assertEqual(len(json.loads(out.read_text(encoding="utf-8"))["entries"]), 1)
            mapping_bad = {"v2.8.0.a": "v2.8.0.47db0e3", "v2.8.0.b": "v2.7.26.54e0d8d"}
            with mock.patch.object(gen, "fetch_text", side_effect=fixture_fetch(mapping_bad)):
                with self.assertRaises(gen.SlotParseError) as ctx:
                    gen.write_slots(["v2.8.0.a", "v2.8.0.b"], out, gen.bandwidth_choices())
            self.assertIn("conflicting slot table", str(ctx.exception))
            with self.assertRaises(gen.SlotParseError) as ctx:
                gen.write_slots(["no-version"], out, gen.bandwidth_choices())
            self.assertIn("cannot read x.y.z", str(ctx.exception))

    def test_gen_check_reports_doctored_fixture(self):
        tag = "v2.7.26.54e0d8d"
        slots = table_for(tag)
        with tempfile.TemporaryDirectory() as tmp:
            table = Path(tmp) / "table.json"
            doctored = json.loads(json.dumps(slots))
            doctored["US"]["MEDIUM_FAST"] = 999
            table.write_text(
                json.dumps({"entries": [{"sinceFirmwareVersion": "2.6.4", "slots": doctored}]}),
                encoding="utf-8",
            )
            out = io.StringIO()
            with mock.patch.object(gen, "fetch_text", side_effect=fixture_fetch()):
                with contextlib.redirect_stdout(out):
                    code = gen.check_refs([f"meshtastic/firmware@{tag}"], table, gen.bandwidth_choices())
            self.assertEqual(code, 1)
            self.assertIn(f"meshtastic/firmware@{tag} US MEDIUM_FAST fork=104 table=999", out.getvalue())

            table.write_text(
                json.dumps({"entries": [{"sinceFirmwareVersion": "2.6.4", "slots": slots}]}),
                encoding="utf-8",
            )
            out = io.StringIO()
            with mock.patch.object(gen, "fetch_text", side_effect=fixture_fetch()):
                with contextlib.redirect_stdout(out):
                    code = gen.check_refs([f"meshtastic/firmware@{tag}"], table, gen.bandwidth_choices())
            self.assertEqual(code, 0)
            expected_regions = len(slots)
            self.assertIn(f"meshtastic/firmware@{tag} OK ({expected_regions} regions)", out.getvalue())

            missing = json.loads(json.dumps(slots))
            del missing["US"]["MEDIUM_FAST"]
            table.write_text(
                json.dumps({"entries": [{"sinceFirmwareVersion": "2.6.4", "slots": missing}]}),
                encoding="utf-8",
            )
            out = io.StringIO()
            with mock.patch.object(gen, "fetch_text", side_effect=fixture_fetch()):
                with contextlib.redirect_stdout(out):
                    code = gen.check_refs([f"meshtastic/firmware@{tag}"], table, gen.bandwidth_choices())
            self.assertEqual(code, 1)
            self.assertIn("US MEDIUM_FAST fork=104 table=missing", out.getvalue())

            with self.assertRaises(gen.SlotParseError):
                gen.check_refs(["no-at-sign"], table, gen.bandwidth_choices())

    def test_check_commit_ref_reads_version_properties(self):
        tag = "v2.8.3.65961e2"
        slots = table_for(tag)
        with tempfile.TemporaryDirectory() as tmp:
            table = Path(tmp) / "table.json"
            table.write_text(
                json.dumps({"entries": [{"sinceFirmwareVersion": "2.6.4", "slots": slots}]}),
                encoding="utf-8",
            )
            mapping = {"abcdef123": tag}
            props = {"abcdef123": "major = 2\nminor = 8\nbuild = 3\n"}
            out = io.StringIO()
            with mock.patch.object(gen, "fetch_text", side_effect=fixture_fetch(mapping, props)):
                with contextlib.redirect_stdout(out):
                    code = gen.check_refs(["fork/repo@abcdef123"], table, gen.bandwidth_choices())
            self.assertEqual(code, 0)
            self.assertIn("fork/repo@abcdef123 OK", out.getvalue())
            with mock.patch.object(gen, "fetch_text", side_effect=fixture_fetch(mapping, {"abcdef123": "major = 2\n"})):
                with self.assertRaises(gen.SlotParseError) as ctx:
                    gen.check_refs(["fork/repo@abcdef123"], table, gen.bandwidth_choices())
            self.assertIn("version.properties", str(ctx.exception))

    def test_version_from_ref_variants(self):
        self.assertEqual(gen.version_from_ref("v2.8.302"), (2, 8, 302))
        self.assertEqual(gen.version_from_ref("rc-v2.8.201-003"), (2, 8, 201))
        self.assertIsNone(gen.version_from_ref("deadbeef"))


class GeneratorErrorTests(unittest.TestCase):
    def _radio(self, tag="v2.8.3.65961e2"):
        return fixture_text(tag, gen.RADIO_PATH)

    def _mesh(self, tag="v2.8.3.65961e2"):
        return fixture_text(tag, gen.MESH_RADIO_PATH)

    def test_gen_unparseable_region_fails_loudly(self):
        base_radio = self._radio()
        cases = [
            base_radio.replace('RDEF(US, 902.0f, 928.0f, 100, 30, false, false, PROFILE_STD, PRESET(LONG_FAST), 0)', 'RDEF(US, 902.0f, 928.0f, 100, 30, false, false, PROFILE_STD, PRESET(LONG_FAST))', 1),
            base_radio.replace("902.0f", "nine", 1),
            base_radio.replace("false, false, PROFILE_STD", "false, maybe, PROFILE_STD", 1),
            base_radio.replace("PROFILE_STD, PRESET(LONG_FAST), 0)", "PROFILE_NOPE, PRESET(LONG_FAST), 0)", 1),
            base_radio.replace("#define RDEF", "#define NDEF", 1),
            base_radio.replace("override_slot)                                                                                                      \\", "override_slot, extra)                                                                                                      \\", 1),
            base_radio.replace("    RDEF(US, 902.0f, 928.0f, 100, 30, false, false, PROFILE_STD, PRESET(LONG_FAST), 0),\n", "    RDEF(US, 902.0f, 928.0f, 100, 30, false, false, PROFILE_STD, PRESET(LONG_FAST), 0\n", 1),
            base_radio.replace("const RegionProfile PROFILE_STD = {PRESETS_STD, 0, 0, true, false, 0, 1, 1};", "const RegionProfile PROFILE_STD = {PRESETS_STD};", 1),
        ]
        for index, radio in enumerate(cases):
            with self.subTest(index=index):
                with self.assertRaises(gen.SlotParseError) as ctx:
                    gen.build_table(radio, self._mesh(), (2, 8, 3), gen.bandwidth_choices(), "v2.8.3")
                self.assertIn("v2.8.3", str(ctx.exception))
        # Unknown RDEF layout.
        unknown = base_radio.replace(
            "#define RDEF(name, freq_start, freq_end, duty_cycle, power_limit, frequency_switching, wide_lora, profile_ptr, default_preset,",
            "#define RDEF(name, freq_start, freq_end, duty_cycle, power_limit, frequency_switching, wide_lora, other, default_preset,",
            1,
        )
        with self.assertRaises(gen.SlotParseError) as ctx:
            gen.build_table(unknown, self._mesh(), (2, 8, 3), gen.bandwidth_choices(), "v2.8.3")
        self.assertIn("unknown RDEF", str(ctx.exception))
        # No RDEF definition at all.
        with self.assertRaises(gen.SlotParseError):
            gen.build_table("const int x = 1;\n", self._mesh(), (2, 8, 3), gen.bandwidth_choices(), "v2.8.3")
        # main exits 2 and prints one line on parse failure.
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(gen, "fetch_text", side_effect=fixture_fetch({}, {})), mock.patch.object(
                gen, "bandwidth_choices", return_value=[31, 62, 125, 250, 500]
            ), mock.patch.object(gen, "compute_for_ref", side_effect=gen.SlotParseError("bad region")):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    code = gen.main(["--write", "v2.8.3.65961e2", "--out", str(Path(tmp) / "x.json")])
        self.assertEqual(code, 2)
        self.assertEqual(err.getvalue().strip().splitlines(), ["bad region"])

    def test_preset_parse_errors(self):
        radio = self._radio()
        mesh = self._mesh()
        # No preset function at all.
        with self.assertRaises(gen.SlotParseError):
            gen.build_table(radio, "#pragma once\n", (2, 8, 3), gen.bandwidth_choices(), "x")
        # Header function with no case/default.
        no_cases = mesh.replace("switch (preset) {", "switch (preset) {} if (false) {", 1)
        no_cases = no_cases[: no_cases.index("case PRESET(SHORT_TURBO)")] + "\n}\n"
        with self.assertRaises(gen.SlotParseError):
            gen.build_table(radio, no_cases, (2, 8, 3), gen.bandwidth_choices(), "x")
        # Header case without bandwidth assignment.
        missing_bw = mesh.replace("bwKHz = wideLora ? 1625.0f : 500.0f;", "bwKHz = 0;", 1).replace(
            "bwKHz = 0;", "cr = 5;", 1
        )
        with self.assertRaises(gen.SlotParseError):
            gen.build_table(radio, missing_bw, (2, 8, 3), gen.bandwidth_choices(), "x")
        # Unknown case token.
        bad_case = mesh.replace("case PRESET(SHORT_TURBO):", "case mystery:", 1)
        bad_case = bad_case.replace("bwKHz = wideLora ? 1625.0f : 500.0f;", "bwKHz = 500.0f;", 1)
        with self.assertRaises(gen.SlotParseError):
            gen.build_table(radio, bad_case, (2, 8, 3), gen.bandwidth_choices(), "x")
        # Unterminated brace body.
        truncated = mesh[: mesh.index("modemPresetToParams")]
        truncated += "static inline void modemPresetToParams(int p, bool w) {\ncase PRESET(X): bwKHz = 1;\n"
        with self.assertRaises(gen.SlotParseError):
            gen.build_table(radio, truncated, (2, 8, 3), gen.bandwidth_choices(), "x")
        # Explicit LONG_FAST case (both with and without a default branch) and old plain assignment.
        explicit = mesh.replace("default: // LONG_FAST (or illegal)", "case PRESET(LONG_FAST):", 1)
        table = gen.build_table(radio, explicit, (2, 8, 3), gen.bandwidth_choices(), "x")
        self.assertEqual(table["US"]["LONG_FAST"], 104)
        no_default = mesh[: mesh.index("default: // LONG_FAST (or illegal)")] + "}\n"
        no_default = no_default[: no_default.rindex("case PRESET")] + "case PRESET(LONG_FAST):\n        bwKHz = 250;\n        cr = 5;\n        sf = 11;\n        break;\n    }\n}\n"
        table = gen.build_table(radio, no_default, (2, 8, 3), gen.bandwidth_choices(), "x")
        self.assertEqual(table["US"]["LONG_FAST"], 104)
        # Old inline: missing function, missing case bandwidth, plain assignment, unknown case, no cases.
        old_radio = self._radio("v2.6.4.b89355f")
        old_mesh = self._mesh("v2.6.4.b89355f")
        with self.assertRaises(gen.SlotParseError):
            gen.build_table(old_radio.replace("applyModemConfig", "otherFunc"), old_mesh, (2, 6, 4), gen.bandwidth_choices(), "x")
        no_bw = old_radio.replace("bw = (myRegion->wideLora) ? 1625.0 : 500;", "cr = 5;", 1)
        with self.assertRaises(gen.SlotParseError):
            gen.build_table(no_bw, old_mesh, (2, 6, 4), gen.bandwidth_choices(), "x")
        plain_old = old_radio.replace("bw = (myRegion->wideLora) ? 1625.0 : 500;", "bw = 500;", 1)
        table = gen.build_table(plain_old, old_mesh, (2, 6, 4), gen.bandwidth_choices(), "x")
        self.assertEqual(table["US"]["SHORT_TURBO"], 52)
        bad_old_case = old_radio.replace("case meshtastic_Config_LoRaConfig_ModemPreset_SHORT_TURBO:", "case weird:", 1)
        bad_old_case = bad_old_case.replace("bw = (myRegion->wideLora) ? 1625.0 : 500;", "bw = 500;", 1)
        with self.assertRaises(gen.SlotParseError):
            gen.build_table(bad_old_case, old_mesh, (2, 6, 4), gen.bandwidth_choices(), "x")
        no_cases_old = old_radio[: old_radio.index("void RadioInterface::applyModemConfig()")] + "void RadioInterface::applyModemConfig() {\n}\n"
        with self.assertRaises(gen.SlotParseError):
            gen.build_table(no_cases_old, old_mesh, (2, 6, 4), gen.bandwidth_choices(), "x")
        # Explicit LONG_FAST plus default in old body.
        old_explicit = old_radio.replace(
            "default: // Config_LoRaConfig_ModemPreset_LONG_FAST is default. Gracefully use this is preset is something illegal.",
            "case meshtastic_Config_LoRaConfig_ModemPreset_LONG_FAST:\n                bw = 250;",
            1,
        )
        table = gen.build_table(old_explicit, old_mesh, (2, 6, 4), gen.bandwidth_choices(), "x")
        self.assertEqual(table["US"]["LONG_FAST"], 104)

    def test_custom_bandwidth_parse_errors(self):
        radio = self._radio()
        mesh = self._mesh()
        # New header function without fallback for an unmapped choice (125).
        no_fallback = mesh.replace("return (float)bwCode;\n", "", 1)
        with self.assertRaises(gen.SlotParseError) as ctx:
            gen.build_table(radio, no_fallback, (2, 8, 3), gen.bandwidth_choices(), "x")
        self.assertIn("no fallback", str(ctx.exception))
        # New header without fallback but all choices mapped succeeds.
        all_mapped = no_fallback.replace(
            "if (bwCode == 1600)\n        return 1625.0f;",
            "if (bwCode == 1600)\n        return 1625.0f;\n    if (bwCode == 125)\n        return 125.0f;\n    if (bwCode == 250)\n        return 250.0f;\n    if (bwCode == 500)\n        return 500.0f;",
            1,
        )
        table = gen.build_table(radio, all_mapped, (2, 8, 3), gen.bandwidth_choices(), "x")
        self.assertEqual(table["US"]["bw125"], 208)
        # Old inline without any if(bw == ...) pair.
        old_radio = self._radio("v2.6.4.b89355f")
        old_mesh = self._mesh("v2.6.4.b89355f")
        no_pairs = old_radio.replace("if (bw == 31)", "if (false)", 1).replace("if (bw == 62)", "if (false)", 1).replace(
            "if (bw == 200)", "if (false)", 1
        ).replace("if (bw == 400)", "if (false)", 1).replace("if (bw == 800)", "if (false)", 1).replace(
            "if (bw == 1600)", "if (false)", 1
        )
        with self.assertRaises(gen.SlotParseError):
            gen.build_table(no_pairs, old_mesh, (2, 6, 4), gen.bandwidth_choices(), "x")
        # Non-numeric profile spacing.
        bad_profile = radio.replace("PROFILE_LITE = {PRESETS_LITE, 0.4, 0.0375f", "PROFILE_LITE = {PRESETS_LITE, nope, 0.0375f", 1)
        with self.assertRaises(gen.SlotParseError):
            gen.build_table(bad_profile, mesh, (2, 8, 3), gen.bandwidth_choices(), "x")

    def test_span_smaller_than_width_is_zero_both_formulas(self):
        self.assertEqual(gen.slot_count(869.4, 869.65, 0.0, 0.0, 500.0, new_formula=True), 0)
        self.assertEqual(gen.slot_count(869.4, 869.65, 0.0, 0.0, 500.0, new_formula=False), 0)
        self.assertEqual(gen.slot_count(902.0, 928.0, 0.0, 0.0, 500.0, new_formula=False), 52)

    def test_fetch_text_uses_urlopen_and_decodes_utf8(self):
        seen = {}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return "hola".encode("utf-8")

        def fake_urlopen(url, timeout=None):
            seen["url"] = url
            seen["timeout"] = timeout
            return Response()

        with mock.patch.object(gen.urllib.request, "urlopen", side_effect=fake_urlopen):
            text = gen.fetch_text("owner/repo", "v1", "path/file.cpp")
        self.assertEqual(text, "hola")
        self.assertEqual(seen["url"], "https://raw.githubusercontent.com/owner/repo/v1/path/file.cpp")
        self.assertEqual(seen["timeout"], 60)

    def test_main_write_success_and_parse_error_exit_2(self):
        tags = ["v2.8.3.65961e2"]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "slots.json"
            with mock.patch.object(gen, "fetch_text", side_effect=fixture_fetch()):
                self.assertEqual(gen.main(["--write", *tags, "--out", str(out)]), 0)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["generatedBy"].split()[-1], tags[0])
            with mock.patch.object(gen, "fetch_text", side_effect=fixture_fetch()), mock.patch.object(
                gen, "compute_for_ref", side_effect=gen.SlotParseError("bad parse")
            ):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    self.assertEqual(gen.main(["--write", *tags, "--out", str(out)]), 2)
            self.assertEqual(err.getvalue().strip(), "bad parse")

    def test_main_help_and_check_mode(self):
        with mock.patch.object(sys, "argv", ["gen_lora_slots.py", "--help"]):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as ctx:
                runpy.run_path(str(ROOT / "scripts" / "gen_lora_slots.py"), run_name="__main__")
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("--write", out.getvalue())
        # main --check clean path.
        tag = "v2.8.3.65961e2"
        slots = table_for(tag)
        with tempfile.TemporaryDirectory() as tmp:
            table = Path(tmp) / "table.json"
            table.write_text(
                json.dumps({"entries": [{"sinceFirmwareVersion": "2.6.4", "slots": slots}]}),
                encoding="utf-8",
            )
            with mock.patch.object(gen, "fetch_text", side_effect=fixture_fetch()):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = gen.main(["--check", f"meshtastic/firmware@{tag}", "--table", str(table)])
            self.assertEqual(code, 0)
            self.assertIn(" OK ", out.getvalue())


if __name__ == "__main__":
    unittest.main()
