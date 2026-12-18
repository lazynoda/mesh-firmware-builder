# Frontend

The frontend is plain HTML, CSS and JavaScript served straight from `static/`
by `meshtastic_builder.app`. There is no bundler, no `package.json`, and no
build step: editing a file in `static/` and reloading the page is the whole
development loop.

## Files

| File | Purpose |
| --- | --- |
| `static/index.html` | Page shell and the step form. |
| `static/about.html` | The `/about` page: what the service is, where it runs, retention, trust. |
| `static/builds.html` | Template of the `/builds` page (build list); the server fills in the rows. |
| `static/styles.css` | Design tokens, shell, panels, buttons, form controls. |
| `static/i18n.js` | Spanish/English dictionary, `t()`, language toggle. |
| `static/widgets.js` | Shared widgets: the combobox (`skinSelects`, `bindCombos`), the (?) help popovers (`wireHelpTips`) and `escapeHtml`. Loaded before `profiles.js`, `app.js` and `builds.js`. |
| `static/profiles.js` | Regional mesh profile popup and `/?profile=<id>` handling. Loaded after `widgets.js` and before `app.js`. |
| `static/app.js` | Form logic, per-block resets, `userPrefs.jsonc` generation, submit and polling. |
| `static/builds.js` | The `/builds` page: filters and table. |
| `static/prefs-import.js` | "Import userPrefs" dialog: parses a `userPrefs.jsonc` back into the form. |
| `static/favicon.svg` | Shared [meshtastic.es](https://meshtastic.es) mark. |

## Styling

Tokens, reset, `.shell`, `.app-header`, `.panel`, `.btn` and `.status-line` come
from the shared meshtastic.es app template, so this service matches the other
community tools. The template ships no form control styles, so inputs, selects,
grids, channel rows and the result list are authored here following the same
recipe: `--panel2` background, `--border` outline, accent-coloured focus ring,
transitions capped at 0.15s.

Design rules worth keeping:

- `--accent` (cyan) is the only brand colour. `--warn` and `--danger` mean state,
  never branding.
- State colours appear as ~12% tints over transparent, never as solid fills.
- Dark theme only, by design.
- Two button emphasis levels: `.btn` and `.btn.btn-primary`.
- Radius 10px for panels, 8px (`--radius`) for controls.
- Step numbers come from a CSS counter on `#buildForm .panel h2::before`, so
  panels can be added, hidden or reordered without renumbering markup.

## Internationalization

`i18n.js` holds one flat dictionary per language. Static markup is translated
through `data-i18n` and `data-i18n-placeholder` attributes; strings built in
JavaScript call `t(key, vars)` with `{name}` placeholders. `data-i18n-html`
exists for the few strings that carry an inline link or `<code>` span; it
assigns `innerHTML`, so only dictionary text may use it.

The initial language comes from `localStorage`, falling back to
`navigator.language`. Switching dispatches a `languagechange` event, which
re-renders the channel rows, the status line and the result panel.

Backend error messages are still Spanish only and are shown verbatim.

## The About Page

`/about` is served by the same handler from `static/about.html`. It loads
`i18n.js` but not `app.js`, which queries form elements that do not exist
there, so its own inline script does the language binding. The retention window
is read from `/api/build-options` rather than written into the copy, so it
cannot drift from `MB_ARTIFACT_TTL_DAYS`.

## The Build List

`/builds` lists every build request, newest first: date and time (Europe/Madrid),
firmware, version, board, the step-1 options (Meshtastic® UI, JenCore + RNode)
and the status. A failed build shows its reason behind a (?) next to the
status, using the same `buildError.<code>` texts as the build page; hover,
keyboard focus or a tap opens it. Each column has a filter above the table,
skinned like every other dropdown. On a phone each build becomes a card.

It carries no personal data. `meshtastic_builder/build_list.py` reads a fixed
list of columns and never touches `prefs_jsonc` (owner names, WiFi and MQTT
passwords, keys), `public_token` (the private download link), `error_message`
or the build log; the failure reason is the stable error code only.
`tests/test_build_list.py` checks that none of those reach the page.

The options are read from the stored board label, which records what the user
ticked: a fork board whose own name ends in "Hybrid" is a board, not an option.
Branch firmwares show `x.y.z (<short commit>)` as their version, and expired
builds count as succeeded (they produced a firmware; only the ZIP is gone).

The rows are written into the page itself as JSON, with no API behind it, so
the page is the only path to protect. It has no login of its own and is **off
by default**: set `MB_BUILD_LIST_ENABLED=1` only behind a reverse proxy that asks
for a password on `/builds`. When off, `/builds` answers 404. The response is
`Cache-Control: no-store` and `noindex`.

## Deep Links

A build lives at `/build/<token>` (old `/?build=<token>` links redirect there).
After a successful submit the browser navigates to that URL with
`location.assign`, a real navigation, so the private link lands in the browser
history and survives a closed tab. Nothing else records the build for the user,
so the build page shows its own URL as the headline, with a copy button, and
says it is the only way back. If the request fails (validation, server error),
the user stays on the form with the error.

The build page hides the form, loads the build and polls it every 5 seconds
until it finishes. Going back from it returns to the form, which the browser may
show empty.

While the build is queued or running, the status line also shows its place in
the queue and a time estimate, from the `queue` object of
`GET /api/builds/<token>` (see [api.md](api.md)), refreshed on every 5-second
poll:

- queued with builds ahead: "2 por delante · lista en ~36 min";
- queued with nobody ahead: nothing extra, because the worker claims it within
  seconds;
- running: "quedan ~4 min", then "tardando mas de lo habitual" once past the
  estimate;
- when the server returns `remainingSeconds: null` (queue looks stuck), only
  the position is shown, with no time.

Times are rounded up to the minute and prefixed with `~`. The server estimates
warm builds (same firmware, commit and board already built, marked warm, or
queued/running ahead) separately from cold ones.

Once a build has succeeded and reported compiler cache totals (`cacheTotal > 0`),
the status line shows how much came from ccache (`"{n} % reutilizado de builds
anteriores"` / `"{n}% reused from earlier builds"` when `cacheHits > 0`, or
`"Primera build de esta placa y versión"` / `"First build of this board and
version"` when `cacheHits == 0`; nothing when `null` or `0`).

## Version selector

Versions arrive newest first from `/api/firmware-versions`. A release with
`revoked: true` is labelled `step1.revokedLabel` ("(revocada)") and muted in
the list like an unavailable board (`is-unavailable`, copied from the option's
class by `skinSelect`), is never picked
by default (the first non-revoked version is), and selecting it shows
`#firmwareRevokedHint` under the selector: the later non-revoked release of the
same or a newer `x.y.z` that replaces it, text only. `compareVersions` orders
versions by `x.y.z` as numbers, then by `published_at` within the same
`x.y.z`; the unavailable-board hint uses it too.

## Version Gating

Two independent mechanisms keep the form honest across firmware versions:

- **Template gating.** Any element carrying `data-pref-key="USERPREFS_..."` is
  hidden when the selected tag's `userPrefs.jsonc` template does not define that
  key. `setPref` drops such keys anyway, so the hiding is cosmetic but keeps the
  form from promising settings the build would ignore.
- **Enum gating.** `REGION_OPTIONS` and `PRESET_OPTIONS` carry an optional third
  element, the firmware version that introduced the value. `populateStaticSelects(tag)`
  filters on it and preserves the current selection when it survives. This
  matters because protobuf enum names change: `ITU23_2M` existed only in
  2.7.23–2.7.24 and became `ITU2_2M`/`ITU3_2M`, and an unknown identifier fails
  at compile time, not at submit time.

The channel cap (3, or 8 from `eightChannelsSinceFirmwareVersion`) comes from
`/api/build-options` as well.

## Importing userPrefs

The "Import userPrefs" button above the form opens a `<dialog>` with a textarea.
"Choose file..." only reads the file into that textarea (so it can be checked or
edited before importing); dropping a file on the textarea does the same. Nothing
is sent to the server: `static/prefs-import.js` parses the JSONC in the browser.

- Validation before anything is touched: JSONC syntax, a top-level object, every
  key `USERPREFS_*`, scalar values, 64 KB cap, byte arrays of the right length.
  An error keeps the dialog open with the reason.
- Firmware, version and device are not in the JSON, so the import applies on top
  of whatever is selected. Keys the selected version lacks, and channels above its
  cap, are listed in the notice above the form.
- The owner long and short names are never imported: every node needs its own.
- The advanced-option macros the preview writes as comments are read back, so a
  manual LoRa profile round-trips too.
- After applying, the form is re-read and any key that did not come out with the
  same value (e.g. an enum the version lacks) is listed as "check these".
- Keys no dedicated control owns go to "Other config values", except values equal
  to the template default, which come back by themselves.

## Mesh Profile Popup

The `"Elegir perfil"` / `"Choose profile"` button in the bar above the form
(next to "Importar userPrefs" / "Import userPrefs", handled by
`static/profiles.js`) offers regional mesh presets loaded from
`GET /api/profiles`; see [Mesh Profiles](profiles.md). The button is hidden
when `/api/profiles` returns no profiles.

- The button opens `#profilePickerDialog`, a `<dialog>` outside the form with
  the `import-dialog` class. Its search box is focused on open and filters rows
  by the normalised profile name or any normalised tag (`comboNormalize`,
  substring match); no match shows a short message. Rows are in the order
  `/api/profiles` returns them.
- Each row is a real `<button type="button">` (keyboard focusable, Enter/Space
  activates it) with the PNG icon (file at most 96x64) shown 32 px tall,
  width from its aspect ratio, at most 48 px wide (`alt=""`), the profile
  name, and a small second line with the translated
  titles of the blocks it rewrites, mapped via `previewGroups` in
  `static/app.js`. Profile names and tags are never translated. "Cancelar" /
  "Cancel", `Escape` or closing the dialog changes nothing: the preview stays
  byte-identical.
- Clicking a row applies the profile immediately and closes the popup, with no
  second step. Every block touched by the new profile and every
  block touched by the previously applied profile goes through
  `resetFormBlocks` in `static/app.js` (the page load runs the same
  `BLOCK_RESETS`, so each default lives in one place: inputs and checkboxes in
  `index.html`, restored from `defaultValue`/`defaultChecked`; enum selects in
  `STATIC_SELECTS`; manual LoRa and OK-to-MQTT in `data/build_options.json`; the
  channel list in `defaultChannel()`; a primary channel name that still follows
  the modem preset goes back with the LoRa block). The profile's keys are then
  written through the shared `applyPrefEntries` / `importMismatches` helpers in
  `static/prefs-import.js`, leaving every other section (including node names,
  firmware, version and board) untouched. The notice above the form says
  `"Perfil aplicado: {name}."` / `"Profile applied: {name}."`, followed by the
  ignored/mismatch lines when there are any. There is no unapply and no "None"
  entry.
- `/?profile=<id>` applies `<id>` directly once the initial catalogs finish
  loading, with no dialog, exactly as clicking its row would, and shows the
  `"Perfil aplicado"` notice. An unknown id applies nothing and shows the
  unknown-profile notice. The URL is never rewritten.

## Form Groups

The form is split into the settings most users touch and everything else:

1. Firmware and device. Under the device picker, level with the repository
   link under the firmware, the "Meshtastic UI" checkbox with a (?) help
   button; it shows only for boards with `mui` and is unticked whenever it is
   hidden. Under it, the same way, the "JenCore + RNode (hybrid)" checkbox for
   boards with `hybrid` (Jentastic), unticked by default; ticking one of the
   two unticks the other. The (?) box opens on hover, keyboard focus or tap
   (`wireHelpTips()`), closes on an outside click or Escape, and slides back
   inside the screen near an edge.
2. Node: long/short name and timezone.
3. LoRa radio: region, modem preset, TX power, manual LoRa parameters.
4. Device: role, rebroadcast mode, node info and device telemetry intervals.
5. Channels.
6. `<details class="collapsible">`: Bluetooth and WiFi.
7. `<details class="collapsible">`: MQTT.
8. `<details class="collapsible">`: Position and GPS.
9. `<details class="collapsible">`: Security.
10. `<details class="collapsible">`: Other config values.
11. Review and submit.

A channel row is a grid of two cells, the drag handle and a `.channel-fields`
grid holding the inputs. Nesting them keeps the handle out of the field columns;
when it shared the row grid, a phone gave it half the width and pushed the name
into the second column.

`USERPREFS_FIXED_GPS` is a presence flag: the firmware only tests `#ifdef`, so the
form writes it with an empty value. That is why fixed position needs a control of
its own and cannot be set from the free-form section, which skips empty values.
The coordinates are multiplied into an int32 by the firmware, so they are checked
against a plain-decimal pattern as well as a range; scientific notation would be
quoted by the build script and then fail to compile.

Every collapsed section is closed by default and its panels are not numbered
steps.

## What the Preview Guarantees

The textarea is submitted verbatim as `prefsJsonc`, so it is the source of truth
for the build, not a display. Audited by mutating all 50 controls and diffing the
preview: every one is reflected, and a full submission produced an artifact whose
`userPrefs.jsonc` matched the preview key for key and value for value.

Keys are grouped and ordered to mirror the form, with a comment naming each
block, so a setting is found where the page put it. `previewGroups` holds that
order; a key missing from it still appears, under the trailing defaults block,
so nothing can be hidden by forgetting to list it.

Two things reach the firmware without coming from an ordinary control:

- The template's active (uncommented) defaults. `buildPrefs` seeds them from
  `state.templateDefaults` so the preview shows them rather than the server
  silently adding them during the merge.
- The macros the advanced options expand into (manual LoRa, and `ok_to_mqtt`
  below 2.8.0). `buildPrefs` writes them as ordinary entries in the LoRa block,
  never as comments: a commented line looks like a setting but the firmware
  never sees it. The server accepts them in `prefsJsonc` only together with the
  `codeOptions` that produce them, and its own copy wins.

With manual LoRa on, the preview has no `USERPREFS_LORACONFIG_MODEM_PRESET`: the
radio ignores the preset (`use_preset = false`) and its selector is disabled, so
the file would otherwise name a preset the node does not use.

The preview is painted by the first synchronous render, before any request
finishes, so it is never blank while the page waits on the network. It then
repaints as the device list and the tag's template arrive. Anything `buildPrefs`
reads must therefore tolerate a control that does not exist yet: the device
picker is built by `loadDevices`, which is why `wifiSupported` guards it.

When a value fails validation the preview keeps its last good content and the
status line carries the error. `submitBuild` re-runs `updatePrefsPreview` and
aborts if it fails, so a stale preview can never be submitted.

## Notes Under the Preview

`#buildNotes`, a second collapsible right under the preview, lists what the
builder does beyond compiling that file, for people who copy the preview into
their own builds. `static/build-notes.js` builds it from the form state and the
prefs the preview was just painted from (`updatePrefsPreview` calls
`renderBuildNotes(prefs)`), so it always describes that exact file:

- Warnings (yellow, counted in the summary): withdrawn release, board this
  version cannot build, each source patch the worker would stage, and values
  the builder rewrites before compiling (shell-escaped text, leading zeros,
  text starting with `{`), with the exact line it compiles.
- Notes: manual LoRa (preset unused, check it is legal), private data in clear
  (WiFi password, an MQTT password other than the public default, private
  channel keys), that these are factory defaults, and the steps to build the
  same firmware by hand: repository, commit, file, patches, `pio run -e <env>`
  (the `-tft`/`-hybrid` env when ticked).

The rules mirror the server on purpose and are tested against it:
`notePatches` follows `builder.stage_patches` and `compilerValue` follows
`jsonc._value_for_compiler`; `tests/frontend/notes.test.mjs` runs the server
functions on the same cases and fails on any difference. A new patch, a new
value rewrite or a new page warning must be added here too, or the people who
build by hand will not hear about it.

## Comboboxes

The device picker and the free-form key picker are comboboxes, not `<select>`
elements: a text box that filters its list by substring as you type. `<datalist>`
would have been less code, but iOS Safari barely supports it and this page is
mostly read on a phone.

The visible input only searches. A hidden `.combo-value` sibling holds the real
value and fires `change`, so the rest of the form reads it like any other field
(`$("deviceId").value` still works). Matching drops punctuation from both sides,
so "promicro" finds "Pro-micro" and "gpsmode" finds `CONFIG_GPS_MODE`. In the
device picker it also matches the board id and PlatformIO environment (stored as
data attributes on each option), so "t096" finds "Heltec Mesh Node 096"
(`heltec-mesh-node-t096`) while labels stay unchanged. Focusing
reveals the whole list, because the box holds the current label and would
otherwise filter down to the option already chosen.

## Other Config Values

Rather than grow a control per key, the last section lets the user pick any key
from the selected tag's template and type its value. The dropdown lists keys
alphabetically without the `USERPREFS_` prefix, and uses the sample value from
the template as the input placeholder so the expected shape is visible.

`FORM_MANAGED_KEYS` in `static/app.js`, plus the channel-key pattern and the
macro names the advanced options expand into, lists what the dedicated controls
already own; those keys are filtered out so a setting can never have two sources. **Add to that set whenever a new dedicated control is
added**, or the same key becomes settable twice. A key already chosen in one row
is filtered out of the others.

The values go through `setPref` like any other, so they land in the preview and
in the submission, and the server validates them against the same per-key rules.
There is no client-side value check here, so a wrong value is reported by the
server on submit.

`[hidden]` is forced to `display: none !important` in `static/styles.css`. Author
rules set `display` on labels and panels, which otherwise beats the user-agent
rule for the attribute and leaves a control that JavaScript has hidden still on
screen. Every gating path here sets `.hidden`, so that rule is what makes them
work. Bluetooth and WiFi are ordinary settings rather than advanced ones, but
they are folded away because the page is long.

The WiFi controls hide themselves, and emit nothing, when the selected device's
family has no WiFi radio, so an nRF52 build never carries WiFi macros.

Form defaults aim at a quiet mesh: rebroadcast `CORE_PORTNUMS_ONLY`, node info
every 259200 s (72 h), and both telemetry intervals empty. Empty is not "firmware
default" for telemetry: `installDefaultModuleConfig` sets `device_update_interval`
to `MAX_INTERVAL` when the macro is absent, so leaving it blank disables it.

Channel rows carry a drag handle and reorder through pointer events, not HTML5
drag, so reordering also works on touch screens. Row order is the channel index,
so dragging a row to the top makes it the primary channel. Precision is a slider
over `PRECISION_STEPS` (0, 10..19, 32) that shows the approximate radius instead
of the raw bit count, halving 23.3 km per extra bit as the Meshtastic docs do.

Panels marked `data-gated` hide themselves when every `[data-pref-key]` control
inside them is absent from the selected tag's template.

## Code Options

Manual LoRa parameters (LoRa panel) and `ok_to_mqtt` (MQTT panel) are code
options, not userPrefs keys. Their controls carry `.code-option` and hide when
the selected tag is below `minFirmwareVersion`; a `SOURCE PATCH` badge and
warning (`.patch-only`) show below `nativeSinceFirmwareVersion`, where the
builder applies `docker/patches/userprefs-ext.patch`. A failed build renders
`#buildFailure` instead: the server's `errorCode` translated through
`buildError.*`, with `error` shown verbatim underneath as the technical
detail, and a closing line (`buildError.followUp`) for every failure: the
error will be looked into, and questions go to @lazynoda on Telegram. Value ranges come from
`GET /api/build-options`, so they live in `data/build_options.json` and are
never duplicated in JavaScript. Enabling manual LoRa configuration disables the
modem preset selector with an inline explanation.

Most of these macros are not in the tag's template, so `setPref` would drop
them. `buildPrefs` writes them into the preview directly instead, as real
entries, so the preview is the file that ships (see "What the Preview
Guarantees"). The import dialog still reads the commented form older previews
used.

See [Advanced Build Options](build-options.md) for the backend half.

## Checking Changes

```bash
MB_BUILDER_MODE=fake python3 -m meshtastic_builder.app
```

Then open `http://localhost:8080/`, and verify a build end to end with a worker:

```bash
MB_BUILDER_MODE=fake python3 -m meshtastic_builder.worker --once
```
