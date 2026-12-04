"""End-to-end offline flow: MIX intent -> proposal -> assets -> MSL -> approval -> Gate 5/6 -> artifacts.

Every verifier is a fake fixture; no provider, model, worker or Blender process
is used. The native evidence replayed at the end is the genuine checked-in run.
"""
import copy
import dataclasses
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from musitu_studio.gates56.ledger import GateClosed, StudioG56Ledger, VerifiedProviderCap
from musitu_studio.gates56.mix_connector import ConnectionClosed
from musitu_studio.gates56.msl_connector import StudioMslGate56Connector
from musitu_studio.mix.engine import DIVISIONS, SECRET_NAME, Job, ModelEvidence, ProviderEvidence, QuotaEvidence
from musitu_studio.mix.free_only import FreeOnlyStudioMix
from musitu_studio.mix.registry import StudioVerifiedCandidateRegistry
from musitu_studio.studio.asset_intelligence import pipeline, production_v2
from musitu_studio.studio.asset_intelligence.registry import LICENSE, sha
from musitu_studio.studio.msl_v2.normalize import canonical
from generator_contract import Workspace
from test_generators import CITY

NOW = 1800000000
REPO = Path(__file__).resolve().parents[4]
NATIVE = REPO / 'musitu_studio/studio/msl_native'


