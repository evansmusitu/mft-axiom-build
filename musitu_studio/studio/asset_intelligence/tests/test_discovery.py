"""Offline tests for explainable, tenant-safe discovery and dependency resolution."""
import copy
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from musitu_studio.studio.asset_intelligence import benchmark_suite, discovery, generators, materials
from musitu_studio.studio.asset_intelligence.discovery import DiscoveryRejected, explain, rank, resolve_dependencies
from musitu_studio.studio.asset_intelligence.generators.core import LODS, Builder
from musitu_studio.studio.asset_intelligence.library import AssetLibrary
from musitu_studio.studio.asset_intelligence.registry import LICENSE, Registry
from musitu_studio.studio.msl_v2.normalize import canonical, digest

FIXTURE = {'base_color': [0.3, 0.35, 0.4], 'metallic': 0.2, 'roughness': 0.5,
           'emission_color': [0, 0, 0], 'emission_strength': 0}
GENERATOR_OPS = sorted(generators.GENERATORS)


def gen_tag(op):
    return op.replace('.', '-')


def add_material(lib, roughness, tags, dependencies=()):
    data = dict(FIXTURE, roughness=roughness)
    return lib.add('material', canonical(data), source='synthetic fixture', license_id=LICENSE,
                   license_evidence=b'fixture only', tags=list(tags), dependencies=list(dependencies), synthetic=True)['asset_id']


def chain_material(lib, index, dependency=None):
    recipe = {'schema': materials.RECIPE_SCHEMA, 'class': 'concrete', 'fallback': 'none', 'color_srgb8': [index, index, index]}
    return lib.add_recipe('material', recipe, tags=['chain'], dependencies=[] if dependency is None else [dependency],
                          curator_authorized=True)['asset_id']


def populate(lib, extras=True):
    """Several generator recipes, the material starter pack, fixture materials, a legacy generator and a quarantined model."""
    ids = {'generators': {}, 'pack': [], 'fixtures': []}
    for op in GENERATOR_OPS:
        ids['generators'][op] = lib.add_recipe('generator', generators.recipe(op), tags=['fixture', gen_tag(op)],
                                               dependencies=[], curator_authorized=True)['asset_id']
    for tags, recipe in materials.standard_library():
        ids['pack'].append(lib.add_recipe('material', recipe, tags=tags, dependencies=[], curator_authorized=True)['asset_id'])
    if extras:
        for index, tags in enumerate((['fixture', 'steel'], ['fixture', 'concrete'], ['fixture', 'steel', 'shiny'])):
            ids['fixtures'].append(add_material(lib, round(0.31 + 0.01 * index, 2), tags))
        ids['legacy_generator'] = lib.add('generator', canonical({'op': 'city_rows.v1', 'version': '1.0.0'}),
                                          source='synthetic fixture', license_id=LICENSE, license_evidence=b'fixture only',
                                          tags=['fixture', 'legacy'], dependencies=[], synthetic=True)['asset_id']
        ids['model'] = lib.add('model', b'opaque model bytes', source='external claim', license_id='CC0-1.0',
                               license_evidence=b'curator claim only', tags=['fixture', 'steel'], dependencies=[])['asset_id']
        ids['quarantined_generator'] = lib.add('generator', b'opaque generator bytes', source='external claim',
                                               license_id='CC0-1.0', license_evidence=b'claim', tags=['fixture'],
                                               dependencies=[])['asset_id']
    return ids


def forge(lib, base_id, **changes):
    """Insert a content-addressed record derived from an existing one (a trusted-curator tamper simulation)."""
    record = lib.get(base_id)
    record.pop('asset_id')
    record.update(changes)
    key = digest(record)
    record['asset_id'] = key
    lib._db.execute('INSERT OR REPLACE INTO aip_asset VALUES(?,?,?)', (lib._tenant, key, canonical(record)))
    return key


def tenant_ids(lib):
    return {row[0] for row in lib._db.execute('SELECT id FROM aip_asset WHERE tenant=?', (lib._tenant,))}


def walk(value):
    """Every scalar inside a nested structure."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from walk(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from walk(v)
    else:
        yield value


class Case(unittest.TestCase):
    def make(self, tenant='tenant_a', extras=True, path=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        lib = AssetLibrary(path or Path(tmp.name) / 'library.db', tenant)
        self.addCleanup(lib.close)
        return lib, populate(lib, extras), tmp


class SharedCase(Case):
    """One read-only library for the ranking tests (building it dominates the run time)."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.lib = AssetLibrary(Path(cls._tmp.name) / 'library.db', 'tenant_a')
        cls.ids = populate(cls.lib)

    @classmethod
    def tearDownClass(cls):
        cls.lib.close()
        cls._tmp.cleanup()

    def excluded(self, result):
        return {e['asset_id']: e['code'] for e in result['excluded']}


