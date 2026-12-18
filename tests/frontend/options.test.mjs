// Every option of the builder form, checked against the userPrefs.jsonc it
// produces. The page (static/index.html + its scripts) runs in jsdom against API
// answers captured from the public instance; each case is then sent through the
// real server path (validation, template merge, code options, fake worker) and
// the userPrefs.jsonc inside the ZIP must equal the preview the user saw.
//
//   cd tests/frontend && npm ci && npm test

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { join } from "node:path";
import { after, before, describe, test } from "node:test";
import { FIRMWARE_CASES, ROOT, openBuilder } from "./harness.mjs";

const PRESET = "meshtastic_Config_LoRaConfig_ModemPreset_";
const MANUAL = {
  USERPREFS_LORACONFIG_USE_PRESET: "false",
  USERPREFS_LORACONFIG_BANDWIDTH: "62",
  USERPREFS_LORACONFIG_SPREAD_FACTOR: "7",
  USERPREFS_LORACONFIG_CODING_RATE: "5",
  USERPREFS_LORACONFIG_CHANNEL_NUM: "0",
  USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY: "869.618",
};
const MANUAL_KEYS = Object.keys(MANUAL);
const ADMIN_KEY_B64 = "AQIDBAUGBwgJCgsMDQ4PEBESExQVFhcYGRobHB0eHyA=";
const ADMIN_KEY_BYTES = `{ ${Array.from({ length: 32 }, (_v, i) => `0x${(i + 1).toString(16).padStart(2, "0")}`).join(", ")} }`;

// What the radio ends up using, read the way NodeDB::installDefaultConfig does.
function radioOf(prefs) {
  if (prefs.USERPREFS_LORACONFIG_USE_PRESET === "false") {
    return {
      manual: true,
      bandwidth: prefs.USERPREFS_LORACONFIG_BANDWIDTH,
      spreadFactor: prefs.USERPREFS_LORACONFIG_SPREAD_FACTOR,
      codingRate: prefs.USERPREFS_LORACONFIG_CODING_RATE,
      slot: prefs.USERPREFS_LORACONFIG_CHANNEL_NUM,
      frequency: prefs.USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY,
    };
  }
  return { manual: false, preset: prefs.USERPREFS_LORACONFIG_MODEM_PRESET || `${PRESET}LONG_FAST` };
}

// Every case is checked in the page right away and queued for one batched
// server round trip at the end (one Python process instead of hundreds).
const roundTrips = [];

function serverRoundTrip(cases) {
  const out = execFileSync("python3", ["-B", join(ROOT, "tests", "frontend", "server_roundtrip.py")], {
    input: JSON.stringify(cases.map((item) => item.payload)),
    encoding: "utf8",
    maxBuffer: 64 * 1024 * 1024,
  });
  return JSON.parse(out);
}

async function check(page, label) {
  assert.equal(page.statusError(), null, `${label}: the page reports an error`);
  assert.deepEqual(page.commentedKeys(), [], `${label}: settings written as comments never reach the firmware`);
  const prefs = page.prefs();
  roundTrips.push({ label, payload: { ...page.payload() }, preview: prefs, ui: uiRadio(page) });
  return prefs;
}

function uiRadio(page) {
  const manual = page.global("customLoraActive()");
  if (!manual) return { manual: false, preset: page.$("modemPreset").value };
  return {
    manual: true,
    bandwidth: page.$("loraBandwidth").value,
    spreadFactor: page.$("loraSpreadFactor").value,
    codingRate: page.$("loraCodingRate").value,
    slot: page.$("loraChannelNum").value,
    frequency: String(Number(page.$("loraOverrideFreq").value)),
  };
}
// An empty slot field in manual LoRa mode means 0 (automatic), which is what
// the preview carries and the firmware runs.
const rawUiRadio = uiRadio;
uiRadio = (page) => {
  const radio = rawUiRadio(page);
  if (!radio.manual) return radio;
  const shown = page.$("loraChannelNum").disabled ? "" : radio.slot;
  return { ...radio, slot: shown === "" ? "0" : shown };
};

