"""MUSITU Studio-only MIX -> existing Gate 5/6 *source-only* backend.

The only accepted Blender input is an immutable, externally approved declarative
``musitu.blender.job.v1`` JSON file. MIX chooses a model for planning evidence;
it NEVER supplies executable Python or bypasses the existing G56 ledger,
financial gate, emergency stop, worker isolation or independently approved
provider quota. This module has no Gemini, Blender, Modal or network transport.

The connector database is a single-writer local prototype, NOT a hosted
transactional system. A crash between separate MIX/G56 databases is
fail-closed, never an invitation to retry unbilled work. Do not deploy it as a
service or infer Gate 5/6 release acceptance from its tests.
"""
from __future__ import annotations

from dataclasses import replace
from collections.abc import Mapping
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

from musitu_studio.mix.engine import StudioMix, Job, DIVISIONS, MixClosed, ProviderEvidence, SECRET_NAME
from musitu_studio.gates56.ledger import StudioG56Ledger, GateClosed
from musitu_studio.studio.job_schema import MAX_JOB_BYTES, load_job

SCENE_DIVISIONS=frozenset({
    'scene_planning', 'blender_code_generation', 'geometry_spatial_intelligence',
    'animation_simulation', 'rendering_optimization'
})
_SAFE_ID=re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\Z')
_SHA=re.compile(r'[0-9a-f]{64}\Z')


class ConnectionClosed(RuntimeError):
    """No permission to bypass any Studio gate; never includes secret content."""


def _validate_actor(principal, tenant, project, key):
    if (not all(type(s) is str and _SAFE_ID.fullmatch(s)
                for s in (principal,tenant,project,key))
            or project.lower() in ('axiom','whatsapp','store-v2','mail-fabric')):
        raise ConnectionClosed('STUDIO_ONLY_IDENTITY_REQUIRED')


def _approved_scene(path, expected):
    if type(expected) is not str or not _SHA.fullmatch(expected):
        raise ConnectionClosed('PAYLOAD_DIGEST_INVALID')
    try:
        p=Path(path).absolute()
        if any(x.is_symlink() for x in (p,*p.parents)) or not p.is_file():
            raise ConnectionClosed('IMMUTABLE_SCENE_REQUIRED')
        if not 1 <= p.stat().st_size <= MAX_JOB_BYTES:
            raise ConnectionClosed('SCENE_SIZE_INVALID')
        # Verify digest before interpreting any untrusted scene fields.
        h=hashlib.sha256()
        with p.open('rb') as f:
            for chunk in iter(lambda: f.read(65536),b''):
                h.update(chunk)
        if h.hexdigest() != expected:
            raise ConnectionClosed('PAYLOAD_DIGEST_MISMATCH')
        try:
            parsed=load_job(p)
        except (ValueError,KeyError,TypeError,UnicodeError,json.JSONDecodeError):
            raise ConnectionClosed('SCENE_SCHEMA_INVALID') from None
        # Double-check source has not changed between digest and validation.
        if hashlib.sha256(p.read_bytes()).hexdigest() != expected:
            raise ConnectionClosed('PAYLOAD_DIGEST_MISMATCH')
        return parsed
    except ConnectionClosed:
        raise
    except (OSError,UnicodeError,TypeError,ValueError):
        raise ConnectionClosed('IMMUTABLE_SCENE_UNAVAILABLE') from None


