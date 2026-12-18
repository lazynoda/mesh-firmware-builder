// Acceptance and coverage tests for mesh profiles (static/profiles.js).
//
//   cd tests/frontend && npm test

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { copyFileSync, mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, describe, test } from "node:test";
import { ROOT, openBuilder } from "./harness.mjs";

function readProfilesDir(dir) {
  return readdirSync(dir)
    .filter((name) => name.endsWith(".json"))
    .map((name) => ({ id: name.slice(0, -5), ...JSON.parse(readFileSync(join(dir, name), "utf8")) }));
}

const FIXTURES = join(ROOT, "tests", "fixtures", "frontend");
const API = JSON.parse(readFileSync(join(FIXTURES, "api.json"), "utf8"));
const FIXTURE_PROFILES_DIR = join(FIXTURES, "profiles");
// Created in before(), removed in after(): a temp dir, so the suite runs on a clean CI checkout.
let COMBINED_PROFILES_DIR = null;

// Every firmware fixture template listed in tests/fixtures/frontend/api.json.
const ALL_TEMPLATE_CASES = Object.keys(API.templates).map((key) => {
  const [firmware, tag] = key.split("@");
  return { firmware, tag };
});

function pickProfileOption(page, value) {
  const root = page.document.querySelector("#profileCombo .combo");
  const input = root.querySelector(".combo-input");
  page.fire(input, "focusin");
  const item = root.querySelector(`.combo-list li[data-value="${value}"]`);
  assert.ok(item, `missing profile option "${value}"`);
  item.click();
}

