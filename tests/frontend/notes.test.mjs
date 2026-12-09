// The "Notes" box under the preview: every warning and every source patch the
// builder would apply must be listed, for exactly the builds that get it, and
// the escaped values it shows must be the ones the server really compiles.
//
//   cd tests/frontend && npm test

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { join } from "node:path";
import { describe, test } from "node:test";
import { ROOT, openBuilder } from "./harness.mjs";

async function named(options = {}) {
  const page = await openBuilder(options);
  page.set("longName", "Nodo Test").set("shortName", "TST");
  return page;
}

function notes(page) {
  return Array.from(page.document.querySelectorAll("#buildNotesList [data-note]"), (li) => ({
    id: li.dataset.note,
    level: li.classList.contains("build-note-warn") ? "warn" : "info",
    text: li.textContent,
    html: li.innerHTML,
  }));
}

const ids = (page) => notes(page).map((note) => note.id);

// What the worker stages, from its own code: builder.stage_patches().
function serverPatches(cases) {
  const script = `
import json, sys, tempfile
from dataclasses import replace
from pathlib import Path
sys.path.insert(0, ${JSON.stringify(ROOT)})
from meshtastic_builder.builder import stage_patches
from meshtastic_builder.config import load_config
config = replace(load_config(), root_dir=Path(${JSON.stringify(ROOT)}))
out = []
for case in json.load(sys.stdin):
    with tempfile.TemporaryDirectory() as tmp:
        out.append(sorted(stage_patches(config, case, Path(tmp))))
print(json.dumps(out))
`;
  return JSON.parse(execFileSync("python3", ["-B", "-c", script], { input: JSON.stringify(cases), encoding: "utf8" }));
}

// What the server compiles for each value: jsonc._value_for_compiler().
function serverCompilerValues(pairs) {
  const script = `
import json, sys
sys.path.insert(0, ${JSON.stringify(ROOT)})
from meshtastic_builder.jsonc import _value_for_compiler
print(json.dumps([_value_for_compiler(k, v) for k, v in json.load(sys.stdin)]))
`;
  return JSON.parse(execFileSync("python3", ["-B", "-c", script], { input: JSON.stringify(pairs), encoding: "utf8" }));
}

function stageCase(page) {
  const payload = page.payload();
  const version = page.global("selectedGateVersion()");
  return {
    firmware_tag: page.$("firmwareTag").value || "nodastic",
    firmware_version: version,
    prefs_jsonc: payload.prefsJsonc,
    code_options: payload.codeOptions && Object.keys(payload.codeOptions).length ? JSON.stringify(payload.codeOptions) : null,
  };
}