class StudioMixGate56Connector:
    """Only connects verified planning holds to an already-gated local queue.

    ``authorize`` MUST be a trusted server-controlled identity/ACL adapter.
    For test fixtures, the offline G56 ledger still requires its own separate
    financial guard, price quote, control state and tenant configuration.
    There are no methods for model calls, worker claims or Blender execution.
    """
    def __init__(self, database, *, mix, ledger, authorize=None):
        if not isinstance(mix,StudioMix) or not isinstance(ledger,StudioG56Ledger):
            raise ConnectionClosed('EXISTING_STUDIO_BACKEND_REQUIRED')
        if not callable(authorize):
            raise ConnectionClosed('TRUSTED_STUDIO_AUTH_REQUIRED')
        self.db=str(database)
        self.mix=mix
        self.ledger=ledger
        self.authorize=authorize
        p=Path(database).absolute()
        if p.is_symlink() or any(x.is_symlink() for x in p.parents):
            raise ConnectionClosed('CONNECTOR_STORAGE_UNSAFE')
        p.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        try:
            with self._connect() as db:
                db.execute('''CREATE TABLE IF NOT EXISTS mix_scene_bindings (
                    tenant TEXT NOT NULL, project TEXT NOT NULL,
                    submission_key TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    mix_key TEXT NOT NULL,
                    division TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN
                        ('PENDING_NO_DISPATCH','PLANNED_NO_DISPATCH','G56_SOURCE_ONLY_QUEUED')),
                    model TEXT,
                    tokens_held INTEGER,
                    cost_held_microusd INTEGER,
                    g56_job_id TEXT,
                    PRIMARY KEY(tenant,project,submission_key)
                )''')
                db.commit()
        except sqlite3.Error:
            raise ConnectionClosed('CONNECTOR_STORAGE_UNAVAILABLE') from None

    @contextmanager
    def _connect(self):
        db=sqlite3.connect(self.db,timeout=10,isolation_level=None)
        try:
            db.execute('PRAGMA busy_timeout=10000')
            yield db
        finally:
            db.close()

    def _auth(self,principal,tenant,project,action):
        try:
            permitted=self.authorize(principal,tenant,project,action)
        except Exception:
            raise ConnectionClosed('STUDIO_AUTH_UNAVAILABLE') from None
        if permitted is not True:
            raise ConnectionClosed('STUDIO_NOT_AUTHORIZED')

    def _require_zero_payable_free_tier(self):
        """Current owner veto. Prevent paid plans before any Studio admission.

        A trusted backend, not a client request, must supply provider evidence.
        This check is additive to MIX's original freshness and capability checks.
        Production still requires independent provider and finance attestations.
        """
        try:
            provider=self.mix.read_provider()
            now=self.mix.now()
        except Exception:
            raise ConnectionClosed('STUDIO_FREE_EVIDENCE_UNAVAILABLE') from None
        if (type(provider) is not ProviderEvidence
                or not self.mix._fresh(provider, now)
                or provider.project_id != self.mix.project_id
                or provider.project_number != self.mix.project_number
                or provider.credential_secret_name != SECRET_NAME
                or provider.key_project_verified is not True
                or provider.studio_dedicated_verified is not True
                or provider.tier != 'FREE'
                or type(provider.spend_limit_microusd) is not int
                or type(provider.spend_to_date_microusd) is not int
                or provider.spend_limit_microusd != 0
                or provider.spend_to_date_microusd != 0):
            raise ConnectionClosed('STUDIO_ZERO_PAYABLE_FREE_TIER_REQUIRED')
        return provider

    @staticmethod
    def _fingerprint(mix_job,demand,payload_sha256,job_id):
        return hashlib.sha256(json.dumps({
            'division':mix_job.division,'input':mix_job.input_tokens_ceiling,
            'output':mix_job.output_tokens_ceiling,
            'required_tools':sorted(mix_job.required_tools),
            'extra_capabilities':sorted(mix_job.extra_capabilities),
            'demand':dict(sorted(demand.items())),
            'payload_sha256':payload_sha256,'job_id':job_id
        },sort_keys=True,separators=(',',':')).encode()).hexdigest()

    @staticmethod
    def _view(row,replayed):
        return {'tenant':row[0],'studio_project':row[1],
                'submission_key':row[2], 'payload_sha256':row[3],
                'job_id':row[4], 'division':row[7], 'state':row[8],
                'model':row[9], 'tokens_held':row[10],
                'cost_held_microusd':row[11], 'replayed':replayed}

    def _read(self, db, tenant,project,key):
        return db.execute('SELECT * FROM mix_scene_bindings WHERE '
                          'tenant=? AND project=? AND submission_key=?',
                          (tenant,project,key)).fetchone()

    def prepare_scene(self, *, principal,tenant,studio_project,submission_key,
                      scene_path,expected_sha256,mix_job,demand):
        _validate_actor(principal,tenant,studio_project,submission_key)
        self._auth(principal,tenant,studio_project,'PLAN')
        if type(mix_job) is not Job or mix_job.idempotency_key != submission_key or mix_job.division not in SCENE_DIVISIONS:
            raise ConnectionClosed('SCENE_DIVISION_OR_KEY_INVALID')
        if (not isinstance(demand,Mapping) or set(demand)!=DIVISIONS or any(
                type(v) is not int or v < 0 for v in demand.values())):
            raise ConnectionClosed('SCENE_DEMAND_INVALID')
        scene=_approved_scene(scene_path,expected_sha256)
        self._require_zero_payable_free_tier()
        fingerprint=self._fingerprint(mix_job,demand,expected_sha256,scene['job_id'])
        mix_key='mix-'+hashlib.sha256(
            (tenant+'\0'+studio_project+'\0'+submission_key).encode()).hexdigest()
        try:
            with self._connect() as db:
                db.execute('BEGIN IMMEDIATE')
                prior=self._read(db,tenant,studio_project,submission_key)
                if prior:
                    if prior[5] != fingerprint or prior[3] != expected_sha256:
                        raise ConnectionClosed('STUDIO_SCENE_IDEMPOTENCY_CONFLICT')
                    if prior[8] == 'PENDING_NO_DISPATCH':
                        raise ConnectionClosed('STUDIO_SCENE_UNRECONCILED_REVIEW_REQUIRED')
                    if prior[11] != 0:
                        raise ConnectionClosed('STUDIO_ZERO_PAYABLE_LEGACY_HOLD_QUARANTINED')
                    return self._view(prior,True)
                db.execute('INSERT INTO mix_scene_bindings '
                           '(tenant,project,submission_key,payload_sha256,job_id,fingerprint,mix_key,division,state) '
                           "VALUES(?,?,?,?,?,?,?,?,'PENDING_NO_DISPATCH')",
                           (tenant,studio_project,submission_key,expected_sha256,
                            scene['job_id'],fingerprint,mix_key,mix_job.division))
                db.commit()
        except sqlite3.Error:
            raise ConnectionClosed('CONNECTOR_STORAGE_UNAVAILABLE') from None
        # The pending witness is already committed. Any failure leaves it
        # quarantined; do not release/retry an uncertain local MIX hold.
        route=self.mix.route_offline(replace(mix_job,idempotency_key=mix_key),demand=demand)
        if route.get('cost_held_microusd') != 0:
            raise ConnectionClosed('STUDIO_ZERO_PAYABLE_FREE_TIER_REQUIRED')
        if route.get('state')!='UNRECONCILED_NO_DISPATCH':
            raise ConnectionClosed('MIX_PLAN_NOT_NONEXECUTABLE')
        try:
            with self._connect() as db:
                db.execute('BEGIN IMMEDIATE')
                row=self._read(db,tenant,studio_project,submission_key)
                if not row or row[8]!='PENDING_NO_DISPATCH' or row[5]!=fingerprint:
                    raise ConnectionClosed('CONNECTOR_PENDING_WITNESS_INVALID')
                db.execute("UPDATE mix_scene_bindings SET state='PLANNED_NO_DISPATCH',"
                           'model=?,tokens_held=?,cost_held_microusd=? '
                           'WHERE tenant=? AND project=? AND submission_key=?',
                           (route['model'],route['tokens_held'],route['cost_held_microusd'],
                            tenant,studio_project,submission_key))
                row=self._read(db,tenant,studio_project,submission_key)
                db.commit()
                return self._view(row,False)
        except sqlite3.Error:
            raise ConnectionClosed('CONNECTOR_STORAGE_UNAVAILABLE') from None

    def queue_scene(self,*,principal,tenant,studio_project,submission_key,
                    scene_path,expected_sha256,max_cost_cents,credit_units):
        """Offline queue admission only; independently gated by StudioG56Ledger.

        It cannot claim a worker or dispatch a model/Blender. A deployed
        implementation must replace all 3 local ledgers with a reviewed
        transactional service and reconcile provider usage first.
        """
        _validate_actor(principal,tenant,studio_project,submission_key)
        self._auth(principal,tenant,studio_project,'QUEUE')
        self._require_zero_payable_free_tier()
        scene=_approved_scene(scene_path,expected_sha256)
        try:
            with self._connect() as db:
                row=self._read(db,tenant,studio_project,submission_key)
                if not row or row[8] not in ('PLANNED_NO_DISPATCH','G56_SOURCE_ONLY_QUEUED'):
                    raise ConnectionClosed('MIX_PLAN_UNRECONCILED_OR_MISSING')
                if row[11] != 0:
                    raise ConnectionClosed('STUDIO_ZERO_PAYABLE_LEGACY_HOLD_QUARANTINED')
                if row[3]!=expected_sha256 or row[4]!=scene['job_id']:
                    raise ConnectionClosed('PAYLOAD_DIGEST_OR_SCENE_MISMATCH')
        except sqlite3.Error:
            raise ConnectionClosed('CONNECTOR_STORAGE_UNAVAILABLE') from None
        # G56 separately checks the real quote, tenant caps, hard provider cap,
        # emergency kill-switch, device and at-most-once queue submission.
        accepted=self.ledger.submit(tenant=tenant,project=studio_project,
            submission_key=submission_key,payload_sha256=expected_sha256,
            max_cost_cents=max_cost_cents,credit_units=credit_units,
            max_attempts=1,device='CPU',gpu_type=None)
        try:
            with self._connect() as db:
                db.execute('BEGIN IMMEDIATE')
                row=self._read(db,tenant,studio_project,submission_key)
                if not row or row[3]!=expected_sha256:
                    raise ConnectionClosed('CONNECTOR_QUEUE_WITNESS_UNAVAILABLE')
                if row[12] is not None and row[12]!=accepted['id']:
                    raise ConnectionClosed('CONNECTOR_QUEUE_IDENTITY_CONFLICT')
                db.execute("UPDATE mix_scene_bindings SET state='G56_SOURCE_ONLY_QUEUED', g56_job_id=? "
                           'WHERE tenant=? AND project=? AND submission_key=?',
                           (accepted['id'],tenant,studio_project,submission_key))
                db.commit()
        except sqlite3.Error:
            raise ConnectionClosed('CONNECTOR_STORAGE_UNAVAILABLE') from None
        return accepted
