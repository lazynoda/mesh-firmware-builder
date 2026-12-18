// Loads static/index.html with its real scripts in jsdom, answers the page's API
// calls from tests/fixtures/frontend (captured from the public instance), and
// gives the tests the userPrefs.jsonc preview the page would submit.

import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import vm from "node:vm";
import { JSDOM, VirtualConsole } from "jsdom";

const HERE = dirname(fileURLToPath(import.meta.url));
export const ROOT = join(HERE, "..", "..");
const FIXTURES = join(ROOT, "tests", "fixtures", "frontend");
const API = JSON.parse(readFileSync(join(FIXTURES, "api.json"), "utf8"));
const BUILD_OPTIONS = {
  ...JSON.parse(readFileSync(join(ROOT, "data", "build_options.json"), "utf8")),
  artifactTtlDays: 7,
  loraSlots: JSON.parse(readFileSync(join(ROOT, "data", "lora_slots.json"), "utf8")),
};
// jsdom wraps every <select> in a Proxy whose `set` trap returns false for an
// own accessor property (browsers call the setter). widgets.js skinSelect()
// defines exactly that on each select to keep its label in sync, so under jsdom
// `select.value = x` was silently ignored and import tests failed for a reason
// no browser has. Route those per-element setters through the prototype instead.
const JSDOM_SELECT_SHIM = `(() => {
  const proto = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
  const hooks = new WeakMap();
  const busy = new WeakSet();
  const define = Object.defineProperty;
  Object.defineProperty = function defineProperty(obj, prop, desc) {
    if (obj instanceof HTMLSelectElement && prop === "value" && desc && desc.set) {
      hooks.set(obj, desc.set);
      return obj;
    }
    return define.call(this, obj, prop, desc);
  };
  define(HTMLSelectElement.prototype, "value", {
    configurable: true,
    get: proto.get,
    set(value) {
      const hook = hooks.get(this);
      if (!hook || busy.has(this)) return proto.set.call(this, value);
      busy.add(this);
      try { hook(value); } finally { busy.delete(this); }
    },
  });
})();`;

const SCRIPT_FILES = ["i18n.js", "widgets.js", "profiles.js", "lora-slots.js", "app.js", "prefs-import.js", "build-notes.js"].map(
  (name) => {
    const path = join(ROOT, "static", name);
    return { source: readFileSync(path, "utf8"), filename: pathToFileURL(path).href };
  },
);

export function loadProfilesFromDir(dir) {
  return readdirSync(dir)
    .filter((name) => name.endsWith(".json"))
    .map((name) => {
      const id = name.slice(0, -5);
      const parsed = JSON.parse(readFileSync(join(dir, name), "utf8"));
      return {
        id,
        name: parsed.name,
        tags: parsed.tags,
        config: parsed.config,
        icon: `/profiles/${id}.png`,
      };
    })
    .sort((a, b) => a.name.toLowerCase().localeCompare(b.name.toLowerCase()) || a.id.localeCompare(b.id));
}

export const FIRMWARE_CASES = [
  { firmware: "meshtastic", tag: "v2.8.3.65961e2" },
  { firmware: "jentastic", tag: "v2.8.301" },
  { firmware: "nodastic", tag: "" },
  { firmware: "meshtastic", tag: "v2.7.26.54e0d8d" },
];

export function templateFor(firmware, tag) {
  return readFileSync(join(FIXTURES, API.templates[`${firmware}@${tag}`]), "utf8");
}

function apiResponse(url, profiles) {
  const parsed = new URL(url, "http://builder.test");
  const query = parsed.searchParams;
  const firmware = query.get("firmware") || "";
  const key = `${firmware}@${firmware === "nodastic" ? "" : query.get("tag") || ""}`;
  switch (parsed.pathname) {
    case "/api/build-options":
      return BUILD_OPTIONS;
    case "/api/firmwares":
      return API.firmwares;
    case "/api/firmware-versions":
      return API.versions[firmware];
    case "/api/devices":
      if (!firmware) return { fromFirmware: false, devices: API.devices["meshtastic@v2.8.3.65961e2"].devices };
      return API.devices[key];
    case "/api/prefs-template":
      return readFileSync(join(FIXTURES, API.templates[key]), "utf8");
    case "/api/profiles":
      return { profiles };
    default:
      return undefined;
  }
}

function fakeResponse(window, status, text) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => text,
    json: async () => window.JSON.parse(text),
  };
}

