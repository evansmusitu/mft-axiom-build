"""machine_assembly.v1 — an industrial machine on a skid frame.

From the left: a bank of vertical pistons (one prototype plus linked copies) under
a manifold pipe with coupling rings, then a gear train on a back plate, a flywheel
and a control cabinet with an emissive panel. Gear axes run along Y so the discs
face the viewer. Gears alternate between a large and a small size and stand a
tooth height apart (tooth tip to root), so gear bodies never interpenetrate.
Teeth are long thin boxes that cross the gear centre; each box makes two teeth,
so a gear costs one body plus a few bars. The small gears are only approximately
phase-matched to the large ones: this is a visual blockout, not a gear design.

The flywheel is a torus whose box is a filled square; its hub and spokes pass
through the hole and are therefore decoration (``cls='detail'``). Likewise the
manifold passes through its coupling rings. Torus rings stand in for pipe
elbows: the primitive set has no partial torus.
"""
from math import isqrt

from .core import closed_params, quaternion, require

OP = 'machine_assembly.v1'
ROLES = ('frame', 'metal', 'accent', 'light')
LAYER = 'structure'
PARAMS = {
    'gear_count': ('int', 2, 4),
    'piston_count': ('int', 2, 8),
    'piston_height_dm': ('int', 15, 35),   # barrel height in decimetres
    'layout': ('enum', ('inline', 'zigzag')),
    'guards': ('bool',),
}
PREVIEW_PALETTE = {
    'frame': dict(base_color=[0.15, 0.2, 0.32], metallic=0.4, roughness=0.55, emission_color=[0, 0, 0], emission_strength=0),
    'metal': dict(base_color=[0.62, 0.64, 0.68], metallic=0.9, roughness=0.35, emission_color=[0, 0, 0], emission_strength=0),
    'accent': dict(base_color=[0.9, 0.45, 0.05], metallic=0.3, roughness=0.45, emission_color=[0, 0, 0], emission_strength=0),
    'light': dict(base_color=[0.1, 0.5, 0.6], metallic=0.0, roughness=0.4, emission_color=[0.2, 0.9, 1], emission_strength=6),
}
SLAB_TOP = 500            # skid slab top: everything stands here
MARGIN = 600
DEPTH = 5200              # base slab depth (Y)
GEAR_T = 500              # gear thickness along its Y axis
TOOTH_H = 300             # tooth height beyond the root circle
TOOTH_W = 320
ROOT = (1200, 800)        # large and small gear root radii
BARS = (6, 4)             # tooth bars per gear: two teeth each
PITCH_PISTON = 1500
FLY_MAJOR, FLY_MINOR = 1500, 300
FLY_OUT = FLY_MAJOR + FLY_MINOR
Z_AXLE = SLAB_TOP + FLY_OUT + 100
PLATE_FRONT = DEPTH // 2 - MARGIN - 300   # front (-Y) face of the back plate
PISTON_Y = -300
CAB_W, CAB_D, CAB_H = 1600, 1200, 2600
DZ = {'inline': 0, 'zigzag': 1000}


def check(params):
    closed_params(params, PARAMS)
    return params


