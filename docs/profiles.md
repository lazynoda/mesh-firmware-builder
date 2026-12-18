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

### JSON Schema (`profiles/<id>.json`)

All three top-level fields are required and unknown fields are refused:

- `name`: string, 1–40 characters, not blank. Shown verbatim in every UI
  language: **profile names and tags are never translated** (no per-language
  variants and no keys in `static/i18n.js`).
- `tags`: array of 1–10 non-blank strings, each at most 30 characters. Used only
  for combobox search alongside `name` (`comboNormalize`).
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
- Dimensions: **64x64** or **128x64** pixels (`width x height`). In the picker
  each icon is rendered at `32px` height with `width: auto` so the aspect ratio
  is preserved, and `alt=""`.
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

At runtime (`GET /api/profiles`), a profile that fails validation is skipped
with a single warning log line naming only the file and reason (never config
values), so the remaining profiles still load without a `5xx`.

## How Applying a Profile Works

1. **Confirmation dialog.** Picking a profile in the "Mesh profile" / "Perfil de
   malla" combobox opens a confirmation dialog listing the translated titles of
   the form sections that will be rewritten: the union of the sections the new
   profile touches and the sections the previously applied profile touched,
   computed from `previewGroups` in `static/app.js`. Cancelling, pressing
   `Escape` or closing the dialog leaves the form and preview byte-identical and
   restores the previous picker selection.
2. **Per-block reset.** Confirming resets every listed section back to the exact
   state a fresh page load gives for the currently selected firmware, version
   and board. Sections outside that list—firmware, version, board, node long and
   short names, and user edits in other panels—stay untouched.
3. **Shared import appliers.** The profile's `config` entries are applied on top
   through the same per-key and per-block appliers as the `userPrefs.jsonc`
   import (`static/prefs-import.js`).
   - **Channels:** any `USERPREFS_CHANNEL_*` (or `USERPREFS_CHANNELS_TO_WRITE`)
     entry replaces the whole channel list (channel count from
     `USERPREFS_CHANNELS_TO_WRITE` or highest index + 1, capped at the selected
     firmware version's channel limit).
   - **Unsupported keys:** keys or enum values the selected firmware version
     does not support are reported in the notice above the form using the same
     wording and mechanism as the import notice, while the remaining keys still
     apply.
   - **"Ninguno" / "None":** preselected on every page load. Picking it when no
     profile is applied does nothing and opens no dialog. Picking it after a
     profile was applied opens the confirmation dialog for that profile's
     sections; confirming resets those sections and forgets the applied profile.
   - **Later edits:** changing firmware, version or board later does not
     re-apply or clear the profile; its values behave like ordinary user edits.
     Nothing about profiles is stored with a build in SQLite or returned on
     build status endpoints (`userPrefs.jsonc` already records the resulting
     configuration).

### Direct Link (`/?profile=<id>`)

Opening `/?profile=<id>` waits until the page has loaded its catalogs,
preselects `<id>` in the profile picker, and opens the same confirmation dialog.
If `<id>` does not exist, the picker stays on "Ninguno" / "None" and shows a
short notice (`"No existe el perfil {id}."` / `"There is no profile {id}."`).
Picking a profile manually does not rewrite the browser URL.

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
