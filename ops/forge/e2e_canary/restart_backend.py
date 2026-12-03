#!/usr/bin/env python3
"""Really restart the isolated e2e backend and prove it.

`modal deploy --strategy recreate` did not replace the serving container in the
2026-12-03 runs (app logs show one container and one custody-server start per run),
so persistence-across-restart was never exercised. This stops every running container
of the app explicitly, waits until none of them is listed, cold-starts the backend
through the canary edge route, and asserts that the container now serving the custody
class is a different one. Prints container IDs and timings only.

Usage: restart_backend.py REPORT_JSON
Env: FORGE_E2E_APP, FORGE_EDGE_HOST, FORGE_WORKER_NAME, FORGE_CANARY_WORKER_VERSION
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

import modal

APP = os.environ['FORGE_E2E_APP']


def cli_json(*args: str):
    out = subprocess.run(['modal', *args, '--json'], check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def app_id() -> str:
    rows = [a for a in cli_json('app', 'list') if a.get('description') == APP and a.get('state') == 'deployed']
    if len(rows) != 1:
        raise SystemExit(f'expected exactly one deployed {APP}, found {len(rows)}')
    return rows[0]['app_id']


def containers(aid: str) -> list:
    return sorted(row['container_id'] for row in cli_json('container', 'list', '--app-id', aid))


def edge_health() -> int:
    request = urllib.request.Request(f"https://{os.environ['FORGE_EDGE_HOST']}/v1/health", headers={
        'Cloudflare-Workers-Version-Overrides': f"{os.environ['FORGE_WORKER_NAME']}=\"{os.environ['FORGE_CANARY_WORKER_VERSION']}\"",
        'User-Agent': 'MUSITU-FORGE-e2e-qualification/1'})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except Exception:
        return 0


def main() -> int:
    report_path = sys.argv[1]
    custody = modal.Cls.from_name(APP, 'ForgeCustody')()
    aid = app_id()
    before_identity = custody.container_identity.remote()
    before = containers(aid)
    started = time.monotonic()
    for cid in before:
        subprocess.run(['modal', 'container', 'stop', '-y', cid], check=False, capture_output=True, text=True)
    remaining = before
    for _ in range(120):
        remaining = [c for c in containers(aid) if c in before]
        if not remaining:
            break
        time.sleep(1)
    stopped_seconds = round(time.monotonic() - started, 1)
    health = 0
    for _ in range(60):
        health = edge_health()
        if health == 200:
            break
        time.sleep(2)
    after_identity = custody.container_identity.remote()
    after = containers(aid)
    report = {
        'schema': 'musitu.forge.evidence.e2e_backend_restart.v1',
        'app_id': aid,
        'containers_before': before,
        'serving_task_before': before_identity.get('task_id'),
        'old_containers_remaining': remaining,
        'seconds_until_old_containers_gone': stopped_seconds,
        'post_restart_edge_health_http': health,
        'containers_after': after,
        'serving_task_after': after_identity.get('task_id'),
        'server_started_at_before': before_identity.get('container_started_at'),
        'server_started_at_after': after_identity.get('container_started_at'),
    }
    report['restart_proven'] = bool(
        before_identity.get('task_id') and after_identity.get('task_id')
        and before_identity['task_id'] in before and not remaining and health == 200
        and after_identity['task_id'] != before_identity['task_id'] and after_identity['task_id'] not in before)
    with open(report_path, 'w') as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    print(json.dumps(report, indent=1, sort_keys=True))
    return 0 if report['restart_proven'] else 1


if __name__ == '__main__':
    sys.exit(main())
