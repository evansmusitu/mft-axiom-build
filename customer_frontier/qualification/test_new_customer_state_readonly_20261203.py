import copy
import sqlite3
import unittest
from pathlib import Path
import new_customer_state_readonly_20261203 as q

class Tests(unittest.TestCase):
 def test_fixed_queries_are_readonly_and_valid_against_actual_reviewed_schemas(self):
  root=Path(__file__).resolve().parents[1];stage=sqlite3.connect(':memory:');account=sqlite3.connect(':memory:')
  self.addCleanup(stage.close);self.addCleanup(account.close)
  # D1's guarded SQL surface does not admit SQLite engine introspection.
  # Keep this diagnostic usable when sqlite_version() is denied by the host.
  stage.set_authorizer(lambda action,arg1,arg2,db,source: sqlite3.SQLITE_DENY if action==sqlite3.SQLITE_FUNCTION and arg2=='sqlite_version' else sqlite3.SQLITE_OK)
  stage.executescript((root/'customer_control_plane/schema.sql').read_text());stage.executescript((root/'customer_control_plane/new_customer_accounts_candidate.sql').read_text())
  account.executescript((root/'qualification/fixtures/new_customer_authority_observed_20261203.sql').read_text())
  for kind,(db,sql) in q.QUERIES.items():
   conn=stage if db==q.STAGE else account;conn.row_factory=sqlite3.Row
   rows=[dict(x) for x in conn.execute(sql)]
   value=[{'success':True,'meta':{'changed_db':False,'changes':0,'rows_written':0},'results':rows}]
   q.validate(kind,value)
   self.assertTrue(q.allowed('POST','/d1/database/'+db+'/query',{'sql':sql,'params':[]}))
   self.assertEqual(conn.total_changes,0)
 def test_raw_identity_fields_or_write_metadata_are_rejected(self):
  base=[{'success':True,'meta':{'changed_db':False,'changes':0,'rows_written':0},'results':[{k:0 for k in q.EXPECTED['staging']}]}]
  for patch in [{'changed_db':True},{'changes':1},{'rows_written':1}]:
   x=copy.deepcopy(base);x[0]['meta'].update(patch)
   with self.assertRaises(q.Hold):q.validate('staging',x)
  x=copy.deepcopy(base);x[0]['results'][0]['subject']='synthetic-private'
  with self.assertRaises(q.Hold):q.validate('staging',x)
 def test_writes_secrets_arbitrary_queries_and_other_targets_are_not_allowed(self):
  for method,path,body in [('POST','/workers/scripts/'+q.deployed.PRIVATE+'/versions',b'x'),('GET','/workers/scripts/'+q.deployed.PRIVATE+'/secrets',None),('POST','/d1/database/'+q.STAGE+'/query',{'sql':'SELECT * FROM customer_signup_sessions_v1','params':[]}),('DELETE','/d1/database/'+q.STAGE,None)]:self.assertFalse(q.allowed(method,path,body))
if __name__=='__main__':unittest.main()