class QueryValidation(SharedCase):
    def rejected(self, query, code):
        with self.assertRaises(DiscoveryRejected) as caught:
            rank(self.lib, query)
        self.assertEqual(caught.exception.code, code, query)
        self.assertIsInstance(caught.exception, ValueError)
        with self.assertRaises(DiscoveryRejected) as again:
            discovery.validate_query(query)
        self.assertEqual(again.exception.code, code)

    def test_shape_and_keys(self):
        for bad in (None, [], 'generator', 1, ('kind', 'generator'), b'{}'):
            self.rejected(bad, 'QUERY_NOT_OBJECT')
        self.rejected({}, 'QUERY_MISSING_KEY')
        self.rejected({'kind': 'material', 'python': 'import os'}, 'QUERY_UNKNOWN_KEY')
        self.rejected({'kind': 'material', 1: 'x'}, 'QUERY_UNKNOWN_KEY')
        self.rejected({'kind': 'material', 'Tags': []}, 'QUERY_UNKNOWN_KEY')

    def test_kind(self):
        for bad in (None, 1, 'texture', 'Generator', 'hdri', '', ['material'], True):
            self.rejected({'kind': bad}, 'QUERY_KIND')

    def test_tags(self):
        for bad in ('steel', None, ('steel',), {'steel': 1}, [1], [None], ['Steel'], ['two words'], ['9lives'], ['a' * 49],
                    ['steel', 'steel'], [''], ['t%d' % i for i in range(9)], [['steel']]):
            self.rejected({'kind': 'material', 'tags': bad}, 'QUERY_TAGS')
        self.assertEqual(len(rank(self.lib, {'kind': 'material', 'tags': ['t%d' % i for i in range(8)]})['candidates']), 0)
        self.assertEqual(rank(self.lib, {'kind': 'material', 'tags': []})['query']['tags'], [])

    def test_limit(self):
        for bad in (0, 51, -1, True, 1.0, '5', None, [5], 10 ** 9):
            self.rejected({'kind': 'material', 'limit': bad}, 'QUERY_LIMIT')
        self.assertEqual(len(rank(self.lib, {'kind': 'material', 'limit': 1})['candidates']), 1)
        full = rank(self.lib, {'kind': 'material', 'limit': 50})
        self.assertEqual(len(full['candidates']), min(50, full['matched_total']))
        self.assertEqual(rank(self.lib, {'kind': 'material'})['query']['limit'], 10)

    def test_generator_field(self):
        for bad in (1, None, 'Megacity', 'megacity_district', 'megacity_district.v1 ', '../x.v1', ['megacity_district.v1']):
            self.rejected({'kind': 'generator', 'generator': bad}, 'QUERY_GENERATOR')
        self.rejected({'kind': 'generator', 'generator': 'unreviewed_thing.v1'}, 'QUERY_GENERATOR_UNKNOWN')
        self.rejected({'kind': 'material', 'generator': GENERATOR_OPS[0]}, 'QUERY_FIELD_KIND')
        self.rejected({'kind': 'model', 'capabilities': {'lod': 'proxy'}}, 'QUERY_FIELD_KIND')
        self.rejected({'kind': 'material', 'budget': {'max_nodes': 5}}, 'QUERY_FIELD_KIND')

    def test_capabilities(self):
        for bad in (None, [], 'lod', {}, {'lod': 'ultra'}, {'lod': None}, {'layer': 'Structure'}, {'layer': 3},
                    {'material_roles': []}, {'material_roles': 'floor'}, {'material_roles': ['floor', 'floor']},
                    {'material_roles': ['Floor']}, {'material_roles': ['r%d' % i for i in range(9)]},
                    {'nodes': 3}, {'lod': 'proxy', 'extra': 1}):
            self.rejected({'kind': 'generator', 'capabilities': bad}, 'QUERY_CAPABILITIES')

    def test_budget(self):
        for bad in (None, [], 5, {}, {'lod': 'proxy'}, {'max_nodes': 0}, {'max_nodes': -3}, {'max_nodes': True},
                    {'max_nodes': 1.5}, {'max_nodes': '5'}, {'max_triangles': 10 ** 8}, {'max_nodes': 5, 'lod': 'ultra'},
                    {'max_nodes': 5, 'lod': None}, {'max_nodes': 5, 'max_meshes': 5}, {'max_instances': None}):
            self.rejected({'kind': 'generator', 'budget': bad}, 'QUERY_BUDGET')
        self.assertEqual(discovery.validate_query({'kind': 'generator', 'budget': {'max_nodes': 5}})['budget'],
                         {'max_nodes': 5, 'lod': 'detail'})

    def test_license(self):
        for bad in (None, [], 'commercial', {}, {'commercial_use': 1}, {'commercial_use': 'true'}, {'commercial_use': None},
                    {'license_id': 5}, {'license_id': ''}, {'license_id': 'has space'}, {'license_id': 'x' * 129},
                    {'commercial_use': True, 'attribution': 'ok'}):
            self.rejected({'kind': 'material', 'license': bad}, 'QUERY_LICENSE')

    def test_library_argument(self):
        for bad in (None, 'tenant_a', object(), {}):
            with self.assertRaises(DiscoveryRejected) as caught:
                rank(bad, {'kind': 'material'})
            self.assertEqual(caught.exception.code, 'LIBRARY_TYPE')
        base = Registry(Path(self._tmp.name) / 'library.db', 'tenant_a')
        self.addCleanup(base.close)
        with self.assertRaises(DiscoveryRejected):
            rank(base, {'kind': 'material'})
        with self.assertRaises(DiscoveryRejected) as caught:
            explain({'schema': 'other'})
        self.assertEqual(caught.exception.code, 'EXPLAIN_RESULT')

    def test_query_is_not_mutated_and_normalised_digest_is_order_free(self):
        query = {'tags': ['steel', 'concrete'], 'kind': 'material', 'license': {'license_id': LICENSE}}
        before = copy.deepcopy(query)
        a = rank(self.lib, query)
        self.assertEqual(query, before)
        b = rank(self.lib, {'kind': 'material', 'license': {'license_id': LICENSE}, 'tags': ['concrete', 'steel'], 'limit': 10})
        self.assertEqual(a['query_digest'], b['query_digest'])
        self.assertEqual(canonical(a), canonical(b))


