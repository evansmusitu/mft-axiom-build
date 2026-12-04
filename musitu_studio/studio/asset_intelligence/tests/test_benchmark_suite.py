import json
import os
import tempfile
import unittest
from pathlib import Path

from musitu_studio.studio.asset_intelligence import benchmark_suite as suite
from musitu_studio.studio.asset_intelligence import generators, textures
from musitu_studio.studio.asset_intelligence.registry import sha
from musitu_studio.studio.msl_v2.compile_plan import compile_scene

EVIDENCE = Path(__file__).resolve().parents[1] / 'evidence' / 'benchmarks'
ROOT = os.environ.get('MUSITU_NATIVE_BLENDER_ROOT')
AUTHORIZATION = os.environ.get('MUSITU_NATIVE_AUTHORIZATION')
CASES = sorted(suite.SCENARIOS) + sorted(suite.COMPOSITES)


def load(name):
    return json.loads((EVIDENCE / name).read_text())


class ImageDifference(unittest.TestCase):
    def test_difference_is_exact_and_tolerance_is_bounded(self):
        def image(rows):
            return {'width': 2, 'height': 2, 'channels': 3, 'bit_depth': 8, 'rows': [bytes(r) for r in rows]}
        a = image([[0, 0, 0, 10, 10, 10], [20, 20, 20, 30, 30, 30]])
        b = image([[0, 0, 0, 10, 12, 10], [20, 20, 20, 30, 30, 47]])
        self.assertEqual(suite.image_difference(a, a), {'pixel_count': 4, 'differing_pixels': 0, 'max_channel_delta': 0, 'sum_abs_delta': 0})
        self.assertEqual(suite.image_difference(a, b), {'pixel_count': 4, 'differing_pixels': 2, 'max_channel_delta': 17, 'sum_abs_delta': 19})
        self.assertTrue(suite.within_tolerance({'pixel_count': 1000, 'differing_pixels': 50, 'max_channel_delta': 16}))
        self.assertFalse(suite.within_tolerance({'pixel_count': 1000, 'differing_pixels': 51, 'max_channel_delta': 1}))
        self.assertFalse(suite.within_tolerance({'pixel_count': 1000, 'differing_pixels': 1, 'max_channel_delta': 17}))
        with self.assertRaises(ValueError):
            suite.image_difference(a, {**a, 'width': 3})


