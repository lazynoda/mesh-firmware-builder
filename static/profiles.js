// Mesh profile picker, confirmation dialog and URL preselection (/?profile=<id>).
// Loaded after widgets.js and before app.js; uses app.js and prefs-import.js
// globals once the form is initialized. Profile names and tags are never translated.

let profileCatalog = [];
let appliedProfile = null;
let pendingProfile = undefined;

function profileItems() {
  const none = { value: "", label: t("profile.none") };
  const items = profileCatalog.map((profile) => ({
    value: profile.id,
    label: profile.name,
    icon: profile.icon,
    tags: profile.tags.map(comboNormalize).join(" "),
  }));
  return [none, ...items];
}

function renderProfileCombo() {
  const selectedId =
    pendingProfile !== undefined
      ? pendingProfile
        ? pendingProfile.id
        : ""
      : appliedProfile
        ? appliedProfile.id
        : "";
  $("profileCombo").innerHTML = comboHtml(profileItems(), selectedId, {
    valueAttrs: 'id="profileId" name="profileId"',
    placeholder: t("profile.placeholder"),
  });
  $("profileId").addEventListener("change", onProfileComboChange);
}

function touchedProfileGroups(nextProfile) {
  const combined = {};
  if (appliedProfile) Object.assign(combined, appliedProfile.config);
  if (nextProfile) Object.assign(combined, nextProfile.config);
  return previewGroups(combined, { includeAllExtras: true });
}

function renderProfileDialog() {
  const groups = touchedProfileGroups(pendingProfile);
  if (pendingProfile) {
    $("profileDialogTitle").textContent = t("profile.confirmTitle", { name: pendingProfile.name });
    $("profileDialogBody").textContent = t("profile.confirmHelp");
  } else {
    $("profileDialogTitle").textContent = t("profile.resetTitle");
    $("profileDialogBody").textContent = t("profile.resetHelp");
  }
  $("profileDialogBlocks").textContent = groups.map((group) => group.label).join(", ");
}

function openProfileDialog(nextProfile) {
  pendingProfile = nextProfile;
  renderProfileCombo();
  renderProfileDialog();
  $("profileDialog").showModal();
}

function onProfileComboChange() {
  const chosenId = $("profileId").value;
  if (!chosenId) {
    if (!appliedProfile) return;
    openProfileDialog(null);
    return;
  }
  const profile = profileCatalog.find((item) => item.id === chosenId);
  openProfileDialog(profile);
}

function cancelProfileDialog() {
  if (pendingProfile === undefined) return;
  pendingProfile = undefined;
  $("profileDialog").close();
  renderProfileCombo();
}

function confirmProfileDialog() {
  const target = pendingProfile;
  const groups = touchedProfileGroups(target);
  pendingProfile = undefined;
  $("profileDialog").close();

  resetFormBlocks(groups.map((group) => group.id));

  if (!target) {
    appliedProfile = null;
    setFormNotice("", false);
    updatePrefsPreview();
    renderProfileCombo();
    return;
  }

  const parsed = splitPrefsAndMacros(target.config);
  const ignored = applyPrefEntries(parsed);
  const mismatched = importMismatches(parsed);
  appliedProfile = target;
  updatePrefsPreview();
  renderProfileCombo();

  const lines = [];
  if (ignored.length) lines.push(t("import.ignored", { keys: ignored.join(", ") }));
  if (mismatched.length) lines.push(t("import.mismatch", { keys: mismatched.join(", ") }));
  setFormNotice(lines.join(" "), lines.length > 0);
}

async function loadProfiles() {
  const { profiles } = await fetchJson("/api/profiles");
  profileCatalog = profiles;
  renderProfileCombo();
}

function applyUrlProfile() {
  const requested = new URLSearchParams(location.search).get("profile");
  if (!requested) return;
  const match = profileCatalog.find((item) => item.id === requested);
  if (!match) {
    setFormNotice(t("profile.notFound", { id: requested }), true);
    return;
  }
  openProfileDialog(match);
}

function bindProfiles() {
  renderProfileCombo();
  $("profileCancel").addEventListener("click", cancelProfileDialog);
  $("profileConfirm").addEventListener("click", confirmProfileDialog);
  $("profileDialog").addEventListener("close", cancelProfileDialog);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && pendingProfile !== undefined) {
      event.preventDefault();
      cancelProfileDialog();
    }
  });
  document.addEventListener("languagechange", () => {
    renderProfileCombo();
    if (pendingProfile !== undefined) renderProfileDialog();
  });
}
