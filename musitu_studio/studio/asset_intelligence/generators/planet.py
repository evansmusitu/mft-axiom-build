"""planet_system.v1 — a planet with optional rings, orbiting moons, orbit paths and a glow band.

The planet and the moons are the only solid parts. Everything else is
decoration: rings and orbit paths are flattened or thin tori whose boxes
necessarily contain the planet, surface features are lens-shaped spheres or
thin tori that sit on the planet, the glow band is an emissive torus.

Orbit radii depend only on the parameters (never on the seed), so the footprint
is exact. The seed chooses moon phase and inclination, the sub-features of the
surface and the small latitude jitter of the cloud bands. A moon sits at
radius r on +X inside a pivot group rotated by table angles; the moon carries
the inverse rotation so that its world box is an exact cube and the spacing
rule below guarantees that no two solid boxes touch.

Blockout quality: five primitives, no transparency, no texture.
"""
from math import isqrt

from .core import closed_params, multiply, quaternion, require

OP = 'planet_system.v1'
ROLES = ('surface', 'feature', 'ring', 'moon', 'glow', 'orbit')
LAYER = 'orbit'
STAGE_FLOOR = False
PARAMS = {
    'planet_radius_m': ('int', 10, 60),
    'style': ('enum', ('rocky', 'gas', 'ice')),
    'ring': ('enum', ('none', 'single', 'double')),
    'moon_count': ('int', 0, 4),
    'axial_tilt_deg': ('int', 0, 45),          # multiples of 5 only (checked below)
    'glow': ('enum', ('none', 'polar', 'equatorial')),
    'orbit_paths': ('bool',),
}
# Ring bands as (inner, outer) percent of the planet radius.
_RINGS = {'none': (), 'single': ((135, 210),), 'double': ((130, 170), (185, 245))}
_MOON_PERCENT = (26, 18, 22, 14)               # moon radius as percent of the planet radius, by moon index
_INCLINATIONS = (-15, -10, -5, 0, 5, 10, 15)
RING_FLAT_PERMILLE = 45                       # ring thickness relative to its width

PREVIEW_PALETTE = {
    'surface': {'base_color': [0.16, 0.3, 0.55], 'metallic': 0, 'roughness': 0.7, 'emission_color': [0, 0, 0],
                'emission_strength': 0},
    'feature': {'base_color': [0.8, 0.68, 0.42], 'metallic': 0, 'roughness': 0.8, 'emission_color': [0, 0, 0],
                'emission_strength': 0},
    'ring': {'base_color': [0.78, 0.7, 0.55], 'metallic': 0, 'roughness': 0.6, 'emission_color': [0, 0, 0],
             'emission_strength': 0},
    'moon': {'base_color': [0.75, 0.72, 0.68], 'metallic': 0, 'roughness': 0.9, 'emission_color': [0, 0, 0],
             'emission_strength': 0},
    'glow': {'base_color': [0.05, 0.2, 0.15], 'metallic': 0, 'roughness': 0.4, 'emission_color': [0.3, 1, 0.7],
             'emission_strength': 6},
    'orbit': {'base_color': [0.05, 0.1, 0.2], 'metallic': 0, 'roughness': 0.5, 'emission_color': [0.5, 0.7, 1],
              'emission_strength': 4},
}


def check(params):
    closed_params(params, PARAMS)
    require(params['axial_tilt_deg'] % 5 == 0, 'GENERATOR_PARAM_RANGE', 'axial_tilt_deg must be a multiple of 5')
    return params


