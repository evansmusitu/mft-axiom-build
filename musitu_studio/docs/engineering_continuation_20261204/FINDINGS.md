# Findings, fixed defects, limits and blockers (2026-12-04, NOT RELEASE)

Observed facts are separated from guesses. "Not established" means exactly that.

## A. Found by genuinely executing the transferred backend (pinned Blender 4.5.17 LTS, CPU)

The transferred `msl_v2/execute_v2.py` had never been run. Running it for real showed the
following; each is handled additively in `studio/msl_native/` and documented in its README.

1. The transferred GLB verifier rejects genuine Blender exports: the exporter writes
   `KHR_materials_emissive_strength` when emission strength exceeds 1. Exactly that one bounded
   scalar is qualified; the unchanged base verifier then runs on a stripped view.
2. Blender's glTF exporter computes key times as `frame / (fps * fps_base)` while Blender plays
   at `fps / fps_base`. With the transferred mapping (`fps = num`, `fps_base = den`) exported
   animation is mistimed whenever `den != 1`. Integral rates are stored with `fps_base = 1`;
   fractional animated rates are refused.
3. Blender stamps host path, date and render time into PNG text chunks. Stamps are disabled.
4. GLB bytes are not a stable identity (triangle order of the exporter varies between runs).
   Reproducibility is asserted on a semantic digest of the decoded scene instead.
5. Unused materials are not saved or exported; expectations use referenced materials only.
6. Blender's embedded Python ignores `PYTHONDONTWRITEBYTECODE` and wrote `__pycache__` into the
   source tree; both in-Blender scripts now disable bytecode first and a test checks the tree.
7. Preview pixels are not byte-reproducible for every scene. Over three runs each of twelve
   benchmark scenes, the decoded GLB structure was identical in 12 of 12, the preview bytes in
   10 of 12 (`architecture_interior`: up to 1,859 of 64,000 pixels, largest channel difference
   10 of 255; `transport_corridor`: up to 239 pixels, difference 2). An out-of-tree experiment on
   the interior scene still differed with 1 or 2 render threads and with the denoiser on or off.
   Address-dependent ordering inside the renderer is a candidate; it could not be tested because
   `personality(2)` is not implemented in this sandbox. **Cause not established.** Consequence:
   a preview digest is never an acceptance criterion (`benchmark_suite.PREVIEW_TOLERANCE`).

## B. Found by red-team testing of this continuation's own code, and fixed

Parallel red-team subagents wrote adversarial tests only (565 tests in seven files). Every test
that exposed a defect was kept unchanged and now passes as a regression test (classes
`FixedDefects`). In total 45 real defects in new code were found this way and fixed.

| # | Where | Defect | Fix |
| --- | --- | --- | --- |
| 1 | `mix/free_only.py` | A replayed hold whose stored row was edited (model, tokens) was returned | Replay must still name a registry-pinned model and match the job |
| 2 | `mix/free_only.py` | A subclass overriding the admission hook made the base planner persist a payable hold before the post-check | Hook sealed; refused before any write |
| 3 | `gates56/msl_connector.py` | Binding rows forged directly in the connector database were queued | `queue_plan` requires a matching zero-payable hold in the planner's own ledger |
| 4 | `studio/msl_native/worker.py` | An output root inside the source checkout was accepted | Refused, also for a directory that contains the checkout |
| 5 | `studio/msl_native/__main__.py` | Operating-system errors echoed the operator's paths | Only the kind of failure is printed |
| 6 | `asset_intelligence/world_tiles.py` | An asset revoked after tiles were built could enter a new world head | Assets are re-resolved inside the commit transaction |
| 7 | `asset_intelligence/world_tiles.py` | An edited ancestor revision went unnoticed by `reconstruct` | The whole parent chain is followed and verified |
| 8 | `asset_intelligence/world_tiles.py` | A deleted ancestor revision went unnoticed | Same fix |
| 9 | `asset_intelligence/world_tiles.py` | Forged totals in a self-consistent revision were reported as verified | Totals, estimates, footprints and asset lists are recomputed and compared |
| 10 | `asset_intelligence/world_tiles.py` | A stored revision claiming `execution_authorized` passed `read` | Refused on read |
| 11 | `asset_intelligence/pipeline.py` | A rewritten manifest could hide a revoked asset from admission | Manifest bound to the trace; admission re-qualifies exactly the selected assets |
| 12 | `asset_intelligence/pipeline.py` | A manifest disagreeing with the trace was admitted | Same fix; missing stages are a closed failure |
| 13 | `asset_intelligence/library.py` | Revocation did not hold for the transferred `Registry` on the same database (the docstring claimed it did) | Revoked records move to a tombstone; a trigger refuses re-insertion; docstring corrected |

A fourth red-team pass covered the executable mesh bindings added last (87 tests) and exposed
fifteen more defects in that new code, all fixed, tests kept unchanged (`FixedDefects` in
`asset_intelligence/tests/test_adversarial_mesh_binding.py`):

