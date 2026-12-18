// Acceptance and coverage tests for mesh profiles (static/profiles.js).
//
//   cd tests/frontend && npm test

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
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
let EMPTY_PROFILES_DIR = null;

// Every firmware fixture template listed in tests/fixtures/frontend/api.json.
const ALL_TEMPLATE_CASES = Object.keys(API.templates).map((key) => {
  const [firmware, tag] = key.split("@");
  return { firmware, tag };
});

function profileRows(page) {
  return Array.from(page.document.querySelectorAll("#profileList .profile-row"), (row) => ({
    id: row.dataset.profile,
    tagName: row.tagName,
    type: row.getAttribute("type"),
    name: row.querySelector(".profile-row-name").textContent.trim(),
    blocks: row.querySelector(".profile-row-blocks").textContent.trim(),
    icon: row.querySelector("img.profile-icon")?.getAttribute("src") ?? null,
    alt: row.querySelector("img.profile-icon")?.getAttribute("alt") ?? null,
  }));
}

function visibleProfileIds(page) {
  return Array.from(page.document.querySelectorAll("#profileList .profile-row:not([hidden])"), (row) => row.dataset.profile);
}

function openProfilePopup(page) {
  page.$("openProfile").click();
  assert.equal(page.$("profilePickerDialog").open, true);
}

function clickProfile(page, id) {
  if (!page.$("profilePickerDialog").open) openProfilePopup(page);
  const row = page.document.querySelector(`#profileList .profile-row[data-profile="${id}"]`);
  assert.ok(row, `missing profile row "${id}"`);
  row.click();
}

function searchProfiles(page, query) {
  const input = page.$("profileSearch");
  input.value = query;
  page.fire(input, "input");
  return visibleProfileIds(page);
}

function assertBrokenProfilesApiLeavesPageWorking(page) {
  assert.ok(page.global("state.versions.length") > 0);
  assert.ok(Object.keys(page.global("state.deviceLabels")).length > 0);
  assert.ok(page.$("deviceCombo").querySelectorAll(".combo-list li").length > 0);
  assert.ok(page.global("state.templateKeys.size") > 0);
  assert.equal(page.$("openProfile").hidden, true);
  assert.equal(page.statusError(), null);
  assert.deepEqual(page.errors, []);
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
  EMPTY_PROFILES_DIR = join(COMBINED_PROFILES_DIR, "empty");
  mkdirSync(EMPTY_PROFILES_DIR);
  copyFileSync(join(ROOT, "profiles", "spain-sfn.json"), join(COMBINED_PROFILES_DIR, "spain-sfn.json"));
  copyFileSync(join(FIXTURE_PROFILES_DIR, "us-preset.json"), join(COMBINED_PROFILES_DIR, "us-preset.json"));
  copyFileSync(join(FIXTURE_PROFILES_DIR, "canary-nulls.json"), join(COMBINED_PROFILES_DIR, "canary-nulls.json"));
});

after(() => {
  rmSync(COMBINED_PROFILES_DIR, { recursive: true, force: true });
});

