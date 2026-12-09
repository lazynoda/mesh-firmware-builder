"""Inside the builder container, after a successful build-firmware run.

Reads the compile commands PlatformIO used for the env and, for Channels.cpp
and NodeDB.cpp, records:
  - the USERPREFS -D flags the compiler received;
  - the last value each LoRa field gets in the two functions that install the
    factory-default config, after preprocessing the real file with its real
    command (so the patches applied to the checkout are included);
  - for a patched Channels.cpp, the same on the unpatched file (A/B).

    check.py <env> <expect.json> <out.json>   (in the container, via wrap.sh)
    check.py --verdict <out.json>             (on the host: one-line summary)
"""
import json
import os
import re
import shlex
import subprocess
import sys

FIELD = {
    "USERPREFS_LORACONFIG_USE_PRESET": "use_preset",
    "USERPREFS_LORACONFIG_BANDWIDTH": "bandwidth",
    "USERPREFS_LORACONFIG_SPREAD_FACTOR": "spread_factor",
    "USERPREFS_LORACONFIG_CODING_RATE": "coding_rate",
    "USERPREFS_LORACONFIG_CHANNEL_NUM": "channel_num",
    "USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY": "override_frequency",
    "USERPREFS_CONFIG_LORA_OK_TO_MQTT": "config_ok_to_mqtt",
    "USERPREFS_CONFIG_LORA_CONFIG_OK_TO_MQTT": "config_ok_to_mqtt",
}
# (file, function, struct prefix, fields that function must set)
FUNCS = [
    ("src/mesh/Channels.cpp", "void Channels::initDefaultLoraConfig(", r"loraConfig",
     ["use_preset", "bandwidth", "spread_factor", "coding_rate", "channel_num", "override_frequency"]),
    ("src/mesh/NodeDB.cpp", "void NodeDB::installDefaultConfig(", r"config\.lora",
     ["use_preset", "bandwidth", "spread_factor", "coding_rate", "override_frequency", "config_ok_to_mqtt"]),
]
FIRMWARE = "/opt/firmware"


def verdict(path):
    d = json.load(open(path))
    bad = [f"{fn.split('::')[1].split('(')[0]}.{f}={v['got']}!={v['want']}"
           for fn, fields in d.get("functions", {}).items()
           for f, v in fields.items() if v["want"] is not None and v["got"] != v["want"]]
    flags_ok = all(v == d["expect"].get(k) for fl in d.get("flags", {}).values() for k, v in fl.items())
    missing = [k for k in d.get("expect", {}) for fl in d.get("flags", {}).values() if k not in fl]
    if d.get("errors") or bad or not flags_ok or missing:
        return f"CHECK FAIL errors={d.get('errors')} mismatches={bad} missing_flags={sorted(set(missing))}"
    return f"CHECK OK ({len(d['expect'])} flags, both functions) unpatched={d.get('unpatched_initDefaultLoraConfig')}"


def main(env, expect_path, out_path):
    expect = json.load(open(expect_path))
    res = {"env": env, "expect": expect, "errors": []}
    db = None
    for p in (os.path.join(FIRMWARE, "compile_commands.json"),
              os.path.join(FIRMWARE, ".pio", "build", env, "compile_commands.json")):
        if os.path.exists(p):
            db = json.load(open(p))
            break
    if db is None:
        res["errors"].append("no compile_commands.json")
        json.dump(res, open(out_path, "w"), indent=1)
        return

    def entry(rel):
        for e in db:
            if os.path.normpath(os.path.join(e["directory"], e["file"])).endswith(rel):
                return e
        return None

    def args_of(e):
        return list(e["arguments"]) if e.get("arguments") else shlex.split(e["command"])

    def preprocess(e, source=None):
        src_abs = os.path.normpath(os.path.join(e["directory"], e["file"]))
        out, skip = [], False
        for a in args_of(e):
            if skip:
                skip = False
                continue
            if a == "-o":
                skip = True
                continue
            if a == "-c":
                continue
            if source and os.path.normpath(os.path.join(e["directory"], a)) == src_abs:
                a = source
            out.append(a)
        proc = subprocess.run(out + ["-E"], cwd=e["directory"], capture_output=True, text=True)
        if proc.returncode != 0:
            res["errors"].append(f"-E failed for {e['file']}: {proc.stderr[-400:]}")
            return ""
        return proc.stdout

    def body_of(text, signature):
        i = text.find(signature)
        if i < 0:
            return None
        j = text.find("{", i)
        depth = 0
        for k in range(j, len(text)):
            if text[k] == "{":
                depth += 1
            elif text[k] == "}":
                depth -= 1
                if depth == 0:
                    return text[j:k + 1]
        return None

    def last_values(body, prefix, fields):
        vals = {}
        for f in fields:
            found = re.findall(rf"\b{prefix}\s*\.\s*{f}\s*=\s*([^;]+);", body)
            vals[f] = found[-1].strip() if found else None
        return vals

    want = {FIELD[k]: v for k, v in expect.items() if k in FIELD}
    res["functions"], res["flags"] = {}, {}
    for rel, sig, prefix, fields in FUNCS:
        e = entry(rel)
        if e is None:
            res["errors"].append(f"{rel} not in compile_commands")
            continue
        flags = {}
        for a in args_of(e):
            m = re.match(r"-D(USERPREFS_[A-Z0-9_]+)(?:=(.*))?$", a)
            if m and m.group(1) in expect:
                flags[m.group(1)] = m.group(2) if m.group(2) is not None else ""
        res["flags"][rel] = flags
        body = body_of(preprocess(e), sig)
        if body is None:
            res["errors"].append(f"{sig} not found")
            continue
        got = last_values(body, prefix, fields)
        res["functions"][sig] = {f: {"got": got[f], "want": want.get(f)} for f in fields}

    if subprocess.run(["git", "diff", "--quiet", "--", "src/mesh/Channels.cpp"], cwd=FIRMWARE).returncode == 1:
        base = os.path.join(FIRMWARE, "src", "mesh", "Channels.base.cpp")
        with open(base, "w") as fh:
            fh.write(subprocess.run(["git", "show", "HEAD:src/mesh/Channels.cpp"], cwd=FIRMWARE,
                                    capture_output=True, text=True).stdout)
        body = body_of(preprocess(entry("src/mesh/Channels.cpp"), base), "void Channels::initDefaultLoraConfig(")
        os.remove(base)
        res["unpatched_initDefaultLoraConfig"] = last_values(body or "", "loraConfig", ["use_preset", "bandwidth"])

    json.dump(res, open(out_path, "w"), indent=1)


if __name__ == "__main__":
    if sys.argv[1] == "--verdict":
        print(verdict(sys.argv[2]))
    else:
        main(*sys.argv[1:4])
