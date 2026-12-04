# MUSITU STUDIO | MSL V2 MASTER BLUEPRINT

**AI-native, editable digital world and cinematic production language**  
**Date:** 4 December 2026 · **Revision:** 0.1 / planning authority candidate  
**Status:** RESEARCHED DESIGN — NOT IMPLEMENTED — NOT RELEASE AUTHORIZATION  
**Scope:** Studio only. No deployment, provider inference, paid workload or production change authorized by this document.

## 0. Executive decision

Build a thin, strict, versioned creative intermediate representation (IR) and trusted compiler over the existing MUSITU Blender executor. Do not create a new renderer, scene editor, physics engine, intelligence service or generic production director. Use Blender's already available geometry, shading, lighting, camera, animation, rendering and export primitives; adopt professional interchange standards as adapters only after a conformance test. MIX remains Studio's intelligence engine, not the renderer or a cross-product gateway.

The proposed two-hour target is **MSL V2.0 offline foundation**, not every advanced feature or gate closure. It consists of a real closed schema, semantic validation, deterministic compilation plan, audited native Blender operations, V1 compatibility, independent verification, a small synthetic cinematic fixture, and a recoverable candidate. Genuine local Blender execution is conditional on an approved pinned binary and isolation. If unavailable, return an explicitly offline-only candidate and an exact blocker. Never simulate a render and call it a genuine render.

**Strategic advantage:** intelligence produces an editable structured world, not merely pixels. One stable scene can serve many camera views, revisions, variants and productions. The standards and assets are leverage; MUSITU owns the typed contracts, compilation rules, resource governance, creative decisions, verified integration, evaluation data and user workflow.

### What the two-hour target does not mean

No promise of a full cinematic 12-second 4K movie, production-grade human animation, automatic worldwide asset access, full MaterialX/USD round-trip, financial provider approval, commercial release or verified superiority over competing products in 120 minutes. The task is an estimate with hard stop criteria. Research and planning here were not a timed 25-minute investigation; no such duration is certified.

## Authority
Use the checked-in source and current engineering handoff. This historical design reference does not supersede current code, security controls or release gates.

## 2. Architecture and trust boundaries

```
Studio workspace / user approval
       |  creative brief / scene revision
MIX: Studio-only intelligence (separate quota + pricing firewall)
       |  untrusted typed proposals, no executable code
Strict parse -> structural validator -> semantic validator
       |  normalized, versioned scene
Asset resolver -> operation registry -> bounded compiler plan
       |  content digest + capability requirements + cost upper bound
Trusted admission: owner/tenant, approved revision, explicit device,
Gate 5/6 financial evidence, budget, fencing, idempotency
       |  signed or server-bound execution envelope
Existing isolated Blender worker + V2 native compiler
       |  private files + execution evidence
Independent output validator -> private artifact custody
       |  verified artifacts, not a billing receipt
Existing reconciliation and ledger -> final state after settlement
```

The first offline sprint covers the middle creative-language chain and synthetic fixtures. It does not connect untrusted drafts directly to the live queue. Hosted provider and product admission remains closed. No user-supplied field can set an entitlement, tenant, provider URL, executable, output path, billing limit, model key, worker image, retry policy or hardware selection. The trusted control plane must create and bind those values independently.

## 3. MSL constitution (normative proposal)

### 3.1 Canonical authorities

Use `musitu.blender.scene.v2` as the scene schema identifier, and `2.0.0` as its proposed first semantic version. Distinguish the user-editable scene, an untrusted creative intent record, the normalized compiler plan, an immutable asset manifest and a trusted job envelope. Never use a scene as a job authorization token. JSON Schema Draft 2020-12 is the published shape contract; keep a stdlib-only runtime validation path for pinned Blender if feasible, or approve and pin a single schema dependency and parity-test it. Avoid two divergent validators by sharing generated constants/fixtures, and perform identical semantic tests on both sides.

Structural validation alone is insufficient: check IDs, references, graph acyclicity, types of referenced nodes, units, bounds, resource estimates, allowed operations, timelines and asset rights. Provider JSON modes are only convenience. For MIX, expose a bounded projection of the contract; the full runtime schema is canonical. Reject unknown or unsupported features, not silently ignore them.

### 3.2 Types, numbers and canonicalization

- JSON UTF-8 only; no BOM, duplicate keys, NaN, infinity, recursive schemas from user input or external `$ref`; enforce byte cap before parse and nesting depth during safe parsing; reject oversized integers and non-finite results at every arithmetic stage.
- Restrict identifiers to `[A-Za-z][A-Za-z0-9_-]{0,47}`; unique within the document's global ID namespace, not just a collection. All references are typed IDs. Never use IDs directly as filesystem paths.
- Strict `additionalProperties: false` (or carefully applied `unevaluatedProperties: false`) on every executable record. Discriminated union by `op` with exact versioned parameters. No executable text, Python, arbitrary drivers, scripts, expressions, plugin names, node class names, URLs or filesystem paths in execution data.
- Integers are not booleans. Finite bounded numbers only; apply normalizations once. Define canonical serialization using a named implementation and version; for initial Python-only implementation, existing sorted-key compact UTF-8 JSON is acceptable with explicit numeric normalization, negative-zero normalization and no cross-language digest claim. Cross-language phase adopts RFC 8785 JCS or another fully tested canonical representation. Hash actual bytes used for execution and record schema/compiler versions.
- Stable IDs do not depend on user display labels; deletion cannot implicitly rebind references. Identity and revision are server-issued, never trusted just because MIX emits them.

