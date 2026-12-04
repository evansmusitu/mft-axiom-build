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
* a replayed legacy hold with a nonzero cost is quarantined, never returned.

Like the base class this has no transport, secret access or dispatch method.
"""
from __future__ import annotations

from .engine import MixClosed, ProviderEvidence, StudioMix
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

    def route_offline(self, job, *, demand):
        result = super().route_offline(job, demand=demand)
        if (result.get('cost_held_microusd') != 0 or type(result.get('cost_held_microusd')) is not int
                or result.get('state') != 'UNRECONCILED_NO_DISPATCH'):
            # A prior hold written by the paid-capable design under the same key.
            raise MixClosed('MIX_ZERO_PAYABLE_LEGACY_HOLD_QUARANTINED')
        return {**result, 'dispatch_authorized': False}
