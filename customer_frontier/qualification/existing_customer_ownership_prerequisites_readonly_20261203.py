"""Read-only prerequisites for linking a real IdP identity to an existing account.

No user rows, credential material, identity assignment, SQL writes, deployments,
token-policy changes or customer/OAuth activation. Count evidence is not ownership.
"""
import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

ACCOUNT = '93f395f5121954671f92fffa453d6b61'
# Pinned from the repository's actual OAuth production deploy configuration
# (Git blob e1d7a678fb7ec86d072c9b7e77e3f247a998ccc7), independently matched
# to the provider's current auth-domain -> Worker -> AXIOM_DB readback.
EXPECTED_CUSTOMER_DB = '504029cc-f9a5-495e-818f-63c6144b4ea4'
STAGING_DB = 'ccc473f1-fbb5-4b8d-8a24-45f3696ac10f'
AUTH_HOST = 'auth.mftintelligence.com'
ROOT = 'https://api.cloudflare.com/client/v4/accounts/' + ACCOUNT
SCHEMA_SQL = "SELECT type,name,tbl_name,sql FROM sqlite_schema WHERE type IN ('table','index','trigger') AND tbl_name IN ('customers','api_keys') ORDER BY type,name"
COUNT_SQL = """SELECT
 (SELECT count(*) FROM customers) AS customer_count,
 (SELECT count(*) FROM customers WHERE status='active') AS active_customer_count,
 (SELECT count(*) FROM api_keys k JOIN customers c ON c.id=k.customer_id
  WHERE k.status='active' AND c.status='active' AND k.revoked_at IS NULL
   AND (k.expires_at IS NULL OR k.expires_at>strftime('%Y-%m-%dT%H:%M:%fZ','now'))
   AND substr(k.id,1,13)!='oauth_access_' AND coalesce(k.label,'')!='chatgpt-oauth-access') AS eligible_legacy_key_count,
 (SELECT count(DISTINCT c.id) FROM api_keys k JOIN customers c ON c.id=k.customer_id
  WHERE k.status='active' AND c.status='active' AND k.revoked_at IS NULL
   AND (k.expires_at IS NULL OR k.expires_at>strftime('%Y-%m-%dT%H:%M:%fZ','now'))
   AND substr(k.id,1,13)!='oauth_access_' AND coalesce(k.label,'')!='chatgpt-oauth-access') AS customers_with_eligible_legacy_key"""
TABLE_COLUMNS = {
 'customers': "SELECT name,type,pk FROM pragma_table_info('customers') ORDER BY cid",
 'api_keys': "SELECT name,type,pk FROM pragma_table_info('api_keys') ORDER BY cid",
}
UUID_COUNTS_SQL = """SELECT count(DISTINCT c.id) AS eligible_accounts,
 count(DISTINCT CASE WHEN length(c.id)=36 AND lower(c.id)=c.id
 AND substr(c.id,9,1)='-' AND substr(c.id,14,1)='-' AND substr(c.id,19,1)='-' AND substr(c.id,24,1)='-'
 AND length(replace(c.id,'-',''))=32 AND replace(c.id,'-','') NOT GLOB '*[^0-9a-f]*'
 AND substr(c.id,15,1) GLOB '[1-8]' AND substr(c.id,20,1) GLOB '[89ab]'
 THEN c.id END) AS canonical_uuid_eligible_accounts
 FROM api_keys k JOIN customers c ON c.id=k.customer_id
 WHERE k.status='active' AND c.status='active' AND k.revoked_at IS NULL
 AND (k.expires_at IS NULL OR k.expires_at>strftime('%Y-%m-%dT%H:%M:%fZ','now'))
 AND substr(k.id,1,13)!='oauth_access_' AND coalesce(k.label,'')!='chatgpt-oauth-access'"""
SQL_ALLOWED = {SCHEMA_SQL, COUNT_SQL, UUID_COUNTS_SQL, *TABLE_COLUMNS.values()}
CLOCK_SQL = "SELECT CAST(unixepoch('subsec')*1000 AS INTEGER) AS d1_clock_ms, CAST(strftime('%s','now') AS INTEGER)*1000+CAST(substr(strftime('%f','now'),4,3) AS INTEGER) AS portable_clock_ms"
COUNT_NAMES = {'customer_count', 'active_customer_count', 'eligible_legacy_key_count', 'customers_with_eligible_legacy_key'}