### 3.3 Coordinate, time, color and camera conventions

- Scene space: right-handed, +Z up, meters, +X right and +Y forward for object local conventions where applicable. Blender camera looks along local -Z with +Y up; compiler explicitly maps. glTF export converts conventions using its native exporter; USD adapter writes axis/units metadata and verifies round-trip. No double axis conversion.
- Transform order T·R·S in column-vector convention. Parent-relative translation in meters, quaternion `[x,y,z,w]`, normalized nonzero; canonical quaternion sign; strictly positive scale in first slice. Reject shear, negative/zero scales and ambiguous Euler orders in the initial profile. Convert quaternion to Blender's `(w,x,y,z)` explicitly. Preserve V1 Euler animation through a dedicated legacy operation or faithfully migrate with tolerance tests, never approximate silently.
- Timeline: integer ticks with rational FPS (`num/den`); zero-based half-open intervals `[start,end)`. Map tick t to Blender frame `t+1`; exclusive end maps to last included frame `end`. Rates and durations bounded by policy. Keyframe times strictly increasing; explicit STEP/LINEAR interpolation in first slice. No arbitrary F-curve expressions, modifiers or drivers. Quaternion interpolation policy is explicit and conformance-tested; initial transform animation limited to translation and scale if quaternion interpolation not ready.
- Color: declare scene-linear RGB, base color in [0,1], nonnegative bounded emission, explicit texture color space (sRGB base color, non-color roughness/normal/etc.). Preserve the pinned OCIO configuration hash. UI swatches convert separately. No claim that native Principled is exact OpenPBR or spectral rendering.
- Camera lens mm, near/far clipping meters, target point or quaternion (mutually exclusive), perspective or orthographic type, optional bounded aperture later. Reject coincident target/location and degenerate up vectors. Directional/point/area light units explicitly documented per operation, not treated as identical.

### 3.4 Identity, layering and persistence

Use immutable base revisions, content-addressed modules and stable object IDs. Initially a single project scene with a parent DAG (no multiple parent ambiguity for transform hierarchy). Later modules may provide variants and reusable referenced subscenes. Asset resolution is server-side and tenant-scoped. A patch includes `base_revision_digest`, expected object versions and a closed allowlist of typed edits; apply atomically, validate full result, show affected entities and require approval. Optimistic concurrency rejects stale edits. Retain revision history for undo, erasure and recovery according to policy. Cache keys include tenant, scene digest, operation version, asset digest, compiler build, seed and renderer configuration; never use cross-tenant shared private cache.

### 3.5 Operation contract

Each registered operation defines a stable ID/version, parameter schema, required capability, static expansion upper bound, estimate algorithm, trusted compiler handler, deterministic seed policy, supported output profiles, failure codes, fixtures, provenance/license and security notes. Unknown or disabled operations are rejected. No dynamic import or model-generated operation registration. A new extension is a reviewed code release, not a string that becomes a function call. All generated entities have derived stable IDs (parent ID + version + deterministic index); handle collision explicitly. Randomness uses isolated seed streams from scene seed plus stable operation ID, with pinned algorithm/version, never Python process-randomized `hash()`.

### 3.6 Profile-based complexity caps

Do not lift V1 limits globally. A trusted policy chooses the profile and overrides only downward. The model may request creative quality but never select the actual policy. Initial proposed local test profile (not measured capacity or permission): input 64 KiB; nesting 16; 64 source nodes; 16 materials; 2 cameras; 6 lights; 128 evaluated instances; 100,000 conservatively estimated triangles; 2 shots; 64 keys per track / 256 total; 24 output frames max; 320×200; 8 Cycles samples max; 2 CPU threads; 180 s wall-clock; 64 MiB total output quota; 2 GiB memory cap if feasible and verified, otherwise block or use a separately approved measured cap. No imports, simulations, arbitrary node graphs, asset downloads, audio inference or network in initial executable profile. Caps are cumulative, not per-object, including instances, subdivision, evaluated geometry, texture pixels, frame count, output passes, temporary files and all attempts. Add a smaller compile-only fixture where 8 rendered frames are enough for motion. Use checked/saturating arithmetic to reject amplification before allocating. For real jobs, independently measured provider budget and external isolation remain mandatory.

## 4. Domain roadmap: cover the full creative vocabulary without pretending all operations exist

