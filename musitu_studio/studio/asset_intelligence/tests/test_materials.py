"""Offline tests for the semantic PBR material system. Synthetic recipes only."""
import copy
import hashlib
import json
import math
import random
import re
import unittest
import xml.etree.ElementTree as ET
from decimal import Decimal, localcontext

from musitu_studio.studio.asset_intelligence import materials as mat
from musitu_studio.studio.asset_intelligence import production_v2
from musitu_studio.studio.asset_intelligence.library import AssetLibrary, typed_validators
from musitu_studio.studio.asset_intelligence.materials import MaterialRejected
from musitu_studio.studio.asset_intelligence.tests.generator_contract import Workspace
from musitu_studio.studio.msl_v2.normalize import canonical
from musitu_studio.studio.msl_v2.parse import parse_scene
from musitu_studio.studio.msl_v2.registry import MAT, check

SCHEMA = mat.RECIPE_SCHEMA
CITY = {'towers_per_side': 5, 'pitch_m': 30, 'tower_width_m': 14, 'floors_core': 60, 'floors_rim': 12,
        'landmark': True, 'streets': True}


def recipe(name='steel', **extra):
    out = {'schema': SCHEMA, 'class': name, 'fallback': 'none'}
    out.update(extra)
    return out


FULL = recipe('paint_gloss', color_srgb8=[10, 20, 30], roughness_permille=120,
              layers=[{'kind': 'wear', 'amount_permille': 100, 'color_srgb8': [200, 200, 200]},
                      {'kind': 'oxide', 'amount_permille': 200, 'color_srgb8': [120, 60, 30]},
                      {'kind': 'wet', 'amount_permille': 300}],
              variation={'seed': 99, 'hue_permille': 50, 'value_permille': 100})


def reference_micro(code):
    """Independent exact sRGB->linear in micro-units (separate code path from the module)."""
    with localcontext() as ctx:
        ctx.prec = 80
        c = Decimal(code) / 255
        x = c / Decimal('12.92') if c <= Decimal('0.04045') else ((c + Decimal('0.055')) / Decimal('1.055')) ** Decimal('2.4')
        scaled = x * 1000000
        floor = int(scaled)
        frac = scaled - floor
        return floor + (1 if frac > Decimal('0.5') or (frac == Decimal('0.5') and floor % 2) else 0)


class ColourTests(unittest.TestCase):
    def test_known_values(self):
        self.assertEqual(mat.srgb8_to_linear(0), 0.0)
        self.assertEqual(mat.srgb8_to_linear(255), 1.0)
        self.assertEqual(mat.srgb8_to_linear(10), 0.003035)
        self.assertEqual(mat.srgb8_to_linear(128), 0.215861)
        self.assertEqual(mat.srgb8_to_linear(188), 0.502886)

    def test_table_matches_independent_exact_reference(self):
        for code in range(256):
            self.assertEqual(round(mat.srgb8_to_linear(code) * 1000000), reference_micro(code), code)

    def test_float_formula_agrees_with_the_table(self):
        for code in range(256):
            c = code / 255
            x = c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            self.assertEqual(round(x, 6), mat.srgb8_to_linear(code), code)

    def test_monotonic_and_in_range(self):
        values = [mat.srgb8_to_linear(c) for c in range(256)]
        self.assertTrue(all(a < b for a, b in zip(values, values[1:])))
        self.assertTrue(all(type(v) is float and 0 <= v <= 1 for v in values))

    def test_round_trip_all_256_codes(self):
        for code in range(256):
            self.assertEqual(mat.linear_to_srgb8(mat.srgb8_to_linear(code)), code)

    def test_rounding_boundary_distance(self):
        """How close each exact value sits to a rounding boundary of the 6-decimal grid.

        Observed fact: the exact function puts two codes (128: 1.1e-10, 220: 5.1e-10)
        closer than 1e-9 to a boundary, so a 1e-9 margin is unattainable for the exact
        function. 1e-10 is still four orders of magnitude above the double-precision
        error of ``pow`` (~1e-16), and the module's table is computed in 60-digit
        decimal arithmetic anyway, so it does not depend on ``pow`` at all.
        """
        closest = {}
        with localcontext() as ctx:
            ctx.prec = 80
            for code in range(256):
                c = Decimal(code) / 255
                x = c / Decimal('12.92') if c <= Decimal('0.04045') else ((c + Decimal('0.055')) / Decimal('1.055')) ** Decimal('2.4')
                scaled = x * 1000000
                frac = scaled - int(scaled)
                closest[code] = abs(frac - Decimal('0.5')) / 1000000
        self.assertTrue(all(d >= Decimal('1e-10') for d in closest.values()), min(closest.values()))
        self.assertEqual(sorted(c for c, d in closest.items() if d < Decimal('1e-9')), [128, 220])
        # The double-precision formula is therefore safe by a factor of at least 1e6.
        self.assertTrue(all(d > Decimal('1e-12') for d in closest.values()))

    def test_rejects_bad_codes_and_values(self):
        for bad in (-1, 256, 1.0, True, False, '1', None, [1], 2 ** 80):
            with self.assertRaises(MaterialRejected) as ctx:
                mat.srgb8_to_linear(bad)
            self.assertEqual(ctx.exception.code, 'MAT_COLOR')
        for bad in (-0.1, 1.0001, float('nan'), float('inf'), True, '0.5', None):
            with self.assertRaises(MaterialRejected):
                mat.linear_to_srgb8(bad)
        self.assertEqual(mat.linear_to_srgb8(0), 0)
        self.assertEqual(mat.linear_to_srgb8(1), 255)


