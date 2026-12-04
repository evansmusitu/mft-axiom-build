"""Verify the 2026-12-04 continuation offline: no network, no execution of project code.

1. Every transferred handoff file still has the hash recorded in the original manifest
   (the continuation is additive; the 167 transferred files were not modified).
2. Every continuation file has the hash recorded in CONTINUATION_SHA256.json.
3. No continuation file is also a transferred file.
Confers no release authority. Gate 5 OPEN. Gate 6 OPEN. Commercial release NO-GO.
"""
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
HANDOFF = ROOT / 'musitu_studio' / 'docs' / 'engineering_handoff_20261204' / 'SOURCE_SHA256.json'


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    transferred = json.loads(HANDOFF.read_text())
    document = json.loads((HERE / 'CONTINUATION_SHA256.json').read_text())
    files = document['files']
    failures = []
    for name, digest in transferred.items():
        path = ROOT / name
        if not path.is_file() or sha256(path) != digest:
            failures.append('transferred file changed: ' + name)
    for name, digest in files.items():
        path = ROOT / name
        if not path.is_file() or sha256(path) != digest:
            failures.append('continuation file mismatch: ' + name)
        if name in transferred:
            failures.append('continuation manifest lists a transferred file: ' + name)
    listing = hashlib.sha256(''.join('%s  %s\n' % (files[name], name) for name in sorted(files)).encode()).hexdigest()
    if listing != document['files_sha256']:
        failures.append('manifest listing digest mismatch')
    if failures:
        raise SystemExit('MISMATCH:\n' + '\n'.join(failures))
    print('Verified %d transferred files unchanged and %d continuation files (listing %s); no release authority conferred.'
          % (len(transferred), len(files), listing))


if __name__ == '__main__':
    main()
