# Studio procedural generators — authoring contract (NOT RELEASE)

A generator is fixed, reviewed source that expands a closed parameter object
into nodes of the **existing** `musitu.blender.scene.v2` grammar. There are no
new opcodes, no generated code and no runtime registration. The canonical MSL
compiler validates every result; a generator can never authorize execution.

## Module interface (one generator per module, listed in `__init__._NAMES`)

```python
OP = 'thing_name.v1'                 # unique id, lower snake case + '.v1'
ROLES = ('structure', 'light')       # material roles; the request binds one material asset per role
LAYER = 'structure'                  # one of terrain, water, ground, structure, air, orbit
PARAMS = {'count': ('int', 1, 8), 'style': ('enum', ('a', 'b')), 'lit': ('bool',)}   # closed, all required
def check(params): ...               # closed_params(params, PARAMS) + cross-field rules; returns params
def footprint_mm(params): ...        # (width_x, depth_y) in mm at scale 1, centred on the instance origin
def generate(build, params): ...     # emit through the Builder; return a small stats dict
STAGE_FLOOR = True                   # optional: False for subjects that float (space)
PREVIEW_PALETTE = {...}              # optional: role -> principled.v1 fields for previews only
```

## Builder (`core.Builder`) — the only way to emit

`group`, `box`, `cylinder`, `sphere`, `plane`, `torus`, `grid`. Positions are
parent-relative **integer millimetres**; sizes are integer millimetres;
rotations come from `core.quaternion(axis, degrees)` (multiples of 5 degrees)
and `core.multiply`. `build.stream(*path)` gives the only allowed randomness.
`build.lod` is `impostor`, `proxy` or `detail`; `build.detail()` is a shortcut.
Every part has a class: `solid` (collides), `surface` (things rest on it) or
`detail` (decoration that intentionally overlaps its host).

## Hard rules (the contract tests enforce most of them)

1. Same request, same nodes. No `random`, `time`, `hash()`, float formatting or
   transcendental math in emitted numbers. Use integers and `//`.
2. A node id is the hash of the instance id and a **stable role path**. Changing
   the seed, origin, yaw or scale must not rename a role that still exists.
3. Lower levels of detail cost no more than higher ones; `impostor` is strictly
   cheaper in instances than `detail`; proxy roles are a subset of detail roles.
4. Solid parts of one instance never interpenetrate at `proxy` or `detail`
   (touching faces are fine). Decoration that must overlap uses `cls='detail'`.
5. Solid bounds stay inside `footprint_mm` for every yaw and scale.
6. Stay inside the MSL limits for one scene shared with a stage: 64 nodes, 128
   evaluated instances, 100 000 estimated triangles (box 12, cylinder 128,
   sphere 1024, plane 2, torus 768), dimensions up to 100 m (use
   `core.tall` plus a node scale up to 10), translations within 1000 m, grid
   spacing up to 100 m, torus minor radius below major radius.
7. Linked copies take the prototype's local rotation, scale and mesh, not its
   translation, and the prototype stays visible. Use `core.lattice_cover` so
   that no copy coincides with the prototype or with another copy.
8. Group and grid nodes need uniform scale. Only primitives may be animated,
   and this framework does not emit tracks.
9. Fail closed with `GeneratorRejected` and a stable code; never clamp silently.

## Tests

Subclass `tests/generator_contract.GeneratorContract` with `OP`, `CASES`
(valid parameter objects including the extremes) and `BAD` (objects that must
be rejected), then add generator-specific structural assertions.

## Honest scope

These are structural blockout assets built from five primitives and linked
instancing. Visual quality claims need genuine renders and review; counts in a
review are compiler estimates until a native run verifies them
(`studio/msl_native`). Nothing here is commercially approved.
