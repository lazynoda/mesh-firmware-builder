# Testing

Run all tests:

```bash
python3 -B -m unittest discover -s tests
```

`-B` avoids writing `__pycache__` directories during local verification.

## What the compiler gets

`tests/test_compiler_flags.py` checks the step after the staged
`userPrefs.jsonc`, on the firmware code itself. `tests/fixtures/firmware` keeps,
per firmware commit (upstream 2.7.12, 2.7.26 and 2.8.3, Jentastic 2.8.301,
Nodastic), the two functions that install the factory-default LoRa config
(`NodeDB::installDefaultConfig`, `Channels::initDefaultLoraConfig`) and the loop
in `bin/platformio-custom.py` that turns userPrefs into `-D` flags.
`tests/compiler_chain.py` replays the chain:

1. The prefs go through the real submission code (`validate_code_options`,
   `validate_and_merge_userprefs`, `prefs_for_compiler`) and `stage_patches`.
2. That commit's own flag loop builds the `-D` flags, with PlatformIO's
   `StringifyMacro` and SCons' `quote_spaces`, and `dash` runs them: the
   result is the argv the compiler gets.
3. The staged patches are applied with `git apply`, as `build_firmware.sh`
   does, and both functions are preprocessed with those flags (`g++ -E`).
4. The tests read the last value each LoRa field gets: what a first boot or a
   factory reset installs.

They check that every staged key reaches the compiler with its value, that
manual LoRa survives a factory reset on every firmware, that a preset build
keeps its preset, OK-to-MQTT, that the patch is staged below 2.8 only, and that
2.7 without the `Channels.cpp` hunk falls back to the preset (the bug that hunk
fixes). They need `git`, `dash` and `g++`, and skip without them.

This is not a real build. Before shipping a change to a patch or to how prefs
reach the compiler, also run `docker/compiler-check` on the builder host: real
builds through the worker's own `build-firmware`, then the real compile
commands (`pio run -t compiledb`) and the same check on the real
`Channels.cpp`/`NodeDB.cpp` (see its README).

Refresh the fixtures when a new firmware version changes those functions or
the flag loop: `tests/fixtures/firmware/README.md`.

## Frontend option tests

`tests/frontend` drives the real page (`static/index.html` and its scripts) in
jsdom and checks that every form option lands in the `userPrefs.jsonc` preview
with the right key and value: every region, preset, role, rebroadcast mode, GPS
mode and signature policy, each manual LoRa field and value range, channels,
MQTT, WiFi, Bluetooth, fixed position, admin keys, the free-form section and the
import round trip, on upstream 2.8 and 2.7, Jentastic and Nodastic.
`notes.test.mjs` checks the notes box under the preview: the patches it lists
against `builder.stage_patches`, the escaped values against
`jsonc._value_for_compiler`, and every note in Spanish and English.
`profiles.test.mjs` checks the "Choose profile" button and popup, search by
accent-folded name, tag and id, per-block reset, the `"Perfil aplicado"` notice
(including when an unrelated form field is invalid or `/api/profiles` fails),
preset channel renaming, and the `/?profile=<id>` direct apply. Every case is
then sent through the real server path (`create_build_submission`, template
merge, code options, fake worker) and the `userPrefs.jsonc` in the ZIP must
equal the preview, and the radio settings must be the ones the form shows.

```bash
cd tests/frontend
npm ci
npm test
```