async function named(options = {}) {
  const page = await openBuilder(options);
  page.set("longName", "Nodo Test").set("shortName", "TST");
  return page;
}

describe("manual LoRa (the reported bug)", () => {
  for (const { firmware, tag } of FIRMWARE_CASES.filter((item) => item.tag !== "v2.7.26.54e0d8d")) {
    test(`${firmware} ${tag || "branch"}: ticked by default, written as real entries, no preset`, async () => {
      const page = await named({ firmware, tag });
      assert.equal(page.$("customLoraEnabled").checked, true);
      const prefs = await check(page, `${firmware} manual default`);
      for (const [key, value] of Object.entries(MANUAL)) assert.equal(prefs[key], value, key);
      assert.equal("USERPREFS_LORACONFIG_MODEM_PRESET" in prefs, false, "a preset next to manual LoRa says the wrong radio");
      assert.deepEqual(page.payload().codeOptions.customLora, {
        bandwidthKhz: 62,
        spreadFactor: 7,
        codingRate: 5,
        channelNum: 0,
        overrideFrequencyMhz: 869.618,
      });
    });

    test(`${firmware} ${tag || "branch"}: unticked writes the chosen preset and no manual key`, async () => {
      const page = await named({ firmware, tag });
      page.set("customLoraEnabled", false);
      assert.equal(page.$("modemPreset").disabled, false);
      page.set("modemPreset", `${PRESET}MEDIUM_FAST`);
      const prefs = await check(page, `${firmware} preset`);
      assert.equal(prefs.USERPREFS_LORACONFIG_MODEM_PRESET, `${PRESET}MEDIUM_FAST`);
      for (const key of MANUAL_KEYS) assert.equal(key in prefs, false, key);
      assert.equal(page.payload().codeOptions?.customLora, undefined);
    });

    test(`${firmware} ${tag || "branch"}: ticking it back brings the manual keys back`, async () => {
      const page = await named({ firmware, tag });
      page.set("customLoraEnabled", false).set("customLoraEnabled", true);
      const prefs = await check(page, `${firmware} manual again`);
      for (const [key, value] of Object.entries(MANUAL)) assert.equal(prefs[key], value, key);
      assert.equal("USERPREFS_LORACONFIG_MODEM_PRESET" in prefs, false);
    });
  }

  test("every manual field reaches its key", async () => {
    const page = await named();
    const spec = page.global("state.buildOptions.customLora.fields");
    for (const bw of spec.bandwidthKhz.choices) {
      page.set("loraBandwidth", bw);
      assert.equal((await check(page, `bw ${bw}`)).USERPREFS_LORACONFIG_BANDWIDTH, String(bw));
    }
    for (let sf = spec.spreadFactor.min; sf <= spec.spreadFactor.max; sf += 1) {
      page.set("loraSpreadFactor", sf);
      assert.equal((await check(page, `sf ${sf}`)).USERPREFS_LORACONFIG_SPREAD_FACTOR, String(sf));
    }
    for (let cr = spec.codingRate.min; cr <= spec.codingRate.max; cr += 1) {
      page.set("loraCodingRate", cr);
      assert.equal((await check(page, `cr ${cr}`)).USERPREFS_LORACONFIG_CODING_RATE, String(cr));
    }
    for (const slot of [0, 1, 255]) {
      page.set("loraChannelNum", slot);
      assert.equal((await check(page, `slot ${slot}`)).USERPREFS_LORACONFIG_CHANNEL_NUM, String(slot));
    }
    for (const mhz of ["0", "868.1", "869.525"]) {
      page.set("loraOverrideFreq", mhz);
      assert.equal((await check(page, `freq ${mhz}`)).USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY, mhz);
    }
  });

  test("2.7.26 (patched firmware): same keys, legacy OK-to-MQTT macro", async () => {
    const page = await named({ firmware: "meshtastic", tag: "v2.7.26.54e0d8d" });
    let prefs = await check(page, "2.7.26 manual");
    for (const [key, value] of Object.entries(MANUAL)) assert.equal(prefs[key], value, key);
    assert.equal("USERPREFS_LORACONFIG_MODEM_PRESET" in prefs, false);
    assert.equal(prefs.USERPREFS_CONFIG_LORA_OK_TO_MQTT, "true");
    page.set("okToMqtt", false);
    assert.equal((await check(page, "2.7.26 okToMqtt off")).USERPREFS_CONFIG_LORA_OK_TO_MQTT, "false");
    page.set("customLoraEnabled", false).set("modemPreset", `${PRESET}SHORT_FAST`);
    prefs = await check(page, "2.7.26 preset");
    assert.equal(prefs.USERPREFS_LORACONFIG_MODEM_PRESET, `${PRESET}SHORT_FAST`);
    for (const key of MANUAL_KEYS) assert.equal(key in prefs, false, key);
  });
});

