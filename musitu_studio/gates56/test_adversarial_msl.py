"""Red-team qualification of the MSL Gate 5/6 connector, the pipeline trace and the native worker's OFFLINE refusals.

Offline only: fake verifiers, temporary SQLite files, copies of the committed native evidence in temporary
directories. No provider, network, worker claim or Blender process is ever started (every process-start entry
point is patched to fail the test). Seeded randomness only. ``KnownDefects`` FAIL ON PURPOSE: each documents a
property that the current code does not hold.
"""
import ast
import contextlib
import copy
import dataclasses
import hashlib
import io
import json
import os
import random
import re
import shutil
import sqlite3
import stat
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from musitu_studio.gates56.blender_bridge import IsolatedBlenderBridge, LocalPrivateArtifacts
from musitu_studio.gates56.ledger import Conflict, GateClosed, StudioG56Ledger, VerifiedProviderCap
from musitu_studio.gates56.mix_connector import ConnectionClosed, StudioMixGate56Connector
from musitu_studio.gates56.msl_connector import PAYLOAD_CONTRACT, StudioMslGate56Connector
from musitu_studio.mix.engine import DIVISIONS, SECRET_NAME, Job, MixClosed, ModelEvidence, ProviderEvidence, QuotaEvidence, StudioMix
from musitu_studio.mix.free_only import FreeOnlyStudioMix
from musitu_studio.mix.registry import StudioVerifiedCandidateRegistry
from musitu_studio.studio.asset_intelligence import pipeline
from musitu_studio.studio.msl_native import __main__ as native_cli
from musitu_studio.studio.msl_native import verify, worker
from musitu_studio.studio.msl_v2.compile_plan import compile_scene
from musitu_studio.studio.msl_v2.normalize import digest as canonical_digest

NOW = 1800000000
REPO = Path(__file__).resolve().parents[2]
SCENE = (REPO / 'musitu_studio/studio/msl_v2/fixtures/orbit_reveal.json').read_bytes()
EVIDENCE = REPO / 'musitu_studio/studio/msl_native/evidence'
MANIFEST = hashlib.sha256(b'synthetic asset manifest: no external assets').hexdigest()
REFERENCE = hashlib.sha256(b'synthetic adversarial reference, not an owner authorization').hexdigest()
SCOPE = 'OWNER_AUTHORIZED_LOCAL_SANDBOX_CPU'


