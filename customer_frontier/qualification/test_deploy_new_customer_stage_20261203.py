import json
import sqlite3
import unittest
from pathlib import Path
import deploy_new_customer_stage_20261203 as d
import deploy_existing_customer_link_stage_20261203 as p
import deploy_owner_login_stage_20261129 as c

NEW='48c13175-b36b-4149-8eb9-e991db4d0fe1'
PV='878cf691-50c7-4cb8-9680-82a80237c6f0'
MODULES={'private':b'synthetic-private-code','public':b'synthetic-public-code'}
class Provider:
 def __init__(self):
  self.db=sqlite3.connect(':memory:');self.db.row_factory=sqlite3.Row
  root=Path('customer_frontier/customer_control_plane')
  self.db.executescript((root/'schema.sql').read_text()+(root/'zitadel_session_broker_candidate.sql').read_text())
  self.schema=d.SCHEMA_PATH.read_text();self.version=d.CURRENT;self.private=False;self.writes_attempted=0;self.calls=[];self.bad_probe=False;self.old_probes=0;self.fail_recovery=False
 def close(self):self.db.close()
 def call(self,method,path,body=None,content_type='application/json',missing=False):
  assert d.allowed(method,path,body,self.schema),'out of new cohort scope';self.calls.append((method,path))
  if method!='GET' and not(path.endswith('/query') and body['sql'] in [d.INVENTORY,d.COUNTS,d.NEW_COUNTS]):self.writes_attempted+=1
  if path.endswith('/time_travel/bookmark'):return {} if self.fail_recovery else {'bookmark':'synthetic-before-new-cohort-bookmark'}
  if path=='/workers/domains':return [{'hostname':'axiom-customer-staging.mftintelligence.com','service':d.PUBLIC,'enabled':True}]
  if path.endswith('/query'):
   if body['sql']==self.schema:self.db.executescript(self.schema);return [{'success':True,'results':[],'meta':{'changed_db':True}}]
   return [{'success':True,'results':[dict(r) for r in self.db.execute(body['sql'])],'meta':{'changed_db':False,'changes':0,'rows_written':0}}]
  if path=='/workers/scripts/'+p.IDP+'/settings':return {'bindings':[{'name':'IDP_SESSION_DB','type':'d1','id':p.STAGE_DB},{'name':'CUSTOMER_IDP_FLOW_KEY','type':'secret_text'},{'name':'CUSTOMER_IDP_STAGING_ADMITTED','type':'plain_text','text':'qualified_staging'}]}
  if method=='PUT':self.private=True;return {}
  if path=='/workers/scripts/'+d.PRIVATE+'/settings':return {'bindings':d.private_bindings(None)} if self.private else None
  if path.endswith('/subdomain'):return {'enabled':False,'previews_enabled':False}
  if path.endswith('/versions') and method=='POST':return {'id':NEW}
  if '/versions/' in path:
   ident=path.rsplit('/',1)[1];return {'id':ident,'resources':{'bindings':d.private_bindings(None) if d.PRIVATE in path else d.public_bindings() if ident==NEW else p.metadata(p.PUBLIC)['bindings']}}
  if path.endswith('/deployments'):
   if method=='POST':self.version=body['versions'][0]['version_id']
   return {'deployments':[{'created_on':'2026-12-03T00:00:00Z','versions':[{'version_id':PV if d.PRIVATE in path else self.version,'percentage':100}]}]}
  raise AssertionError(path)
 def probe(self,path):
  if path=='/auth/start?intent=register':
   self.old_probes+=1
   if self.bad_probe:return 503,{},b'{}'
   u=c.ISSUER+'/oauth/v2/authorize?'+d.urllib.parse.urlencode({'client_id':c.CLIENT,'redirect_uri':p.HOST+'/auth/callback','response_type':'code','scope':'openid email urn:zitadel:iam:org:id:397931885717636395','state':'S'*43,'nonce':'N'*43,'code_challenge':'C'*43,'code_challenge_method':'S256','max_age':'300','prompt':'create'})
   return 303,{'location':u,'set-cookie':'__Host-axiom_signup_flow='+'B'*43+'; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=900'},b''
  if path=='/account/setup':return 303,{'location':p.HOST+'/auth/start?intent=login'},b''
  if path=='/':return 200,{},b'Create account'
  if path=='/v1/customer/orders':return 503,{},b'{}'
  raise AssertionError(path)

