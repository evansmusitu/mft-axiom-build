"""Offline tests for the generator core, the megacity generator and asset-proposal.v2."""
import copy
import itertools
import json
import math
import random
import unittest

from musitu_studio.studio.asset_intelligence import generators, production_v2, stage
from musitu_studio.studio.asset_intelligence.generators import core, megacity
from musitu_studio.studio.asset_intelligence.library import AssetLibrary
from musitu_studio.studio.asset_intelligence.registry import LICENSE, sha
from musitu_studio.studio.msl_v2.compile_plan import compile_scene
from musitu_studio.studio.msl_v2.normalize import canonical
from generator_contract import GeneratorContract, Workspace

CITY = {'towers_per_side': 5, 'pitch_m': 30, 'tower_width_m': 14, 'floors_core': 60, 'floors_rim': 12,
        'landmark': True, 'streets': True}


class CoreTests(unittest.TestCase):
    def test_stream_is_deterministic_domain_separated_and_in_range(self):
        a = core.Stream(2099, 'inst', 'x', 1)
        b = core.Stream(2099, 'inst', 'x', 1)
        self.assertEqual([a.integer(0, 9) for _ in range(50)], [b.integer(0, 9) for _ in range(50)])
        differing = [core.Stream(2100, 'inst', 'x', 1), core.Stream(2099, 'other', 'x', 1), core.Stream(2099, 'inst', 'y', 1),
                     core.Stream(2099, 'inst', 'x', 2)]
        reference = [core.Stream(2099, 'inst', 'x', 1).integer(0, 10 ** 9) for _ in range(1)]
        for stream in differing:
            self.assertNotEqual([stream.integer(0, 10 ** 9)], reference)
        stream = core.Stream(1, 'i')
        counts = [0] * 7
        for _ in range(7000):
            value = stream.integer(-3, 3)
            self.assertTrue(-3 <= value <= 3)
            counts[value + 3] += 1
        self.assertTrue(all(800 < c < 1200 for c in counts), counts)
        self.assertEqual(sorted(core.Stream(5, 'i').shuffled(range(20))), list(range(20)))
        self.assertNotEqual(core.Stream(5, 'i').shuffled(range(20)), list(range(20)))
        for bad in ((3, 2), (1.5, 2), ('a', 'b')):
            with self.assertRaises(core.GeneratorRejected):
                core.Stream(1, 'i').integer(*bad)
        self.assertIn(core.Stream(9, 'i').choice('abc'), 'abc')
        self.assertTrue(core.Stream(9, 'i').chance(1, 1))

    def test_quaternion_table_is_stable_across_math_libraries(self):
        # Every table value must sit far from a rounding boundary of the 12-decimal grid,
        # so a last-bit difference in sin/cos cannot change the emitted number.
        for degrees in range(-360, 361, 5):
            half = math.radians(degrees) / 2
            for value in (math.sin(half), math.cos(half)):
                scaled = value * 1e12
                distance = abs(scaled - math.floor(scaled) - 0.5)
                self.assertGreater(distance, 1e-3, (degrees, value))
            q = core.quaternion('z', degrees)
            self.assertAlmostEqual(sum(v * v for v in q), 1.0, places=10)
        self.assertEqual(core.quaternion('x', 0), (0, 0, 0, 1))
        self.assertEqual(core.quaternion('z', 180)[2:], (1, 0))
        for bad in (('w', 90), ('x', 7), ('x', 45.0), ('z', 720)):
            with self.assertRaises(core.GeneratorRejected):
                core.quaternion(*bad)
        composed = core.multiply(core.quaternion('z', 90), core.quaternion('z', 90))
        self.assertAlmostEqual(composed[2], 1.0, places=9)

    def test_frame_bounds_match_brute_force_corners(self):
        rng = random.Random(11)
        for _ in range(60):
            rotation = core.multiply(core.quaternion(rng.choice('xyz'), rng.randrange(-36, 37) * 5),
                                     core.quaternion(rng.choice('xyz'), rng.randrange(-36, 37) * 5))
            scale = (rng.choice((0.5, 1, 2)), rng.choice((0.5, 1, 3)), rng.choice((1, 1.5)))
            translation = (rng.randrange(-50, 50), rng.randrange(-50, 50), rng.randrange(-50, 50))
            parent = core.Frame().child((3, -2, 1), core.quaternion('z', 30), (2, 2, 2))
            frame = parent.child(translation, rotation, scale)
            half = (rng.randrange(1, 9), rng.randrange(1, 9), rng.randrange(1, 9))
            lo, hi = frame.box(half)
            matrix = frame.matrix
            corners = [tuple(frame.origin[r] + sum(matrix[r][c] * sign[c] * half[c] for c in range(3)) for r in range(3))
                       for sign in itertools.product((-1, 1), repeat=3)]
            for axis in range(3):
                self.assertAlmostEqual(lo[axis], min(c[axis] for c in corners), places=9)
                self.assertAlmostEqual(hi[axis], max(c[axis] for c in corners), places=9)
        self.assertTrue(core.overlap(((0, 0, 0), (2, 2, 2)), ((1, 1, 1), (3, 3, 3))))
        self.assertFalse(core.overlap(((0, 0, 0), (2, 2, 2)), ((2, 0, 0), (3, 2, 2))))  # touching faces are fine

    def test_lattice_cover_is_exact_for_arbitrary_cell_sets(self):
        rng = random.Random(2099)
        for trial in range(300):
            cells = {(rng.randrange(8), rng.randrange(8)) for _ in range(rng.randrange(1, 40))}
            max_stride = rng.choice((1, 2, 3, 128))
            prototype, grids = core.lattice_cover(cells, max_stride)
            covered = [prototype]
            for i0, j0, count_i, count_j, stride_i, stride_j in grids:
                self.assertTrue(1 <= stride_i <= max_stride and 1 <= stride_j <= max_stride)
                covered += [(i0 + a * stride_i, j0 + b * stride_j) for a in range(count_i) for b in range(count_j)]
            self.assertEqual(len(covered), len(set(covered)), trial)   # no coincident copies
            self.assertEqual(set(covered), cells, trial)
        full = [(i, j) for i in range(6) for j in range(6)]
        self.assertLessEqual(len(core.lattice_cover(full)[1]), 2)
        self.assertEqual(core.lattice_cover([(4, 4)]), ((4, 4), []))
        self.assertEqual(core.lattice_cover(full), core.lattice_cover(list(reversed(full))))
        for bad in ([], [(0.5, 1)], [('a', 'b')]):
            with self.assertRaises(core.GeneratorRejected):
                core.lattice_cover(bad)

    def test_lengths_scales_and_closed_parameters(self):
        self.assertEqual((core.metres(1500), core.metres(2000), core.metres(1)), (1.5, 2, 0.001))
        self.assertIs(type(core.metres(2000)), int)
        self.assertEqual(core.tall(60_000), (60_000, 1))
        self.assertEqual(core.tall(420_000), (84_000, 5))
        # Changed 2026-12-04 with the rounding fix: the built length never exceeds the requested one (it was rounded up).
        self.assertEqual(core.tall(100_001), (50_000, 2))
        self.assertTrue(all(core.tall(n)[0] * core.tall(n)[1] <= n for n in (100_001, 199_999, 236_000, 999_999)))
        with self.assertRaises(core.GeneratorRejected):
            core.tall(1_000_001)
        spec = {'n': ('int', 1, 5), 'mode': ('enum', ('a', 'b')), 'flag': ('bool',)}
        self.assertEqual(core.closed_params({'n': 3, 'mode': 'a', 'flag': False}, spec)['n'], 3)
        for bad in ({'n': 6, 'mode': 'a', 'flag': False}, {'n': True, 'mode': 'a', 'flag': False},
                    {'n': 3.0, 'mode': 'a', 'flag': False}, {'n': 3, 'mode': 'c', 'flag': False},
                    {'n': 3, 'mode': 'a', 'flag': 1}, {'n': 3, 'mode': 'a'}, {'n': 3, 'mode': 'a', 'flag': True, 'x': 1}):
            with self.subTest(bad=bad), self.assertRaises(core.GeneratorRejected):
                core.closed_params(bad, spec)
        self.assertEqual(core.json_schema(spec)['properties']['n'], {'type': 'integer', 'minimum': 1, 'maximum': 5})

    def test_builder_enforces_msl_shaped_inputs(self):
        def builder(**kw):
            args = dict(instance_id='b', seed=1, lod='detail', materials={'m': 'M_m'}, origin_mm=(0, 0, 0))
            args.update(kw)
            return core.Builder(**args)

        for kw in ({'lod': 'ultra'}, {'seed': -1}, {'seed': 2 ** 32}, {'yaw_quarter_turns': 4}, {'scale_permille': 0},
                   {'scale_permille': 10001}, {'origin_mm': (0.5, 0, 0)}, {'origin_mm': (2_000_000, 0, 0)}):
            with self.subTest(kw=kw), self.assertRaises(core.GeneratorRejected):
                builder(**kw)
        b = builder()
        b.box('a', (1000, 1000, 1000), (0, 0, 500), 'm')
        calls = [lambda: b.box('a', (1000, 1000, 1000), (0, 0, 0), 'm'),              # duplicate role
                 lambda: b.box('c', (1000, 1000, 0), (0, 0, 0), 'm'),                 # zero dimension
                 lambda: b.box('c', (1000, 1000, 200_000), (0, 0, 0), 'm'),           # above the MSL dimension cap
                 lambda: b.box('c', (1000, 1000, 1000), (0, 0, 0), 'unknown'),        # unknown material role
                 lambda: b.box('c', (1000, 1000, 1000), (0, 0, 0), 'm', parent='a'),  # parent must be a group
                 lambda: b.box('c', (1000, 1000, 1000), (0, 0, 0), 'm', scale=(0, 1, 1)),
                 lambda: b.box('c', (1000, 1000, 1000), (0, 0, 0), 'm', cls='ghost'),
                 lambda: b.torus('c', 1000, 1000, (0, 0, 0), 'm'),                    # minor must be below major
                 lambda: b.grid('g', 'root', 2, 2, (1000, 1000), (0, 0, 0)),          # prototype must be geometry
                 lambda: b.grid('g', 'a', 0, 2, (1000, 1000), (0, 0, 0)),
                 lambda: b.grid('g', 'a', 2, 2, (200_000, 1000), (0, 0, 0)),          # spacing above the MSL cap
                 lambda: b.plane('p', (1000, 1000, 1000), (0, 0, 0), 'm')]
        for call in calls:
            with self.assertRaises(core.GeneratorRejected):
                call()
        self.assertEqual(b.cost, {'nodes': 2, 'instances': 1, 'triangles': 12, 'unique_meshes': 1})
        b.grid('g', 'a', 3, 2, (2000, 2000), (2000, 0, 500))
        self.assertEqual(b.cost, {'nodes': 3, 'instances': 7, 'triangles': 84, 'unique_meshes': 1})
        self.assertEqual(len(b.solid_boxes()), 7)
        self.assertEqual(production_v2.solid_overlaps(b), [])


