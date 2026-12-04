"""facade_tower.v1 — one high-rise with articulated facades.

Massing: a podium, a rectangular shaft and an optional setback tier, all
stacked and touching. Every face of the shaft and the tier carries a vertical
window lattice made with linked ``grid_instances``. One wall-oriented group
(the prototype frame) holds three shared prototypes: a dark glass pane, a
lit pane that sits slightly proud of it, and a floor-slab ring. The four faces
are four grids with the same local rotation turned a quarter turn about Z, so
one prototype serves every face.

Window rows are floor bands: when a tower has more floors than the instance
budget allows, a row spans several floors. That is a fixed, reviewed rule of
this generator, not a camera heuristic. Combinations that cannot fit the
budget (very tall, very wide, densely lit) are rejected, never thinned
silently.

Levels of detail: ``impostor`` is the massing, ``proxy`` adds the entrance
canopy, door and rooftop plant, ``detail`` adds the window lattices, slabs,
canopy columns, rooftop chillers, mast and the crown light band.

Structural blockout only; it is not photoreal architecture.
"""
from .core import closed_params, lattice_cover, multiply, quaternion, require

OP = 'facade_tower.v1'
ROLES = ('structure', 'glass', 'light', 'accent')
LAYER = 'structure'
PARAMS = {
    'floors': ('int', 8, 60),
    'floor_height_m': ('int', 3, 6),
    'bays_wide': ('int', 3, 5),       # bays on the faces that run along X
    'bays_deep': ('int', 3, 5),       # bays on the faces that run along Y
    'bay_m': ('int', 3, 8),           # window pitch
    'style': ('enum', ('curtain_wall', 'punched', 'ribbon')),
    'setback': ('bool',),
    'lit_windows': ('enum', ('none', 'sparse', 'rows')),
}
# Pane size per style as percentages of one lattice cell: width, height.
STYLES = {'curtain_wall': (90, 90), 'punched': (52, 62), 'ribbon': (98, 50)}
# Lit lattice strides in (bays, rows): sparse is a quarter of the cells, rows is every second row.
LIT = {'none': None, 'sparse': (2, 2), 'rows': (1, 2)}
WINDOW_CAP = 84          # dark panes plus the worst case of lit panes
MAX_ROWS = 12
MAX_BAND_MM = 90_000
PANE_MM = 200
LIT_PANE_MM = 260
CANOPY_PROJECTION_MM = 4000
CANOPY_SLAB_MM = 300
CANOPY_HEIGHT_MM = 3400


