"""transport_corridor.v1 — an elevated maglev or road corridor with an optional island station.

One deck runs along X on a row of linked pylons with hammerhead caps. Two parapet
walls close the edges, guide rails (maglev) or lane lines (road) mark the lanes,
and staggered lamp posts carry emissive heads. Trains or convoys are a few linked
cars: every car part is one prototype plus a few ``grid_instances``, covered
exactly by ``lattice_cover``. Trains occupy whole slots of a lane lattice, so two
trains never share a cell, and with a station one train always stands at the
island platform. The station is an island platform on the deck centre line with
columns, a canopy and a light strip.

Structural blockout only: boxes, cylinders (maglev tubes, lamp posts), spheres
(lamp heads) and planes (lane lines); it is not an engineering design.
"""
from .core import closed_params, lattice_cover, quaternion, require, tall

OP = 'transport_corridor.v1'
ROLES = ('deck', 'structure', 'vehicle', 'light', 'accent')
LAYER = 'ground'
PARAMS = {
    'spans': ('int', 3, 8),               # pylon spans; pylons = spans + 1
    'span_m': ('int', 20, 50),            # pylon spacing
    'deck_height_m': ('int', 6, 20),      # driving surface above ground
    'vehicles': ('int', 1, 4),            # trains or convoys
    'cars': ('int', 1, 3),                # linked cars per train or convoy
    'mode': ('enum', ('maglev', 'road')),
    'station': ('bool',),
}
PREVIEW_PALETTE = {
    'deck': dict(base_color=[0.14, 0.15, 0.17], metallic=0.0, roughness=0.85, emission_color=[0, 0, 0], emission_strength=0),
    'structure': dict(base_color=[0.62, 0.6, 0.56], metallic=0.0, roughness=0.7, emission_color=[0, 0, 0], emission_strength=0),
    'vehicle': dict(base_color=[0.9, 0.92, 0.95], metallic=0.2, roughness=0.3, emission_color=[0, 0, 0], emission_strength=0),
    'light': dict(base_color=[0.4, 0.7, 0.9], metallic=0.0, roughness=0.4, emission_color=[0.45, 0.8, 1], emission_strength=6),
    'accent': dict(base_color=[0.95, 0.55, 0.08], metallic=0.1, roughness=0.5, emission_color=[0, 0, 0], emission_strength=0),
}
WALL_W = 800        # parapet thickness
END_MM = 6000       # deck overhang beyond the first and last pylon
CAP_H = 1400        # hammerhead height
_MODES = {
    'maglev': dict(lanes=2, lane=6400, car_len=12000, pitch=13000, half=5600, deck_t=1200, wall_h=900, plat_half=1500,
                   plat_h=1100, roof_gap=5000, roof_half=2500, col=2400, rail_h=250),
    'road': dict(lanes=4, lane=4800, car_len=4600, pitch=6000, half=9100, deck_t=1400, wall_h=800, plat_half=1200,
                 plat_h=1000, roof_gap=4200, roof_half=2200, col=3000, rail_h=0),
}


def _deck_len(params):
    return params['spans'] * params['span_m'] * 1000 + 2 * END_MM


def _cells(params):
    """(cells per lane, train slot width in cells, slots per lane)."""
    mode = _MODES[params['mode']]
    n = (_deck_len(params) - 2000) // mode['pitch']
    width = params['cars'] + 1
    return n, width, (n + 1) // width


def check(params):
    closed_params(params, PARAMS)
    mode = _MODES[params['mode']]
    _, _, slots = _cells(params)
    require(params['vehicles'] <= mode['lanes'] * slots, 'GENERATOR_PARAM_RANGE', 'vehicles do not fit the deck')
    return params


def footprint_mm(params):
    return _deck_len(params), 2 * _MODES[params['mode']]['half']