class MegacityContract(GeneratorContract, unittest.TestCase):
    OP = 'megacity_district.v1'
    PRESENTATION_SCALE = 50
    CASES = [CITY,
             {**CITY, 'towers_per_side': 3, 'landmark': False, 'streets': False},
             {**CITY, 'towers_per_side': 7},
             {**CITY, 'towers_per_side': 7, 'pitch_m': 60, 'tower_width_m': 40, 'floors_core': 100, 'floors_rim': 60},
             {**CITY, 'pitch_m': 20, 'tower_width_m': 8, 'floors_core': 20, 'floors_rim': 4},
             {**CITY, 'pitch_m': 55, 'tower_width_m': 30}]
    BAD = [{**CITY, 'towers_per_side': 4}, {**CITY, 'towers_per_side': 9}, {**CITY, 'tower_width_m': 26},
           {**CITY, 'floors_rim': 61}, {**CITY, 'floors_core': 10, 'floors_rim': 12}, {**CITY, 'pitch_m': 19}, {**CITY, 'floors_core': 101},
           {**CITY, 'landmark': 'yes'}, {**CITY, 'pitch_m': 30.0}, {**CITY, 'floors_core': True}]

    def test_ring_structure_heights_and_counts(self):
        build, stats = self.ws.dry(CITY)
        self.assertEqual(stats, {'towers': 24, 'rings': 2})
        tops = {}
        for part in build.parts:
            if part['role'].endswith('/shaft') and part['role'].startswith('ring:'):
                tops[part['role']] = part['bounds_m'][1][2]
        inner = max(v for k, v in tops.items() if k.startswith('ring:1:'))
        outer = max(v for k, v in tops.items() if k.startswith('ring:2:'))
        self.assertGreater(inner, outer)
        landmark = next(p for p in build.parts if p['role'] == 'landmark/shaft')['bounds_m'][1][2]
        self.assertGreater(landmark, inner)
        no_landmark, stats = self.ws.dry({**CITY, 'landmark': False})
        self.assertEqual(stats['towers'], 25)
        self.assertFalse(any(p['role'].startswith('landmark') for p in no_landmark.parts))

    def test_halo_clears_every_inner_tower_and_streets_are_complete(self):
        for params in self.CASES:
            build, _ = self.ws.dry(params)
            halo = next((p for p in build.parts if p['role'] == 'landmark/halo'), None)
            if halo is not None:
                for role, box in build.solid_boxes():
                    if role.startswith('ring:'):
                        self.assertFalse(core.overlap(halo['bounds_m'], box), (params, role))
            if params['streets']:
                lines = next(n for n in build.nodes if n['id'] == core.ident('unit', 'street:x/copies'))
                self.assertEqual(lines['count_x'] * lines['count_y'], params['towers_per_side'])

    def test_wide_pitch_uses_one_class_per_ring_within_grid_spacing_cap(self):
        build, _ = self.ws.dry({**CITY, 'towers_per_side': 7, 'pitch_m': 60, 'tower_width_m': 40})
        for node in build.nodes:
            if node['op'] == 'grid_instances.v1':
                self.assertTrue(all(s <= 100 for s in node['spacing_m']))
        self.assertFalse(any(':1/shaft' in p['role'] for p in build.parts))