def walk(value, path=()):
    """Yield (path, key, value) for every mapping entry of a nested result."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield path, key, item
            yield from walk(item, path + (key,))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from walk(item, path + (index,))


class Fixture(unittest.TestCase):
    """Builds the same offline stack as the existing connector tests; defines no tests."""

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
        self.mix = self.new_mix()
        self.allowed = {'PLAN', 'READ'}
        self.approved = {(self.plan['plan_sha256'], MANIFEST)}
        self.ledger = StudioG56Ledger(self.root / 'g56.sqlite',
                                      provider_guard=lambda: VerifiedProviderCap('MODAL', 'simulated-only-cap', 200, 200, NOW, True, 'test-workspace'),
                                      expected_workspace='test-workspace',
                                      authorization=lambda purpose: purpose in ('CONFIGURE_TENANT', 'ARM_COMPUTE'),
                                      quote_verifier=lambda *args: True, now=lambda: NOW)
        self.ledger.configure_tenant('studio-tenant', daily_cents=60, monthly_cents=60, max_active=1, total_credit_units=5)
        self.ledger.configure_tenant('other-tenant', daily_cents=60, monthly_cents=60, max_active=1, total_credit_units=5)
        self.authorize_calls = []
        self.connector = self.make()
        self.demand = {d: (3 if d == 'scene_planning' else 0) for d in DIVISIONS}

    def new_mix(self, name='mix.sqlite'):
        return FreeOnlyStudioMix(str(self.root / name), registry=self.registry, emergency_stopped=lambda: self.stopped,
                                 project_id='studio-project', project_number='123456789', read_models=lambda: self.models,
                                 read_provider=lambda: self.provider, read_quota=lambda m: self.quota,
                                 read_tool=lambda m, t: None, now=lambda: NOW)

    def authorize(self, principal, tenant, project, action):
        self.authorize_calls.append((principal, tenant, project, action))
        return principal == 'owner' and tenant in ('studio-tenant', 'other-tenant') and project == 'scene-project' and action in self.allowed

    def make(self, **overrides):
        args = dict(mix=self.mix, ledger=self.ledger, authorize=self.authorize,
                    approve=lambda tenant, project, plan, manifest: project == 'scene-project' and (plan, manifest) in self.approved)
        args.update(overrides)
        return StudioMslGate56Connector(self.root / 'bind.sqlite', **args)

    def prepare(self, connector=None, **overrides):
        key = overrides.pop('key', 'plan-1')
        args = dict(principal='owner', tenant='studio-tenant', studio_project='scene-project', submission_key=key,
                    scene_bytes=self.scene, expected_scene_sha256=self.sha, expected_plan_sha256=self.plan['plan_sha256'],
                    asset_manifest_sha256=MANIFEST, mix_job=Job('scene_planning', key, 300, 300), demand=self.demand)
        args.update(overrides)
        return (connector or self.connector).prepare_plan(**args)

    def queue(self, connector=None, **overrides):
        args = dict(principal='owner', tenant='studio-tenant', studio_project='scene-project', submission_key='plan-1',
                    scene_bytes=self.scene, expected_scene_sha256=self.sha, max_cost_cents=40, credit_units=2)
        args.update(overrides)
        return (connector or self.connector).queue_plan(**args)

    def open_queue(self):
        self.allowed.add('QUEUE')
        self.ledger.set_emergency_stop(False)           # fixture operator; nothing here arms real compute

    def closed(self, reason, call, *args, **kw):
        with self.assertRaises(ConnectionClosed) as caught:
            call(*args, **kw)
        if reason:
            self.assertEqual(str(caught.exception), reason)

    def bind_rows(self, table='mix_scene_bindings'):
        with sqlite3.connect(self.root / 'bind.sqlite') as db:
            return db.execute('SELECT * FROM %s' % table).fetchall()

    def holds(self):
        if not (self.root / 'mix.sqlite').exists():
            return 0
        with sqlite3.connect(self.root / 'mix.sqlite') as db:
            return db.execute('SELECT COUNT(*) FROM mix_reservations').fetchone()[0]

    def jobs(self):
        with sqlite3.connect(self.root / 'g56.sqlite') as db:
            return db.execute('SELECT COUNT(*) FROM g56_jobs').fetchone()[0]

    def tamper(self, sql, *params):
        with sqlite3.connect(self.root / 'bind.sqlite') as db:
            db.execute(sql, params)


class ConnectorIntegrity(Fixture):
    def test_only_the_exact_free_only_planner_class_is_accepted(self):
        class Sub(FreeOnlyStudioMix):
            pass

        base = StudioMix(str(self.root / 'base.sqlite'), project_id='studio-project', project_number='123456789',
                         read_models=lambda: self.models, read_provider=lambda: self.provider,
                         read_quota=lambda m: self.quota, read_tool=lambda m, t: None, now=lambda: NOW)
        sub = Sub(str(self.root / 'sub.sqlite'), registry=self.registry, emergency_stopped=lambda: False, project_id='studio-project',
                  project_number='123456789', read_models=lambda: self.models, read_provider=lambda: self.provider,
                  read_quota=lambda m: self.quota, read_tool=lambda m, t: None, now=lambda: NOW)
        for label, bad in {'base': base, 'subclass': sub, 'mock': mock.Mock(spec=FreeOnlyStudioMix), 'none': None,
                           'dict': {}, 'string': 'mix'}.items():
            with self.subTest(mix=label), self.assertRaisesRegex(ConnectionClosed, 'FREE_ONLY_STUDIO_BACKEND_REQUIRED'):
                self.make(mix=bad)
        spoof = mock.Mock(spec=FreeOnlyStudioMix)
        spoof.__class__ = FreeOnlyStudioMix            # isinstance() is fooled, type() is not
        with self.assertRaisesRegex(ConnectionClosed, 'FREE_ONLY_STUDIO_BACKEND_REQUIRED'):
            self.make(mix=spoof)
        for label, bad in {'ledger': dict(ledger=object()), 'approve': dict(approve=None), 'approve_str': dict(approve='yes'),
                           'authorize': dict(authorize=None)}.items():
            with self.subTest(arg=label), self.assertRaises(ConnectionClosed):
                self.make(**bad)

    def test_a_plan_binding_cannot_be_replayed_with_other_scene_bytes_or_plan_digest(self):
        self.prepare()
        reformatted = json.dumps(json.loads(self.scene), indent=2, sort_keys=True).encode()
        self.assertNotEqual(reformatted, self.scene)
        self.assertEqual(compile_scene(reformatted)['plan_sha256'], self.plan['plan_sha256'])   # same plan, different bytes
        self.closed('STUDIO_SCENE_IDEMPOTENCY_CONFLICT', self.prepare, scene_bytes=reformatted,
                    expected_scene_sha256=hashlib.sha256(reformatted).hexdigest())
        seeded = json.loads(self.scene)
        seeded['seed'] = 2100
        other = json.dumps(seeded).encode()
        other_plan = compile_scene(other)['plan_sha256']
        self.approved.add((other_plan, MANIFEST))
        self.closed('STUDIO_SCENE_IDEMPOTENCY_CONFLICT', self.prepare, scene_bytes=other,
                    expected_scene_sha256=hashlib.sha256(other).hexdigest(), expected_plan_sha256=other_plan)
        self.closed('PLAN_DIGEST_MISMATCH', self.prepare, expected_plan_sha256=other_plan)
        self.closed('PAYLOAD_DIGEST_MISMATCH', self.prepare, expected_scene_sha256=hashlib.sha256(other).hexdigest())
        self.open_queue()
        self.closed('PAYLOAD_DIGEST_OR_SCENE_MISMATCH', self.queue, scene_bytes=reformatted,
                    expected_scene_sha256=hashlib.sha256(reformatted).hexdigest())
        self.assertEqual((self.holds(), self.jobs()), (1, 0))

    def test_another_tenant_cannot_queue_read_or_collide_with_a_binding(self):
        self.allowed.add('QUEUE')
        self.prepare()
        self.ledger.set_emergency_stop(False)
        self.closed('MIX_PLAN_UNRECONCILED_OR_MISSING', self.queue, tenant='other-tenant')
        self.closed('MIX_PLAN_UNRECONCILED_OR_MISSING', lambda: self.connector.binding(
            principal='owner', tenant='other-tenant', studio_project='scene-project', submission_key='plan-1'))
        self.assertEqual(self.jobs(), 0)
        other = self.prepare(tenant='other-tenant')            # same key, own binding and own MIX key
        self.assertFalse(other['replayed'])
        self.assertEqual(self.holds(), 2)
        mine = self.queue()
        self.assertEqual(mine['tenant'], 'studio-tenant')
        self.assertEqual(self.queue(tenant='other-tenant')['tenant'], 'other-tenant')
        self.assertEqual(self.jobs(), 2)

    def test_queue_limits_cannot_change_or_be_malformed(self):
        self.prepare()
        self.open_queue()
        first = self.queue()
        for changed in (dict(max_cost_cents=41), dict(max_cost_cents=39), dict(credit_units=3), dict(credit_units=1)):
            with self.subTest(changed=changed), self.assertRaisesRegex(Conflict, 'IDEMPOTENCY_KEY_PAYLOAD_CONFLICT'):
                self.queue(**changed)
        self.assertEqual(self.queue()['id'], first['id'])
        self.assertEqual(self.jobs(), 1)
        self.prepare(key='plan-2')
        for label, bad in {'zero': dict(max_cost_cents=0), 'negative': dict(max_cost_cents=-5), 'bool': dict(max_cost_cents=True),
                           'float': dict(max_cost_cents=1.5), 'str': dict(max_cost_cents='40'), 'none': dict(max_cost_cents=None),
                           'credits_negative': dict(credit_units=-1), 'credits_bool': dict(credit_units=True),
                           'credits_float': dict(credit_units=0.5), 'over_daily_cap': dict(max_cost_cents=61),
                           'huge': dict(max_cost_cents=10 ** 30), 'over_credits': dict(credit_units=6)}.items():
            with self.subTest(case=label), self.assertRaises((ValueError, GateClosed, Conflict, TypeError)):
                self.queue(submission_key='plan-2', **bad)
        self.assertEqual(self.jobs(), 1)

    def test_tampered_binding_rows_are_detected_before_anything_is_queued(self):
        cases = {
            'plan_sha256': ("UPDATE msl_plan_bindings SET plan_sha256=?", 'a' * 64),
            'scene_sha256': ("UPDATE msl_plan_bindings SET scene_sha256=?", 'b' * 64),
            'scene_id': ("UPDATE msl_plan_bindings SET scene_id=?", 'evil_scene'),
            'asset_manifest': ("UPDATE msl_plan_bindings SET asset_manifest_sha256=?", 'c' * 64),
            'estimate': ("UPDATE msl_plan_bindings SET estimate_json=?", '{"instances":1}'),
            'payload_sha256': ("UPDATE mix_scene_bindings SET payload_sha256=?", 'd' * 64),
            'cost_positive': ("UPDATE mix_scene_bindings SET cost_held_microusd=?", 7),
            'cost_negative': ("UPDATE mix_scene_bindings SET cost_held_microusd=?", -1),
            'cost_null': ("UPDATE mix_scene_bindings SET cost_held_microusd=?", None),
            'state_pending': ("UPDATE mix_scene_bindings SET state=?", 'PENDING_NO_DISPATCH'),
        }
        for label, (sql, value) in cases.items():
            with self.subTest(tamper=label):
                self.setUp()
                self.prepare()
                self.open_queue()
                self.tamper(sql, value)
                with self.assertRaises((ConnectionClosed, GateClosed)):
                    self.queue()
                self.assertEqual(self.jobs(), 0)
        for table, column, value in (('mix_scene_bindings', 'state', 'DISPATCHED'), ('mix_scene_bindings', 'state', 'G56_RUNNING'),
                                     ('msl_plan_bindings', 'payload_contract', 'musitu.blender.job.v1'),
                                     ('msl_plan_bindings', 'payload_contract', 'musitu.blender.scene.v3')):
            with self.subTest(forbidden=(column, value)), self.assertRaises(sqlite3.IntegrityError):
                self.tamper('UPDATE %s SET %s=?' % (table, column), value)

    def test_replay_detects_a_tampered_fingerprint_or_plan_binding(self):
        for label, sql, value in (('fingerprint', 'UPDATE mix_scene_bindings SET fingerprint=?', 'e' * 64),
                                  ('plan', 'UPDATE msl_plan_bindings SET plan_sha256=?', 'f' * 64),
                                  ('manifest', 'UPDATE msl_plan_bindings SET asset_manifest_sha256=?', '1' * 64),
                                  ('payload', 'UPDATE mix_scene_bindings SET payload_sha256=?', '2' * 64),
                                  ('cost', 'UPDATE mix_scene_bindings SET cost_held_microusd=?', 3)):
            with self.subTest(tamper=label):
                self.setUp()
                self.prepare()
                self.tamper(sql, value)
                with self.assertRaises(ConnectionClosed):
                    self.prepare()
                self.assertEqual(self.holds(), 1)

    def test_the_payload_contract_is_always_v2(self):
        planned = self.prepare()
        replay = self.prepare()
        self.open_queue()
        queued = self.queue()
        requeued = self.queue()
        bound = self.connector.binding(principal='owner', tenant='studio-tenant', studio_project='scene-project', submission_key='plan-1')
        for label, record in {'prepare': planned, 'replay': replay, 'queue': queued, 'requeue': requeued, 'binding': bound}.items():
            with self.subTest(result=label):
                self.assertEqual(record['payload_contract'], 'musitu.blender.scene.v2')
        self.assertEqual(PAYLOAD_CONTRACT, 'musitu.blender.scene.v2')
        self.assertEqual({r[3] for r in self.bind_rows('msl_plan_bindings')}, {PAYLOAD_CONTRACT})
        with sqlite3.connect(self.root / 'bind.sqlite') as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO msl_plan_bindings VALUES('t','p','k','musitu.blender.job.v1',?,?,?,?,'{}')",
                           ('0' * 64, 's', '1' * 64, '2' * 64))

    def test_v1_entry_points_stay_closed_and_a_v1_job_cannot_enter_the_v2_binding_table(self):
        v1 = json.dumps({'schema': 'musitu.blender.job.v1', 'job_id': 'Legacy01', 'objects': [
            {'name': 'A', 'type': 'cube', 'location': [0, 0, 0], 'dimensions': [1, 1, 1], 'material': 'teal'}]}).encode()
        self.closed('SCENE_SCHEMA_INVALID', self.prepare, scene_bytes=v1, expected_scene_sha256=hashlib.sha256(v1).hexdigest())
        for entry in (self.connector.prepare_scene, self.connector.queue_scene):
            self.closed('V1_ENTRY_NOT_AVAILABLE_ON_MSL_CONNECTOR', entry)
            self.closed('V1_ENTRY_NOT_AVAILABLE_ON_MSL_CONNECTOR', entry, scene_path='/etc/passwd', expected_sha256='0' * 64)
        self.assertEqual((self.holds(), self.bind_rows()), (0, []))

    def test_a_v1_bridge_never_executes_a_v2_job(self):
        self.prepare()
        self.open_queue()
        accepted = self.queue()
        scene_file = self.root / 'approved-v2.json'
        scene_file.write_bytes(self.scene)
        fake = self.root / 'blender'
        fake.write_bytes(b'#!/bin/sh\nexit 0\n')
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        bridge = IsolatedBlenderBridge(ledger=self.ledger, blender=fake, input_resolver=lambda job: scene_file,
                                       isolation_guard=lambda: True, artifact_store=LocalPrivateArtifacts(self.root / 'private'),
                                       work_root=self.root / 'work', repo_root=REPO)
        with mock.patch('musitu_studio.gates56.blender_bridge.subprocess.Popen', side_effect=AssertionError('process started')), \
                mock.patch('musitu_studio.gates56.blender_bridge.subprocess.run', side_effect=AssertionError('process started')):
            with self.assertRaises(ValueError):
                bridge.run_one()
            job = self.ledger.get('studio-tenant', accepted['id'])
            self.assertEqual((job['state'], job['reserved_cents'], job['attempts']), ('NEEDS_REVIEW', 40, 1))
            self.assertIsNone(self.ledger.claim(worker='second', lease_seconds=60, device='CPU', gpu_type=None))
            self.assertIsNone(bridge.run_one())        # nothing left to claim: the V2 job stays quarantined
        self.assertFalse((self.root / 'work' / accepted['id']).exists())
        self.assertEqual(list((self.root / 'work').glob('*')) if (self.root / 'work').exists() else [], [])

    def test_a_stopped_ledger_blocks_the_bridge_before_it_claims_anything(self):
        self.prepare()
        self.open_queue()
        accepted = self.queue()
        self.ledger.set_emergency_stop(True)
        fake = self.root / 'blender'
        fake.write_bytes(b'#!/bin/sh\nexit 0\n')
        fake.chmod(0o755)
        bridge = IsolatedBlenderBridge(ledger=self.ledger, blender=fake, input_resolver=lambda job: self.root / 'x',
                                       isolation_guard=lambda: True, artifact_store=LocalPrivateArtifacts(self.root / 'private'),
                                       work_root=self.root / 'work', repo_root=REPO)
        with mock.patch('musitu_studio.gates56.blender_bridge.subprocess.Popen', side_effect=AssertionError('process started')):
            with self.assertRaisesRegex(GateClosed, 'STUDIO_COMPUTE_KILL_SWITCH_ON'):
                bridge.run_one()
        job = self.ledger.get('studio-tenant', accepted['id'])
        self.assertEqual((job['state'], job['attempts']), ('QUEUED', 0))

    def test_nothing_marks_gate_5_or_gate_6_accepted_and_nothing_dispatches(self):
        results = [self.prepare(), self.prepare()]
        self.open_queue()
        results += [self.queue(), self.queue(), self.connector.binding(principal='owner', tenant='studio-tenant',
                                                                     studio_project='scene-project', submission_key='plan-1')]
        results.append(self.ledger.get('studio-tenant', results[2]['id']))
        for index, record in enumerate(results):
            for path, key, value in walk(record):
                name = str(key).lower()
                if re.search(r'accept|authorized|approved|release', name) and isinstance(value, (bool, type(None))):
                    self.assertIs(value, False, (index, path, key))
            self.assertFalse(any(isinstance(v, str) and re.search(r'GATE[56]_ACCEPTED|RELEASED|DISPATCHED', v) for _, _, v in walk(record)))
        with sqlite3.connect(self.root / 'g56.sqlite') as db:
            self.assertEqual(db.execute('SELECT event FROM g56_events').fetchall(), [('RESERVED',)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM g56_jobs WHERE state NOT IN ('QUEUED')").fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM g56_jobs WHERE attempts<>0 OR provider_call_id IS NOT NULL').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM g56_artifacts').fetchone()[0], 0)
        forbidden = re.compile(r'(dispatch|claim|execute|run_one|launch|spawn|submit_job|release|accept_gate)', re.I)
        surface = [n for n in dir(self.connector) if not n.startswith('_') and forbidden.search(n) and n != 'dispatch_authorized']
        self.assertEqual(surface, [])

    def test_connector_modules_have_no_transport_or_process_imports(self):
        forbidden = {'socket', 'ssl', 'http', 'urllib', 'requests', 'subprocess', 'asyncio', 'ctypes', 'multiprocessing'}
        for module in ('msl_connector.py', 'mix_connector.py', 'ledger.py'):
            tree = ast.parse(Path(__file__).with_name(module).read_text())
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported |= {a.name.split('.')[0] for a in node.names}
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    imported.add((node.module or '').split('.')[0])
            with self.subTest(module=module):
                self.assertFalse(imported & forbidden, imported & forbidden)

    def test_the_provider_turning_paid_between_the_veto_and_the_plan_leaves_a_quarantine_not_a_hold(self):
        reads = {'n': 0}
        real = self.mix.read_provider

        def flipping():
            reads['n'] += 1
            return real() if reads['n'] == 1 else dataclasses.replace(real(), tier='PAID', spend_limit_microusd=10 ** 6, spend_evidence_verified=True)
        self.mix.read_provider = flipping
        with self.assertRaises(MixClosed):
            self.prepare()
        self.mix.read_provider = real
        self.assertEqual(self.holds(), 0)
        self.assertEqual([r[8] for r in self.bind_rows()], ['PENDING_NO_DISPATCH'])
        self.closed('STUDIO_SCENE_UNRECONCILED_REVIEW_REQUIRED', self.prepare)
        self.open_queue()
        self.closed('MIX_PLAN_UNRECONCILED_OR_MISSING', self.queue)
        self.assertEqual(self.jobs(), 0)

    def test_any_nonzero_spend_or_paid_evidence_is_refused_before_a_witness_is_written(self):
        variants = {'paid': dict(tier='PAID'), 'limit': dict(spend_limit_microusd=1), 'to_date': dict(spend_to_date_microusd=1),
                    'bool_limit': dict(spend_limit_microusd=True), 'float': dict(spend_to_date_microusd=0.0),
                    'str': dict(spend_limit_microusd='0'), 'huge': dict(spend_limit_microusd=10 ** 30),
                    'neg_to_date': dict(spend_to_date_microusd=-1), 'wrong_secret': dict(credential_secret_name='OTHER'),
                    'unverified': dict(studio_dedicated_verified=False)}
        for label, change in variants.items():
            with self.subTest(case=label):
                self.provider = dataclasses.replace(self.provider, **change)
                self.closed('STUDIO_ZERO_PAYABLE_FREE_TIER_REQUIRED', self.prepare)
                self.provider = dataclasses.replace(self.provider, **{k: getattr(ProviderEvidenceDefault, k) for k in change})
        self.assertEqual((self.holds(), self.bind_rows()), (0, []))
        self.provider = None
        self.closed('STUDIO_ZERO_PAYABLE_FREE_TIER_REQUIRED', self.prepare)
        self.assertEqual(self.bind_rows(), [])

    def test_authorization_is_checked_per_action_before_any_state_change(self):
        self.prepare()
        self.open_queue()
        self.queue()
        self.connector.binding(principal='owner', tenant='studio-tenant', studio_project='scene-project', submission_key='plan-1')
        self.assertEqual([c[3] for c in self.authorize_calls], ['PLAN', 'QUEUE', 'READ'])
        for verdict in ('yes', 1, [True], None, False):
            with self.subTest(verdict=verdict):
                connector = self.make(authorize=lambda *a, v=verdict: v)
                self.closed('STUDIO_NOT_AUTHORIZED', self.prepare, connector, key='deny-%s' % id(verdict))
        broken = self.make(authorize=lambda *a: (_ for _ in ()).throw(RuntimeError('acl down: secret-detail')))
        with self.assertRaises(ConnectionClosed) as caught:
            self.prepare(broken, key='acl-down')
        self.assertEqual(str(caught.exception), 'STUDIO_AUTH_UNAVAILABLE')
        self.assertNotIn('secret-detail', repr(caught.exception))
        self.assertEqual(self.holds(), 1)

    def test_identity_injection_and_reserved_projects_are_refused_without_a_trace(self):
        hostile = ['', ' ', 'a b', "x'; DROP TABLE mix_scene_bindings;--", '../tenant', 'a/b', 'a\x00b', 'a\n', 'x' * 101, '٣', 7, None]
        for value in hostile:
            for field in ('principal', 'tenant', 'studio_project', 'key'):
                with self.subTest(field=field, value=repr(value)), self.assertRaises(ConnectionClosed):
                    self.prepare(**({'key': value} if field == 'key' else {field: value}),
                                 **({'mix_job': Job('scene_planning', 'plan-1', 300, 300)} if field == 'key' else {}))
        for project in ('axiom', 'AXIOM', 'Store-V2', 'whatsapp', 'Mail-Fabric'):
            with self.subTest(project=project):
                self.closed('STUDIO_ONLY_IDENTITY_REQUIRED', self.prepare, studio_project=project)
        self.assertEqual((self.holds(), self.bind_rows(), self.authorize_calls), (0, [], []))

    def test_approval_is_asked_for_exactly_this_plan_and_manifest_each_time(self):
        asked = []

        def approve(tenant, project, plan, manifest):
            asked.append((tenant, project, plan, manifest))
            return (plan, manifest) in self.approved
        connector = self.make(approve=approve)
        self.prepare(connector)
        self.open_queue()
        self.queue(connector)
        self.assertEqual(asked, [('studio-tenant', 'scene-project', self.plan['plan_sha256'], MANIFEST)] * 2)
        self.approved.clear()
        self.closed('PLAN_NOT_APPROVED', self.queue, connector, submission_key='plan-1')   # replay never skips approval
        other = hashlib.sha256(b'other manifest').hexdigest()
        self.closed('PLAN_NOT_APPROVED', self.prepare, connector, key='plan-9', asset_manifest_sha256=other)
        self.assertEqual((self.holds(), self.jobs()), (1, 1))

    def test_profile_limits_are_exact_at_the_boundary_and_can_never_be_raised(self):
        estimate = self.plan['estimate']
        exact = self.make(profile={'instances': estimate['instances'], 'triangles': estimate['triangles']})
        self.assertEqual(self.prepare(exact)['state'], 'PLANNED_NO_DISPATCH')
        tight = self.make(profile={'instances': estimate['instances'] - 1})
        self.closed('RESOURCE_PROFILE_EXCEEDED', self.prepare, tight, key='plan-2')
        self.closed('RESOURCE_PROFILE_EXCEEDED', self.prepare, tight, key='plan-1')            # replay under a lower profile
        for bad in ({'instances': 129}, {'instances': 2 ** 70}, {'instances': -1}, {'instances': 1.0}, {'instances': '5'},
                    {'instances': None}, {'extra': 1}, {'render_frames': 2}, {'output_bytes_limit': 67108865}):
            with self.subTest(profile=bad), self.assertRaisesRegex(ConnectionClosed, 'RESOURCE_PROFILE_MAY_ONLY_LOWER_LIMITS'):
                self.make(profile=bad)
        self.assertEqual(self.holds(), 1)


ProviderEvidenceDefault = ProviderEvidence('studio-project', '123456789', SECRET_NAME, True, True, 'FREE', 5, 100000, 0, 0,
                                           False, NOW - 100, NOW + 1000, NOW - 2, NOW + 20)


class ConnectorConcurrency(Fixture):
    def spawn(self, calls):
        barrier = threading.Barrier(len(calls))
        results, errors = [], []
        lock = threading.Lock()

        def run(call):
            barrier.wait(10)
            try:
                value = call()
                with lock:
                    results.append(value)
            except (ConnectionClosed, MixClosed, GateClosed, Conflict) as exc:
                with lock:
                    errors.append((type(exc).__name__, str(exc)))
            except BaseException as exc:  # pragma: no cover
                with lock:
                    errors.append(('UNEXPECTED', repr(exc)))
        threads = [threading.Thread(target=run, args=(c,)) for c in calls]
        [t.start() for t in threads]
        [t.join(60) for t in threads]
        return results, errors

    def test_concurrent_prepares_of_distinct_keys_never_exceed_the_mix_quota(self):
        calls = [(lambda k=k: self.prepare(self.make(), key=k)) for k in ('c%02d' % i for i in range(8))]
        results, errors = self.spawn(calls)
        self.assertNotIn('UNEXPECTED', {e[0] for e in errors}, errors)
        self.assertLessEqual(len(results), 2)                      # fixture quota: 2 requests per minute and day
        self.assertEqual(self.holds(), len(results))
        states = sorted(r[8] for r in self.bind_rows())
        self.assertEqual(states.count('PLANNED_NO_DISPATCH'), len(results))
        self.assertEqual(set(states) - {'PLANNED_NO_DISPATCH', 'PENDING_NO_DISPATCH'}, set())
        with sqlite3.connect(self.root / 'mix.sqlite') as db:
            self.assertEqual(db.execute('SELECT COALESCE(SUM(cost_held_microusd),0) FROM mix_reservations').fetchone()[0], 0)

    def test_concurrent_prepares_of_one_key_reserve_exactly_once(self):
        results, errors = self.spawn([(lambda: self.prepare(self.make(), key='same')) for _ in range(8)])
        self.assertNotIn('UNEXPECTED', {e[0] for e in errors}, errors)
        self.assertEqual(self.holds(), 1)
        self.assertEqual(sum(1 for r in results if not r['replayed']), 1)
        self.assertTrue({e[1] for e in errors} <= {'STUDIO_SCENE_UNRECONCILED_REVIEW_REQUIRED'}, errors)
        self.assertEqual([r[8] for r in self.bind_rows()], ['PLANNED_NO_DISPATCH'])

    def test_concurrent_queues_of_one_key_create_exactly_one_ledger_job(self):
        self.prepare()
        self.open_queue()
        results, errors = self.spawn([(lambda: self.queue(self.make())) for _ in range(8)])
        self.assertEqual(errors, [])
        self.assertEqual(len({r['id'] for r in results}), 1)
        self.assertEqual(self.jobs(), 1)
        self.assertEqual({r[8] for r in self.bind_rows()}, {'G56_SOURCE_ONLY_QUEUED'})

    def test_concurrent_queues_of_two_plans_respect_the_tenant_concurrency_and_cost_caps(self):
        self.prepare(key='plan-1')
        self.prepare(key='plan-2')
        self.open_queue()
        results, errors = self.spawn([(lambda k=k: self.queue(self.make(), submission_key=k)) for k in ('plan-1', 'plan-2') * 3])
        self.assertNotIn('UNEXPECTED', {e[0] for e in errors}, errors)
        self.assertEqual(len({r['id'] for r in results}), 1)
        self.assertEqual(self.jobs(), 1)                          # max_active=1 and daily cap 60 < 2 x 40
        with sqlite3.connect(self.root / 'g56.sqlite') as db:
            self.assertLessEqual(db.execute('SELECT SUM(reserved_cents) FROM g56_jobs').fetchone()[0], 60)
        self.assertTrue({e[1] for e in errors} <= {'TENANT_CONCURRENCY_CAP', 'TENANT_COST_CAP'}, errors)


class LeakageAndTrace(Fixture):
    def test_no_environment_value_home_path_or_authorization_text_reaches_results_errors_or_stores(self):
        secret = 'sk-adversarial-ENV-VALUE-0987654321'
        authorization_text = 'I, the owner, authorize exactly this local CPU run. passphrase=hunter2-adversarial'
        home = str(Path.home())
        texts = []
        with mock.patch.dict(os.environ, {'STUDIO_GEMINI_API_KEY': secret, 'MODAL_TOKEN_SECRET': secret + 'm', 'HOME': home}):
            results = [self.prepare(), self.prepare()]
            self.open_queue()
            results += [self.queue(), self.connector.binding(principal='owner', tenant='studio-tenant', studio_project='scene-project',
                                                           submission_key='plan-1')]
            attempts = [lambda: self.prepare(key='z', expected_scene_sha256='x'), lambda: self.queue(scene_bytes=b'{}'),
                        lambda: self.prepare(key='w', principal='intruder'), lambda: self.queue(max_cost_cents=-1),
                        lambda: self.prepare(key='v', scene_bytes=b'\xff\xfe' + home.encode(), expected_scene_sha256=hashlib.sha256(b'\xff\xfe' + home.encode()).hexdigest())]
            for attempt in attempts:
                try:
                    attempt()
                except Exception as exc:
                    texts.append('%s: %s' % (type(exc).__name__, exc))
            record = worker.authorization(hashlib.sha256(authorization_text.encode()).hexdigest())
            texts.append(json.dumps(record))
            err, out = io.StringIO(), io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                code = native_cli.main(['--scene', str(REPO / 'musitu_studio/studio/msl_v2/fixtures/orbit_reveal.json'), '--blender-root', '/nonexistent-root',
                                        '--output-root', '/nonexistent-out', '--authorization-sha256', authorization_text, '--accept-scope', SCOPE])
            texts += [err.getvalue(), out.getvalue()]
        self.assertEqual(code, 2)
        blob = repr(results) + '\n'.join(texts)
        for name in ('bind.sqlite', 'mix.sqlite', 'g56.sqlite'):
            blob += (self.root / name).read_bytes().decode('latin-1')
        self.assertEqual(len(texts), 8)
        for needle in (secret, secret + 'm', home, 'evansmusitu', authorization_text, 'hunter2', 'passphrase'):
            self.assertNotIn(needle, blob)
        self.assertIn(hashlib.sha256(authorization_text.encode()).hexdigest(), texts[5])        # only the digest travels

    def trace(self):
        trace = pipeline._extend([], 'mix_intent', division='scene_planning', input_tokens_ceiling=300, output_tokens_ceiling=300, model_invoked=False)
        trace = pipeline._extend(trace, 'asset_selection', asset_ids=[])
        # Added with the manifest-binding fix of 2026-12-04: a real draft always records which manifest was qualified.
        manifest = {'schema': pipeline.MANIFEST, 'assets': [], 'commercial_approved': False}
        trace = pipeline._extend(trace, 'asset_qualification', asset_manifest_sha256=canonical_digest(manifest), licences=[])
        return pipeline._extend(trace, 'msl_compile', scene_sha256=self.sha, plan_sha256=self.plan['plan_sha256'], estimate=self.plan['estimate'])

    def test_every_edit_removal_reordering_or_forgery_of_the_trace_is_detected(self):
        trace = self.trace()
        self.assertEqual(pipeline.verify_trace(trace), trace[-1]['stage_sha256'])
        edits = {}
        for index in range(3):
            changed = copy.deepcopy(trace)
            changed[index]['model_invoked' if index == 0 else 'stage'] = True if index == 0 else 'renamed'
            edits['edit-%d' % index] = changed
        edits['remove-first'] = trace[1:]
        edits['remove-middle'] = [trace[0], trace[2]]
        edits['reorder'] = [trace[1], trace[0], trace[2]]
        edits['duplicate'] = trace + [trace[-1]]
        forged = copy.deepcopy(trace)
        forged.append({'stage': 'gate5_accepted', 'previous': trace[-1]['stage_sha256'], 'gate5_accepted': True, 'stage_sha256': '0' * 64})
        edits['forged-append'] = forged
        relinked = copy.deepcopy(trace)
        relinked[1]['previous'] = None
        edits['relinked'] = relinked
        edits['empty'] = []
        edits['not-a-list'] = tuple(trace)
        edits['record-not-dict'] = [trace[0], 'x']
        edits['estimate-edit'] = copy.deepcopy(trace)
        edits['estimate-edit'][-1]['estimate']['triangles'] = 1
        for label, bad in edits.items():
            with self.subTest(case=label), self.assertRaises(ValueError):
                pipeline.verify_trace(bad)

    def draft(self, **changes):
        manifest = {'schema': pipeline.MANIFEST, 'assets': [], 'commercial_approved': False}
        record = {'schema': pipeline.DRAFT, 'scene_bytes': self.scene, 'scene_sha256': self.sha, 'scene_id': self.plan['scene_id'],
                  'plan_sha256': self.plan['plan_sha256'], 'estimate': self.plan['estimate'], 'asset_manifest': manifest,
                  'asset_manifest_sha256': canonical_digest(manifest), 'placement': None, 'trace': self.trace(),
                  'approval_required': True, 'execution_authorized': False, 'commercial_approved': False}
        record.update(changes)
        return record

    def test_admission_rejects_an_altered_draft_before_the_connector_is_touched(self):
        good = self.draft()
        seeded = json.loads(self.scene)
        seeded['seed'] = 3
        edited = copy.deepcopy(good)
        edited['trace'][-1]['plan_sha256'] = 'f' * 64
        bad_manifest = self.draft()
        bad_manifest['asset_manifest']['assets'] = [{'asset_id': 'x'}]
        cases = {'scene_bytes': self.draft(scene_bytes=json.dumps(seeded).encode()), 'scene_sha': self.draft(scene_sha256='a' * 64),
                 'plan_sha': self.draft(plan_sha256='b' * 64), 'manifest_sha': self.draft(asset_manifest_sha256='c' * 64),
                 'trace': edited, 'schema': self.draft(schema='other'), 'manifest_body': bad_manifest, 'not_dict': []}
        with mock.patch.object(self.connector, 'prepare_plan', side_effect=AssertionError('connector reached')), \
                mock.patch.object(self.connector, 'queue_plan', side_effect=AssertionError('connector reached')):
            for label, record in cases.items():
                with self.subTest(case=label), self.assertRaises((ValueError, KeyError, TypeError)):
                    pipeline.admit(None, self.connector, record, principal='owner', tenant='studio-tenant', studio_project='scene-project',
                                   submission_key='plan-1', mix_job=Job('scene_planning', 'plan-1', 300, 300), demand=self.demand,
                                   max_cost_cents=40, credit_units=2)

    def test_admission_of_a_genuine_draft_is_non_dispatching_and_traced(self):
        self.open_queue()
        self.approved.add((self.plan['plan_sha256'], self.draft()['asset_manifest_sha256']))
        result = pipeline.admit(None, self.connector, self.draft(), principal='owner', tenant='studio-tenant', studio_project='scene-project',
                                submission_key='plan-1', mix_job=Job('scene_planning', 'plan-1', 300, 300), demand=self.demand,
                                max_cost_cents=40, credit_units=2)
        self.assertEqual((result['dispatch_authorized'], result['execution_authorized']), (False, False))
        self.assertEqual(result['planning']['cost_held_microusd'], 0)
        self.assertEqual(result['reservation']['payload_contract'], PAYLOAD_CONTRACT)
        self.assertEqual([r['stage'] for r in result['trace']], ['mix_intent', 'asset_selection', 'asset_qualification', 'msl_compile', 'mix_hold', 'g56_reservation'])
        pipeline.verify_trace(result['trace'])
        self.assertFalse(result['trace'][-1]['dispatch_authorized'])
        self.assertEqual(self.jobs(), 1)

    def test_native_evidence_binds_only_to_the_exact_draft_and_never_grants_a_gate(self):
        receipt = json.loads((EVIDENCE / 'orbit_reveal' / 'worker_receipt.json').read_text())
        record = pipeline.bind_native_evidence(self.draft(), receipt, run_directory=EVIDENCE / 'orbit_reveal')
        self.assertEqual((record['gate5_accepted'], record['gate6_accepted'], record['independent_approvals'], record['commercial_release']),
                         (False, False, '0/12', 'NO_GO'))
        self.assertTrue(record['reverified_from_files'])
        pipeline.verify_trace(record['trace'])
        mutations = {'gate5': dict(gate5_accepted=True), 'gate6': dict(gate6_accepted=True), 'state': dict(state='FAILED'),
                     'unverified': dict(native_render_verified=False), 'other_scene': dict(scene_file_sha256='0' * 64),
                     'other_plan': dict(plan_sha256='1' * 64), 'gpu': dict(execution_mode='GPU'), 'schema': dict(schema='x'),
                     'string_true': dict(native_render_verified='true')}
        for label, change in mutations.items():
            with self.subTest(case=label), self.assertRaises(ValueError):
                pipeline.bind_native_evidence(self.draft(), dict(receipt, **change))
        with self.assertRaises(ValueError):
            pipeline.bind_native_evidence(self.draft(), None)
        forged = copy.deepcopy(receipt)
        forged['verification']['checks']['glb']['verified_triangles'] += 1
        with self.assertRaisesRegex(ValueError, 'does not match its artifacts'):
            pipeline.bind_native_evidence(self.draft(), forged, run_directory=EVIDENCE / 'orbit_reveal')
        seeded = json.loads(self.scene)
        seeded['seed'] = 5
        other = json.dumps(seeded).encode()
        with self.assertRaises(ValueError):
            pipeline.bind_native_evidence(self.draft(scene_bytes=other, scene_sha256=hashlib.sha256(other).hexdigest()), receipt)

    def test_committed_native_evidence_leaks_no_host_path_user_or_secret_name(self):
        pattern = re.compile(r'/home/|/Users/|/root|/tmp/|evansmusitu|API_KEY|SECRET|TOKEN|PASSWORD|HOME=', re.I)
        for path in EVIDENCE.rglob('*.json'):
            text = path.read_text()
            with self.subTest(file=str(path.relative_to(EVIDENCE))):
                self.assertIsNone(pattern.search(text), pattern.search(text))
        for scene in ('orbit_reveal', 'conformance_all_ops'):
            receipt = json.loads((EVIDENCE / scene / 'worker_receipt.json').read_text())
            with self.subTest(receipt=scene):
                self.assertEqual((receipt['gate5_accepted'], receipt['gate6_accepted'], receipt['independent_approvals'],
                                  receipt['commercial_release']), (False, False, '0/12', 'NO_GO'))
                self.assertEqual(set(receipt['authorization']), {'scope', 'reference_sha256'})
                self.assertRegex(receipt['authorization']['reference_sha256'], r'^[0-9a-f]{64}$')
                self.assertEqual(receipt['isolation']['certified_production_sandbox'], False)


class NativeWorkerRefusals(unittest.TestCase):
    """Every refusal must happen before any process could start: all process entry points fail the test."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out = self.root / 'out'
        self.out.mkdir()
        self.fake = self.root / 'blender-root'
        self.fake.mkdir()
        (self.fake / 'blender').write_bytes(b'#!/bin/sh\nexit 0\n')
        (self.fake / 'blender').chmod(0o755)
        self.scene_path = REPO / 'musitu_studio/studio/msl_v2/fixtures/orbit_reveal.json'
        self.sha = hashlib.sha256(SCENE).hexdigest()
        self.pinned = worker.load_profile()['blender']['executable_sha256']
        self.sentinel = AssertionError('a process start was attempted')
        for target in (worker.subprocess, ):
            for name in ('Popen', 'run', 'call', 'check_call', 'check_output'):
                patcher = mock.patch.object(target, name, side_effect=self.sentinel)
                patcher.start()
                self.addCleanup(patcher.stop)
        for name in ('system', 'execv', 'execvp', 'fork', 'posix_spawn', 'spawnv'):
            if hasattr(os, name):
                patcher = mock.patch.object(os, name, side_effect=self.sentinel)
                patcher.start()
                self.addCleanup(patcher.stop)

    def refused(self, reason, **overrides):
        args = dict(scene_path=self.scene_path, expected_sha256=self.sha, output_root=self.out, blender_root=self.fake,
                    authorization=worker.authorization(REFERENCE))
        args.update(overrides)
        with self.assertRaises(worker.NativeClosed) as caught:
            worker.execute(args.pop('scene_path'), args.pop('expected_sha256'), args.pop('output_root'), args.pop('blender_root'), **args)
        self.assertEqual(str(caught.exception), reason)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_authorization_digest_must_be_a_plain_lowercase_sha256_string(self):
        good = worker.authorization(REFERENCE)

        class Digest(str):
            pass

        class Record(dict):
            pass
        bad_digests = ['', None, 7, b'a' * 64, REFERENCE.upper(), REFERENCE + '\n', ' ' + REFERENCE, REFERENCE[:-1], REFERENCE + '0',
                       '٠' * 64, 'g' * 64, Digest(REFERENCE), [REFERENCE], REFERENCE[:32] + '\x00' + REFERENCE[33:]]
        for value in bad_digests:
            with self.subTest(reference=repr(value)[:40]):
                self.refused('NATIVE_EXECUTION_NOT_AUTHORIZED', authorization=dict(good, reference_sha256=value))
        self.refused('NATIVE_EXECUTION_NOT_AUTHORIZED', authorization=Record(good))
        self.refused('NATIVE_EXECUTION_NOT_AUTHORIZED', authorization=[(k, v) for k, v in good.items()])
        self.refused('NATIVE_EXECUTION_NOT_AUTHORIZED', authorization=None)
        with self.assertRaises(TypeError):
            worker.execute(self.scene_path, self.sha, self.out, self.fake)           # no authorization at all

    def test_authorization_scope_release_and_device_must_match_exactly(self):
        good = worker.authorization(REFERENCE)
        self.assertEqual(good['scope'], SCOPE)
        for key, values in {'scope': [SCOPE + ' ', SCOPE.lower(), SCOPE.replace('CPU', 'GPU'), 'OWNER_AUTHORIZED_HOSTED', '', None, 0, ['x']],
                            'device': ['cpu', 'CPU ', 'GPU', 'T4', None, ['CPU']], 'blender_release': ['4.5.16 LTS', '4.5.17', '', None, '4.5.17 LTS '],
                            'schema': ['musitu.studio.native-authorization.v2', '', None]}.items():
            for value in values:
                with self.subTest(key=key, value=repr(value)):
                    self.refused('NATIVE_EXECUTION_NOT_AUTHORIZED', authorization=dict(good, **{key: value}))
        self.refused('NATIVE_EXECUTION_NOT_AUTHORIZED', authorization=dict(good, comment='extra'))
        for key in good:
            self.refused('NATIVE_EXECUTION_NOT_AUTHORIZED', authorization={k: v for k, v in good.items() if k != key})

    def test_the_cli_requires_the_exact_scope_and_never_starts_the_runner_otherwise(self):
        argv = ['--scene', str(self.scene_path), '--blender-root', str(self.fake), '--output-root', str(self.out),
                '--authorization-sha256', REFERENCE]
        with mock.patch.object(worker, 'execute', side_effect=AssertionError('runner reached')):
            for scope in ('', 'ANY', SCOPE.lower(), SCOPE + ' ', SCOPE.replace('LOCAL', 'HOSTED'), 'OWNER_AUTHORIZED_LOCAL_SANDBOX_GPU'):
                with self.subTest(scope=scope), contextlib.redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(native_cli.main(argv + ['--accept-scope', scope]), 2)
                    self.assertEqual(err.getvalue().strip(), 'NATIVE_EXECUTION_NOT_AUTHORIZED')
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(native_cli.main(argv + ['--accept-scope', SCOPE]), 2)       # pinned digest does not match the fake binary
        self.assertEqual(list(self.out.iterdir()), [])

    def test_a_blender_root_that_is_not_the_pinned_build_is_refused(self):
        self.refused('BLENDER_BINARY_NOT_PINNED')                                       # wrong executable digest
        (self.fake / 'blender').write_bytes(b'#!/bin/sh\necho "Blender 4.5.17 LTS"\n')   # claims the pinned version, not the bytes
        self.refused('BLENDER_BINARY_NOT_PINNED')
        (self.fake / 'blender').write_bytes(b'#!/bin/sh\necho "Blender 4.4.0"\n')        # wrong version
        self.refused('BLENDER_BINARY_NOT_PINNED')
        self.refused('BLENDER_BINARY_INVALID', blender_root=self.root / 'missing-root')
        self.refused('BLENDER_BINARY_INVALID', blender_root=self.root / 'blender-root' / 'blender')       # a file, not a root
        (self.fake / 'blender').chmod(0o644)
        self.refused('BLENDER_BINARY_INVALID')
        (self.fake / 'blender').unlink()
        self.refused('BLENDER_BINARY_INVALID')                                          # missing executable
        (self.fake / 'blender').mkdir()
        self.refused('BLENDER_BINARY_INVALID')                                          # a directory named blender
        (self.fake / 'blender').rmdir()
        elsewhere = self.root / 'elsewhere'
        elsewhere.write_bytes(b'x')
        elsewhere.chmod(0o755)
        (self.fake / 'blender').symlink_to(elsewhere)
        self.refused('BLENDER_BINARY_INVALID')                                          # symlinked executable
        linked = self.root / 'linked-root'
        linked.symlink_to(self.fake)
        self.refused('BLENDER_BINARY_INVALID', blender_root=linked)                      # symlinked root

    def test_a_pinned_executable_inside_a_modified_tree_is_refused_when_the_tree_is_verified(self):
        with mock.patch.object(worker, 'sha256_file', return_value=self.pinned):
            self.refused('BLENDER_TREE_NOT_PINNED', verify_tree=True)
            (self.fake / 'extra.py').write_text('import socket\n')
            self.refused('BLENDER_TREE_NOT_PINNED', verify_tree=True)
            (self.fake / 'extra.py').unlink()
            (self.fake / 'lib').symlink_to('/etc')
            self.refused('BLENDER_TREE_NOT_PINNED', verify_tree=True)

    def test_installation_digest_changes_for_every_kind_of_substitution(self):
        tree = self.root / 'tree'
        (tree / 'a').mkdir(parents=True)
        (tree / 'a' / 'x.py').write_text('print(1)\n')
        (tree / 'blender').write_bytes(b'\x7fELF')
        base = worker.installation_digest(tree)
        seen = {base['tree_sha256']}

        def changed(label, mutate, undo):
            mutate()
            value = worker.installation_digest(tree)['tree_sha256']
            with self.subTest(change=label):
                self.assertNotIn(value, seen)
            seen.add(value)
            undo()
            self.assertEqual(worker.installation_digest(tree), base)
        target = tree / 'a' / 'x.py'
        changed('content', lambda: target.write_text('print(2)\n'), lambda: target.write_text('print(1)\n'))
        changed('rename', lambda: target.rename(tree / 'a' / 'y.py'), lambda: (tree / 'a' / 'y.py').rename(target))
        changed('extra-file', lambda: (tree / 'z').write_bytes(b''), lambda: (tree / 'z').unlink())

        def to_symlink():
            target.unlink()
            target.symlink_to('../blender')

        def from_symlink():
            target.unlink()
            target.write_text('print(1)\n')
        changed('file-replaced-by-symlink', to_symlink, from_symlink)
        changed('trailing-byte', lambda: target.write_bytes(b'print(1)\n '), lambda: target.write_text('print(1)\n'))

    def test_scene_bytes_that_do_not_match_the_expected_digest_are_refused(self):
        raw = bytearray(SCENE)
        raw[-2:-1] = b' '                                   # keep it valid JSON; change one byte only
        altered = self.root / 'altered.json'
        altered.write_bytes(bytes(raw))
        self.refused('SCENE_DIGEST_MISMATCH', scene_path=altered)
        for bad in ('XYZ', '', None, self.sha.upper(), self.sha + '\n', self.sha[:-1], 5, b'x' * 64, [self.sha]):
            with self.subTest(expected=repr(bad)[:30]):
                self.refused('SCENE_DIGEST_INVALID', expected_sha256=bad)
        self.refused('SCENE_DIGEST_MISMATCH', expected_sha256='0' * 64)
        self.refused('SCENE_FILE_INVALID', scene_path=self.root)                   # a directory
        fifo = self.root / 'scene.fifo'
        os.mkfifo(fifo)
        self.refused('SCENE_FILE_INVALID', scene_path=fifo)                         # would block a naive reader
        limit = worker.MAX_BYTES
        over = self.root / 'over.json'
        over.write_bytes(b' ' * (limit + 1))
        self.refused('SCENE_FILE_INVALID', scene_path=over, expected_sha256=hashlib.sha256(over.read_bytes()).hexdigest())
        edge = self.root / 'edge.json'
        edge.write_bytes(b' ' * limit)
        self.refused('SCENE_NOT_VALID_MSL', scene_path=edge, expected_sha256=hashlib.sha256(edge.read_bytes()).hexdigest())

    def test_path_traversal_and_hostile_names_cannot_become_a_run_directory(self):
        base = json.loads(SCENE)
        scene_key = 'scene_id'
        self.assertIn(scene_key, base)
        control = dict(base, **{scene_key: 'control_name'})
        self.assertEqual(compile_scene(json.dumps(control).encode())['scene_id'], 'control_name')
        for name in ('../escape', '..', '.', 'a/b', '/abs', '..\\x', 'x\x00y', '', ' x', 'x ', 'a' * 200, '$(touch x)', 'ä', '~root', '-rf'):
            hostile = self.root / 'hostile.json'
            hostile.write_bytes(json.dumps(dict(base, **{scene_key: name})).encode())
            with self.subTest(scene_id=repr(name)[:30]):
                self.refused('SCENE_NOT_VALID_MSL', scene_path=hostile, expected_sha256=hashlib.sha256(hostile.read_bytes()).hexdigest())
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.name.startswith('escape')), [])

    def test_output_root_must_be_an_existing_real_directory(self):
        with mock.patch.object(worker, 'sha256_file', return_value=self.pinned):
            self.refused('OUTPUT_ROOT_INVALID', output_root=self.root / 'absent')
            regular = self.root / 'regular'
            regular.write_text('x')
            self.refused('OUTPUT_ROOT_INVALID', output_root=regular)
            link = self.root / 'outlink'
            link.symlink_to(self.out)
            self.refused('OUTPUT_ROOT_INVALID', output_root=link)
            for bad in (0, -1, 2.5, True, '60', 10 ** 9):
                with self.subTest(timeout=bad):
                    self.refused('NATIVE_TIMEOUT_INVALID', timeout_seconds=bad)

    def test_isolation_failure_closes_the_run_before_a_run_directory_exists(self):
        with mock.patch.object(worker, 'sha256_file', return_value=self.pinned):
            for label, probe in {'oserror': mock.Mock(side_effect=OSError('no unshare')), 'nonzero': mock.Mock(return_value=mock.Mock(returncode=1)),
                                 'timeout': mock.Mock(side_effect=worker.subprocess.TimeoutExpired('unshare', 20))}.items():
                with self.subTest(probe=label), mock.patch.object(worker.subprocess, 'run', probe):
                    self.refused('ISOLATION_UNAVAILABLE')

    def test_a_fractionally_timed_animation_is_refused_before_any_binary_check(self):
        scene = json.loads(SCENE)
        scene['fps'] = {'num': 60, 'den': 7}
        path = self.root / 'fractional.json'
        path.write_bytes(json.dumps(scene).encode())
        self.refused('NATIVE_FRACTIONAL_FPS_ANIMATION_UNSUPPORTED', scene_path=path, expected_sha256=hashlib.sha256(path.read_bytes()).hexdigest())

    def test_the_committed_profile_pins_a_closed_cpu_only_world_and_a_tampered_one_is_refused(self):
        profile = worker.load_profile()
        self.assertEqual((profile['device'], profile['gate5'], profile['gate6'], profile['release'], profile['independent_approvals']),
                         ('CPU', 'OPEN', 'OPEN', 'NO_GO', '0/12'))
        original = (Path(worker.__file__).parent / 'profile.json').read_text()
        for key, value in (('device', 'GPU'), ('device', 'cpu'), ('gate5', 'ACCEPTED'), ('gate6', 'CLOSED'), ('release', 'GO'), ('schema', 'v2')):
            changed = json.loads(original)
            changed[key] = value
            with self.subTest(key=key, value=value), mock.patch.object(Path, 'read_text', return_value=json.dumps(changed)):
                with self.assertRaises(worker.NativeClosed):
                    worker.load_profile()