class Ranking(SharedCase):
    def test_envelope_and_governance(self):
        result = rank(self.lib, {'kind': 'generator', 'tags': ['fixture']})
        self.assertEqual(result['schema'], 'musitu.studio.discovery.v1')
        self.assertIs(result['advisory'], True)
        self.assertIs(result['execution_authorized'], False)
        self.assertIs(result['commercial_approved'], False)
        self.assertEqual(result['tenant'], 'tenant_a')
        self.assertEqual(result['query_digest'], digest(result['query']))
        self.assertEqual(result['considered'], len(tenant_ids(self.lib)))
        self.assertEqual(len(result['candidates']) + len(result['excluded']) + (result['matched_total'] - len(result['candidates'])),
                         result['considered'])
        for value in walk(result):
            self.assertIsNot(type(value), float)
        canonical(result)

    def test_generators_rank_by_score_then_id(self):
        result = rank(self.lib, {'kind': 'generator', 'tags': ['fixture'], 'limit': 50})
        by_asset = {c['asset_id']: c for c in result['candidates']}
        for op, asset in self.ids['generators'].items():
            self.assertEqual(by_asset[asset]['generator'], op)
            self.assertEqual(by_asset[asset]['status'], 'OFFLINE_RECIPE_QUALIFIED')
        self.assertIn(self.ids['legacy_generator'], by_asset)
        self.assertEqual(by_asset[self.ids['legacy_generator']]['status'], 'OFFLINE_FIXTURE_ONLY')
        self.assertEqual(by_asset[self.ids['legacy_generator']]['score'], 100 + 20)
        keys = [(-c['score'], c['asset_id']) for c in result['candidates']]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(self.excluded(result)[self.ids['quarantined_generator']], 'QUARANTINED')

    def test_components_are_named_integers_with_fixed_reasons(self):
        result = rank(self.lib, {'kind': 'generator', 'tags': ['fixture', gen_tag(GENERATOR_OPS[0])],
                                 'generator': GENERATOR_OPS[0], 'capabilities': {'lod': 'proxy'},
                                 'budget': {'max_triangles': 100000, 'max_instances': 1000, 'max_nodes': 1000},
                                 'license': {'license_id': LICENSE}})
        top = result['candidates'][0]
        self.assertEqual(top['asset_id'], self.ids['generators'][GENERATOR_OPS[0]])
        names = [c['name'] for c in top['components']]
        self.assertEqual(names, ['TAG_OVERLAP', 'GENERATOR_MATCH', 'CAPABILITY_MATCH', 'QUALIFICATION_STATUS',
                                 'RESOURCE_HEADROOM', 'LICENSE_FIT'])
        points = {c['name']: c['points'] for c in top['components']}
        self.assertEqual((points['TAG_OVERLAP'], points['GENERATOR_MATCH'], points['CAPABILITY_MATCH'],
                          points['QUALIFICATION_STATUS'], points['LICENSE_FIT']), (200, 200, 50, 30, 40))
        self.assertTrue(0 < points['RESOURCE_HEADROOM'] <= 100)
        self.assertEqual(top['score'], sum(points.values()))
        for component in top['components']:
            self.assertEqual(set(component), {'name', 'points', 'reason'})
            self.assertIs(type(component['points']), int)
            self.assertTrue(component['reason'] and component['reason'].isascii())
        self.assertIs(type(top['score']), int)
        # reasons come from a closed table: identical across assets for the same state
        reasons = {c['name']: c['reason'] for c in top['components']}
        other = rank(self.lib, {'kind': 'generator', 'tags': ['fixture', gen_tag(GENERATOR_OPS[1])],
                                'generator': GENERATOR_OPS[1], 'capabilities': {'lod': 'proxy'},
                                'budget': {'max_triangles': 100000, 'max_instances': 1000, 'max_nodes': 1000},
                                'license': {'license_id': LICENSE}})['candidates'][0]
        self.assertEqual({c['name']: c['reason'] for c in other['components']}, reasons)

    def test_materials_pack_fixtures_and_model_kind(self):
        result = rank(self.lib, {'kind': 'material', 'tags': ['steel'], 'limit': 50})
        got = {c['asset_id']: c for c in result['candidates']}
        self.assertTrue(set(self.ids['fixtures'][0:1] + self.ids['fixtures'][2:3]) <= set(got))
        steel = [self.ids['pack'][i] for i, (tags, _) in enumerate(materials.standard_library()) if 'steel' in tags]
        self.assertTrue(set(steel) <= set(got))
        self.assertNotIn(self.ids['fixtures'][1], got)  # concrete fixture has no steel tag
        self.assertEqual(self.excluded(result)[self.ids['fixtures'][1]], 'NO_TAG_MATCH')
        self.assertEqual(self.excluded(result)[self.ids['model']], 'KIND_MISMATCH')
        for candidate in got.values():
            self.assertIsNone(candidate['generator'])
            self.assertEqual(dict((c['name'], c['reason']) for c in candidate['components'])['RESOURCE_HEADROOM'],
                             'resource budgets apply to generators only')
        # more matching tags rank higher
        two = rank(self.lib, {'kind': 'material', 'tags': ['steel', 'shiny']})['candidates']
        self.assertEqual(two[0]['asset_id'], self.ids['fixtures'][2])
        # a model query lists the quarantined model, never as a candidate
        models = rank(self.lib, {'kind': 'model', 'tags': ['steel']})
        self.assertEqual(models['candidates'], [])
        self.assertEqual(self.excluded(models)[self.ids['model']], 'QUARANTINED')

    def test_exact_generator_query(self):
        for op in GENERATOR_OPS:
            result = rank(self.lib, {'kind': 'generator', 'generator': op})
            self.assertEqual([c['asset_id'] for c in result['candidates']], [self.ids['generators'][op]], op)
            self.assertEqual(dict((c['name'], c['points']) for c in result['candidates'][0]['components'])['GENERATOR_MATCH'], 200)
            others = {e['asset_id']: e['code'] for e in result['excluded']}
            self.assertEqual(others[self.ids['legacy_generator']], 'GENERATOR_MISMATCH')
            for other_op, asset in self.ids['generators'].items():
                if other_op != op:
                    self.assertEqual(others[asset], 'GENERATOR_MISMATCH')
        legacy = rank(self.lib, {'kind': 'generator', 'generator': 'city_rows.v1'})
        self.assertEqual([c['asset_id'] for c in legacy['candidates']], [self.ids['legacy_generator']])

    def test_every_exclusion_has_one_stable_code_and_detail(self):
        result = rank(self.lib, {'kind': 'generator', 'tags': ['fixture'], 'generator': GENERATOR_OPS[0]})
        self.assertEqual({e['asset_id'] for e in result['excluded']} | {c['asset_id'] for c in result['candidates']},
                         tenant_ids(self.lib))
        for entry in result['excluded']:
            self.assertEqual(set(entry), {'asset_id', 'kind', 'status', 'code', 'detail', 'via'})
            self.assertIn(entry['code'], discovery._EXCLUSION_DETAILS)
        self.assertEqual(sum(result['excluded_counts'].values()), len(result['excluded']))
        self.assertEqual([e['asset_id'] for e in result['excluded']], sorted(e['asset_id'] for e in result['excluded']))

    def test_capability_filters_match_the_published_table(self):
        published = generators.capabilities()['generators']
        by_layer = {}
        for op, entry in published.items():
            by_layer.setdefault(entry['layer'], set()).add(op)
        for layer, ops in by_layer.items():
            result = rank(self.lib, {'kind': 'generator', 'capabilities': {'layer': layer}, 'limit': 50})
            got = {c['generator'] for c in result['candidates']}
            self.assertEqual(got, ops, layer)
            codes = set(self.excluded(result).values())
            self.assertIn('MISSING_CAPABILITY', codes if set(published) - ops else codes | {'MISSING_CAPABILITY'})
        role = 'foliage_alt'
        expected = {op for op, entry in published.items() if role in entry['material_roles']}
        result = rank(self.lib, {'kind': 'generator', 'capabilities': {'material_roles': [role]}, 'limit': 50})
        self.assertEqual({c['generator'] for c in result['candidates']}, expected)
        self.assertTrue(expected)
        # every requested item counts and all must be met
        both = rank(self.lib, {'kind': 'generator', 'limit': 50,
                               'capabilities': {'lod': 'detail', 'layer': published[GENERATOR_OPS[0]]['layer'],
                                                'material_roles': list(published[GENERATOR_OPS[0]]['material_roles'][:2])}})
        top = [c for c in both['candidates'] if c['generator'] == GENERATOR_OPS[0]][0]
        self.assertEqual(dict((c['name'], c['points']) for c in top['components'])['CAPABILITY_MATCH'], 50 * 4)
        none = rank(self.lib, {'kind': 'generator', 'capabilities': {'material_roles': ['no_such_role']}})
        self.assertEqual(none['candidates'], [])
        self.assertEqual(self.excluded(none)[self.ids['generators'][GENERATOR_OPS[0]]], 'MISSING_CAPABILITY')
        # a legacy fixture generator publishes no capabilities, so it cannot satisfy a capability requirement
        any_lod = rank(self.lib, {'kind': 'generator', 'capabilities': {'lod': 'proxy'}, 'limit': 50})
        self.assertEqual(self.excluded(any_lod)[self.ids['legacy_generator']], 'MISSING_CAPABILITY')
        self.assertEqual(any_lod['matched_total'], len(GENERATOR_OPS))

    def independent_cost(self, op, lod):
        spec = next(s for s in benchmark_suite.SCENARIOS.values() if s[1] == op and s[2] is not None)
        module = generators.GENERATORS[op]
        build = Builder(instance_id='discovery', seed=spec[5], lod=lod, materials={r: 'M_' + r for r in module.ROLES}, origin_mm=(0, 0, 0))
        module.generate(build, module.check(copy.deepcopy(spec[2])))
        return build.cost

    def test_resource_numbers_are_measured_and_budget_is_exact(self):
        measurable = [op for op in GENERATOR_OPS if discovery.measure(op, 'detail') is not None]
        self.assertTrue(measurable)
        for op in measurable:
            for lod in LODS:
                cost = self.independent_cost(op, lod)
                measured = discovery.measure(op, lod)
                self.assertEqual((measured['nodes'], measured['instances'], measured['triangles']),
                                 (cost['nodes'], cost['instances'], cost['triangles']), (op, lod))
                for key, field in discovery.BUDGET_KEYS.items():
                    limit = max(1, cost[field])
                    exact = rank(self.lib, {'kind': 'generator', 'generator': op, 'budget': {key: limit, 'lod': lod}})
                    self.assertEqual(len(exact['candidates']), 1, (op, lod, key))
                    self.assertEqual(exact['candidates'][0]['measured']['lod'], lod)
                    headroom = dict((c['name'], c['points']) for c in exact['candidates'][0]['components'])['RESOURCE_HEADROOM']
                    self.assertEqual(headroom, 0)
                    if cost[field] > 1:
                        tight = rank(self.lib, {'kind': 'generator', 'generator': op, 'budget': {key: cost[field] - 1, 'lod': lod}})
                        self.assertEqual(tight['candidates'], [], (op, lod, key))
                        self.assertEqual(self.excluded(tight)[self.ids['generators'][op]], 'OVER_BUDGET')

    def test_lod_budget_changes_the_answer(self):
        op = 'megacity_district.v1'
        proxy = self.independent_cost(op, 'proxy')['triangles']
        detail = self.independent_cost(op, 'detail')['triangles']
        self.assertLess(proxy, detail)
        limit = {'kind': 'generator', 'generator': op}
        self.assertEqual(len(rank(self.lib, dict(limit, budget={'max_triangles': proxy, 'lod': 'proxy'}))['candidates']), 1)
        self.assertEqual(len(rank(self.lib, dict(limit, budget={'max_triangles': proxy, 'lod': 'detail'}))['candidates']), 0)
        self.assertEqual(len(rank(self.lib, dict(limit, budget={'max_triangles': proxy}))['candidates']), 0)  # default lod
        # more headroom ranks higher
        roomy = rank(self.lib, {'kind': 'generator', 'budget': {'max_triangles': 100000}, 'limit': 50})['candidates']
        headrooms = [dict((c['name'], c['points']) for c in x['components'])['RESOURCE_HEADROOM'] for x in roomy
                     if x['measured'] is not None]
        self.assertTrue(all(0 <= h <= 100 for h in headrooms))
        self.assertGreater(len(set(headrooms)), 1)

    def test_generator_without_default_parameters_is_stated_not_guessed(self):
        with mock.patch.dict(discovery._MEASURE_CACHE, {}, clear=True), \
                mock.patch.object(discovery, '_default_params', lambda op, module: (None, None, None)):
            plain = rank(self.lib, {'kind': 'generator', 'tags': ['fixture']})
            for candidate in plain['candidates']:
                resource = [c for c in candidate['components'] if c['name'] == 'RESOURCE_HEADROOM'][0]
                if candidate['generator'] in generators.GENERATORS:
                    self.assertEqual(resource['points'], 0)
                    self.assertEqual(resource['reason'], 'no usable default parameters, resource use unmeasured')
                    self.assertIsNone(candidate['measured'])
            self.assertIn('note RESOURCE_HEADROOM: no usable default', explain(plain))
            budgeted = rank(self.lib, {'kind': 'generator', 'budget': {'max_nodes': 1000}})
            self.assertEqual(budgeted['candidates'], [])
            codes = set(self.excluded(budgeted)[a] for a in self.ids['generators'].values())
            self.assertEqual(codes, {'BUDGET_UNVERIFIABLE'})
        # restored afterwards
        self.assertIsNotNone(discovery.measure('megacity_district.v1', 'detail'))

    def test_a_broken_benchmark_module_does_not_break_discovery(self):
        with mock.patch.dict(discovery._MEASURE_CACHE, {}, clear=True), \
                mock.patch.object(benchmark_suite, 'SCENARIOS', None):
            self.assertIsNone(discovery.measure('megacity_district.v1', 'detail'))
            self.assertTrue(rank(self.lib, {'kind': 'generator'})['candidates'])

    def test_licence_awareness_uses_recorded_licence(self):
        for kind in ('generator', 'material', 'model'):
            result = rank(self.lib, {'kind': kind, 'license': {'commercial_use': True}, 'limit': 50})
            self.assertEqual(result['candidates'], [], kind)
            same = [e for e in result['excluded'] if e['kind'] == kind]
            self.assertTrue(same)
            for entry in same:
                self.assertIn(entry['code'], ('LICENSE_MISMATCH', 'QUARANTINED'))
        everything = rank(self.lib, {'kind': 'material', 'license': {'commercial_use': True}})
        self.assertEqual({e['code'] for e in everything['excluded'] if e['kind'] == 'material'}, {'LICENSE_MISMATCH'})
        for asset in self.ids['fixtures'] + self.ids['pack']:
            record = self.lib.get(asset)
            self.assertEqual(record['license_id'], LICENSE)
            self.assertIs(record['commercial_approved'], False)
        # not requiring commercial use is the same as no requirement
        free = rank(self.lib, {'kind': 'material', 'license': {'commercial_use': False}, 'limit': 50})
        base = rank(self.lib, {'kind': 'material', 'limit': 50})
        self.assertEqual([c['asset_id'] for c in free['candidates']], [c['asset_id'] for c in base['candidates']])
        # an exact licence id is matched against the recorded one
        exact = rank(self.lib, {'kind': 'material', 'license': {'license_id': LICENSE}, 'limit': 50})
        self.assertEqual(exact['matched_total'], len(self.ids['fixtures']) + len(self.ids['pack']))
        self.assertTrue(all(dict((c['name'], c['points']) for c in x['components'])['LICENSE_FIT'] == 40
                            for x in exact['candidates']))
        other = rank(self.lib, {'kind': 'material', 'license': {'license_id': 'CC0-1.0'}})
        self.assertEqual(other['candidates'], [])
        # an unqualified asset claiming CC0 is not rescued by a matching licence query
        claimed = rank(self.lib, {'kind': 'model', 'license': {'license_id': 'CC0-1.0'}})
        self.assertEqual(claimed['candidates'], [])
        self.assertEqual(self.excluded(claimed)[self.ids['model']], 'QUARANTINED')

    def test_no_licence_state_can_satisfy_commercial_use(self):
        record = {'license_id': 'CC0-1.0', 'commercial_approved': True}
        for status in discovery.OFFLINE_STATUSES:
            self.assertFalse(discovery._license_satisfied(record, status, {'commercial_use': True}))
        for rec in ({'license_id': LICENSE, 'commercial_approved': True}, {'license_id': 'CC0-1.0', 'commercial_approved': False}):
            self.assertFalse(discovery._license_satisfied(rec, 'OTHER', {'commercial_use': True}))
        self.assertIsNone(discovery._license_satisfied(record, 'OTHER', {}))

    def test_determinism_and_explain(self):
        queries = [{'kind': 'generator', 'tags': ['fixture']}, {'kind': 'material', 'tags': ['steel', 'weathered']},
                   {'kind': 'generator', 'budget': {'max_triangles': 5000, 'lod': 'proxy'}},
                   {'kind': 'material', 'license': {'commercial_use': True}}]
        for query in queries:
            first = rank(self.lib, query)
            second = rank(self.lib, copy.deepcopy(query))
            self.assertEqual(canonical(first), canonical(second))
            text = explain(first)
            self.assertEqual(text, explain(second))
            lines = text.split('\n')
            self.assertEqual(len(lines), 1 + len(first['candidates']) + 1 + sum(
                1 for c in first['candidates'] for comp in c['components'] if comp['reason'].startswith('no usable')))
            self.assertTrue(lines[0].startswith('discovery tenant=tenant_a query=' + first['query_digest'][:12]))
            for index, candidate in enumerate(first['candidates'], 1):
                self.assertTrue(lines[index].startswith('%d. %s' % (index, candidate['asset_id'][:12])))
                self.assertIn('score=%d' % candidate['score'], lines[index])
                for component in candidate['components']:
                    if component['points']:
                        self.assertIn('%s%+d' % (component['name'], component['points']), lines[index])
            self.assertTrue(lines[-1].startswith('excluded: '))
        # an identical library built elsewhere yields byte-identical results (content addressing)
        twin, _, _ = self.make()
        for query in queries:
            self.assertEqual(canonical(rank(twin, query)), canonical(rank(self.lib, query)))

    def test_limit_truncates_after_ranking(self):
        full = rank(self.lib, {'kind': 'material', 'tags': ['steel'], 'limit': 50})
        short = rank(self.lib, {'kind': 'material', 'tags': ['steel'], 'limit': 2})
        self.assertEqual([c['asset_id'] for c in short['candidates']], [c['asset_id'] for c in full['candidates'][:2]])
        self.assertEqual(short['matched_total'], full['matched_total'])
        self.assertEqual(short['excluded'], full['excluded'])