describe("LoRa panel", () => {
  test("every region", async () => {
    const page = await named();
    for (const option of Array.from(page.$("loraRegion").options)) {
      page.set("loraRegion", option.value);
      assert.equal((await check(page, option.value)).USERPREFS_CONFIG_LORA_REGION, option.value);
    }
  });

  test("every modem preset, manual LoRa off", async () => {
    const page = await named();
    page.set("customLoraEnabled", false);
    for (const option of Array.from(page.$("modemPreset").options)) {
      page.set("modemPreset", option.value);
      assert.equal((await check(page, option.value)).USERPREFS_LORACONFIG_MODEM_PRESET, option.value);
    }
  });

  test("TX power: typed value, empty leaves the key out", async () => {
    const page = await named();
    page.set("loraTxPower", "22");
    assert.equal((await check(page, "tx 22")).USERPREFS_LORACONFIG_TX_POWER, "22");
    page.set("loraTxPower", "");
    assert.equal("USERPREFS_LORACONFIG_TX_POWER" in (await check(page, "tx empty")), false);
  });

  test("ignore MQTT and OK to MQTT (native on 2.8)", async () => {
    const page = await named();
    for (const value of [true, false]) {
      page.set("ignoreMqtt", value).set("okToMqtt", value);
      const prefs = await check(page, `mqtt flags ${value}`);
      assert.equal(prefs.USERPREFS_CONFIG_LORA_IGNORE_MQTT, String(value));
      assert.equal(prefs.USERPREFS_CONFIG_LORA_CONFIG_OK_TO_MQTT, String(value));
    }
  });
});

describe("node and behaviour", () => {
  test("names and time zone", async () => {
    const page = await named();
    page.set("longName", "Azotea Norte").set("shortName", "AZN").set("tzString", "WET0WEST,M3.5.0/1,M10.5.0");
    const prefs = await check(page, "names");
    assert.equal(prefs.USERPREFS_CONFIG_OWNER_LONG_NAME, "Azotea Norte");
    assert.equal(prefs.USERPREFS_CONFIG_OWNER_SHORT_NAME, "AZN");
    assert.equal(prefs.USERPREFS_TZ_STRING, "WET0WEST,M3.5.0/1,M10.5.0");
  });

  test("every role and rebroadcast mode", async () => {
    const page = await named();
    for (const option of Array.from(page.$("deviceRole").options)) {
      page.set("deviceRole", option.value);
      assert.equal((await check(page, option.value)).USERPREFS_CONFIG_DEVICE_ROLE, option.value);
    }
    for (const option of Array.from(page.$("rebroadcastMode").options)) {
      page.set("rebroadcastMode", option.value);
      assert.equal((await check(page, option.value)).USERPREFS_CONFIG_DEVICE_REBROADCAST_MODE, option.value);
    }
  });

  test("node info and telemetry intervals", async () => {
    const page = await named();
    page.set("nodeInfoSecs", "7200").set("deviceTelemInterval", "1800");
    let prefs = await check(page, "intervals");
    assert.equal(prefs.USERPREFS_CONFIG_DEVICE_NODE_INFO_BROADCAST_SECS, "7200");
    assert.equal(prefs.USERPREFS_CONFIG_DEVICE_TELEM_UPDATE_INTERVAL, "1800");
    page.set("nodeInfoSecs", "").set("deviceTelemInterval", "");
    prefs = await check(page, "intervals empty");
    assert.equal("USERPREFS_CONFIG_DEVICE_NODE_INFO_BROADCAST_SECS" in prefs, false);
    assert.equal("USERPREFS_CONFIG_DEVICE_TELEM_UPDATE_INTERVAL" in prefs, false);
  });
});

