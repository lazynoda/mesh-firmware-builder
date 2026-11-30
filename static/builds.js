// The /builds page: every build, newest first, with a filter per column.
// The rows come from the page itself (#buildsData, written by the server);
// there is no API behind this page. Nothing here is personal: see build_list.py.

const $ = (id) => document.getElementById(id);
const BUILDS = JSON.parse($("buildsData").textContent || "[]");
const ALL = "";

// Column filters, in table order. Each reads one value from a row; options is a
// list, so it is matched per entry ("none" stands for a build without options).
const FILTERS = [
  { id: "filterDate", value: (b) => dayKey(b.createdAt), label: (v) => dayLabel(v), order: "desc" },
  { id: "filterFirmware", value: (b) => b.firmware },
  { id: "filterVersion", value: (b) => b.version, order: "version" },
  { id: "filterBoard", value: (b) => b.board },
  { id: "filterOptions", values: (b) => (b.options.length ? b.options : ["none"]), label: (v) => optionLabel(v) },
  { id: "filterStatus", value: (b) => b.status, label: (v) => t(`builds.status.${v}`) },
];

// Dates and times in the builder's own timezone, whatever the reader's is.
const ZONE = "Europe/Madrid";

function dayKey(iso) {
  // en-CA formats as YYYY-MM-DD, which also sorts as text.
  return new Intl.DateTimeFormat("en-CA", { timeZone: ZONE, year: "numeric", month: "2-digit", day: "2-digit" }).format(
    new Date(iso),
  );
}

function dayLabel(key) {
  const [y, m, d] = key.split("-").map(Number);
  return new Intl.DateTimeFormat(currentLang(), { timeZone: "UTC", day: "numeric", month: "short", year: "numeric" }).format(
    new Date(Date.UTC(y, m - 1, d, 12)),
  );
}

function dateTimeLabel(iso) {
  return new Intl.DateTimeFormat(currentLang(), {
    timeZone: ZONE,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(iso));
}

function optionLabel(option) {
  return t(`builds.option.${option}`);
}

// x.y.z as numbers, so v2.8.10 sorts after v2.8.9; text decides only ties.
function versionKey(text) {
  const match = /(\d+)\.(\d+)\.(\d+)/.exec(text);
  return match ? [Number(match[1]), Number(match[2]), Number(match[3])] : [-1, -1, -1];
}

function compareVersionsDesc(a, b) {
  const ka = versionKey(a);
  const kb = versionKey(b);
  for (let i = 0; i < 3; i += 1) if (ka[i] !== kb[i]) return kb[i] - ka[i];
  return a < b ? 1 : a > b ? -1 : 0;
}

function valuesOf(filter, build) {
  return filter.values ? filter.values(build) : [filter.value(build)];
}

function fillFilters() {
  for (const filter of FILTERS) {
    const select = $(filter.id);
    const current = select.value;
    const seen = new Set();
    for (const build of BUILDS) for (const value of valuesOf(filter, build)) seen.add(value);
    let values = Array.from(seen);
    if (filter.order === "desc") values.sort().reverse();
    else if (filter.order === "version") values.sort(compareVersionsDesc);
    else values.sort((a, b) => String(filter.label ? filter.label(a) : a).localeCompare(String(filter.label ? filter.label(b) : b)));
    const label = filter.label || ((v) => v);
    select.innerHTML = [`<option value="${ALL}">${escapeHtml(t("builds.all"))}</option>`]
      .concat(values.map((v) => `<option value="${escapeHtml(v)}">${escapeHtml(label(v))}</option>`))
      .join("");
    select.value = values.includes(current) ? current : ALL;
  }
}

function matches(build) {
  return FILTERS.every((filter) => {
    const wanted = $(filter.id).value;
    return wanted === ALL || valuesOf(filter, build).includes(wanted);
  });
}

function reasonText(code) {
  const key = `buildError.${code}`;
  return t(key) !== key ? t(key) : t("buildError.unknown");
}

// A failed build shows its reason behind a (?), like the help on the builder page:
// hover, keyboard focus or a tap opens it.
function statusCell(build) {
  const text = escapeHtml(t(`builds.status.${build.status}`));
  if (build.status !== "failed") return `<span class="build-status build-status-${build.status}">${text}</span>`;
  // One wrapper, so the badge and its (?) stay together in the phone layout.
  return `<span class="build-status-group"><span class="build-status build-status-failed">${text}</span><span class="help">
      <button class="help-tip" type="button" aria-label="${escapeHtml(t("builds.reason"))}">?</button>
      <span class="help-pop" role="tooltip">${escapeHtml(reasonText(build.reason))}</span>
    </span></span>`;
}

// data-label repeats the column name for the phone layout, where each row
// becomes a card and the table header is hidden.
function cell(labelKey, html, className = "") {
  return `<td data-label="${escapeHtml(t(labelKey))}"${className ? ` class="${className}"` : ""}>${html}</td>`;
}

function render() {
  const rows = BUILDS.filter(matches);
  $("buildsBody").innerHTML = rows.length
    ? rows
        .map(
          (b) => `<tr>
            ${cell("builds.colDate", escapeHtml(dateTimeLabel(b.createdAt)), "mono")}
            ${cell("builds.colFirmware", escapeHtml(b.firmware))}
            ${cell("builds.colVersion", escapeHtml(b.version), "mono")}
            ${cell("builds.colBoard", escapeHtml(b.board))}
            ${cell(
              "builds.colOptions",
              b.options.map((o) => `<span class="build-option">${escapeHtml(optionLabel(o))}</span>`).join(" ") ||
                '<span class="muted">—</span>',
            )}
            ${cell("builds.colStatus", statusCell(b), "build-status-cell")}
          </tr>`,
        )
        .join("")
    : `<tr><td colspan="6" class="muted">${escapeHtml(t("builds.empty"))}</td></tr>`;
  $("buildsCount").textContent = t("builds.count", { shown: rows.length, total: BUILDS.length });
}

// The rows are re-rendered on every filter change, so the (?) buttons are
// handled by delegation once, with the same behaviour as wireHelpTips().
function bindReasonTips() {
  const closeAll = (except) => {
    for (const el of document.querySelectorAll(".help.open")) if (el !== except) el.classList.remove("open");
  };
  const body = $("buildsBody");
  body.addEventListener("mouseover", (event) => {
    const help = event.target.closest?.(".help");
    if (help) placeHelpPop(help);
  });
  body.addEventListener("focusin", (event) => {
    const help = event.target.closest?.(".help");
    if (help) placeHelpPop(help);
  });
  document.addEventListener("click", (event) => {
    const button = event.target.closest?.("#buildsBody .help-tip");
    if (!button) return closeAll(null);
    event.preventDefault();
    const help = button.closest(".help");
    closeAll(help);
    placeHelpPop(help);
    help.classList.toggle("open");
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    closeAll(null);
    if (document.activeElement?.classList.contains("help-tip")) document.activeElement.blur();
  });
}

function renderAll() {
  applyI18n();
  document.title = `${t("builds.title")} · Mesh Firmware Builder`;
  fillFilters();
  render();
}

applyI18n();
skinSelects();
bindCombos();
bindReasonTips();
for (const filter of FILTERS) $(filter.id).addEventListener("change", render);
document.querySelectorAll("[data-lang]").forEach((button) => {
  button.addEventListener("click", () => setLang(button.dataset.lang));
});
document.addEventListener("languagechange", renderAll);
renderAll();
