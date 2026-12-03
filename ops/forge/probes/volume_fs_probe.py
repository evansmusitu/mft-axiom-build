"""Filesystem semantics of Modal Volumes v1 and v2 for the FORGE custody store.

Scratch volumes only (musitu-forge-fs-probe-*), synthetic bytes only. Reports, per
volume version, whether the primitives used by the custody app layer work: hard links
(no-clobber publication), renameat2(RENAME_NOREPLACE), O_EXCL creation, flock, chmod
persistence, owner uid, O_NOFOLLOW|O_DIRECTORY opens and st_nlink. Errors are reported
as exception class and errno name only.

Usage: sed "s/__FORGE_FS_VOLUME__/musitu-forge-fs-probe-<id>/" volume_fs_probe.py > probe_run.py
       FORGE_FS_OUT=<json> modal run probe_run.py
The name is baked into the generated copy because this module is imported again inside
the container, where the runner's environment variables do not exist.
"""
import ctypes
import errno
import fcntl
import json
import os
import pathlib
import stat

import modal

BASE = '__FORGE_FS_VOLUME__'
if not BASE.startswith('musitu-forge-fs-probe-'):
    raise SystemExit('refusing: only musitu-forge-fs-probe-* scratch volumes')

image = modal.Image.debian_slim(python_version='3.12')
volumes = {
    '/v1': modal.Volume.from_name(BASE + '-v1', create_if_missing=True),
    '/v2': modal.Volume.from_name(BASE + '-v2', create_if_missing=True, version=2),
}
app = modal.App('musitu-forge-volume-fs-probe')


def _err(exc: OSError) -> str:
    return f'{type(exc).__name__}:{errno.errorcode.get(exc.errno, exc.errno)}'


def _try(fn):
    try:
        result = fn()
        return 'ok' if result is None else result
    except OSError as exc:
        return _err(exc)


def _renameat2(src: pathlib.Path, dst: pathlib.Path) -> str:
    libc = ctypes.CDLL(None, use_errno=True)
    if not hasattr(libc, 'renameat2'):
        return 'unavailable'
    rc = libc.renameat2(-100, os.fsencode(str(src)), -100, os.fsencode(str(dst)), 1)  # AT_FDCWD, RENAME_NOREPLACE
    return 'ok' if rc == 0 else 'errno:' + errno.errorcode.get(ctypes.get_errno(), str(ctypes.get_errno()))


def _probe_mount(mount: str) -> dict:
    root = pathlib.Path(mount) / 'probe'
    root.mkdir(exist_ok=True)
    os.chmod(root, 0o700)
    info = os.stat(root)
    r = {'dir_mode_after_chmod_0700': oct(stat.S_IMODE(info.st_mode)), 'dir_uid_is_euid': info.st_uid == os.geteuid()}
    src = root / 'source'
    src.write_bytes(b'synthetic')
    os.chmod(src, 0o600)
    r['file_mode_after_chmod_0600'] = oct(stat.S_IMODE(os.stat(src).st_mode))
    r['fresh_file_nlink'] = os.stat(src).st_nlink
    r['hard_link'] = _try(lambda: os.link(src, root / 'hard', follow_symlinks=False))
    if r['hard_link'] == 'ok':
        r['nlink_after_hard_link'] = os.stat(src).st_nlink
    tmp = root / 'tmp-a'
    tmp.write_bytes(b'a')
    r['renameat2_noreplace_to_new_name'] = _renameat2(tmp, root / 'published')
    tmp.write_bytes(b'b')
    r['renameat2_noreplace_onto_existing'] = _renameat2(tmp, root / 'published')
    r['o_excl_create_new'] = _try(lambda: os.close(os.open(root / 'excl', os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)))
    r['o_excl_create_existing'] = _try(lambda: os.close(os.open(root / 'excl', os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)))
    r['os_replace'] = _try(lambda: (root / 'tmp-c').write_bytes(b'c') and os.replace(root / 'tmp-c', root / 'replaced'))
    r['open_dir_nofollow'] = _try(lambda: os.close(os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)))
    lock_fd = os.open(root / 'lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        r['flock_exclusive'] = _try(lambda: fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB))
        second = os.open(root / 'lock', os.O_RDWR | os.O_NOFOLLOW)
        try:
            r['flock_second_fd_blocked'] = _try(lambda: fcntl.flock(second, fcntl.LOCK_EX | fcntl.LOCK_NB))
        finally:
            os.close(second)
    finally:
        os.close(lock_fd)
    return r


@app.function(image=image, volumes=volumes, timeout=120)
def probe() -> dict:
    return {mount: _probe_mount(mount) for mount in volumes}


@app.local_entrypoint()
def main():
    result = {'schema': 'musitu.forge.evidence.modal_volume_fs_semantics.v1', 'synthetic_data_only': True,
              'volumes': {'/v1': BASE + '-v1 (default version)', '/v2': BASE + '-v2 (version=2)'}, 'results': probe.remote()}
    text = json.dumps(result, indent=2, sort_keys=True)
    print(text)
    out = os.environ.get('FORGE_FS_OUT')
    if out:
        pathlib.Path(out).write_text(text + '\n')