def _plan(params):
    """All X positions relative to the left skid edge, plus the skid length (integers)."""
    pistons = params['piston_count']
    gears = params['gear_count']
    dz = DZ[params['layout']]
    x = MARGIN
    piston_x = [x + PITCH_PISTON // 2 + i * PITCH_PISTON for i in range(pistons)]
    x += pistons * PITCH_PISTON
    riser_x = x + 200
    x += 400 + 300
    kinds = [k % 2 for k in range(gears)]       # 0 large, 1 small
    gear_x, gear_z = [], []
    cx = x + ROOT[0] + TOOTH_H
    for k, kind in enumerate(kinds):
        if k:
            d = ROOT[kinds[k - 1]] + ROOT[kind] + TOOTH_H
            step = isqrt(d * d - dz * dz) + 1
            require(step >= ROOT[kinds[k - 1]] + ROOT[kind], 'GENERATOR_PARAM_RANGE', 'gear train overlaps')
            cx += step
        gear_x.append(cx)
        gear_z.append(Z_AXLE + (dz if kind else 0))
    fly_x = gear_x[-1] + ROOT[kinds[-1]] + TOOTH_H + 100 + FLY_OUT
    plate_end = fly_x + FLY_OUT + 200
    cab_x = plate_end + 200 + CAB_W // 2
    length = -(-(cab_x + CAB_W // 2 + MARGIN) // 200) * 200
    top_needed = max(Z_AXLE + FLY_OUT, max(z + ROOT[k] + TOOTH_H for z, k in zip(gear_z, kinds))) + 200
    return {'length': length, 'piston_x': piston_x, 'riser_x': riser_x, 'kinds': kinds, 'gear_x': gear_x,
            'gear_z': gear_z, 'fly_x': fly_x, 'plate_start': MARGIN, 'plate_end': plate_end, 'cab_x': cab_x,
            'plate_top': top_needed}


def footprint_mm(params):
    return _plan(params)['length'], DEPTH


def generate(build, params):
    check(params)
    plan = _plan(params)
    length = plan['length']
    left = -length // 2
    bar = params['piston_height_dm'] * 100
    pistons = params['piston_count']
    n_gears = params['gear_count']
    pxs = [left + v for v in plan['piston_x']]

    # Skid frame: a slab on two beams.
    beam_y = DEPTH // 2 - 400
    build.box('base', (length, DEPTH, 300), (0, 0, 350), 'frame')
    build.box('plate', (plan['plate_end'] - plan['plate_start'], 300, plan['plate_top'] - SLAB_TOP),
              (left + (plan['plate_start'] + plan['plate_end']) // 2, DEPTH // 2 - MARGIN - 150,
               SLAB_TOP + (plan['plate_top'] - SLAB_TOP) // 2), 'frame')
    fly_x = left + plan['fly_x']
    cab_x = left + plan['cab_x']
    gear_xs = [left + v for v in plan['gear_x']]
    cab_front = -CAB_D // 2

    def gear_body(k):
        root = ROOT[plan['kinds'][k]]
        return build.cylinder('gear:%d/body' % k, (2 * root, 2 * root, GEAR_T),
                              (gear_xs[k], PLATE_FRONT - GEAR_T // 2, plan['gear_z'][k]), 'metal',
                              rotation=quaternion('x', 90))

    if build.lod == 'impostor':
        for k in range(n_gears):
            gear_body(k)
        build.torus('flywheel/rim', FLY_MAJOR, FLY_MINOR, (fly_x, PLATE_FRONT - FLY_MINOR, Z_AXLE), 'accent',
                    rotation=quaternion('x', 90))
        build.cylinder('piston', (900, 900, bar), (pxs[0], PISTON_Y, SLAB_TOP + bar // 2), 'metal')
        if pistons > 1:
            build.grid('piston/copies', 'piston', pistons - 1, 1, (PITCH_PISTON, 1000),
                       (pxs[1], PISTON_Y, SLAB_TOP + bar // 2))
        build.box('cabinet', (CAB_W, CAB_D, CAB_H), (cab_x, 0, SLAB_TOP + CAB_H // 2), 'frame')
        return {'gears': n_gears, 'teeth': 0, 'pistons': pistons}

    build.box('beam:a', (length - 400, 400, 200), (0, -beam_y, 100), 'frame')
    build.box('beam:b', (length - 400, 400, 200), (0, beam_y, 100), 'frame')
    for k in range(n_gears):
        gear_body(k)
    build.torus('flywheel/rim', FLY_MAJOR, FLY_MINOR, (fly_x, PLATE_FRONT - FLY_MINOR, Z_AXLE), 'accent',
                rotation=quaternion('x', 90))
    build.cylinder('piston', (900, 900, bar), (pxs[0], PISTON_Y, SLAB_TOP + bar // 2), 'metal')
    if pistons > 1:
        build.grid('piston/copies', 'piston', pistons - 1, 1, (PITCH_PISTON, 1000),
                   (pxs[1], PISTON_Y, SLAB_TOP + bar // 2))

    # Manifold over the piston heads, a riser to the skid and the control cabinet.
    manifold_z = SLAB_TOP + bar + 400
    riser_x = left + plan['riser_x']
    manifold_start = pxs[0] - 750
    manifold_len = (riser_x - 200) - manifold_start
    build.cylinder('manifold', (400, 400, manifold_len), ((manifold_start + riser_x - 200) // 2, PISTON_Y, manifold_z),
                   'metal', rotation=quaternion('y', 90))
    riser_top = manifold_z + 200
    build.cylinder('riser', (400, 400, riser_top - SLAB_TOP), (riser_x, PISTON_Y, SLAB_TOP + (riser_top - SLAB_TOP) // 2),
                   'metal')
    build.box('cabinet', (CAB_W, CAB_D, CAB_H), (cab_x, 0, SLAB_TOP + CAB_H // 2), 'frame')
    build.box('cabinet/panel', (1100, 60, 700), (cab_x, cab_front - 30, SLAB_TOP + 1700), 'light')

    if not build.detail():
        return {'gears': n_gears, 'teeth': 0, 'pistons': pistons}

    # Teeth: crossing bars, class detail (they overlap their gear and each other on purpose).
    teeth = 0
    for k in range(n_gears):
        kind = plan['kinds'][k]
        bars = BARS[kind]
        step = 180 // bars
        phase = 0 if kind == 0 else 20
        out = ROOT[kind] + TOOTH_H
        for b in range(bars):
            build.box('gear:%d/tooth:%d' % (k, b), (2 * out, GEAR_T, TOOTH_W),
                      (gear_xs[k], PLATE_FRONT - GEAR_T // 2, plan['gear_z'][k]), 'metal',
                      rotation=quaternion('y', phase + b * step), cls='detail')
        teeth += 2 * bars
    # Flywheel hub and three spoke bars pass through the torus hole: decoration.
    fy = PLATE_FRONT - FLY_MINOR
    build.cylinder('flywheel/hub', (700, 700, 2 * FLY_MINOR), (fly_x, fy, Z_AXLE), 'metal',
                   rotation=quaternion('x', 90), cls='detail')
    for b in range(3):
        build.box('flywheel/spoke:%d' % b, (2 * FLY_MAJOR, 200, 220), (fly_x, fy, Z_AXLE), 'metal',
                  rotation=quaternion('y', 60 * b), cls='detail')
    # Piston head caps and coupling rings round the manifold.
    cap_z = SLAB_TOP + bar + 100
    build.cylinder('piston/cap', (1100, 1100, 200), (pxs[0], PISTON_Y, cap_z), 'accent')
    if pistons > 1:
        build.grid('piston/cap/copies', 'piston/cap', pistons - 1, 1, (PITCH_PISTON, 1000), (pxs[1], PISTON_Y, cap_z))
    # One coupling ring between each pair of neighbouring pistons; the manifold passes through it.
    ring_x = pxs[0] + PITCH_PISTON // 2
    build.torus('ring', 330, 110, (ring_x, PISTON_Y, manifold_z), 'accent', rotation=quaternion('y', 90), cls='detail')
    if pistons > 2:
        build.grid('ring/copies', 'ring', pistons - 2, 1, (PITCH_PISTON, 1000), (ring_x + PITCH_PISTON, PISTON_Y, manifold_z))
    build.cylinder('cabinet/beacon', (300, 300, 400), (cab_x, 0, SLAB_TOP + CAB_H + 200), 'light')
    if params['guards']:
        fence_y = -DEPTH // 2 + 1000
        fence_h = 1500
        post_x0 = pxs[0] - PITCH_PISTON // 2
        build.cylinder('guard/post', (120, 120, fence_h), (post_x0, fence_y, SLAB_TOP + fence_h // 2), 'accent')
        build.grid('guard/post/copies', 'guard/post', pistons, 1, (PITCH_PISTON, 1000),
                   (post_x0 + PITCH_PISTON, fence_y, SLAB_TOP + fence_h // 2))
        span = pistons * PITCH_PISTON
        for name, z in (('top', SLAB_TOP + fence_h - 40), ('mid', SLAB_TOP + fence_h // 2)):
            build.box('guard/rail:' + name, (span, 80, 80), (post_x0 + span // 2, fence_y, z), 'accent', cls='detail')
    return {'gears': n_gears, 'teeth': teeth, 'pistons': pistons}
