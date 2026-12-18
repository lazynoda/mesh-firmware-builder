from __future__ import annotations

import json
import logging
import re
import struct
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Any

from .code_options import load_build_options
from .lora_slots import load_lora_slots, slot_max
from .jsonc import (
    CHANNEL_KEY_RE,
    ENUM_KEYS,
    FLOAT_RANGE_KEYS,
    KEY_RE,
    MAX_INT_DIGITS,
    PLAIN_DECIMAL_RE,
    PLAIN_INT_RE,
    SIGNED_INT_RANGE_KEYS,
    JsoncValidationError,
    byte_array_length,
    extract_userpref_keys,
    validate_userpref_value,
)


LOGGER = logging.getLogger(__name__)
_LOGGED_PROFILE_ISSUES: set[tuple[str, str]] = set()

PROFILE_ID_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_PROFILE_ID_LEN = 40
MAX_PROFILE_NAME_LEN = 40
MAX_PROFILE_TAGS = 10
MAX_PROFILE_TAG_LEN = 30
MAX_ICON_BYTES = 16 * 1024
MAX_ICON_WIDTH = 96
MAX_ICON_HEIGHT = 64
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
REQUIRED_PROFILE_FIELDS = frozenset({"name", "tags", "config"})
CHANNEL_PSK_RE = re.compile(r"^USERPREFS_CHANNEL_[0-7]_PSK$")
ADMIN_KEY_RE = re.compile(r"^USERPREFS_USE_ADMIN_KEY_[0-2]$")


@dataclass(frozen=True)
class ProfileIssue:
    file: str
    key: str | None
    reason: str

    def format(self) -> str:
        if self.key:
            return f"{self.file}: {self.key}: {self.reason}"
        return f"{self.file}: {self.reason}"


def is_valid_profile_id(profile_id: str) -> bool:
    return len(profile_id) <= MAX_PROFILE_ID_LEN and bool(PROFILE_ID_RE.fullmatch(profile_id))


def always_written_keys(root_dir: Path) -> set[str]:
    """Derive the keys the builder page always writes into the preview."""
    app_js = (root_dir / "static" / "app.js").read_text(encoding="utf-8")
    start = app_js.index("function buildPrefs() {")
    end = app_js.index("\n}\n", start)
    build_prefs = app_js[start:end]

    keys = set(re.findall(r'^  setPref\(prefs,\s*"(USERPREFS_[A-Z0-9_]+)",', build_prefs, re.MULTILINE))
    for suffix in re.findall(
        r"^    setPref\(prefs,\s*`USERPREFS_CHANNEL_\$\{index\}_([A-Z0-9_]+)`,",
        build_prefs,
        re.MULTILINE,
    ):
        keys.add(f"USERPREFS_CHANNEL_0_{suffix}")

    import_js = (root_dir / "static" / "prefs-import.js").read_text(encoding="utf-8")
    for table in re.findall(
        r"const IMPORT_(?:SELECT|BOOL|ALWAYS_TEXT)_FIELDS\s*=\s*\[(.*?)\];",
        import_js,
        re.DOTALL,
    ):
        keys.update(re.findall(r'"(USERPREFS_[A-Z0-9_]+)"', table))

    ok_spec = load_build_options(root_dir)["okToMqtt"]
    keys.add(str(ok_spec["macro"]))
    keys.add(str(ok_spec["nativeMacro"]))
    return keys


def validate_icon_bytes(data: bytes) -> str | None:
    if len(data) > MAX_ICON_BYTES:
        return f"icon exceeds {MAX_ICON_BYTES} bytes"
    if len(data) < 33 or data[:8] != PNG_SIGNATURE:
        return "icon is not a valid PNG"
    ihdr_len, chunk_type = struct.unpack(">I4s", data[8:16])
    if chunk_type != b"IHDR" or ihdr_len != 13:
        return "PNG missing valid IHDR chunk"
    width, height = struct.unpack(">II", data[16:24])
    if not (1 <= width <= MAX_ICON_WIDTH and 1 <= height <= MAX_ICON_HEIGHT):
        return f"icon dimensions {width}x{height} must fit within 96x64 (width 1-96, height 1-64)"
    return None


def template_keys_from_dir(templates_dir: Path) -> set[str]:
    if not templates_dir.is_dir():
        return set()
    keys: set[str] = set()
    for path in sorted(templates_dir.glob("*.jsonc")):
        keys.update(extract_userpref_keys(path.read_text(encoding="utf-8")))
    return keys