class Hold(Exception): pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self, *args, **kwargs): return None

def need(ok, code):
 if not ok: raise Hold(code)

def allowed(method, path, body=None):
 if method=='POST' and path=='/d1/database/'+STAGING_DB+'/query':return body=={'sql':CLOCK_SQL,'params':[]}
 if method == 'GET':
  return body is None and (path == '/workers/domains' or
   re.fullmatch(r'/workers/scripts/[A-Za-z0-9_-]{1,64}/settings', path) is not None or
   path == '/d1/database/' + EXPECTED_CUSTOMER_DB)
 return (method == 'POST' and path == '/d1/database/' + EXPECTED_CUSTOMER_DB + '/query'
  and isinstance(body, dict) and set(body) == {'sql', 'params'}
  and body['sql'] in SQL_ALLOWED and body['params'] == [])

class API:
 def __init__(self, token):
  need(bool(token) and '\n' not in token and '\r' not in token, 'EXISTING_CREDENTIAL_MISSING')
  self.token = token
  self.calls = 0
  self.opener = urllib.request.build_opener(NoRedirect())
 def call(self, method, path, body=None):
  need(allowed(method, path, body), 'READONLY_OPERATION_DENIED')
  self.calls += 1
  headers = {'Authorization': 'Bearer ' + self.token, 'Accept': 'application/json'}
  data = None
  if body is not None:
   data = json.dumps(body, separators=(',', ':')).encode()
   headers['content-type'] = 'application/json'
  try:
   with self.opener.open(urllib.request.Request(ROOT + path, method=method, data=data, headers=headers), timeout=20) as r:
    need(r.status == 200, 'PROVIDER_HTTP_NOT_200')
    raw = r.read(160001)
  except urllib.error.HTTPError as e: raise Hold('PROVIDER_HTTP_' + str(e.code)) from None
  except (OSError, TimeoutError): raise Hold('PROVIDER_READBACK_UNAVAILABLE') from None
  need(len(raw) <= 160000, 'PROVIDER_RESPONSE_TOO_LARGE')
  try: value = json.loads(raw)
  except (ValueError, UnicodeError): raise Hold('PROVIDER_RESPONSE_INVALID') from None
  need(isinstance(value, dict) and value.get('success') is True, 'PROVIDER_RESULT_UNQUALIFIED')
  return value.get('result')

def rows(result):
 need(isinstance(result, list) and len(result) == 1 and result[0].get('success') is True, 'QUERY_RESULT_UNQUALIFIED')
 m = result[0].get('meta', {})
 need(m.get('changed_db') is False and type(m.get('changes')) is int and m['changes'] == 0
  and type(m.get('rows_written')) is int and m['rows_written'] == 0, 'QUERY_ZERO_WRITES_NOT_PROVEN')
 out = result[0].get('results')
 need(isinstance(out, list) and len(out) <= 100 and all(isinstance(x, dict) for x in out), 'QUERY_ROWS_INVALID')
 return out

