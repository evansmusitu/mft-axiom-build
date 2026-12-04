"""MIX free-only direct planner admission -- SOURCE-ONLY, NO DISPATCH.

The transferred ``engine.StudioMix`` is an earlier offline design that can also
record paid-tier planning holds. That design is NOT authorized: the owner's
current veto is $0 additional payable. ``gates56.mix_connector`` already
enforces the veto on its own path; this class enforces it at the planner
itself, so that no caller can obtain a plan with a payable cost by using the
planner directly.

Differences from the base planner, all restrictive:
* the veto is evaluated on the SAME provider evidence object the route uses
  (no second read, no window between check and use), before any ledger write;
* only candidates with a zero quoted cost and verified free input/output
  survive, and only models pinned in the owner's verified candidate registry;
* every quota is clamped to the owner's recorded free-tier ceiling;
* a trusted emergency-stop reader must report False;
* a replayed legacy hold with a nonzero cost is quarantined, never returned;
* a replayed hold is returned only if the stored row still names a model the
  owner's registry pins and still matches the job (a tampered row is refused);
* the admission hook is sealed: a subclass that overrides ``_proofs`` is refused
  before the base planner can write anything;
* ``reservation`` gives connectors a read-only way to prove that a queued plan
  is backed by a real zero-payable hold in this planner's own ledger.

Design note (assessed red-team finding, 2026-12-04): on a FREE tier a model or
tool with verified free-tier flags is admitted at cost 0 even when the evidence
also carries a positive list price. That is the transferred planner's meaning
of the fields (the list price is what a PAID tier would be charged, and almost
every free-tier model has one), so rejecting it would disable every route.
The plan instead states that exposure in ``paid_tier_list_price_exposure``.

Like the base class this has no transport, secret access or dispatch method.
"""
from __future__ import annotations

import sqlite3

from .engine import MixClosed, ProviderEvidence, StudioMix, _cost_ceiling, _identifier
from .registry import StudioVerifiedCandidateRegistry


class FreeOnlyStudioMix(StudioMix):
    """Zero-payable planner. Cannot be configured into a paid mode."""

    zero_payable_veto = True
    dispatch_authorized = False

    def __init__(self, database, *, registry, emergency_stopped, **trusted):
        if type(registry) is not StudioVerifiedCandidateRegistry or not callable(emergency_stopped):
            raise MixClosed('MIX_FREE_ONLY_TRUSTED_CONFIG_REQUIRED')
        super().__init__(database, **trusted)
        self.registry = registry
        self.emergency_stopped = emergency_stopped

    def _proofs(self, job):
        try:
            stopped = self.emergency_stopped()
        except Exception:
            raise MixClosed('MIX_STOP_STATE_UNAVAILABLE') from None
        if stopped is not False:
            raise MixClosed('MIX_EMERGENCY_STOP')
        now, provider, choices = super()._proofs(job)
        if (type(provider) is not ProviderEvidence or provider.tier != 'FREE'
                or type(provider.spend_limit_microusd) is not int or provider.spend_limit_microusd != 0
                or type(provider.spend_to_date_microusd) is not int or provider.spend_to_date_microusd != 0):
            raise MixClosed('MIX_ZERO_PAYABLE_FREE_TIER_REQUIRED')
        free = []
        for model, quota, tools, quoted_cost in choices:
            if (quoted_cost != 0 or model.free_input is not True or model.free_output is not True
                    or model.free_tier_supported is not True):
                continue
            try:
                self.registry.check_model(model)
                quota = self.registry.clamp_verified_quota(quota)
            except MixClosed:
                continue  # not one of the owner's pinned free candidates
            if min(quota.remaining_rpm, quota.remaining_rpd) < 1 or quota.remaining_tpm < job.tokens_ceiling:
                continue
            free.append((model, quota, tools, 0))
        if not free:
            raise MixClosed('MIX_NO_ZERO_PAYABLE_ROUTE')
        return now, provider, free

    def _exposure(self, job, model_id):
        """What the same job would cost at verified list prices on a PAID tier. Information only; never charged here."""
        try:
            model = next(m for m in self.read_models() if m.model == model_id)
            tools = [self.read_tool(model_id, tool) for tool in sorted(job.required_tools)]
        except Exception:
            return {'state': 'UNAVAILABLE', 'model_microusd': None, 'tools_microusd': None}
        model_amount = tools_amount = None
        prices = (model.input_price_microusd_per_million, model.output_price_microusd_per_million)
        if model.pricing_verified is True and all(type(v) is int and 0 <= v <= 10 ** 12 for v in prices):
            model_amount = (_cost_ceiling(job.input_tokens_ceiling, prices[0])
                            + _cost_ceiling(job.output_tokens_ceiling, prices[1]))
        if all(getattr(t, 'price_verified', None) is True and type(getattr(t, 'price_microusd_per_call', None)) is int
               and t.price_microusd_per_call >= 0 for t in tools):
            tools_amount = sum(t.price_microusd_per_call for t in tools)
        verified = model_amount is not None and tools_amount is not None
        return {'state': 'VERIFIED_LIST_PRICE_NOT_CHARGED_ON_FREE_TIER' if verified else 'LIST_PRICE_UNVERIFIED',
                'model_microusd': model_amount, 'tools_microusd': tools_amount}

    def route_offline(self, job, *, demand):
        if type(self)._proofs is not FreeOnlyStudioMix._proofs or type(self)._exposure is not FreeOnlyStudioMix._exposure:
            # The base planner persists whatever the hook quotes before this class can look at it.
            raise MixClosed('MIX_FREE_ONLY_SEALED')
        result = super().route_offline(job, demand=demand)
        if (result.get('cost_held_microusd') != 0 or type(result.get('cost_held_microusd')) is not int
                or result.get('state') != 'UNRECONCILED_NO_DISPATCH'):
            # A prior hold written by the paid-capable design under the same key.
            raise MixClosed('MIX_ZERO_PAYABLE_LEGACY_HOLD_QUARANTINED')
        if (result.get('division') != job.division or result.get('tokens_held') != job.tokens_ceiling
                or result.get('model') not in self.registry.generative_api_ids):
            # The base replay path trusts the stored row after the payload fingerprint; this class does not.
            raise MixClosed('MIX_ZERO_PAYABLE_REPLAY_INTEGRITY')
        return {**result, 'dispatch_authorized': False,
                'paid_tier_list_price_exposure': self._exposure(job, result['model'])}

    def reservation(self, idempotency_key):
        """Read-only view of one hold in this planner's own ledger, or None. Payable or unpinned holds are refused."""
        if not _identifier(idempotency_key):
            raise MixClosed('MIX_STUDIO_JOB_INVALID')
        try:
            db = sqlite3.connect(self.db, timeout=5)
            try:
                row = db.execute('SELECT division, model, tokens_held, cost_held_microusd FROM mix_reservations WHERE idem=?',
                                 (idempotency_key,)).fetchone()
            finally:
                db.close()
        except sqlite3.Error:
            return None                      # no ledger yet, or unreadable: there is no provable hold
        if row is None:
            return None
        if type(row[3]) is not int or row[3] != 0 or row[1] not in self.registry.generative_api_ids:
            raise MixClosed('MIX_ZERO_PAYABLE_LEGACY_HOLD_QUARANTINED')
        return {'division': row[0], 'model': row[1], 'tokens_held': row[2], 'cost_held_microusd': 0}
