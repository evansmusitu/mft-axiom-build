import copy
import json
import unittest
from pathlib import Path

from musitu_studio.studio.asset_intelligence import benchmark_suite, materialx_check, usd_export
from musitu_studio.studio.msl_native import verify
from musitu_studio.studio.msl_v2.compile_plan import compile_scene

STUDIO = Path(__file__).resolve().parents[2]
EVIDENCE = STUDIO / 'asset_intelligence' / 'evidence' / 'interop'
SCENES = {'conformance_all_ops': STUDIO / 'msl_native' / 'fixtures' / 'conformance_all_ops.json',
          'orbit_reveal': STUDIO / 'msl_v2' / 'fixtures' / 'orbit_reveal.json'}


def oracle(name):
    return json.loads((EVIDENCE / (name + '.usd_oracle.json')).read_text())


class UsdProjection(unittest.TestCase):
    def test_export_is_deterministic_self_contained_and_reported(self):
        for name, path in SCENES.items():
            raw = path.read_bytes()
            first, second = usd_export.export_usda(raw), usd_export.export_usda(raw)
            self.assertEqual(first, second)
            text, report = first['usda'], first['report']
            self.assertEqual((EVIDENCE / (name + '.usda')).read_text(), text)
            self.assertTrue(text.startswith('#usda 1.0\n') and 'defaultPrim = "MSL"' in text and 'upAxis = "Z"' in text)
            self.assertNotIn('@', text)                      # no asset path, reference, payload or sublayer
            for word in ('subLayers', 'payload', 'references', 'variantSet'):
                self.assertNotIn(word, text)
            self.assertEqual(text.count('{'), text.count('}'))
            self.assertEqual(report['plan_sha256'], compile_scene(raw)['plan_sha256'])
            self.assertEqual((report['equivalence'], report['round_trip'], report['execution_authorized'], report['commercial_approved']),
                             ('NOT_CLAIMED', 'NOT_SUPPORTED', False, False))
            self.assertEqual(report['source_of_truth'], 'musitu.blender.scene.v2')
            self.assertGreaterEqual(len(report['loss']), 6)

    def test_invalid_scene_never_exports(self):
        for raw in (b'', b'{}', b'[]', SCENES['orbit_reveal'].read_bytes()[:-9]):
            with self.assertRaises(ValueError):
                usd_export.export_usda(raw)

    def test_track_sampling_matches_native_verifier(self):
        plan = compile_scene(SCENES['conformance_all_ops'].read_bytes())
        self.assertEqual(len(plan['tracks']), 4)
        for track in plan['tracks']:
            for tick in range(plan['end_tick']):
                self.assertEqual(usd_export.track_value(track, tick + 1), list(verify.track_value(track, tick)))

    def test_generated_megacity_exports_with_instancing(self):
        raw = benchmark_suite.scene_bytes('god_mode_2099')
        plan = compile_scene(raw)
        result = usd_export.export_usda(raw)
        expected = verify.expectations(plan)
        self.assertEqual(result['report']['prims']['prototypes'], expected['unique_meshes'])
        self.assertEqual(result['report']['prims']['nodes'] + result['report']['prims']['instances'], len(expected['nodes']))
        self.assertEqual(result['usda'].count('instanceable = true'), expected['mesh_objects'])
        self.assertEqual(set(usd_export.world_matrices(plan)), set(expected['nodes']))

    def test_openusd_oracle_evidence_replays(self):
        for name, path in SCENES.items():
            result = usd_export.check_oracle(path.read_bytes(), oracle(name))
            self.assertEqual(result['status'], 'USD_PROJECTION_STRUCTURALLY_VERIFIED')
            self.assertEqual(result['usd_version'], [0, 25, 2])
            self.assertEqual(result['equivalence'], 'NOT_CLAIMED')
        self.assertEqual(usd_export.check_oracle(SCENES['conformance_all_ops'].read_bytes(), oracle('conformance_all_ops'))['nodes_checked'], 31)

    def test_blender_and_openusd_agree_on_world_placement(self):
        """Two independent engines evaluated the same MSL plan: Blender (reopen evidence) and OpenUSD (oracle)."""
        for name in SCENES:
            reopen = json.loads((STUDIO / 'msl_native' / 'evidence' / name / 'reopen.json').read_text())
            by_leaf = {}
            for prim in oracle(name)['prims']:
                if prim['path'].count('/') > 2 and prim['path'].split('/')[2] in ('Nodes', 'Lights', 'Cameras'):
                    by_leaf[prim['path'].rsplit('/', 1)[1]] = prim
            compared = aimed = 0
            for item in reopen['objects']:
                prim = by_leaf[item['msl_id']]
                for a, b in zip(prim['world_translation'], item['world_location']):
                    self.assertAlmostEqual(a, b, delta=1e-4 * max(1, abs(b)))
                compared += 1
                if item['type'] in ('CAMERA', 'LIGHT') and prim['type'] != 'SphereLight':
                    for a, b in zip(prim['world_minus_z'], item['world_minus_z']):
                        self.assertAlmostEqual(a, b, delta=1e-5)
                    aimed += 1
            self.assertEqual(compared, len(reopen['objects']))
            self.assertEqual(compared, reopen['counts']['objects'])
            self.assertGreaterEqual(aimed, 1)

    def test_oracle_tampering_is_detected(self):
        raw = SCENES['conformance_all_ops'].read_bytes()
        good = oracle('conformance_all_ops')
        node = next(i for i, p in enumerate(good['prims']) if p['path'].startswith('/MSL/Nodes/') and p['instance'])
        tracked = next(i for i, p in enumerate(good['prims']) if 'evaluated' in p)
        attribute = sorted(good['prims'][tracked]['evaluated'])[0]

        def change(mutator):
            bad = copy.deepcopy(good)
            mutator(bad)
            with self.assertRaises(usd_export.UsdRejected) as caught:
                usd_export.check_oracle(raw, bad)
            return caught.exception.code

        cases = {
            'USD_ORACLE_INPUT': lambda o: o.__setitem__('usda_sha256', '0' * 64),
            'USD_ORACLE_IMPORT': lambda o: o.__setitem__('imported', False),
            'USD_ORACLE_STAGE': lambda o: o.__setitem__('up_axis', 'Y'),
            'USD_ORACLE_TIME': lambda o: o.__setitem__('fps', 24.0),
            'USD_ORACLE_EXTERNAL': lambda o: o.__setitem__('external_references', ['./other.usd']),
            'USD_ORACLE_TRANSFORM': lambda o: o['prims'][node]['world_matrix'][0].__setitem__(3, 999.0),
            'USD_ORACLE_BOUNDS': lambda o: o['prims'][node]['world_bounds'][1].__setitem__(2, 999.0),
            'USD_ORACLE_BINDING': lambda o: o['prims'][node].__setitem__('material', '/MSL/Materials/other'),
            'USD_ORACLE_NODE_MISSING': lambda o: o['prims'].pop(node),
            'USD_ORACLE_PROTOTYPES': lambda o: o.__setitem__('prototype_count', 1),
            'USD_ORACLE_TRACK_VALUE': lambda o: o['prims'][tracked]['evaluated'][attribute][3][1].__setitem__(0, 77.0),
            'USD_ORACLE_TRACK_RANGE': lambda o: o['prims'][tracked]['evaluated'][attribute].pop(),
            'USD_ORACLE_NODE_SET': lambda o: o['prims'].append({**o['prims'][node], 'path': '/MSL/Nodes/world/smuggled'}),
        }
        for code, mutator in cases.items():
            self.assertEqual(change(mutator), code)
        # Evidence of one scene never verifies another scene.
        with self.assertRaises(usd_export.UsdRejected):
            usd_export.check_oracle(SCENES['orbit_reveal'].read_bytes(), good)


