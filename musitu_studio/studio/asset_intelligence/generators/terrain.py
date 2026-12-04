"""terrain_tile.v1 — a seeded terraced landscape tile with a lake or river and a beach band.

A heightfield is built on an N x N cell lattice from integer value noise (coarse
random lattice, integer smoothstep interpolation) plus a landform profile, then
quantized to ``levels`` integer terrace levels. For every level the cells at or
above it are merged greedily into rectangles, and each rectangle becomes one box
one terrace step thick. The boxes of one cell therefore stack exactly from the
ground up to the cell's quantized top: no gaps and no overlaps. Water is a single
plane inside the lowest dry terrace, so it shows only where the land lies below
the water level and it can never sit above terrain.

Structural blockout only: stepped boxes and one plane, not an erosion model.
"""
from .core import GeneratorRejected, closed_params, require

OP = 'terrain_tile.v1'
ROLES = ('rock', 'soil', 'grass', 'sand', 'water')
LAYER = 'terrain'
PARAMS = {
    'landform': ('enum', ('hills', 'ridge', 'valley', 'island')),
    'cells': ('int', 6, 12),            # lattice cells per side
    'cell_m': ('int', 4, 32),           # side of one cell
    'levels': ('int', 3, 6),            # number of terrace levels (relief)
    'step_m': ('int', 1, 10),           # thickness of one terrace
    'water_level': ('int', 1, 4),       # terraces below this index are under water; the one at it is the beach
    'boulders': ('int', 0, 4),          # detail only: boulders on the highest terrace
}
STAGE_FLOOR = True
PREVIEW_PALETTE = {
    'rock': {'base_color': [0.42, 0.4, 0.38], 'metallic': 0, 'roughness': 0.9, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'soil': {'base_color': [0.28, 0.17, 0.09], 'metallic': 0, 'roughness': 0.95, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'grass': {'base_color': [0.16, 0.42, 0.1], 'metallic': 0, 'roughness': 0.85, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'sand': {'base_color': [0.78, 0.68, 0.42], 'metallic': 0, 'roughness': 0.9, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'water': {'base_color': [0.04, 0.22, 0.5], 'metallic': 0, 'roughness': 0.08, 'emission_color': [0.02, 0.12, 0.3],
              'emission_strength': 1.2},
}
RECT_CAP = 38            # terrace boxes at proxy and detail; keeps detail within 45 nodes with the stage
IMPOSTOR_BLOCKS = 3      # impostor lattice: 3 x 3 blocks
MAX_SMOOTHING = 3


def check(params):
    closed_params(params, PARAMS)
    require(params['water_level'] <= params['levels'] - 2, 'GENERATOR_PARAM_RANGE', 'water_level leaves no dry land')
    return params


def footprint_mm(params):
    side = params['cells'] * params['cell_m'] * 1000
    return side, side


# ---- integer heightfield ----------------------------------------------------
def _smooth(t):
    """Integer smoothstep: t in 0..1023 -> 0..1024."""
    return t * t * (3072 - 2 * t) // 1048576


def _noise(build, tag, n, g):
    """Value noise 0..1023 on an n x n lattice from a (g+1) x (g+1) random lattice."""
    stream = build.stream('noise', tag)
    lattice = [[stream.integer(0, 1023) for _ in range(g + 1)] for _ in range(g + 1)]
    pos = []
    for k in range(n):
        f = (2 * k + 1) * g * 1024 // (2 * n)
        pos.append((f // 1024, _smooth(f % 1024)))
    out = []
    for j in range(n):
        gy, sy = pos[j]
        row = []
        for i in range(n):
            gx, sx = pos[i]
            a = lattice[gy][gx] + (lattice[gy][gx + 1] - lattice[gy][gx]) * sx // 1024
            b = lattice[gy + 1][gx] + (lattice[gy + 1][gx + 1] - lattice[gy + 1][gx]) * sx // 1024
            row.append(a + (b - a) * sy // 1024)
        out.append(row)
    return out


def _blur(h, n):
    out = []
    for j in range(n):
        row = []
        for i in range(n):
            total = 0
            for dj in (-1, 0, 1):
                jj = min(n - 1, max(0, j + dj))
                for di in (-1, 0, 1):
                    total += h[jj][min(n - 1, max(0, i + di))]
            row.append(total // 9)
        out.append(row)
    return out


def _raw(build, params, mode):
    """Raw field. Mode 0 mixes two octaves; modes 1 and 2 keep only a 3x3 or 2x2 cell lattice, mode 3 a dome."""
    n = params['cells']
    coarse = _noise(build, 'coarse', n, 3 if mode < 2 else 2)
    if mode == 0:
        fine = _noise(build, 'fine', n, max(4, n // 3))
        base = [[(3 * coarse[j][i] + fine[j][i]) // 4 for i in range(n)] for j in range(n)]
    else:
        base = coarse
    form = params['landform']
    if form == 'hills' and mode < 3:
        return base
    if mode == 3:
        form = 'island'     # last resort: one smooth dome, always simple enough
    warp = _noise(build, 'warp', n, 2)
    out = []
    for j in range(n):
        dy = (2 * j + 1 - n) * 1024 // n
        row = []
        for i in range(n):
            dx = (2 * i + 1 - n) * 1024 // n
            if form == 'island':
                r2 = (dx * dx + dy * dy) // 1024
                row.append(3 * max(0, 1100 - r2) + base[j][i])
            else:
                u = abs(dx + (warp[j][i] - 512) // 2)
                if form == 'ridge':
                    row.append(3 * max(0, 1024 - u) + base[j][i])
                else:
                    row.append(3 * min(u, 1024) + base[j][i])
        out.append(row)
    return out


def _quantize(h, n, levels):
    low = min(min(row) for row in h)
    span = max(max(row) for row in h) - low
    require(span >= levels, 'GENERATOR_TERRAIN_FLAT')
    return [[(v - low) * levels // (span + 1) for v in row] for row in h]


def _rects(mask, w, h):
    """Greedy rectangle cover of a boolean mask: [(i0, j0, i1, j1)] with exclusive upper bounds."""
    claimed = [[False] * w for _ in range(h)]

    def free(i, j):
        return mask[j][i] and not claimed[j][i]

    out = []
    for j in range(h):
        for i in range(w):
            if not free(i, j):
                continue
            wa = 1
            while i + wa < w and free(i + wa, j):
                wa += 1
            ha = 1
            while j + ha < h and all(free(x, j + ha) for x in range(i, i + wa)):
                ha += 1
            hb = 1
            while j + hb < h and free(i, j + hb):
                hb += 1
            wb = 1
            while i + wb < w and all(free(i + wb, y) for y in range(j, j + hb)):
                wb += 1
            if wb * hb > wa * ha:
                wa, ha = wb, hb
            for y in range(j, j + ha):
                for x in range(i, i + wa):
                    claimed[y][x] = True
            out.append((i, j, i + wa, j + ha))
    return out


def terraces(q, levels):
    """{level: [rect]} for a quantized field q[j][i]; level k holds the cells with q >= k."""
    h, w = len(q), len(q[0])
    return {k: _rects([[v >= k for v in row] for row in q], w, h) for k in range(levels)}


def heightfield(build, params):
    """Quantized field q[j][i] in 0..levels-1 and the number of smoothing passes that were needed."""
    check(params)
    n, levels = params['cells'], params['levels']
    for mode in range(4):
        raw = _raw(build, params, mode)
        for passes in range(MAX_SMOOTHING + 1):
            q = _quantize(raw, n, levels)
            if sum(len(r) for r in terraces(q, levels).values()) <= RECT_CAP:
                return q, mode * (MAX_SMOOTHING + 1) + passes
            raw = _blur(raw, n)
    raise GeneratorRejected('GENERATOR_TERRAIN_COMPLEXITY', 'too many terraces for the node budget')


def _edges(n, blocks):
    size = -(-n // blocks)
    return sorted({min(n, k * size) for k in range(blocks + 1)})


def _split(length_mm):
    """(dimension, integer node scale) with dimension * scale == length exactly and dimension <= 100 m."""
    for scale in (1, 2, 4, 5, 8, 10):
        if length_mm % scale == 0 and length_mm // scale <= 100_000:
            return length_mm // scale, scale
    raise GeneratorRejected('GENERATOR_DIMENSIONS')


def level_role(level, params):
    """Material role of the terrace at a level: soil below water, sand at the shore, grass, then rock."""
    water, top = params['water_level'], params['levels'] - 1
    if level < water:
        return 'soil'
    if level == water:
        return 'sand'
    above = top - water
    return 'rock' if level > top - (above + 1) // 3 else 'grass'


def surface_mm(params):
    """Water surface height: half a terrace above the top of the highest submerged terrace."""
    return params['water_level'] * params['step_m'] * 1000 + params['step_m'] * 500


def generate(build, params):
    check(params)
    n, cell, levels, step = params['cells'], params['cell_m'] * 1000, params['levels'], params['step_m'] * 1000
    q, passes = heightfield(build, params)
    side = n * cell
    if build.lod == 'impostor':
        xs = ys = _edges(n, IMPOSTOR_BLOCKS)
        coarse = []
        for j in range(len(ys) - 1):
            row = []
            for i in range(len(xs) - 1):
                cells = [q[y][x] for y in range(ys[j], ys[j + 1]) for x in range(xs[i], xs[i + 1])]
                row.append(sum(cells) // len(cells))
            coarse.append(row)
        field, prefix = coarse, 'massing'
    else:
        xs = ys = list(range(n + 1))
        field, prefix = q, 'terrace'
    count = 0
    for level, rects in terraces(field, levels).items():
        role = level_role(level, params)
        for index, (i0, j0, i1, j1) in enumerate(rects):
            width, sx = _split((xs[i1] - xs[i0]) * cell)
            depth, sy = _split((ys[j1] - ys[j0]) * cell)
            at = ((xs[i0] + xs[i1] - n) * cell // 2, (ys[j0] + ys[j1] - n) * cell // 2, (2 * level + 1) * step // 2)
            build.box('%s:%d:%d' % (prefix, level, index), (width, depth, step), at, role, scale=(sx, sy, 1))
            count += 1
    dim, scale = _split(side)
    build.plane('water', (dim, dim), (0, 0, surface_mm(params)), 'water', scale=(scale, scale, 1), cls='surface')
    boulders = 0
    if build.detail() and params['boulders']:
        top = [(i, j) for j in range(n) for i in range(n) if q[j][i] == levels - 1]
        stream = build.stream('boulders')
        diameter = cell * 7 // 10
        for number, (i, j) in enumerate(stream.shuffled(top)[:params['boulders']]):
            room = (cell - diameter) // 2
            x = (2 * i + 1 - n) * cell // 2 + stream.integer(-room, room)
            y = (2 * j + 1 - n) * cell // 2 + stream.integer(-room, room)
            height = diameter * 6 // 10
            build.sphere('boulder:%d' % number, (diameter, diameter, height), (x, y, levels * step + height // 2), 'rock')
            boulders += 1
    return {'terraces': count, 'levels': levels, 'smoothing': passes, 'boulders': boulders}
