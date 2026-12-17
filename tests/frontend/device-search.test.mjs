// Device picker search: matches the board label, the board id or the PlatformIO
// environment, while every other combobox keeps its label-only search.
//
//   cd tests/frontend && npm test

import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { openBuilder } from "./harness.mjs";

function searchCombo(page, root, query) {
  const input = root.querySelector(".combo-input");
  page.fire(input, "focusin");
  input.value = query;
  page.fire(input, "input");
  return Array.from(root.querySelectorAll(".combo-list li:not([hidden])"), (li) => ({
    value: li.dataset.value,
    label: li.textContent.trim(),
    deviceId: li.dataset.deviceId,
    platformioEnv: li.dataset.platformioEnv,
  }));
}

describe("device picker search", () => {
  test("t096 and T096 find Heltec Mesh Node 096 via board id and keep labels unchanged", async () => {
    const page = await openBuilder();
    const root = page.document.querySelector("#deviceCombo .combo");
    const allLabels = Array.from(root.querySelectorAll(".combo-list li"), (li) => li.textContent.trim());
    assert.deepEqual(allLabels, [
      "NRF52 Pro-micro DIY",
      "Heltec V4",
      "LILYGO T-Deck",
      "Heltec Mesh Node 096",
    ]);

    for (const query of ["t096", "T096", "mesh-node-t096"]) {
      const hits = searchCombo(page, root, query);
      assert.deepEqual(
        hits.map((item) => ({ value: item.value, label: item.label })),
        [{ value: "heltec-mesh-node-t096", label: "Heltec Mesh Node 096" }],
        `query ${query}`,
      );
      assert.equal(hits[0].deviceId, "heltecmeshnodet096");
      assert.equal(hits[0].platformioEnv, "heltecmeshnodet096");
    }

    // PlatformIO env fragment not present in either label or device id.
    const envHits = searchCombo(page, root, "tcxo");
    assert.deepEqual(
      envHits.map((item) => ({ value: item.value, label: item.label })),
      [{ value: "nrf52-promicro-diy", label: "NRF52 Pro-micro DIY" }],
    );

    // On Jentastic, t096 matches both the board and its hybrid entry.
    await page.selectFirmware("jentastic", "v2.8.301");
    const jenRoot = page.document.querySelector("#deviceCombo .combo");
    const jenHits = searchCombo(page, jenRoot, "T096");
    assert.deepEqual(
      jenHits.map((item) => item.value),
      ["heltec-mesh-node-t096", "heltec-mesh-node-t096-hybrid"],
    );
  });

  test("label searches return the same boards as on BASE, and an unknown fragment returns nothing", async () => {
    const page = await openBuilder();
    const root = page.document.querySelector("#deviceCombo .combo");

    assert.deepEqual(
      searchCombo(page, root, "promicro").map((item) => item.value),
      ["nrf52-promicro-diy"],
    );
    assert.deepEqual(
      searchCombo(page, root, "heltec").map((item) => item.value),
      ["heltec-v4", "heltec-mesh-node-t096"],
    );

    const none = searchCombo(page, root, "rak4631zzznoboard");
    assert.deepEqual(none, []);
    assert.equal(root.querySelector(".combo-list").hidden, true);
  });

  test("other comboboxes keep label-only matching and carry no device data attributes", async () => {
    const page = await openBuilder();

    // Filterable <select> combo (38 regions): internal value prefix does not match.
    const regionRoot = page.$("loraRegion").closest(".combo");
    for (const li of regionRoot.querySelectorAll(".combo-list li")) {
      assert.equal(li.dataset.deviceId, undefined);
      assert.equal(li.dataset.platformioEnv, undefined);
    }
    assert.deepEqual(searchCombo(page, regionRoot, "RegionCode"), []);
    assert.ok(searchCombo(page, regionRoot, "868").length > 0);

    // Short <select> menus (GPS mode, firmware, version) carry no device attributes
    // and only match their visible labels.
    for (const id of ["gpsMode", "firmwareId", "firmwareTag"]) {
      const combo = page.$(id).closest(".combo");
      for (const li of combo.querySelectorAll(".combo-list li")) {
        assert.equal(li.dataset.deviceId, undefined, id);
        assert.equal(li.dataset.platformioEnv, undefined, id);
      }
    }
    const gpsRoot = page.$("gpsMode").closest(".combo");
    assert.deepEqual(searchCombo(page, gpsRoot, "GpsMode"), []);
    assert.deepEqual(
      searchCombo(page, gpsRoot, "Disabled").map((item) => item.label),
      ["Disabled"],
    );

    // Free-form key combo: value has USERPREFS_ prefix, label does not.
    page.$("addExtraPref").click();
    const extraRoot = page.document.querySelector("#extraRows .combo");
    for (const li of extraRoot.querySelectorAll(".combo-list li")) {
      assert.equal(li.dataset.deviceId, undefined);
      assert.equal(li.dataset.platformioEnv, undefined);
    }
    assert.deepEqual(searchCombo(page, extraRoot, "USERPREFS"), []);
  });
});
