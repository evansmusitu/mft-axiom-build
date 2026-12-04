"""water_body.v1 — a reusable water feature: river, lake, coast or harbour.

Every kind stands on one full-footprint ``bed`` slab. The water is a flat ``surface``
plane whose level is ``bed top + depth_steps * 600 mm``; banks, quays, stones and
boats are ``solid`` volumes that rest on the bed slab and never overlap each other.
The water level is strictly above the bed top and strictly below the top of every
bank, so the plane can never be exposed or float above dry land.

* ``river``   straight reaches that shift sideways (a meander), a bank pair per
              reach, optional weirs / waterfall steps (``structures``: the water
              drops one step at each, with a vertical water sheet and foam at the
              foot) and a row of stepping stones (``props``).
* ``lake``    a basin with a three-tier stepped shoreline, an optional island
              (``props`` = size, 0 = none) and an optional jetty (``structures`` =
              extra length in segments, 0 = none).
* ``coast``   open sea against a stepped beach or a cliff (``edge``), rows of wave
              crests whose spacing closes up towards the shore, an optional
              breakwater arm (``structures`` segments) and buoys (``props``).
* ``harbour`` a quay wall with mooring posts, two moles, piers (``structures``)
              and moored boat blockouts (``props``).

The surface state (``calm`` / ``choppy`` / ``storm``) changes the number and the
height of the wave crests (detail level only). Crests are half-sunk cylinders
laid on the water; foam lines, crests, stones, posts and buoys are linked grid
instances. The seed moves the meander, the weirs, the ford, the island and the
mirroring of the breakwater and the boats; it never renames a role.

Structural blockout only: boxes, cylinders, spheres and planes; it is not a
hydrodynamic model.
"""
from .core import closed_params, quaternion, require

