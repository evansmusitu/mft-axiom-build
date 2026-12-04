"""Executable mesh bindings: offline rules, the committed genuine run, and (gated) a fresh native run."""
import copy
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from musitu_studio.studio.asset_intelligence import benchmark_suite, mesh_binding, mesh_convert, textures
from musitu_studio.studio.asset_intelligence.library import AssetLibrary
from musitu_studio.studio.asset_intelligence.registry import sha
from musitu_studio.studio.msl_native import verify, worker
from musitu_studio.studio.msl_v2.compile_plan import compile_scene
from musitu_studio.studio.msl_v2.normalize import canonical, digest
from musitu_studio.gates56.mix_connector import ConnectionClosed
from musitu_studio.studio.asset_intelligence import pipeline
from test_pipeline import PipelineCase

STUDIO = Path(__file__).resolve().parents[2]
RUN = STUDIO / 'msl_native' / 'evidence' / 'mesh_showcase'
CONFORMANCE = STUDIO / 'msl_native' / 'fixtures' / 'conformance_all_ops.json'
ROOT = os.environ.get('MUSITU_NATIVE_BLENDER_ROOT')
AUTHORIZATION = os.environ.get('MUSITU_NATIVE_AUTHORIZATION')


def reseal(document):
    document['binding_sha256'] = digest({k: v for k, v in document.items() if k != 'binding_sha256'})
    return document


class BindingRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.show = benchmark_suite.mesh_showcase()
        cls.scene, cls.binding = cls.show['scene_bytes'], cls.show['binding']
        cls.star = benchmark_suite.star_mesh()

    def test_showcase_binding_is_deterministic_and_self_checking(self):
        again = benchmark_suite.mesh_showcase()
        self.assertEqual((again['scene_bytes'], again['binding']), (self.scene, self.binding))
        self.assertEqual(self.show['asset_status'], 'OFFLINE_RECIPE_QUALIFIED')
        bound, estimate = mesh_binding.check(self.scene, self.binding)
        self.assertEqual(sorted(bound), ['star', 'star_left', 'star_right'])
        plan = compile_scene(self.scene)
        self.assertEqual(self.binding['plan_sha256'], plan['plan_sha256'])
        self.assertEqual(estimate, plan['estimate']['triangles'] + 3 * (40 - 12))
        self.assertEqual((self.binding['execution_authorized'], self.binding['commercial_approved']), (False, False))
        for facts in bound.values():
            self.assertEqual((facts['triangles'], facts['genus'], facts['mesh_sha256']), (40, 0, self.star['mesh_sha256']))
        # Uniform fit: the star touches its 2 x 0.6 x 2 placeholder in x and stays inside in y and z.
        self.assertAlmostEqual(bound['star']['half'][0], 1.0, places=5)
        self.assertLess(bound['star']['half'][1], 0.3)
        self.assertLess(bound['star']['half'][2], 1.0)
        self.assertEqual(mesh_binding.load(json.dumps(self.binding).encode()), self.binding)

    def test_every_tampering_of_a_binding_is_refused(self):
        def code(mutate, seal=True):
            document = copy.deepcopy(self.binding)
            mutate(document)
            if seal:
                reseal(document)
            with self.assertRaises(mesh_binding.BindingRejected) as caught:
                mesh_binding.check(self.scene, document)
            return caught.exception.code

        self.assertEqual(code(lambda d: d['nodes'][0]['vertices'][3].__setitem__(0, 0.5), seal=False), 'BINDING_DIGEST')
        self.assertEqual(code(lambda d: d.__setitem__('execution_authorized', True)), 'BINDING_AUTHORITY')
        self.assertEqual(code(lambda d: d.__setitem__('commercial_approved', True)), 'BINDING_AUTHORITY')
        self.assertEqual(code(lambda d: d.__setitem__('plan_sha256', '0' * 64)), 'BINDING_PLAN')
        self.assertEqual(code(lambda d: d.__setitem__('extra', 1)), 'BINDING_SHAPE')
        self.assertEqual(code(lambda d: d['nodes'][0].__setitem__('node', 'pedestal_missing')), 'BINDING_NODE')
        self.assertEqual(code(lambda d: d['nodes'][0].__setitem__('node', 'stage_floor')), 'BINDING_NODE')     # a plane, not a box
        self.assertEqual(code(lambda d: d['nodes'].reverse()), 'BINDING_NODE')
        self.assertEqual(code(lambda d: d['nodes'][0]['vertices'][3].__setitem__(0, 0.5)), 'BINDING_FACTS')
        self.assertEqual(code(lambda d: d['nodes'][0]['triangles'][0].reverse()), 'BINDING_MESH_NOT_A_CLOSED_SOLID')
        self.assertEqual(code(lambda d: d['nodes'][0]['triangles'].pop()), 'BINDING_MESH_NOT_A_CLOSED_SOLID')
        self.assertEqual(code(lambda d: d['nodes'][0]['triangles'][0].__setitem__(0, 999)), 'BINDING_GEOMETRY')
        self.assertEqual(code(lambda d: d['nodes'][0]['vertices'][0].__setitem__(0, float('1e9'))), 'BINDING_GEOMETRY')
        self.assertEqual(code(lambda d: d['nodes'][0]['vertices'][0].__setitem__(0, True)), 'BINDING_GEOMETRY')
        self.assertEqual(code(lambda d: d.__setitem__('estimated_triangles', 12)), 'BINDING_TRIANGLE_BUDGET')

        def grow(document):
            item = document['nodes'][0]
            item['vertices'] = [[x * 1.5 for x in v] for v in item['vertices']]
            item.update(mesh_binding._facts(item['vertices'], item['triangles']))
        self.assertEqual(code(grow), 'BINDING_FIT')                 # a mesh larger than its placeholder

        def shrink(document):
            item = document['nodes'][0]
            item['vertices'] = [[x * 0.5 for x in v] for v in item['vertices']]
            item.update(mesh_binding._facts(item['vertices'], item['triangles']))
        self.assertEqual(code(shrink), 'BINDING_FIT')               # not the fitted size either
        # A binding of this scene never verifies another scene.
        with self.assertRaises(mesh_binding.BindingRejected):
            mesh_binding.check(CONFORMANCE.read_bytes(), self.binding)
        for raw in (b'', b'{"a":1,"a":2}', b'[NaN]', b'\xff', b'x' * (mesh_binding.MAX_BYTES + 1)):
            with self.assertRaises(mesh_binding.BindingRejected):
                mesh_binding.load(raw)

    def test_only_closed_outward_solids_can_be_bound(self):
        open_box = mesh_convert.canonical_mesh(
            [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)],
            [0, 2, 1, 0, 3, 2, 0, 1, 5, 0, 5, 4, 1, 2, 6, 1, 6, 5, 2, 3, 7, 2, 7, 6, 3, 0, 4, 3, 4, 7], source_sha256='0' * 64)
        with self.assertRaises(mesh_binding.BindingRejected) as caught:
            mesh_binding.bind(self.scene, {'star': open_box})
        self.assertEqual(caught.exception.code, 'BINDING_MESH_NOT_A_CLOSED_SOLID')
        with self.assertRaises(mesh_binding.BindingRejected) as caught:
            mesh_binding.bind(self.scene, {'star': {**self.star, 'vertex_count': 3}})
        self.assertEqual(caught.exception.code, 'BINDING_MESH_INVALID')
        for bad in ({}, {'nope': self.star}, {'stage_floor': self.star}, {str(i): self.star for i in range(5)}):
            with self.assertRaises(mesh_binding.BindingRejected):
                mesh_binding.bind(self.scene, bad)

    def test_instanced_prototype_counts_every_user_in_the_budget(self):
        scene = CONFORMANCE.read_bytes()
        plan = compile_scene(scene)
        users = mesh_binding._users(plan)
        self.assertEqual(users['tile'], 10)                       # the prototype and its nine grid instances
        document = mesh_binding.bind(scene, {'tile': self.star})
        self.assertEqual(document['estimated_triangles'], plan['estimate']['triangles'] + 10 * (40 - 12))
        expected = verify.expectations(plan, mesh_binding.check(scene, document)[0])
        self.assertEqual(sum(1 for node in expected['nodes'].values() if node.get('mesh_owner') == 'tile' and node['triangles'] == 40), 10)
        self.assertEqual(expected['bound_extra_triangles'], 280)

    def test_quarantined_revoked_or_wrong_kind_assets_cannot_be_bound(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = AssetLibrary(Path(tmp) / 'lib.db', 'tenant_a')
            try:
                recipe = library.add_recipe('model', self.star, tags=['star'], dependencies=[], curator_authorized=True)['asset_id']
                self.assertEqual(library.status(recipe), 'OFFLINE_RECIPE_QUALIFIED')
                bound = mesh_binding.bind_assets(library, self.scene, {'star': recipe})
                self.assertEqual(bound['binding']['nodes'][0]['mesh_sha256'], self.star['mesh_sha256'])
                # The same geometry as external bytes stays QUARANTINED, with or without a conversion receipt.
                external = library.add('model', mesh_convert.to_mesh_only_glb(self.star), source='external file', license_id='CC0-1.0',
                                       license_evidence=b'claim', tags=[], dependencies=[])['asset_id']
                library.convert_model(external, curator_authorized=True)
                self.assertEqual(library.status(external), 'QUARANTINED')
                self.assertEqual(library.mesh(external)['mesh_sha256'], self.star['mesh_sha256'])
                for refused in (external, 'f' * 64):
                    with self.assertRaises(mesh_binding.BindingRejected) as caught:
                        mesh_binding.bind_assets(library, self.scene, {'star': refused})
                    self.assertEqual(caught.exception.code, 'BINDING_ASSET_NOT_QUALIFIED')
                with self.assertRaises(ValueError):                 # a typed mesh recipe must really be a canonical mesh
                    library.add_recipe('model', {**self.star, 'triangle_count': 41}, tags=[], dependencies=[], curator_authorized=True)
                with self.assertRaises(ValueError):
                    library.add_recipe('model', self.star, tags=[], dependencies=[], curator_authorized=False)
                library.revoke(recipe, reason='withdrawn', curator_authorized=True)
                with self.assertRaises(mesh_binding.BindingRejected):
                    mesh_binding.bind_assets(library, self.scene, {'star': recipe})
            finally:
                library.close()


class CommittedRun(unittest.TestCase):
    """The genuine run in msl_native/evidence/mesh_showcase, replayed offline."""

    @classmethod
    def setUpClass(cls):
        cls.show = benchmark_suite.mesh_showcase()
        cls.profile = worker.load_profile()

    def test_run_verifies_only_with_exactly_its_binding(self):
        scene, binding = self.show['scene_bytes'], self.show['binding']
        self.assertEqual(json.loads((RUN / 'mesh_binding.json').read_text()), binding)
        result = verify.verify_run(RUN, scene, self.profile, binding=binding)
        self.assertEqual((result['result'], result['qualification'], result['gate5_accepted'], result['gate6_accepted']),
                         ('PASS', 'LOCAL_NATIVE_RENDER_VERIFIED', False, False))
        self.assertEqual(result['checks']['mesh_binding']['binding_sha256'], binding['binding_sha256'])
        self.assertEqual(result['checks']['evidence']['native_triangles'], binding['estimated_triangles'])
        self.assertEqual(result['checks']['glb']['verified_triangles'], 136)
        receipt = json.loads((RUN / 'worker_receipt.json').read_text())
        self.assertEqual((receipt['state'], receipt['mesh_binding_sha256'], receipt['verification']), ('VERIFIED', binding['binding_sha256'], result))
        self.assertEqual((receipt['gate5_accepted'], receipt['gate6_accepted'], receipt['commercial_release'], receipt['execution_mode']),
                         (False, False, 'NO_GO', 'CPU_ONLY'))
        # Without the binding the run is a scene of boxes that does not match what Blender built.
        with self.assertRaises(verify.NativeMismatch) as caught:
            verify.verify_run(RUN, scene, self.profile)
        self.assertEqual(caught.exception.code, 'EVIDENCE_MESH_BINDING')
        # A different, self-consistent binding (only the big star bound) is not the one that was executed.
        other = mesh_binding.bind(scene, {'star': benchmark_suite.star_mesh()})
        with self.assertRaises(verify.NativeMismatch) as caught:
            verify.verify_run(RUN, scene, self.profile, binding=other)
        self.assertEqual(caught.exception.code, 'EVIDENCE_MESH_BINDING')
        forged = copy.deepcopy(binding)
        forged['nodes'][0]['vertices'][0][0] += 0.25
        with self.assertRaises(verify.NativeMismatch) as caught:
            verify.verify_run(RUN, scene, self.profile, binding=forged)
        self.assertEqual(caught.exception.code, 'MESH_BINDING_INVALID')

    def test_tampered_native_geometry_is_detected(self):
        scene, binding = self.show['scene_bytes'], self.show['binding']
        with tempfile.TemporaryDirectory() as tmp:
            copy_run = Path(tmp) / 'run'
            shutil.copytree(RUN, copy_run)
            reopen = json.loads((copy_run / 'reopen.json').read_text())
            target = next(o for o in reopen['objects'] if o.get('msl_id') == 'star')
            target['mesh']['triangles'] = 12                     # claims a cube was built after all
            (copy_run / 'reopen.json').write_text(json.dumps(reopen))
            with self.assertRaises(verify.NativeMismatch):
                verify.verify_run(copy_run, scene, self.profile, binding=binding)
        preview = textures.inspect_png((RUN / 'artifacts' / 'preview.png').read_bytes(), role='preview')
        self.assertFalse(preview['statistics']['uniform'])

    def test_bound_run_is_never_evidence_for_a_draft_of_the_plain_plan(self):
        from musitu_studio.studio.asset_intelligence import pipeline
        scene = self.show['scene_bytes']
        plan = compile_scene(scene)
        manifest = {'schema': pipeline.MANIFEST, 'assets': [], 'commercial_approved': False}
        trace = pipeline._extend([], 'mix_intent', division='scene_planning', input_tokens_ceiling=300, output_tokens_ceiling=300,
                                 model_invoked=False)
        trace = pipeline._extend(trace, 'asset_selection', asset_ids=[])
        trace = pipeline._extend(trace, 'asset_qualification', asset_manifest_sha256=digest(manifest), licences=[])
        trace = pipeline._extend(trace, 'msl_compile', scene_sha256=sha(scene), plan_sha256=plan['plan_sha256'], estimate=plan['estimate'])
        draft = {'schema': pipeline.DRAFT, 'scene_bytes': scene, 'scene_sha256': sha(scene), 'scene_id': plan['scene_id'],
                 'plan_sha256': plan['plan_sha256'], 'estimate': plan['estimate'], 'asset_manifest': manifest,
                 'asset_manifest_sha256': digest(manifest), 'placement': None, 'trace': trace, 'approval_required': True,
                 'execution_authorized': False, 'commercial_approved': False}
        receipt = json.loads((RUN / 'worker_receipt.json').read_text())
        self.assertEqual((receipt['plan_sha256'], receipt['scene_file_sha256']), (draft['plan_sha256'], draft['scene_sha256']))
        with self.assertRaisesRegex(ValueError, 'mesh binding'):
            pipeline.bind_native_evidence(draft, receipt)
        with self.assertRaisesRegex(ValueError, 'mesh binding'):
            pipeline.bind_native_evidence(draft, receipt, run_directory=RUN)

    def test_worker_refuses_an_invalid_binding_before_anything_starts(self):
        scene, binding = self.show['scene_bytes'], copy.deepcopy(self.show['binding'])
        binding['execution_authorized'] = True
        with tempfile.TemporaryDirectory() as tmp:
            scene_file = Path(tmp) / 'scene.json'
            scene_file.write_bytes(scene)
            with self.assertRaises(worker.NativeClosed) as caught:
                worker.execute(scene_file, sha(scene), tmp, tmp, authorization=worker.authorization('a' * 64), mesh_binding=binding)
            self.assertEqual(str(caught.exception), 'MESH_BINDING_INVALID')
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ['scene.json'])


