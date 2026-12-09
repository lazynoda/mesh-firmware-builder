// "Avisos y notas" under the userPrefs.jsonc preview: everything the builder
// does to a build beyond compiling that file (source patches, escaped values),
// the page's own warnings, and how to build the same firmware by hand. People
// copy the preview into their own builds; this is what they would miss.
//
// Loaded after app.js and uses its globals. buildNotes() is a pure function of
// the form state plus the prefs updatePrefsPreview() just built, and app.js
// calls renderBuildNotes(prefs) right after painting the preview.

// Keys the firmware reads as C strings (meshtastic_builder/jsonc.py STRING_MACRO_KEYS).
const NOTE_STRING_KEYS = new Set([
  "USERPREFS_CONFIG_OWNER_LONG_NAME",
  "USERPREFS_CONFIG_OWNER_SHORT_NAME",
  "USERPREFS_MQTT_USERNAME",
  "USERPREFS_MQTT_PASSWORD",
  "USERPREFS_MQTT_ROOT_TOPIC",
  "USERPREFS_NETWORK_WIFI_SSID",
  "USERPREFS_NETWORK_WIFI_PSK",
]);
const NOTE_SHELL_META = new Set("|&;<>()'*?[]~#{}!^");
const NOTE_PATCH_URL = "https://github.com/lazynoda/mesh-firmware-builder/blob/main/docker/patches/";
const NOTE_PUBLIC_MQTT_PASSWORD = "large4cats";

function noteIsStringKey(key) {
  return NOTE_STRING_KEYS.has(key) || /^USERPREFS_CHANNEL_[0-7]_NAME$/.test(key);
}

// The branch order of the firmware's bin/platformio-custom.py: these go to the
// compiler bare, everything else is wrapped in quotes.
function noteReachesCompilerUnquoted(value) {
  const digits = value.replace(/^-+/, "").replaceAll(".", "");
  return (
    value.startsWith("{") ||
    (digits.length > 0 && /^\d+$/.test(digits)) ||
    /^0[xX][0-9a-fA-F]+$/.test(value) ||
    value === "true" ||
    value === "false" ||
    value.startsWith("meshtastic_")
  );
}

function noteEscapeMeta(value) {
  return Array.from(value, (char) => (NOTE_SHELL_META.has(char) ? `\\${char}` : char)).join("");
}

// JavaScript twin of jsonc.prefs_for_compiler() for one value: what the builder
// writes into the file it compiles. tests/frontend checks both agree.
function compilerValue(key, value) {
  if (noteIsStringKey(key) && value.startsWith("{")) {
    if (/[ \t]/.test(value)) return `\\173${value.slice(1)}`;
    return noteEscapeMeta(value);
  }
  const zeros = value.match(/^(-?)0+(\d+)$/);
  const stripped = zeros ? (zeros[2] === "0" ? "" : zeros[1]) + zeros[2] : value;
  if (noteReachesCompilerUnquoted(stripped)) return stripped;
  if (/[ \t]/.test(stripped)) return stripped;
  if (/^'[^']*'$/.test(stripped)) return stripped;
  return noteEscapeMeta(stripped);
}

function noteCode(text) {
  return `<code>${escapeHtml(text)}</code>`;
}

function notePatchLink(file) {
  return `<a href="${NOTE_PATCH_URL}${file}" target="_blank" rel="noreferrer">${escapeHtml(file)}</a>`;
}

// The source patches this build gets, by the same rules the worker uses
// (builder.stage_patches): the code-option patch below nativeSinceFirmwareVersion
// whenever code options are sent, the fixed-GPS patch in its own window.
function notePatches(prefs) {
  const spec = state.buildOptions;
  if (!spec) return [];
  const gate = selectedGateVersion();
  const patches = [];
  const options = buildCodeOptions();
  if (options && Object.keys(options).length && !state.codeOptionsNative) {
    patches.push(spec.patchFile.split("/").pop());
  }
  const gps = spec.fixedGpsPatch;
  if (
    gps &&
    gps.triggerMacro in prefs &&
    versionAtLeast(gate, gps.minFirmwareVersion) &&
    !(gps.fixedSinceFirmwareVersion && versionAtLeast(gate, gps.fixedSinceFirmwareVersion))
  ) {
    patches.push(gps.patchFile.split("/").pop());
  }
  return patches;
}