OP = 'water_body.v1'
ROLES = ('water', 'foam', 'bank', 'bed', 'sand', 'stone', 'structure', 'accent')
LAYER = 'water'
KINDS = ('river', 'lake', 'coast', 'harbour')
STATES = ('calm', 'choppy', 'storm')
PARAMS = {
    'kind': ('enum', KINDS),
    'size_m': ('int', 40, 100),         # length of the footprint along X
    'depth_steps': ('int', 1, 4),       # water depth in steps of 600 mm
    'structures': ('int', 0, 3),        # river: weirs; lake: jetty length; coast: breakwater segments; harbour: piers
    'props': ('int', 0, 6),             # river: stepping stones; lake: island size; coast: buoys; harbour: boats
    'state': ('enum', STATES),          # surface state: wave crest count and height
    'edge': ('enum', ('soft', 'hard')), # earth and sand banks, or stone embankments and walls
}
STAGE_FLOOR = True
PREVIEW_PALETTE = {
    'water': {'base_color': [0.02, 0.12, 0.32], 'metallic': 0, 'roughness': 0.12, 'emission_color': [0.01, 0.08, 0.22],
              'emission_strength': 1.0},
    'foam': {'base_color': [0.92, 0.95, 0.97], 'metallic': 0, 'roughness': 0.6, 'emission_color': [0.5, 0.55, 0.6],
             'emission_strength': 0.5},
    'bank': {'base_color': [0.07, 0.2, 0.04], 'metallic': 0, 'roughness': 0.9, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'bed': {'base_color': [0.1, 0.07, 0.04], 'metallic': 0, 'roughness': 0.95, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'sand': {'base_color': [0.6, 0.5, 0.28], 'metallic': 0, 'roughness': 0.9, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'stone': {'base_color': [0.3, 0.29, 0.28], 'metallic': 0, 'roughness': 0.85, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'structure': {'base_color': [0.4, 0.26, 0.13], 'metallic': 0, 'roughness': 0.8, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'accent': {'base_color': [0.85, 0.15, 0.08], 'metallic': 0.1, 'roughness': 0.5, 'emission_color': [0, 0, 0], 'emission_strength': 0},
}
BED_T = 600          # bed slab thickness; every solid rests on its top
STEP = 600           # one depth step
BANK_UP = 1200       # highest bank top above the highest water level
DROP = 500           # water drop at a weir or waterfall step
CREST = {'calm': 150, 'choppy': 300, 'storm': 500}          # crest height above the water, mm (strictly below one depth step)
CREST_ROWS = {'calm': 2, 'choppy': 3, 'storm': 4}           # lattice rows (lake, harbour); coast uses COAST_ROWS
CREST_COLS = {'calm': 2, 'choppy': 3, 'storm': 4}
COAST_ROWS = {'calm': 3, 'choppy': 4, 'storm': 5}
COAST_COLS = {'calm': 3, 'choppy': 4, 'storm': 5}
RIVER_CRESTS = {'calm': 1, 'choppy': 2, 'storm': 3}         # crests per reach (the stepping-stone reach has none)
MEANDER = (0, 1, 2, 1, 0, -1, -2, -1)


def _unit(width):
    """One hundredth-ish of the footprint width (even): man-made parts are drawn in multiples of it."""
    return width // 400 * 2


def _reaches(params):
    return 3 + (params['size_m'] - 40) // 20


def check(params):
    closed_params(params, PARAMS)
    if params['kind'] == 'river':
        require(params['structures'] <= _reaches(params) - 1, 'GENERATOR_PARAM_RANGE', 'more weirs than reach joints')
    return params


def footprint_mm(params):
    width = params['size_m'] * 1000
    ratio = (4, 5) if params['kind'] == 'harbour' else (2, 3)
    return width, width * ratio[0] // ratio[1] // 200 * 200


def surface_mm(params):
    """Water level of the plane (the lowest one on a river with weirs)."""
    return BED_T + params['depth_steps'] * STEP


def crest_count(params):
    """Wave crests at detail level (the generator's own formula; the tests count the real nodes)."""
    state, kind = params['state'], params['kind']
    if kind == 'river':
        return RIVER_CRESTS[state] * (_reaches(params) - (1 if params['props'] else 0))
    if kind == 'coast':
        return COAST_ROWS[state] * COAST_COLS[state]
    return CREST_ROWS[state] * CREST_COLS[state]


# ---- emit helpers -----------------------------------------------------------
def _slab(build, role, x0, x1, y0, y1, z0, z1, material, cls='solid'):
    """Axis-aligned box from its corners. Every corner is even so that the centre is exact."""
    require(x0 < x1 and y0 < y1 and z0 < z1 and all(v % 2 == 0 for v in (x0, x1, y0, y1, z0, z1)), 'GENERATOR_DIMENSIONS', role)
    return build.box(role, (x1 - x0, y1 - y0, z1 - z0), ((x0 + x1) // 2, (y0 + y1) // 2, (z0 + z1) // 2), material, cls=cls)


def _instances(build, role, make, rows):
    """One prototype plus linked copies on lattices.

    ``rows`` is a list of ``(x, y, z, count_x, count_y, pitch_x, pitch_y)``; every lattice grows towards +X and +Y
    from its first cell. The very first cell is the prototype, every other cell is a grid copy, exactly once.
    """
    out = 0
    for n, (x, y, z, cx, cy, px, py) in enumerate(rows):
        px, py = max(1, px), max(1, py)
        name = '%s/copies:%d' % (role, n)
        if n == 0:
            make(role, (x, y, z))
            if cx > 1:
                build.grid(name, role, cx - 1, 1, (px, py), (x + px, y, z))
            if cy > 1:
                build.grid(name + 'b', role, cx, cy - 1, (px, py), (x, y + py, z))
        else:
            build.grid(name, role, cx, cy, (px, py), (x, y, z))
        out += cx * cy
    return out


def _crests(build, params, rows, length, zs):
    """Crest cylinders lying along X, half sunk: crown ``CREST[state]`` above the surface at ``zs``."""
    h = CREST[params['state']]
    across = 2 * h + 300
    turn = quaternion('y', 90)

    def make(role, at):
        build.cylinder(role, (2 * h, across, length), at, 'foam', rotation=turn, cls='detail')
    return _instances(build, 'crest', make, rows)


def _foam(build, role, rows, size):
    def make(name, at):
        build.box(name, size, at, 'foam', cls='detail')
    return _instances(build, role, make, rows)


def _bed(build, params, W, D):
    _slab(build, 'bed', -W // 2, W // 2, -D // 2, D // 2, 0, BED_T, 'bed')


# ---- river ------------------------------------------------------------------
def _river(build, params, W, D):
    B, depth, S = BED_T, params['depth_steps'], params['structures']
    q = _unit(W)
    R = _reaches(params)
    hw, hd = W // 2, D // 2
    ch = D * 3 // 10 // 200 * 200
    u = ch // 3 // 100 * 100
    base = B + depth * STEP
    top = base + S * DROP + BANK_UP
    bank = 'stone' if params['edge'] == 'hard' else 'bank'
    if build.lod == 'impostor':
        _bed(build, params, W, D)
        build.plane('water', (W, ch), (0, 0, base), 'water')
        _slab(build, 'bank:n', -hw, hw, ch // 2, hd, B, top, bank)
        _slab(build, 'bank:s', -hw, hw, -hd, -ch // 2, B, top, bank)
        return {'reaches': R, 'weirs': 0, 'stones': 0, 'crests': 0}
    seed = build.stream('river')
    phase, mirror = seed.integer(0, 7), seed.choice((-1, 1))
    steps = sorted(seed.shuffled(range(R - 1))[:S])
    ford = seed.integer(0, R - 1)
    pitch = W // R // 100 * 100
    xs = [-hw + k * pitch for k in range(R)] + [hw]
    centre = [mirror * u * MEANDER[(phase + k) % 8] for k in range(R)]
    passed = [sum(1 for j in steps if j < k) for k in range(R)]     # steps upstream of reach k, counted downstream-wise
    # Reach k flows over a bed raised by the drops that still lie downstream of it.
    raised = [(S - passed[k]) * DROP for k in range(R)]
    _bed(build, params, W, D)
    for k in range(R):
        x0, x1, c = xs[k], xs[k + 1], centre[k]
        _slab(build, 'bank:n:%d' % k, x0, x1, c + ch // 2, hd, B, top, bank)
        _slab(build, 'bank:s:%d' % k, x0, x1, -hd, c - ch // 2, B, top, bank)
        if raised[k]:
            _slab(build, 'weir:%d' % k, x0, x1, c - ch // 2, c + ch // 2, B, B + raised[k], 'stone')
        build.plane('water:%d' % k, (x1 - x0, ch), ((x0 + x1) // 2, c, base + raised[k]), 'water')
    falls = []
    for j in steps:
        lo = max(centre[j], centre[j + 1]) - ch // 2
        hi = min(centre[j], centre[j + 1]) + ch // 2
        falls.append((j, (lo + hi) // 2, hi - lo))
        build.plane('fall:%d' % j, (DROP, hi - lo), (xs[j + 1] + 20, (lo + hi) // 2, base + raised[j + 1] + DROP // 2), 'water',
                    rotation=quaternion('y', 90))
    crests = foam = stones = 0
    if build.detail():
        m = RIVER_CRESTS[params['state']]
        rows = []
        for k in range(R):
            if params['props'] and k == ford:
                continue
            span = xs[k + 1] - xs[k]
            gap = span // (m + 1) // 100 * 100
            rows.append((xs[k] + gap, centre[k], base + raised[k], m, 1, gap, 1000))
        crests = _crests(build, params, [(x, y, z, cx, cy, px, py) for x, y, z, cx, cy, px, py in rows],
                         max(1000, rows[0][5] * 6 // 10 // 100 * 100), base)
        # Foam on both water edges of every reach.
        edge_len = (pitch - 800) // 100 * 100
        edge_rows = [((xs[k] + xs[k + 1]) // 2, centre[k] - ch // 2 + 200, base + raised[k] + 26, 1, 2, 1000, ch - 400) for k in range(R)]
        foam = _foam(build, 'foam:edge', edge_rows, (edge_len, 200, 52))
        rows = []
        for j, oc, width in falls:
            foot = width // 4 // 100 * 100
            rows.append((xs[j + 1] + 640, oc - foot, base + raised[j + 1] + 26, 1, 3, 1000, foot))
        if rows:
            foam += _foam(build, 'foam', rows, (900, foot * 8 // 10 // 100 * 100, 52))
        if params['props']:
            n = params['props']
            gap = ch // (n + 1) // 100 * 100
            diameter = min(8 * q, gap * 6 // 10 // 100 * 100)
            height = depth * STEP + 200
            z = B + raised[ford] + height // 2
            x = (xs[ford] + xs[ford + 1]) // 2
            y0 = centre[ford] - ch // 2 + gap
            stones = _instances(build, 'stone', lambda role, at: build.cylinder(role, (diameter, diameter, height), at, 'stone'),
                                [(x, y0, z, 1, n, 1000, gap)])
    return {'reaches': R, 'weirs': len(steps), 'stones': stones, 'crests': crests, 'foam': foam}


# ---- lake -------------------------------------------------------------------
def _lake(build, params, W, D):
    B, zs = BED_T, surface_mm(params)
    q = _unit(W)
    hw, hd = W // 2, D // 2
    a = D // 16 // 200 * 200
    hx, hy = W - 6 * a, D - 6 * a
    hard = params['edge'] == 'hard'
    tiers = ((zs + 1200, 'stone' if hard else 'bank'), (zs + 750, 'stone' if hard else 'bank'),
             (zs + 300, 'stone' if hard else 'sand'))
    if build.lod == 'impostor':
        _bed(build, params, W, D)
        build.plane('water', (W, hy), (0, 0, zs), 'water')
        _slab(build, 'bank:n', -hw, hw, hd - 3 * a, hd, B, tiers[0][0], tiers[0][1])
        _slab(build, 'bank:s', -hw, hw, -hd, -hd + 3 * a, B, tiers[0][0], tiers[0][1])
        return {'island': 0, 'jetty': 0, 'crests': 0}
    seed = build.stream('lake')
    side = seed.choice((-1, 1))
    island_y = seed.integer(-hy // 10, hy // 10) // 200 * 200
    _bed(build, params, W, D)
    for t, (top, role) in enumerate(tiers):
        i0, i1 = t * a, (t + 1) * a
        _slab(build, 'shore:n:%d' % t, -hw + i0, hw - i0, hd - i1, hd - i0, B, top, role)
        _slab(build, 'shore:s:%d' % t, -hw + i0, hw - i0, -hd + i0, -hd + i1, B, top, role)
        _slab(build, 'shore:w:%d' % t, -hw + i0, -hw + i1, -hd + i1, hd - i1, B, top, role)
        _slab(build, 'shore:e:%d' % t, hw - i1, hw - i0, -hd + i1, hd - i1, B, top, role)
    build.plane('water', (hx, hy), (0, 0, zs), 'water')
    island = 0
    if params['props']:
        s = hy * (params['props'] + 1) // 16 // 200 * 200
        x = side * hx // 5 // 200 * 200
        _slab(build, 'island:base', x - s // 2, x + s // 2, island_y - s // 2, island_y + s // 2, B, zs + 200, 'sand')
        t = s * 6 // 10 // 200 * 200
        _slab(build, 'island:top', x - t // 2, x + t // 2, island_y - t // 2, island_y + t // 2, zs + 200, zs + 800, 'bank')
        island = params['props']
    jetty = params['structures']
    seg = hy // 6 // 200 * 200
    y_in = -hd + 3 * a                                  # where the jetty reaches the water
    if jetty:
        _slab(build, 'jetty:deck', -4 * q, 4 * q, -hd + 2 * a, y_in + hy // 10 // 200 * 200 + jetty * seg, zs + 400, zs + 600,
              'structure')
    crests = 0
    if build.detail():
        if jetty:
            _instances(build, 'jetty:post', lambda role, at: build.cylinder(role, (2 * q, 2 * q, zs + 400 - B), at, 'structure'),
                       [(-3 * q, y_in + 600, B + (zs + 400 - B) // 2, 2, jetty + 1, 6 * q, seg)])
        # Foam lines along the four water edges.
        _foam(build, 'foam:ns', [(0, -hy // 2 + 200, zs + 26, 1, 2, 1000, hy - 400)], (hx - 1200, 250, 52))
        _foam(build, 'foam:ew', [(-hx // 2 + 200, 0, zs + 26, 2, 1, hx - 400, 1000)], (250, hy - 1200, 52))
        # Crests on the side away from the island, clear of the jetty at the centre line.
        rows, cols = CREST_ROWS[params['state']], CREST_COLS[params['state']]
        zone = hx * 35 // 100
        gap = zone // cols // 100 * 100
        length = gap * 6 // 10 // 100 * 100
        x0 = (-hx // 10 - zone + gap // 2) if side > 0 else (hx // 10 + gap // 2)
        gy = hy * 7 // 10 // rows // 100 * 100
        crests = _crests(build, params, [(x0 // 100 * 100, -(rows - 1) * gy // 2 // 100 * 100, zs, cols, rows, gap, gy)], length, zs)
    return {'island': island, 'jetty': jetty, 'crests': crests}


# ---- coast ------------------------------------------------------------------
def _coast(build, params, W, D):
    B, zs = BED_T, surface_mm(params)
    q = _unit(W)
    hw, hd = W // 2, D // 2
    land = D * 3 // 10 // 200 * 200
    ys = hd - land                                       # shoreline
    sea = ys + hd
    hard = params['edge'] == 'hard'
    if hard:
        ledge = land * 4 // 10 // 200 * 200
        parts = (('cliff:ledge', ys, ys + ledge, zs + 3 * q, 'stone'), ('cliff:face', ys + ledge, hd, zs + 12 * q, 'stone'))
    else:
        beach = land * 3 // 10 // 200 * 200
        parts = (('beach:0', ys, ys + beach, zs + 200, 'sand'), ('beach:1', ys + beach, ys + 2 * beach, zs + 500, 'sand'),
                 ('dune', ys + 2 * beach, hd, zs + 1200, 'bank'))
    if build.lod == 'impostor':
        _bed(build, params, W, D)
        build.plane('water', (W, sea), (0, (ys - hd) // 2, zs), 'water')
        top, role = (zs + 12 * q, 'stone') if hard else (zs + 800, 'sand')
        _slab(build, 'bank', -hw, hw, ys, hd, B, top, role)
        return {'beach': 0, 'breakwater': 0, 'buoys': 0, 'crests': 0}
    seed = build.stream('coast')
    side = seed.choice((-1, 1))
    parity = seed.integer(0, 1)
    _bed(build, params, W, D)
    build.plane('water', (W, sea), (0, (ys - hd) // 2, zs), 'water')
    for role, y0, y1, top, material in parts:
        _slab(build, role, -hw, hw, y0, y1, B, top, material)
    if hard:
        _slab(build, 'cliff:cap', -hw, hw, ys + ledge, hd, zs + 12 * q, zs + 14 * q, 'bank')
    segments = params['structures']
    arm = sea // 9 // 200 * 200
    y0 = ys - arm // 2 - (params['structures'] - 1) * arm - 200   # centre of the seaward breakwater segment
    arm_x = side * (W * 38 // 100 // 200 * 200)
    if segments:
        def block(role, at):
            build.box(role, (14 * q, arm - 2 * q, zs + 4 * q - B), at, 'stone')
        _instances(build, 'breakwater', block, [(arm_x, y0, B + (zs + 4 * q - B) // 2, 1, segments, 1000, arm)])
    crests = foam = buoys = 0
    if build.detail():
        # Surf foam at the shoreline: two staggered rows of dashes.
        pitch = W // 6 // 100 * 100
        dash = pitch * 7 // 10 // 100 * 100
        foam = _foam(build, 'foam', [(-5 * pitch // 2, ys - 300, zs + 26, 6, 1, pitch, 1000),
                                     (-2 * pitch, ys - 1200, zs + 26, 5, 1, pitch, 1000)], (dash, 400, 52))
        # Crest rows: the gaps between rows grow with the distance from the shore.
        rows_n, cols = COAST_ROWS[params['state']], COAST_COLS[params['state']]
        near, far = 2400, sea * 8 // 10 // 100 * 100
        cp = W * 12 // 100 // 100 * 100
        length = cp * 6 // 10 // 100 * 100
        rows = []
        for r in range(rows_n):
            dist = near + (far - near) * ((r + 1) * (r + 2) - 2) // (rows_n * (rows_n + 1) - 2) // 100 * 100
            shift = cp // 8 // 100 * 100 * (1 if (r + parity) % 2 else -1)
            x = -side * (W // 10) - (cols - 1) * cp // 2 + shift
            rows.append((x // 100 * 100, ys - dist, zs, cols, 1, cp, 1000))
        crests = _crests(build, params, rows, length, zs)
        if params['props']:
            n = params['props']
            gap = W // (n + 1) // 100 * 100
            y = ys - far - (sea - far) // 2
            buoys = _instances(build, 'buoy', lambda role, at: build.sphere(role, (4 * q, 4 * q, 4 * q), at, 'accent'),
                               [(-(n - 1) * gap // 2 // 100 * 100, y // 100 * 100, zs + q, n, 1, gap, 1000)])
        if segments:
            build.cylinder('beacon', (5 * q // 2, 5 * q // 2, 10 * q), (arm_x, y0, zs + 4 * q + 5 * q), 'accent')
    return {'beach': 0 if hard else 1, 'cliff': 1 if hard else 0, 'breakwater': segments, 'buoys': buoys, 'crests': crests,
            'foam': foam}


# ---- harbour ----------------------------------------------------------------
def _harbour(build, params, W, D):
    B, zs = BED_T, surface_mm(params)
    q = _unit(W)                                          # everything on the harbour scales with the footprint
    hw, hd = W // 2, D // 2
    quay = zs + 5 * q
    land = D * 20 // 100 // 200 * 200
    ys = hd - land
    wall_y = ys - 4 * q                                   # water side of the quay wall (the wall is 4 q thick)
    mole_w, pier_len = 14 * q, 70 * q
    mole_len = pier_len + 7 * q
    inner = min(W - 2 * mole_w, 160 * q)                  # water between the two moles
    berth = inner // 4 // 200 * 200
    inner = 4 * berth
    hard = params['edge'] == 'hard'
    wall = 'stone' if hard else 'structure'
    if build.lod == 'impostor':
        _bed(build, params, W, D)
        build.plane('water', (W, wall_y + hd), (0, (wall_y - hd) // 2, zs), 'water')
        _slab(build, 'land', -hw, hw, ys, hd, B, quay, 'bank')
        _slab(build, 'wall', -hw, hw, wall_y, ys, B, quay, wall)
        return {'piers': 0, 'boats': 0, 'posts': 0, 'crests': 0}
    seed = build.stream('harbour')
    side = seed.choice((-1, 1))
    parity = seed.integer(0, 1)
    _bed(build, params, W, D)
    build.plane('water', (W, wall_y + hd), (0, (wall_y - hd) // 2, zs), 'water')
    _slab(build, 'land', -hw, hw, ys, hd, B, quay, 'bank')
    _slab(build, 'wall', -hw, hw, wall_y, ys, B, quay, wall)
    _slab(build, 'mole:w', -inner // 2 - mole_w, -inner // 2, wall_y - mole_len, wall_y, B, quay, wall)
    _slab(build, 'mole:e', inner // 2, inner // 2 + mole_w, wall_y - mole_len, wall_y, B, quay, wall)
    piers = params['structures']
    first, step = {1: (2, 1), 2: (1, 2), 3: (1, 1)}.get(piers, (0, 1))
    pier_x = -inner // 2 + first * berth
    deck_z = quay - q
    if piers:
        build.box('pier', (mole_w, pier_len, 2 * q), (pier_x, wall_y - pier_len // 2, deck_z), 'structure')
        if piers > 1:
            build.grid('pier/copies', 'pier', piers - 1, 1, (step * berth, 1000), (pier_x + step * berth, wall_y - pier_len // 2, deck_z))
    boats = params['props']
    hull_y = [wall_y - 18 * q, wall_y - 52 * q]
    per_row = [min(boats, 4), max(0, boats - 4)]
    columns = []
    for n, count in enumerate(per_row):
        if count:
            col0 = 0 if side > 0 else 4 - count
            columns.append((-inner // 2 + col0 * berth + berth // 2, hull_y[n], count))
    if boats:
        hull = [(x, y, zs + 2 * q, c, 1, berth, 1000) for x, y, c in columns]
        _instances(build, 'boat:hull', lambda role, at: build.box(role, (12 * q, 28 * q, 5 * q), at, 'accent'), hull)
    posts = crests = foam = 0
    if build.detail():
        if piers:
            height = quay - 2 * q - B
            _instances(build, 'pier:pile', lambda role, at: build.cylinder(role, (5 * q // 2, 5 * q // 2, height), at, 'structure'),
                       [(pier_x, wall_y - pier_len + 4 * q, B + height // 2, piers, 3, step * berth, (pier_len - 8 * q) // 2)])
        if boats:
            cabin = [(x, y - 3 * q, zs + 6 * q, c, 1, berth, 1000) for x, y, c in columns]
            _instances(build, 'boat:cabin', lambda role, at: build.box(role, (5 * q, 8 * q, 3 * q), at, 'structure'), cabin)
        pitch = W // 8 // 100 * 100
        posts = _instances(build, 'post', lambda role, at: build.cylinder(role, (5 * q // 2, 5 * q // 2, 4 * q), at, 'structure'),
                           [(-3 * pitch, ys + 4 * q, quay + 2 * q, 7, 1, pitch, 1000)])
        fp = inner // 5 // 100 * 100
        foam = _foam(build, 'foam', [(-2 * fp, wall_y - 2 * q, zs + 26, 5, 1, fp, 1000)], (fp * 7 // 10 // 100 * 100, 200, 52))
        rows, cols = CREST_ROWS[params['state']], CREST_COLS[params['state']]
        top = wall_y - mole_len - 1400
        bottom = -hd + 1500
        gx = W * 8 // 10 // cols // 100 * 100
        gy = (top - bottom - 1400) // (rows - 1) // 100 * 100
        x0 = -(cols - 1) * gx // 2 + (gx // 8 // 100 * 100) * (1 if parity else -1)
        crests = _crests(build, params, [(x0 // 100 * 100, bottom + 700, zs, cols, rows, gx, gy)], gx * 6 // 10 // 100 * 100, zs)
    return {'piers': piers, 'boats': boats, 'posts': posts, 'crests': crests, 'foam': foam}


def generate(build, params):
    check(params)
    W, D = footprint_mm(params)
    return {'river': _river, 'lake': _lake, 'coast': _coast, 'harbour': _harbour}[params['kind']](build, params, W, D)
