import copy
import hashlib
import unittest
import refresh_new_customer_form_origin_20261203 as f

NEW='29f2f5dc-b9ee-4ab7-a742-785c1c56ca97'
OTHER='f33a1a85-002a-4e0a-9cc5-b28f6648bbab'
MODULE=b'export default {fetch(){return new Response("synthetic")}}'
DIGEST=hashlib.sha256(MODULE).hexdigest()

class Provider:
 def __init__(self):
  self.version=f.CURRENT;self.private=f.PRIVATE_VERSION;self.history=[];self.writes_attempted=0;self.bad_canary=False;self.concurrent=False
  self.bindings={f.CURRENT:f.deployed.public_bindings(),NEW:f.deployed.public_bindings(),f.PRIVATE_VERSION:f.deployed.private_bindings(None)}
  self.urls={'enabled':False,'previews_enabled':False}
 def call(self,method,path,body=None,*args,**kwargs):
  assert f.allowed(method,path,body),(method,path)
  self.history.append((method,path));self.writes_attempted+=int(method!='GET')
  if method=='GET' and path.endswith('/deployments'):
   value=self.version if path.startswith('/workers/scripts/'+f.deployed.PUBLIC+'/') else self.private
   return {'deployments':[{'created_on':'2026-12-03T00:00:00Z','versions':[{'version_id':value,'percentage':100}]}]}
  if method=='GET' and '/versions/' in path:
   ident=path.rsplit('/',1)[-1];return {'id':ident,'resources':{'bindings':copy.deepcopy(self.bindings[ident])}}
  if method=='GET' and path.endswith('/subdomain'):return self.urls
  if method=='POST' and path.endswith('/versions'):return {'id':NEW}
  if method=='POST' and path.endswith('/deployments'):
   if self.concurrent:self.version=OTHER;raise f.common.Stop('PROVIDER_OUTCOME_UNKNOWN')
   self.version=body['versions'][0]['version_id'];return {}
  raise AssertionError((method,path))
 def probe(self,path):
  if path=='/':return (503,{},b'{}') if self.bad_canary else (200,{'referrer-policy':'no-referrer'},b'Create account')
  if path=='/account/setup':return 303,{'location':f.deployed.prior.HOST+'/auth/start?intent=login'},b''
  if path=='/v1/customer/orders':return 503,{},b'{"release_qualified":false}'
  raise AssertionError(path)

def run(api):return f.refresh(api,MODULE,DIGEST,authorized=True,pause=lambda _:None)

class RefreshTests(unittest.TestCase):
 def test_only_public_upload_and_promotion(self):
  api=Provider();out=run(api);self.assertEqual(out['status'],'PUBLIC_FORM_ORIGIN_REFRESHED_REAL_ACCEPTANCE_PENDING')
  self.assertEqual(api.version,NEW);self.assertEqual(api.writes_attempted,2);self.assertFalse(out['real_customer_creation_accepted'])
  self.assertTrue(all(path.startswith('/workers/scripts/'+f.deployed.PUBLIC+'/') for method,path in api.history if method!='GET'))
 def test_authorization_and_digest_fail_before_provider_access(self):
  for authorized,digest in [(False,DIGEST),(True,'0'*64)]:
   api=Provider();out=f.refresh(api,MODULE,digest,authorized=authorized);self.assertEqual(out['status'],'PUBLIC_FORM_REFRESH_HOLD');self.assertEqual(api.history,[])
 def test_public_and_private_drift_prevent_writes(self):
  for target in [f.CURRENT,f.PRIVATE_VERSION]:
   api=Provider();api.bindings[target]=[];out=run(api);self.assertEqual(out['status'],'PUBLIC_FORM_REFRESH_HOLD');self.assertEqual(api.writes_attempted,0)
 def test_private_public_url_prevents_writes(self):
  api=Provider();api.urls['enabled']=True;self.assertEqual(run(api)['reason_code'],'PRIVATE_PUBLIC_URL_DRIFT');self.assertEqual(api.writes_attempted,0)
 def test_failed_canary_rolls_back_immutable_version(self):
  api=Provider();api.bad_canary=True;out=run(api);self.assertEqual(out['status'],'PUBLIC_FORM_REFRESH_HOLD');self.assertTrue(out['rollback_verified']);self.assertEqual(api.version,f.CURRENT);self.assertEqual(api.writes_attempted,3)
 def test_concurrent_third_party_version_is_never_overwritten(self):
  api=Provider();api.concurrent=True;out=run(api);self.assertEqual(out['status'],'PUBLIC_STATE_REQUIRES_READBACK');self.assertFalse(out['rollback_verified']);self.assertEqual(api.version,OTHER);self.assertEqual(api.writes_attempted,2)
 def test_provider_allowlist_denies_sql_secrets_private_uploads_and_arbitrary_traffic(self):
  api=f.API('synthetic-token')
  for method,path,body in [('POST','/d1/database/'+f.deployed.STAGE+'/query',{}),('POST','/workers/scripts/'+f.deployed.PRIVATE+'/versions',b'x'),('PUT','/workers/scripts/'+f.deployed.PRIVATE,b'x'),('POST','/workers/scripts/'+f.deployed.PUBLIC+'/secrets',{}),('POST','/workers/scripts/musitu-axiom-oauth/deployments',{}),('GET','/workers/scripts/'+f.deployed.PUBLIC+'/versions/not-a-version',None)]:
   with self.assertRaises(f.common.Stop):api.call(method,path,body)
  self.assertEqual(api.writes_attempted,0)
 def test_unverified_business_admission_forces_rollback(self):
  api=Provider();prior=api.probe;api.probe=lambda path:(200,{},b'{"release_qualified":true}') if path=='/v1/customer/orders' else prior(path)
  out=run(api);self.assertEqual(out['reason_code'],'BUSINESS_ROUTE_NOT_CLOSED');self.assertTrue(out['rollback_verified'])

if __name__=='__main__':unittest.main()