class ClassTableTests(unittest.TestCase):
    def test_table_is_large_closed_and_read_only(self):
        self.assertGreaterEqual(len(mat.CLASSES), 28)
        with self.assertRaises(TypeError):
            mat.CLASSES['x'] = None
        for required in ('steel', 'aluminium', 'copper', 'gold', 'titanium', 'chrome', 'concrete', 'asphalt', 'granite',
                         'ceramic', 'brick', 'oak', 'soil', 'grass', 'foliage', 'sand', 'snow', 'rock', 'plastic_matte',
                         'plastic_gloss', 'rubber', 'paint_matte', 'paint_gloss', 'carbon_fibre', 'neon', 'panel',
                         'softbox', 'glass', 'water', 'skin', 'fabric', 'car_paint'):
            self.assertIn(required, mat.CLASSES)

    def test_every_class_is_physically_bounded(self):
        for name, spec in mat.CLASSES.items():
            self.assertRegex(name, r'[a-z][a-z_]{0,31}')
            self.assertIn(spec.metallic, (0, 1), name)
            self.assertTrue(0 <= spec.rough_lo <= spec.roughness <= spec.rough_hi <= 1000, name)
            self.assertTrue(all(type(v) is int and 0 <= v <= 255 for v in spec.color) and len(spec.color) == 3, name)
            self.assertTrue(set(spec.requires) <= set(mat.CHANNELS), name)
            self.assertEqual(spec.emissive, spec.group == 'emissive', name)
            self.assertEqual(spec.emissive, spec.emission_permille > 0, name)
            if spec.group == 'metal':
                self.assertEqual(spec.metallic, 1, name)
                self.assertTrue(max(spec.color) >= 150, name)  # metals reflect strongly
            else:
                self.assertEqual(spec.metallic, 0, name)

    def test_non_representable_classes_say_so(self):
        want = {'glass': ('ior', 'transmission'), 'water': ('ior', 'transmission'), 'skin': ('subsurface',),
                'fabric': ('sheen',), 'car_paint': ('coat',)}
        for name, requires in want.items():
            self.assertEqual(mat.CLASSES[name].requires, requires)
        self.assertEqual({n for n, s in mat.CLASSES.items() if s.requires}, set(want))

    def test_defaults_compile_inside_principled_ranges(self):
        for name, spec in mat.CLASSES.items():
            compiled = mat.compile_recipe(recipe(name, fallback='opaque_proxy' if spec.requires else 'none'))
            check({'id': 'x', 'op': 'principled.v1', **compiled['principled']}, MAT)


