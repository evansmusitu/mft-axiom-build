"""spacecraft.v1 — a modular ship laid out along +X (stern at -X, bow at +X).

Hull segments alternate between the ``hull`` and ``accent`` roles and are placed
as two linked lattices. Aft of the hull sits an engine cluster: a grid of
cylinders, each with an emissive nozzle disc. Solar or radiator panels are thin
boxes on a lattice at both flanks. The bridge, the rotating habitat (a torus
with two spokes), the antenna and the surface detail depend on the class.

The ship floats, so there is no stage floor. Lengths are integer millimetres and
every angle comes from the table in ``core.quaternion``. Solid parts only touch;
the habitat ring and its spokes and the small lights are decoration.

Blockout quality: primitives and linked instancing, no modelling of real craft.
"""
from math import isqrt

from .core import closed_params, lattice_cover, quaternion, require, tall

OP = 'spacecraft.v1'
ROLES = ('hull', 'panel', 'engine', 'light', 'accent')
LAYER = 'air'
STAGE_FLOOR = False
PARAMS = {
    'ship_class': ('enum', ('freighter', 'explorer', 'carrier')),
    'hull_segments': ('int', 2, 6),
    'segment_length_m': ('int', 10, 30),
    'beam_m': ('int', 6, 16),
    'engine_rows': ('int', 1, 3),
    'engine_cols': ('int', 1, 4),
    'panel_pairs': ('int', 0, 3),
    'habitat': ('bool',),
    'antenna': ('bool',),
}

PREVIEW_PALETTE = {
    'hull': {'base_color': [0.55, 0.58, 0.62], 'metallic': 0.4, 'roughness': 0.45, 'emission_color': [0, 0, 0],
             'emission_strength': 0},
    'panel': {'base_color': [0.05, 0.12, 0.35], 'metallic': 0.6, 'roughness': 0.25, 'emission_color': [0, 0, 0],
              'emission_strength': 0},
    'engine': {'base_color': [0.22, 0.23, 0.26], 'metallic': 0.7, 'roughness': 0.4, 'emission_color': [0, 0, 0],
               'emission_strength': 0},
    'light': {'base_color': [0.3, 0.2, 0.05], 'metallic': 0, 'roughness': 0.4, 'emission_color': [1, 0.75, 0.3],
              'emission_strength': 8},
    'accent': {'base_color': [0.8, 0.32, 0.1], 'metallic': 0.3, 'roughness': 0.5, 'emission_color': [0, 0, 0],
               'emission_strength': 0},
}

Y_AXIS = quaternion('y', 90)
PANEL_THICKNESS = 150


def check(params):
    closed_params(params, PARAMS)
    require(params['panel_pairs'] <= params['hull_segments'], 'GENERATOR_PARAM_RANGE', 'more panel pairs than segments')
    require(not params['habitat'] or params['hull_segments'] >= 3, 'GENERATOR_PARAM_RANGE',
            'a habitat ring needs at least three segments')
    return params


