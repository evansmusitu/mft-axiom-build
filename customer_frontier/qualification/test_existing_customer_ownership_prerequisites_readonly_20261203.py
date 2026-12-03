import copy
import unittest
import existing_customer_ownership_prerequisites_readonly_20261203 as p

def query(result, **meta):
 return [{'success': True, 'meta': {'changed_db': False, 'changes': 0, 'rows_written': 0, **meta}, 'results': result}]

class Fixture:
 def __init__(self):
  self.calls = 0
  self.requests = []
  self.database = p.EXPECTED_CUSTOMER_DB
  self.duplicate_domain = False
  self.counts = dict(customer_count=9, active_customer_count=7, eligible_legacy_key_count=5, customers_with_eligible_legacy_key=3)
  self.count_meta = {}
  self.schema = [{'type': 'table', 'name': n, 'tbl_name': n, 'sql': 'CREATE TABLE ' + n + '(id TEXT)'} for n in ['api_keys', 'customers']]
 def call(self, method, path, body=None):
  if not p.allowed(method, path, body): raise AssertionError('Probe exceeded its read-only contract')
  self.calls += 1
  self.requests.append((method, path, body))
  if path == '/workers/domains':
   row = {'hostname': p.AUTH_HOST, 'service': 'existing-auth-service', 'enabled': True}
   return [row, copy.deepcopy(row)] if self.duplicate_domain else [row]
  if path.endswith('/settings'): return {'bindings': [{'name': 'AXIOM_DB', 'type': 'd1', 'id': self.database}, {'type': 'secret_text', 'name': 'PRIVATE_SECRET_NAME'}]}
  if path == '/d1/database/' + p.EXPECTED_CUSTOMER_DB: return {'uuid': p.EXPECTED_CUSTOMER_DB, 'name': 'customer-store'}
  sql = body['sql']
  if sql == p.SCHEMA_SQL: return query(self.schema)
  if sql == p.COUNT_SQL: return query([self.counts], **self.count_meta)
  for table, expected in p.TABLE_COLUMNS.items():
   if sql == expected:
    names = ['id', 'status'] if table == 'customers' else ['id', 'customer_id', 'key_hash', 'status', 'label', 'expires_at', 'revoked_at']
    return query([{'name': n, 'type': 'TEXT', 'pk': int(n == 'id')} for n in names])
  raise AssertionError('Unexpected request')

class ReadOnlyTests(unittest.TestCase):
 def test_aggregate_observation_never_becomes_owner_proof(self):
  api = Fixture()
  result = p.inspect(api)
  self.assertEqual(result['status'], 'EXISTING_CUSTOMER_PROOF_PREREQUISITES_OBSERVED')
  self.assertEqual(result['counts']['customers_with_eligible_legacy_key'], 3)
  for k in ['customer_ownership_accepted', 'account_mapping_created', 'customer_login_accepted', 'key_material_returned', 'customer_identifiers_returned']:
   self.assertIs(result[k], False)
  self.assertEqual(result['requests_observed'], 7)
  self.assertNotIn('PRIVATE_SECRET_NAME', str(result))

 def test_provider_writes_and_customer_row_queries_are_denied(self):
  for method, path, body in [
   ('PUT', '/workers/scripts/existing-auth-service', {}),
   ('POST', '/workers/scripts/existing-auth-service/secrets', {}),
   ('DELETE', '/d1/database/' + p.EXPECTED_CUSTOMER_DB, None),
   ('POST', '/d1/database/' + p.EXPECTED_CUSTOMER_DB + '/query', {'sql': 'SELECT * FROM api_keys', 'params': []}),
   ('POST', '/d1/database/' + p.EXPECTED_CUSTOMER_DB + '/query', {'sql': 'UPDATE customers SET status=\'active\'', 'params': []}),
   ('POST', '/d1/database/' + p.STAGING_DB + '/query', {'sql': p.COUNT_SQL, 'params': []}),
   ('POST', '/d1/database/' + p.EXPECTED_CUSTOMER_DB + '/query', {'sql': p.COUNT_SQL, 'params': ['unapproved']}),
  ]:
   with self.subTest(method=method, path=path, body=body): self.assertFalse(p.allowed(method, path, body))

 def test_authoritative_binding_drift_stops_before_customer_query(self):
  api = Fixture(); api.database = p.STAGING_DB
  result = p.inspect(api)
  self.assertEqual(result['reason_code'], 'PRODUCTION_CUSTOMER_DATABASE_DRIFT')
  self.assertTrue(all(method == 'GET' for method, _, _ in api.requests))
  self.assertEqual(result['oauth_service'], 'existing-auth-service')
  self.assertEqual(result['oauth_d1_bindings'], [{'name': 'AXIOM_DB', 'database_id': p.STAGING_DB}])

 def test_duplicate_domain_does_not_guess_customer_authority(self):
  api = Fixture(); api.duplicate_domain = True
  result = p.inspect(api)
  self.assertEqual(result['reason_code'], 'CURRENT_OAUTH_DOMAIN_NOT_UNIQUE')
  self.assertEqual(api.calls, 1)

 def test_zero_write_evidence_required(self):
  for meta in [{'changed_db': True}, {'changes': 1}, {'rows_written': 1}, {'changes': False}, {'rows_written': False}]:
   with self.subTest(meta=meta):
    api = Fixture(); api.count_meta = meta
    result = p.inspect(api)
    self.assertEqual(result['reason_code'], 'QUERY_ZERO_WRITES_NOT_PROVEN')
    self.assertNotIn('counts', result)

 def test_aggregate_shape_cannot_carry_identity_data(self):
  api = Fixture(); api.counts['customer_id'] = 'must-not-leave-provider'
  result = p.inspect(api)
  self.assertEqual(result['reason_code'], 'COUNTS_INVALID')
  self.assertNotIn('must-not-leave-provider', str(result))

 def test_impossible_counts_are_rejected(self):
  api = Fixture(); api.counts['customers_with_eligible_legacy_key'] = 8
  result = p.inspect(api)
  self.assertEqual(result['reason_code'], 'COUNTS_INCONSISTENT')

 def test_counts_do_not_filter_customer_using_idp_email_or_admin_role(self):
  self.assertNotIn('email', p.COUNT_SQL.lower())
  self.assertNotIn('role', p.COUNT_SQL.lower())
  self.assertIn("substr(k.id,1,13)!='oauth_access_'", p.COUNT_SQL)

if __name__ == '__main__': unittest.main()
