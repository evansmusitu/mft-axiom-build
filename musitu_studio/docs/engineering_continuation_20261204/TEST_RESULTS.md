# Test results measured for this state (2026-12-04, NOT RELEASE)

Measured in the Lor sandbox (Linux x86_64, 2 shared CPUs, Python 3.12.3, Node v26.12.1) on the
code commit named in `CONTINUATION_SHA256.json`. Run from the repository root with `python -B`.
`jsonschema` is needed by three transferred tests and `trimesh`/`numpy` only by an optional oracle
test that skips when absent.

| Suite | Command | Baseline | Now |
| --- | --- | --- | --- |
| Asset intelligence | `python -B -m unittest discover -s musitu_studio/studio/asset_intelligence/tests` | 32 pass | 1,102 run, 1,100 pass, 2 skipped (gated native) |
| MSL V2 | `python -B -m unittest discover -s musitu_studio/studio/msl_v2/tests` | 20 pass | 20 pass |
| MSL V2.1 | `python -B -m unittest discover -s musitu_studio/studio/msl_v21/tests` | 11 pass | 11 pass |
| Native harness (offline part) | `python -B -m unittest discover -s musitu_studio/studio/msl_native/tests` | new | 37 run, 31 pass, 6 skipped (gated native) |
| MIX (Python) | `python -B -m unittest discover -s musitu_studio/mix -t . -p 'test_*.py'` | 38 pass | 87 pass |
| Gate 5/6 (Python) | `python -B -m unittest discover -s musitu_studio/gates56 -p 'test_*.py'` | 137 pass | 202 pass |
| Gate 5/6 and MIX (Node) | `node --experimental-sqlite --test musitu_studio/gates56/test_*.mjs musitu_studio/mix/test_*.mjs` | 68 pass | 68 pass |
| **Focused offline total** | | **306 pass** | **1,527 run: 1,519 pass, 0 fail, 8 skipped** |
| Edge | `node --test musitu_studio/edge/tests/*.test.mjs` | 63 of 69 top-level (5 files could not import `jose`, 1 needed `python` on PATH) | 129 of 129 with the lock-pinned `jose` resolved outside the repository |
| Neon | `node --test musitu_studio/neon/tests/*.mjs` | 215 pass | 215 pass |
| Source verification | `python -B musitu_studio/docs/engineering_handoff_20261204/verify_source.py` | 167 files | 167 files, unchanged |

The eight skipped tests are the owner-authorized native ones. In the authorized sandbox, with
`MUSITU_NATIVE_BLENDER_ROOT` and `MUSITU_NATIVE_AUTHORIZATION` set, all eight pass (6 in
`msl_native/tests/test_native_execution.py`, 1 in `asset_intelligence/tests/test_benchmark_suite.py`,
1 in `asset_intelligence/tests/test_mesh_binding.py`).
They start the pinned Blender 4.5.17 LTS on CPU inside the isolation described in
`studio/msl_native/README.md`; they are evidence runs, not part of the offline suite.

Failures seen and resolved during the work are listed in `FINDINGS.md`; no test is disabled,
skipped to hide a failure, or weakened. Three red-team assertions were changed openly and for
stated reasons (two assessed as intended behaviour, one made stricter); see `FINDINGS.md` B.

## `jose` qualification evidence (no bypass, nothing committed)

* The owner's lock parts `ops/verified_edge_lock_parts/edge-lock-v3.*.part` reassemble to SHA-256
  `10f3c5d53d27ee3743a8e507089eb937af73f4a2c672573bdae958c9a3c5c9df`, as `ops/studio_v03_restore_edge_lockfile.py` expects.
* That lock pins `jose` 6.2.13 with integrity
  `sha512-7TIg10ZE1x82YediN+lcrPNvGMKge9yFHQD+Qho/b8y2adfugU3AsvvHfxV0fzyFllT6l9xCjf4RWY9g/Z9PJQ==`.
* The registry tarball `jose-6.2.13.tgz` matched that integrity (SHA-256
  `f070cea39a544b750514d14e9697b5305aa0564804f319f05b266a1e35761f89`; MIT; no dependencies; no
  install scripts; 80 members, none a link or outside the package directory). Upstream tag
  `v6.2.13` of `panva/jose` is commit `40463e1f27178d89f9c31f7252ff1ac79bcc9c60`.
* It was unpacked outside the repository so that Node resolves it for the edge tests; the edge
  suite then ran 129 tests, all passing. No lockfile, `node_modules` or package change was committed.

## Clean-room check

The pushed head `3b461bd7` was checked out into an empty directory and the whole list (as it
stood at that commit) was run there: identical results, both verify scripts passing, the seven
native tests of that state passing. The later head `b727b6f7` was spot-checked the same way. The edge suite in that directory reproduced the baseline condition (5 files
cannot import `jose`), because the lock-pinned `jose` used above lives outside the repository
next to the working checkout; the repository itself does not provide it.

## Execution span

Started 2026-12-04 16:35 UTC. At the last measurement recorded in this file (21:54 UTC) the
session had run 319 minutes of wall-clock engineering by one orchestrating agent with parallel
subagents (seventeen in total by the end). The requested 1,200 minutes were not reached: the binding limit was the Lor credit
balance of the session.
