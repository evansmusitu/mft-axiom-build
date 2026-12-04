"""Semantic PBR materials: colour management, material classes, layered recipes, MaterialX export.

Pure, deterministic and offline: no file or network I/O, no ``random``, no
evaluation of input and no external reference resolution. A recipe is
untrusted typed JSON (integers and strings only); the output is inert typed
data that stays QUARANTINED. Nothing here authorizes execution or commercial
use, and nothing claims that the result looks the same in any other renderer.

The ONLY executable material in the Studio is ``principled.v1`` (scene-linear
``base_color``, ``metallic``, ``roughness``, ``emission_color``,
``emission_strength``). A recipe describes *intent* (a class such as steel or
oak plus weathering layers); ``compile_recipe`` lowers it to those five fields
and reports everything that was approximated or lost. A class that needs a
channel ``principled.v1`` does not have (transmission, IOR, subsurface, sheen,
coat) is rejected unless the recipe asks for ``fallback: 'opaque_proxy'``, and
then the report lists every lost channel.

Recipe profile (``musitu.studio.material-recipe.v2``), closed keys::

    schema            required  'musitu.studio.material-recipe.v2'
    class             required  a key of CLASSES
    fallback          required  'none' | 'opaque_proxy'
    color_srgb8       optional  [r, g, b] integers 0..255 (sRGB, 8 bit)
    roughness_permille optional integer inside the class range
    layers            optional  up to 3 of {kind, amount_permille 1..1000[, color_srgb8]}
                                kinds dust|oxide|wear need a colour, wet forbids it;
                                strictly in the order wear, oxide, dust, wet (no duplicates)
    emission          optional  {color_srgb8, strength_permille 0..10000}, emissive classes only
    variation         optional  {seed 0..2**32-1, hue_permille 0..200, value_permille 0..300}

Colour management: authoring colours are sRGB 8-bit codes, converted with the
exact IEC 61966-2-1 piecewise transfer function to scene-linear Rec.709 and
rounded to 6 decimals. The table is computed with ``decimal`` (60 digits), so
it does not depend on the platform ``pow``. All blending is integer arithmetic
on micro-units (1e-6) in linear space with half-up rounding, so the same
recipe always gives the same floats.
"""
import hashlib
import math
import re
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from types import MappingProxyType
from typing import NamedTuple, Tuple

from ..msl_v2.normalize import digest

RECIPE_SCHEMA = 'musitu.studio.material-recipe.v2'
REPORT_SCHEMA = 'musitu.studio.material-report.v1'
VERSION = 'material-recipe/2.0.0'
CHANNELS = ('coat', 'ior', 'sheen', 'subsurface', 'transmission')
FALLBACKS = ('none', 'opaque_proxy')
LAYER_ORDER = ('wear', 'oxide', 'dust', 'wet')
MAX_LAYERS = 3
MAX_EMISSION_PERMILLE = 10000
MAX_NAME_LEN = 32
NAME = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,47}')
TAG = re.compile(r'[a-z][a-z0-9_-]{0,47}')
MICRO = 1_000_000