| Domain | V2.0 foundation | Expansion / future profile |
|---|---|---|
| Project | Identity, version, seed, units | Shared production revisions, collaboration |
| Creative intent | Separate descriptive metadata | Semantic world rules, style constraints and story beats |
| World | Root scene, background, hierarchy | Persistent modular worlds, variants, procedural districts |
| Asset registry | Empty/trusted local fixture IDs only | Content-addressed CC0/private licensed asset ingestion |
| Geometry | Box, cylinder, sphere, plane, torus, bounded grid instances | Curves, booleans, bevels, mesh assets, Geometry Nodes templates |
| Materials | Principled base color/metallic/roughness/emission | Noise and texture graphs, transmission, SSS, layering, MaterialX subset |
| Characters | Explicit unsupported | Rigify, validated skeletons, skinning, facial morphs, identity |
| Environment | Solid background / bounded world color | HDRI, skies, terrain, weather, ocean, volumetrics |
| Animation | Translation/scale keys, optional qualified rotation | IK/FK, NLA, shape keys, paths, action reuse |
| Physics | Unsupported | Rigid body, cloth, fluid, particles, smoke, collision and caches |
| Constraints | Parent transforms, camera look-at | Typed constraints, IK, dependency graphs |
| Events | Unsupported | Typed, finite event timeline; no code hooks |
| Lighting | Point, area, optional sun if qualified | HDR environment, physically informed rigs, atmospheric lighting |
| Cameras | Perspective/ortho and target | Dolly/crane/orbit, focal length tracks, depth of field, lens effects |
| Shots | Half-open ranges, camera IDs, hard cuts | Multiple layers, shot continuity and transitions |
| Timeline | Rational FPS, bounded interval | OTIO adapter, timecode, edit decisions, retiming |
| Audio | Unsupported in execution profile | Licensed tracks, voice/music approvals, time sync and mixing |
| Compositing | Default renderer only | Approved compositor templates, render passes, grading |
| Output | BLEND, GLB, PNG and optional verified MP4 preview | EXR, USD, OTIO, stems, passes, editing packages |
| Quality | Structural and deterministic artifact checks | Geometric, visual, temporal and semantic evaluation; bounded repair |

Reserved future fields do not mean executable capabilities. Reject them in executable documents until registered. Maintain a capability manifest so MIX cannot request unsupported features. Native Blender operations alone do not guarantee correct behavior in MUSITU: every capability needs a separate test fixture.

## 5. Proposed first executable document

This is an illustrative contract candidate, not an implemented schema or runnable job. The two-hour engineer should turn this into a machine-checked fixture, or document deliberate differences. Job/tenant/authorization, output paths and actual hardware are intentionally absent. The same scene can be compiled without inference.

```json
{
  "schema": "musitu.blender.scene.v2",
  "version": "2.0.0",
  "scene_id": "orbit_reveal",
  "seed": 2099,
  "fps": {"num": 24, "den": 1},
  "end_tick": 8,
  "materials": [
    {"id": "alloy", "op": "principled.v1", "base_color": [0.04, 0.08, 0.12], "metallic": 0.8, "roughness": 0.3, "emission_color": [0, 0, 0], "emission_strength": 0},
    {"id": "glow", "op": "principled.v1", "base_color": [0.04, 0.4, 0.6], "metallic": 0, "roughness": 0.4, "emission_color": [0.01, 0.4, 0.8], "emission_strength": 2}
  ],
  "nodes": [
    {"id": "root", "op": "group.v1", "parent": null, "translation_m": [0,0,0], "rotation_xyzw": [0,0,0,1], "scale": [1,1,1]},
    {"id": "tower", "op": "box.v1", "parent": "root", "translation_m": [0,0,1], "rotation_xyzw": [0,0,0,1], "scale": [1,1,1], "dimensions_m": [1,1,2], "material": "alloy"},
    {"id": "district", "op": "grid_instances.v1", "parent": "root", "translation_m": [-3,-3,0], "rotation_xyzw": [0,0,0,1], "scale": [1,1,1], "prototype": "tower", "count_x": 3, "count_y": 3, "spacing_m": [3,3]},
    {"id": "ring", "op": "torus.v1", "parent": "root", "translation_m": [0,0,3], "rotation_xyzw": [0,0,0,1], "scale": [1,1,1], "major_radius_m": 1.8, "minor_radius_m": 0.12, "material": "glow"}
  ],
  "lights": [
    {"id": "key", "op": "area.v1", "location_m": [4,-5,8], "target_m": [0,0,1], "power_w": 900, "size_m": 4, "color": [0.7,0.85,1]}
  ],
  "cameras": [
    {"id": "camera_a", "op": "perspective.v1", "location_m": [8,-10,6], "target_m": [0,0,1], "lens_mm": 35}
  ],
  "tracks": [
    {"target": "ring", "property": "translation_m", "interpolation": "LINEAR", "keys": [{"tick":0,"value":[0,0,3]},{"tick":7,"value":[0,0,3.2]}]}
  ],
  "shots": [{"id":"reveal", "camera":"camera_a", "start_tick":0, "end_tick":8}],
  "output_requests": ["blend", "glb", "preview_png", "preview_mp4"]
}
```