describe("channels", () => {
  test("primary channel fields", async () => {
    const page = await named();
    const row = (field) => page.document.querySelector(`.channel-row[data-index="0"] [data-field="${field}"]`);
    let prefs = await check(page, "channel default");
    assert.equal(prefs.USERPREFS_CHANNELS_TO_WRITE, "1");
    assert.equal(prefs.USERPREFS_CHANNEL_0_NAME, "SFNarrow");
    assert.equal(prefs.USERPREFS_CHANNEL_0_PSK, "{ 0x01 }");
    assert.equal(prefs.USERPREFS_CHANNEL_0_PRECISION, "14");
    row("name").value = "Madrid";
    page.fire(row("name"), "input");
    row("psk").value = "AQIDBA==";
    page.fire(row("psk"), "input");
    row("precision").value = "0";
    page.fire(row("precision"), "input");
    for (const field of ["uplink", "downlink", "muted"]) {
      row(field).checked = !row(field).checked;
      page.fire(row(field), "change");
    }
    prefs = await check(page, "channel edited");
    assert.equal(prefs.USERPREFS_CHANNEL_0_NAME, "Madrid");
    assert.equal(prefs.USERPREFS_CHANNEL_0_PSK, "{ 0x01, 0x02, 0x03, 0x04 }");
    assert.equal(prefs.USERPREFS_CHANNEL_0_PRECISION, "0");
    assert.equal(prefs.USERPREFS_CHANNEL_0_UPLINK_ENABLED, "false");
    assert.equal(prefs.USERPREFS_CHANNEL_0_DOWNLINK_ENABLED, "false");
    assert.equal(prefs.USERPREFS_CHANNEL_0_IS_MUTED, "true");
  });

  test("more channels up to the firmware's cap", async () => {
    const page = await named();
    const cap = page.global("state.maxChannels");
    assert.equal(cap, 8);
    for (let i = 1; i < cap; i += 1) page.$("addChannel").click();
    const prefs = await check(page, "8 channels");
    assert.equal(prefs.USERPREFS_CHANNELS_TO_WRITE, "8");
    for (let i = 0; i < cap; i += 1) assert.ok(`USERPREFS_CHANNEL_${i}_NAME` in prefs, `channel ${i}`);
    assert.equal(page.$("addChannel").disabled, true);
  });

  test("a preset name follows the preset while the name is untouched", async () => {
    const page = await named();
    page.set("customLoraEnabled", false).set("modemPreset", `${PRESET}LONG_FAST`);
    page.set("modemPreset", `${PRESET}MEDIUM_SLOW`);
    assert.equal((await check(page, "preset channel name")).USERPREFS_CHANNEL_0_NAME, "MediumSlow");
  });
});

