# Benchmark evidence — NOT RELEASE

Three kinds of numbers are kept apart and must never be mixed in a claim:

| File | Kind | What it measures |
| --- | --- | --- |
| `structural.json` | compiler-side | deterministic digests and estimates per scenario and level of detail, plus Python compile timings of the host that ran them |
| `native.json` | actual renderer | genuine runs of the fixed trusted backend in the pinned Blender 4.5.17 LTS on CPU: verified state, native triangle counts, median stage timings over repeated runs, peak memory, byte reproducibility of the preview |
| `previews/*.png` | actual pixels | the 320x200, 8-sample draft preview each verified run produced |
| `receipts/*.json` | worker receipts | the complete receipt of the first run of each case |
| `contact_sheet.png` | derived montage | the eleven previews tiled for human review (composite first, then the table order); not verified by tests |

Visual quality is **not** scored. `image_statistics` (coverage, range, uniformity) are objective descriptors that detect a blank or broken frame; they say nothing about beauty, realism or superiority over any other tool. The previews are structural blockouts rendered with a draft profile, not production imagery.

Scenarios are the closed table `benchmark_suite.SCENARIOS` (one per generator, fixed seed 2099) and `benchmark_suite.COMPOSITES` (`god_mode_2099_awakening`: megacity, spacecraft and transport corridor composed into one scene through three chained, individually reviewed asset proposals with semantic material recipes). The persistent-world case (`world` in `structural.json`) measures a nine-tile world: full build, level-of-detail change, a camera move that rebuilds only the tiles whose level changed, and exact reconstruction.

Reproduce:

    python -B -m musitu_studio.studio.asset_intelligence.benchmark_suite            # structural, offline, anywhere
    # native: only on an owner-authorized local CPU sandbox with the pinned binary (see studio/msl_native/README.md)
    MUSITU_NATIVE_BLENDER_ROOT=... MUSITU_NATIVE_AUTHORIZATION=<sha256> \
      python -B -m unittest musitu_studio.studio.asset_intelligence.tests.test_benchmark_suite

`tests/test_benchmark_suite.py` regenerates every scene offline and requires the committed digests, estimates, receipts and preview pixels to agree; with the two environment variables set it re-renders two cases and requires the same structure exactly and the same pixels within `benchmark_suite.PREVIEW_TOLERANCE`.

## Measured reproducibility (three runs per case)

* Structure (decoded GLB scene graph, geometry, materials, animation): identical in 11 of 11 cases.
* Preview pixels: byte-identical in 9 of 11 cases. `architecture_interior` differed in up to 1,859 of 64,000 pixels (largest channel difference 10 of 255) and `transport_corridor` in up to 9 pixels (difference 1).
* An out-of-tree experiment on the interior scene gave different pixels with 1 or 2 render threads and with the denoiser on or off, so neither setting is the cause. Address-dependent ordering inside the renderer is a candidate that could not be tested here (`personality(2)` is not implemented in this sandbox). The cause is **not established**.
* Consequence: a preview digest is never an acceptance criterion. The harness verifies structure exactly and compares pixels with a stated tolerance.

Produced on 2026-12-04 in the owner-authorized Lor sandbox (2 shared CPUs, no GPU, isolated, no network). Timings describe that host only. Gate 5 OPEN. Gate 6 OPEN. 0/12 independent approvals. Commercial release NO-GO.