class Structural(unittest.TestCase):
    def test_every_generator_has_a_scenario_and_required_subjects_are_present(self):
        self.assertEqual(sorted(suite.available()), sorted(suite.SCENARIOS))
        self.assertEqual({spec[1] for spec in suite.SCENARIOS.values()}, set(generators.GENERATORS))
        categories = {spec[0] for spec in suite.SCENARIOS.values()} | {c['category'] for c in suite.COMPOSITES.values()}
        for subject in ('GOD MODE - THE AWAKENING OF 2099', 'product visualization', 'architecture', 'ecosystems', 'characters'):
            self.assertIn(subject, categories)

    def test_structural_case_is_reproducible_and_levels_of_detail_are_ordered(self):
        for name in ('god_mode_2099', 'character_mannequin'):
            first, second = suite.structural(name), suite.structural(name)
            self.assertTrue(first['reproducible'])
            self.assertEqual((first['plan_sha256'], first['scene_sha256']), (second['plan_sha256'], second['scene_sha256']))
            levels = first['estimate_by_lod']
            self.assertLessEqual(levels['impostor']['instances'], levels['proxy']['instances'])
            self.assertLessEqual(levels['proxy']['instances'], levels['detail']['instances'])
            self.assertLess(levels['impostor']['source_nodes'], levels['detail']['source_nodes'])
            self.assertEqual(first['render'], 'NOT_RUN')

    def test_committed_structural_numbers_regenerate(self):
        committed = load('structural.json')
        self.assertEqual((committed['schema'], committed['kind']), (suite.SUITE, 'structural'))
        self.assertEqual(sorted(c['scenario'] for c in committed['cases']), sorted(suite.SCENARIOS))
        for case in committed['cases']:
            raw = suite.scene_bytes(case['scenario'])
            plan = compile_scene(raw)
            self.assertEqual((case['scene_sha256'], case['plan_sha256']), (sha(raw), plan['plan_sha256']), case['scenario'])
            self.assertEqual(case['estimate'], plan['estimate'])
            self.assertTrue(case['reproducible'])
        for case in committed['composites']:
            again = suite.composite(case['composite'])
            self.assertEqual((case['scene_sha256'], case['plan_sha256']), (sha(again['scene_bytes']), again['plan']['plan_sha256']))
            self.assertEqual(case['chain'], again['chain'])

    def test_composite_is_a_chain_of_reviewed_revisions_with_semantic_materials(self):
        result = suite.composite('god_mode_2099_awakening')
        chain = result['chain']
        self.assertEqual([link['generator'] for link in chain], ['megacity_district.v1', 'transport_corridor.v1', 'spacecraft.v1'])
        self.assertEqual(len({link['layer'] for link in chain}), 3)
        for before, after in zip(chain, chain[1:]):
            self.assertEqual(after['base_revision_digest'], before['revision_digest'])
        self.assertEqual(chain[-1]['revision_digest'], sha(result['scene_bytes']))
        self.assertEqual(chain[-1]['plan_sha256'], result['plan']['plan_sha256'])
        estimate = result['plan']['estimate']
        self.assertLessEqual(estimate['source_nodes'], 64)
        self.assertLessEqual(estimate['instances'], 128)
        self.assertEqual(estimate['source_nodes'], 2 + sum(link['cost']['nodes'] for link in chain))
        reports = result['material_reports']
        self.assertEqual(len(reports), 14)
        self.assertTrue(all(r['equivalence'] == 'NOT_CLAIMED' and r['lost_channels'] == [] for r in reports.values()))
        self.assertEqual(reports['district:light']['class'], 'neon')
        # Shared recipes are one material in the scene: 10 distinct recipes plus the two stage materials.
        self.assertEqual(len(compile_scene(result['scene_bytes'])['materials']), 12)

    def test_persistent_world_reuses_unchanged_tiles_and_reconstructs_exactly(self):
        world = suite.world_reuse()
        self.assertTrue(world['reconstruction_identical'])
        self.assertEqual(world['tiles'], 9)
        self.assertEqual(world['camera_move_rebuilt_tiles'] + world['camera_move_reused_tiles'], 9)
        self.assertGreater(world['camera_move_reused_tiles'], 0)
        self.assertLess(world['totals_after_lod']['triangles'], world['totals_all_detail']['triangles'])
        self.assertEqual(world['revision_id'], load('structural.json')['world']['revision_id'])