def _code_option_specs(build_options: dict[str, Any]) -> dict[str, dict[str, Any]]:
    ok_spec = build_options["okToMqtt"]
    custom = build_options["customLora"]
    specs: dict[str, dict[str, Any]] = {
        str(ok_spec["macro"]): {"kind": "bool"},
        str(ok_spec["nativeMacro"]): {"kind": "bool"},
        str(custom["usePresetMacro"]): {"kind": "false_only"},
    }
    for field in custom["fields"].values():
        specs[str(field["macro"])] = dict(field)
    return specs


def _validate_code_option_value(value: str, spec: dict[str, Any]) -> str | None:
    kind = spec.get("kind")
    if kind == "bool":
        return None if value in ("true", "false") else "must be 'true' or 'false'"
    if kind == "false_only":
        return None if value == "false" else "must be 'false'"
    if spec.get("type") == "float":
        if not PLAIN_DECIMAL_RE.fullmatch(value):
            return f"must be a decimal number between {spec['min']} and {spec['max']}"
        if len(value.split(".", 1)[0].lstrip("-")) > MAX_INT_DIGITS:
            return "invalid value"
        num_f = float(value)
        if not (spec["min"] <= num_f <= spec["max"]):
            return f"must be between {spec['min']} and {spec['max']}"
        return None
    if not (value.isascii() and PLAIN_INT_RE.fullmatch(value)):
        return "must be an integer"
    if len(value.lstrip("-")) > MAX_INT_DIGITS:
        return "invalid value"
    num_i = int(value)
    if "choices" in spec:
        return None if num_i in spec["choices"] else f"must be one of {spec['choices']}"
    if not (spec["min"] <= num_i <= spec["max"]):
        return f"must be between {spec['min']} and {spec['max']}"
    return None


def _validate_pref_value(key: str, value: str, macro_specs: dict[str, dict[str, Any]]) -> str | None:
    if len(value) > 8192:
        return "value exceeds 8192 characters"
    if key in macro_specs:
        return _validate_code_option_value(value, macro_specs[key])
    check_val = value.strip(" \t") if key in (FLOAT_RANGE_KEYS | SIGNED_INT_RANGE_KEYS) else value
    if key in ENUM_KEYS and check_val not in ENUM_KEYS[key][0]:
        return ENUM_KEYS[key][1]
    try:
        validate_userpref_value(key, check_val, max_channels=8)
    except JsoncValidationError as exc:
        return str(exc)
    if CHANNEL_PSK_RE.fullmatch(key):
        psk_len = byte_array_length(value)
        if psk_len is None or psk_len > 32:
            return "must be a byte array of at most 32 bytes"
    if ADMIN_KEY_RE.fullmatch(key) and byte_array_length(value) != 32:
        return "must be a 32-byte array"
    return None


def _check_profile_slot(
    file_name: str,
    cfg: dict[str, Any],
    slot_table: dict[str, Any] | None,
    issues: list[ProfileIssue],
) -> None:
    if slot_table is None:
        return
    if "USERPREFS_LORACONFIG_CHANNEL_NUM" not in cfg:
        return
    if cfg.get("USERPREFS_LORACONFIG_USE_PRESET") == "false":
        return
    region_value = cfg.get("USERPREFS_CONFIG_LORA_REGION")
    if not isinstance(region_value, str):
        return
    value = cfg["USERPREFS_LORACONFIG_CHANNEL_NUM"]
    if not isinstance(value, str):
        return
    region = region_value.rsplit("_RegionCode_", 1)[-1]
    preset = "LONG_FAST"
    preset_value = cfg.get("USERPREFS_LORACONFIG_MODEM_PRESET")
    if isinstance(preset_value, str) and preset_value:
        preset = preset_value.rsplit("_ModemPreset_", 1)[-1]
    version = slot_table["entries"][-1]["sinceFirmwareVersion"]
    max_slot = slot_max(slot_table, version, region, preset)
    if max_slot is None:
        return
    valid = re.fullmatch(r"[0-9]+", value) is not None and 0 <= int(value) <= max_slot
    if not valid:
        issues.append(
            ProfileIssue(
                file_name,
                "USERPREFS_LORACONFIG_CHANNEL_NUM",
                f"must be between 0 and {max_slot} for {region} + {preset}",
            )
        )


