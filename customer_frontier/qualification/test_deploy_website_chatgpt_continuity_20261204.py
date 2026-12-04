"""Guarded rollout, secret inheritance and immutable-version rollback rehearsal."""
import copy
import email.parser
import email.policy
import hashlib
import json
import sqlite3
import unittest
from unittest.mock import patch,Mock
import deploy_website_chatgpt_continuity_20261204 as d

VERSIONS={d.PRIVATE:'11111111-1111-4111-8111-111111111111',d.PUBLIC:'22222222-2222-4222-8222-222222222222',d.AUTH:'33333333-3333-4333-8333-333333333333',d.HANDOFF:'44444444-4444-4444-8444-444444444444'}
FOREIGN='55555555-5555-4555-8555-555555555555'
MODULES={n:('export default {}; // synthetic '+n).encode() for n in d.BUNDLES}
DIGESTS={n:hashlib.sha256(b).hexdigest() for n,b in MODULES.items()}
class Provider:
 def __init__(self):
  self.live=d.PINS.copy();self.history=[];self.mutations=0;self.schema_writes=0;self.existing=False;self.no_recovery=False;self.canary_failure=False;self.foreign=False;self.inherit_race=False;self.bad_bindings=False;self.fail_promotion=False
  self.resources={name:{'id':ident,'resources':{'bindings':d.old_bindings(name),'script_runtime':{'compatibility_date':'2026-09-05' if name==d.AUTH else '2026-07-01','compatibility_flags':[]}}} for name,ident in d.PINS.items()}
  self.number={name:7 for name in self.live};self.latest={name:{'id':ident,'number':7} for name,ident in self.live.items()};self.upload_metadata={};self.databases={}
  for db in [d.STAGE,d.ACCOUNTS]:
   s=sqlite3.connect(':memory:');s.row_factory=sqlite3.Row
   paths=['customer_frontier/customer_control_plane/schema.sql','customer_frontier/customer_control_plane/new_customer_accounts_candidate.sql'] if db==d.STAGE else ['customer_frontier/qualification/fixtures/new_customer_authority_observed_20261203.sql','customer_frontier/qualification/fixtures/website_chatgpt_oauth_observed_20261204.sql']
   for p in paths:s.executescript((d.ROOT/p).read_text())
   self.databases[db]=s
 def close(self):
  for s in self.databases.values():s.close()
 def call(self,method,path,body=None,content_type='application/json',missing=False):
  assert d.allowed(method,path,body),(method,path)
  self.history.append((method,path,body))
  mutation=method!='GET' and not(path.endswith('/query') and body['sql'] in d.READS[path.split('/')[3]])
  self.mutations+=int(mutation);self.schema_writes+=int(mutation and path.endswith('/query'))
  if method=='GET' and path=='/workers/domains':return [{'hostname':h,'service':n,'enabled':True} for h,n in [('auth.mftintelligence.com',d.AUTH),('axiom-customer-staging.mftintelligence.com',d.PUBLIC)]]
  if path.endswith('/time_travel/bookmark'):return {} if self.no_recovery else {'bookmark':'00000001-00000001-00004e2f-'+'a'*32}
  if path.endswith('/query'):
   db=path.split('/')[3];sql=body['sql'];s=self.databases[db]
   if sql==d.SCHEMA:return self.rows([dict(x) for x in s.execute(sql)])
   if sql==d.ACCOUNT_COUNTS:return self.rows([{'customers':13,'active_customers':11,'clients':48,'claims':2,'signing_keys':1,'active_expected_keys':1}])
   if sql==d.STAGE_COUNTS:return self.rows([{'reservations':1,'active_reservations':1,'canonical_links':3,'identities':3,'tenants':3,'memberships':3,'signup_sessions':4,'fresh_sessions':0}])
   if sql==d.CLIENT:return self.rows([{'client_id':'public-dcr-id','redirect_uris_json':'["https://chatgpt.com/connector_platform_oauth_redirect"]'}])
   if sql==d.NEW_ACCOUNT_COUNTS:return self.rows([{'identity_links':0,'code_links':0,'token_links':0,'signup_routes':0}])
   if sql==d.NEW_STAGE_COUNTS:return self.rows([{'handoffs':0}])
   assert sql==d.migrations()[db]
   s.execute('BEGIN IMMEDIATE')
   try:
    for statement in d.statement_list(sql):s.execute(statement)
    s.commit()
   except Exception:s.rollback();raise
   return [{'success':True,'results':[],'meta':{'changed_db':True,'changes':0,'rows_written':0}}]
  name=path.split('/')[3]
  if method=='GET' and path.endswith('/settings'):return {} if self.existing else None
  if method=='GET' and path.endswith('/deployments'):return {'deployments':[{'created_on':'2026-12-04T00:00:00Z','versions':[{'version_id':self.live[name],'percentage':100}]}]}
  if method=='GET' and path.endswith('/subdomain'):return {'enabled':False,'previews_enabled':False}
  if method=='GET' and '/versions/' in path:
   ident=path.rsplit('/',1)[-1];v=self.resources[name] if ident==d.PINS.get(name) else {'id':ident,'resources':{'bindings':d.new_bindings(name),'script_runtime':{'compatibility_date':'2026-07-01'}}}
   return copy.deepcopy(v)
  if method=='GET' and path.endswith('/versions?per_page=2'):
   if self.latest[name]['id']==d.PINS.get(name):return {'items':[self.latest[name]]}
   return {'items':[self.latest[name],{'id':d.PINS[name],'number':7}]}
  if method=='POST' and path.endswith('/subdomain'):return {}
  if method=='PUT' or (method=='POST' and '/versions' in path):
   message=email.parser.BytesParser(policy=email.policy.default).parsebytes(('Content-Type: '+content_type+'\r\nMIME-Version: 1.0\r\n\r\n').encode()+body)
   meta=json.loads(next(p for p in message.iter_parts() if p.get_param('name',header='content-disposition')=='metadata').get_payload(decode=True));self.upload_metadata[name]=meta
   if name==d.HANDOFF:self.live[name]=VERSIONS[name]
   else:self.latest[name]={'id':VERSIONS[name],'number':9 if self.inherit_race and name==d.PRIVATE else 8}
   return {'id':VERSIONS[name]}
  if method=='POST' and path.endswith('/deployments'):
   self.live[name]=body['versions'][0]['version_id']
   if self.fail_promotion:self.fail_promotion=False;raise d.common.Stop('PROVIDER_OUTCOME_UNKNOWN')
   return {}
  raise AssertionError((method,path))
 @staticmethod
 def rows(rows):return [{'success':True,'results':rows,'meta':{'changed_db':False,'changes':0,'rows_written':0}}]
 def probe(self,url):
  if url==d.common.HOST+'/':return 200,{},b'Create account'
  if url.endswith('/account/setup'):return 303,{'location':d.common.HOST+'/auth/start?intent=login'},b''
  if url.endswith('/v1/customer/orders'):return 503,{},b'{"release_qualified":false}'
  if url.endswith('/health'):return 200,{},json.dumps({'issuer':'https://auth.mftintelligence.com','registered_clients':48,'oidc':True}).encode()
  if '/.well-known/' in url:return 200,{},json.dumps({'issuer':'https://auth.mftintelligence.com','jwks_uri':'https://auth.mftintelligence.com/.well-known/jwks.json','code_challenge_methods_supported':['S256']}).encode()
  handoff=d.common.HOST+'/auth/oauth/authorize?handoff='+'H'*43
  if url.startswith('https://auth.mftintelligence.com/oauth/authorize?'):
   if self.foreign:self.live[d.AUTH]=FOREIGN
   if self.canary_failure or self.foreign:return 503,{},b'Unavailable'
   return 200,{},('Sign in and connect <a href="'+handoff+'">Continue</a>').encode()
  start=d.common.HOST+'/auth/start?intent=login&oauth_handoff='+'H'*43
  if url==handoff:return 303,{'location':start},b''
  if url==start:
   return 303,{'location':d.common.ISSUER+'/oauth/v2/authorize?'+d.urllib.parse.urlencode({'client_id':d.common.CLIENT,'redirect_uri':d.common.HOST+'/auth/callback','prompt':'login','max_age':'300'})},b''
  raise AssertionError(url)

