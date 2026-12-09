# Firmware fixtures for the compiler-flag tests

Used by `tests/compiler_chain.py` and `tests/test_compiler_flags.py`. One
directory per firmware commit (listed in `index.json`), each holding verbatim
copies of:

- `src/mesh/NodeDB.cpp`: only `NodeDB::installDefaultConfig()`, plus the three
  lines after it.
- `src/mesh/Channels.cpp`: only `Channels::initDefaultLoraConfig()`, plus the
  three lines after it (the trailing context `docker/patches/userprefs-ext.patch`
  needs, so `git apply` works on the excerpt exactly as on the full file).
- `platformio-custom-userprefs.py`: the `# Pre-process the userPrefs` loop of
  that commit's `bin/platformio-custom.py`, which turns `userPrefs.jsonc` into
  `-D` flags.

Nothing else from the firmware is needed: these are the two functions that set
the factory-default LoRa config (first boot and every factory reset), and the
loop is what decides how each value reaches the compiler.

## Refreshing

When a new firmware version changes either function or the loop, add or
replace a directory: fetch the three files from
`https://raw.githubusercontent.com/<repo>/<sha>/...`, cut them as described
above, and add the entry to `index.json` (`repo`, `sha`, `version` as the
builder sees it, `firmware` id from `data/firmwares.json`). Keep at least one
version below 2.8.0 (patched) and the newest of each firmware.
