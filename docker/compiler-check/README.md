# Compiler check (real builds, operator-only)

`tests/test_compiler_flags.py` replays the userPrefs → `-D` → factory-default
chain on excerpts of the firmware. This directory does the same on **real
builds** in the builder image: the worker's own `build-firmware` compiles the
firmware, then `pio run -t compiledb` dumps the exact compile command of every
file and `check.py` re-runs the preprocessor on the real `Channels.cpp` and
`NodeDB.cpp` with those commands. It records:

- the `USERPREFS_*` defines the compiler received for each file;
- the last value each LoRa field gets in `NodeDB::installDefaultConfig()` and
  `Channels::initDefaultLoraConfig()`, the two functions that set the
  factory-default config (first boot and every factory reset);
- for a patched build, the same on the unpatched `Channels.cpp` (A/B).

Run it before shipping a change to a patch or to how prefs reach the compiler.
It runs on the builder host, lets user builds go first, writes no DB row and
leaves no image or volume behind (it uses the worker's ccache and download
volumes, which only makes later builds faster).

```bash
# 1. Cases, from the builder's own code (edit CASES/LORA in prepare.py first)
ssh <host> 'DOCKER_HOST=unix:///run/user/$(id -u)/docker.sock docker exec -i meshtastic-builder-web-1 python -' \
  < docker/compiler-check/prepare.py 2>/dev/null | grep '^\[' > /tmp/cases.json
python3 docker/compiler-check/prepare.py --make-cases /tmp/cases.json /tmp/compiler-check
cp docker/compiler-check/{run.sh,wrap.sh,check.py} /tmp/compiler-check/

# 2. Upload and start (CPUS/MEM default to 8 / 12g: copy the live .env values)
tar -C /tmp/compiler-check -cf - . | ssh <host> 'mkdir -p /tmp/compiler-check && tar -xf - -C /tmp/compiler-check'
ssh <host> 'systemd-run --user --unit=compiler-check /tmp/compiler-check/run.sh'

# 3. Poll until DONE; one line per case, CHECK OK / CHECK FAIL with the field
ssh <host> 'cat /tmp/compiler-check/results.txt'

# 4. Clean up
ssh <host> 'rm -rf /tmp/compiler-check'
```

`prepare.py` must run against code that has the change: deploy the changed
`meshtastic_builder`/`data` to a test web container first if the change is in
the server, and copy the changed patch into `cases/<name>/input/patches/` if it
is in a patch. Times: an nRF52 case takes 1–7 minutes depending on the cache,
an ESP32-S3 case up to ~20.