Define prototype semantics explicitly: the prototype is a visible source entity in this example; the grid emits nine additional instances with derived IDs. No instance may instance a grid, group or itself in the first slice. Reuse a mesh datablock where possible; verification checks intended entities and references, not one mesh per scene node. Avoid nonuniform scale plus rotation ambiguities; expansion depends on evaluated transforms and must be validated. If GLB exporter duplicates instanced mesh data, enforce post-export bounds and describe any loss. BLEND remains editable native authority; the MSL plus assets remains semantic revision authority; GLB is a delivery representation. MP4 is derived preview, not a substitute for source files.

## 6. Open infrastructure research and adoption register

**Research date:** 2026-12-04. Sources below are upstream official documentation, licenses or project repositories checked in this turn; some current docs refer to newer versions than the existing Blender pin. These are candidates, not installed or integration-tested dependencies. Before incorporation pin exact release/commit, archive SHA-256, provenance, transitive licenses, binary ABI, OS/Python compatibility, offline operation, known vulnerabilities and acceptance fixtures. Retain notices and source obligations. Do not treat free/open source software as free compute or free hosted services.

| ID / resource | Reuse decision | License / compatibility / gotcha | Source |
|---|---|---|---|
| R01 Blender + bpy + Cycles | **Now:** reuse exact existing runner family, native meshes, Principled shader, camera, lights, keyframes and exporter. | GPL; distributed scripts using bpy have GPL obligations per upstream guidance. Separate product IR/control plane from worker, review actual distribution obligations; process separation alone is not a legal determination. Pin existing 4.5.14, do not upgrade during sprint. | https://docs.blender.org/api/main/info_tips_and_tricks.html ; https://www.blender.org/about/license/ ; https://www.blender.org/support/faq/ |
| R02 Blender Geometry Nodes | **Now:** native linked data/instancing is quickest; bounded reviewed node-group templates next. | Instancing can reduce repeated mesh data; realizing instances can multiply evaluated geometry. No arbitrary graph or runtime scripts. Pin and test native version. | https://docs.blender.org/manual/en/latest/modeling/geometry_nodes/instances.html ; https://docs.blender.org/manual/en/5.4/modeling/geometry_nodes/instances/realize_instances.html |
| R03 JSON Schema | **Now:** formal closed IR plus semantic validator. | Draft 2020-12, not a quota or semantic validator. Avoid remote schema retrieval. Use installed local validator or stdlib with parity fixtures. | https://json-schema.org/draft/2020-12 ; https://json-schema.org/draft/2020-12/json-schema-validation |
| R04 Khronos glTF and glTF-Validator | **Now if present:** validate delivery GLB, use native exporter; basic independent checks always. | Runtime asset interchange, not a full cinematic source. Blender documentation notes other animated properties (e.g. light, material, physics) may be omitted. Pin validator executable/package and license; no private asset upload to web validator. | https://github.com/KhronosGroup/glTF ; https://github.com/KhronosGroup/glTF-Validator ; https://docs.blender.org/manual/en/latest/addons/scene_gltf2.html |
| R05 FFmpeg / ffprobe | **Now if present:** encode local image sequence and verify frames/duration. | LGPL base, optional GPL components; inspect actual build, codec availability, redistribution and patents separately. No shell, no remote URL protocols, bounded frames and disk. | https://ffmpeg.org/legal.html |
| R06 Poly Haven | **Next:** manually curate small CC0 models, textures, HDRIs with asset manifests. | Asset license CC0; API separate terms. Current API page dated July 18 2026 says commercial use free with source visibility request. No scraping; verify actual API terms and rate/usage rules before automation. Asset previews/website content not automatically CC0. | https://polyhaven.com/license ; https://polyhaven.com/our-api |
| R07 ambientCG | **Next:** small 1K/2K PBR maps and assets for physical realism. | CC0 asset license; check API terms separately; hash and validate maps, pixel limits and color spaces. | https://docs.ambientcg.com/license/ |
| R08 Infinigen | **Later:** evaluate a bounded generator or pre-generated licensed assets, not entire installation. | Upstream BSD-3-Clause; third-party assets and dependencies separately licensed. Blender/compute and installation constraints; natural worlds and scene generators are not a guaranteed cinematic city pipeline. | https://infinigen.cs.princeton.edu/docs/ ; https://github.com/princeton-vl/infinigen ; https://infinigen.cs.princeton.edu/docs/latest/ConfiguringInfinigen.html |
| R09 BlenderProc | **Later/reference:** procedural scene and render design; optional isolated adapter. | GPL-3.0, separate CLI execution environment and dependency costs. Computer-vision-oriented pipeline, not a film studio. Avoid wholesale migration. | https://github.com/DLR-RM/BlenderProc ; https://dlr-rm.github.io/BlenderProc/index.html |
| R10 OpenUSD | **Later:** scene layers, references, variants, payloads, instancing and interchange; MSL is compact intent IR. | Blender import/export is a subset and version-dependent. USD external paths/resolvers/plugins are security risks; use private allowlisted resolver and no network. License varies by release; current upstream dev LICENSE uses Tomorrow Open Source Technology License 1.0 wording. Review exact pinned license rather than assuming ordinary Apache-2.0. | https://openusd.org/release/intro.html ; https://github.com/PixarAnimationStudios/OpenUSD/blob/dev/LICENSE.txt ; https://docs.blender.org/manual/en/dev/files/import_export/usd.html |
| R11 MaterialX / OpenPBR | **Later:** map a bounded material subset into Principled and supported interchange. | MaterialX is open material exchange, not identical renderer behavior. Blender upstream tracker records incomplete/native support in development; no claim of complete 4.5 support. Pin license and conformance-test mapping and loss reports. | https://github.com/AcademySoftwareFoundation/MaterialX ; https://materialx.org/ThirdPartySupport ; https://projects.blender.org/blender/blender/issues/156437 |
| R12 Rigify | **Later:** generate standard rig from approved metarig; reuse armature/action tools. | Version-specific Blender extension; qualify GPL license and selected version. Rig generation does not solve skinning, photoreal faces or motion capture. | https://docs.blender.org/manual/en/latest/addons/rigify/index.html ; https://extensions.blender.org/add-ons/rigify/versions/ |
| R13 MakeHuman / MPFB | **Later:** validated CC0 core human assets with skeletal/morph mapping. | MakeHuman code AGPL; MPFB code GPL; core assets CC0; verify non-core/community assets per item and privacy/likeness. Prefer approved offline asset export. Do not ingest executable plugins. | https://www.makehumancommunity.org/about/license.html ; https://github.com/makehumancommunity/makehuman/blob/master/LICENSE.md |
| R14 Sapling Tree Gen | **Later:** bounded reusable trees and shrubs, wind animation. | GPL-3.0-or-later. New v1 requires Blender 5.2+ per upstream history, so not immediately compatible with 4.5.14; choose verified older version or defer. | https://projects.blender.org/extensions/add_curve_sapling ; https://extensions.blender.org/add-ons/sapling-tree-gen/versions/ |
| R15 OpenTimelineIO | **Later:** editorial timeline representation and adapter, not renderer. | Apache license indicated in upstream package metadata; verify pinned release and adapters individually. Preserve OTIO references as asset IDs; resolve privately. | https://opentimelineio.readthedocs.io/en/latest/ ; https://github.com/AcademySoftwareFoundation/OpenTimelineIO |
| R16 OpenColorIO | **Later or native built-in:** pinned color config, transformations and grading. | BSD-3-Clause; config/LUT provenance; do not install second color pipeline blindly; first use renderer's existing configuration and hash. | https://github.com/AcademySoftwareFoundation/OpenColorIO |
| R17 OpenEXR + OpenImageIO | **Later:** high dynamic range, passes and image inspection. | OIIO original code Apache-2.0; dependencies and image codecs separate. Use native Blender EXR first if available, pixel and decompression caps. | https://github.com/AcademySoftwareFoundation/OpenImageIO ; https://openexr.com/ |
| R18 meshoptimizer / gltfpack | **Later:** simplify and compress delivery meshes. | MIT; compressed glTF extensions need client decoder support. Preserve editable source and compare quality/bounds before using optimization. | https://github.com/zeux/meshoptimizer ; https://github.com/zeux/meshoptimizer/blob/master/gltf/README.md |
| R19 OpenVDB | **Later:** sparse volumetric caches for fog/smoke. | Pin release license and ABI; use Blender's existing support before adding a separate library; sandbox parsing and enforce voxel caps. | https://github.com/AcademySoftwareFoundation/openvdb |
| R20 OpenSubdiv | **Later/native:** subdivision surfaces; prefer existing Blender modifiers. | Upstream open-source subdivision implementation; verify pinned license; subdivision can exponentially expand geometry, estimate first. | https://github.com/PixarAnimationStudios/OpenSubdiv |

