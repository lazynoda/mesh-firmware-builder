#!/bin/bash
# Inside the builder image: the worker's own build, then dump the real compile
# commands and check what the compiler got (check.py). Mounted by run.sh.
set -uo pipefail
/usr/local/bin/build-firmware "$@"
rc=$?
echo "COMPILER-CHECK build-firmware rc=$rc"
[ "$rc" -eq 0 ] || exit "$rc"
cd /opt/firmware
PIO=pio
if [ -n "${MB_PLATFORMIO_VERSION:-}" ] && [ -x "/opt/pio-cores/${MB_PLATFORMIO_VERSION}/bin/pio" ]; then
  PIO="/opt/pio-cores/${MB_PLATFORMIO_VERSION}/bin/pio"
fi
"$PIO" run -e "$3" -t compiledb > /work/output/compiledb.log 2>&1 || echo "COMPILER-CHECK compiledb failed"
python3 /work/check/check.py "$3" /work/check/expect.json /work/output/check.json
