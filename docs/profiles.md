# Mesh Profiles

Mesh profiles pre-fill the settings of a regional or community Meshtastic® mesh
(region, LoRa preset or manual radio parameters, channels, public MQTT broker)
so users only have to pick their firmware, version and board and type their node
names.

**Everything in a mesh profile is public: the repository is public and every
profile is served verbatim by `GET /api/profiles`, so never include private
channel keys, private MQTT passwords, WiFi passwords or admin keys.**

Public community broker credentials such as `meshdev` / `large4cats` are fine;
secrets are not. Every profile pull request is reviewed by hand before merging.

## Files and Format

Profiles live in `profiles/` at the repository root. Each profile is a pair of
files whose stem is the profile `id`:

- `profiles/<id>.json`
- `profiles/<id>.png`

### Profile ID Rules

- Regex: `^[a-z0-9]+(-[a-z0-9]+)*$`
- Length: 1 to 40 characters
- Case-insensitively unique across `profiles/` (two ids equal ignoring case are
  refused)
- Profile ids and file names are in English (for example `spain-sfn`). The
  visible `name` may be in the mesh's own language (for example `España SFN`).
  This is a contribution convention, not enforced by the validator.

### JSON Schema (`profiles/<id>.json`)

All three top-level fields are required and unknown fields are refused:

- `name`: string, 1–40 characters, not blank. Shown verbatim in every UI
  language: **profile names and tags are never translated** (no per-language
  variants and no keys in `static/i18n.js`).
- `tags`: array of 1–10 non-blank strings, each at most 30 characters. Used only
  for popup search alongside `name` and the profile `id`, after folding accents
  and `ñ` to `n` (so `espana`, `españa`, `spain`, `sfn` and `spain-sfn` all find
  the España SFN profile).
- `config`: non-empty object mapping `USERPREFS_*` keys to string values or
  `null`, written the way the page's preview and userPrefs import use them (for
  example `"USERPREFS_CHANNEL_0_PSK": "{ 0x01 }"`,
  `"USERPREFS_MQTT_ADDRESS": "mqtt.meshtastic.es"`):
  - Every key must start with `USERPREFS_` and exist in the `userPrefs.jsonc`
    template of at least one firmware the builder offers, or be one of the
    code-option macros from `data/build_options.json` (`usePresetMacro`,
    `customLora.fields.*.macro`, and both `okToMqtt` macros).
  - Every string value must pass the builder's own validation for that key
    (`meshtastic_builder/jsonc.py` rules, or `data/build_options.json`
    `choices`/`min`/`max` for code-option macros).
  - `null` means "this key ends up absent from the preview" (clearing an
    optional control that has a non-empty default on load, such as
    `USERPREFS_MQTT_ADDRESS` or `USERPREFS_CONFIG_DEVICE_NODE_INFO_BROADCAST_SECS`).
    `null` is refused for keys the page always writes (LoRa region, ignore-MQTT,
    timezone, device role, channel count and primary channel required fields,
    and similar selects/booleans derived directly from the frontend code).

### Icon Rules (`profiles/<id>.png`)

- Format: real PNG verified via PNG signature and `IHDR` chunk using the Python
  standard library only (no SVG, JPEG, WebP or other formats).
- Dimensions: at most **96x64** pixels (`width x height`): width 1–96 and
  height 1–64, any size inside that box. In the popup each icon is shown 32 px
  tall, its width from its aspect ratio and at most 48 px wide, with `alt=""`.
- Size: at most **16 KB** (`16384` bytes).

## Validating Locally

Run the validator against all profiles in `profiles/`:

```bash
python3 -B -m meshtastic_builder validate-profiles
```

By default it checks template keys against `tests/fixtures/frontend/`. Pass
`--templates <dir>` to validate against another directory of `*.jsonc`
templates. Any issue prints `<file>[: <key>]: <reason>` and exits non-zero. The
`Profiles` job in `.github/workflows/ci.yml` runs this check on every push and
pull request.

In the Docker image the runtime does **not** check profile keys against firmware
templates: the image has no `tests/fixtures/frontend/` directory, so only CI's
`validate-profiles` job does that check. Contributors must run
`python3 -B -m meshtastic_builder validate-profiles` locally before submitting
a profile.

At runtime (`GET /api/profiles`), a broken, malformed or unreadable profile
file (invalid JSON, an unreadable `.json` or `.png`, an over-long number or any
other validation failure) is skipped with one warning per file and reason per
process, naming only the bare file name and reason (never exception text,
config values or filesystem paths), so the remaining profiles still load and
the endpoint answers `200` and never a `5xx`.