def inspect(api):
 report = {'schema': 'musitu.axiom.existing-customer-ownership-prerequisites-readonly.v1',
  'status': 'NOT_READ', 'sql_writes': 0, 'provider_mutations': 0,
  'customer_identifiers_returned': False, 'key_material_returned': False,
  'customer_ownership_accepted': False, 'account_mapping_created': False,
  'customer_login_accepted': False, 'release_status': 'NOT_RELEASE'}
 try:
  domains = api.call('GET', '/workers/domains')
  need(isinstance(domains, list), 'DOMAIN_LIST_INVALID')
  matches = [x for x in domains if isinstance(x, dict) and x.get('hostname') == AUTH_HOST and x.get('enabled') is True]
  need(len(matches) == 1, 'CURRENT_OAUTH_DOMAIN_NOT_UNIQUE')
  service = matches[0].get('service')
  need(isinstance(service, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}', service), 'OAUTH_SERVICE_INVALID')
  settings = api.call('GET', '/workers/scripts/' + service + '/settings')
  bindings = settings.get('bindings') if isinstance(settings, dict) else None
  need(isinstance(bindings, list), 'OAUTH_BINDINGS_INVALID')
  report['oauth_service'] = service
  # Binding names and database UUIDs are infrastructure metadata, never keys or
  # rows. Preserve the actual current binding on drift; do not query a guessed DB.
  report['oauth_d1_bindings'] = [
   {'name': x.get('name'), 'database_id': x.get('id')}
   for x in bindings if isinstance(x, dict) and x.get('type') == 'd1'
  ]
  dbs = [x for x in bindings if isinstance(x, dict) and x.get('name') == 'AXIOM_DB' and x.get('type') == 'd1']
  need(len(dbs) == 1 and dbs[0].get('id') == EXPECTED_CUSTOMER_DB and dbs[0].get('id') != STAGING_DB, 'PRODUCTION_CUSTOMER_DATABASE_DRIFT')
  meta = api.call('GET', '/d1/database/' + EXPECTED_CUSTOMER_DB)
  need(isinstance(meta, dict) and meta.get('uuid') == EXPECTED_CUSTOMER_DB, 'CUSTOMER_DATABASE_METADATA_DRIFT')
  report['database_name_sha256'] = hashlib.sha256(str(meta.get('name', '')).encode()).hexdigest()
  def select(sql): return rows(api.call('POST', '/d1/database/' + EXPECTED_CUSTOMER_DB + '/query', {'sql': sql, 'params': []}))
  schema = select(SCHEMA_SQL)
  need(all(set(x) == {'type', 'name', 'tbl_name', 'sql'} for x in schema), 'SCHEMA_METADATA_INVALID')
  tables = {x['name'] for x in schema if x['type'] == 'table'}
  need(tables == {'customers', 'api_keys'}, 'LEGACY_CUSTOMER_SCHEMA_MISSING')
  report['legacy_schema_sha256'] = hashlib.sha256(json.dumps(schema, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
  columns = {}
  for table, sql in TABLE_COLUMNS.items():
   c = select(sql)
   need(all(set(x) == {'name', 'type', 'pk'} and isinstance(x['name'], str) for x in c), 'COLUMN_METADATA_INVALID')
   columns[table] = [x['name'] for x in c]
  need({'id', 'status'} <= set(columns['customers']) and
   {'id', 'customer_id', 'key_hash', 'status', 'label', 'expires_at', 'revoked_at'} <= set(columns['api_keys']), 'ACCOUNT_OWNERSHIP_COLUMNS_MISSING')
  report['column_names'] = columns
  counts = select(COUNT_SQL)
  need(len(counts) == 1 and set(counts[0]) == COUNT_NAMES and all(type(x) is int and x >= 0 for x in counts[0].values()), 'COUNTS_INVALID')
  c = counts[0]
  need(c['customers_with_eligible_legacy_key'] <= c['active_customer_count'] <= c['customer_count'] and
   c['customers_with_eligible_legacy_key'] <= c['eligible_legacy_key_count'], 'COUNTS_INCONSISTENT')
  report.update(status='EXISTING_CUSTOMER_PROOF_PREREQUISITES_OBSERVED', counts=c,
   current_oauth_database_matched=True, production_and_staging_storage_distinct=True,
   note='Real account-key possession and explicit linking consent remain required; aggregate counts cannot select an owner.')
 except Hold as e:
  report.update(status='OWNERSHIP_PREREQUISITES_HOLD', reason_code=str(e))
 report['requests_observed'] = getattr(api, 'calls', None)
 return report

def main():
 need(os.environ.get('GITHUB_REPOSITORY') == 'evansmusitu/mft-axiom-build' and
  os.environ.get('GITHUB_REF') == 'refs/heads/ops/axiom-customer-login-readback-20261129', 'EXECUTION_CONTEXT_NOT_ADMITTED')
 report = inspect(API(os.environ.get('CLOUDFLARE_API_TOKEN', '')))
 report['source_commit'] = os.environ.get('GITHUB_SHA')
 Path('axiom-existing-customer-ownership-prerequisites-20261203.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
 print(json.dumps(report, sort_keys=True))
 return 0 if report['status'] == 'EXISTING_CUSTOMER_PROOF_PREREQUISITES_OBSERVED' else 2

if __name__ == '__main__':
 try: raise SystemExit(main())
 except Hold as e: print('AXIOM_EXISTING_CUSTOMER_OWNERSHIP_READBACK_HOLD=' + str(e)); raise SystemExit(2)
