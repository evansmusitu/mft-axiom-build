# Next command (concise)

Continue on `handoff/studio-unified-20261204-not-release` from the commit named in
`CONTINUATION_SHA256.json` or later. Additive commits only, `musitu_studio/**` only, `[skip ci]`
in every message, fast-forward pushes, check `/actions/runs?head_sha=<sha>` is 0 after each push.
Gate 5 OPEN, Gate 6 OPEN, 0/12 approvals, NO-GO, zero payable spend all remain in force.

1. Run both verify scripts and the suites in `TEST_RESULTS.md`; they must reproduce.
2. Executable mesh assets: add a reviewed MSL V2.1 mesh operation whose trusted handler builds
   geometry from a verified canonical mesh record (`mesh_convert.verify_mesh`, typed arrays only,
   no native importer), then extend `msl_native` verification to decoded mesh identity. This is
   what turns Phase 1 conversion and the OBJ/STL/GLB parsers into renderable assets.
3. Durable queue: add a payload-contract discriminator to the shared Gate 5/6 queue so a V1
   bridge cannot claim a V2 job at all (today it claims and fails closed). Needs an owner-approved
   schema change in transferred code.
4. Render reproducibility: establish why two of twelve scenes differ between runs (test with
   address-space randomisation disabled on a host that allows it), then decide the acceptance rule.
5. Materials and textures in the backend: MSL has no texture inputs; design a bounded
   `principled.v2` with qualified texture references before any texture can be executed.
6. Hosted path only with new, explicit owner authorization: certified sandbox with cgroup
   limits, hosted CPU qualification, then Gate 5/6 evidence. Nothing in this continuation
   authorizes it.
