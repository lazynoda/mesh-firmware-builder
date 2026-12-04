# Firmware Builder Image

The image the worker runs for every real build.

```bash
docker build -f docker/builder.Dockerfile -t meshtastic-firmware-builder:local .
```

The image clones [meshtastic/firmware](https://github.com/meshtastic/firmware), fetches tags, installs PlatformIO, and prewarms packages for the environments in `PREWARM_ENVS` (none by default).

Two scripts, on purpose. `docker/prewarm.sh` runs once at image build time and
owns the expensive layer; `docker/build_firmware.sh` is the runtime entrypoint
and is copied in afterwards, so editing it rebuilds in seconds rather than
re-prewarming for an hour. Editing `docker/prewarm.sh` does cost the full
rebuild.

The Dockerfile checks out the newest release tag (`--build-arg MESHTASTIC_REF=vX.Y.Z.sha`
to pin one) and prewarms nothing by default: the first build of each board
downloads its packages, and the worker's shared download and ccache volumes keep
the next ones fast. Prewarm runs the default `pio` (6.1.19), so only pass
`PREWARM_ENVS` for boards whose platform accepts it at that tag. ESP32 boards on
firmware 2.8.2 and later need Core 6.2.0 and stop the image build. For example:

```bash
docker build \
  --build-arg PREWARM_ENVS="rak4631 nrf52_promicro_diy_tcxo" \
  -f docker/builder.Dockerfile \
  -t meshtastic-firmware-builder:local .
```

The default `pio` is 6.1.19 (`--build-arg PLATFORMIO_VERSION`), and 6.2.0 sits
in `/opt/pio-cores/6.2.0`. The worker picks one per board; see
[Worker and Builder](../docs/worker-and-builder.md#platformio-core-per-board).

Runtime builds check out the requested SHA/tag directly inside the container's
ephemeral `/opt/firmware`, avoiding a full checkout copy per request and keeping
prewarmed PlatformIO artifacts reusable when compatible.

Runtime contract:

```bash
docker run --rm \
  -v "$PWD/var/jobs/example/input:/work/input:ro" \
  -v "$PWD/var/jobs/example/output:/work/output" \
  meshtastic-firmware-builder:local \
  v2.7.15.567b8ea \
  567b8ea \
  tbeam
```

The input directory must contain `userPrefs.jsonc` and `BUILD_INFO.txt`. The output directory receives a ZIP.

When the Docker daemon is remote, use the worker's copy transport instead of
bind mounts:

```bash
DOCKER_HOST=ssh://user@build-host \
MB_DOCKER_TRANSPORT=copy \
MB_DOCKER_NETWORK=bridge \
python3 -m meshtastic_builder.worker --once
```
