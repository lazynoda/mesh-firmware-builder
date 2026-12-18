// Frequency slot field: API table lookup, hints, validation, import, profiles and
// the real-server round trip.
//
//   cd tests/frontend && npm test

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, test } from "node:test";
import { ROOT, openBuilder } from "./harness.mjs";

const REGION = "meshtastic_Config_LoRaConfig_RegionCode_";
const PRESET = "meshtastic_Config_LoRaConfig_ModemPreset_";
const CHANNEL_KEY = "USERPREFS_LORACONFIG_CHANNEL_NUM";

function countKey(text, key) {
  return (text.match(new RegExp(`"${key}"`, "g")) || []).length;
}

async function named(options = {}) {
  const page = await openBuilder(options);
  page.set("longName", "Nodo Test").set("shortName", "TST");
  return page;
}

async function withPresetSlot({ region = "US", preset = "MEDIUM_FAST", slot = "51" } = {}) {
  const page = await named();
  page.set("customLoraEnabled", false);
  page.set("loraRegion", REGION + region);
  page.set("modemPreset", PRESET + preset);
  page.set("loraChannelNum", slot);
  return page;
}

function wireSubmitCapture(page) {
  const posts = [];
  const baseFetch = page.window.fetch;
  page.window.fetch = async (url, options = {}) => {
    if (String(url) === "/api/builds" && options.method === "POST") {
      posts.push(JSON.parse(options.body));
      const text = JSON.stringify({ build: { token: "t".repeat(43) } });
      return { ok: true, status: 201, text: async () => text, json: async () => page.window.JSON.parse(text) };
    }
    return baseFetch(url, options);
  };
  page.window.HTMLFormElement.prototype.submit = () => {};
  try {
    Object.defineProperty(page.window.location, "assign", { value: () => {}, configurable: true });
  } catch {
    // location.assign may be non-configurable in jsdom.
  }
  return posts;
}

function serverRoundTrip(payloads) {
  const out = execFileSync("python3", ["-B", join(ROOT, "tests", "frontend", "server_roundtrip.py")], {
    input: JSON.stringify(payloads),
    encoding: "utf8",
    maxBuffer: 16 * 1024 * 1024,
  });
  return JSON.parse(out);
}

function canonicalStoredJson(prefs) {
  const sorted = Object.fromEntries(Object.keys(prefs).sort().map((key) => [key, String(prefs[key])]));
  return `${JSON.stringify(sorted, null, 2)}\n`;
}

