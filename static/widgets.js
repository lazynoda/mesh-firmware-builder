// Shared widgets: the device-picker style combobox, the (?) help popovers and
// escapeHtml. Loaded before app.js on the builder page and before builds.js on
// /builds, so both pages share one look and one behaviour. Plain globals, like
// the rest of the frontend (no modules, no build step).

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[char]);
}

// Minimal combobox: a text box that filters its list by substring. <datalist> would
// be less code, but iOS Safari barely supports it and this page is used on phones.
// The visible input is only for searching; the hidden .combo-value holds the value
// and fires `change`, so the rest of the form reads it like any other field.
function comboHtml(items, selectedValue, { valueAttrs = "", placeholder = "" } = {}) {
  const selected = items.find((item) => item.value === selectedValue);
  return `
    <div class="combo">
      <input class="combo-input" type="text" autocomplete="off" role="combobox" aria-expanded="false"
        aria-autocomplete="list" placeholder="${escapeHtml(placeholder)}"
        value="${escapeHtml(selected ? selected.label : "")}">
      <input class="combo-value" type="hidden" ${valueAttrs} value="${escapeHtml(selected ? selected.value : "")}">
      <ul class="combo-list" role="listbox" hidden>
        ${items
          .map(
            (item) =>
              `<li role="option" data-value="${escapeHtml(item.value)}"${item.deviceId ? ` data-device-id="${escapeHtml(item.deviceId)}"` : ""}${item.platformioEnv ? ` data-platformio-env="${escapeHtml(item.platformioEnv)}"` : ""}${item.tags ? ` data-tags="${escapeHtml(item.tags)}"` : ""}${item.className ? ` class="${escapeHtml(item.className)}"` : ""}${item.value === selectedValue ? ' aria-selected="true"' : ""}>${item.icon ? `<img class="combo-icon" src="${escapeHtml(item.icon)}" alt="">` : ""}${escapeHtml(item.label)}</li>`,
          )
          .join("")}
      </ul>
    </div>`;
}

function closeCombos(except = null) {
  for (const root of document.querySelectorAll(".combo")) {
    if (root === except) continue;
    setComboOpen(root, false);
  }
}

// Punctuation is dropped from both sides so "promicro" finds "Pro-micro" and
// "gpsmode" finds "CONFIG_GPS_MODE".
function comboNormalize(text) {
  return text.toLowerCase().replace(/[^a-z0-9]/g, "");
}

function setComboOpen(root, open) {
  root.querySelector(".combo-list").hidden = !open;
  root.querySelector(".combo-input").setAttribute("aria-expanded", String(open));
}

// Opening shows everything: the box holds the current label, which would otherwise
// filter the list down to the one option already chosen.
function openCombo(root) {
  for (const item of root.querySelectorAll(".combo-list li")) item.hidden = false;
  setComboOpen(root, true);
  const input = root.querySelector(".combo-input");
  if (!input.readOnly) input.select();
}

function comboItemMatches(item, query) {
  if (comboNormalize(item.textContent).includes(query)) return true;
  if (item.dataset.deviceId && comboNormalize(item.dataset.deviceId).includes(query)) return true;
  if (item.dataset.platformioEnv && comboNormalize(item.dataset.platformioEnv).includes(query)) return true;
  if (item.dataset.tags && item.dataset.tags.split(" ").some((tag) => tag.includes(query))) return true;
  return false;
}

function filterCombo(root) {
  const query = comboNormalize(root.querySelector(".combo-input").value);
  let visible = 0;
  for (const item of root.querySelectorAll(".combo-list li")) {
    item.hidden = query !== "" && !comboItemMatches(item, query);
    if (!item.hidden) visible += 1;
  }
  setComboOpen(root, visible > 0);
}

// Typing without picking must not leave a label that contradicts the stored value.
function restoreComboLabel(root) {
  const current = root.querySelector(".combo-value").value;
  const item = Array.from(root.querySelectorAll(".combo-list li")).find((li) => li.dataset.value === current);
  root.querySelector(".combo-input").value = item ? item.textContent.trim() : "";
}

function chooseComboItem(root, item) {
  const value = root.querySelector(".combo-value");
  value.value = item.dataset.value;
  root.querySelector(".combo-input").value = item.textContent.trim();
  for (const other of root.querySelectorAll(".combo-list li")) other.removeAttribute("aria-selected");
  item.setAttribute("aria-selected", "true");
  closeCombos();
  // Focus stays on the box (see the mousedown handler); a later click on it
  // must reopen the list, which focusin alone would not do.
  root.querySelector(".combo-input").blur();
  value.dispatchEvent(new Event("change", { bubbles: true }));
}

// Every <select> on the page gets the device picker's look. The native select
// stays in the DOM, hidden, as the .combo-value: code keeps reading .value,
// replacing its options and toggling .disabled, and the skin follows along.
// An option's class is copied onto its list item (is-unavailable mutes it).
// Short lists open as a plain menu; long ones can be filtered by typing.
const COMBO_FILTER_MIN_OPTIONS = 9;