class PipelineCase(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace('megacity_district.v1')
        self.addCleanup(self.ws.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.provider = ProviderEvidence('studio-project', '123456789', SECRET_NAME, True, True, 'FREE', 5, 100000, 0, 0,
                                         False, NOW - 100, NOW + 1000, NOW - 2, NOW + 20)
        models = [ModelEvidence('studio-project', 'gemini-3.5-flash-lite', frozenset({'structured_scene', 'spatial_3d'}),
                                frozenset(), 7, True, True, True, True, True, NOW - 2, NOW + 20)]
        quota = QuotaEvidence('studio-project', 'gemini-3.5-flash-lite', 2, 2, 5000, NOW - 2, NOW + 20)
        self.mix = FreeOnlyStudioMix(str(root / 'mix.sqlite'), emergency_stopped=lambda: False,
                                     registry=StudioVerifiedCandidateRegistry(REPO / 'musitu_studio/mix/registry_snapshot_20261204.json'),
                                     project_id='studio-project', project_number='123456789', read_models=lambda: models,
                                     read_provider=lambda: self.provider, read_quota=lambda m: quota,
                                     read_tool=lambda m, t: None, now=lambda: NOW)
        self.ledger = StudioG56Ledger(root / 'g56.sqlite',
                                      provider_guard=lambda: VerifiedProviderCap('MODAL', 'simulated-only-cap', 200, 200, NOW, True, 'test-workspace'),
                                      expected_workspace='test-workspace',
                                      authorization=lambda purpose: purpose in ('CONFIGURE_TENANT', 'ARM_COMPUTE'),
                                      quote_verifier=lambda *args: True, now=lambda: NOW)
        self.ledger.configure_tenant('studio-tenant', daily_cents=60, monthly_cents=60, max_active=1, total_credit_units=5)
        self.approved = set()
        self.connector = StudioMslGate56Connector(
            root / 'bind.sqlite', mix=self.mix, ledger=self.ledger,
            authorize=lambda principal, tenant, project, action: principal == 'owner' and tenant == 'studio-tenant'
            and project == 'scene-project' and action in ('PLAN', 'QUEUE', 'READ'),
            approve=lambda tenant, project, plan, manifest: (plan, manifest) in self.approved)
        self.job = Job('scene_planning', 'flow-1', 300, 300)
        self.demand = {d: (3 if d == 'scene_planning' else 0) for d in DIVISIONS}
        self.base = self.ws.base(CITY, scale=50)

    def city_draft(self):
        return pipeline.draft(self.ws.library, self.ws.request(self.base, CITY, scale_permille=50), base_scene=self.base, mix_job=self.job)

    def admit(self, draft, **kw):
        args = dict(principal='owner', tenant='studio-tenant', studio_project='scene-project', submission_key='flow-1',
                    mix_job=self.job, demand=self.demand)
        args.update(kw)
        return pipeline.admit(self.ws.library, self.connector, draft, **args)


class FlowTests(PipelineCase):
    def test_generator_proposal_flows_to_a_ledger_reservation_without_dispatch(self):
        draft = self.city_draft()
        self.assertTrue(draft['approval_required'])
        self.assertFalse(draft['execution_authorized'])
        self.assertEqual([s['stage'] for s in draft['trace']],
                         ['mix_intent', 'proposal', 'asset_selection', 'asset_qualification', 'msl_compile'])
        self.assertFalse(draft['trace'][0]['model_invoked'])
        self.assertEqual(len(draft['asset_manifest']['assets']), 5)
        self.assertEqual({a['license_id'] for a in draft['asset_manifest']['assets']}, {LICENSE})
        # Not approved yet: the connector refuses and no planning hold exists.
        with self.assertRaisesRegex(ConnectionClosed, 'PLAN_NOT_APPROVED'):
            self.admit(draft)
        self.approved.add((draft['plan_sha256'], draft['asset_manifest_sha256']))
        planned = self.admit(draft)
        self.assertEqual(planned['planning']['state'], 'PLANNED_NO_DISPATCH')
        self.assertEqual(planned['planning']['cost_held_microusd'], 0)
        self.assertIsNone(planned['reservation'])
        # The existing kill switch is ON by default; a reservation needs the operator to open it.
        with self.assertRaisesRegex(GateClosed, 'STUDIO_COMPUTE_KILL_SWITCH_ON'):
            self.admit(draft, max_cost_cents=40, credit_units=2)
        self.ledger.set_emergency_stop(False)
        admitted = self.admit(draft, max_cost_cents=40, credit_units=2)
        self.assertEqual((admitted['reservation']['state'], admitted['reservation']['device'], admitted['reservation']['attempts']),
                         ('QUEUED', 'CPU', 0))
        self.assertEqual(admitted['reservation']['payload_sha256'], draft['scene_sha256'])
        self.assertFalse(admitted['dispatch_authorized'])
        document = pipeline.trace_document(admitted['trace'])
        self.assertEqual(document['stage_names'][-2:], ['mix_hold', 'g56_reservation'])
        self.assertEqual(document['head_sha256'], admitted['trace'][-1]['stage_sha256'])

    def test_legacy_v1_generator_proposal_uses_the_same_flow(self):
        legacy = self.ws.library.add('generator', canonical({'op': 'city_rows.v1', 'version': '1.0.0'}), source='synthetic fixture',
                                     license_id=LICENSE, license_evidence=b'fixture only', tags=[], dependencies=[], synthetic=True)['asset_id']
        materials = [self.ws.materials['structure'], self.ws.materials['light']]
        request = canonical(dict(schema='musitu.studio.asset-proposal.v1', base_revision_digest=sha(self.base), generator_asset=legacy,
                                 instance_id='rows_one', material_assets=materials, rows=2, columns=3, spacing_m=8, seed=2099,
                                 lod='proxy', origin_m=[0, 0, 0]))
        draft = pipeline.draft(self.ws.library, request, base_scene=self.base, mix_job=self.job)
        self.assertEqual(draft['trace'][1]['schema'], 'musitu.studio.asset-proposal.v1')
        self.assertEqual({a['status'] for a in draft['asset_manifest']['assets']}, {'OFFLINE_FIXTURE_ONLY'})
        self.assertIsNone(draft['placement'])

    def test_revocation_or_tampering_between_draft_and_admission_closes(self):
        draft = self.city_draft()
        self.approved.add((draft['plan_sha256'], draft['asset_manifest_sha256']))
        cases = {
            'scene bytes': lambda d: d.update(scene_bytes=d['scene_bytes'].replace(b'2099', b'2100', 1)),
            'plan digest': lambda d: d.update(plan_sha256='0' * 64),
            'manifest': lambda d: d['asset_manifest']['assets'].pop(),
            'trace stage': lambda d: d['trace'][2].update(asset_ids=[]),
            'trace order': lambda d: d['trace'].reverse(),
            'trace removal': lambda d: d['trace'].pop(1),
            'schema': lambda d: d.update(schema='x'),
        }
        for label, edit in cases.items():
            changed = copy.deepcopy(draft)
            edit(changed)
            with self.subTest(case=label), self.assertRaises(ValueError):
                self.admit(changed)
        self.ws.library.revoke(self.ws.materials['accent'], reason='licence withdrawn', curator_authorized=True)
        with self.assertRaises(ValueError):
            self.admit(draft)
        with self.assertRaises(ValueError):
            self.city_draft()

    def test_payable_provider_never_reaches_a_hold(self):
        draft = self.city_draft()
        self.approved.add((draft['plan_sha256'], draft['asset_manifest_sha256']))
        self.provider = dataclasses.replace(self.provider, tier='PAID', spend_limit_microusd=1000, spend_evidence_verified=True)
        with self.assertRaisesRegex(ConnectionClosed, 'STUDIO_ZERO_PAYABLE_FREE_TIER_REQUIRED'):
            self.admit(draft)

    def test_unsupported_or_malformed_proposals(self):
        for raw in (b'{"schema":"musitu.blender.job.v1"}', b'{"schema":"musitu.studio.asset-proposal.v3"}', b'{}', b'[]',
                    b'{"schema":1,"schema":2}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                pipeline.draft(self.ws.library, raw, base_scene=self.base, mix_job=self.job)
        with self.assertRaises(ValueError):
            pipeline.draft(self.ws.library, 'text', base_scene=self.base, mix_job=self.job)
        with self.assertRaises(ValueError):
            pipeline.verify_trace([])


class NativeEvidenceTests(PipelineCase):
    """Binds the genuine checked-in native run of the conformance scene to a pipeline draft."""

    def setUp(self):
        super().setUp()
        self.scene = (NATIVE / 'fixtures/conformance_all_ops.json').read_bytes()
        proposal = canonical({'schema': 'musitu.studio.scene-proposal.v2', 'base_revision_digest': sha(self.scene),
                              'scene': json.loads(self.scene)})
        self.draft = pipeline.draft(self.ws.library, proposal, base_scene=self.scene, mix_job=self.job)
        self.run = Path(self.tmp.name) / 'run'
        shutil.copytree(NATIVE / 'evidence/conformance_all_ops', self.run)
        self.receipt = json.loads((self.run / 'worker_receipt.json').read_text())

    def test_scene_proposal_draft_is_the_exact_executed_scene(self):
        self.assertEqual(self.draft['scene_bytes'], self.scene)
        self.assertEqual(self.draft['asset_manifest']['assets'], [])
        self.assertEqual(self.draft['plan_sha256'], self.receipt['plan_sha256'])

    def test_genuine_run_binds_and_reverifies_from_files(self):
        record = pipeline.bind_native_evidence(self.draft, self.receipt, run_directory=self.run)
        self.assertEqual(record['qualification'], 'LOCAL_NATIVE_RENDER_VERIFIED')
        self.assertTrue(record['reverified_from_files'])
        self.assertFalse(record['gate5_accepted'])
        self.assertFalse(record['gate6_accepted'])
        self.assertEqual((record['independent_approvals'], record['commercial_release']), ('0/12', 'NO_GO'))
        self.assertEqual(record['trace'][-1]['stage'], 'artifact_verification')
        self.assertEqual(pipeline.verify_trace(record['trace']), record['trace_sha256'])

    def test_evidence_for_another_plan_or_edited_evidence_is_refused(self):
        other = self.city_draft()
        with self.assertRaises(ValueError):
            pipeline.bind_native_evidence(other, self.receipt)
        for label, edit in {'state': lambda r: r.update(state='FAILED'), 'gate5': lambda r: r.update(gate5_accepted=True),
                            'gate6': lambda r: r.update(gate6_accepted=True), 'gpu': lambda r: r.update(execution_mode='GPU'),
                            'unverified': lambda r: r.update(native_render_verified=False),
                            'schema': lambda r: r.update(schema='musitu.blender.worker-receipt.v1'),
                            'verification': lambda r: r['verification']['checks']['glb'].update(semantic_sha256='0' * 64)}.items():
            changed = copy.deepcopy(self.receipt)
            edit(changed)
            with self.subTest(case=label), self.assertRaises(ValueError):
                pipeline.bind_native_evidence(self.draft, changed, run_directory=self.run)
        glb = self.run / 'artifacts' / 'scene.glb'
        data = bytearray(glb.read_bytes())
        data[-5] ^= 1
        glb.write_bytes(bytes(data))
        with self.assertRaises(ValueError):
            pipeline.bind_native_evidence(self.draft, self.receipt, run_directory=self.run)


if __name__ == '__main__':
    unittest.main()
