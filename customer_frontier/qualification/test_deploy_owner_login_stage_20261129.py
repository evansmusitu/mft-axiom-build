"""Synthetic transport checks only; no provider credentials or network access."""
import copy,json,unittest,urllib.parse
import deploy_owner_login_stage_20261129 as m

OLD='11111111-1111-4111-8111-111111111111'
NEW='22222222-2222-4222-8222-222222222222'
def readiness():
 return ({'schema_exact_match':True,'source_d1':m.DATABASE,'pending_flow_count':0,'processing_flow_count':0,'unexpired_active_session_count':0},
  {'database_uuid':m.DATABASE,'foreign_key_zero_violations':True,'counts':{'active':dict.fromkeys(['active_tenants','active_memberships','active_canonical_links','unexpired_active_sessions'],0)}})
class Fake:
 def __init__(self,existing=False,drift=False,bad_redirect=False,lost=False,rollback_failed=False):
  self.existing=existing;self.drift=drift;self.bad_redirect=bad_redirect;self.lost=lost;self.rollback_failed=rollback_failed
  self.writes_attempted=0;self.calls=[];self.public=False;self.private=None;self.flow_key=None
 def call(self,method,path,body=None,ctype=None,missing=False):
  assert m.allowed(method,path),(method,path)
  self.calls.append((method,path));self.writes_attempted+=method!='GET'
  if method=='GET' and path=='/workers/domains':return [{'hostname':urllib.parse.urlsplit(m.HOST).hostname,'service':m.PUBLIC,'enabled':True}]
  if method=='GET' and path.endswith('/deployments'):
   return {'deployments':[{'created_on':'2026-11-29T00:00:00Z','versions':[{'version_id':NEW if self.public else OLD,'percentage':100}]}]}
  if method=='GET' and path=='/workers/scripts/'+m.PRIVATE+'/settings':return {'bindings':[]} if self.existing else self.private
  if method=='GET' and path=='/workers/scripts/'+m.PUBLIC+'/settings':return {'bindings':[{'type':'d1','name':'UNEXPECTED'}]} if self.drift else {'bindings':self.public_bindings if self.public else []}
  if path.endswith('/subdomain'):return {'enabled':False,'previews_enabled':False}
  if method=='PUT':
   # Read the metadata of the synthetic request, without emitting key material.
   metadata=json.loads(body.split(b'\r\n\r\n',1)[1].split(b'\r\n--',1)[0]);bindings=metadata['bindings']
   if path=='/workers/scripts/'+m.PRIVATE:
    self.flow_key=next(x['text'] for x in bindings if x['type']=='secret_text')
    self.private={'bindings':[{k:v for k,v in x.items() if not(x['type']=='secret_text' and k=='text')} for x in bindings]}
   else:
    self.public=True;self.public_bindings=bindings
    if self.lost:raise m.Stop('PROVIDER_OUTCOME_UNKNOWN')
   return {'id':path.rsplit('/',1)[-1]}
  if method=='POST' and path.endswith('/deployments'):
   if self.rollback_failed:raise m.Stop('PROVIDER_OUTCOME_UNKNOWN')
   assert body['versions']==[{'version_id':OLD,'percentage':100}];self.public=False;return {}
  raise AssertionError((method,path))
 def probe(self,path):
  if path=='/v1/customer/me':return 503,{},b'{"release_qualified":false}'
  dest=m.ISSUER+'/oauth/v2/authorize?'+urllib.parse.urlencode({'client_id':m.CLIENT,'redirect_uri':m.HOST+'/auth/callback','response_type':'code','scope':'openid email','state':'S'*43,'nonce':'N'*43,'code_challenge':'C'*43,'code_challenge_method':'S256','max_age':'300'})
  return 303,{'Location':'https://example.invalid/' if self.bad_redirect else dest,'Set-Cookie':'__Host-axiom_login='+'B'*43+'; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=300'},b''

class Activation(unittest.TestCase):
 def run_case(self,api,**kw):
  schema,counts=readiness();return m.activate(api,{'private':b'synthetic-private','frontdoor':b'synthetic-frontdoor'},schema,counts,**kw)
 def test_requires_explicit_owner_context_before_any_provider_call(self):
  api=Fake();r=self.run_case(api);self.assertEqual(api.calls,[]);self.assertEqual(r['status'],'ACTIVATION_HOLD')
 def test_rejects_other_accounts_workers_and_mutation_types(self):
  for method,path in [('DELETE','/workers/scripts/'+m.PUBLIC),('PUT','/workers/scripts/unrelated-project'),('POST','/d1/database/'+m.DATABASE+'/query'),('GET','https://example.invalid')]:
   self.assertFalse(m.allowed(method,path))
 def test_no_reuse_when_current_accounts_or_sessions_are_active(self):
  schema,counts=readiness();counts['counts']['active']['active_canonical_links']=1
  api=Fake();r=m.activate(api,{'private':b'p','frontdoor':b'f'},schema,counts,authorized=True)
  self.assertEqual(api.calls,[]);self.assertEqual(r['reason_code'],'EXISTING_ACTIVE_CUSTOMER_HOLD')
 def test_no_overwrite_of_preexisting_private_service(self):
  api=Fake(existing=True);r=self.run_case(api,authorized=True)
  self.assertEqual(api.writes_attempted,0);self.assertEqual(r['reason_code'],'PRIVATE_WORKER_ALREADY_EXISTS')
 def test_no_overwrite_of_changed_staging_bindings(self):
  api=Fake(drift=True);r=self.run_case(api,authorized=True)
  self.assertEqual(api.writes_attempted,0);self.assertEqual(r['reason_code'],'STAGING_BINDING_DRIFT')
 def test_valid_activation_exposes_only_signin_and_never_exports_the_flow_key(self):
  api=Fake();r=self.run_case(api,authorized=True)
  self.assertEqual(r['status'],'STAGING_SIGNIN_READY_FOR_REAL_MFA');self.assertEqual(api.writes_attempted,3)
  self.assertFalse(r['customer_api_enabled']);self.assertFalse(r['customer_ownership_accepted']);self.assertFalse(r['real_mfa_accepted'])
  self.assertNotIn(api.flow_key,json.dumps(r));self.assertEqual(len(api.flow_key),43)
  self.assertTrue(r['anonymous_auth_flow_may_have_been_created'])
 def test_bad_live_redirect_rolls_back_the_public_worker(self):
  api=Fake(bad_redirect=True);r=self.run_case(api,authorized=True)
  self.assertEqual(r['status'],'ACTIVATION_HOLD');self.assertTrue(r['public_rollback_verified']);self.assertFalse(api.public)
 def test_lost_upload_response_still_attempts_and_verifies_rollback(self):
  api=Fake(lost=True);r=self.run_case(api,authorized=True)
  self.assertTrue(r['public_rollback_verified']);self.assertFalse(api.public)
 def test_unconfirmed_rollback_is_reported_as_unknown_public_state(self):
  api=Fake(lost=True,rollback_failed=True);r=self.run_case(api,authorized=True)
  self.assertEqual(r['status'],'PUBLIC_STATE_REQUIRES_OWNER_READBACK');self.assertFalse(r['public_rollback_verified'])
 def test_missing_or_mixed_previous_version_prevents_activation(self):
  for data in [{},{'deployments':[{'created_on':'now','versions':[{'version_id':OLD,'percentage':50},{'version_id':NEW,'percentage':50}]}]}]:
   with self.assertRaises(m.Stop):m.latest_version(data)

if __name__=='__main__':unittest.main()
