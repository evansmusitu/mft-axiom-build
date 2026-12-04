"""MUSITU Studio Intelligence Exchange (MIX) -- SOURCE-ONLY, NO DISPATCH.

Studio-exclusive planner and admission prototype. No network, secret loading,
Google SDK, model execution, other-product API, billable dispatch or provider spend.
An independently trusted backend must construct the proofs; unauthenticated
client-supplied JSON is never an acceptable substitute for that backend.

This module intentionally cannot arm G5/G6 or authorize a live Gemini request.
It leaves earlier Studio canary/ledger/queue and other products untouched.
"""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable, Mapping
import hashlib
import json
import re
import sqlite3
import time

SECRET_NAME = 'STUDIO_GEMINI_API_KEY'  # Reference only. Never the secret value.
MAX_PROOF_AGE = 60
DIVISION_WEIGHTS = {
    'creative_direction': 3,
    'scene_planning': 3,
    'advanced_reasoning': 3,
    'blender_code_generation': 4,
    'geometry_spatial_intelligence': 4,
    'materials_textures': 3,
    'lighting_cinematography': 3,
    'animation_simulation': 4,
    'voice_narration': 2,
    'music_sound_design': 2,
    'rendering_optimization': 4,
    'quality_assurance': 3,
    'error_diagnosis_recovery': 4,
}
DIVISIONS = frozenset(DIVISION_WEIGHTS)
CAPABILITIES = frozenset({
    'creative_text', 'structured_scene', 'reasoning', 'blender_python',
    'spatial_3d', 'material_design', 'cinematography', 'animation_logic',
    'speech_generation', 'sound_planning', 'music_generation', 'render_tuning',
    'quality_evaluation', 'diagnostics'
})
ALLOWED_TOOLS = frozenset({
    'structured_outputs', 'function_calling', 'code_execution',
    'url_context', 'file_inputs', 'speech_synthesis',
    'google_search', 'google_maps', 'file_search', 'tool_retrieval'
})
# Studio divisions may have several validated capabilities. The request can
# narrow this set but may not claim skills missing from verified model evidence.
DIVISION_NEEDS = {
    'creative_direction': frozenset({'creative_text'}),
    'scene_planning': frozenset({'structured_scene'}),
    'advanced_reasoning': frozenset({'reasoning'}),
    'blender_code_generation': frozenset({'blender_python'}),
    'geometry_spatial_intelligence': frozenset({'spatial_3d'}),
    'materials_textures': frozenset({'material_design'}),
    'lighting_cinematography': frozenset({'cinematography'}),
    'animation_simulation': frozenset({'animation_logic'}),
    'voice_narration': frozenset({'speech_generation'}),
    'music_sound_design': frozenset({'sound_planning'}),
    'rendering_optimization': frozenset({'render_tuning'}),
    'quality_assurance': frozenset({'quality_evaluation'}),
    'error_diagnosis_recovery': frozenset({'diagnostics'}),
}

class MixClosed(RuntimeError):
    """Fail-closed MIX admission. Exceptions contain no secret material."""


def _positive_int(value):
    return type(value) is int and value > 0


def _nonnegative_int(value):
    return type(value) is int and value >= 0


def _identifier(value):
    return type(value) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', value) is not None


@dataclass(frozen=True)
class ModelEvidence:
    """Verified capability, project access and independently reviewed prices.

    Model enumeration does not prove billing eligibility or price. Positive
    prices are micro-US dollars per million input/output tokens; billed media
    with incompatible units is unsupported until explicitly metered.
    """
    project_id: str
    model: str
    capabilities: frozenset[str]
    tools: frozenset[str]
    quality: int
    free_input: bool
    free_output: bool
    provider_listed: bool
    free_tier_supported: bool
    publicly_priced: bool
    observed_unix: int
    expires_unix: int
    pricing_verified: bool = False
    input_price_microusd_per_million: int | None = None
    output_price_microusd_per_million: int | None = None


