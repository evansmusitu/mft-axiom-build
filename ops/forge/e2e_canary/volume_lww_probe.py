"""Modal Volume v1 concurrent-writer probe for the FORGE custody pattern.

Synthetic data only, scratch volume only. Reproduces the custody ledger access
pattern of the FORGE backend: a long-lived container opens the state volume and
(like FieldPilotCustodyStore.__init__) re-applies mode 0600 to the ledger, while a
separate container appends an authority event and commits. The probe records
whether the long-lived container's later commit preserves or discards the event
that it never saw. It never touches the pilot or e2e volumes.

Usage: FORGE_LWW_VOLUME=<scratch volume> FORGE_LWW_OUT=<json path> python volume_lww_probe.py
"""
import json
import os
import pathlib

import modal

VOLUME_NAME = os.environ['FORGE_LWW_VOLUME']
if not VOLUME_NAME.startswith('musitu-forge-lww-probe-'):
    raise SystemExit('refusing: probe only runs on a musitu-forge-lww-probe-* scratch volume')
MOUNT = '/v'
LEDGER = MOUNT + '/custody/FIELD_PILOT_CUSTODY.jsonl'

image = modal.Image.debian_slim(python_version='3.12')
vol = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)
app = modal.App('musitu-forge-volume-lww-probe')


def _lines() -> list:
    path = pathlib.Path(LEDGER)
    return path.read_text(encoding='utf-8').splitlines() if path.exists() else []


@app.function(image=image, volumes={MOUNT: vol}, timeout=120, max_containers=1)
def seed(mode: str) -> int:
    vol.reload()
    path = pathlib.Path(LEDGER)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'sequence': 1, 'event_type': 'seed', 'mode': mode}) + '\n', encoding='utf-8')
    os.chmod(path, 0o600)
    vol.commit()
    return len(_lines())


@app.function(image=image, volumes={MOUNT: vol}, timeout=300, max_containers=1)
def holder(mode: str, q: modal.Queue) -> dict:
    vol.reload()
    seen = _lines()  # read the ledger exactly like FieldPilotCustodyStore._raw()
    if mode == 'chmod_same_mode':
        os.chmod(LEDGER, 0o600)  # what FieldPilotCustodyStore.__init__ does on every construction
    q.put('ready', partition='holder-to-driver')
    q.get(timeout=240, partition='driver-to-holder')
    vol.commit()
    return {'lines_seen_by_holder': len(seen), 'lines_in_holder_view_at_commit': len(_lines())}


@app.function(image=image, volumes={MOUNT: vol}, timeout=120, max_containers=1)
def appender() -> int:
    vol.reload()
    with open(LEDGER, 'a', encoding='utf-8') as handle:
        handle.write(json.dumps({'sequence': 2, 'event_type': 'partner_revoked_synthetic'}) + '\n')
        handle.flush()
        os.fsync(handle.fileno())
    vol.commit()
    return len(_lines())


@app.function(image=image, volumes={MOUNT: vol}, timeout=120, max_containers=1)
def reader() -> int:
    vol.reload()
    return len(_lines())


def main() -> None:
    results = {'schema': 'musitu.forge.evidence.modal_volume_v1_concurrent_writer_probe.v1',
               'volume': VOLUME_NAME, 'synthetic_data_only': True, 'cases': {}}
    with modal.Queue.ephemeral() as q:
        with app.run():
            for mode in ('read_only', 'chmod_same_mode'):
                seeded = seed.remote(mode)
                call = holder.spawn(mode, q)
                q.get(timeout=240, partition='holder-to-driver')
                after_append = appender.remote()
                q.put('commit-now', partition='driver-to-holder')
                held = call.get(timeout=280)
                final = reader.remote()
                results['cases'][mode] = {
                    'lines_after_seed': seeded,
                    'lines_after_out_of_band_append_and_commit': after_append,
                    **held,
                    'lines_visible_to_fresh_container_after_holder_commit': final,
                    'out_of_band_event_lost': final < after_append,
                }
    chmod_lost = results['cases']['chmod_same_mode']['out_of_band_event_lost']
    read_lost = results['cases']['read_only']['out_of_band_event_lost']
    results['conclusion'] = (
        'stale_view_commit_discards_out_of_band_event_even_without_metadata_change' if read_lost
        else 'stale_view_commit_discards_out_of_band_event_when_holder_re_chmods_ledger' if chmod_lost
        else 'no_loss_observed')
    text = json.dumps(results, indent=2, sort_keys=True)
    print(text)
    out = os.environ.get('FORGE_LWW_OUT')
    if out:
        pathlib.Path(out).write_text(text + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