| # | Where | Defect | Fix |
| --- | --- | --- | --- |
| 14 | `mesh_binding.py` | Two shells pinched at one vertex were accepted as one closed solid | Every vertex must have a single fan of triangles |
| 15 | `mesh_binding.py` | A closed shell containing a zero-area sliver was accepted | Degenerate triangles are refused, as in the canonical mesh contract |
| 16-18 | `mesh_binding.py`, `worker.py`, `verify.py` | An integer beyond float range raised an unexpected exception type in the binding check, the worker and the verifier | Coordinates are validated by type and range first; only the stable refusal types can escape |
| 19-20 | `mesh_binding.load` | `1e999` loaded as infinity; an oversized integer literal raised a plain error | Strict float and integer parsing |
| 21 | `mesh_binding.py` | Stored facts were compared by value (`False` for 0, `40.0` for 40) | Exact types required; facts have fixed types |
| 22 | `mesh_binding.py` | `mesh_sha256` was checked for length only | Lower-case hex digest required |
| 23 | `mesh_binding.bind_assets` | A non-string asset id raised an unexpected exception type | Refused with the stable code |
| 24 | `mesh_convert.verify_mesh` | A non-finite number in a derived field raised a plain error | Only the mesh rejection type can escape |
| 25 | `msl_native/verify.py` | Native geometry was compared by counts, bounds, volume and topology only: a vertex moved inside its face plane still verified | The decoded GLB triangles must equal the bound arrays exactly (order-independent, single precision) |
| 26-27 | `pipeline.py` | A hand-made binding declared consistently in draft, manifest and trace reached the connector; a plain draft could carry an injected binding | Admission re-derives the binding from the qualified assets and requires equality; the trace names the source assets |
| 28 | `pipeline.py` | The mesh-binding trace stage could misstate nodes and estimate | Stage facts must equal the binding |

A fifth, independent pass over every parser of untrusted bytes (158 tests: wrong exception
types, resource bounds, record honesty, exact limits, round trips) found three more defects,
fixed, tests kept unchanged (`FixedDefects` in `asset_intelligence/tests/test_adversarial_parsers.py`):

| # | Where | Defect | Fix |
| --- | --- | --- | --- |
| 29-30 | `motion.py`, `interchange.py` | The line-length limit counted the CR of a CRLF terminator, so a line at the limit was accepted in an LF file and refused in a CRLF file | The terminator is removed before the limit is applied |
| 31 | `textures.py` | `pixel_digest` and `image_statistics` raised `KeyError`/`TypeError` for a value that is not a decoded image | The decoded shape is validated; only the module's rejection can escape |

Its measured worst cases stay inside 5 seconds and 300 MiB on the 2-CPU sandbox; the slowest
is a 1024 x 1024 16-bit RGBA PNG with every row Paeth-filtered (about 4.5 s, pure Python).

A sixth pass swept all eleven generators over their whole parameter space (150 sampled valid
parameter sets each, every boundary value, all levels of detail, yaw and scale; 36 tests). No
crash, no accepted invalid parameter, no hard-limit breach, every built scene compiled; it
found five rounding defects of 0.5 mm to 2 mm, fixed at the source, tests kept unchanged
(`FixedDefects` in `asset_intelligence/tests/test_adversarial_generators.py`):

| # | Where | Defect | Fix |
| --- | --- | --- | --- |
| 32 | `generators/facade.py` | Rooftop chillers of odd height sat 0.5 mm inside the tier | Height made even so the centre keeps the base on the roof |
| 33-34 | `generators/core.py` (`tall`) | Lengths beyond the MSL dimension cap were rounded UP, so megacity shafts entered their crowns by 0.5 mm and a massing box reached 1 mm below ground | The built length never exceeds the requested one |
| 35-36 | `generators/core.py` (`tall`) | For the same reason a transport deck left its footprint by 2 mm at placement scale 2000 and valid parameters were refused | Same fix |

The fix changed the transport corridor scene, so its benchmark case, the composite that contains
it and the world tiles were executed again natively and their evidence replaced; nothing else
changed. Usability finding of the same pass (not a defect, not fixed): the published capability
schema of a generator is a plain parameter box, while `check()` also applies cross-field rules
(the planet generator refuses up to about 76 % of its box), so a planner cannot see those rules.

A seventh pass covered the modules that had had no second look: materials, discovery and the
OpenUSD projection with its evidence checks (70 tests). Nine defects, fixed, tests kept
unchanged (`FixedDefects` in `asset_intelligence/tests/test_adversarial_semantics.py`):

