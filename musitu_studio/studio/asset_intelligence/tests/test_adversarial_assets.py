"""Adversarial (red-team) tests for the asset, world and production pipeline. Offline, standard library only.

Properties attacked: tenant isolation, stale/forged revisions and tampered rows, concurrency (real threads on
separate connections), budget exhaustion, poisoned input, revocation, determinism.

Every test builds its own temporary SQLite files. No provider, network, renderer or Blender is touched, and the
only randomness is a fixed-seed ``random.Random``. ``KnownDefects`` holds tests that currently FAIL because the
property really does not hold in the code under test; they are deliberately neither skipped nor weakened.
"""
import copy
import hashlib
import json
import os
import random
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from musitu_studio.studio.asset_intelligence import generators, pipeline, production, production_v2, stage, world_tiles, worlds
from musitu_studio.studio.asset_intelligence.generators.core import Builder, GeneratorRejected
from musitu_studio.studio.asset_intelligence.library import AssetLibrary
from musitu_studio.studio.asset_intelligence.registry import LICENSE, Registry, sha, valid_id
from musitu_studio.studio.asset_intelligence.tests.test_mesh_convert import TETRA_I, TETRA_P, build_glb
from musitu_studio.studio.msl_v2.compile_plan import compile_scene
from musitu_studio.studio.msl_v2.normalize import canonical, digest
from musitu_studio.studio.msl_v2.parse import parse_scene
from generator_contract import fixture_material

OP = 'character_mannequin.v1'
POSE = {'height_cm': 170, 'build': 'average', 'pose': 't_pose', 'mirror': False}
TILE = 10_000
HEX64 = re.compile(r'[0-9a-f]{64}')
TABLES = ('aip_asset', 'aip_blob', 'aip_world', 'aip_revision', 'aip_receipt', 'aip_revoked')
ROOT = Path(__file__).resolve().parents[4]
TESTS = Path(__file__).resolve().parent
SEED = 20261204


