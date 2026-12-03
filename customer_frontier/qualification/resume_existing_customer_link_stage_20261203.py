"""Resume only the already-prepared public staging route with explicit versions.

Never overwrite/recreate private services, customer data, IdP secrets or tokens.
The earlier upload and rollback outcome is retained; verify actual deployed
version resources rather than the latest-uploaded /settings snapshot.
"""
import hashlib
import json
import os
import re
import time
from pathlib import Path
import deploy_existing_customer_link_stage_20261203 as p

ORIGINAL='b8866d3e-a06c-4f18-87dc-f93251f9d980'
PRIVATE_VERSIONS={p.PROOF:'7619ad1e-ab29-48c9-b1a7-3cb62cde0acd',p.LINK:'9dfa3c7e-7e16-4e16-8942-04e7c6682a10'}
EXPECTED_PUBLIC_SHA256='453d28452da0d58b326d4560b18e24e5c7b46f9d0270397701f6e1e1cf16fd75'
UUID=re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\Z')

def allowed(method,path):
 return (method=='GET' and p.allowed(method,path)) or (method=='POST' and path in ['/workers/scripts/'+p.PUBLIC+'/versions','/workers/scripts/'+p.PUBLIC+'/deployments'])

class API(p.API):
 def call(self,method,path,*args,**kwargs):
  p.need(allowed(method,path),'PUBLIC_RESUME_OPERATION_DENIED');return super().call(method,path,*args,**kwargs)

def version(api,name,ident):
 p.need(UUID.fullmatch(ident) is not None,'VERSION_ID_INVALID')
 data=api.call('GET','/workers/scripts/'+name+'/versions/'+ident)
 p.need(isinstance(data,dict) and data.get('id')==ident and isinstance(data.get('resources'),dict),'VERSION_METADATA_UNQUALIFIED')
 return data['resources']

def original_version(api):
 return p.latest_version(api.call('GET','/workers/scripts/'+p.PUBLIC+'/deployments'))==ORIGINAL and p.public_settings_ok(version(api,p.PUBLIC,ORIGINAL))