class ValidationTests(unittest.TestCase):
    def reject(self, data, code):
        with self.assertRaises(MaterialRejected) as ctx:
            mat.validate_recipe(data)
        self.assertEqual(ctx.exception.code, code, data)
        self.assertNotIn('steel', str(ctx.exception).replace('MAT_', ''))

    def test_valid_recipes_are_returned_unchanged(self):
        for data in (recipe(), FULL, recipe('neon', emission={'color_srgb8': [1, 2, 3], 'strength_permille': 10000}),
                     recipe('glass', fallback='opaque_proxy'), recipe('steel', fallback='opaque_proxy')):
            before = copy.deepcopy(data)
            self.assertIs(mat.validate_recipe(data), data)
            self.assertEqual(data, before)
            self.assertEqual(canonical(parse_scene(canonical(data))), canonical(data))

    def test_version_attribute(self):
        self.assertEqual(mat.validate_recipe.VERSION, 'material-recipe/2.0.0')

    def test_not_an_object(self):
        for bad in (None, [], 'x', 1, 1.5, True, (), b'{}', set()):
            self.reject(bad, 'MAT_FIELDS')

    def test_top_level_fields(self):
        self.reject({}, 'MAT_FIELDS')
        for key in ('schema', 'class', 'fallback'):
            data = recipe()
            del data[key]
            self.reject(data, 'MAT_FIELDS')
        self.reject(recipe(extra=1), 'MAT_FIELDS')
        self.reject(recipe(python='x'), 'MAT_FIELDS')
        self.reject({**recipe(), 1: 2}, 'MAT_FIELDS')
        self.reject({**recipe(), **{'k%d' % i: i for i in range(100)}}, 'MAT_FIELDS')

    def test_schema_and_class_and_fallback(self):
        for bad in ('musitu.studio.material-recipe.v1', '', None, 2, ['x'], SCHEMA + ' ', SCHEMA.upper()):
            self.reject({**recipe(), 'schema': bad}, 'MAT_SCHEMA')
        for bad in ('unknown', '', 'Steel', 'steel ', None, 3, ['steel'], 'x' * 10000, '__proto__', {'a': 1}):
            self.reject({**recipe(), 'class': bad}, 'MAT_CLASS')
        for bad in ('', 'None', 'proxy', None, True, 0, ['none'], 'opaque_proxy '):
            self.reject({**recipe(), 'fallback': bad}, 'MAT_FALLBACK')

    def test_floats_and_bools_are_rejected_everywhere(self):
        self.reject(recipe(roughness_permille=350.0), 'MAT_ROUGHNESS')
        self.reject(recipe(roughness_permille=True), 'MAT_ROUGHNESS')
        self.reject(recipe(color_srgb8=[1.0, 2, 3]), 'MAT_COLOR')
        self.reject(recipe(color_srgb8=[True, 2, 3]), 'MAT_COLOR')
        self.reject(recipe(layers=[{'kind': 'wet', 'amount_permille': 100.0}]), 'MAT_LAYER_AMOUNT')
        self.reject(recipe(layers=[{'kind': 'wet', 'amount_permille': True}]), 'MAT_LAYER_AMOUNT')
        self.reject(recipe(variation={'seed': 1.0, 'hue_permille': 0, 'value_permille': 0}), 'MAT_VARIATION')
        self.reject(recipe('neon', emission={'color_srgb8': [1, 2, 3], 'strength_permille': 1.5}), 'MAT_EMISSION')
        self.reject(recipe('neon', emission={'color_srgb8': [1, 2, 3], 'strength_permille': float('nan')}), 'MAT_EMISSION')

    def test_colour_matrix(self):
        for bad in ([], [1, 2], [1, 2, 3, 4], [-1, 0, 0], [0, 256, 0], [0, 0, 2 ** 70], 'abc', '#ffffff', (1, 2, 3), None, 5,
                    {'r': 1}, [[1], 2, 3], ['1', 2, 3]):
            self.reject(recipe(color_srgb8=bad), 'MAT_COLOR')
        self.reject(recipe(color_srgb8=[0] * 100000), 'MAT_COLOR')

    def test_roughness_must_be_inside_the_class_range(self):
        spec = mat.CLASSES['steel']
        for ok in (spec.rough_lo, spec.rough_hi, spec.roughness):
            mat.validate_recipe(recipe(roughness_permille=ok))
        for bad in (spec.rough_lo - 1, spec.rough_hi + 1, -1, 0, 1000, 10 ** 12, '350', None, [350]):
            self.reject(recipe(roughness_permille=bad), 'MAT_ROUGHNESS')
        for name, s in mat.CLASSES.items():
            kw = {'fallback': 'opaque_proxy'} if s.requires else {}
            mat.validate_recipe({**recipe(name, **kw), 'roughness_permille': s.rough_lo})
            mat.validate_recipe({**recipe(name, **kw), 'roughness_permille': s.rough_hi})
            if s.rough_lo > 0:
                self.reject({**recipe(name, **kw), 'roughness_permille': s.rough_lo - 1}, 'MAT_ROUGHNESS')
            if s.rough_hi < 1000:
                self.reject({**recipe(name, **kw), 'roughness_permille': s.rough_hi + 1}, 'MAT_ROUGHNESS')

    def test_layer_matrix(self):
        dust = {'kind': 'dust', 'amount_permille': 100, 'color_srgb8': [1, 2, 3]}
        wet = {'kind': 'wet', 'amount_permille': 100}
        wear = {'kind': 'wear', 'amount_permille': 100, 'color_srgb8': [1, 2, 3]}
        oxide = {'kind': 'oxide', 'amount_permille': 100, 'color_srgb8': [1, 2, 3]}
        mat.validate_recipe(recipe(layers=[]))
        mat.validate_recipe(recipe(layers=[wear, oxide, dust]))
        mat.validate_recipe(recipe(layers=[oxide, dust, wet]))
        self.reject(recipe(layers=[wear, oxide, dust, wet]), 'MAT_LAYER_COUNT')   # too many
        self.reject(recipe(layers=[dust] * 4), 'MAT_LAYER_COUNT')
        self.reject(recipe(layers=[dust] * 5000), 'MAT_LAYER_COUNT')
        self.reject(recipe(layers=[dust, dust]), 'MAT_LAYER_DUPLICATE')            # duplicates
        self.reject(recipe(layers=[wet, wet]), 'MAT_LAYER_DUPLICATE')
        self.reject(recipe(layers=[dust, wear]), 'MAT_LAYER_ORDER')                # canonical order only
        self.reject(recipe(layers=[wet, dust]), 'MAT_LAYER_ORDER')
        for bad in (None, {}, 'dust', 3, ({},)):
            self.reject(recipe(layers=bad), 'MAT_LAYER_COUNT')
        for bad in ([None], ['dust'], [[]], [{}], [{'kind': 'wet'}], [{'amount_permille': 5}],
                    [{**wet, 'extra': 1}], [{**dust, 'extra': 1}], [{**wet, 1: 2}]):
            self.reject(recipe(layers=bad), 'MAT_LAYER_FIELDS')
        for bad in ('mud', '', None, 7, 'Dust', ['dust'], 'dust '):
            self.reject(recipe(layers=[{**wet, 'kind': bad}]), 'MAT_LAYER_KIND')
        for bad in (0, -1, 1001, 10 ** 9, '5', None, 5.0, [5]):
            self.reject(recipe(layers=[{**wet, 'amount_permille': bad}]), 'MAT_LAYER_AMOUNT')
        mat.validate_recipe(recipe(layers=[{**wet, 'amount_permille': 1}]))
        mat.validate_recipe(recipe(layers=[{**wet, 'amount_permille': 1000}]))
        self.reject(recipe(layers=[{**wet, 'color_srgb8': [1, 2, 3]}]), 'MAT_LAYER_COLOR')    # wet takes no colour
        for kind in ('dust', 'oxide', 'wear'):
            self.reject(recipe(layers=[{'kind': kind, 'amount_permille': 5}]), 'MAT_LAYER_COLOR')
            for bad in ([1, 2], [1, 2, 256], 'red', None, [1, 2, 3.0]):
                self.reject(recipe(layers=[{'kind': kind, 'amount_permille': 5, 'color_srgb8': bad}]), 'MAT_LAYER_COLOR')

    def test_emission_matrix(self):
        good = {'color_srgb8': [10, 20, 30], 'strength_permille': 500}
        for name, spec in mat.CLASSES.items():
            if spec.emissive:
                mat.validate_recipe(recipe(name, emission=good))
            else:
                kw = {'fallback': 'opaque_proxy'} if spec.requires else {}
                self.reject({**recipe(name, **kw), 'emission': good}, 'MAT_EMISSION_CLASS')
        for bad in (None, [], {}, 'x', {'color_srgb8': [1, 2, 3]}, {'strength_permille': 1}, {**good, 'extra': 1}, 5):
            self.reject(recipe('neon', emission=bad), 'MAT_EMISSION')
        for bad in (-1, 10001, 10 ** 12, '5', None):
            self.reject(recipe('neon', emission={**good, 'strength_permille': bad}), 'MAT_EMISSION')
        mat.validate_recipe(recipe('neon', emission={**good, 'strength_permille': 0}))
        mat.validate_recipe(recipe('neon', emission={**good, 'strength_permille': 10000}))
        for bad in ([], [1, 2, 300], None, 'white'):
            self.reject(recipe('neon', emission={**good, 'color_srgb8': bad}), 'MAT_EMISSION')

    def test_variation_matrix(self):
        good = {'seed': 5, 'hue_permille': 10, 'value_permille': 10}
        mat.validate_recipe(recipe(variation=good))
        mat.validate_recipe(recipe(variation={'seed': 0, 'hue_permille': 0, 'value_permille': 0}))
        mat.validate_recipe(recipe(variation={'seed': 2 ** 32 - 1, 'hue_permille': 200, 'value_permille': 300}))
        for bad in (None, [], {}, 'x', {'seed': 1}, {**good, 'extra': 1}, 3):
            self.reject(recipe(variation=bad), 'MAT_VARIATION')
        for key, values in (('seed', (-1, 2 ** 32, 2 ** 80, '1', None, 1.0, True)),
                            ('hue_permille', (-1, 201, 10 ** 9, None, 1.0)),
                            ('value_permille', (-1, 301, 10 ** 9, None, 1.0))):
            for bad in values:
                self.reject(recipe(variation={**good, key: bad}), 'MAT_VARIATION')

    def test_unrepresentable_classes_need_the_explicit_fallback(self):
        for name in ('glass', 'water', 'skin', 'fabric', 'car_paint'):
            self.reject(recipe(name), 'MAT_UNREPRESENTABLE')
            with self.assertRaises(MaterialRejected) as ctx:
                mat.compile_recipe(recipe(name))
            self.assertEqual(ctx.exception.code, 'MAT_UNREPRESENTABLE')
            mat.validate_recipe(recipe(name, fallback='opaque_proxy'))

    def test_error_messages_never_echo_input(self):
        secret = 'SECRET-' + 'Z' * 40
        for data in (recipe(**{secret: 1}), {**recipe(), 'class': secret}, {**recipe(), 'fallback': secret},
                     recipe(layers=[{'kind': secret, 'amount_permille': 1}])):
            with self.assertRaises(MaterialRejected) as ctx:
                mat.validate_recipe(data)
            self.assertNotIn('SECRET', str(ctx.exception))
            self.assertTrue(re.fullmatch(r'MAT_[A-Z_]+', ctx.exception.code))

    def test_hostile_structures_are_bounded(self):
        deep = []
        for _ in range(5000):
            deep = [deep]
        for bad in (deep, recipe(color_srgb8=deep), recipe(layers=deep), {'schema': deep, 'class': deep, 'fallback': deep}):
            with self.assertRaises(MaterialRejected):
                mat.validate_recipe(bad)
        cyc = recipe()
        cyc['layers'] = [cyc]
        with self.assertRaises(MaterialRejected):
            mat.validate_recipe(cyc)


