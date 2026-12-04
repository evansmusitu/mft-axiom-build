"""Deterministic procedural texture maps from closed integer recipes.

Pure, offline and standard-library only: no ``random``, no floats in the pixel
pipeline, no file, network or process access. Every value is an integer, so every
platform produces the same pixels. Output stays QUARANTINED: nothing here
authorizes execution, commercial use or a native import, and MSL V2
``principled.v1`` has no texture inputs, so these maps are not executable by the
trusted backend.

Recipe (``musitu.studio.texture-recipe.v1``), closed keys, integers and strings
only (booleans and floats are rejected)::

    schema   'musitu.studio.texture-recipe.v1'
    pattern  one of PATTERNS
    size     [width, height], each a power of two 16..512
    seed     0..2**32-1
    maps     1..6 distinct names from MAPS
    params   pattern parameters (all required, see PATTERN_PARAMS) plus optional
             common keys (see COMMON_PARAMS)
    colors   2 or 3 sRGB 8-bit triples; required exactly when base_color is requested

Pipeline: the pattern produces a 16-bit height field (0..65535) that tiles by
construction (all coordinates wrap modulo the size). ``contrast`` scales it about
the mid value 32768 (0 gives a constant field). The 8-bit ``height`` map is
``H >> 8``; ``base_color``, ``roughness`` and ``metallic`` are lookup tables over
that byte; ``normal`` (integer Sobel with wrap-around sampling, integer isqrt
normalisation, OpenGL convention: +Y up) and ``ambient_occlusion`` (integer
box-blur cavity, wrapped) use the full 16-bit field.

Randomness: a counter-based stream. Block ``k`` of stream ``(seed, tag)`` is
``SHA-256(b'MUSITU-TEXTURE-1' || seed:u32be || tag:u32be || k:u32be)`` read as 16
big-endian 16-bit words. Which patterns depend on the seed: value_noise, scratches,
speckle and planks (staggered joints) always; bricks, panels, tiles, checker and stripes when
``variation`` is above 0. gradient never.

Tileability: all indexing wraps, so the seam is continuous by construction, and
``generate`` additionally verifies it on every produced map (``seam_metrics``):
the largest difference across the left/right seam is no larger than the largest
difference between interior horizontal neighbours, and likewise vertically.
``tileable`` is True only when that check passed on the height field and the neighbour-sampling
maps (normal, occlusion) are exactly wrap-equivariant (deriving from a half-size-rolled field equals
rolling the derived map). The check is necessary evidence, not a proof: periodicity itself comes from
the construction (every coordinate is taken modulo the size, and cell layouts start half a cell in so
the seam lies inside a cell). Per-map ``seam`` metrics in the report are informational.

PNG bytes use zlib level 9; the compressed bytes depend on the zlib build, so
``pixel_digest`` (independent of compression) is the portable identity.
"""
import hashlib
import math
import struct
import zlib
from itertools import accumulate
from operator import sub

from ..msl_v2.normalize import digest
from . import textures

RECIPE_SCHEMA = 'musitu.studio.texture-recipe.v1'
REPORT_SCHEMA = 'musitu.studio.texture-report.v1'
GENERATOR = 'procedural-textures/1'
STATUS = 'GENERATED_QUARANTINED'
NOT_EXECUTABLE_NOTE = ('MSL V2 principled.v1 has no texture inputs, so these maps are not yet executable '
                       'by the trusted backend.')

MIN_DIMENSION = 16
MAX_DIMENSION = 512
MAX_MAPS = 6
MAX_SEED = 2 ** 32 - 1

PATTERNS = ('value_noise', 'checker', 'bricks', 'panels', 'planks', 'tiles', 'scratches', 'speckle',
            'gradient', 'stripes')
MAPS = ('base_color', 'roughness', 'height', 'normal', 'ambient_occlusion', 'metallic')
_COLOUR_MAPS = ('base_color', 'normal')   # three-channel outputs (colour type 2)
DIRECTIONS = ('horizontal', 'vertical', 'diagonal')
STRIPE_DIRECTIONS = ('horizontal', 'vertical')