def _validate_single_profile(
    stem: str,
    json_path: Path,
    icon_path: Path,
    *,
    duplicate_lowers: set[str],
    always_written: set[str],
    macro_specs: dict[str, dict[str, Any]],
    allowed_keys: set[str] | None,
    slot_table: dict[str, Any] | None,
) -> tuple[list[ProfileIssue], dict[str, Any] | None]:
    issues: list[ProfileIssue] = []
    file_name = json_path.name

    if stem.lower() in duplicate_lowers:
        issues.append(ProfileIssue(file_name, None, "duplicate profile id (case-insensitive)"))
    if not is_valid_profile_id(stem):
        issues.append(ProfileIssue(file_name, None, "invalid profile id"))

    if not icon_path.is_file():
        issues.append(ProfileIssue(icon_path.name, None, "missing icon file"))
    else:
        try:
            icon_data = icon_path.read_bytes()
        except OSError:
            issues.append(ProfileIssue(icon_path.name, None, "unreadable file"))
        else:
            icon_error = validate_icon_bytes(icon_data)
            if icon_error is not None:
                issues.append(ProfileIssue(icon_path.name, None, icon_error))

    try:
        raw = json.loads(json_path.read_text(encoding="utf-8"))
    except OSError:
        issues.append(ProfileIssue(file_name, None, "unreadable file"))
        return issues, None
    except Exception:
        issues.append(ProfileIssue(file_name, None, "invalid JSON"))
        return issues, None

    if not isinstance(raw, dict):
        issues.append(ProfileIssue(file_name, None, "profile JSON must be an object"))
        return issues, None

    for missing in sorted(REQUIRED_PROFILE_FIELDS - set(raw)):
        issues.append(ProfileIssue(file_name, None, f"missing required field '{missing}'"))
    for unknown in sorted(set(raw) - REQUIRED_PROFILE_FIELDS):
        issues.append(ProfileIssue(file_name, None, f"unknown field '{unknown}'"))

    if "name" in raw:
        name = raw["name"]
        if not isinstance(name, str) or not name.strip() or len(name) > MAX_PROFILE_NAME_LEN:
            issues.append(ProfileIssue(file_name, None, "field 'name' must be a non-blank string of 1-40 characters"))

    if "tags" in raw:
        tags = raw["tags"]
        if (
            not isinstance(tags, list)
            or not (1 <= len(tags) <= MAX_PROFILE_TAGS)
            or any(not isinstance(tag, str) or not tag.strip() or len(tag) > MAX_PROFILE_TAG_LEN for tag in tags)
        ):
            issues.append(
                ProfileIssue(file_name, None, "field 'tags' must be 1-10 non-blank strings of at most 30 characters")
            )

    if "config" in raw:
        cfg = raw["config"]
        if not isinstance(cfg, dict) or not cfg:
            issues.append(ProfileIssue(file_name, None, "field 'config' must be a non-empty object"))
        else:
            for key, value in cfg.items():
                if not key.startswith("USERPREFS_") or not KEY_RE.fullmatch(key):
                    issues.append(ProfileIssue(file_name, key, "key must start with USERPREFS_"))
                    continue
                if allowed_keys is not None:
                    channel_ok = "USERPREFS_CHANNELS_TO_WRITE" in allowed_keys and bool(CHANNEL_KEY_RE.fullmatch(key))
                    if key not in allowed_keys and not channel_ok:
                        issues.append(
                            ProfileIssue(
                                file_name,
                                key,
                                "key is not in any firmware userPrefs.jsonc template or build_options.json",
                            )
                        )
                        continue
                if value is None:
                    if key in always_written:
                        issues.append(
                            ProfileIssue(file_name, key, "key is always written by the page and cannot be null")
                        )
                elif isinstance(value, str):
                    err = _validate_pref_value(key, value, macro_specs)
                    if err is not None:
                        issues.append(ProfileIssue(file_name, key, err))
                else:
                    issues.append(ProfileIssue(file_name, key, "value must be a string or null"))
            _check_profile_slot(file_name, cfg, slot_table, issues)

    if issues:
        return issues, None
    return [], {
        "id": stem,
        "name": raw["name"],
        "tags": list(raw["tags"]),
        "config": dict(raw["config"]),
        "icon": f"/profiles/{stem}.png",
    }


