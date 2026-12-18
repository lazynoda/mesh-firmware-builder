// Jentastic event-channel position blocking: refuses submit on the page when
// channel 0 has a defined key whose length is not 16 or 32 bytes, shows the
// translated error next to the channel 0 key field, focuses/scrolls to it, and
// leaves the preview and build-notes box untouched.
//
//   cd tests/frontend && npm test

import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { openBuilder } from "./harness.mjs";

const MSG_ES = "Bloquear posiciones en el canal de eventos necesita una clave de 16 o 32 bytes en el canal 0.";
const MSG_EN = "Blocking positions on the event channel needs a 16- or 32-byte key on channel 0.";
const KEY_16_B64 = Buffer.alloc(16, 0x11).toString("base64");
const KEY_32_B64 = Buffer.alloc(32, 0x22).toString("base64");
const KEY_31_B64 = Buffer.alloc(31, 0x33).toString("base64");

async function namedJentastic() {
  const page = await openBuilder({ firmware: "jentastic", tag: "v2.8.301", device: "heltec-v4" });
  page.set("longName", "Nodo Test").set("shortName", "TST");
  return page;
}

function wireSubmitCapture(page) {
  const posts = [];
  const baseFetch = page.window.fetch;
  page.window.fetch = async (url, options = {}) => {
    if (String(url) === "/api/builds" && options.method === "POST") {
      posts.push(JSON.parse(options.body));
      const text = JSON.stringify({ build: { token: "t".repeat(43) } });
      return {
        ok: true,
        status: 201,
        text: async () => text,
        json: async () => page.window.JSON.parse(text),
      };
    }
    return baseFetch(url, options);
  };
  // Prevent jsdom navigation errors after an accepted submit.
  page.window.HTMLFormElement.prototype.submit = () => {};
  try {
    Object.defineProperty(page.window.location, "assign", { value: () => {}, configurable: true });
  } catch {
    // location.assign may be non-configurable in jsdom; ignored when submit is blocked or caught.
  }
  return posts;
}