function skinSelect(select) {
  if (select.dataset.skinned) return;
  select.dataset.skinned = "1";
  const root = document.createElement("div");
  root.className = "combo";
  const input = document.createElement("input");
  input.className = "combo-input";
  input.type = "text";
  input.autocomplete = "off";
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-expanded", "false");
  input.setAttribute("aria-autocomplete", "list");
  const list = document.createElement("ul");
  list.className = "combo-list";
  list.setAttribute("role", "listbox");
  list.hidden = true;
  select.replaceWith(root);
  root.append(input, select, list);
  select.classList.add("combo-value");
  select.hidden = true;

  const syncLabel = () => {
    const option = select.selectedOptions[0];
    input.value = option ? option.textContent.trim() : "";
    for (const item of list.children) {
      if (item.dataset.value === select.value) item.setAttribute("aria-selected", "true");
      else item.removeAttribute("aria-selected");
    }
  };
  const syncOptions = () => {
    list.innerHTML = Array.from(select.options)
      .map(
        (option) =>
          `<li role="option" data-value="${escapeHtml(option.value)}"${option.className ? ` class="${escapeHtml(option.className)}"` : ""}>${escapeHtml(option.textContent.trim())}</li>`,
      )
      .join("");
    input.readOnly = select.options.length < COMBO_FILTER_MIN_OPTIONS;
    syncLabel();
  };
  const syncDisabled = () => {
    input.disabled = select.disabled;
  };

  // Assigning .value fires no event, so wrap the setter for this element.
  const proto = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
  Object.defineProperty(select, "value", {
    configurable: true,
    get: () => proto.get.call(select),
    set: (value) => {
      proto.set.call(select, value);
      syncLabel();
    },
  });
  select.addEventListener("change", syncLabel);
  new MutationObserver(() => {
    syncOptions();
    syncDisabled();
  }).observe(select, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["disabled"] });
  syncOptions();
  syncDisabled();
}

function skinSelects() {
  document.querySelectorAll("select").forEach(skinSelect);
}

function bindCombos() {
  document.addEventListener("focusin", (event) => {
    const input = event.target.closest?.(".combo-input");
    if (!input) return closeCombos();
    const root = input.closest(".combo");
    closeCombos(root);
    openCombo(root);
  });
  document.addEventListener("input", (event) => {
    if (!event.target.matches?.(".combo-input")) return;
    filterCombo(event.target.closest(".combo"));
  });
  // Keep focus in the text box while an option is pressed, so the box never
  // blurs and refocuses mid-click.
  document.addEventListener("mousedown", (event) => {
    if (event.target.closest?.(".combo-list li")) event.preventDefault();
  });
  document.addEventListener("click", (event) => {
    const item = event.target.closest?.(".combo-list li");
    if (item) {
      // Every combo sits inside a <label>. Without this the click also
      // activates the label, which focuses the text box and reopens the list.
      event.preventDefault();
      return chooseComboItem(item.closest(".combo"), item);
    }
    if (!event.target.closest?.(".combo")) closeCombos();
  });
  document.addEventListener("keydown", (event) => {
    if (!event.target.matches?.(".combo-input")) return;
    const root = event.target.closest(".combo");
    if (event.key === "Escape") {
      restoreComboLabel(root);
      closeCombos();
    } else if (event.key === "Enter") {
      event.preventDefault();
      // A read-only menu shows every option, so Enter keeps the current one.
      const first = event.target.readOnly
        ? root.querySelector('.combo-list li[aria-selected="true"]')
        : root.querySelector(".combo-list li:not([hidden])");
      if (first) chooseComboItem(root, first);
    }
  });
  document.addEventListener("focusout", (event) => {
    if (!event.target.matches?.(".combo-input")) return;
    const root = event.target.closest(".combo");
    // Give a click on an option time to land before tidying up.
    setTimeout(() => {
      if (root.isConnected && !root.contains(document.activeElement)) {
        restoreComboLabel(root);
        setComboOpen(root, false);
      }
    }, 150);
  });
}

// (?) buttons: hover and keyboard focus are pure CSS; a tap or click toggles the
// box so it also works on touch screens. A click elsewhere or Escape closes it.
// Centred on the (?) by default; near a screen edge, slide it back inside.
function placeHelpPop(help) {
  const pop = help.querySelector(".help-pop");
  pop.style.setProperty("--help-shift", "0px");
  const rect = pop.getBoundingClientRect();
  const margin = 8;
  let shift = 0;
  if (rect.right > window.innerWidth - margin) shift = window.innerWidth - margin - rect.right;
  if (rect.left + shift < margin) shift = margin - rect.left;
  pop.style.setProperty("--help-shift", `${Math.round(shift)}px`);
}

function wireHelpTips() {
  const place = placeHelpPop;
  for (const help of document.querySelectorAll(".help")) {
    help.addEventListener("mouseenter", () => place(help));
    help.addEventListener("focusin", () => place(help));
  }
  const closeAll = (except) => {
    for (const el of document.querySelectorAll(".help.open")) {
      if (el !== except) el.classList.remove("open");
    }
  };
  for (const button of document.querySelectorAll(".help-tip")) {
    button.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      const help = button.closest(".help");
      closeAll(help);
      place(help);
      help.classList.toggle("open");
    });
  }
  document.addEventListener("click", () => closeAll(null));
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    closeAll(null);
    // A key press makes the focused (?) match :focus-visible, which shows the box again.
    if (document.activeElement?.classList.contains("help-tip")) document.activeElement.blur();
  });
}
