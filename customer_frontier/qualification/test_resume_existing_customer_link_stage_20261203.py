import copy
import hashlib
import unittest
from unittest.mock import patch
import resume_existing_customer_link_stage_20261203 as r
import deploy_existing_customer_link_stage_20261203 as p
from test_deploy_existing_customer_link_stage_20261203 import Provider

VERSION='890a569e-3d52-424d-bfa5-a8d3b7fbe75d'
MODULE=b'synthetic-known-public-bundle'
class PreparedProvider(Provider):
 def __init__(self):
  super().__init__();self.version=r.ORIGINAL;self.probes=0;self.old_until=0;self.fail_promotion=False
  self.version_bindings={r.ORIGINAL:copy.deepcopy(self.initial['bindings']),VERSION:p.metadata(p.PUBLIC)['bindings']}
  self.settings[p.PUBLIC]={'bindings':p.metadata(p.PUBLIC)['bindings']}
  for name,ident in r.PRIVATE_VERSIONS.items():
   self.settings[name]={'bindings':p.metadata(name)['bindings']};self.private_urls[name]={'enabled':False,'previews_enabled':False}
   self.version_bindings[ident]=p.metadata(name)['bindings']
 def call(self,method,path,body=None,content_type='application/json',missing=False):
  if not r.allowed(method,path):raise AssertionError('Resume exceeded public-only scope')
  name=path.split('/')[3]
  if '/versions/' in path:
   self.history.append((method,path));ident=path.rsplit('/',1)[1]
   return {'id':ident,'resources':{'bindings':copy.deepcopy(self.version_bindings[ident])}}
  if method=='POST' and path.endswith('/versions'):
   self.history.append((method,path));self.writes_attempted+=1;return {'id':VERSION}
  if path.endswith('/deployments'):
   self.history.append((method,path))
   if method=='POST':
    self.writes_attempted+=1;target=body['versions'][0]['version_id']
    if target==r.ORIGINAL and self.fail_rollback:raise p.Stop('PROVIDER_OUTCOME_UNKNOWN')
    if target==VERSION and self.fail_promotion:raise p.Stop('PROVIDER_OUTCOME_UNKNOWN')
    self.version=target
   ident=self.version if name==p.PUBLIC else r.PRIVATE_VERSIONS[name]
   return {'deployments':[{'created_on':'2026-12-03T00:00:00Z','versions':[{'version_id':ident,'percentage':100}]}]}
  return super().call(method,path,body,content_type,missing)
 def probe(self,path):
  if path=='/account/link':
   self.probes+=1
   if self.bad_probe or self.probes<=self.old_until:return 503,{},b'{"error":"account_ownership_not_qualified"}'
  return super().probe(path)

def resume(api,pause=lambda _:None):
 with patch.object(r,'EXPECTED_PUBLIC_SHA256',hashlib.sha256(MODULE).hexdigest()):return r.resume(api,MODULE,authorized=True,pause=pause)

class ResumeTests(unittest.TestCase):
 def test_explicit_version_upload_and_promotion_do_not_recreate_private_services(self):
  api=PreparedProvider();result=resume(api)
  self.assertEqual(result['status'],'READY_FOR_REAL_ACCOUNT_KEY_PROOF');self.assertEqual(result['uploaded_version'],VERSION);self.assertEqual(api.version,VERSION)
  self.assertEqual(api.writes_attempted,2);self.assertFalse(result['private_services_modified']);self.assertFalse(result['canonical_mapping_created'])

 def test_propagation_delay_has_a_small_bounded_unauthenticated_probe_window(self):
  api=PreparedProvider();api.old_until=2;pauses=[];result=resume(api,pause=pauses.append)
  self.assertEqual(result['status'],'READY_FOR_REAL_ACCOUNT_KEY_PROOF');self.assertEqual(pauses,[4,4]);self.assertEqual(api.probes,3)

 def test_original_version_resources_verify_rollback_while_latest_settings_retain_new_bindings(self):
  api=PreparedProvider();api.bad_probe=True;result=resume(api)
  self.assertEqual(result['status'],'RESUME_HOLD');self.assertTrue(result['rollback_verified']);self.assertEqual(api.version,r.ORIGINAL)
  self.assertFalse(p.public_settings_ok(api.settings[p.PUBLIC]));self.assertEqual(api.probes,4)

 def test_private_version_or_binding_drift_stops_before_any_public_mutation(self):
  api=PreparedProvider();ident=r.PRIVATE_VERSIONS[p.PROOF];api.version_bindings[ident]=[];result=resume(api)
  self.assertEqual(result['reason_code'],'PRIVATE_VERSION_BINDING_DRIFT');self.assertEqual(api.writes_attempted,0)

 def test_unconfirmed_rollback_never_becomes_ready(self):
  api=PreparedProvider();api.bad_probe=True;api.fail_rollback=True;result=resume(api)
  self.assertEqual(result['status'],'PUBLIC_STATE_REQUIRES_OWNER_READBACK');self.assertFalse(result['rollback_verified'])

 def test_resume_scope_denies_all_uploads_to_private_or_production_services(self):
  for method,path in [('PUT','/workers/scripts/'+p.PUBLIC),('PUT','/workers/scripts/'+p.PROOF),('POST','/workers/scripts/'+p.PROOF+'/versions'),
   ('POST','/workers/scripts/'+p.AUTH+'/deployments'),('POST','/workers/scripts/'+p.IDP+'/secrets'),('POST','/d1/database/'+p.CUSTOMER_DB+'/query')]:
   self.assertFalse(r.allowed(method,path))

if __name__=='__main__':unittest.main()
