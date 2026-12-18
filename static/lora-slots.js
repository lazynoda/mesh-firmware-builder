// Frequency slot field: per-firmware maximum lookup, live hint and validation.
// Loaded after profiles.js and before app.js; uses app.js globals at call time.

function loraSlotMax(version, region, key) {
  const entries = state.buildOptions.loraSlots.entries;
  if (!parseVersion(version)) return null;
  let best = null;
  for (const entry of entries) {
    if (!versionAtLeast(version, entry.sinceFirmwareVersion)) continue;
    if (!best || versionAtLeast(entry.sinceFirmwareVersion, best.sinceFirmwareVersion)) best = entry;
  }
  if (!best) return null;
  const slots = best.slots[region];
  if (!slots || !(key in slots)) return null;
  return slots[key];
}

function loraSlotHint(info) {
  if (info.ignored) return t("step3.slotIgnored");
  if (info.max === 0) return t("step3.slotNoFit");
  if (info.lookupMissing) return t("step3.slotHintAuto");
  const vars = { max: info.max, region: info.regionLabel };
  if (info.custom) return t("step3.slotHintCustom", { ...vars, bw: info.bwLabel });
  return t("step3.slotHintPreset", { ...vars, preset: info.presetLabel });
}

function loraSlotFieldInfo() {
  const regionSelect = $("loraRegion");
  const regionValue = regionSelect.value;
  const region = regionValue.split("_RegionCode_")[1];
  const regionLabel = regionSelect.options[regionSelect.selectedIndex].textContent;
  const presetSelect = $("modemPreset");
  const presetValue = presetSelect.value;
  const preset = presetValue.split("_ModemPreset_")[1];
  const presetLabel = presetSelect.options[presetSelect.selectedIndex].textContent;
  const custom = customLoraActive();
  const bandwidth = $("loraBandwidth").value;
  const key = custom ? `bw${bandwidth}` : preset;
  const lookup = loraSlotMax(selectedGateVersion(), region, key);
  const lookupMissing = lookup === null;
  const max = lookupMissing ? state.buildOptions.customLora.fields.channelNum.max : lookup;
  const ignored = custom && Number($("loraOverrideFreq").value) !== 0;
  const bwLabel = BANDWIDTH_LABELS[bandwidth] || bandwidth;
  const info = { custom, region, regionLabel, presetLabel, key, lookupMissing, max, ignored, bwLabel };
  info.disabled = !ignored && !lookupMissing && max === 0;
  info.hint = loraSlotHint(info);
  return info;
}

function syncLoraSlotField() {
  if (!state.buildOptions) return null;
  const info = loraSlotFieldInfo();
  $("loraChannelNum").disabled = info.disabled;
  $("loraChannelNumHint").textContent = info.hint;
  return info;
}

function validateLoraSlot(info) {
  const input = $("loraChannelNum");
  const raw = info.disabled ? "" : input.value.trim();
  if (raw === "") {
    input.classList.remove("fieldError");
    return "";
  }
  if (info.custom && raw === "0") {
    input.classList.remove("fieldError");
    return "0";
  }
  const bound = info.ignored ? state.buildOptions.customLora.fields.channelNum.max : info.max;
  const valid = /^\d+$/.test(raw) && Number(raw) >= 1 && Number(raw) <= bound;
  input.classList.toggle("fieldError", !valid);
  if (!valid) throw new Error(t("error.slotRange", { max: bound }));
  return raw;
}