def _ceil_div(a, b):
    return -(-a // b)


def _split(length_mm):
    """Exact split of a long dimension into (dimension, integer scale) so that dimension * scale == length."""
    for scale in (1, 2, 4, 5, 10):
        if length_mm % scale == 0 and length_mm // scale <= 100_000:
            return length_mm // scale, scale
    raise ValueError('unreachable: band heights are multiples of 20 mm')


def _plan(params):
    """Derive rows, band height and tier size; reject combinations that do not fit the budget."""
    bay = params['bay_m'] * 1000
    floor_mm = params['floor_height_m'] * 1000
    bays_x, bays_y = params['bays_wide'], params['bays_deep']
    tier_x, tier_y = max(2, bays_x - 2), max(2, bays_y - 2)
    setback = params['setback']
    lit = LIT[params['lit_windows']]
    tower_floors = params['floors'] - 2
    height = tower_floors * floor_mm
    best = None
    for rows_all in range(min(MAX_ROWS, tower_floors), (3 if setback else 2) - 1, -1):
        band = height // rows_all // 20 * 20
        if band > MAX_BAND_MM:
            break
        stride_rows = 2 if 2 * band <= 100_000 else 1
        rows_tier = max(1, rows_all // 3) if setback else 0
        rows_shaft = rows_all - rows_tier

        def windows(rows, nx, ny):
            faces = (nx, ny, nx, ny)
            dark = sum(n * rows for n in faces)
            if lit is None:
                return dark
            stride_bays = lit[0]
            stride_r = stride_rows if lit[1] > 1 else 1
            return dark + sum(_ceil_div(n, stride_bays) * _ceil_div(rows, stride_r) for n in faces)

        cost = windows(rows_shaft, bays_x, bays_y) + (windows(rows_tier, tier_x, tier_y) if setback else 0)
        if cost <= WINDOW_CAP:
            best = dict(bay=bay, floor=floor_mm, bays_x=bays_x, bays_y=bays_y, tier_x=tier_x, tier_y=tier_y,
                        rows_shaft=rows_shaft, rows_tier=rows_tier, band=band, stride_rows=stride_rows,
                        width=bays_x * bay, depth=bays_y * bay, window_bound=cost)
            break
    require(best is not None, 'GENERATOR_PARAM_RANGE', 'window lattice does not fit the instance budget')
    return best


def check(params):
    closed_params(params, PARAMS)
    _plan(params)
    return params


def footprint_mm(params):
    bay = params['bay_m'] * 1000
    return (params['bays_wide'] + 2) * bay, (params['bays_deep'] + 2) * bay + 2 * CANOPY_PROJECTION_MM


def _rotate(point, quarter_turns):
    x, y, z = point
    for _ in range(quarter_turns):
        x, y = -y, x
    return x, y, z


def _cell_x(n, pitch, i):
    return (2 * i - (n - 1)) * pitch // 2


def _lattice_faces(build, tag, proto, kind, plan, rows, z_base, section, depth_mm, cells_for_face, proto_cell):
    """Emit one set of grids per face. Face 0 may exclude the prototype's own cell via ``lattice_cover``."""
    pitch, band = plan['bay'], plan['band']
    width, depth, nx, ny = section
    max_stride = max(1, 100_000 // max(pitch, band))
    for face in range(4):
        n = nx if face % 2 == 0 else ny
        half = depth // 2 if face % 2 == 0 else width // 2
        cells = cells_for_face(face, n)
        if not cells:
            continue
        rotation = multiply(quaternion('z', 90 * face), quaternion('x', 90))
        if face == 0 and proto_cell is not None:
            first, grids = lattice_cover(cells, max_stride=max_stride)
            assert first == proto_cell
        else:
            first, grids = None, None
        if grids is None:
            grids = _rectangles(cells, max_stride)
        for number, (i0, j0, count_i, count_j, stride_i, stride_j) in enumerate(grids):
            x = _cell_x(n, pitch, i0)
            z = z_base + j0 * band + band // 2
            at = _rotate((x, -(half + depth_mm // 2), z), face)
            build.grid('%s/%s/f%d:%d' % (tag, kind, face, number), proto, count_i, count_j,
                       (max(1, stride_i * pitch), max(1, stride_j * band)), at, rotation=rotation)


def _rectangles(cells, max_stride):
    """One rectangle with uniform strides for a full or sub-lattice cell set (every cell exactly once)."""
    cells = sorted(set(cells), key=lambda c: (c[1], c[0]))
    i0, j0 = cells[0]
    cols = sorted({i for i, _ in cells})
    rows = sorted({j for _, j in cells})
    stride_i = cols[1] - cols[0] if len(cols) > 1 else 1
    stride_j = rows[1] - rows[0] if len(rows) > 1 else 1
    assert len(cells) == len(cols) * len(rows)
    assert all(b - a == stride_i for a, b in zip(cols, cols[1:])) and all(b - a == stride_j for a, b in zip(rows, rows[1:]))
    return [(i0, j0, len(cols), len(rows), stride_i, stride_j)]


def generate(build, params):
    check(params)
    plan = _plan(params)
    style = params['style']
    lit = LIT[params['lit_windows']]
    bay, band, floor_mm = plan['bay'], plan['band'], plan['floor']
    width, depth = plan['width'], plan['depth']
    rows_shaft, rows_tier = plan['rows_shaft'], plan['rows_tier']
    podium_w, podium_d = width + 2 * bay, depth + 2 * bay
    podium_h = 2 * floor_mm
    shaft_h = rows_shaft * band
    tier_h = rows_tier * band
    tier_w, tier_d = plan['tier_x'] * bay, plan['tier_y'] * bay

    build.box('podium', (podium_w, podium_d, podium_h), (0, 0, podium_h // 2), 'structure')
    h, s = _split(shaft_h)
    build.box('shaft', (width, depth, h), (0, 0, podium_h + shaft_h // 2), 'structure', scale=(1, 1, s))
    top_z = podium_h + shaft_h
    top_w, top_d = width, depth
    if rows_tier:
        h, s = _split(tier_h)
        build.box('tier', (tier_w, tier_d, h), (0, 0, top_z + tier_h // 2), 'structure', scale=(1, 1, s))
        top_z += tier_h
        top_w, top_d = tier_w, tier_d
    if build.lod == 'impostor':
        return {'rows': rows_shaft + rows_tier, 'windows': 0}

    # Entrance: a canopy slab attached to the podium front (-Y) with a glass door below it.
    canopy_w = min(podium_w - 3000, 12_000)
    front = podium_d // 2
    build.box('canopy', (canopy_w, CANOPY_PROJECTION_MM, CANOPY_SLAB_MM),
              (0, -front - CANOPY_PROJECTION_MM // 2, CANOPY_HEIGHT_MM + CANOPY_SLAB_MM // 2), 'accent')
    build.box('door', (3000, 200, 2600), (0, -front - 100, 1300), 'glass', cls='detail')
    # Rooftop plant: a seeded lateral offset keeps the roof from reading as a template.
    plant_h = max(3000, floor_mm)
    jitter = build.stream('plant').integer(-1, 1) * (top_w // 10)
    plant_y = top_d // 8
    build.box('plant', (top_w // 2, top_d * 4 // 10, plant_h), (jitter, plant_y, top_z + plant_h // 2), 'structure')

    if build.detail():
        for number, sign in enumerate((-1, 1)):
            build.cylinder('canopy/col:%d' % number, (400, 400, CANOPY_HEIGHT_MM),
                           (sign * (canopy_w // 2 - 400), -front - CANOPY_PROJECTION_MM + 400, CANOPY_HEIGHT_MM // 2),
                           'accent')
        chiller = max(1000, min(top_w, top_d) // 5)
        chiller_h = plant_h * 2 // 3 // 2 * 2      # even, so that a centre at chiller_h // 2 keeps the base on the roof
        for number, sign in enumerate((-1, 1)):
            build.cylinder('plant/chiller:%d' % number, (chiller, chiller, chiller_h),
                           (sign * (top_w // 4), -(top_d // 4), top_z + chiller_h // 2), 'structure')
        total = top_z + plant_h
        mast_h = max(6000, min(30_000, total // 12)) // 1000 * 1000
        build.cylinder('plant/mast', (300, 300, mast_h), (jitter, plant_y, top_z + plant_h + mast_h // 2), 'accent')
        build.box('crown', (top_w + 300, top_d + 300, 300), (0, 0, top_z - 150), 'light', cls='detail')

        # ---- window lattices -------------------------------------------------
        build.group('wall', (0, 0, 0), rotation=quaternion('x', 90))
        pane_w_pct, pane_h_pct = STYLES[style]
        pane_w, pane_h = bay * pane_w_pct // 100, band * pane_h_pct // 100
        lit_w, lit_h = pane_w * 80 // 100, pane_h * 80 // 100
        # Prototype frame: local x is world x, local y is world z, local z is world -y.
        first_x = _cell_x(plan['bays_x'], bay, 0)
        first_z = podium_h + band // 2
        build.box('pane/dark', (pane_w, pane_h, PANE_MM), (first_x, first_z, depth // 2 + PANE_MM // 2), 'glass',
                  parent='wall', cls='detail')
        slab_t = max(100, min(300, band // 10))
        overhang = 300 if style == 'curtain_wall' else 150
        build.box('slab/proto', (width + 2 * overhang, slab_t, depth + 2 * overhang), (0, podium_h, 0), 'accent',
                  parent='wall', cls='detail')
        build.grid('slab/copies', 'slab/proto', 1, rows_shaft, (1000, band), (0, 0, podium_h + band),
                   rotation=quaternion('x', 90))

        shaft_section = (width, depth, plan['bays_x'], plan['bays_y'])
        full = lambda rows: (lambda face, n: [(i, j) for j in range(rows) for i in range(n)])
        _lattice_faces(build, 'shaft', 'pane/dark', 'dark', plan, rows_shaft, podium_h, shaft_section, PANE_MM,
                       full(rows_shaft), (0, 0))
        if rows_tier:
            tier_section = (tier_w, tier_d, plan['tier_x'], plan['tier_y'])
            _lattice_faces(build, 'tier', 'pane/dark', 'dark', plan, rows_tier, podium_h + shaft_h, tier_section,
                           PANE_MM, full(rows_tier), None)

        if lit is not None:
            stride_i = lit[0]
            stride_j = plan['stride_rows'] if lit[1] > 1 else 1

            def sublattice(tag, rows):
                def cells(face, n):
                    stream = build.stream('lit', tag, face)
                    off_i = stream.integer(0, min(stride_i, n) - 1)
                    off_j = stream.integer(0, min(stride_j, rows) - 1)
                    return [(i, j) for j in range(off_j, rows, stride_j) for i in range(off_i, n, stride_i)]
                return cells

            shaft_cells = sublattice("shaft", rows_shaft)
            first = min(shaft_cells(0, plan['bays_x']), key=lambda c: (c[1], c[0]))
            build.box('pane/lit', (lit_w, lit_h, LIT_PANE_MM),
                      (_cell_x(plan['bays_x'], bay, first[0]), podium_h + first[1] * band + band // 2,
                       depth // 2 + LIT_PANE_MM // 2), 'light', parent='wall', cls='detail')
            _lattice_faces(build, 'shaft', 'pane/lit', 'lit', plan, rows_shaft, podium_h, shaft_section, LIT_PANE_MM,
                           shaft_cells, first)
            if rows_tier:
                _lattice_faces(build, 'tier', 'pane/lit', 'lit', plan, rows_tier, podium_h + shaft_h, tier_section,
                               LIT_PANE_MM, sublattice("tier", rows_tier), None)
    return {'rows': rows_shaft + rows_tier, 'windows': build.cost['instances']}


PREVIEW_PALETTE = {
    'structure': {'base_color': [0.62, 0.58, 0.52], 'metallic': 0.05, 'roughness': 0.7, 'emission_color': [0, 0, 0],
                  'emission_strength': 0},
    'glass': {'base_color': [0.05, 0.16, 0.28], 'metallic': 0.5, 'roughness': 0.15, 'emission_color': [0, 0, 0],
              'emission_strength': 0},
    'light': {'base_color': [0.6, 0.45, 0.2], 'metallic': 0, 'roughness': 0.4, 'emission_color': [1.0, 0.62, 0.25],
              'emission_strength': 2.2},
    'accent': {'base_color': [0.75, 0.72, 0.65], 'metallic': 0.6, 'roughness': 0.35, 'emission_color': [0, 0, 0],
               'emission_strength': 0},
}
