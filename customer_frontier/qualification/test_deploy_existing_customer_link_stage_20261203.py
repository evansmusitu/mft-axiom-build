import copy
import json
import unittest
import deploy_existing_customer_link_stage_20261203 as p

OLD='cc669772-a210-4d78-bda0-1c167d99814c'
NEW='56ea52d0-883c-4a6d-bb76-56b9da8d2f55'
def preflight():
 return ({'source_d1':p.STAGE_DB,'schema_exact_match':True},
  {'database_uuid':p.STAGE_DB,'foreign_key_zero_violations':True,'counts':{'active':{'active_tenants':0,'active_memberships':0,'active_canonical_links':0}}},
  {'status':'EXISTING_CUSTOMER_PROOF_PREREQUISITES_OBSERVED','current_oauth_database_matched':True,'production_and_staging_storage_distinct':True,'sql_writes':0,'provider_mutations':0})

class Provider:
 def __init__(self):
  self.writes_attempted=0;self.history=[];self.version=OLD;self.private_urls={};self.fail_public=False;self.fail_rollback=False;self.bad_probe=False;self.drift=False;self.public_reads=0
  self.initial={'bindings':[
   {'name':'CUSTOMER_IDP_BROWSER','type':'service','service':p.IDP,'environment':'production'},
   {'name':'CUSTOMER_IDP_STAGING_ADMITTED','type':'plain_text','text':'qualified_staging'},
   {'name':'CUSTOMER_IDP_ROUTE_ADMITTED','type':'plain_text','text':'qualified_private_binding'}]}
  self.settings={p.PUBLIC:copy.deepcopy(self.initial),p.AUTH:{'bindings':[{'name':'AXIOM_DB','type':'d1','id':p.CUSTOMER_DB}]},p.IDP:{'bindings':[
   {'name':'IDP_SESSION_DB','type':'d1','id':p.STAGE_DB},{'name':'CUSTOMER_IDP_STAGING_ADMITTED','type':'plain_text','text':'qualified_staging'},
   {'name':'CUSTOMER_IDP_FLOW_KEY','type':'secret_text'}]}}
 def call(self,method,path,body=None,content_type='application/json',missing=False):
  if not p.allowed(method,path):raise AssertionError('Deployment exceeded bounded target')
  self.history.append((method,path));self.writes_attempted+=int(method!='GET')
  if path=='/workers/domains':return [{'hostname':'axiom-customer-staging.mftintelligence.com','service':p.PUBLIC,'enabled':True}]
  name=path.split('/')[3]
  if path.endswith('/settings'):
   if name==p.PUBLIC:
    self.public_reads+=1
    if self.drift and self.public_reads==2:return {'bindings':[]}
   return copy.deepcopy(self.settings.get(name))
  if path.endswith('/deployments'):
   if method=='POST':
    if self.fail_rollback:raise p.Stop('PROVIDER_OUTCOME_UNKNOWN')
    self.version=OLD;self.settings[p.PUBLIC]=copy.deepcopy(self.initial)
   return {'deployments':[{'created_on':'2026-12-03T00:00:00Z','versions':[{'version_id':self.version,'percentage':100}]}]}
  if path.endswith('/subdomain'):
   if method=='POST':self.private_urls[name]=copy.deepcopy(body)
   return self.private_urls.get(name,{'enabled':True,'previews_enabled':True})
  if method=='PUT':
   value=json.loads(body.split(b'\r\n\r\n',1)[1].split(b'\r\n--',1)[0]);self.settings[name]={'bindings':value['bindings']}
   if name==p.PUBLIC:
    self.version=NEW
    if self.fail_public:raise p.Stop('PROVIDER_OUTCOME_UNKNOWN')
   return {}
  raise AssertionError('Unexpected fake provider request')
 def probe(self,path):
  if path=='/account/link':return (403 if self.bad_probe else 303),{'Location':p.HOST+'/auth/start'},b''
  return 503,{},b'{"release_qualified":false}'

def activate(api,**options):return p.activate(api,{'proof':b'synthetic-proof-module','link':b'synthetic-link-module','frontdoor':b'synthetic-ingress-module'},*preflight(),authorized=options.get('authorized',True))