class VerifyTamper(unittest.TestCase):
    """Mutate copies of the genuine committed evidence in a temporary directory."""
    scene_id = 'orbit_reveal'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run_dir = Path(self.tmp.name) / 'run'
        shutil.copytree(EVIDENCE / self.scene_id, self.run_dir)
        self.scene = SCENE
        self.profile = worker.load_profile()

    def verify(self, scene=None, profile=None):
        return verify.verify_run(self.run_dir, scene or self.scene, profile or self.profile)

    def rejected(self, code, **kw):
        with self.assertRaises(verify.NativeMismatch) as caught:
            self.verify(**kw)
        self.assertEqual(caught.exception.code, code, str(caught.exception))

    def edit(self, name, fn):
        path = self.run_dir / name
        data = json.loads(path.read_text())
        fn(data)
        path.write_text(json.dumps(data))

    def rebind(self):
        files = {p.name: p.read_bytes() for p in (self.run_dir / 'artifacts').iterdir()}
        digests = {n: {'bytes': len(b), 'sha256': hashlib.sha256(b).hexdigest()} for n, b in files.items()}
        self.edit('evidence.json', lambda e: e.update(files=digests))
        self.edit('reopen.json', lambda r: r.update(blend_sha256=digests['scene.blend']['sha256']))

    def glb(self, fn=None, raw=None):
        path = self.run_dir / 'artifacts' / 'scene.glb'
        data = path.read_bytes()
        size = struct.unpack_from('<I', data, 12)[0]
        document, tail = json.loads(data[20:20 + size]), data[20 + size:]
        if fn:
            fn(document)
        text = json.dumps(document, separators=(',', ':')).encode() if raw is None else raw
        text += b' ' * (-len(text) % 4)
        path.write_bytes(struct.pack('<4sII', b'glTF', 2, 20 + len(text) + len(tail)) + struct.pack('<II', len(text), 0x4E4F534A) + text + tail)
        self.rebind()

    def test_both_genuine_baselines_verify_and_deny_every_gate(self):
        for scene_id, source in (('orbit_reveal', SCENE), ('conformance_all_ops', (REPO / 'musitu_studio/studio/msl_native/fixtures/conformance_all_ops.json').read_bytes())):
            with self.subTest(scene=scene_id):
                result = verify.verify_run(EVIDENCE / scene_id, source, self.profile)
                self.assertEqual((result['result'], result['gate5_accepted'], result['gate6_accepted'], result['commercial_release']),
                                 ('PASS', False, False, 'NO_GO'))
        self.assertEqual(self.verify()['qualification'], 'LOCAL_NATIVE_RENDER_VERIFIED')

    def test_evidence_reports_that_lie_about_the_run_are_rejected_with_stable_codes(self):
        cases = {
            'EVIDENCE_RESULT': lambda e: e.update(result='FAIL'),
            'EVIDENCE_BINDING': lambda e: e.update(input_sha256='0' * 64),
            'EVIDENCE_BLENDER_VERSION': lambda e: e['blender'].update(version=[4, 4, 0]),
            'EVIDENCE_BLENDER_MODE': lambda e: e['blender'].update(autoexec=True),
            'EVIDENCE_NETWORK_NOT_ISOLATED': lambda e: e.update(network_interfaces=['lo', 'eth0']),
            'EVIDENCE_ENVIRONMENT_NOT_SANITIZED': lambda e: e.update(environment_keys=e['environment_keys'] + ['STUDIO_GEMINI_API_KEY']),
            'EVIDENCE_ESTIMATE': lambda e: e['estimate'].update(triangles=1),
            'EVIDENCE_MESH_OBJECTS': lambda e: e['measured'].update(mesh_objects=e['measured']['mesh_objects'] + 1),
            'EVIDENCE_RENDER_PROFILE': lambda e: e['render'].update(device='GPU'),
        }
        for code, fn in cases.items():
            with self.subTest(code=code):
                self.setUp()
                self.edit('evidence.json', fn)
                self.rejected(code)

    def test_reopen_reports_that_lie_about_the_blend_are_rejected_with_stable_codes(self):
        cases = {
            'REOPEN_SCHEMA': lambda r: r.update(schema='x'),
            'REOPEN_FILE_BINDING': lambda r: r.update(blend_sha256='0' * 64),
            'REOPEN_BLENDER_MODE': lambda r: r['blender'].update(scripts_auto_execute=True),
            'REOPEN_NETWORK_NOT_ISOLATED': lambda r: r.update(network_interfaces=['lo', 'wlan0']),
            'REOPEN_PLAN_BINDING': lambda r: r['scene'].update(msl_plan_sha256='1' * 64),
            'REOPEN_FOREIGN_DATA': lambda r: r['counts'].update(texts=1),
            'REOPEN_OBJECT_COUNT': lambda r: r['objects'].pop(),
            'REOPEN_RENDER_PROFILE': lambda r: r['render'].update(samples=1),
        }
        for code, fn in cases.items():
            with self.subTest(code=code):
                self.setUp()
                self.edit('reopen.json', fn)
                self.rejected(code)

    def test_artifact_files_must_be_the_exact_regular_unlinked_set(self):
        artifacts = self.run_dir / 'artifacts'
        (artifacts / 'extra.txt').write_text('x')
        self.rejected('ARTIFACT_SET')
        (artifacts / 'extra.txt').unlink()
        (artifacts / 'preview.png').rename(self.run_dir / 'preview.moved')
        self.rejected('ARTIFACT_SET')
        (self.run_dir / 'preview.moved').rename(artifacts / 'preview.png')
        self.verify()
        os.link(artifacts / 'scene.glb', self.run_dir / 'hardlink')
        self.rejected('ARTIFACT_FILE')
        (self.run_dir / 'hardlink').unlink()
        original = (artifacts / 'scene.blend').read_bytes()
        (artifacts / 'scene.blend').unlink()
        (artifacts / 'scene.blend').symlink_to(self.run_dir / 'reopen.json')
        self.rejected('ARTIFACT_FILE')
        (artifacts / 'scene.blend').unlink()
        os.mkfifo(artifacts / 'scene.blend')
        self.rejected('ARTIFACT_FILE')
        (artifacts / 'scene.blend').unlink()
        (artifacts / 'scene.blend').write_bytes(b'')
        self.rejected('ARTIFACT_FILE')
        (artifacts / 'scene.blend').write_bytes(original)
        self.verify()
        shutil.move(str(artifacts), str(self.run_dir / 'real'))
        artifacts.symlink_to(self.run_dir / 'real')
        self.rejected('ARTIFACT_DIRECTORY')

    def test_changed_artifact_bytes_cannot_match_the_recorded_digests(self):
        rng = random.Random(1204)
        for name in ('scene.blend', 'scene.glb', 'preview.png'):
            for _ in range(5):
                self.setUp()
                path = self.run_dir / 'artifacts' / name
                data = bytearray(path.read_bytes())
                data[rng.randrange(len(data))] ^= 1 << rng.randrange(8)
                path.write_bytes(bytes(data))
                with self.subTest(file=name):
                    self.rejected('EVIDENCE_FILE_DIGESTS')

    def test_rebound_digests_do_not_hide_a_corrupt_blend_png_or_glb(self):
        artifacts = self.run_dir / 'artifacts'
        (artifacts / 'scene.blend').write_bytes(b'NOTBLEND' + b'\0' * 64)
        self.rebind()
        self.rejected('BLEND_MAGIC')
        self.setUp()
        png = bytearray((self.run_dir / 'artifacts' / 'preview.png').read_bytes())
        png[40] ^= 0xFF
        (self.run_dir / 'artifacts' / 'preview.png').write_bytes(bytes(png))
        self.rebind()
        self.rejected('PNG_STRUCTURE')
        self.setUp()
        (self.run_dir / 'artifacts' / 'scene.glb').write_bytes(b'glTF' + b'\0' * 40)
        self.rebind()
        with self.assertRaises(verify.NativeMismatch):
            self.verify()

    def test_glb_documents_that_disagree_with_the_plan_are_rejected_with_stable_codes(self):
        def rename_node(d):
            d['nodes'][0]['name'] = 'renamed'

        def shift_node(d):
            node = next(n for n in d['nodes'] if 'translation' in n)
            node['translation'] = [t + 5 for t in node['translation']]

        def extension(d):
            d['extensionsUsed'] = ['KHR_draco_mesh_compression']

        def required(d):
            d['extensionsUsed'] = ['KHR_materials_emissive_strength']
            d['extensionsRequired'] = ['KHR_materials_emissive_strength']

        def remote_image(d):
            d['images'] = [{'uri': 'http://example.invalid/x.png'}]

        def recolour(d):
            d['materials'][0].setdefault('pbrMetallicRoughness', {})['baseColorFactor'] = [0.9, 0.0, 0.9, 1.0]

        cases = {'GLB_NODE_SET': rename_node, 'GLB_TRANSFORM': shift_node, 'GLB_EXTENSION_NOT_QUALIFIED': extension,
                 'GLB_MATERIAL_VALUES': recolour}
        for code, fn in cases.items():
            with self.subTest(code=code):
                self.setUp()
                self.glb(fn)
                self.rejected(code)
        for label, fn in {'required-extension': required, 'remote-image': remote_image}.items():
            with self.subTest(case=label):
                self.setUp()
                self.glb(fn)
                with self.assertRaises(verify.NativeMismatch):
                    self.verify()

    def test_glb_framing_errors_are_rejected_with_stable_codes(self):
        path = self.run_dir / 'artifacts' / 'scene.glb'
        original = path.read_bytes()
        cases = {'GLB_SIZE': original[:27], 'GLB_HEADER': b'GLTF' + original[4:], 'GLB_HEADER ': original + b'\0\0\0\0'}
        for code, data in cases.items():
            with self.subTest(code=code.strip()):
                path.write_bytes(data)
                self.rebind()
                self.rejected(code.strip())
        path.write_bytes(original)
        self.rebind()
        size = struct.unpack_from('<I', original, 12)[0]
        text = original[20:20 + size].rstrip(b' ')
        duplicate = text[:-1] + b',"asset":{"version":"2.0"}}'
        self.glb(raw=duplicate)
        self.rejected('GLB_DUPLICATE_KEY')
        self.glb(raw=text[:-1] + b',"extras":NaN}')
        self.rejected('GLB_NONFINITE')
        self.glb(raw=b'{"asset": ')
        self.rejected('GLB_JSON')

    def test_the_wrong_scene_or_profile_cannot_verify_genuine_artifacts(self):
        other = json.loads(SCENE)
        other['seed'] = 77
        with self.assertRaises(verify.NativeMismatch):
            self.verify(scene=json.dumps(other).encode())
        conformance = (REPO / 'musitu_studio/studio/msl_native/fixtures/conformance_all_ops.json').read_bytes()
        with self.assertRaises(verify.NativeMismatch):
            self.verify(scene=conformance)
        for label, change in {'version': lambda p: p['blender'].update(version=[4, 4, 0]), 'build': lambda p: p['blender'].update(build_hash='deadbeef'),
                              'samples': lambda p: p['render'].update(samples=p['render']['samples'] + 1),
                              'device': lambda p: p.update(device='GPU')}.items():
            profile = copy.deepcopy(self.profile)
            change(profile)
            with self.subTest(profile=label), self.assertRaises(verify.NativeMismatch):
                self.verify(profile=profile)

    def test_report_files_must_be_plain_small_json(self):
        evidence = self.run_dir / 'evidence.json'
        original = evidence.read_text()
        evidence.write_text('{not json')
        self.rejected('REPORT_JSON')
        evidence.write_bytes(b'\xff\xfe\x00')
        self.rejected('REPORT_JSON')
        evidence.write_text(' ' * (8 * 1024 * 1024 + 1))
        self.rejected('REPORT_FILE')
        evidence.unlink()
        self.rejected('REPORT_FILE')
        evidence.symlink_to(self.run_dir / 'reopen.json')
        self.rejected('REPORT_FILE')
        evidence.unlink()
        evidence.write_text(original)
        self.verify()

    def test_seeded_byte_fuzz_of_png_and_glb_only_ever_yields_a_stable_mismatch_or_a_pass(self):
        rng = random.Random(20261204)
        outcomes = {'PASS': 0, 'MISMATCH': 0}
        for name in ('preview.png', 'scene.glb'):
            for _ in range(30):
                self.setUp()
                path = self.run_dir / 'artifacts' / name
                data = bytearray(path.read_bytes())
                mode = rng.choice(('flip', 'truncate', 'insert'))
                if mode == 'flip':
                    for _ in range(rng.randint(1, 3)):
                        data[rng.randrange(len(data))] ^= 1 << rng.randrange(8)
                elif mode == 'truncate':
                    data = data[:rng.randrange(len(data))]
                else:
                    position = rng.randrange(len(data))
                    data[position:position] = bytes(rng.randrange(256) for _ in range(rng.randint(1, 8)))
                path.write_bytes(bytes(data))
                self.rebind()
                try:
                    self.verify()
                    outcomes['PASS'] += 1
                    self.assertEqual(name, 'scene.glb', 'a damaged PNG must never verify')    # PNG chunks are CRC-protected
                except verify.NativeMismatch as mismatch:
                    outcomes['MISMATCH'] += 1
                    self.assertRegex(mismatch.code, r'^[A-Z0-9_]+$')
        self.assertGreater(outcomes['MISMATCH'], 40)


