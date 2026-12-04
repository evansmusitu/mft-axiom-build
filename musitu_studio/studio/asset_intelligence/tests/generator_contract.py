"""Shared contract every reviewed generator must satisfy. Not a test module by itself.

Use as a mixin::

    class MegacityContract(GeneratorContract, unittest.TestCase):
        OP = 'megacity_district.v1'
        CASES = [...]          # valid parameter objects, including extremes
        BAD = [...]            # parameter objects that must be rejected

Everything is offline: a temporary tenant library, the stage and the canonical
MSL compiler. No renderer, network or provider.
"""
import copy
import tempfile
from pathlib import Path

from musitu_studio.studio.asset_intelligence import generators, production_v2, stage
from musitu_studio.studio.asset_intelligence.generators.core import LODS, Builder, GeneratorRejected, ident
from musitu_studio.studio.asset_intelligence.library import AssetLibrary
from musitu_studio.studio.asset_intelligence.registry import LICENSE, sha
from musitu_studio.studio.msl_v2.compile_plan import compile_scene
from musitu_studio.studio.msl_v2.normalize import canonical

FIXTURE_MATERIAL = {'base_color': [0.3, 0.35, 0.4], 'metallic': 0.2, 'roughness': 0.5,
                    'emission_color': [0, 0, 0], 'emission_strength': 0}


def fixture_material(index):
    """Distinct synthetic principled payloads so that roles map to distinct material assets."""
    data = dict(FIXTURE_MATERIAL)
    data['roughness'] = round(0.2 + 0.05 * index, 2)
    return data


class Workspace:
    """A temporary tenant library with one material asset per role and the generator recipe."""

    def __init__(self, op, tenant='tenant_a'):
        self.tmp = tempfile.TemporaryDirectory()
        self.module = generators.GENERATORS[op]
        self.library = AssetLibrary(Path(self.tmp.name) / 'library.db', tenant)
        self.materials = {}
        for index, role in enumerate(self.module.ROLES):
            self.materials[role] = self.library.add(
                'material', canonical(fixture_material(index)), source='synthetic fixture', license_id=LICENSE,
                license_evidence=b'fixture only', tags=[role.replace('_', '-')], dependencies=[], synthetic=True)['asset_id']
        self.generator = self.library.add_recipe('generator', generators.recipe(op), tags=['fixture'], dependencies=[],
                                                 curator_authorized=True)['asset_id']

    def close(self):
        self.library.close()
        self.tmp.cleanup()

    def dry(self, params, *, lod='detail', seed=2099, instance='unit', origin=(0, 0, 0), yaw=0, scale=1000, budget=None):
        build = Builder(instance_id=instance, seed=seed, lod=lod, materials={r: 'M_' + r for r in self.module.ROLES},
                        origin_mm=origin, yaw_quarter_turns=yaw, scale_permille=scale, budget=budget)
        stats = self.module.generate(build, self.module.check(copy.deepcopy(params)))
        return build, stats

    def base(self, params, *, lod='detail', seed=2099, scale=1000, scene_id='stage_unit'):
        build, _ = self.dry(params, lod=lod, seed=seed, scale=scale)
        return stage.build(scene_id, seed, build.bounds(), floor=getattr(self.module, 'STAGE_FLOOR', True))

    def request(self, base, params, **overrides):
        fields = dict(schema=production_v2.SCHEMA, base_revision_digest=sha(base), generator_asset=self.generator,
                      instance_id='unit', seed=2099, lod='detail', origin_mm=[0, 0, 0], yaw_quarter_turns=0,
                      scale_permille=1000, params=params, materials=dict(self.materials))
        fields.update(overrides)
        return canonical(fields)

    def compile(self, params, *, base=None, occupied=(), **overrides):
        if base is None:
            base = self.base(params, lod=overrides.get('lod', 'detail'), seed=overrides.get('seed', 2099),
                             scale=overrides.get('scale_permille', 1000))
        return production_v2.compile_request_v2(self.library, self.request(base, params, **overrides), base_scene=base,
                                                expected_base_revision=sha(base), occupied=occupied)


