## Summary

<!-- Describe what this pull request changes and why. -->

## Adding a mesh profile (`profiles/<id>.json` + `profiles/<id>.png`)

> Note: Every mesh profile pull request is reviewed by hand before merging.
> See [`docs/profiles.md`](docs/profiles.md) for the full specification.

- [ ] Validated locally with `python3 -B -m meshtastic_builder validate-profiles` (exits 0).
- [ ] Icon `profiles/<id>.png` is a real PNG (no SVG or other format), **64x64** or **128x64**, and at most **16 KB**.
- [ ] **Public data only:** every field in the profile is public (public community broker credentials only; no private channel keys, WiFi passwords, private MQTT passwords or admin keys).
- [ ] Source of the values (link to the regional mesh documentation or configuration guide):
