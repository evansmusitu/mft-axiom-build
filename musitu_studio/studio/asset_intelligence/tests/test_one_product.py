"""One product, end to end and offline: every division hands its exact output to the next one.

discovery -> asset proposal -> reviewed draft (MSL plan) -> owner approval -> zero-payable MIX hold ->
Gate 5/6 reservation (no dispatch) -> genuine native evidence for exactly that plan -> persistent world ->
OpenUSD projection. Nothing here starts Blender, calls a provider or dispatches work: the native receipt is
the committed, genuine benchmark run of the same plan.
"""
import json
import unittest
from pathlib import Path

from musitu_studio.studio.asset_intelligence import benchmark_suite, discovery, pipeline, usd_export, world_tiles
from musitu_studio.studio.asset_intelligence.registry import sha
from test_pipeline import PipelineCase

EVIDENCE = Path(__file__).resolve().parents[1] / 'evidence' / 'benchmarks'


class OneProduct(PipelineCase):
    def setUp(self):
        super().setUp()
        self.bench = benchmark_suite.Workbench('god_mode_2099')
        self.addCleanup(self.bench.close)

    def test_divisions_are_connected_by_exact_digests(self):
        library = self.bench.library
        # 1. Asset Intelligence: advisory, explainable discovery picks the generator; it approves nothing.
        ranking = discovery.rank(library, {'kind': 'generator', 'tags': ['benchmark'], 'limit': 5})
        self.assertTrue(ranking['advisory'])
        self.assertEqual(ranking['candidates'][0]['asset_id'], self.bench.generator)
        self.assertTrue(all(type(c['score']) is int for c in ranking['candidates']))
        # 2. Procedural production: one untrusted proposal becomes a reviewed, non-executable MSL draft.
        base = self.bench.base('detail')
        proposal = self.bench.request(base, 'detail')
        draft = pipeline.draft(library, proposal, base_scene=base, mix_job=self.job)
        self.assertEqual([s['stage'] for s in draft['trace']],
                         ['mix_intent', 'proposal', 'asset_selection', 'asset_qualification', 'msl_compile'])
        self.assertFalse(draft['execution_authorized'])
        # 3. Resource governance: nothing moves without the owner's approval of this exact plan and manifest.
        args = dict(principal='owner', tenant='studio-tenant', studio_project='scene-project', submission_key='flow-1',
                    mix_job=self.job, demand=self.demand)
        with self.assertRaises(Exception):
            pipeline.admit(library, self.connector, draft, **args)
        self.approved.add((draft['plan_sha256'], draft['asset_manifest_sha256']))
        # 4. MIX: a zero-payable planning hold on the free tier; then a Gate 5/6 reservation that cannot dispatch.
        self.ledger.set_emergency_stop(False)
        admitted = pipeline.admit(library, self.connector, draft, max_cost_cents=40, credit_units=2, **args)
        self.assertEqual(admitted['planning']['cost_held_microusd'], 0)
        self.assertEqual((admitted['reservation']['state'], admitted['reservation']['device'], admitted['reservation']['attempts'],
                          admitted['reservation']['payload_contract']), ('QUEUED', 'CPU', 0, 'musitu.blender.scene.v2'))
        self.assertEqual(admitted['reservation']['payload_sha256'], draft['scene_sha256'])
        self.assertFalse(admitted['dispatch_authorized'] or admitted['execution_authorized'])
        # 5. Blender compilation and artifact verification: the committed genuine CPU run executed exactly this plan.
        receipt = json.loads((EVIDENCE / 'receipts' / 'god_mode_2099.json').read_text())
        self.assertEqual((receipt['plan_sha256'], receipt['scene_file_sha256']), (draft['plan_sha256'], draft['scene_sha256']))
        bound = pipeline.bind_native_evidence(draft, receipt, trace=admitted['trace'])
        stages = [s['stage'] for s in bound['trace']]
        self.assertEqual(stages[:7], ['mix_intent', 'proposal', 'asset_selection', 'asset_qualification', 'msl_compile', 'mix_hold',
                                      'g56_reservation'])
        self.assertEqual(len(stages), 8)
        pipeline.verify_trace(bound['trace'])
        final = bound['trace'][-1]
        self.assertEqual((final['stage'], final['qualification']), ('artifact_verification', 'LOCAL_NATIVE_RENDER_VERIFIED'))
        self.assertEqual(final['artifact_sha256']['preview.png'], sha((EVIDENCE / 'previews' / 'god_mode_2099.png').read_bytes()))
        self.assertEqual((bound['plan_sha256'], bound['gate5_accepted'], bound['gate6_accepted'], bound['independent_approvals'],
                          bound['commercial_release']), (draft['plan_sha256'], False, False, '0/12', 'NO_GO'))
        self.assertFalse(final['gate5_accepted'] or final['gate6_accepted'])
        # Evidence of another plan can never be bound to this draft.
        other = json.loads((EVIDENCE / 'receipts' / 'architecture_tower.json').read_text())
        with self.assertRaises(ValueError):
            pipeline.bind_native_evidence(draft, other, trace=admitted['trace'])
        # 6. Persistent creative world: the same assets placed into an immutable, exactly reconstructible world.
        head = world_tiles.create(library, 'awakening', seed=2099, tile_size_mm=100_000)['revision_id']
        spec = {'generator_asset': self.bench.generator, 'instance_id': 'district', 'seed': 2099, 'lod': 'proxy',
                'origin_mm': [50_000, 50_000, 0], 'yaw_quarter_turns': 0, 'scale_permille': 50, 'params': self.bench.params,
                'materials': dict(self.bench.materials)}
        placed = world_tiles.place(library, 'awakening', spec, expected_head=head)['revision']
        report = world_tiles.reconstruct(library, placed['revision_id'])
        self.assertTrue(report['identical'])
        self.assertEqual(report['history_revisions_verified'], 2)
        self.assertEqual(set(placed['asset_ids']), set(a['asset_id'] for a in draft['asset_manifest']['assets']))
        # 7. Interchange: a derived, one-way OpenUSD projection of the very same plan.
        projection = usd_export.export_usda(draft['scene_bytes'])['report']
        self.assertEqual(projection['plan_sha256'], draft['plan_sha256'])
        self.assertEqual(projection['equivalence'], 'NOT_CLAIMED')
        # Revocation reaches every division at once.
        library.revoke(self.bench.generator, reason='withdrawn', curator_authorized=True)
        with self.assertRaises(ValueError):
            pipeline.draft(library, proposal, base_scene=base, mix_job=self.job)
        with self.assertRaises(ValueError):
            world_tiles.reconstruct(library, placed['revision_id'])
        self.assertEqual(discovery.rank(library, {'kind': 'generator', 'tags': ['benchmark'], 'limit': 5})['candidates'], [])


if __name__ == '__main__':
    unittest.main()
