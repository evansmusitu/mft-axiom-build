import copy
import hashlib
import unittest
import urllib.parse
import refresh_public_login_prompt_20261203 as f
import deploy_existing_customer_link_stage_20261203 as p
import deploy_owner_login_stage_20261129 as identity
from test_resume_existing_customer_link_stage_20261203 import PreparedProvider,VERSION,MODULE

class Provider(PreparedProvider):
 def __init__(self):
  super().__init__();self.version=f.CURRENT;self.version_bindings[f.CURRENT]=copy.deepcopy(p.metadata(p.PUBLIC)['bindings']);self.start_probes=0;self.concurrent=False
 def probe(self,path):
  if path!='/auth/start':return super().probe(path)
  self.start_probes+=1
  if self.bad_probe:return 503,{},b'{}'
  u=identity.ISSUER+'/oauth/v2/authorize?'+urllib.parse.urlencode({'client_id':identity.CLIENT,'redirect_uri':identity.HOST+'/auth/callback',
   'response_type':'code','scope':'openid email','state':'S'*43,'nonce':'N'*43,'code_challenge':'C'*43,'code_challenge_method':'S256','max_age':'300','prompt':'login'})
  return 303,{'location':u,'set-cookie':'__Host-axiom_login='+'B'*43+'; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=300'},b''
 def call(self,method,path,body=None,content_type='application/json',missing=False):
  if self.concurrent and method=='POST' and path.endswith('/deployments') and body['versions'][0]['version_id']==VERSION:
   self.version='c306834c-8192-4f3c-b481-368d2d05cad8';raise p.Stop('PROVIDER_OUTCOME_UNKNOWN')
  return super().call(method,path,body,content_type,missing)

def refresh(api):return f.refresh(api,MODULE,hashlib.sha256(MODULE).hexdigest(),authorized=True,pause=lambda _:None)

class RefreshTests(unittest.TestCase):
 def test_only_public_upload_and_promotion_with_no_private_or_customer_mutation(self):
  api=Provider();r=refresh(api);self.assertEqual(r['status'],'FRESH_LOGIN_REQUEST_DEPLOYED_REAL_ACCEPTANCE_PENDING')
  self.assertEqual(api.writes_attempted,2);self.assertEqual(api.version,VERSION);self.assertFalse(r['real_identity_callback_accepted']);self.assertFalse(r['customer_login_accepted'])
  self.assertEqual(r['anonymous_pending_flows_created'],1);self.assertNotIn('location',str(r));self.assertNotIn('set-cookie',str(r))
 def test_wrong_artifact_digest_stops_before_provider_access(self):
  api=Provider();r=f.refresh(api,MODULE,'0'*64,authorized=True);self.assertEqual(r['reason_code'],'TESTED_BUILD_DIGEST_MISMATCH');self.assertEqual(api.history,[])
 def test_private_binding_drift_stops_before_mutation(self):
  api=Provider();api.settings[p.IDP]['bindings']=[];r=refresh(api);self.assertEqual(r['reason_code'],'PRIVATE_IDP_BINDING_DRIFT');self.assertEqual(api.writes_attempted,0)
 def test_failed_canary_rolls_back_using_version_resources(self):
  api=Provider();api.bad_probe=True;r=refresh(api);self.assertEqual(r['status'],'PUBLIC_REFRESH_HOLD');self.assertTrue(r['rollback_verified']);self.assertEqual(api.version,f.CURRENT);self.assertEqual(api.start_probes,4)
 def test_concurrent_third_party_deployment_is_preserved(self):
  api=Provider();api.concurrent=True;r=refresh(api);self.assertEqual(r['status'],'PUBLIC_STATE_REQUIRES_READBACK');self.assertFalse(r['rollback_verified']);self.assertNotEqual(api.version,f.CURRENT)
 def test_redirect_requires_exact_fixed_prompt_and_unchanged_reviewed_constraints(self):
  api=Provider();status,h,_=api.probe('/auth/start');self.assertTrue(f.valid_fresh_start(status,h))
  for replacement in ['none','','login&prompt=none','login&max_age=999999']:
   bad={**h,'location':h['location'].replace('prompt=login','prompt='+replacement)};self.assertFalse(f.valid_fresh_start(status,bad))
 def test_api_cannot_update_private_workers_secrets_production_or_sql(self):
  api=f.API('synthetic-token')
  for method,path in [('POST','/workers/scripts/'+p.IDP+'/versions'),('PUT','/workers/scripts/'+p.PUBLIC),('POST','/workers/scripts/'+p.AUTH+'/deployments'),
   ('POST','/workers/scripts/'+p.IDP+'/secrets'),('POST','/d1/database/'+p.STAGE_DB+'/query')]:
   with self.assertRaises(p.Stop):api.call(method,path,{})
  self.assertEqual(api.writes_attempted,0)

if __name__=='__main__':unittest.main()
