"""Offline integration contract. Every provider verifier below is a fake fixture."""
import dataclasses
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from musitu_studio.mix.engine import (StudioMix, ModelEvidence, ProviderEvidence,
                                      QuotaEvidence, ToolEvidence, DIVISIONS, Job,
                                      SECRET_NAME, MixClosed)
from musitu_studio.gates56.ledger import (StudioG56Ledger, GateClosed, VerifiedProviderCap)
from musitu_studio.gates56.mix_connector import StudioMixGate56Connector, ConnectionClosed
from musitu_studio.mix.registry import StudioVerifiedCandidateRegistry

NOW = 1800000000
SCENE = {'schema':'musitu.blender.job.v1','job_id':'ExampleScene01',
         'objects':[{'name':'ObjectA','type':'cube','location':[0,0,0],
                     'dimensions':[2,2,2],'material':'teal'}],
         'animations':[{'object':'ObjectA','axis':'Z','degrees':180,'start':1,'end':8}],
         'frame_end':12}

class ConnectorTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.path=self.root/'scene.json'
        self.path.write_text(json.dumps(SCENE),encoding='utf8')
        self.sha=hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.provider=ProviderEvidence('studio-project','123456789',SECRET_NAME,True,True,
           'FREE',5,100000,0,0,False,NOW-100,NOW+1000,NOW-2,NOW+20)
        self.models=[ModelEvidence('studio-project','gemini-3.5-flash-lite',
           frozenset({'blender_python'}),frozenset(),7,True,True,True,True,True,NOW-2,NOW+20)]
        self.quota=QuotaEvidence('studio-project','gemini-3.5-flash-lite',2,2,5000,NOW-2,NOW+20)
        self.registry=StudioVerifiedCandidateRegistry(Path(__file__).parents[1]/'mix'/'registry_snapshot_20261204.json')
        self.mix=StudioMix(str(self.root/'mix.sqlite'),project_id='studio-project',
           project_number='123456789',read_models=lambda:[self.registry.check_model(m) for m in self.models],
           read_provider=lambda:self.provider,read_quota=lambda m:self.registry.clamp_verified_quota(self.quota),
           read_tool=lambda m,t:None,now=lambda:NOW)
        self.allow_plan=True
        self.allow_queue=False
        self.ledger=StudioG56Ledger(self.root/'g56.sqlite',
           provider_guard=lambda:VerifiedProviderCap('MODAL','simulated-only-cap',200,200,NOW,True,'test-workspace'),
           expected_workspace='test-workspace',
           authorization=lambda purpose:purpose in ('CONFIGURE_TENANT','ARM_COMPUTE'),
           quote_verifier=lambda *args:True,now=lambda:NOW)
        self.ledger.configure_tenant('studio-tenant',daily_cents=60,monthly_cents=60,
                                     max_active=1,total_credit_units=5)
        self.connector=StudioMixGate56Connector(self.root/'bind.sqlite',mix=self.mix,
           ledger=self.ledger, authorize=lambda principal,tenant,project,action:
                principal=='owner' and tenant=='studio-tenant' and project=='scene-project' and
                (self.allow_plan if action=='PLAN' else self.allow_queue if action=='QUEUE' else False))
        self.demand={d:(3 if d=='blender_code_generation' else 0) for d in DIVISIONS}

    def prepare(self,*,key='scene-1',sha=None,path=None,division='blender_code_generation',principal='owner'):
        return self.connector.prepare_scene(principal=principal,tenant='studio-tenant',
            studio_project='scene-project',submission_key=key,scene_path=path or self.path,
            expected_sha256=sha or self.sha,mix_job=Job(division,key,300,300),demand=self.demand)

    def test_declarative_scene_bind_and_replay_does_not_double_reserve(self):
        first=self.prepare()
        self.assertEqual(first['state'],'PLANNED_NO_DISPATCH')
        self.assertEqual(first['payload_sha256'],self.sha)
        self.assertEqual(first['model'],'gemini-3.5-flash-lite')
        self.assertFalse(first['replayed'])
        replay=self.prepare()
        self.assertTrue(replay['replayed'])
        self.assertTrue(self.ledger.is_stopped())
        with sqlite3.connect(self.mix.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM mix_reservations').fetchone()[0],1)

    def test_payload_replacement_on_same_key_is_denied_without_more_quota(self):
        self.prepare()
        changed=dict(SCENE,job_id='AlteredScene')
        self.path.write_text(json.dumps(changed))
        with self.assertRaisesRegex(ConnectionClosed,'PAYLOAD_DIGEST'):
            self.prepare()
        with sqlite3.connect(self.mix.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM mix_reservations').fetchone()[0],1)

    def test_wrong_expected_digest_denied_before_any_mix_hold(self):
        with self.assertRaisesRegex(ConnectionClosed,'PAYLOAD_DIGEST'):
            self.prepare(sha='a'*64)
        self.assertFalse((self.root/'mix.sqlite').exists())

    def test_executable_source_or_schema_injection_is_rejected_before_hold(self):
        self.path.write_text(json.dumps({**SCENE,'python_code':'import os'}))
        with self.assertRaisesRegex(ConnectionClosed,'SCENE_SCHEMA_INVALID'):
            self.prepare(sha=hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertFalse((self.root/'mix.sqlite').exists())

    def test_unsupported_division_is_denied(self):
        with self.assertRaisesRegex(ConnectionClosed,'SCENE_DIVISION'):
            self.prepare(division='voice_narration')

    def test_unauthorized_identity_denied_before_quota_hold(self):
        with self.assertRaisesRegex(ConnectionClosed,'NOT_AUTHORIZED'):
            self.prepare(principal='other')
        self.assertFalse((self.root/'mix.sqlite').exists())

    def test_zero_or_stale_provider_quota_prevents_scene_plan(self):
        self.quota=dataclasses.replace(self.quota,remaining_rpd=0)
        with self.assertRaises(MixClosed):self.prepare()
        with sqlite3.connect(self.root/'bind.sqlite') as db:
            self.assertEqual(db.execute('SELECT state FROM mix_scene_bindings').fetchone()[0],
                             'PENDING_NO_DISPATCH')
        self.quota=dataclasses.replace(self.quota,remaining_rpd=2)
        with self.assertRaisesRegex(ConnectionClosed,'UNRECONCILED'):
            self.prepare()

    def test_queue_requires_independent_owner_permission_and_kill_switch(self):
        self.prepare()
        with self.assertRaisesRegex(ConnectionClosed,'NOT_AUTHORIZED'):
            self.connector.queue_scene(principal='owner',tenant='studio-tenant',studio_project='scene-project',
                                        submission_key='scene-1',scene_path=self.path,expected_sha256=self.sha,
                                        max_cost_cents=10,credit_units=1)
        self.allow_queue=True
        with self.assertRaisesRegex(GateClosed,'KILL_SWITCH'):
            self.connector.queue_scene(principal='owner',tenant='studio-tenant',studio_project='scene-project',
                                        submission_key='scene-1',scene_path=self.path,expected_sha256=self.sha,
                                        max_cost_cents=10,credit_units=1)

    def test_offline_queue_binds_real_g56_ledger_and_reuses_idempotency(self):
        self.prepare()
        self.allow_queue=True
        self.ledger.set_emergency_stop(False) # offline fixture, not live permission
        def submit():return self.connector.queue_scene(principal='owner',tenant='studio-tenant',
                 studio_project='scene-project',submission_key='scene-1',scene_path=self.path,
                 expected_sha256=self.sha,max_cost_cents=10,credit_units=1)
        a=submit(); b=submit()
        self.assertEqual(a['id'],b['id'])
        self.assertEqual(a['payload_sha256'],self.sha)
        self.assertEqual(a['state'],'QUEUED')
        self.assertEqual(a['device'],'CPU')
        self.assertIsNone(a['gpu_type'])
        self.assertEqual(len(self.ledger.get('studio-tenant',a['id'])['payload_sha256']),64)

    def test_concurrent_replay_only_one_route_and_one_bind(self):
        results=[];lock=threading.Lock()
        def work():
            try:r=self.prepare()
            except Exception as e:r=str(e)
            with lock:results.append(r)
        threads=[threading.Thread(target=work) for _ in range(8)]
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertEqual(sum(isinstance(r,dict) and not r['replayed'] for r in results),1)
        with sqlite3.connect(self.mix.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM mix_reservations').fetchone()[0],1)

class QuotaEnforcementTest(unittest.TestCase):
    """Additional deterministic capacity and security probes (no external calls)."""
    setUp = ConnectorTest.setUp
    prepare = ConnectorTest.prepare
    def test_model_rpm_and_rpd_limits_reject_third_scene(self):
        self.prepare(key='one')
        self.prepare(key='two')
        with self.assertRaisesRegex(MixClosed,'MIX_MODEL_WINDOW_HOLD_EXHAUSTED'):
            self.prepare(key='three')
        with sqlite3.connect(self.mix.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM mix_reservations').fetchone()[0],2)

    def test_model_token_quota_exhaustion(self):
        self.quota=dataclasses.replace(self.quota,remaining_tpm=600)
        self.prepare(key='one')
        with self.assertRaisesRegex(MixClosed,'MIX_MODEL_WINDOW_HOLD_EXHAUSTED'):
            self.prepare(key='two')

    def test_parent_symlink_scene_is_rejected(self):
        link=self.root/'scene_link'
        link.symlink_to(self.path)
        with self.assertRaisesRegex(ConnectionClosed,'IMMUTABLE_SCENE_REQUIRED'):
            self.prepare(path=link)

    def test_untrusted_demand_is_rejected_before_holds(self):
        self.demand['blender_code_generation']=True
        with self.assertRaisesRegex(ConnectionClosed,'SCENE_DEMAND_INVALID'):
            self.prepare()
        self.assertFalse((self.root/'mix.sqlite').exists())

    def test_project_isolation_and_no_cross_product_gateway(self):
        with self.assertRaisesRegex(ConnectionClosed,'STUDIO_ONLY_IDENTITY_REQUIRED'):
            self.connector.prepare_scene(principal='owner',tenant='studio-tenant',studio_project='axiom',
                submission_key='id-1',scene_path=self.path,expected_sha256=self.sha,
                mix_job=Job('blender_code_generation','id-1',100,100),demand=self.demand)

    def test_closed_missing_real_financial_guard_on_queue(self):
        self.prepare()
        self.allow_queue=True
        self.ledger.provider_guard=None
        with self.assertRaisesRegex(GateClosed,'PROVIDER_HARD_BUDGET'):
            self.ledger.set_emergency_stop(False)

    def test_recovery_after_connector_restart_keeps_single_reservation(self):
        first=self.prepare()
        again=StudioMixGate56Connector(self.root/'bind.sqlite',mix=self.mix,ledger=self.ledger,
            authorize=lambda p,t,s,action: p=='owner' and action=='PLAN')
        replay=again.prepare_scene(principal='owner',tenant='studio-tenant',
            studio_project='scene-project',submission_key='scene-1',scene_path=self.path,
            expected_sha256=self.sha,mix_job=Job('blender_code_generation','scene-1',300,300),demand=self.demand)
        self.assertEqual(first['model'],replay['model'])
        self.assertTrue(replay['replayed'])

class OwnerZeroPayableVetoTest(ConnectorTest):
    """Owner's current $0 instruction overrides older paid-path prototypes."""

    def test_paid_tier_denied_before_any_scene_hold_even_if_zero_priced(self):
        self.provider=dataclasses.replace(self.provider,tier='PAID')
        with self.assertRaisesRegex(ConnectionClosed,'STUDIO_ZERO_PAYABLE_FREE_TIER_REQUIRED'):
            self.prepare()
        self.assertFalse((self.root/'mix.sqlite').exists())
        with sqlite3.connect(self.root/'bind.sqlite') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM mix_scene_bindings').fetchone()[0],0)

    def test_nonzero_project_spend_or_spend_ceiling_denied(self):
        self.provider=dataclasses.replace(self.provider,spend_to_date_microusd=1)
        with self.assertRaisesRegex(ConnectionClosed,'STUDIO_ZERO_PAYABLE_FREE_TIER_REQUIRED'):
            self.prepare()
        self.provider=dataclasses.replace(self.provider,spend_to_date_microusd=0,spend_limit_microusd=100)
        with self.assertRaisesRegex(ConnectionClosed,'STUDIO_ZERO_PAYABLE_FREE_TIER_REQUIRED'):
            self.prepare()

    def test_free_tier_verifier_error_denies_without_quota_side_effect(self):
        self.mix.read_provider=lambda: (_ for _ in ()).throw(OSError('no evidence'))
        with self.assertRaisesRegex(ConnectionClosed,'STUDIO_FREE_EVIDENCE_UNAVAILABLE'):
            self.prepare()
        self.assertFalse((self.root/'mix.sqlite').exists())

    def test_provider_tier_switched_after_plan_blocks_queue_even_offline(self):
        self.prepare()
        self.allow_queue=True
        self.provider=dataclasses.replace(self.provider,tier='PAID')
        with self.assertRaisesRegex(ConnectionClosed,'STUDIO_ZERO_PAYABLE_FREE_TIER_REQUIRED'):
            self.connector.queue_scene(principal='owner',tenant='studio-tenant',studio_project='scene-project',
                submission_key='scene-1',scene_path=self.path,expected_sha256=self.sha,
                max_cost_cents=10,credit_units=1)

class LegacyPaidWitnessQuarantineTest(ConnectorTest):
    def test_legacy_nonzero_spend_hold_cannot_replay_under_new_free_tier_veto(self):
        self.prepare()
        with sqlite3.connect(self.root/'bind.sqlite') as db:
            db.execute('UPDATE mix_scene_bindings SET cost_held_microusd=99')
        with self.assertRaisesRegex(ConnectionClosed,'STUDIO_ZERO_PAYABLE'):
            self.prepare()

    def test_legacy_nonzero_spend_hold_cannot_enter_g56_queue(self):
        self.prepare()
        self.allow_queue=True
        with sqlite3.connect(self.root/'bind.sqlite') as db:
            db.execute('UPDATE mix_scene_bindings SET cost_held_microusd=99')
        with self.assertRaisesRegex(ConnectionClosed,'STUDIO_ZERO_PAYABLE'):
            self.connector.queue_scene(principal='owner',tenant='studio-tenant',studio_project='scene-project',
                submission_key='scene-1',scene_path=self.path,expected_sha256=self.sha,
                max_cost_cents=10,credit_units=1)
        with sqlite3.connect(self.root/'g56.sqlite') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM g56_jobs').fetchone()[0],0)
