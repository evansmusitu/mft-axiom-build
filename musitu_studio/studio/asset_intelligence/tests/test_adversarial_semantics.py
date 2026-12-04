"""Independent adversarial (red-team) tests: materials, discovery, USD projection, oracle replay.

Everything is offline, standard library only and seeded. Passing classes pin properties that hold today;
``KnownDefects`` holds tests that FAIL on purpose: each one documents a real defect with a one-line
reproduction. Nothing here was weakened to pass.
"""
import collections
import copy
import functools
import hashlib
import json
import math
import random
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from musitu_studio.studio.asset_intelligence import (benchmark_suite, discovery, generators, materials, materialx_check,
                                                     usd_export)
from musitu_studio.studio.asset_intelligence.discovery import DiscoveryRejected
from musitu_studio.studio.asset_intelligence.generators.core import LODS
from musitu_studio.studio.asset_intelligence.library import AssetLibrary
from musitu_studio.studio.asset_intelligence.registry import LICENSE
from musitu_studio.studio.msl_native import verify
from musitu_studio.studio.msl_v2.compile_plan import compile_scene
from musitu_studio.studio.msl_v2.normalize import canonical

STUDIO = Path(__file__).resolve().parents[2]
EVIDENCE = STUDIO / 'asset_intelligence' / 'evidence' / 'interop'
SCENES = {'conformance_all_ops': STUDIO / 'msl_native' / 'fixtures' / 'conformance_all_ops.json',
          'orbit_reveal': STUDIO / 'msl_v2' / 'fixtures' / 'orbit_reveal.json'}

DEEP = []
for _ in range(20000):
    DEEP = [DEEP]


def fresh(value):
    """Copy of a junk value; the 20000-deep list is shared (nothing mutates it) because deepcopy would recurse."""
    return value if value is DEEP else copy.deepcopy(value)

JUNK = [None, True, False, 0, 1, -1, 2 ** 31, 2 ** 64, 10 ** 400, -10 ** 400, 0.5, -0.0, 1e308, float('nan'), float('inf'),
        '', ' ', 'x', 'steel', 'a\x00b', 'a\nb', 'a\r\n', '"><x/>', '--><!--', '&amp;', "'; DROP", '<![CDATA[', '\u200b',
        '\uff53\uff54\uff45\uff45\uff4c', 'ste\u0435l', '\u202e', '../../etc/passwd', '@asset@', '%s%d{}', 'a' * 5000,
        b'x', bytearray(b'x'), (1, 2), {1, 2}, [], {}, [[]], [{}], {'a': {'a': []}}, [None] * 3, {'k': 'v'}, object]
DEEP_JUNK = JUNK + [DEEP]


def oracle_report(name):
    return json.loads((EVIDENCE / (name + '.usd_oracle.json')).read_text())


def mutate_once(rng, root):
    """Apply one random structural mutation to a JSON-like value (in place on a copy of the path)."""
    slots = []

    def walk(container, key):
        value = container[key] if container is not None else root
        slots.append((container, key))
        if isinstance(value, dict):
            for k in list(value):
                walk(value, k)
        elif isinstance(value, list):
            for i in range(len(value)):
                walk(value, i)

    walk(None, None)
    container, key = rng.choice(slots)
    value = container[key] if container is not None else root
    op = rng.choice(('junk', 'junk', 'junk', 'delete', 'add', 'dup', 'tweak', 'wrap', 'append'))
    new = value
    if op == 'junk':
        new = copy.deepcopy(rng.choice(JUNK)) if rng.random() < 0.97 else rng.choice([[1, 2, 3], {'a': 1}])
    elif op == 'delete' and container is not None:
        if isinstance(container, dict):
            del container[key]
        else:
            del container[key]
        return root
    elif op == 'add' and isinstance(value, dict):
        value[rng.choice(['extra', 'kind', 'schema', 7, None, (1,), 'a\nb', ''])] = rng.choice(JUNK[:30])
    elif op == 'dup' and isinstance(value, list) and value:
        value.append(copy.deepcopy(rng.choice(value)))
    elif op == 'tweak' and type(value) in (int, float):
        new = value + rng.choice((-1, 1, 0.5, 10 ** 12, -10 ** 12, 2 ** 40))
    elif op == 'wrap':
        new = rng.choice(([value], {'a': value}, [[value]]))
    elif op == 'append' and isinstance(value, str):
        new = value + rng.choice(('\n', '\x00', '"', '<', '&', '\u0435'))
    elif op == 'append' and isinstance(value, list):
        value.append(rng.choice(JUNK[:30]))
    if container is None:
        return new
    container[key] = new
    return root


def mutate(rng, value, rounds=None):
    value = copy.deepcopy(value)
    for _ in range(rounds or rng.choice((1, 1, 1, 2, 3))):
        value = mutate_once(rng, value)
    return value


def leaves(x, path=()):
    if isinstance(x, dict):
        for k, v in x.items():
            yield from leaves(v, path + (k,))
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from leaves(v, path + (i,))
    else:
        yield path


def get_path(o, path):
    for k in path:
        o = o[k]
    return o


def set_path(o, path, value):
    get_path(o, path[:-1])[path[-1]] = value


def classify(call, expected_error):
    """Run call; return ('ok', result) | ('rejected', exc) | ('BAD', exc)."""
    try:
        return 'ok', call()
    except expected_error as exc:
        return 'rejected', exc
    except BaseException as exc:  # noqa: B902 - the point of the test is to see every escape
        return 'BAD', exc


def summarize_bad(bad):
    counts = collections.Counter(type(e).__name__ for e in bad)
    return ', '.join('%s x%d' % item for item in sorted(counts.items()))


# ================================================================== materials

LINEAR_RANGES = {'metallic': (0, 1), 'roughness': (0, 1), 'emission_strength': (0, 10)}


def assert_principled_in_range(tc, p):
    tc.assertEqual(set(p), {'base_color', 'metallic', 'roughness', 'emission_color', 'emission_strength'})
    for key in ('base_color', 'emission_color'):
        tc.assertEqual(len(p[key]), 3)
        for v in p[key]:
            tc.assertIn(type(v), (int, float))
            tc.assertTrue(math.isfinite(v) and 0 <= v <= 1, (key, p))
            tc.assertEqual(v, round(v, 6))
    for key, (lo, hi) in LINEAR_RANGES.items():
        tc.assertTrue(type(p[key]) in (int, float) and math.isfinite(p[key]) and lo <= p[key] <= hi, (key, p))
        tc.assertEqual(p[key], round(p[key], 6))


