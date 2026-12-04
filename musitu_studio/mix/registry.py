"""Pinned, Studio-exclusive Gemini GET-metadata ID reconciliation.

This catalog binds public *identities* to an owner-supplied 28-day free-tier
limit snapshot. It is NEVER a permission to generate, a recent usage counter,
a model capability evaluation, a price attestation, or an independent billing
or quota certificate. All live state must come from a trusted verifier.

These checks prevent the Studio planner from using guessed API IDs or quota
ceilings larger than the owner-reported free-tier limits.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import re
from types import MappingProxyType

from .engine import ModelEvidence, QuotaEvidence, MixClosed

PINNED_SHA256='a30dc8a8edd949886ffc42de19e01048b913e078ed9a04c4b1fdda87e5cfb761'
_NAME=re.compile(r'models/(gemini-[a-z0-9.-]+)\Z')


class StudioVerifiedCandidateRegistry:
    """Not an authorization registry: only independently mapped candidates."""

    dispatch_authorized=False

    def __init__(self, path):
        try:
            raw=Path(path).read_bytes()
            if hashlib.sha256(raw).hexdigest()!=PINNED_SHA256:
                raise MixClosed('REGISTRY_SNAPSHOT_DIGEST_INVALID')
            data=json.loads(raw)
            if (data.get('project_scope')!='MUSITU_STUDIO_ONLY'
                    or data.get('exact_normalized_matches')!=12
                    or data.get('generateContent_advertised_matches')!=10
                    or data.get('conditions',{}).get('dispatch_authorized') is not False
                    or data.get('conditions',{}).get('generation_invoked') is not False
                    or data.get('conditions',{}).get('project_active_quota_verified') is not False):
                raise MixClosed('REGISTRY_SNAPSHOT_SCOPE_INVALID')
            records={}
            for m in data['matches']:
                api=m.get('api_name')
                match=_NAME.fullmatch(api) if isinstance(api,str) else None
                if not match or m.get('tier')!='FREE' or m.get('route_enabled') is not False or m.get('verified_evidence_scope')!='metadata_only':
                    raise MixClosed('REGISTRY_CANDIDATE_INVALID')
                model=match.group(1)
                if model in records or not all(type(m.get(k)) is int and m[k]>0 for k in ('dashboard_max_rpm','dashboard_max_rpd','dashboard_max_tpm')):
                    raise MixClosed('REGISTRY_CANDIDATE_INVALID')
                records[model]=MappingProxyType({
                    'api_name':api,'generative':m.get('supports_generate_content') is True,
                    'rpm':m['dashboard_max_rpm'],'rpd':m['dashboard_max_rpd'],'tpm':m['dashboard_max_tpm'],
                    'ui_label':m.get('ui_label')})
            if len(records)!=12 or sum(1 for x in records.values() if x['generative'])!=10:
                raise MixClosed('REGISTRY_CANDIDATE_COUNT_INVALID')
            self.api_ids=MappingProxyType(records)
            self.generative_api_ids=frozenset(x for x,v in records.items() if v['generative'])
        except MixClosed:
            raise
        except (OSError,ValueError,TypeError,KeyError,UnicodeError,json.JSONDecodeError):
            raise MixClosed('REGISTRY_SNAPSHOT_UNAVAILABLE') from None

    def check_model(self, evidence):
        """Allow a generative candidate only with independent model attestation.

        ModelEvidence must be constructed by a trusted backend, never from
        this metadata snapshot alone. StudioMix separately requires freshness,
        price, capability and project authorization proofs.
        """
        if (type(evidence) is not ModelEvidence
                or evidence.model not in self.generative_api_ids
                or evidence.provider_listed is not True):
            raise MixClosed('REGISTRY_MODEL_UNVERIFIED')
        return evidence

    def clamp_verified_quota(self, evidence):
        """Never increase an independently attested quota using the UI ceiling."""
        if (type(evidence) is not QuotaEvidence or evidence.model not in self.generative_api_ids
                or not all(type(v) is int and v>=0 for v in (
                    evidence.remaining_rpm,evidence.remaining_rpd,evidence.remaining_tpm))):
            raise MixClosed('REGISTRY_QUOTA_UNVERIFIED')
        c=self.api_ids[evidence.model]
        return replace(evidence,remaining_rpm=min(evidence.remaining_rpm,c['rpm']),
                       remaining_rpd=min(evidence.remaining_rpd,c['rpd']),
                       remaining_tpm=min(evidence.remaining_tpm,c['tpm']))

    def require_dispatch_permission(self):
        raise MixClosed('REGISTRY_DISPATCH_FORBIDDEN')
