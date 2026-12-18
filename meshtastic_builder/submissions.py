from __future__ import annotations

import json
import re
from typing import Any

from .code_options import load_build_options, long_name_max_bytes, max_channels, validate_code_options
from .config import Config
from .db import create_build_request, public_build_view
from .board_catalog import get_device_for_build
from .firmware import get_userprefs_template, resolve_supported_version
from .firmwares import VERSIONING_BRANCH, get_firmware
from .jsonc import JsoncValidationError, _parse_int_string, byte_array_length, validate_and_merge_userprefs
from .lora_slots import load_lora_slots, slot_max


OWNER_NAME_KEYS = ("USERPREFS_CONFIG_OWNER_LONG_NAME", "USERPREFS_CONFIG_OWNER_SHORT_NAME")
JENTASTIC_EVENT_CHANNEL_PSK_ERROR = (
    "Blocking positions on the event channel needs a 16- or 32-byte key on channel 0."
)


def block_position_on_event_channel(value: Any) -> bool:
    """Whether Jentastic compiles the event-channel position block, i.e. what
    the firmware sees: on iff the value parses as an integer (as
    `jsonc._parse_int_string` does: an int, or an ASCII digit-only string) and that
    integer is non-zero. So "00", "0", 0, "" and absent are off; "1", 1 and
    "01" are on. `static/app.js` mirrors this rule."""
    try:
        return _parse_int_string(value, "USERPREFS_BLOCK_POSITION_ON_EVENT_CHANNEL") != 0
    except (JsoncValidationError, ValueError):
        return False


def _required_str(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Falta el campo {key}.")
    return value


def _optional_str(payload: dict[str, Any], key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"El campo {key} debe ser texto.")
    return value.strip() or None


def create_build_submission(config: Config, payload: dict[str, Any]) -> dict[str, Any]:
    device_id = _required_str(payload, "deviceId")
    # Absent on clients older than the firmware selector: those meant upstream.
    source = get_firmware(config.root_dir, _optional_str(payload, "firmwareId"))
    firmware_tag = _optional_str(payload, "firmwareTag")
    if source.versioning != VERSIONING_BRANCH and not firmware_tag:
        raise ValueError("Falta el campo firmwareTag.")
    version = resolve_supported_version(config, firmware_tag, firmware_id=source.id)
    # Checked against the boards of this exact commit, so a board the chosen
    # firmware or tag lacks is refused here instead of failing to compile.
    mui = payload.get("mui", False)
    if not isinstance(mui, bool):
        raise ValueError("El campo mui debe ser true o false.")
    hybrid = payload.get("hybrid", False)
    if not isinstance(hybrid, bool):
        raise ValueError("El campo hybrid debe ser true o false.")
    device = get_device_for_build(
        config, source, version["sha"], device_id, mui=mui, hybrid=hybrid, version=version["version"]
    )
    # Version gates (patches, channel count, code options) compare x.y.z, which
    # for a branch comes from its version.properties rather than from a tag.
    gate_version = version["version"]
    prefs_raw = _required_str(payload, "prefsJsonc")
    code_options, code_macros = validate_code_options(
        config.root_dir,
        payload.get("codeOptions"),
        gate_version,
    )
    template_ref = version["sha"] if version["branch"] else version["tag"]
    template = get_userprefs_template(config, version["tag"], firmware_id=source.id, ref=template_ref)
    prefs_jsonc, prefs = validate_and_merge_userprefs(
        prefs_raw,
        template,
        config.max_prefs_bytes,
        extra_keys=code_macros,
        max_channels=max_channels(load_build_options(config.root_dir), gate_version),
    )
    if "USERPREFS_LORACONFIG_CHANNEL_NUM" in prefs and not (code_options and "customLora" in code_options):
        region_value = prefs.get("USERPREFS_CONFIG_LORA_REGION")
        if region_value:
            region = str(region_value).rsplit("_RegionCode_", 1)[-1]
            preset_value = prefs.get("USERPREFS_LORACONFIG_MODEM_PRESET") or "LONG_FAST"
            preset = str(preset_value).rsplit("_ModemPreset_", 1)[-1]
            max_slot = slot_max(load_lora_slots(config.root_dir), gate_version, region, preset)
            if max_slot is not None:
                slot_value = str(prefs["USERPREFS_LORACONFIG_CHANNEL_NUM"])
                if not re.fullmatch(r"[0-9]+", slot_value) or int(slot_value) > max_slot:
                    raise ValueError(
                        f"El slot de frecuencia debe estar entre 0 y {max_slot} para {region} + {preset}."
                    )
    # Every node needs a name of its own. The form used to prefill one and a
    # lot of nodes went out as "Mi nodo Meshtastic"; API clients must send them too.
    for key in OWNER_NAME_KEYS:
        if not str(prefs.get(key) or "").strip():
            raise ValueError("Falta el nombre largo o el nombre corto del nodo.")
    # The firmware cuts a longer name on first boot, and a character cut in half
    # becomes "?" (a 29-byte name ending in emoji came out as "...🏡???").
    max_long = long_name_max_bytes(load_build_options(config.root_dir), gate_version)
    long_bytes = len(str(prefs["USERPREFS_CONFIG_OWNER_LONG_NAME"]).encode("utf-8"))
    if long_bytes > max_long:
        raise ValueError(
            f"El nombre largo ocupa {long_bytes} bytes y esta version de firmware solo guarda {max_long}."
        )
    if (
        source.id == "jentastic"
        and block_position_on_event_channel(prefs.get("USERPREFS_BLOCK_POSITION_ON_EVENT_CHANNEL"))
        and "USERPREFS_CHANNEL_0_PSK" in prefs
    ):
        psk_len = byte_array_length(str(prefs["USERPREFS_CHANNEL_0_PSK"]))
        if psk_len not in (16, 32):
            raise ValueError(JENTASTIC_EVENT_CHANNEL_PSK_ERROR)
    row = create_build_request(
        config,
        device_id=device.id,
        platformio_env=device.platformio_env,
        firmware_tag=version["tag"],
        firmware_sha=version["sha"],
        prefs_jsonc=prefs_jsonc,
        code_options=json.dumps(code_options, sort_keys=True) if code_options else None,
        firmware_id=source.id,
        firmware_version=gate_version,
        device_label=device.label,
    )
    token = row["public_token"]
    return {
        "row": row,
        "public": public_build_view(row),
        "buildUrl": f"{config.base_url}/build/{token}",
        "statusUrl": f"{config.base_url}/api/builds/{token}",
        "downloadUrl": f"{config.base_url}/download/{token}",
    }
