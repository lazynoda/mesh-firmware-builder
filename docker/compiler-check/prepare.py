"""Write docker/compiler-check cases from the builder's own code. Run inside the
web container (it needs the DB, the template cache and the board catalogue):

    docker exec -i meshtastic-builder-web-1 python - < docker/compiler-check/prepare.py > cases.json

Each case is what the worker would stage for that build: the compiler-ready
userPrefs.jsonc, the patches, the PlatformIO Core, and the values the
compiler and the factory-default functions must end up with. Edit CASES and
LORA below. make_cases() (run on your machine) turns the JSON into cases/.
"""
import json
import sys

CASES = [
    # name, firmware id, tag (None for a branch firmware), PlatformIO env
    ("up27-nrf52", "meshtastic", "v2.7.26.54e0d8d", "nrf52_promicro_diy_tcxo"),
    ("up2712-nrf52", "meshtastic", "v2.7.12.45f15b8", "nrf52_promicro_diy_tcxo"),
    ("up28-nrf52", "meshtastic", "v2.8.3.65961e2", "nrf52_promicro_diy_tcxo"),
    ("jen-nrf52", "jentastic", "v2.8.301", "nrf52_promicro_diy_tcxo"),
    ("nod-nrf52", "nodastic", None, "nrf52_promicro_diy_tcxo"),
    ("up27-esp32s3", "meshtastic", "v2.7.26.54e0d8d", "heltec-v4"),
]
# Not the defaults, so a default can never pass for the requested value.
LORA = {"bandwidthKhz": 125, "spreadFactor": 9, "codingRate": 6, "channelNum": 7, "overrideFrequencyMhz": 869.525}


def prepare():
    sys.path.insert(0, "/app")
    from meshtastic_builder.board_catalog import platformio_for_build
    from meshtastic_builder.code_options import (code_options_need_patch, load_build_options, max_channels,
                                                 validate_code_options)
    from meshtastic_builder.config import load_config
    from meshtastic_builder.firmware import get_userprefs_template, resolve_supported_version
    from meshtastic_builder.firmwares import get_firmware
    from meshtastic_builder.jsonc import prefs_for_compiler, validate_and_merge_userprefs

    cfg = load_config()
    opts = load_build_options(cfg.root_dir)
    out = []
    for name, fw, tag, env in CASES:
        src = get_firmware(cfg.root_dir, fw)
        v = resolve_supported_version(cfg, tag, firmware_id=fw)
        tpl = get_userprefs_template(cfg, v["tag"], firmware_id=fw, ref=v["sha"] if v["branch"] else v["tag"])
        _c, macros = validate_code_options(cfg.root_dir, {"okToMqtt": True, "customLora": LORA}, v["version"])
        user = {
            "USERPREFS_CONFIG_OWNER_LONG_NAME": f"Check {name}"[:24],
            "USERPREFS_CONFIG_OWNER_SHORT_NAME": "CHK",
            "USERPREFS_CONFIG_LORA_REGION": "meshtastic_Config_LoRaConfig_RegionCode_EU_868",
            "USERPREFS_TZ_STRING": "CET-1CEST,M3.5.0,M10.5.0/3",
        }
        text, merged = validate_and_merge_userprefs(json.dumps(user), tpl, cfg.max_prefs_bytes, extra_keys=macros,
                                                    max_channels=max_channels(opts, v["version"]))
        out.append({
            "name": name, "fw": fw, "tag": v["tag"], "sha": v["sha"], "env": env,
            "repo": src.url.rstrip("/") + ".git", "core": platformio_for_build(cfg, src, v["sha"], env) or "",
            "patches": ["userprefs-ext.patch"] if code_options_need_patch(opts, v["version"]) else [],
            "prefs": prefs_for_compiler(text),
            "expect": {k: merged[k] for k in sorted(merged) if "LORACONFIG" in k or "OK_TO_MQTT" in k},
        })
    print(json.dumps(out))


def make_cases(cases_json, repo_root, out_dir):
    """cases.json -> out_dir/cases/<name>/{input/,expect.json,args.txt} + order.txt."""
    import pathlib
    import shutil

    out = pathlib.Path(out_dir)
    shutil.rmtree(out / "cases", ignore_errors=True)
    cases = json.load(open(cases_json))
    for c in cases:
        d = out / "cases" / c["name"]
        (d / "input").mkdir(parents=True)
        (d / "input" / "userPrefs.jsonc").write_text(c["prefs"])
        (d / "input" / "BUILD_INFO.txt").write_text(f"compiler-check {c['name']} {c['fw']} {c['tag']} {c['env']}\n")
        if c["patches"]:
            (d / "input" / "patches").mkdir()
            for name in c["patches"]:
                shutil.copy(pathlib.Path(repo_root) / "docker" / "patches" / name, d / "input" / "patches" / name)
        (d / "expect.json").write_text(json.dumps(c["expect"]))
        (d / "args.txt").write_text(f"{c['tag']} {c['sha']} {c['env']} {c['repo']} {c['core']}\n")
    (out / "order.txt").write_text("\n".join(c["name"] for c in cases) + "\n")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--make-cases":
        make_cases(sys.argv[2], ".", sys.argv[3])
    else:
        prepare()