The API answers come from `tests/fixtures/frontend`, captured from the public
instance (firmware lists, device lists, each tag's `userPrefs.jsonc`), so the
suite needs no network. `harness.mjs` also works around one jsdom bug: it ignores
a setter defined on a `<select>` element, which `skinSelect` relies on.

## Continuous Integration

`.github/workflows/ci.yml` runs on every push to `main`, on pull requests and
on demand. It has three jobs:

- **Tests:** the unit tests on Python 3.12 (the image's version) under
  `coverage run --branch` with 100% line and branch coverage enforced on
  `meshtastic_builder/profiles.py`, `meshtastic_builder/lora_slots.py` and
  `scripts/gen_lora_slots.py` (including tests that keep
  `GET /api/profiles`, `GET /profiles/<id>.png` and `validate-profiles` wired
  through the real handler and CLI, and offline fixture tests for the slot
  generator), `node --check` on `static/*.js`, the frontend option, profile and
  slot tests (with Node 22 built-in coverage enforcing 100% lines and branches
  on `static/profiles.js` and `static/lora-slots.js`, and failing when either
  file is absent from the coverage report), `bash -n` on `docker/*.sh`, and
  `data/*.json` must parse.
- **Profiles:** runs `python -B -m meshtastic_builder validate-profiles` against
  every profile in `profiles/`.
- **Image:** `docker compose config`, builds the web image from `Dockerfile`,
  starts it and checks `/api/health`, that `/` shows the version in
  `meshtastic_builder/__init__.py`, that `/api/profiles` and a profile icon
  answer, and that the static files are served.

It does not build `docker/builder.Dockerfile` (about 11 GB, and its prewarm
compiles firmware for about an hour) and runs no real firmware build. Changes
to the build pipeline still need a real build on the VM.

## Current Coverage Areas

- JSONC parsing, comments, trailing commas, and normalization.
- Preference key extraction with comments ignored.
- Public token validation.
- Firmware tag pagination.
- Automatic support policy for latest firmware tags.
- Submission validation and tag/SHA resolution.
- Worker fake-mode lifecycle.
- ZIP artifact creation.
- Artifact expiry and deletion.
- Admin firmware support toggles.
- Device allowlist validation against Meshtastic `variants/**`.
- Docker daemon diagnostics.
- Advanced build option validation, version gating, and macro expansion.
- Patch shipping into job inputs and `code_options` in `BUILD_INFO.txt`.
- `code_options` column migration on pre-existing databases.
- Client IP resolution behind a reverse proxy (`MB_TRUST_PROXY`).
- Value hardening for keys that reach the compiler unquoted.
- Channel cap (3 vs 8) by firmware version.
- Advanced-option macro naming and patch skipping on native firmware.
- Fixed-GPS patch gating by firmware version and by the prefs actually asking
  for a fixed position, and its retirement once a release carries the fix.
- Build failure classification, including that secrets in the `-D` dump never
  reach the user-facing detail line.
- Newest-first firmware version ordering.
- Boards a firmware marks unavailable: listed with their reason, refused on submit.
- No compile retry after a flash/RAM overflow.
- Device picker search matching board id and PlatformIO environment while keeping other comboboxes label-only.
- Jentastic event-channel position block requiring a 16- or 32-byte channel 0 PSK (form, API and compiler static-assertion classifier).
- Per-build ccache reuse parsing, build page display, `mark-warm` CLI / `warm_marks` table, DB column migration and warm/cold queue ETAs.
- Frequency slot table generation from firmware excerpts (float32 formulas,
  dedupe, doctored `--check`), lookup by firmware version, server and profile
  slot validation, page hints/validation/import, and the real-server slot
  round trip.

## Test Files

- `tests/test_admin.py`
- `tests/test_app.py`
- `tests/test_build_failures.py`
- `tests/test_build_script.py` (the compile step of `docker/build_firmware.sh`, with a fake `pio`)
- `tests/test_builder.py`
- `tests/test_ccache_and_warm.py`
- `tests/test_cleanup.py`
- `tests/test_code_options.py`
- `tests/test_devices.py`
- `tests/test_fake_worker_flow.py`
- `tests/test_firmware_versions.py`
- `tests/test_health.py`
- `tests/test_jsonc.py`
- `tests/test_gen_lora_slots.py` (offline excerpts in `tests/fixtures/lora_slots/`)
- `tests/test_lora_slots.py`
- `tests/test_profiles.py`
- `tests/test_queue_eta.py`
- `tests/test_security.py`
- `tests/test_submissions.py`
- `tests/frontend/slots.test.mjs`

## Why Fake Mode Exists

Real Meshtastic builds require Docker, network, PlatformIO packages, and significant time. Fake mode lets refactors verify the internal queue contract quickly:

1. create request,
2. claim job,
3. write inputs,
4. produce ZIP,
5. update DB.

Fake mode does not replace a real builder smoke test before deployment.

## Recommended Future Tests

- Browser-level form test.
- Concurrency test for multiple workers once concurrency increases.
- Automated `git apply --check` of every `docker/patches/*.patch` across each
  supported tag, so neither the `minFirmwareVersion` floor nor
  `fixedGpsPatch.fixedSinceFirmwareVersion` can silently rot.