def _scan_profiles_dir(
    root_dir: Path,
    allowed_keys: set[str] | None,
) -> tuple[list[ProfileIssue], list[dict[str, Any]], list[tuple[str, str]]]:
    profiles_dir = root_dir / "profiles"
    if not profiles_dir.is_dir():
        return [ProfileIssue("profiles", None, "profiles directory not found")], [], []

    macro_specs = _code_option_specs(load_build_options(root_dir))
    full_allowed = (allowed_keys | set(macro_specs)) if allowed_keys is not None else None
    always_written = always_written_keys(root_dir)
    try:
        slot_table = load_lora_slots(root_dir)
    except FileNotFoundError:
        slot_table = None

    issues: list[ProfileIssue] = []
    warnings: list[tuple[str, str]] = []
    json_files: dict[str, Path] = {}
    png_files: dict[str, Path] = {}

    for entry in sorted(profiles_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_file() or entry.suffix not in {".json", ".png"}:
            reason = "unexpected entry in profiles/"
            issues.append(ProfileIssue(entry.name, None, reason))
            warnings.append((entry.name, reason))
        elif entry.suffix == ".json":
            json_files[entry.stem] = entry
        else:
            png_files[entry.stem] = entry

    by_lower: dict[str, list[str]] = {}
    for stem in sorted(set(json_files) | set(png_files)):
        by_lower.setdefault(stem.lower(), []).append(stem)
    duplicate_lowers = {lower for lower, stems in by_lower.items() if len(stems) > 1}

    for stem in sorted(set(png_files) - set(json_files)):
        reason = f"missing {stem}.json"
        issues.append(ProfileIssue(f"{stem}.png", None, reason))
        warnings.append((f"{stem}.png", reason))

    valid_profiles: list[dict[str, Any]] = []
    for stem, json_path in sorted(json_files.items()):
        try:
            profile_issues, profile = _validate_single_profile(
                stem,
                json_path,
                profiles_dir / f"{stem}.png",
                duplicate_lowers=duplicate_lowers,
                always_written=always_written,
                macro_specs=macro_specs,
                allowed_keys=full_allowed,
                slot_table=slot_table,
            )
        except Exception:
            profile_issues, profile = [ProfileIssue(json_path.name, None, "invalid value")], None
        if profile is not None:
            valid_profiles.append(profile)
        else:
            issues.extend(profile_issues)
            first = profile_issues[0]
            reason = f"{first.key}: {first.reason}" if first.key else first.reason
            warnings.append((first.file, reason))

    valid_profiles.sort(key=lambda item: (str(item["name"]).casefold(), str(item["id"])))
    return issues, valid_profiles, warnings


def validate_profiles(root_dir: Path, templates_dir: Path | None = None) -> list[ProfileIssue]:
    tpl_dir = templates_dir if templates_dir is not None else root_dir / "tests" / "fixtures" / "frontend"
    template_keys = template_keys_from_dir(tpl_dir)
    if not template_keys:
        return [ProfileIssue(str(tpl_dir), None, "no userPrefs.jsonc templates found")]
    issues, _profiles, _warnings = _scan_profiles_dir(root_dir, template_keys)
    return issues


def run_validate_profiles(root_dir: Path, templates_dir: Path | None = None) -> int:
    issues = validate_profiles(root_dir, templates_dir=templates_dir)
    for issue in issues:
        print(issue.format())
    return 1 if issues else 0


def add_validate_profiles_subparser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "validate-profiles",
        help="Validate mesh profile JSON files and PNG icons under profiles/.",
    )
    parser.add_argument(
        "--templates",
        default=None,
        help="Directory of userPrefs.jsonc templates (default: tests/fixtures/frontend).",
    )


def cli_validate_profiles(root_dir: Path, templates_arg: str | None) -> None:
    templates_dir = Path(templates_arg) if templates_arg else None
    if run_validate_profiles(root_dir, templates_dir=templates_dir):
        raise SystemExit(1)


def serve_profiles_api(handler: Any, *, send_body: bool = True) -> None:
    if not send_body:
        handler.head_not_allowed()
        return
    handler.json_response({"profiles": load_profiles(handler.config.root_dir)})


def serve_profile_icon(handler: Any, icon_name: str, *, send_body: bool = True) -> None:
    body = load_profile_icon(handler.config.root_dir, icon_name)
    if body is None:
        handler.error_response(HTTPStatus.NOT_FOUND, "Icono de perfil no encontrado.")
        return
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", "image/png")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-cache")
    handler.end_headers()
    if send_body:
        handler.wfile.write(body)


def load_profiles(root_dir: Path, templates_dir: Path | None = None) -> list[dict[str, Any]]:
    default_tpl = root_dir / "tests" / "fixtures" / "frontend"
    tpl_dir = templates_dir if templates_dir is not None else (default_tpl if default_tpl.is_dir() else None)
    allowed_keys = template_keys_from_dir(tpl_dir) if tpl_dir is not None else None
    _issues, profiles, warnings = _scan_profiles_dir(root_dir, allowed_keys)
    for file_name, reason in warnings:
        logged_key = (str((root_dir / "profiles" / file_name).resolve()), reason)
        if logged_key in _LOGGED_PROFILE_ISSUES:
            continue
        _LOGGED_PROFILE_ISSUES.add(logged_key)
        LOGGER.warning("Skipping invalid profile %s: %s", file_name, reason)
    return profiles


def load_profile_icon(root_dir: Path, icon_name: str) -> bytes | None:
    if not icon_name.endswith(".png"):
        return None
    profile_id = icon_name.removesuffix(".png")
    if not is_valid_profile_id(profile_id):
        return None
    if not any(profile["id"] == profile_id for profile in load_profiles(root_dir)):
        return None
    try:
        return (root_dir / "profiles" / f"{profile_id}.png").read_bytes()
    except OSError:
        return None
