"""Offline qualification of the zero-payable veto at direct planner admission.

Fake verifier objects never authorize provider use. No network, secret or model call.
"""
import dataclasses
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from .engine import (DIVISION_WEIGHTS, SECRET_NAME, Job, MixClosed, ModelEvidence, ProviderEvidence, QuotaEvidence,
                     StudioMix, ToolEvidence)
from .free_only import FreeOnlyStudioMix
from .registry import StudioVerifiedCandidateRegistry
from .test_engine import CAPS, NOW, TOOLS

SNAPSHOT = Path(__file__).with_name('registry_snapshot_20261204.json')


class FreeOnlyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / 'studio_mix.db')
        self.prov = ProviderEvidence(
            project_id='existing-studio-provider-project', project_number='123456789',
            credential_secret_name=SECRET_NAME, key_project_verified=True, studio_dedicated_verified=True, tier='FREE',
            project_requests_remaining=1000, project_tokens_remaining=1000000, spend_limit_microusd=0,
            spend_to_date_microusd=0, spend_evidence_verified=False, spend_window_start_unix=NOW - 86400,
            spend_window_end_unix=NOW + 30 * 86400, observed_unix=NOW - 5, expires_unix=NOW + 25)
        self.models = [
            ModelEvidence(self.prov.project_id, 'gemini-3.5-flash-lite', CAPS, TOOLS, 7, True, True, True, True, True, NOW - 5, NOW + 25),
            ModelEvidence(self.prov.project_id, 'gemini-3.8-flash', CAPS, TOOLS, 9, True, True, True, True, True, NOW - 5, NOW + 25)]
        self.quotas = {m.model: QuotaEvidence(self.prov.project_id, m.model, 10, 100, 100000, NOW - 5, NOW + 25) for m in self.models}
        self.tools = {}
        self.stopped = False
        self.provider_reads = 0
        self.registry = StudioVerifiedCandidateRegistry(SNAPSHOT)
        self.engine = self.make()
        self.demand = {d: 5 for d in DIVISION_WEIGHTS}

    def trusted(self):
        def read_provider():
            self.provider_reads += 1
            return self.prov
        return dict(project_id=self.prov.project_id, project_number=self.prov.project_number,
                    read_models=lambda: self.models, read_provider=read_provider,
                    read_quota=lambda m: self.quotas[m],
                    read_tool=lambda m, t: self.tools.get((m, t), ToolEvidence(self.prov.project_id, t, m, True, True, 99, NOW - 5, NOW + 25)),
                    now=lambda: NOW)

    def make(self, cls=FreeOnlyStudioMix, **extra):
        if cls is FreeOnlyStudioMix:
            extra = {'registry': self.registry, 'emergency_stopped': lambda: self.stopped, **extra}
        return cls(self.path, **extra, **self.trusted())

    def job(self, key='free-1', division='scene_planning', tools=frozenset(), tokens=300):
        return Job(division, key, tokens, tokens, tools, frozenset())

    def closed(self, reason, job=None, engine=None):
        with self.assertRaises(MixClosed) as caught:
            (engine or self.engine).route_offline(job or self.job(), demand=self.demand)
        self.assertEqual(str(caught.exception), reason)

    def holds(self):
        with sqlite3.connect(self.path) as db:
            try:
                return db.execute('SELECT idem,model,cost_held_microusd FROM mix_reservations ORDER BY idem').fetchall()
            except sqlite3.OperationalError:
                return []

    def test_free_route_is_zero_cost_non_executable_and_replayable(self):
        first = self.engine.route_offline(self.job(), demand=self.demand)
        self.assertEqual((first['model'], first['cost_held_microusd'], first['state'], first['replayed']),
                         ('gemini-3.8-flash', 0, 'UNRECONCILED_NO_DISPATCH', False))
        self.assertFalse(first['dispatch_authorized'])
        again = self.engine.route_offline(self.job(), demand=self.demand)
        self.assertEqual(again, dict(first, replayed=True))
        self.assertEqual(self.holds(), [('free-1', 'gemini-3.8-flash', 0)])
        self.assertTrue(self.engine.zero_payable_veto)
        self.assertFalse(hasattr(self.engine, 'dispatch'))

    def test_paid_tier_is_refused_even_with_verified_zero_prices_and_writes_nothing(self):
        self.prov = dataclasses.replace(self.prov, tier='PAID')
        self.models = [dataclasses.replace(m, pricing_verified=True, input_price_microusd_per_million=0,
                                           output_price_microusd_per_million=0) for m in self.models]
        # The paid-capable base design would accept this at zero cost; the free-only planner does not.
        self.assertEqual(self.make(StudioMix).route_offline(self.job(key='base-probe'), demand=self.demand)['cost_held_microusd'], 0)
        self.closed('MIX_ZERO_PAYABLE_FREE_TIER_REQUIRED')
        self.assertEqual([row[0] for row in self.holds()], ['base-probe'])

    def test_any_payable_budget_or_spend_is_refused(self):
        for change in (dict(spend_limit_microusd=1), dict(spend_to_date_microusd=1), dict(spend_limit_microusd=True),
                       dict(tier='PAID', spend_limit_microusd=1000, spend_evidence_verified=True)):
            with self.subTest(change=change):
                self.prov = dataclasses.replace(self.prov, **change)
                with self.assertRaises(MixClosed):
                    self.engine.route_offline(self.job(key='x'), demand=self.demand)
                self.assertEqual(self.holds(), [])
                self.setUp()

    def test_paid_plan_that_the_base_design_records_is_impossible_here(self):
        self.prov = dataclasses.replace(self.prov, tier='PAID', spend_limit_microusd=1000, spend_evidence_verified=True)
        self.models = [dataclasses.replace(m, free_input=False, free_output=False, free_tier_supported=False,
                                           pricing_verified=True, input_price_microusd_per_million=250000,
                                           output_price_microusd_per_million=750000) for m in self.models]
        paid = self.make(StudioMix).route_offline(self.job(key='legacy-paid'), demand=self.demand)
        self.assertEqual(paid['cost_held_microusd'], 300)          # the earlier design: documented, not authorized
        self.closed('MIX_ZERO_PAYABLE_FREE_TIER_REQUIRED', self.job(key='new'))
        # Back on a free project, replaying the legacy paid key is quarantined, never returned.
        self.setUp_free_same_database()
        self.closed('MIX_ZERO_PAYABLE_LEGACY_HOLD_QUARANTINED', self.job(key='legacy-paid'))
        self.assertEqual(self.engine.route_offline(self.job(key='fresh'), demand=self.demand)['cost_held_microusd'], 0)

    def setUp_free_same_database(self):
        path = self.path
        tmp = self.tmp
        self.setUp()
        self.tmp.cleanup()
        self.tmp, self.path = tmp, path
        self.engine = self.make()

    def test_veto_uses_the_same_evidence_object_as_the_route(self):
        """A provider that flips to PAID between two reads cannot slip through: there is one read."""
        flips = [dataclasses.replace(self.prov, tier='PAID', spend_limit_microusd=1000, spend_evidence_verified=True)]
        original = self.prov

        def flipping():
            self.provider_reads += 1
            return original if self.provider_reads == 1 else flips[0]

        trusted = self.trusted()
        trusted['read_provider'] = flipping
        engine = FreeOnlyStudioMix(self.path, registry=self.registry, emergency_stopped=lambda: False, **trusted)
        self.provider_reads = 0
        result = engine.route_offline(self.job(key='one-read'), demand=self.demand)
        self.assertEqual(self.provider_reads, 1)
        self.assertEqual(result['cost_held_microusd'], 0)
        self.provider_reads = 1   # the next call reads the PAID evidence first and must close
        with self.assertRaises(MixClosed):
            engine.route_offline(self.job(key='second'), demand=self.demand)

    def test_only_registry_pinned_free_models_route_and_quota_is_clamped(self):
        unknown = dataclasses.replace(self.models[1], model='gemini-9-imaginary', quality=99)
        self.models = [unknown]
        self.quotas[unknown.model] = QuotaEvidence(self.prov.project_id, unknown.model, 10, 100, 100000, NOW - 5, NOW + 25)
        self.closed('MIX_NO_ZERO_PAYABLE_ROUTE')
        self.setUp()
        # gemini-3.8-flash is pinned at 5 requests/minute and 20/day; verifier evidence claims far more.
        self.models = [self.models[1]]
        self.quotas['gemini-3.8-flash'] = QuotaEvidence(self.prov.project_id, 'gemini-3.8-flash', 500, 5000, 10 ** 9, NOW - 5, NOW + 25)
        self.demand = {d: 50 for d in DIVISION_WEIGHTS}
        for i in range(5):
            self.engine.route_offline(self.job(key='q%d' % i), demand=self.demand)
        self.closed('MIX_MODEL_WINDOW_HOLD_EXHAUSTED', self.job(key='q5'))
        # The unclamped base design would have admitted the sixth request on the same evidence.
        self.assertFalse(self.make(StudioMix).route_offline(self.job(key='q5'), demand=self.demand)['replayed'])
        # Token ceiling above the pinned 250k tokens/minute is refused outright.
        self.setUp()
        self.quotas = {m.model: QuotaEvidence(self.prov.project_id, m.model, 10, 100, 10 ** 9, NOW - 5, NOW + 25) for m in self.models}
        self.closed('MIX_NO_ZERO_PAYABLE_ROUTE', self.job(key='big', tokens=200000))

    def test_non_free_model_or_tool_is_never_substituted(self):
        self.models = [dataclasses.replace(m, free_output=False) for m in self.models]
        self.closed('MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
        self.setUp()
        self.tools = {(m.model, 'code_execution'): ToolEvidence(self.prov.project_id, 'code_execution', m.model, True, False, 9, NOW - 5, NOW + 25,
                                                               price_verified=True, price_microusd_per_call=100) for m in self.models}
        self.closed('MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE', self.job(tools=frozenset({'code_execution'})))
        self.assertEqual(self.holds(), [])

    def test_emergency_stop_reader_is_mandatory_and_fails_closed(self):
        for state in (True, None, 0, 'no'):
            self.stopped = state
            self.closed('MIX_EMERGENCY_STOP')
        engine = self.make(emergency_stopped=lambda: (_ for _ in ()).throw(RuntimeError('boom')))
        self.closed('MIX_STOP_STATE_UNAVAILABLE', engine=engine)
        self.assertEqual(self.holds(), [])
        for bad in (dict(registry=None), dict(registry=object()), dict(emergency_stopped=None), dict(emergency_stopped=False)):
            with self.subTest(bad=list(bad)), self.assertRaises(MixClosed):
                self.make(**bad)

    def test_stale_or_missing_evidence_closes_without_fallback(self):
        self.prov = dataclasses.replace(self.prov, observed_unix=NOW - 600, expires_unix=NOW - 540)
        self.closed('MIX_STUDIO_PROVIDER_EVIDENCE_INVALID')
        self.setUp()
        self.quotas = {}
        self.closed('MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
        self.assertEqual(self.holds(), [])

    def test_concurrent_identical_requests_reserve_once(self):
        results = []
        errors = []

        def run():
            try:
                results.append(self.make().route_offline(self.job(key='race'), demand=self.demand))
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(exc)

        threads = [threading.Thread(target=run) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        self.assertEqual(sum(1 for r in results if not r['replayed']), 1)
        self.assertEqual(self.holds(), [('race', 'gemini-3.8-flash', 0)])

    def test_existing_v1_gate_connector_accepts_the_free_only_planner(self):
        from musitu_studio.gates56.ledger import StudioG56Ledger
        from musitu_studio.gates56.mix_connector import StudioMixGate56Connector
        ledger = StudioG56Ledger(Path(self.tmp.name) / 'g56.sqlite')
        connector = StudioMixGate56Connector(Path(self.tmp.name) / 'bind.sqlite', mix=self.engine, ledger=ledger,
                                             authorize=lambda *a: False)
        self.assertIs(connector.mix, self.engine)
        self.assertEqual(connector._require_zero_payable_free_tier(), self.prov)


if __name__ == '__main__':
    unittest.main()