class Rollout(unittest.TestCase):
 def provider(self):
  p=Provider();self.addCleanup(p.close);return p
 def run_rollout(self,p,reviewed=True,modules=None):
  with patch.object(d,'BUNDLES',DIGESTS):return d.activate(p,modules or MODULES,reviewed=reviewed,pause=lambda _:None)
 def test_review_and_bundle_pins_fail_before_any_provider_call(self):
  for reviewed,modules in [(False,MODULES),(True,{k:b'wrong' for k in MODULES})]:
   p=self.provider();r=self.run_rollout(p,reviewed,modules);self.assertEqual(r['status'],'CONTINUITY_ROLLOUT_HOLD');self.assertEqual(p.history,[])
 def test_complete_rehearsal_applies_only_exact_empty_schemas_and_three_reviewed_promotions(self):
  p=self.provider();r=self.run_rollout(p);self.assertEqual(r['status'],'CONTINUITY_DEPLOYED_REAL_CHATGPT_ACCEPTANCE_PENDING',r)
  self.assertEqual(p.mutations,10);self.assertEqual(p.schema_writes,2);self.assertEqual(r['promotions_attempted'],[d.PRIVATE,d.PUBLIC,d.AUTH]);self.assertEqual(r['new_schema_objects'],{d.STAGE:5,d.ACCOUNTS:29})
  self.assertEqual(p.live,{**VERSIONS});self.assertFalse(r['customer_dml_by_deployment']);self.assertFalse(r['real_chatgpt_accepted'])
 def test_secret_is_only_inherited_from_pinned_latest_and_never_supplied_or_read(self):
  p=self.provider();self.run_rollout(p);meta=p.upload_metadata[d.PRIVATE]
  self.assertEqual(next(b for b in meta['bindings'] if b['name']=='NEW_CUSTOMER_FLOW_KEY'),{'name':'NEW_CUSTOMER_FLOW_KEY','type':'inherit','version_id':'latest'})
  self.assertFalse(any('/secrets' in path for _,path,_ in p.history));self.assertNotIn('secret_text',json.dumps(meta))
 def test_missing_recovery_point_refuses_all_mutations(self):
  p=self.provider();p.no_recovery=True;r=self.run_rollout(p);self.assertEqual(r['reason_code'],'DATABASE_RECOVERY_POINT_UNAVAILABLE');self.assertEqual(p.mutations,0)
 def test_preexisting_schema_collision_is_never_replaced_or_resumed_blindly(self):
  p=self.provider();p.databases[d.STAGE].execute('CREATE TABLE oauth_signup_handoffs_v1(collision TEXT)');r=self.run_rollout(p);self.assertEqual(r['reason_code'],'MIGRATION_OBJECT_COLLISION');self.assertEqual(p.mutations,0)
 def test_live_version_or_binding_drift_refuses_all_mutations(self):
  for change in ['version','binding']:
   p=self.provider()
   if change=='version':p.live[d.AUTH]=FOREIGN
   else:p.resources[d.PUBLIC]['resources']['bindings']=[]
   r=self.run_rollout(p);self.assertEqual(r['status'],'CONTINUITY_ROLLOUT_HOLD');self.assertEqual(p.mutations,0)
 def test_unreviewed_private_target_collision_refuses_all_mutations(self):
  p=self.provider();p.existing=True;r=self.run_rollout(p);self.assertEqual(r['reason_code'],'NEW_PRIVATE_TARGET_COLLISION');self.assertEqual(p.mutations,0)
 def test_concurrent_secret_version_upload_is_denied_before_promotion(self):
  p=self.provider();p.inherit_race=True;r=self.run_rollout(p);self.assertEqual(r['reason_code'],'SECRET_INHERITANCE_CONCURRENCY_HOLD');self.assertEqual(r['promotions_attempted'],[]);self.assertEqual(p.live[d.PRIVATE],d.PINS[d.PRIVATE])
 def test_failed_canary_restores_oauth_then_public_then_private_immutable_versions(self):
  p=self.provider();p.canary_failure=True;r=self.run_rollout(p);self.assertEqual(r['status'],'CONTINUITY_ROLLOUT_HOLD');self.assertTrue(r['rollback_verified']);self.assertEqual({n:p.live[n] for n in d.PINS},d.PINS)
  promotions=[path.split('/')[3] for method,path,_ in p.history if method=='POST' and path.endswith('/deployments')];self.assertEqual(promotions[-3:],[d.AUTH,d.PUBLIC,d.PRIVATE]);self.assertEqual(p.schema_writes,2)
 def test_concurrent_third_party_version_is_preserved_during_failure(self):
  p=self.provider();p.foreign=True;r=self.run_rollout(p);self.assertEqual(r['status'],'CONTINUITY_STATE_REQUIRES_READBACK');self.assertFalse(r['rollback_verified']);self.assertEqual(p.live[d.AUTH],FOREIGN);self.assertEqual(p.live[d.PUBLIC],d.PINS[d.PUBLIC]);self.assertEqual(p.live[d.PRIVATE],d.PINS[d.PRIVATE])
 def test_ambiguous_promotion_is_read_back_and_rolled_back_without_retrying_upload(self):
  p=self.provider();p.fail_promotion=True;r=self.run_rollout(p);self.assertTrue(r['rollback_verified']);self.assertEqual(p.live[d.PRIVATE],d.PINS[d.PRIVATE]);self.assertEqual(sum('/versions?' in path and method=='POST' for method,path,_ in p.history),1)
 def test_allowlist_denies_customer_dml_secrets_restore_dns_iam_and_unrelated_worker(self):
  p=d.API('synthetic-provider-token')
  for method,path,body in [('POST','/d1/database/'+d.ACCOUNTS+'/query',{'sql':'UPDATE customers SET status=\'active\'','params':[]}),('POST','/d1/database/'+d.STAGE+'/time_travel/restore',{}),('GET',d.PREFIX+d.PRIVATE+'/secrets',None),('PUT',d.PREFIX+d.AUTH,b'code'),('POST','/workers/scripts/unrelated/deployments',{}),('PUT','/workers/domains',{}),('GET','/tokens',None)]:
   with self.assertRaises(d.common.Stop):p.call(method,path,body)
  self.assertEqual(p.mutations,0)
 def partial(self):
  p=self.provider();p.readonly=True;p.resume_only=True;p.live[d.HANDOFF]=VERSIONS[d.HANDOFF];p.latest[d.PRIVATE]={'id':VERSIONS[d.PRIVATE],'number':8}
  hashes={}
  for db,s in p.databases.items():
   before=d.normalize([dict(x) for x in s.execute(d.SCHEMA)]);hashes[db]=hashlib.sha256(json.dumps(before,sort_keys=True).encode()).hexdigest();s.executescript(d.migrations()[db])
  return p,hashes
 def partial_read(self,p,hashes):
  with patch.object(d,'PARTIAL_PRIVATE',VERSIONS[d.PRIVATE]),patch.object(d,'PARTIAL_HANDOFF',VERSIONS[d.HANDOFF]),patch.object(d,'PARTIAL_SCHEMA_HASHES',hashes):return d.readback_partial(p)
 def test_partial_readback_matches_existing_state_without_replaying_any_mutation(self):
  p,h=self.partial();r=self.partial_read(p,h);self.assertEqual(r['status'],'PARTIAL_READBACK_MATCHED',r);self.assertTrue(r['pending_version_readable']);self.assertEqual(p.mutations,0);self.assertEqual(p.schema_writes,0)
  self.assertTrue(all(method=='GET' or (path.endswith('/query') and body['sql'] in d.READS[path.split('/')[3]]) for method,path,body in p.history))
 def test_partial_readback_denies_original_schema_or_active_version_drift_without_writes(self):
  for kind in ['schema','version']:
   p,h=self.partial()
   if kind=='schema':p.databases[d.ACCOUNTS].execute('ALTER TABLE customers ADD COLUMN synthetic_drift TEXT')
   else:p.live[d.AUTH]=FOREIGN
   r=self.partial_read(p,h);self.assertEqual(r['status'],'PARTIAL_READBACK_HOLD');self.assertEqual(p.mutations,0)
 def test_readonly_api_denies_even_normally_admitted_mutations_before_network(self):
  p=d.API('synthetic-provider-token',readonly=True)
  for method,path,body in [('POST','/d1/database/'+d.STAGE+'/query',{'sql':d.migrations()[d.STAGE],'params':[]}),('PUT',d.PREFIX+d.HANDOFF,b'code'),('POST',d.PREFIX+d.PRIVATE+'/versions?bindings_inherit=strict',b'code'),('POST',d.PREFIX+d.AUTH+'/deployments',{'strategy':'percentage','versions':[{'version_id':VERSIONS[d.AUTH],'percentage':100}]}),('POST',d.PREFIX+d.HANDOFF+'/subdomain',{'enabled':False,'previews_enabled':False})]:
   with self.assertRaisesRegex(d.common.Stop,'PARTIAL_READBACK_MUTATION_DENIED'):p.call(method,path,body)
  self.assertEqual(p.mutations,0)
 def resume(self,p,hashes,reviewed=True):
  with patch.object(d,'PARTIAL_PRIVATE',VERSIONS[d.PRIVATE]),patch.object(d,'PARTIAL_HANDOFF',VERSIONS[d.HANDOFF]),patch.object(d,'PARTIAL_SCHEMA_HASHES',hashes),patch.object(d,'BUNDLES',DIGESTS):return d.resume_partial(p,MODULES,reviewed=reviewed,pause=lambda _:None)
 def test_verified_partial_resume_reuses_signup_upload_and_never_replays_schemas_or_creation(self):
  p,h=self.partial();r=self.resume(p,h);self.assertEqual(r['status'],'CONTINUITY_DEPLOYED_REAL_CHATGPT_ACCEPTANCE_PENDING',r);self.assertEqual(p.mutations,5);self.assertEqual(p.schema_writes,0);self.assertEqual(p.live,VERSIONS)
  self.assertEqual(r['promotions_attempted'],[d.PRIVATE,d.PUBLIC,d.AUTH]);self.assertEqual(set(p.upload_metadata),{d.PUBLIC,d.AUTH});self.assertFalse(any(method=='PUT' or '/secrets' in path or '/subdomain' in path and method!='GET' for method,path,_ in p.history))
 def test_partial_resume_requires_review_exact_state_and_fresh_recovery_before_mutations(self):
  for kind in ['review','version','recovery']:
   p,h=self.partial()
   if kind=='version':p.live[d.PUBLIC]=FOREIGN
   if kind=='recovery':p.no_recovery=True
   r=self.resume(p,h,reviewed=kind!='review');self.assertEqual(r['status'],'CONTINUITY_ROLLOUT_HOLD');self.assertEqual(p.mutations,0)
 def test_partial_resume_canary_failure_rolls_back_all_promotions_without_touching_database(self):
  p,h=self.partial();p.canary_failure=True;r=self.resume(p,h);self.assertEqual(r['status'],'CONTINUITY_ROLLOUT_HOLD');self.assertTrue(r['rollback_verified']);self.assertEqual({n:p.live[n] for n in d.PINS},d.PINS);self.assertEqual(p.schema_writes,0)
 def test_partial_resume_preserves_concurrent_third_party_version(self):
  p,h=self.partial();p.foreign=True;r=self.resume(p,h);self.assertEqual(r['status'],'CONTINUITY_STATE_REQUIRES_READBACK');self.assertFalse(r['rollback_verified']);self.assertEqual(p.live[d.AUTH],FOREIGN)
 def test_version_propagation_retries_only_same_get_and_never_retries_other_errors(self):
  p=Mock();result={'id':VERSIONS[d.PUBLIC],'resources':{}};p.call.side_effect=[d.common.Stop('PROVIDER_HTTP_404_CODES_100146'),result]
  self.assertEqual(d.wait_version(p,d.PUBLIC,VERSIONS[d.PUBLIC],lambda _:None),result);self.assertEqual(p.call.call_count,2)
  self.assertTrue(all(c.args[:2]==('GET',d.PREFIX+d.PUBLIC+'/versions/'+VERSIONS[d.PUBLIC]) for c in p.call.call_args_list))
  for code in ['PROVIDER_HTTP_403_CODES_10000','PROVIDER_OUTCOME_UNKNOWN']:
   p=Mock();p.call.side_effect=d.common.Stop(code)
   with self.assertRaisesRegex(d.common.Stop,code):d.wait_version(p,d.PUBLIC,VERSIONS[d.PUBLIC],lambda _:None)
   self.assertEqual(p.call.call_count,1)
  p=Mock();p.call.side_effect=d.common.Stop('PROVIDER_HTTP_404_CODES_100146')
  with self.assertRaises(d.common.Stop):d.wait_version(p,d.PUBLIC,VERSIONS[d.PUBLIC],lambda _:None)
  self.assertEqual(p.call.call_count,6)
 def test_resume_only_api_denies_migrations_private_upload_creation_and_url_mutations(self):
  p=d.API('synthetic-provider-token',resume_only=True)
  for method,path,body in [('POST','/d1/database/'+d.STAGE+'/query',{'sql':d.migrations()[d.STAGE],'params':[]}),('PUT',d.PREFIX+d.HANDOFF,b'code'),('POST',d.PREFIX+d.PRIVATE+'/versions?bindings_inherit=strict',b'code'),('POST',d.PREFIX+d.HANDOFF+'/subdomain',{'enabled':False,'previews_enabled':False})]:
   with self.assertRaisesRegex(d.common.Stop,'PARTIAL_RESUME_OPERATION_DENIED'):p.call(method,path,body)
  self.assertEqual(p.mutations,0)
if __name__=='__main__':unittest.main()