class FixedDefects(unittest.TestCase):
    """Found by red-team testing on 2026-12-04 and fixed (msl_connector.py, msl_native); kept unchanged as regression tests."""

    def test_defect_native_runner_accepts_an_output_root_inside_the_repository(self):
        """Property: the native runner refuses an output root inside the repository checkout (or any ancestor of it).

        Reproduction: ``worker.execute(scene, sha, REPO / 'musitu_studio', blender_root, authorization=...)`` with the pinned
        executable digest and an isolation probe that succeeds proceeds past every precondition (it reaches the isolation
        probe, and would then create ``REPO/musitu_studio/<scene_id>/``). Only existence and not-a-symlink are checked.
        This test stops at the probe so that nothing is created.
        """
        class ProbeReached(BaseException):
            pass

        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / 'root'
            fake.mkdir()
            (fake / 'blender').write_bytes(b'x')
            (fake / 'blender').chmod(0o755)
            pinned = worker.load_profile()['blender']['executable_sha256']
            sha = hashlib.sha256(SCENE).hexdigest()
            for inside in (REPO / 'musitu_studio', REPO, REPO / 'musitu_studio' / '..'):
                with mock.patch.object(worker, 'sha256_file', return_value=pinned), \
                        mock.patch.object(worker.subprocess, 'run', side_effect=ProbeReached), \
                        mock.patch.object(worker.subprocess, 'Popen', side_effect=ProbeReached):
                    with self.subTest(output_root=str(inside)):
                        try:
                            worker.execute(REPO / 'musitu_studio/studio/msl_v2/fixtures/orbit_reveal.json', sha, inside, fake,
                                           authorization=worker.authorization(REFERENCE))
                        except ProbeReached:
                            self.fail('output root %s passed every precondition and reached the isolation probe' % inside)
                        except worker.NativeClosed:
                            pass

    def test_defect_native_cli_echoes_the_operators_home_directory_in_its_error(self):
        """Property: refusal messages never contain a home directory path.

        Reproduction: ``main(['--scene', '~/nofile.json', ...])`` prints ``[Errno 2] No such file or directory:
        '/home/<user>/nofile.json'`` on stderr (OSError text is passed through verbatim; only NativeClosed codes are safe).
        Low severity: the path is the operator's own argument.
        """
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = native_cli.main(['--scene', str(Path.home() / 'nofile.json'), '--blender-root', '/x', '--output-root', '/y',
                                    '--authorization-sha256', REFERENCE, '--accept-scope', SCOPE])
        self.assertEqual(code, 2)
        self.assertNotIn(str(Path.home()), err.getvalue())

    def test_defect_queue_admits_a_forged_planned_binding_that_has_no_mix_reservation(self):
        """Property: queue_plan only queues a plan that is backed by a real zero-cost MIX reservation.

        Reproduction: INSERT matching rows into mix_scene_bindings (state PLANNED_NO_DISPATCH, cost 0, any model) and
        msl_plan_bindings under a new submission key, without ever calling prepare_plan; queue_plan then creates a G56 job.
        The connector database is the only trust anchor: rows carry no MAC and are not cross-checked against mix.sqlite.
        """
        fixture = Fixture('setUp')
        fixture.setUp()
        try:
            fixture.open_queue()
            plan = fixture.plan
            with sqlite3.connect(fixture.root / 'bind.sqlite') as db:
                db.execute("INSERT INTO mix_scene_bindings VALUES('studio-tenant','scene-project','forged',?,?,?,?,?,"
                           "'PLANNED_NO_DISPATCH','gemini-3.5-flash-lite',600,0,NULL)",
                           (fixture.sha, plan['scene_id'], 'x' * 64, 'mix-forged', 'scene_planning'))
                db.execute("INSERT INTO msl_plan_bindings VALUES('studio-tenant','scene-project','forged','musitu.blender.scene.v2',?,?,?,?,?)",
                           (fixture.sha, plan['scene_id'], plan['plan_sha256'], MANIFEST,
                            json.dumps(plan['estimate'], sort_keys=True, separators=(',', ':'))))
            self.assertEqual(fixture.holds(), 0)
            with self.assertRaises((ConnectionClosed, GateClosed)):
                fixture.queue(submission_key='forged')
            self.assertEqual(fixture.jobs(), 0)
        finally:
            fixture.temp.cleanup()


if __name__ == '__main__':
    unittest.main()
