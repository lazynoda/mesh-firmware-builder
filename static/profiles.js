// Mesh profile popup and direct URL apply (/?profile=<id>).
// Loaded after widgets.js and before app.js; uses app.js and prefs-import.js
// globals once the form is initialized. Profile names and tags are never translated.

let profileCatalog = [];
let appliedProfile = null;

function profileGroups(profile) {
  return previewGroups(profile.config, { includeAllExtras: true });
}

function touchedProfileGroups(profile) {
  const combined = {};
  if (appliedProfile) Object.assign(combined, appliedProfile.config);
  Object.assign(combined, profile.config);
  return previewGroups(combined, { includeAllExtras: true });
}

// Profile search folds accents and ñ (NFD + combining marks) on both sides, then
// normalises like the shared combobox search without changing widgets.js.
function profileNormalize(text) {
  return text
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/[^a-z0-9]/g, "");
}

function profileRowHtml(profile) {
  const blocks = profileGroups(profile)
    .map((group) => group.label)
    .join(", ");
  const tags = profile.tags.map(profileNormalize).join(" ");
  return `<button class="profile-row" type="button" data-profile="${escapeHtml(profile.id)}" data-name="${escapeHtml(profileNormalize(profile.name))}" data-tags="${escapeHtml(tags)}" data-id="${escapeHtml(profileNormalize(profile.id))}">
    <img class="profile-icon" src="${escapeHtml(profile.icon)}" alt="">
    <span class="profile-row-text">
      <span class="profile-row-name">${escapeHtml(profile.name)}</span>
      <small class="profile-row-blocks">${escapeHtml(blocks)}</small>
    </span>
  </button>`;
}

function profileMatches(row, query) {
  return (
    row.dataset.name.includes(query) ||
    row.dataset.tags.split(" ").some((tag) => tag.includes(query)) ||
    row.dataset.id.includes(query)
  );
}

function filterProfileList() {
  const rawQuery = $("profileSearch").value.trim();
  const query = profileNormalize(rawQuery);
  let visible = 0;
  for (const row of $("profileList").querySelectorAll(".profile-row")) {
    if (rawQuery !== "" && query === "") {
      row.hidden = true;
    } else {
      row.hidden = query !== "" && !profileMatches(row, query);
    }
    if (!row.hidden) visible += 1;
  }
  $("profileNoMatch").hidden = visible > 0;
}

function renderProfileList() {
  $("profileList").innerHTML = profileCatalog.map(profileRowHtml).join("");
  $("profileList")
    .querySelectorAll(".profile-row")
    .forEach((row, index) => {
      const profile = profileCatalog[index];
      row.addEventListener("click", () => applyProfileAndClose(profile));
    });
  filterProfileList();
}

function openProfilePicker() {
  $("profileSearch").value = "";
  renderProfileList();
  $("profilePickerDialog").showModal();
  $("profileSearch").focus();
}

function closeProfilePicker() {
  $("profilePickerDialog").close();
}

function syncProfileChannelName(profile, previousPresetChannelName) {
  const hasPreset = "USERPREFS_LORACONFIG_MODEM_PRESET" in profile.config;
  const hasChannels = Object.keys(profile.config).some((key) => key.startsWith("USERPREFS_CHANNEL_"));
  if (hasPreset && !hasChannels) {
    // applyPrefEntries() tracks the selected preset after writing it. Restore the
    // previous baseline so syncPresetChannelName() renames channel 0 under the
    // same rule as a manual preset change (and leaves a typed name alone).
    state.presetChannelName = previousPresetChannelName;
    syncPresetChannelName();
  }
}

function applyProfile(profile) {
  const groups = touchedProfileGroups(profile);
  resetFormBlocks(groups.map((group) => group.id));
  const previousPresetChannelName = state.presetChannelName;
  const parsed = splitPrefsAndMacros(profile.config);
  const ignored = applyPrefEntries(parsed);
  appliedProfile = profile;
  syncProfileChannelName(profile, previousPresetChannelName);

  const lines = [t("profile.applied", { name: profile.name })];
  if (ignored.length) lines.push(t("import.ignored", { keys: ignored.join(", ") }));
  const errors = [];
  try {
    const mismatched = importMismatches(parsed);
    if (mismatched.length) lines.push(t("import.mismatch", { keys: mismatched.join(", ") }));
  } catch (caught) {
    errors.push(caught.message);
  }
  try {
    updatePrefsPreview();
  } catch (caught) {
    errors.push(caught.message);
  }
  const messages = [...new Set(errors)];
  for (const message of messages) lines.push(message);
  if (messages.length) {
    setFormNotice(lines.join(" "), true);
  } else {
    setFormNotice(lines.join(" "), lines.length > 1);
  }
}

function applyProfileAndClose(profile) {
  closeProfilePicker();
  applyProfile(profile);
}

async function loadProfiles() {
  try {
    const payload = await fetchJson("/api/profiles");
    if (!payload || !Array.isArray(payload.profiles)) {
      profileCatalog = [];
    } else {
      profileCatalog = payload.profiles;
    }
  } catch {
    profileCatalog = [];
  }
  $("openProfile").hidden = !profileCatalog.length;
}

function applyUrlProfile() {
  const requested = new URLSearchParams(location.search).get("profile");
  if (!requested) return;
  const match = profileCatalog.find((item) => item.id === requested);
  if (!match) {
    setFormNotice(t("profile.notFound", { id: requested }), true);
    return;
  }
  applyProfile(match);
}

function bindProfiles() {
  $("openProfile").addEventListener("click", openProfilePicker);
  $("profileCancel").addEventListener("click", closeProfilePicker);
  $("profileSearch").addEventListener("input", filterProfileList);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && $("profilePickerDialog").open) {
      event.preventDefault();
      closeProfilePicker();
    }
  });
  document.addEventListener("languagechange", renderProfileList);
}
