"""megacity_district.v1 — a concentric high-rise district around a landmark tower.

Towers stand on a square lattice. A tower's class is its ring (Chebyshev
distance from the centre) and parity, so every class is a regular set of cells
that a few linked ``grid_instances`` cover exactly. Heights fall from the core
to the rim. Detail thins out with the ring, which is a fixed, reviewed level of
detail rule rather than a camera heuristic.

Structural massing only: boxes, one cylinder spire and one torus. It is a
blockout-quality district, not photoreal architecture.
"""
from .core import closed_params, lattice_cover, quaternion, require, tall

OP = 'megacity_district.v1'
ROLES = ('structure', 'accent', 'light', 'ground')
LAYER = 'structure'
PARAMS = {
    'towers_per_side': ('int', 3, 7),      # odd counts only; checked below
    'pitch_m': ('int', 20, 60),            # centre-to-centre spacing
    'tower_width_m': ('int', 8, 40),
    'floors_core': ('int', 20, 100),       # innermost ring; 4 m per floor (landmark stays under the 1 km scene range)
    'floors_rim': ('int', 4, 60),          # outermost ring
    'landmark': ('bool',),
    'streets': ('bool',),
}
FLOOR_MM = 4000
SLAB_MM = 500
# Preview-only principled.v1 fields per role (benchmarks and visual checks). Not a material library.
PREVIEW_PALETTE = {
    'structure': {'base_color': [0.36, 0.42, 0.5], 'metallic': 0.2, 'roughness': 0.5, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'accent': {'base_color': [0.75, 0.77, 0.8], 'metallic': 0.5, 'roughness': 0.3, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'light': {'base_color': [0.02, 0.2, 0.3], 'metallic': 0, 'roughness': 0.4, 'emission_color': [0.05, 0.6, 1], 'emission_strength': 8},
    'ground': {'base_color': [0.1, 0.11, 0.13], 'metallic': 0.1, 'roughness': 0.75, 'emission_color': [0, 0, 0], 'emission_strength': 0},
}
_PARTS_BY_RING = {'detail': {0: 3, 1: 3, 2: 2}, 'proxy': {}, 'impostor': {}}  # default 1 part (shaft)


def check(params):
    closed_params(params, PARAMS)
    require(params['towers_per_side'] % 2 == 1, 'GENERATOR_PARAM_RANGE', 'towers_per_side must be odd')
    require(params['tower_width_m'] <= params['pitch_m'] - 6, 'GENERATOR_PARAM_RANGE', 'tower_width_m leaves no street')
    require(params['floors_rim'] <= params['floors_core'], 'GENERATOR_PARAM_RANGE', 'floors_rim above floors_core')
    return params


def footprint_mm(params):
    side = params['towers_per_side'] * params['pitch_m'] * 1000
    return side, side


def _lattice(build, role, cells, make, cell_at, z_mm):
    """One prototype at the first cell plus linked copies on every other cell of the class."""
    pitch = cell_at((1, 0))[0] - cell_at((0, 0))[0]
    prototype, grids = lattice_cover(cells, max_stride=max(1, 100_000 // pitch))
    x, y = cell_at(prototype)
    make(role, (x, y, z_mm))
    for n, (i0, j0, count_i, count_j, stride_i, stride_j) in enumerate(grids):
        gx, gy = cell_at((i0, j0))
        build.grid('%s/copies:%d' % (role, n), role, count_i, count_j,
                   (max(1, stride_i * pitch), max(1, stride_j * pitch)), (gx, gy, z_mm))


def generate(build, params):
    check(params)
    n = params['towers_per_side']
    pitch = params['pitch_m'] * 1000
    width = params['tower_width_m'] * 1000
    centre = (n - 1) // 2
    rings = centre
    side = n * pitch

    def cell_at(cell):
        return (cell[0] - centre) * pitch, (cell[1] - centre) * pitch

    # Ground slab under the whole district.
    dim, scale = tall(side)
    build.box('ground', (dim, dim, SLAB_MM), (0, 0, -SLAB_MM // 2), 'ground', scale=(scale, scale, 1), cls='surface')

    def floors(ring, parity):
        """Seeded height per class: linear core-to-rim falloff, parity step, bounded jitter."""
        if rings <= 1:
            base = params['floors_core']
        else:
            base = params['floors_core'] - (params['floors_core'] - params['floors_rim']) * (ring - 1) // (rings - 1)
        stepped = base * (100 if parity == 0 else 82) // 100
        jitter = build.stream('class', ring, parity).integer(-8, 8)
        return max(3, stepped * (100 + jitter) // 100)

    if build.lod == 'impostor':
        # One massing box per ring; inner, taller boxes rise through the outer ones.
        for ring in range(rings, 0, -1):
            extent = (2 * ring + 1) * pitch - (pitch - width)
            height = floors(ring, 0) * FLOOR_MM
            d, s = tall(extent)
            h, hs = tall(height)
            build.box('massing:ring:%d' % ring, (d, d, h), (0, 0, height // 2), 'structure', scale=(s, s, hs))
        if params['landmark']:
            height = params['floors_core'] * FLOOR_MM * 3 // 2
            h, hs = tall(height)
            build.box('landmark/shaft', (width, width, h), (0, 0, height // 2), 'structure', scale=(1, 1, hs))
        return {'towers': 0, 'rings': rings}

    spine = quaternion('z', 45)
    towers = 0
    tallest_ring_one = 0
    # Alternating heights need a stride of two cells, which the MSL grid spacing cap
    # (100 m) allows only for pitches up to 50 m. Wider districts use one class per ring.
    parities = (0, 1) if 2 * pitch <= 100_000 else (None,)
    for ring in range(1, rings + 1):
        for parity in parities:
            cells = [(i, j) for i in range(n) for j in range(n)
                     if max(abs(i - centre), abs(j - centre)) == ring and (parity is None or (i + j) % 2 == parity)]
            if not cells:
                continue
            parity = parity or 0
            height = floors(ring, parity) * FLOOR_MM
            parts = _PARTS_BY_RING[build.lod].get(ring, 1)
            if ring == 1:
                top = height + (max(FLOOR_MM, height * 15 // 100) if parts >= 3 else 0)
                tallest_ring_one = max(tallest_ring_one, top)
            label = 'ring:%d:%d' % (ring, parity)
            h, hs = tall(height)
            _lattice(build, label + '/shaft', cells,
                     lambda role, at: build.box(role, (width, width, h), at, 'structure', scale=(1, 1, hs)),
                     cell_at, height // 2)
            towers += len(cells)
            if parts >= 2:
                # A square core turned 45 degrees: its corners show as a lit seam on every face.
                core_side = (width // 2 + 600) * 14142 // 10000
                core_height = height * 9 // 10
                ch, chs = tall(core_height)
                _lattice(build, label + '/spine', cells,
                         lambda role, at: build.box(role, (core_side, core_side, ch), at, 'light', rotation=spine,
                                                    scale=(1, 1, chs), cls='detail'),
                         cell_at, core_height // 2)
            if parts >= 3:
                crown = max(1000, width * 6 // 10)
                crown_height = max(FLOOR_MM, height * 15 // 100)
                kh, khs = tall(crown_height)
                _lattice(build, label + '/crown', cells,
                         lambda role, at: build.box(role, (crown, crown, kh), at, 'accent', scale=(1, 1, khs)),
                         cell_at, height + crown_height // 2)

    core_height = params['floors_core'] * FLOOR_MM
    if params['landmark']:
        base_width = min(pitch - 4000, width * 16 // 10)
        height = core_height * 3 // 2
        h, hs = tall(height)
        build.box('landmark/shaft', (base_width, base_width, h), (0, 0, height // 2), 'structure', scale=(1, 1, hs))
        if build.detail():
            tier = base_width * 6 // 10
            tier_height = height * 3 // 10
            th, ths = tall(tier_height)
            build.box('landmark/tier', (tier, tier, th), (0, 0, height + tier_height // 2), 'accent', scale=(1, 1, ths))
            mast = max(600, tier // 6)
            mast_height = height * 2 // 10
            mh, mhs = tall(mast_height)
            build.cylinder('landmark/mast', (mast, mast, mh), (0, 0, height + tier_height + mast_height // 2), 'light',
                           scale=(1, 1, mhs))
            core_side = (base_width // 2 + 800) * 14142 // 10000
            sh, shs = tall(height * 95 // 100)
            build.box('landmark/spine', (core_side, core_side, sh), (0, 0, height * 95 // 200), 'light',
                      rotation=spine, scale=(1, 1, shs), cls='detail')
            # Halo above the tallest inner tower so it can never intersect one.
            halo_z = max(tallest_ring_one + 8000, height * 7 // 10)
            if halo_z < height:
                major = min(100_000, pitch * 9 // 10)
                # Decorative ring around the shaft: its box bounds contain the shaft, so it is not a solid.
                build.torus('landmark/halo', major, max(400, major // 40), (0, 0, halo_z), 'light', cls='detail')
    else:
        h, hs = tall(core_height)
        build.box('centre/shaft', (width, width, h), (0, 0, core_height // 2), 'structure', scale=(1, 1, hs))
        towers += 1

    if params['streets'] and build.detail():
        line, line_scale = tall(side)
        offset = -(n * pitch) // 2
        build.box('street:x', (line, 600, 150), (0, offset, 75), 'light', scale=(line_scale, 1, 1), cls='detail')
        build.grid('street:x/copies', 'street:x', 1, n, (pitch, pitch), (0, offset + pitch, 75))
        build.box('street:y', (600, line, 150), (offset, 0, 75), 'light', scale=(1, line_scale, 1), cls='detail')
        build.grid('street:y/copies', 'street:y', n, 1, (pitch, pitch), (offset + pitch, 0, 75))
    return {'towers': towers, 'rings': rings}
