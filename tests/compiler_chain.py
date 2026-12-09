"""What the compiler gets, and what the factory-default LoRa config ends up as.

The ZIP's userPrefs.jsonc is the file the build stages, but the firmware never
reads it: bin/platformio-custom.py turns it into -D flags, SCons runs them
through /bin/sh, and two firmware functions turn the macros into the
factory-default config (first boot and every factory reset):

- NodeDB::installDefaultConfig()
- Channels::initDefaultLoraConfig(), which runs right after it

This module replays that chain on firmware code kept in tests/fixtures/firmware
(those two functions, copied verbatim per firmware commit, plus the
userPrefs -> -D loop of that commit's platformio-custom.py):

1. compiler_argv(): the firmware's own loop + PlatformIO's StringifyMacro +
   SCons' quote_spaces, executed through dash. Returns the argv the compiler
   receives.
2. factory_lora(): applies the patches the worker would stage (git apply, like
   build_firmware.sh) and preprocesses both functions with those flags (g++ -E).
   Returns the last value each LoRa field is assigned in each function.

tests/fixtures/firmware/README.md says how to refresh the fixtures.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "firmware"
SH = shutil.which("dash") or "/bin/sh"
CXX = shutil.which("g++") or shutil.which("c++") or shutil.which("clang++")

FUNCTIONS = {
    "installDefaultConfig": ("src/mesh/NodeDB.cpp", "void NodeDB::installDefaultConfig(", r"config\.lora"),
    "initDefaultLoraConfig": ("src/mesh/Channels.cpp", "void Channels::initDefaultLoraConfig(", r"loraConfig"),
}
LORA_FIELDS = (
    "use_preset",
    "modem_preset",
    "bandwidth",
    "spread_factor",
    "coding_rate",
    "channel_num",
    "override_frequency",
    "config_ok_to_mqtt",
    "region",
    "tx_power",
)


def fixture_index() -> dict:
    return json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))


def fixture_for(firmware_id: str, version: str) -> str:
    """The fixture holding this firmware's code at this x.y.z (exact match)."""
    for name, item in fixture_index().items():
        if item["firmware"] == firmware_id and item["version"].lstrip("v") == version.lstrip("v").split("-")[0]:
            return name
    raise KeyError(f"no firmware fixture for {firmware_id} {version}")


class _Env:
    @staticmethod
    def StringifyMacro(value: str) -> str:  # noqa: N802 - PlatformIO's name
        # platformio/builder/tools/piobuild.py::StringifyMacro (PlatformIO 6.1.19)
        return '\\"%s\\"' % value.replace('"', '\\\\\\"')


def _quote_spaces(arg: str) -> str:
    # SCons/Subst.py::quote_spaces (scons-local 4.8.1)
    if " " in arg or "\t" in arg:
        return '"%s"' % arg
    return arg


def pref_flags(fixture: str, prefs: dict[str, str]) -> list[str]:
    """The -D flags this firmware's platformio-custom.py builds from userPrefs."""
    loop = (FIXTURES / fixture / "platformio-custom-userprefs.py").read_text(encoding="utf-8")
    scope = {"userPrefs": dict(prefs), "pref_flags": [], "env": _Env(), "re": re}
    exec(compile(loop, f"{fixture}/platformio-custom-userprefs.py", "exec"), scope)  # noqa: S102
    return scope["pref_flags"]


def compiler_argv(fixture: str, prefs: dict[str, str]) -> list[str]:
    """The flags as the compiler receives them, after the shell SCons uses."""
    flags = pref_flags(fixture, prefs)
    if not flags:
        return []
    command = "for a in " + " ".join(_quote_spaces(flag) for flag in flags) + "; do printf '%s\\0' \"$a\"; done"
    proc = subprocess.run([SH, "-c", command], capture_output=True, timeout=20)
    if proc.returncode != 0:
        raise AssertionError(f"the shell refused the flags: {proc.stderr.decode(errors='replace')}")
    return [arg.decode("utf-8") for arg in proc.stdout.split(b"\0") if arg]


def defines(argv: list[str]) -> dict[str, str]:
    out = {}
    for arg in argv:
        match = re.fullmatch(r"-D([A-Z0-9_]+)(?:=(.*))?", arg, re.S)
        if match is None:
            raise AssertionError(f"not a -D flag: {arg!r}")
        out[match.group(1)] = match.group(2) if match.group(2) is not None else "1"
    return out


def _body(text: str, signature: str) -> str:
    i = text.index(signature)
    j = text.index("{", i)
    depth = 0
    for k in range(j, len(text)):
        if text[k] == "{":
            depth += 1
        elif text[k] == "}":
            depth -= 1
            if depth == 0:
                return text[j : k + 1]
    raise ValueError(signature)


def factory_lora(fixture: str, argv: list[str], patches: list[Path]) -> dict[str, dict[str, str | None]]:
    """Last value each LoRa field gets in each factory-default function."""
    if CXX is None:
        raise RuntimeError("no C++ compiler on PATH")
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp)
        shutil.copytree(FIXTURES / fixture / "src", tree / "src")
        for patch in patches:
            proc = subprocess.run(["git", "apply", "--verbose", str(patch)], cwd=tree, capture_output=True, text=True)
            if proc.returncode != 0:
                raise AssertionError(f"{patch.name} does not apply to {fixture}: {proc.stderr}")
        result = {}
        for name, (rel, signature, prefix) in FUNCTIONS.items():
            proc = subprocess.run(
                [CXX, "-E", "-P", "-x", "c++", *argv, str(tree / rel)],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode != 0:
                raise AssertionError(f"preprocessing {rel} failed: {proc.stderr}")
            body = _body(proc.stdout, signature)
            values = {}
            for field in LORA_FIELDS:
                found = re.findall(rf"\b{prefix}\s*\.\s*{field}\s*=\s*([^;]+);", body)
                values[field] = found[-1].strip() if found else None
            result[name] = values
        return result


def radio_after_factory_reset(lora: dict[str, dict[str, str | None]]) -> dict[str, str | None]:
    """installDefaultConfig() runs first, initDefaultLoraConfig() overwrites it."""
    merged = dict(lora["installDefaultConfig"])
    for field, value in lora["initDefaultLoraConfig"].items():
        if value is not None:
            merged[field] = value
    return merged
