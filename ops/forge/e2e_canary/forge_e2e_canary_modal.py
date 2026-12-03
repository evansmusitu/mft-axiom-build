"""Isolated MUSITU FORGE end-to-end qualification backend on Modal (single-writer).

Same verified runtime bytes as the private pilot V4 (ops/foundry_forge_modal_pilot_v4.py
at ea7070ad), optionally with the custody app layer overlaid from a pinned public
musitu_forge commit (recorded in the runtime manifest), but with its own app, its own
state volume and its own signing keys, so qualification never touches the pilot's
custody chain. Enrollment here is SYNTHETIC qualification data only: it grants no
field, rights or evaluation standing and is revoked at the end of the run.

Single writer: the relay, the custody server process and every administrative custody
operation run in ONE container (one class, max_containers=1). A Modal Volume only
shows another container's commits after a reload, which only happens at container
start, so an enrollment or revocation committed from a separate function container is
invisible to a running backend (observed live on 2026-12-03, runs 47050465281,
47051105433, 47052680547). Administrative methods here change the same filesystem
view the custody server reads, so revocation takes effect on the next request.
Owner-authorized FORGE-only operation; production_authorized stays false.
"""
import base64
import hashlib
import importlib.metadata
import json
import os
import pathlib
import platform
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

import modal

APP_NAME = '__FORGE_E2E_APP_NAME__'
VOLUME_NAME = '__FORGE_E2E_VOLUME_NAME__'
SOURCE_COMMIT = 'f0e805ae298b4720f9263dc15d10f4864b385669'
PROTOCOL_DIGEST = 'c9fe2c0dcbc51ed7329aeea8b8d9985c0ccfc70123ac181c755285f1a0fbf3de'
STATE_ROOT = pathlib.Path('/var/lib/musitu-forge')
RUNTIME_ROOT = pathlib.Path('/opt/forge/runtime')
ASSIGNMENT_KEY_ID = 'forge-assignment-e2e-canary-v1'
RECEIPT_KEY_ID = 'forge-receipt-e2e-canary-v1'
SYNTHETIC_ORG = 'musitu-qualification-synthetic'
SYNTHETIC_STATEMENT = (
    'MUSITU FORGE synthetic end-to-end qualification identity. Not a field partner, '
    'technician, site or equipment. Grants no rights, evaluation, training or '
    'redistribution standing. Never admitted to any dataset.'
)

image = (
    modal.Image.debian_slim(python_version='3.12')
    .pip_install(
        'cffi==2.1.1',
        'cryptography==50.0.1',
        'pycparser==3.0',
        'fastapi==0.128.2',
        'httpx==0.28.1',
        'uvicorn==0.38.0',
    )
    .add_local_dir('runtime', str(RUNTIME_ROOT), copy=True)
)
state = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)
app = modal.App(APP_NAME, include_source=True)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _write_private_key(path: pathlib.Path) -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    os.chmod(path, 0o600)


def _public_key_record(path: pathlib.Path, key_id: str) -> dict:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise TypeError('e2e_signing_key_not_ed25519')
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return {'key_id': key_id, 'public_key_base64': base64.b64encode(raw).decode('ascii'),
            'public_key_sha256': hashlib.sha256(raw).hexdigest()}


