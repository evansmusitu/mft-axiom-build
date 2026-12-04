# Interchange evidence (OpenUSD and MaterialX) — NOT RELEASE

These files record what two real, independent libraries said about text that Studio derives
from its own canonical data. They are evidence about structure, not approvals.

| File | What it is |
| --- | --- |
| `<scene>.usda` | `usd_export.export_usda(scene bytes)` for a committed MSL V2 fixture (byte-reproducible) |
| `<scene>.usd_oracle.json` | Output of `msl_native/usd_oracle.py`: OpenUSD 0.25.2 (bundled with the pinned Blender 4.5.17) describing that text |
| `materialx_starter_pack.oracle.json` | Output of `msl_native/materialx_oracle.py`: MaterialX 1.39.2 validating all starter-pack documents |

How they were produced: the two fixed scripts were run on 2026-12-04 inside the pinned, SHA-256
verified Blender 4.5.17 LTS, CPU only, in the owner-authorized Lor sandbox, with the worker's
isolation (`unshare --user --map-root-user --net --ipc --uts --pid --fork --mount-proc`). The
scripts use only the bundled `pxr` and `MaterialX` Python modules; they create no Blender data.

How they are checked offline (no Blender needed): `tests/test_interop.py` regenerates the text,
requires the committed bytes and digests to match, replays `usd_export.check_oracle` and
`materialx_check.check_oracle`, and compares OpenUSD's world transforms with the transforms that
Blender itself reported in `msl_native/evidence/*/reopen.json` for the same scenes.

Limits: structural agreement only (transforms, bounds, instancing, time samples, bindings,
schema validity). No rendered-image equivalence, no round trip, no photometric mapping.
MSL remains the only scene language; USD and MaterialX are derived, one-way outputs.
Gate 5 OPEN. Gate 6 OPEN. Commercial release NO-GO.