def centre(i, j=0):
    return (TILE * i + TILE // 2, TILE * j + TILE // 2, 0)


def snapshot(lib, tenant=None):
    """Every stored row of one tenant, for 'nothing was stored' assertions."""
    tenant = tenant or lib._tenant
    return {t: sorted(lib._db.execute('SELECT * FROM %s WHERE tenant=?' % t, (tenant,)).fetchall()) for t in TABLES}


def dump_digest(path):
    db = sqlite3.connect(str(path))
    try:
        blob = repr([(t, sorted(db.execute('SELECT * FROM %s' % t).fetchall())) for t in TABLES]).encode()
    finally:
        db.close()
    return hashlib.sha256(blob).hexdigest()


class Env:
    """One tenant on a (possibly shared) database file: one material per role and the mannequin recipe."""

    def __init__(self, path, tenant, op=OP):
        self.lib = AssetLibrary(path, tenant)
        self.tenant = tenant
        self.module = generators.GENERATORS[op]
        self.materials = {}
        for index, role in enumerate(self.module.ROLES):
            self.materials[role] = self.lib.add('material', canonical(fixture_material(index)), source='synthetic fixture',
                                                license_id=LICENSE, license_evidence=b'fixture only', tags=['fx'],
                                                dependencies=[], synthetic=True)['asset_id']
        self.generator = self.lib.add_recipe('generator', generators.recipe(op), tags=['fx'], dependencies=[],
                                             curator_authorized=True)['asset_id']

    def close(self):
        self.lib.close()

    def ids(self):
        return [self.generator, *self.materials.values()]

    def spec(self, name, origin, **kw):
        fields = dict(generator_asset=self.generator, instance_id=name, seed=7, lod='proxy', origin_mm=list(origin),
                      yaw_quarter_turns=0, scale_permille=1000, params=dict(POSE), materials=dict(self.materials))
        fields.update(kw)
        return fields

    def request_fields(self, base, **kw):
        fields = dict(schema=production_v2.SCHEMA, base_revision_digest=sha(base), generator_asset=self.generator,
                      instance_id='unit', seed=7, lod='proxy', origin_mm=[0, 0, 0], yaw_quarter_turns=0,
                      scale_permille=1000, params=dict(POSE), materials=dict(self.materials))
        fields.update(kw)
        return fields

    def request(self, base, **kw):
        return canonical(self.request_fields(base, **kw))

    def base(self, scene_id='stage_unit', floor=True):
        build = Builder(instance_id='unit', seed=7, lod='proxy', materials={r: 'M_' + r for r in self.module.ROLES},
                        origin_mm=(0, 0, 0))
        self.module.generate(build, self.module.check(dict(POSE)))
        return stage.build(scene_id, 7, build.bounds(), floor=floor)

    def compile(self, base=None, **kw):
        base = base or self.base()
        return production_v2.compile_request_v2(self.lib, self.request(base, **kw), base_scene=base,
                                               expected_base_revision=sha(base))

    def create(self, world='w1', seed=7):
        return world_tiles.create(self.lib, world, seed=seed, tile_size_mm=TILE)['revision_id']

    def place(self, world, name, origin, head, **kw):
        return world_tiles.place(self.lib, world, self.spec(name, origin, **kw), expected_head=head)

    def world_of(self, n, world='w1'):
        """A world with n mannequins, one per tile along x. Returns the list of revision records, oldest first."""
        head = self.create(world)
        records = [world_tiles.read(self.lib, head)]
        for i in range(n):
            records.append(self.place(world, 'm%d' % i, centre(i), head)['revision'])
            head = records[-1]['revision_id']
        return records


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'shared.db'
        self.rng = random.Random(SEED)

    def env(self, tenant='tenant_a', path=None, op=OP):
        env = Env(path or self.path, tenant, op)
        self.addCleanup(env.close)
        return env

    def two(self):
        return self.env('tenant_a'), self.env('tenant_b')

    def assertNoIds(self, text, *foreign):
        self.assertIsNone(HEX64.search(text), text)
        for item in foreign:
            self.assertNotIn(item, text)

    def raw_row(self, lib, table, key_column, key):
        return lib._db.execute('SELECT record FROM %s WHERE tenant=? AND %s=?' % (table, key_column),
                               (lib._tenant, key)).fetchone()[0]

    def set_revision_bytes(self, lib, rid, data):
        lib._db.execute('UPDATE aip_revision SET record=? WHERE tenant=? AND id=?', (data, lib._tenant, rid))

    def forge_revision(self, lib, world, record, mutate):
        """Self-consistent forgery: edit a record, recompute its digest, store it and repoint the head."""
        body = {k: copy.deepcopy(v) for k, v in record.items() if k != 'revision_id'}
        mutate(body)
        key = digest(body)
        body['revision_id'] = key
        lib._db.execute('INSERT OR REPLACE INTO aip_revision VALUES(?,?,?)', (lib._tenant, key, canonical(body)))
        lib._db.execute('UPDATE aip_world SET head=? WHERE tenant=? AND world=?', (key, lib._tenant, world))
        return key


def run_threads(functions, timeout=90):
    """Run callables on real threads released together by a barrier; return [('ok', value) | ('err', exception)]."""
    barrier = threading.Barrier(len(functions))
    results = [None] * len(functions)

    def runner(index, function):
        try:
            barrier.wait(timeout=30)
            results[index] = ('ok', function())
        except BaseException as error:  # noqa: BLE001 - the test inspects every failure type
            results[index] = ('err', error)

    threads = [threading.Thread(target=runner, args=(i, f)) for i, f in enumerate(functions)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout)
        assert not thread.is_alive(), 'thread did not finish'
    return results


# ===================================================================== 1. tenant isolation
class TenantIsolation(Case):
    def test_identical_content_gets_distinct_ids_per_tenant(self):
        a, b = self.two()
        self.assertEqual(set(a.ids()) & set(b.ids()), set())
        self.assertEqual(len(set(a.ids())), len(a.ids()))

    def test_foreign_asset_is_unavailable_through_every_read_api(self):
        a, b = self.two()
        calls = {
            'get': lambda x: b.lib.get(x), 'resolve': lambda x: b.lib.resolve(x),
            'resolve_recipe': lambda x: b.lib.resolve_recipe(x), 'status': lambda x: b.lib.status(x),
            'receipt': lambda x: b.lib.receipt(x, 'typed-recipe/2'), 'receipt_profiles': lambda x: b.lib.receipt_profiles(x),
            'base_get': lambda x: Registry(self.path, 'tenant_b').get(x),
            'base_resolve': lambda x: Registry(self.path, 'tenant_b').resolve(x),
            'revoke': lambda x: b.lib.revoke(x, reason='attack', curator_authorized=True),
            'convert': lambda x: b.lib.convert_model(x, curator_authorized=True),
            'mesh': lambda x: b.lib.mesh(x),
        }
        for asset in a.ids():
            for name, call in calls.items():
                with self.subTest(api=name, asset=asset[:8]), self.assertRaises(ValueError) as caught:
                    call(asset)
                self.assertNoIds(str(caught.exception), asset, 'tenant_a')

    def test_failed_foreign_revoke_changes_nothing_for_the_owner(self):
        a, b = self.two()
        before = snapshot(a.lib)
        with self.assertRaises(ValueError):
            b.lib.revoke(a.materials['top'], reason='attack', curator_authorized=True)
        self.assertEqual(snapshot(a.lib), before)
        self.assertEqual(snapshot(b.lib)['aip_revoked'], [])
        self.assertFalse(a.lib.is_revoked(a.materials['top']))
        a.lib.resolve_recipe(a.materials['top'])

    def test_discovery_and_assets_with_mesh_are_tenant_scoped(self):
        a, b = self.two()
        found_a = {r['asset_id'] for r in a.lib.discover('material', ['fx'])}
        found_b = {r['asset_id'] for r in b.lib.discover('material', ['fx'])}
        self.assertEqual(found_a, set(a.materials.values()))
        self.assertEqual(found_b, set(b.materials.values()))
        model = a.lib.add('model', build_glb(TETRA_P, TETRA_I), source='fx', license_id='CC0-1.0', license_evidence=b'x',
                          tags=[], dependencies=[])['asset_id']
        mesh = a.lib.convert_model(model, curator_authorized=True)['mesh_blob']
        self.assertEqual([h['asset_id'] for h in a.lib.assets_with_mesh(mesh)], [model])
        self.assertEqual(b.lib.assets_with_mesh(mesh), [])

    def test_proposal_cannot_reference_foreign_generator_or_materials(self):
        a, b = self.two()
        base = b.base()
        cases = {'generator': dict(generator_asset=a.generator), 'materials': dict(materials=dict(a.materials)),
                 'one material': dict(materials={**b.materials, 'accent': a.materials['accent']})}
        for label, override in cases.items():
            with self.subTest(case=label), self.assertRaises(ValueError) as caught:
                production_v2.compile_request_v2(b.lib, b.request(base, **override), base_scene=base,
                                                 expected_base_revision=sha(base))
            self.assertNoIds(str(caught.exception), *a.ids())

    def test_legacy_v1_proposal_cannot_reference_foreign_assets(self):
        a, b = self.two()
        legacy = a.lib.add('generator', canonical({'op': 'city_rows.v1', 'version': '1.0.0'}), source='fx', license_id=LICENSE,
                           license_evidence=b'fixture only', tags=[], dependencies=[], synthetic=True)['asset_id']
        base = b.base()
        mats = [b.materials['body'], b.materials['accent']]
        fields = dict(schema='musitu.studio.asset-proposal.v1', base_revision_digest=sha(base), generator_asset=legacy,
                      instance_id='rows_one', material_assets=mats, rows=1, columns=1, spacing_m=8, seed=1, lod='proxy',
                      origin_m=[0, 0, 0])
        for override in (dict(), dict(material_assets=[a.materials['body'], a.materials['accent']])):
            with self.assertRaises(ValueError) as caught:
                production.compile_request(b.lib, canonical({**fields, **override}), base_scene=base,
                                           expected_base_revision=sha(base))
            self.assertNoIds(str(caught.exception), legacy, *a.ids())

    def test_world_placement_cannot_use_foreign_assets(self):
        a, b = self.two()
        head = b.create()
        before = snapshot(b.lib)
        for override in (dict(generator_asset=a.generator), dict(materials=dict(a.materials))):
            with self.assertRaises(ValueError) as caught:
                b.place('w1', 'x', centre(0), head, **override)
            self.assertNoIds(str(caught.exception), *a.ids())
        self.assertEqual(snapshot(b.lib), before)

    def test_foreign_revisions_and_worlds_are_unreachable(self):
        a, b = self.two()
        records = a.world_of(2)
        head = records[-1]['revision_id']
        b.create()      # same world name, independent head
        self.assertNotEqual(world_tiles.head(b.lib, 'w1'), head)
        ops = {
            'read': lambda: world_tiles.read(b.lib, head), 'unverified read': lambda: world_tiles.read(b.lib, head, verify=False),
            'reconstruct': lambda: world_tiles.reconstruct(b.lib, head),
            'place': lambda: b.place('w1', 'x', centre(5), head),
            'remove': lambda: world_tiles.remove(b.lib, 'w1', 'm0', expected_head=head),
            'apply_lod': lambda: world_tiles.apply_lod(b.lib, 'w1', {}, expected_head=head),
            'worlds.read': lambda: worlds.read(b.lib, head),
            'worlds.commit': lambda: worlds.commit(b.lib, 'w1', b.base(), expected_head=head),
        }
        for name, call in ops.items():
            with self.subTest(op=name), self.assertRaises((ValueError, KeyError)) as caught:
                call()
            self.assertNoIds(str(caught.exception), head, *a.ids(), 'tenant_a')
        self.assertEqual(world_tiles.head(a.lib, 'w1'), head)
        self.assertEqual(world_tiles.reconstruct(a.lib, head)['identical'], True)

    def test_same_world_name_is_independent_per_tenant(self):
        a, b = self.two()
        ha, hb = a.create(), b.create()
        self.assertNotEqual(ha, hb)
        a.place('w1', 'x', centre(0), ha)
        self.assertEqual(world_tiles.head(b.lib, 'w1'), hb)
        self.assertEqual(world_tiles.read(b.lib, hb)['tiles'], {})
        self.assertEqual(len(snapshot(a.lib)['aip_revision']), 2)
        self.assertEqual(len(snapshot(b.lib)['aip_revision']), 1)

    def test_copied_rows_do_not_work_in_another_tenant(self):
        a, b = self.two()
        records = a.world_of(1)
        head = records[-1]['revision_id']
        for table in ('aip_asset', 'aip_revision'):
            for row in a.lib._db.execute('SELECT * FROM %s WHERE tenant=?' % table, ('tenant_a',)).fetchall():
                b.lib._db.execute('INSERT INTO %s VALUES(?,?,?)' % table, ('tenant_b', row[1], row[2]))
        for key in list(a.ids()):
            with self.assertRaises(ValueError):
                b.lib.get(key)
            with self.assertRaises(ValueError):
                b.lib.resolve_recipe(key)
        with self.assertRaises(ValueError):
            world_tiles.read(b.lib, head)
        with self.assertRaises(ValueError):
            worlds.read(b.lib, head)

    def test_head_row_pointing_at_a_foreign_revision_fails_closed(self):
        a, b = self.two()
        head = a.world_of(1)[-1]['revision_id']
        b.create()
        b.lib._db.execute('UPDATE aip_world SET head=? WHERE tenant=? AND world=?', (head, 'tenant_b', 'w1'))
        forged = world_tiles.head(b.lib, 'w1')
        self.assertEqual(forged, head)
        for call in (lambda: world_tiles.read(b.lib, forged), lambda: b.place('w1', 'x', centre(3), forged),
                     lambda: world_tiles.reconstruct(b.lib, forged)):
            with self.assertRaises(ValueError):
                call()

    def test_tenant_name_cannot_be_forged_or_smuggled(self):
        for tenant in ('Tenant_a', 'tenant a', 'tenant_а', 'tenant_a\n', '', 'a' * 49, None, b'tenant_a', "t'; DROP TABLE aip_asset;--"):
            with self.subTest(tenant=tenant), self.assertRaises(ValueError):
                AssetLibrary(self.path, tenant)
        a = self.env()
        spec = {**a.spec('x', centre(0)), 'tenant': 'tenant_b'}
        with self.assertRaises(ValueError):
            world_tiles.place(a.lib, 'w1', spec, expected_head=a.create())
        base = a.base()
        with self.assertRaises(ValueError):
            production_v2.compile_request_v2(a.lib, canonical({**a.request_fields(base), 'tenant': 'tenant_b'}), base_scene=base,
                                             expected_base_revision=sha(base))

    def test_per_tenant_budgets_do_not_leak(self):
        a, b = self.two()
        for n in range(1023 - len(snapshot(a.lib)['aip_revision'])):
            a.lib._db.execute('INSERT INTO aip_revision VALUES(?,?,?)', ('tenant_a', '%064x' % (n + 1), b'{}'))
        a.create('wa')      # 1024th revision of tenant_a
        with self.assertRaises(ValueError):
            a.create('wb')
        b.create('wb')      # tenant_b still has its own full budget
        self.assertEqual(len(snapshot(b.lib)['aip_revision']), 1)

    def test_pipeline_admission_refuses_a_foreign_library(self):
        a, b = self.two()
        base = a.base()
        job = SimpleNamespace(division='scene_planning', input_tokens_ceiling=1, output_tokens_ceiling=1)
        draft = pipeline.draft(a.lib, a.request(base), base_scene=base, mix_job=job)
        connector = StubConnector()
        with self.assertRaises(ValueError) as caught:
            pipeline.admit(b.lib, connector, draft, **ADMIT_ARGS)
        self.assertEqual(connector.calls, [])
        self.assertNoIds(str(caught.exception), *a.ids())
        with self.assertRaises(ValueError):
            pipeline.draft(b.lib, a.request(base), base_scene=base, mix_job=job)


# ===================================================================== 2. stale / forged revisions
class StaleAndForged(Case):
    def test_stale_head_is_refused_and_stores_nothing(self):
        a = self.env()
        records = a.world_of(2)
        old, head = records[1]['revision_id'], records[2]['revision_id']
        before = snapshot(a.lib)
        for call in (lambda: a.place('w1', 'late', centre(5), old), lambda: world_tiles.remove(a.lib, 'w1', 'm0', expected_head=old),
                     lambda: world_tiles.apply_lod(a.lib, 'w1', {'0,0': 'detail'}, expected_head=old)):
            with self.assertRaisesRegex(ValueError, 'stale world head'):
                call()
        self.assertEqual(snapshot(a.lib), before)
        self.assertEqual(world_tiles.head(a.lib, 'w1'), head)

    def test_forged_and_malformed_heads(self):
        a = self.env()
        a.create()
        before = snapshot(a.lib)
        for forged in ('0' * 64, 'f' * 64, hashlib.sha256(b'x').hexdigest(), 'A' * 64, '0' * 63, '', None, 7, b'0' * 64, ' ' + '0' * 63):
            with self.subTest(head=forged), self.assertRaises(ValueError):
                a.place('w1', 'x', centre(0), forged)
        self.assertEqual(snapshot(a.lib), before)

    def test_revision_of_another_world_cannot_be_used_as_head(self):
        a = self.env()
        one = a.world_of(1, 'w1')
        two = a.world_of(1, 'w2')
        for world, foreign in (('w1', two[-1]['revision_id']), ('w2', one[-1]['revision_id'])):
            before = snapshot(a.lib)
            with self.assertRaises(ValueError):
                a.place(world, 'x', centre(4), foreign)
            with self.assertRaises(ValueError):
                world_tiles.remove(a.lib, world, 'm0', expected_head=foreign)
            self.assertEqual(snapshot(a.lib), before)

    def test_replayed_edit_is_refused_at_old_and_new_head(self):
        a = self.env()
        head = a.create()
        first = a.place('w1', 'x', centre(0), head)['revision']['revision_id']
        with self.assertRaisesRegex(ValueError, 'stale world head'):
            a.place('w1', 'x', centre(0), head)                      # same edit, old head
        with self.assertRaisesRegex(ValueError, 'instance already placed'):
            a.place('w1', 'x', centre(0), first)                     # same edit, new head
        with self.assertRaisesRegex(ValueError, 'instance already placed'):
            a.place('w1', 'x', centre(1), first)                     # same id elsewhere
        self.assertEqual(world_tiles.head(a.lib, 'w1'), first)

    def test_reordered_edits_do_not_apply_and_content_is_order_independent(self):
        a, b = self.env('tenant_a'), self.env('tenant_a', path=Path(self.tmp.name) / 'other.db')
        ha = a.create()
        hb = b.create()
        p, q = ('p', centre(0)), ('q', centre(1))
        a1 = a.place('w1', *p, ha)['revision']
        a2 = a.place('w1', *q, a1['revision_id'])['revision']
        b1 = b.place('w1', *q, hb)['revision']
        b2 = b.place('w1', *p, b1['revision_id'])['revision']
        self.assertEqual({k: t['scene_blob'] for k, t in a2['tiles'].items()}, {k: t['scene_blob'] for k, t in b2['tiles'].items()})
        self.assertNotEqual(a2['revision_id'], b2['revision_id'])     # history differs
        # Edit 2 recorded against revision 1 of the *other* order is not applicable to this chain.
        with self.assertRaises(ValueError):
            b.place('w1', *q, a1['revision_id'])

    def test_forged_base_revision_digest_in_proposals(self):
        a = self.env()
        base = a.base()
        other = a.base('stage_other')
        fields = a.request_fields(base)
        for label, raw, base_bytes, expected in (
                ('digest of another base', canonical({**fields, 'base_revision_digest': sha(other)}), base, sha(base)),
                ('zero digest', canonical({**fields, 'base_revision_digest': '0' * 64}), base, sha(base)),
                ('bytes swapped', canonical(fields), other, sha(base)),
                ('expected forged', canonical(fields), base, sha(other)),
                ('uppercase', canonical({**fields, 'base_revision_digest': sha(base).upper()}), base, sha(base).upper())):
            with self.subTest(case=label), self.assertRaises(ValueError):
                production_v2.compile_request_v2(a.lib, raw, base_scene=base_bytes, expected_base_revision=expected)

    def test_proposal_for_an_old_base_is_stale_after_the_base_advances(self):
        a = self.env()
        base = a.base()
        request = a.request(base, instance_id='first')
        review = production_v2.compile_request_v2(a.lib, request, base_scene=base, expected_base_revision=sha(base))
        advanced = review['scene_bytes']
        with self.assertRaisesRegex(ValueError, 'stale proposal'):
            production_v2.compile_request_v2(a.lib, request, base_scene=advanced, expected_base_revision=sha(advanced))
        # Re-based replay of the same instance id is refused because the nodes already exist.
        with self.assertRaisesRegex(ValueError, 'instance already present'):
            production_v2.compile_request_v2(a.lib, a.request(advanced, instance_id='first'), base_scene=advanced,
                                             expected_base_revision=sha(advanced))

    def test_v1_world_commit_cas_and_identity(self):
        a = self.env()
        scene = a.base()
        first = worlds.commit(a.lib, 'legacy', scene, expected_head=None)['revision_id']
        with self.assertRaisesRegex(ValueError, 'stale world head'):
            worlds.commit(a.lib, 'legacy', scene, expected_head=None)
        with self.assertRaises(ValueError):
            worlds.commit(a.lib, 'legacy', scene, expected_head='0' * 64)
        other = worlds.commit(a.lib, 'legacy2', a.base(), expected_head=None)['revision_id']
        with self.assertRaises(ValueError):
            worlds.commit(a.lib, 'legacy', scene, expected_head=other)      # head of a different world
        with self.assertRaisesRegex(ValueError, 'world identity change'):
            worlds.commit(a.lib, 'legacy', a.base('stage_changed'), expected_head=first)
        second = worlds.commit(a.lib, 'legacy', stage.build('stage_unit', 8, ((-1, -1, 0), (1, 1, 2))), expected_head=first)
        self.assertEqual(second['parent'], first)
        with self.assertRaisesRegex(ValueError, 'stale world head'):
            worlds.commit(a.lib, 'legacy', scene, expected_head=first)

    def test_every_byte_level_tamper_of_a_revision_row_fails_closed(self):
        a = self.env()
        records = a.world_of(2)
        head = records[-1]['revision_id']
        original = self.raw_row(a.lib, 'aip_revision', 'id', head)
        rid = head.encode()
        mutators = {
            'execution flag': lambda r: r.replace(b'"execution_authorized":false', b'"execution_authorized":true'),
            'tenant': lambda r: r.replace(b'"tenant":"tenant_a"', b'"tenant":"tenant_b"'),
            'seed': lambda r: r.replace(b'"seed":7', b'"seed":8', 1),
            'plan digest': lambda r: re.sub(rb'("plan_sha256":")(.)', lambda m: m.group(1) + (b'0' if m.group(2) != b'0' else b'1'), r, 1),
            'renamed key': lambda r: r.replace(b'"totals"', b'"totalz"'),
            'duplicate key': lambda r: r[:-1] + b',"seed":7}',
            'truncated': lambda r: r[:-1],
            'empty': lambda r: b'',
            'array': lambda r: b'[]',
            'null': lambda r: b'null',
            'invalid utf-8': lambda r: r + b'\xff',
            'BOM': lambda r: b'\xef\xbb\xbf' + r,
            'oversize': lambda r: r + b' ' * 70000,
            'id field': lambda r: r.replace(b'"revision_id":"' + rid[:4], b'"revision_id":"0000', 1),
            'parent forged': lambda r: re.sub(rb'("parent":")(.)', lambda m: m.group(1) + (b'0' if m.group(2) != b'0' else b'1'), r, 1),
            'str not bytes': lambda r: r.decode(),
        }
        for name, mutate in mutators.items():
            mutated = mutate(original)
            self.assertNotEqual(mutated, original, name)
            self.set_revision_bytes(a.lib, head, mutated)
            calls = {'read': lambda: world_tiles.read(a.lib, head), 'read-unverified': lambda: world_tiles.read(a.lib, head, verify=False),
                     'reconstruct': lambda: world_tiles.reconstruct(a.lib, head),
                     'place': lambda: a.place('w1', 'x', centre(7), head),
                     'remove': lambda: world_tiles.remove(a.lib, 'w1', 'm0', expected_head=head),
                     'apply_lod': lambda: world_tiles.apply_lod(a.lib, 'w1', {}, expected_head=head)}
            for op, call in calls.items():
                with self.subTest(tamper=name, op=op), self.assertRaises(ValueError):
                    call()
        self.set_revision_bytes(a.lib, head, original)
        self.assertEqual(world_tiles.reconstruct(a.lib, head)['tiles_reconstructed'], 2)   # positive controls: the untampered row works
        moved = a.place('w1', 'x', centre(7), head)['revision']['revision_id']
        self.assertEqual(world_tiles.apply_lod(a.lib, 'w1', {}, expected_head=moved)['rebuilt_tiles'], [])

    def test_blob_tampering_is_detected_even_with_matching_length(self):
        a = self.env()
        records = a.world_of(2)
        head = records[-1]
        scene_blob = head['tiles']['0,0']['scene_blob']
        spec_blob = head['placements'][0]['spec_blob']
        for blob in (scene_blob, spec_blob):
            original = a.lib._readblob(blob)
            flipped = bytes([original[0] ^ 1]) + original[1:]
            a.lib._db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?', (flipped, 'tenant_a', blob))
            for call in (lambda: world_tiles.read(a.lib, head['revision_id']), lambda: world_tiles.reconstruct(a.lib, head['revision_id'])):
                with self.assertRaises(ValueError):
                    call()
            a.lib._db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?', (original, 'tenant_a', blob))
        # Swapping the stored bytes of two different blobs under each other's digest is detected too.
        other = head['tiles']['1,0']['scene_blob']
        x, y = a.lib._readblob(scene_blob), a.lib._readblob(other)
        a.lib._db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?', (y, 'tenant_a', scene_blob))
        a.lib._db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?', (x, 'tenant_a', other))
        with self.assertRaises(ValueError):
            world_tiles.reconstruct(a.lib, head['revision_id'])

    def test_missing_rows_fail_closed(self):
        a = self.env()
        head = a.world_of(2)[-1]
        for table, column, key in (('aip_blob', 'digest', head['tiles']['0,0']['scene_blob']),
                                   ('aip_blob', 'digest', head['placements'][0]['spec_blob'])):
            row = a.lib._db.execute('SELECT * FROM %s WHERE tenant=? AND %s=?' % (table, column), ('tenant_a', key)).fetchone()
            a.lib._db.execute('DELETE FROM %s WHERE tenant=? AND %s=?' % (table, column), ('tenant_a', key))
            with self.assertRaises(ValueError):
                world_tiles.reconstruct(a.lib, head['revision_id'])
            a.lib._db.execute('INSERT INTO %s VALUES(?,?,?)' % table, row)
        a.lib._db.execute('DELETE FROM aip_asset WHERE tenant=? AND id=?', ('tenant_a', a.materials['accent']))
        for call in (lambda: world_tiles.read(a.lib, head['revision_id']), lambda: world_tiles.reconstruct(a.lib, head['revision_id'])):
            with self.assertRaises(ValueError):
                call()

    def test_self_consistent_forgeries_that_change_inputs_are_caught_by_reconstruction(self):
        a = self.env()
        records = a.world_of(2)
        head = records[-1]
        alt = a.lib._storeblob(canonical(a.spec('m0', centre(0), params={**POSE, 'height_cm': 190})))
        for label, mutate in {
                'world seed': lambda r: r.update(seed=8),
                'tile size': lambda r: r.update(tile_size_mm=20_000),
                'forged placement spec': lambda r: r['placements'][0].update(spec_blob=alt),
                'placement removed': lambda r: r['placements'].pop(),
                'tile lod': lambda r: r['tiles']['0,0'].update(lod='impostor'),
                'tile plan digest': lambda r: r['tiles']['0,0'].update(plan_sha256='0' * 64),
                'world name': lambda r: r.update(world='w9'),
                'extra tile': lambda r: r['tiles'].update({'9,9': copy.deepcopy(r['tiles']['0,0'])}),
        }.items():
            forged = self.forge_revision(a.lib, 'w1', head, mutate)
            with self.subTest(forgery=label):
                with self.assertRaises(ValueError):
                    world_tiles.reconstruct(a.lib, forged)
            a.lib._db.execute('UPDATE aip_world SET head=? WHERE tenant=? AND world=?', (head['revision_id'], 'tenant_a', 'w1'))
        self.assertTrue(world_tiles.reconstruct(a.lib, head['revision_id'])['identical'])

    def test_v1_revision_rows_are_integrity_checked(self):
        a = self.env()
        scene = a.base()
        head = worlds.commit(a.lib, 'legacy', scene, expected_head=None)['revision_id']
        original = self.raw_row(a.lib, 'aip_revision', 'id', head)
        for name, mutate in {'flag': lambda r: r.replace(b'"execution_authorized":false', b'"execution_authorized":true'),
                             'plan': lambda r: r.replace(b'"scene_id":"stage_unit"', b'"scene_id":"stage_unix"'),
                             'tenant': lambda r: r.replace(b'tenant_a', b'tenant_b'), 'empty': lambda r: b'', 'str': lambda r: r.decode()}.items():
            self.set_revision_bytes(a.lib, head, mutate(original))
            with self.subTest(tamper=name):
                with self.assertRaises(ValueError):
                    worlds.read(a.lib, head)
                with self.assertRaises(ValueError):
                    worlds.commit(a.lib, 'legacy', scene, expected_head=head)
        self.set_revision_bytes(a.lib, head, original)
        self.assertEqual(worlds.read(a.lib, head)['world'], 'legacy')

    def test_mixing_the_two_world_formats_fails_closed_and_stores_nothing(self):
        a = self.env()
        tiled = a.world_of(1)[-1]['revision_id']
        legacy = worlds.commit(a.lib, 'legacy', a.base(), expected_head=None)['revision_id']
        before = snapshot(a.lib)
        with self.assertRaises(ValueError):
            world_tiles.read(a.lib, legacy)
        with self.assertRaises(ValueError):
            world_tiles.reconstruct(a.lib, legacy)
        with self.assertRaises(Exception):          # currently KeyError, still a closed failure
            worlds.read(a.lib, tiled)
        with self.assertRaises(Exception):
            worlds.commit(a.lib, 'w1', a.base(), expected_head=tiled)
        with self.assertRaises(ValueError):
            a.place('legacy', 'x', centre(0), legacy)
        self.assertEqual(snapshot(a.lib), before)

    def test_commit_proposal_checks_world_and_staleness(self):
        a = self.env()
        legacy = a.lib.add('generator', canonical({'op': 'city_rows.v1', 'version': '1.0.0'}), source='fx', license_id=LICENSE,
                           license_evidence=b'fixture only', tags=[], dependencies=[], synthetic=True)['asset_id']
        base = a.base()
        h0 = worlds.commit(a.lib, 'legacy', base, expected_head=None)['revision_id']
        other = worlds.commit(a.lib, 'legacy2', a.base(), expected_head=None)['revision_id']
        scene_digest = worlds.read(a.lib, h0)['scene_blob']
        fields = dict(schema='musitu.studio.asset-proposal.v1', base_revision_digest=scene_digest, generator_asset=legacy,
                      instance_id='rows_one', material_assets=[a.materials['body'], a.materials['accent']], rows=1,
                      columns=2, spacing_m=8, seed=3, lod='proxy', origin_m=[0, 0, 0])
        with self.assertRaises(ValueError):
            worlds.commit_proposal(a.lib, 'legacy', canonical(fields), expected_head=other)        # other world's head
        with self.assertRaises(ValueError):
            worlds.commit_proposal(a.lib, 'legacy', canonical({**fields, 'base_revision_digest': '0' * 64}), expected_head=h0)
        h1 = worlds.commit_proposal(a.lib, 'legacy', canonical(fields), expected_head=h0)['revision_id']
        with self.assertRaisesRegex(ValueError, 'stale world head'):
            worlds.commit_proposal(a.lib, 'legacy', canonical(fields), expected_head=h0)
        with self.assertRaises(ValueError):       # replay at the new head: stale digest and duplicate ids
            worlds.commit_proposal(a.lib, 'legacy', canonical(fields), expected_head=h1)


# ===================================================================== 3. concurrency
class Concurrency(Case):
    def worker(self, tenant, function):
        """Run ``function(env_library)`` on its own connection inside a thread."""
        def run():
            lib = AssetLibrary(self.path, tenant)
            try:
                return function(lib)
            finally:
                lib.close()
        return run

    def test_exactly_one_writer_wins_each_head(self):
        a = self.env()
        records = a.world_of(1)
        head = records[-1]['revision_id']
        spec_env = a

        def attempt(i):
            return self.worker('tenant_a', lambda lib: world_tiles.place(lib, 'w1', spec_env.spec('t%d' % i, centre(i + 3)), expected_head=head))
        results = run_threads([attempt(i) for i in range(5)])
        winners = [r for r in results if r[0] == 'ok']
        losers = [r[1] for r in results if r[0] == 'err']
        self.assertEqual(len(winners), 1, results)
        for error in losers:
            self.assertIsInstance(error, ValueError)
            self.assertIn('stale world head', str(error))
        new_head = winners[0][1]['revision']['revision_id']
        self.assertEqual(world_tiles.head(a.lib, 'w1'), new_head)
        rows = [parse_scene(r[0]) for r in a.lib._db.execute('SELECT record FROM aip_revision WHERE tenant=?', ('tenant_a',))]
        self.assertEqual(len(rows), 3)                                              # root, m0, one winner
        self.assertEqual([r['revision_id'] for r in rows if r.get('parent') == head], [new_head])    # no fork
        self.assertEqual(len(world_tiles.read(a.lib, new_head)['placements']), 2)
        self.assertTrue(world_tiles.reconstruct(a.lib, new_head)['identical'])

    def test_same_instance_raced_by_threads_is_placed_once(self):
        a = self.env()
        head = a.create()
        results = run_threads([self.worker('tenant_a', lambda lib: world_tiles.place(lib, 'w1', a.spec('same', centre(0)), expected_head=head))
                               for _ in range(4)])
        self.assertEqual(sum(1 for r in results if r[0] == 'ok'), 1, results)
        record = world_tiles.read(a.lib, world_tiles.head(a.lib, 'w1'))
        self.assertEqual([p['instance_id'] for p in record['placements']], ['same'])

    def test_retrying_writers_lose_no_update_and_leave_a_linear_history(self):
        a = self.env()
        a.create()
        names = ['r%d' % i for i in range(4)]

        def add(lib, name, slot):
            for _ in range(60):
                current = world_tiles.head(lib, 'w1')
                try:
                    return world_tiles.place(lib, 'w1', a.spec(name, centre(slot)), expected_head=current)['revision']['revision_id']
                except ValueError as error:
                    if 'stale world head' not in str(error):
                        raise
            raise AssertionError('starved')
        results = run_threads([self.worker('tenant_a', lambda lib, n=n, s=i: add(lib, n, s)) for i, n in enumerate(names)])
        self.assertEqual([r[0] for r in results], ['ok'] * 4, results)
        head = world_tiles.read(a.lib, world_tiles.head(a.lib, 'w1'))
        self.assertEqual(sorted(p['instance_id'] for p in head['placements']), names)
        chain, cursor = [], head
        while cursor['parent'] is not None:
            chain.append(cursor['revision_id'])
            cursor = world_tiles.read(a.lib, cursor['parent'])
        self.assertEqual(len(chain), 4)
        self.assertEqual(len(set(chain)), 4)
        self.assertEqual(len(snapshot(a.lib)['aip_revision']), 5)                      # root + 4, no orphan revisions
        self.assertEqual(set(results[i][1] for i in range(4)), set(chain))
        self.assertTrue(world_tiles.reconstruct(a.lib, head['revision_id'])['identical'])

    def test_concurrent_world_creation_has_one_winner(self):
        a = self.env()
        results = run_threads([self.worker('tenant_a', lambda lib: world_tiles.create(lib, 'race', seed=1, tile_size_mm=TILE))
                               for _ in range(5)])
        self.assertEqual(sum(1 for r in results if r[0] == 'ok'), 1, results)
        for r in results:
            if r[0] == 'err':
                self.assertIsInstance(r[1], ValueError)
        self.assertEqual(len(snapshot(a.lib)['aip_world']), 1)
        self.assertEqual(len(snapshot(a.lib)['aip_revision']), 1)

    def test_same_recipe_added_concurrently_is_stored_once(self):
        a = self.env()
        before = snapshot(a.lib)
        results = run_threads([self.worker('tenant_a', lambda lib: lib.add_recipe('generator', generators.recipe('terrain_tile.v1'),
                                                                                   tags=['t'], dependencies=[], curator_authorized=True))
                               for _ in range(6)])
        self.assertEqual([r[0] for r in results], ['ok'] * 6, results)
        self.assertEqual(len({r[1]['asset_id'] for r in results}), 1)
        after = snapshot(a.lib)
        self.assertEqual(len(after['aip_asset']), len(before['aip_asset']) + 1)
        self.assertEqual(len(after['aip_receipt']), len(before['aip_receipt']) + 1)
        self.assertEqual(a.lib.status(results[0][1]['asset_id']), 'OFFLINE_RECIPE_QUALIFIED')

    def test_different_recipes_added_concurrently_are_all_stored(self):
        a = self.env()
        ops = sorted(set(generators.GENERATORS) - {OP})
        results = run_threads([self.worker('tenant_a', lambda lib, op=op: lib.add_recipe('generator', generators.recipe(op), tags=['t'],
                                                                                           dependencies=[], curator_authorized=True))
                               for op in ops])
        self.assertEqual([r[0] for r in results], ['ok'] * len(ops), results)
        self.assertEqual(len({r[1]['asset_id'] for r in results}), len(ops))
        for _, record in results:
            a.lib.resolve_recipe(record['asset_id'], kind='generator')

    def test_concurrent_revocation_is_idempotent(self):
        a = self.env()
        asset = a.materials['accent']
        results = run_threads([self.worker('tenant_a', lambda lib: lib.revoke(asset, reason='race', curator_authorized=True))
                               for _ in range(5)])
        self.assertEqual([r[0] for r in results], ['ok'] * 5, results)
        self.assertEqual(len(snapshot(a.lib)['aip_revoked']), 1)
        with self.assertRaises(ValueError):
            a.lib.resolve_recipe(asset)

    def test_revocation_on_another_connection_is_visible_immediately(self):
        a = self.env()
        a.lib.resolve_recipe(a.materials['top'])
        other = AssetLibrary(self.path, 'tenant_a')
        self.addCleanup(other.close)
        other.revoke(a.materials['top'], reason='withdrawn', curator_authorized=True)
        for call in (lambda: a.lib.resolve_recipe(a.materials['top']), lambda: a.lib.resolve(a.materials['top']),
                     lambda: a.compile()):
            with self.assertRaises(ValueError):
                call()

    def test_concurrent_v1_commits_cas(self):
        a = self.env()
        h0 = worlds.commit(a.lib, 'legacy', a.base(), expected_head=None)['revision_id']
        scenes = [stage.build('stage_unit', 100 + i, ((-1, -1, 0), (1, 1, 2))) for i in range(5)]
        results = run_threads([self.worker('tenant_a', lambda lib, s=s: worlds.commit(lib, 'legacy', s, expected_head=h0)) for s in scenes])
        self.assertEqual(sum(1 for r in results if r[0] == 'ok'), 1, results)
        winner = [r[1] for r in results if r[0] == 'ok'][0]
        self.assertEqual(worlds.read(a.lib, winner['revision_id'])['parent'], h0)
        self.assertEqual(len(snapshot(a.lib)['aip_revision']), 2)
        a_initial = run_threads([self.worker('tenant_a', lambda lib, i=i: worlds.commit(lib, 'fresh', stage.build('stage_unit', i, ((-1, -1, 0), (1, 1, 2))),
                                                                                  expected_head=None)) for i in range(4)])
        self.assertEqual(sum(1 for r in a_initial if r[0] == 'ok'), 1, a_initial)

    def test_two_tenants_writing_at_once_do_not_interfere(self):
        a, b = self.two()
        ha, hb = a.create(), b.create()
        results = run_threads([self.worker('tenant_a', lambda lib: world_tiles.place(lib, 'w1', a.spec('x', centre(0)), expected_head=ha)),
                               self.worker('tenant_b', lambda lib: world_tiles.place(lib, 'w1', b.spec('x', centre(0)), expected_head=hb))])
        self.assertEqual([r[0] for r in results], ['ok', 'ok'], results)
        self.assertTrue(world_tiles.reconstruct(a.lib, world_tiles.head(a.lib, 'w1'))['identical'])
        self.assertTrue(world_tiles.reconstruct(b.lib, world_tiles.head(b.lib, 'w1'))['identical'])

    def test_concurrent_conversion_of_the_same_model_stores_one_receipt(self):
        a = self.env()
        model = a.lib.add('model', build_glb(TETRA_P, TETRA_I), source='s', license_id='CC0-1.0', license_evidence=b'e', tags=[], dependencies=[])['asset_id']
        results = run_threads([self.worker('tenant_a', lambda lib: lib.convert_model(model, curator_authorized=True)) for _ in range(4)])
        self.assertEqual([r[0] for r in results], ['ok'] * 4, results)
        self.assertEqual(len({r[1]['receipt_sha256'] for r in results}), 1)
        self.assertEqual(a.lib.receipt_profiles(model), ['mesh-conversion/1:m'])
        self.assertEqual(len(snapshot(a.lib)['aip_receipt']), 2)       # typed-recipe receipt of the generator + this one

    def test_revoke_racing_with_placements_leaves_a_consistent_store(self):
        a = self.env()
        head = a.create()
        victim = a.materials['accent']
        functions = [self.worker('tenant_a', lambda lib: lib.revoke(victim, reason='race', curator_authorized=True))]
        functions += [self.worker('tenant_a', lambda lib, i=i: world_tiles.place(lib, 'w1', a.spec('r%d' % i, centre(i)), expected_head=head)) for i in range(3)]
        results = run_threads(functions)
        self.assertEqual(results[0][0], 'ok')
        for kind, value in results[1:]:
            if kind == 'err':
                self.assertIsInstance(value, ValueError)
        self.assertTrue(a.lib.is_revoked(victim))
        # whatever interleaving happened, nothing can ever be placed with the revoked asset afterwards
        with self.assertRaises(ValueError):
            a.place('w1', 'late', centre(9), world_tiles.head(a.lib, 'w1'))
        self.assertEqual(sum(1 for r in results[1:] if r[0] == 'ok') <= 1, True)

    def test_failure_in_the_middle_of_a_commit_rolls_everything_back(self):
        a = self.env()
        head = a.create()
        a.place('w1', 'x', centre(0), head)
        head = world_tiles.head(a.lib, 'w1')
        before = snapshot(a.lib)
        with mock.patch.object(world_tiles, '_totals', side_effect=RuntimeError('crash after blobs were stored')):
            with self.assertRaises(RuntimeError):
                a.place('w1', 'y', centre(1), head)
        self.assertFalse(a.lib._db.in_transaction)
        self.assertEqual(snapshot(a.lib), before)                     # no revision, no orphan blob, same head
        self.assertEqual(world_tiles.head(a.lib, 'w1'), head)
        a.place('w1', 'y', centre(1), head)                           # still fully usable
        # same for the legacy world commit
        h0 = worlds.commit(a.lib, 'legacy', a.base(), expected_head=None)['revision_id']
        before = snapshot(a.lib)
        with mock.patch.object(worlds, 'canonical', side_effect=RuntimeError('crash')):
            with self.assertRaises(RuntimeError):
                worlds.commit(a.lib, 'legacy', stage.build('stage_unit', 5, ((-1, -1, 0), (1, 1, 2))), expected_head=h0)
        self.assertFalse(a.lib._db.in_transaction)
        self.assertEqual(snapshot(a.lib), before)

    def test_failed_asset_add_leaves_no_partial_rows(self):
        a = self.env()
        before = snapshot(a.lib)
        with mock.patch.object(a.lib, '_storeblob', side_effect=[sha(b'x'), RuntimeError('crash between payload and licence')]):
            with self.assertRaises(RuntimeError):
                a.lib.add('model', b'payload', source='s', license_id='CC0-1.0', license_evidence=b'ev', tags=[], dependencies=[])
        self.assertFalse(a.lib._db.in_transaction)
        self.assertEqual(snapshot(a.lib), before)


# ===================================================================== 4. budgets
class Budgets(Case):
    def sweep(self, make_base, sizes, resource):
        """For every filler size the request succeeds exactly when used + cost fits the documented limit."""
        a = self.env()
        template = a.base()
        cost = self.cost(a)
        outcomes = []
        for size in sizes:
            base = make_base(parse_scene(template), size)
            try:
                used = compile_scene(base)['estimate']
            except ValueError:
                continue
            before = snapshot(a.lib)
            fits = all(used[key] + cost[key] <= limit for key, limit in
                       (('source_nodes', production_v2.LIMITS['nodes']), ('instances', production_v2.LIMITS['instances']),
                        ('triangles', production_v2.LIMITS['triangles'])))
            try:
                review = production_v2.compile_request_v2(a.lib, a.request(base), base_scene=base, expected_base_revision=sha(base))
            except ValueError:
                actual = False
            else:
                actual = True
                estimate = review['plan']['estimate']
                self.assertLessEqual(estimate['source_nodes'], production_v2.LIMITS['nodes'])
                self.assertLessEqual(estimate['instances'], production_v2.LIMITS['instances'])
                self.assertLessEqual(estimate['triangles'], production_v2.LIMITS['triangles'])
            self.assertEqual(actual, fits, '%s filler=%d used=%s cost=%s' % (resource, size, used, cost))
            self.assertEqual(snapshot(a.lib), before)
            outcomes.append(actual)
        self.assertIn(True, outcomes)
        self.assertIn(False, outcomes)            # the sweep really straddled the boundary

    def cost(self, a):
        build = Builder(instance_id='unit', seed=7, lod='proxy', materials={r: 'M_' + r for r in a.module.ROLES}, origin_mm=(0, 0, 0))
        a.module.generate(build, a.module.check(dict(POSE)))
        return {'source_nodes': build.cost['nodes'], 'instances': build.cost['instances'], 'triangles': build.cost['triangles']}

    @staticmethod
    def add_groups(scene, count):
        for i in range(count):
            scene['nodes'].append({'id': 'F%d' % i, 'op': 'group.v1', 'parent': None, 'translation_m': [0, 0, 0],
                                   'rotation_xyzw': [0, 0, 0, 1], 'scale': [1, 1, 1]})
        return canonical(scene)

    @staticmethod
    def add_grid(scene, op, count):
        material = scene['materials'][0]['id']
        dims = {'box.v1': [1, 1, 1], 'sphere.v1': [1, 1, 1]}[op]
        scene['nodes'].append({'id': 'proto', 'op': op, 'parent': None, 'translation_m': [0, 0, 0], 'rotation_xyzw': [0, 0, 0, 1],
                               'scale': [1, 1, 1], 'dimensions_m': dims, 'material': material})
        scene['nodes'].append({'id': 'copies', 'op': 'grid_instances.v1', 'parent': None, 'translation_m': [0, 0, 0],
                               'rotation_xyzw': [0, 0, 0, 1], 'scale': [1, 1, 1], 'prototype': 'proto', 'count_x': count,
                               'count_y': 1, 'spacing_m': [2, 2]})
        return canonical(scene)

    def test_node_budget_boundary(self):
        self.sweep(self.add_groups, range(26, 36), 'nodes')

    def test_instance_budget_boundary(self):
        self.sweep(lambda s, n: self.add_grid(s, 'box.v1', n), range(98, 128), 'instances')

    def test_triangle_budget_boundary(self):
        self.sweep(lambda s, n: self.add_grid(s, 'sphere.v1', n), range(90, 100), 'triangles')

    def test_material_budget_boundary(self):
        a = self.env()
        template = parse_scene(a.base())
        new_roles = len(a.module.ROLES)
        outcomes = []
        for extra in range(5, 14):
            scene = copy.deepcopy(template)
            for i in range(extra):
                scene['materials'].append({'id': 'X%d' % i, 'op': 'principled.v1', 'base_color': [0, 0, 0], 'metallic': 0, 'roughness': 0.5,
                                           'emission_color': [0, 0, 0], 'emission_strength': 0})
            if len(scene['materials']) > production_v2.LIMITS['materials']:
                continue
            base = canonical(scene)
            before = snapshot(a.lib)
            fits = len(scene['materials']) + new_roles <= production_v2.LIMITS['materials']
            try:
                a.compile(base=base)
                actual = True
            except ValueError as error:
                actual = False
                self.assertIn('material budget', str(error))
            self.assertEqual(actual, fits, len(scene['materials']))
            self.assertEqual(snapshot(a.lib), before)
            outcomes.append(actual)
        self.assertEqual({True, False}, set(outcomes))

    def test_reused_materials_do_not_count_twice_at_the_material_limit(self):
        a = self.env()
        first = a.compile(instance_id='one')
        scene = parse_scene(first['scene_bytes'])
        for i in range(production_v2.LIMITS['materials'] - len(scene['materials'])):
            scene['materials'].append({'id': 'X%d' % i, 'op': 'principled.v1', 'base_color': [0, 0, 0], 'metallic': 0, 'roughness': 0.5,
                                       'emission_color': [0, 0, 0], 'emission_strength': 0})
        full = canonical(scene)
        self.assertEqual(len(parse_scene(full)['materials']), production_v2.LIMITS['materials'])
        again = a.compile(base=full, instance_id='two')                      # same four material assets: nothing new is added
        self.assertEqual(len(parse_scene(again['scene_bytes'])['materials']), production_v2.LIMITS['materials'])
        extra = a.lib.add('material', canonical(fixture_material(11)), source='s', license_id=LICENSE, license_evidence=b'fixture only',
                          tags=[], dependencies=[], synthetic=True)['asset_id']
        before = snapshot(a.lib)
        with self.assertRaisesRegex(ValueError, 'material budget'):           # one genuinely new material is one too many
            a.compile(base=full, instance_id='three', materials={**a.materials, 'accent': extra})
        self.assertEqual(snapshot(a.lib), before)

    def test_builder_never_exceeds_its_budget_and_rejects_before_recording(self):
        a = self.env()
        full = self.cost(a)
        full['nodes'] = full['source_nodes']
        for resource, key in (('nodes', 'nodes'), ('instances', 'instances'), ('triangles', 'triangles')):
            for budget in sorted({0, 1, full[key] // 3, full[key] - 1, full[key], full[key] + 1}):
                budgets = {'nodes': 64, 'instances': 128, 'triangles': 100000}
                budgets[resource] = budget
                build = None
                try:
                    build = Builder(instance_id='unit', seed=7, lod='proxy', materials={r: 'M_' + r for r in a.module.ROLES},
                                    origin_mm=(0, 0, 0), budget=budgets)
                    a.module.generate(build, a.module.check(dict(POSE)))
                    ok = True
                except GeneratorRejected:
                    ok = False
                if build is not None:
                    self.assertLessEqual(build.cost[key], budget, (resource, budget))
                self.assertEqual(ok, full[key] <= budget, (resource, budget))

    def test_huge_grid_is_rejected_before_it_is_materialised(self):
        build = Builder(instance_id='unit', seed=1, lod='proxy', materials={'m': 'M_m'}, origin_mm=(0, 0, 0),
                        budget={'nodes': 64, 'instances': 100, 'triangles': 100000})
        build.box('p', (1000, 1000, 1000), (0, 0, 0), 'm')
        nodes, parts, cost = len(build.nodes), len(build.parts), dict(build.cost)
        for counts in ((128, 128), (101, 1), (1, 101)):
            with self.assertRaises(GeneratorRejected):
                build.grid('g', 'p', counts[0], counts[1], (2000, 2000), (0, 0, 0))
        for counts in ((0, 1), (129, 1), (1, 129), (True, 1), (1.0, 1), (-1, 1)):
            with self.assertRaises(GeneratorRejected):
                build.grid('g', 'p', counts[0], counts[1], (2000, 2000), (0, 0, 0))
        self.assertEqual((len(build.nodes), len(build.parts), build.cost), (nodes, parts, cost))
        build.grid('g', 'p', 99, 1, (2000, 2000), (0, 0, 0))      # exactly at the instance budget (1 prototype + 99 copies... within 100)

    def test_oversized_parameters_are_rejected_without_work(self):
        a = self.env()
        base = a.base()
        before = snapshot(a.lib)
        for key, value in (('height_cm', 10 ** 18), ('height_cm', 211), ('height_cm', 139), ('height_cm', -1), ('height_cm', 2 ** 63)):
            with self.subTest(param=key, value=value), self.assertRaises(ValueError):
                production_v2.compile_request_v2(a.lib, a.request(base, params={**POSE, key: value}), base_scene=base,
                                                 expected_base_revision=sha(base))
        for value in (140, 210):                                  # inclusive range edges still work
            a.compile(base=base, params={**POSE, 'height_cm': value})
        self.assertEqual(snapshot(a.lib), before)

    def test_proposal_byte_and_nesting_limits(self):
        a = self.env()
        base = a.base()
        raw = a.request(base)
        exact = raw + b' ' * (65536 - len(raw))
        self.assertEqual(len(exact), 65536)
        production_v2.compile_request_v2(a.lib, exact, base_scene=base, expected_base_revision=sha(base))
        with self.assertRaisesRegex(ValueError, 'invalid scene bytes'):
            production_v2.compile_request_v2(a.lib, exact + b' ', base_scene=base, expected_base_revision=sha(base))
        with self.assertRaises(ValueError):
            production_v2.compile_request_v2(a.lib, b'{"x":"' + b'a' * 10 ** 7 + b'"}', base_scene=base, expected_base_revision=sha(base))

        def nested(depth):
            inner = '0'
            for _ in range(depth - 1):
                inner = '{"a":%s}' % inner
            return json.dumps({**a.request_fields(base), 'params': None}).replace('"params": null', '"params": %s' % inner).encode()
        with self.assertRaises(ValueError) as at_limit:
            production_v2.compile_request_v2(a.lib, nested(16), base_scene=base, expected_base_revision=sha(base))
        self.assertNotIn('nesting limit', str(at_limit.exception))        # parsed fine, rejected later as a bad parameter object
        with self.assertRaisesRegex(ValueError, 'nesting limit'):
            production_v2.compile_request_v2(a.lib, nested(17), base_scene=base, expected_base_revision=sha(base))
        with self.assertRaises(ValueError):
            production_v2.compile_request_v2(a.lib, b'[' * 100000, base_scene=base, expected_base_revision=sha(base))

    def test_world_creation_bounds(self):
        a = self.env()
        before = snapshot(a.lib)
        bad = [dict(seed=-1, tile_size_mm=TILE), dict(seed=2 ** 32, tile_size_mm=TILE), dict(seed=True, tile_size_mm=TILE),
               dict(seed=1.0, tile_size_mm=TILE), dict(seed=1, tile_size_mm=world_tiles.MIN_TILE_MM - 1),
               dict(seed=1, tile_size_mm=world_tiles.MAX_TILE_MM + 1), dict(seed=1, tile_size_mm=True),
               dict(seed=1, tile_size_mm=float(TILE)), dict(seed=1, tile_size_mm=10 ** 30), dict(seed=1, tile_size_mm=None)]
        for kw in bad:
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                world_tiles.create(a.lib, 'edge', **kw)
        self.assertEqual(snapshot(a.lib), before)
        for index, kw in enumerate((dict(seed=0, tile_size_mm=world_tiles.MIN_TILE_MM), dict(seed=2 ** 32 - 1, tile_size_mm=world_tiles.MAX_TILE_MM))):
            self.assertTrue(world_tiles.create(a.lib, 'edge%d' % index, **kw)['revision_id'])
        for world in ('x' * 25, 'Edge', 'ed ge', '1edge', '', 'ｅdge', 'edge\n', 'ed\x00ge', None, 5, ['edge']):
            with self.subTest(world=world), self.assertRaises(ValueError):
                world_tiles.create(a.lib, world, seed=1, tile_size_mm=TILE)
        self.assertTrue(world_tiles.create(a.lib, 'x' * 24, seed=1, tile_size_mm=TILE))

    def test_world_count_limit(self):
        a, b = self.two()
        for n in range(128):
            world_tiles.create(a.lib, 'w%d' % n, seed=1, tile_size_mm=TILE)
        before = snapshot(a.lib)
        with self.assertRaisesRegex(ValueError, 'world count'):
            world_tiles.create(a.lib, 'one-too-many', seed=1, tile_size_mm=TILE)
        with self.assertRaisesRegex(ValueError, 'world count'):
            worlds.commit(a.lib, 'legacy', a.base(), expected_head=None)
        self.assertEqual(snapshot(a.lib), before)
        self.assertTrue(world_tiles.create(b.lib, 'one-too-many', seed=1, tile_size_mm=TILE))   # other tenant unaffected

    def test_revision_count_limit_stores_nothing_beyond_it(self):
        a = self.env()
        a.create('seed-world')
        for n in range(1023 - 1):
            a.lib._db.execute('INSERT INTO aip_revision VALUES(?,?,?)', ('tenant_a', '%064x' % (n + 1), b'{}'))
        head = a.create('last-one')                 # the 1024th revision is accepted
        self.assertEqual(len(snapshot(a.lib)['aip_revision']), 1024)
        before = snapshot(a.lib)
        with self.assertRaisesRegex(ValueError, 'revision count'):
            a.place('last-one', 'x', centre(0), head)
        with self.assertRaisesRegex(ValueError, 'revision count'):
            world_tiles.create(a.lib, 'nope', seed=1, tile_size_mm=TILE)
        with self.assertRaisesRegex(ValueError, 'revision count'):
            worlds.commit(a.lib, 'legacy', a.base(), expected_head=None)
        self.assertEqual(snapshot(a.lib), before)

    def test_asset_and_blob_count_limits(self):
        a = self.env()
        extra = 1024 - len(snapshot(a.lib)['aip_asset']) - 1
        for n in range(extra):
            a.lib._db.execute('INSERT INTO aip_asset VALUES(?,?,?)', ('tenant_a', '%064x' % (n + 1), b'{}'))
        args = dict(source='s', license_id='CC0-1.0', license_evidence=b'ev', tags=[], dependencies=[])
        a.lib.add('model', b'fits-in-the-last-slot', **args)
        before = snapshot(a.lib)
        with self.assertRaisesRegex(ValueError, 'asset count limit'):
            a.lib.add('model', b'one-too-many', **args)
        self.assertEqual(snapshot(a.lib), before)

    def test_storage_byte_and_blob_limits(self):
        a = self.env()
        used = a.lib._db.execute('SELECT COALESCE(SUM(length(bytes)),0) FROM aip_blob WHERE tenant=?', ('tenant_a',)).fetchone()[0]
        room = 16 * 1024 * 1024 - used
        a.lib._db.execute('INSERT INTO aip_blob VALUES(?,?,?)', ('tenant_a', '%064x' % 1, b'\0' * (room - 1000)))
        args = dict(source='s', license_id='CC0-1.0', license_evidence=b'e', tags=[], dependencies=[])
        before = snapshot(a.lib)
        with self.assertRaisesRegex(ValueError, 'tenant storage limit'):
            a.lib.add('model', b'p' * 2000, **args)
        self.assertEqual(snapshot(a.lib), before)
        a.lib.add('model', b'p' * 500, **args)       # payload 500 + evidence 1 byte fit exactly under the cap
        a.lib._db.execute('DELETE FROM aip_blob WHERE tenant=? AND digest=?', ('tenant_a', '%064x' % 1))
        b = self.env('tenant_b')
        for n in range(2048 - len(snapshot(b.lib)['aip_blob'])):
            b.lib._db.execute('INSERT INTO aip_blob VALUES(?,?,?)', ('tenant_b', '%064x' % (n + 10), b'x'))
        with self.assertRaisesRegex(ValueError, 'tenant storage limit'):
            b.lib.add('model', b'q', **args)

    def test_asset_field_limits_at_and_beyond(self):
        a = self.env()
        good = dict(source='s' * 256, license_id='L' * 128, license_evidence=b'e' * 8192, tags=['t%d' % i for i in range(16)],
                    dependencies=[])
        a.lib.add('model', b'p' * 65536, **good)
        before = snapshot(a.lib)
        for label, override in {'source': dict(source='s' * 257), 'licence id': dict(license_id='L' * 129), 'evidence': dict(license_evidence=b'e' * 8193),
                                'tags': dict(tags=['t%d' % i for i in range(17)]), 'empty evidence': dict(license_evidence=b''),
                                'payload': None, 'empty payload': None, 'non-printable source': dict(source='a\x00b'),
                                'licence chars': dict(license_id='bad id'), 'dependencies': dict(dependencies=[a.materials['top']] * 2),
                                'nine dependencies': dict(dependencies=['%064x' % i for i in range(9)])}.items():
            kw = {**good, **(override or {})}
            payload = b'p' * 65537 if label == 'payload' else b'' if label == 'empty payload' else b'p2'
            with self.subTest(case=label), self.assertRaises(ValueError):
                a.lib.add('model', payload, **kw)
        self.assertEqual(snapshot(a.lib), before)

    def test_tile_and_placement_limits_fail_before_any_tile_is_built(self):
        a = self.env()
        head = a.create()
        before = snapshot(a.lib)
        many_tiles = [a.spec('t%d' % i, centre(i % 9, i // 9)) for i in range(world_tiles.MAX_TILES + 1)]
        many_specs = [a.spec('p%d' % i, centre(i % 8, 0)) for i in range(world_tiles.MAX_PLACEMENTS + 1)]
        duplicated = [a.spec('same', centre(0)), a.spec('same', centre(1))]
        with mock.patch.object(world_tiles, 'build_tile', side_effect=AssertionError('built before the limit check')) as build:
            for label, specs in (('tiles', many_tiles), ('placements', many_specs), ('duplicates', duplicated)):
                with self.subTest(limit=label), self.assertRaises(ValueError):
                    world_tiles._apply(a.lib, 'w1', head, specs, {}, set())
            self.assertEqual(build.call_count, 0)
        self.assertEqual(snapshot(a.lib), before)

    def test_tile_node_budget_is_exact_two_mannequins_fit_a_third_does_not(self):
        a = self.env()
        head = a.create()
        head = a.place('w1', 'one', (2500, 5000, 0), head)['revision']['revision_id']
        done = a.place('w1', 'two', (5000, 5000, 0), head)['revision']
        self.assertEqual(done['tiles']['0,0']['estimate']['source_nodes'], production_v2.LIMITS['nodes'])     # exactly at the limit
        before = snapshot(a.lib)
        with self.assertRaises(ValueError):
            a.place('w1', 'three', (7500, 5000, 0), done['revision_id'])           # one node beyond the limit
        self.assertEqual(snapshot(a.lib), before)
        self.assertEqual(world_tiles.head(a.lib, 'w1'), done['revision_id'])
        a.place('w1', 'three', centre(1), done['revision_id'])                     # the neighbouring tile has its own budget

    def test_large_world_and_record_size_boundary(self):
        a = self.env()
        head = a.create()
        specs = [a.spec('i%d' % n, centre(n % 8, n // 8)) for n in range(36)]
        done = world_tiles._apply(a.lib, 'w1', head, specs, {}, set())['revision']
        self.assertEqual(done['totals']['tiles'], 36)
        self.assertLessEqual(len(canonical(done)), 60000)
        self.assertTrue(world_tiles.reconstruct(a.lib, done['revision_id'])['identical'])
        # MAX_TILES tiles: either committed under the 60000-byte record cap or refused with nothing stored.
        specs = [a.spec('k%d' % n, centre(n % 8, n // 8)) for n in range(world_tiles.MAX_TILES)]
        before = snapshot(a.lib)
        try:
            record = world_tiles._apply(a.lib, 'w1', done['revision_id'], specs, {}, set())['revision']
        except ValueError:
            self.assertEqual(snapshot(a.lib), before)
        else:
            self.assertLessEqual(len(canonical(record)), 60000)

    def test_placement_that_crosses_tile_edge_or_leaves_range_is_refused(self):
        a = self.env()
        head = a.create()
        before = snapshot(a.lib)
        for label, origin, kw in (('edge', (9500, 5000, 0), {}), ('scaled', (5000, 5000, 0), dict(scale_permille=10000)),
                                  ('range', (10 ** 8, 0, 0), {}), ('z range', (5000, 5000, 2_000_000), {}),
                                  ('float', (5000.0, 5000, 0), {}), ('bool', (True, 5000, 0), {})):
            with self.subTest(case=label), self.assertRaises(ValueError):
                a.place('w1', 'x', origin, head, **kw)
        self.assertEqual(snapshot(a.lib), before)

    def test_lod_policy_and_apply_lod_reject_bad_shapes(self):
        a = self.env()
        record = a.world_of(2)[-1]
        for kw in (dict(detail_within_mm=0, proxy_within_mm=5), dict(detail_within_mm=True, proxy_within_mm=5),
                   dict(detail_within_mm=10, proxy_within_mm=5), dict(detail_within_mm=1.5, proxy_within_mm=5)):
            with self.assertRaises(ValueError):
                world_tiles.lod_policy(record, (0, 0), **kw)
        for camera in ((0.5, 0), (True, 0), (0,), 'ab', None):
            with self.assertRaises(ValueError):
                world_tiles.lod_policy(record, camera, detail_within_mm=1, proxy_within_mm=2)
        policy = world_tiles.lod_policy(record, (0, 0), detail_within_mm=10 ** 40, proxy_within_mm=10 ** 41)
        self.assertEqual(set(policy.values()), {'detail'})
        before = snapshot(a.lib)
        for bad in ({'0,0': 'ultra'}, {'0,0': None}, {'9,9': 'detail'}, [], None, {'0,0': ['detail']}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                world_tiles.apply_lod(a.lib, 'w1', bad, expected_head=record['revision_id'])
        self.assertEqual(snapshot(a.lib), before)


# ===================================================================== 5. poisoning
class Poisoning(Case):
    NAN, INF = float('nan'), float('inf')

    def raw(self, a, base, field, value, nested=None):
        fields = a.request_fields(base)
        if nested:
            fields[field] = {**fields[field], nested: value}
        else:
            fields[field] = value
        return json.dumps(fields, allow_nan=True, separators=(',', ':')).encode()

    def refused(self, a, base, raw, message=None):
        before = snapshot(a.lib)
        with self.assertRaises(ValueError) as caught:
            production_v2.compile_request_v2(a.lib, raw, base_scene=base, expected_base_revision=sha(base))
        self.assertEqual(snapshot(a.lib), before)
        return caught.exception

    def test_type_confusion_in_every_request_field(self):
        a = self.env()
        base = a.base()
        poison = [True, False, 1.5, 2.0, '1', None, [], {}, -1, 2 ** 40, 10 ** 30, self.NAN, self.INF, -self.INF, [1], {'a': 1}]
        targets = [('seed', None), ('yaw_quarter_turns', None), ('scale_permille', None), ('lod', None), ('instance_id', None),
                   ('origin_mm', None), ('params', 'height_cm'), ('params', 'mirror'), ('params', 'build'), ('generator_asset', None),
                   ('materials', 'body'), ('base_revision_digest', None), ('schema', None)]
        for field, nested in targets:
            for value in poison:
                if (field, nested) == ('params', 'mirror') and type(value) is bool:
                    continue                                   # a boolean is the one valid value there
                with self.subTest(field=field, nested=nested, value=repr(value)):
                    self.refused(a, base, self.raw(a, base, field, value, nested))

    def test_numeric_edge_values_that_are_valid_still_work(self):
        a = self.env()
        base = a.base()
        for override in (dict(seed=0), dict(seed=2 ** 32 - 1), dict(yaw_quarter_turns=0), dict(yaw_quarter_turns=3), dict(origin_mm=[1000, -1000, 0])):
            with self.subTest(override=override):
                self.assertFalse(a.compile(base=base, **override)['execution_authorized'])
        for override in (dict(scale_permille=1), dict(scale_permille=10000)):       # extreme scales may only fail by a real budget/footprint rule
            try:
                a.compile(base=base, **override)
            except ValueError as error:
                self.assertNotIn('seed', str(error))
        for seed in (-1, 2 ** 32, 2 ** 53):
            with self.assertRaises(ValueError):
                a.compile(base=base, seed=seed)

    def test_non_finite_and_overlong_json_numbers(self):
        a = self.env()
        base = a.base()
        template = canonical(a.request_fields(base, seed=999)).decode()
        for literal in ('NaN', 'Infinity', '-Infinity', '1e999', '-1e999', '1' + '0' * 60, '0.' + '1' * 80, '12345678901234567890', '9007199254740993',
                        '1E5', '1e2', '00', '+1', '0x10', '.5', '1.', '-', ''):
            raw = template.replace('"seed":999', '"seed":%s' % literal).encode()
            self.assertNotEqual(raw, template.encode())
            with self.subTest(literal=literal):
                self.refused(a, base, raw)

    def test_duplicate_keys_anywhere_in_a_proposal(self):
        a = self.env()
        base = a.base()
        template = canonical(a.request_fields(base)).decode()
        for label, edit in {'top level': lambda t: t[:-1] + ',"seed":8}', 'params': lambda t: t.replace('"mirror":false', '"mirror":false,"mirror":true', 1),
                            'materials': lambda t: t.replace('"body":"%s"' % a.materials['body'], '"body":"%s","body":"%s"' % ((a.materials['body'],) * 2), 1),
                            'schema': lambda t: t.replace('"schema":"%s"' % production_v2.SCHEMA, '"schema":"x","schema":"%s"' % production_v2.SCHEMA, 1),
                            'escaped key': lambda t: t[:-1] + ',"se\\u0065d":8}'}.items():
            raw = edit(template).encode()
            self.assertNotEqual(raw.decode(), template, label)
            with self.subTest(case=label):
                self.assertEqual(str(self.refused(a, base, raw)), 'duplicate key')
        for raw in (b'{"a":1,"a":2}', b'{"schema":"x","schema":"y"}'):
            with self.assertRaises(ValueError):
                pipeline.draft(a.lib, raw, base_scene=base, mix_job=SimpleNamespace(division='d', input_tokens_ceiling=1, output_tokens_ceiling=1))

    def test_unicode_lookalikes_and_control_characters_in_identifiers(self):
        a = self.env()
        base = a.base()
        names = ['ｕnit', 'unіt', 'unit\u200b', 'unit\n', 'unit\x00', ' unit', 'unit ', 'ünit', 'un\u0131t', 'unit\u202e', 'un-it\u2028', '１unit',
                 '_unit', 'u' * 49, '', 'unit\ud800'.encode('utf-8', 'surrogatepass').decode('utf-8', 'replace')]
        for name in names:
            with self.subTest(name=name), self.assertRaises(ValueError):
                a.compile(base=base, instance_id=name)
        a.compile(base=base, instance_id='u' * 48)                 # the documented maximum is accepted
        head = a.create()
        for name in names:
            with self.subTest(world_instance=name), self.assertRaises(ValueError):
                a.place('w1', name, centre(0), head)
        for tag in ('tаg', 'TAG', 'tag\n', 'ｔag', 'tag!', '', '1tag'):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                a.lib.add('model', b'p', source='s', license_id='CC0-1.0', license_evidence=b'e', tags=[tag], dependencies=[])
        for lookalike in ('٠' * 64, '０' * 64, 'A' * 64, 'a' * 63 + 'ａ', ('a' * 64) + '\n', ' ' + 'a' * 63, 'a' * 65):
            with self.subTest(asset_id=lookalike), self.assertRaises(ValueError):
                a.lib.get(lookalike)
            self.assertFalse(valid_id(lookalike))
        for reason in ('', 'x' * 161, 'multi\nline', 'ünïcode', ' leading', None, 7, b'bytes', 'tab\there'):
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                a.lib.revoke(a.materials['accent'], reason=reason, curator_authorized=True)
        self.assertEqual(snapshot(a.lib)['aip_revoked'], [])

    def test_generator_names_outside_the_closed_allowlist_are_never_enabled(self):
        a = self.env()
        before = snapshot(a.lib)
        allowed = next(iter(generators.GENERATORS))
        bad_ops = ['os.system', '../core', 'core', 'GENERATORS', '__import__("os")', allowed + ' ', allowed.upper(), allowed.replace('.v1', '.v2'),
                   '', 'character_mannequin', 'city_rows.v1', 'megacity_district.v1\n', 'ｃharacter_mannequin.v1', None, 7, True, ['x'], {'op': 'x'}]
        for op in bad_ops:
            for version in (generators.RECIPE_VERSION, '1.0.0', 2, None):
                with self.subTest(op=op, version=version), self.assertRaises(ValueError):
                    a.lib.add_recipe('generator', {'op': op, 'version': version}, tags=[], dependencies=[], curator_authorized=True)
        for data in ({'op': OP}, {'version': generators.RECIPE_VERSION}, {'op': OP, 'version': generators.RECIPE_VERSION, 'cmd': 'rm'},
                     {}, {'op': OP, 'version': generators.RECIPE_VERSION, 'module': 'os'}):
            with self.assertRaises(ValueError):
                a.lib.add_recipe('generator', data, tags=[], dependencies=[], curator_authorized=True)
        for non_dict in ([], 'x', None, 5, b'{}'):
            with self.assertRaises(ValueError):
                a.lib.add_recipe('generator', non_dict, tags=[], dependencies=[], curator_authorized=True)
        for kind in ('texture', 'model', 'script', '', None, 'generator\n', 'GENERATOR', ['generator'], 'character', 'hdri'):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                a.lib.add_recipe(kind, generators.recipe(OP), tags=[], dependencies=[], curator_authorized=True)
        with self.assertRaises(ValueError):
            generators.recipe('os.system')
        self.assertEqual(snapshot(a.lib), before)
        self.assertEqual(set(generators.GENERATORS), {m.OP for m in generators._MODULES})
        names = {Path(m.__file__).stem for m in generators._MODULES}
        self.assertLessEqual(names, set(generators._NAMES))
        self.assertEqual(sorted(generators.capabilities()['generators']), sorted(generators.GENERATORS))

    def test_curator_flag_must_be_exactly_true(self):
        a = self.env()
        model = a.lib.add('model', build_glb(TETRA_P, TETRA_I), source='s', license_id='CC0-1.0', license_evidence=b'e', tags=[],
                          dependencies=[])['asset_id']
        before = snapshot(a.lib)
        for flag in (False, None, 1, 'true', 'True', [], {}, 1.0, object(), 'curator'):
            with self.subTest(flag=repr(flag)):
                with self.assertRaises(ValueError):
                    a.lib.revoke(a.materials['accent'], reason='x', curator_authorized=flag)
                with self.assertRaises(ValueError):
                    a.lib.add_recipe('generator', generators.recipe('terrain_tile.v1'), tags=[], dependencies=[], curator_authorized=flag)
                with self.assertRaises(ValueError):
                    a.lib.convert_model(model, curator_authorized=flag)
        self.assertEqual(snapshot(a.lib), before)

    def test_proposal_fields_may_not_carry_extra_or_missing_keys(self):
        a = self.env()
        base = a.base()
        fields = a.request_fields(base)
        for key in fields:
            with self.subTest(missing=key):
                self.refused(a, base, canonical({k: v for k, v in fields.items() if k != key}))
        for extra in ({'tenant': 'tenant_b'}, {'path': '/etc/passwd'}, {'provider': 'x'}, {'cost': 0}, {'execution_authorized': True},
                      {'commercial_approved': True}, {'__proto__': {}}, {'url': 'http://example.invalid'}):
            with self.subTest(extra=list(extra)):
                self.refused(a, base, canonical({**fields, **extra}))
        for raw in (b'', b'[]', b'null', b'"x"', b'1', b'{}', b'\xef\xbb\xbf{}', b'{"a":', 'text', None, bytearray(b'{}'), 12):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                production_v2.compile_request_v2(a.lib, raw, base_scene=base, expected_base_revision=sha(base))

    def test_material_roles_must_be_exact_material_assets(self):
        a = self.env()
        base = a.base()
        model = a.lib.add('model', build_glb(TETRA_P, TETRA_I), source='s', license_id='CC0-1.0', license_evidence=b'e', tags=[],
                          dependencies=[])['asset_id']
        texture = a.lib.add('texture', b'opaque', source='s', license_id='CC0-1.0', license_evidence=b'e', tags=[], dependencies=[])['asset_id']
        roles = dict(a.materials)
        cases = {'generator asset as material': a.generator, 'quarantined model': model, 'quarantined texture': texture,
                 'unknown id': '0' * 64, 'malformed id': 'xyz', 'none': None, 'int': 7, 'list': [a.materials['top']],
                 'uppercase id': a.materials['top'].upper()}
        for label, value in cases.items():
            with self.subTest(case=label):
                self.refused(a, base, a.request(base, materials={**roles, 'accent': value}))
        for label, mats in {'missing role': {k: v for k, v in roles.items() if k != 'accent'}, 'extra role': {**roles, 'bonus': roles['accent']},
                            'not an object': list(roles.values()), 'empty': {}, 'renamed': {('x' + k): v for k, v in roles.items()}}.items():
            with self.subTest(case=label):
                self.refused(a, base, a.request(base, materials=mats))
        with self.subTest(case='material as generator'):
            self.refused(a, base, a.request(base, generator_asset=a.materials['top']))
        for label, generator in {'quarantined model': model, 'unknown': '0' * 64}.items():
            with self.subTest(case='generator ' + label):
                self.refused(a, base, a.request(base, generator_asset=generator))
        a.compile(base=base, materials={role: a.materials['top'] for role in roles})        # same asset for every role is fine

    def test_legacy_and_typed_recipes_cannot_stand_in_for_each_other(self):
        a = self.env()
        base = a.base()
        legacy = a.lib.add('generator', canonical({'op': 'city_rows.v1', 'version': '1.0.0'}), source='s', license_id=LICENSE,
                           license_evidence=b'fixture only', tags=[], dependencies=[], synthetic=True)['asset_id']
        self.refused(a, base, a.request(base, generator_asset=legacy))
        fields = dict(schema='musitu.studio.asset-proposal.v1', base_revision_digest=sha(base), generator_asset=a.generator,
                      instance_id='rows_one', material_assets=[a.materials['body'], a.materials['accent']], rows=1, columns=1,
                      spacing_m=8, seed=1, lod='proxy', origin_m=[0, 0, 0])
        with self.assertRaises(ValueError):
            production.compile_request(a.lib, canonical(fields), base_scene=base, expected_base_revision=sha(base))
        for bad in ({'rows': 0}, {'rows': 7}, {'columns': 9}, {'spacing_m': 3}, {'spacing_m': 21}, {'rows': True}, {'seed': 2 ** 32}, {'lod': 'impostor'},
                    {'spacing_m': 8.0}, {'origin_m': [2000, 0, 0]}, {'material_assets': [a.materials['body']]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                production.compile_request(a.lib, canonical({**fields, 'generator_asset': legacy, **bad}), base_scene=base,
                                           expected_base_revision=sha(base))

    def test_legacy_registry_rejects_unlisted_generators_and_kinds(self):
        a = self.env()
        before = snapshot(a.lib)
        for payload in ({'op': 'os.system', 'version': '1.0.0'}, {'op': 'city_rows.v1', 'version': '2.0.0'}, {'op': 'city_rows.v1'},
                        {'op': 'city_rows.v1', 'version': '1.0.0', 'extra': 1}, {'op': ['city_rows.v1'], 'version': '1.0.0'}):
            with self.assertRaises(ValueError):
                a.lib.add('generator', canonical(payload), source='s', license_id=LICENSE, license_evidence=b'e', tags=[], dependencies=[], synthetic=True)
        for kind in ('model', 'texture', 'vehicle', 'audio'):
            with self.assertRaises(ValueError):
                a.lib.add(kind, b'{}', source='s', license_id=LICENSE, license_evidence=b'e', tags=[], dependencies=[], synthetic=True)
        with self.assertRaises(ValueError):          # synthetic needs the synthetic licence
            a.lib.add('material', canonical(fixture_material(0)), source='s', license_id='MIT', license_evidence=b'e', tags=[], dependencies=[], synthetic=True)
        self.assertEqual(snapshot(a.lib), before)

    def test_quarantined_and_revoked_assets_are_never_resolvable_as_recipes(self):
        a = self.env()
        model = a.lib.add('model', build_glb(TETRA_P, TETRA_I), source='s', license_id='CC0-1.0', license_evidence=b'e', tags=['fx'],
                          dependencies=[])['asset_id']
        a.lib.convert_model(model, curator_authorized=True)
        self.assertEqual(a.lib.status(model), 'QUARANTINED')
        for call in (lambda: a.lib.resolve(model), lambda: a.lib.resolve_recipe(model)):
            with self.assertRaises(ValueError):
                call()
        self.assertNotIn(model, [r['asset_id'] for r in a.lib.discover('model', ['fx'])])
        with self.assertRaises(ValueError):          # a quarantined asset cannot be the dependency of a qualified one
            a.lib.add('material', canonical(fixture_material(9)), source='s', license_id=LICENSE, license_evidence=b'e', tags=[],
                      dependencies=[model], synthetic=True)
        with self.assertRaises(ValueError):
            a.lib.add_recipe('material', fixture_material(9), tags=[], dependencies=[model], curator_authorized=True)

    def test_dependency_chain_depth_is_bounded(self):
        a = self.env()
        chain, previous = [], []
        for level in range(18):
            data = fixture_material(0)
            data['roughness'] = round(0.01 * (level + 1), 2)
            record = a.lib.add('material', canonical(data), source='chain', license_id=LICENSE, license_evidence=b'fixture only',
                               tags=[], dependencies=previous, synthetic=True)
            chain.append(record['asset_id'])
            previous = [record['asset_id']]
        for depth in (1, 8, 16):
            a.lib.resolve_recipe(chain[depth - 1])
            a.lib.resolve(chain[depth - 1])
        for depth in (17, 18):
            with self.subTest(depth=depth):
                with self.assertRaisesRegex(ValueError, 'dependency bound/cycle'):
                    a.lib.resolve_recipe(chain[depth - 1])
                with self.assertRaisesRegex(ValueError, 'dependency bound/cycle'):
                    a.lib.resolve(chain[depth - 1])
        self.assertNotIn(chain[16], [r['asset_id'] for r in a.lib.discover('material', [])])

    def test_dependency_cycles_and_diamonds(self):
        a = self.env()
        x, y, z = ('%064x' % n for n in (1, 2, 3))
        graph = {x: [y], y: [z], z: [x]}
        records = {k: {'asset_id': k, 'tenant': 'tenant_a', 'kind': 'material', 'status': 'OFFLINE_FIXTURE_ONLY', 'dependencies': v,
                       'license_id': LICENSE, 'commercial_approved': False} for k, v in graph.items()}
        with mock.patch.object(a.lib, 'get', side_effect=lambda key: records[key]):
            for call in (lambda: a.lib.resolve_recipe(x), lambda: a.lib.resolve(x), lambda: a.lib._active_tree(y)):
                with self.assertRaisesRegex(ValueError, 'dependency bound/cycle'):
                    call()
            records[x]['dependencies'] = [x]          # self loop
            with self.assertRaisesRegex(ValueError, 'dependency bound/cycle'):
                a.lib._active_tree(x)
        # A diamond is not a cycle.
        top = a.materials['body']
        base = a.lib.add('material', canonical(fixture_material(7)), source='s', license_id=LICENSE, license_evidence=b'fixture only', tags=[],
                         dependencies=[], synthetic=True)['asset_id']
        left = a.lib.add('material', canonical(fixture_material(8)), source='s', license_id=LICENSE, license_evidence=b'fixture only', tags=[],
                         dependencies=[base], synthetic=True)['asset_id']
        right = a.lib.add('material', canonical(fixture_material(9)), source='s', license_id=LICENSE, license_evidence=b'fixture only', tags=[],
                          dependencies=[base], synthetic=True)['asset_id']
        apex = a.lib.add('material', canonical(fixture_material(10)), source='s', license_id=LICENSE, license_evidence=b'fixture only', tags=[],
                         dependencies=[left, right], synthetic=True)['asset_id']
        self.assertEqual(a.lib._active_tree(apex), {base, left, right, apex})
        a.lib.resolve_recipe(apex)
        a.lib.revoke(base, reason='withdrawn', curator_authorized=True)
        for node in (left, right, apex):
            with self.assertRaisesRegex(ValueError, 'revoked'):
                a.lib.resolve_recipe(node)
        a.lib.resolve_recipe(top)                      # unrelated assets stay usable

    def test_hostile_tamper_of_an_asset_record_or_blob_closes_resolution(self):
        a = self.env()
        asset = a.materials['accent']
        record = self.raw_row(a.lib, 'aip_asset', 'id', asset)
        mutations = {'status': record.replace(b'OFFLINE_FIXTURE_ONLY', b'QUARANTINED'), 'commercial': record.replace(b'"commercial_approved":false', b'"commercial_approved":true'),
                     'licence': record.replace(LICENSE.encode(), b'MIT'), 'dependency': record.replace(b'"dependencies":[]', b'"dependencies":["%s"]' % (b'0' * 64)),
                     'tenant': record.replace(b'tenant_a', b'tenant_b'), 'empty': b'', 'str': record.decode()}
        for label, data in mutations.items():
            a.lib._db.execute('UPDATE aip_asset SET record=? WHERE tenant=? AND id=?', (data, 'tenant_a', asset))
            for call in (lambda: a.lib.get(asset), lambda: a.lib.resolve_recipe(asset), lambda: a.lib.resolve(asset), lambda: a.compile()):
                with self.subTest(tamper=label), self.assertRaises(ValueError):
                    call()
        a.lib._db.execute('UPDATE aip_asset SET record=? WHERE tenant=? AND id=?', (record, 'tenant_a', asset))
        a.compile()
        content = parse_scene(record)['content_sha256']
        original = a.lib._readblob(content)
        a.lib._db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?', (original.replace(b'0.', b'1.', 1), 'tenant_a', content))
        with self.assertRaises(ValueError):
            a.compile()

    def test_forged_receipt_does_not_qualify_a_quarantined_asset(self):
        a = self.env()
        junk = a.lib.add('generator', canonical({'op': 'os.system', 'version': '2.0.0'}), source='s', license_id=LICENSE,
                         license_evidence=b'e', tags=[], dependencies=[])['asset_id']     # stored quarantined, never validated
        self.assertEqual(a.lib.status(junk), 'QUARANTINED')
        for call in (lambda: a.lib.resolve_recipe(junk), lambda: a.lib.resolve(junk), lambda: a.compile(generator_asset=junk)):
            with self.assertRaises(ValueError):
                call()
        record = a.lib.get(junk)
        body = {'schema': 'musitu.studio.asset-receipt.v1', 'tenant': 'tenant_a', 'asset_id': junk, 'profile': 'typed-recipe/2',
                'asset_content_sha256': record['content_sha256'], 'execution_authorized': False, 'commercial_approved': False,
                'kind': 'generator', 'validator': 'x', 'qualification': 'OFFLINE_RECIPE_QUALIFIED', 'license_id': LICENSE}
        body['receipt_sha256'] = digest(body)
        blob = a.lib._storeblob(canonical(body))
        a.lib._db.execute('INSERT INTO aip_receipt VALUES(?,?,?,?)', ('tenant_a', junk, 'typed-recipe/2', blob))
        self.assertEqual(a.lib.status(junk), 'OFFLINE_RECIPE_QUALIFIED')      # the receipt is well formed ...
        for call in (lambda: a.lib.resolve_recipe(junk), lambda: a.compile(generator_asset=junk)):
            with self.assertRaises(ValueError):                              # ... but the payload is re-validated on every use
                call()

    def test_seeded_mutation_fuzz_of_proposals_only_ever_fails_closed(self):
        a = self.env()
        base = a.base()
        valid = a.request_fields(base)
        poison = [True, False, None, 0, 1, -1, 2 ** 31, 2 ** 53, 1.5, float('nan'), 'x', '', 'a' * 100, [], {}, [0, 0, 0], {'a': {'b': []}}, '\u202e', '0' * 64]
        paths = [('seed',), ('lod',), ('instance_id',), ('origin_mm',), ('origin_mm', 0), ('origin_mm', 2), ('yaw_quarter_turns',), ('scale_permille',),
                 ('params', 'height_cm'), ('params', 'build'), ('params', 'pose'), ('params', 'mirror'), ('materials', 'body'), ('materials', 'top'),
                 ('generator_asset',), ('base_revision_digest',), ('schema',)]
        before = snapshot(a.lib)
        accepted = 0
        for _ in range(300):
            fields = copy.deepcopy(valid)
            for _ in range(self.rng.randint(1, 3)):
                path = self.rng.choice(paths)
                holder = fields
                for step in path[:-1]:
                    holder = holder[step]
                holder[path[-1]] = copy.deepcopy(self.rng.choice(poison))
            raw = json.dumps(fields, allow_nan=True).encode()
            try:
                review = production_v2.compile_request_v2(a.lib, raw, base_scene=base, expected_base_revision=sha(base))
            except ValueError:
                continue
            accepted += 1
            self.assertFalse(review['execution_authorized'])          # any accepted mutation is still only a draft
            self.assertFalse(review['commercial_approved'])
            compile_scene(review['scene_bytes'])
        self.assertLess(accepted, 150)
        self.assertEqual(snapshot(a.lib), before)

    def test_seeded_world_placement_fuzz_never_corrupts_the_world(self):
        a = self.env()
        head = a.create()
        head = a.place('w1', 'seedling', centre(0), head)['revision']['revision_id']
        baseline = snapshot(a.lib)
        poison = [True, None, -1, 2 ** 40, 1.5, 'x', [], {}, [0, 0, 0], {'k': 1}, '0' * 64]
        keys = sorted(world_tiles.PLACEMENT_FIELDS)
        for _ in range(120):
            spec = a.spec('fz', centre(1))
            for _ in range(self.rng.randint(1, 2)):
                spec[self.rng.choice(keys)] = copy.deepcopy(self.rng.choice(poison))
            try:
                world_tiles.place(a.lib, 'w1', spec, expected_head=head)
            except (ValueError, TypeError):          # TypeError: see test_untyped_placement_fields_leak_type_errors
                self.assertEqual(snapshot(a.lib), baseline)
                continue
            self.fail('a mutated placement was accepted: %r' % (spec,))
        self.assertEqual(world_tiles.head(a.lib, 'w1'), head)
        self.assertTrue(world_tiles.reconstruct(a.lib, head)['identical'])

    def test_untyped_placement_fields_leak_type_errors_but_still_fail_closed(self):
        """Limitation, not a safety break: footprint() runs before the field checks, so None/str yaw or scale raise TypeError.

        The failure is still closed (nothing stored, head unchanged); callers that only catch ValueError would crash.
        """
        a = self.env()
        head = a.create()
        before = snapshot(a.lib)
        kinds = set()
        for field, value in (('yaw_quarter_turns', None), ('yaw_quarter_turns', 'x'), ('scale_permille', None), ('scale_permille', 'x'),
                             ('yaw_quarter_turns', 1.5), ('scale_permille', 0), ('yaw_quarter_turns', 7)):
            with self.subTest(field=field, value=value):
                try:
                    a.place('w1', 'x', centre(0), head, **{field: value})
                except (ValueError, TypeError) as error:
                    kinds.add('ValueError' if isinstance(error, ValueError) else type(error).__name__)
                else:
                    self.fail('accepted')
                self.assertEqual(snapshot(a.lib), before)
        self.assertEqual(kinds, {'ValueError', 'TypeError'})       # the untyped fields leak TypeError; the rest are rejected cleanly

    def test_seeded_glb_mutation_fuzz_leaves_no_partial_receipts(self):
        a = self.env()
        seeds = [build_glb(TETRA_P, TETRA_I)]
        converted = failed = 0
        for _ in range(120):
            raw = bytearray(self.rng.choice(seeds))
            for _ in range(self.rng.randint(1, 3)):
                position = self.rng.randrange(len(raw))
                raw[position] ^= 1 << self.rng.randrange(8)
            asset = a.lib.add('model', bytes(raw), source='fuzz', license_id='CC0-1.0', license_evidence=b'e', tags=[], dependencies=[])['asset_id']
            before = snapshot(a.lib)
            try:
                a.lib.convert_model(asset, curator_authorized=True)
            except ValueError:
                failed += 1
                self.assertEqual(snapshot(a.lib), before)
                self.assertEqual(a.lib.receipt_profiles(asset), [])
            else:
                converted += 1
                self.assertEqual(a.lib.status(asset), 'QUARANTINED')
                self.assertTrue(a.lib.mesh(asset)['mesh_sha256'])
        self.assertGreater(failed, 0)
        self.assertGreater(converted + failed, 100)


# ===================================================================== placement geometry, stage and mesh receipts
class GeometryAndReceipts(Case):
    def test_same_tile_collisions_are_symmetric_and_touching_is_not_overlap(self):
        for first, second in (('aaa', 'zzz'), ('zzz', 'aaa')):
            with self.subTest(first=first):
                a = self.env(path=Path(self.tmp.name) / ('sym_%s.db' % first))
                head = a.place('w1', first, (4500, 5000, 0), a.create())['revision']['revision_id']
                before = snapshot(a.lib)
                with self.assertRaisesRegex(ValueError, 'placement collision'):
                    a.place('w1', second, (5500, 5000, 0), head)                 # footprints overlap by ~0.4 m
                self.assertEqual(snapshot(a.lib), before)
        a = self.env(path=Path(self.tmp.name) / 'touch.db')
        head = a.place('w1', 'left', (3000, 5000, 0), a.create())['revision']['revision_id']
        width = 2 * 967                                                           # footprint half width of the mannequin, millimetres
        a.place('w1', 'right', (3000 + width, 5000, 0), head)                     # edges touch exactly: allowed

    def test_occupancy_input_is_validated_and_bounded(self):
        a = self.env()
        base = a.base()
        rect = lambda *r: {'instance_id': 'o', 'layer': 'ground', 'rect_mm': list(r)}  # noqa: E731
        good = [rect(-2000, -2000, 2000, 2000)]
        with self.assertRaisesRegex(ValueError, 'placement collision'):
            production_v2.compile_request_v2(a.lib, a.request(base), base_scene=base, expected_base_revision=sha(base), occupied=good)
        other_layer = [{**good[0], 'layer': 'structure'}]
        production_v2.compile_request_v2(a.lib, a.request(base), base_scene=base, expected_base_revision=sha(base), occupied=other_layer)
        production_v2.compile_request_v2(a.lib, a.request(base), base_scene=base, expected_base_revision=sha(base), occupied=[rect(967, -967, 2000, 967)])
        bad = {'too many': [rect(5000 + i, 5000, 5001 + i, 5001) for i in range(257)], 'not a list': 'x', 'extra key': [{**good[0], 'tenant': 'x'}],
               'missing key': [{'layer': 'ground', 'rect_mm': [0, 0, 1, 1]}], 'bad layer': [{**good[0], 'layer': 'space'}],
               'bool coordinate': [rect(True, 0, 5, 5)], 'float coordinate': [rect(0.5, 0, 5, 5)], 'inverted': [rect(5, 5, 0, 0)],
               'empty rect': [rect(0, 0, 0, 5)], 'three numbers': [rect(0, 0, 5)], 'bad id': [{**good[0], 'instance_id': '1x'}],
               'entry not dict': ['x'], 'none': None}
        for label, occupied in bad.items():
            with self.subTest(case=label), self.assertRaises(ValueError):
                production_v2.compile_request_v2(a.lib, a.request(base), base_scene=base, expected_base_revision=sha(base), occupied=occupied)

    def test_world_extremes_either_commit_exactly_or_fail_closed(self):
        a = self.env()
        for index, (tile_size, origin) in enumerate(((world_tiles.MIN_TILE_MM, (-10_000_000 + 5_000, 9_995_000, 0)),
                                                     (world_tiles.MAX_TILE_MM, (-10_000_000 + 200_000, 10_000_000 - 200_000, 0)),
                                                     (world_tiles.MAX_TILE_MM, (200_000, 200_000, 0)), (TILE, (-5_000, -5_000, 0)))):
            world = 'ext%d' % index
            head = world_tiles.create(a.lib, world, seed=1, tile_size_mm=tile_size)['revision_id']
            record = world_tiles.place(a.lib, world, a.spec('far', origin), expected_head=head)['revision']
            self.assertEqual(len(record['tiles']), 1)
            key = next(iter(record['tiles']))
            expected = world_tiles.tile_of(origin, tile_size)
            self.assertEqual(key, '%d,%d' % expected)
            self.assertTrue(world_tiles.reconstruct(a.lib, record['revision_id'])['identical'])
            self.assertEqual(compile_scene(a.lib._readblob(record['tiles'][key]['scene_blob']))['scene_id'][:len(world)], world)
        head = world_tiles.create(a.lib, 'beyond', seed=1, tile_size_mm=TILE)['revision_id']
        before = snapshot(a.lib)
        for origin in ((10_000_001, 0, 0), (0, -10_000_001, 0), (0, 0, 10_000_001), (2 ** 62, 0, 0), (0, 0, 1_000_001), (0, 0, -1_000_001)):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                a.place('beyond', 'x', origin, head)
        self.assertEqual(snapshot(a.lib), before)

    def test_tile_keys_and_scene_ids_cannot_collide_across_tiles(self):
        a = self.env()
        head = a.create('w')
        ids = set()
        for n, (i, j) in enumerate(((1, 23), (12, 3), (-1, 2), (1, -2), (0, 0), (-12, -3))):
            head = world_tiles.place(a.lib, 'w', a.spec('p%d' % n, centre(i, j)), expected_head=head)['revision']['revision_id']
        record = world_tiles.read(a.lib, head)
        for key, tile in record['tiles'].items():
            ids.add(compile_scene(a.lib._readblob(tile['scene_blob']))['scene_id'])
        self.assertEqual(len(ids), len(record['tiles']))

    def test_stage_rejects_degenerate_hostile_and_oversized_bounds(self):
        ok = ((-1, -1, 0), (1, 1, 2))
        compile_scene(stage.build('stage_ok', 1, ok))
        nan, inf = float('nan'), float('inf')
        hostile = {'zero size': ((0, 0, 0), (0, 0, 0)), 'inverted': ((1, 1, 1), (0, 0, 0)), 'nan': ((nan, 0, 0), (1, 1, 1)), 'inf': ((-inf, 0, 0), (inf, 1, 1)),
                   'huge': ((-1e9, -1e9, 0), (1e9, 1e9, 1e9)), 'too wide': ((-800, -800, 0), (800, 800, 10)), 'high': ((0, 0, 995), (1, 1, 999)),
                   'strings': (('a', 0, 0), ('b', 1, 1)), 'none': (None, None), 'wrong arity': ((0, 0), (1, 1))}
        for label, bounds in hostile.items():
            with self.subTest(bounds=label), self.assertRaises((ValueError, TypeError, IndexError)):      # IndexError: wrong arity leaks
                stage.build('stage_bad', 1, bounds)
        for label, kw in {'view': dict(view='orbit'), 'lens bool': dict(lens_mm=True), 'lens low': dict(lens_mm=9), 'lens high': dict(lens_mm=201),
                          'lens float': dict(lens_mm=35.0), 'softbox bool': dict(softbox_strength=True), 'softbox zero': dict(softbox_strength=0),
                          'softbox nan': dict(softbox_strength=nan), 'softbox big': dict(softbox_strength=11), 'fps bool': dict(fps=True),
                          'fps zero': dict(fps=0), 'fps 61': dict(fps=61), 'end tick 25': dict(end_tick=25), 'end tick 0': dict(end_tick=0)}.items():
            with self.subTest(option=label), self.assertRaises(ValueError):
                stage.build('stage_bad', 1, ok, **kw)
        for scene_id in ('', '1x', 'x' * 49, 'a b', 'ａ', 'a\n', None, 5):
            with self.subTest(scene_id=scene_id), self.assertRaises(ValueError):
                stage.build(scene_id, 1, ok)
        for seed in (-1, 2 ** 32, True, 1.0, None, '1'):
            with self.subTest(seed=seed), self.assertRaises(ValueError):
                stage.build('stage_bad', seed, ok)
        self.assertEqual(stage.build('stage_ok', 1, ok), stage.build('stage_ok', 1, ((-1, -1, 0), (1, 1, 2))))

    def test_seeded_random_stage_bounds_always_yield_a_valid_scene_or_a_clean_refusal(self):
        accepted = refused = 0
        for _ in range(150):
            lo = [self.rng.uniform(-300, 300) for _ in range(3)]
            hi = [l + self.rng.choice((0.001, 0.5, 5, 60, 400, 900)) * self.rng.random() for l in lo]
            try:
                raw = stage.build('stage_rnd', self.rng.randrange(2 ** 32), (lo, hi), view=self.rng.choice(sorted(stage.VIEWS)),
                                  lens_mm=self.rng.choice((10, 35, 85, 200)))
            except ValueError:
                refused += 1
                continue
            accepted += 1
            self.assertFalse(compile_scene(raw)['execution_authorized'])
        self.assertGreater(accepted, 20)
        self.assertGreater(refused, 5)

    def test_mesh_receipts_and_blobs_cannot_be_swapped_or_edited(self):
        a = self.env()
        one = a.lib.add('model', build_glb(TETRA_P, TETRA_I), source='s', license_id='CC0-1.0', license_evidence=b'e', tags=[], dependencies=[])['asset_id']
        two_positions = [(x * 2, y * 2, z * 2) for x, y, z in TETRA_P]
        two = a.lib.add('model', build_glb(two_positions, TETRA_I), source='s2', license_id='CC0-1.0', license_evidence=b'e', tags=[], dependencies=[])['asset_id']
        for asset in (one, two):
            a.lib.convert_model(asset, curator_authorized=True)
            a.lib.convert_model(asset, curator_authorized=True, unit='cm')
        rows = {(asset, profile): digest_ for asset, profile, digest_ in
                a.lib._db.execute("SELECT asset,profile,digest FROM aip_receipt WHERE tenant=? AND profile LIKE 'mesh-conversion%'", ('tenant_a',))}
        self.assertEqual(len(rows), 4)
        before = a.lib.mesh(one)
        # a receipt of another asset, or of another unit, placed under this key must not be accepted
        for target, donor in (((one, 'mesh-conversion/1:m'), (two, 'mesh-conversion/1:m')), ((one, 'mesh-conversion/1:m'), (one, 'mesh-conversion/1:cm'))):
            a.lib._db.execute('UPDATE aip_receipt SET digest=? WHERE tenant=? AND asset=? AND profile=?', (rows[donor], 'tenant_a', *target))
            with self.subTest(target=target[1], donor=donor[1]):
                with self.assertRaises(ValueError):
                    a.lib.receipt(*target)
                with self.assertRaises(ValueError):
                    a.lib.mesh(target[0])
            a.lib._db.execute('UPDATE aip_receipt SET digest=? WHERE tenant=? AND asset=? AND profile=?', (rows[target], 'tenant_a', *target))
        self.assertEqual(a.lib.mesh(one), before)
        blob = a.lib.receipt(one, 'mesh-conversion/1:m')['mesh_blob']
        stored = a.lib._readblob(blob)
        a.lib._db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?', (stored[:-4] + bytes([stored[-1] ^ 1]) * 4, 'tenant_a', blob))
        with self.assertRaises(ValueError):
            a.lib.mesh(one)
        a.lib._db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?', (stored, 'tenant_a', blob))
        self.assertEqual(a.lib.mesh(one), before)
        self.assertNotEqual(a.lib.mesh(one)['mesh_sha256'], a.lib.mesh(two)['mesh_sha256'])

# ===================================================================== 6. revocation
class Revocation(Case):
    def test_revoked_material_is_unusable_everywhere_at_once(self):
        a = self.env()
        records = a.world_of(2)
        head = records[-1]['revision_id']
        base = a.base()
        job = SimpleNamespace(division='scene_planning', input_tokens_ceiling=1, output_tokens_ceiling=1)
        draft = pipeline.draft(a.lib, a.request(base), base_scene=base, mix_job=job)
        for call in (lambda: world_tiles.read(a.lib, head), lambda: world_tiles.reconstruct(a.lib, head)):
            call()
        victim = a.materials['accent']
        a.lib.revoke(victim, reason='licence withdrawn', curator_authorized=True)
        self.assertTrue(a.lib.is_revoked(victim))
        self.assertEqual(a.lib.status(victim), 'REVOKED')
        self.assertEqual(a.lib.get(victim)['asset_id'], victim)           # the immutable record is kept as evidence
        connector = StubConnector()
        calls = {
            'resolve': lambda: a.lib.resolve(victim), 'resolve_recipe': lambda: a.lib.resolve_recipe(victim),
            'resolve_recipe(kind)': lambda: a.lib.resolve_recipe(victim, kind='material'),
            'v2 proposal': lambda: a.compile(), 'v2 proposal (base)': lambda: a.compile(base=base, instance_id='again'),
            'draft': lambda: pipeline.draft(a.lib, a.request(base), base_scene=base, mix_job=job),
            'manifest': lambda: pipeline.asset_manifest(a.lib, [victim]),
            'manifest (whole)': lambda: pipeline.asset_manifest(a.lib, draft['asset_manifest']['assets'] and [e['asset_id'] for e in draft['asset_manifest']['assets']]),
            'admit': lambda: pipeline.admit(a.lib, connector, draft, **ADMIT_ARGS),
            'world read': lambda: world_tiles.read(a.lib, head), 'world reconstruct': lambda: world_tiles.reconstruct(a.lib, head),
            'world place': lambda: a.place('w1', 'new', centre(6), head), 'world remove': lambda: world_tiles.remove(a.lib, 'w1', 'm0', expected_head=head),
            'world apply_lod': lambda: world_tiles.apply_lod(a.lib, 'w1', {}, expected_head=head),
            'new world': lambda: world_tiles.place(a.lib, 'w2', a.spec('x', centre(0)), expected_head=a.create('w2')),
        }
        for name, call in calls.items():
            with self.subTest(surface=name), self.assertRaisesRegex(ValueError, 'revoked|not qualified'):
                call()
        self.assertEqual(connector.calls, [])
        self.assertNotIn(victim, [r['asset_id'] for r in a.lib.discover('material', [])])
        self.assertNotIn(victim, [r['asset_id'] for r in a.lib.discover('material', ['fx'])])
        # the untouched siblings are not collateral damage
        for role, asset in a.materials.items():
            if asset != victim:
                a.lib.resolve_recipe(asset)

    def test_revoking_the_generator_closes_proposals_worlds_and_pipeline(self):
        a = self.env()
        head = a.world_of(1)[-1]['revision_id']
        base = a.base()
        job = SimpleNamespace(division='scene_planning', input_tokens_ceiling=1, output_tokens_ceiling=1)
        a.lib.revoke(a.generator, reason='withdrawn', curator_authorized=True)
        self.assertEqual(a.lib.status(a.generator), 'REVOKED')
        for call in (lambda: a.compile(), lambda: pipeline.draft(a.lib, a.request(base), base_scene=base, mix_job=job),
                     lambda: world_tiles.read(a.lib, head), lambda: world_tiles.reconstruct(a.lib, head),
                     lambda: a.place('w1', 'x', centre(3), head), lambda: a.lib.resolve_recipe(a.generator, kind='generator'),
                     lambda: pipeline.asset_manifest(a.lib, [a.generator])):
            with self.assertRaises(ValueError):
                call()
        self.assertNotIn(a.generator, [r['asset_id'] for r in a.lib.discover('generator', [])])

    def test_revocation_propagates_to_dependents_only(self):
        a = self.env()
        base_asset = a.lib.add('material', canonical(fixture_material(7)), source='s', license_id=LICENSE, license_evidence=b'fixture only',
                               tags=['dep'], dependencies=[], synthetic=True)['asset_id']
        dependent = a.lib.add('material', canonical(fixture_material(8)), source='s', license_id=LICENSE, license_evidence=b'fixture only',
                              tags=['dep'], dependencies=[base_asset], synthetic=True)['asset_id']
        bystander = a.lib.add('material', canonical(fixture_material(9)), source='s', license_id=LICENSE, license_evidence=b'fixture only',
                              tags=['dep'], dependencies=[], synthetic=True)['asset_id']
        a.lib.revoke(base_asset, reason='withdrawn', curator_authorized=True)
        self.assertFalse(a.lib.is_revoked(dependent))
        for call in (lambda: a.lib.resolve_recipe(dependent), lambda: a.lib.resolve(dependent),
                     lambda: a.compile(materials={**a.materials, 'accent': dependent}),
                     lambda: pipeline.asset_manifest(a.lib, [dependent])):
            with self.assertRaisesRegex(ValueError, 'revoked'):
                call()
        found = {r['asset_id'] for r in a.lib.discover('material', ['dep'])}
        self.assertEqual(found, {bystander})
        with self.assertRaises(ValueError):          # a revoked asset cannot be named as a dependency of new recipes
            a.lib.add_recipe('material', fixture_material(11), tags=[], dependencies=[base_asset], curator_authorized=True)

    def test_revocation_is_permanent_idempotent_and_survives_re_adding(self):
        a = self.env()
        victim = a.materials['top']
        a.lib.revoke(victim, reason='first reason', curator_authorized=True)
        a.lib.revoke(victim, reason='second reason', curator_authorized=True)
        self.assertEqual(snapshot(a.lib)['aip_revoked'], [('tenant_a', victim, 'first reason')])
        # Changed with the tombstone fix of 2026-12-04 (stricter): re-adding identical content used to be a silent
        # no-op that stayed revoked; now the database itself refuses to take a revoked record back, for every writer.
        material = canonical(fixture_material(list(a.module.ROLES).index('top')))
        with self.assertRaises(ValueError):
            a.lib.add('material', material, source='synthetic fixture', license_id=LICENSE,
                      license_evidence=b'fixture only', tags=['fx'], dependencies=[], synthetic=True)
        legacy = Registry(self.path, 'tenant_a')
        self.addCleanup(legacy.close)
        with self.assertRaises(Exception):                       # the transferred writer is refused by the trigger too
            legacy.add('material', material, source='synthetic fixture', license_id=LICENSE,
                       license_evidence=b'fixture only', tags=['fx'], dependencies=[], synthetic=True)
        with self.assertRaises(ValueError):
            legacy.get(victim)
        self.assertEqual(a.lib.status(victim), 'REVOKED')       # ... and still revoked
        self.assertEqual(a.lib.get(victim)['asset_id'], victim)  # the library can still name and audit it
        with self.assertRaises(ValueError):
            a.lib.resolve_recipe(victim)
        self.assertFalse(any(hasattr(a.lib, name) for name in ('unrevoke', 'restore', 'reinstate', 'unrevoke_asset')))
        reopened = AssetLibrary(self.path, 'tenant_a')
        self.addCleanup(reopened.close)
        with self.assertRaises(ValueError):
            reopened.resolve_recipe(victim)

    def test_revocation_input_validation(self):
        a = self.env()
        before = snapshot(a.lib)
        for asset in ('0' * 64, 'xyz', None, 7, '', a.materials['top'].upper()):
            with self.assertRaises(ValueError):
                a.lib.revoke(asset, reason='x', curator_authorized=True)
        self.assertEqual(snapshot(a.lib), before)
        with self.assertRaises(ValueError):
            a.lib.is_revoked('not-an-id')

    def test_revoked_model_loses_mesh_and_conversion_and_deduplication(self):
        a = self.env()
        model = a.lib.add('model', build_glb(TETRA_P, TETRA_I), source='s', license_id='CC0-1.0', license_evidence=b'e', tags=[],
                          dependencies=[])['asset_id']
        mesh = a.lib.convert_model(model, curator_authorized=True)['mesh_blob']
        self.assertEqual([h['asset_id'] for h in a.lib.assets_with_mesh(mesh)], [model])
        a.lib.revoke(model, reason='withdrawn', curator_authorized=True)
        self.assertEqual(a.lib.assets_with_mesh(mesh), [])
        for call in (lambda: a.lib.mesh(model), lambda: a.lib.convert_model(model, curator_authorized=True),
                     lambda: a.lib.convert_model(model, curator_authorized=True, unit='cm')):
            with self.assertRaises(ValueError):
                call()
        self.assertEqual(a.lib.status(model), 'REVOKED')

    def test_world_using_a_revoked_asset_reports_it_and_cannot_be_edited(self):
        a = self.env()
        head = a.world_of(2)[-1]['revision_id']
        a.lib.revoke(a.materials['body'], reason='withdrawn', curator_authorized=True)
        for call in (lambda: world_tiles.read(a.lib, head), lambda: world_tiles.reconstruct(a.lib, head)):
            with self.assertRaisesRegex(ValueError, 'revoked'):
                call()
        # Unverified reads still work so an operator can inspect what the world used.
        record = world_tiles.read(a.lib, head, verify=False)
        self.assertIn(a.materials['body'], record['asset_ids'])
        self.assertEqual(world_tiles.head(a.lib, 'w1'), head)

    def test_v1_world_with_a_revoked_asset_is_refused_on_read_and_commit(self):
        a = self.env()
        legacy = a.lib.add('generator', canonical({'op': 'city_rows.v1', 'version': '1.0.0'}), source='fx', license_id=LICENSE,
                           license_evidence=b'fixture only', tags=[], dependencies=[], synthetic=True)['asset_id']
        h0 = worlds.commit(a.lib, 'legacy', a.base(), expected_head=None)['revision_id']
        fields = dict(schema='musitu.studio.asset-proposal.v1', base_revision_digest=worlds.read(a.lib, h0)['scene_blob'], generator_asset=legacy,
                      instance_id='rows_one', material_assets=[a.materials['body'], a.materials['accent']], rows=1, columns=2,
                      spacing_m=8, seed=3, lod='proxy', origin_m=[0, 0, 0])
        h1 = worlds.commit_proposal(a.lib, 'legacy', canonical(fields), expected_head=h0)['revision_id']
        self.assertEqual(sorted(worlds.read(a.lib, h1)['asset_ids']), sorted([legacy, a.materials['body'], a.materials['accent']]))
        a.lib.revoke(a.materials['accent'], reason='withdrawn', curator_authorized=True)
        for call in (lambda: worlds.read(a.lib, h1), lambda: worlds.commit(a.lib, 'legacy', stage.build('stage_unit', 9, ((-1, -1, 0), (1, 1, 2))), expected_head=h1),
                     lambda: worlds.commit_proposal(a.lib, 'legacy', canonical({**fields, 'instance_id': 'rows_two'}), expected_head=h1)):
            with self.assertRaises(ValueError):
                call()
        self.assertEqual(worlds.read(a.lib, h0)['asset_ids'], [])          # history without that asset is unaffected

    def test_pipeline_admission_closes_on_revocation_of_any_manifest_asset(self):
        for role in ('body', 'top', 'bottom', 'accent', 'generator'):
            with self.subTest(revoked=role):
                path = Path(self.tmp.name) / ('p_%s.db' % role)
                a = self.env(path=path)
                base = a.base()
                job = SimpleNamespace(division='scene_planning', input_tokens_ceiling=1, output_tokens_ceiling=1)
                draft = pipeline.draft(a.lib, a.request(base), base_scene=base, mix_job=job)
                connector = StubConnector()
                pipeline.admit(a.lib, connector, draft, **ADMIT_ARGS)
                self.assertEqual(len(connector.calls), 1)
                a.lib.revoke(a.generator if role == 'generator' else a.materials[role], reason='withdrawn', curator_authorized=True)
                with self.assertRaises(ValueError):
                    pipeline.admit(a.lib, connector, draft, **ADMIT_ARGS)
                self.assertEqual(len(connector.calls), 1)

    def test_revoked_assets_are_not_discoverable_and_discovery_does_not_raise(self):
        a = self.env()
        for asset in list(a.materials.values())[:2]:
            a.lib.revoke(asset, reason='withdrawn', curator_authorized=True)
        found = [r['asset_id'] for r in a.lib.discover('material', ['fx'])]
        self.assertEqual(sorted(found), sorted(list(a.materials.values())[2:]))
        for bad in ((None, ['fx']), ('material', 'fx'), ('material', ['FX']), ('nope', []), ('material', ['fx', 3])):
            with self.assertRaises(ValueError):
                a.lib.discover(*bad)
        for limit in (0, 26, True, 1.5, None):
            with self.assertRaises(ValueError):
                a.lib.discover('material', [], limit=limit)
        self.assertEqual(len(a.lib.discover('material', [], limit=1)), 1)


# ===================================================================== 7. determinism
SEQUENCE = (('alpha', (0, 0)), ('beta', (1, 0)), ('gamma', (-2, 3)), ('delta', (4, 4)))


def run_sequence(path):
    """The same edit script on a fresh database: create, place four instances, LOD policy, remove one."""
    env = Env(path, 'tenant_a')
    try:
        head = env.create('metro')
        for name, (i, j) in SEQUENCE:
            head = env.place('metro', name, centre(i, j), head)['revision']['revision_id']
        record = world_tiles.read(env.lib, head)
        lods = world_tiles.lod_policy(record, (5000, 5000, 0), detail_within_mm=15_000, proxy_within_mm=40_000)
        head = world_tiles.apply_lod(env.lib, 'metro', lods, expected_head=head)['revision']['revision_id']
        head = world_tiles.remove(env.lib, 'metro', 'gamma', expected_head=head)['revision']['revision_id']
        world_tiles.reconstruct(env.lib, head)
        return head
    finally:
        env.close()


class Determinism(Case):
    def test_same_edit_sequence_gives_byte_identical_databases(self):
        paths = [Path(self.tmp.name) / ('twin%d.db' % n) for n in range(2)]
        heads = [run_sequence(p) for p in paths]
        self.assertEqual(heads[0], heads[1])
        self.assertEqual(dump_digest(paths[0]), dump_digest(paths[1]))
        databases = [sqlite3.connect(str(p)) for p in paths]
        try:
            for table in ('aip_revision', 'aip_blob', 'aip_asset', 'aip_world', 'aip_receipt'):
                rows = [sorted(db.execute('SELECT * FROM %s' % table).fetchall()) for db in databases]
                self.assertEqual(rows[0], rows[1], table)
                self.assertTrue(rows[0])
        finally:
            for db in databases:
                db.close()

    def test_result_does_not_depend_on_python_hash_randomisation(self):
        code = ('import test_adversarial_assets as t, sys; head = t.run_sequence(sys.argv[1]); print(head, t.dump_digest(sys.argv[1]))')
        outputs = []
        for hashseed in ('0', '1', '4242', 'random'):
            path = Path(self.tmp.name) / ('hash%s.db' % hashseed)
            env = {**os.environ, 'PYTHONHASHSEED': hashseed, 'PYTHONPATH': os.pathsep.join([str(ROOT), str(TESTS)]), 'PYTHONDONTWRITEBYTECODE': '1'}
            run = subprocess.run([sys.executable, '-B', '-c', code, str(path)], env=env, capture_output=True, text=True, timeout=180, cwd=str(ROOT))
            self.assertEqual(run.returncode, 0, run.stderr[-2000:])
            outputs.append(run.stdout.strip())
        self.assertEqual(len(set(outputs)), 1, outputs)
        local = Path(self.tmp.name) / 'local.db'
        head = run_sequence(local)
        self.assertEqual(outputs[0], '%s %s' % (head, dump_digest(local)))

    def test_tiles_depend_only_on_placements_not_on_edit_history(self):
        a = self.env()
        head = a.create()
        for name, (i, j) in SEQUENCE:
            head = a.place('w1', name, centre(i, j), head)['revision']['revision_id']
        full = world_tiles.read(a.lib, head)
        detour = a.place('w1', 'extra', centre(7, 7), head)['revision']['revision_id']
        back = world_tiles.remove(a.lib, 'w1', 'extra', expected_head=detour)['revision']
        self.assertEqual({k: (t['scene_blob'], t['plan_sha256']) for k, t in back['tiles'].items()},
                         {k: (t['scene_blob'], t['plan_sha256']) for k, t in full['tiles'].items()})
        self.assertEqual(back['totals'], full['totals'])
        self.assertNotEqual(back['revision_id'], full['revision_id'])      # the history differs, the content does not

    def test_lod_round_trip_restores_the_exact_tile_bytes(self):
        a = self.env()
        records = a.world_of(2)
        head = records[-1]
        original = {k: t['scene_blob'] for k, t in head['tiles'].items()}
        low = world_tiles.apply_lod(a.lib, 'w1', {'0,0': 'impostor'}, expected_head=head['revision_id'])
        self.assertEqual(low['rebuilt_tiles'], ['0,0'])
        back = world_tiles.apply_lod(a.lib, 'w1', {'0,0': 'proxy'}, expected_head=low['revision']['revision_id'])['revision']
        self.assertEqual({k: t['scene_blob'] for k, t in back['tiles'].items()}, original)

    def test_building_the_same_tile_twice_is_identical(self):
        a = self.env()
        specs = [a.spec('only', centre(0))]
        runs = [world_tiles.build_tile(a.lib, 'w1', 7, (0, 0), TILE, copy.deepcopy(specs)) for _ in range(3)]
        self.assertEqual(len({sha(r['scene_bytes']) for r in runs}), 1)
        self.assertEqual(len({r['plan_sha256'] for r in runs}), 1)

    def test_pipeline_draft_is_deterministic_across_databases(self):
        outs = []
        for n in range(2):
            a = self.env(path=Path(self.tmp.name) / ('draft%d.db' % n))
            base = a.base()
            job = SimpleNamespace(division='scene_planning', input_tokens_ceiling=1, output_tokens_ceiling=1)
            outs.append(pipeline.draft(a.lib, a.request(base), base_scene=base, mix_job=job))
        self.assertEqual(outs[0], outs[1])
        self.assertEqual(pipeline.verify_trace(outs[0]['trace']), outs[0]['trace'][-1]['stage_sha256'])
        self.assertFalse(outs[0]['execution_authorized'])
        self.assertFalse(outs[0]['commercial_approved'])

    def test_every_stored_record_is_quarantined_and_timestamp_free(self):
        a = self.env()
        records = a.world_of(2)
        for table in ('aip_asset', 'aip_revision'):
            for (raw,) in a.lib._db.execute('SELECT record FROM %s WHERE tenant=?' % table, ('tenant_a',)):
                text = raw.decode()
                data = parse_scene(raw)
                self.assertNotIn('execution_authorized', data) if table == 'aip_asset' else self.assertIs(data['execution_authorized'], False)
                if table == 'aip_asset':
                    self.assertIs(data['commercial_approved'], False)
                self.assertIsNone(re.search(r'20\d\d-\d\d-\d\d|"(?:created|created_at|updated|updated_at|timestamp|time|now|uuid|date|datetime)"', text), text[:200])
        self.assertTrue(all(r['execution_authorized'] is False for r in records))


# ===================================================================== pipeline stage integrity
class StubConnector:
    """Stands in for the Gate 5/6 connector: records calls, authorizes nothing, never dispatches."""

    def __init__(self):
        self.calls = []

    def prepare_plan(self, **kwargs):
        self.calls.append(('prepare_plan', kwargs))
        return {'state': 'PLANNED_NO_DISPATCH', 'model': 'stub', 'tokens_held': 0, 'cost_held_microusd': 0}

    def queue_plan(self, **kwargs):
        raise AssertionError('no reservation may be requested by these tests')


ADMIT_ARGS = dict(principal='owner', tenant='studio-tenant', studio_project='scene-project', submission_key='k1',
                  mix_job=SimpleNamespace(division='scene_planning', input_tokens_ceiling=1, output_tokens_ceiling=1), demand={})


class PipelineIntegrity(Case):
    def setUp(self):
        super().setUp()
        self.a = self.env()
        self.base = self.a.base()
        self.job = ADMIT_ARGS['mix_job']
        self.draft = pipeline.draft(self.a.lib, self.a.request(self.base), base_scene=self.base, mix_job=self.job)

    def admit(self, draft, connector=None):
        connector = connector or StubConnector()
        result = pipeline.admit(self.a.lib, connector, draft, **ADMIT_ARGS)
        return connector, result

    def test_unmodified_draft_is_admitted_without_dispatch_or_cost(self):
        connector, result = self.admit(self.draft)
        self.assertEqual(len(connector.calls), 1)
        self.assertFalse(result['dispatch_authorized'])
        self.assertFalse(result['execution_authorized'])
        self.assertIsNone(result['reservation'])
        self.assertEqual(self.draft['approval_required'], True)
        self.assertEqual(len(self.draft['asset_manifest']['assets']), 1 + len(self.a.module.ROLES))
        self.assertEqual([s['stage'] for s in self.draft['trace']], ['mix_intent', 'proposal', 'asset_selection', 'asset_qualification', 'msl_compile'])

    def test_every_single_field_edit_without_rehash_is_refused_before_the_connector(self):
        edits = {
            'scene bytes': lambda d: d.update(scene_bytes=d['scene_bytes'].replace(b'"seed":7', b'"seed":8', 1)),
            'scene sha': lambda d: d.update(scene_sha256='0' * 64), 'plan sha': lambda d: d.update(plan_sha256='0' * 64),
            'manifest sha': lambda d: d.update(asset_manifest_sha256='0' * 64),
            'manifest asset dropped': lambda d: d['asset_manifest']['assets'].pop(),
            'manifest licence': lambda d: d['asset_manifest']['assets'][0].update(license_id='MIT'),
            'manifest commercial': lambda d: d['asset_manifest'].update(commercial_approved=True),
            'trace stage edited': lambda d: d['trace'][2].update(asset_ids=[]), 'trace reordered': lambda d: d['trace'].reverse(),
            'trace first removed': lambda d: d['trace'].pop(0), 'trace middle removed': lambda d: d['trace'].pop(2),
            'trace flag': lambda d: d['trace'][0].update(model_invoked=True), 'schema': lambda d: d.update(schema='x'),
            'trace empty': lambda d: d.update(trace=[]), 'trace not list': lambda d: d.update(trace='x'),
            'scene not bytes': lambda d: d.update(scene_bytes=d['scene_bytes'].decode()),
        }
        for label, edit in edits.items():
            changed = copy.deepcopy(self.draft)
            edit(changed)
            connector = StubConnector()
            with self.subTest(edit=label), self.assertRaises((ValueError, TypeError, StopIteration, KeyError)):
                pipeline.admit(self.a.lib, connector, changed, **ADMIT_ARGS)
            self.assertEqual(connector.calls, [], label)

    def test_trace_chain_detects_edit_removal_reordering_and_splicing(self):
        trace = self.draft['trace']
        self.assertEqual(pipeline.verify_trace(trace), trace[-1]['stage_sha256'])
        spliced = copy.deepcopy(trace)
        spliced[1] = {**spliced[1], 'proposal_sha256': '0' * 64}                      # edited and left stale
        refreshed = copy.deepcopy(spliced)
        refreshed[1]['stage_sha256'] = digest({k: v for k, v in refreshed[1].items() if k != 'stage_sha256'})   # edited and re-hashed
        for label, bad in {'edited': spliced, 'rehashed but successors stale': refreshed, 'swap': [trace[1], trace[0], *trace[2:]],
                           'duplicate': [trace[0], trace[0], *trace[1:]], 'missing middle': trace[:2] + trace[3:], 'empty': [],
                           'element not dict': [*trace[:-1], 'x'], 'not a list': tuple(trace), 'previous forged': [{**trace[0], 'previous': 'x'}, *trace[1:]]}.items():
            with self.subTest(case=label), self.assertRaises(ValueError):
                pipeline.verify_trace(bad)

    def test_draft_rejects_unsupported_or_hostile_proposals(self):
        for raw in (b'{"schema":"musitu.blender.job.v1"}', b'{"schema":["x"]}', b'{"schema":null}', b'{}', b'[]', b'', b'{"schema":"%s"}' % production_v2.SCHEMA.encode()):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                pipeline.draft(self.a.lib, raw, base_scene=self.base, mix_job=self.job)
        for proposal, base in (('text', self.base), (self.a.request(self.base), 'text'), (self.a.request(self.base), b'{}'), (self.a.request(self.base), b'')):
            with self.assertRaises(ValueError):
                pipeline.draft(self.a.lib, proposal, base_scene=base, mix_job=self.job)

    def test_scene_proposal_cannot_smuggle_a_different_base(self):
        scene = parse_scene(self.base)
        proposal = canonical({'schema': 'musitu.studio.scene-proposal.v2', 'base_revision_digest': sha(self.base), 'scene': scene})
        draft = pipeline.draft(self.a.lib, proposal, base_scene=self.base, mix_job=self.job)
        self.assertEqual(draft['asset_manifest']['assets'], [])
        for base_digest in ('0' * 64, sha(b'other'), sha(self.base).upper()):
            forged = canonical({'schema': 'musitu.studio.scene-proposal.v2', 'base_revision_digest': base_digest, 'scene': scene})
            with self.assertRaises(ValueError):
                pipeline.draft(self.a.lib, forged, base_scene=self.base, mix_job=self.job)
        other = dict(scene, scene_id='stage_other')
        with self.assertRaises(ValueError):
            pipeline.draft(self.a.lib, canonical({'schema': 'musitu.studio.scene-proposal.v2', 'base_revision_digest': sha(self.base), 'scene': other}),
                           base_scene=self.base, mix_job=self.job)

    def test_asset_manifest_input_validation(self):
        for ids in ('x', None, [None], ['0' * 64], ['%064x' % i for i in range(129)], [self.a.generator.upper()]):
            with self.assertRaises(ValueError):
                pipeline.asset_manifest(self.a.lib, ids)
        quarantined = self.a.lib.add('model', b'opaque', source='s', license_id='CC0-1.0', license_evidence=b'e', tags=[], dependencies=[])['asset_id']
        with self.assertRaisesRegex(ValueError, 'not qualified'):
            pipeline.asset_manifest(self.a.lib, [quarantined])
        manifest, one = pipeline.asset_manifest(self.a.lib, self.a.ids())
        _, two = pipeline.asset_manifest(self.a.lib, list(reversed(self.a.ids())) + self.a.ids())
        self.assertEqual(one, two)                                                    # order and duplicates are irrelevant
        self.assertFalse(manifest['commercial_approved'])

    def test_decisions_are_not_taken_from_the_caller_supplied_draft_flags(self):
        changed = copy.deepcopy(self.draft)
        changed.update(execution_authorized=True, commercial_approved=True, approval_required=False)
        connector, result = self.admit(changed)
        self.assertFalse(result['dispatch_authorized'])
        self.assertFalse(result['execution_authorized'])
        self.assertTrue(all(t.get('dispatch_authorized') in (None, False) for t in result['trace']))


# ===================================================================== defects: properties that currently do NOT hold
class FixedDefects(Case):
    """Each test states a safety/integrity/isolation property that the code violated when the red team wrote it.

    All eight were real defects, fixed on 2026-12-04 (world_tiles.py, pipeline.py, library.py). The tests are kept
    unchanged as regression tests.
    """

    def test_world_commit_must_not_succeed_with_an_asset_revoked_before_the_commit(self):
        """world_tiles._commit: a revocation that commits before a tile edit commits must close that edit.

        ``worlds._commit`` re-resolves every asset inside its BEGIN IMMEDIATE transaction; ``world_tiles._commit``
        resolves assets only while building the tile, before the transaction, so a revoke that lands in between is
        ignored and a revision that uses a revoked asset becomes the head.
        """
        a = self.env()
        head = a.create()
        other = AssetLibrary(self.path, 'tenant_a')
        self.addCleanup(other.close)
        real = production_v2.compile_request_v2

        def revoke_after_compile(*args, **kwargs):
            review = real(*args, **kwargs)
            other.revoke(a.materials['accent'], reason='withdrawn', curator_authorized=True)       # committed on a second connection
            return review
        with mock.patch.object(world_tiles.production_v2, 'compile_request_v2', revoke_after_compile):
            try:
                world_tiles.place(a.lib, 'w1', a.spec('x', centre(0)), expected_head=head)
                committed = True
            except ValueError:
                committed = False
        self.assertTrue(a.lib.is_revoked(a.materials['accent']))
        self.assertFalse(committed, 'a revision using an already revoked asset became the world head')
        self.assertEqual(world_tiles.head(a.lib, 'w1'), head)

    def test_reconstruction_must_verify_the_history_chain_against_edited_ancestors(self):
        """world_tiles.reconstruct(head) must fail closed when an ancestor revision row was edited.

        ``parent`` links are digest-covered but never followed, so editing a stored ancestor row is invisible
        when the head is read or reconstructed (the ancestor alone fails, the head that names it still passes).
        """
        a = self.env()
        records = a.world_of(2)
        ancestor, head = records[1]['revision_id'], records[2]['revision_id']
        original = self.raw_row(a.lib, 'aip_revision', 'id', ancestor)
        self.set_revision_bytes(a.lib, ancestor, original.replace(b'"execution_authorized":false', b'"execution_authorized":true'))
        with self.assertRaises(ValueError):
            world_tiles.read(a.lib, ancestor)           # the edited row itself is detected ...
        with self.assertRaises(ValueError):             # ... but the head that depends on it must be too
            world_tiles.reconstruct(a.lib, head)

    def test_reconstruction_must_detect_a_deleted_ancestor_revision(self):
        """world_tiles.reconstruct(head) must fail closed when a stored ancestor revision row is missing (history truncation)."""
        a = self.env()
        records = a.world_of(2)
        a.lib._db.execute('DELETE FROM aip_revision WHERE tenant=? AND id=?', ('tenant_a', records[1]['revision_id']))
        with self.assertRaises(ValueError):
            world_tiles.reconstruct(a.lib, records[2]['revision_id'])

    def test_reconstruction_must_not_report_unverified_totals(self):
        """world_tiles.reconstruct returns record['totals'] but only rebuilds scene/plan digests.

        A self-consistent forged revision (digest recomputed, head repointed) that lies about totals/estimates
        is reported as ``identical`` with the forged numbers although the rebuilt tiles say otherwise.
        """
        a = self.env()
        record = a.world_of(2)[-1]
        forged = self.forge_revision(a.lib, 'w1', record, lambda r: r['totals'].update(triangles=1, instances=0))
        try:
            report = world_tiles.reconstruct(a.lib, forged)
        except ValueError:
            return
        self.assertEqual(report['totals'], record['totals'], 'reconstruct reported forged totals as verified: %r' % (report['totals'],))

    def test_stored_revision_claiming_execution_authorized_must_fail_integrity(self):
        """Every revision must keep ``execution_authorized`` False; a self-consistent record claiming True must be refused on read."""
        a = self.env()
        record = a.world_of(1)[-1]
        forged = self.forge_revision(a.lib, 'w1', record, lambda r: r.update(execution_authorized=True))
        with self.assertRaises(ValueError):
            world_tiles.read(a.lib, forged)

    def test_admit_must_bind_the_manifest_to_the_trace_so_a_revoked_asset_cannot_be_dropped(self):
        """pipeline.admit: a draft whose asset_manifest (and its hash) was rewritten to omit an asset must be refused.

        ``_checked`` verifies the trace chain but never compares the draft's manifest digest with the trace's
        ``asset_qualification`` stage or the manifest with ``asset_selection``; ``admit`` then re-derives the
        manifest from the *edited* asset list. Dropping a revoked asset from the manifest therefore re-admits a scene
        that still contains that asset's material.
        """
        a = self.env()
        base = a.base()
        job = ADMIT_ARGS['mix_job']
        draft = pipeline.draft(a.lib, a.request(base), base_scene=base, mix_job=job)
        victim = a.materials['accent']
        a.lib.revoke(victim, reason='withdrawn', curator_authorized=True)
        forged = copy.deepcopy(draft)
        forged['asset_manifest']['assets'] = [e for e in forged['asset_manifest']['assets'] if e['asset_id'] != victim]
        forged['asset_manifest_sha256'] = digest(forged['asset_manifest'])
        connector = StubConnector()
        with self.assertRaises(ValueError):
            pipeline.admit(a.lib, connector, forged, **ADMIT_ARGS)
        self.assertEqual(connector.calls, [], 'a draft with a revoked asset hidden from its manifest reached the connector')

    def test_admit_must_notice_a_manifest_that_disagrees_with_the_trace(self):
        """Without any revocation: a rewritten, self-hashed manifest that disagrees with the trace's recorded digest must be refused."""
        a = self.env()
        base = a.base()
        draft = pipeline.draft(a.lib, a.request(base), base_scene=base, mix_job=ADMIT_ARGS['mix_job'])
        forged = copy.deepcopy(draft)
        forged['asset_manifest']['assets'] = forged['asset_manifest']['assets'][:1]
        forged['asset_manifest_sha256'] = digest(forged['asset_manifest'])
        recorded = [s for s in forged['trace'] if s['stage'] == 'asset_qualification'][0]['asset_manifest_sha256']
        self.assertNotEqual(recorded, forged['asset_manifest_sha256'])
        connector = StubConnector()
        with self.assertRaises(ValueError):
            pipeline.admit(a.lib, connector, forged, **ADMIT_ARGS)
        self.assertEqual(connector.calls, [])

    def test_revocation_must_hold_for_a_base_registry_on_the_same_database(self):
        """library.py promises that a base ``Registry`` on the same file 'still fails closed for everything recorded here'.

        Revocation is recorded in aip_revoked, which the base Registry never reads: a revoked legacy asset still
        resolves through it, and the legacy world layer (which only needs a Registry) accepts it.
        """
        a = self.env()
        victim = a.materials['accent']
        a.lib.revoke(victim, reason='withdrawn', curator_authorized=True)
        base = Registry(self.path, 'tenant_a')
        self.addCleanup(base.close)
        with self.assertRaises(ValueError):
            base.resolve(victim)


if __name__ == '__main__':
    unittest.main()