def _write_private_json(path: pathlib.Path, value: dict) -> None:
    temporary = path.with_name('.tmp-' + uuid.uuid4().hex)
    temporary.write_text(json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n', encoding='utf-8')
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def _initialize_state() -> dict:
    STATE_ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(STATE_ROOT, 0o700)
    for name in ('custody', 'sessions', 'uploads', 'keys'):
        p = STATE_ROOT / name
        p.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(p, 0o700)
    registry = STATE_ROOT / 'activation_registry.json'
    if not registry.exists():
        _write_private_json(registry, {'schema': 'musitu.forge.activation_registry.v1', 'activations': []})
    elif registry.is_symlink() or not registry.is_file():
        raise RuntimeError('activation_registry_invalid')
    os.chmod(registry, 0o600)
    assignment = STATE_ROOT / 'keys' / 'assignment.pem'
    receipt = STATE_ROOT / 'keys' / 'receipt.pem'
    for key_path in (assignment, receipt):
        if not key_path.exists():
            _write_private_key(key_path)
        if key_path.is_symlink() or not key_path.is_file():
            raise RuntimeError('e2e_signing_key_invalid')
        os.chmod(key_path, 0o600)
    identity_path = STATE_ROOT / 'deployment_identity.json'
    if not identity_path.exists():
        _write_private_json(identity_path, {'schema': 'musitu.forge.e2e_canary_state_identity.v1',
                                            'state_id': str(uuid.uuid4()), 'volume': VOLUME_NAME,
                                            'source_commit_at_creation': SOURCE_COMMIT,
                                            'synthetic_qualification_only': True, 'production_authorized': False})
    identity = json.loads(identity_path.read_text(encoding='utf-8'))
    return {'identity': identity, 'assignment': _public_key_record(assignment, ASSIGNMENT_KEY_ID),
            'receipt': _public_key_record(receipt, RECEIPT_KEY_ID)}


def _backend_env() -> dict:
    env = dict(os.environ)
    env.update({
        'PYTHONPATH': str(RUNTIME_ROOT),
        'FORGE_QUALIFIED_CORE_ROOT': str(RUNTIME_ROOT),
        'FORGE_QUALIFIED_CORE_FIELD_PILOT_SHA256': '70e87784d402ca8ecbb1d34dd82bd5ad8f041612f30fec7e697da8e6bcfa3ca0',
        'FORGE_QUALIFIED_CORE_REVIEW_FIELD_PILOT_SHA256': '128f6e0dc78ece85b8c001d726f14d48dc4c635afe4b4ede6575fb201fe6f695',
        'FORGE_QUALIFIED_CORE_REVIEW_FIELD_DATASET_SHA256': '28d4e15f483080576b31474a10746fb025e94ddfa99fa77c1ed04283341c311d',
        'FORGE_QUALIFIED_CORE_FIELD_DATASET_SHA256': '28d4e15f483080576b31474a10746fb025e94ddfa99fa77c1ed04283341c311d',
        'FORGE_QUALIFIED_CORE_FAULT_FIELD_PILOT_SHA256': '128f6e0dc78ece85b8c001d726f14d48dc4c635afe4b4ede6575fb201fe6f695',
        'FORGE_RELEASE_ROOT': str(RUNTIME_ROOT),
        'FORGE_PROTOCOL_DIGEST': PROTOCOL_DIGEST,
        'FORGE_FIELD_CUSTODY_ROOT': str(STATE_ROOT / 'custody'),
        'FORGE_ACTIVATION_REGISTRY': str(STATE_ROOT / 'activation_registry.json'),
        'FORGE_SESSION_STATE_ROOT': str(STATE_ROOT / 'sessions'),
        'FORGE_UPLOAD_STATE_ROOT': str(STATE_ROOT / 'uploads'),
        'FORGE_ASSIGNMENT_SIGNING_KEY_ID': ASSIGNMENT_KEY_ID,
        'FORGE_ASSIGNMENT_SIGNING_KEY_FILE': str(STATE_ROOT / 'keys' / 'assignment.pem'),
        'FORGE_RECEIPT_SIGNING_KEY_ID': RECEIPT_KEY_ID,
        'FORGE_RECEIPT_SIGNING_KEY_FILE': str(STATE_ROOT / 'keys' / 'receipt.pem'),
        'FORGE_BIND_HOST': '127.0.0.1',
        'FORGE_BIND_PORT': '8787',
    })
    return env


def _custody_store():
    if str(RUNTIME_ROOT) not in sys.path:
        sys.path.insert(0, str(RUNTIME_ROOT))
    from core.forge1 import field_pilot_custody as custody
    return custody, custody.FieldPilotCustodyStore(STATE_ROOT / 'custody')


@app.cls(image=image, min_containers=0, max_containers=1, scaledown_window=120, timeout=900,
         volumes={str(STATE_ROOT): state})
@modal.concurrent(max_inputs=32)
class ForgeCustody:
    @modal.enter()
    def start(self) -> None:
        state.reload()
        self.keys = _initialize_state()
        state.commit()
        self.lock = threading.Lock()  # serializes administrative custody writes in this container
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.proc = subprocess.Popen([sys.executable, '-m', 'apps.musitu_forge_custody_server'], env=_backend_env())
        for _ in range(240):
            if self.proc.poll() is not None:
                raise RuntimeError(f'custody_server_exited_{self.proc.returncode}')
            try:
                with urllib.request.urlopen('http://127.0.0.1:8787/v1/health', timeout=2) as response:
                    if response.status == 200 and json.loads(response.read()).get('production_authorized') is False:
                        return
            except Exception:
                pass
            time.sleep(0.25)
        self.proc.terminate()
        raise RuntimeError('custody_server_not_ready')

    @modal.exit()
    def stop(self) -> None:
        proc = getattr(self, 'proc', None)
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except Exception:
                proc.kill()
        state.commit()

    @modal.asgi_app(requires_proxy_auth=True)
    def web(self):
        import httpx
        from fastapi import FastAPI, Request, Response

        api = FastAPI()

        @api.api_route('/{path:path}', methods=['GET', 'POST', 'PUT', 'OPTIONS', 'HEAD', 'DELETE', 'PATCH'])
        async def relay(path: str, request: Request):
            body = await request.body()
            headers = {k: v for k, v in request.headers.items()
                       if k.lower() not in {'host', 'modal-key', 'modal-secret', 'content-length'}}
            async with httpx.AsyncClient(timeout=120, follow_redirects=False) as client:
                upstream = await client.request(request.method, 'http://127.0.0.1:8787/' + path,
                                                params=request.query_params, headers=headers, content=body)
            if request.method in {'POST', 'PUT', 'PATCH', 'DELETE'}:
                state.commit()
            out = {k: v for k, v in upstream.headers.items()
                   if k.lower() not in {'connection', 'transfer-encoding', 'content-length', 'server'}}
            return Response(content=upstream.content, status_code=upstream.status_code, headers=out, media_type=None)

        return api

    @modal.method()
    def container_identity(self) -> dict:
        return {'task_id': os.environ.get('MODAL_TASK_ID', ''), 'server_pid': self.proc.pid,
                'server_running': self.proc.poll() is None, 'container_started_at': self.started_at}

    @modal.method()
    def admin_probe(self) -> dict:
        manifest = json.loads((RUNTIME_ROOT / 'FORGE_PRIVATE_RUNTIME_MANIFEST.json').read_text())
        bad = [item['path'] for item in manifest['files']
               if not (RUNTIME_ROOT / item['path']).is_file()
               or len((RUNTIME_ROOT / item['path']).read_bytes()) != item['size']
               or hashlib.sha256((RUNTIME_ROOT / item['path']).read_bytes()).hexdigest() != item['sha256']]
        return {'schema': 'musitu.forge.e2e_canary_probe.v2', 'source_commit': SOURCE_COMMIT,
                'app_layer_overlay': manifest.get('app_layer_overlay'), 'source_manifest_ok': not bad,
                'bad_files': bad, 'protocol_digest': PROTOCOL_DIGEST, 'python': platform.python_version(),
                'machine': platform.machine(), 'libc': platform.libc_ver(),
                'packages': {n: importlib.metadata.version(n) for n in ('cryptography', 'cffi', 'pycparser', 'fastapi', 'httpx', 'uvicorn')},
                'persistent_state': self.keys['identity'], 'assignment_authority': self.keys['assignment'],
                'receipt_authority': self.keys['receipt'], 'production_authorized': False}

    @modal.method()
    def admin_enroll(self, rows: list) -> dict:
        """Record synthetic qualification identities and activation-code digests only."""
        with self.lock:
            custody, store = _custody_store()
            now = datetime.now(timezone.utc)
            statement_sha = _sha(SYNTHETIC_STATEMENT)
            if SYNTHETIC_ORG not in store.active_partner_ids:
                store.enroll_partner(custody.PartnerEnrollmentEvidence(
                    organization_id=SYNTHETIC_ORG,
                    legal_name='MUSITU INTERNAL QUALIFICATION - SYNTHETIC, NOT A FIELD PARTNER',
                    agreement_reference='SYNTHETIC-E2E-QUALIFICATION-NO-RIGHTS',
                    agreement_sha256=statement_sha,
                    rights_template_version='synthetic-e2e-qualification-v1',
                    agreement_effective_at=now.isoformat(),
                    authorized_signatory_reference='none:synthetic-qualification',
                    evaluation_permission=True,  # required by the V9 validator; no dataset admission is configured here
                    training_permission=False,
                    redistribution_permission=False,
                    retention_terms='Isolated qualification volume; never admitted to any dataset.',
                    revocation_terms='Revoked at the end of the qualification run.',
                ))
            registry_path = STATE_ROOT / 'activation_registry.json'
            registry = json.loads(registry_path.read_text(encoding='utf-8'))
            enrolled = []
            for row in rows:
                tech = row['technician_id']
                store.enroll_technician(custody.TechnicianEnrollmentEvidence(
                    technician_id=tech, organization_id=SYNTHETIC_ORG,
                    qualification_reference='synthetic-e2e-qualification', qualification_sha256=statement_sha,
                    qualification_scope=('synthetic_e2e_only',),
                    safety_acknowledgement_reference='synthetic-e2e-qualification', safety_acknowledgement_sha256=statement_sha,
                    capture_training_completed_at=now.isoformat(), device_id=tech + '-device'))
                store.assign_capture(custody.CaptureAssignmentEvidence(
                    assignment_id=row['assignment_id'], organization_id=SYNTHETIC_ORG, technician_id=tech,
                    site_id='qual-site-synthetic', equipment_instance_id='qual-equipment-synthetic',
                    manufacturer='SYNTHETIC', model='E2E-QUALIFICATION', protocol_digest=PROTOCOL_DIGEST,
                    assigned_at=now.isoformat()), required_protocol_digest=PROTOCOL_DIGEST)
                registry['activations'].append({'activation_code_sha256': row['activation_code_sha256'], 'technician_id': tech,
                                                'not_after': (now + timedelta(hours=2)).isoformat()})
                enrolled.append(tech)
            _write_private_json(registry_path, registry)
            state.commit()
            return {'enrolled_technicians': enrolled, 'snapshot': store.snapshot(), 'verify_problems': list(store.verify()),
                    'task_id': os.environ.get('MODAL_TASK_ID', '')}

    @modal.method()
    def admin_revoke_partner(self) -> dict:
        with self.lock:
            _, store = _custody_store()
            if store.partner_is_active(SYNTHETIC_ORG):
                store.revoke_partner(SYNTHETIC_ORG, revocation_reference='end-of-e2e-qualification',
                                     reason='synthetic qualification identity retired')
            state.commit()
            return {'snapshot': store.snapshot(), 'verify_problems': list(store.verify()),
                    'task_id': os.environ.get('MODAL_TASK_ID', '')}

    @modal.method()
    def admin_snapshot(self) -> dict:
        _, store = _custody_store()
        return {'snapshot': store.snapshot(), 'verify_problems': list(store.verify()),
                'task_id': os.environ.get('MODAL_TASK_ID', '')}