# key -> (low, high) inclusive integer range, or a tuple of allowed strings
_VARIATION = (0, 1000)
PATTERN_PARAMS = {
    'value_noise': {'cell': (2, 256), 'octaves': (1, 6)},
    'checker': {'count_x': (2, 64), 'count_y': (2, 64), 'variation': _VARIATION},
    'bricks': {'count_x': (1, 64), 'count_y': (2, 64), 'gap': (0, 16), 'variation': _VARIATION},
    'panels': {'count_x': (1, 64), 'count_y': (1, 64), 'gap': (0, 16), 'variation': _VARIATION},
    'planks': {'count_x': (1, 64), 'count_y': (1, 64), 'gap': (0, 8), 'grain': (0, 1000),
               'variation': _VARIATION},
    'tiles': {'count_x': (1, 64), 'count_y': (1, 64), 'gap': (0, 16), 'bevel': (0, 16),
              'variation': _VARIATION},
    'scratches': {'count': (1, 512), 'length': (4, 256)},
    'speckle': {'count': (1, 4096), 'dot': (1, 4)},
    'gradient': {'periods': (1, 16), 'direction': DIRECTIONS},
    'stripes': {'count': (1, 64), 'duty': (1, 999), 'direction': STRIPE_DIRECTIONS, 'variation': _VARIATION},
}
COMMON_PARAMS = {
    'contrast': ((0, 1000), 1000),
    'normal_strength': ((1, 64), 4),
    'ao_radius': ((1, 8), 3),
    'ao_strength': ((0, 1000), 500),
    'roughness_lo': ((0, 1000), 350),
    'roughness_hi': ((0, 1000), 850),
    'metal_threshold': ((0, 1000), 500),
}
SEEDED_ALWAYS = ('value_noise', 'scratches', 'speckle')

FULL = 65535
HALF = 32768


