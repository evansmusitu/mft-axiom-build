"""Operator CLI for one local, owner-authorized MSL V2 native qualification run.

    python -m musitu_studio.studio.msl_native --scene SCENE.json --blender-root DIR \
        --output-root DIR --authorization-sha256 HEX --accept-scope OWNER_AUTHORIZED_LOCAL_SANDBOX_CPU

Exit 0 only for a VERIFIED receipt. This command never contacts a network,
provider, queue or ledger and never confers Gate 5/6 or release approval.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

from . import worker


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m musitu_studio.studio.msl_native', description=__doc__.splitlines()[0])
    parser.add_argument('--scene', required=True)
    parser.add_argument('--blender-root', required=True, help='root of the extracted, pinned official Blender archive')
    parser.add_argument('--output-root', required=True, help='existing directory; a new run directory is created inside')
    parser.add_argument('--authorization-sha256', required=True, help='SHA-256 of the private owner authorization record')
    parser.add_argument('--accept-scope', required=True, help='must equal the profile authorization scope')
    parser.add_argument('--verify-tree', action='store_true', help='also verify the whole Blender tree digest (slower)')
    args = parser.parse_args(argv)
    profile = worker.load_profile()
    if args.accept_scope != profile['authorization_scope']:
        print('NATIVE_EXECUTION_NOT_AUTHORIZED', file=sys.stderr)
        return 2
    scene = Path(args.scene)
    try:
        receipt = worker.execute(scene, hashlib.sha256(scene.read_bytes()).hexdigest(), args.output_root, args.blender_root,
                                 authorization=worker.authorization(args.authorization_sha256), verify_tree=args.verify_tree)
    except worker.NativeClosed as refused:
        print(str(refused) or type(refused).__name__, file=sys.stderr)
        return 2
    except OSError as refused:
        # Operating-system messages contain paths; report only the kind of failure.
        print('NATIVE_IO_FAILURE:' + type(refused).__name__, file=sys.stderr)
        return 2
    print(json.dumps({key: receipt.get(key) for key in ('state', 'scene_id', 'plan_sha256', 'qualification', 'failure',
                                                         'failure_code', 'artifacts', 'processes')}, indent=2, sort_keys=True))
    return 0 if receipt['state'] == 'VERIFIED' else 1


if __name__ == '__main__':
    sys.exit(main())