class ExclusionReasons(Case):
    def reasons(self, lib, query):
        result = rank(lib, query)
        return result, {e['asset_id']: e for e in result['excluded']}

    def test_revoked_quarantined_and_kind(self):
        lib, ids, _ = self.make()
        victim = ids['fixtures'][0]
        revoked_generator = ids['generators'][GENERATOR_OPS[0]]
        lib.revoke(victim, reason='test revocation', curator_authorized=True)
        lib.revoke(revoked_generator, reason='test revocation', curator_authorized=True)
        result, ex = self.reasons(lib, {'kind': 'material', 'tags': ['steel']})
        self.assertEqual(ex[victim]['code'], 'REVOKED')
        self.assertEqual(ex[victim]['status'], 'REVOKED')
        self.assertEqual(ex[ids['model']]['code'], 'KIND_MISMATCH')
        self.assertEqual(ex[revoked_generator]['code'], 'KIND_MISMATCH')  # kind is checked before status
        _, ex = self.reasons(lib, {'kind': 'generator'})
        self.assertEqual(ex[revoked_generator]['code'], 'REVOKED')
        self.assertEqual(ex[ids['quarantined_generator']]['code'], 'QUARANTINED')
        self.assertEqual(ex[ids['quarantined_generator']]['status'], 'QUARANTINED')

    def test_revocation_takes_effect_immediately_and_for_dependents(self):
        lib, ids, tmp = self.make(extras=False)
        base = chain_material(lib, 10)
        user = chain_material(lib, 11, base)
        top = chain_material(lib, 12, user)
        query = {'kind': 'material', 'tags': ['chain']}
        before = rank(lib, query)
        self.assertEqual({c['asset_id'] for c in before['candidates']}, {base, user, top})
        other = AssetLibrary(Path(tmp.name) / 'library.db', 'tenant_a')  # a second handle of the same tenant
        self.addCleanup(other.close)
        lib.revoke(base, reason='license withdrawn', curator_authorized=True)
        for handle in (lib, other):
            after = rank(handle, query)
            ex = {e['asset_id']: e for e in after['excluded']}
            self.assertEqual(after['candidates'], [])
            self.assertEqual(ex[base]['code'], 'REVOKED')
            self.assertEqual((ex[user]['code'], ex[user]['via']), ('DEPENDENCY_REVOKED', base))
            self.assertEqual((ex[top]['code'], ex[top]['via']), ('DEPENDENCY_REVOKED', base))
        self.assertEqual(before['matched_total'] - 3, rank(lib, query)['matched_total'])

    def test_tampered_records_and_blobs(self):
        lib, ids, _ = self.make(extras=False)
        record_id = ids['pack'][0]
        row = lib._db.execute('SELECT record FROM aip_asset WHERE tenant=? AND id=?', (lib._tenant, record_id)).fetchone()[0]
        lib._db.execute('UPDATE aip_asset SET record=? WHERE tenant=? AND id=?', (row.replace(b'"tags"', b'"tagz"'), lib._tenant, record_id))
        result, ex = self.reasons(lib, {'kind': 'material'})
        self.assertEqual(ex[record_id]['code'], 'INTEGRITY_FAILURE')
        self.assertEqual((ex[record_id]['kind'], ex[record_id]['status']), (None, None))
        # a corrupted payload blob is caught by the independent re-validation
        target = ids['pack'][1]
        digest_ = lib.get(target)['content_sha256']
        lib._db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?', (b'{"tampered":1}', lib._tenant, digest_))
        result, ex = self.reasons(lib, {'kind': 'material'})
        self.assertEqual(ex[target]['code'], 'UNRESOLVABLE')

    def test_dependency_problems(self):
        lib, ids, _ = self.make()
        fixture = ids['fixtures'][0]
        missing = forge(lib, fixture, dependencies=['ab' * 32], tags=['depcase'])
        quarantined = forge(lib, fixture, dependencies=[ids['model']], tags=['depcase'])
        revoked_dep = add_material(lib, 0.9, ['depcase'])
        depends_on_revoked = forge(lib, fixture, dependencies=[revoked_dep], tags=['depcase'])
        lib.revoke(revoked_dep, reason='withdrawn', curator_authorized=True)
        chain = [chain_material(lib, 20)]
        for index in range(21, 30):
            chain.append(chain_material(lib, index, chain[-1]))
        _, ex = self.reasons(lib, {'kind': 'material', 'tags': ['depcase', 'chain']})
        self.assertEqual((ex[missing]['code'], ex[missing]['via']), ('DEPENDENCY_MISSING', 'ab' * 32))
        self.assertEqual((ex[quarantined]['code'], ex[quarantined]['via']), ('DEPENDENCY_QUARANTINED', ids['model']))
        self.assertEqual((ex[depends_on_revoked]['code'], ex[depends_on_revoked]['via']), ('DEPENDENCY_REVOKED', revoked_dep))
        self.assertEqual(ex[chain[-1]]['code'], 'DEPENDENCY_INVALID')  # ten assets deep: beyond the default depth bound
        self.assertNotIn(chain[0], ex)

    def test_filter_reasons_and_precedence(self):
        lib, ids, _ = self.make()
        result, ex = self.reasons(lib, {'kind': 'generator', 'tags': ['legacy'], 'generator': 'city_rows.v1',
                                        'license': {'commercial_use': True}})
        self.assertEqual({e['code'] for e in result['excluded'] if e['kind'] == 'generator'} - {'QUARANTINED'},
                         {'LICENSE_MISMATCH'})
        _, ex = self.reasons(lib, {'kind': 'generator', 'tags': ['legacy'], 'generator': 'city_rows.v1'})
        self.assertNotIn(ids['legacy_generator'], ex)
        self.assertEqual(ex[ids['generators'][GENERATOR_OPS[0]]]['code'], 'NO_TAG_MATCH')  # tags before generator name
        _, ex = self.reasons(lib, {'kind': 'generator', 'generator': 'city_rows.v1', 'capabilities': {'lod': 'detail'}})
        self.assertEqual(ex[ids['legacy_generator']]['code'], 'MISSING_CAPABILITY')
        self.assertEqual(ex[ids['generators'][GENERATOR_OPS[0]]]['code'], 'GENERATOR_MISMATCH')  # name before capability
        _, ex = self.reasons(lib, {'kind': 'generator', 'budget': {'max_nodes': 3}})
        self.assertEqual(ex[ids['legacy_generator']]['code'], 'BUDGET_UNVERIFIABLE')
        self.assertEqual({ex[ids['generators'][op]]['code'] for op in GENERATOR_OPS
                          if discovery.measure(op, 'detail') is not None}, {'OVER_BUDGET'})
        seen = set()
        for query in ({'kind': 'generator', 'budget': {'max_nodes': 3}}, {'kind': 'material', 'tags': ['nothing']},
                      {'kind': 'material', 'license': {'commercial_use': True}}, {'kind': 'model'}):
            seen |= {e['code'] for e in rank(lib, query)['excluded']}
        self.assertTrue({'OVER_BUDGET', 'BUDGET_UNVERIFIABLE', 'NO_TAG_MATCH', 'LICENSE_MISMATCH', 'QUARANTINED',
                         'KIND_MISMATCH'} <= seen)


