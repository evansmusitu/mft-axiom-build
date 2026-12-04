# MUSITU Studio — engineering continuation of 2026-12-04 (NOT RELEASE)

Additive continuation of the handoff at commit `17b693fc80d0c9ef99448344bec2800e14018f98`
(tree `4f08812f49a775d85e5edad207202b59cbf6e2b8`) on the same branch
`handoff/studio-unified-20261204-not-release`. Everything lives in the canonical
`musitu_studio/` tree. No separate repository, backend, scene language or intelligence engine
was created, and none of the 167 transferred files was modified.

**Gate 5 OPEN. Gate 6 OPEN. Independent approvals 0/12. Commercial release NO-GO.**
Zero payable spend. No provider call, no hosted or GPU workload, no deployment, no merge,
no workflow run (verified through the Actions API after every push: 0 runs).

## Verify

    python -B musitu_studio/docs/engineering_handoff_20261204/verify_source.py            # the 167 transferred files
    python -B musitu_studio/docs/engineering_continuation_20261204/verify_continuation.py # transferred unchanged + every continuation file

Test commands and the results measured for this state are in `TEST_RESULTS.md`.
Findings, fixed defects, limits and blockers are in `FINDINGS.md`. The shortest way to
continue is `NEXT_COMMAND.md`.

## One product: the flow that now exists

    MIX intent (FreeOnlyStudioMix, $0 veto at the planner)
      -> advisory discovery (discovery.rank) and an untrusted asset proposal (asset-proposal.v2)
      -> deterministic asset selection, provenance / licence qualification (AssetLibrary, asset manifest)
      -> MSL V2 validation and compilation (unchanged compiler), resource estimate
      -> owner approval of the exact (plan, manifest) pair
      -> zero-payable planning hold -> Gate 5/6 reservation through the unchanged ledger (never dispatches)
      -> trusted native compilation ONLY in an owner-authorized local CPU sandbox (msl_native),
         optionally with curated meshes bound to box placeholders (binding digest in the approved manifest)
      -> artifact verification bound to the same plan digest (hash-chained trace)
      -> persistent tiled world revisions, exact reconstruction, OpenUSD projection

`asset_intelligence/tests/test_one_product.py` walks this chain end to end offline, using the
committed genuine render receipt of exactly the plan it drafts.

## What was added (all under `musitu_studio/`)

| Phase | Module | What it does |
| --- | --- | --- |
| 1 | `studio/asset_intelligence/mesh_convert.py` | Bounded GLB to canonical mesh: typed arrays, unit and axis normalisation, topology, bounds, normals/UVs, welding, deterministic `mesh_sha256`; rejects everything outside the closed profile |
| 1 | `studio/asset_intelligence/library.py` | `AssetLibrary` overlay: receipts, typed-recipe qualification, revocation that holds for every reader (tombstone + trigger); external bytes stay QUARANTINED |
| 2 | `studio/asset_intelligence/generators/` | Generator framework (`Builder`, integer millimetres, seeded streams, collision classes, LOD, budgets) and eleven hierarchical generators: megacity, facade tower, interior, transport corridor, terrain, forest, planet system, spacecraft, machinery, character mannequin, water body |
| 2 | `studio/asset_intelligence/production_v2.py`, `stage.py` | `asset-proposal.v2` review into MSL V2 scenes; deterministic presentation stage |
| 3 | `studio/asset_intelligence/materials.py`, `materialx_check.py` | 32 semantic PBR classes, exact colour management, layered recipes compiled to `principled.v1` with loss reports, MaterialX/OpenPBR export checked by real MaterialX 1.39.2 |
| 3 | `studio/asset_intelligence/textures.py`, `procedural_textures.py` | Bounded PNG inspection; deterministic procedural texture maps |
| 4 | `studio/asset_intelligence/world_tiles.py` | Persistent tiled worlds: immutable revisions, compare-and-swap heads, per-tile LOD, incremental invalidation, verified history, exact reconstruction |
| 4 | `studio/asset_intelligence/discovery.py` | Explainable, tenant-safe, integer-scored ranking; dependency resolution |
| 4 | `studio/asset_intelligence/usd_export.py` | One-way OpenUSD projection, checked by real OpenUSD 0.25.2 and against Blender's own placement |
| 5 | `studio/asset_intelligence/motion.py`, `interchange.py`, `rig_inspect.py` | Bounded BVH, OBJ, binary STL and glTF rig/animation inspection with separate rig and motion identities |
| 6 | `mix/free_only.py`, `gates56/msl_connector.py`, `studio/asset_intelligence/pipeline.py` | Free-only planner, MSL V2 Gate 5/6 connector, hash-chained production pipeline |
| 6 | `studio/msl_native/` | First genuine execution of the transferred trusted backend (pinned Blender 4.5.17 LTS, CPU, isolated) with independent verification; evidence only, never gate acceptance |
| 1, 6 | `studio/asset_intelligence/mesh_binding.py` | Executable mesh bindings: a curated, verified canonical mesh replaces a box placeholder and is built natively from typed arrays; genuine verified run in `msl_native/evidence/mesh_showcase` |
| 7 | `studio/asset_intelligence/benchmark_suite.py`, `evidence/benchmarks/`, `evidence/world/` | Structural numbers kept apart from genuine renderer measurements; twelve verified native cases with previews and receipts, and a nine-generator persistent world rendered tile by tile |
| 8 | adversarial suites in `asset_intelligence/tests`, `mix`, `gates56` | 495 red-team tests; the 36 defects they exposed are fixed (see `FINDINGS.md`) |

## How the work was done

One orchestrating agent wrote the framework, the native harness, governance code, interop,
benchmarks and all integration, and reviewed, re-tested and committed everything. Seventeen
parallel subagents with strict file ownership and no git access built generators and parsers
and wrote the red-team suites. Native execution happened only in the Lor sandbox the owner
authorized for it on 2026-12-04 (official Blender 4.5.17 LTS, archive SHA-256
`b7d09d1aa7c346fed1e56390e815dbf1589d47324734fbad9e2007fe75ca0b8d`, CPU only, no network).

## Honest limits of this continuation

* The session ended on its execution budget (Lor credits), not because the work was finished.
  The requested 1200 minutes were not reached; see `TEST_RESULTS.md` for the measured span.
* Renders are 320x200, 8-sample structural blockouts. No visual-quality score, no photorealism
  and no superiority claim is made anywhere.
* Nothing here is hosted qualification, Gate acceptance, an independent approval or a licence
  clearance. Every asset, recipe and inspection record stays offline and quarantined.
