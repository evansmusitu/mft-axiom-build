"""Exact provider-ID and owner free-cap mapping; NEVER an execution permit."""
import dataclasses
from pathlib import Path
import unittest
from musitu_studio.mix.engine import ModelEvidence, QuotaEvidence, MixClosed
from musitu_studio.mix.registry import StudioVerifiedCandidateRegistry
from musitu_studio.mix.test_engine import CAPS, TOOLS, NOW

SNAPSHOT=Path(__file__).with_name('registry_snapshot_20261204.json')

class VerifiedRegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry=StudioVerifiedCandidateRegistry(SNAPSHOT)
        self.model=ModelEvidence('studio-project','gemini-3.5-flash-lite',CAPS,TOOLS,
           7,True,True,True,True,True,NOW-5,NOW+25)
        self.quota=QuotaEvidence('studio-project','gemini-3.5-flash-lite',100,10000,500000,NOW-5,NOW+25)

    def test_exact_12_metadata_matches_but_zero_routes_auto_enabled(self):
        self.assertEqual(len(self.registry.api_ids),12)
        self.assertEqual(len(self.registry.generative_api_ids),10)
        self.assertFalse(self.registry.dispatch_authorized)

    def test_unmatched_model_never_receives_invented_id(self):
        self.assertNotIn('gemini-3-flash',self.registry.api_ids)
        with self.assertRaisesRegex(MixClosed,'REGISTRY_MODEL_UNVERIFIED'):
            self.registry.check_model(dataclasses.replace(self.model,model='gemini-3-flash'))

    def test_genuine_model_attestation_is_required(self):
        with self.assertRaisesRegex(MixClosed,'REGISTRY_MODEL_UNVERIFIED'):
            self.registry.check_model(None)
        self.assertEqual(self.registry.check_model(self.model),self.model)

    def test_no_candidate_can_become_dispatch_authorized_from_metadata(self):
        self.assertFalse(self.registry.dispatch_authorized)
        with self.assertRaisesRegex(MixClosed,'REGISTRY_DISPATCH_FORBIDDEN'):
            self.registry.require_dispatch_permission()

    def test_owner_dashboard_ceilings_clip_runtime_quota(self):
        bound=self.registry.clamp_verified_quota(self.quota)
        self.assertEqual((bound.remaining_rpm,bound.remaining_rpd,bound.remaining_tpm), (15,500,250000))

    def test_unverified_model_quota_denied(self):
        with self.assertRaisesRegex(MixClosed,'REGISTRY_QUOTA_UNVERIFIED'):
            self.registry.clamp_verified_quota(dataclasses.replace(self.quota,model='gemini-3-flash'))

    def test_stale_or_invalid_runtime_quota_denied(self):
        with self.assertRaisesRegex(MixClosed,'REGISTRY_QUOTA_UNVERIFIED'):
            self.registry.clamp_verified_quota(None)
        with self.assertRaisesRegex(MixClosed,'REGISTRY_QUOTA_UNVERIFIED'):
            self.registry.clamp_verified_quota(dataclasses.replace(self.quota,remaining_rpm=-1))

    def test_zero_enforced_quota_preserved(self):
        quota=dataclasses.replace(self.quota,remaining_rpd=0)
        self.assertEqual(self.registry.clamp_verified_quota(quota).remaining_rpd,0)
