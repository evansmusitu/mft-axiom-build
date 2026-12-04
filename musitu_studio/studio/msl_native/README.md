# MSL V2 native qualification — LOCAL_NATIVE_RENDER_VERIFIED / NOT RELEASE

Additive Studio-only harness. It executes an approved `musitu.blender.scene.v2`
document on the pinned official Blender binary on a **local CPU** and verifies
the artifacts independently. It is not a worker, queue consumer or dispatch
path and is not connected to MIX or the Gate 5/6 ledger.

**Gate 5 OPEN. Gate 6 OPEN. 0/12 independent approvals. Commercial release NO-GO.**
A pass here is local qualification evidence only.

## Authority for the runs recorded here

On 4 December 2026 the owner authorized, for this engineering session only:
official Blender 4.5.17 LTS, SHA-256 verified, CPU only, inside the session's
own sandbox. Not authorized and not used: GitHub Actions runs, Modal, any GPU,
any provider, any spend. Receipts carry only the SHA-256 of the private
authorization record. No workflow file was added or changed.

## What is pinned (`profile.json`)

| Item | Value |
|---|---|
| Release | Blender 4.5.17 LTS, build `2f5ec98689b8` |
| Official archive SHA-256 | `b7d09d1aa7c346fed1e56390e815dbf1589d47324734fbad9e2007fe75ca0b8d` (matches `download.blender.org/release/Blender4.5/blender-4.5.17.sha256`) |
| Executable SHA-256 | `ea081285213e5e608131885fb35d2c5dbf986e7b1ed51c463f466639045a1355` |
| Extracted tree digest | `0551f1f4…52c68` over 5538 files (definition in the profile) |
| Device / threads | CPU, 2 fixed threads |
| Output profile | Cycles, 8 samples, 320×200, PNG RGB 8-bit, exactly `scene.blend`, `scene.glb`, `preview.png` |

The transferred `msl_v2.execute_v2.BpyBackend` pins 4.5.14, a binary that was
never available. Its handlers are reused unchanged through a subclass admitted
for the owner-verified 4.5.17 binary only (`entry.py`).

## Files

- `worker.py` — host runner. Refuses before starting anything unless: explicit
  authorization record for this exact scope, pinned executable (optionally the
  whole tree), exact approved scene bytes that the existing MSL compiler
  accepts, fresh run directory, working isolation. Children run under
  `unshare --user --net --pid --ipc --uts`, a four-variable environment,
  CPU-time and file-size limits, a wall timeout and process-group kill.
- `entry.py` — Blender-side. Compiles with the existing MSL compiler, applies
  the fixed opcode handlers, writes the three files and an evidence record.
- `reopen.py` — a second, separate Blender process that reopens `scene.blend`
  with auto-execution off and only describes it as JSON.
- `verify.py` — pure-Python verdict. Recompiles the plan from the scene bytes
  and compares three independent views with it: renderer evidence, the reopen
  read-back and the decoded GLB.
- `__main__.py` — operator CLI. `evidence/` — two genuine runs.
  `fixtures/conformance_all_ops.json` — one scene using every operation.

## What a VERIFIED receipt establishes

- Every plan entity exists natively with the right parent, transform,
  dimensions, material, linked mesh sharing, light, camera, keyframes
  (frame = tick + 1, LINEAR/CONSTANT, constant extrapolation) and shot marker;
  no text datablocks, libraries, images, node groups, drivers or modifiers.
- Evaluated triangles equal the measured tessellation (box 12, cylinder 124,
  sphere 960, plane 2, torus 768) and never exceed the compiler estimate.
- Exported meshes are decoded and checked geometrically: single component,
  consistent orientation, watertight, expected genus, outward-facing, volume
  equal to the exact tessellated formula, bounds equal to the dimensions.
- Every exported animation sample equals the MSL track value at that tick.
- Both Blender processes saw only the loopback interface and a sanitized
  environment, ran in background with factory settings and scripts disabled.