describe("radios", () => {
  test("Bluetooth PIN: typed value, empty leaves the key out", async () => {
    const page = await named();
    page.set("blePin", "654321");
    assert.equal((await check(page, "pin")).USERPREFS_FIXED_BLUETOOTH, "654321");
    page.set("blePin", "");
    assert.equal("USERPREFS_FIXED_BLUETOOTH" in (await check(page, "pin empty")), false);
  });

  test("WiFi on an ESP32 board", async () => {
    const page = await named({ device: "heltec-v4" });
    page.set("wifiEnabled", true).set("wifiSsid", "MiCasa").set("wifiPsk", "clave-larga-123");
    const prefs = await check(page, "wifi");
    assert.equal(prefs.USERPREFS_NETWORK_WIFI_ENABLED, "true");
    assert.equal(prefs.USERPREFS_NETWORK_WIFI_SSID, "MiCasa");
    assert.equal(prefs.USERPREFS_NETWORK_WIFI_PSK, "clave-larga-123");
  });

  test("no WiFi keys on an nRF52 board, whatever is typed", async () => {
    const page = await named({ device: "heltec-v4" });
    page.set("wifiEnabled", true).set("wifiSsid", "MiCasa").set("wifiPsk", "clave-larga-123");
    await page.selectDevice("nrf52-promicro-diy");
    const prefs = await check(page, "wifi nrf52");
    for (const key of ["USERPREFS_NETWORK_WIFI_ENABLED", "USERPREFS_NETWORK_WIFI_SSID", "USERPREFS_NETWORK_WIFI_PSK"]) {
      assert.equal(key in prefs, false, key);
    }
  });
});

describe("MQTT", () => {
  test("every MQTT field", async () => {
    const page = await named();
    page
      .set("mqttEnabled", true)
      .set("mqttAddress", "mqtt.example.org")
      .set("mqttUsername", "usuario")
      .set("mqttPassword", "secreto")
      .set("mqttRootTopic", "msh/ES")
      .set("mqttEncryption", false)
      .set("mqttTls", true);
    let prefs = await check(page, "mqtt");
    assert.equal(prefs.USERPREFS_MQTT_ENABLED, "1");
    assert.equal(prefs.USERPREFS_MQTT_ADDRESS, "'mqtt.example.org'");
    assert.equal(prefs.USERPREFS_MQTT_USERNAME, "usuario");
    assert.equal(prefs.USERPREFS_MQTT_PASSWORD, "secreto");
    assert.equal(prefs.USERPREFS_MQTT_ROOT_TOPIC, "msh/ES");
    assert.equal(prefs.USERPREFS_MQTT_ENCRYPTION_ENABLED, "false");
    assert.equal(prefs.USERPREFS_MQTT_TLS_ENABLED, "true");
    page.set("mqttEnabled", false).set("mqttAddress", "").set("mqttUsername", "").set("mqttPassword", "").set("mqttRootTopic", "");
    prefs = await check(page, "mqtt empty");
    for (const key of ["ENABLED", "ADDRESS", "USERNAME", "PASSWORD", "ROOT_TOPIC"]) {
      assert.equal(`USERPREFS_MQTT_${key}` in prefs, false, key);
    }
  });
});

describe("position", () => {
  test("every GPS mode and the intervals", async () => {
    const page = await named();
    for (const option of Array.from(page.$("gpsMode").options)) {
      page.set("gpsMode", option.value);
      assert.equal((await check(page, option.value)).USERPREFS_CONFIG_GPS_MODE, option.value);
    }
    page.set("gpsUpdateInterval", "120").set("positionBroadcastInterval", "3600");
    page.set("smartPosition", true).set("blockPositionOnEvent", true);
    const prefs = await check(page, "position");
    assert.equal(prefs.USERPREFS_CONFIG_GPS_UPDATE_INTERVAL, "120");
    assert.equal(prefs.USERPREFS_CONFIG_POSITION_BROADCAST_INTERVAL, "3600");
    assert.equal(prefs.USERPREFS_CONFIG_SMART_POSITION_ENABLED, "true");
    assert.equal(prefs.USERPREFS_BLOCK_POSITION_ON_EVENT_CHANNEL, "1");
  });

  test("fixed position", async () => {
    const page = await named();
    page.set("fixedGpsEnabled", true).set("fixedGpsLat", "40.4168").set("fixedGpsLon", "-3.7038").set("fixedGpsAlt", "667");
    let prefs = await check(page, "fixed gps");
    assert.equal(prefs.USERPREFS_FIXED_GPS, "");
    assert.equal(prefs.USERPREFS_FIXED_GPS_LAT, "40.4168");
    assert.equal(prefs.USERPREFS_FIXED_GPS_LON, "-3.7038");
    assert.equal(prefs.USERPREFS_FIXED_GPS_ALT, "667");
    page.set("fixedGpsEnabled", false);
    prefs = await check(page, "fixed gps off");
    for (const key of ["", "_LAT", "_LON", "_ALT"]) assert.equal(`USERPREFS_FIXED_GPS${key}` in prefs, false, key);
  });
});