def _layout(params):
    """Every integer length of the ship in ship coordinates (x from the aft hull face, y and z about the axis)."""
    beam = params['beam_m'] * 1000
    kind = params['ship_class']
    n = params['hull_segments']
    seg = params['segment_length_m'] * 1000
    if kind == 'freighter':
        width, height, shape = beam, beam * 9 // 10, 'box'
    elif kind == 'explorer':
        width, height, shape = beam, beam, 'cylinder'
    else:
        width, height, shape = beam * 18 // 10, beam * 55 // 100, 'box'
    width, height = width // 2 * 2, height // 2 * 2   # even, so that stacked parts touch exactly
    rows, cols = params['engine_rows'], params['engine_cols']
    pitch = min(width // cols, height // rows, beam * 6 // 10) // 2 * 2
    engine = pitch * 86 // 100
    engine_len = min(100_000, max(2 * engine, 1000)) // 2 * 2
    nozzle_len = max(300, engine // 6) // 2 * 2
    total = n * seg
    bow = beam * 7 // 10 if kind == 'explorer' else 0
    pairs = params['panel_pairs']
    spacing = total * 40 // 100 // pairs if pairs else 0
    panel_w = min(12_000, spacing * 7 // 10) if pairs else 0
    panel_l = min(30_000, max(4000, width * 13 // 10))
    x_lo = -(engine_len + nozzle_len)
    x_hi = total + bow
    half_y = width // 2 + (panel_l if pairs else 0)
    span = x_hi - x_lo
    span += span % 2
    return {'beam': beam, 'kind': kind, 'n': n, 'seg': seg, 'width': width, 'height': height, 'shape': shape,
            'rows': rows, 'cols': cols, 'pitch': pitch, 'engine': engine, 'engine_len': engine_len,
            'nozzle_len': nozzle_len, 'total': total, 'bow': bow, 'pairs': pairs, 'spacing': spacing,
            'panel_w': panel_w, 'panel_l': panel_l, 'span': span, 'half_y': half_y, 'shift': -x_lo - span // 2}


def footprint_mm(params):
    lay = _layout(params)
    return lay['span'], 2 * lay['half_y']


def _lattice(build, role, cells, pitch, at, make, *, parent='root'):
    """A prototype at the first cell plus linked copies on every other cell, each cell covered exactly once."""
    px, py = pitch
    prototype, grids = lattice_cover(cells, max_stride=max(1, 100_000 // max(px, py)))
    make(role, at(prototype))
    for index, (i0, j0, count_i, count_j, stride_i, stride_j) in enumerate(grids):
        build.grid('%s/copies:%d' % (role, index), role, count_i, count_j, (max(1, stride_i * px), max(1, stride_j * py)),
                   at((i0, j0)), parent=parent)


def _hull(build, lay, phase):
    n, seg, width, height = lay['n'], lay['seg'], lay['width'], lay['height']
    shift = lay['shift']
    for parity_role, parity in (('seg:hull', phase), ('seg:accent', 1 - phase)):
        cells = [(i, 0) for i in range(n) if i % 2 == parity]

        def make(role, at, role_name=parity_role):
            if lay['shape'] == 'cylinder':
                build.cylinder(role, (width, width, seg), at, 'hull' if role_name == 'seg:hull' else 'accent',
                               rotation=Y_AXIS)
            else:
                build.box(role, (seg, width, height), at, 'hull' if role_name == 'seg:hull' else 'accent')
        _lattice(build, parity_role, cells, (seg, width),
                 lambda cell: (shift + seg // 2 + cell[0] * seg, 0, 0), make)


def _engines(build, lay, detail):
    rows, cols, pitch = lay['rows'], lay['cols'], lay['pitch']
    shift, engine, length, nozzle = lay['shift'], lay['engine'], lay['engine_len'], lay['nozzle_len']
    if build.lod == 'impostor':
        build.box('engine:block', (length, cols * pitch, rows * pitch), (shift - length // 2, 0, 0), 'engine')
        return
    # The frame turns local Z (the cylinder axis) onto +X; local X and Y span the cluster plane.
    frame = build.group('engine:frame', (shift, 0, 0), rotation=Y_AXIS)
    cells = [(i, j) for i in range(rows) for j in range(cols)]

    def at(z):
        return lambda cell: ((2 * cell[0] - (rows - 1)) * pitch // 2, (2 * cell[1] - (cols - 1)) * pitch // 2, z)

    _lattice(build, 'engine', cells, (pitch, pitch), at(-length // 2),
             lambda role, where: build.cylinder(role, (engine, engine, length), where, 'engine', parent=frame), parent=frame)
    disc = engine * 80 // 100
    _lattice(build, 'nozzle', cells, (pitch, pitch), at(-length - nozzle // 2),
             lambda role, where: build.cylinder(role, (disc, disc, nozzle), where, 'light', parent=frame), parent=frame)


def _panels(build, lay):
    pairs, spacing, panel_w, panel_l, width = lay['pairs'], lay['spacing'], lay['panel_w'], lay['panel_l'], lay['width']
    shift = lay['shift']
    offset = width // 2 + panel_l // 2
    if build.lod == 'impostor':
        length = spacing * (pairs - 1) + panel_w
        for side in (0, 1):
            build.box('wing:%d' % side, (length, panel_l, PANEL_THICKNESS),
                      (shift + spacing * (pairs + 1) // 2, (2 * side - 1) * offset, 0), 'panel')
        return
    cells = [(p, s) for p in range(pairs) for s in (0, 1)]
    _lattice(build, 'panel', cells, (spacing, 2 * offset),
             lambda cell: (shift + spacing * (cell[0] + 1), (2 * cell[1] - 1) * offset, 0),
             lambda role, at: build.box(role, (panel_w, panel_l, PANEL_THICKNESS), at, 'panel'))


def _bridge(build, lay):
    kind, shift, seg, total = lay['kind'], lay['shift'], lay['seg'], lay['total']
    width, height, beam = lay['width'], lay['height'], lay['beam']
    if kind == 'freighter':
        trim = build.stream('bridge', 'trim')
        length, cab_w, cab_h = seg * trim.integer(38, 50) // 100, width * trim.integer(50, 62) // 100, height * trim.integer(40, 52) // 200 * 2
        x = shift + total - seg // 10 - length // 2
        build.box('bridge/cabin', (length, cab_w, cab_h), (x, 0, height // 2 + cab_h // 2), 'accent')
        if build.detail():
            build.box('bridge/windows', (200, cab_w * 80 // 100, max(200, cab_h * 30 // 100)),
                      (x + length // 2, 0, height // 2 + cab_h * 62 // 100), 'light', cls='detail')
    elif kind == 'explorer':
        build.sphere('bridge/dome', (lay['bow'], beam, beam), (shift + total + lay['bow'] // 2, 0, 0), 'accent')
        if build.detail():
            build.box('bridge/visor', (300, beam * 55 // 100, max(200, beam * 12 // 100)),
                      (shift + total + lay['bow'] * 85 // 100, 0, beam * 14 // 100), 'light', cls='detail')
    else:
        trim = build.stream('bridge', 'trim')
        length, isl_w, isl_h = seg * 6 // 10, width * 16 // 100, height * trim.integer(130, 170) // 200 * 2
        x, y = shift + total * 30 // 100, width // 2 - isl_w // 2
        build.box('bridge/island', (length, isl_w, isl_h), (x, y, height // 2 + isl_h // 2), 'accent')
        mast = max(200, isl_w // 3)
        mast_h = max(500, beam * 4 // 10) // 2 * 2
        build.cylinder('bridge/mast', (mast, mast, mast_h), (x, y, height // 2 + isl_h + mast_h // 2), 'hull')
        if build.detail():
            build.box('bridge/windows', (200, isl_w * 80 // 100, max(200, isl_h * 15 // 100)),
                      (x + length // 2, y, height // 2 + isl_h * 78 // 100), 'light', cls='detail')


def _antenna(build, lay):
    shift, total, height, beam = lay['shift'], lay['total'], lay['height'], lay['beam']
    x = shift + total * 10 // 100
    mast = max(200, beam // 14)
    mast_h = beam * build.stream('antenna', 'mast').integer(40, 60) // 200 * 2
    dish = beam * 7 // 10 // 2 * 2
    build.cylinder('antenna/mast', (mast, mast, mast_h), (x, 0, height // 2 + mast_h // 2), 'hull')
    build.sphere('antenna/dish', (max(300, dish // 7), dish, dish), (x, 0, height // 2 + mast_h + dish // 2), 'accent')


def _habitat(build, lay):
    shift, total, width, height, beam = lay['shift'], lay['total'], lay['width'], lay['height'], lay['beam']
    tube = max(300, beam // 10)
    radius = isqrt((width // 2) ** 2 + (height // 2) ** 2) + tube + beam // 3
    x = shift + total * 62 // 100
    build.torus('habitat/ring', radius, tube, (x, 0, 0), 'accent', rotation=Y_AXIS, cls='detail')
    spoke = max(200, tube)
    build.box('habitat/spoke:y', (spoke, 2 * radius, spoke), (x, 0, 0), 'hull', cls='detail')
    build.box('habitat/spoke:z', (spoke, spoke, 2 * radius), (x, 0, 0), 'hull', cls='detail')


def _surface_detail(build, lay):
    """Detail level only: portholes, cargo containers, the carrier deck and its lights."""
    n, seg, width, height, beam, shift = lay['n'], lay['seg'], lay['width'], lay['height'], lay['beam'], lay['shift']
    kind = lay['kind']
    z_port = height * 15 // 100
    flank = width // 2 if lay['shape'] == 'box' else isqrt(max(1, (beam // 2) ** 2 - z_port ** 2))
    cells = [(i, s) for i in range(2 * n) for s in (0, 1)]
    _lattice(build, 'portholes', cells, (seg // 2, 2 * flank),
             lambda cell: (shift + seg // 4 + cell[0] * (seg // 2), (2 * cell[1] - 1) * (flank - 20), z_port),
             lambda role, at: build.box(role, (max(300, seg // 30), 120, max(200, height // 20)), at, 'light', cls='detail'))
    if kind == 'freighter':
        box_h = beam * 3 // 10 // 2 * 2
        side = width * 3 // 10
        cells = [(i, s) for i in range(n - 1) for s in (0, 1)]
        _lattice(build, 'cargo', cells, (seg, 2 * side),
                 lambda cell: (shift + seg // 2 + cell[0] * seg, (2 * cell[1] - 1) * side, height // 2 + box_h // 2),
                 lambda role, at: build.box(role, (seg * 8 // 10, width * 3 // 10, box_h), at, 'accent'))
    elif kind == 'carrier':
        d, s = tall(lay['total'])
        build.plane('deck', (d, width), (shift + lay['total'] // 2, 0, height // 2 + 20), 'hull', scale=(s, 1, 1))
        edge = width // 2 - 800
        cells = [(i, s) for i in range(2 * n) for s in (0, 1)]
        _lattice(build, 'deck:lights', cells, (seg // 2, 2 * edge),
                 lambda cell: (shift + seg // 4 + cell[0] * (seg // 2), (2 * cell[1] - 1) * edge, height // 2 + 70),
                 lambda role, at: build.box(role, (400, 300, 100), at, 'light', cls='detail'))


def generate(build, params):
    check(params)
    lay = _layout(params)
    phase = build.stream('hull', 'phase').integer(0, 1)
    _hull(build, lay, phase)
    _engines(build, lay, build.detail())
    _bridge(build, lay)
    if lay['pairs']:
        _panels(build, lay)
    if build.lod != 'impostor':
        if params['antenna']:
            _antenna(build, lay)
        if params['habitat']:
            _habitat(build, lay)
    if build.detail():
        _surface_detail(build, lay)
    return {'segments': lay['n'], 'engines': lay['rows'] * lay['cols'], 'panels': 2 * lay['pairs']}
