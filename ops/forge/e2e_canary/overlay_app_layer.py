#!/usr/bin/env python3
"""Overlay the public custody app layer from a pinned musitu_forge commit onto the
verified (decrypted) pilot runtime, and record exactly what changed.

The private core files of the runtime are never modified. Only non-test modules of
apps/musitu_forge_custody_server/ are replaced or added, from a source tree fetched at
an exact commit. The base manifest is preserved next to the new one, and the new
manifest carries an app_layer_overlay record (per-file base and new SHA-256). Prints
hashes and paths only.

Usage: overlay_app_layer.py RUNTIME_DIR SOURCE_DIR SOURCE_COMMIT REPORT_JSON
"""
import hashlib
import json
import pathlib
import sys

APP = 'apps/musitu_forge_custody_server'


def sha(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    runtime, source, commit, report_path = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3], pathlib.Path(sys.argv[4])
    if len(commit) != 40 or any(c not in '0123456789abcdef' for c in commit):
        raise SystemExit('source commit must be a full lowercase SHA-1')
    manifest_path = runtime / 'FORGE_PRIVATE_RUNTIME_MANIFEST.json'
    base_bytes = manifest_path.read_bytes()
    manifest = json.loads(base_bytes)
    if manifest.get('app_layer_overlay'):
        raise SystemExit('runtime already carries an app-layer overlay')
    by_path = {item['path']: item for item in manifest['files']}
    base_app = sorted(p.relative_to(runtime).as_posix() for p in (runtime / APP).rglob('*') if p.is_file())
    src_files = sorted(p for p in (source / APP).glob('*.py') if not p.name.startswith('test_'))
    if not src_files:
        raise SystemExit('source app layer is empty')
    changes = []
    for src in src_files:
        rel = f'{APP}/{src.name}'
        target = runtime / rel
        base_sha = sha(target) if target.is_file() else None
        new_sha = sha(src)
        action = 'unchanged' if base_sha == new_sha else ('replaced' if base_sha else 'added')
        if action != 'unchanged':
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(src.read_bytes())
        entry = by_path.get(rel)
        if entry is None:
            entry = {'path': rel}
            manifest['files'].append(entry)
            by_path[rel] = entry
        entry.update({'size': target.stat().st_size, 'sha256': new_sha})
        changes.append({'path': rel, 'action': action, 'base_sha256': base_sha, 'new_sha256': new_sha})
    kept = [p for p in base_app if p.endswith('.py') and p not in {c['path'] for c in changes}]
    manifest['files'].sort(key=lambda item: item['path'])
    manifest['app_layer_overlay'] = {
        'schema': 'musitu.forge.runtime_app_layer_overlay.v1',
        'source_repository': 'evansmusitu/musitu_forge',
        'source_commit': commit,
        'base_manifest_sha256': hashlib.sha256(base_bytes).hexdigest(),
        'core_files_modified': False,
        'changes': changes,
        'base_app_files_kept': kept,
        'production_authorized': False,
    }
    (runtime / 'FORGE_PRIVATE_RUNTIME_MANIFEST.base.json').write_bytes(base_bytes)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    report = {'source_commit': commit, 'base_manifest_sha256': manifest['app_layer_overlay']['base_manifest_sha256'],
              'new_manifest_sha256': sha(manifest_path), 'base_app_files': base_app,
              'counts': {a: sum(c['action'] == a for c in changes) for a in ('unchanged', 'replaced', 'added')},
              'changes': changes, 'base_app_files_kept': kept}
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True))
    print(json.dumps({'counts': report['counts'], 'replaced_or_added': [c['path'] for c in changes if c['action'] != 'unchanged'],
                      'kept': kept}, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