class TextureRecipeRejected(ValueError):
    """Fail-closed rejection with a stable reason code; never includes input values."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def require(ok, code):
    if not ok:
        raise TextureRecipeRejected(code)


# --------------------------------------------------------------------------- validation

def _is_int(value, lo, hi):
    return type(value) is int and lo <= value <= hi


def _power_of_two(value):
    return value & (value - 1) == 0


def validate_recipe(data):
    """Return ``data`` unchanged when it is a valid texture recipe; raise TextureRecipeRejected otherwise."""
    require(type(data) is dict and all(type(k) is str for k in data), 'TEX_FIELDS')
    required = {'schema', 'pattern', 'size', 'seed', 'maps', 'params'}
    require(required <= set(data) <= required | {'colors'}, 'TEX_FIELDS')
    require(type(data['schema']) is str and data['schema'] == RECIPE_SCHEMA, 'TEX_SCHEMA')
    pattern = data['pattern']
    require(type(pattern) is str and pattern in PATTERNS, 'TEX_PATTERN')
    size = data['size']
    require(type(size) is list and len(size) == 2, 'TEX_SIZE')
    for dim in size:
        require(_is_int(dim, MIN_DIMENSION, MAX_DIMENSION) and _power_of_two(dim), 'TEX_SIZE')
    require(_is_int(data['seed'], 0, MAX_SEED), 'TEX_SEED')
    maps = data['maps']
    require(type(maps) is list and 1 <= len(maps) <= MAX_MAPS, 'TEX_MAP_COUNT')
    for name in maps:
        require(type(name) is str and name in MAPS, 'TEX_MAP')
    require(len(set(maps)) == len(maps), 'TEX_MAP_DUPLICATE')
    _check_colors(data, 'base_color' in maps)
    _resolve_params(pattern, size[0], size[1], data['params'])
    return data


validate_recipe.VERSION = 1


def _check_colors(data, wanted):
    require(('colors' in data) == wanted, 'TEX_COLORS')
    if not wanted:
        return
    colors = data['colors']
    require(type(colors) is list and len(colors) in (2, 3), 'TEX_COLORS')
    for colour in colors:
        require(type(colour) is list and len(colour) == 3 and all(_is_int(c, 0, 255) for c in colour),
                'TEX_COLORS')


def _resolve_params(pattern, width, height, params):
    """Validate ``params`` for ``pattern`` and return the complete parameter dict (defaults filled in)."""
    require(type(params) is dict and all(type(k) is str for k in params), 'TEX_PARAMS')
    spec = PATTERN_PARAMS[pattern]
    require(set(spec) <= set(params) <= set(spec) | set(COMMON_PARAMS), 'TEX_PARAMS')
    out = {}
    for key, rule in spec.items():
        value = params[key]
        if rule and type(rule[0]) is str:
            require(type(value) is str and value in rule, 'TEX_PARAM_RANGE')
        else:
            require(_is_int(value, rule[0], rule[1]), 'TEX_PARAM_RANGE')
        out[key] = value
    for key, (rule, default) in COMMON_PARAMS.items():
        value = params.get(key, default)
        require(_is_int(value, rule[0], rule[1]), 'TEX_PARAM_RANGE')
        out[key] = value
    require(out['roughness_lo'] <= out['roughness_hi'], 'TEX_PARAM_RANGE')
    _check_geometry(pattern, width, height, out)
    return out


def _check_geometry(pattern, width, height, p):
    if pattern == 'value_noise':
        cell = p['cell']
        require(_power_of_two(cell) and cell <= min(width, height) and cell >> (p['octaves'] - 1) >= 1,
                'TEX_PARAM_GEOMETRY')
    elif pattern in ('checker', 'bricks', 'panels', 'planks', 'tiles'):
        cx, cy = p['count_x'], p['count_y']
        require(width % cx == 0 and height % cy == 0, 'TEX_PARAM_GEOMETRY')
        cw, ch = width // cx, height // cy
        gap = p.get('gap', 0)
        require(2 * gap < min(cw, ch) if gap else True, 'TEX_PARAM_GEOMETRY')
        if pattern == 'checker':
            require(cx % 2 == 0 and cy % 2 == 0, 'TEX_PARAM_GEOMETRY')
        if pattern == 'bricks':
            require(cw % 2 == 0 and cy % 2 == 0, 'TEX_PARAM_GEOMETRY')
        if pattern == 'tiles':
            require(2 * p['bevel'] < min(cw, ch) - gap, 'TEX_PARAM_GEOMETRY')
    elif pattern == 'stripes':
        along = width if p['direction'] == 'vertical' else height
        require(along % p['count'] == 0, 'TEX_PARAM_GEOMETRY')


def lattice_period(recipe):
    """Pixel period (x, y) of the pattern's lattice, or None for patterns without one.

    The period always divides the size; a lattice pattern repeats (or, for value_noise,
    its coarsest lattice repeats) every period pixels, which is why it tiles."""
    validate_recipe(recipe)
    width, height = recipe['size']
    p = _resolve_params(recipe['pattern'], width, height, recipe['params'])
    pattern = recipe['pattern']
    if pattern == 'value_noise':
        return (p['cell'], p['cell'])
    if pattern in ('checker', 'bricks', 'panels', 'planks', 'tiles'):
        return (width // p['count_x'], height // p['count_y'])
    if pattern == 'stripes':
        if p['direction'] == 'vertical':
            return (width // p['count'], height)
        return (width, height // p['count'])
    return None


# --------------------------------------------------------------------------- counter-based hash

_MAGIC = b'MUSITU-TEXTURE-1'


def _words(seed, tag, count):
    """``count`` 16-bit words from the counter-based stream (seed, tag)."""
    prefix = _MAGIC + struct.pack('>II', seed, tag)
    out = []
    block = 0
    while len(out) < count:
        out.extend(struct.unpack('>16H', hashlib.sha256(prefix + struct.pack('>I', block)).digest()))
        block += 1
    return out[:count]


def _vary(base, word, variation):
    """``base`` shifted by up to +-8192 in proportion to ``variation`` permille."""
    return base + ((word - HALF) * variation) // 4000


# --------------------------------------------------------------------------- patterns (16-bit fields)

def _smooth(cell):
    return [(t * t * (3 * cell - 2 * t) * 4096) // (cell ** 3) for t in range(cell)]


def _value_noise(seed, width, height, p):
    octaves = p['octaves']
    acc = [[0] * width for _ in range(height)]
    for o in range(octaves):
        c = p['cell'] >> o
        nx, ny = width // c, height // c
        vals = _words(seed, 0x10000 + o, nx * ny)
        smooth = _smooth(c)
        weight = 1 << (octaves - 1 - o)
        ia = [x // c for x in range(width)]
        ib = [(i + 1) % nx for i in ia]
        sx = [smooth[x % c] for x in range(width)]
        lines = []
        for j in range(ny):
            base = j * nx
            lines.append([(vals[base + a] * (4096 - s) + vals[base + b] * s) >> 12 for a, b, s in zip(ia, ib, sx)])
        for y in range(height):
            s = smooth[y % c]
            r = y // c
            l0, l1 = lines[r], lines[(r + 1) % ny]
            acc[y] = [a + ((u * (4096 - s) + v * s) >> 12) * weight for a, u, v in zip(acc[y], l0, l1)]
    total = (1 << octaves) - 1
    return [[v // total for v in row] for row in acc]


def _axis(n, count, gap, offset, cap, bolts):
    """Per coordinate: (cell index, class). class -1 is a groove; otherwise
    ``min(distance to the nearest inner cell edge, cap) * 2 + bolt``."""
    cell = n // count
    out = []
    for pos in range(n):
        c, l = divmod((pos + offset) % n, cell)
        if l < gap:
            out.append((c, -1))
            continue
        dl, dr = l - gap, cell - 1 - l
        bolt = 1 if bolts and cell >= 16 and (2 <= dl <= 3 or 2 <= dr <= 3) else 0
        out.append((c, min(dl, dr, cap) * 2 + bolt))
    return out


def _grid(kind, seed, width, height, p):
    cx, cy = p['count_x'], p['count_y']
    gap = p.get('gap', 0)
    variation = p['variation']
    bevel = p.get('bevel', 0)
    tag = 0x20000 + PATTERNS.index(kind)
    words = _words(seed, tag, cx * cy)
    if kind == 'checker':
        bases = [49152 if (r + c) & 1 else 16384 for r in range(cy) for c in range(cx)]
    elif kind == 'panels':
        bases = [45056] * (cx * cy)
    else:
        bases = [49152] * (cx * cy)
    faces = [_vary(b, w, variation) for b, w in zip(bases, words)]
    cap = {'tiles': bevel, 'panels': 4}.get(kind, 0)
    stagger = kind == 'bricks'
    # The layout origin is half a cell in, so the wrap seam falls inside a cell, not on a boundary.
    half_x, half_y = (width // cx) // 2, (height // cy) // 2
    ax_even = _axis(width, cx, gap, half_x, cap, kind == 'panels')
    ax_odd = _axis(width, cx, gap, half_x + half_x, cap, False) if stagger else ax_even
    ay = _axis(height, cy, gap, half_y, cap, kind == 'panels')
    ramp = 12288 // max(1, bevel)

    def shade(face, xc, yc):
        if xc < 0 or yc < 0:
            return 8192 if kind == 'bricks' else (12288 if kind == 'panels' else 6144)
        if kind == 'panels':
            if xc & 1 and yc & 1:
                return 61440
            if min(xc >> 1, yc >> 1) == 0:
                return 57344
        elif kind == 'tiles':
            return face - (bevel - min(xc >> 1, yc >> 1)) * ramp
        return face

    cache = {}
    rows = []
    for y in range(height):
        r, yc = ay[y]
        key = (r, yc)
        line = cache.get(key)
        if line is None:
            ax = ax_odd if (stagger and r & 1) else ax_even
            base = r * cx
            line = [shade(faces[base + c], xc, yc) for c, xc in ax]
            cache[key] = line
        rows.append(list(line))
    return rows


def _planks(seed, width, height, p):
    cx, cy, gap = p['count_x'], p['count_y'], p['gap']
    pw, seg = width // cx, height // cy
    # Joint offsets keep the vertical wrap seam inside a plank segment (not on a joint).
    span = seg - gap - 1
    offsets = [gap + 1 + w % span if span > 0 else 0 for w in _words(seed, 0x30000, cx)]
    fw = _words(seed, 0x30001, cx * cy)
    faces = [[_vary(49152, fw[q * cy + s], p['variation']) for s in range(cy)] for q in range(cx)]
    grain = [((w - HALF) * p['grain']) // 16000 for w in _words(seed, 0x30002, width)]
    rows = []
    for y in range(height):
        row = []
        for q in range(cx):
            v = (y + offsets[q]) % height
            row.extend([8192] * gap)
            if v % seg < gap:
                row.extend([10240] * (pw - gap))
            else:
                face = faces[q][v // seg]
                row.extend([face + g for g in grain[q * pw + gap:(q + 1) * pw]])
        shift = pw // 2     # horizontal origin half a plank in: the seam falls inside a plank
        rows.append(row[shift:] + row[:shift])
    return rows


def _stripes(seed, width, height, p):
    vertical = p['direction'] == 'vertical'
    n = width if vertical else height
    count, duty = p['count'], p['duty']
    pw = n // count
    words = _words(seed, 0x60000, count)
    profile = []
    for i in range(n):
        c, l = divmod((i + pw // 2) % n, pw)    # origin half a band in: the seam falls inside a band
        profile.append(_vary(55000 if (l * 1000) // pw < duty else 10000, words[c], p['variation']))
    if vertical:
        return [list(profile) for _ in range(height)]
    return [[profile[y]] * width for y in range(height)]


def _scratches(seed, width, height, p):
    field = [[40960] * width for _ in range(height)]
    count, length = p['count'], p['length']
    ws = _words(seed, 0x40000, count * 6)
    for i in range(count):
        x0, y0 = ws[6 * i] % width, ws[6 * i + 1] % height
        vx, vy = ws[6 * i + 2] % 9 - 4, ws[6 * i + 3] % 9 - 4
        if vx == 0 and vy == 0:
            vx = 4
        run = 4 + ws[6 * i + 4] % (length - 3)
        value = 40960 - (8192 + ws[6 * i + 5] % 24576)
        for k in range(run):
            x = (x0 + (k * vx) // 4) % width
            y = (y0 + (k * vy) // 4) % height
            if field[y][x] > value:
                field[y][x] = value
    return field


def _speckle(seed, width, height, p):
    field = [[HALF] * width for _ in range(height)]
    count, dot = p['count'], p['dot']
    ws = _words(seed, 0x50000, count * 3)
    for i in range(count):
        x0, y0 = ws[3 * i] % width, ws[3 * i + 1] % height
        w = ws[3 * i + 2]
        mag = 4096 + (w >> 1) % 24000
        value = HALF + mag if w & 1 else HALF - mag
        for dy in range(dot):
            row = field[(y0 + dy) % height]
            for dx in range(dot):
                row[(x0 + dx) % width] = value
    return field


def _gradient(width, height, p):
    """Triangle wave (so it tiles): ``periods`` full 0..65535..0 cycles across the chosen direction."""
    periods, direction = p['periods'], p['direction']
    span = 2 * FULL

    def tri(q):
        m = q % span
        return m if m <= FULL else span - m

    if direction == 'horizontal':
        profile = [tri(x * periods * span // width) for x in range(width)]
        return [list(profile) for _ in range(height)]
    if direction == 'vertical':
        return [[tri(y * periods * span // height)] * width for y in range(height)]
    total = width * height
    xs = [x * height for x in range(width)]
    return [[tri((a + y * width) * periods * span // total) for a in xs] for y in range(height)]


_CONTRAST_NONE = 1000


def height_field(recipe):
    """The 16-bit height field (list of rows, values 0..65535) for a recipe; wraps on both axes."""
    validate_recipe(recipe)
    width, height = recipe['size']
    pattern, seed = recipe['pattern'], recipe['seed']
    p = _resolve_params(pattern, width, height, recipe['params'])
    if pattern == 'value_noise':
        field = _value_noise(seed, width, height, p)
    elif pattern in ('checker', 'bricks', 'panels', 'tiles'):
        field = _grid(pattern, seed, width, height, p)
    elif pattern == 'planks':
        field = _planks(seed, width, height, p)
    elif pattern == 'stripes':
        field = _stripes(seed, width, height, p)
    elif pattern == 'scratches':
        field = _scratches(seed, width, height, p)
    elif pattern == 'speckle':
        field = _speckle(seed, width, height, p)
    else:
        field = _gradient(width, height, p)
    contrast = p['contrast']
    if contrast != _CONTRAST_NONE:
        field = [[HALF + ((v - HALF) * contrast) // 1000 for v in row] for row in field]
    return field


# --------------------------------------------------------------------------- derived maps

def derive_normal(field, strength):
    """Normal map from a 16-bit height field: integer Sobel, wrap-around sampling, integer
    normalisation. Returns three lists of byte rows (x, y, z). OpenGL convention (+Y up).

    ``strength`` is the height range in pixels; slope = sobel / 8 / 65535 * strength."""
    height = len(field)
    nz = 8 * FULL
    out_x, out_y, out_z = [], [], []
    isqrt = math.isqrt

    def smooth_h(row):   # horizontal [1 2 1]
        return [a + 2 * b + c for a, b, c in zip(row[-1:] + row[:-1], row, row[1:] + row[:1])]

    smooth = [smooth_h(row) for row in field]
    for y in range(height):
        up, mid, dn = field[y - 1], field[y], field[(y + 1) % height]
        vert = [a + 2 * b + c for a, b, c in zip(up, mid, dn)]     # vertical [1 2 1]
        gx = [r - l for l, r in zip(vert[-1:] + vert[:-1], vert[1:] + vert[:1])]
        gy = [d - u for u, d in zip(smooth[y - 1], smooth[(y + 1) % height])]
        rx, ry, rz = [], [], []
        for dx, dy in zip(gx, gy):
            nx, ny = -dx * strength, dy * strength
            length = isqrt(nx * nx + ny * ny + nz * nz)
            double = 2 * length
            rx.append(((nx + length) * 255 + length) // double)
            ry.append(((ny + length) * 255 + length) // double)
            rz.append(((nz + length) * 255 + length) // double)
        out_x.append(bytes(rx))
        out_y.append(bytes(ry))
        out_z.append(bytes(rz))
    return out_x, out_y, out_z


def derive_occlusion(field, radius, strength):
    """Cavity occlusion: how far a pixel lies below its wrapped (2r+1)^2 box average."""
    height, width = len(field), len(field[0])
    window = 2 * radius + 1
    horiz = []
    for row in field:
        prefix = list(accumulate(row[-radius:] + row + row[:radius], initial=0))
        horiz.append([prefix[x + window] - prefix[x] for x in range(width)])
    total = [0] * width
    for k in range(-radius, radius + 1):
        total = [a + b for a, b in zip(total, horiz[k % height])]
    area = window * window
    rows = []
    for y in range(height):
        row = field[y]
        occ = [min(255, max(0, t // area - v) * strength * 255 // (16384 * 1000)) for t, v in zip(total, row)]
        rows.append(bytes([255 - o for o in occ]))
        total = [a + b - c for a, b, c in zip(total, horiz[(y + radius + 1) % height], horiz[(y - radius) % height])]
    return rows


def _lerp(a, b, t):
    return (a * (FULL - t) + b * t + 32767) // FULL


def _colour_lut(colors):
    """256-entry sRGB lookup (three byte tables) over the 8-bit height index."""
    tables = ([], [], [])
    for v in range(256):
        t = v * 257
        for ch in range(3):
            if len(colors) == 2:
                value = _lerp(colors[0][ch], colors[1][ch], t)
            elif t < HALF:
                value = _lerp(colors[0][ch], colors[1][ch], min(FULL, t * 2))
            else:
                value = _lerp(colors[1][ch], colors[2][ch], min(FULL, (t - HALF) * 2))
            tables[ch].append(value)
    return tuple(bytes(t) for t in tables)


def _roughness_lut(lo, hi):
    out = []
    for v in range(256):
        permille = lo + (hi - lo) * (255 - v) // 255
        out.append((permille * 255 + 500) // 1000)
    return bytes(out)


def _metal_lut(threshold):
    t8 = (threshold * 255 + 500) // 1000
    return bytes(255 if v >= t8 else 0 for v in range(256))


# --------------------------------------------------------------------------- seam verification

def seam_metrics(rows):
    """Integer tileability evidence for one channel (list of equal-length int sequences).

    ``x_seam`` is the largest difference across the left/right wrap seam over all rows,
    ``x_interior`` the largest difference between horizontal interior neighbours; likewise y."""
    x_seam = max(abs(r[0] - r[-1]) for r in rows)
    x_interior = max(max(map(abs, map(sub, r, r[1:]))) for r in rows) if len(rows[0]) > 1 else 0
    y_seam = max(map(abs, map(sub, rows[0], rows[-1])))
    y_interior = max(max(map(abs, map(sub, a, b))) for a, b in zip(rows, rows[1:])) if len(rows) > 1 else 0
    return {'x_seam': x_seam, 'x_interior': x_interior, 'y_seam': y_seam, 'y_interior': y_interior}


def seam_ok(metrics):
    return metrics['x_seam'] <= metrics['x_interior'] and metrics['y_seam'] <= metrics['y_interior']


def _worst(all_metrics):
    """Combine per-channel metrics into one record (the worst channel)."""
    keys = ('x_seam', 'x_interior', 'y_seam', 'y_interior')
    worst = max(all_metrics, key=lambda m: (not seam_ok(m), m['x_seam'] + m['y_seam']))
    return {k: worst[k] for k in keys}


def roll(rows, dx, dy):
    """Cyclically shift a list of rows: result[y][x] == rows[(y + dy) % h][(x + dx) % w]."""
    rows = list(rows[dy:]) + list(rows[:dy])
    return [r[dx:] + r[:dx] for r in rows]


def wrap_equivariant(field, derive):
    """Exact check that ``derive`` (field -> list of channel planes) samples with wrap-around: deriving
    from the half-size-rolled field must equal rolling the derived planes. A clamped or zero-padded
    border breaks this on every non-flat field."""
    height, width = len(field), len(field[0])
    dx, dy = width // 2, height // 2
    planes = derive(field)
    rolled = derive(roll(field, dx, dy))
    return all(roll(a, dx, dy) == b for a, b in zip(planes, rolled))


# --------------------------------------------------------------------------- PNG encoder

_SIGNATURE = b'\x89PNG\r\n\x1a\n'


def _chunk(kind, data=b''):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF)


def encode_png(width, height, channels, rows, *, srgb):
    """Minimal deterministic PNG: 8-bit, colour type 0 (1 channel) or 2 (3 channels), filter 0 on every
    row, one IDAT, zlib level 9 with fixed settings, an sRGB chunk only when ``srgb``."""
    require(channels in (1, 3) and len(rows) == height and all(len(r) == width * channels for r in rows),
            'TEX_ENCODE')
    require(not srgb or channels == 3, 'TEX_ENCODE')
    raw = b''.join(b'\x00' + bytes(r) for r in rows)
    comp = zlib.compressobj(9, zlib.DEFLATED, 15, 9, zlib.Z_DEFAULT_STRATEGY)
    idat = comp.compress(raw) + comp.flush()
    ihdr = struct.pack('>IIBBBBB', width, height, 8, 0 if channels == 1 else 2, 0, 0, 0)
    parts = [_SIGNATURE, _chunk(b'IHDR', ihdr)]
    if srgb:
        parts.append(_chunk(b'sRGB', b'\x00'))
    parts.extend((_chunk(b'IDAT', idat), _chunk(b'IEND')))
    return b''.join(parts)


def _interleave(width, planes):
    out = []
    for rows in zip(*planes):
        line = bytearray(width * 3)
        for ch, plane in enumerate(rows):
            line[ch::3] = plane
        out.append(bytes(line))
    return out


# --------------------------------------------------------------------------- generation

def generate(recipe):
    """Generate the requested maps. Returns ``{'maps': {name: {'png': bytes, 'inspection': record}},
    'report': {...}}``. Every record is QUARANTINED, not authorized and not commercially approved."""
    validate_recipe(recipe)
    width, height = recipe['size']
    p = _resolve_params(recipe['pattern'], width, height, recipe['params'])
    field = height_field(recipe)
    h8 = [bytes([v >> 8 for v in row]) for row in field]
    planes = {}      # name -> list of channel plane lists (rows of ints), for the seam check
    images = {}      # name -> (channels, rows)
    for name in recipe['maps']:
        if name == 'height':
            rows, chans = h8, [h8]
        elif name == 'roughness':
            lut = _roughness_lut(p['roughness_lo'], p['roughness_hi'])
            rows = [r.translate(lut) for r in h8]
            chans = [rows]
        elif name == 'metallic':
            lut = _metal_lut(p['metal_threshold'])
            rows = [r.translate(lut) for r in h8]
            chans = [rows]
        elif name == 'ambient_occlusion':
            rows = derive_occlusion(field, p['ao_radius'], p['ao_strength'])
            chans = [rows]
        elif name == 'normal':
            chans = list(derive_normal(field, p['normal_strength']))
            rows = _interleave(width, chans)
        else:
            lut = _colour_lut(recipe['colors'])
            chans = [[r.translate(t) for r in h8] for t in lut]
            rows = _interleave(width, chans)
        images[name] = (3 if name in _COLOUR_MAPS else 1, rows)
        planes[name] = chans
    maps, report_maps = {}, {}
    field_metrics = seam_metrics(field)
    # tileable is verified, not assumed: (1) the seam criterion on the height field, and (2) exact
    # wrap-around equivariance of every derived map that looks at neighbours (normal, occlusion).
    # Base colour, roughness, metallic and height are pointwise functions of the height byte.
    tileable = seam_ok(field_metrics)
    if tileable and 'normal' in recipe['maps']:
        tileable = wrap_equivariant(field, lambda f: list(derive_normal(f, p['normal_strength'])))
    if tileable and 'ambient_occlusion' in recipe['maps']:
        tileable = wrap_equivariant(field, lambda f: [derive_occlusion(f, p['ao_radius'], p['ao_strength'])])
    for name in recipe['maps']:
        channels, rows = images[name]
        png = encode_png(width, height, channels, rows, srgb=name == 'base_color')
        record = textures.inspect_png(png, role=name)
        metrics = _worst([seam_metrics(plane) for plane in planes[name]])
        maps[name] = {'png': png, 'inspection': record}
        report_maps[name] = {
            'role': name,
            'width': width,
            'height': height,
            'color_type': record['color_type'],
            'byte_length': len(png),
            'sha256': record['source_sha256'],
            'pixel_digest': record['pixel_digest'],
            'seam': metrics,
        }
    report = {
        'schema': REPORT_SCHEMA,
        'generator': GENERATOR,
        'recipe_digest': digest(recipe),
        'pattern': recipe['pattern'],
        'size': [width, height],
        'maps': report_maps,
        'height_field_seam': field_metrics,
        'tileable': tileable,
        'tileable_basis': ('HEIGHT_SEAM_AND_WRAP_EQUIVARIANCE_VERIFIED' if tileable
                           else 'TILEABILITY_CHECK_FAILED'),
        'limits': {'max_dimension': MAX_DIMENSION, 'max_maps': MAX_MAPS},
        'status': STATUS,
        'native_import': 'DISABLED',
        'execution_authorized': False,
        'commercial_approved': False,
        'note': NOT_EXECUTABLE_NOTE,
    }
    return {'maps': maps, 'report': report}