class TenantIsolation(Case):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'shared.db'
        self.a = AssetLibrary(self.path, 'tenant_a')
        self.addCleanup(self.a.close)
        self.b = AssetLibrary(self.path, 'tenant_b')
        self.addCleanup(self.b.close)
        self.ids_a = populate(self.a, extras=False)
        # tenant_b: same content plus secrets that tenant_a must never see
        self.ids_b = populate(self.b, extras=False)
        self.secret = add_material(self.b, 0.77, ['b-only-tag', 'fixture'])
        self.secret_dep = chain_material(self.b, 90)
        self.secret_user = chain_material(self.b, 91, self.secret_dep)
        self.secret_model = self.b.add('model', b'tenant b secret model', source='b', license_id='CC0-1.0',
                                       license_evidence=b'claim', tags=['b-only-tag'], dependencies=[])['asset_id']
        self.b_ids = tenant_ids(self.b)
        self.a_ids = tenant_ids(self.a)

    def test_same_content_gets_distinct_ids_per_tenant(self):
        self.assertFalse(self.a_ids & self.b_ids)
        self.assertEqual(len(self.a_ids), len(populate_ids(self.ids_a)))

    def test_rank_never_leaks_across_tenants(self):
        queries = [{'kind': 'material', 'tags': ['b-only-tag']}, {'kind': 'material', 'tags': ['fixture']},
                   {'kind': 'model', 'tags': ['b-only-tag']}, {'kind': 'material', 'tags': ['chain'], 'limit': 50},
                   {'kind': 'generator'}, {'kind': 'material', 'license': {'commercial_use': True}},
                   {'kind': 'material', 'tags': ['steel', 'b-only-tag'], 'limit': 50}]
        for query in queries:
            result = rank(self.a, query)
            text = canonical(result).decode()
            self.assertEqual(result['tenant'], 'tenant_a')
            self.assertEqual(result['considered'], len(self.a_ids))
            seen = {c['asset_id'] for c in result['candidates']} | {e['asset_id'] for e in result['excluded']}
            self.assertTrue(seen <= self.a_ids, query)
            self.assertEqual(len(seen), result['considered'] - (result['matched_total'] - len(result['candidates'])))
            self.assertFalse(any(b in text for b in self.b_ids), query)
            body = canonical({k: v for k, v in result.items() if k not in ('query', 'query_digest')}).decode()
            self.assertNotIn('b-only-tag', body)  # the caller's own tag is echoed in 'query' only
            self.assertNotIn('tenant_b', text)
            mirrored = rank(self.b, query)
            self.assertEqual(mirrored['tenant'], 'tenant_b')
            self.assertFalse(any(a in canonical(mirrored).decode() for a in self.a_ids))
        only_b = rank(self.a, {'kind': 'material', 'tags': ['b-only-tag']})
        self.assertEqual(only_b['candidates'], [])
        self.assertEqual({e['code'] for e in only_b['excluded']}, {'NO_TAG_MATCH', 'KIND_MISMATCH'})
        self.assertEqual(rank(self.b, {'kind': 'material', 'tags': ['b-only-tag']})['candidates'][0]['asset_id'], self.secret)
        self.assertEqual(rank(self.b, {'kind': 'material'})['considered'], len(self.b_ids))
        self.assertNotEqual(len(self.a_ids), len(self.b_ids))

    def test_tenant_b_changes_do_not_move_tenant_a_results(self):
        query = {'kind': 'material', 'tags': ['fixture', 'chain'], 'limit': 50}
        before = canonical(rank(self.a, query))
        self.b.revoke(self.secret, reason='b only', curator_authorized=True)
        chain_material(self.b, 92)
        self.assertEqual(canonical(rank(self.a, query)), before)
        self.a.revoke(self.ids_a['pack'][0], reason='a only', curator_authorized=True)
        self.assertEqual(rank(self.b, {'kind': 'material', 'tags': ['b-only-tag']})['candidates'], [])  # b revoked its own
        self.assertIn(self.ids_b['pack'][0], {c['asset_id'] for c in rank(self.b, {'kind': 'material', 'limit': 50})['candidates']})

    def test_dependency_resolution_cannot_cross_tenants(self):
        foreign = resolve_dependencies(self.a, self.secret_user)
        ghost = resolve_dependencies(self.a, 'cd' * 32)
        self.assertFalse(foreign['ok'])
        self.assertEqual(foreign['order'], [])
        self.assertEqual([e['code'] for e in foreign['errors']], ['ASSET_NOT_FOUND'])
        self.assertEqual([e['code'] for e in ghost['errors']], ['ASSET_NOT_FOUND'])
        self.assertEqual(canonical(foreign).replace(self.secret_user.encode(), b'X'), canonical(ghost).replace(b'cd' * 32, b'X'))
        self.assertTrue(resolve_dependencies(self.b, self.secret_user)['ok'])

    def test_forged_cross_tenant_dependency_is_missing_and_reveals_nothing(self):
        mine = forge(self.a, self.ids_a['pack'][0], dependencies=[self.secret], tags=['forged'], status='OFFLINE_FIXTURE_ONLY')
        closure = resolve_dependencies(self.a, mine)
        self.assertEqual([(e['code'], e['asset_id'], e['via']) for e in closure['errors']],
                         [('DEPENDENCY_MISSING', self.secret, mine)])
        result = rank(self.a, {'kind': 'material', 'tags': ['forged']})
        entry = [e for e in result['excluded'] if e['asset_id'] == mine][0]
        self.assertEqual(entry['code'], 'DEPENDENCY_MISSING')
        text = canonical(result).decode()
        self.assertNotIn('b-only-tag', text)
        self.assertEqual(self.b.get(self.secret)['tags'], ['b-only-tag', 'fixture'])  # exists for b, only


