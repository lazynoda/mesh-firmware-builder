# Advanced Build Options

Most customization goes through `userPrefs.jsonc` (see
[userPrefs Support](userprefs-support.md)). A few useful settings are missing
from `userPrefs.jsonc` entirely. Those are exposed as **advanced build
options**.

Firmware **2.8.0 and newer reads these macros natively** — the keys are simply
absent from the shipped `userPrefs.jsonc`, so the server injects them and
nothing else is needed. Older supported tags additionally need a small
repo-controlled patch, because their factory-default code never reads the
macros.

## How It Works

Upstream [`bin/platformio-custom.py`](https://github.com/meshtastic/firmware/blob/develop/bin/platformio-custom.py) turns *every* key in `userPrefs.jsonc` into
a `-D` compiler define. Below 2.8.0 the missing half is the firmware reading
them, so a single repo-controlled patch,
`docker/patches/userprefs-ext.patch`, adds the missing `#ifdef` blocks to the
two functions that install the factory-default LoRa config:

| Macro | Firmware field |
| --- | --- |
| `USERPREFS_CONFIG_LORA_OK_TO_MQTT` | `config.lora.config_ok_to_mqtt` (upstream 2.8.0 calls it `USERPREFS_CONFIG_LORA_CONFIG_OK_TO_MQTT`) |
| `USERPREFS_LORACONFIG_USE_PRESET` | `config.lora.use_preset` |
| `USERPREFS_LORACONFIG_BANDWIDTH` | `config.lora.bandwidth` |
| `USERPREFS_LORACONFIG_SPREAD_FACTOR` | `config.lora.spread_factor` |
| `USERPREFS_LORACONFIG_CODING_RATE` | `config.lora.coding_rate` |
| `USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY` | `config.lora.override_frequency` |

- `NodeDB::installDefaultConfig()` (`src/mesh/NodeDB.cpp`): the block goes
  after the existing `USERPREFS_LORACONFIG_MODEM_PRESET` handling, so it
  overrides the unconditional `config_ok_to_mqtt = false` set earlier in the
  same function.
- `Channels::initDefaultLoraConfig()` (`src/mesh/Channels.cpp`): the LoRa
  macros again, after its own `USERPREFS_LORACONFIG_CHANNEL_NUM` block. On
  first boot and on every factory reset it runs right after
  `installDefaultConfig()` (`NodeDB::resetRadioConfig()` calls
  `Channels::initDefaults()` whenever the channel file is empty) and sets
  `use_preset = true` again. Before this hunk existed, a 2.7 build with manual
  LoRa came up on its modem preset (LongFast unless the build set another one)
  even though every define was compiled in. Firmware 2.8.0 added the same
  blocks to that function itself.

On 2.8.0 the same reads exist upstream, with one naming difference: the MQTT
flag is `USERPREFS_CONFIG_LORA_CONFIG_OK_TO_MQTT`. `data/build_options.json`
carries both names (`macro` and `nativeMacro`) and the server picks by version.
The LoRa macro names are identical, so only the MQTT flag switches.

Values then travel through the normal pipeline: the server injects them as
synthetic keys into the merged `userPrefs.jsonc`, which means they are covered
by `prefs_hash` and shipped inside the artifact ZIP for auditing.

Macro values are always emitted as **strings** (`"true"`, `"250"`) because
`platformio-custom.py` calls string methods on every value.

## Request Flow

1. The client posts an optional `codeOptions` object to `POST /api/builds`.
2. `meshtastic_builder.code_options` validates it against `data/build_options.json`.
3. Valid options are stored in `build_requests.code_options` and expanded into
   synthetic `USERPREFS_*` keys merged onto the tag template.
4. The worker copies the patch into `input/patches/` only when the build has
   code options **and** the tag is below `nativeSinceFirmwareVersion`.
5. `docker/build_firmware.sh` applies every patch in `input/patches/`, in name
   order, after checkout and **before** `pio run`. If `git apply` fails, the
   build stops with exit code 3 and prints
   `MB_FAILURE code=patch_failed phase=patches detail=<patch file>`, which the
   worker turns into the `patch_failed` reason the page renders.

That ordering is the safety property: a build never silently compiles with the
defines present but nothing reading them.

## The Two Patches

There are two, for unrelated reasons and with opposite firmware windows. Both
are repo-controlled files under `docker/patches/`; users never supply patch
content, and both are described on `/about` because they change what ends up on
someone's radio.

| Patch | Applied when | Why |
| --- | --- | --- |
| `userprefs-ext.patch` | code options requested **and** tag `< 2.8.0` | `installDefaultConfig()` never reads the LoRa/MQTT macros there, so the defines would compile in and be ignored. |
| `fixed-gps-nodedb.patch` | prefs define `USERPREFS_FIXED_GPS` **and** tag `>= 2.8.0` | The 2.8 NodeDB restructuring left the fixed-position block using a removed `info` local, so the build fails to compile. |

### fixed-gps-nodedb.patch

Upstream commit `94bb21ecc`
([PR #10413](https://github.com/meshtastic/firmware/pull/10413), "2.8: NodeDB
shrink, decoupling, and restructuring") dropped

```cpp
meshtastic_NodeInfoLite *info = getOrCreateMeshNode(getNodeNum());
```

from `NodeDB::NodeDB()` but left the `#ifdef USERPREFS_FIXED_GPS` block using
`info`, so the build dies with:

```
src/mesh/NodeDB.cpp:705:27: error: 'info' was not declared in this scope
```

Upstream CI never hits it: their shipped `userPrefs.jsonc` keeps all four
`USERPREFS_FIXED_GPS*` keys commented out, so the block is never compiled there.
This service sets `USERPREFS_FIXED_GPS` whenever the user asks for a fixed
position (`static/app.js`), so every 2.8.x fixed-position build hits it.

The patch is upstream's own fix, taken verbatim from
[PR #11825](https://github.com/meshtastic/firmware/pull/11825), merged to the
firmware `develop` branch as `df47f95ff`. Nothing about it is
locally invented: keeping the compiled firmware as close to upstream as possible
is the point.

Tags below `2.8.0` still declare `info` and compile the block as shipped, so
fixed position works there with **no patch at all**. Only the patch is gated,
never the feature.

`fixedGpsPatch.fixedSinceFirmwareVersion` is `2.8.1`, the first release that
ships PR #11825; from that tag on the patch is no longer applied. Leaving it
unset made `git apply` fail and stopped every fixed-position build on 2.8.1.

Verified with `git apply --check`: applies on `v2.8.0.7239fe8` and
`v2.8.0.47db0e3`, refuses on `v2.7.26.54e0d8d` and `v2.8.1.8e6a88d` (which do
not need it).

## Available Options

| Option | Values | Notes |
| --- | --- | --- |
| `okToMqtt` | `true` / `false` | Sets `config.lora.config_ok_to_mqtt`. The UI checks it by default. |
| `customLora.bandwidthKhz` | `31`, `62`, `125`, `250`, `500` | Firmware bandwidth codes. `31` means 31.25 kHz and `62` means 62.5 kHz. |
| `customLora.spreadFactor` | `5`–`12` | |
| `customLora.codingRate` | `5`–`8` | Denominator of 4/N; the UI shows the bare number. |
| `customLora.channelNum` | `0`–`255` | Frequency slot. `0` derives the slot from the channel name. Uses the pre-existing `USERPREFS_LORACONFIG_CHANNEL_NUM` key. |
| `customLora.overrideFrequencyMhz` | `0`–`1000`, float | Transmit frequency in MHz. `0` keeps the region frequency. Emits `USERPREFS_LORACONFIG_OVERRIDE_FREQUENCY`. |

The defaults in `data/build_options.json` describe a narrow-band setup rather
than a copy of a modem preset: bandwidth `62` (62.5 kHz), spread factor `7`,
coding rate `5`, slot `0`, frequency `869.618` MHz. Every field is sent on each
submission, so changing a default changes what a user gets when they tick the
box without touching the controls.

From `nativeSinceFirmwareVersion` the MQTT forwarding flag is an ordinary key in
the tag's template, so the page writes it through `setPref` and it appears in the
preview like any other setting. Below that version it exists only because of the
NodeDB patch, so it stays a code option there; the preview still shows it as an
entry.

Sending `customLora` also emits `USERPREFS_LORACONFIG_USE_PRESET: "false"`, so
the modem preset is ignored by the radio. The UI disables the preset selector
while manual LoRa configuration is on and leaves
`USERPREFS_LORACONFIG_MODEM_PRESET` out of the preview.

The page writes these macros into `prefsJsonc` too, so its preview is the file
that ships. The server accepts them there only when the same request carries
the `codeOptions` that produce them, and overwrites them with its own values;
without `codeOptions` they are refused as before. Numbers are written the way
the page writes them (`0`, `869.5`), so the ZIP equals the preview.

Validation is numeric only. Whether a given bandwidth or slot is *legal* in the
user's region is not checked; the UI shows a warning instead. Explicit MHz
frequency overrides are deliberately not offered because a slot index cannot
leave the region band plan while a raw frequency can.

## Frequency Slot

The LoRa block has one **Frequency slot** / **Slot de frecuencia** field
(`#loraChannelNum`) right under the modem preset select. It is shared by preset
mode and custom LoRa mode:

- With a preset (custom LoRa unticked), an empty field leaves
  `USERPREFS_LORACONFIG_CHANNEL_NUM` out of the preview and `prefsJsonc`, so the
  firmware derives the slot from the channel name. A value `N` writes
  `"USERPREFS_LORACONFIG_CHANNEL_NUM": "N"` as a normal pref next to the preset
  key. The page refuses values that are not integers or are outside `1..max`.
- With custom LoRa ticked, the same field feeds `codeOptions.customLora.channelNum`
  (empty -> `0`, which the firmware reads as automatic) and the macro is written
  once by the code-option expansion. Override frequency makes the slot inert:
  the hint says it is ignored and only the `1..255` range is checked.
- The hint shows the live maximum for the selected region and preset or
  bandwidth; when the preset does not fit the region (`max = 0`, e.g. EU_868 +
  a 500 kHz preset) the field is disabled. An unknown version/region/key falls
  back to `255` and the plain "Empty = automatic" hint.

### The slot table

`data/lora_slots.json` is **generated, never hand-edited** (its `generatedBy`
field records the tags). It has one entry per firmware version range:

```json
{
  "generatedBy": "python3 scripts/gen_lora_slots.py --write <tag> <tag> ...",
  "entries": [
    {
      "sinceFirmwareVersion": "2.6.4",
      "slots": {
        "US": {
          "LONG_FAST": 104,
          "MEDIUM_FAST": 104,
          "bw31": 832,
          "bw62": 416,
          "bw125": 208,
          "bw250": 104,
          "bw500": 52
        }
      }
    }
  ]
}
```

`entries` is sorted ascending by `sinceFirmwareVersion`. A build looks up the
entry with the greatest `sinceFirmwareVersion` at or below the selected build's
`x.y.z` (for a branch firmware, the one read from `version.properties`). Region
and preset keys are the enum suffixes the page uses (`US`, `EU_868`,
`MEDIUM_FAST`, ...); `bw<code>` keys are the custom-LoRa bandwidth codes from
`data/build_options.json`, converted with the firmware's own `bwCodeToKHz`
(`31` -> `31.25`, `62` -> `62.5`).

The script `scripts/gen_lora_slots.py` is standard-library only and parses
`src/mesh/RadioInterface.cpp` (the `RDEF` region table and region profiles) and
`src/mesh/MeshRadio.h` (preset bandwidths and `bwCodeToKHz`) from the firmware
source. It reproduces the firmware's **float32** arithmetic at every step:

- Firmware `< 2.8.0` (old `applyModemConfig` formula):
  `floor((freqEnd - freqStart) / (spacing + bw/1000))`, with `spacing` from the
  `RDEF` row and `padding = 0`.
- Firmware `>= 2.8.0` (`frequencySlotCount` / `applyModemConfig` formula):
  `round((freqEnd - freqStart + spacing) / (spacing + 2*padding + bw/1000))`,
  using the region profile's `spacing` and `padding`. Wide regions (`wideLora`,
  such as `LORA_24`) use the preset's wide bandwidth; custom `bw` keys use the
  code's kHz for every region.
- In both formulas, when the region span is smaller than one slot width the
  count is `0` (the firmware refuses/clamps that bandwidth). Counts are never
  negative, so `round` is `floor(x + 0.5)`.

The generator fails loudly (exit 2, one line) on any region/profile/preset or
bandwidth construct it cannot parse instead of guessing. `UNSET` is skipped.

Regenerate the table with network access (run it over every upstream tag
the builder offers, plus `v2.6.4.b89355f`, the oldest version that has code
options):

```bash
python3 scripts/gen_lora_slots.py --write <tag> <tag> ...
```

For example:

```bash
python3 scripts/gen_lora_slots.py --write v2.6.4.b89355f v2.7.26.54e0d8d v2.8.3.65961e2
```

Check a fork, branch head or commit against the checked-in table:

```bash
python3 scripts/gen_lora_slots.py --check <repo>@<ref> <repo>@<ref> ...
```

For example:

```bash
python3 scripts/gen_lora_slots.py --check derpyspike/jentastic@v2.8.301 lazynoda/meshtastic-firmware@nodastic
```

`--write` dedupes consecutive identical tables, records the first tag's
`x.y.z` for each run and refuses two tags with the same `x.y.z` but different
tables (`--out` overrides the output path). `--check` recomputes each
`repo@ref`; a ref without an `x.y.z` reads `version.properties` at that ref.
It prints one `REPO@REF REGION KEY fork=N table=M` line per difference
(`table=missing` when absent) and exits 1, or prints
`REPO@REF OK (N regions)` and exits 0 when clean (`--table` overrides the
checked-in table path). The server enforces the same rule for preset builds:
when `prefsJsonc` carries `USERPREFS_LORACONFIG_CHANNEL_NUM`, the value must be
`0..max` for the merged region and preset (default `LONG_FAST`) at the build's
firmware version; out of range returns `400` and creates no row. With
`codeOptions.customLora` the existing `customLora.channelNum` validation is
unchanged. `validate-profiles` checks a preset profile's slot against the newest
table entry.

## Version Support

`data/build_options.json` carries these version fences:

| Key | Meaning |
| --- | --- |
| `minFirmwareVersion` (`2.6.4`) | Below this the options are rejected with a 400 and the panel is hidden. |
| `nativeSinceFirmwareVersion` (`2.8.0`) | From this version the firmware reads the macros itself; no patch is shipped. |
| `eightChannelsSinceFirmwareVersion` (`2.8.0`) | From this version 8 channels are accepted instead of 3. |
| `longName` (`maxBytes` 24 from `sinceFirmwareVersion` 2.8.0, `legacyMaxBytes` 39 before) | Byte limit of the owner long name. Firmware 2.8.0 clamps it to 24 bytes on first boot and replaces a character cut in half with `?`. |
| `fixedGpsPatch.minFirmwareVersion` (`2.8.0`) | From this version a fixed position needs `fixed-gps-nodedb.patch`. |
| `fixedGpsPatch.fixedSinceFirmwareVersion` (`2.8.1`) | The first release carrying upstream PR #11825; from it, that patch is no longer applied. |

The patch applies cleanly on all 40 tags from `v2.6.4` to `v2.7.26` (checked
with `git apply` on both files), fails on `v2.2.x` and older, and **also fails
on `v2.8.0`** because upstream rewrote the surrounding block — which is exactly
why it is not shipped there. Never widen the patch range past 2.8.0 without
re-checking; a failed `git apply` stops the build.

Re-check applicability across the supported tag range like this:

```bash
mkdir -p /tmp/tagtest/src/mesh && cd /tmp/tagtest && git init -q .
for tag in $(python3 -m meshtastic_builder list-versions | awk '{print $1}'); do
  for f in NodeDB.cpp Channels.cpp; do
    curl -fsSL "https://raw.githubusercontent.com/meshtastic/firmware/$tag/src/mesh/$f" \
      -o "src/mesh/$f" || continue 2
  done
  git apply --check /path/to/repo/docker/patches/userprefs-ext.patch \
    && echo "OK   $tag" || echo "FAIL $tag"
done
```

`tests/test_compiler_flags.py` proves the result on the firmware code itself:
it runs the userPrefs the builder stages through the firmware's own
`-D` flag code and a shell, applies the staged patches, preprocesses both
functions with `g++ -E` and checks the LoRa config a factory reset installs
(see [Testing](testing.md)).

## Adding A New Option

1. Check whether current firmware already reads the macro, in every function
   that installs the default (`installDefaultConfig()` and, for LoRa,
   `Channels::initDefaultLoraConfig()`). If it does, only `nativeMacro`
   handling is needed; otherwise extend `docker/patches/userprefs-ext.patch`
   with another `#ifdef` block in each of them.
2. Re-verify the patch across the supported tag range and update
   `minFirmwareVersion` if the floor moves.
3. Add the option to `data/build_options.json`.
4. Teach `meshtastic_builder/code_options.py` to validate and expand it.
5. Add a control to `static/index.html` plus strings in `static/i18n.js`.
6. Add tests to `tests/test_code_options.py`, and a case to
   `tests/test_compiler_flags.py` that checks the field after a factory reset.