class GeneratorContract:
    OP = None
    CASES = ()
    BAD = ()
    SEEDED = True            # False for generators whose output does not depend on the seed
    LOD_ROLE_SUBSET = True   # lower LOD roles are a subset of higher LOD roles
    PRESENTATION_SCALE = 1000  # scale used when a real-size subject does not fit the camera range

    def setUp(self):
        self.ws = Workspace(self.OP)
        self.addCleanup(self.ws.close)
        self.module = self.ws.module

    def test_interface_is_closed_and_declared(self):
        self.assertEqual(self.module.OP, self.OP)
        self.assertIn(self.module.LAYER, production_v2.LAYERS)
        self.assertTrue(self.module.ROLES and len(set(self.module.ROLES)) == len(self.module.ROLES))
        self.assertTrue(all(rule[0] in ('int', 'enum', 'bool') for rule in self.module.PARAMS.values()))
        published = generators.capabilities()['generators'][self.OP]
        self.assertEqual(published['material_roles'], list(self.module.ROLES))
        self.assertFalse(published['params']['additionalProperties'])
        self.assertEqual(sorted(published['params']['required']), sorted(self.module.PARAMS))
        self.assertGreaterEqual(len(self.CASES), 2)

    def test_deterministic_and_seed_changes_content_not_identity(self):
        for params in self.CASES:
            a, _ = self.ws.dry(params)
            b, _ = self.ws.dry(params)
            self.assertEqual(a.nodes, b.nodes)
            self.assertEqual(a.cost, b.cost)
        if self.SEEDED:
            changed = False
            for params in self.CASES:
                a, _ = self.ws.dry(params, seed=2099)
                c, _ = self.ws.dry(params, seed=7)
                if a.nodes != c.nodes:
                    changed = True
                # Identity follows roles, never the seed: shared roles keep their ids.
                shared = {p['role'] for p in a.parts} & {p['role'] for p in c.parts}
                self.assertTrue(shared)
                ids_a = {p['role']: p['id'] for p in a.parts}
                ids_c = {p['role']: p['id'] for p in c.parts}
                self.assertTrue(all(ids_a[r] == ids_c[r] for r in shared))
            self.assertTrue(changed, 'a seeded generator must react to the seed for at least one case')

    def test_ids_are_role_hashes_and_placement_invariant(self):
        params = self.CASES[0]
        a, _ = self.ws.dry(params, instance='alpha')
        ids = [p['id'] for p in a.parts]
        self.assertEqual(len(set(ids)), len(ids))
        self.assertTrue(all(p['id'] == ident('alpha', p['role']) for p in a.parts))
        moved, _ = self.ws.dry(params, instance='alpha', origin=(5000, -3000, 1000), yaw=1, scale=500)
        self.assertEqual([p['id'] for p in moved.parts], ids)
        other, _ = self.ws.dry(params, instance='beta')
        self.assertFalse(set(ids) & {p['id'] for p in other.parts})

    def test_level_of_detail_reduces_cost(self):
        for params in self.CASES:
            costs = {}
            roles = {}
            for lod in LODS:
                build, _ = self.ws.dry(params, lod=lod)
                costs[lod] = build.cost
                roles[lod] = {p['role'] for p in build.parts}
            for key in ('nodes', 'instances', 'triangles'):
                self.assertLessEqual(costs['impostor'][key], costs['proxy'][key], (params, key))
                self.assertLessEqual(costs['proxy'][key], costs['detail'][key], (params, key))
            self.assertLess(costs['impostor']['instances'], costs['detail']['instances'], params)
            if self.LOD_ROLE_SUBSET:
                self.assertLessEqual(roles['proxy'], roles['detail'], params)

    def test_solid_parts_do_not_interpenetrate(self):
        for params in self.CASES:
            for lod in ('proxy', 'detail'):
                build, _ = self.ws.dry(params, lod=lod)
                self.assertEqual(production_v2.solid_overlaps(build), [], (params, lod))

    def test_solids_stay_inside_the_declared_footprint(self):
        for params in self.CASES:
            for yaw in range(4):
                for scale in (1000, 250):
                    build, _ = self.ws.dry(params, origin=(12000, -7000, 0), yaw=yaw, scale=scale)
                    rect = production_v2.footprint(self.module, params, [12000, -7000, 0], yaw, scale)
                    lo, hi = build.bounds(('solid',))
                    self.assertGreaterEqual(lo[0] * 1000, rect[0] - 1, (params, yaw, scale))
                    self.assertGreaterEqual(lo[1] * 1000, rect[1] - 1, (params, yaw, scale))
                    self.assertLessEqual(hi[0] * 1000, rect[2] + 1, (params, yaw, scale))
                    self.assertLessEqual(hi[1] * 1000, rect[3] + 1, (params, yaw, scale))

    def test_scale_and_origin_transform_bounds(self):
        params = self.CASES[0]
        full, _ = self.ws.dry(params)
        half, _ = self.ws.dry(params, scale=500)
        shifted, _ = self.ws.dry(params, origin=(10000, 20000, 3000))
        for axis in range(3):
            self.assertAlmostEqual(half.bounds()[1][axis], full.bounds()[1][axis] / 2, places=6)
            self.assertAlmostEqual(shifted.bounds()[0][axis], full.bounds()[0][axis] + (10, 20, 3)[axis], places=6)

    def test_compiles_through_the_canonical_msl_path(self):
        for params in self.CASES:
            for lod in LODS:
                review = self.ws.compile(params, lod=lod, scale_permille=self.PRESENTATION_SCALE)
                self.assertEqual(review['schema'], 'musitu.studio.asset-review.v2')
                self.assertEqual(review['generator'], self.OP)
                self.assertTrue(review['approval_required'])
                self.assertFalse(review['execution_authorized'])
                self.assertFalse(review['commercial_approved'])
                self.assertEqual(compile_scene(review['scene_bytes']), review['plan'])
                self.assertEqual(review['plan']['plan_sha256'], review['msl_review']['plan_sha256'])
                estimate = review['plan']['estimate']
                self.assertLessEqual(estimate['source_nodes'], 64)
                self.assertLessEqual(estimate['instances'], 128)
                self.assertLessEqual(estimate['triangles'], 100000)
                # The generator's own accounting equals what the MSL estimator adds.
                base = compile_scene(self.ws.base(params, lod=lod, scale=self.PRESENTATION_SCALE))['estimate']
                self.assertEqual(estimate['source_nodes'] - base['source_nodes'], review['cost']['nodes'])
                self.assertEqual(estimate['instances'] - base['instances'], review['cost']['instances'])
                self.assertEqual(estimate['triangles'] - base['triangles'], review['cost']['triangles'])
                self.assertEqual(estimate['unique_meshes'] - base['unique_meshes'], review['cost']['unique_meshes'])
                self.assertEqual({p['id'] for p in review['parts']},
                                 {n['id'] for n in review['plan']['operations']} - {'stage_softbox', 'stage_floor'})

    def test_invalid_parameters_are_rejected(self):
        self.assertTrue(self.BAD)
        for params in self.BAD:
            with self.subTest(params=params):
                with self.assertRaises(GeneratorRejected):
                    self.module.check(copy.deepcopy(params))
                base = self.ws.base(self.CASES[0], scale=self.PRESENTATION_SCALE)
                with self.assertRaises(ValueError):
                    self.ws.compile(params, base=base, scale_permille=self.PRESENTATION_SCALE)
        for extra in ({**self.CASES[0], 'python': 'import os'}, {k: v for k, v in list(self.CASES[0].items())[1:]}, [], None, 'x'):
            with self.subTest(shape=str(extra)[:40]), self.assertRaises(GeneratorRejected):
                self.module.check(extra)

    def test_budget_exhaustion_fails_closed(self):
        params = self.CASES[0]
        build, _ = self.ws.dry(params)
        for key in ('nodes', 'instances', 'triangles'):
            with self.subTest(budget=key), self.assertRaises(GeneratorRejected) as caught:
                self.ws.dry(params, budget={key: build.cost[key] - 1})
            self.assertEqual(caught.exception.code, 'GENERATOR_BUDGET_EXCEEDED')
        exact, _ = self.ws.dry(params, budget=dict(build.cost))
        self.assertEqual(exact.nodes, build.nodes)