function noteEnv() {
  const device = $("deviceId")?.value;
  const env = state.deviceEnvs?.[device];
  if (!env) return null;
  if (!$("muiOption").hidden && $("muiEnabled").checked) return `${env}-tft`;
  if (!$("hybridOption").hidden && $("hybridEnabled").checked) return `${env}-hybrid`;
  return env;
}

// [{level: "warn" | "info", id, title, html}]. Warnings first, in form order.
function buildNotes(prefs) {
  const notes = [];
  const warn = (id, title, html) => notes.push({ level: "warn", id, title, html });
  const info = (id, title, html) => notes.push({ level: "info", id, title, html });

  if (!$("firmwareRevokedHint").hidden) {
    warn("revoked", t("notes.revokedTitle"), escapeHtml($("firmwareRevokedHint").textContent));
  }
  if (state.unavailableDevices[$("deviceId")?.value]) {
    warn("unavailable", t("notes.unavailableTitle"), $("deviceUnavailable").innerHTML);
  }

  const patches = notePatches(prefs);
  const loraPatch = state.buildOptions?.patchFile.split("/").pop();
  for (const patch of patches) {
    const key = patch === loraPatch ? "notes.patchLora" : "notes.patchGps";
    warn(`patch:${patch}`, t("notes.patchTitle", { patch }), t(key, { patch: notePatchLink(patch) }));
  }

  const escaped = Object.entries(prefs)
    .filter(([key, value]) => typeof value === "string" && compilerValue(key, value) !== value)
    .map(([key, value]) => `<li>${noteCode(`"${key}": ${JSON.stringify(compilerValue(key, value))}`)}</li>`);
  if (escaped.length) {
    warn("escaped", t("notes.escapedTitle"), `${t("notes.escaped")}<ul>${escaped.join("")}</ul>`);
  }

  if (customLoraActive()) {
    info(
      "manualLora",
      t("notes.manualLoraTitle"),
      t(state.codeOptionsNative ? "notes.manualLoraNative" : "notes.manualLora"),
    );
  }

  const secrets = [];
  if (prefs.USERPREFS_NETWORK_WIFI_PSK) secrets.push(t("notes.secretWifi"));
  if (prefs.USERPREFS_MQTT_PASSWORD && prefs.USERPREFS_MQTT_PASSWORD !== NOTE_PUBLIC_MQTT_PASSWORD) {
    secrets.push(t("notes.secretMqtt"));
  }
  if (Object.entries(prefs).some(([key, value]) => /^USERPREFS_CHANNEL_\d+_PSK$/.test(key) && value.split(",").length > 1)) {
    secrets.push(t("notes.secretChannels"));
  }
  if (secrets.length) info("secrets", t("notes.secretsTitle"), t("notes.secrets", { what: secrets.join(", ") }));

  info("factory", t("notes.factoryTitle"), t("notes.factory"));

  const firmware = selectedFirmware();
  const version = selectedVersion();
  const env = noteEnv();
  if (firmware && version && env) {
    const steps = [
      t("notes.handClone", { repo: noteCode(firmware.url), sha: noteCode(String(version.sha || "").slice(0, 12)) }),
      t("notes.handFile"),
    ];
    if (patches.length) steps.push(t("notes.handPatches", { patches: patches.map(notePatchLink).join(", ") }));
    if (escaped.length) steps.push(t("notes.handEscaped"));
    steps.push(t("notes.handBuild", { command: noteCode(`pio run -e ${env}`) }));
    info("hand", t("notes.handTitle"), `${t("notes.hand")}<ol>${steps.map((step) => `<li>${step}</li>`).join("")}</ol>`);
  }
  return notes;
}

function renderBuildNotes(prefs) {
  const list = $("buildNotesList");
  if (!list) return;
  const notes = buildNotes(prefs);
  const warnings = notes.filter((note) => note.level === "warn").length;
  $("buildNotesSummary").textContent = warnings
    ? t(warnings === 1 ? "notes.summaryOne" : "notes.summaryMany", { n: warnings })
    : t("notes.summary");
  $("buildNotes").classList.toggle("has-warnings", warnings > 0);
  list.innerHTML = notes
    .map(
      (note) =>
        `<li class="build-note build-note-${note.level}" data-note="${escapeHtml(note.id)}">` +
        `<strong>${escapeHtml(note.title)}</strong><div>${note.html}</div></li>`,
    )
    .join("");
}

document.addEventListener("languagechange", () => {
  if (!state.buildViewOnly) updatePrefsPreview();
});