def _cover(build, role, cells, pitch, cell_at, make, off, z_mm):
    """One prototype at the first cell plus linked copies on every other cell, exactly once."""
    prototype, grids = lattice_cover(cells, max_stride=max(1, 100_000 // max(pitch)))
    x, y = cell_at(prototype)
    make(role, (x + off, y, z_mm))
    for n, (i0, j0, count_i, count_j, stride_i, stride_j) in enumerate(grids):
        gx, gy = cell_at((i0, j0))
        build.grid('%s/copies:%d' % (role, n), role, count_i, count_j,
                   (max(1, stride_i * pitch[0]), max(1, stride_j * pitch[1])), (gx + off, gy, z_mm))


def _train_cells(build, params, mode):
    """Cells (index along the deck, lane) of every car; trains own whole slots."""
    n, width, slots = _cells(params)
    cars = params['cars']
    leftover = n - (slots * width - 1)
    offset = build.stream('slots', 'offset').integer(0, leftover)
    pairs = [(lane, slot) for lane in range(mode['lanes']) for slot in range(slots)]
    chosen = []
    if params['station']:
        dock = min(range(slots), key=lambda k: (abs(2 * (offset + k * width) + cars - 1 - (n - 1)), k))
        inner = (mode['lanes'] // 2 - 1, mode['lanes'] // 2)
        lane = build.stream('slots', 'dock').choice(inner)
        chosen.append((lane, dock))
        pairs.remove((lane, dock))
    rest = build.stream('slots', 'rest').shuffled(pairs)
    chosen += rest[:params['vehicles'] - len(chosen)]
    return {(offset + slot * width + c, lane) for lane, slot in chosen for c in range(cars)}


def generate(build, params):
    check(params)
    m = _MODES[params['mode']]
    spans, span = params['spans'], params['span_m'] * 1000
    top = params['deck_height_m'] * 1000
    length = _deck_len(params)
    half = m['half']
    dim, sx = tall(length)
    pylon_x = [-spans * span // 2 + i * span for i in range(spans + 1)]
    rails = params['mode'] == 'maglev'

    # Deck and pylons: the pylon column runs from the ground to the hammerhead cap.
    build.box('deck', (dim, 2 * half, m['deck_t']), (0, 0, top - m['deck_t'] // 2), 'deck', scale=(sx, 1, 1))
    column = top - m['deck_t'] - CAP_H
    build.box('pylon', (m['col'], m['col'], column), (pylon_x[0], 0, column // 2), 'structure')
    build.grid('pylon/copies', 'pylon', spans, 1, (span, 1000), (pylon_x[1], 0, column // 2))

    station_len = params['cars'] * m['pitch'] + 4000
    if params['station']:
        build.box('station/platform', (station_len, 2 * m['plat_half'], m['plat_h']), (0, 0, top + m['plat_h'] // 2), 'deck')
        build.box('station/roof', (station_len + 2000, 2 * m['roof_half'], 300), (0, 0, top + m['roof_gap'] + 150), 'accent')

    if build.lod == 'impostor':
        return {'pylons': spans + 1, 'vehicles': 0, 'cars': 0, 'lamps': 0}

    wall_y = half - WALL_W // 2
    build.box('wall:a', (dim, WALL_W, m['wall_h']), (0, -wall_y, top + m['wall_h'] // 2), 'structure', scale=(sx, 1, 1))
    build.box('wall:b', (dim, WALL_W, m['wall_h']), (0, wall_y, top + m['wall_h'] // 2), 'structure', scale=(sx, 1, 1))
    if params['station']:
        height = m['roof_gap'] - m['plat_h']
        count = max(2, (station_len - 2000) // 12000 + 1)
        pitch = (station_len - 3000) // (count - 1) // 100 * 100
        x0 = -(count - 1) * pitch // 2
        build.box('station/column', (400, 400, height), (x0, 0, top + m['plat_h'] + height // 2), 'structure')
        build.grid('station/column/copies', 'station/column', count - 1, 1, (pitch, 1000),
                   (x0 + pitch, 0, top + m['plat_h'] + height // 2))

    # Vehicles: lane lattice, cars of one train on neighbouring cells.
    n, _, _ = _cells(params)
    cells = _train_cells(build, params, m)
    px = m['pitch']
    x_first = -(n - 1) * px // 2
    lanes = m['lanes']

    def cell_at(cell):
        return x_first + cell[0] * px, (2 * cell[1] - (lanes - 1)) * m['lane'] // 2

    pitch = (px, m['lane'])
    if rails:
        base = top + m['rail_h']
        centre = base + 1500
        tube = quaternion('y', 90)
        _cover(build, 'car/body', cells, pitch, cell_at,
               lambda role, at: build.cylinder(role, (3000, 3000, m['car_len']), at, 'vehicle', rotation=tube), 0, centre)
    else:
        _cover(build, 'car/body', cells, pitch, cell_at,
               lambda role, at: build.box(role, (m['car_len'], 2000, 1100), at, 'vehicle'), 0, top + 550)

    if build.detail():
        # Pylon hammerheads.
        cap_w = half * 2 * 7 // 10
        cap_z = top - m['deck_t'] - CAP_H // 2
        build.box('cap', (m['col'] + 800, cap_w, CAP_H), (pylon_x[0], 0, cap_z), 'structure')
        build.grid('cap/copies', 'cap', spans, 1, (span, 1000), (pylon_x[1], 0, cap_z))
        # Guide rails (maglev) or lane lines (road) on the lane lattice.
        if rails:
            _cover(build, 'rail', {(0, j) for j in range(lanes)}, (1000, m['lane']),
                   lambda c: (0, (2 * c[1] - (lanes - 1)) * m['lane'] // 2),
                   lambda role, at: build.box(role, (dim, 600, m['rail_h']), at, 'accent', scale=(sx, 1, 1)), 0,
                   top + m['rail_h'] // 2)
        else:
            edge = m['lane']
            _cover(build, 'lane-line', {(0, 0), (0, 1)}, (1000, 2 * edge),
                   lambda c: (0, (2 * c[1] - 1) * edge),
                   lambda role, at: build.plane(role, (dim, 150), at, 'accent', scale=(sx, 1, 1)), 0, top + 20)
        # Glass: a lit band around a maglev tube, a cabin on a road vehicle.
        if rails:
            _cover(build, 'car/glass', cells, pitch, cell_at,
                   lambda role, at: build.box(role, (m['car_len'] - 2000, 3040, 500), at, 'light', cls='detail'), 0,
                   centre + 200)
        else:
            _cover(build, 'car/glass', cells, pitch, cell_at,
                   lambda role, at: build.box(role, (2400, 1800, 750), at, 'light'), -300, top + 1100 + 375)
        # Staggered lamp posts at the pylons: even pylons on one edge, odd pylons on the other.
        lamp = {(i, i % 2) for i in range(spans + 1)}

        def lamp_at(cell):
            return pylon_x[cell[0]], (2 * cell[1] - 1) * wall_y

        post_z = top + m['wall_h'] + 2750
        _cover(build, 'lamp/post', lamp, (span, 2 * wall_y), lamp_at,
               lambda role, at: build.cylinder(role, (400, 400, 5500), at, 'structure'), 0, post_z)
        _cover(build, 'lamp/head', lamp, (span, 2 * wall_y), lamp_at,
               lambda role, at: build.sphere(role, (800, 800, 800), at, 'light', scale=(1.6, 1, 0.7)), 0,
               top + m['wall_h'] + 5500 + 280)
        if params['station']:
            build.box('station/strip', (station_len - 2000, 600, 100), (0, 0, top + m['roof_gap'] - 50), 'light', cls='detail')
    return {'pylons': spans + 1, 'vehicles': params['vehicles'], 'cars': params['vehicles'] * params['cars'],
            'lamps': spans + 1 if build.detail() else 0}
