"""Host-side MSL V2 native qualification runner. Local, single-use, fail-closed.

This is NOT a worker, queue consumer or dispatch path, and it is not wired to
MIX or the Gate 5/6 ledger. It exists so that an explicitly authorized operator
can execute one approved MSL V2 scene on the pinned official Blender binary on
a local CPU and obtain independently verified artifacts.

Preconditions, all enforced before any process starts:
* an explicit authorization record for exactly this scope (local CPU only);
* the pinned official Blender executable digest (optionally the whole tree);
* the exact approved scene bytes, re-validated by the existing MSL compiler;
* a fresh run directory; nothing is reused or overwritten.

The Blender processes run in new user, network, PID, IPC and UTS namespaces
with a sanitized environment, CPU-time and file-size limits, a wall-clock
timeout and process-group kill. That is local hardening, not a certified
production sandbox: no cgroup memory/PID quota is applied here.
"""
import hashlib
import json
import os
import platform
import re
import resource
import signal
import subprocess
import time
from pathlib import Path

from . import verify
from ..msl_v2.compile_plan import compile_scene
from ..msl_v2.parse import MAX_BYTES

RECEIPT_SCHEMA = 'musitu.blender.worker-receipt.v2'
AUTHORIZATION_SCHEMA = 'musitu.studio.native-authorization.v1'
SHA256 = re.compile(r'[0-9a-f]{64}')
HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parents[2]


class NativeClosed(RuntimeError):
    """Refusal before any native process is started. Never contains secrets."""


def load_profile():
    profile = json.loads((HERE / 'profile.json').read_text())
    if (profile.get('schema') != 'musitu.studio.native-profile.v1' or profile.get('device') != 'CPU'
            or profile.get('gate5') != 'OPEN' or profile.get('gate6') != 'OPEN' or profile.get('release') != 'NO_GO'):
        raise NativeClosed('NATIVE_PROFILE_INVALID')
    return profile


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def installation_digest(root):
    """Tree digest of an extracted Blender archive, as defined in profile.json."""
    root = Path(root)
    lines = []
    files = size = 0
    for directory, names, filenames in os.walk(root):
        names.sort()
        for name in sorted(filenames):
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                lines.append((relative, 'symlink:' + os.readlink(path)))
                continue
            lines.append((relative, sha256_file(path)))
            files += 1
            size += path.stat().st_size
    lines.sort()
    text = ''.join(digest + '  ' + relative + '\n' for relative, digest in lines)
    return {'tree_sha256': hashlib.sha256(text.encode()).hexdigest(), 'tree_files': files, 'tree_bytes': size}


def authorization(reference_sha256):
    """Build the record a trusted operator passes to ``execute``.

    ``reference_sha256`` is the digest of the private owner authorization; the
    private text itself never enters a receipt or the repository.
    """
    profile = load_profile()
    return {'schema': AUTHORIZATION_SCHEMA, 'scope': profile['authorization_scope'],
            'blender_release': profile['blender']['release'], 'device': 'CPU', 'reference_sha256': reference_sha256}


def _authorized(record, profile):
    if (type(record) is not dict or set(record) != {'schema', 'scope', 'blender_release', 'device', 'reference_sha256'}
            or record['schema'] != AUTHORIZATION_SCHEMA or record['scope'] != profile['authorization_scope']
            or record['blender_release'] != profile['blender']['release'] or record['device'] != 'CPU'
            or type(record['reference_sha256']) is not str or not SHA256.fullmatch(record['reference_sha256'])):
        raise NativeClosed('NATIVE_EXECUTION_NOT_AUTHORIZED')


def _limits(seconds, threads, max_bytes):
    def apply():
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_FSIZE, (max_bytes, max_bytes))
        cpu = seconds * threads + 30
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    return apply


def _kill_group(pid):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, sig)
        except ProcessLookupError:
            return
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.killpg(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)