**Do not add in the two-hour critical path:** Infinigen full install, BlenderProc runtime, new physics engine, new USD/Hydra renderer, third-party model downloads, whole asset catalogs, external render services, new cloud control plane, ComfyUI or large local AI model stack. Those choices add environment setup, GPU assumptions, governance and integration costs. Review additional libraries only against a specific capability gap. Favor existing native tools over parallel engines.

## 7. Asset infrastructure and real creative leverage

Asset ingestion is an independent trusted stage. No direct remote URLs or asset file paths in MSL. A curator records `asset_id`, `content_sha256`, source URL, author/provider, license ID/text digest, download time, file format, byte size, dimensions, triangle count, dependencies, approved rights, tenant ownership and sanitizer version. Ingest into quarantine, inspect magic bytes and bounded archive expansion, reject path traversal, symlinks, nested archives, external URI references, executable files and unsupported extensions. For GLB validate every buffer view/accessor and image dimensions; enforce limits before deserialization and on evaluated geometry. Resolve only by digest from trusted private storage; no network or credentials in renderer. Never ingest an entire untrusted `.blend` as a default; prefer sanitized mesh/material data with no executable drivers or scripts.

Initial content kit: procedural sci-fi alloy, ceramic, glass-like surface (only once transmission implemented), emissive accents, grounded metal/concrete PBR maps, one indoor HDRI and one outdoor HDRI, a small licensed prop library, reusable native node-group templates. The first sprint uses synthetic procedural fixtures and no downloads. In subsequent stage, manually ingest a small CC0 kit with license receipts; this gives instant realism without new image generation quotas. Respect site access terms even when underlying assets are CC0.

