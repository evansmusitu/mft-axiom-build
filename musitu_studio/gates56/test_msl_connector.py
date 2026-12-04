"""Offline integration contract for MSL V2 plans. Every verifier below is a fake fixture.

No provider, network, model, worker or Blender process is used or started.
"""
import dataclasses
import hashlib
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest
from unittest import mock

from musitu_studio.gates56.blender_bridge import IsolatedBlenderBridge, LocalPrivateArtifacts
from musitu_studio.gates56.ledger import GateClosed, StudioG56Ledger, VerifiedProviderCap
from musitu_studio.gates56.mix_connector import ConnectionClosed, StudioMixGate56Connector
from musitu_studio.gates56.msl_connector import PAYLOAD_CONTRACT, PROFILE_LIMITS, StudioMslGate56Connector
from musitu_studio.mix.engine import (DIVISIONS, SECRET_NAME, Job, MixClosed, ModelEvidence, ProviderEvidence,
                                      QuotaEvidence, StudioMix)
from musitu_studio.mix.free_only import FreeOnlyStudioMix
from musitu_studio.mix.registry import StudioVerifiedCandidateRegistry
from musitu_studio.studio.msl_v2.compile_plan import compile_scene

NOW = 1800000000
REPO = Path(__file__).resolve().parents[2]
SCENE = (REPO / 'musitu_studio/studio/msl_v2/fixtures/orbit_reveal.json').read_bytes()
MANIFEST = hashlib.sha256(b'synthetic asset manifest: no external assets').hexdigest()


class MslConnectorTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.scene = SCENE
        self.sha = hashlib.sha256(self.scene).hexdigest()
        self.plan = compile_scene(self.scene)
        self.provider = ProviderEvidence('studio-project', '123456789', SECRET_NAME, True, True, 'FREE', 5, 100000, 0, 0,
                                         False, NOW - 100, NOW + 1000, NOW - 2, NOW + 20)
        self.models = [ModelEvidence('studio-project', 'gemini-3.5-flash-lite', frozenset({'structured_scene', 'spatial_3d'}),
                                     frozenset(), 7, True, True, True, True, True, NOW - 2, NOW + 20)]
        self.quota = QuotaEvidence('studio-project', 'gemini-3.5-flash-lite', 2, 2, 5000, NOW - 2, NOW + 20)
        self.stopped = False
        self.registry = StudioVerifiedCandidateRegistry(REPO / 'musitu_studio/mix/registry_snapshot_20261204.json')
        self.mix = FreeOnlyStudioMix(str(self.root / 'mix.sqlite'), registry=self.registry,
                                     emergency_stopped=lambda: self.stopped, project_id='studio-project',
                                     project_number='123456789', read_models=lambda: self.models,
                                     read_provider=lambda: self.provider, read_quota=lambda m: self.quota,
                                     read_tool=lambda m, t: None, now=lambda: NOW)
        self.allowed = {'PLAN', 'READ'}
        self.approved = {(self.plan['plan_sha256'], MANIFEST)}
        self.ledger = StudioG56Ledger(self.root / 'g56.sqlite',
                                      provider_guard=lambda: VerifiedProviderCap('MODAL', 'simulated-only-cap', 200, 200, NOW, True, 'test-workspace'),
                                      expected_workspace='test-workspace',
                                      authorization=lambda purpose: purpose in ('CONFIGURE_TENANT', 'ARM_COMPUTE'),
                                      quote_verifier=lambda *args: True, now=lambda: NOW)
        self.ledger.configure_tenant('studio-tenant', daily_cents=60, monthly_cents=60, max_active=1, total_credit_units=5)
        self.connector = self.make()
        self.demand = {d: (3 if d == 'scene_planning' else 0) for d in DIVISIONS}

    def make(self, **overrides):
        args = dict(mix=self.mix, ledger=self.ledger,
                    authorize=lambda principal, tenant, project, action: principal == 'owner' and tenant == 'studio-tenant'
                    and project == 'scene-project' and action in self.allowed,
                    approve=lambda tenant, project, plan, manifest: tenant == 'studio-tenant' and project == 'scene-project'
                    and (plan, manifest) in self.approved)
        args.update(overrides)
        return StudioMslGate56Connector(self.root / 'bind.sqlite', **args)

    def prepare(self, **overrides):
        key = overrides.pop('key', 'plan-1')
        args = dict(principal='owner', tenant='studio-tenant', studio_project='scene-project', submission_key=key,
                    scene_bytes=self.scene, expected_scene_sha256=self.sha, expected_plan_sha256=self.plan['plan_sha256'],
                    asset_manifest_sha256=MANIFEST, mix_job=Job('scene_planning', key, 300, 300), demand=self.demand)
        args.update(overrides)
        return self.connector.prepare_plan(**args)

    def queue(self, **overrides):
        args = dict(principal='owner', tenant='studio-tenant', studio_project='scene-project', submission_key='plan-1',
                    scene_bytes=self.scene, expected_scene_sha256=self.sha, max_cost_cents=40, credit_units=2)
        args.update(overrides)
        return self.connector.queue_plan(**args)

    def closed(self, reason, call, **kw):
        with self.assertRaises(ConnectionClosed) as caught:
            call(**kw)
        self.assertEqual(str(caught.exception), reason)

    def holds(self):
        if not (self.root / 'mix.sqlite').exists():
            return 0
        with sqlite3.connect(self.mix.db) as db:
            return db.execute('SELECT COUNT(*) FROM mix_reservations').fetchone()[0]

    def test_approved_plan_binds_to_a_zero_cost_non_executable_hold(self):
        first = self.prepare()
        self.assertEqual((first['state'], first['cost_held_microusd'], first['payload_sha256']),
                         ('PLANNED_NO_DISPATCH', 0, self.sha))
        self.assertEqual((first['plan_sha256'], first['asset_manifest_sha256'], first['payload_contract']),
                         (self.plan['plan_sha256'], MANIFEST, PAYLOAD_CONTRACT))
        self.assertFalse(first['dispatch_authorized'])
        self.assertFalse(first['replayed'])
        self.assertTrue(self.prepare()['replayed'])
        self.assertEqual(self.holds(), 1)
        self.assertTrue(self.ledger.is_stopped())          # nothing armed the existing kill switch
        for forbidden in ('claim', 'dispatch', 'run', 'execute', 'arm'):
            self.assertFalse(hasattr(self.connector, forbidden))

    def test_queue_goes_through_the_unchanged_ledger_and_its_kill_switch(self):
        self.prepare()
        self.closed('STUDIO_NOT_AUTHORIZED', self.queue)
        self.allowed.add('QUEUE')
        with self.assertRaisesRegex(GateClosed, 'STUDIO_COMPUTE_KILL_SWITCH_ON'):
            self.queue()
        self.ledger.set_emergency_stop(False)               # fixture operator; nothing here arms real compute
        accepted = self.queue()
        self.assertEqual((accepted['state'], accepted['device'], accepted['gpu_type'], accepted['max_attempts'], accepted['attempts']),
                         ('QUEUED', 'CPU', None, 1, 0))
        self.assertEqual((accepted['payload_sha256'], accepted['plan_sha256'], accepted['payload_contract']),
                         (self.sha, self.plan['plan_sha256'], PAYLOAD_CONTRACT))
        self.assertFalse(accepted['dispatch_authorized'])
        self.assertEqual(self.queue()['id'], accepted['id'])  # replay: one reservation
        with sqlite3.connect(self.root / 'g56.sqlite') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM g56_jobs').fetchone()[0], 1)
        bound = self.connector.binding(principal='owner', tenant='studio-tenant', studio_project='scene-project', submission_key='plan-1')
        self.assertEqual((bound['state'], bound['g56_job_id'], bound['estimate']),
                         ('G56_SOURCE_ONLY_QUEUED', accepted['id'], self.plan['estimate']))
        for bad in (dict(max_cost_cents=41), dict(credit_units=3)):
            with self.assertRaises(Exception):
                self.queue(**bad)

    def test_plan_must_be_independently_approved_and_stay_approved(self):
        self.approved.clear()
        self.closed('PLAN_NOT_APPROVED', self.prepare)
        self.assertEqual(self.holds(), 0)
        self.approved.add((self.plan['plan_sha256'], MANIFEST))
        self.prepare()
        self.allowed.add('QUEUE')
        self.ledger.set_emergency_stop(False)
        self.approved.clear()                               # approval withdrawn between plan and queue
        self.closed('PLAN_NOT_APPROVED', self.queue)
        with sqlite3.connect(self.root / 'g56.sqlite') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM g56_jobs').fetchone()[0], 0)
        failing = self.make(approve=lambda *a: (_ for _ in ()).throw(RuntimeError('store down')))
        self.closed('PLAN_APPROVAL_UNAVAILABLE', lambda: failing.prepare_plan(
            principal='owner', tenant='studio-tenant', studio_project='scene-project', submission_key='plan-2',
            scene_bytes=self.scene, expected_scene_sha256=self.sha, expected_plan_sha256=self.plan['plan_sha256'],
            asset_manifest_sha256=MANIFEST, mix_job=Job('scene_planning', 'plan-2', 300, 300), demand=self.demand))
        for verdict in (None, 1, 'yes', False):
            with self.subTest(verdict=verdict):
                lenient = self.make(approve=lambda *a: verdict)
                with self.assertRaises(ConnectionClosed):
                    lenient.prepare_plan(principal='owner', tenant='studio-tenant', studio_project='scene-project',
                                         submission_key='plan-3', scene_bytes=self.scene, expected_scene_sha256=self.sha,
                                         expected_plan_sha256=self.plan['plan_sha256'], asset_manifest_sha256=MANIFEST,
                                         mix_job=Job('scene_planning', 'plan-3', 300, 300), demand=self.demand)
        for bad in (dict(approve=None), dict(approve='yes')):
            with self.assertRaises(ConnectionClosed):
                self.make(**bad)

    def test_exact_bytes_plan_and_manifest_are_bound_before_any_hold(self):
        scene = json.loads(self.scene)
        injected = json.dumps({**scene, 'python': 'import os'}).encode()
        v1 = json.dumps({'schema': 'musitu.blender.job.v1', 'job_id': 'Legacy01', 'objects': [
            {'name': 'A', 'type': 'cube', 'location': [0, 0, 0], 'dimensions': [1, 1, 1], 'material': 'teal'}]}).encode()
        cases = [('PAYLOAD_DIGEST_MISMATCH', dict(expected_scene_sha256='a' * 64)),
                 ('PAYLOAD_DIGEST_INVALID', dict(expected_scene_sha256='XYZ')),
                 ('PLAN_DIGEST_MISMATCH', dict(expected_plan_sha256='b' * 64)),
                 ('PLAN_DIGEST_INVALID', dict(expected_plan_sha256=None)),
                 ('ASSET_MANIFEST_DIGEST_INVALID', dict(asset_manifest_sha256='short')),
                 ('SCENE_SCHEMA_INVALID', dict(scene_bytes=injected, expected_scene_sha256=hashlib.sha256(injected).hexdigest())),
                 ('SCENE_SCHEMA_INVALID', dict(scene_bytes=v1, expected_scene_sha256=hashlib.sha256(v1).hexdigest())),
                 ('SCENE_SIZE_INVALID', dict(scene_bytes=b' ' * 70000)),
                 ('SCENE_SIZE_INVALID', dict(scene_bytes='text')),
                 ('SCENE_SIZE_INVALID', dict(scene_bytes=b''))]
        for reason, override in cases:
            with self.subTest(reason=reason, keys=list(override)):
                self.closed(reason, self.prepare, **override)
        self.assertEqual(self.holds(), 0)
        self.assertFalse((self.root / 'mix.sqlite').exists())

    def test_same_key_cannot_change_payload_plan_or_manifest(self):
        self.prepare()
        changed = json.loads(self.scene)
        changed['seed'] = 2100
        raw = json.dumps(changed).encode()
        plan = compile_scene(raw)
        self.approved.add((plan['plan_sha256'], MANIFEST))
        self.closed('STUDIO_SCENE_IDEMPOTENCY_CONFLICT', self.prepare, scene_bytes=raw,
                    expected_scene_sha256=hashlib.sha256(raw).hexdigest(), expected_plan_sha256=plan['plan_sha256'])
        other = hashlib.sha256(b'other manifest').hexdigest()
        self.approved.add((self.plan['plan_sha256'], other))
        self.closed('STUDIO_SCENE_IDEMPOTENCY_CONFLICT', self.prepare, asset_manifest_sha256=other)
        self.assertEqual(self.holds(), 1)
        self.allowed.add('QUEUE')
        self.ledger.set_emergency_stop(False)
        self.closed('PAYLOAD_DIGEST_OR_SCENE_MISMATCH', self.queue, scene_bytes=raw, expected_scene_sha256=hashlib.sha256(raw).hexdigest())
        self.closed('PAYLOAD_DIGEST_MISMATCH', self.queue, scene_bytes=raw)
        self.closed('MIX_PLAN_UNRECONCILED_OR_MISSING', self.queue, submission_key='never-prepared')

    def test_zero_payable_veto_and_free_only_planner_are_mandatory(self):
        self.provider = dataclasses.replace(self.provider, tier='PAID', spend_limit_microusd=1000, spend_evidence_verified=True)
        self.closed('STUDIO_ZERO_PAYABLE_FREE_TIER_REQUIRED', self.prepare)
        self.assertEqual(self.holds(), 0)
        self.provider = dataclasses.replace(self.provider, tier='FREE', spend_limit_microusd=0, spend_to_date_microusd=5)
        self.closed('STUDIO_ZERO_PAYABLE_FREE_TIER_REQUIRED', self.prepare)
        base = StudioMix(str(self.root / 'base.sqlite'), project_id='studio-project', project_number='123456789',
                         read_models=lambda: self.models, read_provider=lambda: self.provider,
                         read_quota=lambda m: self.quota, read_tool=lambda m, t: None, now=lambda: NOW)
        with self.assertRaisesRegex(ConnectionClosed, 'FREE_ONLY_STUDIO_BACKEND_REQUIRED'):
            self.make(mix=base)
        with self.assertRaisesRegex(ConnectionClosed, 'FREE_ONLY_STUDIO_BACKEND_REQUIRED'):
            self.make(ledger=object())

    def test_trusted_profile_can_only_lower_limits(self):
        self.assertEqual(self.connector.limits, PROFILE_LIMITS)
        tight = self.make(profile={'instances': 5})
        with self.assertRaisesRegex(ConnectionClosed, 'RESOURCE_PROFILE_EXCEEDED'):
            tight.prepare_plan(principal='owner', tenant='studio-tenant', studio_project='scene-project', submission_key='plan-1',
                               scene_bytes=self.scene, expected_scene_sha256=self.sha, expected_plan_sha256=self.plan['plan_sha256'],
                               asset_manifest_sha256=MANIFEST, mix_job=Job('scene_planning', 'plan-1', 300, 300), demand=self.demand)
        self.assertEqual(self.holds(), 0)
        for bad in ({'instances': 129}, {'instances': 0}, {'instances': True}, {'gpu_hours': 1}, {'triangles': 1.5}, 'none', ['x']):
            with self.subTest(profile=bad), self.assertRaisesRegex(ConnectionClosed, 'RESOURCE_PROFILE_MAY_ONLY_LOWER_LIMITS'):
                self.make(profile=bad)

    def test_identity_division_and_demand_checks(self):
        cases = [dict(principal='intruder'), dict(tenant='other-tenant'), dict(studio_project='axiom'),
                 dict(studio_project='store-v2'), dict(submission_key='bad key'), dict(principal='')]
        for override in cases:
            with self.subTest(override=override), self.assertRaises(ConnectionClosed):
                self.prepare(**override)
        self.closed('SCENE_DIVISION_OR_KEY_INVALID', self.prepare, mix_job=Job('voice_narration', 'plan-1', 300, 300))
        self.closed('SCENE_DIVISION_OR_KEY_INVALID', self.prepare, mix_job=Job('scene_planning', 'other-key', 300, 300))
        self.closed('SCENE_DIVISION_OR_KEY_INVALID', self.prepare, mix_job={'division': 'scene_planning'})
        self.closed('SCENE_DEMAND_INVALID', self.prepare, demand={'scene_planning': 1})
        self.allowed.clear()
        self.closed('STUDIO_NOT_AUTHORIZED', self.prepare)
        self.assertEqual(self.holds(), 0)
        with self.assertRaisesRegex(ConnectionClosed, 'TRUSTED_STUDIO_AUTH_REQUIRED'):
            self.make(authorize=None)
        self.closed('STUDIO_NOT_AUTHORIZED', lambda: self.connector.binding(principal='owner', tenant='studio-tenant',
                                                                           studio_project='scene-project', submission_key='plan-1'))

    def test_v1_entry_points_are_closed_on_the_v2_connector(self):
        self.closed('V1_ENTRY_NOT_AVAILABLE_ON_MSL_CONNECTOR', self.connector.prepare_scene, principal='owner')
        self.closed('V1_ENTRY_NOT_AVAILABLE_ON_MSL_CONNECTOR', self.connector.queue_scene, principal='owner')
        self.assertTrue(issubclass(StudioMslGate56Connector, StudioMixGate56Connector))

    def test_failure_between_witness_and_hold_is_quarantined_not_retried(self):
        self.stopped = True                                 # the planner refuses after the witness is committed
        with self.assertRaisesRegex(MixClosed, 'MIX_EMERGENCY_STOP'):
            self.prepare()
        self.stopped = False
        self.closed('STUDIO_SCENE_UNRECONCILED_REVIEW_REQUIRED', self.prepare)
        self.assertEqual(self.holds(), 0)
        self.allowed.add('QUEUE')
        self.ledger.set_emergency_stop(False)
        self.closed('MIX_PLAN_UNRECONCILED_OR_MISSING', self.queue)
        self.assertEqual(self.prepare(key='plan-2')['state'], 'PLANNED_NO_DISPATCH')   # other keys are unaffected

    def test_recorded_gap_v1_bridge_fails_closed_on_a_v2_job(self):
        """The shared ledger has no payload contract column. This pins the fail-closed outcome."""
        self.prepare()
        self.allowed.add('QUEUE')
        self.ledger.set_emergency_stop(False)
        accepted = self.queue()
        scene_file = self.root / 'approved-v2.json'
        scene_file.write_bytes(self.scene)
        fake_blender = self.root / 'blender'
        fake_blender.write_bytes(b'#!/bin/sh\nexit 0\n')
        fake_blender.chmod(fake_blender.stat().st_mode | stat.S_IXUSR)
        bridge = IsolatedBlenderBridge(ledger=self.ledger, blender=fake_blender, input_resolver=lambda job: scene_file,
                                       isolation_guard=lambda: True, artifact_store=LocalPrivateArtifacts(self.root / 'private'),
                                       work_root=self.root / 'work', repo_root=REPO)
        with mock.patch('musitu_studio.gates56.blender_bridge.subprocess.Popen', side_effect=AssertionError('process started')):
            with self.assertRaises(ValueError):
                bridge.run_one()
        job = self.ledger.get('studio-tenant', accepted['id'])
        self.assertEqual(job['state'], 'NEEDS_REVIEW')       # quarantined with the reservation held
        self.assertEqual(job['reserved_cents'], 40)
        self.assertIsNone(self.ledger.claim(worker='another', lease_seconds=60, device='CPU', gpu_type=None))


if __name__ == '__main__':
    unittest.main()