@dataclass(frozen=True)
class ProviderEvidence:
    """Studio-dedicated Gemini project evidence (no AXIOM coupling).

    The owner states AXIOM is not consuming this project. This assertion
    must be represented in independently trusted project-ownership config;
    no MIX product gateway, AXIOM API, or AXIOM reservation is allowed.

    Paid candidates need verified provider spending status, an explicit
    owner-approved budget, and a matching provider spend-report window.
    This offline module never executes a billable request.
    """
    project_id: str
    project_number: str
    credential_secret_name: str
    key_project_verified: bool
    studio_dedicated_verified: bool
    tier: str
    project_requests_remaining: int
    project_tokens_remaining: int
    spend_limit_microusd: int
    spend_to_date_microusd: int
    spend_evidence_verified: bool
    spend_window_start_unix: int
    spend_window_end_unix: int
    observed_unix: int
    expires_unix: int


@dataclass(frozen=True)
class QuotaEvidence:
    project_id: str
    model: str
    remaining_rpm: int
    remaining_rpd: int
    remaining_tpm: int
    observed_unix: int
    expires_unix: int


@dataclass(frozen=True)
class ToolEvidence:
    project_id: str
    tool: str
    model: str
    free_tier_supported: bool
    incremental_cost_zero: bool
    quota_remaining: int
    observed_unix: int
    expires_unix: int
    price_verified: bool = False
    price_microusd_per_call: int | None = None


@dataclass(frozen=True)
class Job:
    division: str
    idempotency_key: str
    input_tokens_ceiling: int
    output_tokens_ceiling: int
    required_tools: frozenset[str] = frozenset()
    # Distinguishes planning spoken words from actually generating music/audio.
    extra_capabilities: frozenset[str] = frozenset()

    @property
    def tokens_ceiling(self):
        return self.input_tokens_ceiling + self.output_tokens_ceiling


MAX_MONEY_MICROUSD = 2**63 - 1


def _bounded_money(value):
    return _nonnegative_int(value) and value <= MAX_MONEY_MICROUSD


def _cost_ceiling(tokens: int, microdollars_per_million: int) -> int:
    if not _positive_int(tokens) or not _bounded_money(microdollars_per_million):
        raise MixClosed('MIX_PRICE_EVIDENCE_INVALID')
    return (tokens * microdollars_per_million + 999_999) // 1_000_000


def allocations(demand: Mapping[str, int], available_requests: int) -> dict[str,int]:
    """Dynamic weighted largest-remainder allocation, strictly Studio-only.

    Demand is a Studio internal planning input. This allocation does not grant
    any other product capacity. No phantom requests
    are assigned when no divisions need work.
    """
    if type(available_requests) is not int or available_requests < 0:
        raise MixClosed('MIX_CAPACITY_INVALID')
    if not isinstance(demand, Mapping) or set(demand) != DIVISIONS or any(
        type(n) is not int or n < 0 for n in demand.values()
    ):
        raise MixClosed('MIX_STUDIO_DEMAND_INVALID')
    result = {d: 0 for d in DIVISION_WEIGHTS}
    left = min(available_requests, sum(demand.values()))
    while left:
        active = [d for d in DIVISION_WEIGHTS if demand[d] > result[d]]
        if not active:
            break
        # Serve divisions with least normalized usage, adjusting for relative
        # weight; stable tie break makes schedule deterministic and auditable.
        chosen = min(active, key=lambda d: (result[d] / DIVISION_WEIGHTS[d],
                                             list(DIVISION_WEIGHTS).index(d)))
        result[chosen] += 1
        left -= 1
    return result