describe("Jentastic event-channel PSK rule", () => {
  test("blocks submit before sending, shows ES/EN error next to channel 0 key, focuses/scrolls to it, keeps preview and notes unchanged", async () => {
    const page = await namedJentastic();
    const posts = wireSubmitCapture(page);

    const notesBefore = Array.from(page.document.querySelectorAll("#buildNotesList [data-note]"), (li) => li.dataset.note);
    page.set("blockPositionOnEvent", true);

    // Preview and notes box are unchanged before and after refusing submit.
    const previewBefore = page.previewText();
    assert.equal(page.prefs().USERPREFS_BLOCK_POSITION_ON_EVENT_CHANNEL, "1");
    assert.equal(page.prefs().USERPREFS_CHANNEL_0_PSK, "{ 0x01 }");
    assert.deepEqual(
      Array.from(page.document.querySelectorAll("#buildNotesList [data-note]"), (li) => li.dataset.note),
      notesBefore,
    );

    const pskInput = page.document.querySelector('.channel-row[data-index="0"] input[data-field="psk"]');
    let scrolled = false;
    pskInput.scrollIntoView = () => {
      scrolled = true;
    };

    await page.global("submitBuild(new Event('submit', { cancelable: true }))");

    assert.equal(posts.length, 0, "must not POST /api/builds when refused");
    const fieldErr = page.$("channel0PskError");
    assert.ok(fieldErr, "missing #channel0PskError element");
    assert.equal(pskInput.parentElement.contains(fieldErr), true, "error must sit next to channel 0 key field");
    assert.equal(fieldErr.hidden, false);
    assert.equal(fieldErr.textContent, MSG_ES);
    assert.equal(pskInput.classList.contains("fieldError"), true);
    assert.equal(scrolled, true, "must scroll to channel 0 key field");
    assert.equal(page.document.activeElement, pskInput, "must focus channel 0 key field");
    assert.equal(page.previewText(), previewBefore);

    // Language switch updates the inline error to English.
    page.global('setLang("en")');
    assert.equal(page.$("channel0PskError").hidden, false);
    assert.equal(page.$("channel0PskError").textContent, MSG_EN);

    // A 31-byte key is still refused.
    const psk31 = page.document.querySelector('.channel-row[data-index="0"] input[data-field="psk"]');
    psk31.value = KEY_31_B64;
    page.fire(psk31, "input");
    await page.global("submitBuild(new Event('submit', { cancelable: true }))");
    assert.equal(posts.length, 0);
    assert.equal(page.$("channel0PskError").hidden, false);
  });

  test("allows 16-byte, 32-byte or empty channel 0 PSK, option off, and non-Jentastic firmware", async () => {
    const page = await namedJentastic();
    const posts = wireSubmitCapture(page);
    page.set("blockPositionOnEvent", true);

    for (const allowedKey of [KEY_16_B64, KEY_32_B64, ""]) {
      const pskInput = page.document.querySelector('.channel-row[data-index="0"] input[data-field="psk"]');
      pskInput.value = allowedKey;
      page.fire(pskInput, "input");
      const beforeCount = posts.length;
      await page.global("submitBuild(new Event('submit', { cancelable: true }))");
      assert.equal(posts.length, beforeCount + 1, `key ${allowedKey || "(empty)"} should be allowed`);
      assert.equal(page.$("channel0PskError").hidden, true);
    }

    // Option off with 1-byte key on Jentastic -> allowed.
    const pskInput = page.document.querySelector('.channel-row[data-index="0"] input[data-field="psk"]');
    pskInput.value = "AQ==";
    page.fire(pskInput, "input");
    page.set("blockPositionOnEvent", false);
    await page.global("submitBuild(new Event('submit', { cancelable: true }))");
    assert.equal(posts.length, 4);

    // Non-Jentastic firmware with blockPositionOnEvent=true and 1-byte key -> allowed.
    await page.selectFirmware("meshtastic", "v2.8.3.65961e2");
    await page.selectDevice("heltec-v4");
    page.set("blockPositionOnEvent", true);
    await page.global("submitBuild(new Event('submit', { cancelable: true }))");
    assert.equal(posts.length, 5);
  });

  test("after a refusal, a language switch keeps the status line on the refusal, and fixing the key clears it", async () => {
    const page = await namedJentastic();
    const posts = wireSubmitCapture(page);
    page.set("blockPositionOnEvent", true);

    await page.global("submitBuild(new Event('submit', { cancelable: true }))");
    assert.equal(posts.length, 0);
    assert.equal(page.$("channel0PskError").hidden, false);
    assert.equal(page.statusError(), MSG_ES);

    page.global('setLang("en")');
    assert.equal(page.$("channel0PskError").hidden, false);
    assert.equal(page.$("channel0PskError").textContent, MSG_EN);
    assert.equal(page.$("statusText").textContent, MSG_EN);
    assert.equal(page.statusError(), MSG_EN);

    // Fixing the key clears both the field error and the status line.
    const pskInput = page.document.querySelector('.channel-row[data-index="0"] input[data-field="psk"]');
    pskInput.value = KEY_16_B64;
    page.fire(pskInput, "input");
    assert.equal(page.$("channel0PskError").hidden, true);
    assert.equal(page.statusError(), null);
    assert.equal(page.$("statusText").textContent, "Ready.");

    // And a later language switch does not bring the refusal back.
    page.global('setLang("es")');
    assert.equal(page.statusError(), null);
    assert.equal(page.$("statusText").textContent, "Listo.");
  });

  test("fixing another status error while the channel 0 key refusal is active restores the refusal text", async () => {
    const page = await namedJentastic();
    const posts = wireSubmitCapture(page);
    page.set("blockPositionOnEvent", true);

    await page.global("submitBuild(new Event('submit', { cancelable: true }))");
    assert.equal(posts.length, 0);
    assert.equal(page.$("channel0PskError").hidden, false);
    assert.equal(page.statusError(), MSG_ES);

    // Clear the long name and submit -> owner-names error replaces the status line.
    page.set("longName", "");
    await page.global("submitBuild(new Event('submit', { cancelable: true }))");
    assert.equal(posts.length, 0);
    assert.equal(page.$("channel0PskError").hidden, false);
    assert.equal(page.statusError(), page.global('t("error.ownerNames")'));
    assert.notEqual(page.statusError(), MSG_ES);

    // Type the name back -> status line restores the active refusal text, not the stale error or "Listo.".
    page.set("longName", "Nodo Test");
    assert.equal(page.$("channel0PskError").hidden, false);
    assert.equal(page.statusError(), MSG_ES);
    assert.equal(page.$("statusText").textContent, MSG_ES);

    // Switch ES -> EN -> EN refusal text.
    page.global('setLang("en")');
    assert.equal(page.$("channel0PskError").hidden, false);
    assert.equal(page.statusError(), MSG_EN);
    assert.equal(page.$("statusText").textContent, MSG_EN);

    // Fix the key -> status clears to "Ready.".
    const pskInput = page.document.querySelector('.channel-row[data-index="0"] input[data-field="psk"]');
    pskInput.value = KEY_16_B64;
    page.fire(pskInput, "input");
    assert.equal(page.$("channel0PskError").hidden, true);
    assert.equal(page.statusError(), null);
    assert.equal(page.$("statusText").textContent, "Ready.");
  });

  test("the option counts as on only for a non-zero integer, as the firmware sees it (\"00\" does not block)", async () => {
    const page = await namedJentastic();
    const cases = [
      ["00", false],
      ["0", false],
      [0, false],
      ["", false],
      [undefined, false],
      ["1", true],
      [1, true],
      ["01", true],
    ];
    for (const [value, blocks] of cases) {
      const prefs = { USERPREFS_CHANNEL_0_PSK: "{ 0x01 }" };
      if (value !== undefined) prefs.USERPREFS_BLOCK_POSITION_ON_EVENT_CHANNEL = value;
      assert.equal(
        page.global(`jentasticEventChannelPskInvalid(${JSON.stringify(prefs)})`),
        blocks,
        `value ${JSON.stringify(value)} with a 1-byte key`,
      );
    }

    // "00" with a 1-byte key does not refuse: no field error, no throw.
    page.global('state.lastPrefs = { USERPREFS_BLOCK_POSITION_ON_EVENT_CHANNEL: "00", USERPREFS_CHANNEL_0_PSK: "{ 0x01 }" }');
    page.global("validateEventChannelPsk()");
    assert.equal(page.$("channel0PskError").hidden, true);
  });
});