class SourceProfiles(unittest.TestCase):
    def test_mesh_record_names_the_parser_that_produced_it(self):
        from musitu_studio.studio.asset_intelligence import interchange, mesh_convert
        obj = b'v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nf 1 3 2\nf 1 2 4\nf 2 3 4\nf 3 1 4\n'
        record = interchange.convert_obj(obj)
        self.assertEqual(record['source_profile'], 'musitu.studio.obj-mesh-profile.v1')
        self.assertEqual(mesh_convert.verify_mesh(record), record)
        self.assertEqual(len(mesh_convert.SOURCE_PROFILES), 3)
        forged = {**record, 'source_profile': 'musitu.studio.fbx-mesh-profile.v1'}
        with self.assertRaises(mesh_convert.MeshRejected) as caught:
            mesh_convert.verify_mesh(forged)
        self.assertEqual(caught.exception.code, 'MESH_RECORD_SCHEMA')
        # A record is self-consistent data: relabelling the parser is not detectable from the arrays alone.
        # Provenance is proven only by converting the source bytes again and comparing the whole record.
        relabelled = mesh_convert.verify_mesh({**record, 'source_profile': mesh_convert.PROFILE})
        self.assertEqual(relabelled['mesh_sha256'], record['mesh_sha256'])
        self.assertNotEqual(relabelled, interchange.convert_obj(obj))
        with self.assertRaises(mesh_convert.MeshRejected) as caught:
            mesh_convert.canonical_mesh([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [0, 1, 2], source_sha256='0' * 64, profile='other')
        self.assertEqual(caught.exception.code, 'MESH_PROFILE_UNSUPPORTED')


class MaterialXEvidence(unittest.TestCase):
    def setUp(self):
        self.oracle = json.loads((EVIDENCE / 'materialx_starter_pack.oracle.json').read_text())
        self.documents = materialx_check.starter_pack_documents()

    def test_real_materialx_accepted_every_starter_document(self):
        result = materialx_check.check_oracle(self.documents, self.oracle)
        self.assertEqual((result['status'], result['equivalence']), ('MATERIALX_STRUCTURALLY_VALID', 'NOT_CLAIMED'))
        self.assertEqual(result['documents'], len(self.documents))
        self.assertGreaterEqual(result['documents'], 24)
        self.assertEqual(result['materialx_version'], '1.39.2')

    def test_materialx_evidence_tampering_is_detected(self):
        name = sorted(self.documents)[0]

        def change(mutator):
            bad = copy.deepcopy(self.oracle)
            mutator(bad)
            with self.assertRaises(materialx_check.MaterialXMismatch) as caught:
                materialx_check.check_oracle(self.documents, bad)
            return caught.exception.code

        self.assertEqual(change(lambda o: o['documents'][name].__setitem__('sha256', '0' * 64)), 'MATERIALX_ORACLE_INPUT')
        self.assertEqual(change(lambda o: o['documents'][name].__setitem__('valid', False)), 'MATERIALX_ORACLE_INVALID')
        self.assertEqual(change(lambda o: o['documents'].pop(name)), 'MATERIALX_ORACLE_DOCUMENT_SET')
        self.assertEqual(change(lambda o: o['documents'][name].__setitem__('nodedef', None)), 'MATERIALX_ORACLE_STRUCTURE')
        self.assertEqual(change(lambda o: o['documents'][name]['inputs']['base_color'].__setitem__('declared_type', None)), 'MATERIALX_ORACLE_INPUT_TYPES')
        self.assertEqual(change(lambda o: o.__setitem__('open_pbr_nodedef', False)), 'MATERIALX_ORACLE_LIBRARY')
        self.assertEqual(change(lambda o: o.__setitem__('materialx_version', '1.38.0')), 'MATERIALX_ORACLE_VERSION')
        changed = dict(self.documents)
        changed[name] = changed[name].replace('1.000000', '0.500000', 1)
        with self.assertRaises(materialx_check.MaterialXMismatch):
            materialx_check.check_oracle(changed, self.oracle)


if __name__ == '__main__':
    unittest.main()