class NativeEvidence(unittest.TestCase):
    """Replays the committed genuine runs offline; nothing here starts Blender."""

    def setUp(self):
        self.native = load('native.json')
        self.cases = {case['scenario']: case for case in self.native['cases']}

    def test_every_case_was_verified_on_the_pinned_cpu_binary(self):
        self.assertEqual(sorted(self.cases), sorted(CASES))
        environment = self.native['environment']
        self.assertEqual(environment['blender']['release'], '4.5.17 LTS')
        self.assertTrue(environment['blender']['executable_verified'])
        self.assertEqual((environment['execution_mode'], environment['execution_scope']), ('CPU_ONLY', 'OWNER_AUTHORIZED_LOCAL_SANDBOX_CPU'))
        self.assertEqual((self.native['gate5_accepted'], self.native['gate6_accepted'], self.native['independent_approvals'],
                          self.native['commercial_release']), (False, False, '0/12', 'NO_GO'))
        for name, case in self.cases.items():
            self.assertEqual((case['state'], case['qualification']), ('VERIFIED', 'LOCAL_NATIVE_RENDER_VERIFIED'), name)
            self.assertGreaterEqual(case['runs'], 3)
            self.assertEqual((case['render']['engine'], case['render']['device'], case['render']['samples']), ('CYCLES', 'CPU', 8))
            # Structure is exactly reproducible; pixels are reproducible only within a tolerance.
            self.assertTrue(case['glb_semantic_reproducible'], name)
            difference = case['run_to_run_difference']
            self.assertEqual(case['preview_byte_reproducible'], difference['differing_pixels'] == 0, name)
            self.assertTrue(suite.within_tolerance(difference), name)
        summary = self.native['reproducibility']
        self.assertEqual(summary['glb_semantic_reproducible_cases'], len(self.cases))
        self.assertEqual(summary['preview_byte_reproducible_cases'],
                         sum(1 for case in self.cases.values() if case['preview_byte_reproducible']))
        self.assertLess(summary['preview_byte_reproducible_cases'], len(self.cases))     # the honest, measured state

    def test_committed_runs_executed_exactly_the_scenes_this_source_generates(self):
        for name, case in self.cases.items():
            raw = suite.scene_bytes(name)
            plan = compile_scene(raw)
            self.assertEqual((case['scene_sha256'], case['plan_sha256']), (sha(raw), plan['plan_sha256']), name)
            self.assertEqual(case['estimate'], plan['estimate'])
            # The compiler estimate is an upper bound of what the renderer really built.
            self.assertLessEqual(case['native_triangles'], case['estimated_triangles'])
            self.assertEqual(case['estimated_triangles'], plan['estimate']['triangles'])

    def test_receipts_and_previews_match_the_reported_numbers(self):
        for name, case in self.cases.items():
            receipt = load('receipts/%s.json' % name)
            self.assertEqual((receipt['state'], receipt['plan_sha256']), ('VERIFIED', case['plan_sha256']))
            self.assertEqual((receipt['gate5_accepted'], receipt['gate6_accepted'], receipt['commercial_release'], receipt['gpu_verified'],
                              receipt['independent_approvals']), (False, False, 'NO_GO', False, '0/12'))
            self.assertEqual(sorted(receipt['isolation']['environment_keys']), ['HOME', 'LANG', 'PATH', 'TMPDIR'])
            preview = (EVIDENCE / 'previews' / (name + '.png')).read_bytes()
            self.assertEqual(sha(preview), case['preview_sha256'])
            self.assertEqual(receipt['artifacts']['preview.png']['sha256'], case['preview_sha256'])
            decoded = textures.decode_png(preview)
            self.assertEqual((decoded['width'], decoded['height'], decoded['channels']), (320, 200, 3))
            self.assertEqual(textures.pixel_digest(decoded), case['pixel_sha256'])
            statistics = textures.image_statistics(decoded)
            self.assertEqual(statistics, case['image_statistics'])
            self.assertFalse(statistics['uniform'])
            # A frame where the subject covers almost nothing would be a broken benchmark.
            self.assertGreater(statistics['differing_numerator'] * 20, statistics['differing_denominator'], name)
            inspected = textures.inspect_png(preview, role='preview')
            self.assertEqual((inspected['status'], inspected['execution_authorized']), ('INSPECTED_QUARANTINED', False))

    def test_evidence_contains_no_host_paths_or_secrets(self):
        for path in sorted(EVIDENCE.rglob('*.json')):
            text = path.read_text()
            for needle in ('/home/', 'LOR_', 'ghp_', 'github_pat', 'Bearer ', '@gmail'):
                self.assertNotIn(needle, text, path.name)


