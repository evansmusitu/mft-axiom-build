"""Offline tests for deterministic procedural textures: pixels, tileability, normals, bounds, rejection, fuzz."""
import copy
import json
import math
import random
import time
import unittest
import zlib

from musitu_studio.studio.asset_intelligence import procedural_textures as pt
from musitu_studio.studio.asset_intelligence import textures as tx
from musitu_studio.studio.msl_v2.normalize import digest

COLORS3 = [[20, 20, 30], [120, 110, 100], [220, 210, 200]]
COLORS2 = [[10, 40, 90], [240, 200, 60]]

# One valid parameter set per pattern, valid at every size in SIZES (min 16 wide, min 16 high).
SIZES = ((64, 64), (64, 32), (16, 32), (32, 16))
PARAMS = {
    'value_noise': {'cell': 8, 'octaves': 3},
    'checker': {'count_x': 4, 'count_y': 4, 'variation': 300},
    'bricks': {'count_x': 2, 'count_y': 4, 'gap': 1, 'variation': 500},
    'panels': {'count_x': 2, 'count_y': 2, 'gap': 2, 'variation': 300},
    'planks': {'count_x': 2, 'count_y': 2, 'gap': 1, 'grain': 400, 'variation': 500},
    'tiles': {'count_x': 2, 'count_y': 2, 'gap': 2, 'bevel': 2, 'variation': 400},
    'scratches': {'count': 30, 'length': 40},
    'speckle': {'count': 200, 'dot': 2},
    'gradient': {'periods': 2, 'direction': 'diagonal'},
    'stripes': {'count': 4, 'duty': 400, 'direction': 'vertical', 'variation': 300},
}
# Golden values: pixel digests are compression independent; PNG hashes assume zlib 1.3.
GOLDEN_ZLIB = '1.3'
GOLDEN_WORDS = [4931, 65113, 64075]
GOLDEN = {
    'noise': ('value_noise', {'cell': 16, 'octaves': 3}, (64, 32), {
        'recipe': '0ad0be5dc4fa348ce4cfa2b478ccb44570204959b6619371c7eb129084acdbd2',
        'pixels': {
            'base_color': '37ae966f95737e81ec3d35b9244e7229dae52113d5845a84436a69a6a59b0c43',
            'roughness': '6cf27d83bfd67bf5f00f82b357597d7cfd4a882a06bba7b15d5ec70aa865e760',
            'height': '634fb7fc0990de4642e53d511e8141540787587a6aa5c5e7916925c690b11f93',
            'normal': '229ceb2a2e308da652adbac259de78b3ba5020bd6c6aa16a2c4772fff0d8493f',
            'ambient_occlusion': '4a46289f43b3c424ed3172ce1abb1da9076f72e0d7cd6d74f22f7bec24d6b8b1',
            'metallic': '1c73ad7b8f3b7449c17a6389cc798c88e5764b5c56671b1d21df90e193089d67',
        },
        'png': {
            'base_color': '23051cd729a08820f0bd6dc700fda7572d63343f43762e6f41b5fb6e0ac043dc',
            'height': '4a4dd5cb05aa230c7192bb99d36ac1e5156ed948934184bd2a7d2bddcb88d245',
            'normal': 'dcb6b52b5c885d190dc0ff833ce8e0a8a0bf97c7945c809a251b28ab993a5dc2',
        },
    }),
    'bricks': ('bricks', {'count_x': 4, 'count_y': 8, 'gap': 2, 'variation': 500}, (64, 64), {
        'recipe': '3efdf9846d58d0c7d13c13b44967116efe6a2ba04a492a4ac0860877086587d1',
        'pixels': {
            'base_color': 'e2409acdfeb21bdafb7af5cbe2435d70106543ac282ad040cde13de3bbdf260c',
            'roughness': '73c1a8d3f2049186e9b92d97747a97ed27f22272e027c3f982488ad503f7c742',
            'height': '59754faff33f3809f1ff6295e983e36f515edbb27ca2be1b0775ca2ad38acd0f',
            'normal': 'da249437b62215a802926e0fe05658996c7d91df4efceb915dd89dac2a968ede',
            'ambient_occlusion': '4481536148a751f218ac062119c78c7f3a5efa1122479a023ea5f4bfc6c2c39a',
            'metallic': '2e02f829a15b2d720cdb8271bfb24ef3b07021b199305a8ff09a2f94ed9ef6c2',
        },
        'png': {
            'base_color': 'da9babf78d767da82babfaab883a101643788569d7977a64bbb95ecb5d1d6d51',
            'height': 'f3c06738418449f26c838478bf5d1d47399cc7ceb595fdbf07a02deba6c368c9',
            'normal': '7de53fe772f99c531676a9bcd3d1d03dd206511938e21634e4cf5ccd0c52ddf3',
        },
    }),
    'panels': ('panels', {'count_x': 2, 'count_y': 2, 'gap': 2, 'variation': 300}, (64, 32), {
        'recipe': '1b41417ce74d41cc84eaeab9a7a1b66809e10c2ada6745e0b6144df3dc69a9ab',
        'pixels': {
            'base_color': '0393c76ae36d253daf161475cf6c890394d498413f260d412de2439336cd95d0',
            'roughness': '89aefcb2c02beb5e4c733863e8e1d688fa53ef8b68f85cacfc8ebf07e1c0e720',
            'height': 'a22903af77210eb9f9a53b38073f3fc8e42b6a397ef2752190db6accabe563f9',
            'normal': '3e52804a644851467a199cbfa8a50ccb3aa45a312cda304e6ae185712b116626',
            'ambient_occlusion': 'e8e0ab4f582972add874c366deb1781c9e252feb85c78cc46412972124ed890c',
            'metallic': 'b14230667d3c7c1793ec0e2d247b7c317122ceb5bc1c20f46b9c90ac821a137c',
        },
        'png': {
            'base_color': '333f4a62f2050b21ddcc1dd0efb1cf0820e41f532b74c9f0e90debc7c7bdef4c',
            'height': '595f81a7bae69c6fac8a353829c878ef2f8d20ac2f2960e21539fbc3db4b8ae7',
            'normal': '0e6ec53a8bf41e33a89d08a72f48323e3a61618187255c8ccc6a693751d64536',
        },
    }),
    'scratch': ('scratches', {'count': 20, 'length': 32}, (32, 32), {
        'recipe': '91ff9e3a1c555d428dd8b4dce531c7d7e828c36440147011c6cf9bd1b4c8d3e6',
        'pixels': {
            'base_color': '90f6c1643ebc28e1d4203d9189ce32b1d2a51b3b1dec52fcd7bf38667ddf55fe',
            'roughness': '8c3d084514e090285b5e493280c06c7a6986ff3b7c2fbada6593cc58d3d31399',
            'height': 'f1aee0e978b156366447a8cd5fe4a5c49b21bd99ec08f294907174d65706aaf1',
            'normal': 'dec1945f024592987cbaf6a69bec0c5dbb9b5fce2b05456c0d729bc52b86a907',
            'ambient_occlusion': 'c9830ecd7ecdd9930e947a231832d8f8e6eef8cb4d596a47514d4777ab38c260',
            'metallic': '1c94cd16c0f1206a7a8afaabc6721187100c432d5c04e2218baeeb2d5666e9a5',
        },
        'png': {
            'base_color': 'bcaec7ba505d1c8b693ecaff5d7dadc7b66a50f50059b0b3dad17034511cfdaa',
            'height': 'd12a9e13a9221febb258d87052073295bd4f9aae10359a4164c709a118d63f67',
            'normal': 'a1c7d3abdf49ae626062634c55b7da7ad751eba5df90c1f528c9625fb9613832',
        },
    }),
}
ALL_MAPS = list(pt.MAPS)


