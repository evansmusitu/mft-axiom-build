import sqlite3
import unittest
import existing_customer_ownership_prerequisites_readonly_20261203 as p

class FailureReadOnlyTests(unittest.TestCase):
 def test_uuid_shape_counts_do_not_select_or_return_a_customer(self):
  db=sqlite3.connect(':memory:')
  self.addCleanup(db.close)
  db.executescript('CREATE TABLE customers(id TEXT,status TEXT); CREATE TABLE api_keys(id TEXT,customer_id TEXT,status TEXT,revoked_at TEXT,expires_at TEXT,label TEXT);')
  ids=['9df36782-9bc2-449b-aa63-1da8a067b376','legacy-customer-name','fixture-old', '9df36782-9bc2-049b-aa63-1da8a067b376']
  for i,value in enumerate(ids):
   db.execute('INSERT INTO customers VALUES(?,?)',(value,'active'))
   db.execute('INSERT INTO api_keys VALUES(?,?,?,?,?,?)',('key-'+str(i),value,'active',None,None,'original'))
  names=[x[0] for x in db.execute(p.UUID_COUNTS_SQL).description];row=db.execute(p.UUID_COUNTS_SQL).fetchone()
  self.assertEqual(dict(zip(names,row)),{'eligible_accounts':4,'canonical_uuid_eligible_accounts':1})
  self.assertEqual(db.execute('SELECT count(*) FROM customers').fetchone()[0],4)
  self.assertNotIn('key_hash',p.UUID_COUNTS_SQL);self.assertNotIn('email',p.UUID_COUNTS_SQL)

 def test_diagnostic_query_is_allowed_only_on_the_pinned_database_with_no_parameters(self):
  self.assertTrue(p.allowed('POST','/d1/database/'+p.EXPECTED_CUSTOMER_DB+'/query',{'sql':p.UUID_COUNTS_SQL,'params':[]}))
  self.assertFalse(p.allowed('POST','/d1/database/'+p.STAGING_DB+'/query',{'sql':p.UUID_COUNTS_SQL,'params':[]}))
  self.assertFalse(p.allowed('POST','/d1/database/'+p.EXPECTED_CUSTOMER_DB+'/query',{'sql':p.UUID_COUNTS_SQL,'params':['credential']}))

 def test_staging_clock_probe_cannot_be_used_for_arbitrary_customer_or_session_queries(self):
  self.assertTrue(p.allowed('POST','/d1/database/'+p.STAGING_DB+'/query',{'sql':p.CLOCK_SQL,'params':[]}))
  self.assertFalse(p.allowed('POST','/d1/database/'+p.STAGING_DB+'/query',{'sql':'SELECT * FROM customer_idp_sessions_v1','params':[]}))

if __name__=='__main__':unittest.main()
