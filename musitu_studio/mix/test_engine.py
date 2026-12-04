"""Offline qualification only. Fake verifier objects do not authorize provider use."""
import dataclasses
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from .engine import (
    StudioMix, MixClosed, ModelEvidence, ProviderEvidence, QuotaEvidence,
    ToolEvidence, Job, DIVISIONS, DIVISION_WEIGHTS, SECRET_NAME, allocations,
)

NOW=1_800_000_000
CAPS=frozenset({
    'creative_text', 'structured_scene', 'reasoning', 'blender_python', 'spatial_3d',
    'material_design', 'cinematography', 'animation_logic', 'sound_planning',
    'render_tuning', 'quality_evaluation', 'diagnostics'
})
TOOLS=frozenset({'code_execution','structured_outputs','function_calling'})

class MixTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=str(Path(self.tmp.name)/'studio_mix.db')
        self.prov=ProviderEvidence(
            project_id='existing-studio-provider-project',project_number='123456789',
            credential_secret_name=SECRET_NAME,key_project_verified=True,
            studio_dedicated_verified=True,tier='FREE',
            project_requests_remaining=1000,project_tokens_remaining=1000000,
            spend_limit_microusd=0,spend_to_date_microusd=0,
            spend_evidence_verified=False,
            spend_window_start_unix=NOW-86400,
            spend_window_end_unix=NOW+30*86400,
            observed_unix=NOW-5,expires_unix=NOW+25)
        self.models=[
            ModelEvidence(self.prov.project_id,'gemini-3.5-flash-lite',CAPS,TOOLS,7,True,True,True,True,True,NOW-5,NOW+25),
            ModelEvidence(self.prov.project_id,'gemini-3.8-flash',CAPS,TOOLS,9,True,True,True,True,True,NOW-5,NOW+25),
        ]
        self.quotas={m.model:QuotaEvidence(self.prov.project_id,m.model,10,100,100000,NOW-5,NOW+25) for m in self.models}
        self.evidences={}
        self.engine=self._engine()
        self.demand={d:5 for d in DIVISION_WEIGHTS}
    def _engine(self):
        return StudioMix(self.path,project_id=self.prov.project_id,
                         project_number=self.prov.project_number,
                         read_models=lambda:self.models,
                         read_provider=lambda:self.prov,
                         read_quota=lambda m:self.quotas[m],
                         read_tool=lambda m,t:self.evidences.get((m,t),ToolEvidence(self.prov.project_id,t,m,True,True,99,NOW-5,NOW+25)),
                         now=lambda:NOW)
    def job(self,division='blender_code_generation',key='idem-1',tools=frozenset(),extra=frozenset()):
        return Job(division,key,300,300,tools,extra)
    def assertClosed(self,job=None, reason=None):
        with self.assertRaises(MixClosed) as x:
            self.engine.route_offline(job or self.job(),demand=self.demand)
        if reason:
            self.assertEqual(str(x.exception),reason)
    def test_divisions_exactly_13(self):
        self.assertEqual(len(DIVISIONS),13)
        self.assertEqual(set(DIVISION_WEIGHTS),DIVISIONS)
    def test_dynamic_allocation_never_exceeds_demand_or_provider(self):
        d={v:2 for v in DIVISIONS}
        for cap in (0,1,7,13,25,200):
            a=allocations(d,cap)
            self.assertEqual(sum(a.values()),min(cap,26))
            self.assertTrue(all(0<=a[x]<=d[x] for x in d))
    def test_all_divisions_route_when_independently_supported(self):
        speech=dataclasses.replace(self.models[0],model='gemini-3.8-flash-tts',capabilities=frozenset({'speech_generation'}),tools=frozenset(),quality=10)
        self.models.append(speech)
        self.quotas[speech.model]=dataclasses.replace(self.quotas['gemini-3.5-flash-lite'],model=speech.model)
        for idx,division in enumerate(DIVISION_WEIGHTS):
            result=self.engine.route_offline(self.job(division,'key-'+str(idx)),demand=self.demand)
            self.assertEqual(result['division'],division)
            self.assertIn(result['model'], ('gemini-3.8-flash-tts',) if division=='voice_narration' else ('gemini-3.8-flash','gemini-3.5-flash-lite'))
            self.assertEqual(result['state'],'UNRECONCILED_NO_DISPATCH')
    def test_dynamic_better_model_falls_back_to_verified_other(self):
        self.quotas['gemini-3.8-flash']=dataclasses.replace(self.quotas['gemini-3.8-flash'],remaining_rpm=0)
        self.assertEqual(self.engine.route_offline(self.job(),demand=self.demand)['model'],'gemini-3.5-flash-lite')
    def test_adds_new_free_verified_model_without_code_change(self):
        new=dataclasses.replace(self.models[0],model='gemini-new-free-model',quality=15)
        self.models.append(new)
        self.quotas[new.model]=dataclasses.replace(self.quotas['gemini-3.5-flash-lite'],model=new.model)
        self.assertEqual(self.engine.route_offline(self.job(),demand=self.demand)['model'],'gemini-new-free-model')
    def test_unpriced_model_not_routed(self):
        self.models=[dataclasses.replace(m,free_output=False) for m in self.models]
        self.assertClosed(reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
        self.models=[dataclasses.replace(m,publicly_priced=False) for m in self.models]
        self.assertClosed(reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
    def test_no_unproved_studio_provider_project(self):
        for attribute,value in [('project_id','wrong'),('project_number','987654321'),
               ('credential_secret_name','GEMINI_API_KEY'),('key_project_verified',False),
               ('studio_dedicated_verified',False),('tier','UNKNOWN'),
               ('expires_unix',NOW-1)]:
            orig=self.prov
            self.prov=dataclasses.replace(orig,**{attribute:value})
            self.assertClosed(reason='MIX_STUDIO_PROVIDER_EVIDENCE_INVALID')
            self.prov=orig
    def test_studio_project_quota_no_axiom_reservation(self):
        # Owner clarification: no AXIOM workload uses this provider project.
        self.prov=dataclasses.replace(self.prov,project_requests_remaining=0)
        self.assertClosed(reason='MIX_STUDIO_PROJECT_CAPACITY_EXHAUSTED')
        self.prov=dataclasses.replace(self.prov,project_requests_remaining=15,
                                      project_tokens_remaining=599)
        self.assertClosed(reason='MIX_STUDIO_PROJECT_CAPACITY_EXHAUSTED')
        self.prov=dataclasses.replace(self.prov,project_tokens_remaining=600)
        result=self.engine.route_offline(self.job(),demand=self.demand)
        self.assertEqual(result['cost_held_microusd'],0)
    def test_unknown_quota_and_stale_model_deny(self):
        self.quotas={}
        self.assertClosed(reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
        self.models=[dataclasses.replace(m,expires_unix=NOW) for m in self.models]
        self.assertClosed(reason='MIX_CATALOG_UNVERIFIED')
    def test_tool_unsupported_or_nonzero_cost_denies(self):
        tools=frozenset({'code_execution'})
        self.models=[dataclasses.replace(m,tools=frozenset()) for m in self.models]
        self.assertClosed(self.job(tools=tools),reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
        self.models=[dataclasses.replace(m,tools=TOOLS) for m in self.models]
        self.evidences={ (m.model,'code_execution'):ToolEvidence(self.prov.project_id,'code_execution',m.model,True,False,3,NOW-5,NOW+25) for m in self.models}
        self.assertClosed(self.job(tools=tools),reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
    def test_audio_music_not_silently_substituted(self):
        self.assertClosed(self.job('voice_narration'),reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
        self.assertClosed(self.job('music_sound_design',extra=frozenset({'music_generation'})),reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
        # Sound planning and score instructions are text tasks, not generated music.
        self.assertEqual(self.engine.route_offline(self.job('music_sound_design'),demand=self.demand)['division'],'music_sound_design')
    def test_stale_quota_no_fallback_to_paid(self):
        self.quotas={m.model:dataclasses.replace(self.quotas[m.model],expires_unix=NOW-1) for m in self.models}
        self.assertClosed(reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
    def test_unknown_division_and_tools(self):
        self.assertClosed(self.job('axiom'),reason='MIX_STUDIO_JOB_INVALID')
        self.assertClosed(self.job(tools=frozenset({'computer_use'})),reason='MIX_UNRECOGNIZED_CAPABILITY_OR_TOOL')
    def test_idempotency_not_double_reserve(self):
        a=self.engine.route_offline(self.job(),demand=self.demand)
        b=self.engine.route_offline(self.job(),demand=self.demand)
        self.assertFalse(a['replayed']);self.assertTrue(b['replayed'])
        with self.assertRaisesRegex(MixClosed,'MIX_IDEMPOTENCY_CONFLICT'):
            self.engine.route_offline(self.job('advanced_reasoning'),demand=self.demand)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('select count(*) from mix_reservations').fetchone()[0],1)
    def test_local_capacity_reservations_block(self):
        self.demand={d:0 for d in DIVISIONS};self.demand['blender_code_generation']=1
        self.engine.route_offline(self.job(),demand=self.demand)
        self.assertClosed(self.job(key='idem-2'),reason='MIX_LOCAL_CAPACITY_HOLD_EXHAUSTED')
    def test_concurrency_idem_exactly_once(self):
        results=[]
        lock=threading.Lock()
        def work():
            try: out=self.engine.route_offline(self.job(),demand=self.demand)
            except Exception as exc: out=type(exc).__name__
            with lock:results.append(out)
        threads=[threading.Thread(target=work) for _ in range(12)]
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertEqual(len(results),12)
        self.assertTrue(all(type(x) is dict for x in results))
        self.assertEqual(sum(not r['replayed'] for r in results),1)
    def test_tool_quota_is_held_across_models(self):
        self.evidences={(m.model,'code_execution'):ToolEvidence(self.prov.project_id,'code_execution',m.model,True,True,1,NOW-5,NOW+25) for m in self.models}
        self.engine.route_offline(self.job(key='t-1',tools=frozenset({'code_execution'})),demand=self.demand)
        self.assertClosed(self.job(key='t-2',tools=frozenset({'code_execution'})),
                          reason='MIX_MODEL_WINDOW_HOLD_EXHAUSTED')
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('select count(*) from mix_tool_holds').fetchone()[0],1)

    def test_paid_tier_requires_specific_zero_price_proof(self):
        self.prov=dataclasses.replace(self.prov,tier='PAID')
        self.assertClosed(reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
        self.models=[dataclasses.replace(m,pricing_verified=True,
                                         input_price_microusd_per_million=0,
                                         output_price_microusd_per_million=0)
                     for m in self.models]
        result=self.engine.route_offline(self.job(),demand=self.demand)
        self.assertEqual(result['cost_held_microusd'],0)

    def test_unpriced_paid_model_does_not_auto_route(self):
        self.prov=dataclasses.replace(self.prov,tier='PAID',spend_limit_microusd=1000,
                                      spend_evidence_verified=True)
        self.models=[dataclasses.replace(m,free_input=False,free_output=False,
                                          free_tier_supported=False) for m in self.models]
        self.assertClosed(reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')

    def _enable_paid(self, budget=1000,spent=0):
        self.prov=dataclasses.replace(self.prov,tier='PAID',
                                      spend_limit_microusd=budget,
                                      spend_to_date_microusd=spent,
                                      spend_evidence_verified=True)
        self.models=[dataclasses.replace(m,free_input=False,free_output=False,
                                          free_tier_supported=False,
                                          pricing_verified=True,
                                          input_price_microusd_per_million=250000,
                                          output_price_microusd_per_million=750000)
                     for m in self.models]

    def test_paid_requires_owner_approved_budget_and_verified_spend(self):
        self._enable_paid(budget=0)
        self.assertClosed(reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
        self._enable_paid(budget=1000)
        self.prov=dataclasses.replace(self.prov,spend_evidence_verified=False)
        self.assertClosed(reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
        self.prov=dataclasses.replace(self.prov,spend_evidence_verified=True,
                                      spend_to_date_microusd=1001)
        self.assertClosed(reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')

    def test_paid_route_holds_worst_case_estimated_usd_micros(self):
        self._enable_paid(budget=1000)
        a=self.engine.route_offline(self.job(key='paid-1'),demand=self.demand)
        self.assertEqual(a['cost_held_microusd'],300)
        self.assertEqual(a['state'],'UNRECONCILED_NO_DISPATCH')
        self.assertEqual(self.engine.route_offline(self.job(key='paid-1'),demand=self.demand),
                         dict(a,replayed=True))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('select cost_held_microusd from mix_reservations').fetchone()[0],300)

    def test_billing_budget_prevents_excess_and_prefers_free_fallback(self):
        self._enable_paid(budget=299)
        free=dataclasses.replace(self.models[0],model='gemini-verified-free-fallback',
                                quality=3,free_input=True,free_output=True,
                                free_tier_supported=True,pricing_verified=True,
                                input_price_microusd_per_million=0,
                                output_price_microusd_per_million=0)
        self.models.append(free)
        self.quotas[free.model]=dataclasses.replace(self.quotas['gemini-3.5-flash-lite'],model=free.model)
        self.assertEqual(self.engine.route_offline(self.job(),demand=self.demand)['model'],
                         'gemini-verified-free-fallback')

    def test_paid_ledger_reservations_not_overcommitted(self):
        self._enable_paid(budget=500)
        self.engine.route_offline(self.job(key='paid-one'),demand=self.demand)
        self.assertClosed(self.job(key='paid-two'),reason='MIX_MODEL_WINDOW_HOLD_EXHAUSTED')

    def test_project_free_tier_never_enables_paid_model(self):
        self._enable_paid(budget=1000)
        self.prov=dataclasses.replace(self.prov,tier='FREE')
        self.assertClosed(reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')

    def test_paid_tool_needs_price_and_spend_evidence(self):
        self._enable_paid(budget=1000)
        self.evidences={(m.model,'code_execution'):
                        ToolEvidence(self.prov.project_id,'code_execution',m.model,
                                     False,False,99,NOW-5,NOW+25,False,None)
                        for m in self.models}
        self.assertClosed(self.job(tools=frozenset({'code_execution'})),
                          reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
        self.evidences={(m.model,'code_execution'):
                        ToolEvidence(self.prov.project_id,'code_execution',m.model,
                                     False,False,99,NOW-5,NOW+25,True,100)
                        for m in self.models}
        self.assertEqual(self.engine.route_offline(self.job(tools=frozenset({'code_execution'})),
                                                  demand=self.demand)['cost_held_microusd'],400)

    def test_paid_price_invalid_or_billing_window_expired(self):
        self._enable_paid(budget=1000)
        self.models=[dataclasses.replace(m,input_price_microusd_per_million=True) for m in self.models]
        self.assertClosed(reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
        self._enable_paid(budget=1000)
        self.prov=dataclasses.replace(self.prov,spend_window_end_unix=NOW)
        self.assertClosed(reason='MIX_STUDIO_PROVIDER_EVIDENCE_INVALID')

    def test_model_daily_quota_holds_even_when_minute_resets(self):
        self.quotas={m.model:dataclasses.replace(self.quotas[m.model],remaining_rpd=1) for m in self.models}
        self.engine.route_offline(self.job(key='q-1'),demand=self.demand)
        self.engine.route_offline(self.job(key='q-2'),demand=self.demand)
        self.assertClosed(self.job(key='q-3'),reason='MIX_MODEL_WINDOW_HOLD_EXHAUSTED')

    def test_missing_tool_evidence_fails_closed(self):
        self.engine.read_tool=lambda m,t:None
        self.assertClosed(self.job(tools=frozenset({'code_execution'})),
                          reason='MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')

    def test_no_dispatch_or_other_product_dependencies(self):
        self.assertFalse(hasattr(self.engine,'dispatch'))
        self.assertFalse(hasattr(self.engine,'execute'))
        self.assertFalse(hasattr(self.engine,'arm'))
    def test_true_type_checks_block_bools(self):
        self.prov=dataclasses.replace(self.prov,project_requests_remaining=True)
        self.assertClosed(reason='MIX_STUDIO_PROVIDER_EVIDENCE_INVALID')
        self.prov=dataclasses.replace(self.prov,project_requests_remaining=500)
        self.assertClosed(Job('advanced_reasoning','key-1',True,100),reason='MIX_STUDIO_JOB_INVALID')

if __name__=='__main__':unittest.main()