describe("frequency slot", () => {
  test("S1: fresh page has no CHANNEL_NUM in the preview", async () => {
    const page = await named();
    page.set("customLoraEnabled", false);
    assert.equal(page.$("loraChannelNum").value, "");
    const prefs = page.prefs();
    assert.equal(CHANNEL_KEY in prefs, false);
    assert.equal(countKey(page.previewText(), CHANNEL_KEY), 0);
  });

  test("S1: US + MEDIUM_FAST + 51 writes the slot and the hint says Máx. 104", async () => {
    const page = await withPresetSlot();
    assert.equal(page.statusError(), null);
    const prefs = page.prefs();
    assert.equal(prefs[CHANNEL_KEY], "51");
    assert.equal(countKey(page.previewText(), CHANNEL_KEY), 1);
    assert.equal(prefs.USERPREFS_LORACONFIG_MODEM_PRESET, `${PRESET}MEDIUM_FAST`);
    const hint = page.$("loraChannelNumHint").textContent;
    assert.match(hint, /Máx\. 104 para US 915 MHz \+ Medium fast\./);
    assert.equal(page.$("loraChannelNum").disabled, false);
    assert.equal(page.$("loraChannelNum").classList.contains("fieldError"), false);
  });

  test("S1: 105 refuses submit with the slot message", async () => {
    const page = await withPresetSlot({ slot: "105" });
    assert.throws(() => page.global("buildPrefs()"), /El slot debe estar entre 1 y 104\./);
    assert.equal(page.$("loraChannelNum").classList.contains("fieldError"), true);
    const posts = wireSubmitCapture(page);
    await page.global("submitBuild(new Event('submit', { cancelable: true }))");
    assert.equal(page.statusError(), "El slot debe estar entre 1 y 104.");
    assert.equal(posts.length, 0);
  });

  test("S1: switching region to EU_868 updates the max and flags the value", async () => {
    const page = await withPresetSlot();
    assert.match(page.$("loraChannelNumHint").textContent, /Máx\. 104/);
    page.set("loraRegion", REGION + "EU_868");
    const hint = page.$("loraChannelNumHint").textContent;
    assert.match(hint, /Máx\. 1 para EU 868 MHz \+ Medium fast\./);
    assert.equal(page.$("loraChannelNum").classList.contains("fieldError"), true);
    assert.equal(page.statusError(), "El slot debe estar entre 1 y 1.");
  });

  test("S1: custom LoRa feeds customLora.channelNum (empty -> 0) without a duplicate key", async () => {
    const page = await named();
    assert.equal(page.$("customLoraEnabled").checked, true);
    assert.equal(page.$("loraChannelNum").value, "");
    assert.equal(page.payload().codeOptions.customLora.channelNum, 0);
    assert.equal(countKey(page.previewText(), CHANNEL_KEY), 1);
    page.set("loraChannelNum", "3");
    assert.equal(page.payload().codeOptions.customLora.channelNum, 3);
    assert.equal(page.prefs()[CHANNEL_KEY], "3");
    assert.equal(countKey(page.previewText(), CHANNEL_KEY), 1);
    page.set("loraChannelNum", "0");
    assert.equal(page.statusError(), null);
    assert.equal(page.payload().codeOptions.customLora.channelNum, 0);
  });

  test("S1: custom LoRa with an override frequency says Se ignora and has no error", async () => {
    const page = await named();
    assert.equal(page.$("loraOverrideFreq").value, "869.618");
    assert.equal(page.$("loraChannelNumHint").textContent, "Se ignora: hay frecuencia fija.");
    page.set("loraChannelNum", "200");
    assert.equal(page.statusError(), null);
    assert.equal(page.$("loraChannelNum").classList.contains("fieldError"), false);
    assert.equal(page.$("loraChannelNum").disabled, false);
    assert.equal(page.payload().codeOptions.customLora.channelNum, 200);
  });

  test("S1: EU_868 + a 500 kHz preset disables the field", async () => {
    const page = await withPresetSlot({ slot: "" });
    page.set("customLoraEnabled", false);
    page.set("loraRegion", REGION + "EU_868");
    page.set("modemPreset", PRESET + "SHORT_TURBO");
    assert.equal(page.$("loraChannelNum").disabled, true);
    assert.equal(page.$("loraChannelNumHint").textContent, "Este preset no cabe en la región.");
    assert.equal(page.statusError(), null);
    assert.equal(CHANNEL_KEY in page.prefs(), false);
  });

  test("S1: hints in Spanish and English", async () => {
    const page = await withPresetSlot();
    assert.equal(
      page.$("loraChannelNumHint").textContent,
      "Vacío = automático. Máx. 104 para US 915 MHz + Medium fast.",
    );
    // Custom hint, including both the real kHz label and the plain code fallback.
    page.set("customLoraEnabled", true);
    page.set("loraRegion", REGION + "EU_868");
    page.set("loraOverrideFreq", "0");
    page.set("loraBandwidth", "62");
    assert.equal(
      page.$("loraChannelNumHint").textContent,
      "Vacío = automático. Máx. 4 para EU 868 MHz + 62.5 kHz.",
    );
    page.set("loraBandwidth", "125");
    assert.equal(
      page.$("loraChannelNumHint").textContent,
      "Vacío = automático. Máx. 2 para EU 868 MHz + 125 kHz.",
    );
    page.set("loraOverrideFreq", "869.618");
    assert.equal(page.$("loraChannelNumHint").textContent, "Se ignora: hay frecuencia fija.");
    page.global('setLang("en")');
    assert.equal(page.$("loraChannelNumHint").textContent, "Ignored: a fixed frequency is set.");
    page.set("loraOverrideFreq", "0");
    assert.equal(
      page.$("loraChannelNumHint").textContent,
      "Empty = automatic. Max 2 for EU 868 MHz + 125 kHz.",
    );
    // Preset hint in English and no-fit message.
    page.set("customLoraEnabled", false);
    page.set("loraRegion", REGION + "US");
    page.set("modemPreset", PRESET + "MEDIUM_FAST");
    assert.equal(
      page.$("loraChannelNumHint").textContent,
      "Empty = automatic. Max 104 for US 915 MHz + Medium fast.",
    );
    // A preset/key absent from the selected version's table falls back to the 255
    // default. Use a small fixture table so no real generated entry is assumed absent.
    page.global(`state.buildOptions.loraSlots = { entries: [{
      sinceFirmwareVersion: "2.6.4",
      slots: { US: { MEDIUM_FAST: 104 }, EU_868: { SHORT_TURBO: 0 } }
    }] };`);
    page.set("modemPreset", PRESET + "SHORT_FAST");
    assert.equal(page.$("loraChannelNumHint").textContent, "Empty = automatic.");
    page.set("loraRegion", REGION + "EU_868");
    page.set("modemPreset", PRESET + "SHORT_TURBO");
    assert.equal(page.$("loraChannelNumHint").textContent, "This preset does not fit the region.");
    page.global('setLang("es")');
    assert.equal(page.$("loraChannelNumHint").textContent, "Este preset no cabe en la región.");
    // Unknown entry/hint fallback in Spanish.
    page.set("loraRegion", REGION + "US");
    page.set("modemPreset", PRESET + "SHORT_FAST");
    assert.equal(page.$("loraChannelNumHint").textContent, "Vacío = automático.");
  });

  test("S2: slot lookup handles unsorted entries, versions and missing keys", async () => {
    const page = await openBuilder();
    page.global(`state.buildOptions.loraSlots = { entries: [
      { sinceFirmwareVersion: "2.8.0", slots: { US: { KEY: 7 } } },
      { sinceFirmwareVersion: "2.6.4", slots: { US: { KEY: 4 } } },
      { sinceFirmwareVersion: "3.0.0", slots: { US: { KEY: 9 } } }
    ] };`);
    assert.equal(page.global('loraSlotMax("v2.8.3", "US", "KEY")'), 7);
    assert.equal(page.global('loraSlotMax("2.6.4", "US", "KEY")'), 4);
    assert.equal(page.global('loraSlotMax("2.0.0", "US", "KEY")'), null);
    assert.equal(page.global('loraSlotMax("nope", "US", "KEY")'), null);
    assert.equal(page.global('loraSlotMax("2.8.3", "EU", "KEY")'), null);
    assert.equal(page.global('loraSlotMax("2.8.3", "US", "NOPE")'), null);
  });

  test("S1: validation covers preset zero and custom max", async () => {
    const page = await withPresetSlot({ slot: "0" });
    assert.equal(page.statusError(), "El slot debe estar entre 1 y 104.");
    assert.equal(page.$("loraChannelNum").classList.contains("fieldError"), true);
    page.set("loraChannelNum", "");
    assert.equal(page.statusError(), null);
    assert.equal(page.$("loraChannelNum").classList.contains("fieldError"), false);
    page.set("customLoraEnabled", true);
    page.set("loraOverrideFreq", "0");
    page.set("loraRegion", REGION + "EU_868");
    page.set("loraBandwidth", "125");
    page.set("loraChannelNum", "5");
    assert.equal(page.statusError(), "El slot debe estar entre 1 y 2.");
    page.set("loraChannelNum", "0");
    assert.equal(page.statusError(), null);
    page.set("loraBandwidth", "500");
    assert.equal(page.$("loraChannelNum").disabled, true);
    page.set("loraChannelNum", "9");
    assert.equal(page.statusError(), null);
    assert.equal(page.payload().codeOptions.customLora.channelNum, 0);
  });

  test("S3: import fills the field with a preset", async () => {
    const page = await named();
    page.$("importText").value = JSON.stringify({
      USERPREFS_CONFIG_OWNER_LONG_NAME: "Nodo Test",
      USERPREFS_CONFIG_OWNER_SHORT_NAME: "TST",
      USERPREFS_CONFIG_LORA_REGION: REGION + "US",
      USERPREFS_LORACONFIG_MODEM_PRESET: PRESET + "MEDIUM_FAST",
      [CHANNEL_KEY]: "51",
    });
    page.global("runImport()");
    assert.equal(page.$("customLoraEnabled").checked, false);
    assert.equal(page.$("loraChannelNum").value, "51");
    assert.equal(page.prefs()[CHANNEL_KEY], "51");
    assert.equal(page.$("importNotice").classList.contains("status-warn"), false, page.$("importNotice").textContent);
    // Importing 0 means automatic, so the field ends up empty.
    page.$("importText").value = JSON.stringify({
      USERPREFS_CONFIG_OWNER_LONG_NAME: "Nodo Test",
      USERPREFS_CONFIG_OWNER_SHORT_NAME: "TST",
      USERPREFS_CONFIG_LORA_REGION: REGION + "US",
      USERPREFS_LORACONFIG_MODEM_PRESET: PRESET + "MEDIUM_FAST",
      [CHANNEL_KEY]: "0",
    });
    page.global("runImport()");
    assert.equal(page.$("loraChannelNum").value, "");
    assert.equal(CHANNEL_KEY in page.prefs(), false);
  });

  test("S3: import fills the field with custom LoRa", async () => {
    const source = await named();
    source.set("loraChannelNum", "7");
    const saved = source.previewText();
    const page = await named();
    page.$("importText").value = saved;
    page.global("runImport()");
    assert.equal(page.$("customLoraEnabled").checked, true);
    assert.equal(page.$("loraChannelNum").value, "7");
    page.set("loraChannelNum", "");
    const savedZero = page.previewText();
    const zero = await named();
    zero.set("loraChannelNum", "12");
    zero.$("importText").value = savedZero;
    zero.global("runImport()");
    assert.equal(zero.$("loraChannelNum").value, "");
    assert.equal(zero.$("importNotice").classList.contains("status-warn"), false, zero.$("importNotice").textContent);
  });

  test("S3: España SFN preview equals 1.12 except CHANNEL_NUM 0", async () => {
    const page = await openBuilder({ firmware: "meshtastic", tag: "v2.8.3.65961e2", device: "heltec-v4" });
    page.set("longName", "Nodo Espana").set("shortName", "ESP");
    page.$("openProfile").click();
    const row = page.document.querySelector('#profileList .profile-row[data-profile="spain-sfn"]');
    assert.ok(row, "missing spain-sfn profile row");
    row.click();
    const fixture = readFileSync(join(ROOT, "tests", "fixtures", "frontend", "spain-sfn-preview-1.12.jsonc"), "utf8");
    const expected = fixture.replace(`"${CHANNEL_KEY}": "4"`, `"${CHANNEL_KEY}": "0"`);
    assert.notEqual(expected, fixture);
    assert.equal(page.previewText(), expected);
  });

  test("Roundtrip: US + MEDIUM_FAST + slot 51 preview is stored byte-identical by the real server", async () => {
    const page = await withPresetSlot();
    assert.equal(page.statusError(), null);
    const previewPrefs = page.prefs();
    assert.equal(previewPrefs[CHANNEL_KEY], "51");
    const [result] = serverRoundTrip([page.payload()]);
    assert.equal(result.error, undefined, result.error);
    assert.deepEqual(result.zip, previewPrefs);
    assert.equal(result.storedRaw, canonicalStoredJson(previewPrefs));
    assert.equal(result.zipRaw, result.storedRaw);
  });
});
