"""interior_room.v1 — a furnished room that a camera can look into.

The room is open towards -Y (the front) and has no ceiling: a floor slab, a back
wall (+Y) with a door or window opening, two side walls, an overhead beam,
optional free-standing columns, a table with seats made from linked grids, a
shelving unit whose boards are a vertical lattice, ceiling-height cove light
strips and pendant lamps. The interior lies at x in [-width/2, width/2],
y in [-depth/2, depth/2] and z from 0 (the floor top) to the wall height.

Levels of detail: ``impostor`` is the shell (floor and walls), ``proxy`` adds the
table, seats, columns and the shelving carcass, ``detail`` adds seat backs, the
rug, shelf boards, the opening's door leaf or glowing pane, the beam, pendants
and cove strips.

Structural blockout only; not photoreal interior design.
"""
from .core import closed_params, multiply, quaternion, require

OP = 'interior_room.v1'
ROLES = ('floor', 'wall', 'furniture', 'light', 'accent')
LAYER = 'structure'
PARAMS = {
    'width_m': ('int', 7, 20),
    'depth_m': ('int', 6, 20),
    'height_m': ('int', 3, 8),
    'seats': ('int', 2, 12),          # even: half on each long side of the table
    'columns': ('int', 0, 4),         # 0, 2 or 4
    'lamps': ('int', 1, 4),           # pendant lamps on the overhead beam
    'style': ('enum', ('office', 'dining', 'lounge')),
    'opening': ('enum', ('door', 'window')),
}
WALL_MM = 300
FLOOR_MM = 200
# Per style: seat pitch, seat width (x), seat depth (y), seat height, table height, table depth, shelf boards, board pitch.
STYLES = {
    'office': dict(pitch=700, seat_w=480, seat_d=480, seat_h=450, table_h=750, table_d=1400, boards=5, board_pitch=450),
    'dining': dict(pitch=750, seat_w=450, seat_d=450, seat_h=460, table_h=760, table_d=1000, boards=3, board_pitch=700),
    'lounge': dict(pitch=900, seat_w=700, seat_d=650, seat_h=380, table_h=420, table_d=1200, boards=4, board_pitch=500),
}
SHELF_DEPTH = 360
BACK_PANEL = 40
BOARD_MM = 40
OPENING_WIDTH = {'door': 1400, 'window': 3000}