class DeploymentTests(unittest.TestCase):
 def test_bounded_activation_adds_only_two_private_targets_and_existing_stage_route(self):
  api=Provider();result=activate(api)
  self.assertEqual(result['status'],'READY_FOR_REAL_ACCOUNT_KEY_PROOF');self.assertEqual(api.writes_attempted,5)
  for key in ['customer_key_possession_verified','canonical_mapping_created','customer_login_accepted','production_workers_modified','shared_token_policies_modified']:
   self.assertIs(result[key],False)
  self.assertTrue(p.settings_match(p.PUBLIC,api.settings[p.PUBLIC]));self.assertTrue(p.settings_match(p.PROOF,api.settings[p.PROOF]));self.assertTrue(p.settings_match(p.LINK,api.settings[p.LINK]))
  self.assertEqual(api.settings[p.AUTH]['bindings'][0]['id'],p.CUSTOMER_DB)

 def test_target_guard_denies_production_worker_idp_secret_token_and_sql_changes(self):
  for method,path in [('PUT','/workers/scripts/'+p.AUTH),('PUT','/workers/scripts/'+p.IDP),('POST','/workers/scripts/'+p.IDP+'/secrets'),
   ('POST','/d1/database/'+p.CUSTOMER_DB+'/query'),('POST','/tokens'),('PUT','/workers/scripts/unrelated-project'),('DELETE','/workers/scripts/'+p.LINK)]:
   with self.subTest(path=path):self.assertFalse(p.allowed(method,path))

 def test_no_authority_or_dirty_canonical_state_results_in_zero_writes(self):
  api=Provider();self.assertEqual(activate(api,authorized=False)['status'],'ACTIVATION_HOLD');self.assertEqual(api.writes_attempted,0)
  schema,counts,owner=preflight();counts['counts']['active']['active_canonical_links']=1
  result=p.activate(api,{'proof':b'x','link':b'x','frontdoor':b'x'},schema,counts,owner,authorized=True)
  self.assertEqual(result['reason_code'],'EXISTING_CANONICAL_ACTIVITY_HOLD');self.assertEqual(api.writes_attempted,0)

 def test_preexisting_private_target_is_not_overwritten(self):
  api=Provider();api.settings[p.PROOF]={'bindings':[]};result=activate(api)
  self.assertEqual(result['reason_code'],'PRIVATE_TARGET_ALREADY_EXISTS');self.assertEqual(api.writes_attempted,0)

 def test_live_production_binding_drift_stops_before_new_access_is_created(self):
  api=Provider();api.settings[p.AUTH]['bindings'][0]['id']=p.STAGE_DB;result=activate(api)
  self.assertEqual(result['reason_code'],'LIVE_CUSTOMER_BINDING_DRIFT');self.assertEqual(api.writes_attempted,0)

 def test_stage_drift_after_private_preparation_does_not_publish_the_route(self):
  api=Provider();api.drift=True;result=activate(api)
  self.assertEqual(result['reason_code'],'STAGING_INGRESS_CHANGED_DURING_PREPARATION');self.assertFalse(result['public_update_attempted']);self.assertEqual(api.writes_attempted,4)

 def test_ambiguous_public_upload_rolls_back_exact_previous_version_and_bindings(self):
  api=Provider();api.fail_public=True;result=activate(api)
  self.assertEqual(result['status'],'ACTIVATION_HOLD');self.assertTrue(result['public_rollback_verified']);self.assertEqual(api.version,OLD);self.assertEqual(api.settings[p.PUBLIC],api.initial)

 def test_unverified_public_rollback_is_reported_as_unknown_and_never_as_success(self):
  api=Provider();api.bad_probe=True;api.fail_rollback=True;result=activate(api)
  self.assertEqual(result['status'],'PUBLIC_STATE_REQUIRES_OWNER_READBACK');self.assertFalse(result['public_rollback_verified']);self.assertFalse(result['customer_login_accepted'])

if __name__=='__main__':unittest.main()