describe("build notes", () => {
  test("the box sits right under the preview and is closed by default", async () => {
    const page = await named();
    const preview = page.document.querySelector("details.json-preview");
    assert.equal(preview.nextElementSibling.id, "buildNotes");
    assert.equal(page.$("buildNotes").open, false);
    assert.ok(ids(page).includes("hand"));
    assert.ok(ids(page).includes("factory"));
  });

  test("source patches listed match what the worker stages, case by case", async () => {
    const scenarios = [
      { firmware: "meshtastic", tag: "v2.7.26.54e0d8d", manual: true, gps: false },
      { firmware: "meshtastic", tag: "v2.7.26.54e0d8d", manual: false, gps: false },
      { firmware: "meshtastic", tag: "v2.7.26.54e0d8d", manual: true, gps: true },
      { firmware: "meshtastic", tag: "v2.8.0.47db0e3", manual: true, gps: true },
      { firmware: "meshtastic", tag: "v2.8.0.47db0e3", manual: true, gps: false },
      { firmware: "meshtastic", tag: "v2.8.3.65961e2", manual: true, gps: true },
      { firmware: "jentastic", tag: "v2.8.301", manual: true, gps: true },
      { firmware: "nodastic", tag: "", manual: true, gps: true },
    ];
    const shown = [];
    const cases = [];
    for (const s of scenarios) {
      const page = await named({ firmware: s.firmware, tag: s.tag });
      page.set("customLoraEnabled", s.manual);
      if (s.gps) page.set("fixedGpsEnabled", true).set("fixedGpsLat", "40.4168").set("fixedGpsLon", "-3.7038");
      shown.push(
        ids(page)
          .filter((id) => id.startsWith("patch:"))
          .map((id) => id.slice(6))
          .sort(),
      );
      cases.push(stageCase(page));
    }
    const staged = serverPatches(cases);
    scenarios.forEach((s, i) => assert.deepEqual(shown[i], staged[i], JSON.stringify(s)));
    // And the cases cover both patches and their absence.
    assert.deepEqual(staged[0], ["userprefs-ext.patch"]);
    assert.deepEqual(staged[1], ["userprefs-ext.patch"]);
    assert.deepEqual(staged[3], ["fixed-gps-nodedb.patch"]);
    assert.deepEqual(staged[5], []);
  });

  test("escaped values: listed exactly when the server rewrites them, with its value", async () => {
    const page = await named({ device: "heltec-v4" });
    page.set("longName", "A|B").set("shortName", "{λ}").set("mqttUsername", "user;1").set("wifiSsid", "Mi casa (2)");
    const prefs = page.prefs();
    const pairs = Object.entries(prefs);
    const server = serverCompilerValues(pairs);
    const changed = Object.fromEntries(pairs.filter(([, v], i) => server[i] !== v).map(([k], i) => [k, true]));
    const expectChanged = pairs.filter(([, v], i) => server[i] !== v).map(([k]) => k).sort();
    assert.deepEqual(expectChanged, [
      "USERPREFS_CONFIG_OWNER_LONG_NAME",
      "USERPREFS_CONFIG_OWNER_SHORT_NAME",
      "USERPREFS_MQTT_USERNAME",
    ]);
    const note = notes(page).find((n) => n.id === "escaped");
    assert.ok(note, "no escaped-values note");
    assert.equal(note.level, "warn");
    pairs.forEach(([key, value], i) => {
      const line = `"${key}": ${JSON.stringify(server[i])}`;
      assert.equal(note.text.includes(line), server[i] !== value, `${key}: ${line}`);
    });
    assert.ok(Object.keys(changed).length);
  });

  test("the JavaScript escaper agrees with the server on awkward values", async () => {
    const page = await named();
    const pairs = [
      ["USERPREFS_CONFIG_OWNER_LONG_NAME", "TAC-BEARD7V|P.Coms⚠️"],
      ["USERPREFS_CONFIG_OWNER_LONG_NAME", "Mi nodo; (x) & <y>"],
      ["USERPREFS_CONFIG_OWNER_SHORT_NAME", "{λ}"],
      ["USERPREFS_CONFIG_OWNER_LONG_NAME", "{a b}"],
      ["USERPREFS_CHANNEL_0_NAME", "O'Brien"],
      ["USERPREFS_CHANNEL_0_PSK", "{ 0x01 }"],
      ["USERPREFS_MQTT_ADDRESS", "'mqtt.example.org'"],
      ["USERPREFS_FIXED_BLUETOOTH", "012345"],
      ["USERPREFS_CONFIG_DEVICE_TELEM_UPDATE_INTERVAL", "000"],
      ["USERPREFS_TZ_STRING", "CET-1CEST,M3.5.0,M10.5.0/3"],
      ["USERPREFS_RINGTONE_RTTTL", "24:d=32,o=5,b=565:f6,p"],
      ["USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY", "869.525"],
      ["USERPREFS_CONFIG_LORA_REGION", "meshtastic_Config_LoRaConfig_RegionCode_EU_868"],
      ["USERPREFS_MQTT_USERNAME", "a*b?[c]~#!^"],
      ["USERPREFS_MQTT_ROOT_TOPIC", "msh/ES"],
    ];
    const server = serverCompilerValues(pairs);
    pairs.forEach(([key, value], i) => {
      assert.equal(page.window.compilerValue(key, value), server[i], `${key}=${value}`);
    });
  });

  test("manual LoRa note follows the checkbox and names the patch only below 2.8", async () => {
    const page = await named({ firmware: "meshtastic", tag: "v2.8.3.65961e2" });
    assert.ok(ids(page).includes("manualLora"));
    assert.equal(ids(page).some((id) => id.startsWith("patch:")), false);
    page.set("customLoraEnabled", false);
    assert.equal(ids(page).includes("manualLora"), false);
  });

  test("private data note: WiFi, MQTT password other than the public one, private channel keys", async () => {
    const page = await named({ device: "heltec-v4" });
    assert.equal(ids(page).includes("secrets"), false, "the public meshdev/large4cats default is not a secret");
    page.set("wifiPsk", "clave-larga-123");
    assert.ok(ids(page).includes("secrets"));
    page.set("wifiPsk", "").set("mqttPassword", "otra");
    assert.ok(ids(page).includes("secrets"));
    page.set("mqttPassword", "large4cats");
    const row = page.document.querySelector('.channel-row[data-index="0"] [data-field="psk"]');
    row.value = "AQIDBAUGBwgJCgsMDQ4PEA==";
    page.fire(row, "input");
    assert.ok(ids(page).includes("secrets"));
  });

  test("hand-build steps name the repo, the commit, the patches and the env", async () => {
    const page = await named({ firmware: "meshtastic", tag: "v2.7.26.54e0d8d", device: "nrf52-promicro-diy" });
    const hand = notes(page).find((n) => n.id === "hand");
    assert.match(hand.text, /github\.com\/meshtastic\/firmware/);
    assert.match(hand.text, /54e0d8d0ab2f/);
    assert.match(hand.text, /userprefs-ext\.patch/);
    assert.match(hand.text, /pio run -e nrf52_promicro_diy_tcxo/);
    const nodastic = await named({ firmware: "nodastic", tag: "", device: "heltec-v4" });
    const handNod = notes(nodastic).find((n) => n.id === "hand");
    assert.match(handNod.text, /lazynoda\/meshtastic-firmware/);
    assert.match(handNod.text, /pio run -e heltec-v4/);
    assert.equal(/\.patch/.test(handNod.text), false);
  });

  test("Meshtastic UI picks the -tft env in the hand-build steps", async () => {
    const page = await named({ device: "t-deck" });
    assert.equal(page.$("muiOption").hidden, false);
    assert.match(notes(page).find((n) => n.id === "hand").text, /pio run -e \S+-tft/);
    page.set("muiEnabled", false);
    assert.doesNotMatch(notes(page).find((n) => n.id === "hand").text, /-tft/);
  });

  test("withdrawn release is a warning, and the summary counts warnings", async () => {
    const page = await named({ firmware: "meshtastic", tag: "v2.8.0.47db0e3" });
    assert.equal(notes(page).find((n) => n.id === "revoked")?.level, "warn");
    assert.match(page.$("buildNotesSummary").textContent, /\(\d+ avisos?\)/);
    assert.ok(page.$("buildNotes").classList.contains("has-warnings"));
    const clean = await named({ firmware: "meshtastic", tag: "v2.8.3.65961e2" });
    assert.equal(clean.$("buildNotes").classList.contains("has-warnings"), false);
  });

  test("English texts exist for every note", async () => {
    const page = await named({ firmware: "meshtastic", tag: "v2.7.26.54e0d8d", device: "heltec-v4" });
    page.set("fixedGpsEnabled", true).set("wifiPsk", "clave-larga-123").set("longName", "A|B");
    page.global('setLang("en")');
    for (const note of notes(page)) {
      assert.doesNotMatch(note.text, /notes\.[a-zA-Z]+/, `${note.id} has a missing key`);
    }
    assert.match(page.$("buildNotesSummary").textContent, /^Notes/);
    assert.equal(page.statusError(), null);
  });
});