class ProposalV2Tests(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace('megacity_district.v1')
        self.addCleanup(self.ws.close)
        self.base = self.ws.base(CITY, scale=50)

    def compile(self, **overrides):
        return self.ws.compile(overrides.pop('params', CITY), base=overrides.pop('base', self.base),
                               occupied=overrides.pop('occupied', ()), **{'scale_permille': 50, **overrides})

    def test_review_is_a_reproducible_non_executable_draft(self):
        a = self.compile()
        self.assertEqual(a, self.compile())
        self.assertEqual(a['asset_ids'], [self.ws.generator] + [self.ws.materials[r] for r in megacity.ROLES])
        self.assertEqual(a['placement']['layer'], 'structure')
        self.assertEqual(a['placement']['rect_mm'], [-3750, -3750, 3750, 3750])
        self.assertEqual(a['budget'], {'nodes': 62, 'instances': 126, 'triangles': 99996})
        self.assertEqual(a['request_sha256'], sha(self.ws.request(self.base, CITY, scale_permille=50)))
        scene = json.loads(a['scene_bytes'])
        # One MSL material per material asset, named after the asset, never after the instance.
        self.assertEqual({m['id'] for m in scene['materials']} - {'stage_softbox_light', 'stage_floor_matte'},
                         {'M_' + self.ws.materials[r][:40] for r in megacity.ROLES})

    def test_request_shape_and_staleness(self):
        cases = [dict(schema='musitu.studio.asset-proposal.v1'), dict(base_revision_digest='0' * 64), dict(instance_id='9bad'),
                 dict(instance_id='x' * 49), dict(seed=-1), dict(seed=1.5), dict(lod='ultra'), dict(yaw_quarter_turns=4),
                 dict(scale_permille=0), dict(scale_permille=20000), dict(origin_mm=[0, 0]), dict(origin_mm=[0.5, 0, 0]),
                 dict(origin_mm=[2_000_000, 0, 0]), dict(generator_asset='xyz'), dict(generator_asset='0' * 64),
                 dict(materials={}), dict(materials={**self.ws.materials, 'extra': self.ws.materials['light']}),
                 dict(materials={**self.ws.materials, 'light': 'nope'}), dict(materials=[]), dict(params=[])]
        for override in cases:
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.compile(**override)
        fields = json.loads(self.ws.request(self.base, CITY, scale_permille=50))
        for extra in ({'tenant': 'tenant_b'}, {'device': 'GPU'}, {'provider': 'paid'}, {'python': 'import os'},
                      {'output_path': '/etc/passwd'}, {'max_cost_cents': 0}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                production_v2.compile_request_v2(self.ws.library, canonical({**fields, **extra}), base_scene=self.base,
                                                 expected_base_revision=sha(self.base))
        missing = dict(fields)
        missing.pop('scale_permille')
        with self.assertRaises(ValueError):
            production_v2.compile_request_v2(self.ws.library, canonical(missing), base_scene=self.base,
                                             expected_base_revision=sha(self.base))
        for raw in (b'{"schema":1,"schema":2}', b' ' * 70000, b'{"n":NaN}', b'[]'):
            with self.assertRaises(ValueError):
                production_v2.compile_request_v2(self.ws.library, raw, base_scene=self.base, expected_base_revision=sha(self.base))
        request = self.ws.request(self.base, CITY, scale_permille=50)
        for base, digest in ((self.base + b' ', sha(self.base)), (self.base, '0' * 64), (self.base, 'short')):
            with self.assertRaises(ValueError):
                production_v2.compile_request_v2(self.ws.library, request, base_scene=base, expected_base_revision=digest)

    def test_only_qualified_unrevoked_tenant_assets_resolve(self):
        opaque = self.ws.library.add('material', b'opaque bytes', source='external', license_id='CC0-1.0',
                                     license_evidence=b'claim', tags=[], dependencies=[])['asset_id']
        with self.assertRaises(ValueError):
            self.compile(materials={**self.ws.materials, 'light': opaque})
        with self.assertRaises(ValueError):
            self.compile(materials={**self.ws.materials, 'light': self.ws.generator})   # wrong kind
        with self.assertRaises(ValueError):
            self.compile(generator_asset=self.ws.materials['light'])                    # wrong kind
        legacy = self.ws.library.add('generator', canonical({'op': 'city_rows.v1', 'version': '1.0.0'}), source='synthetic fixture',
                                     license_id=LICENSE, license_evidence=b'fixture only', tags=[], dependencies=[],
                                     synthetic=True)['asset_id']
        with self.assertRaises(ValueError):
            self.compile(generator_asset=legacy)                                        # v1 recipes stay on the v1 path
        other = Workspace('megacity_district.v1', tenant='tenant_b')
        self.addCleanup(other.close)
        with self.assertRaises(ValueError):
            production_v2.compile_request_v2(other.library, self.ws.request(self.base, CITY, scale_permille=50),
                                             base_scene=self.base, expected_base_revision=sha(self.base))
        self.ws.library.revoke(self.ws.materials['accent'], reason='withdrawn', curator_authorized=True)
        with self.assertRaises(ValueError):
            self.compile()

    def test_base_registry_cannot_drive_the_v2_path(self):
        from musitu_studio.studio.asset_intelligence.registry import Registry
        base_registry = Registry(self.ws.library._db.execute('PRAGMA database_list').fetchone()[2], 'tenant_a')
        try:
            with self.assertRaises(ValueError):
                production_v2.compile_request_v2(base_registry, self.ws.request(self.base, CITY, scale_permille=50),
                                                 base_scene=self.base, expected_base_revision=sha(self.base))
        finally:
            base_registry.close()

    def test_second_instance_shares_materials_and_respects_occupancy_and_budget(self):
        small = {**CITY, 'towers_per_side': 3, 'streets': False}
        first = self.compile(params=small, instance_id='north', origin_mm=[0, 6000, 0], lod='proxy')
        occupied = [{'instance_id': 'north', 'layer': 'structure', 'rect_mm': first['placement']['rect_mm']}]
        base2 = first['scene_bytes']
        second = production_v2.compile_request_v2(
            self.ws.library, self.ws.request(base2, small, instance_id='south', origin_mm=[0, -6000, 0], lod='proxy', scale_permille=50),
            base_scene=base2, expected_base_revision=sha(base2), occupied=occupied)
        materials = json.loads(second['scene_bytes'])['materials']
        self.assertEqual(len(materials), len(json.loads(base2)['materials']))        # deduplicated by asset identity
        self.assertEqual(second['budget']['nodes'], first['budget']['nodes'] - first['cost']['nodes'])
        for origin in ([0, 6000, 0], [0, 3000, 0], [4000, 9000, 0]):
            with self.subTest(origin=origin), self.assertRaises(ValueError) as caught:
                production_v2.compile_request_v2(
                    self.ws.library, self.ws.request(base2, small, instance_id='clash', origin_mm=origin, lod='proxy', scale_permille=50),
                    base_scene=base2, expected_base_revision=sha(base2), occupied=occupied)
            self.assertEqual(str(caught.exception), 'placement collision')
        # A different layer may share ground area; the same instance id may not be placed twice.
        aerial = [{'instance_id': 'north', 'layer': 'air', 'rect_mm': first['placement']['rect_mm']}]
        with self.assertRaises(ValueError) as caught:
            production_v2.compile_request_v2(
                self.ws.library, self.ws.request(base2, small, instance_id='north', origin_mm=[0, 6000, 0], lod='proxy', scale_permille=50),
                base_scene=base2, expected_base_revision=sha(base2), occupied=aerial)
        self.assertEqual(str(caught.exception), 'instance already present')
        for bad in ([{'instance_id': 'x'}], [{'instance_id': 'x', 'layer': 'sky', 'rect_mm': [0, 0, 1, 1]}],
                    [{'instance_id': 'x', 'layer': 'air', 'rect_mm': [0, 0, 0, 1]}], 'occupied', [None]):
            with self.assertRaises(ValueError):
                production_v2.compile_request_v2(self.ws.library, self.ws.request(base2, small, instance_id='z', scale_permille=50),
                                                 base_scene=base2, expected_base_revision=sha(base2), occupied=bad)

    def test_budget_is_derived_from_msl_limits_minus_the_base(self):
        scene = self.base
        placed = 0
        with self.assertRaises(ValueError) as caught:
            for index in range(12):
                review = production_v2.compile_request_v2(
                    self.ws.library, self.ws.request(scene, CITY, instance_id='d%d' % index, origin_mm=[index * 9000, 0, 0], scale_permille=50),
                    base_scene=scene, expected_base_revision=sha(scene))
                scene = review['scene_bytes']
                placed += 1
        self.assertEqual(str(caught.exception), 'generator: GENERATOR_BUDGET_EXCEEDED')
        self.assertEqual(placed, 1)
        self.assertLessEqual(compile_scene(scene)['estimate']['source_nodes'], 64)

    def test_generator_recipe_is_a_real_typed_recipe(self):
        library = self.ws.library
        self.assertEqual(library.status(self.ws.generator), 'OFFLINE_RECIPE_QUALIFIED')
        self.assertEqual(library.resolve_recipe(self.ws.generator, kind='generator'),
                         {'op': 'megacity_district.v1', 'version': '2.0.0'})
        for bad in ({'op': 'exec.v1', 'version': '2.0.0'}, {'op': 'megacity_district.v1', 'version': '9.9.9'},
                    {'op': 'megacity_district.v1', 'version': '2.0.0', 'python': 'x'}, {'op': 'megacity_district.v1'}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                library.add_recipe('generator', bad, tags=[], dependencies=[], curator_authorized=True)
        capabilities = generators.capabilities()
        self.assertFalse(capabilities['execution_authorized'])
        self.assertEqual(set(capabilities['emits']), {'group.v1', 'box.v1', 'cylinder.v1', 'sphere.v1', 'plane.v1',
                                                      'torus.v1', 'grid_instances.v1'})


class StageTests(unittest.TestCase):
    BOUNDS = ((-5.0, -5.0, 0.0), (5.0, 5.0, 12.0))

    def test_stage_is_a_valid_deterministic_scene_that_frames_the_subject(self):
        raw = stage.build('unit_stage', 2099, self.BOUNDS)
        self.assertEqual(raw, stage.build('unit_stage', 2099, self.BOUNDS))
        plan = compile_scene(raw)
        self.assertEqual(plan['estimate']['instances'], 2)
        scene = json.loads(raw)
        camera = scene['cameras'][0]
        self.assertEqual(camera['target_m'], [0, 0, 6])
        # Every corner of the bounds projects inside the 320x200 frame.
        eye, target = camera['location_m'], camera['target_m']
        forward = [t - e for t, e in zip(target, eye)]
        norm = math.sqrt(sum(v * v for v in forward))
        forward = [v / norm for v in forward]
        right = [forward[1], -forward[0], 0.0]
        rn = math.sqrt(sum(v * v for v in right))
        right = [v / rn for v in right]
        up = [right[1] * forward[2] - right[2] * forward[1], right[2] * forward[0] - right[0] * forward[2],
              right[0] * forward[1] - right[1] * forward[0]]
        tan_h = 18 / camera['lens_mm']
        tan_v = tan_h / 1.6
        for corner in itertools.product(*zip(*self.BOUNDS)):
            rel = [c - e for c, e in zip(corner, eye)]
            depth = sum(a * b for a, b in zip(rel, forward))
            self.assertGreater(depth, 0)
            self.assertLessEqual(abs(sum(a * b for a, b in zip(rel, right))) / depth, tan_h * 1.001)
            self.assertLessEqual(abs(sum(a * b for a, b in zip(rel, up))) / depth, tan_v * 1.001)

    def test_views_floor_and_limits(self):
        for view in stage.VIEWS:
            compile_scene(stage.build('unit_stage', 1, self.BOUNDS, view=view))
        no_floor = json.loads(stage.build('unit_stage', 1, self.BOUNDS, floor=False))
        self.assertEqual([n['id'] for n in no_floor['nodes']], ['stage_softbox'])
        self.assertEqual(json.loads(stage.build('unit_stage', 1, self.BOUNDS, key_light=False))['lights'], [])
        for kw in ({'view': 'selfie'}, {'lens_mm': 5}, {'softbox_strength': 0}, {'softbox_strength': 11}, {'fps': 0}, {'end_tick': 25}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                stage.build('unit_stage', 1, self.BOUNDS, **kw)
        for bounds in (((0, 0, 0), (0, 1, 1)), ((-900, -900, 0), (900, 900, 900))):
            with self.assertRaises(ValueError):
                stage.build('unit_stage', 1, bounds)
        for bad_id in ('9x', 'has space', ''):
            with self.assertRaises(ValueError):
                stage.build(bad_id, 1, self.BOUNDS)


if __name__ == '__main__':
    unittest.main()
