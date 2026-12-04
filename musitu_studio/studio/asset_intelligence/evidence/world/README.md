# Persistent world evidence — NOT RELEASE

`awakening.json` records one revision of the showcase world `benchmark_suite.WORLD_SHOWCASE`: nine
tiles, nine different generators, built through `world_tiles` (immutable revisions, compare-and-swap
heads) and then reconstructed exactly with its whole history verified. Each tile is a complete MSL V2
scene inside the per-scene caps (64 nodes, 128 instances); the world as a whole has 336 nodes, 504
evaluated instances and 57,584 estimated triangles, which is how Studio scales beyond one scene.

Every tile scene was then executed genuinely by the fixed trusted backend on the pinned Blender
4.5.17 LTS, CPU only, in the owner-authorized Lor sandbox on 2026-12-04 (`tiles/*.png` previews,
`receipts/*.json` full worker receipts, all VERIFIED). `world_atlas.png` is a montage of the nine
previews for human review; it is not a seamless render: no cross-tile compositing exists, and the
world is a diorama in which every subject is at its presentation scale.

`tests/test_benchmark_suite.py` (class `WorldShowcase`) rebuilds the world offline and requires the
same revision, the same tile scenes and plans, and the committed receipts and pixels to agree.

Structural blockouts at draft render settings. No visual-quality or superiority claim.
Gate 5 OPEN. Gate 6 OPEN. 0/12 independent approvals. Commercial release NO-GO.