def _table_length(params):
    style = STYLES[params['style']]
    return max(2400, params['seats'] // 2 * style['pitch'] + 400)


def check(params):
    closed_params(params, PARAMS)
    require(params['seats'] % 2 == 0, 'GENERATOR_PARAM_RANGE', 'seats must be even')
    require(params['columns'] in (0, 2, 4), 'GENERATOR_PARAM_RANGE', 'columns must be 0, 2 or 4')
    style = STYLES[params['style']]
    width, depth = params['width_m'] * 1000, params['depth_m'] * 1000
    require(width >= _table_length(params) + 4000, 'GENERATOR_PARAM_RANGE', 'table does not fit the room width')
    require(depth >= style['table_d'] + 2 * (100 + style['seat_d']) + 2400, 'GENERATOR_PARAM_RANGE',
            'table does not fit the room depth')
    require(params['lamps'] * 1000 <= width - 2000, 'GENERATOR_PARAM_RANGE', 'lamps do not fit the beam')
    return params


def footprint_mm(params):
    return params['width_m'] * 1000 + 2 * WALL_MM, params['depth_m'] * 1000 + 2 * WALL_MM


def generate(build, params):
    check(params)
    style = STYLES[params['style']]
    width, depth, height = params['width_m'] * 1000, params['depth_m'] * 1000, params['height_m'] * 1000
    half_w, half_d = width // 2, depth // 2
    t = WALL_MM
    kind = params['opening']

    # ---- shell ---------------------------------------------------------------
    build.box('floor', (width + 2 * t, depth + t, FLOOR_MM), (0, t // 2, -FLOOR_MM // 2), 'floor', cls='surface')
    for name, sign in (('left', -1), ('right', 1)):
        build.box('wall/' + name, (t, depth + t, height), (sign * (half_w + t // 2), t // 2, height // 2), 'wall')
    opening_w = OPENING_WIDTH[kind]
    reach = (half_w - opening_w // 2 - 1500) // 100 * 100
    centre = build.stream('opening').integer(-reach // 100, reach // 100) * 100
    back_y = half_d + t // 2
    left_w = half_w + centre - opening_w // 2
    right_w = half_w - centre - opening_w // 2
    build.box('wall/back:left', (left_w, t, height), (-half_w + left_w // 2, back_y, height // 2), 'wall')
    build.box('wall/back:right', (right_w, t, height), (half_w - right_w // 2, back_y, height // 2), 'wall')
    if kind == 'door':
        opening_bottom, opening_h = 0, 2200
    else:
        opening_bottom, opening_h = 900, min(2000, height - 1500)
    lintel = height - opening_bottom - opening_h
    build.box('wall/back:lintel', (opening_w, t, lintel), (centre, back_y, opening_bottom + opening_h + lintel // 2), 'wall')
    if opening_bottom:
        build.box('wall/back:sill', (opening_w, t, opening_bottom), (centre, back_y, opening_bottom // 2), 'wall')
    if build.lod == 'impostor':
        return {'seats': 0}

    # ---- table and seats -------------------------------------------------------
    table_l, table_d, table_h = _table_length(params), style['table_d'], style['table_h']
    top_t = 60
    build.box('table/top', (table_l, table_d, top_t), (0, 0, table_h - top_t // 2), 'furniture')
    for number, sign in enumerate((-1, 1)):
        build.box('table/leg:%d' % number, (80, table_d - 200, table_h - top_t),
                  (sign * (table_l // 2 - 400), 0, (table_h - top_t) // 2), 'furniture')
    per_side = params['seats'] // 2
    pitch = style['pitch']
    row_y = table_d // 2 + 100 + style['seat_d'] // 2
    first_x = -(per_side - 1) * pitch // 2

    def row(role, size, z, y_offset, material):
        """Side A (-Y): prototype in the first cell plus a grid for the rest. Side B (+Y): a full grid."""
        build.box(role, size, (first_x, -row_y + y_offset, z), material)
        if per_side > 1:
            build.grid(role + '/copies:a', role, per_side - 1, 1, (pitch, 1000), (first_x + pitch, -row_y + y_offset, z))
        build.grid(role + '/copies:b', role, per_side, 1, (pitch, 1000), (first_x, row_y - y_offset, z))

    row('seat', (style['seat_w'], style['seat_d'], style['seat_h']), style['seat_h'] // 2, 0, 'furniture')
    if build.detail():
        back_h = 450
        back_offset = style['seat_d'] // 2 - 30
        # Backs sit on the outer edge of each seat, touching the seat top.
        row('seat/back', (style['seat_w'], 60, back_h), style['seat_h'] + back_h // 2, -back_offset, 'furniture')

    # ---- columns ---------------------------------------------------------------
    corners = ((-1, -1), (1, -1), (-1, 1), (1, 1))
    for number in range(params['columns']):
        sx, sy = corners[number]
        build.cylinder('column:%d' % number, (400, 400, height), (sx * (half_w - 900), sy * (half_d - 800), height // 2),
                       'wall')

    # ---- shelving: carcass in proxy, boards as a vertical lattice in detail ----------
    side = build.stream('shelf').choice((-1, 1))   # +1 on the left wall, -1 on the right
    length = min(depth - 3000, 4000)
    boards = style['boards']
    shelf_h = BOARD_MM + (boards - 1) * style['board_pitch']
    wall_x = -side * half_w                        # inner face of the wall that carries the shelf
    inward = side                                  # +X for the left wall, -X for the right wall
    carcass_x = wall_x + inward * (BACK_PANEL + SHELF_DEPTH // 2)
    build.box('shelf/back', (BACK_PANEL, length, shelf_h), (wall_x + inward * (BACK_PANEL // 2), 0, shelf_h // 2), 'furniture')
    for number, y_sign in enumerate((-1, 1)):
        build.box('shelf/up:%d' % number, (SHELF_DEPTH, BOARD_MM, shelf_h),
                  (carcass_x, y_sign * (length // 2 - BOARD_MM // 2), shelf_h // 2), 'furniture')
    if build.detail():
        rotation = multiply(quaternion('z', 90 * side), quaternion('x', 90))
        build.group('shelf/frame', (0, 0, 0), rotation=rotation)
        # World (x, y, z) maps to this group's local (side*y, z, side*x).
        build.box('shelf/board', (length - 2 * BOARD_MM, BOARD_MM, SHELF_DEPTH),
                  (0, BOARD_MM // 2, side * carcass_x), 'furniture', parent='shelf/frame')
        if boards > 1:
            build.grid('shelf/board/copies', 'shelf/board', 1, boards - 1, (1000, style['board_pitch']),
                       (carcass_x, 0, BOARD_MM // 2 + style['board_pitch']), rotation=rotation)

        # ---- rug, overhead beam, cove strips, pendant lamps ------------------------
        build.box('rug', (table_l + 1600, table_d + 2 * (100 + style['seat_d']) + 1000, 20), (0, 0, 10), 'accent', cls='detail')
        beam = 250
        build.box('beam', (width, beam, beam), (0, 0, height - beam // 2), 'wall')
        for number, sign in enumerate((-1, 1)):
            build.box('cove:%d' % number, (40, depth - 200, 100),
                      (sign * (half_w - 20), 0, height - beam - 50), 'light', cls='detail')
        lamps = params['lamps']
        spacing = min(2500, (width - 2000) // lamps)
        cord = 900
        first_lamp = -(lamps - 1) * spacing // 2
        lamp_z = height - beam - cord - 200
        for role, size, z, material, shape in (('lamp/cord', (60, 60, cord), height - beam - cord // 2, 'accent', 'cylinder'),
                                               ('lamp', (400, 400, 400), lamp_z, 'light', 'sphere')):
            make = build.cylinder if shape == 'cylinder' else build.sphere
            make(role, size, (first_lamp, 0, z), material)
            if lamps > 1:
                build.grid(role + '/copies', role, lamps - 1, 1, (spacing, 1000), (first_lamp + spacing, 0, z))

        # ---- the opening itself --------------------------------------------------
        if kind == 'door':
            build.box('opening/leaf', (opening_w - 200, 80, opening_h - 100), (centre, back_y, (opening_h - 100) // 2),
                      'accent', cls='detail')
        else:
            build.box('opening/pane', (opening_w - 200, 40, opening_h - 200),
                      (centre, back_y, opening_bottom + opening_h // 2), 'light', cls='detail')
    return {'seats': params['seats']}


PREVIEW_PALETTE = {
    'floor': {'base_color': [0.42, 0.30, 0.2], 'metallic': 0, 'roughness': 0.55, 'emission_color': [0, 0, 0],
              'emission_strength': 0},
    'wall': {'base_color': [0.62, 0.6, 0.56], 'metallic': 0, 'roughness': 0.85, 'emission_color': [0, 0, 0],
             'emission_strength': 0},
    'furniture': {'base_color': [0.55, 0.32, 0.15], 'metallic': 0, 'roughness': 0.5, 'emission_color': [0, 0, 0],
                  'emission_strength': 0},
    'light': {'base_color': [0.9, 0.8, 0.6], 'metallic': 0, 'roughness': 0.4, 'emission_color': [1.0, 0.82, 0.5],
              'emission_strength': 4},
    'accent': {'base_color': [0.12, 0.28, 0.45], 'metallic': 0.2, 'roughness': 0.5, 'emission_color': [0, 0, 0],
               'emission_strength': 0},
}