def resume(api,module,authorized=False,pause=time.sleep):
 report={'schema':'musitu.axiom.staging-existing-account-link-public-resume.v1','status':'NOT_APPLIED','customer_key_possession_verified':False,
  'canonical_mapping_created':False,'customer_login_accepted':False,'private_services_modified':False,'production_workers_modified':False,
  'production_records_modified':0,'shared_token_policies_modified':False,'release_status':'NOT_RELEASE',
  'version_upload_attempted':False,'deployment_attempted':False,'rollback_verified':False,'anonymous_probe_observations':[]}
 try:
  p.need(authorized,'OWNER_EXISTING_ACCOUNT_LINK_AUTHORIZATION_REQUIRED')
  p.need(isinstance(module,bytes) and hashlib.sha256(module).hexdigest()==EXPECTED_PUBLIC_SHA256,'PREVIOUSLY_TESTED_PUBLIC_BUNDLE_MISMATCH')
  p.need(original_version(api),'ORIGINAL_INGRESS_VERSION_NOT_CONFIRMED')
  p.need(p.settings_match(p.PUBLIC,api.call('GET','/workers/scripts/'+p.PUBLIC+'/settings')),'PREPARED_INGRESS_BINDINGS_DRIFT')
  p.need(p.private_settings_ok(api.call('GET','/workers/scripts/'+p.IDP+'/settings')),'IDP_BINDINGS_DRIFT')
  for name,expected in PRIVATE_VERSIONS.items():
   p.need(p.latest_version(api.call('GET','/workers/scripts/'+name+'/deployments'))==expected,'PRIVATE_ACTIVE_VERSION_DRIFT')
   p.need(p.settings_match(name,version(api,name,expected)),'PRIVATE_VERSION_BINDING_DRIFT')
   sub=api.call('GET','/workers/scripts/'+name+'/subdomain')
   p.need(sub.get('enabled') is False and sub.get('previews_enabled') is False,'PRIVATE_PUBLIC_URL_ENABLED')
  metadata=p.metadata(p.PUBLIC)
  metadata['annotations']={'workers/commit_sha':os.environ.get('GITHUB_SHA',''),'workers/message':'Owner-requested existing-account staging link; no release'}
  body,kind=p.multipart(metadata,module);report['version_upload_attempted']=True
  uploaded=api.call('POST','/workers/scripts/'+p.PUBLIC+'/versions',body,kind)
  ident=uploaded.get('id') if isinstance(uploaded,dict) else None
  p.need(isinstance(ident,str) and UUID.fullmatch(ident),'UPLOADED_VERSION_NOT_IDENTIFIED')
  p.need(p.settings_match(p.PUBLIC,version(api,p.PUBLIC,ident)),'UPLOADED_VERSION_BINDINGS_NOT_MATCHED')
  p.need(original_version(api),'ACTIVE_INGRESS_DRIFT_BEFORE_PROMOTION')
  report['uploaded_version']=ident;report['deployment_attempted']=True
  api.call('POST','/workers/scripts/'+p.PUBLIC+'/deployments',{'strategy':'percentage','versions':[{'version_id':ident,'percentage':100}]})
  p.need(p.latest_version(api.call('GET','/workers/scripts/'+p.PUBLIC+'/deployments'))==ident,'ACTIVE_VERSION_NOT_MATCHED')
  report['active_version_verified']=True
  ready=False
  for attempt in range(4):
   status,h,raw=api.probe('/account/link');location={k.lower():v for k,v in h.items()}.get('location')
   item={'attempt':attempt+1,'status':status,'registered_login_redirect':status==303 and location==p.HOST+'/auth/start'}
   try:
    data=json.loads(raw)
    if isinstance(data,dict) and re.fullmatch(r'[a-z_]{1,80}',str(data.get('error',''))):item['error_code']=data['error']
   except (ValueError,UnicodeError):pass
   report['anonymous_probe_observations'].append(item)
   if item['registered_login_redirect']:ready=True;break
   if attempt<3:pause(4)
  p.need(ready,'REGISTERED_ACCOUNT_LINK_REDIRECT_NOT_OBSERVED')
  status,_,raw=api.probe('/v1/customer/me');p.need(status==503 and json.loads(raw).get('release_qualified') is False,'BUSINESS_API_NOT_CLOSED')
  p.need(p.latest_version(api.call('GET','/workers/scripts/'+p.PUBLIC+'/deployments'))==ident,'ACTIVE_INGRESS_CHANGED_DURING_CANARY')
  report.update(status='READY_FOR_REAL_ACCOUNT_KEY_PROOF',business_api_closed=True,private_public_urls_disabled=True,
   uploaded_bundle_sha256=EXPECTED_PUBLIC_SHA256,owner_key_value_received_by_deployment=False)
 except Exception as e:
  report.update(status='RESUME_HOLD',reason_code=str(e) if isinstance(e,p.Stop) else 'UNEXPECTED_RESUME_FAILURE')
  if report['deployment_attempted']:
   try:
    api.call('POST','/workers/scripts/'+p.PUBLIC+'/deployments',{'strategy':'percentage','versions':[{'version_id':ORIGINAL,'percentage':100}]})
    report['rollback_verified']=original_version(api)
   except Exception:report['rollback_verified']=False
   if not report['rollback_verified']:report['status']='PUBLIC_STATE_REQUIRES_OWNER_READBACK'
 report['provider_writes_attempted']=getattr(api,'writes_attempted',None)
 return report

def main():
 p.need(os.environ.get('GITHUB_REPOSITORY')=='evansmusitu/mft-axiom-build' and os.environ.get('GITHUB_REF')=='refs/heads/ops/axiom-customer-login-readback-20261129' and
  os.environ.get('AXIOM_EXISTING_ACCOUNT_LINK_RESUME')=='owner_requested_existing_account_20261203','EXECUTION_CONTEXT_NOT_ADMITTED')
 result=resume(API(os.environ.get('CLOUDFLARE_API_TOKEN','')),Path('account-link-stage-build/frontdoor.mjs').read_bytes(),authorized=True)
 result['source_commit']=os.environ.get('GITHUB_SHA')
 Path('axiom-existing-account-link-public-resume-20261203.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
 print('AXIOM_EXISTING_ACCOUNT_LINK_PUBLIC_RESUME='+result['status']);return 0 if result['status']=='READY_FOR_REAL_ACCOUNT_KEY_PROOF' else 2

if __name__=='__main__':
 try:raise SystemExit(main())
 except p.Stop as e:print('AXIOM_EXISTING_ACCOUNT_LINK_RESUME_HOLD='+str(e));raise SystemExit(2)
