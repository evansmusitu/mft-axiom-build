"""MCN-072 protected secret, Cloudflare aggregate-only observation.

Never pulls or acknowledges Queue messages. No raw script/secret/event export.
Any result remains NO-GO without provider per-message and committed PG evidence.
"""
from __future__ import annotations
import hashlib
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from qualification import mcn072_cloudflare_consumer_field_diag as base

QUERY = '''query Mcn072QueueOperations($accountTag: string!, $queueId: string!, $from: Time!, $to: Time!) {
  viewer { accounts(filter: {accountTag: $accountTag}) {
    queueMessageOperationsAdaptiveGroups(limit: 10000, filter: {
      queueId: $queueId, datetime_geq: $from, datetime_leq: $to
    }) {
      count
      dimensions { actionType consumerType outcome }
    }
  } }
}'''


def summarize_operations(body: object) -> dict:
    """Only provider aggregate counts; NEVER promote them to message IDs or ACKs."""
    try:
        accounts = body['data']['viewer']['accounts']
        if type(accounts) is not list or len(accounts) != 1:
            raise ValueError('ACCOUNT_COUNT_INVALID')
        rows = accounts[0]['queueMessageOperationsAdaptiveGroups']
    except (KeyError, TypeError, IndexError):
        raise ValueError('GRAPHQL_RESULT_SHAPE_INVALID') from None
    if type(rows) is not list or len(rows) > 10000:
        raise ValueError('GROUP_COUNT_INVALID')
    stats = {'write_operations': 0, 'read_operations': 0,
             'worker_read_operations': 0, 'worker_delete_success_operations': 0,
             'worker_delete_fail_operations': 0, 'other_delete_operations': 0,
             'group_rows': len(rows),
             'completeness': 'INCOMPLETE_GROUP_LIMIT' if len(rows) == 10000 else 'AGGREGATE_GROUPS_RETURNED',
             'provider_message_id_ack_chronology_verified': False,
             'complete_real_fairness_window': False, 'mcn072_qualified': False}
    for row in rows:
        if type(row) is not dict or type(row.get('count')) is not int or row['count'] < 0:
            raise ValueError('COUNT_INVALID')
        dim = row.get('dimensions')
        if type(dim) is not dict:
            raise ValueError('DIMENSIONS_INVALID')
        kind = dim.get('actionType')
        consumer = dim.get('consumerType')
        outcome = dim.get('outcome')
        if kind not in ('WriteMessage', 'ReadMessage', 'DeleteMessage'):
            raise ValueError('ACTION_INVALID')
        if consumer not in (None, 'worker', 'http'):
            raise ValueError('CONSUMER_TYPE_INVALID')
        if outcome not in (None, 'success', 'dlq', 'fail'):
            raise ValueError('OUTCOME_INVALID')
        count = row['count']
        if kind == 'WriteMessage':
            stats['write_operations'] += count
        if kind == 'ReadMessage':
            stats['read_operations'] += count
            if consumer == 'worker':
                stats['worker_read_operations'] += count
        if kind == 'DeleteMessage':
            if consumer == 'worker' and outcome == 'success':
                stats['worker_delete_success_operations'] += count
            elif consumer == 'worker' and outcome == 'fail':
                stats['worker_delete_fail_operations'] += count
            else:
                stats['other_delete_operations'] += count
    return stats


def aggregate_result(body: object, http_status: int) -> dict:
    outcome = {'observation_status': 'PROVIDER_HTTP_' + str(http_status),
               'mcn072_qualified': False, 'provider_message_id_ack_chronology_verified': False}
    if http_status != 200:
        return outcome
    if type(body) is not dict:
        outcome['observation_status'] = 'PROVIDER_JSON_INVALID'
        return outcome
    if body.get('errors') or body.get('success') is False:
        outcome['observation_status'] = 'PROVIDER_GRAPHQL_ERRORS'
        return outcome
    try:
        data = summarize_operations(body)
    except ValueError:
        outcome['observation_status'] = 'PROVIDER_SCHEMA_INVALID'
        return outcome
    outcome.update(data)
    outcome['observation_status'] = 'PROVIDER_AGGREGATES_OBSERVED'
    return outcome


def provider_request(opener, url, token, method='GET', payload=None):
    headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/json',
               'User-Agent': 'MUSITU-MCN072-ProviderOperations-ReadOnly/1.0'}
    if method == 'POST':
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=payload, headers=headers, method=method)
    with opener.open(req, timeout=20) as response:
        status = response.status
        ct = response.headers.get('Content-Type', '').lower()
        raw = response.read(262145)
    if len(raw) > 262144 or 'json' not in ct:
        raise ValueError('BODY_OR_TYPE_INVALID')
    return status, json.loads(raw, object_pairs_hook=base.unique_object), hashlib.sha256(raw).hexdigest()


