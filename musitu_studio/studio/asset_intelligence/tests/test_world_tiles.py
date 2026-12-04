"""Offline tests for tiled persistent worlds: partitioning, incremental rebuilds, reconstruction."""
import unittest

from musitu_studio.studio.asset_intelligence import world_tiles
from musitu_studio.studio.asset_intelligence.registry import sha
from musitu_studio.studio.msl_v2.compile_plan import compile_scene
from generator_contract import Workspace
from test_generators import CITY

SMALL = {**CITY, 'towers_per_side': 3, 'pitch_m': 20, 'tower_width_m': 10, 'floors_core': 20, 'floors_rim': 6}
TILE = 100_000


class WorldCase(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace('megacity_district.v1')
        self.addCleanup(self.ws.close)
        self.lib = self.ws.library
        self.root = world_tiles.create(self.lib, 'metro', seed=2099, tile_size_mm=TILE)

    def spec(self, name, origin, **kw):
        fields = dict(generator_asset=self.ws.generator, instance_id=name, seed=2099, lod='detail', origin_mm=list(origin),
                      yaw_quarter_turns=0, scale_permille=1000, params=SMALL, materials=dict(self.ws.materials))
        fields.update(kw)
        return fields

    def place(self, name, origin, head, **kw):
        return world_tiles.place(self.lib, 'metro', self.spec(name, origin, **kw), expected_head=head)

    def three_tiles(self):
        a = self.place('alpha', (50_000, 50_000, 0), self.root['revision_id'])
        b = self.place('beta', (150_000, 50_000, 0), a['revision']['revision_id'])
        return self.place('gamma', (-50_000, 250_000, 0), b['revision']['revision_id'])


class TiledWorldTests(WorldCase):
    def test_placement_rebuilds_only_its_tile(self):
        self.assertEqual(self.root['tiles'], {})
        a = self.place('alpha', (50_000, 50_000, 0), self.root['revision_id'])
        self.assertEqual((a['rebuilt_tiles'], a['reused_tiles']), (['0,0'], []))
        b = self.place('beta', (150_000, 50_000, 0), a['revision']['revision_id'])
        self.assertEqual((b['rebuilt_tiles'], b['reused_tiles']), (['1,0'], ['0,0']))
        self.assertEqual(b['revision']['tiles']['0,0'], a['revision']['tiles']['0,0'])       # same bytes, same plan
        self.assertEqual(b['revision']['parent'], a['revision']['revision_id'])
        self.assertEqual(world_tiles.head(self.lib, 'metro'), b['revision']['revision_id'])
        c = self.place('gamma', (-50_000, 250_000, 0), b['revision']['revision_id'])
        self.assertEqual(sorted(c['revision']['tiles']), ['-1,2', '0,0', '1,0'])
        self.assertEqual(c['revision']['totals']['tiles'], 3)
        self.assertEqual(c['revision']['totals']['instances'],
                         sum(t['estimate']['instances'] for t in c['revision']['tiles'].values()))
        self.assertFalse(c['revision']['execution_authorized'])
        # Tiles are complete MSL scenes in tile-local coordinates.
        tile = c['revision']['tiles']['-1,2']
        self.assertEqual(tile['tile_origin_mm'], [-50_000, 250_000])
        plan = compile_scene(self.lib._readblob(tile['scene_blob']))
        self.assertEqual(plan['plan_sha256'], tile['plan_sha256'])
        self.assertEqual(plan['scene_id'], 'metro_tm1_2')

    def test_one_tile_holds_several_instances_with_occupancy(self):
        a = self.place('north', (30_000, 30_000, 0), self.root['revision_id'], scale_permille=400)
        b = self.place('south', (70_000, 70_000, 0), a['revision']['revision_id'], scale_permille=400)
        tile = b['revision']['tiles']['0,0']
        self.assertEqual(tile['instances'], ['north', 'south'])
        self.assertEqual((b['rebuilt_tiles'], b['reused_tiles']), (['0,0'], []))
        head = b['revision']['revision_id']
        for name, origin, kw in (('clash', (40_000, 40_000, 0), dict(scale_permille=400)),     # overlaps north
                                 ('edge', (90_000, 50_000, 0), {}),                            # crosses the tile boundary
                                 ('north', (20_000, 80_000, 0), dict(scale_permille=200))):    # id already placed
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.place(name, origin, head, **kw)
        self.assertEqual(world_tiles.head(self.lib, 'metro'), head)     # failed changes leave the head alone

    def test_remove_and_stale_head(self):
        c = self.three_tiles()
        head = c['revision']['revision_id']
        removed = world_tiles.remove(self.lib, 'metro', 'beta', expected_head=head)
        self.assertEqual((removed['rebuilt_tiles'], removed['removed_tiles']), ([], ['1,0']))
        self.assertEqual(sorted(removed['revision']['tiles']), ['-1,2', '0,0'])
        with self.assertRaises(ValueError):
            self.place('late', (150_000, 150_000, 0), head)              # stale head
        with self.assertRaises(ValueError):
            world_tiles.remove(self.lib, 'metro', 'beta', expected_head=removed['revision']['revision_id'])

    def test_shot_dependent_level_of_detail_rebuilds_only_changed_tiles(self):
        c = self.three_tiles()
        record = c['revision']
        lods = world_tiles.lod_policy(record, (50_000, 50_000, 30_000), detail_within_mm=60_000, proxy_within_mm=150_000)
        self.assertEqual(lods, {'0,0': 'detail', '1,0': 'proxy', '-1,2': 'impostor'})
        applied = world_tiles.apply_lod(self.lib, 'metro', lods, expected_head=record['revision_id'])
        self.assertEqual(sorted(applied['rebuilt_tiles']), ['-1,2', '0,0', '1,0'])     # first assignment touches all
        after = applied['revision']
        self.assertLess(after['totals']['instances'], record['totals']['instances'])
        self.assertLess(after['tiles']['-1,2']['estimate']['instances'], after['tiles']['1,0']['estimate']['instances'])
        # Camera moves: only tiles whose level changes are rebuilt.
        moved = world_tiles.lod_policy(after, (150_000, 50_000, 30_000), detail_within_mm=60_000, proxy_within_mm=150_000)
        again = world_tiles.apply_lod(self.lib, 'metro', moved, expected_head=after['revision_id'])
        self.assertEqual(sorted(again['rebuilt_tiles']), ['0,0', '1,0'])
        self.assertEqual(again['reused_tiles'], ['-1,2'])
        self.assertEqual(world_tiles.apply_lod(self.lib, 'metro', moved, expected_head=again['revision']['revision_id'])['rebuilt_tiles'], [])
        for bad in ({'9,9': 'detail'}, {'0,0': 'ultra'}, ['0,0']):
            with self.assertRaises(ValueError):
                world_tiles.apply_lod(self.lib, 'metro', bad, expected_head=world_tiles.head(self.lib, 'metro'))
        for kw in (dict(detail_within_mm=0, proxy_within_mm=5), dict(detail_within_mm=10, proxy_within_mm=5)):
            with self.assertRaises(ValueError):
                world_tiles.lod_policy(after, (0, 0), **kw)

    def test_world_reconstructs_byte_for_byte_also_in_a_fresh_store(self):
        c = self.three_tiles()
        lods = {'0,0': 'detail', '1,0': 'proxy', '-1,2': 'impostor'}
        final = world_tiles.apply_lod(self.lib, 'metro', lods, expected_head=c['revision']['revision_id'])['revision']
        report = world_tiles.reconstruct(self.lib, final['revision_id'])
        self.assertEqual((report['identical'], report['tiles_reconstructed']), (True, 3))
        # Same tenant, same assets, same seeds in an unrelated database: identical tiles.
        other = Workspace('megacity_district.v1')
        self.addCleanup(other.close)
        self.assertEqual(other.generator, self.ws.generator)
        root = world_tiles.create(other.library, 'metro', seed=2099, tile_size_mm=TILE)
        head = root['revision_id']
        for name, origin in (('gamma', (-50_000, 250_000, 0)), ('alpha', (50_000, 50_000, 0)), ('beta', (150_000, 50_000, 0))):
            head = world_tiles.place(other.library, 'metro', self.spec(name, origin), expected_head=head)['revision']['revision_id']
        twin = world_tiles.apply_lod(other.library, 'metro', lods, expected_head=head)['revision']
        self.assertEqual({k: (t['scene_blob'], t['plan_sha256']) for k, t in twin['tiles'].items()},
                         {k: (t['scene_blob'], t['plan_sha256']) for k, t in final['tiles'].items()})
        # A different world seed changes the tiles (the stage is seeded) but not the instance ids.
        seeded = world_tiles.create(other.library, 'metro2', seed=7, tile_size_mm=TILE)
        varied = world_tiles.place(other.library, 'metro2', self.spec('alpha', (50_000, 50_000, 0)), expected_head=seeded['revision_id'])
        self.assertNotEqual(varied['revision']['tiles']['0,0']['scene_blob'], c['revision']['tiles']['0,0']['scene_blob'])

    def test_integrity_tenancy_and_revocation(self):
        c = self.three_tiles()
        record = c['revision']
        self.assertEqual(world_tiles.read(self.lib, record['revision_id']), record)
        stranger = Workspace('megacity_district.v1', tenant='tenant_b')
        self.addCleanup(stranger.close)
        with self.assertRaises(ValueError):
            world_tiles.read(stranger.library, record['revision_id'])
        blob = record['tiles']['0,0']['scene_blob']
        original = self.lib._readblob(blob)
        self.lib._db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?', (original.replace(b'2099', b'2100', 1), 'tenant_a', blob))
        with self.assertRaises(ValueError):
            world_tiles.read(self.lib, record['revision_id'])
        self.lib._db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?', (original, 'tenant_a', blob))
        self.lib._db.execute('UPDATE aip_revision SET record=replace(record,?,?) WHERE tenant=? AND id=?',
                             ('"execution_authorized":false', '"execution_authorized":true', 'tenant_a', record['revision_id']))
        with self.assertRaises(ValueError):
            world_tiles.read(self.lib, record['revision_id'])
        self.lib._db.execute('UPDATE aip_revision SET record=replace(record,?,?) WHERE tenant=? AND id=?',
                             ('"execution_authorized":true', '"execution_authorized":false', 'tenant_a', record['revision_id']))
        self.lib.revoke(self.ws.materials['light'], reason='withdrawn', curator_authorized=True)
        with self.assertRaises(ValueError):
            world_tiles.read(self.lib, record['revision_id'])
        with self.assertRaises(ValueError):
            world_tiles.reconstruct(self.lib, record['revision_id'])
        with self.assertRaises(ValueError):
            self.place('delta', (250_000, 250_000, 0), record['revision_id'])

    def test_shapes_and_limits(self):
        for kw in (dict(seed=-1, tile_size_mm=TILE), dict(seed=1, tile_size_mm=5), dict(seed=1, tile_size_mm=10 ** 9)):
            with self.assertRaises(ValueError):
                world_tiles.create(self.lib, 'other', **kw)
        for world in ('Bad', 'x' * 30, ''):
            with self.assertRaises(ValueError):
                world_tiles.create(self.lib, world, seed=1, tile_size_mm=TILE)
        with self.assertRaises(ValueError):
            world_tiles.create(self.lib, 'metro', seed=2099, tile_size_mm=TILE)     # head already exists
        head = self.root['revision_id']
        for bad in ({**self.spec('a', (0, 0, 0)), 'tenant': 'x'}, {k: v for k, v in self.spec('a', (0, 0, 0)).items() if k != 'seed'},
                    self.spec('9bad', (0, 0, 0)), self.spec('a', (0.5, 0, 0)), self.spec('a', (0, 0)), 'spec'):
            with self.assertRaises(ValueError):
                world_tiles.place(self.lib, 'metro', bad, expected_head=head)
        with self.assertRaises(ValueError):
            world_tiles.place(self.lib, 'elsewhere', self.spec('a', (50_000, 50_000, 0)), expected_head=head)
        self.assertEqual(world_tiles.tile_of((-1, 199_999, 0), TILE), (-1, 1))


if __name__ == '__main__':
    unittest.main()