| # | Where | Defect | Fix |
| --- | --- | --- | --- |
| 37-38 | `materials.py` | A huge integer raised `OverflowError` in `linear_to_srgb8` and in `materialx_document` | Numbers are range-checked without float conversion; only the module's rejection can escape |
| 39-40 | `usd_export.check_oracle`, `materialx_check.check_oracle` | Malformed oracle reports raised `KeyError`, `TypeError`, `AttributeError` and others | Only the documented rejection can escape |
| 41 | `discovery.explain` | An incomplete result raised `KeyError` | Same |
| 42 | `discovery.resolve_dependencies` | The depth bound depended on visiting order (a node first reached on a short path hid a longer one) | The bound is checked on the longest path |
| 43 | `usd_export.check_oracle` | Only three shader inputs were compared, so a tampered emissive colour verified | Every shader input is compared |
| 44 | `usd_export.check_oracle` | Authored time samples were not compared with the plan (only their evaluation) | Authored sample times and values must equal the plan's |
| 45 | `usd_export.check_oracle` | Extra prims outside the node scope (a smuggled light or camera) were accepted | The whole prim set must be exactly what the projection authors |

The committed genuine OpenUSD and MaterialX reports still verify under the stricter checks.
Observations of the same pass (not defects): the OpenUSD version and the MaterialX library file
count in the reports are informational and unchecked; MSL identifiers containing a hyphen are
valid MSL but are refused by the projection (`USD_IDENTIFIER`), because USD identifiers cannot
contain one.

Two further red-team findings were **assessed as intended behaviour, not defects**, and their
assertions were changed openly (class `AssessedByDesign` in `mix/test_adversarial_free_only.py`):
on a FREE tier a model or tool with verified free-tier flags is planned at zero even when the
evidence also carries a positive list price. In the transferred planner those fields are the
PAID-tier list price, which nearly every free-tier model has; refusing them would close every
route. The plan now states the exposure (`paid_tier_list_price_exposure`) and the same evidence
on a PAID tier is refused. One red-team test changed in the stricter direction: re-adding
revoked content is now refused instead of being a silent no-op.

Earlier in the same continuation, defects in new code were also found and fixed by ordinary
testing (transactional cost accounting in the generator `Builder`, grid spacing and scene range
limits in the megacity generator, the stage softbox position for high views).

## C. Known limits and residual risks (not fixed)

* **Only curated mesh recipes are executable.** A verified canonical mesh registered by a curator
  as a typed recipe (at most 64 KiB) can be bound to a box placeholder and is built natively
  from typed arrays (`mesh_binding.py`, genuine evidence in `msl_native/evidence/mesh_showcase`).
  External models (GLB, OBJ, STL bytes) stay QUARANTINED and cannot be bound: there is no
  qualification path for external assets, and creating one is an owner decision. Meshes have
  no UVs, normals or materials of their own in this path (one MSL material per node).
* **Textures are not executable.** `principled.v1` has no texture inputs. PNG inspection and
  procedural maps are qualified data only.
* **Materials** compile to `principled.v1` only. Glass, water, skin, fabric and car paint are
  refused unless an explicit opaque proxy is requested, and the loss is reported. MaterialX
  `emission_luminance` is a placeholder conversion. No renderer equivalence is claimed.
* **Generators** are structural blockouts inside the MSL caps (64 nodes, 128 instances per
  scene). Scale comes from tiles, one MSL scene per tile; cross-tile rendering and compositing
  are not implemented. Machinery, character and water output does not depend on the seed.
* **Native sandbox** is namespace isolation with rlimits, no cgroup quotas
  (`certified_production_sandbox: false`). Fractional animated frame rates are refused.
* **Pipeline drafts** are unauthenticated records; the control is the owner's approval of the
  exact (plan, manifest) pair. Materials inherited from a base revision are re-qualified from
  the scene; generator recipes of a base revision cannot be recovered from scene bytes.
* **Durable Gate 5/6 queue** has no payload-contract column: a V1 bridge claims a V2 job and
  quarantines it (fail closed, pinned by a test). A schema change in transferred code is needed.
* **Free-only planner**: the zero-cost rule is enforced in code; a database-level trigger on the
  planner ledger was not added.
* **Rig and motion** are inspection only (retargeting not implemented; inverse bind matrices are
  not compared with the rest pose; quaternion sign is not canonicalised).
* **OpenUSD projection** is structural and one-way (analytic cylinders and spheres, no photometric
  light mapping, shots as metadata).
* **Discovery** is advisory; `commercial_use: true` excludes everything because nothing in the
  library is commercially approved.
* **Legacy readers after revocation**: a base `Registry.discover` raises when a discoverable
  asset depends on a revoked one (fail closed by error, not by skipping).
* **`jose`**: the edge suite passes 129/129 with the version and integrity pinned by the owner's
  verified lock (6.2.13) installed outside the repository. Nothing was committed or bypassed; a
  qualified install path for the edge package remains an owner decision.

## D. Blocked: needs the owner

* Any hosted, GPU, provider or GitHub Actions workload; Gate 5 and Gate 6 evidence; the twelve
  independent approvals; commercial release. None was attempted.
* New branches cannot be created with the Lor GitHub credential (the API refuses because of
  workflow scope), so the continuation is fast-forward commits on the handoff branch.
* The two film experiment branches carry Modal GPU workflows and were deliberately not merged.
* Licence review of any real external asset. No external asset was downloaded or ingested.