def _run(argv, *, env, cwd, log, timeout, limits):
    """One isolated child tree, reaped with its own resource usage.

    Returns (exit code or None on timeout, wall seconds, cpu seconds, peak RSS KiB).
    """
    started = time.monotonic()
    with open(log, 'xb') as sink:
        process = subprocess.Popen(argv, env=env, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=sink,
                                   stderr=subprocess.STDOUT, start_new_session=True, preexec_fn=limits)
        timed_out = False
        while True:
            pid, status, usage = os.wait4(process.pid, os.WNOHANG)
            if pid:
                break
            if time.monotonic() - started > timeout:
                timed_out = True
                _kill_group(process.pid)
                pid, status, usage = os.wait4(process.pid, 0)
                break
            time.sleep(0.02)
        code = os.waitstatus_to_exitcode(status)
        process.returncode = code
    return (None if timed_out else code, round(time.monotonic() - started, 4),
            round(usage.ru_utime + usage.ru_stime, 4), usage.ru_maxrss)


def execute(scene_path, expected_sha256, output_root, blender_root, *, authorization, verify_tree=False,
            timeout_seconds=None, mesh_binding=None):
    """Run one approved scene natively and verify it independently. Returns the receipt.

    Raises NativeClosed if a precondition fails (nothing is started). After a
    process has started, failures are recorded in a FAILED receipt instead.
    """
    profile = load_profile()
    _authorized(authorization, profile)
    timeout = profile['timeout_seconds'] if timeout_seconds is None else timeout_seconds
    if type(timeout) is not int or not 1 <= timeout <= profile['timeout_seconds']:
        raise NativeClosed('NATIVE_TIMEOUT_INVALID')
    if type(expected_sha256) is not str or not SHA256.fullmatch(expected_sha256):
        raise NativeClosed('SCENE_DIGEST_INVALID')
    scene_path = Path(scene_path).absolute()
    if scene_path.is_symlink() or not scene_path.is_file() or not 0 < scene_path.stat().st_size <= MAX_BYTES:
        raise NativeClosed('SCENE_FILE_INVALID')
    raw = scene_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise NativeClosed('SCENE_DIGEST_MISMATCH')
    try:
        plan = compile_scene(raw)
    except ValueError:
        raise NativeClosed('SCENE_NOT_VALID_MSL') from None
    if verify.fractional_animated(plan):
        raise NativeClosed('NATIVE_FRACTIONAL_FPS_ANIMATION_UNSUPPORTED')
    binding_bytes = None
    if mesh_binding is not None:
        # Optional mesh bindings are re-derived from their own arrays before anything starts.
        from ..asset_intelligence import mesh_binding as binding_rules
        from ..msl_v2.normalize import canonical
        try:
            binding_rules.check(raw, mesh_binding)
            binding_bytes = canonical(mesh_binding)
        except (ValueError, TypeError, ArithmeticError, KeyError, RecursionError):
            raise NativeClosed('MESH_BINDING_INVALID') from None

    blender_root = Path(blender_root).absolute()
    binary = blender_root / 'blender'
    if (blender_root.is_symlink() or not blender_root.is_dir() or binary.is_symlink() or not binary.is_file()
            or not os.access(binary, os.X_OK)):
        raise NativeClosed('BLENDER_BINARY_INVALID')
    pinned = profile['blender']
    if sha256_file(binary) != pinned['executable_sha256']:
        raise NativeClosed('BLENDER_BINARY_NOT_PINNED')
    tree_verified = False
    if verify_tree:
        measured = installation_digest(blender_root)
        if any(measured[key] != pinned[key] for key in ('tree_sha256', 'tree_files', 'tree_bytes')):
            raise NativeClosed('BLENDER_TREE_NOT_PINNED')
        tree_verified = True

    root = Path(output_root).absolute()
    if root.is_symlink() or not root.is_dir():
        raise NativeClosed('OUTPUT_ROOT_INVALID')
    # Native output never lands in the source checkout (nor in a directory that contains it).
    resolved, checkout = root.resolve(), REPOSITORY.resolve()
    if resolved == checkout or checkout in resolved.parents or resolved in checkout.parents:
        raise NativeClosed('OUTPUT_ROOT_INSIDE_REPOSITORY')
    isolation = list(profile['isolation_argv'])
    try:
        probe = subprocess.run(isolation + ['true'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=20, env={'PATH': '/usr/bin:/bin'})
    except (OSError, subprocess.TimeoutExpired):
        raise NativeClosed('ISOLATION_UNAVAILABLE') from None
    if probe.returncode != 0:
        raise NativeClosed('ISOLATION_UNAVAILABLE')

    work = root / plan['scene_id']
    try:
        work.mkdir(mode=0o700, exist_ok=False)
    except FileExistsError:
        raise NativeClosed('RUN_DIRECTORY_EXISTS') from None
    if binding_bytes is not None:
        (work / 'mesh_binding.json').write_bytes(binding_bytes)
    artifacts = work / 'artifacts'
    home = work / 'home'
    artifacts.mkdir(mode=0o700)
    home.mkdir(mode=0o700)
    env = dict(profile['environment'], HOME=str(home), TMPDIR=str(home))
    limits = _limits(timeout, profile['threads'], profile['max_output_bytes'])
    blender = [str(binary)] + list(profile['blender_argv']) + ['--threads', str(profile['threads'])]
    receipt = {
        'schema': RECEIPT_SCHEMA, 'state': 'FAILED', 'scene_id': plan['scene_id'], 'scene_file_sha256': expected_sha256,
        'plan_sha256': plan['plan_sha256'], 'estimate': plan['estimate'],
        'execution_mode': 'CPU_ONLY', 'gpu_verified': False,
        'execution_scope': profile['authorization_scope'],
        'authorization': {'scope': authorization['scope'], 'reference_sha256': authorization['reference_sha256']},
        'blender': {'release': pinned['release'], 'version': pinned['version'], 'build_hash': pinned['build_hash'],
                    'archive_sha256': pinned['archive_sha256'], 'executable_sha256': pinned['executable_sha256'],
                    'executable_verified': True, 'tree_verified': tree_verified},
        'isolation': {'argv': isolation, 'environment_keys': sorted(env), 'cpu_seconds_limit': timeout * profile['threads'] + 30,
                      'file_size_limit': profile['max_output_bytes'], 'wall_timeout_seconds': timeout,
                      'cgroup_limits': 'NOT_APPLIED', 'certified_production_sandbox': False},
        'host': {'system': platform.system(), 'machine': platform.machine(), 'logical_cpus': os.cpu_count()},
        'started_unix': int(time.time()),
        'qualification': 'FAILED', 'native_render_verified': False,
        'gate5_accepted': False, 'gate6_accepted': False, 'independent_approvals': '0/12', 'commercial_release': 'NO_GO',
    }
    if binding_bytes is not None:
        receipt['mesh_binding_sha256'] = mesh_binding['binding_sha256']
    try:
        code, wall, cpu, rss = _run(isolation + blender + ['--python', str(HERE / 'entry.py'), '--', '--scene', str(scene_path),
                                                            '--expected-sha256', expected_sha256, '--outdir', str(artifacts)],
                                    env=env, cwd=work, log=work / 'blender.log', timeout=timeout, limits=limits)
        receipt['processes'] = {'execute': {'exit': code, 'wall_seconds': wall, 'cpu_seconds': cpu, 'children_peak_rss_kib': rss}}
        if code is None:
            receipt['failure'] = 'EXECUTE_TIMEOUT'
            return receipt
        if code != 0:
            receipt['failure'] = 'EXECUTE_FAILED'
            return receipt
        code, wall, cpu, rss = _run(isolation + blender + ['--python', str(HERE / 'reopen.py'), '--', '--blend',
                                                            str(artifacts / 'scene.blend'), '--out', str(work / 'reopen.json')],
                                    env=env, cwd=work, log=work / 'reopen.log', timeout=min(timeout, 120), limits=limits)
        receipt['processes']['reopen'] = {'exit': code, 'wall_seconds': wall, 'cpu_seconds': cpu, 'children_peak_rss_kib': rss}
        if code != 0:
            receipt['failure'] = 'REOPEN_TIMEOUT' if code is None else 'REOPEN_FAILED'
            return receipt
        try:
            verification = verify.verify_run(work, raw, profile, binding=mesh_binding)
        except verify.NativeMismatch as mismatch:
            receipt['failure'] = 'VERIFICATION_FAILED'
            receipt['failure_code'] = mismatch.code
            return receipt
        receipt.update(state='VERIFIED', verification=verification, artifacts=verification['artifacts'],
                       qualification=verification['qualification'], native_render_verified=True)
        return receipt
    finally:
        receipt['finished_unix'] = int(time.time())
        (work / 'worker_receipt.json').write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')