def recipe(pattern='value_noise', size=(64, 64), seed=5, maps=None, params=None, colors=None):
    maps = list(ALL_MAPS if maps is None else maps)
    out = {
        'schema': pt.RECIPE_SCHEMA,
        'pattern': pattern,
        'size': list(size),
        'seed': seed,
        'maps': maps,
        'params': copy.deepcopy(PARAMS[pattern] if params is None else params),
    }
    if 'base_color' in maps:
        out['colors'] = copy.deepcopy(COLORS3 if colors is None else colors)
    return out


def rejected_code(case, data):
    try:
        pt.validate_recipe(data)
    except pt.TextureRecipeRejected as exc:
        return exc.code
    raise AssertionError('accepted: %s' % case)


def pixels(png):
    d = tx.decode_png(png)
    return d['rows']


def walk_no_float(value):
    if isinstance(value, float):
        raise AssertionError('float in record')
    if isinstance(value, dict):
        for k, v in value.items():
            walk_no_float(k)
            walk_no_float(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            walk_no_float(v)


class AcceptedByInspector(unittest.TestCase):
    def test_every_pattern_and_role(self):
        for pattern in pt.PATTERNS:
            for size in SIZES:
                with self.subTest(pattern=pattern, size=size):
                    out = pt.generate(recipe(pattern, size))
                    self.assertEqual(sorted(out['maps']), sorted(ALL_MAPS))
                    for role, item in out['maps'].items():
                        record = tx.inspect_png(item['png'], role=role)
                        self.assertEqual(record, item['inspection'])
                        self.assertEqual((record['width'], record['height']), size)
                        self.assertEqual(record['status'], 'INSPECTED_QUARANTINED')
                        self.assertFalse(record['execution_authorized'])
                        self.assertFalse(record['commercial_approved'])
                        self.assertEqual(record['channels'], 3 if role in ('base_color', 'normal') else 1)

    def test_png_structure(self):
        out = pt.generate(recipe('bricks'))
        for role, item in out['maps'].items():
            raw = item['png']
            self.assertTrue(raw.startswith(b'\x89PNG\r\n\x1a\n'))
            rec = item['inspection']
            self.assertEqual((rec['bit_depth'], rec['color_type']), (8, 2 if role in ('base_color', 'normal') else 0))
            self.assertEqual(b'sRGB' in raw, role == 'base_color', role)
            self.assertEqual(rec['ancillary']['srgb_intent'], 0 if role == 'base_color' else None)
            self.assertEqual(rec['colour_space'], 'sRGB' if role == 'base_color' else 'non-colour')
            self.assertEqual(raw.count(b'IDAT'), 1)
            # filter type 0 on every scanline
            data = zlib.decompress(raw[raw.index(b'IDAT') + 4:raw.index(b'IEND') - 8])
            stride = 1 + rec['width'] * rec['channels']
            self.assertEqual(len(data), stride * rec['height'])
            self.assertEqual({data[i] for i in range(0, len(data), stride)}, {0})

    def test_two_colour_ramp_and_three_colour_ramp_follow_the_height_map(self):
        for colors in (COLORS2, COLORS3):
            out = pt.generate(recipe('value_noise', maps=['base_color', 'height'], colors=colors))
            height = pixels(out['maps']['height']['png'])
            base = pixels(out['maps']['base_color']['png'])
            for hrow, brow in zip(height, base):
                for x, h8 in enumerate(hrow):
                    t = h8 * 257
                    if len(colors) == 2:
                        want = [(a * (65535 - t) + b * t + 32767) // 65535 for a, b in zip(*colors)]
                    elif t < 32768:
                        u = min(65535, 2 * t)
                        want = [(a * (65535 - u) + b * u + 32767) // 65535 for a, b in zip(colors[0], colors[1])]
                    else:
                        u = min(65535, 2 * (t - 32768))
                        want = [(a * (65535 - u) + b * u + 32767) // 65535 for a, b in zip(colors[1], colors[2])]
                    self.assertEqual(list(brow[3 * x:3 * x + 3]), want)
            # endpoints are the recipe colours when the field spans 0 and 255 (gradient does)
        out = pt.generate(recipe('gradient', maps=['base_color'], colors=COLORS2,
                                 params={'periods': 1, 'direction': 'horizontal'}))
        rows = pixels(out['maps']['base_color']['png'])
        self.assertEqual(list(rows[0][:3]), COLORS2[0])

    def test_subset_of_maps_and_order(self):
        out = pt.generate(recipe('checker', maps=['metallic', 'height']))
        self.assertEqual(list(out['maps']), ['metallic', 'height'])
        self.assertEqual(list(out['report']['maps']), ['metallic', 'height'])

    def test_scalar_derivations_match_height(self):
        rec = recipe('tiles', params={'count_x': 4, 'count_y': 4, 'gap': 2, 'bevel': 3, 'variation': 400,
                                      'roughness_lo': 100, 'roughness_hi': 900, 'metal_threshold': 600})
        out = pt.generate(rec)
        height = pixels(out['maps']['height']['png'])
        rough = pixels(out['maps']['roughness']['png'])
        metal = pixels(out['maps']['metallic']['png'])
        field = pt.height_field(rec)
        for y, row in enumerate(height):
            for x, h8 in enumerate(row):
                self.assertEqual(h8, field[y][x] >> 8)
                permille = 100 + (900 - 100) * (255 - h8) // 255
                self.assertEqual(rough[y][x], (permille * 255 + 500) // 1000)
                self.assertEqual(metal[y][x], 255 if h8 >= (600 * 255 + 500) // 1000 else 0)
        self.assertEqual({v for row in metal for v in row}, {0, 255})


class Determinism(unittest.TestCase):
    def test_same_recipe_same_bytes_and_input_untouched(self):
        for pattern in pt.PATTERNS:
            rec = recipe(pattern)
            before = copy.deepcopy(rec)
            a, b = pt.generate(rec), pt.generate(copy.deepcopy(rec))
            self.assertEqual(rec, before)
            for role in ALL_MAPS:
                self.assertEqual(a['maps'][role]['png'], b['maps'][role]['png'], (pattern, role))
            self.assertEqual(a['report'], b['report'])

    def test_counter_hash_golden(self):
        words = pt._words(1, 2, 3)
        self.assertEqual(words, pt._words(1, 2, 40)[:3])       # prefix property of the counter stream
        self.assertEqual(len(pt._words(1, 2, 33)), 33)
        self.assertNotEqual(pt._words(1, 2, 8), pt._words(2, 2, 8))
        self.assertNotEqual(pt._words(1, 2, 8), pt._words(1, 3, 8))
        self.assertEqual(words, GOLDEN_WORDS)

    def test_golden_pixel_digests(self):
        """Any change to the integer pipeline changes these. They are compression independent."""
        for name, (pattern, params, size, digests) in GOLDEN.items():
            rec = recipe(pattern, size, seed=12345, params=params, colors=COLORS3)
            out = pt.generate(rec)
            self.assertEqual(out['report']['recipe_digest'], digests['recipe'], name)
            for role, want in digests['pixels'].items():
                self.assertEqual(out['report']['maps'][role]['pixel_digest'], want, (name, role))

    @unittest.skipUnless(zlib.ZLIB_VERSION == GOLDEN_ZLIB, 'golden PNG bytes depend on the zlib build')
    def test_golden_png_bytes(self):
        for name, (pattern, params, size, digests) in GOLDEN.items():
            rec = recipe(pattern, size, seed=12345, params=params, colors=COLORS3)
            out = pt.generate(rec)
            for role, want in digests['png'].items():
                self.assertEqual(out['report']['maps'][role]['sha256'], want, (name, role))

    def test_report_contents_and_governance(self):
        rec = recipe('panels')
        out = pt.generate(rec)
        report = out['report']
        self.assertEqual(report['schema'], 'musitu.studio.texture-report.v1')
        self.assertEqual(report['recipe_digest'], digest(rec))
        self.assertEqual(report['status'], 'GENERATED_QUARANTINED')
        self.assertIs(report['execution_authorized'], False)
        self.assertIs(report['commercial_approved'], False)
        self.assertEqual(report['native_import'], 'DISABLED')
        self.assertIs(report['tileable'], True)
        self.assertIn('principled.v1 has no texture inputs', report['note'])
        self.assertIn('not yet executable by the trusted backend', report['note'])
        for role, entry in report['maps'].items():
            png = out['maps'][role]['png']
            import hashlib
            self.assertEqual(entry['sha256'], hashlib.sha256(png).hexdigest())
            self.assertEqual(entry['pixel_digest'], out['maps'][role]['inspection']['pixel_digest'])
            self.assertEqual(entry['byte_length'], len(png))
        walk_no_float(report)
        for item in out['maps'].values():
            walk_no_float(item['inspection'])
        json.dumps(report, allow_nan=False)

    def test_tileable_is_not_claimed_without_verification(self):
        """A broken derivation must flip the flag: replace the wrap-aware normal by a clamped one."""
        original = pt.derive_normal
        try:
            pt.derive_normal = lambda field, strength: clamped_normal(field, strength)
            out = pt.generate(recipe('bricks', maps=['normal']))
        finally:
            pt.derive_normal = original
        self.assertIs(out['report']['tileable'], False)
        self.assertEqual(out['report']['tileable_basis'], 'TILEABILITY_CHECK_FAILED')
        self.assertIs(out['report']['execution_authorized'], False)


class SourceDiscipline(unittest.TestCase):
    def test_no_floats_no_random_no_io_in_the_generator(self):
        import ast
        with open(pt.__file__, encoding='utf-8') as fh:
            tree = ast.parse(fh.read())
        banned = {'random', 'os', 'sys', 'socket', 'urllib', 'http', 'subprocess', 'pathlib', 'io', 'time',
                  'secrets', 'decimal', 'fractions', 'statistics', 'shutil', 'tempfile', 'builtins'}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.assertFalse({a.name.split('.')[0] for a in node.names} & banned)
            elif isinstance(node, ast.ImportFrom):
                self.assertFalse(node.module and node.module.split('.')[0] in banned, node.module)
            elif isinstance(node, ast.Constant):
                self.assertNotIsInstance(node.value, float, 'float literal at line %d' % node.lineno)
            elif isinstance(node, ast.BinOp):
                self.assertNotIsInstance(node.op, ast.Div, 'true division at line %d' % node.lineno)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotIn(node.func.id, ('open', 'eval', 'exec', 'float', '__import__', 'compile'))
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'math':
                self.assertEqual(node.attr, 'isqrt')


class Seeds(unittest.TestCase):
    def test_seeded_patterns_differ(self):
        for pattern in ('value_noise', 'scratches', 'speckle', 'checker', 'bricks', 'panels', 'planks', 'tiles',
                        'stripes'):
            a = pt.generate(recipe(pattern, seed=1, maps=['height']))['report']['maps']['height']['pixel_digest']
            b = pt.generate(recipe(pattern, seed=2, maps=['height']))['report']['maps']['height']['pixel_digest']
            self.assertNotEqual(a, b, pattern)

    def test_unseeded_configurations_ignore_the_seed(self):
        cases = [
            recipe('gradient'),
            recipe('checker', params={'count_x': 8, 'count_y': 4, 'variation': 0}),
            recipe('bricks', params={'count_x': 4, 'count_y': 8, 'gap': 2, 'variation': 0}),
            recipe('stripes', params={'count': 4, 'duty': 400, 'direction': 'vertical', 'variation': 0}),
        ]
        for rec in cases:
            other = dict(rec, seed=rec['seed'] + 1)
            self.assertEqual(pt.height_field(rec), pt.height_field(other), rec['pattern'])

    def test_planks_joints_are_seeded_even_without_variation(self):
        params = {'count_x': 4, 'count_y': 2, 'gap': 1, 'grain': 0, 'variation': 0}
        a = pt.height_field(recipe('planks', params=params, seed=1))
        b = pt.height_field(recipe('planks', params=params, seed=2))
        self.assertNotEqual(a, b)

    def test_seed_range_edges(self):
        for seed in (0, 2 ** 32 - 1):
            pt.generate(recipe('value_noise', seed=seed, maps=['height']))


class Tileability(unittest.TestCase):
    CASES = [(p, s, size) for p in pt.PATTERNS for s in (1, 2, 3) for size in SIZES]

    def test_seam_not_larger_than_interior_for_every_pattern(self):
        for pattern, seed, size in self.CASES:
            with self.subTest(pattern=pattern, seed=seed, size=size):
                rec = recipe(pattern, size, seed=seed)
                field = pt.height_field(rec)
                m = pt.seam_metrics(field)
                self.assertLessEqual(m['x_seam'], m['x_interior'])
                self.assertLessEqual(m['y_seam'], m['y_interior'])
                out = pt.generate(rec)
                self.assertIs(out['report']['tileable'], True)
                for role in ('height', 'roughness', 'metallic'):
                    rows = pixels(out['maps'][role]['png'])
                    m = pt.seam_metrics(rows)
                    self.assertTrue(pt.seam_ok(m), (role, m))

    def test_seam_metric_rejects_an_untileable_ramp(self):
        ramp = [list(range(0, 256, 4)) for _ in range(8)]
        self.assertFalse(pt.seam_ok(pt.seam_metrics(ramp)))
        vertical = [[v] * 8 for v in range(0, 128, 8)]
        self.assertFalse(pt.seam_ok(pt.seam_metrics(vertical)))
        self.assertTrue(pt.seam_ok(pt.seam_metrics([[5] * 8] * 8)))

    def test_wrap_equivariance_detects_clamped_sampling(self):
        field = pt.height_field(recipe('bricks'))
        self.assertTrue(pt.wrap_equivariant(field, lambda f: list(pt.derive_normal(f, 4))))
        self.assertTrue(pt.wrap_equivariant(field, lambda f: [pt.derive_occlusion(f, 3, 500)]))
        self.assertFalse(pt.wrap_equivariant(field, lambda f: list(clamped_normal(f, 4))))

    def test_normal_map_matches_a_reference_sobel_with_wraparound(self):
        rec = recipe('tiles')
        field = pt.height_field(rec)
        planes = pt.derive_normal(field, 4)
        h, w = len(field), len(field[0])
        for y in range(h):
            for x in range(w):
                nx, ny, nz = reference_normal(field, x, y, 4)
                self.assertEqual((planes[0][y][x], planes[1][y][x], planes[2][y][x]), (nx, ny, nz), (x, y))

    def test_lattice_period_divides_size(self):
        for pattern in ('value_noise', 'checker', 'bricks', 'panels', 'planks', 'tiles', 'stripes'):
            for size in SIZES:
                rec = recipe(pattern, size)
                px, py = pt.lattice_period(rec)
                self.assertEqual(size[0] % px, 0, pattern)
                self.assertEqual(size[1] % py, 0, pattern)
        for pattern in ('scratches', 'speckle', 'gradient'):
            self.assertIsNone(pt.lattice_period(recipe(pattern)))

    def test_cell_patterns_repeat_with_their_period_when_unvaried(self):
        flat = {'variation': 0}
        cases = {
            'checker': ({'count_x': 8, 'count_y': 4, **flat}, 2, 2),
            'bricks': ({'count_x': 4, 'count_y': 8, 'gap': 2, **flat}, 1, 2),
            'panels': ({'count_x': 2, 'count_y': 4, 'gap': 2, **flat}, 1, 1),
            'tiles': ({'count_x': 4, 'count_y': 4, 'gap': 2, 'bevel': 3, **flat}, 1, 1),
            'stripes': ({'count': 4, 'duty': 400, 'direction': 'vertical', **flat}, 1, 1),
        }   # planks are excluded: their joints are staggered per plank by design
        for pattern, (params, mx, my) in cases.items():
            rec = recipe(pattern, (64, 64), params=params)
            field = pt.height_field(rec)
            px, py = pt.lattice_period(rec)
            for y in range(64):
                for x in range(64):
                    self.assertEqual(field[y][x], field[y][(x + mx * px) % 64], (pattern, x, y))
                    self.assertEqual(field[y][x], field[(y + my * py) % 64][x], (pattern, x, y))

    def test_value_noise_octave_cells_divide_the_size(self):
        for cell, octaves in ((64, 6), (32, 6), (8, 4), (16, 1)):
            rec = recipe('value_noise', (64, 32), params={'cell': cell, 'octaves': octaves})
            if cell > 32:
                self.assertEqual(rejected_code('cell>min size', rec), 'TEX_PARAM_GEOMETRY')
                continue
            for o in range(octaves):
                self.assertEqual(64 % (cell >> o), 0)
                self.assertEqual(32 % (cell >> o), 0)
            pt.generate(rec)

    def test_gradient_is_a_triangle_wave_that_wraps(self):
        rec = recipe('gradient', (64, 16), params={'periods': 1, 'direction': 'horizontal'})
        row = pt.height_field(rec)[0]
        self.assertEqual(row[0], 0)
        self.assertLessEqual(abs(row[-1] - row[0]), max(abs(a - b) for a, b in zip(row, row[1:])))


class NormalMaps(unittest.TestCase):
    def test_inspector_normal_role_check(self):
        for pattern in pt.PATTERNS:
            out = pt.generate(recipe(pattern, maps=['normal']))
            check = out['maps']['normal']['inspection']['role_check']
            self.assertTrue(check['mean_z_positive'])
            self.assertGreaterEqual(check['unit_length_pixels'] * 100, 99 * check['pixel_count'], pattern)

    def test_flat_for_constant_height_field(self):
        for pattern in pt.PATTERNS:
            params = dict(PARAMS[pattern], contrast=0)
            rec = recipe(pattern, params=params, maps=['normal', 'ambient_occlusion', 'height'])
            field = pt.height_field(rec)
            self.assertEqual({v for row in field for v in row}, {32768}, pattern)
            out = pt.generate(rec)
            rows = pixels(out['maps']['normal']['png'])
            for row in rows:
                self.assertEqual(set(zip(row[0::3], row[1::3], row[2::3])), {(128, 128, 255)}, pattern)
            self.assertTrue(out['maps']['normal']['inspection']['statistics']['uniform'])
            ao = pixels(out['maps']['ambient_occlusion']['png'])
            self.assertEqual({v for row in ao for v in row}, {255})
            self.assertIs(out['report']['tileable'], True)

    def test_orientation_opengl(self):
        """Height rising with x tilts x negative; height rising down the image tilts y positive (+Y up)."""
        ramp_x = [[1000 * x for x in range(16)] for _ in range(16)]
        nx, ny, nz = pt.derive_normal(ramp_x, 4)
        self.assertLess(nx[8][8], 128)
        self.assertEqual(ny[8][8], 128)
        ramp_y = [[1000 * y] * 16 for y in range(16)]
        nx, ny, nz = pt.derive_normal(ramp_y, 4)
        self.assertEqual(nx[8][8], 128)
        self.assertGreater(ny[8][8], 128)
        self.assertGreater(nz[8][8], 128)

    def test_strength_scales_the_tilt(self):
        ramp = [[1000 * x for x in range(16)] for _ in range(16)]
        tilts = [128 - pt.derive_normal(ramp, s)[0][8][8] for s in (1, 4, 16, 64)]
        self.assertEqual(tilts, sorted(tilts))
        self.assertLess(tilts[0], tilts[-1])

    def test_normalisation_is_exact_integer_unit(self):
        field = pt.height_field(recipe('scratches'))
        planes = pt.derive_normal(field, 64)
        for y in range(len(field)):
            for x in range(len(field[0])):
                v = [2 * planes[c][y][x] - 255 for c in range(3)]
                self.assertTrue(81 * 255 * 255 <= 100 * sum(c * c for c in v) <= 121 * 255 * 255)


class Bounds(unittest.TestCase):
    def test_size_bounds(self):
        for size in ([16, 16], [512, 512], [16, 512], [512, 16], [32, 256]):
            pt.validate_recipe(recipe('checker', size, params={'count_x': 8, 'count_y': 8, 'variation': 0}))
        for size in ([8, 16], [1024, 16], [16, 1024], [0, 16], [48, 64], [100, 64], [64], [64, 64, 64], [-16, 16]):
            self.assertEqual(rejected_code(size, recipe('checker', size)), 'TEX_SIZE')

    def test_largest_case_time_and_size(self):
        rec = recipe('value_noise', (512, 512), params={'cell': 64, 'octaves': 6})
        start = time.monotonic()
        out = pt.generate(rec)
        elapsed = time.monotonic() - start
        self.assertEqual(len(out['maps']), 6)
        self.assertLess(elapsed, 10.0, 'largest case took %.2fs' % elapsed)
        for item in out['maps'].values():
            rec_ = item['inspection']
            self.assertLessEqual(rec_['width'] * rec_['height'], 512 * 512)
            self.assertEqual((rec_['width'], rec_['height']), (512, 512))
        self.assertIs(out['report']['tileable'], True)

    def test_map_limits(self):
        self.assertEqual(pt.MAX_MAPS, 6)
        self.assertEqual(pt.MAX_DIMENSION, 512)
        rec = recipe('speckle')
        rec['maps'] = ALL_MAPS + ['height']
        self.assertEqual(rejected_code('7 maps', rec), 'TEX_MAP_COUNT')
        rec['maps'] = []
        self.assertEqual(rejected_code('0 maps', rec), 'TEX_MAP_COUNT')
        rec['maps'] = ['height', 'height']
        self.assertEqual(rejected_code('dup', rec), 'TEX_MAP_DUPLICATE')


class Rejection(unittest.TestCase):
    def test_valid_recipes_are_returned_unchanged(self):
        for pattern in pt.PATTERNS:
            rec = recipe(pattern)
            self.assertIs(pt.validate_recipe(rec), rec)

    def test_matrix(self):
        def mutated(fn, pattern='checker'):
            r = recipe(pattern)
            fn(r)
            return r

        cases = {
            'not a dict': (None, 'TEX_FIELDS'),
            'list': ([], 'TEX_FIELDS'),
            'string': ('x', 'TEX_FIELDS'),
            'int': (3, 'TEX_FIELDS'),
            'float': (1.5, 'TEX_FIELDS'),
            'unknown key': (mutated(lambda r: r.update(extra=1)), 'TEX_FIELDS'),
            'missing params': (mutated(lambda r: r.pop('params')), 'TEX_FIELDS'),
            'missing seed': (mutated(lambda r: r.pop('seed')), 'TEX_FIELDS'),
            'int key': (mutated(lambda r: r.update({1: 2})), 'TEX_FIELDS'),
            'schema': (mutated(lambda r: r.update(schema='musitu.studio.texture-recipe.v2')), 'TEX_SCHEMA'),
            'schema type': (mutated(lambda r: r.update(schema=1)), 'TEX_SCHEMA'),
            'pattern unknown': (mutated(lambda r: r.update(pattern='marble')), 'TEX_PATTERN'),
            'pattern list': (mutated(lambda r: r.update(pattern=['checker'])), 'TEX_PATTERN'),
            'pattern dict': (mutated(lambda r: r.update(pattern={})), 'TEX_PATTERN'),
            'size float': (mutated(lambda r: r.update(size=[64.0, 64])), 'TEX_SIZE'),
            'size bool': (mutated(lambda r: r.update(size=[True, 64])), 'TEX_SIZE'),
            'size int': (mutated(lambda r: r.update(size=64)), 'TEX_SIZE'),
            'size tuple': (mutated(lambda r: r.update(size=(64, 64))), 'TEX_SIZE'),
            'size str': (mutated(lambda r: r.update(size=['64', 64])), 'TEX_SIZE'),
            'size not pow2': (mutated(lambda r: r.update(size=[96, 64])), 'TEX_SIZE'),
            'size too big': (mutated(lambda r: r.update(size=[1024, 64])), 'TEX_SIZE'),
            'size too small': (mutated(lambda r: r.update(size=[8, 64])), 'TEX_SIZE'),
            'seed float': (mutated(lambda r: r.update(seed=1.0)), 'TEX_SEED'),
            'seed bool': (mutated(lambda r: r.update(seed=True)), 'TEX_SEED'),
            'seed negative': (mutated(lambda r: r.update(seed=-1)), 'TEX_SEED'),
            'seed huge': (mutated(lambda r: r.update(seed=2 ** 32)), 'TEX_SEED'),
            'seed str': (mutated(lambda r: r.update(seed='1')), 'TEX_SEED'),
            'maps str': (mutated(lambda r: r.update(maps='height')), 'TEX_MAP_COUNT'),
            'maps unknown': (mutated(lambda r: r.update(maps=['height', 'albedo'])), 'TEX_MAP'),
            'maps non-str': (mutated(lambda r: r.update(maps=[['height']])), 'TEX_MAP'),
            'maps dict item': (mutated(lambda r: r.update(maps=[{}])), 'TEX_MAP'),
            'params list': (mutated(lambda r: r.update(params=[])), 'TEX_PARAMS'),
            'param unknown': (mutated(lambda r: r['params'].update(octaves=2)), 'TEX_PARAMS'),
            'param missing': (mutated(lambda r: r['params'].pop('count_x')), 'TEX_PARAMS'),
            'param float': (mutated(lambda r: r['params'].update(count_x=4.0)), 'TEX_PARAM_RANGE'),
            'param bool': (mutated(lambda r: r['params'].update(variation=True)), 'TEX_PARAM_RANGE'),
            'param str': (mutated(lambda r: r['params'].update(variation='5')), 'TEX_PARAM_RANGE'),
            'param range': (mutated(lambda r: r['params'].update(variation=1001)), 'TEX_PARAM_RANGE'),
            'param negative': (mutated(lambda r: r['params'].update(variation=-1)), 'TEX_PARAM_RANGE'),
            'contrast high': (mutated(lambda r: r['params'].update(contrast=1001)), 'TEX_PARAM_RANGE'),
            'contrast float': (mutated(lambda r: r['params'].update(contrast=0.5)), 'TEX_PARAM_RANGE'),
            'normal strength 0': (mutated(lambda r: r['params'].update(normal_strength=0)), 'TEX_PARAM_RANGE'),
            'ao radius 9': (mutated(lambda r: r['params'].update(ao_radius=9)), 'TEX_PARAM_RANGE'),
            'roughness inverted': (mutated(lambda r: r['params'].update(roughness_lo=900, roughness_hi=100)),
                                   'TEX_PARAM_RANGE'),
            'count not dividing': (mutated(lambda r: r['params'].update(count_x=6)), 'TEX_PARAM_GEOMETRY'),
            'count above size': (mutated(lambda r: r['params'].update(count_x=128)), 'TEX_PARAM_RANGE'),
            'checker odd': (mutated(lambda r: r['params'].update(count_x=1)), 'TEX_PARAM_RANGE'),
            'octaves 0': (mutated(lambda r: r.update(pattern='value_noise', params={'cell': 8, 'octaves': 0})),
                          'TEX_PARAM_RANGE'),
            'octaves 7': (mutated(lambda r: r.update(pattern='value_noise', size=[128, 128],
                                                     params={'cell': 128, 'octaves': 7})), 'TEX_PARAM_RANGE'),
            'cell not pow2': (mutated(lambda r: r.update(pattern='value_noise', params={'cell': 12, 'octaves': 2})),
                              'TEX_PARAM_GEOMETRY'),
            'cell too small for octaves': (mutated(
                lambda r: r.update(pattern='value_noise', params={'cell': 8, 'octaves': 5})), 'TEX_PARAM_GEOMETRY'),
            'cell above size': (mutated(lambda r: r.update(pattern='value_noise', size=[16, 16],
                                                           params={'cell': 32, 'octaves': 2})), 'TEX_PARAM_GEOMETRY'),
            'gap too wide': (mutated(lambda r: r.update(pattern='bricks', params={
                'count_x': 4, 'count_y': 8, 'gap': 4, 'variation': 0})), 'TEX_PARAM_GEOMETRY'),
            'bricks odd rows': (mutated(lambda r: r.update(pattern='bricks', params={
                'count_x': 4, 'count_y': 1, 'gap': 1, 'variation': 0})), 'TEX_PARAM_RANGE'),
            'bricks odd width': (mutated(lambda r: r.update(pattern='bricks', size=[16, 64], params={
                'count_x': 16, 'count_y': 8, 'gap': 0, 'variation': 0})), 'TEX_PARAM_GEOMETRY'),
            'tiles bevel too large': (mutated(lambda r: r.update(pattern='tiles', params={
                'count_x': 4, 'count_y': 4, 'gap': 2, 'bevel': 8, 'variation': 0})), 'TEX_PARAM_GEOMETRY'),
            'direction unknown': (mutated(lambda r: r.update(pattern='gradient', params={
                'periods': 1, 'direction': 'sideways'})), 'TEX_PARAM_RANGE'),
            'direction int': (mutated(lambda r: r.update(pattern='gradient', params={
                'periods': 1, 'direction': 1})), 'TEX_PARAM_RANGE'),
            'stripes diagonal': (mutated(lambda r: r.update(pattern='stripes', params={
                'count': 4, 'duty': 500, 'direction': 'diagonal', 'variation': 0})), 'TEX_PARAM_RANGE'),
            'stripes duty 0': (mutated(lambda r: r.update(pattern='stripes', params={
                'count': 4, 'duty': 0, 'direction': 'vertical', 'variation': 0})), 'TEX_PARAM_RANGE'),
            'stripes duty 1000': (mutated(lambda r: r.update(pattern='stripes', params={
                'count': 4, 'duty': 1000, 'direction': 'vertical', 'variation': 0})), 'TEX_PARAM_RANGE'),
            'colors missing': (mutated(lambda r: r.pop('colors')), 'TEX_COLORS'),
            'colors unused': (mutated(lambda r: r.update(maps=['height'])), 'TEX_COLORS'),
            'colors one': (mutated(lambda r: r.update(colors=[[1, 2, 3]])), 'TEX_COLORS'),
            'colors four': (mutated(lambda r: r.update(colors=[[1, 2, 3]] * 4)), 'TEX_COLORS'),
            'colour high': (mutated(lambda r: r.update(colors=[[0, 0, 256], [1, 2, 3]])), 'TEX_COLORS'),
            'colour negative': (mutated(lambda r: r.update(colors=[[0, -1, 0], [1, 2, 3]])), 'TEX_COLORS'),
            'colour float': (mutated(lambda r: r.update(colors=[[0, 0.0, 0], [1, 2, 3]])), 'TEX_COLORS'),
            'colour bool': (mutated(lambda r: r.update(colors=[[True, 0, 0], [1, 2, 3]])), 'TEX_COLORS'),
            'colour short': (mutated(lambda r: r.update(colors=[[0, 0], [1, 2, 3]])), 'TEX_COLORS'),
            'colour tuple': (mutated(lambda r: r.update(colors=[(0, 0, 0), [1, 2, 3]])), 'TEX_COLORS'),
            'colour str': (mutated(lambda r: r.update(colors='red')), 'TEX_COLORS'),
        }
        for case, (data, code) in cases.items():
            self.assertEqual(rejected_code(case, data), code, case)

    def test_rejection_type_and_no_input_leak(self):
        rec = recipe('checker')
        rec['seed'] = 'SECRET-VALUE-123'
        with self.assertRaises(pt.TextureRecipeRejected) as ctx:
            pt.generate(rec)
        self.assertIsInstance(ctx.exception, ValueError)
        self.assertNotIn('SECRET', str(ctx.exception))
        self.assertEqual(ctx.exception.code, 'TEX_SEED')
        with self.assertRaises(pt.TextureRecipeRejected):
            pt.height_field(rec)
        with self.assertRaises(pt.TextureRecipeRejected):
            pt.lattice_period(rec)

    def test_deep_and_huge_values_are_rejected_not_crashed(self):
        deep = []
        for _ in range(3000):
            deep = [deep]
        for value in (deep, 10 ** 400, float('nan'), float('inf'), object(), b'x', {'a': deep}):
            for key in ('schema', 'pattern', 'size', 'seed', 'maps', 'params', 'colors'):
                rec = recipe('checker')
                rec[key] = value
                with self.assertRaises(pt.TextureRecipeRejected):
                    pt.validate_recipe(rec)


class Fuzz(unittest.TestCase):
    JUNK = [None, True, False, 0, 1, -1, 7, 64, 2 ** 32, 2 ** 70, 0.5, 1e9, float('nan'), '', 'x', 'checker',
            'horizontal', [], [1], [64, 64], [[1, 2, 3]], {}, {'a': 1}, (1, 2), b'b']

    def mutate(self, rng, node, depth=0):
        """Structural mutation: delete, add, replace by junk, swap types, descend."""
        kind = rng.randrange(6)
        if isinstance(node, dict) and node:
            key = rng.choice(sorted(node, key=repr))
            if kind == 0:
                node.pop(key)
            elif kind == 1:
                node[rng.choice(['extra', 'seed', 'size', 7, None])] = rng.choice(self.JUNK)
            elif kind == 2:
                node[key] = rng.choice(self.JUNK)
            elif kind == 3 and depth < 4:
                self.mutate(rng, node[key], depth + 1)
            elif kind == 4:
                node[key] = copy.deepcopy(node[rng.choice(sorted(node, key=repr))])
            else:
                node[key] = [node[key]]
        elif isinstance(node, list) and node:
            i = rng.randrange(len(node))
            if kind == 0:
                node.pop(i)
            elif kind == 1:
                node.append(rng.choice(self.JUNK))
            elif kind == 2:
                node[i] = rng.choice(self.JUNK)
            elif kind == 3 and depth < 4:
                self.mutate(rng, node[i], depth + 1)
            elif kind == 4:
                node.append(copy.deepcopy(node[i]))
            else:
                node[i] = [node[i]]

    def test_mutations_only_raise_texture_recipe_rejected(self):
        rng = random.Random(20261204)
        accepted = rejected = 0
        for i in range(4000):
            pattern = rng.choice(pt.PATTERNS)
            rec = recipe(pattern, size=rng.choice(SIZES), seed=rng.randrange(1000),
                         maps=rng.sample(ALL_MAPS, rng.randrange(1, 7)),
                         params=None)
            for _ in range(rng.randrange(1, 4)):
                self.mutate(rng, rec)
            before = copy.deepcopy(rec) if self.cheap(rec) else None
            try:
                pt.validate_recipe(rec)
            except pt.TextureRecipeRejected as exc:
                rejected += 1
                self.assertTrue(exc.code.startswith('TEX_'))
                continue
            accepted += 1
            # accepted recipes must really be generable (bounded sizes only, to keep the fuzz fast)
            self.assertLessEqual(len(rec['maps']), 6)
            if rec['size'][0] * rec['size'][1] <= 32 * 32 and accepted % 4 == 0:
                out = pt.generate(rec)
                self.assertIs(out['report']['execution_authorized'], False)
                self.assertIs(out['report']['commercial_approved'], False)
            if before is not None:
                self.assertEqual(rec, before)
        self.assertGreater(rejected, 1000)
        self.assertGreater(accepted, 50)

    @staticmethod
    def cheap(rec):
        try:
            json.dumps(rec)
            return True
        except (TypeError, ValueError):
            return False

    def test_random_valid_recipes_always_generate_and_tile(self):
        rng = random.Random(77)
        for i in range(40):
            pattern = rng.choice(pt.PATTERNS)
            size = rng.choice(SIZES)
            params = valid_params(rng, pattern, size)
            rec = recipe(pattern, size, seed=rng.randrange(2 ** 32), maps=rng.sample(ALL_MAPS, rng.randrange(1, 7)),
                         params=params)
            out = pt.generate(rec)
            for role, item in out['maps'].items():
                self.assertEqual(tx.inspect_png(item['png'], role=role)['status'], 'INSPECTED_QUARANTINED')
            self.assertIs(out['report']['tileable'], True, (pattern, size, params))


# --------------------------------------------------------------------------- helpers

def valid_params(rng, pattern, size):
    """Draw parameters that satisfy the documented geometry for ``size`` (powers of two)."""
    w, h = size
    pow2 = [1, 2, 4, 8, 16]
    var = rng.randrange(0, 1001)
    if pattern == 'value_noise':
        octaves = rng.randrange(1, 5)
        cell = rng.choice([c for c in (8, 16) if c <= min(w, h) and c >> (octaves - 1) >= 1])
        return {'cell': cell, 'octaves': octaves}
    if pattern == 'scratches':
        return {'count': rng.randrange(1, 60), 'length': rng.randrange(4, 80)}
    if pattern == 'speckle':
        return {'count': rng.randrange(1, 300), 'dot': rng.randrange(1, 5)}
    if pattern == 'gradient':
        return {'periods': rng.randrange(1, 9), 'direction': rng.choice(pt.DIRECTIONS)}
    if pattern == 'stripes':
        direction = rng.choice(pt.STRIPE_DIRECTIONS)
        along = w if direction == 'vertical' else h
        return {'count': rng.choice([c for c in pow2 if c <= along // 2]), 'duty': rng.randrange(1, 1000),
                'direction': direction, 'variation': var}
    cx = rng.choice([c for c in pow2 if c <= w // 4 and (pattern != 'checker' or c >= 2)])
    cy = rng.choice([c for c in pow2 if c <= h // 4 and (pattern not in ('checker', 'bricks') or c >= 2)])
    cw, ch = w // cx, h // cy
    gap = rng.randrange(0, (min(cw, ch) - 1) // 2 + 1)
    if pattern == 'checker':
        return {'count_x': cx, 'count_y': cy, 'variation': var}
    if pattern == 'tiles':
        bevel_max = max(0, (min(cw, ch) - gap - 1) // 2)
        return {'count_x': cx, 'count_y': cy, 'gap': gap, 'bevel': rng.randrange(0, bevel_max + 1), 'variation': var}
    if pattern == 'planks':
        return {'count_x': cx, 'count_y': cy, 'gap': gap, 'grain': rng.randrange(0, 1001), 'variation': var}
    return {'count_x': cx, 'count_y': cy, 'gap': gap, 'variation': var}


def clamped_normal(field, strength):
    """Deliberately wrong reference: Sobel with clamped (non-wrapping) borders."""
    h, w = len(field), len(field[0])

    def at(x, y):
        return field[min(h - 1, max(0, y))][min(w - 1, max(0, x))]

    out = ([], [], [])
    for y in range(h):
        rows = ([], [], [])
        for x in range(w):
            gx = (at(x + 1, y - 1) + 2 * at(x + 1, y) + at(x + 1, y + 1)
                  - at(x - 1, y - 1) - 2 * at(x - 1, y) - at(x - 1, y + 1))
            gy = (at(x - 1, y + 1) + 2 * at(x, y + 1) + at(x + 1, y + 1)
                  - at(x - 1, y - 1) - 2 * at(x, y - 1) - at(x + 1, y - 1))
            for c, n in enumerate(normalise(-gx * strength, gy * strength, 8 * 65535)):
                rows[c].append(n)
        for c in range(3):
            out[c].append(bytes(rows[c]))
    return out


def normalise(nx, ny, nz):
    length = math.isqrt(nx * nx + ny * ny + nz * nz)
    return [((n + length) * 255 + length) // (2 * length) for n in (nx, ny, nz)]


def reference_normal(field, x, y, strength):
    """Independent per-pixel Sobel with modular indexing, written from the definition."""
    h, w = len(field), len(field[0])

    def f(dx, dy):
        return field[(y + dy) % h][(x + dx) % w]

    gx = sum(wt * f(1, dy) for dy, wt in ((-1, 1), (0, 2), (1, 1))) - sum(wt * f(-1, dy)
                                                                           for dy, wt in ((-1, 1), (0, 2), (1, 1)))
    gy = sum(wt * f(dx, 1) for dx, wt in ((-1, 1), (0, 2), (1, 1))) - sum(wt * f(dx, -1)
                                                                           for dx, wt in ((-1, 1), (0, 2), (1, 1)))
    return tuple(normalise(-gx * strength, gy * strength, 8 * 65535))


if __name__ == '__main__':
    unittest.main()