class Tests(unittest.TestCase):
 def provider(self):p=Provider();self.addCleanup(p.close);return p
 def test_additive_schema_and_new_private_only_leave_old_schema_and_counts_unchanged(self):
  p=self.provider();before=d.normalized(d.query(p,d.INVENTORY));r=d.activate(p,MODULES,p.schema,authorized=True,pause=lambda _:None)
  self.assertEqual(r['status'],'NEW_ACCOUNT_SIGNUP_DEPLOYED_REAL_ACCEPTANCE_PENDING');self.assertEqual(r['provider_mutations_attempted'],5);self.assertTrue(r['original_schema_and_counts_unchanged']);self.assertFalse(r['real_customer_created'])
  self.assertEqual(d.normalized([x for x in d.query(p,d.INVENTORY) if not x['tbl_name'].startswith('customer_signup_')]),before)
 def test_missing_recovery_point_stops_before_any_schema_or_worker_mutation(self):
  p=self.provider();p.fail_recovery=True;r=d.activate(p,MODULES,p.schema,authorized=True);self.assertEqual(r['reason_code'],'STAGING_RECOVERY_POINT_MISSING');self.assertEqual(p.writes_attempted,0)
 def test_existing_namespace_collision_stops_without_overwriting_or_reinitializing(self):
  p=self.provider();p.db.executescript('CREATE TABLE customer_signup_existing(id TEXT)');r=d.activate(p,MODULES,p.schema,authorized=True);self.assertEqual(r['reason_code'],'SCHEMA_NAMESPACE_COLLISION');self.assertEqual(p.writes_attempted,0)
 def test_failed_public_canary_restores_original_version_and_keeps_new_schema_inert(self):
  p=self.provider();p.bad_probe=True;r=d.activate(p,MODULES,p.schema,authorized=True,pause=lambda _:None);self.assertTrue(r['rollback_verified']);self.assertEqual(p.version,d.CURRENT);self.assertEqual(p.old_probes,4);self.assertEqual(r['status'],'NEW_COHORT_ACTIVATION_HOLD')
 def test_migration_cannot_touch_any_existing_or_production_namespace(self):
  with self.assertRaises(c.Stop):d.reviewed_schema('CREATE TABLE customers(id TEXT)')
  with self.assertRaises(c.Stop):d.reviewed_schema('CREATE TABLE customer_signup_a(id TEXT);CREATE INDEX bad ON customer_signup_a(id)')
 def test_transport_denies_production_queries_existing_secrets_worker_writes_and_public_private_urls(self):
  for method,path,body in [('POST','/d1/database/'+p.CUSTOMER_DB+'/query',{'sql':'INSERT INTO customers VALUES(1)','params':[]}),('POST','/workers/scripts/'+p.IDP+'/secrets',{}),('PUT','/workers/scripts/'+p.AUTH,b'code'),('PUT','/workers/scripts/'+p.PUBLIC,b'code'),('POST','/workers/scripts/'+d.PRIVATE+'/subdomain',{'enabled':True,'previews_enabled':True})]:
   self.assertFalse(d.allowed(method,path,body,'safe_schema'))
 def test_recovery_is_a_retained_bookmark_without_an_automatic_database_restore(self):
  p=self.provider();r=d.activate(p,MODULES,p.schema,authorized=True,pause=lambda _:None);self.assertIn('staging_recovery_bookmark',r);self.assertFalse(any('restore' in path for _,path in p.calls))

if __name__=='__main__':unittest.main()