Future content packs: industrial product visualization, architecture/interior, city infrastructure, natural terrain/vegetation, characters, celestial phenomena and VFX. Every pack has an operation manifest and benchmark, not arbitrary user-installed code. For world generation, reusable seed-driven prototypes, grid/scatter instances, modular districts and shot-aware LOD are more valuable immediately than trying to generate millions of unique meshes.

## 8. Compiler and runtime design

### 8.1 Proposed additive files (relative to actual `musitu_studio/`)

```
studio/msl_v2/
  __init__.py
  scene.schema.json              # published Draft 2020-12 grammar
  parse.py                       # strict byte/duplicate/depth/numeric checks
  semantic.py                    # typed references, graph, time, bounds
  registry.py                    # trusted operations and profile manifests
  estimate.py                    # cumulative checked upper bounds
  normalize.py                   # canonical input bytes, deterministic seeds
  compile_plan.py                # pure Python IR -> typed plan, no bpy
  legacy_v1.py                   # explicit compatibility adapter / rejection
  execute_v2.py                  # trusted bpy-only compiler handler
  verify_v2.py                   # independent artifact verification
  capabilities.json              # actual supported ops, not aspirational list
  fixtures/                      # synthetic good and adversarial cases
  tests/                         # deterministic unit, regression, compiler tests
  README.md                      # offline commands, blockers, no deployment
```

Reuse existing directory conventions if they differ; record exact changed paths in manifest. A pure compiler plan contains normalized operations and expected topology/animation bounds, not generated code. Trusted handlers map opcodes through a fixed function table. Import `bpy` only in trusted executor after validation. Execute in deterministic dependency order, not arbitrary input order. For linked instances, explicitly use shared mesh data and independent transform nodes. Generate material definitions once. Parent transforms first; then lights/cameras and keys; then shot range; then exports. No model text passes to `exec`, `eval`, shell, `bpy.ops.script` or dynamic attribute traversal. Avoid general JSON Patch path operations in initial slice; use explicit supported typed changes.

### 8.2 Worker invocation and isolation

Preserve existing V1 CLI and artifacts. V2 runner is separate until a reviewed version dispatcher exists; do not alter production routes, provider adapters or C11 ledger during foundation sprint. Any actual worker execution requires a pinned binary, external rootless sandbox, no network, read-only code/assets, writable temp-only volume, no credentials, cgroup CPU/RAM/PID/disk controls and process-group kill. The existing worker's supplementary rlimits alone are insufficient. On approved local host, fixed command structure uses `--background --factory-startup --disable-autoexec --threads 2 --python-exit-code 1 --python <trusted-executor>` with fixed server-owned paths and explicit arguments. Verify options against pinned 4.5.14 before use. No untrusted driver execution, addon enablement or shell. A timed-out or killed job is not verified complete. No automatic retry after ambiguous provider dispatch; reconciliation first.

### 8.3 MIX interface

MIX produces `SceneProposalV2` or bounded typed fragments tied to a base revision. A Studio capability manifest enumerates enabled operations, fields, count limits and examples. Split large creative jobs into scene entities, materials and shot proposals if needed, but merge with reference validation and approval before admission. Provider structured-output schema may be a subset; reject extras in local contract. Free quota ledger and provider pricing gate remain in MIX, not the scene compiler. No extra model call just to choose model; deterministic routing. Semantic QA uses deterministic metrics first; vision/audio evaluation only after independent free eligibility and safe data classification. For this sprint, simulate MIX with hand-authored synthetic JSON only. No inference calls.

### 8.4 Output verification and storage

