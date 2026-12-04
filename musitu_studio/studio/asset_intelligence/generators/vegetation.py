"""forest_stand.v1 — a mixed conifer and broadleaf stand around an optional clearing.

The square stand is split into four rectangular zones that wind around the
clearing like a pinwheel (they tile the ring between the stand edge and the clearing
square exactly, and nothing covers the clearing). Every zone is its own regular
tree lattice with its own pitch and its own table angle about Z, so the stand shows
four differently oriented rows instead of one grid. A lattice is one linked prototype
tree plus one ``grid_instances`` per tree part. Tree size follows from the lattice
pitch, so closer trees are smaller.

Placement uses integer arithmetic only: cos/sin of the table angles are reviewed
integer constants (x 10 000) used solely for placement decisions; emitted rotations
come from ``core.quaternion``. Every tree footprint is its world axis-aligned box,
the same conservative shape the contract tests check, so trees of one stand never
interpenetrate and never enter the clearing.

Structural blockout only: stacked cylinders and spheres, not botanical models.
"""
from .core import GeneratorRejected, closed_params, quaternion, require

OP = 'forest_stand.v1'
ROLES = ('trunk', 'foliage', 'foliage_alt', 'ground')
LAYER = 'ground'
PARAMS = {
    'stand_m': ('int', 40, 100),        # side of the square stand
    'density': ('int', 1, 3),           # 1 sparse .. 3 dense
    'clearing_m': ('int', 0, 50),       # side of the empty square in the middle; 0 = none, else 8 or more
    'conifer_zones': ('int', 1, 3),     # how many of the four zones are conifer; the rest are broadleaf
}
PREVIEW_PALETTE = {
    'trunk': {'base_color': [0.3, 0.18, 0.09], 'metallic': 0, 'roughness': 0.95, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'foliage': {'base_color': [0.03, 0.2, 0.08], 'metallic': 0, 'roughness': 0.8, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'foliage_alt': {'base_color': [0.32, 0.5, 0.1], 'metallic': 0, 'roughness': 0.8, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'ground': {'base_color': [0.1, 0.13, 0.05], 'metallic': 0, 'roughness': 0.95, 'emission_color': [0, 0, 0], 'emission_strength': 0},
}
ANGLES = (-25, -20, -15, -10, -5, 5, 10, 15, 20, 25)
_COS_SIN = {0: (10000, 0), 5: (9962, 872), 10: (9848, 1736), 15: (9659, 2588), 20: (9397, 3420), 25: (9063, 4226)}
TREES_PER_ZONE = {1: 5, 2: 7, 3: 9}     # prototype tree included
FILL_PERCENT = {'conifer': 88, 'broadleaf': 92}   # crown width relative to the clear lattice gap
MARGIN_MM = 20
PITCH_STEP = 500
GROUND_MM = 200


def check(params):
    closed_params(params, PARAMS)
    clearing = params['clearing_m']
    require(clearing == 0 or 8 <= clearing <= params['stand_m'] // 2, 'GENERATOR_PARAM_RANGE', 'clearing_m outside 0 or 8..stand_m/2')
    return params


def footprint_mm(params):
    side = params['stand_m'] * 1000
    return side, side


def _even(value):
    return value // 2 * 2


def zone_rects(params):
    """Four pinwheel rectangles (x0, y0, x1, y1) in mm around the stand centre."""
    s, h = params['stand_m'] * 500, params['clearing_m'] * 500
    return [(-s, -s, h, -h), (h, -s, s, h), (-h, h, s, s), (-s, -h, -h, s)]


def _rotate(x, y, angle):
    c, s = _COS_SIN[abs(angle)]
    s = s if angle >= 0 else -s
    return (x * c - y * s + 5000) // 10000, (x * s + y * c + 5000) // 10000


def _tree_cells(nx, ny):
    """Lattice cells: the prototype at (0, 0) plus the linked copies on columns 1..nx and rows 0..ny-1."""
    return [(0, 0)] + [(i, j) for j in range(ny) for i in range(1, nx + 1)]


def _local(i, j, nx, ny, pitch):
    return (2 * i - nx) * pitch // 2, (2 * j - (ny - 1)) * pitch // 2


def _half(diameter, angle):
    """Conservative half extent of the world box of a tree of this crown diameter turned by angle."""
    c, s = _COS_SIN[abs(angle)]
    return (diameter * (c + s) + 19999) // 20000 + MARGIN_MM


def _diameter(pitch, angle, species):
    """Crown diameter whose world box (turned by angle) still clears the next tree of the lattice along its row."""
    c, s = _COS_SIN[abs(angle)]
    return _even(pitch * FILL_PERCENT[species] * c // ((c + s) * 100))


def _fit(rect, angle, species, nx, ny):
    """Largest pitch (multiple of 500 mm) where the lattice fits the rectangle with clear trees, or None."""
    x0, y0, x1, y1 = rect
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    cells = _tree_cells(nx, ny)
    pitch = (min(x1 - x0, y1 - y0) // PITCH_STEP) * PITCH_STEP
    while pitch >= 2 * PITCH_STEP:
        diameter = _diameter(pitch, angle, species)
        h = _half(diameter, angle)
        points = [_rotate(*_local(i, j, nx, ny, pitch), angle) for i, j in cells]
        inside = all(cx + px - h >= x0 and cx + px + h <= x1 and cy + py - h >= y0 and cy + py + h <= y1 for px, py in points)
        if inside and all(abs(a[0] - b[0]) >= 2 * h or abs(a[1] - b[1]) >= 2 * h
                          for n, a in enumerate(points) for b in points[n + 1:]):
            return pitch
        pitch -= PITCH_STEP
    return None


def plan(build, params):
    """Deterministic zone plans; every number is an integer millimetre quantity."""
    check(params)
    order = build.stream('species').shuffled(range(4))
    conifer = set(order[:params['conifer_zones']])
    angles = build.stream('angles').shuffled(ANGLES)[:4]
    budget = TREES_PER_ZONE[params['density']]
    out = []
    for k, rect in enumerate(zone_rects(params)):
        species = 'conifer' if k in conifer else 'broadleaf'
        best = None
        for nx in range(1, budget):
            for ny in range(1, budget):
                if nx * ny + 1 > budget:
                    continue
                pitch = _fit(rect, angles[k], species, nx, ny)
                if pitch is not None and (best is None or (nx * ny, pitch) > (best[0] * best[1], best[2])):
                    best = (nx, ny, pitch)
        require(best is not None, 'GENERATOR_FOREST_NO_FIT', 'zone %d' % k)
        nx, ny, pitch = best
        diameter = _diameter(pitch, angles[k], species)
        jitter = build.stream('height', k).integer(80, 120)
        height = _even(diameter * (27 if species == 'conifer' else 16) // 10 * jitter // 100)
        x0, y0, x1, y1 = rect
        centre = ((x0 + x1) // 2, (y0 + y1) // 2)
        h = _half(diameter, angles[k])
        points = [_rotate(*_local(i, j, nx, ny, pitch), angles[k]) for i, j in _tree_cells(nx, ny)]
        out.append({'zone': k, 'rect': rect, 'centre': centre, 'angle': angles[k], 'species': species, 'nx': nx, 'ny': ny,
                    'pitch': pitch, 'diameter': diameter, 'height': height, 'half': h,
                    'trees': [(centre[0] + px, centre[1] + py) for px, py in points]})
    return out


def _tree_parts(zone, lod):
    """[(part, diameter, height, z_bottom, op, role, class)] for one tree of the zone, bottom first."""
    d, h = zone['diameter'], zone['height']
    trunk_d = max(300, _even(d // 7))
    if zone['species'] == 'conifer':
        z1 = _even(h * 18 // 100)
        h1 = _even(h * 40 // 100)
        trunk = ('trunk', trunk_d, _even(h * 60 // 100), 0, 'cylinder', 'trunk', 'detail')
        if lod != 'detail':
            return [trunk, ('tier1', _even(d * 85 // 100), h - z1, z1, 'cylinder', 'foliage', 'solid')]
        return [trunk, ('tier1', d, h1, z1, 'cylinder', 'foliage', 'solid'),
                ('tier2', _even(d * 58 // 100), h - z1 - h1, z1 + h1, 'cylinder', 'foliage', 'solid')]
    crown = _even(d * 9 // 10)
    trunk = ('trunk', trunk_d, _even(h * 65 // 100), 0, 'cylinder', 'trunk', 'detail')
    return [trunk, ('crown', d, crown, h - crown, 'cylinder' if lod != 'detail' else 'sphere', 'foliage_alt', 'solid')]


def generate(build, params):
    check(params)
    side = params['stand_m'] * 1000
    build.box('ground', (side, side, GROUND_MM), (0, 0, -GROUND_MM // 2), 'ground', cls='surface')
    zones = plan(build, params)
    trees = 0
    for zone in zones:
        k = zone['zone']
        centre = zone['centre']
        if build.lod == 'impostor':
            h = zone['half'] - MARGIN_MM
            xs = [p[0] for p in zone['trees']]
            ys = [p[1] for p in zone['trees']]
            x0, x1, y0, y1 = min(xs) - h, max(xs) + h, min(ys) - h, max(ys) + h
            height = _even(zone['height'] * 85 // 100)
            role = 'foliage' if zone['species'] == 'conifer' else 'foliage_alt'
            build.box('zone:%d/massing' % k, (_even(x1 - x0), _even(y1 - y0), height), ((x0 + x1) // 2, (y0 + y1) // 2, height // 2), role)
            trees += len(zone['trees'])
            continue
        group = build.group('zone:%d' % k, (centre[0], centre[1], 0), rotation=quaternion('z', zone['angle']))
        nx, ny, pitch = zone['nx'], zone['ny'], zone['pitch']
        first = _local(0, 0, nx, ny, pitch)
        copies = _local(1, 0, nx, ny, pitch)
        for name, diameter, height, bottom, op, role, cls in _tree_parts(zone, build.lod):
            part = 'zone:%d/%s' % (k, name)
            z = bottom + height // 2
            make = build.sphere if op == 'sphere' else build.cylinder
            make(part, (diameter, diameter, height), (first[0], first[1], z), role, parent=group, cls=cls)
            build.grid(part + '/copies', part, nx, ny, (pitch, pitch), (copies[0], copies[1], z), parent=group)
        trees += nx * ny + 1
    return {'trees': trees, 'conifer_zones': sum(z['species'] == 'conifer' for z in zones)}