class WorldShowcase(unittest.TestCase):
    """A persistent world of nine generators: rebuilt offline and compared with its committed genuine tile renders."""

    @classmethod
    def setUpClass(cls):
        cls.world = suite.showcase_world()
        cls.committed = json.loads((EVIDENCE.parent / 'world' / 'awakening.json').read_text())

    def test_world_exceeds_the_per_scene_caps_through_tiles_and_reconstructs(self):
        world = self.world
        self.assertTrue(world['reconstruction_identical'])
        self.assertEqual(world['history_revisions_verified'], 11)        # create, nine placements, one LOD change
        self.assertEqual(len({tile['generator'] for tile in world['tiles']}), 9)
        self.assertGreater(world['totals']['source_nodes'], 64)
        self.assertGreater(world['totals']['instances'], 128)
        for tile in world['tiles']:
            self.assertLessEqual(tile['estimate']['source_nodes'], 64)
            self.assertLessEqual(tile['estimate']['instances'], 128)
            self.assertEqual(sha(tile['scene_bytes']), tile['scene_sha256'])
            self.assertEqual(compile_scene(tile['scene_bytes'])['plan_sha256'], tile['plan_sha256'])

    def test_committed_tile_renders_are_of_exactly_this_world(self):
        committed, world = self.committed, self.world
        self.assertEqual((committed['revision_id'], committed['totals']), (world['revision_id'], world['totals']))
        self.assertEqual((committed['gate5_accepted'], committed['gate6_accepted'], committed['independent_approvals'],
                          committed['commercial_release']), (False, False, '0/12', 'NO_GO'))
        self.assertEqual(committed['environment']['execution_mode'], 'CPU_ONLY')
        by_tile = {tile['tile']: tile for tile in world['tiles']}
        self.assertEqual(len(committed['tiles']), 9)
        native_total = 0
        for item in committed['tiles']:
            rebuilt = by_tile[item['tile']]
            self.assertEqual((item['scenario'], item['lod'], item['scene_sha256'], item['plan_sha256']),
                             (rebuilt['scenario'], rebuilt['lod'], rebuilt['scene_sha256'], rebuilt['plan_sha256']))
            self.assertEqual((item['state'], item['qualification']), ('VERIFIED', 'LOCAL_NATIVE_RENDER_VERIFIED'))
            receipt = json.loads((EVIDENCE.parent / 'world' / 'receipts' / (item['scenario'] + '.json')).read_text())
            self.assertEqual((receipt['state'], receipt['plan_sha256'], receipt['scene_file_sha256']),
                             ('VERIFIED', item['plan_sha256'], item['scene_sha256']))
            self.assertEqual((receipt['gate5_accepted'], receipt['gate6_accepted'], receipt['gpu_verified']), (False, False, False))
            preview = (EVIDENCE.parent / 'world' / 'tiles' / (item['scenario'] + '.png')).read_bytes()
            self.assertEqual((sha(preview), receipt['artifacts']['preview.png']['sha256']), (item['preview_sha256'],) * 2)
            decoded = textures.decode_png(preview)
            self.assertEqual(textures.pixel_digest(decoded), item['pixel_sha256'])
            self.assertFalse(textures.image_statistics(decoded)['uniform'])
            self.assertLessEqual(item['native_triangles'], rebuilt['estimate']['triangles'])
            native_total += item['native_triangles']
        self.assertEqual(native_total, committed['native_triangles_total'])
        for path in sorted((EVIDENCE.parent / 'world').rglob('*.json')):
            for needle in ('/home/', 'LOR_', 'ghp_', '@gmail'):
                self.assertNotIn(needle, path.read_text(), path.name)


@unittest.skipUnless(ROOT and AUTHORIZATION, 'native execution is owner-authorized local evidence, not an offline test')
class NativeReproduction(unittest.TestCase):
    def test_rerendering_a_case_gives_the_committed_structure_and_pixels_within_tolerance(self):
        from musitu_studio.studio.msl_native import worker
        committed = {case['scenario']: case for case in load('native.json')['cases']}
        for name in ('god_mode_2099_awakening', 'architecture_interior'):
            with tempfile.TemporaryDirectory() as tmp:
                result, receipt = suite.run_native(name, blender_root=ROOT, authorization=worker.authorization(AUTHORIZATION),
                                                   output_root=tmp)
                self.assertEqual(result['state'], 'VERIFIED', receipt.get('failure'))
                rendered = textures.decode_png((Path(tmp) / receipt['scene_id'] / 'artifacts' / 'preview.png').read_bytes())
            before = textures.decode_png((EVIDENCE / 'previews' / (name + '.png')).read_bytes())
            self.assertTrue(suite.within_tolerance(suite.image_difference(before, rendered)), name)
            self.assertEqual(result['glb_semantic_sha256'], committed[name]['glb_semantic_sha256'])
            self.assertEqual(result['native_triangles'], committed[name]['native_triangles'])


if __name__ == '__main__':
    unittest.main()
