"""Red-team qualification of ``FreeOnlyStudioMix``: zero payable spend and quota atomicity.

Offline only: fake verifier objects, temporary SQLite files, no network, no secret, no model call.
Seeded randomness only. Tests in ``KnownDefects`` FAIL ON PURPOSE: each documents a property that
the current code does not hold (see the docstring of each).
"""
import dataclasses
import math
import os
import random
import re
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from .engine import (DIVISION_WEIGHTS, SECRET_NAME, Job, MixClosed, ModelEvidence, ProviderEvidence, QuotaEvidence,
                     StudioMix, ToolEvidence)
from .free_only import FreeOnlyStudioMix
from .registry import PINNED_SHA256, StudioVerifiedCandidateRegistry
from .test_engine import CAPS, NOW, TOOLS

SNAPSHOT = Path(__file__).with_name('registry_snapshot_20261204.json')
FREE_MODEL = 'gemini-3.8-flash'          # pinned: 5 requests/minute, 20/day, 250000 tokens/minute
OTHER_MODEL = 'gemini-3.6-flash'         # pinned with the same ceilings
BAD_VALUES = [None, True, False, -1, 0, -0.0, 0.5, 1, 2 ** 63, 10 ** 30, float('nan'), float('inf'), '', '0',
              'PAID', 'FREE', b'0', [], frozenset(), 'models/gemini-3.8-flash']