function fakeFetch(window, profiles, profilesApi, onProfilesSettled) {
  return async (url) => {
    const parsed = new URL(String(url), "http://builder.test");
    try {
      if (parsed.pathname === "/api/profiles" && profilesApi) {
        if (profilesApi.reject) {
          throw profilesApi.reject instanceof Error ? profilesApi.reject : new Error("Network error");
        }
        const status = profilesApi.status ?? 200;
        let text;
        if ("text" in profilesApi) text = profilesApi.text;
        else if ("json" in profilesApi) text = JSON.stringify(profilesApi.json);
        else text = JSON.stringify({ profiles });
        return fakeResponse(window, status, text);
      }
      const body = apiResponse(String(url), profiles);
      if (body === undefined) throw new Error(`Unexpected request in test: ${url}`);
      const text = typeof body === "string" ? body : JSON.stringify(body);
      return fakeResponse(window, 200, text);
    } finally {
      if (parsed.pathname === "/api/profiles") onProfilesSettled?.();
    }
  };
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export async function waitFor(check, what, timeoutMs = 4000) {
  const start = Date.now();
  for (;;) {
    const value = check();
    if (value) return value;
    if (Date.now() - start > timeoutMs) throw new Error(`Timed out waiting for ${what}`);
    await sleep(5);
  }
}

export class Page {
  constructor(dom) {
    this.dom = dom;
    this.window = dom.window;
    this.document = dom.window.document;
    this.errors = [];
  }

  $(id) {
    return this.document.getElementById(id);
  }

  // Script-level `const`/`function` bindings (state, buildCodeOptions...) are not
  // window properties, but a global eval can read them.
  global(expression) {
    return this.window.eval(expression);
  }

  fire(el, type) {
    el.dispatchEvent(new this.window.Event(type, { bubbles: true }));
  }

  // What a user does: change the control, then the page's own listeners run.
  set(id, value) {
    const el = this.$(id);
    if (!el) throw new Error(`No control #${id}`);
    if (el.type === "checkbox") el.checked = Boolean(value);
    else if (el.tagName === "SELECT") {
      const index = Array.from(el.options).findIndex((option) => option.value === String(value));
      if (index < 0) throw new Error(`#${id} has no option ${value}`);
      el.selectedIndex = index;
    } else el.value = String(value);
    this.fire(el, "input");
    this.fire(el, "change");
    return this;
  }

  async selectFirmware(firmware, tag) {
    if (this.$("firmwareId").value !== firmware) {
      this.set("firmwareId", firmware);
      await waitFor(() => this.global("state.versions.length") && this.ready(firmware), `firmware ${firmware}`);
    }
    if (tag && this.$("firmwareTag").value !== tag) {
      this.set("firmwareTag", tag);
      await waitFor(() => this.ready(firmware, tag), `tag ${tag}`);
    }
    await this.settle();
    return this;
  }

  ready(firmware, tag = null) {
    if (this.$("firmwareId").value !== firmware) return false;
    if (tag && this.$("firmwareTag").value !== tag) return false;
    return this.global("state.templateKeys.size") > 0 && Boolean(this.$("deviceId"));
  }

  async selectDevice(id) {
    this.set("deviceId", id);
    await this.settle();
    return this;
  }

  async settle() {
    // Template and device requests resolve on the microtask queue of the fake fetch.
    for (let i = 0; i < 20; i += 1) await sleep(0);
  }

  previewText() {
    return this.$("prefsJsonc").value;
  }

  // The preview the page submits as prefsJsonc, parsed. Comments are dropped,
  // exactly like the server's JSONC parser does.
  prefs() {
    const text = this.previewText();
    const json = text
      .split("\n")
      .filter((line) => !/^\s*\/\//.test(line))
      .join("\n");
    return JSON.parse(json);
  }

  // Keys written as `// "USERPREFS_..."` lines: they look like settings but the
  // firmware never sees them, which is exactly the bug that started this suite.
  commentedKeys() {
    return Array.from(this.previewText().matchAll(/^\s*\/\/\s*"(USERPREFS_[A-Z0-9_]+)"/gm), (m) => m[1]);
  }

  statusError() {
    return this.global("state.statusIsError") ? this.$("statusText").textContent : null;
  }

  // The body submitBuild() would POST, without navigating away.
  payload() {
    const codeOptions = this.global("buildCodeOptions()");
    const firmware = this.global("selectedFirmware()");
    const payload = {
      deviceId: this.$("deviceId").value,
      firmwareId: this.$("firmwareId").value,
      prefsJsonc: this.previewText(),
    };
    if (firmware?.versioning !== "branch") payload.firmwareTag = this.$("firmwareTag").value;
    if (codeOptions) payload.codeOptions = JSON.parse(JSON.stringify(codeOptions));
    return payload;
  }
}

export async function openBuilder({
  firmware = "meshtastic",
  tag = "v2.8.3.65961e2",
  device = "heltec-v4",
  url = "http://builder.test/",
  profilesDir = join(ROOT, "profiles"),
  profilesApi = null,
  lang = "es",
} = {}) {
  const profiles = loadProfilesFromDir(profilesDir);
  const html = readFileSync(join(ROOT, "static", "index.html"), "utf8").replace(/<script\b[^>]*><\/script>/g, "");
  const virtualConsole = new VirtualConsole();
  const dom = new JSDOM(html, {
    url,
    runScripts: "dangerously",
    pretendToBeVisual: true,
    virtualConsole,
  });
  const page = new Page(dom);
  virtualConsole.on("jsdomError", (error) => page.errors.push(error));
  const { window } = dom;
  window.localStorage.setItem("mb-lang", lang);
  let profilesSettled = false;
  window.fetch = fakeFetch(window, profiles, profilesApi, () => {
    profilesSettled = true;
  });
  window.TextEncoder = TextEncoder;
  window.HTMLDialogElement.prototype.showModal = function showModal() {
    this.open = true;
  };
  window.HTMLDialogElement.prototype.close = function close() {
    this.open = false;
  };
  window.HTMLElement.prototype.scrollIntoView = () => {};
  const vmContext = dom.getInternalVMContext();
  vm.runInContext(JSDOM_SELECT_SHIM, vmContext);
  for (const { source, filename } of SCRIPT_FILES) {
    vm.runInContext(source, vmContext, { filename });
  }
  const urlProfileRequested = new URL(url, "http://builder.test").searchParams.has("profile");
  try {
    await waitFor(
      () =>
        page.ready("meshtastic") &&
        profilesSettled &&
        (!urlProfileRequested || !page.$("importNotice").hidden),
      "first render",
    );
  } catch (error) {
    throw page.errors[0] || new Error(`${error.message}; status: ${page.$("statusText").textContent}`);
  }
  await page.selectFirmware(firmware, tag);
  await page.selectDevice(device);
  if (page.errors.length) throw page.errors[0];
  return page;
}
