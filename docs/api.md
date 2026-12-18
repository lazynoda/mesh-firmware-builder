# API

All API responses are JSON unless noted.

## `GET /api/health`

Public liveness probe, also served at `GET /health`. Both accept `HEAD`.

It queries the database rather than only answering from the process, so an
unreachable or corrupt SQLite file is reported instead of hidden. `200` with
`"status": "ok"` when the queue is readable, `503` with `"status": "error"` when
it is not. The failure body names no path, driver or query, because the endpoint
is unauthenticated.

Counts are aggregate only. Nothing here is tied to an individual request: no
tokens, no preferences, no device or firmware choices.

```json
{
  "status": "ok",
  "builds": {
    "total": 42,
    "queued": 2,
    "running": 1,
    "succeeded": 38,
    "failed": 1,
    "expired": 4,
    "available": 33,
    "lastRequestedAt": "2026-09-17T04:31:25+00:00"
  }
}
```

`succeeded` counts every build that produced a firmware, including the ones
whose download has since expired. `expired` is therefore a subset of
`succeeded`, and `total` is `queued + running + succeeded + failed`.

`available` counts the builds a user could download right now. It is at most
`succeeded - expired`, and lower while a build's window has closed but the
expiry sweep has not run yet, since expiry is also applied lazily when a
download is attempted.

`lastRequestedAt` is `null` until the first build is requested.

## `GET /api/devices`

Without parameters, returns enabled devices from `data/devices.json`.