class MaterialRejected(ValueError):
    """Fail-closed rejection with a stable code; never includes input bytes."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def require(ok, code):
    if not ok:
        raise MaterialRejected(code)


# ---------------------------------------------------------------- colour management

def _build_table():
    with localcontext() as ctx:
        ctx.prec = 60
        out = []
        for code in range(256):
            c = Decimal(code) / Decimal(255)
            if c <= Decimal('0.04045'):
                x = c / Decimal('12.92')
            else:
                x = ((c + Decimal('0.055')) / Decimal('1.055')) ** Decimal('2.4')
            out.append(int((x * MICRO).to_integral_value(rounding=ROUND_HALF_EVEN)))
        return tuple(out)


_LIN_MICRO = _build_table()


def srgb8_to_linear(value):
    """sRGB 8-bit code (int 0..255) -> scene-linear float, IEC 61966-2-1, rounded to 6 decimals."""
    require(type(value) is int and 0 <= value <= 255, 'MAT_COLOR')
    return round(_LIN_MICRO[value] / MICRO, 6)


def _within(value, low, high):
    """A finite int or float inside [low, high]; never converts a huge integer to float."""
    if type(value) is int:
        return low <= value <= high
    return type(value) is float and math.isfinite(value) and low <= value <= high


def linear_to_srgb8(value):
    """Scene-linear float 0..1 -> nearest sRGB 8-bit code (inverse IEC 61966-2-1 piecewise)."""
    require(_within(value, 0, 1), 'MAT_COLOR')
    x = float(value)
    encoded = 12.92 * x if x <= 0.0031308 else 1.055 * math.pow(x, 1 / 2.4) - 0.055
    return min(255, max(0, int(math.floor(encoded * 255 + 0.5))))


def _lin_micro(triple):
    return [_LIN_MICRO[v] for v in triple]


# ---------------------------------------------------------------- material classes

class ClassSpec(NamedTuple):
    group: str
    color: Tuple[int, int, int]         # default sRGB 8-bit colour
    metallic: int                       # 0 or 1
    roughness: int                      # default, permille
    rough_lo: int                       # allowed range, permille
    rough_hi: int
    emissive: bool
    emission_color: Tuple[int, int, int]
    emission_permille: int              # default strength in permille of 1.0 (0 when not emissive)
    requires: Tuple[str, ...]           # channels principled.v1 does not have


def _c(group, color, metallic, rough, lo, hi):
    return ClassSpec(group, color, metallic, rough, lo, hi, False, (0, 0, 0), 0, ())


def _e(color, rough, lo, hi, strength):
    return ClassSpec('emissive', color, 0, rough, lo, hi, True, color, strength, ())


def _x(group, color, rough, lo, hi, requires):
    return ClassSpec(group, color, 0, rough, lo, hi, False, (0, 0, 0), 0, tuple(sorted(requires)))


# Metal colours are approximate published F0 reflectances in sRGB (not measured here).
CLASSES = MappingProxyType({
    'steel': _c('metal', (170, 172, 176), 1, 350, 200, 700),
    'aluminium': _c('metal', (245, 246, 246), 1, 300, 150, 650),
    'copper': _c('metal', (250, 208, 192), 1, 300, 150, 650),
    'gold': _c('metal', (255, 226, 155), 1, 250, 100, 600),
    'titanium': _c('metal', (195, 186, 170), 1, 400, 200, 700),
    'chrome': _c('metal', (196, 197, 196), 1, 60, 20, 200),
    'concrete': _c('mineral', (128, 128, 126), 0, 850, 600, 1000),
    'asphalt': _c('mineral', (48, 48, 50), 0, 900, 700, 1000),
    'granite': _c('mineral', (110, 108, 108), 0, 450, 200, 800),
    'ceramic': _c('mineral', (235, 233, 228), 0, 150, 50, 400),
    'brick': _c('mineral', (150, 75, 60), 0, 800, 600, 950),
    'oak': _c('organic', (150, 105, 60), 0, 650, 400, 850),
    'soil': _c('organic', (70, 52, 38), 0, 950, 800, 1000),
    'grass': _c('organic', (62, 98, 38), 0, 900, 750, 1000),
    'foliage': _c('organic', (46, 84, 36), 0, 600, 400, 850),
    'sand': _c('organic', (194, 170, 125), 0, 950, 800, 1000),
    'snow': _c('organic', (240, 244, 248), 0, 800, 500, 950),
    'rock': _c('organic', (100, 95, 88), 0, 850, 500, 1000),
    'plastic_matte': _c('synthetic', (200, 200, 200), 0, 600, 450, 850),
    'plastic_gloss': _c('synthetic', (200, 200, 200), 0, 150, 50, 300),
    'rubber': _c('synthetic', (30, 30, 30), 0, 800, 600, 1000),
    'paint_matte': _c('synthetic', (180, 180, 175), 0, 700, 500, 900),
    'paint_gloss': _c('synthetic', (180, 30, 30), 0, 200, 50, 350),
    'carbon_fibre': _c('synthetic', (25, 25, 28), 0, 300, 150, 500),
    'neon': _e((255, 80, 200), 200, 50, 500, 4000),
    'panel': _e((255, 244, 229), 400, 100, 800, 1500),
    'softbox': _e((255, 255, 255), 600, 300, 900, 3000),
    # Not representable in principled.v1: they say so through ``requires``.
    'glass': _x('transparent', (190, 210, 215), 30, 0, 150, ('transmission', 'ior')),
    'water': _x('transparent', (60, 110, 130), 20, 0, 100, ('transmission', 'ior')),
    'skin': _x('organic', (224, 172, 150), 500, 300, 700, ('subsurface',)),
    'fabric': _x('synthetic', (120, 110, 130), 900, 700, 1000, ('sheen',)),
    'car_paint': _x('synthetic', (120, 10, 10), 100, 30, 250, ('coat',)),
})

# ---------------------------------------------------------------- recipe validation

_TOP_REQUIRED = {'schema', 'class', 'fallback'}
_TOP_OPTIONAL = {'color_srgb8', 'roughness_permille', 'layers', 'emission', 'variation'}
_LAYER_COLOR = {'dust': True, 'oxide': True, 'wear': True, 'wet': False}


def _int(value, lo, hi, code):
    require(type(value) is int and lo <= value <= hi, code)
    return value


def _color(value, code='MAT_COLOR'):
    require(type(value) is list and len(value) == 3, code)
    for part in value:
        _int(part, 0, 255, code)
    return value


def _closed(value, required, optional, code):
    require(type(value) is dict and len(value) <= len(required) + len(optional) + 1
            and all(type(k) is str for k in value)
            and set(required) <= set(value) <= set(required) | set(optional), code)


def validate_recipe(data):
    """Return ``data`` unchanged when it is a valid material recipe; raise MaterialRejected otherwise."""
    _closed(data, _TOP_REQUIRED, _TOP_OPTIONAL, 'MAT_FIELDS')
    require(data['schema'] == RECIPE_SCHEMA and type(data['schema']) is str, 'MAT_SCHEMA')
    name = data['class']
    require(type(name) is str and len(name) <= MAX_NAME_LEN and name in CLASSES, 'MAT_CLASS')
    spec = CLASSES[name]
    require(type(data['fallback']) is str and data['fallback'] in FALLBACKS, 'MAT_FALLBACK')
    require(not spec.requires or data['fallback'] == 'opaque_proxy', 'MAT_UNREPRESENTABLE')
    if 'color_srgb8' in data:
        _color(data['color_srgb8'])
    if 'roughness_permille' in data:
        _int(data['roughness_permille'], spec.rough_lo, spec.rough_hi, 'MAT_ROUGHNESS')
    if 'layers' in data:
        layers = data['layers']
        require(type(layers) is list and len(layers) <= MAX_LAYERS, 'MAT_LAYER_COUNT')
        seen = []
        for layer in layers:
            require(type(layer) is dict and all(type(k) is str for k in layer) and len(layer) <= 3
                    and {'kind', 'amount_permille'} <= set(layer) <= {'kind', 'amount_permille', 'color_srgb8'},
                    'MAT_LAYER_FIELDS')
            kind = layer['kind']
            require(type(kind) is str and kind in LAYER_ORDER, 'MAT_LAYER_KIND')
            require(kind not in seen, 'MAT_LAYER_DUPLICATE')
            require(not seen or LAYER_ORDER.index(seen[-1]) < LAYER_ORDER.index(kind), 'MAT_LAYER_ORDER')
            seen.append(kind)
            _int(layer['amount_permille'], 1, 1000, 'MAT_LAYER_AMOUNT')
            require(('color_srgb8' in layer) == _LAYER_COLOR[kind], 'MAT_LAYER_COLOR')
            if 'color_srgb8' in layer:
                _color(layer['color_srgb8'], 'MAT_LAYER_COLOR')
    if 'emission' in data:
        require(spec.emissive, 'MAT_EMISSION_CLASS')
        emission = data['emission']
        _closed(emission, {'color_srgb8', 'strength_permille'}, (), 'MAT_EMISSION')
        _color(emission['color_srgb8'], 'MAT_EMISSION')
        _int(emission['strength_permille'], 0, MAX_EMISSION_PERMILLE, 'MAT_EMISSION')
    if 'variation' in data:
        variation = data['variation']
        _closed(variation, {'seed', 'hue_permille', 'value_permille'}, (), 'MAT_VARIATION')
        _int(variation['seed'], 0, 2 ** 32 - 1, 'MAT_VARIATION')
        _int(variation['hue_permille'], 0, 200, 'MAT_VARIATION')
        _int(variation['value_permille'], 0, 300, 'MAT_VARIATION')
    return data


validate_recipe.VERSION = VERSION

# ---------------------------------------------------------------- compilation

def _mix(a, b, w):
    """Integer lerp with weight ``w`` permille toward ``b``; half-up rounding, a and b non-negative."""
    return (a * (1000 - w) + b * w + 500) // 1000


def _scale(c, factor):
    return min(MICRO, max(0, (c * factor + 500) // 1000))


def _jitter(u16, radius):
    return ((u16 * (2 * radius + 1)) >> 16) - radius


def _variation(name, variation):
    """Offsets in permille from SHA-256(domain || seed || class): (value, (tilt_r, tilt_g, tilt_b))."""
    block = hashlib.sha256(b'musitu.studio.material-variation/1\x00' + variation['seed'].to_bytes(4, 'big')
                           + name.encode('ascii')).digest()
    words = [int.from_bytes(block[i:i + 2], 'big') for i in range(0, 8, 2)]
    value = _jitter(words[0], variation['value_permille'])
    tilt = [_jitter(w, variation['hue_permille']) for w in words[1:]]
    mean = sum(tilt) // 3
    return value, tuple(t - mean for t in tilt)


# Per-layer targets in permille (roughness, metallic) toward which ``amount`` blends.
_LAYER_TARGET = {'dust': (900, 0), 'oxide': (750, 0), 'wear': (600, None), 'wet': (100, None)}
_WET_DARKEN_PERMILLE = 300  # full wetness multiplies linear albedo by 0.70


def _floats(micro):
    return [round(v / MICRO, 6) for v in micro]


OPENPBR_MAPPING = MappingProxyType({
    'base_color': 'principled.base_color (scene-linear Rec.709, copied)',
    'base_metalness': 'principled.metallic (copied)',
    'specular_roughness': 'principled.roughness (copied; the two roughness models are NOT claimed equal)',
    'emission_color': 'principled.emission_color (scene-linear Rec.709, copied)',
    'emission_luminance': 'principled.emission_strength (copied as a scalar; PLACEHOLDER unit conversion, '
                          'not calibrated to nits)',
})
OPENPBR_UNMAPPED = ('every other open_pbr_surface input stays at its OpenPBR default',)


def compile_recipe(recipe):
    """Lower a validated recipe to ``principled.v1`` fields plus a report of every approximation."""
    validate_recipe(recipe)
    name = recipe['class']
    spec = CLASSES[name]
    color = _lin_micro(recipe.get('color_srgb8', spec.color))
    rough = recipe.get('roughness_permille', spec.roughness)
    metallic = spec.metallic * 1000

    variation_report = None
    if 'variation' in recipe:
        value, tilt = _variation(name, recipe['variation'])
        color = [_scale(_scale(c, 1000 + value), 1000 + t) for c, t in zip(color, tilt)]
        variation_report = {'seed': recipe['variation']['seed'], 'hue_permille': recipe['variation']['hue_permille'],
                            'value_permille': recipe['variation']['value_permille'],
                            'value_offset_permille': value, 'channel_tilt_permille': list(tilt),
                            'model': 'value scale then zero-mean per-channel tilt in linear space (not a true hue rotation)'}

    applied = []
    for layer in recipe.get('layers', ()):
        kind, w = layer['kind'], layer['amount_permille']
        target_rough, target_metal = _LAYER_TARGET[kind]
        if kind == 'wet':
            color = [_scale(c, 1000 - (_WET_DARKEN_PERMILLE * w + 500) // 1000) for c in color]
        else:
            color = [_mix(c, t, w) for c, t in zip(color, _lin_micro(layer['color_srgb8']))]
        rough = _mix(rough, target_rough, w)
        if target_metal is not None:
            metallic = _mix(metallic, target_metal, w)
        applied.append({'kind': kind, 'amount_permille': w})

    if spec.emissive:
        emission = recipe.get('emission', {'color_srgb8': list(spec.emission_color),
                                           'strength_permille': spec.emission_permille})
        emission_color = _floats(_lin_micro(emission['color_srgb8']))
        strength = emission['strength_permille']
    else:
        emission_color, strength = [0.0, 0.0, 0.0], 0

    lost = list(spec.requires)
    principled = {'base_color': _floats(color), 'metallic': round(metallic / 1000, 6),
                  'roughness': round(rough / 1000, 6), 'emission_color': emission_color,
                  'emission_strength': round(strength / 1000, 6)}
    _check_principled(principled)
    report = {
        'schema': REPORT_SCHEMA, 'status': 'QUARANTINED',
        'execution_authorized': False, 'commercial_approved': False,
        'recipe_schema': RECIPE_SCHEMA, 'recipe_sha256': digest(recipe), 'validator': VERSION,
        'class': name, 'group': spec.group,
        'colour_space': {'authoring': 'sRGB 8-bit, IEC 61966-2-1', 'working': 'scene-linear Rec.709',
                         'rounding': '6 decimals, integer micro-unit blending, half-up'},
        'layers_applied': applied, 'variation': variation_report,
        'emission_applied': spec.emissive,
        'fallback': recipe['fallback'], 'fallback_used': bool(lost),
        'lost_channels': lost,
        'openpbr_mapping': dict(OPENPBR_MAPPING), 'openpbr_unmapped': list(OPENPBR_UNMAPPED),
        'emission_luminance': 'PLACEHOLDER_UNIT_CONVERSION',
        'equivalence': 'NOT_CLAIMED',
    }
    return {'principled': principled, 'report': report}


_PRINCIPLED_RANGES = {'metallic': (0, 1), 'roughness': (0, 1), 'emission_strength': (0, 10)}


def _check_principled(p):
    """The exact principled.v1 field set and ranges (mirrors msl_v2.registry.MAT)."""
    require(type(p) is dict and set(p) == {'base_color', 'metallic', 'roughness', 'emission_color', 'emission_strength'},
            'MAT_COMPILED')
    for key in ('base_color', 'emission_color'):
        require(type(p[key]) is list and len(p[key]) == 3 and all(_within(v, 0, 1) for v in p[key]), 'MAT_COMPILED')
    for key, (lo, hi) in _PRINCIPLED_RANGES.items():
        require(_within(p[key], lo, hi), 'MAT_COMPILED')


# ---------------------------------------------------------------- MaterialX / OpenPBR export

def _num(x):
    n = int(round(x * MICRO))
    return '%d.%06d' % (n // MICRO, n % MICRO)


def materialx_document(name, compiled):
    """Deterministic MaterialX 1.39 text with one open_pbr_surface and one surfacematerial.

    Equivalence with the Principled implementation is NOT claimed, and
    ``emission_luminance`` is a documented placeholder unit conversion.
    Raises only MaterialRejected, whatever ``compiled`` contains.
    """
    try:
        return _materialx_document(name, compiled)
    except MaterialRejected:
        raise
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError):
        raise MaterialRejected('MAT_COMPILED') from None


def _materialx_document(name, compiled):
    require(type(name) is str and NAME.fullmatch(name) is not None, 'MAT_NAME')
    require(type(compiled) is dict and set(compiled) == {'principled', 'report'}, 'MAT_COMPILED')
    p, report = compiled['principled'], compiled['report']
    _check_principled(p)
    require(type(report) is dict and report.get('equivalence') == 'NOT_CLAIMED'
            and type(report.get('lost_channels')) is list and len(report['lost_channels']) <= len(CHANNELS)
            and all(type(c) is str and c in CHANNELS for c in report['lost_channels']), 'MAT_COMPILED')
    lost = ', '.join(report['lost_channels']) or 'none'
    shader = name + '_surface'
    color3 = lambda v: ', '.join(_num(x) for x in v)
    lines = [
        '<?xml version="1.0"?>',
        '<materialx version="1.39" colorspace="lin_rec709">',
        '  <!-- Generated by musitu materials; quarantined, not approved. Equivalence with any renderer is NOT_CLAIMED. -->',
        '  <!-- emission_luminance is a PLACEHOLDER unit conversion (principled emission_strength copied as a scalar). -->',
        '  <!-- Lost channels (not representable in principled.v1): %s -->' % lost,
        '  <open_pbr_surface name="%s" type="surfaceshader">' % shader,
        '    <input name="base_color" type="color3" value="%s" />' % color3(p['base_color']),
        '    <input name="base_metalness" type="float" value="%s" />' % _num(p['metallic']),
        '    <input name="specular_roughness" type="float" value="%s" />' % _num(p['roughness']),
        '    <input name="emission_color" type="color3" value="%s" />' % color3(p['emission_color']),
        '    <input name="emission_luminance" type="float" value="%s" />' % _num(p['emission_strength']),
        '  </open_pbr_surface>',
        '  <surfacematerial name="%s" type="material">' % name,
        '    <input name="surfaceshader" type="surfaceshader" nodename="%s" />' % shader,
        '  </surfacematerial>',
        '</materialx>',
        '',
    ]
    return '\n'.join(lines)


# ---------------------------------------------------------------- starter pack

def _plain(name, *tags, **extra):
    spec = CLASSES[name]
    recipe = {'schema': RECIPE_SCHEMA, 'class': name, 'fallback': 'opaque_proxy' if spec.requires else 'none'}
    recipe.update(extra)
    return (sorted({name.replace('_', '-'), spec.group, *tags}), recipe)


def standard_library():
    """Starter pack: list of ``(tags, recipe)``. Every recipe validates and compiles."""
    pack = [_plain(name) for name in CLASSES if not CLASSES[name].requires]
    pack += [
        _plain('steel', 'rusty', 'weathered', layers=[{'kind': 'oxide', 'amount_permille': 450, 'color_srgb8': [120, 62, 30]}]),
        _plain('concrete', 'dusty', 'weathered', layers=[{'kind': 'dust', 'amount_permille': 300, 'color_srgb8': [150, 140, 125]}]),
        _plain('asphalt', 'wet', layers=[{'kind': 'wet', 'amount_permille': 800}]),
        _plain('paint_gloss', 'worn', 'weathered', layers=[{'kind': 'wear', 'amount_permille': 250, 'color_srgb8': [150, 150, 150]}]),
        _plain('copper', 'patina', 'weathered', layers=[{'kind': 'oxide', 'amount_permille': 600, 'color_srgb8': [70, 160, 130]}]),
        _plain('brick', 'varied', variation={'seed': 7, 'hue_permille': 40, 'value_permille': 120}),
        _plain('neon', 'cyan', emission={'color_srgb8': [40, 230, 255], 'strength_permille': 6000}, color_srgb8=[40, 230, 255]),
    ]
    # Lossy opaque approximations of classes principled.v1 cannot represent; tagged so a reader sees it.
    pack += [_plain(name, 'proxy', 'lossy') for name in CLASSES if CLASSES[name].requires]
    return pack