def populate_ids(ids):
    out = list(ids['generators'].values()) + list(ids['pack'])
    return out


class Dependencies(Case):
    def test_single_chain_and_diamond_order(self):
        lib, ids, _ = self.make(extras=False)
        solo = resolve_dependencies(lib, ids['pack'][0])
        self.assertEqual((solo['ok'], solo['order'], solo['errors']), (True, [ids['pack'][0]], []))
        self.assertEqual(solo['schema'], 'musitu.studio.discovery-dependencies.v1')
        self.assertEqual(solo['tenant'], 'tenant_a')
        self.assertEqual(solo['assets'][0]['status'], 'OFFLINE_RECIPE_QUALIFIED')
        a = chain_material(lib, 40)
        b = chain_material(lib, 41, a)
        c = chain_material(lib, 42, b)
        self.assertEqual(resolve_dependencies(lib, c)['order'], [a, b, c])
        d = chain_material(lib, 43)
        left = chain_material(lib, 44, a)
        right = lib.add_recipe('material', {'schema': materials.RECIPE_SCHEMA, 'class': 'concrete', 'fallback': 'none',
                                            'color_srgb8': [45, 45, 45]}, tags=['chain'], dependencies=[a, d],
                               curator_authorized=True)['asset_id']
        top = lib.add_recipe('material', {'schema': materials.RECIPE_SCHEMA, 'class': 'concrete', 'fallback': 'none',
                                          'color_srgb8': [46, 46, 46]}, tags=['chain'], dependencies=[right, left, a],
                             curator_authorized=True)['asset_id']
        result = resolve_dependencies(lib, top)
        self.assertTrue(result['ok'])
        order = result['order']
        self.assertEqual(sorted(order), sorted({a, d, left, right, top}))
        self.assertEqual(len(order), 5)
        self.assertEqual(order[-1], top)
        for asset in order:
            for dep in lib.get(asset)['dependencies']:
                self.assertLess(order.index(dep), order.index(asset))
        self.assertEqual(canonical(result), canonical(resolve_dependencies(lib, top)))
        self.assertEqual([x['asset_id'] for x in result['assets']], order)
        # lowest id first among independent ready assets
        self.assertEqual(order[:2], sorted([a, d]))

    def test_missing_integrity_revoked_quarantined(self):
        lib, ids, _ = self.make()
        self.assertEqual([e['code'] for e in resolve_dependencies(lib, 'ef' * 32)['errors']], ['ASSET_NOT_FOUND'])
        fixture = ids['fixtures'][0]
        missing = forge(lib, fixture, dependencies=['ab' * 32], tags=['m'])
        got = resolve_dependencies(lib, missing)
        self.assertEqual((got['ok'], got['order']), (False, []))
        self.assertEqual(got['errors'], [{'code': 'DEPENDENCY_MISSING', 'asset_id': 'ab' * 32, 'via': missing}])
        quarantined = forge(lib, fixture, dependencies=[ids['model']], tags=['q'])
        self.assertEqual(resolve_dependencies(lib, quarantined)['errors'],
                         [{'code': 'DEPENDENCY_QUARANTINED', 'asset_id': ids['model'], 'via': quarantined}])
        self.assertEqual([e['code'] for e in resolve_dependencies(lib, ids['model'])['errors']], ['ASSET_QUARANTINED'])
        base = chain_material(lib, 50)
        user = chain_material(lib, 51, base)
        self.assertTrue(resolve_dependencies(lib, user)['ok'])
        lib.revoke(base, reason='withdrawn', curator_authorized=True)
        got = resolve_dependencies(lib, user)
        self.assertEqual(got['errors'], [{'code': 'DEPENDENCY_REVOKED', 'asset_id': base, 'via': user}])
        self.assertEqual([e['code'] for e in resolve_dependencies(lib, base)['errors']], ['ASSET_REVOKED'])
        # a tampered record is reported as an integrity failure, not as a missing asset
        row = lib._db.execute('SELECT record FROM aip_asset WHERE tenant=? AND id=?', (lib._tenant, ids['pack'][2])).fetchone()[0]
        lib._db.execute('UPDATE aip_asset SET record=? WHERE tenant=? AND id=?', (row.replace(b'"bytes"', b'"bytez"'), lib._tenant, ids['pack'][2]))
        self.assertEqual([e['code'] for e in resolve_dependencies(lib, ids['pack'][2])['errors']], ['RECORD_INTEGRITY'])
        over_tamper = forge(lib, fixture, dependencies=[ids['pack'][2]], tags=['t'])
        self.assertEqual([(e['code'], e['via']) for e in resolve_dependencies(lib, over_tamper)['errors']],
                         [('RECORD_INTEGRITY', over_tamper)])

    def test_depth_and_size_bounds(self):
        lib, _, _ = self.make(extras=False)
        chain = [chain_material(lib, 60)]
        for index in range(61, 71):
            chain.append(chain_material(lib, index, chain[-1]))
        top = chain[-1]  # ten dependency edges below the top
        got = resolve_dependencies(lib, top)
        self.assertEqual([e['code'] for e in got['errors']], ['DEPTH_EXCEEDED'])
        self.assertEqual(got['order'], [])
        self.assertTrue(resolve_dependencies(lib, top, max_depth=10)['ok'])
        self.assertEqual(resolve_dependencies(lib, top, max_depth=10)['order'], chain)
        self.assertEqual(resolve_dependencies(lib, top, max_depth=9)['errors'][0]['code'], 'DEPTH_EXCEEDED')
        self.assertEqual(resolve_dependencies(lib, top, max_depth=0)['errors'][0]['code'], 'DEPTH_EXCEEDED')
        self.assertTrue(resolve_dependencies(lib, chain[0], max_depth=0)['ok'])
        self.assertTrue(resolve_dependencies(lib, top, max_depth=10, max_assets=11)['ok'])
        got = resolve_dependencies(lib, top, max_depth=10, max_assets=10)
        self.assertEqual([e['code'] for e in got['errors']], ['SIZE_EXCEEDED'])
        self.assertEqual(got['order'], [])
        leaves = [chain_material(lib, 100 + i) for i in range(8)]
        fan = lib.add_recipe('material', {'schema': materials.RECIPE_SCHEMA, 'class': 'concrete', 'fallback': 'none',
                                          'color_srgb8': [200, 200, 200]}, tags=['fan'], dependencies=leaves, curator_authorized=True)['asset_id']
        self.assertEqual(len(resolve_dependencies(lib, fan)['order']), 9)
        self.assertEqual(resolve_dependencies(lib, fan, max_assets=8)['errors'][0]['code'], 'SIZE_EXCEEDED')
        self.assertEqual(resolve_dependencies(lib, fan, max_assets=9)['order'][-1], fan)
        self.assertEqual(resolve_dependencies(lib, fan)['order'][:8], sorted(leaves))

    def test_argument_validation(self):
        lib, ids, _ = self.make(extras=False)
        asset = ids['pack'][0]
        for bad in (None, 5, 'abc', 'A' * 64, b'a' * 64, asset.upper(), asset + '0', [asset]):
            with self.assertRaises(DiscoveryRejected) as caught:
                resolve_dependencies(lib, bad)
            self.assertEqual(caught.exception.code, 'ARGUMENT_ASSET_ID')
        for bad in (-1, 17, True, 1.0, None, '8'):
            with self.assertRaises(DiscoveryRejected) as caught:
                resolve_dependencies(lib, asset, max_depth=bad)
            self.assertEqual(caught.exception.code, 'ARGUMENT_MAX_DEPTH')
        for bad in (0, 257, True, 1.0, None):
            with self.assertRaises(DiscoveryRejected) as caught:
                resolve_dependencies(lib, asset, max_assets=bad)
            self.assertEqual(caught.exception.code, 'ARGUMENT_MAX_ASSETS')
        with self.assertRaises(DiscoveryRejected) as caught:
            resolve_dependencies(None, asset)
        self.assertEqual(caught.exception.code, 'LIBRARY_TYPE')

    def test_a_cycle_cannot_be_stored(self):
        lib, ids, _ = self.make(extras=False)
        a = chain_material(lib, 70)
        b = chain_material(lib, 71, a)
        # 1. a dependency must already exist: an asset cannot name itself or a later asset
        with self.assertRaises(ValueError):
            lib.add('material', canonical(dict(FIXTURE, roughness=0.11)), source='x', license_id=LICENSE,
                    license_evidence=b'x', tags=[], dependencies=['12' * 32], synthetic=True)
        # 2. the id is the digest of the record including its dependencies, so a rewritten edge breaks the record
        record = lib.get(a)
        record['dependencies'] = [b]
        lib._db.execute('UPDATE aip_asset SET record=? WHERE tenant=? AND id=?', (canonical(record), lib._tenant, a))
        with self.assertRaises(ValueError):
            lib.get(a)
        self.assertEqual([e['code'] for e in resolve_dependencies(lib, b)['errors']], ['RECORD_INTEGRITY'])
        self.assertEqual([c['asset_id'] for c in rank(lib, {'kind': 'material', 'tags': ['chain']})['candidates']], [])
        # 3. a self-referencing id would need a SHA-256 fixed point
        self.assertNotEqual(digest({**{k: v for k, v in record.items() if k != 'asset_id'}, 'dependencies': [a]}), a)

    def test_cycle_guard_on_a_hostile_library(self):
        class Cyclic(AssetLibrary):
            def __init__(self, path, tenant, graph):
                super().__init__(path, tenant)
                self.graph = graph

            def get(self, asset_id):
                if asset_id not in self.graph:
                    return super().get(asset_id)
                return {'asset_id': asset_id, 'kind': 'material', 'dependencies': self.graph[asset_id]}

            def status(self, asset_id):
                return 'OFFLINE_FIXTURE_ONLY'

        x, y, z = '01' * 32, '02' * 32, '03' * 32
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, graph, start in (('self', {x: [x]}, x), ('two', {x: [y], y: [x]}, x), ('three', {x: [y], y: [z], z: [x]}, x),
                                   ('tail', {x: [y], y: [z], z: [y]}, x)):
            lib = Cyclic(Path(tmp.name) / (name + '.db'), 'tenant_a', graph)
            self.addCleanup(lib.close)
            got = resolve_dependencies(lib, start)
            self.assertFalse(got['ok'], name)
            self.assertEqual(got['order'], [], name)
            self.assertEqual([e['code'] for e in got['errors']], ['DEPENDENCY_CYCLE'], name)
            self.assertEqual(canonical(got), canonical(resolve_dependencies(lib, start)))
        # a diamond is not a cycle
        diamond = Cyclic(Path(tmp.name) / 'diamond.db', 'tenant_a', {x: [y, z], y: [z], z: []})
        self.addCleanup(diamond.close)
        self.assertEqual(resolve_dependencies(diamond, x)['order'], [z, y, x])

    def test_order_is_independent_of_listing_order(self):
        class Shuffled(AssetLibrary):
            def __init__(self, path, tenant, graph, flip):
                super().__init__(path, tenant)
                self.graph, self.flip = graph, flip

            def get(self, asset_id):
                deps = list(self.graph[asset_id])
                return {'asset_id': asset_id, 'kind': 'material', 'dependencies': deps[::-1] if self.flip else deps}

            def status(self, asset_id):
                return 'OFFLINE_FIXTURE_ONLY'

        ids = ['%02x' % i * 32 for i in range(1, 7)]
        graph = {ids[5]: ids[:3], ids[0]: [ids[4]], ids[1]: [ids[4]], ids[2]: [], ids[3]: [ids[2]], ids[4]: []}
        graph[ids[5]] = [ids[0], ids[1], ids[3]]
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = []
        for flip in (False, True):
            lib = Shuffled(Path(tmp.name) / ('s%d.db' % flip), 'tenant_a', graph, flip)
            self.addCleanup(lib.close)
            out.append(resolve_dependencies(lib, ids[5])['order'])
        self.assertEqual(out[0], out[1])
        self.assertEqual(out[0][-1], ids[5])