For V2 outputs, verify expected exact filenames by profile; file sizes, digest, magic, structure and no unexpected files. BLEND: genuine pinned Blender receipt and reopen in sandbox with auto-execution disabled, verify IDs/scene camera/keys and report actual evaluated counts. GLB: inspect header and JSON chunk/buffers/accessors, forbid external URI, validate declared IDs/counts/references/animations and run Khronos validator if already qualified. PNG: signature, IHDR dimensions, full decode within pixel cap and nonempty content; deterministic fixture check for nonuniform image. MP4: only if explicitly in profile; encode a finite numbered PNG sequence with fixed arguments; `ffprobe` checks stream count, dimensions, frame count, rational FPS, duration tolerance, codec and no unexpected tracks. Record optional output as disabled if binary/build or test is unavailable; never fake file. Verify exact bytes from private store after upload later. Artifact receipt includes source revision digest, compiled plan digest, compiler/runtime/build/config hashes, policy profile, approved device (local CPU only in this sprint), times, evaluated counts, artifact sizes/digests and verification results. Independent verifier must not trust renderer's claimed success alone; use explicit failure checks, not `assert` susceptible to `python -O`.

Bitwise render reproducibility across Blender versions/devices is not promised. Require deterministic normalized plan and structural scene properties; compare rendered images on the same pinned runtime with measured tolerance. Store renderer config and seed. Do not require byte-identical `.blend` files where runtime metadata changes.

## 9. Quantitative complexity and admission strategy

Use a vector bound, not a single creative score. Example components: source records, resolved assets, geometry unique/evaluated triangles, instance depth/count, texture decoded bytes, volume voxels, simulation steps, animation keys, render pixel-samples, requested frames, pass count, temporary and output bytes, CPU seconds, GPU seconds, RAM and retry budget. For grid instances, multiply verified prototype triangle upper bound by the instance count for conservative evaluated complexity; also track unique mesh count for likely memory benefits. For torus, e.g. fixed 32 major × 12 minor segments gives 768 triangles before modifiers. A simple conservative budget is `width * height * frames * samples * passes`; this is a workload indicator, not a billing guarantee or measured latency model. Prevent integer overflow and reject unbounded operations. Static preflight predicts; runtime limits enforce. Use measured per-profile estimates from local benchmarks before provider estimates. Store upper-bound evidence, do not set a fabricated dollar cost. Queue accepts only trusted zero-payable financial evidence and explicit authorization. Failing or uncertain verification never reserves extra credits or triggers paid fallback.

## 10. Two-hour engineering sprint (target 115 minutes; conditional, not a guarantee)

Run chronological bounded slices; parallelize only independent fixtures/documentation if actual engineering capacity exists. Do not claim simultaneous background agents. Do not attempt to close all gates or build advanced systems in this sprint.

| Minutes | Work | Observable exit criterion |
|---:|---|---|
| 0–10 | Recover latest engineering state, verify known archive lineage, isolate branch/worktree or local additive folder, inspect V1 tests and runtime availability. | Verified parent manifest; exact changed-path scope; no deployment triggers; record missing binary immediately. |
| 10–27 | Write formal 2.0 schema and strict parser; fail cases first. | Closed grammar, valid fixture parses; duplicate keys, NaN, oversized data and unknown keys rejected. |
| 27–45 | Semantic validation, dependency graph, typed refs, canonicalization, complexity profile, pure compiler plan. | Deterministic plan digest; cycles, missing IDs, amplification and invalid tracks rejected. |
| 45–68 | Native compiler handlers for basic geometry, group, linked grid instances, Principled material, lights, camera and linear translation animation. | Synthetic scene compiles to fixed operation plan; bpy integration tests where pinned isolated runtime exists. |
| 68–83 | Independent BLEND/GLB/PNG verifier; optional small preview sequence + FFmpeg/ffprobe. | Actual verified assets only if local runtime is available; otherwise explicit skipped runtime with pure tests passing. |
| 83–100 | V1 regression and compatibility tests; negative/security/resource fixtures; optimize obvious native reuse. | Existing tests unaffected, unsupported future operations fail closed, no provider calls. |
| 100–115 | Evidence manifest, source digest, test logs, capability manifest, known limitations, additive handoff. | Reopen package, verify hashes and exact contents, independent test reproduction instructions. |

At minute 10, if parent not verified, stop engineering on that lineage and work on isolated draft specification only. If Blender absent, no network/deployment shortcut: implement pure compiler and mocked handler contract tests clearly marked as such. If optional MP4 fails or CPU budget runs out, disable that capability and keep valid BLEND/GLB/PNG evidence (if produced). If legacy migration is ambiguous, keep V1 dispatcher intact and explicitly defer migration. Never weaken validation or skip failures to meet the clock. Do not introduce new package downloads unless dependency provenance and local environment authorization are established; full provider execution remains blocked.

### Two-hour acceptance matrix