describe("mesh profiles", () => {
  test("R1: profile button sits next to Import userPrefs", async () => {
    const page = await openBuilder({ lang: "es" });
    const importButton = page.$("openImport");
    const profileButton = page.$("openProfile");
    assert.ok(profileButton.closest(".import-bar"));
    assert.equal(importButton.nextElementSibling, profileButton);
    assert.equal(profileButton.tagName, "BUTTON");
    assert.equal(profileButton.getAttribute("type"), "button");
    assert.equal(profileButton.className, "btn btn-mini");
    assert.equal(profileButton.hidden, false);
    assert.equal(profileButton.textContent, "Elegir perfil");
    page.global('setLang("en")');
    assert.equal(profileButton.textContent, "Choose profile");

    assert.equal(page.$("profilePanel"), null);
    assert.equal(page.$("profileCombo"), null);
    assert.equal(page.$("profileDialog"), null);
  });

  test("R1: profile button is hidden with an empty catalog", async () => {
    const empty = await openBuilder({ profilesDir: EMPTY_PROFILES_DIR });
    assert.equal(empty.$("openProfile").hidden, true);
  });

  test("R2: popup opens with focus in the search box", async () => {
    const page = await openBuilder({ profilesDir: COMBINED_PROFILES_DIR, lang: "es" });
    openProfilePopup(page);

    assert.equal(page.document.activeElement, page.$("profileSearch"));
    assert.equal(page.$("profilePickerTitle").textContent, "Elegir perfil de malla");
    assert.equal(
      page.$("profilePickerDialog").querySelector("p").textContent,
      "Al elegir un perfil se rellenan sus ajustes; las secciones que toca vuelven antes a sus valores por defecto.",
    );
    assert.equal(page.$("profileCancel").textContent, "Cancelar");

    page.global('setLang("en")');
    assert.equal(page.$("profilePickerTitle").textContent, "Choose a mesh profile");
    assert.equal(
      page.$("profilePickerDialog").querySelector("p").textContent,
      "Choosing a profile fills in its settings; the sections it touches go back to their defaults first.",
    );
    assert.equal(page.$("profileCancel").textContent, "Cancel");
  });

  test("R2: each row shows icon and name, name identical in ES and EN", async () => {
    const page = await openBuilder({ profilesDir: COMBINED_PROFILES_DIR, lang: "es" });
    openProfilePopup(page);

    const expectedIds = readProfilesDir(COMBINED_PROFILES_DIR)
      .sort((a, b) => a.name.toLowerCase().localeCompare(b.name.toLowerCase()) || a.id.localeCompare(b.id))
      .map((profile) => profile.id);
    const esRows = profileRows(page);
    assert.deepEqual(
      esRows.map((row) => row.id),
      expectedIds,
    );
    assert.deepEqual(esRows.map((row) => row.id), ["spain-sfn", "canary-nulls", "us-preset"]);

    const spain = esRows.find((row) => row.id === "spain-sfn");
    assert.equal(spain.tagName, "BUTTON");
    assert.equal(spain.type, "button");
    assert.equal(spain.name, "España SFN");
    assert.equal(spain.icon, "/profiles/spain-sfn.png");
    assert.equal(spain.alt, "");
    assert.equal(spain.blocks, "Radio LoRa, Canales, MQTT");

    page.global('setLang("en")');
    const enRows = profileRows(page);
    assert.deepEqual(
      enRows.map((row) => row.name),
      esRows.map((row) => row.name),
    );
    const spainEn = enRows.find((row) => row.id === "spain-sfn");
    assert.equal(spainEn.name, "España SFN");
    assert.equal(spainEn.blocks, "LoRa radio, Channels, MQTT");
  });

  test("R2: search by tag and by name", async () => {
    const page = await openBuilder({ profilesDir: COMBINED_PROFILES_DIR, lang: "es" });
    openProfilePopup(page);

    for (const query of ["spain", "sfnarrow", "meshtastic.es"]) {
      assert.deepEqual(searchProfiles(page, query), ["spain-sfn"], query);
    }
    // The full name matches the normalised name, not any tag.
    assert.deepEqual(searchProfiles(page, "España SFN"), ["spain-sfn"]);
  });

  test("R2: no-match message", async () => {
    const page = await openBuilder({ profilesDir: COMBINED_PROFILES_DIR, lang: "es" });
    openProfilePopup(page);
    const before = page.previewText();

    assert.deepEqual(searchProfiles(page, "zzznoprofile"), []);
    assert.equal(page.$("profileNoMatch").hidden, false);
    assert.equal(page.$("profileNoMatch").textContent, "Ningún perfil coincide.");
    assert.equal(page.previewText(), before);

    page.global('setLang("en")');
    assert.equal(page.$("profileNoMatch").textContent, "No profile matches.");

    assert.equal(searchProfiles(page, "").length, 3);
    assert.equal(page.$("profileNoMatch").hidden, true);
  });

  test("R2: clicking a row applies, closes and shows the applied notice on every fixture template (or the unsupported-key notice)", async () => {
    const profiles = readProfilesDir(join(ROOT, "profiles"));
    assert.ok(profiles.length >= 1, "expected at least spain-sfn in profiles/");

    for (const profile of profiles) {
      for (const { firmware, tag } of ALL_TEMPLATE_CASES) {
        const page = await openBuilder({ firmware, tag });
        clickProfile(page, profile.id);
        assert.equal(page.$("profilePickerDialog").open, false);
        assert.equal(page.statusError(), null);

        const prefs = page.prefs();
        const noticeText = page.$("importNotice").hidden ? "" : page.$("importNotice").textContent;
        assert.ok(
          noticeText.startsWith(`Perfil aplicado: ${profile.name}.`),
          `${profile.id} on ${firmware}@${tag}: ${noticeText}`,
        );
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

  test("R2: profile A then B leaves nothing of A in the blocks either touches, and supports null and unsupported-key notices", async () => {
    const page = await openBuilder({ profilesDir: COMBINED_PROFILES_DIR });
    const freshDefaults = page.prefs();

    // Apply profile A (España SFN: manual LoRa, 1 channel SFNarrow precision 0, MQTT enabled + root topic).
    clickProfile(page, "spain-sfn");
    const afterA = page.prefs();
    assert.equal(afterA.USERPREFS_MQTT_ENABLED, "1");
    assert.equal(afterA.USERPREFS_MQTT_ROOT_TOPIC, "msh/EU_868");
    assert.equal(afterA.USERPREFS_LORACONFIG_USE_PRESET, "false");
    assert.equal(afterA.USERPREFS_CHANNEL_0_NAME, "SFNarrow");
    assert.equal(afterA.USERPREFS_CHANNEL_0_PRECISION, "0");

    // Now pick profile B (US MediumFast: preset LoRa, TX power 20, 2 channels, Fixed GPS, extra key, NO MQTT keys).
    clickProfile(page, "us-preset");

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
    clickProfile(page, "spain-sfn");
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
    clickProfile(page, "canary-nulls");
    const on27 = page.prefs();
    assert.equal(on27.USERPREFS_TZ_STRING, "WET0WEST,M3.5.0/1,M10.5.0");
    assert.equal("USERPREFS_MQTT_ADDRESS" in on27, false);
    assert.equal("USERPREFS_MQTT_USERNAME" in on27, false);
    assert.equal("USERPREFS_MQTT_PASSWORD" in on27, false);
    assert.equal("USERPREFS_CHANNEL_0_PSK" in on27, false);
    assert.equal(page.$("importNotice").hidden, false);
    assert.equal(page.$("importNotice").classList.contains("status-warn"), true);
    assert.match(page.$("importNotice").textContent, /^Perfil aplicado: ITU 70cm Quiet Test\./);
    assert.match(page.$("importNotice").textContent, /LORACONFIG_TX_POWER/);
    assert.match(page.$("importNotice").textContent, /CONFIG_LORA_REGION/);
  });

  test("R2: edits outside the touched blocks survive (node names, behaviour, WiFi)", async () => {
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

    clickProfile(page, "spain-sfn");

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
    assert.equal(page.prefs().USERPREFS_MQTT_ENABLED, "1");
    assert.equal(page.prefs().USERPREFS_CHANNEL_0_PRECISION, "0");
  });

  test("R2: Cancel and Escape leave the preview byte-identical (closing the dialog too)", async () => {
    const page = await openBuilder();
    page.set("longName", "Intacto").set("shortName", "INT");
    const before = page.previewText();

    // Escape when the dialog is closed is a no-op.
    page.document.dispatchEvent(
      new page.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }),
    );
    assert.equal(page.$("profilePickerDialog").open, false);
    assert.equal(page.previewText(), before);

    // Cancel button:
    openProfilePopup(page);
    page.$("profileCancel").click();
    assert.equal(page.$("profilePickerDialog").open, false);
    assert.equal(page.previewText(), before);

    // Escape key while dialog is open, and a non-Escape key leaves it open:
    openProfilePopup(page);
    page.document.dispatchEvent(new page.window.KeyboardEvent("keydown", { key: "a", bubbles: true }));
    assert.equal(page.$("profilePickerDialog").open, true);
    page.document.dispatchEvent(
      new page.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }),
    );
    assert.equal(page.$("profilePickerDialog").open, false);
    assert.equal(page.previewText(), before);

    // Closing the native dialog (its close event) also changes nothing:
    openProfilePopup(page);
    page.$("profilePickerDialog").close();
    page.fire(page.$("profilePickerDialog"), "close");
    assert.equal(page.$("profilePickerDialog").open, false);
    assert.equal(page.previewText(), before);

    // Filtering the list never touches the form either:
    openProfilePopup(page);
    searchProfiles(page, "spain");
    page.$("profileCancel").click();
    assert.equal(page.previewText(), before);
  });

  test("R3: /?profile=spain-sfn applies with no dialog", async () => {
    const direct = await openBuilder({ url: "http://builder.test/?profile=spain-sfn" });
    assert.equal(direct.$("profilePickerDialog").open, false);
    assert.equal(direct.prefs().USERPREFS_MQTT_ENABLED, "1");
    assert.equal(direct.prefs().USERPREFS_CHANNEL_0_PRECISION, "0");
    assert.equal(direct.$("importNotice").hidden, false);
    assert.equal(direct.$("importNotice").textContent, "Perfil aplicado: España SFN.");
    assert.equal(direct.window.location.href, "http://builder.test/?profile=spain-sfn");
  });

  test("R3: /?profile=nope shows the notice", async () => {
    const missingEs = await openBuilder({ url: "http://builder.test/?profile=nope", lang: "es" });
    assert.equal(missingEs.$("profilePickerDialog").open, false);
    assert.equal(missingEs.$("importNotice").hidden, false);
    assert.equal(missingEs.$("importNotice").textContent, "No existe el perfil nope.");
    assert.equal(missingEs.window.location.href, "http://builder.test/?profile=nope");

    const missingEn = await openBuilder({ url: "http://builder.test/?profile=nope", lang: "en" });
    assert.equal(missingEn.$("profilePickerDialog").open, false);
    assert.equal(missingEn.$("importNotice").textContent, "There is no profile nope.");
    assert.equal(missingEn.window.location.href, "http://builder.test/?profile=nope");
  });

  test("R3: choosing a profile by hand keeps the URL", async () => {
    const manual = await openBuilder({ url: "http://builder.test/" });
    clickProfile(manual, "spain-sfn");
    assert.equal(manual.$("profilePickerDialog").open, false);
    assert.equal(manual.window.location.href, "http://builder.test/");
  });

  test("R2: Enter on a focused row applies (Space too)", async () => {
    const page = await openBuilder({ profilesDir: COMBINED_PROFILES_DIR });
    openProfilePopup(page);
    for (const row of page.document.querySelectorAll("#profileList .profile-row")) {
      assert.equal(row.tagName, "BUTTON");
      assert.equal(row.getAttribute("type"), "button");
      row.focus();
      assert.equal(page.document.activeElement, row);
      for (const key of ["a", "Enter", " "]) {
        const event = new page.window.KeyboardEvent("keydown", { key, bubbles: true, cancelable: true });
        const notCancelled = row.dispatchEvent(event);
        assert.equal(event.defaultPrevented, false, key);
        assert.equal(notCancelled, true, key);
        assert.equal(page.$("profilePickerDialog").open, true, key);
      }
    }

    page.document.querySelector('#profileList .profile-row[data-profile="spain-sfn"]').click();
    assert.equal(page.$("profilePickerDialog").open, false);
    assert.equal(page.prefs().USERPREFS_MQTT_ENABLED, "1");
    assert.equal(page.$("importNotice").textContent, "Perfil aplicado: España SFN.");

    openProfilePopup(page);
    const usRow = page.document.querySelector('#profileList .profile-row[data-profile="us-preset"]');
    usRow.focus();
    usRow.click();
    assert.equal(page.$("profilePickerDialog").open, false);
    assert.equal(page.prefs().USERPREFS_CONFIG_LORA_REGION, "meshtastic_Config_LoRaConfig_RegionCode_US");
  });

  test("X1: /api/profiles answering 500 keeps the page working and the button hidden", async () => {
    const page = await openBuilder({ profilesApi: { status: 500, json: { error: "boom" } } });
    assertBrokenProfilesApiLeavesPageWorking(page);
  });

  test("X1: /api/profiles answering 400 keeps the page working and the button hidden", async () => {
    const page = await openBuilder({ profilesApi: { status: 400, json: { error: "bad request" } } });
    assertBrokenProfilesApiLeavesPageWorking(page);
  });

  test("X1: /api/profiles answering non-JSON keeps the page working and the button hidden", async () => {
    const page = await openBuilder({ profilesApi: { status: 200, text: "<html>not json</html>" } });
    assertBrokenProfilesApiLeavesPageWorking(page);
  });

  test("X1: /api/profiles network error keeps the page working and the button hidden", async () => {
    const page = await openBuilder({ profilesApi: { reject: true } });
    assertBrokenProfilesApiLeavesPageWorking(page);
  });

  test("X1: /api/profiles answering JSON without a profiles array keeps the page working and the button hidden", async () => {
    for (const json of [null, { profiles: "not-an-array" }]) {
      const page = await openBuilder({ profilesApi: { status: 200, json } });
      assertBrokenProfilesApiLeavesPageWorking(page);
    }
  });

  test("X2: short name ABCDE then España SFN shows the applied notice plus the form error as a warning", async () => {
    const page = await openBuilder({ profilesDir: COMBINED_PROFILES_DIR });
    page.set("shortName", "ABCDE");
    clickProfile(page, "spain-sfn");
    const notice = page.$("importNotice");
    assert.ok(notice.textContent.startsWith("Perfil aplicado: España SFN."));
    assert.ok(notice.textContent.includes("El nombre corto no puede superar 4 bytes."));
    assert.equal(notice.classList.contains("status-warn"), true);
    assert.deepEqual(page.errors, []);
  });

  test("X2: invalid field, España SFN, fix the name, then us-preset equals a fresh page with us-preset", async () => {
    const invalid = await openBuilder({ profilesDir: COMBINED_PROFILES_DIR });
    invalid.set("longName", "Nodo Prueba").set("shortName", "ABCDE");
    clickProfile(invalid, "spain-sfn");
    invalid.set("shortName", "PRUE");
    clickProfile(invalid, "us-preset");

    const fresh = await openBuilder({ profilesDir: COMBINED_PROFILES_DIR });
    fresh.set("longName", "Nodo Prueba").set("shortName", "PRUE");
    clickProfile(fresh, "us-preset");

    assert.equal(invalid.previewText(), fresh.previewText());
    assert.deepEqual(invalid.errors, []);
  });

  test("X2: applyUrlProfile with an invalid field still applies and warns", async () => {
    const page = await openBuilder({ url: "http://builder.test/?profile=spain-sfn" });
    page.set("shortName", "ABCDE");
    page.global("applyUrlProfile()");
    const notice = page.$("importNotice");
    assert.ok(notice.textContent.startsWith("Perfil aplicado: España SFN."));
    assert.ok(notice.textContent.includes("El nombre corto no puede superar 4 bytes."));
    assert.equal(notice.classList.contains("status-warn"), true);
    assert.deepEqual(page.errors, []);
  });

  test("X2: a throwing preview refresh still shows the applied notice as a warning", async () => {
    const page = await openBuilder();
    page.window.__originalUpdatePrefsPreview = page.global("updatePrefsPreview");
    page.global(
      "updatePrefsPreview = () => { if (appliedProfile) throw new Error('preview failed'); return window.__originalUpdatePrefsPreview(); };",
    );
    clickProfile(page, "spain-sfn");
    const notice = page.$("importNotice");
    assert.ok(notice.textContent.startsWith("Perfil aplicado: España SFN."));
    assert.ok(notice.textContent.includes("preview failed"));
    assert.equal(notice.classList.contains("status-warn"), true);
    assert.deepEqual(page.errors, []);
  });

  test("X4.1: search finds España SFN by espana, españa, spain, sfn and spain-sfn", async () => {
    const page = await openBuilder({ profilesDir: COMBINED_PROFILES_DIR, lang: "es" });
    openProfilePopup(page);
    for (const query of ["espana", "españa", "spain", "sfn", "spain-sfn"]) {
      assert.deepEqual(searchProfiles(page, query), ["spain-sfn"], query);
    }
  });

  test("X4.6: a preset profile without channel keys renames channel 0 like picking the preset by hand", async () => {
    const dir = mkdtempSync(join(tmpdir(), "mfb-preset-profile-"));
    try {
      writeFileSync(
        join(dir, "short-fast.json"),
        JSON.stringify({
          name: "Short Fast Test",
          tags: ["short"],
          config: {
            USERPREFS_CONFIG_LORA_REGION: "meshtastic_Config_LoRaConfig_RegionCode_EU_868",
            USERPREFS_LORACONFIG_MODEM_PRESET: "meshtastic_Config_LoRaConfig_ModemPreset_SHORT_FAST",
          },
        }),
      );
      const applied = await openBuilder({ profilesDir: dir });
      clickProfile(applied, "short-fast");
      const fresh = await openBuilder();
      fresh.set("modemPreset", "meshtastic_Config_LoRaConfig_ModemPreset_SHORT_FAST");
      assert.equal(fresh.prefs().USERPREFS_CHANNEL_0_NAME, "ShortFast");
      assert.equal(applied.prefs().USERPREFS_CHANNEL_0_NAME, fresh.prefs().USERPREFS_CHANNEL_0_NAME);
      assert.deepEqual(applied.errors, []);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  test("ZIP = preview: España SFN preview submitted to the real server is stored and zipped byte-identical", async () => {
    const page = await openBuilder({ firmware: "meshtastic", tag: "v2.8.3.65961e2", device: "heltec-v4" });
    page.set("longName", "Nodo Espana").set("shortName", "ESP");
    clickProfile(page, "spain-sfn");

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

  test("P3: different mismatch and preview errors are both shown", async () => {
    const page = await openBuilder();
    page.window.__originalImportMismatches = page.global("importMismatches");
    page.global(
      "importMismatches = (...args) => { if (appliedProfile) throw new Error('mismatch failed'); return window.__originalImportMismatches(...args); };",
    );
    page.window.__originalUpdatePrefsPreview = page.global("updatePrefsPreview");
    page.global(
      "updatePrefsPreview = () => { if (appliedProfile) throw new Error('preview failed'); return window.__originalUpdatePrefsPreview(); };",
    );
    clickProfile(page, "spain-sfn");
    const notice = page.$("importNotice");
    assert.ok(notice.textContent.startsWith("Perfil aplicado: España SFN."));
    const mismatchAt = notice.textContent.indexOf("mismatch failed");
    const previewAt = notice.textContent.indexOf("preview failed");
    assert.ok(mismatchAt >= 0);
    assert.ok(previewAt > mismatchAt);
    assert.equal(notice.classList.contains("status-warn"), true);
    assert.deepEqual(page.errors, []);
  });

  test("P3: the same error from both checks is shown once", async () => {
    const page = await openBuilder({ profilesDir: COMBINED_PROFILES_DIR });
    page.set("shortName", "ABCDE");
    clickProfile(page, "spain-sfn");
    const notice = page.$("importNotice");
    assert.equal(notice.textContent.split("El nombre corto no puede superar 4 bytes.").length - 1, 1);
  });

  test("P5: a search of only symbols shows no rows and the no-match line", async () => {
    const page = await openBuilder({ profilesDir: COMBINED_PROFILES_DIR, lang: "es" });
    openProfilePopup(page);
    assert.deepEqual(searchProfiles(page, "!!!"), []);
    assert.equal(page.$("profileNoMatch").hidden, false);
    assert.equal(searchProfiles(page, "   ").length, 3);
    assert.equal(page.$("profileNoMatch").hidden, true);
    assert.deepEqual(searchProfiles(page, "espana"), ["spain-sfn"]);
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