describe("security", () => {
  test("admin keys, signature policy and managed mode", async () => {
    const page = await named();
    page.set("adminKey", ADMIN_KEY_B64).set("adminKey1", ADMIN_KEY_B64).set("adminKey2", ADMIN_KEY_B64);
    page.set("securityIsManaged", true);
    for (const option of Array.from(page.$("signaturePolicy").options)) {
      page.set("signaturePolicy", option.value);
      const prefs = await check(page, option.value);
      assert.equal(prefs.USERPREFS_CONFIG_SECURITY_PACKET_SIGNATURE_POLICY, option.value);
      for (const n of [0, 1, 2]) assert.equal(prefs[`USERPREFS_USE_ADMIN_KEY_${n}`], ADMIN_KEY_BYTES);
      assert.equal(prefs.USERPREFS_CONFIG_SECURITY_IS_MANAGED, "true");
    }
  });

  test("managed mode is dropped without an admin key", async () => {
    const page = await named();
    page.set("adminKey", ADMIN_KEY_B64).set("securityIsManaged", true).set("adminKey", "");
    const prefs = await check(page, "managed no key");
    assert.equal("USERPREFS_CONFIG_SECURITY_IS_MANAGED" in prefs, false);
    assert.equal("USERPREFS_USE_ADMIN_KEY_0" in prefs, false);
  });
});

describe("other config values", () => {
  test("a free-form key lands as typed", async () => {
    const page = await named();
    page.$("addExtraPref").click();
    const root = page.document.querySelector("#extraRows .combo");
    const keys = Array.from(root.querySelectorAll("li[data-value]"), (li) => li.dataset.value);
    assert.ok(keys.length > 0, "no free-form keys offered");
    const chosen = keys.includes("USERPREFS_LORA_TX_DISABLED") ? "USERPREFS_LORA_TX_DISABLED" : keys[0];
    const key = root.querySelector('.combo-value[data-field="key"]');
    key.value = chosen;
    page.fire(key, "change");
    const value = page.document.querySelector('#extraRows input[data-field="value"]');
    value.value = "1";
    page.fire(value, "input");
    assert.equal((await check(page, "extra"))[chosen], "1");
    // The free-form list never offers a key a dedicated control already writes.
    for (const owned of [...MANUAL_KEYS, "USERPREFS_LORACONFIG_MODEM_PRESET", "USERPREFS_CONFIG_LORA_CONFIG_OK_TO_MQTT"]) {
      assert.equal(keys.includes(owned), false, owned);
    }
  });
});