JUNK = [None, True, False, 0, -1, 1, 7, 10 ** 12, 2 ** 70, 1.5, float('nan'), float('inf'), '', 'x', 'generator', 'material',
        'model', 'megacity_district.v1', 'Ünïcode', '\x00', 'a' * 300, b'bytes', (1, 2), {1, 2}, [], {}, [[]], [None], {'a': 1},
        {'max_nodes': 1}, {'lod': 'proxy'}, ['steel', 'steel'], object(), 'proxy', 'detail', 'structure']


def deep(n):
    value = []
    for _ in range(n):
        value = [value]
    return value


class Fuzz(SharedCase):
    SEED = 20261204

    def corpus(self):
        return [
            {'kind': 'generator', 'tags': ['fixture'], 'generator': 'megacity_district.v1',
             'capabilities': {'lod': 'detail', 'layer': 'structure', 'material_roles': ['structure', 'light']},
             'budget': {'max_triangles': 5000, 'max_instances': 200, 'max_nodes': 100, 'lod': 'proxy'},
             'license': {'commercial_use': False, 'license_id': LICENSE}, 'limit': 5},
            {'kind': 'material', 'tags': ['steel', 'weathered'], 'license': {'commercial_use': True}, 'limit': 50},
            {'kind': 'model'}, {'kind': 'generator', 'budget': {'max_nodes': 64}},
        ]

    def mutate(self, rng, query):
        query = copy.deepcopy(query)
        for _ in range(rng.randint(1, 4)):
            containers = [query] + [v for v in query.values() if type(v) is dict]
            target = rng.choice(containers)
            keys = list(target)
            op = rng.randrange(9)
            if op == 0 and keys:
                del target[rng.choice(keys)]
            elif op == 1:
                target[rng.choice(['extra', 'kind', 'tags', 'limit', 'budget', 'lod', 'max_nodes', 7, None, ('t',)])] = rng.choice(JUNK)
            elif op == 2 and keys:
                target[rng.choice(keys)] = rng.choice(JUNK)
            elif op == 3 and keys:
                key = rng.choice(keys)
                if type(target[key]) is list:
                    target[key] = target[key] + rng.sample(JUNK, 2)
            elif op == 4 and len(keys) > 1:
                a, b = rng.sample(keys, 2)
                target[a], target[b] = target[b], target[a]
            elif op == 5 and keys:
                key = rng.choice(keys)
                if type(target[key]) is int:
                    target[key] += rng.choice([-10 ** 9, -1, 0, 1, 2 ** 40])
            elif op == 6 and keys:
                target[rng.choice(keys)] = deep(rng.choice([1, 50, 3000]))
            elif op == 7 and keys:
                target[rng.choice(keys)] = {rng.choice(['a', 'lod', 1, None]): rng.choice(JUNK)}
            elif op == 8:
                query = rng.choice([query, rng.choice(JUNK), [query]])
                break
        return query

    def test_structural_mutation_only_raises_discovery_rejected(self):
        rng = random.Random(self.SEED)
        corpus = self.corpus()
        accepted = rejected = 0
        codes = set()
        for i in range(2500):
            query = self.mutate(rng, rng.choice(corpus))
            try:
                normalized = discovery.validate_query(query)
            except DiscoveryRejected as exc:
                rejected += 1
                codes.add(exc.code)
                self.assertTrue(exc.code.startswith('QUERY_'), (i, exc.code))
                continue
            accepted += 1
            self.assertEqual(discovery.validate_query(normalized), normalized)  # normalisation is idempotent
            canonical(normalized)
        self.assertGreater(accepted, 100)
        self.assertGreater(rejected, 1000)
        self.assertGreaterEqual(len(codes), 8)

    def test_mutated_queries_through_rank(self):
        rng = random.Random(self.SEED + 1)
        corpus = self.corpus()
        answered = 0
        for i in range(250):
            query = self.mutate(rng, rng.choice(corpus))
            try:
                result = rank(self.lib, query)
            except DiscoveryRejected:
                continue
            answered += 1
            canonical(result)
            explain(result)
            self.assertIs(result['advisory'], True)
            self.assertFalse(any(type(v) is float for v in walk(result)), i)
        self.assertGreater(answered, 20)

    def test_mutated_dependency_arguments(self):
        rng = random.Random(self.SEED + 2)
        asset = self.ids['pack'][0]
        for i in range(400):
            args = [rng.choice([asset, rng.choice(JUNK), asset[:-1], 'ab' * 32])]
            kwargs = {}
            if rng.random() < 0.7:
                kwargs['max_depth'] = rng.choice(JUNK + [3, 8, 16])
            if rng.random() < 0.7:
                kwargs['max_assets'] = rng.choice(JUNK + [1, 64, 256])
            try:
                result = resolve_dependencies(self.lib, *args, **kwargs)
            except DiscoveryRejected as exc:
                self.assertTrue(exc.code.startswith('ARGUMENT_'), exc.code)
                continue
            self.assertIn(result['ok'], (True, False))
            canonical(result)


if __name__ == '__main__':
    unittest.main()