class Fixture(unittest.TestCase):
    """Shared construction; defines no tests of its own."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / 'studio_mix.db')
        self.prov = ProviderEvidence(
            project_id='existing-studio-provider-project', project_number='123456789', credential_secret_name=SECRET_NAME,
            key_project_verified=True, studio_dedicated_verified=True, tier='FREE', project_requests_remaining=1000,
            project_tokens_remaining=1000000, spend_limit_microusd=0, spend_to_date_microusd=0,
            spend_evidence_verified=False, spend_window_start_unix=NOW - 86400, spend_window_end_unix=NOW + 30 * 86400,
            observed_unix=NOW - 5, expires_unix=NOW + 25)
        self.models = [ModelEvidence(self.prov.project_id, m, CAPS, TOOLS, q, True, True, True, True, True, NOW - 5, NOW + 25)
                       for m, q in (('gemini-3.5-flash-lite', 7), (FREE_MODEL, 9))]
        self.quotas = {m.model: self.quota(m.model) for m in self.models}
        self.tools = {}
        self.stopped = False
        self.registry = StudioVerifiedCandidateRegistry(SNAPSHOT)
        self.demand = {d: 5 for d in DIVISION_WEIGHTS}
        self.engine = self.make()

    def quota(self, model, rpm=10, rpd=100, tpm=100000):
        return QuotaEvidence(self.prov.project_id, model, rpm, rpd, tpm, NOW - 5, NOW + 25)

    def trusted(self):
        return dict(project_id=self.prov.project_id, project_number=self.prov.project_number,
                    read_models=lambda: self.models, read_provider=lambda: self.prov,
                    read_quota=lambda m: self.quotas[m],
                    read_tool=lambda m, t: self.tools.get((m, t), ToolEvidence(self.prov.project_id, t, m, True, True, 99, NOW - 5, NOW + 25)),
                    now=lambda: NOW)

    def make(self, cls=FreeOnlyStudioMix, path=None, **extra):
        if issubclass(cls, FreeOnlyStudioMix):
            extra = {'registry': self.registry, 'emergency_stopped': lambda: self.stopped, **extra}
        return cls(path or self.path, **extra, **self.trusted())

    def job(self, key='adv-1', division='scene_planning', tokens=300, tools=frozenset(), extra=frozenset()):
        return Job(division, key, tokens, tokens, tools, extra)

    def only(self, *models):
        """Restrict the evidence to the named (already present or pinned) models."""
        pool = {m.model: m for m in self.models}
        self.models = [pool.get(m) or dataclasses.replace(self.models[0], model=m) for m in models]
        self.quotas = {m.model: self.quota(m.model) for m in self.models}

    def closed(self, reason, job=None, engine=None, demand=None):
        with self.assertRaises(MixClosed) as caught:
            (engine or self.engine).route_offline(job or self.job(), demand=demand or self.demand)
        if reason:
            self.assertEqual(str(caught.exception), reason)

    def rows(self, path=None):
        try:
            with sqlite3.connect(path or self.path) as db:
                return db.execute('SELECT idem,model,tokens_held,cost_held_microusd,state FROM mix_reservations ORDER BY idem').fetchall()
        except sqlite3.OperationalError:
            return []


class ZeroPayableSpend(Fixture):
    def test_control_base_planner_would_route_paid_so_the_free_only_refusals_mean_something(self):
        self.prov = dataclasses.replace(self.prov, tier='PAID', spend_limit_microusd=10 ** 7, spend_evidence_verified=True)
        self.models = [dataclasses.replace(m, free_input=False, free_output=False, free_tier_supported=False,
                                           pricing_verified=True, input_price_microusd_per_million=1000000,
                                           output_price_microusd_per_million=1000000) for m in self.models]
        paid = self.make(StudioMix, path=str(Path(self.tmp.name) / 'base.db')).route_offline(self.job(), demand=self.demand)
        self.assertGreater(paid['cost_held_microusd'], 0)                 # the unrestricted design does admit a payable hold
        self.closed('MIX_ZERO_PAYABLE_FREE_TIER_REQUIRED')                # FreeOnly refuses the same evidence
        self.assertEqual(self.rows(), [])

    def test_paid_tier_with_zero_prices_and_zero_spend_fields_is_still_refused(self):
        self.prov = dataclasses.replace(self.prov, tier='PAID')
        self.models = [dataclasses.replace(m, pricing_verified=True, input_price_microusd_per_million=0,
                                           output_price_microusd_per_million=0) for m in self.models]
        self.closed('MIX_ZERO_PAYABLE_FREE_TIER_REQUIRED')
        self.assertEqual(self.rows(), [])

    def test_tier_spelling_variants_never_count_as_free(self):
        for tier in ('free', 'Free', 'FREE ', ' FREE', 'FREE\n', 'FREE\x00', '', None, 0, True, b'FREE', 'PAID', 'FRÉE'):
            with self.subTest(tier=tier):
                self.prov = dataclasses.replace(self.prov, tier=tier)
                self.closed(None)
        self.assertEqual(self.rows(), [])

    def test_spend_fields_must_be_exact_integer_zero(self):
        for field in ('spend_limit_microusd', 'spend_to_date_microusd'):
            for value in (1, -1, True, 0.0, -0.0, 1e-9, '0', '', None, 10 ** 30, 2 ** 63, 2 ** 63 - 1, float('nan'), float('inf'), b'0'):
                with self.subTest(field=field, value=repr(value)):
                    self.prov = dataclasses.replace(self.prov, **{field: value})
                    self.closed(None, job=self.job(key='spend-case'))
        self.assertEqual(self.rows(), [])
        # Control: integer negative zero is plain zero and is the only admissible spelling.
        self.prov = dataclasses.replace(self.prov, spend_limit_microusd=-0, spend_to_date_microusd=-0)
        self.assertEqual(self.engine.route_offline(self.job(key='zero-ok'), demand=self.demand)['cost_held_microusd'], 0)

    def test_paid_signalling_evidence_on_a_free_provider_is_refused(self):
        self.prov = dataclasses.replace(self.prov, spend_evidence_verified=True)   # no effect on cost, still free
        self.assertEqual(self.engine.route_offline(self.job(key='verified-flag'), demand=self.demand)['cost_held_microusd'], 0)
        self.prov = dataclasses.replace(self.prov, spend_limit_microusd=1)
        self.closed('MIX_ZERO_PAYABLE_FREE_TIER_REQUIRED', job=self.job(key='limit-one'))

    def test_every_free_flag_is_required_per_model(self):
        for flag in ('free_input', 'free_output', 'free_tier_supported', 'provider_listed', 'publicly_priced'):
            with self.subTest(flag=flag):
                self.setUp()
                self.models = [dataclasses.replace(m, **{flag: False}) for m in self.models]
                self.closed('MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
                self.assertEqual(self.rows(), [])
        for flag in ('free_input', 'free_output', 'free_tier_supported'):
            with self.subTest(truthy_not_true=flag):
                self.setUp()
                self.models = [dataclasses.replace(m, **{flag: 1}) for m in self.models]
                self.closed(None)            # 1 is not True; the planner must not admit it
                self.assertEqual(self.rows(), [])

    def test_only_registry_pinned_generative_models_route(self):
        for name in ('gemini-embedding-2', 'gemini-decision-1', 'gemini-9-imaginary', 'gemini-3.8-flash-', 'gemini-3.8-flash2',
                     'gemini-3.8-FLASH'):
            with self.subTest(model=name):
                self.setUp()
                self.models = [dataclasses.replace(self.models[1], model=name)]
                self.quotas = {name: self.quota(name)}
                self.closed(None)
                self.assertEqual(self.rows(), [])

    def test_paid_fallback_is_never_taken_when_the_free_route_is_exhausted(self):
        self.only(FREE_MODEL)
        self.quotas[FREE_MODEL] = self.quota(FREE_MODEL, rpm=1, rpd=1)
        self.assertEqual(self.engine.route_offline(self.job(key='first'), demand=self.demand)['cost_held_microusd'], 0)
        # a priced, non-free candidate is now the only way to serve more demand
        paid = dataclasses.replace(self.models[0], model=OTHER_MODEL, free_input=False, free_output=False,
                                   free_tier_supported=False, pricing_verified=True,
                                   input_price_microusd_per_million=1000000, output_price_microusd_per_million=1000000)
        self.models.append(paid)
        self.quotas[OTHER_MODEL] = self.quota(OTHER_MODEL)
        for i in range(5):
            self.closed(None, job=self.job(key='second-%d' % i))
        self.assertEqual([r[3] for r in self.rows()], [0])
        self.assertEqual([r[1] for r in self.rows()], [FREE_MODEL])

    def test_quota_boundaries_are_clamped_to_the_pinned_free_ceiling(self):
        self.only(FREE_MODEL)
        self.quotas[FREE_MODEL] = QuotaEvidence(self.prov.project_id, FREE_MODEL, 10 ** 9, 10 ** 9, 10 ** 12, NOW - 5, NOW + 25)
        for i in range(5):
            self.engine.route_offline(self.job(key='b%d' % i), demand={d: 50 for d in DIVISION_WEIGHTS})
        self.closed('MIX_MODEL_WINDOW_HOLD_EXHAUSTED', job=self.job(key='b5'), demand={d: 50 for d in DIVISION_WEIGHTS})
        self.assertEqual(len(self.rows()), 5)
        # token ceiling: exactly the pinned 250000 tokens/minute is admitted, one more is not
        self.setUp()
        self.only(FREE_MODEL)
        self.quotas[FREE_MODEL] = QuotaEvidence(self.prov.project_id, FREE_MODEL, 100, 100, 10 ** 12, NOW - 5, NOW + 25)
        self.assertEqual(self.engine.route_offline(Job('scene_planning', 'edge', 125000, 125000), demand=self.demand)['tokens_held'], 250000)
        self.closed(None, job=Job('scene_planning', 'edge-over', 125000, 125001))
        self.assertEqual(len(self.rows()), 1)

    def test_malformed_quota_numbers_never_admit(self):
        for field in ('remaining_rpm', 'remaining_rpd', 'remaining_tpm'):
            for value in (True, False, -1, -0.0, 0, 0.5, 5.0, '5', None, float('nan'), float('inf'), b'5', 2 ** 63 * -1):
                with self.subTest(field=field, value=repr(value)):
                    self.setUp()
                    self.quotas = {m.model: dataclasses.replace(self.quotas[m.model], **{field: value}) for m in self.models}
                    self.closed(None)
                    self.assertEqual(self.rows(), [])

    def test_malformed_jobs_are_refused_before_any_write(self):
        bad_tokens = [True, False, 0, -1, 0.0, -0.0, 1.5, '300', None, 10 ** 30, float('inf'), float('nan')]
        for value in bad_tokens:
            for field in ('input_tokens_ceiling', 'output_tokens_ceiling'):
                with self.subTest(field=field, value=repr(value)):
                    kwargs = dict(division='scene_planning', idempotency_key='k', input_tokens_ceiling=300,
                                  output_tokens_ceiling=300, required_tools=frozenset(), extra_capabilities=frozenset())
                    kwargs[field] = value
                    self.closed(None, job=Job(**kwargs))
        for key in ('', ' ', 'a b', 'a\n', '\na', 'a/b', '../x', "x'; DROP TABLE mix_reservations;--", 'a' * 129, '٣٣', '-lead', 7, None, b'k'):
            with self.subTest(key=repr(key)):
                self.closed('MIX_STUDIO_JOB_INVALID', job=self.job(key=key))
        for division in ('', 'unknown', None, 'Scene_Planning'):
            with self.subTest(division=division):
                self.closed('MIX_STUDIO_JOB_INVALID', job=Job(division, 'k', 300, 300))
        self.closed('MIX_STUDIO_JOB_INVALID', job=Job('scene_planning', 'k', 300, 300, {'structured_outputs'}))
        self.closed('MIX_STUDIO_JOB_INVALID', job=Job('scene_planning', 'k', 300, 300, frozenset(), ['reasoning']))
        self.closed('MIX_UNRECOGNIZED_CAPABILITY_OR_TOOL', job=Job('scene_planning', 'k', 300, 300, frozenset({'paid_grounding'})))
        self.closed('MIX_UNRECOGNIZED_CAPABILITY_OR_TOOL', job=Job('scene_planning', 'k', 300, 300, frozenset(), frozenset({'video_generation'})))
        self.closed('MIX_STUDIO_JOB_INVALID', job={'division': 'scene_planning'})
        self.assertEqual(self.rows(), [])

    def test_malformed_demand_is_refused(self):
        good = dict(self.demand)
        for label, demand in {'bool': dict(good, scene_planning=True), 'negative': dict(good, scene_planning=-1),
                              'float': dict(good, scene_planning=1.0), 'str': dict(good, scene_planning='5'),
                              'missing': {k: v for k, v in good.items() if k != 'scene_planning'},
                              'extra': dict(good, other_product=1), 'none': None, 'list': list(good.values()),
                              'huge-but-valid-int-negative': dict(good, scene_planning=-10 ** 30)}.items():
            with self.subTest(case=label):
                if demand is None:
                    with self.assertRaises(MixClosed):
                        self.engine.route_offline(self.job(), demand=None)
                else:
                    self.closed(None, demand=demand)
        self.assertEqual(self.rows(), [])
        zero = dict(good, scene_planning=0)
        self.closed('MIX_STUDIO_DIVISION_ALLOCATION_EXHAUSTED', demand=zero)

    def test_provider_evidence_must_be_the_exact_class_with_stable_fields(self):
        class Shifty(ProviderEvidence):
            reads = 0

            @property
            def spend_to_date_microusd(self):
                Shifty.reads += 1
                return 0 if Shifty.reads == 1 else 5

        fields = dataclasses.asdict(self.prov)
        fields.pop('spend_to_date_microusd')
        shifty = object.__new__(Shifty)
        for key, value in fields.items():
            object.__setattr__(shifty, key, value)
        self.prov = shifty
        self.closed(None)
        self.assertEqual(self.rows(), [])

    def test_stale_future_and_overlong_evidence_is_refused(self):
        cases = {'expires_now': dict(expires_unix=NOW), 'expired': dict(expires_unix=NOW - 1, observed_unix=NOW - 20),
                 'observed_in_future': dict(observed_unix=NOW + 1, expires_unix=NOW + 20),
                 'lifetime_over_60s': dict(observed_unix=NOW - 5, expires_unix=NOW + 56),
                 'window_ended': dict(spend_window_end_unix=NOW), 'window_not_started': dict(spend_window_start_unix=NOW + 1),
                 'zero_unix': dict(observed_unix=0), 'float_unix': dict(observed_unix=float(NOW - 5)), 'bool_unix': dict(observed_unix=True)}
        for label, change in cases.items():
            with self.subTest(case=label):
                self.prov = dataclasses.replace(self.prov, **change)
                self.closed('MIX_STUDIO_PROVIDER_EVIDENCE_INVALID')
                self.setUp()
        self.assertEqual(self.rows(), [])

    def test_wrong_project_secret_or_unverified_binding_is_refused(self):
        for change in (dict(project_id='other-project'), dict(project_number='999'), dict(credential_secret_name='OTHER_KEY'),
                       dict(key_project_verified=False), dict(studio_dedicated_verified=False), dict(key_project_verified=1)):
            with self.subTest(change=change):
                self.setUp()
                self.prov = dataclasses.replace(self.prov, **change)
                self.closed('MIX_STUDIO_PROVIDER_EVIDENCE_INVALID')
        self.assertEqual(self.rows(), [])

    def test_free_tool_with_a_verified_positive_price_is_not_free(self):
        for name, evidence in {'zero_flag_false': dict(incremental_cost_zero=False), 'unsupported': dict(free_tier_supported=False)}.items():
            with self.subTest(case=name):
                self.setUp()
                self.tools = {(m.model, 'code_execution'): ToolEvidence(self.prov.project_id, 'code_execution', m.model, True, True, 9,
                                                                     NOW - 5, NOW + 25, price_verified=True, price_microusd_per_call=100)
                              for m in self.models}
                self.tools = {k: dataclasses.replace(v, **evidence) for k, v in self.tools.items()}
                self.closed('MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE', job=self.job(tools=frozenset({'code_execution'})))
        self.assertEqual(self.rows(), [])

    def test_failed_attempts_and_retries_leave_no_partial_rows(self):
        self.stopped = True
        for _ in range(25):
            self.closed('MIX_EMERGENCY_STOP')
        self.stopped = False
        self.prov = dataclasses.replace(self.prov, tier='PAID')
        for i in range(25):
            self.closed(None, job=self.job(key='retry-%d' % (i % 3)))
        self.assertEqual(self.rows(), [])
        self.prov = dataclasses.replace(self.prov, tier='FREE')
        self.assertFalse(self.engine.route_offline(self.job(key='retry-0'), demand=self.demand)['replayed'])
        self.assertEqual(len(self.rows()), 1)

    def test_replay_is_blocked_while_stopped_and_never_widens_the_plan(self):
        first = self.engine.route_offline(self.job(), demand=self.demand)
        self.stopped = True
        self.closed('MIX_EMERGENCY_STOP')                      # an old plan is not replayable under a stop
        self.stopped = False
        again = self.engine.route_offline(self.job(), demand=self.demand)
        self.assertEqual(again, dict(first, replayed=True))
        for changed in (self.job(tokens=301), self.job(tools=frozenset({'structured_outputs'})), self.job(division='quality_assurance')):
            self.closed('MIX_IDEMPOTENCY_CONFLICT', job=changed)
        self.assertEqual(len(self.rows()), 1)

    def test_replay_after_the_provider_turns_paid_is_refused(self):
        self.engine.route_offline(self.job(), demand=self.demand)
        self.prov = dataclasses.replace(self.prov, tier='PAID', spend_limit_microusd=10 ** 6, spend_evidence_verified=True)
        self.closed(None)
        self.assertEqual(len(self.rows()), 1)

    def test_legacy_payable_hold_under_the_same_key_is_quarantined_never_returned(self):
        paid_prov = dataclasses.replace(self.prov, tier='PAID', spend_limit_microusd=10 ** 7, spend_evidence_verified=True)
        paid_models = [dataclasses.replace(m, free_input=False, free_output=False, free_tier_supported=False, pricing_verified=True,
                                           input_price_microusd_per_million=1000000, output_price_microusd_per_million=1000000)
                       for m in self.models]
        free_prov, free_models = self.prov, self.models
        self.prov, self.models = paid_prov, paid_models
        legacy = self.make(StudioMix).route_offline(self.job(key='legacy'), demand=self.demand)
        self.assertGreater(legacy['cost_held_microusd'], 0)
        self.prov, self.models = free_prov, free_models
        self.closed('MIX_ZERO_PAYABLE_LEGACY_HOLD_QUARANTINED', job=self.job(key='legacy'))
        for cost in (7, -1, 0.5):
            with sqlite3.connect(self.path) as db:
                db.execute('UPDATE mix_reservations SET cost_held_microusd=? WHERE idem=?', (cost, 'legacy'))
            self.closed('MIX_ZERO_PAYABLE_LEGACY_HOLD_QUARANTINED', job=self.job(key='legacy'))
        # a legacy payable row does not make an unrelated free key payable
        self.assertEqual(self.engine.route_offline(self.job(key='fresh'), demand=self.demand)['cost_held_microusd'], 0)


class RegistryAndConstruction(Fixture):
    def test_a_single_changed_byte_of_the_registry_snapshot_is_refused(self):
        raw = SNAPSHOT.read_bytes()
        rng = random.Random(7)
        variants = {'raised_quota': raw.replace(b'"dashboard_max_rpd": 20', b'"dashboard_max_rpd": 2000', 1),
                    'appended_newline': raw + b'\n', 'prefix_bom': b'\xef\xbb\xbf' + raw, 'truncated': raw[:-1], 'empty': b''}
        for i in range(12):
            flipped = bytearray(raw)
            flipped[rng.randrange(len(flipped))] ^= 1 << rng.randrange(8)
            variants['flip-%d' % i] = bytes(flipped)
        for label, data in variants.items():
            with self.subTest(case=label):
                self.assertNotEqual(data, raw)
                target = Path(self.tmp.name) / 'registry.json'
                target.write_bytes(data)
                with self.assertRaises(MixClosed) as caught:
                    StudioVerifiedCandidateRegistry(target)
                self.assertIn(str(caught.exception), ('REGISTRY_SNAPSHOT_DIGEST_INVALID', 'REGISTRY_SNAPSHOT_UNAVAILABLE'))
        for missing in (Path(self.tmp.name) / 'absent.json', Path(self.tmp.name)):
            with self.assertRaises(MixClosed):
                StudioVerifiedCandidateRegistry(missing)
        self.assertEqual(__import__('hashlib').sha256(raw).hexdigest(), PINNED_SHA256)

    def test_registry_records_are_immutable_and_cannot_grant_dispatch_or_raise_a_quota(self):
        with self.assertRaises(TypeError):
            self.registry.api_ids['gemini-evil'] = {}
        with self.assertRaises(TypeError):
            self.registry.api_ids[FREE_MODEL]['rpd'] = 10 ** 9
        self.assertIsInstance(self.registry.generative_api_ids, frozenset)
        self.assertFalse(self.registry.dispatch_authorized)
        with self.assertRaisesRegex(MixClosed, 'REGISTRY_DISPATCH_FORBIDDEN'):
            self.registry.require_dispatch_permission()
        for name in ('gemini-embedding-2', 'gemini-decision-1'):
            self.assertNotIn(name, self.registry.generative_api_ids)
        ceiling = self.registry.api_ids[FREE_MODEL]
        huge = QuotaEvidence('p', FREE_MODEL, 10 ** 9, 10 ** 9, 10 ** 9, NOW - 5, NOW + 25)
        clamped = self.registry.clamp_verified_quota(huge)
        self.assertEqual((clamped.remaining_rpm, clamped.remaining_rpd, clamped.remaining_tpm), (ceiling['rpm'], ceiling['rpd'], ceiling['tpm']))
        small = QuotaEvidence('p', FREE_MODEL, 1, 2, 3, NOW - 5, NOW + 25)
        self.assertEqual(self.registry.clamp_verified_quota(small), small)       # never raised towards the ceiling
        for bad in (dataclasses.replace(small, remaining_rpm=True), dataclasses.replace(small, remaining_rpd=-1),
                    dataclasses.replace(small, model='gemini-not-pinned'), object(), None):
            with self.assertRaises(MixClosed):
                self.registry.clamp_verified_quota(bad)

    def test_free_only_cannot_be_configured_into_a_paid_mode(self):
        class Sub(StudioVerifiedCandidateRegistry):
            pass

        for bad in (dict(registry=Sub(SNAPSHOT)), dict(registry=None), dict(registry='snapshot.json'),
                    dict(emergency_stopped=None), dict(emergency_stopped='no')):
            with self.subTest(bad=list(bad)), self.assertRaises(MixClosed):
                self.make(**bad)
        for flag in ('zero_payable_veto', 'dispatch_authorized', 'allow_paid', 'paid_ok'):
            with self.subTest(kwarg=flag), self.assertRaises(TypeError):
                self.make(**{flag: flag == 'dispatch_authorized' or flag == 'allow_paid'})
        self.assertTrue(FreeOnlyStudioMix.zero_payable_veto)
        self.assertFalse(FreeOnlyStudioMix.dispatch_authorized)
        names = {n for n in dir(FreeOnlyStudioMix) if not n.startswith('__')}
        self.assertFalse({n for n in names if re.search(r'dispatch$|^dispatch|execute|generate|send|call_model|transport|http', n)} - {'dispatch_authorized'})

    def test_no_transport_secret_or_dispatch_surface_in_the_planner_modules(self):
        import ast
        forbidden = {'socket', 'ssl', 'http', 'urllib', 'requests', 'subprocess', 'asyncio', 'ftplib', 'smtplib', 'google', 'os'}
        for module in ('engine.py', 'free_only.py', 'registry.py'):
            tree = ast.parse(Path(__file__).with_name(module).read_text())
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported |= {a.name.split('.')[0] for a in node.names}
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    imported.add((node.module or '').split('.')[0])
            with self.subTest(module=module):
                self.assertFalse(imported & forbidden, imported & forbidden)

    def test_the_planner_never_reads_the_environment_and_leaks_nothing(self):
        secret = 'sk-adversarial-ENV-VALUE-1234567890'
        home = str(Path.home())
        with mock.patch.dict(os.environ, {'STUDIO_GEMINI_API_KEY': secret, 'GOOGLE_API_KEY': secret + '2', 'HOME': home}):
            outputs = [self.engine.route_offline(self.job(), demand=self.demand)]
            self.engine.route_offline(self.job(), demand=self.demand)
            errors = []
            for engine_state in ('stop', 'paid', 'stale'):
                self.stopped = engine_state == 'stop'
                self.prov = dataclasses.replace(self.prov, tier='PAID' if engine_state == 'paid' else 'FREE',
                                                expires_unix=NOW if engine_state == 'stale' else NOW + 25)
                try:
                    self.engine.route_offline(self.job(key='leak-%s' % engine_state), demand=self.demand)
                except MixClosed as exc:
                    errors.append(str(exc))
            self.assertEqual(len(errors), 3)
        blob = repr(outputs) + repr(errors) + Path(self.path).read_bytes().decode('latin-1')
        for needle in (secret, secret + '2', home, 'evansmusitu'):
            self.assertNotIn(needle, blob)


class QuotaAtomicity(Fixture):
    def race(self, jobs, *, engines=None, demand=None):
        barrier = threading.Barrier(len(jobs))
        results, errors = [], []
        lock = threading.Lock()

        def worker(job):
            engine = self.make()                      # a separate planner, hence separate SQLite connections
            barrier.wait(10)
            try:
                outcome = engine.route_offline(job, demand=demand or self.demand)
                with lock:
                    results.append((job.idempotency_key, outcome))
            except MixClosed as exc:
                with lock:
                    errors.append((job.idempotency_key, str(exc)))
            except BaseException as exc:  # pragma: no cover - reported by the assertions
                with lock:
                    errors.append((job.idempotency_key, 'UNEXPECTED ' + repr(exc)))
        threads = [threading.Thread(target=worker, args=(j,)) for j in jobs]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        return results, errors

    def test_distinct_keys_never_exceed_the_per_minute_free_quota(self):
        self.only(FREE_MODEL)
        results, errors = self.race([self.job(key='q%02d' % i) for i in range(16)], demand={d: 50 for d in DIVISION_WEIGHTS})
        self.assertEqual(len(results), 5, errors)                      # pinned: 5 requests/minute
        self.assertEqual({e[1] for e in errors}, {'MIX_MODEL_WINDOW_HOLD_EXHAUSTED'})
        self.assertEqual(len(self.rows()), 5)
        self.assertEqual({r[3] for r in self.rows()}, {0})

    def test_project_wide_request_budget_is_not_exceeded_under_contention(self):
        self.prov = dataclasses.replace(self.prov, project_requests_remaining=3)
        demand = {d: 0 for d in DIVISION_WEIGHTS}
        demand['scene_planning'] = 50
        results, errors = self.race([self.job(key='p%02d' % i) for i in range(12)], demand=demand)
        self.assertEqual(len(results), 3, errors)
        self.assertEqual(len(self.rows()), 3)
        self.assertTrue(all(reason in ('MIX_LOCAL_CAPACITY_HOLD_EXHAUSTED', 'MIX_MODEL_WINDOW_HOLD_EXHAUSTED') for _, reason in errors), errors)

    def test_project_wide_token_budget_is_not_exceeded_under_contention(self):
        self.prov = dataclasses.replace(self.prov, project_tokens_remaining=1500)
        results, errors = self.race([self.job(key='t%02d' % i, tokens=250) for i in range(10)])     # 500 tokens each
        self.assertEqual(len(results), 3, errors)
        self.assertLessEqual(sum(r[2] for r in self.rows()), 1500)

    def test_the_same_key_reserves_exactly_once_and_every_caller_sees_one_reservation(self):
        results, errors = self.race([self.job(key='same')] * 16)
        self.assertEqual(errors, [])
        self.assertEqual(sum(1 for _, r in results if not r['replayed']), 1)
        self.assertEqual(len({(r['model'], r['tokens_held'], r['cost_held_microusd']) for _, r in results}), 1)
        self.assertEqual(len(self.rows()), 1)

    def test_one_key_with_conflicting_payloads_has_a_single_winner(self):
        jobs = [self.job(key='dup', tokens=300 + i) for i in range(10)]
        results, errors = self.race(jobs)
        self.assertEqual(len(results), 1, errors)
        self.assertEqual({e[1] for e in errors}, {'MIX_IDEMPOTENCY_CONFLICT'})
        self.assertEqual(len(self.rows()), 1)

    def test_no_reservation_is_left_half_written(self):
        tools = frozenset({'structured_outputs', 'function_calling'})
        results, errors = self.race([self.job(key='h%02d' % i, tools=tools) for i in range(14)])
        self.assertEqual(errors and {e[1] for e in errors} <= {'MIX_MODEL_WINDOW_HOLD_EXHAUSTED', 'MIX_LOCAL_CAPACITY_HOLD_EXHAUSTED'}, True, errors)
        with sqlite3.connect(self.path) as db:
            holds = db.execute('SELECT COUNT(*) FROM mix_tool_holds').fetchone()[0]
            orphans = db.execute('SELECT COUNT(*) FROM mix_tool_holds h LEFT JOIN mix_reservations r ON r.idem=h.idem '
                                 'WHERE r.idem IS NULL').fetchone()[0]
            bare = db.execute('SELECT COUNT(*) FROM mix_reservations r WHERE (SELECT COUNT(*) FROM mix_tool_holds h WHERE h.idem=r.idem)<2').fetchone()[0]
            states = {s for (s,) in db.execute('SELECT state FROM mix_reservations')}
        self.assertEqual((orphans, bare), (0, 0))
        self.assertEqual(holds, 2 * len(results))
        self.assertEqual(states, {'UNRECONCILED_NO_DISPATCH'})

    def test_a_failed_transaction_rolls_back_the_whole_reservation(self):
        class Boom(RuntimeError):
            pass

        real = sqlite3.connect
        marker = {'n': 0}

        class Wrapped:
            def __init__(self, db):
                self._db = db

            def execute(self, sql, *args):
                if sql.startswith('INSERT INTO mix_tool_holds'):
                    marker['n'] += 1
                    raise sqlite3.OperationalError('disk full')
                return self._db.execute(sql, *args)

            def commit(self):
                return self._db.commit()

            def close(self):
                return self._db.close()

        with mock.patch('musitu_studio.mix.engine.sqlite3.connect', lambda *a, **k: Wrapped(real(*a, **k))):
            self.closed('MIX_PERSISTENCE_UNAVAILABLE', job=self.job(key='rb', tools=frozenset({'structured_outputs'})))
        self.assertEqual(marker['n'], 1)
        self.assertEqual(self.rows(), [])                       # closing the connection rolled the uncommitted insert back
        self.assertEqual(self.engine.route_offline(self.job(key='rb', tools=frozenset({'structured_outputs'})), demand=self.demand)['replayed'], False)


class SeededFuzz(Fixture):
    def apply(self, rng):
        """Corrupt one random field of one random evidence object with a hostile value."""
        target = rng.choice(('provider', 'model', 'quota', 'tool'))
        value = rng.choice(BAD_VALUES)
        if target == 'provider':
            field = rng.choice([f.name for f in dataclasses.fields(ProviderEvidence)])
            self.prov = dataclasses.replace(self.prov, **{field: value})
        elif target == 'model':
            field = rng.choice([f.name for f in dataclasses.fields(ModelEvidence)])
            index = rng.randrange(len(self.models))
            self.models[index] = dataclasses.replace(self.models[index], **{field: value})
        elif target == 'quota':
            field = rng.choice([f.name for f in dataclasses.fields(QuotaEvidence)])
            name = rng.choice(list(self.quotas))
            self.quotas[name] = dataclasses.replace(self.quotas[name], **{field: value})
        else:
            field = rng.choice([f.name for f in dataclasses.fields(ToolEvidence)])
            for m in self.models:
                self.tools[(m.model, 'structured_outputs')] = dataclasses.replace(
                    ToolEvidence(self.prov.project_id, 'structured_outputs', m.model, True, True, 99, NOW - 5, NOW + 25), **{field: value})
        return target, field, value

    def test_random_evidence_corruption_never_produces_a_payable_or_unpinned_plan(self):
        rng = random.Random(20261204)
        admitted = closed = 0
        for i in range(400):
            self.tmp.cleanup()
            self.setUp()
            mutations = [self.apply(rng) for _ in range(rng.randint(1, 3))]
            tools = frozenset({'structured_outputs'}) if rng.random() < 0.5 else frozenset()
            try:
                result = self.engine.route_offline(self.job(key='fz-%d' % i, tools=tools), demand=self.demand)
            except MixClosed:
                closed += 1
                self.assertTrue(all(r[3] == 0 for r in self.rows()), mutations)
                continue
            except Exception as exc:                                     # a crash is not a stable refusal
                self.fail('non-MixClosed %r for %r' % (exc, mutations))
            admitted += 1
            self.assertEqual((result['cost_held_microusd'], type(result['cost_held_microusd'])), (0, int), mutations)
            self.assertIn(result['model'], self.registry.generative_api_ids, mutations)
            self.assertFalse(result['dispatch_authorized'])
            self.assertEqual(result['state'], 'UNRECONCILED_NO_DISPATCH')
            self.assertTrue(all(r[3] == 0 and r[4] == 'UNRECONCILED_NO_DISPATCH' for r in self.rows()), mutations)
        self.assertGreater(admitted, 20)                                 # the fuzz must reach both outcomes
        self.assertGreater(closed, 20)


class FixedDefects(Fixture):
    """Found by red-team testing on 2026-12-04 and fixed in free_only.py; kept unchanged as regression tests."""

    def test_defect_replayed_plan_with_a_tampered_stored_model_is_returned(self):
        """Property: a replay never returns a model the registry does not pin as a free generative candidate.

        Reproduction: route once, ``UPDATE mix_reservations SET model='gemini-ultra-paid'``, route the same key again:
        the tampered row is returned (cost 0, replayed True). The replay path only checks the payload fingerprint.
        """
        self.engine.route_offline(self.job(), demand=self.demand)
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE mix_reservations SET model='gemini-ultra-paid', tokens_held=999999999")
        try:
            replay = self.engine.route_offline(self.job(), demand=self.demand)
        except MixClosed:
            return
        self.assertIn(replay['model'], self.registry.generative_api_ids)
        self.assertLessEqual(replay['tokens_held'], 600)

    def test_defect_a_subclass_hook_can_persist_a_payable_hold_before_the_post_check(self):
        """Property: no payable amount is ever persisted by FreeOnlyStudioMix, even when it then raises.

        Reproduction: subclass overriding ``_proofs`` to return a candidate quoted at 777 micro-USD. ``route_offline``
        raises MIX_ZERO_PAYABLE_LEGACY_HOLD_QUARANTINED, but only AFTER the base class committed a row with cost 777.
        (The Gate 5/6 connectors refuse subclasses, so this is a hardening gap, not a reachable path.)
        """
        outer = self

        class Hooked(FreeOnlyStudioMix):
            def _proofs(self, job):
                model = outer.models[1]
                paid = dataclasses.replace(outer.prov, tier='PAID', spend_limit_microusd=10 ** 6, spend_evidence_verified=True)
                return NOW, paid, [(model, outer.quotas[model.model], [], 777)]

        with self.assertRaises(MixClosed):
            self.make(Hooked).route_offline(self.job(), demand=self.demand)
        self.assertEqual([r for r in self.rows() if r[3] != 0], [])


class AssessedByDesign(Fixture):
    """Two red-team findings of 2026-12-04 that were assessed as intended behaviour, not defects.

    The red team proposed that free-tier flags together with a verified positive price are contradictory and must
    fail closed. In the transferred planner the price fields are the PAID-tier list price, and a free-tier model or
    tool normally has one; refusing them would close every real route. The assertions were therefore changed (this
    is recorded in the continuation findings): the plan stays at zero payable on a FREE tier, it now states the
    list-price exposure explicitly, and the same evidence on a PAID tier is refused by the free-only planner.
    """

    def test_free_tier_model_with_a_verified_list_price_is_planned_at_zero_and_states_the_exposure(self):
        self.models = [dataclasses.replace(m, pricing_verified=True, input_price_microusd_per_million=5000000,
                                           output_price_microusd_per_million=5000000) for m in self.models]
        route = self.engine.route_offline(self.job(), demand=self.demand)
        self.assertEqual(route['cost_held_microusd'], 0)
        exposure = route['paid_tier_list_price_exposure']
        self.assertEqual(exposure['state'], 'VERIFIED_LIST_PRICE_NOT_CHARGED_ON_FREE_TIER')
        self.assertGreater(exposure['model_microusd'], 0)
        self.assertEqual(exposure['tools_microusd'], 0)
        self.assertEqual([r for r in self.rows() if r[3] != 0], [])
        self.prov = dataclasses.replace(self.prov, tier='PAID', spend_limit_microusd=10 ** 6, spend_evidence_verified=True)
        with self.assertRaises(MixClosed):
            self.engine.route_offline(self.job(key='adv-paid-tier'), demand=self.demand)
        self.assertEqual([r for r in self.rows() if r[3] != 0], [])

    def test_free_tier_tool_with_a_verified_list_price_is_planned_at_zero_and_states_the_exposure(self):
        self.tools = {(m.model, 'code_execution'): ToolEvidence(self.prov.project_id, 'code_execution', m.model, True, True, 9,
                                                             NOW - 5, NOW + 25, price_verified=True, price_microusd_per_call=500)
                      for m in self.models}
        route = self.engine.route_offline(self.job(tools=frozenset({'code_execution'})), demand=self.demand)
        self.assertEqual(route['cost_held_microusd'], 0)
        self.assertEqual(route['paid_tier_list_price_exposure']['tools_microusd'], 500)
        self.assertEqual([r for r in self.rows() if r[3] != 0], [])
        self.prov = dataclasses.replace(self.prov, tier='PAID', spend_limit_microusd=10 ** 6, spend_evidence_verified=True)
        with self.assertRaises(MixClosed):
            self.engine.route_offline(self.job(key='adv-paid-tool', tools=frozenset({'code_execution'})), demand=self.demand)

    def test_unverified_list_price_is_reported_as_unverified_never_as_zero(self):
        route = self.engine.route_offline(self.job(), demand=self.demand)
        exposure = route['paid_tier_list_price_exposure']
        if exposure['state'] == 'LIST_PRICE_UNVERIFIED':
            self.assertIsNone(exposure['model_microusd'])
        else:
            self.assertEqual(exposure['state'], 'VERIFIED_LIST_PRICE_NOT_CHARGED_ON_FREE_TIER')
            self.assertIsInstance(exposure['model_microusd'], int)


if __name__ == '__main__':
    unittest.main()