describe("import", () => {
  for (const manual of [true, false]) {
    test(`a saved preview imports back to the same preview (manual LoRa ${manual ? "on" : "off"})`, async () => {
      const page = await named();
      page.set("customLoraEnabled", manual);
      if (manual) page.set("loraBandwidth", 250).set("loraSpreadFactor", 11).set("loraChannelNum", 20);
      else page.set("modemPreset", `${PRESET}SHORT_TURBO`);
      page.set("deviceRole", "meshtastic_Config_DeviceConfig_Role_CLIENT_MUTE").set("blePin", "123456");
      const saved = page.previewText();
      const fresh = await named();
      fresh.$("importText").value = saved;
      fresh.global("runImport()");
      fresh.set("longName", "Nodo Test").set("shortName", "TST");
      assert.equal(fresh.$("customLoraEnabled").checked, manual);
      assert.equal(fresh.previewText(), saved);
      assert.equal(fresh.$("importNotice").classList.contains("status-warn"), false, fresh.$("importNotice").textContent);
    });
  }

  test("an old preview (preset + commented manual keys) imports as manual LoRa, without a warning", async () => {
    const page = await named();
    const old = `{
  "USERPREFS_LORACONFIG_MODEM_PRESET": "${PRESET}LONG_FAST",
  "USERPREFS_CONFIG_LORA_REGION": "meshtastic_Config_LoRaConfig_RegionCode_EU_868"

  // Opciones avanzadas, el servidor las inyecta al compilar:
  // "USERPREFS_LORACONFIG_USE_PRESET": "false"
  // "USERPREFS_LORACONFIG_BANDWIDTH": "125"
  // "USERPREFS_LORACONFIG_SPREAD_FACTOR": "9"
  // "USERPREFS_LORACONFIG_CODING_RATE": "6"
  // "USERPREFS_LORACONFIG_CHANNEL_NUM": "7"
  // "USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY": "869.5"
}`;
    page.$("importText").value = old;
    page.global("runImport()");
    page.set("longName", "Nodo Test").set("shortName", "TST");
    assert.equal(page.$("customLoraEnabled").checked, true);
    const prefs = await check(page, "old import");
    assert.equal(prefs.USERPREFS_LORACONFIG_BANDWIDTH, "125");
    assert.equal(prefs.USERPREFS_LORACONFIG_SPREAD_FACTOR, "9");
    assert.equal(prefs.USERPREFS_LORACONFIG_CHANNEL_NUM, "7");
    assert.equal("USERPREFS_LORACONFIG_MODEM_PRESET" in prefs, false);
    assert.equal(page.$("importNotice").classList.contains("status-warn"), false, page.$("importNotice").textContent);
  });
});

describe("server round trip", () => {
  let results;
  before(() => {
    results = serverRoundTrip(roundTrips);
  });

  test("every case is accepted and its ZIP ships exactly the preview", () => {
    assert.ok(roundTrips.length > 100, `only ${roundTrips.length} cases collected`);
    results.forEach((result, index) => {
      const { label, preview, ui } = roundTrips[index];
      assert.equal(result.error, undefined, `${label}: server refused it: ${result.error}`);
      assert.deepEqual(result.zip, preview, `${label}: ZIP userPrefs.jsonc differs from the preview`);
      assert.deepEqual(radioOf(result.zip), ui, `${label}: the radio would not run what the form shows`);
    });
  });

  test("prefsJsonc cannot carry the manual LoRa keys without codeOptions", () => {
    const base = roundTrips.find((item) => item.payload.codeOptions?.customLora);
    const { codeOptions, ...withoutOptions } = base.payload;
    const [result] = serverRoundTrip([{ payload: withoutOptions }]);
    assert.match(result.error || "", /USERPREFS_LORACONFIG_(USE_PRESET|BANDWIDTH|SPREAD_FACTOR|CODING_RATE|OVERRIDE_FREQUENCY)/);
  });

  test("the server's own value wins over a tampered prefsJsonc", () => {
    const base = roundTrips.find((item) => item.payload.codeOptions?.customLora);
    const tampered = {
      ...base.payload,
      prefsJsonc: base.payload.prefsJsonc.replace('"USERPREFS_LORACONFIG_BANDWIDTH": "62"', '"USERPREFS_LORACONFIG_BANDWIDTH": "500"'),
    };
    assert.notEqual(tampered.prefsJsonc, base.payload.prefsJsonc);
    const [result] = serverRoundTrip([{ payload: tampered }]);
    assert.equal(result.zip.USERPREFS_LORACONFIG_BANDWIDTH, "62");
  });
});

after(() => {
  roundTrips.length = 0;
});