With `firmware=<id>` (and `tag=<tag>` for tag firmwares), returns the boards of
that firmware at that version, read from its own repository (see
[Firmware Sources](firmwares.md#boards)). `fromFirmware` is `false` when GitHub
could not be reached and the static list was returned instead.

A board that firmware lists but cannot build at that version carries
`unavailable`, with a reason code, the GitHub issue tracking it and, when a
later version builds it, `fixedSinceFirmwareVersion` (see
[Firmware Sources](firmwares.md#unavailable-boards)). The same board on a
version at or above `fixedSinceFirmwareVersion` has no `unavailable`.
`POST /api/builds` refuses it on the affected versions only.

A board whose firmware has a Meshtastic UI build it does not list as a board of
its own (the `<env>-tft` env of a board declaring `custom_meshtastic_has_mui`)
carries `"mui": true`. See [Firmware Sources](firmwares.md#meshtastic-ui).
A board with a Jentastic hybrid build (`<env>-hybrid`, JenCore + RNode)
carries `"hybrid": true`. See
[Firmware Sources](firmwares.md#hybrid-builds-jentastic).

Response:

```json
{
  "devices": [
    {
      "id": "tbeam",
      "label": "LILYGO T-Beam",
      "platformioEnv": "tbeam",
      "family": "esp32"
    },
    {
      "id": "t-deck",
      "label": "LILYGO T-Deck",
      "platformioEnv": "t-deck",
      "family": "esp32-s3",
      "mui": true
    },
    {
      "id": "heltec-mesh-node-t096",
      "label": "Heltec Mesh Node 096",
      "platformioEnv": "heltec-mesh-node-t096",
      "family": "nrf52840",
      "unavailable": {
        "reason": "firmware_too_big",
        "issue": "https://github.com/lazynoda/mesh-firmware-builder/issues/3",
        "fixedSinceFirmwareVersion": "2.8.105"
      }
    }
  ]
}
```

## `GET /api/build-options`

Returns the advanced build option allowlist from `data/build_options.json`. The
frontend uses it to render controls and to gate behaviour by firmware version:

- `minFirmwareVersion`: below this, the advanced panel is hidden and
  `codeOptions` submissions are rejected.
- `nativeSinceFirmwareVersion`: from this version the firmware reads the macros
  itself, so no source patch is shipped and `okToMqtt` uses `nativeMacro`.
- `eightChannelsSinceFirmwareVersion`: from this version 8 channels are
  accepted instead of 3.
- `longName`: UTF-8 byte limit of the owner long name, `maxBytes` (24) from
  `sinceFirmwareVersion` (2.8.0) and `legacyMaxBytes` (39) before it. The page
  shows a byte counter and `POST /api/builds` refuses a longer name.
- `artifactTtlDays`: added by the server from `MB_ARTIFACT_TTL_DAYS`, not from
  the JSON file. The page prints it next to the submit button and in the result
  panel, so the retention copy cannot drift from what cleanup actually enforces.
- `loraSlots`: the whole generated frequency-slot table from
  `data/lora_slots.json` (see [Advanced Build Options](build-options.md)), so the
  page can look up the maximum slot for the selected firmware version, region
  and preset or bandwidth without a second request.

See [Advanced Build Options](build-options.md).

## `GET /api/firmwares`

Lists the firmware sources from [`data/firmwares.json`](firmwares.md) and the
default one.

```json
{
  "default": "meshtastic",
  "firmwares": [
    {"id": "meshtastic", "name": "Meshtastic® Oficial", "url": "https://github.com/meshtastic/firmware", "versioning": "tags", "branch": null},
    {"id": "nodastic", "name": "Nodastic", "url": "https://github.com/lazynoda/meshtastic-firmware", "versioning": "branch", "branch": "nodastic"}
  ]
}
```

## `GET /api/firmware-versions`

Returns supported cached firmware versions of one firmware, newest first. If
the cache is empty, the server attempts to fetch tags from GitHub. For a branch
firmware it returns a single entry: the branch head, resolved at most every
five minutes, with `version` read from that commit's `version.properties`.

Optional query:

- `firmware=<id>`: firmware source, default `meshtastic`.
- `refresh=1`: force tag refresh.

Only published GitHub releases whose tag reads `vX.Y.Z[.<commit>|-<pre-release>]`
are listed, newest first (see [firmwares](firmwares.md#how-versions-work)).
`revoked` is `true` for a release its author withdrew; it can still be built.

Response:

```json
{
  "firmwareId": "meshtastic",
  "versions": [
    {
      "firmware_id": "meshtastic",
      "firmwareId": "meshtastic",
      "version": "v2.x.y",
      "branch": false,
      "tag": "v2.x.y",
      "sha": "commit-sha",
      "release_name": "v2.x.y",
      "published_at": "2026-11-04T00:00:00Z",
      "revoked": false,
      "supported": 1,
      "smoke_test_status": "untested",
      "last_checked_at": "2026-06-12T00:00:00+00:00"
    }
  ]
}
```

## `GET /api/prefs-template?firmware=<id>&tag=<tag>`

Returns the `userPrefs.jsonc` template for a supported tag as plain text,
read from the selected firmware's own repository. `firmware` defaults to
`meshtastic`; a branch firmware needs no `tag` and returns the template at the
branch head.

The server uses a local cache under `var/cache/userprefs/` (one subdirectory
per firmware other than `meshtastic`; branch templates are cached per commit). If fetching from GitHub fails, it falls back to `data/userPrefs.fallback.jsonc`.

## `GET /api/profiles`

Lists the validated regional mesh profiles from [`profiles/`](profiles.md),
sorted case-insensitively by `name`. Profile names and tags are returned
verbatim and never translated. Profile ids and file names are in English (for
example `spain-sfn`); the visible `name` may be in the mesh's own language.
Icons are PNGs at most 96x64 pixels. If a file under `profiles/` is broken or
fails validation at runtime (invalid JSON, unreadable `.json`/`.png`, an
over-long number or any other validation failure), it is skipped with one
warning log line per file and reason per process (bare file name and reason
only, no exception text, values or paths), so the endpoint still answers `200`
with the good profiles and never a `5xx`.

The page exposes these profiles through the "Choose profile" button and its
popup; `/?profile=<id>` applies one directly. See [Mesh Profiles](profiles.md).

```json
{
  "profiles": [
    {
      "id": "spain-sfn",
      "name": "España SFN",
      "tags": ["España", "Spain", "SFNarrow", "EU_868", "meshtastic.es"],
      "config": {
        "USERPREFS_CONFIG_LORA_REGION": "meshtastic_Config_LoRaConfig_RegionCode_EU_868"
      },
      "icon": "/profiles/spain-sfn.png"
    }
  ]
}
```

## `GET /profiles/<id>.png`

Serves a profile's PNG icon (`Content-Type: image/png`). `<id>` is checked
against `^[a-z0-9]+(-[a-z0-9]+)*$` (at most 40 characters) before any filesystem
access; invalid or unknown ids return `404`. Only icons of profiles listed by
`GET /api/profiles` are served, so a profile skipped for invalid JSON or a
validation error also answers `404` here. `HEAD` is also supported.

## `POST /api/builds`

Creates a queued build request.

Request:

```json
{
  "deviceId": "tbeam",
  "firmwareId": "meshtastic",
  "firmwareTag": "v2.x.y",
  "prefsJsonc": "{\"USERPREFS_CONFIG_OWNER_SHORT_NAME\":\"ABC\"}",
  "codeOptions": {
    "okToMqtt": true,
    "customLora": {
      "bandwidthKhz": 250,
      "spreadFactor": 11,
      "codingRate": 5,
      "channelNum": 0
    }
  }
}
```

`mui` is optional (`true` or `false`, default `false`). With `true` the build
compiles the board's Meshtastic UI env (`t-deck-tft` for `t-deck`) and stores
it as the build's `platformio_env`, with ` (Meshtastic® UI)` appended to the
board label. It is refused for a board without `"mui": true` in
`/api/devices`.

`hybrid` is optional the same way. With `true` the build compiles the board's
`<env>-hybrid` env and appends ` (JenCore + RNode)` to the label. It is
refused for a board without `"hybrid": true`, and together with `mui`.

`codeOptions` is optional. Both sub-options are independent, missing
`customLora` fields fall back to their documented defaults, and the whole object
is rejected for firmware older than `minFirmwareVersion`. See
[Advanced Build Options](build-options.md).

Validation:

- `deviceId` must be enabled in `data/devices.json`.
- `firmwareId` must be listed in `data/firmwares.json`; when absent it means `meshtastic`.
- `firmwareTag` must exist in `firmware_versions` for that firmware and be
  supported. A branch firmware ignores it and builds the branch head.
- `prefsJsonc` must parse as JSONC.
- The merged preferences must hold a non-empty `USERPREFS_CONFIG_OWNER_LONG_NAME`
  and `USERPREFS_CONFIG_OWNER_SHORT_NAME`.
- Preference keys must start with `USERPREFS_`.
- Preference keys must exist in the selected tag's `userPrefs.jsonc` template when keys can be extracted.
- Values must be scalar.
- Values are shape-checked so they cannot inject extra compiler flags: values
  starting with `meshtastic_` must be plain identifiers, values starting with
  `{` must be byte arrays, other strings may not contain quotes, backslashes,
  `$`, backticks or control characters, and values that would reach the compiler
  unquoted as numbers must use ASCII digits (`0-9`) only.
- Fixed GPS values (`USERPREFS_FIXED_GPS_LAT`, `USERPREFS_FIXED_GPS_LON` and
  `USERPREFS_FIXED_GPS_ALT`) are validated after trimming outer spaces and tabs,
  so stored values are the trimmed ones.
- Integer values on keys without a dedicated numeric range rule are capped at 18
  digits; longer integer values or plain-integer strings are refused with
  `<key> es demasiado grande.` without leaking Python's internal error.
- Enum, range and byte-length rules apply per key (roles, regions, presets,
  rebroadcast mode, signature policy, TX power, intervals, MQTT fields).
- With a preset (`codeOptions.customLora` absent), a
  `USERPREFS_LORACONFIG_CHANNEL_NUM` value must be an integer from `0` to the
  maximum slot for the build's firmware version, merged
  `USERPREFS_CONFIG_LORA_REGION` (no region -> no check) and merged
  `USERPREFS_LORACONFIG_MODEM_PRESET` (default `LONG_FAST` when absent), looked
  up in the generated `data/lora_slots.json` table; `0` means automatic. A value
  out of range returns `400` with
  `El slot de frecuencia debe estar entre 0 y <max> para <región> + <preset>.`
  and creates no build row. Regions or presets unknown to that version's table
  are not checked. With `codeOptions.customLora` the field keeps its existing
  `0..255` validation and no slot-table check runs.
- `USERPREFS_CHANNEL_<n>_*` keys are accepted for `n` below the channel cap
  even when the tag template does not list them.
- On `jentastic`, when `USERPREFS_BLOCK_POSITION_ON_EVENT_CHANNEL` is on (as the
  firmware sees it: an integer, or an ASCII digit-only string, that is non-zero, so
  `"00"` is off and `"01"` is on) and
  `USERPREFS_CHANNEL_0_PSK` is defined, its byte array length must be 16 or 32
  bytes; otherwise the request is refused with `400`.
- `codeOptions` keys and values must match `data/build_options.json`.

Synthetic macros generated from `codeOptions` are merged last, so they cannot be
set or overridden through `prefsJsonc`. `prefsJsonc` may repeat them (the page
does, so its preview is the shipped file) only when the request carries the
`codeOptions` that produce them; the server's values win.

The submitted preferences are merged onto the selected tag's cached
`userPrefs.jsonc` template before storage. This allows partial overrides while
still giving the firmware build a complete preference file with all expected
`USERPREFS_*` definitions.

Response:

```json
{
  "build": {
    "token": "private-random-token",
    "status": "queued",
    "deviceId": "tbeam",
    "platformioEnv": "tbeam",
    "firmwareTag": "v2.x.y",
    "firmwareSha": "commit-sha",
    "codeOptions": null,
    "attempts": 0,
    "createdAt": "2026-06-12T00:00:00+00:00",
    "startedAt": null,
    "finishedAt": null,
    "expiresAt": null,
    "artifactSha256": null,
    "artifactSizeBytes": null,
    "cacheHits": null,
    "cacheTotal": null,
    "error": null
  },
  "buildUrl": "http://localhost:8080/build/private-random-token",
  "statusUrl": "http://localhost:8080/api/builds/private-random-token",
  "downloadUrl": "http://localhost:8080/download/private-random-token"
}
```

`buildUrl` is the page the user is given. No notification is sent, so this URL
is the only way back to the build.

## `GET /api/builds/<token>`

Returns public build status. It never returns the full `userPrefs.jsonc`.

`build` includes `cacheHits` and `cacheTotal` (integers or `null`): the `Hits:
<hits> / <total>` numbers parsed from `ccache --show-log-stats` when the build
succeeded. Both are `null` while queued or running, on failed builds, and when
the build log had no ccache summary (or one the worker could not read; that
never fails the build). The `/builds` list page and its privacy
whitelist are unchanged.

The response also carries `queue`, which is `null` once the build has finished
(`succeeded`, `failed`, `expired`). For a queued build:

```json
{"ahead": 2, "estimateSeconds": 180, "estimateBasis": "board", "estimateCache": "warm", "remainingSeconds": 1920}
```

- `ahead`: builds the worker will finish before this one: the running build
  plus every build queued earlier (same `created_at, id` order the worker
  claims in). There is one worker, so builds run one at a time.
- `estimateCache`: `"warm"` or `"cold"`. A build is `"warm"` when, before it
  starts, a `succeeded` or `expired` build with the same `firmware_id`,
  `firmware_sha` and `platformio_env` has already finished, or a `warm_marks`
  row for that triple was recorded before it started (`mark-warm`); for a
  queued build, another build of the same triple that is `running` or `queued`
  ahead of it also makes it `"warm"`. Otherwise `"cold"`. Only the newest 5000
  completed builds (`WARM_HISTORY_LIMIT`) are read per poll, so a triple built
  only before them counts as `"cold"` unless it has a `warm_marks` row.
- `estimateSeconds`: how long this build itself should take. History samples
  are classified as `"warm"` or `"cold"` by the same rule relative to each
  sample's own `started_at` (up to the 10 most recent per board and cache
  class). For a build of class `C`, the estimate is the median of the board's
  samples of class `C`, falling back to its chip family's samples of class `C`,
  then all samples of class `C`, and then the unclassified chain (board,
  family, all boards, 15 min default). `estimateBasis` keeps its four values
  (`board`, `family`, `all`, `default`). Failed builds never count: they stop
  early.
- `remainingSeconds`: until this build is done: what is left of the running
  build (never negative), plus the estimate of every build ahead, plus its own.
  It is `null` when the queue looks stuck: the running build has taken more
  than twice its estimate, or builds have waited more than 5 minutes with
  nothing running.

For a running build: `ahead` 0, `estimateSeconds`, `estimateBasis`,
`estimateCache`, `elapsedSeconds`, `remainingSeconds` (0 once past the
estimate) and `overrun` (true once past it).

Only counts and times are returned, never which boards or whose builds are
ahead. `POST /api/builds` returns the same `queue` object for the new build.

## `GET /download/<token>`

Downloads the ZIP when:

- token exists,
- build status is `succeeded`,
- artifact exists on disk,
- artifact has not expired.

Expired artifacts return `410 Gone`. Missing/unavailable artifacts return `404` or `410` depending on state.

`HEAD /download/<token>` is supported for download metadata.