def _layout(params):
    """Integer millimetre layout shared by the footprint and the generator."""
    radius = params['planet_radius_m'] * 1000
    rings = [(radius * a // 100, radius * b // 100) for a, b in _RINGS[params['ring']]]
    ring_outer = rings[-1][1] if rings else 0
    moons = []
    previous = None
    for index in range(params['moon_count']):
        size = radius * _MOON_PERCENT[index] // 100
        if previous is None:
            orbit = max(ring_outer, radius * 16 // 10) + 2 * size + radius // 8
        else:
            # Centre distance between two cube boxes that overlap is below sqrt(3) * (h1 + h2).
            orbit = previous[0] + 2 * (previous[1] + size) + radius // 8
        moons.append((orbit, size))
        previous = (orbit, size)
    extent = max([radius, ring_outer] + [o + s + o // 120 + 1 for o, s in moons])
    return radius, rings, moons, extent


def footprint_mm(params):
    extent = _layout(params)[3]
    return 2 * extent, 2 * extent


def _torus(build, role, major, minor, at, material, *, parent, rotation=(0, 0, 0, 1), flat_permille=1000, cls='detail'):
    """A torus whose real size may exceed the 100 m dimension cap: dimensions / uniform node scale."""
    k = -(-major // 100_000)
    require(1 <= k <= 10, 'GENERATOR_DIMENSIONS', role)
    scale = (k, k, k * flat_permille / 1000)
    return build.torus(role, major // k, max(1, minor // k), at, material, parent=parent, rotation=rotation,
                       scale=scale, cls=cls)


def _lens(build, role, parent, planet, size, material, *, rotation):
    """A flattened sphere lying on the planet surface at +X of a pivot group (thin axis radial)."""
    thick = max(2, planet // 16)
    pivot = build.group(role + '/pivot', (0, 0, 0), parent=parent, rotation=rotation)
    build.sphere(role, (thick, 2 * size, 2 * size), (planet - thick // 4, 0, 0), material, parent=pivot, cls='detail')


def generate(build, params):
    check(params)
    radius, rings, moons, _ = _layout(params)
    style = params['style']
    d, k = 2 * radius, 1
    if d > 100_000:
        k = -(-d // 100_000)
    build.sphere('planet', (d // k, d // k, d // k), (0, 0, 0), 'surface', scale=(k, k, k))

    tilt = build.group('tilt', (0, 0, 0), rotation=quaternion('x', params['axial_tilt_deg']))
    for index, (inner, outer) in enumerate(rings):
        width = outer - inner
        _torus(build, 'ring:%d' % index, (inner + outer) // 2, width // 2, (0, 0, 0), 'ring', parent=tilt,
               flat_permille=RING_FLAT_PERMILLE)

    for index, (orbit, size) in enumerate(moons):
        spin = build.stream('moon', index)
        angle = spin.integer(0, 71) * 5
        incline = spin.choice(_INCLINATIONS)
        turn = multiply(quaternion('x', incline), quaternion('z', angle))
        pivot = build.group('moon:%d/pivot' % index, (0, 0, 0), rotation=turn)
        inverse = (-turn[0], -turn[1], -turn[2], turn[3])
        build.sphere('moon:%d' % index, (2 * size, 2 * size, 2 * size), (orbit, 0, 0), 'moon', parent=pivot,
                     rotation=inverse)
        if build.detail() and params['orbit_paths']:
            _torus(build, 'moon:%d/path' % index, orbit, max(120, orbit // 120), (0, 0, 0), 'orbit', parent=pivot)

    if build.lod != 'impostor' and params['glow'] != 'none':
        bead = max(250, radius // 24)
        if params['glow'] == 'equatorial':
            _torus(build, 'glow:equator', radius + bead // 2, bead, (0, 0, 0), 'glow', parent=tilt)
        else:
            lift = radius * 92 // 100
            ring = isqrt(max(1, radius * radius - lift * lift)) + bead // 2
            for name, sign in (('north', 1), ('south', -1)):
                _torus(build, 'glow:' + name, ring, bead, (0, 0, sign * (lift + bead // 4)), 'glow', parent=tilt)

    if build.detail():
        if style == 'gas':
            stream = build.stream('bands')
            for index, base in enumerate((-62, -30, 30, 62)):
                z = radius * (base + stream.integer(-4, 4)) // 100
                bead = max(300, radius // 14)
                major = isqrt(max(1, radius * radius - z * z)) - bead // 3
                _torus(build, 'band:%d' % index, major, bead, (0, 0, z), 'feature', parent=tilt)
        elif style == 'ice':
            for name, angle in (('cap:north', -90), ('cap:south', 90)):
                _lens(build, name, tilt, radius, radius * 52 // 100, 'feature', rotation=quaternion('y', angle))
            stream = build.stream('patches')
            for index in range(2):
                lon, lat = stream.integer(0, 71) * 5, stream.integer(-8, 8) * 5
                _lens(build, 'patch:%d' % index, tilt, radius, radius * 28 // 100, 'feature',
                      rotation=multiply(quaternion('z', lon), quaternion('y', -lat)))
        else:
            stream = build.stream('continents')
            for index in range(5):
                lon, lat = stream.integer(0, 71) * 5, stream.integer(-12, 12) * 5
                size = radius * stream.integer(22, 40) // 100
                _lens(build, 'continent:%d' % index, tilt, radius, size, 'feature',
                      rotation=multiply(quaternion('z', lon), quaternion('y', -lat)))
    return {'moons': len(moons), 'rings': len(rings)}
