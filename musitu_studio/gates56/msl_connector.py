"""MUSITU Studio-only MSL V2 plan -> MIX hold -> existing Gate 5/6 queue. SOURCE-ONLY.

Additive sibling of ``mix_connector`` for the V2 scene language. The existing
connector, ledger, bridge and V1 path are unchanged. This module adds no
transport, worker, claim, dispatch, model call or Blender call.

What is bound, in order, before the existing ledger is asked for a reservation:

1. a trusted Studio identity/ACL decision (``authorize``);
2. the EXACT approved scene bytes, re-validated by the canonical MSL compiler,
   and the plan digest the caller expects;
3. the digest of the asset manifest the plan was built from;
4. an independent approval for exactly that plan and manifest (``approve``);
5. a trusted resource profile that can only lower the MSL limits;
6. the zero-payable veto, on the free-only planner only;
7. a pending witness committed BEFORE the MIX hold, so a crash between the two
   stores is quarantined, never retried as unbilled work.

Known gap, recorded rather than hidden: the transferred ledger has no payload
contract column. A V1 bridge attached to the same ledger would claim a V2 job,
fail V1 validation and quarantine it (fail-closed, but it blocks the single
lane). No bridge may be attached to a ledger holding V2 jobs until the durable
queue carries the contract; ``payload_contract`` is recorded here for that.

Gate 5 OPEN. Gate 6 OPEN. Nothing here is a release or dispatch authority.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
import hashlib
import json
import re
import sqlite3

from musitu_studio.gates56.ledger import StudioG56Ledger
from musitu_studio.gates56.mix_connector import (SCENE_DIVISIONS, ConnectionClosed, StudioMixGate56Connector,
                                                 _validate_actor)
from musitu_studio.mix.engine import DIVISIONS, Job
from musitu_studio.mix.free_only import FreeOnlyStudioMix
from musitu_studio.studio.msl_v2.compile_plan import compile_scene
from musitu_studio.studio.msl_v2.parse import MAX_BYTES

PAYLOAD_CONTRACT = 'musitu.blender.scene.v2'
_SHA = re.compile(r'[0-9a-f]{64}\Z')
# Upper bounds of the fixed MSL V2 offline profile. A trusted profile may only lower them.
PROFILE_LIMITS = {'source_nodes': 64, 'instances': 128, 'triangles': 100000, 'unique_meshes': 128,
                  'timeline_frames': 24, 'render_frames': 1, 'pixel_samples': 512000, 'keys': 256,
                  'output_bytes_limit': 67108864}


def _digest(value, reason):
    if type(value) is not str or not _SHA.fullmatch(value):
        raise ConnectionClosed(reason)
    return value


class StudioMslGate56Connector(StudioMixGate56Connector):
    """Offline admission of approved MSL V2 plans. No claim, dispatch or execution method."""

    def __init__(self, database, *, mix, ledger, authorize=None, approve=None, profile=None):
        if type(mix) is not FreeOnlyStudioMix or not isinstance(ledger, StudioG56Ledger):
            raise ConnectionClosed('FREE_ONLY_STUDIO_BACKEND_REQUIRED')
        if not callable(approve):
            raise ConnectionClosed('TRUSTED_PLAN_APPROVAL_REQUIRED')
        limits = dict(PROFILE_LIMITS)
        if profile is not None:
            if (not isinstance(profile, Mapping) or not set(profile) <= set(PROFILE_LIMITS)
                    or any(type(v) is not int or not 0 < v <= PROFILE_LIMITS[k] for k, v in profile.items())):
                raise ConnectionClosed('RESOURCE_PROFILE_MAY_ONLY_LOWER_LIMITS')
            limits.update(profile)
        super().__init__(database, mix=mix, ledger=ledger, authorize=authorize)
        self.approve = approve
        self.limits = limits
        try:
            with self._connect() as db:
                db.execute('''CREATE TABLE IF NOT EXISTS msl_plan_bindings (
                    tenant TEXT NOT NULL, project TEXT NOT NULL, submission_key TEXT NOT NULL,
                    payload_contract TEXT NOT NULL CHECK(payload_contract='musitu.blender.scene.v2'),
                    scene_sha256 TEXT NOT NULL, scene_id TEXT NOT NULL, plan_sha256 TEXT NOT NULL,
                    asset_manifest_sha256 TEXT NOT NULL, estimate_json TEXT NOT NULL,
                    PRIMARY KEY(tenant,project,submission_key))''')
                db.commit()
        except sqlite3.Error:
            raise ConnectionClosed('CONNECTOR_STORAGE_UNAVAILABLE') from None

    # The V1 entry points must never be reachable through the V2 connector.
    def prepare_scene(self, **_):
        raise ConnectionClosed('V1_ENTRY_NOT_AVAILABLE_ON_MSL_CONNECTOR')

    def queue_scene(self, **_):
        raise ConnectionClosed('V1_ENTRY_NOT_AVAILABLE_ON_MSL_CONNECTOR')

    def _plan(self, scene_bytes, expected_scene_sha256, expected_plan_sha256):
        _digest(expected_scene_sha256, 'PAYLOAD_DIGEST_INVALID')
        _digest(expected_plan_sha256, 'PLAN_DIGEST_INVALID')
        if type(scene_bytes) is not bytes or not 0 < len(scene_bytes) <= MAX_BYTES:
            raise ConnectionClosed('SCENE_SIZE_INVALID')
        # Digest first: no untrusted field is interpreted before the bytes are the approved bytes.
        if hashlib.sha256(scene_bytes).hexdigest() != expected_scene_sha256:
            raise ConnectionClosed('PAYLOAD_DIGEST_MISMATCH')
        try:
            plan = compile_scene(scene_bytes)
        except (ValueError, KeyError, TypeError):
            raise ConnectionClosed('SCENE_SCHEMA_INVALID') from None
        if plan['plan_sha256'] != expected_plan_sha256:
            raise ConnectionClosed('PLAN_DIGEST_MISMATCH')
        if plan.get('execution_authorized') is not False:
            raise ConnectionClosed('PLAN_NOT_NONEXECUTABLE')
        estimate = plan['estimate']
        if set(estimate) != set(PROFILE_LIMITS) or any(
                type(estimate[k]) is not int or estimate[k] > self.limits[k] for k in PROFILE_LIMITS):
            raise ConnectionClosed('RESOURCE_PROFILE_EXCEEDED')
        return plan

    def _approved(self, tenant, project, plan_sha256, manifest_sha256):
        try:
            verdict = self.approve(tenant, project, plan_sha256, manifest_sha256)
        except Exception:
            raise ConnectionClosed('PLAN_APPROVAL_UNAVAILABLE') from None
        if verdict is not True:
            raise ConnectionClosed('PLAN_NOT_APPROVED')

    def _binding(self, db, tenant, project, key):
        return db.execute('SELECT scene_sha256,scene_id,plan_sha256,asset_manifest_sha256,estimate_json,payload_contract '
                          'FROM msl_plan_bindings WHERE tenant=? AND project=? AND submission_key=?',
                          (tenant, project, key)).fetchone()

    def prepare_plan(self, *, principal, tenant, studio_project, submission_key, scene_bytes, expected_scene_sha256,
                     expected_plan_sha256, asset_manifest_sha256, mix_job, demand):
        """Bind one approved plan to a zero-cost, non-executable MIX planning hold."""
        _validate_actor(principal, tenant, studio_project, submission_key)
        self._auth(principal, tenant, studio_project, 'PLAN')
        if type(mix_job) is not Job or mix_job.idempotency_key != submission_key or mix_job.division not in SCENE_DIVISIONS:
            raise ConnectionClosed('SCENE_DIVISION_OR_KEY_INVALID')
        if (not isinstance(demand, Mapping) or set(demand) != DIVISIONS
                or any(type(v) is not int or v < 0 for v in demand.values())):
            raise ConnectionClosed('SCENE_DEMAND_INVALID')
        _digest(asset_manifest_sha256, 'ASSET_MANIFEST_DIGEST_INVALID')
        plan = self._plan(scene_bytes, expected_scene_sha256, expected_plan_sha256)
        self._approved(tenant, studio_project, plan['plan_sha256'], asset_manifest_sha256)
        self._require_zero_payable_free_tier()
        fingerprint = hashlib.sha256(json.dumps({
            'base': self._fingerprint(mix_job, demand, expected_scene_sha256, plan['scene_id']),
            'contract': PAYLOAD_CONTRACT, 'plan_sha256': plan['plan_sha256'], 'asset_manifest_sha256': asset_manifest_sha256,
        }, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        mix_key = 'msl-' + hashlib.sha256((tenant + '\0' + studio_project + '\0' + submission_key).encode()).hexdigest()
        estimate_json = json.dumps(plan['estimate'], sort_keys=True, separators=(',', ':'))
        try:
            with self._connect() as db:
                db.execute('BEGIN IMMEDIATE')
                prior = self._read(db, tenant, studio_project, submission_key)
                if prior:
                    binding = self._binding(db, tenant, studio_project, submission_key)
                    if (prior[5] != fingerprint or prior[3] != expected_scene_sha256 or binding is None
                            or binding[2] != plan['plan_sha256'] or binding[3] != asset_manifest_sha256):
                        raise ConnectionClosed('STUDIO_SCENE_IDEMPOTENCY_CONFLICT')
                    if prior[8] == 'PENDING_NO_DISPATCH':
                        raise ConnectionClosed('STUDIO_SCENE_UNRECONCILED_REVIEW_REQUIRED')
                    if prior[11] != 0:
                        raise ConnectionClosed('STUDIO_ZERO_PAYABLE_LEGACY_HOLD_QUARANTINED')
                    return {**self._view(prior, True), 'plan_sha256': binding[2], 'asset_manifest_sha256': binding[3],
                            'payload_contract': binding[5], 'dispatch_authorized': False}
                db.execute('INSERT INTO mix_scene_bindings '
                           '(tenant,project,submission_key,payload_sha256,job_id,fingerprint,mix_key,division,state) '
                           "VALUES(?,?,?,?,?,?,?,?,'PENDING_NO_DISPATCH')",
                           (tenant, studio_project, submission_key, expected_scene_sha256, plan['scene_id'], fingerprint,
                            mix_key, mix_job.division))
                db.execute('INSERT INTO msl_plan_bindings VALUES(?,?,?,?,?,?,?,?,?)',
                           (tenant, studio_project, submission_key, PAYLOAD_CONTRACT, expected_scene_sha256,
                            plan['scene_id'], plan['plan_sha256'], asset_manifest_sha256, estimate_json))
                db.commit()
        except sqlite3.Error:
            raise ConnectionClosed('CONNECTOR_STORAGE_UNAVAILABLE') from None
        # The pending witness is committed. Any failure from here leaves it quarantined.
        route = self.mix.route_offline(replace(mix_job, idempotency_key=mix_key), demand=demand)
        if route.get('cost_held_microusd') != 0:
            raise ConnectionClosed('STUDIO_ZERO_PAYABLE_FREE_TIER_REQUIRED')
        if route.get('state') != 'UNRECONCILED_NO_DISPATCH':
            raise ConnectionClosed('MIX_PLAN_NOT_NONEXECUTABLE')
        try:
            with self._connect() as db:
                db.execute('BEGIN IMMEDIATE')
                row = self._read(db, tenant, studio_project, submission_key)
                if not row or row[8] != 'PENDING_NO_DISPATCH' or row[5] != fingerprint:
                    raise ConnectionClosed('CONNECTOR_PENDING_WITNESS_INVALID')
                db.execute("UPDATE mix_scene_bindings SET state='PLANNED_NO_DISPATCH',model=?,tokens_held=?,"
                           'cost_held_microusd=? WHERE tenant=? AND project=? AND submission_key=?',
                           (route['model'], route['tokens_held'], route['cost_held_microusd'], tenant, studio_project,
                            submission_key))
                row = self._read(db, tenant, studio_project, submission_key)
                db.commit()
        except sqlite3.Error:
            raise ConnectionClosed('CONNECTOR_STORAGE_UNAVAILABLE') from None
        return {**self._view(row, False), 'plan_sha256': plan['plan_sha256'], 'asset_manifest_sha256': asset_manifest_sha256,
                'payload_contract': PAYLOAD_CONTRACT, 'dispatch_authorized': False}

    def queue_plan(self, *, principal, tenant, studio_project, submission_key, scene_bytes, expected_scene_sha256,
                   max_cost_cents, credit_units):
        """Offline queue admission through the UNCHANGED G56 ledger. Cannot claim or dispatch."""
        _validate_actor(principal, tenant, studio_project, submission_key)
        self._auth(principal, tenant, studio_project, 'QUEUE')
        self._require_zero_payable_free_tier()
        _digest(expected_scene_sha256, 'PAYLOAD_DIGEST_INVALID')
        try:
            with self._connect() as db:
                row = self._read(db, tenant, studio_project, submission_key)
                binding = self._binding(db, tenant, studio_project, submission_key)
        except sqlite3.Error:
            raise ConnectionClosed('CONNECTOR_STORAGE_UNAVAILABLE') from None
        if not row or binding is None or row[8] not in ('PLANNED_NO_DISPATCH', 'G56_SOURCE_ONLY_QUEUED'):
            raise ConnectionClosed('MIX_PLAN_UNRECONCILED_OR_MISSING')
        if row[11] != 0:
            raise ConnectionClosed('STUDIO_ZERO_PAYABLE_LEGACY_HOLD_QUARANTINED')
        if binding[5] != PAYLOAD_CONTRACT or row[3] != expected_scene_sha256 or binding[0] != expected_scene_sha256:
            raise ConnectionClosed('PAYLOAD_DIGEST_OR_SCENE_MISMATCH')
        # The connector database alone is not a trust anchor: the binding must be backed by a real
        # zero-payable hold in the planner's own ledger, for the same division, model and tokens.
        try:
            hold = self.mix.reservation(row[6])
        except Exception:
            raise ConnectionClosed('MIX_RESERVATION_MISSING_OR_MISMATCH') from None
        if hold is None or (hold['division'], hold['model'], hold['tokens_held']) != (row[7], row[9], row[10]):
            raise ConnectionClosed('MIX_RESERVATION_MISSING_OR_MISMATCH')
        # Recompile the exact bytes and re-check approval at queue time: an approval can be withdrawn.
        plan = self._plan(scene_bytes, expected_scene_sha256, binding[2])
        if plan['scene_id'] != binding[1] or json.dumps(plan['estimate'], sort_keys=True, separators=(',', ':')) != binding[4]:
            raise ConnectionClosed('PAYLOAD_DIGEST_OR_SCENE_MISMATCH')
        self._approved(tenant, studio_project, binding[2], binding[3])
        # The ledger independently checks the quote, tenant caps, the provider hard cap,
        # the emergency stop, the device and at-most-once submission.
        accepted = self.ledger.submit(tenant=tenant, project=studio_project, submission_key=submission_key,
                                      payload_sha256=expected_scene_sha256, max_cost_cents=max_cost_cents,
                                      credit_units=credit_units, max_attempts=1, device='CPU', gpu_type=None)
        try:
            with self._connect() as db:
                db.execute('BEGIN IMMEDIATE')
                row = self._read(db, tenant, studio_project, submission_key)
                if not row or row[3] != expected_scene_sha256:
                    raise ConnectionClosed('CONNECTOR_QUEUE_WITNESS_UNAVAILABLE')
                if row[12] is not None and row[12] != accepted['id']:
                    raise ConnectionClosed('CONNECTOR_QUEUE_IDENTITY_CONFLICT')
                db.execute("UPDATE mix_scene_bindings SET state='G56_SOURCE_ONLY_QUEUED', g56_job_id=? "
                           'WHERE tenant=? AND project=? AND submission_key=?',
                           (accepted['id'], tenant, studio_project, submission_key))
                db.commit()
        except sqlite3.Error:
            raise ConnectionClosed('CONNECTOR_STORAGE_UNAVAILABLE') from None
        return {**accepted, 'payload_contract': PAYLOAD_CONTRACT, 'plan_sha256': binding[2],
                'asset_manifest_sha256': binding[3], 'dispatch_authorized': False}

    def binding(self, *, principal, tenant, studio_project, submission_key):
        """Authorized read of what was bound; used to tie later artifact evidence to the admission."""
        _validate_actor(principal, tenant, studio_project, submission_key)
        self._auth(principal, tenant, studio_project, 'READ')
        try:
            with self._connect() as db:
                row = self._read(db, tenant, studio_project, submission_key)
                binding = self._binding(db, tenant, studio_project, submission_key)
        except sqlite3.Error:
            raise ConnectionClosed('CONNECTOR_STORAGE_UNAVAILABLE') from None
        if not row or binding is None:
            raise ConnectionClosed('MIX_PLAN_UNRECONCILED_OR_MISSING')
        return {**self._view(row, True), 'g56_job_id': row[12], 'scene_id': binding[1], 'plan_sha256': binding[2],
                'asset_manifest_sha256': binding[3], 'estimate': json.loads(binding[4]), 'payload_contract': binding[5],
                'dispatch_authorized': False}