class PipelineIntegration(PipelineCase):
    """Mesh assets through the same governed flow: draft, owner approval, zero-payable hold, reservation, evidence."""

    def test_mesh_assets_flow_through_draft_approval_admission_and_evidence(self):
        show = benchmark_suite.mesh_showcase()
        library = self.ws.library
        asset = library.add_recipe('model', benchmark_suite.star_mesh(), tags=['star'], dependencies=[], curator_authorized=True)['asset_id']
        base = show['base_scene_bytes']
        proposal = canonical({'schema': 'musitu.studio.scene-proposal.v2', 'base_revision_digest': sha(base),
                              'scene': json.loads(show['scene_bytes'])})
        nodes = {'star': asset, 'star_left': asset, 'star_right': asset}
        draft = pipeline.draft(library, proposal, base_scene=base, mix_job=self.job, mesh_assets=nodes)
        self.assertEqual(draft['mesh_binding'], show['binding'])
        self.assertEqual([s['stage'] for s in draft['trace']],
                         ['mix_intent', 'proposal', 'asset_selection', 'asset_qualification', 'mesh_binding', 'msl_compile'])
        self.assertEqual([a['asset_id'] for a in draft['asset_manifest']['assets']], [asset])
        self.assertEqual(draft['asset_manifest']['mesh_binding_sha256'], show['binding']['binding_sha256'])
        # The same scene without bindings is a different approval object: approving one never approves the other.
        plain = pipeline.draft(library, proposal, base_scene=base, mix_job=self.job)
        self.assertEqual(plain['plan_sha256'], draft['plan_sha256'])
        self.assertNotEqual(plain['asset_manifest_sha256'], draft['asset_manifest_sha256'])
        self.approved.add((plain['plan_sha256'], plain['asset_manifest_sha256']))
        with self.assertRaisesRegex(ConnectionClosed, 'PLAN_NOT_APPROVED'):
            self.admit(draft)
        self.approved.add((draft['plan_sha256'], draft['asset_manifest_sha256']))
        self.ledger.set_emergency_stop(False)
        admitted = self.admit(draft, max_cost_cents=40, credit_units=2)
        self.assertEqual(admitted['planning']['cost_held_microusd'], 0)
        self.assertEqual((admitted['reservation']['state'], admitted['reservation']['attempts']), ('QUEUED', 0))
        self.assertFalse(admitted['dispatch_authorized'])
        # The committed genuine run executed exactly this binding and re-verifies from its files.
        receipt = json.loads((RUN / 'worker_receipt.json').read_text())
        bound = pipeline.bind_native_evidence(draft, receipt, run_directory=RUN, trace=admitted['trace'])
        self.assertTrue(bound['reverified_from_files'])
        self.assertEqual([s['stage'] for s in bound['trace']][-3:], ['mix_hold', 'g56_reservation', 'artifact_verification'])
        self.assertEqual((bound['gate5_accepted'], bound['gate6_accepted'], bound['commercial_release']), (False, False, 'NO_GO'))
        with self.assertRaisesRegex(ValueError, 'mesh binding'):
            pipeline.bind_native_evidence(plain, receipt)
        # Tampering with how the binding is declared closes the draft.
        for mutate in (lambda d: d.pop('mesh_binding'),
                       lambda d: d.__setitem__('trace', [s for s in d['trace'] if s['stage'] != 'mesh_binding']),
                       lambda d: d['mesh_binding']['nodes'][0]['vertices'][0].__setitem__(0, 0.123),
                       lambda d: d['mesh_binding'].__setitem__('execution_authorized', True)):
            forged = copy.deepcopy(draft)
            mutate(forged)
            with self.assertRaises(ValueError):
                pipeline.admit(library, self.connector, forged, principal='owner', tenant='studio-tenant', studio_project='scene-project',
                               submission_key='flow-1', mix_job=self.job, demand=self.demand)
        injected = copy.deepcopy(plain)
        injected['mesh_binding'] = show['binding']
        with self.assertRaises(ValueError):
            pipeline._checked(injected)
        # Unqualified geometry never becomes a draft, and revocation closes admission of an existing one.
        external = library.add('model', mesh_convert.to_mesh_only_glb(benchmark_suite.star_mesh()), source='external file',
                               license_id='CC0-1.0', license_evidence=b'claim', tags=[], dependencies=[])['asset_id']
        with self.assertRaisesRegex(ValueError, 'BINDING_ASSET_NOT_QUALIFIED'):
            pipeline.draft(library, proposal, base_scene=base, mix_job=self.job, mesh_assets={'star': external})
        library.revoke(asset, reason='withdrawn', curator_authorized=True)
        with self.assertRaises(ValueError):
            self.admit(draft)