class CompileTests(unittest.TestCase):
    def test_known_compilation_of_defaults(self):
        got = mat.compile_recipe(recipe('steel'))['principled']
        self.assertEqual(got, {'base_color': [0.401978, 0.412543, 0.434154], 'metallic': 1.0, 'roughness': 0.35,
                               'emission_color': [0.0, 0.0, 0.0], 'emission_strength': 0.0})
        got = mat.compile_recipe(recipe('concrete', color_srgb8=[128, 128, 128], roughness_permille=700))['principled']
        self.assertEqual(got['base_color'], [0.215861] * 3)
        self.assertEqual((got['metallic'], got['roughness']), (0.0, 0.7))

    def test_deterministic_and_pure(self):
        data = copy.deepcopy(FULL)
        a = mat.compile_recipe(data)
        self.assertEqual(data, FULL)
        b = mat.compile_recipe(copy.deepcopy(FULL))
        self.assertEqual(canonical(a), canonical(b))
        self.assertEqual(a['report']['recipe_sha256'], hashlib.sha256(canonical(FULL)).hexdigest())

    def test_outputs_are_six_decimal_floats(self):
        out = mat.compile_recipe(FULL)['principled']
        for value in out['base_color'] + out['emission_color'] + [out['metallic'], out['roughness'], out['emission_strength']]:
            self.assertIs(type(value), float)
            self.assertEqual(round(value, 6), value)
            self.assertEqual(value, float('%.6f' % value))

    def test_layer_blend_weights_are_documented_integer_arithmetic(self):
        base = mat.srgb8_to_linear
        micro = lambda code: round(base(code) * 1000000)
        # dust 250 permille toward (255,255,255) on a mid-grey class colour
        out = mat.compile_recipe(recipe('concrete', color_srgb8=[128, 128, 128], roughness_permille=800,
                                        layers=[{'kind': 'dust', 'amount_permille': 250, 'color_srgb8': [255, 255, 255]}]))
        expect = (micro(128) * 750 + 1000000 * 250 + 500) // 1000
        self.assertEqual(out['principled']['base_color'], [expect / 1e6] * 3)
        self.assertEqual(out['principled']['roughness'], ((800 * 750 + 900 * 250 + 500) // 1000) / 1000)
        # dust removes metalness proportionally
        steel = mat.compile_recipe(recipe('steel', layers=[{'kind': 'dust', 'amount_permille': 400, 'color_srgb8': [90, 90, 90]}]))
        self.assertEqual(steel['principled']['metallic'], 0.6)
        # wet darkens by 30 % at full amount and pulls roughness toward 0.1
        wet = mat.compile_recipe(recipe('concrete', color_srgb8=[255, 255, 255], layers=[{'kind': 'wet', 'amount_permille': 1000}]))
        self.assertEqual(wet['principled']['base_color'], [0.7] * 3)
        self.assertEqual(wet['principled']['roughness'], 0.1)
        # wear keeps metalness and blends roughness toward 0.6
        wear = mat.compile_recipe(recipe('steel', roughness_permille=400, layers=[{'kind': 'wear', 'amount_permille': 500, 'color_srgb8': [255, 255, 255]}]))
        self.assertEqual((wear['principled']['metallic'], wear['principled']['roughness']), (1.0, 0.5))
        # oxide: metalness toward 0
        ox = mat.compile_recipe(recipe('copper', layers=[{'kind': 'oxide', 'amount_permille': 1000, 'color_srgb8': [10, 10, 10]}]))
        self.assertEqual((ox['principled']['metallic'], ox['principled']['roughness']), (0.0, 0.75))
        self.assertEqual(ox['principled']['base_color'], [mat.srgb8_to_linear(10)] * 3)

    def test_layers_change_the_result_and_extremes_stay_in_range(self):
        plain = mat.compile_recipe(recipe('oak'))['principled']
        for kind, extra in (('dust', {'color_srgb8': [200, 200, 200]}), ('wet', {}), ('oxide', {'color_srgb8': [90, 40, 10]}),
                            ('wear', {'color_srgb8': [250, 250, 250]})):
            for amount in (1, 500, 1000):
                out = mat.compile_recipe(recipe('oak', layers=[{'kind': kind, 'amount_permille': amount, **extra}]))['principled']
                check({'id': 'x', 'op': 'principled.v1', **out}, MAT)
            full = mat.compile_recipe(recipe('oak', layers=[{'kind': kind, 'amount_permille': 1000, **extra}]))['principled']
            self.assertNotEqual(full, plain, kind)

    def test_variation_is_seeded_sha256_and_deterministic(self):
        def go(seed, **kw):
            return mat.compile_recipe(recipe('brick', variation={'seed': seed, 'hue_permille': 150, 'value_permille': 250, **kw}))
        a, a2, b = go(1), go(1), go(2)
        self.assertEqual(canonical(a), canonical(a2))
        self.assertNotEqual(a['principled']['base_color'], b['principled']['base_color'])
        outputs = {tuple(go(s)['principled']['base_color']) for s in range(40)}
        self.assertGreater(len(outputs), 30)
        # derivation is documented SHA-256, pinned independently
        block = hashlib.sha256(b'musitu.studio.material-variation/1\x00' + (1).to_bytes(4, 'big') + b'brick').digest()
        words = [int.from_bytes(block[i:i + 2], 'big') for i in range(0, 8, 2)]
        value = ((words[0] * 501) >> 16) - 250
        self.assertEqual(a['report']['variation']['value_offset_permille'], value)
        tilt = [((w * 301) >> 16) - 150 for w in words[1:]]
        mean = sum(tilt) // 3
        self.assertEqual(a['report']['variation']['channel_tilt_permille'], [t - mean for t in tilt])
        # zero amplitude changes nothing
        base = mat.compile_recipe(recipe('brick'))['principled']
        self.assertEqual(mat.compile_recipe(recipe('brick', variation={'seed': 9, 'hue_permille': 0, 'value_permille': 0}))['principled'], base)
        # bounded: stays inside the principled range even at the extremes
        for s in range(200):
            out = mat.compile_recipe(recipe('snow', variation={'seed': s, 'hue_permille': 200, 'value_permille': 300}))['principled']
            check({'id': 'x', 'op': 'principled.v1', **out}, MAT)

    def test_variation_does_not_use_random(self):
        state = random.getstate()
        mat.compile_recipe(FULL)
        self.assertEqual(random.getstate(), state)
        with open(mat.__file__, encoding='utf-8') as handle:
            source = handle.read()
        self.assertNotRegex(source, r'(?m)^\s*(import random|from random)')
        for banned in ('eval(', 'exec(', 'open(', 'urllib', 'socket', 'subprocess', 'pickle'):
            self.assertNotIn(banned, source)

    def test_emission(self):
        out = mat.compile_recipe(recipe('neon', emission={'color_srgb8': [255, 0, 0], 'strength_permille': 7500}))['principled']
        self.assertEqual(out['emission_color'], [1.0, 0.0, 0.0])
        self.assertEqual(out['emission_strength'], 7.5)
        default = mat.compile_recipe(recipe('panel'))['principled']
        self.assertEqual(default['emission_strength'], 1.5)
        self.assertEqual(default['emission_color'], [mat.srgb8_to_linear(c) for c in mat.CLASSES['panel'].emission_color])
        self.assertEqual(mat.compile_recipe(recipe('neon', emission={'color_srgb8': [1, 1, 1], 'strength_permille': 10000}))['principled']['emission_strength'], 10.0)
        self.assertEqual(mat.compile_recipe(recipe('steel'))['principled']['emission_strength'], 0.0)

    def test_report_is_complete_and_never_approves(self):
        report = mat.compile_recipe(FULL)['report']
        self.assertEqual(report['class'], 'paint_gloss')
        self.assertEqual(report['status'], 'QUARANTINED')
        self.assertIs(report['execution_authorized'], False)
        self.assertIs(report['commercial_approved'], False)
        self.assertEqual(report['equivalence'], 'NOT_CLAIMED')
        self.assertEqual(report['colour_space']['working'], 'scene-linear Rec.709')
        self.assertEqual([x['kind'] for x in report['layers_applied']], ['wear', 'oxide', 'wet'])
        self.assertEqual(report['lost_channels'], [])
        self.assertEqual(report['fallback'], 'none')
        self.assertFalse(report['fallback_used'])
        self.assertEqual(set(report['openpbr_mapping']),
                         {'base_color', 'base_metalness', 'specular_roughness', 'emission_color', 'emission_luminance'})
        self.assertEqual(report['emission_luminance'], 'PLACEHOLDER_UNIT_CONVERSION')
        self.assertIn('PLACEHOLDER', report['openpbr_mapping']['emission_luminance'])
        self.assertTrue(report['variation']['seed'] == 99)
        # JSON-stable, integers/strings/bools only
        json.dumps(report, allow_nan=False)
        self.assertNotIn('float', json.dumps(report))

        def walk(v):
            self.assertIsNot(type(v), float)
            if type(v) is dict:
                [walk(x) for x in v.values()]
            elif type(v) is list:
                [walk(x) for x in v]
        walk(report)

    def test_fallback_reports_every_lost_channel(self):
        for name in ('glass', 'water'):
            report = mat.compile_recipe(recipe(name, fallback='opaque_proxy'))['report']
            self.assertEqual(report['lost_channels'], ['ior', 'transmission'])
            self.assertTrue(report['fallback_used'])
            self.assertEqual(report['fallback'], 'opaque_proxy')
        self.assertEqual(mat.compile_recipe(recipe('skin', fallback='opaque_proxy'))['report']['lost_channels'], ['subsurface'])
        self.assertEqual(mat.compile_recipe(recipe('fabric', fallback='opaque_proxy'))['report']['lost_channels'], ['sheen'])
        self.assertEqual(mat.compile_recipe(recipe('car_paint', fallback='opaque_proxy'))['report']['lost_channels'], ['coat'])
        # a representable class with an unneeded fallback loses nothing
        self.assertEqual(mat.compile_recipe(recipe('steel', fallback='opaque_proxy'))['report']['lost_channels'], [])
        # the proxy is opaque: no emission, no metalness
        glass = mat.compile_recipe(recipe('glass', fallback='opaque_proxy'))['principled']
        self.assertEqual((glass['metallic'], glass['emission_strength']), (0.0, 0.0))

    def test_compile_rejects_invalid_recipes_with_the_same_code(self):
        for bad in (recipe('nothing'), recipe(extra=1), None, {}, recipe('steel', roughness_permille=5)):
            with self.assertRaises(MaterialRejected):
                mat.compile_recipe(bad)


class MaterialXTests(unittest.TestCase):
    def doc(self, name='mat_a', data=None):
        return mat.materialx_document(name, mat.compile_recipe(data or FULL))

    def test_well_formed_with_expected_values(self):
        compiled = mat.compile_recipe(FULL)
        root = ET.fromstring(mat.materialx_document('Hull_1', compiled))
        self.assertEqual(root.tag, 'materialx')
        self.assertEqual(root.get('version'), '1.39')
        self.assertEqual(root.get('colorspace'), 'lin_rec709')
        nodes = list(root)
        self.assertEqual([n.tag for n in nodes], ['open_pbr_surface', 'surfacematerial'])
        shader, material = nodes
        self.assertEqual(shader.get('type'), 'surfaceshader')
        self.assertEqual(material.get('name'), 'Hull_1')
        link = material.find('input')
        self.assertEqual((link.get('name'), link.get('type'), link.get('nodename')), ('surfaceshader', 'surfaceshader', shader.get('name')))
        inputs = {i.get('name'): (i.get('type'), i.get('value')) for i in shader.findall('input')}
        self.assertEqual(set(inputs), {'base_color', 'base_metalness', 'specular_roughness', 'emission_color', 'emission_luminance'})
        p = compiled['principled']
        self.assertEqual([float(x) for x in inputs['base_color'][1].split(',')], p['base_color'])
        self.assertEqual(inputs['base_color'][0], 'color3')
        self.assertEqual(float(inputs['base_metalness'][1]), p['metallic'])
        self.assertEqual(float(inputs['specular_roughness'][1]), p['roughness'])
        self.assertEqual([float(x) for x in inputs['emission_color'][1].split(',')], p['emission_color'])
        self.assertEqual(float(inputs['emission_luminance'][1]), p['emission_strength'])
        for key in ('base_metalness', 'specular_roughness', 'emission_luminance'):
            self.assertEqual(inputs[key][0], 'float')

    def test_emissive_values(self):
        compiled = mat.compile_recipe(recipe('neon', emission={'color_srgb8': [255, 0, 255], 'strength_permille': 10000}))
        root = ET.fromstring(mat.materialx_document('n', compiled))
        inputs = {i.get('name'): i.get('value') for i in root.find('open_pbr_surface').findall('input')}
        self.assertEqual(inputs['emission_color'], '1.000000, 0.000000, 1.000000')
        self.assertEqual(inputs['emission_luminance'], '10.000000')

    def test_deterministic_and_states_the_limits(self):
        a, b = self.doc(), self.doc()
        self.assertEqual(a, b)
        self.assertTrue(a.endswith('</materialx>\n'))
        self.assertIn('NOT_CLAIMED', a)
        self.assertIn('PLACEHOLDER', a)
        lossy = self.doc(data=recipe('glass', fallback='opaque_proxy'))
        self.assertIn('ior, transmission', lossy)
        self.assertNotIn('xmlns', a)

    def test_names(self):
        for ok in ('a', 'A1', 'Steel_01', 'x' * 48, 'a_b_c'):
            self.assertEqual(ET.fromstring(self.doc(ok)).find('surfacematerial').get('name'), ok)
        for bad in ('', '1a', '_a', 'a-b', 'a b', 'a\n', 'x' * 49, 'a"b', 'a<b', 'é', None, 5, b'a', 'a.b', 'a/b', '<x/>', 'a\x00'):
            with self.assertRaises(MaterialRejected) as ctx:
                mat.materialx_document(bad, mat.compile_recipe(FULL))
            self.assertEqual(ctx.exception.code, 'MAT_NAME')

    def test_tampered_compiled_input_is_rejected(self):
        good = mat.compile_recipe(FULL)
        cases = []
        for mutate in (lambda c: c['principled'].update(roughness=2), lambda c: c['principled'].update(metallic=-0.1),
                       lambda c: c['principled'].update(base_color=[0, 0]), lambda c: c['principled'].update(base_color=[0, 0, 1.5]),
                       lambda c: c['principled'].update(emission_strength=11), lambda c: c['principled'].update(extra=1),
                       lambda c: c['principled'].pop('roughness'), lambda c: c['principled'].update(roughness=float('nan')),
                       lambda c: c['principled'].update(roughness='0.5'), lambda c: c['principled'].update(roughness=True) or c['principled'].update(base_color=[True, 0, 0]),
                       lambda c: c['report'].update(equivalence='EQUIVALENT'), lambda c: c['report'].pop('equivalence'),
                       lambda c: c['report'].update(lost_channels=['"><x/>']), lambda c: c['report'].update(lost_channels='ior'),
                       lambda c: c.update(extra=1), lambda c: c.pop('report')):
            data = copy.deepcopy(good)
            mutate(data)
            cases.append(data)
        cases += [None, [], 'x', {}, {'principled': None, 'report': None}]
        for data in cases:
            with self.assertRaises(MaterialRejected):
                mat.materialx_document('ok', data)


class StandardLibraryTests(unittest.TestCase):
    def test_pack_is_large_valid_and_exportable(self):
        pack = mat.standard_library()
        self.assertGreaterEqual(len(pack), 24)
        self.assertEqual(canonical(pack), canonical(mat.standard_library()))
        seen = set()
        for tags, data in pack:
            self.assertTrue(type(tags) is list and 1 <= len(tags) <= 16 and tags == sorted(set(tags)))
            for tag in tags:
                self.assertRegex(tag, r'[a-z][a-z0-9_-]{0,47}')
            key = canonical(data)
            self.assertNotIn(key, seen)
            seen.add(key)
            mat.validate_recipe(data)
            compiled = mat.compile_recipe(data)
            check({'id': 'pack', 'op': 'principled.v1', **compiled['principled']}, MAT)
            ET.fromstring(mat.materialx_document('pack_item', compiled))
            self.assertEqual(compiled['report']['equivalence'], 'NOT_CLAIMED')
        classes = {d['class'] for _, d in pack}
        self.assertEqual(classes, set(mat.CLASSES))  # every class is present, lossy ones tagged
        for tags, data in pack:
            if mat.CLASSES[data['class']].requires:
                self.assertIn('lossy', tags)
                self.assertEqual(data['fallback'], 'opaque_proxy')
            else:
                self.assertEqual(data['fallback'], 'none')

    def test_tags_do_not_leak_between_calls(self):
        a = mat.standard_library()
        a[0][0].append('mutated')
        self.assertNotIn('mutated', mat.standard_library()[0][0])


class LibraryIntegrationTests(unittest.TestCase):
    def test_validator_is_picked_up(self):
        self.assertIs(typed_validators()['material'], mat.validate_recipe)

    def test_register_resolve_and_reject_through_the_library(self):
        ws = Workspace('megacity_district.v1')
        self.addCleanup(ws.close)
        lib = ws.library
        ids = {}
        for tags, data in mat.standard_library():
            record = lib.add_recipe('material', data, tags=tags, dependencies=[], curator_authorized=True)
            ids[canonical(data)] = record['asset_id']
            self.assertEqual(lib.status(record['asset_id']), 'OFFLINE_RECIPE_QUALIFIED')
            self.assertIs(record['commercial_approved'], False)
            self.assertEqual(lib.resolve_recipe(record['asset_id'], kind='material'), data)
        self.assertEqual(len(ids), len(mat.standard_library()))
        # identical recipe registers idempotently
        tags, data = mat.standard_library()[0]
        self.assertEqual(lib.add_recipe('material', data, tags=tags, dependencies=[], curator_authorized=True)['asset_id'], ids[canonical(data)])
        # discovery by tag finds only qualified recipes
        found = lib.discover('material', ['steel'])
        self.assertTrue(found)
        # the library refuses what the validator refuses, and a non-curator
        for bad in (recipe('glass'), recipe('nothing'), recipe(extra=1), recipe(roughness_permille=1.5), recipe('steel', emission={'color_srgb8': [1, 2, 3], 'strength_permille': 1})):
            with self.assertRaises(ValueError):
                lib.add_recipe('material', bad, tags=['bad'], dependencies=[], curator_authorized=True)
        with self.assertRaises(ValueError):
            lib.add_recipe('material', data, tags=['x'], dependencies=[], curator_authorized=False)

    def test_megacity_proposal_carries_material_reports(self):
        ws = Workspace('megacity_district.v1')
        self.addCleanup(ws.close)
        lib = ws.library
        recipes = {
            'structure': recipe('concrete', layers=[{'kind': 'dust', 'amount_permille': 200, 'color_srgb8': [150, 140, 125]}],
                                variation={'seed': 4, 'hue_permille': 30, 'value_permille': 60}),
            'accent': recipe('glass', fallback='opaque_proxy'),
            'light': recipe('neon', emission={'color_srgb8': [255, 240, 200], 'strength_permille': 5000}),
            'ground': recipe('asphalt', layers=[{'kind': 'wet', 'amount_permille': 600}]),
        }
        roles = {role: lib.add_recipe('material', data, tags=['city'], dependencies=[], curator_authorized=True)['asset_id']
                 for role, data in recipes.items()}
        base = ws.base(CITY, scale=50)
        raw = ws.request(base, CITY, scale_permille=50, materials=roles)
        review = production_v2.compile_request_v2(lib, raw, base_scene=base, expected_base_revision=production_v2.sha(base))
        reports = review['material_reports']
        self.assertEqual(set(reports), set(recipes))
        self.assertEqual(reports['accent']['lost_channels'], ['ior', 'transmission'])
        self.assertEqual(reports['structure']['layers_applied'], [{'kind': 'dust', 'amount_permille': 200}])
        self.assertTrue(all(r['equivalence'] == 'NOT_CLAIMED' and r['status'] == 'QUARANTINED' for r in reports.values()))
        self.assertIs(review['execution_authorized'], False)
        self.assertIs(review['commercial_approved'], False)
        # the scene carries exactly the compiled principled values, inside MSL
        scene = parse_scene(review['scene_bytes'])
        by_id = {m['id']: m for m in scene['materials']}
        for role, data in recipes.items():
            entry = by_id['M_' + roles[role][:40]]
            expected = mat.compile_recipe(data)['principled']
            self.assertEqual({k: v for k, v in entry.items() if k not in ('id', 'op')}, expected)
        # determinism: same request, same review bytes
        again = production_v2.compile_request_v2(lib, raw, base_scene=base, expected_base_revision=production_v2.sha(base))
        self.assertEqual(again, review)

    def test_native_principled_assets_still_work_next_to_recipes(self):
        ws = Workspace('megacity_district.v1')
        self.addCleanup(ws.close)
        roles = dict(ws.materials)
        roles['ground'] = ws.library.add_recipe('material', recipe('soil'), tags=['soil'], dependencies=[], curator_authorized=True)['asset_id']
        base = ws.base(CITY, scale=50)
        raw = ws.request(base, CITY, scale_permille=50, materials=roles)
        review = production_v2.compile_request_v2(ws.library, raw, base_scene=base, expected_base_revision=production_v2.sha(base))
        self.assertEqual(set(review['material_reports']), {'ground'})


class FuzzTests(unittest.TestCase):
    def outcome(self, data):
        """validate must only ever return the input or raise MaterialRejected; valid ones must compile."""
        try:
            result = mat.validate_recipe(data)
        except MaterialRejected as error:
            self.assertRegex(error.code, r'MAT_[A-Z_]+')
            return False
        self.assertIs(result, data)
        compiled = mat.compile_recipe(data)
        check({'id': 'x', 'op': 'principled.v1', **compiled['principled']}, MAT)
        return True

    @staticmethod
    def mutate(rng, node, depth=0):
        """Structural mutation of a JSON-like value."""
        junk = [None, True, False, 0, -1, 1, 255, 256, 1000, 1001, 2 ** 32, 2 ** 64, 1.5, -0.0, float('nan'), float('inf'),
                '', 'x', 'steel', 'glass', [], {}, [1, 2, 3], {'a': 1}, 'neon', 'wet', '\x00', 'é' * 5]
        kind = rng.randrange(6)
        if type(node) is dict and node:
            keys = sorted(node, key=str)
            key = keys[rng.randrange(len(keys))]
            if kind == 0:
                del node[key]
            elif kind == 1:
                node[key] = junk[rng.randrange(len(junk))]
            elif kind == 2:
                node['zz%d' % rng.randrange(5)] = junk[rng.randrange(len(junk))]
            elif kind == 3:
                node[key + 'x'] = node.pop(key)
            else:
                FuzzTests.mutate(rng, node[key], depth + 1)
        elif type(node) is list and node:
            index = rng.randrange(len(node))
            if kind == 0:
                del node[index]
            elif kind == 1:
                node[index] = junk[rng.randrange(len(junk))]
            elif kind == 2:
                node.append(copy.deepcopy(node[index]))
            elif kind == 3:
                node.reverse()
            else:
                FuzzTests.mutate(rng, node[index], depth + 1)

    def test_structural_mutation_fuzz(self):
        rng = random.Random(2099)
        corpus = [d for _, d in mat.standard_library()] + [FULL, recipe('neon', emission={'color_srgb8': [1, 2, 3], 'strength_permille': 9})]
        accepted = rejected = 0
        for round_ in range(4000):
            data = copy.deepcopy(corpus[round_ % len(corpus)])
            for _ in range(1 + rng.randrange(3)):
                self.mutate(rng, data)
            if self.outcome(data):
                accepted += 1
            else:
                rejected += 1
        self.assertGreater(rejected, 2000)
        self.assertGreater(accepted, 20)  # survivors are legitimately valid recipes

    def test_byte_flip_fuzz_through_the_bounded_parser(self):
        rng = random.Random(4099)
        corpus = [canonical(d) for _, d in mat.standard_library()[:12]] + [canonical(FULL)]
        accepted = 0
        for round_ in range(3000):
            raw = bytearray(corpus[round_ % len(corpus)])
            for _ in range(1 + rng.randrange(3)):
                raw[rng.randrange(len(raw))] = rng.randrange(256)
            try:
                data = parse_scene(bytes(raw))
            except ValueError:
                continue
            accepted += self.outcome(data)
        self.assertGreater(accepted, 5)

    def test_every_single_field_value_swap_is_rejected_or_valid(self):
        values = [None, True, -1, 0, 1, 999, 1001, 2 ** 40, 0.5, '', 'dust', [], [0, 0, 0], {}]
        for base in (FULL, recipe('neon', emission={'color_srgb8': [1, 2, 3], 'strength_permille': 9})):
            def paths(node, prefix=()):
                yield prefix
                if type(node) is dict:
                    for k in node:
                        yield from paths(node[k], prefix + (k,))
                elif type(node) is list:
                    for i, v in enumerate(node):
                        yield from paths(v, prefix + (i,))
            for path in list(paths(base))[1:]:
                for value in values:
                    data = copy.deepcopy(base)
                    holder = data
                    for step in path[:-1]:
                        holder = holder[step]
                    holder[path[-1]] = value
                    self.outcome(data)


if __name__ == '__main__':
    unittest.main()