| Check | Required evidence |
|---|---|
| Source lineage | Parent hashes; two C11 authorities retained; no unapproved branch changes |
| Shape and semantic grammar | Positive/negative test logs and fixture hashes |
| Deterministic plan | Same fixture, seed, version -> same normalized plan digest, stable IDs |
| Geometry | Native primitive/instance mapping test; actual mesh checks if runtime available |
| Materials, camera, lighting | Verified handler tests; actual native scene inspection if runtime available |
| Animation | Exact frame mapping, endpoints and interpolation checks |
| V1 regression | Existing V1 tests with unchanged contract and dispatcher |
| Resource cap | High instance multiplication, oversized keys, NaN, depth and count rejected before bpy |
| Security | Unknown operations, duplicate keys, malicious paths/URLs, external asset refs, code injection, cyclic graph rejected |
| Artifact integrity | Actual outputs, independent verification, tamper and missing-file negative tests; absent runtime marked SKIPPED, not PASS |
| Provider protection | Zero live inference, zero provider jobs, no billing writes; hosted paths remain disabled |
| Handoff | Manifest, exact test commands, source and fixture hashes, recovery instructions, known blockers |

Define levels: `DESIGN_ONLY`, `OFFLINE_CONTRACT_VERIFIED`, `LOCAL_NATIVE_RENDER_VERIFIED`, `HOSTED_QUALIFICATION_PENDING`, `RELEASE_APPROVED` (latter only via existing gates). Never equate contract tests with rendering qualification. Use honest stage labels. No fabricated tests or receipts.

## 11. Beyond sprint: complete roadmap by dependency rather than feature count

1. **Foundation (V2.0):** strict grammar, deterministic plan, primitive native operations, bounded local fixture. Keep existing V1.
2. **Asset-aware scene graph (V2.1):** vetted assets, transforms, hierarchies, content hashes, access control, private resolver, persistent revisions. Add glTF conformance fixture.
3. **Procedural production (V2.2):** reviewed Geometry Nodes templates; scatter, modular city kit, curves, bevels, instances, budgeted LOD. Consider selected Infinigen generator only after pin/test. No huge installs on render worker by default.
4. **Look development (V2.3):** bounded Principled textures/procedural maps, curated CC0 kit, HDRI, native color management; later subset MaterialX/OpenPBR mapping with documented loss.
5. **Cinematography (V2.4–V2.5):** lighting rigs, camera paths, keyframes, constraints, shot lists, continuity checks. Native Blender actions/NLA; future OTIO adapter for editorial.
6. **Cinematic delivery (V2.6):** frame sequences, independent encoder, private artifacts, render passes, preview and final profiles. Connect only through reconciled Gate 5/6 admission. Production V2 worker and renderer artifacts are versioned.
7. **Characters and physics (V2.7–V2.8):** rigged approved models, morph targets, actions, simulation cache bounds, collision verification, safe reset. No arbitrary scripts or unbounded simulations.
8. **Audio/post (V2.9):** approved local audio assets first; qualified Studio-only MIX speech/music endpoints if permitted; time-aligned tracks, deterministic audio levels and mixing; no paid calls or copyrighted inputs without rights. OpenEXR, OIIO, OCIO and FFmpeg as needed.
9. **Persistent production worlds (V2.10):** immutable revisions, typed patches, cached reusable components, shot dependency graph; USD composition adapter only after subset conformance and secure resolution.
10. **Quality loop (V2.11):** deterministic inspection, bounded patch proposals, re-approval of material changes, incremental recompile; only rerender shots proven affected. Avoid infinite correction.
11. **Independent benchmark and qualification (V2.12):** comparative suite, reproducibility, real authorized resource measurements, all existing gates. No automatic release.

## 12. World-leading ambition: falsifiable benchmarks

Define quality by repeatable creative results and independent review, not number of dependencies or maximum objects. Freeze prompts, asset rights, runtime version, scene seed, device, resource limits and quality goals. Compare with baseline V1 and later relevant alternative workflows at matched output conditions. Record failures and costs; do not cherry-pick.

| Benchmark | Scene / acceptance evidence |
|---|---|
| A: Product advertising | Reflective industrial product, physically plausible materials, clean edge geometry, camera/lighting changes retain identity |
| B: Character continuity | Same approved character across shots, rig pose/morph accuracy, no obvious clipping, identity checks |
| C: God Mode 2099 | Seeded city, linked high-rise prototypes, ring structures, controlled emissive materials and camera reveal; staged 1-frame then 8-frame then 12-second/288-frame benchmark after separate compute approval |
| D: Physical simulation | Known collision and simulation bounds, stable cache and continuity, no explosive resource growth |
| E: Narrative short | Multi-shot sequence, camera coverage, transitions, synchronized rights-cleared audio, complete editable sources and verified encoded artifact |
| F: Persistent-world edit | Change one material or character action; unchanged IDs and unrelated components preserved; no unnecessary recompilation |

Metrics: visual fidelity 20%, creative intent 20%, temporal consistency 15%, geometry/physics integrity 15%, editability/reproducibility 15%, efficiency 10%, audio/editorial 5% (proposed weights, adjust after review). Hard veto: security, rights, zero payable spending, private isolation and artifact integrity. For offline foundation use structural correctness, valid exports, motion verification and resource use; subjective cinematic comparison requires actual renders and reviewers. To claim world-best, define comparison set and independent evaluation and outperform it; no claim authorized now.