def main() -> int:
    report = {'schema': 'musitu.mcn072.queue_operations_protected_aggregate.v1',
              'source': 'CLOUDFLARE_PROVIDER_READONLY_GRAPHQL_AND_REST',
              'queue_message_pull_count': 0, 'queue_ack_request_count': 0,
              'cloudflare_mutations': 0, 'postgres_mutations': 0,
              'raw_provider_events_exported': 0, 'raw_secrets_exported': 0,
              'provider_message_id_ack_chronology_verified': False,
              'queue_to_postgres_correspondence_verified': False,
              'eligible_unserved_tenant_population_verified': False,
              'complete_real_fairness_window': False, 'mcn072_qualified': False,
              'commercial_ga': 'NO_GO'}
    try:
        token = os.environ.get('CLOUDFLARE_API_TOKEN', '')
        if not 12 <= len(token) <= 4096 or any(c.isspace() for c in token):
            raise ValueError('TOKEN_MISSING')
        if base.sha(base.ACCOUNT) != '68d517b5b40ac48a42707ecc6bdec18e28a12255efc450857f297b3c91e2b6f2':
            raise ValueError('ACCOUNT_PIN_MISMATCH')
        opener = urllib.request.build_opener(base.NoRedirect())
        inv, _ = base.fetch(base.LIST_PATH, token, opener)
        queues = inv.get('result')
        info = inv.get('result_info')
        if type(queues) is not list or len(queues) != 1 or type(info) is not dict or info.get('total_pages') != 1 or info.get('total_count') != 1:
            raise ValueError('QUEUE_INVENTORY_UNVERIFIABLE')
        qid = base.checked_id(queues[0].get('queue_id'))
        detail, _ = base.fetch(base.PREFIX + '/' + qid, token, opener)
        q = detail.get('result')
        if type(q) is not dict or q.get('queue_id') != qid:
            raise ValueError('QUEUE_DETAIL_INVALID')
        name = q.get('queue_name')
        if type(name) is not str:
            raise ValueError('QUEUE_NAME_INVALID')
        consumers = base.indexed(q.get('consumers'), name)
        listed, _ = base.fetch(base.PREFIX + '/' + qid + '/consumers', token, opener)
        listing = base.indexed(listed.get('result'), name)
        if len(consumers) != 1 or consumers.keys() != listing.keys():
            raise ValueError('CONSUMER_MISMATCH')
        cid = next(iter(consumers))
        exact, _ = base.fetch(base.PREFIX + '/' + qid + '/consumers/' + cid, token, opener)
        row = exact.get('result')
        if type(row) is not dict or base.validate_consumer(row, name) != (cid, 'worker'):
            raise ValueError('CONSUMER_IDENTITY_INVALID')
        aliases = [base.script_alias_value(x) for x in (consumers[cid], listing[cid], row)]
        if not aliases[0] or any(x != aliases[0] for x in aliases):
            raise ValueError('WORKER_ALIAS_UNVERIFIED')
        report.update({'queue_id_sha256': base.sha(qid), 'consumer_id_sha256': base.sha(cid),
                       'worker_name_sha256': base.sha(aliases[0]), 'identity_status': 'QUEUE_AND_CONSUMER_MATCHED'})
        now = datetime.now(timezone.utc)
        since = now - timedelta(hours=24)
        report['window_start_utc'] = since.isoformat()
        report['window_end_utc'] = now.isoformat()
        try:
            status, doc, digest = provider_request(opener, base.BASE + base.PREFIX + '/' + qid + '/metrics', token)
            met = doc.get('result') if type(doc) is dict and doc.get('success') is True else None
            if status == 200 and type(met) is dict:
                for field in ('backlog_count', 'backlog_bytes', 'oldest_message_timestamp_ms'):
                    value = met.get(field)
                    if type(value) is int and value >= 0:
                        report[field] = value
                report['backlog_observation_status'] = 'PROVIDER_REST_METRICS_OBSERVED'
                report['rest_response_sha256'] = digest
            else:
                report['backlog_observation_status'] = 'PROVIDER_REST_METRICS_NOT_VERIFIED'
        except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError, TypeError, base.ProbeFailure):
            report['backlog_observation_status'] = 'PROVIDER_REST_METRICS_UNAVAILABLE'
        payload = json.dumps({'query': QUERY, 'variables': {'accountTag': base.ACCOUNT, 'queueId': qid,
            'from': since.strftime('%Y-%m-%dT%H:%M:%SZ'), 'to': now.strftime('%Y-%m-%dT%H:%M:%SZ')}},
            separators=(',', ':'), sort_keys=True).encode()
        try:
            status, body, digest = provider_request(opener, base.BASE + '/client/v4/graphql', token,
                                                     method='POST', payload=payload)
            report['graphql_response_sha256'] = digest
            report.update(aggregate_result(body, status))
        except urllib.error.HTTPError as e:
            report.update(aggregate_result(None, e.code))
        except (urllib.error.URLError, OSError, ValueError, TypeError, base.ProbeFailure):
            report['observation_status'] = 'GRAPHQL_TRANSPORT_OR_SCHEMA_UNAVAILABLE'
    except (ValueError, KeyError, TypeError, base.ProbeFailure):
        report['observation_status'] = 'IDENTITY_FAIL_CLOSED'
    except Exception:
        report['observation_status'] = 'UNEXPECTED_FAILURE'
    path = Path('mcn072-queue-operations-readonly.json')
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    Path(str(path) + '.sha256').write_text(base.sha(path.read_bytes()) + '  ' + path.name + '\n')
    print('MCN072_STATUS', report.get('observation_status'),
          'BACKLOG_STATUS', report.get('backlog_observation_status'), 'MCN072_NO_GO')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