@unittest.skipUnless(ROOT and AUTHORIZATION, 'native execution is owner-authorized local evidence, not an offline test')
class NativeMeshRun(unittest.TestCase):
    def test_fresh_run_builds_the_same_verified_geometry(self):
        show = benchmark_suite.mesh_showcase()
        committed = json.loads((RUN / 'worker_receipt.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            scene_file = Path(tmp) / 'scene.json'
            scene_file.write_bytes(show['scene_bytes'])
            receipt = worker.execute(scene_file, sha(show['scene_bytes']), tmp, ROOT, authorization=worker.authorization(AUTHORIZATION),
                                     mesh_binding=show['binding'])
            self.assertEqual(receipt['state'], 'VERIFIED', receipt.get('failure_code'))
            fresh = textures.decode_png((Path(tmp) / receipt['scene_id'] / 'artifacts' / 'preview.png').read_bytes())
        self.assertEqual(receipt['verification']['checks']['glb']['semantic_sha256'], committed['verification']['checks']['glb']['semantic_sha256'])
        self.assertEqual(receipt['mesh_binding_sha256'], committed['mesh_binding_sha256'])
        before = textures.decode_png((RUN / 'artifacts' / 'preview.png').read_bytes())
        self.assertTrue(benchmark_suite.within_tolerance(benchmark_suite.image_difference(before, fresh)))


if __name__ == '__main__':
    unittest.main()