It does **not** establish visual quality, hosted or multi-tenant isolation,
cgroup memory/PID quotas, provider budgets, payments, private artifact custody
or any Gate 5/6 acceptance.

## Defects found by genuine execution (4 December 2026)

1. **Base verifier rejects genuine exports.** Blender writes
   `KHR_materials_emissive_strength` whenever emission strength exceeds one;
   the transferred `verify_v2.glb_check` rejects every extension, so it fails
   the project's own `orbit_reveal` fixture. `verify.qualify_glb_extensions`
   admits exactly that one bounded scalar and passes a stripped view to the
   unchanged base verifier, which still rejects everything else.
2. **Wrong GLB animation timing for rational frame rates.** Blender's rate is
   `fps / fps_base`; the pinned exporter (`io_scene_gltf2` 4.5.51,
   `blender/exp/animation/keyframes.py`) writes `seconds = frame / (fps *
   fps_base)`. The transferred mapping `fps = num, fps_base = den` therefore
   mistimes exports whenever `den != 1`. Integral rates are now stored with
   `fps_base = 1`; fractional animated rates are refused before Blender starts.
3. **Host metadata in the preview.** Blender stamps file path, date and render
   time into PNG text chunks. Stamps are disabled, which also makes
   `preview.png` byte-reproducible for the two fixtures here. That does NOT
   hold for every scene: in the benchmark runs 2 of 11 scenes gave slightly
   different pixels on repeated runs (cause not established; see
   `asset_intelligence/evidence/benchmarks/README.md`). A preview digest is
   therefore never an acceptance criterion.
4. **GLB bytes are not a stable identity.** For the UV-sphere mesh the
   exporter's triangle order changes between runs (same oriented triangles,
   identical vertex data). Reproducibility is therefore asserted on
   `semantic_sha256` (scene graph, canonical order-independent geometry via
   `asset_intelligence.mesh_convert`, materials, animation samples).
5. Unused materials are not saved or exported; expectations use referenced
   materials only.
6. **The renderer wrote into the source tree.** Blender's embedded Python
   ignores `PYTHONDONTWRITEBYTECODE`, so importing the compiler inside Blender
   created `__pycache__` directories next to the Studio source. Both
   Blender-side scripts now set `sys.dont_write_bytecode` first; a native test
   asserts that a run leaves the source tree unchanged. The Blender tree itself
   is kept read-only.

## Measurements (this sandbox: 2 logical CPUs, x86_64; not a capacity claim)

| Scene | Compiler estimate (triangles) | Native triangles | Execute wall | CPU | Peak RSS | Render only |
|---|---:|---:|---:|---:|---:|---:|
| `orbit_reveal` | 888 | 888 | ~2.5 s | ~3.9 s | ~390 MiB | ~1.6 s |
| `conformance_all_ops` | 3462 | 3350 | ~2.8 s | ~4.5 s | ~393 MiB | ~2.0 s |

Exact per-run values are in `evidence/*/worker_receipt.json`. Reproducible on
the pinned binary: `preview.png` SHA-256 `66a855f3…1931` (orbit_reveal) and
`3b8668f3…d72f` (conformance), GLB semantic digests `84933932…f816` and
`c74d82d3…502c`. `scene.blend` embeds its own path and is not byte-stable.

## Reproduce

Offline (no Blender; replays the checked-in genuine evidence and proves each
tampering is detected):

```sh
python -B -m unittest discover -s musitu_studio/studio/msl_native/tests
```

Genuine, only where the owner has authorized local CPU runs:

```sh
MUSITU_NATIVE_BLENDER_ROOT=/path/to/blender-4.5.17-linux-x64 \
MUSITU_NATIVE_AUTHORIZATION=<sha256 of the private authorization record> \
python -B -m unittest discover -s musitu_studio/studio/msl_native/tests -p 'test_native_execution.py'
```

Without both variables the native tests report SKIPPED, never PASS.