class StudioMix:
    """No dispatch method. Provider/verifier readers are operator-injected.

    Prototype admission records are private, local single-writer SQLite. A
    durable shared backend and real independently verified quota guard are
    required before any production authority is possible.
    """
    def __init__(self, database: str, *, project_id: str, project_number: str,
                 read_models: Callable, read_provider: Callable,
                 read_quota: Callable, read_tool: Callable,
                 now: Callable | None = None):
        if (not _identifier(project_id) or type(project_number) is not str
                or not re.fullmatch(r'[1-9][0-9]{0,19}', project_number)
                or not all(callable(cb) for cb in (read_models, read_provider, read_quota, read_tool))):
            raise MixClosed('MIX_TRUSTED_CONFIG_REQUIRED')
        self.db = database
        self.project_id = project_id
        self.project_number = project_number
        self.read_models = read_models
        self.read_provider = read_provider
        self.read_quota = read_quota
        self.read_tool = read_tool
        self.now = now or (lambda: int(time.time()))

    @staticmethod
    def _fresh(obj, now):
        return (_positive_int(obj.observed_unix) and _positive_int(obj.expires_unix)
                and obj.observed_unix <= now < obj.expires_unix
                and obj.expires_unix <= obj.observed_unix + MAX_PROOF_AGE)

    def _proofs(self, job):
        now = self.now()
        if not _positive_int(now):
            raise MixClosed('MIX_CLOCK_INVALID')
        try:
            provider = self.read_provider()
            models = self.read_models()
        except Exception:
            raise MixClosed('MIX_PROVIDER_EVIDENCE_UNAVAILABLE') from None
        if (type(provider) is not ProviderEvidence or not self._fresh(provider,now)
                or provider.project_id != self.project_id
                or provider.project_number != self.project_number
                or provider.credential_secret_name != SECRET_NAME
                or provider.key_project_verified is not True
                or provider.studio_dedicated_verified is not True
                or provider.tier not in ('FREE', 'PAID')
                or not all(_nonnegative_int(v) for v in (
                    provider.project_requests_remaining,
                    provider.project_tokens_remaining))
                or not _bounded_money(provider.spend_limit_microusd)
                or not _bounded_money(provider.spend_to_date_microusd)
                or type(provider.spend_evidence_verified) is not bool
                or not _positive_int(provider.spend_window_start_unix)
                or not _positive_int(provider.spend_window_end_unix)
                or not (provider.spend_window_start_unix <= now < provider.spend_window_end_unix)):
            raise MixClosed('MIX_STUDIO_PROVIDER_EVIDENCE_INVALID')
        if (type(models) not in (tuple, list) or len(models) == 0 or len(models) > 128):
            raise MixClosed('MIX_CATALOG_UNVERIFIED')
        choices = []
        for m in models:
            if type(m) is not ModelEvidence or not self._fresh(m, now):
                raise MixClosed('MIX_CATALOG_UNVERIFIED')
            if (m.project_id != self.project_id
                    or not _identifier(m.model) or not m.model.startswith('gemini-')
                    or type(m.capabilities) is not frozenset or type(m.tools) is not frozenset
                    or not m.capabilities <= CAPABILITIES or not m.tools <= ALLOWED_TOOLS
                    or not _nonnegative_int(m.quality)):
                raise MixClosed('MIX_CATALOG_UNVERIFIED')
        if len(set(m.model for m in models)) != len(models):
            raise MixClosed('MIX_CATALOG_DUPLICATE')
        required = DIVISION_NEEDS[job.division] | job.extra_capabilities
        if not job.extra_capabilities <= CAPABILITIES or not job.required_tools <= ALLOWED_TOOLS:
            raise MixClosed('MIX_UNRECOGNIZED_CAPABILITY_OR_TOOL')
        for m in models:
            if not (m.provider_listed and m.publicly_priced
                    and required <= m.capabilities and job.required_tools <= m.tools):
                continue
            is_verified_free = bool(
                m.free_input and m.free_output and m.free_tier_supported and
                (provider.tier == 'FREE' or
                 (m.pricing_verified is True and
                  m.input_price_microusd_per_million == 0 and
                  m.output_price_microusd_per_million == 0 and
                  type(m.input_price_microusd_per_million) is int and
                  type(m.output_price_microusd_per_million) is int)))
            if is_verified_free:
                model_cost = 0
            else:
                if (provider.tier != 'PAID' or m.pricing_verified is not True
                        or not _bounded_money(m.input_price_microusd_per_million)
                        or not _bounded_money(m.output_price_microusd_per_million)):
                    continue
                model_cost = (_cost_ceiling(job.input_tokens_ceiling, m.input_price_microusd_per_million)
                              + _cost_ceiling(job.output_tokens_ceiling, m.output_price_microusd_per_million))
            try:
                q = self.read_quota(m.model)
                tools = [self.read_tool(m.model,t) for t in sorted(job.required_tools)]
            except Exception:
                continue  # Fail this candidate closed; no guessed fallback.
            if (type(q) is not QuotaEvidence or not self._fresh(q,now)
                    or q.project_id != self.project_id or q.model != m.model
                    or any(not _nonnegative_int(v) for v in (q.remaining_rpm,q.remaining_rpd,q.remaining_tpm))):
                continue
            tool_cost = 0
            tool_ok = True
            for requested,t in zip(sorted(job.required_tools),tools):
                if (type(t) is not ToolEvidence or not self._fresh(t,now)
                        or t.project_id != self.project_id or t.model != m.model
                        or t.tool != requested or not _positive_int(t.quota_remaining)):
                    tool_ok = False
                    break
                if (t.incremental_cost_zero is True and t.free_tier_supported is True
                        and (provider.tier == 'FREE' or
                             (t.price_verified is True and
                              type(t.price_microusd_per_call) is int and
                              t.price_microusd_per_call == 0))):
                    continue
                if (provider.tier != 'PAID' or t.price_verified is not True
                        or not _bounded_money(t.price_microusd_per_call)):
                    tool_ok = False
                    break
                tool_cost += t.price_microusd_per_call
            if not tool_ok:
                continue
            quoted_cost = model_cost + tool_cost
            if quoted_cost and (not provider.spend_evidence_verified
                    or provider.spend_limit_microusd <= 0
                    or provider.spend_to_date_microusd > provider.spend_limit_microusd
                    or quoted_cost > provider.spend_limit_microusd):
                continue
            if min(q.remaining_rpm,q.remaining_rpd) < 1 or q.remaining_tpm < job.tokens_ceiling:
                continue
            choices.append((m,q,tools,quoted_cost))
        if not choices:
            raise MixClosed('MIX_NO_INDEPENDENTLY_VERIFIED_ROUTE')
        # All models discovered from verified source rather than a hardcoded
        # "preferred" model. Quality is independently measured offline.
        choices.sort(key=lambda x: (-x[0].quality, x[3], -min(x[1].remaining_rpm,x[1].remaining_rpd),x[0].model))
        return now,provider,choices

    def route_offline(self, job: Job, *, demand: Mapping[str,int]):
        """Return a non-executable recorded plan. No secret, API call or retries."""
        if (type(job) is not Job or job.division not in DIVISIONS
                or not _identifier(job.idempotency_key)
                or not _positive_int(job.input_tokens_ceiling)
                or not _positive_int(job.output_tokens_ceiling)
                or type(job.required_tools) is not frozenset
                or type(job.extra_capabilities) is not frozenset):
            raise MixClosed('MIX_STUDIO_JOB_INVALID')
        now,provider,choices = self._proofs(job)
        available_req = provider.project_requests_remaining
        available_tokens = provider.project_tokens_remaining
        if available_req < 1 or available_tokens < job.tokens_ceiling:
            raise MixClosed('MIX_STUDIO_PROJECT_CAPACITY_EXHAUSTED')
        quotas = allocations(demand,available_req)
        if quotas[job.division] < 1:
            raise MixClosed('MIX_STUDIO_DIVISION_ALLOCATION_EXHAUSTED')
        # A local reservation only. Real provider quotas must be reserved by
        # an independently reviewed cross-worker service before live use.
        db = None
        try:
            db = sqlite3.connect(self.db, timeout=5,isolation_level=None)
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS mix_reservations ('
                       'idem TEXT PRIMARY KEY, payload_sha256 TEXT NOT NULL, '
                       'division TEXT NOT NULL, model TEXT NOT NULL, '
                       'tokens_held INTEGER NOT NULL, cost_held_microusd INTEGER NOT NULL, created_unix INTEGER NOT NULL, '
                       "state TEXT NOT NULL CHECK(state='UNRECONCILED_NO_DISPATCH'))")
            # Incompatible legacy local schema must be migrated separately,
            # never guessed or implicitly accepted as a paid-spend ledger.
            columns={c[1] for c in db.execute('PRAGMA table_info(mix_reservations)')}
            if 'cost_held_microusd' not in columns:
                raise MixClosed('MIX_LEDGER_MIGRATION_REQUIRED')
            db.execute('CREATE TABLE IF NOT EXISTS mix_tool_holds ('
                       'idem TEXT NOT NULL, model TEXT NOT NULL, tool TEXT NOT NULL, '
                       'created_unix INTEGER NOT NULL, PRIMARY KEY(idem,tool))')
            fingerprint = hashlib.sha256(json.dumps({
                'division': job.division, 'input': job.input_tokens_ceiling,
                'output':job.output_tokens_ceiling, 'tools':sorted(job.required_tools),
                'extra':sorted(job.extra_capabilities)},sort_keys=True).encode()).hexdigest()
            prior = db.execute('SELECT payload_sha256, division, model, tokens_held, cost_held_microusd, created_unix '
                               'FROM mix_reservations WHERE idem=?',(job.idempotency_key,)).fetchone()
            if prior:
                if prior[0] != fingerprint:
                    raise MixClosed('MIX_IDEMPOTENCY_CONFLICT')
                return {'division':prior[1],'model':prior[2], 'tokens_held':prior[3],
                        'cost_held_microusd':prior[4],
                        'state':'UNRECONCILED_NO_DISPATCH','replayed':True}
            # Strict local daily demand cap. Holds are never released because
            # actual usage/settlement cannot be attested in this prototype.
            # Rolling 24-hour hold; never assume the provider's reset zone.
            day_start = now - 86400
            rows = db.execute('SELECT division,COUNT(*),COALESCE(SUM(tokens_held),0) '
                              'FROM mix_reservations WHERE created_unix>=? '
                              'GROUP BY division',(day_start,)).fetchall()
            used = {r[0]:r[1] for r in rows}
            total_requests = sum(r[1] for r in rows)
            total_tokens = sum(r[2] for r in rows)
            if used.get(job.division,0)>=quotas[job.division] or total_requests>=available_req or total_tokens+job.tokens_ceiling>available_tokens:
                raise MixClosed('MIX_LOCAL_CAPACITY_HOLD_EXHAUSTED')
            # Check a bounded rolling minute too; distinct quota windows
            # cannot be combined into a single allowance.
            minute_start=now-60
            min_rows=db.execute('SELECT model,COUNT(*),COALESCE(SUM(tokens_held),0) '
                                'FROM mix_reservations WHERE created_unix>=? GROUP BY model',
                                (minute_start,)).fetchall()
            min_usage={r[0]:(r[1],r[2]) for r in min_rows}
            daily_rows=db.execute('SELECT model,COUNT(*) FROM mix_reservations '
                                  'WHERE created_unix>? GROUP BY model',(day_start,)).fetchall()
            daily_usage=dict(daily_rows)
            # A conservative trailing 30-day local hold for metered tools.
            # Dynamic provider tool counters must still be freshly verified;
            # priced tools require independent cost evidence and a Studio spend guard.
            tool_usage=dict(db.execute(
                'SELECT tool,COUNT(*) FROM mix_tool_holds WHERE created_unix>? GROUP BY tool',
                (now-30*86400,)).fetchall())
            # The spend guard uses the operator-supplied billing window and
            # conservative unreconciled holds from this local prototype.
            local_cost=db.execute('SELECT COALESCE(SUM(cost_held_microusd),0) '
                                  'FROM mix_reservations WHERE created_unix>=?',
                                  (provider.spend_window_start_unix,)).fetchone()[0]
            chosen=None
            chosen_cost=0
            for m,q,tools,quoted_cost in choices:
                prior_req,prior_tokens=min_usage.get(m.model,(0,0))
                tool_headroom=all(tool_usage.get(t.tool,0)<t.quota_remaining for t in tools)
                spend_ok=(quoted_cost == 0 or
                          (provider.spend_evidence_verified is True and
                           provider.spend_to_date_microusd + local_cost + quoted_cost <=
                           provider.spend_limit_microusd))
                if (tool_headroom and spend_ok and prior_req+1<=q.remaining_rpm
                        and prior_tokens+job.tokens_ceiling<=q.remaining_tpm
                        and daily_usage.get(m.model,0)+1<=q.remaining_rpd):
                    chosen=m.model
                    chosen_cost=quoted_cost
                    break
            if chosen is None:
                raise MixClosed('MIX_MODEL_WINDOW_HOLD_EXHAUSTED')
            db.execute('INSERT INTO mix_reservations VALUES (?,?,?,?,?,?,?,?)',
                       (job.idempotency_key,fingerprint,job.division,chosen,job.tokens_ceiling,
                        chosen_cost,now,'UNRECONCILED_NO_DISPATCH'))
            for tool in sorted(job.required_tools):
                db.execute('INSERT INTO mix_tool_holds VALUES (?,?,?,?)',
                           (job.idempotency_key,chosen,tool,now))
            db.commit()
            return {'division':job.division,'model':chosen,'tokens_held':job.tokens_ceiling,
                    'cost_held_microusd':chosen_cost,
                    'state':'UNRECONCILED_NO_DISPATCH','replayed':False}
        except MixClosed:
            raise
        except sqlite3.Error:
            raise MixClosed('MIX_PERSISTENCE_UNAVAILABLE') from None
        finally:
            if db is not None:
                db.close()
