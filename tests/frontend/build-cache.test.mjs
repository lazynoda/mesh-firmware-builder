// Build permalink (/build/<token>) compiler cache reuse line in Spanish and
// English for warm builds (hits > 0), first builds (hits == 0, total > 0), and
// builds with missing/zero cache totals.
//
//   cd tests/frontend && npm test

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, test } from "node:test";
import { JSDOM, VirtualConsole } from "jsdom";
import { ROOT, waitFor } from "./harness.mjs";

const FIXTURES = join(ROOT, "tests", "fixtures", "frontend");
const API = JSON.parse(readFileSync(join(FIXTURES, "api.json"), "utf8"));
const BUILD_OPTIONS = {
  ...JSON.parse(readFileSync(join(ROOT, "data", "build_options.json"), "utf8")),
  artifactTtlDays: 7,
};
const SCRIPTS = ["i18n.js", "widgets.js", "app.js", "prefs-import.js", "build-notes.js"].map((name) =>
  readFileSync(join(ROOT, "static", name), "utf8"),
);
const TOKEN = "nzUnfX_mrNxcpo45GO48jII22MQ17dQrbclGPScTpdw";

async function openBuildPermalink({ cacheHits, cacheTotal, lang = "es" }) {
  const html = readFileSync(join(ROOT, "static", "index.html"), "utf8").replace(/<script\b[^>]*><\/script>/g, "");
  const virtualConsole = new VirtualConsole();
  const errors = [];
  virtualConsole.on("jsdomError", (err) => errors.push(err));
  const dom = new JSDOM(html, {
    url: `http://builder.test/build/${TOKEN}`,
    runScripts: "dangerously",
    pretendToBeVisual: true,
    virtualConsole,
  });
  const { window } = dom;
  window.localStorage.setItem("mb-lang", lang);
  window.TextEncoder = TextEncoder;
  window.HTMLDialogElement.prototype.showModal = function showModal() {
    this.open = true;
  };
  window.HTMLDialogElement.prototype.close = function close() {
    this.open = false;
  };
  window.HTMLElement.prototype.scrollIntoView = () => {};

  const buildPayload = {
    build: {
      token: TOKEN,
      status: "succeeded",
      ownerLongName: "Nodo Cache",
      ownerShortName: "CCH",
      deviceId: "tbeam",
      deviceLabel: "LILYGO T-Beam",
      platformioEnv: "tbeam",
      firmwareId: "meshtastic",
      firmwareTag: "v2.8.3.65961e2",
      firmwareSha: "65961e2cd524f1746e855357c1991a9d3f639892",
      codeOptions: null,
      attempts: 1,
      createdAt: "2026-12-17T10:00:00+00:00",
      startedAt: "2026-12-17T10:00:05+00:00",
      finishedAt: "2026-12-17T10:02:53+00:00",
      expiresAt: "2026-12-24T10:02:53+00:00",
      artifactSha256: "a".repeat(64),
      artifactSizeBytes: 123456,
      cacheHits,
      cacheTotal,
      error: null,
      errorCode: null,
    },
    queue: null,
  };

  window.fetch = async (url) => {
    const parsed = new URL(String(url), "http://builder.test");
    let body;
    if (parsed.pathname === "/api/build-options") body = BUILD_OPTIONS;
    else if (parsed.pathname === "/api/devices") body = { fromFirmware: false, devices: API.devices["meshtastic@v2.8.3.65961e2"].devices };
    else if (parsed.pathname === "/api/firmwares") body = API.firmwares;
    else if (parsed.pathname === `/api/builds/${TOKEN}`) body = buildPayload;
    else throw new Error(`Unexpected fetch on build page: ${url}`);
    const text = JSON.stringify(body);
    return {
      ok: true,
      status: 200,
      text: async () => text,
      json: async () => window.JSON.parse(text),
    };
  };

  for (const source of SCRIPTS) {
    const script = window.document.createElement("script");
    script.textContent = source;
    window.document.body.appendChild(script);
  }
  await waitFor(() => !window.document.getElementById("result").hidden, "build view render");
  if (errors.length) throw errors[0];
  return dom;
}

describe("build page compiler cache reuse", () => {
  test("shows floored percentage in ES and EN when cacheHits > 0 and cacheTotal > 0", async () => {
    // floor(100 * 2768 / 2784) = floor(99.425...) = 99
    const dom = await openBuildPermalink({ cacheHits: 2768, cacheTotal: 2784, lang: "es" });
    const status = dom.window.document.getElementById("buildStatus");
    assert.equal(
      status.querySelector(".queue-info")?.textContent,
      "99 % reutilizado de builds anteriores",
    );

    dom.window.eval('setLang("en")');
    assert.equal(
      status.querySelector(".queue-info")?.textContent,
      "99% reused from earlier builds",
    );
  });

  test("keeps the percentage, even 0 %, whenever cacheHits > 0 (1 / 2784)", async () => {
    // floor(100 * 1 / 2784) = 0, but one hit is not a first build.
    const dom = await openBuildPermalink({ cacheHits: 1, cacheTotal: 2784, lang: "es" });
    const status = dom.window.document.getElementById("buildStatus");
    assert.equal(
      status.querySelector(".queue-info")?.textContent,
      "0 % reutilizado de builds anteriores",
    );

    dom.window.eval('setLang("en")');
    assert.equal(
      status.querySelector(".queue-info")?.textContent,
      "0% reused from earlier builds",
    );
  });

  test("shows first-build message in ES and EN when cacheHits == 0 and cacheTotal > 0", async () => {
    const dom = await openBuildPermalink({ cacheHits: 0, cacheTotal: 2784, lang: "es" });
    const status = dom.window.document.getElementById("buildStatus");
    assert.equal(
      status.querySelector(".queue-info")?.textContent,
      "Primera build de esta placa y versión",
    );

    dom.window.eval('setLang("en")');
    assert.equal(
      status.querySelector(".queue-info")?.textContent,
      "First build of this board and version",
    );
  });

  test("shows nothing when cache stats are null or cacheTotal is 0", async () => {
    for (const pair of [
      { cacheHits: null, cacheTotal: null },
      { cacheHits: 0, cacheTotal: 0 },
    ]) {
      const dom = await openBuildPermalink({ ...pair, lang: "es" });
      const status = dom.window.document.getElementById("buildStatus");
      assert.equal(status.querySelector(".queue-info"), null);
      dom.window.eval('setLang("en")');
      assert.equal(status.querySelector(".queue-info"), null);
    }
  });
});