function searchProfileCombo(page, query) {
  const root = page.document.querySelector("#profileCombo .combo");
  const input = root.querySelector(".combo-input");
  page.fire(input, "focusin");
  input.value = query;
  page.fire(input, "input");
  return Array.from(root.querySelectorAll(".combo-list li:not([hidden])"), (li) => ({
    value: li.dataset.value,
    label: li.textContent.trim(),
    icon: li.querySelector("img.combo-icon")?.getAttribute("src") ?? null,
    alt: li.querySelector("img.combo-icon")?.getAttribute("alt") ?? null,
  }));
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

const NODE_NAMES = { longName: "Nodo Reset", shortName: "NRST" };

// Values that the preview really writes, where an arbitrary one would be dropped.
const NON_DEFAULT_VALUES = {
  tzString: "WET0WEST,M3.5.0/1,M10.5.0",
  blePin: "654321",
  adminKey: "AQIDBAUGBwgJCgsMDQ4PEBESExQVFhcYGRobHB0eHyA=",
  adminKey1: "IB8eHRwbGhkYFxYVFBMSERAPDg0MCwoJCAcGBQQDAgE=",
  adminKey2: "ERERERERERERERERERERERERERERERERERERERERERE=",
  fixedGpsLat: "40.4168",
  fixedGpsLon: "-3.7038",
};

// Every control a block owns, found in the page itself (the panel or collapsible
// carrying the block's title), not in BLOCK_RESETS: a control the reset forgets
// makes the test fail. Node names sit in step2.title but are never reset.
function blockControls(page, blockId) {
  const title = page.document.querySelector(`[data-i18n="${blockId}"]`);
  const container = title.closest("details") || title.closest("section");
  return Array.from(container.querySelectorAll("input, select")).filter(
    (el) => !(el.id in NODE_NAMES) && !el.classList.contains("combo-input"),
  );
}

function setNonDefault(page, el) {
  if (el.classList.contains("combo-value")) {
    // Extra-row key: pick the first key the combo offers, as a user would.
    const root = el.closest(".combo");
    page.fire(root.querySelector(".combo-input"), "focusin");
    root.querySelector('.combo-list li:not([data-value=""])').click();
    return;
  }
  if (el.type === "checkbox") el.checked = !el.checked;
  else if (el.tagName === "SELECT") {
    const other = Array.from(el.options).findIndex((option) => option.value !== el.value);
    if (other < 0) return;
    el.selectedIndex = other;
  } else if (el.type === "range") el.value = el.value === "0" ? "1" : "0";
  else if (el.type === "number") el.value = String(Number(el.value || 0) + 1);
  else el.value = NON_DEFAULT_VALUES[el.id] ?? `${el.value}7`;
  page.fire(el, "input");
  page.fire(el, "change");
}

// Controls are looked up again after each edit: some edits re-render their rows.
function mutateBlock(page, blockId) {
  if (blockId === "step4.title") page.$("addChannel").click();
  if (blockId === "extra.title") page.$("addExtraPref").click();
  for (let index = 0; index < blockControls(page, blockId).length; index += 1) {
    setNonDefault(page, blockControls(page, blockId)[index]);
  }
}

function blockState(page, blockId) {
  return blockControls(page, blockId).map((el) => [
    el.id || el.dataset.field,
    el.type === "checkbox" ? el.checked : el.value,
    el.disabled,
  ]);
}

before(() => {
  COMBINED_PROFILES_DIR = mkdtempSync(join(tmpdir(), "mfb-profiles-"));
  copyFileSync(join(ROOT, "profiles", "espana-sfn.json"), join(COMBINED_PROFILES_DIR, "espana-sfn.json"));
  copyFileSync(join(FIXTURE_PROFILES_DIR, "us-preset.json"), join(COMBINED_PROFILES_DIR, "us-preset.json"));
  copyFileSync(join(FIXTURE_PROFILES_DIR, "canary-nulls.json"), join(COMBINED_PROFILES_DIR, "canary-nulls.json"));
});

after(() => {
  rmSync(COMBINED_PROFILES_DIR, { recursive: true, force: true });
});

describe("mesh profiles", () => {
  test("every profile in profiles/ across every firmware fixture template produces the profile's values", async () => {
    const profiles = readProfilesDir(join(ROOT, "profiles"));
    assert.ok(profiles.length >= 1, "expected at least espana-sfn in profiles/");

    for (const profile of profiles) {
      for (const { firmware, tag } of ALL_TEMPLATE_CASES) {
        const page = await openBuilder({ firmware, tag });
        pickProfileOption(page, profile.id);
        assert.equal(page.$("profileDialog").open, true);
        page.$("profileConfirm").click();
        assert.equal(page.$("profileDialog").open, false);
        assert.equal(page.statusError(), null);

        const prefs = page.prefs();
        const noticeText = page.$("importNotice").hidden ? "" : page.$("importNotice").textContent;
        const spec = page.global("state.buildOptions");
        const templateKeys = page.global("state.templateKeys");

        for (const [key, expected] of Object.entries(profile.config)) {
          if (key === spec.okToMqtt.nativeMacro || key === spec.okToMqtt.macro) {
            const activeOkKey = page.global("state.codeOptionsNative") ? spec.okToMqtt.nativeMacro : spec.okToMqtt.macro;
            assert.equal(prefs[activeOkKey], expected, `${profile.id} on ${firmware}@${tag}: ${activeOkKey}`);
            continue;
          }
          const isMacro = page.global(`codeOptionMacroNames().includes(${JSON.stringify(key)})`);
          const supported = isMacro ? page.global("state.codeOptionsAvailable") : templateKeys.has(key);
          if (!supported) {
            assert.match(noticeText, new RegExp(key.replace(/^USERPREFS_/, "")));
            continue;
          }
          if (expected === null) {
            assert.equal(key in prefs, false, `${key} should be absent`);
          } else if (key === "USERPREFS_MQTT_ADDRESS") {
            assert.equal(prefs[key], `'${expected.replace(/^'(.*)'$/, "$1")}'`);
          } else {
            assert.equal(prefs[key], expected, `${profile.id} on ${firmware}@${tag}: ${key}`);
          }
        }
      }
    }
  });

  test("applying profile A then profile B leaves nothing of A in the blocks either touches, and supports null and unsupported-key notices", async () => {
    const page = await openBuilder({ profilesDir: COMBINED_PROFILES_DIR });
    const freshDefaults = page.prefs();

    // Apply profile A (España SFN: manual LoRa, 1 channel SFNarrow precision 0, MQTT enabled + root topic).
    pickProfileOption(page, "espana-sfn");
    assert.equal(page.$("profileDialogBlocks").textContent, "Radio LoRa, Canales, MQTT");
    page.$("profileConfirm").click();
    const afterA = page.prefs();
    assert.equal(afterA.USERPREFS_MQTT_ENABLED, "1");
    assert.equal(afterA.USERPREFS_MQTT_ROOT_TOPIC, "msh/EU_868");
    assert.equal(afterA.USERPREFS_LORACONFIG_USE_PRESET, "false");
    assert.equal(afterA.USERPREFS_CHANNEL_0_NAME, "SFNarrow");
    assert.equal(afterA.USERPREFS_CHANNEL_0_PRECISION, "0");

    // Now pick profile B (US MediumFast: preset LoRa, TX power 20, 2 channels, Fixed GPS, extra key, NO MQTT keys).
    // Dialog lists the union of A's blocks and B's blocks.
    pickProfileOption(page, "us-preset");
    assert.equal(
      page.$("profileDialogBlocks").textContent,
      "Radio LoRa, Canales, MQTT, Posicion y GPS, Otros valores de configuracion",
    );
    page.$("profileConfirm").click();

    const afterB = page.prefs();
    // Nothing of A remains in MQTT (A touched MQTT, B did not -> reset to fresh page load):
    assert.equal("USERPREFS_MQTT_ENABLED" in afterB, false);
    assert.equal("USERPREFS_MQTT_ROOT_TOPIC" in afterB, false);
    assert.equal(afterB.USERPREFS_MQTT_ADDRESS, freshDefaults.USERPREFS_MQTT_ADDRESS);
    // Nothing of A remains in LoRa (manual LoRa macros gone, US + MEDIUM_FAST active):
    assert.equal("USERPREFS_LORACONFIG_USE_PRESET" in afterB, false);
    assert.equal("USERPREFS_LORACONFIG_BANDWIDTH" in afterB, false);
    assert.equal(afterB.USERPREFS_CONFIG_LORA_REGION, "meshtastic_Config_LoRaConfig_RegionCode_US");
    assert.equal(afterB.USERPREFS_LORACONFIG_MODEM_PRESET, "meshtastic_Config_LoRaConfig_ModemPreset_MEDIUM_FAST");
    assert.equal(afterB.USERPREFS_LORACONFIG_TX_POWER, "20");
    // Nothing of A remains in Channels:
    assert.equal(afterB.USERPREFS_CHANNELS_TO_WRITE, "2");
    assert.equal(afterB.USERPREFS_CHANNEL_0_NAME, "MediumFast");
    assert.equal(afterB.USERPREFS_CHANNEL_0_PRECISION, "14");
    assert.equal(afterB.USERPREFS_CHANNEL_1_NAME, "LocalOps");
    // B's Position and Extra blocks applied:
    assert.equal(afterB.USERPREFS_FIXED_GPS, "");
    assert.equal(afterB.USERPREFS_FIXED_GPS_LAT, "37.7749");
    assert.equal(afterB.USERPREFS_LORA_TX_DISABLED, "1");

    // Apply A again on top of B -> B's Fixed GPS, extra key, TX power and 2nd channel are gone!
    pickProfileOption(page, "espana-sfn");
    page.$("profileConfirm").click();
    const backToA = page.prefs();
    assert.equal("USERPREFS_FIXED_GPS" in backToA, false);
    assert.equal("USERPREFS_FIXED_GPS_LAT" in backToA, false);
    assert.equal("USERPREFS_LORA_TX_DISABLED" in backToA, false);
    assert.equal("USERPREFS_LORACONFIG_TX_POWER" in backToA, false);
    assert.equal("USERPREFS_CHANNEL_1_NAME" in backToA, false);
    assert.deepEqual(backToA, afterA);

    // Profile with null values makes optional defaults absent from the preview,
    // and on 2.7.26 reports both unsupported template keys and 2.8-only enums in the notice.
    await page.selectFirmware("meshtastic", "v2.7.26.54e0d8d");
    pickProfileOption(page, "canary-nulls");
    page.$("profileConfirm").click();
    const on27 = page.prefs();
    assert.equal(on27.USERPREFS_TZ_STRING, "WET0WEST,M3.5.0/1,M10.5.0");
    assert.equal("USERPREFS_MQTT_ADDRESS" in on27, false);
    assert.equal("USERPREFS_MQTT_USERNAME" in on27, false);
    assert.equal("USERPREFS_MQTT_PASSWORD" in on27, false);
    assert.equal("USERPREFS_CHANNEL_0_PSK" in on27, false);
    assert.equal(page.$("importNotice").hidden, false);
    assert.equal(page.$("importNotice").classList.contains("status-warn"), true);
    assert.match(page.$("importNotice").textContent, /LORACONFIG_TX_POWER/);
    assert.match(page.$("importNotice").textContent, /CONFIG_LORA_REGION/);
  });

  test("edits outside the touched blocks (node names, behaviour, WiFi) survive applying a profile", async () => {
    const page = await openBuilder({ device: "heltec-v4" });
    page
      .set("longName", "Nodo Superviviente")
      .set("shortName", "SURV")
      .set("tzString", "WET0WEST,M3.5.0/1,M10.5.0")
      .set("deviceRole", "meshtastic_Config_DeviceConfig_Role_TRACKER")
      .set("nodeInfoSecs", "7200")
      .set("wifiEnabled", true)
      .set("wifiSsid", "RedAzotea")
      .set("wifiPsk", "clave-azotea-99");

    pickProfileOption(page, "espana-sfn");
    page.$("profileConfirm").click();

    const prefs = page.prefs();
    assert.equal(prefs.USERPREFS_CONFIG_OWNER_LONG_NAME, "Nodo Superviviente");
    assert.equal(prefs.USERPREFS_CONFIG_OWNER_SHORT_NAME, "SURV");
    assert.equal(prefs.USERPREFS_TZ_STRING, "WET0WEST,M3.5.0/1,M10.5.0");
    assert.equal(prefs.USERPREFS_CONFIG_DEVICE_ROLE, "meshtastic_Config_DeviceConfig_Role_TRACKER");
    assert.equal(prefs.USERPREFS_CONFIG_DEVICE_NODE_INFO_BROADCAST_SECS, "7200");
    assert.equal(prefs.USERPREFS_NETWORK_WIFI_ENABLED, "true");
    assert.equal(prefs.USERPREFS_NETWORK_WIFI_SSID, "RedAzotea");
    assert.equal(prefs.USERPREFS_NETWORK_WIFI_PSK, "clave-azotea-99");
    // And the profile's own settings are applied:
    assert.equal(prefs.USERPREFS_MQTT_ENABLED, "1");
    assert.equal(prefs.USERPREFS_CHANNEL_0_PRECISION, "0");

    // Changing firmware/version/board later keeps the profile's values as user edits.
    await page.selectFirmware("jentastic", "v2.8.301");
    await page.selectDevice("t-deck");
    assert.equal(page.$("profileId").value, "espana-sfn");
    assert.equal(page.prefs().USERPREFS_MQTT_ENABLED, "1");
    assert.equal(page.prefs().USERPREFS_CHANNEL_0_PRECISION, "0");
  });

  test("Cancel, Escape and closing the dialog leave the preview byte-identical and restore the picker", async () => {
    const page = await openBuilder();
    page.set("longName", "Intacto").set("shortName", "INT");
    const before = page.previewText();

    // Cancel button from initial "Ninguno" state:
    pickProfileOption(page, "espana-sfn");
    assert.equal(page.$("profileDialog").open, true);
    assert.equal(page.$("profileId").value, "espana-sfn");
    page.$("profileCancel").click();
    assert.equal(page.$("profileDialog").open, false);
    assert.equal(page.$("profileId").value, "");
    assert.equal(page.document.querySelector("#profileCombo .combo-input").value, "Ninguno");
    assert.equal(page.previewText(), before);

    // Escape key while dialog is open:
    pickProfileOption(page, "espana-sfn");
    assert.equal(page.$("profileDialog").open, true);
    // Non-Escape key leaves dialog open:
    page.document.dispatchEvent(new page.window.KeyboardEvent("keydown", { key: "a", bubbles: true }));
    assert.equal(page.$("profileDialog").open, true);
    page.document.dispatchEvent(
      new page.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }),
    );
    assert.equal(page.$("profileDialog").open, false);
    assert.equal(page.$("profileId").value, "");
    assert.equal(page.previewText(), before);

    // Apply España SFN, then open "Ninguno" dialog and close via native dialog "close" event:
    pickProfileOption(page, "espana-sfn");
    page.$("profileConfirm").click();
    const appliedPreview = page.previewText();
    assert.equal(page.$("profileId").value, "espana-sfn");

    pickProfileOption(page, "");
    assert.equal(page.$("profileDialog").open, true);
    assert.equal(page.$("profileId").value, "");
    // Switch language while the reset dialog is open:
    page.global('setLang("en")');
    assert.equal(page.$("profileDialogTitle").textContent, "Clear mesh profile");
    assert.equal(page.$("profileDialogBlocks").textContent, "LoRa radio, Channels, MQTT");
    page.global('setLang("es")');
    page.fire(page.$("profileDialog"), "close");
    assert.equal(page.$("profileId").value, "espana-sfn");
    assert.equal(page.document.querySelector("#profileCombo .combo-input").value, "España SFN");
    assert.equal(page.previewText(), appliedPreview);

    // Duplicate "close" and Escape when nothing is pending are safe no-ops:
    page.fire(page.$("profileDialog"), "close");
    page.document.dispatchEvent(
      new page.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }),
    );
    assert.equal(page.$("profileId").value, "espana-sfn");
    assert.equal(page.previewText(), appliedPreview);
  });

  test('"Ninguno" with nothing applied opens no dialog; after a profile, it resets only that profile\'s blocks', async () => {
    const page = await openBuilder({ device: "heltec-v4" });
    page.set("longName", "Nodo Reset").set("shortName", "RST").set("wifiSsid", "CasaWifi");
    const baseline = page.previewText();

    // Picking "Ninguno" when nothing is applied opens no dialog and touches nothing:
    pickProfileOption(page, "");
    assert.equal(page.$("profileDialog").open, false);
    assert.equal(page.previewText(), baseline);

    // Apply España SFN:
    pickProfileOption(page, "espana-sfn");
    page.$("profileConfirm").click();
    assert.notEqual(page.previewText(), baseline);
    assert.equal(page.prefs().USERPREFS_MQTT_ENABLED, "1");

    // Pick "Ninguno" after applying España SFN -> dialog opens, confirm resets blocks:
    pickProfileOption(page, "");
    assert.equal(page.$("profileDialog").open, true);
    assert.equal(page.$("profileDialogBlocks").textContent, "Radio LoRa, Canales, MQTT");
    page.$("profileConfirm").click();
    assert.equal(page.$("profileDialog").open, false);
    assert.equal(page.$("profileId").value, "");
    assert.equal(page.previewText(), baseline);

    // Now the applied profile is forgotten: picking "Ninguno" again opens no dialog:
    pickProfileOption(page, "");
    assert.equal(page.$("profileDialog").open, false);
  });

  test("/?profile=espana-sfn preselects and asks; /?profile=nope shows the notice; manual pick keeps URL", async () => {
    const preselected = await openBuilder({ url: "http://builder.test/?profile=espana-sfn" });
    assert.equal(preselected.$("profileId").value, "espana-sfn");
    assert.equal(preselected.document.querySelector("#profileCombo .combo-input").value, "España SFN");
    assert.equal(preselected.$("profileDialog").open, true);
    // Switch language while apply dialog is open:
    preselected.global('setLang("en")');
    assert.equal(preselected.$("profileDialogTitle").textContent, "Apply profile: España SFN");
    assert.equal(preselected.$("profileDialogBlocks").textContent, "LoRa radio, Channels, MQTT");
    preselected.$("profileConfirm").click();
    assert.equal(preselected.prefs().USERPREFS_MQTT_ENABLED, "1");
    assert.equal(preselected.prefs().USERPREFS_CHANNEL_0_PRECISION, "0");

    const missingEs = await openBuilder({ url: "http://builder.test/?profile=nope", lang: "es" });
    assert.equal(missingEs.$("profileId").value, "");
    assert.equal(missingEs.document.querySelector("#profileCombo .combo-input").value, "Ninguno");
    assert.equal(missingEs.$("profileDialog").open, false);
    assert.equal(missingEs.$("importNotice").hidden, false);
    assert.equal(missingEs.$("importNotice").textContent, "No existe el perfil nope.");

    const missingEn = await openBuilder({ url: "http://builder.test/?profile=nope", lang: "en" });
    assert.equal(missingEn.$("profileId").value, "");
    assert.equal(missingEn.document.querySelector("#profileCombo .combo-input").value, "None");
    assert.equal(missingEn.$("importNotice").textContent, "There is no profile nope.");

    const manual = await openBuilder({ url: "http://builder.test/" });
    pickProfileOption(manual, "espana-sfn");
    manual.$("profileConfirm").click();
    assert.equal(manual.window.location.href, "http://builder.test/");
  });

  test('search by tag ("spain", "sfnarrow") finds España SFN; "Ninguno"/"None" is first and selected; profile name is never translated', async () => {
    const page = await openBuilder({ lang: "es" });
    const panel = page.$("profilePanel");
    assert.equal(panel.querySelector("h2").textContent.trim(), "Perfil de malla");
    // Profile panel sits before "Firmware and device":
    assert.equal(panel.nextElementSibling.querySelector("[data-i18n='step1.title']") !== null, true);

    const esItems = Array.from(page.document.querySelectorAll("#profileCombo .combo-list li"), (li) => ({
      value: li.dataset.value,
      label: li.textContent.trim(),
      selected: li.getAttribute("aria-selected"),
      hasIcon: Boolean(li.querySelector("img.combo-icon")),
    }));
    assert.equal(esItems[0].value, "");
    assert.equal(esItems[0].label, "Ninguno");
    assert.equal(esItems[0].selected, "true");
    assert.equal(esItems[0].hasIcon, false);
    assert.equal(page.$("profileId").value, "");
    assert.equal(page.document.querySelector("#profileCombo .combo-input").value, "Ninguno");

    const esProfile = esItems.find((item) => item.value === "espana-sfn");
    assert.ok(esProfile);
    assert.equal(esProfile.label, "España SFN");
    assert.equal(esProfile.hasIcon, true);

    for (const tagQuery of ["spain", "sfnarrow", "meshtastic.es"]) {
      const hits = searchProfileCombo(page, tagQuery);
      assert.deepEqual(hits, [
        {
          value: "espana-sfn",
          label: "España SFN",
          icon: "/profiles/espana-sfn.png",
          alt: "",
        },
      ]);
    }
    assert.deepEqual(searchProfileCombo(page, "zzznoprofile"), []);

    // Switch to English: "Ninguno" -> "None", panel title translates, "España SFN" stays verbatim!
    page.global('setLang("en")');
    assert.equal(panel.querySelector("h2").textContent.trim(), "Mesh profile");
    assert.equal(page.$("profileId").value, "");
    assert.equal(page.document.querySelector("#profileCombo .combo-input").value, "None");
    const enItems = Array.from(page.document.querySelectorAll("#profileCombo .combo-list li"), (li) => ({
      value: li.dataset.value,
      label: li.textContent.trim(),
      selected: li.getAttribute("aria-selected"),
    }));
    assert.equal(enItems[0].label, "None");
    assert.equal(enItems[0].selected, "true");
    assert.equal(enItems.find((item) => item.value === "espana-sfn").label, "España SFN");
  });

  test("ZIP = preview: España SFN preview submitted to the real server is stored and zipped byte-identical", async () => {
    const page = await openBuilder({ firmware: "meshtastic", tag: "v2.8.3.65961e2", device: "heltec-v4" });
    page.set("longName", "Nodo Espana").set("shortName", "ESP");
    pickProfileOption(page, "espana-sfn");
    page.$("profileConfirm").click();

    assert.equal(page.statusError(), null);
    assert.deepEqual(page.commentedKeys(), []);
    const previewPrefs = page.prefs();
    const expectedRaw = canonicalStoredJson(previewPrefs);

    const [result] = serverRoundTrip([page.payload()]);
    assert.equal(result.error, undefined, result.error);
    assert.deepEqual(result.stored, previewPrefs);
    assert.deepEqual(result.zip, previewPrefs);
    assert.equal(result.storedRaw, expectedRaw);
    assert.equal(result.zipRaw, result.storedRaw);
  });

  test("every block reset gives the preview of a fresh page load, keeping node names (meshtastic 2.8.3 and 2.7.26)", async () => {
    for (const tag of ["v2.8.3.65961e2", "v2.7.26.54e0d8d"]) {
      const options = { firmware: "meshtastic", tag, device: "heltec-v4" };
      const fresh = (await openBuilder(options)).set("longName", NODE_NAMES.longName).set("shortName", NODE_NAMES.shortName);
      const expected = fresh.previewText();

      const page = (await openBuilder(options)).set("longName", NODE_NAMES.longName).set("shortName", NODE_NAMES.shortName);
      const blockIds = Object.keys(page.global("BLOCK_RESETS"));
      assert.ok(blockIds.length >= 9, `expected every settings block in BLOCK_RESETS, got ${blockIds}`);
      for (const blockId of blockIds) {
        mutateBlock(page, blockId);
        assert.notEqual(page.previewText(), expected, `${tag} ${blockId}: editing the block changed nothing`);

        page.global(`resetFormBlocks([${JSON.stringify(blockId)}]); updatePrefsPreview();`);
        assert.equal(page.previewText(), expected, `${tag} ${blockId}: reset differs from a fresh page load`);
        // Hidden controls too (e.g. fixed GPS fields behind an unticked box).
        assert.deepEqual(blockState(page, blockId), blockState(fresh, blockId), `${tag} ${blockId}: control values`);
        assert.equal(page.$("longName").value, NODE_NAMES.longName);
        assert.equal(page.$("shortName").value, NODE_NAMES.shortName);
      }
    }
  });
});