## How Applying a Profile Works

The **"Elegir perfil" / "Choose profile"** button sits in the bar above the
form, next to "Importar userPrefs" / "Import userPrefs". If `/api/profiles`
returns no profiles, the button is hidden.

1. **Popup.** The button opens a `<dialog>` styled like the import dialog, with
   a search box focused on open. Search filters by the accent-folded,
   normalised name, any tag or the profile id (substring match; `espana`,
   `españa`, `spain`, `sfn` and `spain-sfn` all find España SFN); no match shows
   a short message. Rows appear in the order `/api/profiles` returns them. Each row is
   a real `<button type="button">` with the PNG icon (`alt=""`, file at most
   96x64, shown 32 px tall, width from its aspect ratio, at most 48 px wide)
   and the profile name, plus a small second line with the
   translated titles of the blocks it rewrites, mapped through `previewGroups`
   in `static/app.js`. Profile names and tags are never translated. "Cancelar" /
   "Cancel", `Escape` or closing the dialog changes nothing: the preview stays
   byte-identical.
2. **Click applies immediately.** Clicking a row (or pressing Enter/Space on a
   focused row) applies the profile and closes the popup; there is no second
   step. Every block touched by the new profile **and** every
   block touched by the previously applied profile goes back to the exact state
   a fresh page load gives for the currently selected firmware, version and
   board. Sections outside those blocks—firmware, version, board, node long and
   short names, and user edits in other sections—stay untouched.
3. **Shared import appliers.** The profile's `config` entries are applied on top
   through the same per-key and per-block appliers as the `userPrefs.jsonc`
   import (`static/prefs-import.js`). After applying, the notice above the form
   says `"Perfil aplicado: {name}."` / `"Profile applied: {name}."`, followed by
   the ignored/mismatch lines when there are any. Applying always completes even
   if an unrelated form field is invalid (for example a short name over 4
   bytes): the applied notice is still shown as a warning together with the
   form's own error message.
   - **Channels:** any `USERPREFS_CHANNEL_*` (or `USERPREFS_CHANNELS_TO_WRITE`)
     entry replaces the whole channel list (channel count from
     `USERPREFS_CHANNELS_TO_WRITE` or highest index + 1, capped at the selected
     firmware version's channel limit). A profile that sets
     `USERPREFS_LORACONFIG_MODEM_PRESET` without any `USERPREFS_CHANNEL_*` key
     renames channel 0 after the preset, exactly as picking that preset by hand
     does (for example `SHORT_FAST` -> `ShortFast`).
   - **Unsupported keys:** keys or enum values the selected firmware version
     does not support are reported in the notice above the form using the same
     wording and mechanism as the import notice, while the remaining keys still
     apply.
   - **No unapply:** there is no "None" entry and no way to unapply a profile;
     choosing another profile resets the blocks either profile touches.
   - **Later edits:** changing firmware, version or board later does not
     re-apply or clear the profile; its values behave like ordinary user edits.
     Nothing about profiles is stored with a build in SQLite or returned on
     build status endpoints (`userPrefs.jsonc` already records the resulting
     configuration).

### Direct Link (`/?profile=<id>`)

Opening `/?profile=<id>` waits until the page has loaded its catalogs, then
applies that profile directly with no dialog, exactly as clicking its row would,
and shows the `"Perfil aplicado: {name}."` / `"Profile applied: {name}."`
notice. If `<id>` does not exist, nothing is applied and the page shows
`"No existe el perfil {id}."` / `"There is no profile {id}."`. The parameter
name is `profile` (singular), and the browser URL is never rewritten, whether
the profile comes from the link or is chosen by hand.

## What Cannot Go in a Profile

A profile can only set preferences the firmware reads from `userPrefs.jsonc` (or
the allowlisted advanced build-option macros in `data/build_options.json`):

- **Settings without a firmware `userPrefs` macro** cannot be compiled into the
  firmware from a profile. In particular, MQTT **Map reporting** and **Proxy to
  client** have no `userPrefs` macro in Meshtastic firmware and must be turned
  on later from the Meshtastic app after flashing.
- **Node long and short names** (`USERPREFS_CONFIG_OWNER_LONG_NAME`,
  `USERPREFS_CONFIG_OWNER_SHORT_NAME`) belong to each individual radio and are
  typed by the user on the form.