def check_materialx(tc, name, compiled, text):
    """Parse with ElementTree (comments kept) and require exactly the expected document."""
    root = ET.fromstring(text, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
    tc.assertEqual(root.tag, 'materialx')
    tc.assertEqual(root.attrib, {'version': '1.39', 'colorspace': 'lin_rec709'})
    kids = list(root)
    comments = [k for k in kids if k.tag is ET.Comment]
    elements = [k for k in kids if k.tag is not ET.Comment]
    tc.assertEqual(len(comments), 3)
    lost = compiled['report']['lost_channels']
    tc.assertEqual(comments[2].text, ' Lost channels (not representable in principled.v1): %s ' % (', '.join(lost) or 'none'))
    tc.assertEqual([e.tag for e in elements], ['open_pbr_surface', 'surfacematerial'])
    shader, material = elements
    tc.assertEqual(shader.attrib, {'name': name + '_surface', 'type': 'surfaceshader'})
    tc.assertEqual(material.attrib, {'name': name, 'type': 'material'})
    p = compiled['principled']
    expected = [('base_color', 'color3', p['base_color']), ('base_metalness', 'float', p['metallic']),
                ('specular_roughness', 'float', p['roughness']), ('emission_color', 'color3', p['emission_color']),
                ('emission_luminance', 'float', p['emission_strength'])]
    tc.assertEqual([i.tag for i in shader], ['input'] * 5)
    for node, (key, kind, value) in zip(shader, expected):
        tc.assertEqual(set(node.attrib), {'name', 'type', 'value'})
        tc.assertEqual((node.get('name'), node.get('type')), (key, kind))
        parts = [float(x) for x in node.get('value').split(', ')]
        tc.assertEqual(len(parts), 3 if kind == 'color3' else 1)
        want = value if kind == 'color3' else [value]
        for a, b in zip(parts, want):
            tc.assertAlmostEqual(a, b, delta=6e-7)
    tc.assertEqual([(i.tag, i.attrib) for i in material],
                   [('input', {'name': 'surfaceshader', 'type': 'surfaceshader', 'nodename': name + '_surface'})])
    tc.assertEqual(len(list(root.iter())), 1 + 3 + 1 + 5 + 1 + 1)


def full_recipe(cls='steel', **extra):
    recipe = {'schema': materials.RECIPE_SCHEMA, 'class': cls, 'fallback': 'opaque_proxy' if materials.CLASSES[cls].requires else 'none'}
    recipe.update(extra)
    return recipe


def rich_recipes():
    """Valid recipes that use every optional field for every class."""
    out = []
    for cls, spec in materials.CLASSES.items():
        mid = (spec.rough_lo + spec.rough_hi) // 2
        recipe = full_recipe(cls, color_srgb8=[1, 128, 254], roughness_permille=mid,
                             layers=[{'kind': 'wear', 'amount_permille': 100, 'color_srgb8': [9, 9, 9]},
                                     {'kind': 'oxide', 'amount_permille': 500, 'color_srgb8': [200, 90, 10]},
                                     {'kind': 'wet', 'amount_permille': 1000}],
                             variation={'seed': 2 ** 32 - 1, 'hue_permille': 200, 'value_permille': 300})
        if spec.emissive:
            recipe['emission'] = {'color_srgb8': [255, 10, 20], 'strength_permille': 10000}
        out.append(recipe)
    return out


class MaterialsClosedFailure(unittest.TestCase):
    def test_every_entry_point_rejects_junk_with_the_documented_type(self):
        for junk in DEEP_JUNK:
            for call in (lambda: materials.validate_recipe(junk), lambda: materials.compile_recipe(junk),
                         lambda: materials.srgb8_to_linear(junk),
                         lambda: materials.materialx_document(junk, materials.compile_recipe(full_recipe())),
                         lambda: materials.materialx_document('ok_name', junk)):
                verdict, exc = classify(call, materials.MaterialRejected)
                self.assertNotEqual(verdict, 'BAD', repr(exc))
                if verdict == 'rejected':
                    self.assertRegex(exc.code, r'^MAT_[A-Z_]+$')
                    self.assertEqual(str(exc), exc.code)             # never echoes input bytes

    def test_wrong_types_in_every_recipe_field(self):
        base = rich_recipes()[0]
        fields = ['schema', 'class', 'fallback', 'color_srgb8', 'roughness_permille', 'layers', 'variation']
        for field in fields:
            for junk in DEEP_JUNK:
                recipe = copy.deepcopy(base)
                recipe[field] = fresh(junk)
                verdict, exc = classify(lambda: materials.compile_recipe(recipe), materials.MaterialRejected)
                self.assertNotEqual(verdict, 'BAD', (field, repr(exc)))
        emissive = rich_recipes()[list(materials.CLASSES).index('neon')]
        for sub in ('color_srgb8', 'strength_permille'):
            for junk in DEEP_JUNK:
                recipe = copy.deepcopy(emissive)
                recipe['emission'][sub] = fresh(junk)
                self.assertNotEqual(classify(lambda: materials.compile_recipe(recipe), materials.MaterialRejected)[0], 'BAD')
        for sub in ('seed', 'hue_permille', 'value_permille'):
            for junk in DEEP_JUNK:
                recipe = copy.deepcopy(base)
                recipe['variation'][sub] = fresh(junk)
                self.assertNotEqual(classify(lambda: materials.compile_recipe(recipe), materials.MaterialRejected)[0], 'BAD')
        for sub in ('kind', 'amount_permille', 'color_srgb8'):
            for junk in DEEP_JUNK:
                recipe = copy.deepcopy(base)
                recipe['layers'][0][sub] = fresh(junk)
                self.assertNotEqual(classify(lambda: materials.compile_recipe(recipe), materials.MaterialRejected)[0], 'BAD')

    def test_bool_float_and_huge_ints_are_not_ints(self):
        base = rich_recipes()[0]
        for path, bad in ((('color_srgb8', 0), True), (('color_srgb8', 1), 1.0), (('roughness_permille',), True),
                          (('roughness_permille',), 350.0), (('variation', 'seed'), True), (('variation', 'seed'), 2 ** 32),
                          (('variation', 'hue_permille'), 10 ** 400), (('layers', 0, 'amount_permille'), False),
                          (('layers', 1, 'amount_permille'), 500.0), (('layers', 0, 'color_srgb8', 2), 256)):
            recipe = copy.deepcopy(base)
            set_path(recipe, path, bad)
            with self.assertRaises(materials.MaterialRejected, msg=(path, bad)):
                materials.validate_recipe(recipe)

    def test_seeded_structural_mutations(self):
        rng = random.Random(0x4D41540001)
        bases = [rich_recipes()[i] for i in range(len(materials.CLASSES))] + [r for _, r in materials.standard_library()]
        accepted = rejected = 0
        for n in range(3000):
            recipe = mutate(rng, rng.choice(bases))
            verdict, result = classify(lambda: materials.compile_recipe(recipe), materials.MaterialRejected)
            self.assertNotEqual(verdict, 'BAD', (n, repr(result)))
            second = classify(lambda: materials.validate_recipe(recipe), materials.MaterialRejected)[0]
            self.assertEqual(second == 'ok', verdict == 'ok')       # validate and compile agree
            if verdict == 'ok':
                accepted += 1
                assert_principled_in_range(self, result['principled'])
                name = 'm%d' % n
                check_materialx(self, name, result, materials.materialx_document(name, result))
            else:
                rejected += 1
        self.assertGreater(accepted, 100)
        self.assertGreater(rejected, 1000)

    def test_mutated_compiled_dicts_for_the_document_writer(self):
        ok, rejected, bad = fuzz_writer()
        self.assertEqual(ok + rejected + len(bad), 1600)
        self.assertGreater(ok, 20)
        self.assertGreater(rejected, 200)


@functools.lru_cache(maxsize=None)
def fuzz_writer():
    rng = random.Random(0x4D41540002)
    base = materials.compile_recipe(rich_recipes()[list(materials.CLASSES).index('glass')])
    ok = rejected = 0
    bad = []
    for n in range(1600):
        compiled = mutate(rng, base)
        verdict, result = classify(lambda: materials.materialx_document('good_name', compiled), materials.MaterialRejected)
        if verdict == 'BAD':
            bad.append(result)
        elif verdict == 'ok':
            ok += 1
            ET.fromstring(result)                              # still well formed
        else:
            rejected += 1
    return ok, rejected, tuple(bad)


class ColourTransfer(unittest.TestCase):
    def test_exact_table_properties(self):
        values = [materials.srgb8_to_linear(c) for c in range(256)]
        self.assertEqual((values[0], values[255]), (0.0, 1.0))
        self.assertTrue(all(a < b for a, b in zip(values, values[1:])))
        self.assertEqual(values[1], round(1 / 255 / 12.92, 6))
        self.assertEqual(values[128], 0.215861)                    # IEC 61966-2-1 reference value
        for c in range(256):
            self.assertEqual(materials.linear_to_srgb8(values[c]), c)

    def test_inverse_is_monotonic_and_total_on_the_unit_interval(self):
        rng = random.Random(7)
        samples = sorted([0, 1, 0.0031308, 0.04045, 0.5] + [rng.random() for _ in range(2000)] + [rng.random() * 1e-3 for _ in range(200)])
        codes = [materials.linear_to_srgb8(x) for x in samples]
        self.assertEqual(codes, sorted(codes))
        self.assertEqual((codes[0], codes[-1]), (0, 255))

    def test_rejected_inputs(self):
        for bad in (-1, 256, True, 1.0, None, '1', 2 ** 70):
            with self.assertRaises(materials.MaterialRejected):
                materials.srgb8_to_linear(bad)
        for bad in (-0.001, 1.0000001, float('nan'), float('inf'), -float('inf'), True, None, '0.5', [0.5], 2, -1):
            with self.assertRaises(materials.MaterialRejected, msg=repr(bad)):
                materials.linear_to_srgb8(bad)


class MaterialXInjection(unittest.TestCase):
    def test_hostile_names_never_reach_the_document(self):
        compiled = materials.compile_recipe(full_recipe())
        hostile = ['a" onload="x', 'a"><evil/><x a="', 'a--><evil/><!--', 'a\nb', 'a\n', 'a\x00', 'a b', 'a&amp;', 'a<b', "a'b",
                   '\uff53teel', 'ste\u0435l', '', ' ', '1abc', '_abc', 'a-b', 'a.b', 'a' * 49, 'a\u0301', 'a\u2028b', b'abc',
                   None, 5, ['abc'], ('abc',), 'abc\x7f']
        for name in hostile:
            with self.assertRaises(materials.MaterialRejected, msg=repr(name)) as caught:
                materials.materialx_document(name, compiled)
            self.assertEqual(caught.exception.code, 'MAT_NAME')

    def test_every_accepted_name_and_recipe_gives_exactly_the_expected_document(self):
        rng = random.Random(0x4D58)
        alphabet = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_'
        names = ['a', 'Z', 'a_', 'a' * 48, 'A' + '_' * 47, 'surfacematerial', 'materialx', 'input', 'x_surface']
        names += [rng.choice(alphabet[:52]) + ''.join(rng.choice(alphabet) for _ in range(rng.randrange(0, 48))) for _ in range(300)]
        recipes = [r for _, r in materials.standard_library()] + rich_recipes()
        for n, name in enumerate(names):
            compiled = materials.compile_recipe(recipes[n % len(recipes)])
            text = materials.materialx_document(name, compiled)
            check_materialx(self, name, compiled, text)
            self.assertEqual(text, materials.materialx_document(name, compiled))
            self.assertEqual(text.count('\n'), 16)

    def test_extra_report_keys_cannot_leak_into_the_document(self):
        compiled = materials.compile_recipe(full_recipe())
        compiled['report']['evil'] = '"><x/>'
        compiled['principled_extra'] = 1
        with self.assertRaises(materials.MaterialRejected):
            materials.materialx_document('ok_name', compiled)
        compiled = materials.compile_recipe(full_recipe())
        compiled['report']['evil'] = '--><evil/><!--'
        text = materials.materialx_document('ok_name', compiled)
        self.assertNotIn('evil', text)

    def test_lost_channel_text_is_a_closed_vocabulary(self):
        compiled = materials.compile_recipe(full_recipe('glass'))
        for bad in (['coat\n'], ['--> <evil/>'], ['coat', 'coat', 'coat', 'coat', 'coat', 'coat'], 'coat', [b'coat'], [None]):
            changed = copy.deepcopy(compiled)
            changed['report']['lost_channels'] = bad
            with self.assertRaises(materials.MaterialRejected):
                materials.materialx_document('ok_name', changed)


class RecipeSpaceNumerics(unittest.TestCase):
    def test_whole_recipe_space_stays_inside_principled_ranges(self):
        kinds = ('wear', 'oxide', 'dust', 'wet')
        combos = [[k for k, bit in zip(kinds, bits) if bit] for bits in
                  [[(m >> i) & 1 for i in range(4)] for m in range(16)] if sum(bits) <= 3]
        self.assertEqual(len(combos), 15)
        seeds = (0, 1, 2 ** 31, 2 ** 32 - 1)
        count = 0
        for cls, spec in materials.CLASSES.items():
            for combo in combos:
                for amount in (1, 500, 1000):
                    for colour in (None, [0, 0, 0], [255, 255, 255]):
                        for seed in (None, seeds[count % 4]):
                            layers = [{'kind': k, 'amount_permille': amount}
                                      | ({} if k == 'wet' else {'color_srgb8': [255 * (count % 2)] * 3}) for k in combo]
                            extra = {'layers': layers} if layers else {}
                            if colour:
                                extra['color_srgb8'] = colour
                            if seed is not None:
                                extra['variation'] = {'seed': seed, 'hue_permille': 200, 'value_permille': 300}
                            if spec.emissive and count % 3 == 0:
                                extra['emission'] = {'color_srgb8': [255, 255, 255], 'strength_permille': 10000 * (count % 2)}
                            recipe = full_recipe(cls, roughness_permille=(spec.rough_lo, spec.rough_hi)[count % 2], **extra)
                            result = materials.compile_recipe(recipe)
                            assert_principled_in_range(self, result['principled'])
                            self.assertEqual(result['report']['lost_channels'], sorted(spec.requires))
                            count += 1
        self.assertGreater(count, 8000)

    def test_random_valid_recipes_and_determinism(self):
        rng = random.Random(0x4D41540003)
        kinds = ('wear', 'oxide', 'dust', 'wet')
        for n in range(3000):
            cls = rng.choice(sorted(materials.CLASSES))
            spec = materials.CLASSES[cls]
            chosen = [k for k in kinds if rng.random() < 0.5][:3]
            recipe = full_recipe(cls)
            if chosen:
                recipe['layers'] = [{'kind': k, 'amount_permille': rng.choice((1, 2, 999, 1000, rng.randint(1, 1000)))}
                                    | ({} if k == 'wet' else {'color_srgb8': [rng.choice((0, 255, rng.randrange(256))) for _ in range(3)]})
                                    for k in chosen]
            if rng.random() < 0.5:
                recipe['color_srgb8'] = [rng.choice((0, 255, rng.randrange(256))) for _ in range(3)]
            if rng.random() < 0.5:
                recipe['roughness_permille'] = rng.randint(spec.rough_lo, spec.rough_hi)
            if rng.random() < 0.5:
                recipe['variation'] = {'seed': rng.choice((0, 2 ** 32 - 1, rng.getrandbits(32))), 'hue_permille': rng.choice((0, 200, rng.randint(0, 200))),
                                       'value_permille': rng.choice((0, 300, rng.randint(0, 300)))}
            if spec.emissive and rng.random() < 0.5:
                recipe['emission'] = {'color_srgb8': [rng.randrange(256) for _ in range(3)], 'strength_permille': rng.choice((0, 10000, rng.randint(0, 10000)))}
            before = copy.deepcopy(recipe)
            first = materials.compile_recipe(recipe)
            self.assertEqual(recipe, before)                       # input is never modified
            assert_principled_in_range(self, first['principled'])
            shuffled = {k: recipe[k] for k in rng.sample(list(recipe), len(recipe))}
            self.assertEqual(materials.compile_recipe(shuffled), first)
            report = first['report']
            self.assertEqual((report['status'], report['execution_authorized'], report['commercial_approved'], report['equivalence']),
                             ('QUARANTINED', False, False, 'NOT_CLAIMED'))
            self.assertEqual(report['layers_applied'], [{'kind': k, 'amount_permille': v['amount_permille']} for k, v in
                                                        zip(chosen, recipe.get('layers', []))])

    def test_layer_order_is_defined_and_independent_of_input_formatting(self):
        layers = {'wear': {'kind': 'wear', 'amount_permille': 300, 'color_srgb8': [10, 20, 30]},
                  'oxide': {'kind': 'oxide', 'amount_permille': 300, 'color_srgb8': [200, 100, 50]},
                  'dust': {'kind': 'dust', 'amount_permille': 300, 'color_srgb8': [150, 150, 140]},
                  'wet': {'kind': 'wet', 'amount_permille': 300}}
        order = ('wear', 'oxide', 'dust', 'wet')
        for i in range(4):
            for j in range(i + 1, 4):
                for a, b in ((order[i], order[j]), (order[j], order[i])):
                    recipe = full_recipe('concrete', layers=[layers[a], layers[b]])
                    if order.index(a) < order.index(b):
                        materials.compile_recipe(recipe)
                    else:
                        with self.assertRaises(materials.MaterialRejected) as caught:
                            materials.compile_recipe(recipe)
                        self.assertEqual(caught.exception.code, 'MAT_LAYER_ORDER')
        with self.assertRaises(materials.MaterialRejected) as caught:
            materials.compile_recipe(full_recipe('concrete', layers=[layers['wear'], layers['wear']]))
        self.assertEqual(caught.exception.code, 'MAT_LAYER_DUPLICATE')
        with self.assertRaises(materials.MaterialRejected) as caught:
            materials.compile_recipe(full_recipe('concrete', layers=[layers[k] for k in order]))
        self.assertEqual(caught.exception.code, 'MAT_LAYER_COUNT')

    def test_layer_blending_matches_the_stated_model(self):
        """Independent float model: lerp toward the layer colour/target; wet darkens by 30 % at full amount."""
        rng = random.Random(0x4D41540004)
        targets = {'dust': (900, 0), 'oxide': (750, 0), 'wear': (600, None), 'wet': (100, None)}
        for n in range(1500):
            cls = rng.choice([c for c, s in materials.CLASSES.items() if not s.requires])
            spec = materials.CLASSES[cls]
            kinds = [k for k in ('wear', 'oxide', 'dust', 'wet') if rng.random() < 0.5][:3]
            layers = [{'kind': k, 'amount_permille': rng.randint(1, 1000)}
                      | ({} if k == 'wet' else {'color_srgb8': [rng.randrange(256) for _ in range(3)]}) for k in kinds]
            colour = [materials.srgb8_to_linear(c) for c in spec.color]
            rough, metal = spec.roughness / 1000, spec.metallic
            for layer in layers:
                w = layer['amount_permille'] / 1000
                if layer['kind'] == 'wet':
                    colour = [c * (1 - 0.3 * w) for c in colour]
                else:
                    other = [materials.srgb8_to_linear(c) for c in layer['color_srgb8']]
                    colour = [c + (o - c) * w for c, o in zip(colour, other)]
                tr, tm = targets[layer['kind']]
                rough = rough + (tr / 1000 - rough) * w
                if tm is not None:
                    metal = metal + (tm - metal) * w
            out = materials.compile_recipe(full_recipe(cls, **({'layers': layers} if layers else {})))['principled']
            for a, b in zip(out['base_color'], colour):
                self.assertAlmostEqual(a, b, delta=(4e-6 + 5.1e-4 * b) * (len(layers) + 1))   # wet darkening is quantised to permille
            self.assertAlmostEqual(out['roughness'], rough, delta=0.0006 * (len(layers) + 1))
            self.assertAlmostEqual(out['metallic'], metal, delta=0.0006 * (len(layers) + 1))

    def test_full_amount_layers_reach_their_documented_targets(self):
        for cls in ('steel', 'brick', 'oak'):
            for kind, rough, metal in (('dust', 0.9, 0.0), ('oxide', 0.75, 0.0), ('wear', 0.6, None)):
                layer = {'kind': kind, 'amount_permille': 1000, 'color_srgb8': [255, 0, 0]}
                out = materials.compile_recipe(full_recipe(cls, layers=[layer]))['principled']
                self.assertEqual(out['base_color'], [1.0, 0.0, 0.0])
                self.assertEqual(out['roughness'], rough)
                if metal is not None:
                    self.assertEqual(out['metallic'], metal)
            wet = materials.compile_recipe(full_recipe(cls, layers=[{'kind': 'wet', 'amount_permille': 1000}]))['principled']
            self.assertEqual(wet['roughness'], 0.1)

    def test_opaque_proxy_always_lists_every_lost_channel(self):
        for cls, spec in materials.CLASSES.items():
            if not spec.requires:
                self.assertEqual(materials.compile_recipe(full_recipe(cls))['report']['lost_channels'], [])
                continue
            with self.assertRaises(materials.MaterialRejected) as caught:
                materials.compile_recipe(dict(full_recipe(cls), fallback='none'))
            self.assertEqual(caught.exception.code, 'MAT_UNREPRESENTABLE')
            for recipe in (full_recipe(cls), rich_recipes()[list(materials.CLASSES).index(cls)]):
                compiled = materials.compile_recipe(recipe)
                report = compiled['report']
                self.assertEqual(report['lost_channels'], sorted(spec.requires))
                self.assertTrue(report['fallback_used'])
                self.assertEqual(report['equivalence'], 'NOT_CLAIMED')
                text = materials.materialx_document('proxy_x', compiled)
                self.assertIn('Lost channels (not representable in principled.v1): ' + ', '.join(sorted(spec.requires)) + ' -->', text)
        self.assertEqual(materials.compile_recipe(full_recipe('glass'))['report']['lost_channels'], ['ior', 'transmission'])

    def test_standard_library_is_valid_unique_and_stable(self):
        pack = materials.standard_library()
        self.assertEqual(pack, materials.standard_library())
        self.assertGreater(len(pack), 30)
        digests = set()
        for tags, recipe in pack:
            self.assertTrue(all(re.fullmatch(r'[a-z][a-z0-9_-]{0,47}', t) for t in tags))
            self.assertEqual(tags, sorted(set(tags)))
            compiled = materials.compile_recipe(recipe)
            assert_principled_in_range(self, compiled['principled'])
            digests.add(compiled['report']['recipe_sha256'])
        self.assertEqual(len(digests), len(pack))                  # no two starter recipes are the same recipe


# ================================================================== discovery

OPS = sorted(generators.GENERATORS)[:3]


def _plain_tag(op):
    return op.replace('.', '-')


def build_library(path, tenant, reverse=False, materials_count=14, tag='fixture'):
    lib = AssetLibrary(path, tenant)
    jobs = [('generator', generators.recipe(op), [tag, _plain_tag(op)]) for op in OPS]
    jobs += [('material', recipe, list(tags) + [tag]) for tags, recipe in materials.standard_library()[:materials_count]]
    if reverse:
        jobs.reverse()
    ids = {}
    for kind, recipe, tags in jobs:
        ids[canonical(recipe)] = lib.add_recipe(kind, recipe, tags=sorted(set(tags)), dependencies=[], curator_authorized=True)['asset_id']
    return lib, ids


class GraphLibrary(AssetLibrary):
    """An AssetLibrary whose get/status are served from a synthetic dependency graph (tamper simulation)."""

    def __init__(self, path, graph):
        super().__init__(path, 'tenant_g')
        self.graph = graph

    def get(self, asset_id):
        if asset_id not in self.graph:
            raise ValueError('asset unavailable')
        return {'kind': 'material', 'dependencies': list(self.graph[asset_id])}

    def status(self, asset_id):
        self.get(asset_id)
        return 'OFFLINE_RECIPE_QUALIFIED'


def node_id(label):
    return hashlib.sha256(('graph:%s' % (label,)).encode()).hexdigest()


class DiscoveryBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.path = Path(cls._tmp.name) / 'library.db'
        cls.a, cls.a_ids = build_library(cls.path, 'tenant_a')
        cls.b, cls.b_ids = build_library(cls.path, 'tenant_b', tag='bonly', materials_count=8)

    @classmethod
    def tearDownClass(cls):
        cls.a.close()
        cls.b.close()
        cls._tmp.cleanup()

    def graph(self, edges):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        lib = GraphLibrary(Path(tmp.name) / 'g.db', {node_id(k): [node_id(d) for d in v] for k, v in edges.items()})
        self.addCleanup(lib.close)
        return lib


class DiscoveryClosedFailure(DiscoveryBase):
    BASES = [{'kind': 'material', 'tags': ['steel', 'fixture'], 'limit': 5, 'license': {'commercial_use': False, 'license_id': LICENSE}},
             {'kind': 'generator', 'generator': OPS[0], 'tags': ['fixture'], 'capabilities': {'lod': 'detail', 'material_roles': ['wall']},
              'budget': {'max_triangles': 10 ** 6, 'max_nodes': 5000, 'lod': 'detail'}, 'limit': 3},
             {'kind': 'model', 'tags': []}]

    def test_wrong_types_everywhere(self):
        for junk in DEEP_JUNK:
            self.assertNotEqual(classify(lambda: discovery.validate_query(junk), DiscoveryRejected)[0], 'BAD')
            self.assertNotEqual(classify(lambda: discovery.rank(self.a, junk), DiscoveryRejected)[0], 'BAD')
            self.assertNotEqual(classify(lambda: discovery.rank(junk, self.BASES[0]), DiscoveryRejected)[0], 'BAD')
            for field in ('kind', 'tags', 'limit', 'generator', 'capabilities', 'budget', 'license'):
                for base in self.BASES[:2]:
                    query = dict(base)
                    query[field] = fresh(junk)
                    verdict, exc = classify(lambda: discovery.validate_query(query), DiscoveryRejected)
                    self.assertNotEqual(verdict, 'BAD', (field, repr(exc)))
        for junk in DEEP_JUNK:
            for sub in ('lod', 'material_roles', 'layer'):
                query = copy.deepcopy(self.BASES[1])
                query['capabilities'] = {sub: fresh(junk)}
                self.assertNotEqual(classify(lambda: discovery.validate_query(query), DiscoveryRejected)[0], 'BAD')
            for sub in ('max_triangles', 'max_instances', 'max_nodes', 'lod'):
                query = copy.deepcopy(self.BASES[1])
                query['budget'] = {'max_nodes': 5, sub: fresh(junk)}
                self.assertNotEqual(classify(lambda: discovery.validate_query(query), DiscoveryRejected)[0], 'BAD')
            for sub in ('commercial_use', 'license_id'):
                query = copy.deepcopy(self.BASES[0])
                query['license'] = {sub: fresh(junk)}
                self.assertNotEqual(classify(lambda: discovery.validate_query(query), DiscoveryRejected)[0], 'BAD')
            for arg in ('asset_id', 'max_depth', 'max_assets'):
                kwargs = {'asset_id': next(iter(self.a_ids.values())), 'max_depth': 2, 'max_assets': 4}
                kwargs[arg] = fresh(junk)
                self.assertNotEqual(classify(lambda: discovery.resolve_dependencies(self.a, **kwargs), DiscoveryRejected)[0], 'BAD', (arg,))

    def test_seeded_query_mutations(self):
        rng = random.Random(0x44495343)
        verdicts = collections.Counter()
        ranked = 0
        for n in range(2400):
            query = mutate(rng, rng.choice(self.BASES))
            verdict, result = classify(lambda: discovery.validate_query(query), DiscoveryRejected)
            self.assertNotEqual(verdict, 'BAD', (n, repr(result)))
            verdicts[verdict] += 1
            if verdict == 'ok' and ranked < 120:
                ranked += 1
                answer = discovery.rank(self.a, query)
                self.assertEqual(answer['considered'], len(self.a.asset_ids()))
            elif verdict == 'rejected':
                self.assertRegex(result.code, r'^QUERY_[A-Z_]+$')
                self.assertEqual(classify(lambda: discovery.rank(self.a, query), DiscoveryRejected)[1].code, result.code)
        self.assertGreater(verdicts['ok'], 50)
        self.assertGreater(verdicts['rejected'], 1000)

    def test_hostile_strings_only_come_back_as_codes(self):
        for text in ('a\nb', 'a\x00', '<x>', '"', '\uff53teel', 'steel\n', 'STEEL', 'a' * 49, ' steel', 'a-b-', '1a'):
            query = {'kind': 'material', 'tags': [text]}
            verdict, exc = classify(lambda: discovery.rank(self.a, query), DiscoveryRejected)
            if text in ('a-b-',):                                  # a legal token
                self.assertEqual(verdict, 'ok')
            else:
                self.assertEqual((verdict, exc.code), ('rejected', 'QUERY_TAGS'), text)
                if len(text) > 3:
                    self.assertNotIn(text, str(exc))

    def test_huge_integers_do_not_overflow(self):
        for query in ({'kind': 'material', 'limit': 10 ** 400}, {'kind': 'generator', 'budget': {'max_nodes': 10 ** 400}},
                      {'kind': 'material', 'limit': -10 ** 400}, {'kind': 'generator', 'budget': {'max_nodes': -10 ** 400}}):
            with self.assertRaises(DiscoveryRejected):
                discovery.rank(self.a, query)
        for bad in (10 ** 400, -1, 17, True, 1.0):
            with self.assertRaises(DiscoveryRejected):
                discovery.resolve_dependencies(self.a, next(iter(self.a_ids.values())), max_depth=bad)
        for bad in (10 ** 400, 0, 257, True, 1.0):
            with self.assertRaises(DiscoveryRejected):
                discovery.resolve_dependencies(self.a, next(iter(self.a_ids.values())), max_assets=bad)


class RankProperties(DiscoveryBase):
    QUERIES = [{'kind': 'material'}, {'kind': 'material', 'tags': ['fixture']}, {'kind': 'material', 'tags': ['steel', 'metal', 'weathered']},
               {'kind': 'material', 'tags': ['mineral'], 'license': {'commercial_use': False}},
               {'kind': 'material', 'license': {'commercial_use': True}},
               {'kind': 'generator'}, {'kind': 'generator', 'tags': ['fixture'], 'generator': OPS[1]},
               {'kind': 'generator', 'budget': {'max_triangles': 10 ** 7, 'max_nodes': 10 ** 6}},
               {'kind': 'generator', 'budget': {'max_nodes': 1}}, {'kind': 'model'}]

    def test_scores_are_ints_ordering_is_total_limit_is_respected(self):
        for query in self.QUERIES:
            full = discovery.rank(self.a, dict(query, limit=50))
            self.assertEqual(full['candidates'], discovery.rank(self.a, dict(query, limit=50))['candidates'])
            keys = [(-c['score'], c['asset_id']) for c in full['candidates']]
            self.assertEqual(keys, sorted(keys))
            self.assertEqual(len(set(k[1] for k in keys)), len(keys))
            self.assertTrue(all(keys[i] < keys[i + 1] for i in range(len(keys) - 1)))
            for c in full['candidates']:
                self.assertIs(type(c['score']), int)
                self.assertEqual(c['score'], sum(x['points'] for x in c['components']))
                self.assertTrue(all(type(x['points']) is int and x['points'] >= 0 for x in c['components']))
            self.assertEqual(full['considered'], len(full['candidates']) + len(full['excluded']) if full['matched_total'] <= 50
                             else full['considered'])
            self.assertEqual(sum(full['excluded_counts'].values()), len(full['excluded']))
            self.assertEqual(full['considered'], full['matched_total'] + len(full['excluded']))
            for limit in (1, 2, 3, 7, 50):
                part = discovery.rank(self.a, dict(query, limit=limit))
                self.assertEqual(len(part['candidates']), min(limit, part['matched_total']))
                self.assertEqual(part['candidates'], full['candidates'][:limit])
                self.assertEqual(part['matched_total'], full['matched_total'])
            self.assertEqual((full['advisory'], full['execution_authorized'], full['commercial_approved']), (True, False, False))

    def test_insertion_order_does_not_change_the_answer(self):
        with tempfile.TemporaryDirectory() as tmp:
            other, other_ids = build_library(Path(tmp) / 'rev.db', 'tenant_a', reverse=True)
            try:
                self.assertEqual(other_ids, self.a_ids)
                for query in self.QUERIES:
                    self.assertEqual(discovery.rank(other, query), discovery.rank(self.a, query))
                    self.assertEqual(discovery.explain(discovery.rank(other, query)), discovery.explain(discovery.rank(self.a, query)))
            finally:
                other.close()

    def test_commercial_use_is_never_satisfied_by_offline_assets(self):
        result = discovery.rank(self.a, {'kind': 'material', 'license': {'commercial_use': True}})
        self.assertEqual(result['candidates'], [])
        self.assertEqual({e['code'] for e in result['excluded']}, {'KIND_MISMATCH', 'LICENSE_MISMATCH'})
        self.assertEqual(result['excluded_counts']['LICENSE_MISMATCH'], len(self.a_ids) - 3)

    def test_tenant_never_sees_another_tenants_assets_or_counts(self):
        a_all, b_all = set(self.a.asset_ids()), set(self.b.asset_ids())
        self.assertFalse(a_all & b_all)
        for query in self.QUERIES + [{'kind': 'material', 'tags': ['bonly']}, {'kind': 'generator', 'tags': ['bonly']}]:
            ra, rb = discovery.rank(self.a, query), discovery.rank(self.b, query)
            self.assertEqual((ra['tenant'], rb['tenant']), ('tenant_a', 'tenant_b'))
            self.assertEqual((ra['considered'], rb['considered']), (len(a_all), len(b_all)))
            blob_a, blob_b = json.dumps(ra), json.dumps(rb)
            self.assertTrue(all(i not in blob_a for i in b_all))
            self.assertTrue(all(i not in blob_b for i in a_all))
            self.assertNotIn('bonly', json.dumps([c['tags'] for c in ra['candidates']]))
        self.assertEqual(discovery.rank(self.a, {'kind': 'material', 'tags': ['bonly']})['matched_total'], 0)
        self.assertGreater(discovery.rank(self.b, {'kind': 'material', 'tags': ['bonly']})['matched_total'], 0)

    def test_foreign_ids_are_indistinguishable_from_missing_ones(self):
        foreign = next(iter(self.b_ids.values()))
        missing = hashlib.sha256(b'nothing here').hexdigest()
        a = discovery.resolve_dependencies(self.a, foreign)
        b = discovery.resolve_dependencies(self.a, missing)
        self.assertEqual((a['ok'], a['order'], a['assets']), (False, [], []))
        self.assertEqual([e['code'] for e in a['errors']], ['ASSET_NOT_FOUND'])
        self.assertEqual({**a, 'asset_id': 0, 'errors': 0}, {**b, 'asset_id': 0, 'errors': 0})

    def test_forged_cross_tenant_dependency_is_missing_not_leaked(self):
        from musitu_studio.studio.msl_v2.normalize import digest
        base = next(iter(self.a_ids.values()))
        foreign = next(iter(self.b_ids.values()))
        record = self.a.get(base)
        record.pop('asset_id')
        record['dependencies'] = [foreign]
        key = digest(record)
        record['asset_id'] = key
        self.a._db.execute('INSERT OR REPLACE INTO aip_asset VALUES(?,?,?)', ('tenant_a', key, canonical(record)))
        try:
            closure = discovery.resolve_dependencies(self.a, key)
            self.assertFalse(closure['ok'])
            self.assertIn(('DEPENDENCY_MISSING', foreign), [(e['code'], e['asset_id']) for e in closure['errors']])
            self.assertNotIn(foreign, [a['asset_id'] for a in closure['assets']])
            self.assertEqual((closure['order'], closure['assets']), ([], []))
            result = discovery.rank(self.a, {'kind': record['kind']})
            self.assertNotIn(key, [c['asset_id'] for c in result['candidates']])
            self.assertIn(key, [e['asset_id'] for e in result['excluded']])
        finally:
            self.a._db.execute('DELETE FROM aip_asset WHERE tenant=? AND id=?', ('tenant_a', key))


class DependencyResolution(DiscoveryBase):
    def reach(self, graph, root):
        seen, stack = set(), [root]
        while stack:
            k = stack.pop()
            if k not in seen:
                seen.add(k)
                stack.extend(graph.get(k, []))
        return seen

    def test_deep_chain_bounds_are_exact(self):
        for n in (1, 2, 9, 17, 18, 40):
            edges = {i: [i + 1] for i in range(n - 1)} | {n - 1: []}
            lib = self.graph(edges)
            for depth in (0, 1, 8, 16):
                result = discovery.resolve_dependencies(lib, node_id(0), max_depth=depth, max_assets=256)
                if n - 1 <= depth:
                    self.assertTrue(result['ok'], (n, depth))
                    self.assertEqual(result['order'], [node_id(i) for i in range(n - 1, -1, -1)])
                else:
                    self.assertEqual((result['ok'], result['order']), (False, []))
                    self.assertEqual([e['code'] for e in result['errors']], ['DEPTH_EXCEEDED'])

    def test_wide_graph_bounds_are_exact(self):
        for width in (1, 63, 64, 65, 255, 256, 300):
            lib = self.graph({0: list(range(1, width + 1))} | {i: [] for i in range(1, width + 1)})
            for cap in (1, 2, 64, 256):
                result = discovery.resolve_dependencies(lib, node_id(0), max_assets=cap)
                if width + 1 <= cap:
                    self.assertTrue(result['ok'])
                    self.assertEqual(sorted(result['order']), sorted(node_id(i) for i in range(width + 1)))
                    self.assertEqual(result['order'][-1], node_id(0))
                    self.assertEqual(result['order'][:-1], sorted(result['order'][:-1]))
                else:
                    self.assertEqual((result['ok'], result['order']), (False, []))
                    self.assertEqual([e['code'] for e in result['errors']], ['SIZE_EXCEEDED'])

    def test_diamond_lattice_terminates_quickly(self):
        layers, width = 8, 6
        edges = {(l, w): [(l + 1, x) for x in range(width)] for l in range(layers) for w in range(width)}
        edges.update({(layers, w): [] for w in range(width)})
        names = {k: i + 1 for i, k in enumerate(sorted(edges))}
        graph = {0: [names[(0, w)] for w in range(width)]}
        graph.update({names[k]: [names[d] for d in v] for k, v in edges.items()})
        lib = self.graph(graph)
        result = discovery.resolve_dependencies(lib, node_id(0), max_depth=16, max_assets=256)
        self.assertTrue(result['ok'])
        self.assertEqual(len(result['order']), len(graph))

    def test_random_graphs_terminate_and_agree_with_an_independent_model(self):
        rng = random.Random(0x4752)
        stats = collections.Counter()
        for n in range(220):
            size = rng.randint(1, 40)
            cyclic = rng.random() < 0.3
            edges = {}
            for i in range(size):
                pool = range(size) if cyclic else range(i + 1, size)
                edges[i] = sorted(rng.sample(list(pool), min(len(pool), rng.choice((0, 1, 2, 3)))))
            lib = self.graph(edges)
            max_depth, max_assets = rng.choice((0, 1, 3, 8, 16)), rng.choice((1, 3, 10, 64, 256))
            first = discovery.resolve_dependencies(lib, node_id(0), max_depth=max_depth, max_assets=max_assets)
            self.assertEqual(first, discovery.resolve_dependencies(lib, node_id(0), max_depth=max_depth, max_assets=max_assets))
            reach = self.reach(edges, 0)
            self.assertLessEqual(len(first['order']), max_assets)
            if not first['ok']:
                self.assertEqual(first['order'], [])
                self.assertTrue(first['errors'])
                stats['fail'] += 1
                continue
            stats['ok'] += 1
            order = first['order']
            index = {k: i for i, k in enumerate(order)}
            self.assertEqual(set(order), {node_id(i) for i in reach})
            self.assertEqual(len(order), len(index))
            for i in reach:
                for d in edges[i]:
                    self.assertLess(index[node_id(d)], index[node_id(i)])      # dependencies first
            self.assertEqual(first['errors'], [])
        self.assertGreater(stats['ok'], 25)
        self.assertGreater(stats['fail'], 25)

    def test_cycles_are_reported_not_followed(self):
        for edges in ({0: [0]}, {0: [1], 1: [0]}, {0: [1], 1: [2], 2: [1]}, {0: [1, 2], 1: [2], 2: [3], 3: [1]}):
            result = discovery.resolve_dependencies(self.graph(edges), node_id(0))
            self.assertFalse(result['ok'])
            self.assertIn('DEPENDENCY_CYCLE', [e['code'] for e in result['errors']])
            self.assertEqual(result['order'], [])


class ExplainClosedFailure(DiscoveryBase):
    def test_explain_is_stable_and_one_line_per_candidate(self):
        result = discovery.rank(self.a, {'kind': 'material', 'tags': ['steel'], 'limit': 4})
        text = discovery.explain(result)
        self.assertEqual(text, discovery.explain(copy.deepcopy(result)))
        self.assertEqual(len(text.split('\n')), 2 + len(result['candidates']) + text.count('   note'))
        self.assertNotIn('\r', text)

    def test_explain_rejects_non_results(self):
        for junk in DEEP_JUNK:
            verdict, exc = classify(lambda: discovery.explain(junk), DiscoveryRejected)
            self.assertNotEqual(verdict, 'BAD', repr(exc))


# ================================================================== USD projection

HOSTILE_IDS = ['def', 'class', 'over', 'Xform', 'Scope', 'Mesh', 'MSL', 'Nodes', 'Lights', 'Cameras', 'Materials', 'Prototypes', 'geom',
               'surface', 'references', 'payload', 'subLayers', 'inherits', 'prepend', 'instanceable', 'true', 'false', 'None', 'custom',
               'uniform', 'kind', 'assembly', 'variants', 'variantSet', 'asset', 'outputs', 'inputs', 'rel', 'xformOp', 'x' * 48,
               'A', 'Z9', 'doc', 'metersPerUnit', 'upAxis', 'customLayerData', 'musitu_seed', 'I_' + 'a' * 40, 'I_' + '0' * 40,
               'defaultPrim', 'token', 'string', 'delete', 'add', 'append', 'timeSamples', 'extent', 'points', 'size', 'e1', 'a_b_c']
SAFE_IDS = [i for i in HOSTILE_IDS if not i.startswith('I_')]
CONSTRUCT = {'box.v1': 3, 'cylinder.v1': 3, 'sphere.v1': 3, 'plane.v1': 2}


def matmul(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def rodrigues(axis, angle):
    n = math.sqrt(sum(v * v for v in axis))
    x, y, z = [v / n for v in axis]
    s, c = math.sin(angle), math.cos(angle)
    k = [[0, -z, y], [z, 0, -x], [-y, x, 0]]
    k2 = [[sum(k[r][i] * k[i][c2] for i in range(3)) for c2 in range(3)] for r in range(3)]
    rot = [[(1 if r == c2 else 0) + s * k[r][c2] + (1 - c) * k2[r][c2] for c2 in range(3)] for r in range(3)]
    half = angle / 2
    return [x * math.sin(half), y * math.sin(half), z * math.sin(half), math.cos(half)], rot


def trs(t, rot, s):
    return [[rot[r][c] * s[c] for c in range(3)] + [t[r]] for r in range(3)] + [[0, 0, 0, 1]]


def make_scene(rng, hostile=False, shuffle=True):
    """A random MSL V2 scene as (json dict, expected independent info). The MSL compiler decides validity."""
    pool = list(SAFE_IDS) if hostile else None
    if pool:
        rng.shuffle(pool)
    counter = [0]

    def new_id(prefix):
        counter[0] += 1
        if pool:
            return pool.pop()
        return '%s%d' % (prefix, counter[0])

    scene_id = new_id('scene')
    materials_ = [{'base_color': [round(rng.random(), 3) for _ in range(3)], 'emission_color': [round(rng.random(), 3) for _ in range(3)],
                   'emission_strength': round(rng.random() * 10, 3), 'id': new_id('m'), 'metallic': round(rng.random(), 3), 'op': 'principled.v1',
                   'roughness': round(rng.random(), 3)} for _ in range(rng.randint(1, 4))]
    nodes, rot, groups, geoms = [], {}, [], []
    for _ in range(rng.randint(0, 6)):
        nid = new_id('g')
        parent = rng.choice(groups) if groups and rng.random() < 0.7 else None
        s = round(rng.uniform(0.5, 1.5), 3)
        q, rm = rodrigues([rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(0.2, 1)], rng.uniform(-3, 3))
        rot[nid] = rm
        nodes.append({'id': nid, 'op': 'group.v1', 'parent': parent, 'rotation_xyzw': q, 'scale': [s] * 3,
                      'translation_m': [round(rng.uniform(-10, 10), 3) for _ in range(3)]})
        groups.append(nid)
    for _ in range(rng.randint(1, 8)):
        nid = new_id('o')
        op = rng.choice(['box.v1', 'cylinder.v1', 'sphere.v1', 'plane.v1', 'torus.v1'])
        q, rm = rodrigues([rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(0.2, 1)], rng.uniform(-3, 3))
        rot[nid] = rm
        node = {'id': nid, 'op': op, 'parent': rng.choice(groups) if groups and rng.random() < 0.8 else None, 'rotation_xyzw': q,
                'scale': [round(rng.uniform(0.3, 2.5), 3) for _ in range(3)], 'material': rng.choice(materials_)['id'],
                'translation_m': [round(rng.uniform(-10, 10), 3) for _ in range(3)]}
        if op == 'torus.v1':
            node.update(major_radius_m=round(rng.uniform(1, 3), 3), minor_radius_m=round(rng.uniform(0.1, 0.9), 3))
        else:
            node['dimensions_m'] = [round(rng.uniform(0.1, 5), 3) for _ in range(CONSTRUCT.get(op, 3))]
        nodes.append(node)
        geoms.append(node)
    prototypes = set()
    for _ in range(rng.randint(0, 3)):
        proto = rng.choice(geoms)
        gid = new_id('grid')
        s = round(rng.uniform(0.5, 1.5), 3)
        q, rm = rodrigues([rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(0.2, 1)], rng.uniform(-3, 3))
        nodes.append({'id': gid, 'op': 'grid_instances.v1', 'parent': rng.choice(groups) if groups and rng.random() < 0.8 else None,
                      'prototype': proto['id'], 'count_x': rng.randint(1, 4), 'count_y': rng.randint(1, 4), 'rotation_xyzw': q, 'scale': [s] * 3,
                      'spacing_m': [round(rng.uniform(0.5, 4), 3), round(rng.uniform(0.5, 4), 3)],
                      'translation_m': [round(rng.uniform(-10, 10), 3) for _ in range(3)]})
        rot[gid] = rm
        prototypes.add(proto['id'])
    end = rng.randint(2, 24)
    tracks, seen = [], set()
    for node in geoms:
        if node['id'] in prototypes or rng.random() < 0.5:
            continue
        for prop in ('translation_m', 'scale'):
            if rng.random() < 0.6:
                ticks = sorted(set([0] + [rng.randrange(1, end) for _ in range(rng.randint(0, 3))]))
                low, high = (-5, 5) if prop == 'translation_m' else (0.3, 2.0)
                tracks.append({'target': node['id'], 'property': prop, 'interpolation': rng.choice(['STEP', 'LINEAR']),
                               'keys': [{'tick': t, 'value': [round(rng.uniform(low, high), 3) for _ in range(3)]} for t in ticks]})
    cam = new_id('cam')
    lights = []
    if rng.random() < 0.7:
        lights.append({'id': new_id('l'), 'op': 'point.v1', 'location_m': [3, 4, 5], 'power_w': 100, 'color': [1, 1, 1]})
    if rng.random() < 0.5:
        lights.append({'id': new_id('l'), 'op': 'area.v1', 'location_m': [5, -4, 6], 'target_m': [0, 0, 0], 'power_w': 500, 'color': [1, 0.5, 0.2], 'size_m': 2})
    if shuffle:
        rng.shuffle(nodes)
    scene = {'schema': 'musitu.blender.scene.v2', 'version': '2.0.0', 'scene_id': scene_id, 'seed': rng.getrandbits(32), 'fps': {'num': 24, 'den': 1},
             'end_tick': end, 'materials': materials_, 'nodes': nodes, 'lights': lights, 'tracks': tracks,
             'cameras': [{'id': cam, 'op': 'perspective.v1', 'lens_mm': 35, 'location_m': [10, -10, 6], 'target_m': [0, 0, 1]}],
             'shots': [{'id': new_id('shot'), 'camera': cam, 'start_tick': 0, 'end_tick': end}], 'output_requests': ['blend', 'glb', 'preview_png']}
    return scene, rot


def encode(scene):
    return json.dumps(scene).encode()


def independent_world(scene, rot):
    """World 4x4 of every node and grid instance: parent o T o R o S, written from the MSL meaning, not from usd_export."""
    nodes = {n['id']: n for n in scene['nodes']}
    rest = {}
    for t in scene['tracks']:
        rest.setdefault(t['target'], {})[t['property']] = t['keys'][0]['value']
    world = {}

    def local(n):
        o = rest.get(n['id'], {})
        return trs(o.get('translation_m', n['translation_m']), rot[n['id']], o.get('scale', n['scale']))

    def of(nid):
        if nid not in world:
            n = nodes[nid]
            m = local(n)
            world[nid] = matmul(of(n['parent']), m) if n['parent'] else m
        return world[nid]

    for nid in nodes:
        of(nid)
    for n in nodes.values():
        if n['op'] == 'grid_instances.v1':
            proto = nodes[n['prototype']]
            for y in range(n['count_y']):
                for x in range(n['count_x']):
                    iid = 'I_' + hashlib.sha256(('grid.v1:%s:%d:%d' % (n['id'], x, y)).encode()).hexdigest()[:40]
                    world[iid] = matmul(world[n['id']], trs([x * n['spacing_m'][0], y * n['spacing_m'][1], 0], rot[proto['id']], proto['scale']))
    return world


STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"')
PRIM = re.compile(r'^(\s*)(def|class|over) (\w+ )?"([A-Za-z_]\w*)"( \()?$')
ATTR = re.compile(r'^\s*(custom )?(uniform )?(double|double3|float|float2|float3|float3\[\]|int|int\[\]|int64|point3f\[\]|quatd|color3f|'
                  r'matrix4d|token|token\[\]|bool|string) ([A-Za-z0-9_:]+(\.timeSamples|\.connect)?) = ')
HEADER_KEYS = ('customLayerData', 'defaultPrim', 'doc', 'endTimeCode', 'framesPerSecond', 'metersPerUnit', 'startTimeCode',
               'timeCodesPerSecond', 'upAxis', 'kind', 'instanceable', 'prepend inherits', 'rel material:binding')
FORBIDDEN = re.compile(r'^\s*(prepend |append |add |delete )?(references|payload|subLayers|variantSets|variants|specializes|inherits_)\b')


def expected_paths(scene):
    nodes = {n['id']: n for n in scene['nodes']}
    paths = {'/MSL', '/MSL/Materials', '/MSL/Prototypes', '/MSL/Nodes', '/MSL/Lights', '/MSL/Cameras'}
    for m in scene['materials']:
        paths |= {'/MSL/Materials/' + m['id'], '/MSL/Materials/%s/surface' % m['id']}
    where = {}

    def path(nid):
        if nid not in where:
            n = nodes[nid]
            where[nid] = (path(n['parent']) if n['parent'] else '/MSL/Nodes') + '/' + nid
        return where[nid]

    for n in scene['nodes']:
        paths.add(path(n['id']))
        if n['op'] not in ('group.v1', 'grid_instances.v1'):
            paths |= {'/MSL/Prototypes/' + n['id'], '/MSL/Prototypes/%s/geom' % n['id']}
        if n['op'] == 'grid_instances.v1':
            for y in range(n['count_y']):
                for x in range(n['count_x']):
                    paths.add(path(n['id']) + '/I_' + hashlib.sha256(('grid.v1:%s:%d:%d' % (n['id'], x, y)).encode()).hexdigest()[:40])
    paths |= {'/MSL/Lights/' + l['id'] for l in scene['lights']} | {'/MSL/Cameras/' + c['id'] for c in scene['cameras']}
    return paths


def audit_usda(tc, text, scene):
    """Mini USDA reader: balanced braces/quotes, exact prim set, only whitelisted statements, no external references."""
    tc.assertNotIn('@', text)
    tc.assertNotIn('\r', text)
    tc.assertTrue(text.startswith('#usda 1.0\n') and text.endswith('\n'))
    stack, paths, headers, in_header, meta_depth = [], [], 0, True, 0
    pending = None
    for number, raw in enumerate(text.split('\n')):
        strings = STRING.findall(raw)
        line = STRING.sub('""', raw)
        tc.assertNotIn('"', line.replace('""', ''), 'stray quote on line %d' % number)
        tc.assertIsNone(FORBIDDEN.match(line), line)
        stripped = line.strip()
        if raw.startswith('#') or not stripped:
            continue
        match = PRIM.match(raw)
        if match:
            tc.assertIsNone(pending)
            pending = (match.group(4), match.group(5) is not None)
            headers += 1
            in_header = False
            continue
        if re.match(r'^\s*(def|class|over)\b', raw):
            tc.fail('prim-like line that is not a prim header: %r' % raw)
        if stripped in ('(', ')') and pending is not None:
            continue
        if stripped == '{' and pending is not None:
            stack.append(pending[0])
            paths.append('/' + '/'.join(stack))
            pending = None
            continue
        if stripped == '}' and not in_header and stack and meta_depth == 0:
            stack.pop()
            continue
        if in_header:
            if stripped in ('(', ')', '}'):
                continue
            key = stripped.split(' =')[0]
            tc.assertTrue(key in HEADER_KEYS or ATTR.match(line) or key.startswith(('string ', 'int64 ', 'double ')), raw)
            continue
        if stripped == '}' or stripped == ')' or stripped == 'token outputs:surface':
            continue
        if ' = ' in stripped:
            key = stripped.split(' =')[0]
            tc.assertTrue(ATTR.match(line) or key in HEADER_KEYS, raw)
            for target in re.findall(r'<([^>]*)>', line):
                tc.assertIn(target.split('.')[0], expected_paths(scene) | set(paths), raw)
            continue
        tc.fail('unrecognised statement: %r' % raw)
    bare = STRING.sub('""', text)
    tc.assertEqual((bare.count('{'), bare.count('('), bare.count('[')), (bare.count('}'), bare.count(')'), bare.count(']')))
    tc.assertEqual(stack, [])
    tc.assertEqual(len(paths), len(set(paths)), 'duplicate prim path')
    tc.assertEqual(headers, len(paths))
    tc.assertEqual(set(paths), expected_paths(scene))
    tc.assertEqual(text.count('instanceable = true'), sum(1 for n in scene['nodes'] if n['op'] not in ('group.v1', 'grid_instances.v1'))
                   + sum(n['count_x'] * n['count_y'] for n in scene['nodes'] if n['op'] == 'grid_instances.v1'))


class UsdSceneGenerationBase(unittest.TestCase):
    def scenes(self, seed, count, **kwargs):
        rng = random.Random(seed)
        made = []
        while len(made) < count:
            scene, rot = make_scene(rng, **kwargs)
            try:
                compile_scene(encode(scene))
            except ValueError:
                continue
            made.append((scene, rot))
        return made


class UsdExportInjection(UsdSceneGenerationBase):
    def test_random_scenes_export_well_formed_text_with_exactly_the_scene_prims(self):
        for scene, _ in self.scenes(0x555344, 120):
            result = usd_export.export_usda(encode(scene))
            audit_usda(self, result['usda'], scene)
            self.assertEqual(result, usd_export.export_usda(encode(scene)))
            self.assertEqual(result['report']['external_references'], 0)

    def test_most_hostile_identifiers_the_msl_compiler_accepts(self):
        accepted = 0
        for scene, _ in self.scenes(0x484F53, 120, hostile=True):
            result = usd_export.export_usda(encode(scene))
            audit_usda(self, result['usda'], scene)
            accepted += 1
        self.assertEqual(accepted, 120)

    def test_all_hostile_names_in_one_scene_and_hyphen_ids_are_a_clean_rejection(self):
        rng = random.Random(5)
        for name in HOSTILE_IDS:
            scene, _ = make_scene(rng)
            scene['scene_id'] = name
            try:
                compile_scene(encode(scene))
            except ValueError:
                continue
            audit_usda(self, usd_export.export_usda(encode(scene))['usda'], scene)
        scene, _ = self.scenes(11, 1)[0]
        scene['materials'][0]['id'] = scene['materials'][0]['id'] + '-x'
        for node in scene['nodes']:
            if node.get('material') == scene['materials'][0]['id'][:-2]:
                node['material'] = scene['materials'][0]['id']
        for i in range(len(scene['nodes'])):
            scene['nodes'][i] = dict(scene['nodes'][i])
        verdict, exc = classify(lambda: usd_export.export_usda(encode(scene)), ValueError)
        self.assertEqual(verdict, 'rejected')

    def test_identifiers_msl_rejects_never_reach_the_exporter(self):
        raw = SCENES['orbit_reveal'].read_bytes()
        data = json.loads(raw)
        for bad in ('a b', 'a\n', 'a"b', 'a<b>', 'a@b', 'a\x00', '\uff41b', 'a\u0435', 'a/b', 'a.b', '1a', '', 'a' * 49, 'a\u2028'):
            changed = copy.deepcopy(data)
            changed['nodes'][0]['id'] = bad
            verdict, exc = classify(lambda: usd_export.export_usda(encode(changed)), ValueError)
            self.assertEqual(verdict, 'rejected', repr(bad))
            if len(bad) > 3:
                self.assertNotIn(bad, str(exc))

    def test_derived_instance_ids_cannot_be_spoofed(self):
        rng = random.Random(3)
        for scene, _ in self.scenes(0x535046, 20):
            grids = [n for n in scene['nodes'] if n['op'] == 'grid_instances.v1']
            if not grids:
                continue
            derived = 'I_' + hashlib.sha256(('grid.v1:%s:0:0' % grids[0]['id']).encode()).hexdigest()[:40]
            scene['materials'][0] = dict(scene['materials'][0])
            spoof = copy.deepcopy(scene)
            spoof['lights'].append({'id': derived, 'op': 'point.v1', 'location_m': [1, 1, 1], 'power_w': 1, 'color': [1, 1, 1]})
            verdict, _ = classify(lambda: usd_export.export_usda(encode(spoof)), ValueError)
            self.assertEqual(verdict, 'rejected')

    def test_scene_byte_junk_is_a_value_error(self):
        raw = SCENES['conformance_all_ops'].read_bytes()
        deep = b'[' * 100000 + b']' * 100000
        for junk in (None, 'str', 5, 1.5, True, [], {}, bytearray(raw), memoryview(raw), b'\xff\xfe', deep, b'{"a":' + b'9' * 5000 + b'}',
                     b'{"x":NaN}', b'\xef\xbb\xbf' + raw, raw + b'\x00', raw.replace(b'"schema"', b'"sch\\u0000ema"')):
            verdict, exc = classify(lambda: usd_export.export_usda(junk), ValueError)
            self.assertNotEqual(verdict, 'BAD', (type(junk), repr(exc)))

    def test_seeded_scene_mutations_never_escape_value_error(self):
        rng = random.Random(0x4D5554)
        bases = [json.loads(p.read_bytes()) for p in SCENES.values()]
        counts = collections.Counter()
        for n in range(1600):
            scene = mutate(rng, rng.choice(bases))
            verdict, result = classify(lambda: usd_export.export_usda(json.dumps(scene, allow_nan=True, skipkeys=True, default=repr).encode()), ValueError)
            self.assertNotEqual(verdict, 'BAD', (n, repr(result)))
            counts[verdict] += 1
            if verdict == 'ok':
                self.assertEqual(result['usda'].count('{'), result['usda'].count('}'))
                self.assertNotIn('@', result['usda'])
        self.assertGreater(counts['rejected'], 1000)


class UsdNumerics(UsdSceneGenerationBase):
    def test_world_matrices_agree_with_independent_4x4_composition(self):
        worst = 0.0
        for scene, rot in self.scenes(0x574F52, 150):
            plan = compile_scene(encode(scene))
            got = usd_export.world_matrices(plan)
            want = independent_world(scene, rot)
            self.assertEqual(set(got), set(want))
            for key, matrix in want.items():
                self.assertEqual(len(got[key]), 3)
                for r in range(3):
                    for c in range(4):
                        worst = max(worst, abs(got[key][r][c] - matrix[r][c]) / max(1, abs(matrix[r][c])))
        self.assertLess(worst, 1e-9)

    def test_world_matrices_do_not_depend_on_declaration_order_of_nodes(self):
        rng = random.Random(0x4F52)
        for scene, _ in self.scenes(0x4F5244, 40, shuffle=False):
            base = usd_export.world_matrices(compile_scene(encode(scene)))
            for _ in range(3):
                other = copy.deepcopy(scene)
                rng.shuffle(other['nodes'])
                self.assertEqual(usd_export.world_matrices(compile_scene(encode(other))), base)

    def test_track_value_matches_an_independent_definition(self):
        for scene, _ in self.scenes(0x545241, 80):
            plan = compile_scene(encode(scene))
            for track in plan['tracks']:
                keys = track['keys']
                for frame in range(-2, plan['end_tick'] + 4):
                    if frame <= keys[0]['frame']:
                        want = keys[0]['value']
                    elif frame >= keys[-1]['frame']:
                        want = keys[-1]['value']
                    else:
                        i = max(j for j, k in enumerate(keys) if k['frame'] <= frame)
                        a, b = keys[i], keys[i + 1]
                        if track['interpolation'] == 'STEP':
                            want = a['value']
                        else:
                            t = (frame - a['frame']) / (b['frame'] - a['frame'])
                            want = [x + (y - x) * t for x, y in zip(a['value'], b['value'])]
                    got = usd_export.track_value(track, frame)
                    for x, y in zip(got, want):
                        self.assertAlmostEqual(x, y, delta=1e-12)
                    self.assertEqual(len(got), 3)
                    if 1 <= frame <= plan['end_tick']:
                        for x, y in zip(got, verify.track_value(track, frame - 1)):
                            self.assertAlmostEqual(x, y, delta=1e-9)

    def test_bulk_scene_roundtrips_stay_in_the_documented_world(self):
        raw = benchmark_suite.scene_bytes('god_mode_2099')
        plan = compile_scene(raw)
        world = usd_export.world_matrices(plan)
        for matrix in world.values():
            self.assertTrue(all(math.isfinite(v) for row in matrix for v in row))


# ================================================================== oracle replay

@functools.lru_cache(maxsize=None)
def fuzz_usd():
    rng = random.Random(0x4F524143)
    counts, bad = collections.Counter(), []
    for n in range(1600):
        name = 'conformance_all_ops' if n % 2 == 0 else 'orbit_reveal'
        raw = SCENES[name].read_bytes()
        report = mutate(rng, oracle_report(name))
        verdict, result = classify(lambda: usd_export.check_oracle(raw, report), usd_export.UsdRejected)
        counts[verdict] += 1
        if verdict == 'BAD':
            bad.append(result)
        elif verdict == 'rejected':
            assert re.fullmatch(r'USD_[A-Z_]+', result.code), result.code
    return counts, tuple(bad)


@functools.lru_cache(maxsize=None)
def fuzz_materialx():
    rng = random.Random(0x4D58524143)
    documents = materialx_check.starter_pack_documents()
    base = json.loads((EVIDENCE / 'materialx_starter_pack.oracle.json').read_text())
    counts, bad = collections.Counter(), []
    for n in range(1600):
        report = mutate(rng, base)
        verdict, result = classify(lambda: materialx_check.check_oracle(documents, report), materialx_check.MaterialXMismatch)
        counts[verdict] += 1
        if verdict == 'BAD':
            bad.append(result)
        elif verdict == 'rejected':
            assert re.fullmatch(r'MATERIALX_[A-Z_]+', result.code), result.code
    return counts, tuple(bad)


class OracleClosedFailure(unittest.TestCase):
    def test_usd_oracle_structural_mutations_are_rejected_or_verify_only_unchecked_fields(self):
        counts, bad = fuzz_usd()
        self.assertEqual(sum(counts.values()), 1600)
        self.assertGreater(counts['rejected'], 250)
        self.assertGreater(counts['ok'], 0)                    # mutations of unchecked leaves still verify (see the observations)

    def test_materialx_oracle_structural_mutations_are_rejected_or_verify_only_unchecked_fields(self):
        counts, bad = fuzz_materialx()
        self.assertEqual(sum(counts.values()), 1600)
        self.assertGreater(counts['rejected'], 500)

    def test_committed_reports_still_replay(self):
        for name, path in SCENES.items():
            self.assertEqual(usd_export.check_oracle(path.read_bytes(), oracle_report(name))['status'], 'USD_PROJECTION_STRUCTURALLY_VERIFIED')
        base = json.loads((EVIDENCE / 'materialx_starter_pack.oracle.json').read_text())
        self.assertEqual(materialx_check.check_oracle(materialx_check.starter_pack_documents(), base)['status'], 'MATERIALX_STRUCTURALLY_VALID')


def prim_role(report, index):
    path = report['prims'][index]['path']
    if path.startswith('/MSL/Nodes/'):
        return 'node'
    return 'rig' if path.startswith(('/MSL/Lights/', '/MSL/Cameras/')) else 'other'


@functools.lru_cache(maxsize=None)
def usd_undetected_numeric_leaves(name):
    """Every numeric/bool leaf of the committed report, changed one at a time by +0.5 / flipped; the leaves that still verify."""
    raw = SCENES[name].read_bytes()
    good = oracle_report(name)
    survivors = []
    for path in leaves(good):
        value = get_path(good, path)
        if not isinstance(value, (int, float)):
            continue
        if len(path) == 6 and path[0] == 'prims' and path[2] in ('evaluated', 'time_samples') and path[-1] == 0:
            continue                                               # frame labels: only their values are claims
        bad = copy.deepcopy(good)
        set_path(bad, path, (not value) if isinstance(value, bool) else value + 0.5)
        try:
            usd_export.check_oracle(raw, bad)
        except usd_export.UsdRejected:
            continue
        survivors.append(path)
    return good, tuple(survivors)


class OracleTampering(unittest.TestCase):
    ALLOWED = 'informational or redundant with a checked leaf'

    def benign(self, report, path):
        """Why an undetected leaf carries no independent claim, or None when it does carry one."""
        if path[0] == 'usd_version':
            return 'version is informational'
        if path[0] != 'prims':
            return None
        role, field, prim = prim_role(report, path[1]), path[2], report['prims'][path[1]]
        if role == 'other' and field.startswith('world_') or field == 'instance' and role == 'other':
            return 'scopes and materials carry no placement claim'
        if field == 'instance' and role != 'node':
            return 'instance flag of a non-node prim'
        if field == 'world_matrix' and role != 'node':
            return 'rig placement is checked through world_translation and world_minus_z'
        if field == 'world_translation' and role == 'node':
            return 'redundant with the checked world_matrix column'
        if field == 'world_minus_z' and (role == 'node' or prim['type'] == 'SphereLight'):
            return 'aim only exists for aimed rigs'
        if field == 'world_bounds' and role == 'node' and prim['instance'] is False:
            return 'groups carry no extent in the projection'
        return None

    def test_every_checked_numeric_fact_is_detected_when_tampered(self):
        total = 0
        for name in SCENES:
            good, survivors = usd_undetected_numeric_leaves(name)
            unexplained = [p for p in survivors if self.benign(good, p) is None and p[0] != 'shaders' and p[2] != 'time_samples']
            self.assertEqual(unexplained, [], name)
            total += sum(1 for _ in leaves(good))
        self.assertGreater(total, 1500)

    def test_mixed_scope_claims_and_hashes_cannot_change(self):
        raw = SCENES['conformance_all_ops'].read_bytes()
        good = oracle_report('conformance_all_ops')
        for key, new in (('schema', 'x'), ('imported', 1), ('usda_sha256', 'f' * 64), ('default_prim', '/MSL/Nodes'), ('up_axis', 'z'),
                         ('meters_per_unit', 1.0001), ('time_codes', [1, 13]), ('sublayers', None), ('external_references', None),
                         ('prototype_count', 6)):
            bad = copy.deepcopy(good)
            bad[key] = new
            if bad == good:
                continue
            with self.assertRaises(usd_export.UsdRejected, msg=key):
                usd_export.check_oracle(raw, bad)

    def test_a_report_for_one_scene_never_verifies_another(self):
        conf, orbit = SCENES['conformance_all_ops'].read_bytes(), SCENES['orbit_reveal'].read_bytes()
        with self.assertRaises(usd_export.UsdRejected):
            usd_export.check_oracle(orbit, oracle_report('conformance_all_ops'))
        with self.assertRaises(usd_export.UsdRejected):
            usd_export.check_oracle(conf, oracle_report('orbit_reveal'))

    def test_materialx_numeric_and_bool_leaves_are_checked_or_bound_by_the_hash(self):
        documents = materialx_check.starter_pack_documents()
        good = json.loads((EVIDENCE / 'materialx_starter_pack.oracle.json').read_text())
        survivors = []
        for path in leaves(good):
            value = get_path(good, path)
            if isinstance(value, str) or value is None or path == ('library_files',):   # a count of bundled files: informational
                continue
            bad = copy.deepcopy(good)
            set_path(bad, path, (not value) if isinstance(value, bool) else value + 0.5)
            try:
                materialx_check.check_oracle(documents, bad)
            except materialx_check.MaterialXMismatch:
                continue
            survivors.append(path)
        self.assertEqual(survivors, [])

    def test_materialx_document_tamper_changes_the_hash(self):
        documents = materialx_check.starter_pack_documents()
        good = json.loads((EVIDENCE / 'materialx_starter_pack.oracle.json').read_text())
        name = sorted(documents)[0]
        changed = dict(documents)
        changed[name] = documents[name].replace('base_metalness" type="float" value="', 'base_metalness" type="float" value="9')
        with self.assertRaises(materialx_check.MaterialXMismatch) as caught:
            materialx_check.check_oracle(changed, good)
        self.assertEqual(caught.exception.code, 'MATERIALX_ORACLE_INPUT')


# ================================================================== real defects (these tests FAIL on purpose)

class FixedDefects(unittest.TestCase):
    """Each test states a property that did not hold when the red team wrote it, with a one-line reproduction.
    All were real defects, fixed on 2026-12-04 (materials.py, materialx_check.py, discovery.py, usd_export.py).
    The tests are kept unchanged as regression tests."""

    def test_materialx_document_survives_1600_seeded_mutations_of_compiled_dict(self):
        """materialx_document raises only MaterialRejected for 1600 seeded mutations of a compile_recipe result. Repro: put
        10**400 (or -10**400) into any principled number -> OverflowError."""
        ok, rejected, bad = fuzz_writer()
        self.assertFalse(bad, '%d of 1600 escaped with %s' % (len(bad), summarize_bad(bad)))

    def test_usd_check_oracle_survives_1600_seeded_mutations_of_the_committed_reports(self):
        """usd_export.check_oracle raises only UsdRejected for structurally mutated committed reports (missing keys, wrong
        types, lists for dicts, NaN, huge ints). Repro: del report['up_axis'] -> KeyError; report['prims'][0] = 5 -> TypeError."""
        counts, bad = fuzz_usd()
        self.assertFalse(bad, '%d of 1600 escaped with %s' % (len(bad), summarize_bad(bad)))

    def test_materialx_check_oracle_survives_1600_seeded_mutations_of_the_committed_report(self):
        """materialx_check.check_oracle raises only MaterialXMismatch for mutated committed reports. Repro: report = [] ->
        AttributeError; del report['documents'][<name>]['sha256'] -> KeyError."""
        counts, bad = fuzz_materialx()
        self.assertFalse(bad, '%d of 1600 escaped with %s' % (len(bad), summarize_bad(bad)))

    def test_linear_to_srgb8_overflows_on_huge_ints(self):
        """linear_to_srgb8 must raise only MaterialRejected. Repro: materials.linear_to_srgb8(10**400) -> OverflowError
        (math.isfinite() is applied to the int before the range check)."""
        with self.assertRaises(materials.MaterialRejected):
            materials.linear_to_srgb8(10 ** 400)

    def test_materialx_document_overflows_on_huge_int_in_compiled_dict(self):
        """materialx_document must raise only MaterialRejected for a malformed compiled dict. Repro: c = compile_recipe(r);
        c['principled']['metallic'] = 10**400; materialx_document('a', c) -> OverflowError (from _check_principled)."""
        compiled = materials.compile_recipe(full_recipe())
        compiled['principled']['metallic'] = 10 ** 400
        with self.assertRaises(materials.MaterialRejected):
            materials.materialx_document('good_name', compiled)

    def test_explain_keyerror_on_incomplete_result(self):
        """explain must raise only DiscoveryRejected for something that is not a complete discovery result.
        Repro: discovery.explain({'schema': discovery.SCHEMA, 'candidates': [], 'excluded_counts': {}}) -> KeyError 'tenant'."""
        with self.assertRaises(DiscoveryRejected):
            discovery.explain({'schema': discovery.SCHEMA, 'candidates': [], 'excluded_counts': {}})

    def test_explain_survives_mutated_results(self):
        """explain(result) over 1500 seeded mutations of a real result raises only DiscoveryRejected. Repro: set
        result['considered'] = 'x' -> TypeError; delete result['query'] -> KeyError."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        lib, _ = build_library(Path(tmp.name) / 'e.db', 'tenant_e', materials_count=6)
        self.addCleanup(lib.close)
        base = discovery.rank(lib, {'kind': 'material', 'tags': ['steel'], 'limit': 3})
        rng = random.Random(0x4558)
        bad = [r for r in (classify(lambda: discovery.explain(mutate(rng, base)), DiscoveryRejected) for _ in range(1500)) if r[0] == 'BAD']
        self.assertFalse(bad, '%d of 1500 mutated results escaped with %s' % (len(bad), summarize_bad([b[1] for b in bad])))

    def test_dependency_depth_bound_is_order_dependent(self):
        """resolve_dependencies(ok=True) must imply every dependency path is within max_depth (AssetLibrary._active_tree enforces
        this per path). Repro: R->{X,B}, B->C, C->X, X->Y with id(X) < id(B), max_depth=2: longest path R,B,C,X,Y has depth 4 but
        the memoised first visit of X (depth 1) hides it and the result is ok=True."""
        for salt in range(1000):
            ids = {k: node_id((k, salt)) for k in 'XBCY'}
            if ids['X'] < ids['B']:
                break
        root = node_id('root')
        graph = {root: [ids['X'], ids['B']], ids['B']: [ids['C']], ids['C']: [ids['X']], ids['X']: [ids['Y']], ids['Y']: []}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        lib = GraphLibrary(Path(tmp.name) / 'g.db', graph)
        self.addCleanup(lib.close)

        def depth(key):
            return 0 if not graph[key] else 1 + max(depth(d) for d in graph[key])

        self.assertEqual(depth(root), 4)
        result = discovery.resolve_dependencies(lib, root, max_depth=2, max_assets=64)
        self.assertFalse(result['ok'], 'closure with a depth-4 path was accepted under max_depth=2')

    def test_usd_check_oracle_keyerror_on_missing_key(self):
        """usd_export.check_oracle must raise only UsdRejected for a malformed report. Repro: r = json.load(<committed report>);
        del r['up_axis']; check_oracle(scene_bytes, r) -> KeyError."""
        raw = SCENES['orbit_reveal'].read_bytes()
        report = oracle_report('orbit_reveal')
        del report['up_axis']
        with self.assertRaises(usd_export.UsdRejected):
            usd_export.check_oracle(raw, report)

    def test_usd_check_oracle_attributeerror_on_non_dict_report(self):
        """check_oracle(scene_bytes, []) must raise UsdRejected; it raises AttributeError ('list' has no attribute 'get')."""
        with self.assertRaises(usd_export.UsdRejected):
            usd_export.check_oracle(SCENES['orbit_reveal'].read_bytes(), [])

    def test_usd_check_oracle_typeerror_on_non_dict_prim(self):
        """Repro: r['prims'][0] = 5; check_oracle(scene_bytes, r) -> TypeError (and r['prims'] = 5 likewise)."""
        report = oracle_report('orbit_reveal')
        report['prims'][0] = 5
        with self.assertRaises(usd_export.UsdRejected):
            usd_export.check_oracle(SCENES['orbit_reveal'].read_bytes(), report)

    def test_materialx_check_oracle_keyerror_and_attributeerror(self):
        """materialx_check.check_oracle must raise only MaterialXMismatch. Repro: check_oracle(docs, {}) -> KeyError 'documents'
        is unreachable only because schema is tested first; check_oracle(docs, []) -> AttributeError; deleting
        r['documents'][name]['sha256'] -> KeyError."""
        documents = materialx_check.starter_pack_documents()
        good = json.loads((EVIDENCE / 'materialx_starter_pack.oracle.json').read_text())
        for make in (lambda: [], lambda: None, lambda: 5):
            with self.assertRaises(materialx_check.MaterialXMismatch):
                materialx_check.check_oracle(documents, make())
        bad = copy.deepcopy(good)
        del bad['documents'][sorted(bad['documents'])[0]]['sha256']
        with self.assertRaises(materialx_check.MaterialXMismatch):
            materialx_check.check_oracle(documents, bad)

    def test_usd_oracle_shader_inputs_other_than_pbr_triplet_are_not_checked(self):
        """Every numeric shader input the report states must be verified. Repro: r['shaders'][<material>/surface]['inputs']
        ['emissiveColor'][0] += 0.5 (or useSpecularWorkflow) -> check_oracle still returns USD_PROJECTION_STRUCTURALLY_VERIFIED."""
        survivors = []
        for name in SCENES:
            _, found = usd_undetected_numeric_leaves(name)
            survivors += [(name,) + tuple(p) for p in found if p[0] == 'shaders']
        self.assertEqual(survivors, [])

    def test_usd_oracle_authored_time_samples_are_not_compared_with_the_plan(self):
        """Repro: for the committed report set every value in prims[<tracked>]['time_samples'] to [1, [99, 99, 99]] ->
        check_oracle still verifies (only non-emptiness of time_samples is required; 'evaluated' is what is compared)."""
        raw = SCENES['conformance_all_ops'].read_bytes()
        report = oracle_report('conformance_all_ops')
        tracked = next(p for p in report['prims'] if 'time_samples' in p)
        for attribute in tracked['time_samples']:
            tracked['time_samples'][attribute] = [[1, [99.0, 99.0, 99.0]]]
        with self.assertRaises(usd_export.UsdRejected):
            usd_export.check_oracle(raw, report)

    def test_usd_oracle_extra_prims_outside_nodes_scope_are_accepted(self):
        """Repro: append {'path': '/MSL/Lights/smuggled', 'type': 'DiskLight', ...} (or a prim under /MSL/Cameras,
        /MSL/Prototypes, /MSL/Materials) and an extra '/MSL/Materials/ghost/surface' shader to the committed report ->
        check_oracle still verifies; only extra prims under /MSL/Nodes are rejected."""
        raw = SCENES['orbit_reveal'].read_bytes()
        report = oracle_report('orbit_reveal')
        rig = next(p for p in report['prims'] if p['path'].startswith('/MSL/Lights/') or p['path'].startswith('/MSL/Cameras/'))
        report['prims'].append({**copy.deepcopy(rig), 'path': '/MSL/Lights/smuggled'})
        report['shaders']['/MSL/Materials/ghost/surface'] = copy.deepcopy(next(iter(report['shaders'].values())))
        with self.assertRaises(usd_export.UsdRejected):
            usd_export.check_oracle(raw, report)


if __name__ == '__main__':
    unittest.main()
