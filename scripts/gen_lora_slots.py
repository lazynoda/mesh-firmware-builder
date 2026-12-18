#!/usr/bin/env python3
"""Generate data/lora_slots.json from the firmware's own LoRa tables.

Data file written by `--write`; never edit it by hand. `--check` recomputes a
repository/tag (including forks) and compares it against the checked-in table.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import struct
import sys
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from meshtastic_builder.lora_slots import slot_max  # noqa: E402

REPO = "meshtastic/firmware"
RADIO_PATH = "src/mesh/RadioInterface.cpp"
MESH_RADIO_PATH = "src/mesh/MeshRadio.h"
DEFAULT_OUT = REPO_ROOT / "data" / "lora_slots.json"
DEFAULT_TABLE = REPO_ROOT / "data" / "lora_slots.json"


class SlotParseError(Exception):
    pass


def fetch_text(repo: str, ref: str, path: str) -> str:
    url = f"https://raw.githubusercontent.com/{repo}/{ref}/{path}"
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read().decode("utf-8")


def f32(value: float) -> float:
    return struct.unpack("f", struct.pack("f", value))[0]


def version_from_ref(ref: str) -> tuple[int, int, int] | None:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", ref)
    if match is None:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def version_text(version: tuple[int, int, int]) -> str:
    return f"{version[0]}.{version[1]}.{version[2]}"


def bandwidth_choices() -> list[int]:
    path = REPO_ROOT / "data" / "build_options.json"
    options = json.loads(path.read_text(encoding="utf-8"))
    return [int(value) for value in options["customLora"]["fields"]["bandwidthKhz"]["choices"]]


def split_top_level(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(text):
        if char in "({[":
            depth += 1
        elif char in ")}]":
            depth -= 1
        elif char == sep and depth == 0:
            parts.append(text[start:index].strip())
            start = index + 1
    parts.append(text[start:].strip())
    return parts


def _without_rdef_define(text: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if re.match(r"\s*#define\s+RDEF\b", line):
            while line.rstrip().endswith("\\"):
                index += 1
                line = lines[index]
        else:
            out.append(line)
        index += 1
    return "\n".join(out)


def _parse_float(token: str, label: str, offending: str) -> float:
    text = token.strip()
    if text.endswith(("f", "F")):
        text = text[:-1]
    try:
        return f32(float(text))
    except ValueError as exc:
        raise SlotParseError(f"{label}: non-numeric value {token.strip()!r} in {offending.strip()}") from exc


def _parse_bool(token: str, label: str, offending: str) -> bool:
    text = token.strip()
    if text == "true":
        return True
    if text == "false":
        return False
    raise SlotParseError(f"{label}: non-boolean value {token.strip()!r} in {offending.strip()}")


def _extract_brace_body(text: str, open_index: int) -> str:
    depth = 0
    for index in range(open_index, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[open_index + 1 : index]
    raise SlotParseError("unterminated code block")


def _parse_regions(
    radio_text: str,
    version: tuple[int, int, int],
    label: str,
) -> tuple[list[dict[str, Any]], bool]:
    define = re.search(r"#define\s+RDEF\s*\(([^)]*)\)", radio_text, re.DOTALL)
    if define is None:
        raise SlotParseError(f"{label}: no RDEF macro definition")
    params_text = re.sub(r"\\\r?\n", " ", define.group(1))
    params = [part.strip() for part in params_text.split(",")]
    if "profile_ptr" in params:
        layout = "new"
    elif "spacing" in params:
        layout = "old"
    else:
        raise SlotParseError(f"{label}: unknown RDEF parameter layout: {define.group(0).strip()}")
    expected = 10 if layout == "new" else 9
    if len(params) != expected:
        raise SlotParseError(f"{label}: RDEF macro has {len(params)} parameters, expected {expected}")

    profiles: dict[str, tuple[float, float]] = {}
    if layout == "new":
        for match in re.finditer(r"const\s+RegionProfile\s+(\w+)\s*=\s*\{([^}]*)\}\s*;", radio_text):
            fields = split_top_level(match.group(2), ",")
            if len(fields) < 3:
                raise SlotParseError(f"{label}: bad RegionProfile definition {match.group(0).strip()}")
            profiles[match.group(1)] = (
                _parse_float(fields[1], label, match.group(0)),
                _parse_float(fields[2], label, match.group(0)),
            )

    body = _without_rdef_define(radio_text)
    regions: list[dict[str, Any]] = []
    call_re = re.compile(r"\bRDEF\s*\(")
    position = 0
    while True:
        match = call_re.search(body, position)
        if match is None:
            break
        depth = 1
        index = match.end()
        while depth:
            if index >= len(body):
                raise SlotParseError(f"{label}: unterminated RDEF call: {body[match.start():].strip()}")
            if body[index] == "(":
                depth += 1
            elif body[index] == ")":
                depth -= 1
            index += 1
        offending = body[match.start() : index]
        position = index
        args = split_top_level(body[match.end() : index - 1], ",")
        if len(args) != expected:
            raise SlotParseError(f"{label}: RDEF call has {len(args)} arguments, expected {expected}: {offending.strip()}")
        name = args[0]
        if name == "UNSET":
            continue
        freq_start = _parse_float(args[1], label, offending)
        freq_end = _parse_float(args[2], label, offending)
        if layout == "old":
            spacing = _parse_float(args[4], label, offending)
            padding = 0.0
            wide_lora = _parse_bool(args[8], label, offending)
        else:
            profile_name = args[7]
            if profile_name not in profiles:
                raise SlotParseError(f"{label}: unknown region profile {profile_name!r} in {offending.strip()}")
            spacing, padding = profiles[profile_name]
            wide_lora = _parse_bool(args[6], label, offending)
        regions.append(
            {
                "name": name,
                "freq_start": freq_start,
                "freq_end": freq_end,
                "spacing": spacing,
                "padding": padding,
                "wide_lora": wide_lora,
            }
        )
    return regions, layout == "new"


def _preset_name(token: str, label: str, offending: str) -> str:
    stripped = token.strip()
    macro = re.fullmatch(r"PRESET\s*\(\s*([A-Z0-9_]+)\s*\)", stripped)
    if macro is not None:
        return macro.group(1)
    enum = re.search(r"ModemPreset_([A-Z0-9_]+)$", stripped)
    if enum is not None:
        return enum.group(1)
    raise SlotParseError(f"{label}: cannot parse preset case {stripped!r}: {offending.strip()}")


def _branch_bandwidth(segment: str, label: str, offending: str, *, header_style: bool) -> tuple[float, float]:
    if header_style:
        ternary = re.search(
            r"bwKHz\s*=\s*wideLora\s*\?\s*([0-9]+(?:\.[0-9]+)?)f?\s*:\s*([0-9]+(?:\.[0-9]+)?)f?\s*;",
            segment,
        )
        if ternary is not None:
            return (
                _parse_float(ternary.group(2), label, offending),
                _parse_float(ternary.group(1), label, offending),
            )
        plain = re.search(r"bwKHz\s*=\s*([0-9]+(?:\.[0-9]+)?)f?\s*;", segment)
        if plain is not None:
            value = _parse_float(plain.group(1), label, offending)
            return value, value
        raise SlotParseError(f"{label}: preset case without a bandwidth assignment: {offending.strip()}")
    ternary = re.search(
        r"bw\s*=\s*(?:\(\s*myRegion->wideLora\s*\)|myRegion->wideLora)\s*\?\s*"
        r"([0-9]+(?:\.[0-9]+)?)f?\s*:\s*([0-9]+(?:\.[0-9]+)?)f?\s*;",
        segment,
    )
    if ternary is not None:
        return (
            _parse_float(ternary.group(2), label, offending),
            _parse_float(ternary.group(1), label, offending),
        )
    plain = re.search(r"\bbw\s*=\s*([0-9]+(?:\.[0-9]+)?)f?\s*;", segment)
    if plain is not None:
        value = _parse_float(plain.group(1), label, offending)
        return value, value
    raise SlotParseError(f"{label}: preset case without a bandwidth assignment: {offending.strip()}")


def _parse_presets_from_body(body: str, label: str, *, header_style: bool) -> dict[str, tuple[float, float]]:
    headers = list(re.finditer(r"\b(case\s+[^:]+:|default\s*:)", body))
    if not headers:
        raise SlotParseError(f"{label}: no modem preset found")
    presets: dict[str, tuple[float, float]] = {}
    default_bw: tuple[float, float] | None = None
    for index, header in enumerate(headers):
        end = headers[index + 1].start() if index + 1 < len(headers) else len(body)
        segment = body[header.end() : end]
        text = header.group(1).strip()
        bandwidth = _branch_bandwidth(segment, label, header.group(0) + segment, header_style=header_style)
        if text.startswith("default"):
            default_bw = bandwidth
        else:
            case_token = text[len("case") : -1].strip()
            presets[_preset_name(case_token, label, header.group(0) + segment)] = bandwidth
    if "LONG_FAST" not in presets and default_bw is not None:
        presets["LONG_FAST"] = default_bw
    return presets


def _parse_presets(
    radio_text: str,
    mesh_text: str,
    label: str,
) -> dict[str, tuple[float, float]]:
    header_fn = re.search(r"\bmodemPresetToParams\s*\([^)]*\)\s*\{", mesh_text)
    if header_fn is not None:
        open_index = header_fn.end() - 1
        body = _extract_brace_body(mesh_text, open_index)
        return _parse_presets_from_body(body, label, header_style=True)
    radio_fn = re.search(r"\bapplyModemConfig\s*\([^)]*\)\s*\{", radio_text)
    if radio_fn is None:
        raise SlotParseError(f"{label}: no modem preset function found")
    body = _extract_brace_body(radio_text, radio_fn.end() - 1)
    return _parse_presets_from_body(body, label, header_style=False)


def _parse_custom_bandwidths(
    radio_text: str,
    mesh_text: str,
    choices: list[int],
    label: str,
) -> dict[str, float]:
    result: dict[str, float] = {}
    header_fn = re.search(r"\bbwCodeToKHz\s*\(\s*uint16_t\s+\w+\s*\)\s*\{", mesh_text)
    if header_fn is not None:
        body = _extract_brace_body(mesh_text, header_fn.end() - 1)
        mapping = {
            int(code): _parse_float(value, label, f"{code} {value}")
            for code, value in re.findall(
                r"if\s*\(\s*\w+\s*==\s*(\d+)\s*\)\s*return\s+([0-9]+(?:\.[0-9]+)?)f?\s*;",
                body,
            )
        }
        has_fallback = re.search(r"return\s*\(\s*float\s*\)\s*\w+\s*;", body) is not None
        for code in choices:
            if code in mapping:
                result[f"bw{code}"] = mapping[code]
            else:
                if not has_fallback:
                    raise SlotParseError(f"{label}: bwCodeToKHz has no fallback for code {code}")
                result[f"bw{code}"] = f32(float(code))
        return result
    pairs = re.findall(
        r"if\s*\(\s*bw\s*==\s*(\d+)\s*\)[^;{]*?bw\s*=\s*([0-9]+(?:\.[0-9]+)?)f?\s*;",
        radio_text,
        re.DOTALL,
    )
    if not pairs:
        raise SlotParseError(f"{label}: no custom bandwidth mapping found")
    mapping = {int(code): _parse_float(value, label, code + " " + value) for code, value in pairs}
    for code in choices:
        result[f"bw{code}"] = mapping.get(code, f32(float(code)))
    return result


def slot_count(
    freq_start: float,
    freq_end: float,
    spacing: float,
    padding: float,
    bw_khz: float,
    *,
    new_formula: bool,
) -> int:
    start = f32(freq_start)
    end = f32(freq_end)
    gap = f32(spacing)
    pad = f32(padding)
    bandwidth = f32(bw_khz)
    span = f32(end - start)
    if new_formula:
        edges = f32(gap + f32(pad * f32(2.0)))
        width = f32(edges + f32(bandwidth / f32(1000.0)))
        if span < width:
            return 0
        numerator = f32(span + gap)
        ratio = f32(numerator / width)
        return int(math.floor(f32(ratio + f32(0.5))))
    width = f32(gap + f32(bandwidth / f32(1000.0)))
    if span < width:
        return 0
    ratio = f32(span / width)
    return int(math.floor(ratio))


def build_table(
    radio_text: str,
    mesh_text: str,
    version: tuple[int, int, int],
    choices: list[int],
    label: str,
) -> dict[str, dict[str, int]]:
    regions, new_formula = _parse_regions(radio_text, version, label)
    presets = _parse_presets(radio_text, mesh_text, label)
    custom = _parse_custom_bandwidths(radio_text, mesh_text, choices, label)
    slots: dict[str, dict[str, int]] = {}
    for region in regions:
        region_slots: dict[str, int] = {}
        for preset, (normal_bw, wide_bw) in presets.items():
            bw = wide_bw if region["wide_lora"] else normal_bw
            region_slots[preset] = slot_count(
                region["freq_start"],
                region["freq_end"],
                region["spacing"],
                region["padding"],
                bw,
                new_formula=new_formula,
            )
        for key, bw in custom.items():
            region_slots[key] = slot_count(
                region["freq_start"],
                region["freq_end"],
                region["spacing"],
                region["padding"],
                bw,
                new_formula=new_formula,
            )
        slots[region["name"]] = region_slots
    return slots


def compute_for_ref(
    repo: str,
    ref: str,
    version: tuple[int, int, int],
    choices: list[int],
    label: str,
) -> dict[str, dict[str, int]]:
    radio_text = fetch_text(repo, ref, RADIO_PATH)
    mesh_text = fetch_text(repo, ref, MESH_RADIO_PATH)
    return build_table(radio_text, mesh_text, version, choices, label)


def write_slots(tags: list[str], out_path: Path, choices: list[int]) -> None:
    computed: list[tuple[tuple[int, int, int], int, str, dict[str, dict[str, int]]]] = []
    for order, tag in enumerate(tags):
        version = version_from_ref(tag)
        if version is None:
            raise SlotParseError(f"{tag}: cannot read x.y.z from tag")
        slots = compute_for_ref(REPO, tag, version, choices, tag)
        computed.append((version, order, tag, slots))
    computed.sort(key=lambda item: (item[0], item[1]))
    entries: list[dict[str, Any]] = []
    seen: dict[tuple[int, int, int], dict[str, dict[str, int]]] = {}
    previous: dict[str, dict[str, int]] | None = None
    for version, _order, tag, slots in computed:
        text = version_text(version)
        if version in seen:
            if seen[version] != slots:
                raise SlotParseError(f"{tag}: conflicting slot table for version {text}")
            continue
        seen[version] = slots
        if slots == previous:
            continue
        entries.append({"sinceFirmwareVersion": text, "slots": slots})
        previous = slots
    doc = {
        "generatedBy": "python3 scripts/gen_lora_slots.py --write " + " ".join(tags),
        "entries": entries,
    }
    out_path.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _version_from_properties(text: str, label: str) -> tuple[int, int, int]:
    values: dict[str, int] = {}
    for name, value in re.findall(r"^\s*(major|minor|build)\s*=\s*(\d+)\s*$", text, re.MULTILINE):
        values[name] = int(value)
    if not all(key in values for key in ("major", "minor", "build")):
        raise SlotParseError(f"{label}: version.properties has no major/minor/build")
    return (values["major"], values["minor"], values["build"])


def check_refs(refs: list[str], table_path: Path, choices: list[int]) -> int:
    table = json.loads(table_path.read_text(encoding="utf-8"))
    any_difference = False
    for spec in refs:
        if "@" not in spec:
            raise SlotParseError(f"{spec}: expected REPO@REF")
        repo, ref = spec.split("@", 1)
        version = version_from_ref(ref)
        if version is None:
            properties = fetch_text(repo, ref, "version.properties")
            version = _version_from_properties(properties, spec)
        slots = compute_for_ref(repo, ref, version, choices, spec)
        version_string = version_text(version)
        ref_difference = False
        for region in sorted(slots):
            for key in sorted(slots[region]):
                fork_value = slots[region][key]
                table_value = slot_max(table, version_string, region, key)
                if table_value != fork_value:
                    ref_difference = True
                    any_difference = True
                    shown = "missing" if table_value is None else str(table_value)
                    print(f"{spec} {region} {key} fork={fork_value} table={shown}")
        if not ref_difference:
            print(f"{spec} OK ({len(slots)} regions)")
    return 1 if any_difference else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", nargs="+", metavar="TAG", help="Regenerate data/lora_slots.json from upstream tags.")
    group.add_argument("--check", nargs="+", metavar="REPO@REF", help="Compare forks/tags against the slot table.")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="Output file for --write.")
    parser.add_argument("--table", default=str(DEFAULT_TABLE), help="Slot table file for --check.")
    args = parser.parse_args(argv)
    try:
        choices = bandwidth_choices()
        if args.write:
            write_slots(args.write, Path(args.out), choices)
            return 0
        return check_refs(args.check, Path(args.table), choices)
    except SlotParseError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
