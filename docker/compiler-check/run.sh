#!/bin/bash
# Real builds that check what the compiler got. Operator-only, on the builder
# host; writes no DB row and leaves no image or volume behind.
#
#   B=/tmp/compiler-check (upload this directory there, plus cases/, see README.md)
#   systemd-run --user --unit=compiler-check $B/run.sh
#   poll $B/results.txt until it ends with DONE; per-case detail in $B/check-<case>.json
#
# Mirrors the worker's docker run (builder.py run_docker_build_bind) and lets
# user builds go first.
set -u
export DOCKER_HOST="${DOCKER_HOST:-unix:///run/user/$(id -u)/docker.sock}"
B="$(cd "$(dirname "$0")" && pwd)"
R=$B/results.txt
CPUS="${CPUS:-8}"; MEM="${MEM:-12g}"   # copy MB_DOCKER_CPUS / MB_DOCKER_MEMORY from the live .env
IMG="${IMG:-meshtastic-firmware-builder:local}"
WEB="${WEB:-meshtastic-builder-web-1}"
: > "$R"
busy() {
  docker ps --filter ancestor="$IMG" --format '{{.Names}}' | grep -v '^compiler-check-' | grep -q . && return 0
  n=$(docker exec "$WEB" python -c "import sqlite3;c=sqlite3.connect('file:/data/meshtastic-builder.sqlite?mode=ro',uri=True);print(c.execute(\"select count(*) from build_requests where status in ('queued','running')\").fetchone()[0])" 2>/dev/null || echo 1)
  [ "$n" != "0" ]
}
for C in $(cat "$B/order.txt"); do
  w=0; while busy; do sleep 20; w=$((w+20)); done
  [ $w -gt 0 ] && echo "# waited ${w}s for user builds before $C" >> "$R"
  D=$B/job-$C; rm -rf "$D"; mkdir -p "$D/input" "$D/output" "$D/check"
  cp -r "$B/cases/$C/input/." "$D/input/"
  cp "$B/cases/$C/expect.json" "$B/check.py" "$D/check/"
  chmod -R a+rwX "$D"
  read -r TAG SHA ENV REPO CORE < "$B/cases/$C/args.txt"
  CE=(); [ -n "${CORE:-}" ] && CE=(-e "MB_PLATFORMIO_VERSION=$CORE")
  t0=$(date +%s)
  docker run --rm --name "compiler-check-$C" --network bridge --cpus "$CPUS" --memory "$MEM" --pids-limit 512 \
    -v "$D/input:/work/input:ro" -v "$D/output:/work/output" -v "$D/check:/work/check:ro" \
    -v "$B/wrap.sh:/work/wrap.sh:ro" \
    -v meshtastic-builder-ccache:/ccache -e CCACHE_DIR=/ccache -e CCACHE_MAXSIZE=20G \
    -v meshtastic-builder-pio-downloads:/pio-downloads -e MB_PIO_DOWNLOAD_DIR=/pio-downloads \
    "${CE[@]}" --entrypoint bash "$IMG" /work/wrap.sh "$TAG" "$SHA" "$ENV" "$REPO" > "$B/log-$C.txt" 2>&1
  rc=$?; t1=$(date +%s)
  files=$(ls "$D/output/files" 2>/dev/null | tr '\n' ' ')
  err=$(grep -m1 -E 'MB_FAILURE|overflowed|error:|\*\*\* \[' "$B/log-$C.txt" | cut -c1-200)
  patched=$(grep -E '^Applying |No firmware patches' "$B/log-$C.txt" | tr '\n' ' ')
  cp "$D/output/check.json" "$B/check-$C.json" 2>/dev/null
  verdict=$(python3 "$B/check.py" --verdict "$B/check-$C.json" 2>/dev/null || echo "no check")
  echo "$C rc=$rc min=$(( (t1-t0+30)/60 )) | $patched| $verdict | files: $files| ${err:-no-error}" >> "$R"
  rm -rf "$D"
done
echo DONE >> "$R"
