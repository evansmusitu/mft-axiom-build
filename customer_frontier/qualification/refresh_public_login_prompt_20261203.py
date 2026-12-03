"""Public staging ingress refresh only; no private service or data mutations.

The fixed prompt avoids implicit IdP SSO reuse. It does not qualify a real
sign-in, diagnose the preceding callback, relax MFA or prove account ownership.
"""
import hashlib
import json
import os
import time
import urllib.parse
from pathlib import Path
import deploy_existing_customer_link_stage_20261203 as p
import resume_existing_customer_link_stage_20261203 as r
import deploy_owner_login_stage_20261129 as identity

CURRENT='ce79bbdd-863a-4470-acac-f0f7fa20e1cf'

class API(r.API):
 def probe(self,path):
  if path=='/auth/start':return identity.API.probe(self,path)
  return super().probe(path)

def valid_fresh_start(status,headers):
 # Never print or persist state, nonce, PKCE challenge or cookie values.
 h={k.lower():v for k,v in headers.items()}
 try:
  u=urllib.parse.urlsplit(h.get('location',''))
  pairs=urllib.parse.parse_qsl(u.query,keep_blank_values=True)
  if [v for k,v in pairs if k=='prompt']!=['login']:return False
  clean=urllib.parse.urlencode([(k,v) for k,v in pairs if k!='prompt'])
  h['location']=urllib.parse.urlunsplit((u.scheme,u.netloc,u.path,clean,u.fragment))
  return identity.valid_start(status,h)
 except (ValueError,TypeError):return False

def refresh(api,module,expected_sha256,authorized=False,pause=time.sleep):
 result={'schema':'musitu.axiom.public-fresh-login-prompt-refresh.v1','status':'NOT_APPLIED',
  'previous_public_version':CURRENT,'private_services_modified':False,'flow_secret_modified':False,
  'shared_tokens_modified':False,'production_modified':False,'canonical_records_modified':0,
  'customer_key_submitted':False,'real_identity_callback_accepted':False,'customer_login_accepted':False,
  'release_status':'NOT_RELEASE','version_upload_attempted':False,'deployment_attempted':False,
  'rollback_verified':False,'anonymous_probe_observations':[]}
 try:
  p.need(authorized,'OWNER_RELEASE_BLOCKER_AUTHORIZATION_REQUIRED')
  p.need(isinstance(module,bytes) and 0<len(module)<300000 and hashlib.sha256(module).hexdigest()==expected_sha256,'TESTED_BUILD_DIGEST_MISMATCH')
  result['uploaded_bundle_sha256']=expected_sha256
  def active():return p.latest_version(api.call('GET','/workers/scripts/'+p.PUBLIC+'/deployments'))
  def bindings(ident):return p.settings_match(p.PUBLIC,r.version(api,p.PUBLIC,ident))
  p.need(active()==CURRENT and bindings(CURRENT),'CURRENT_INGRESS_VERSION_DRIFT')
  p.need(p.private_settings_ok(api.call('GET','/workers/scripts/'+p.IDP+'/settings')),'PRIVATE_IDP_BINDING_DRIFT')
  for name,ident in r.PRIVATE_VERSIONS.items():
   p.need(p.latest_version(api.call('GET','/workers/scripts/'+name+'/deployments'))==ident and p.settings_match(name,r.version(api,name,ident)),'PRIVATE_VERSION_DRIFT')
   sub=api.call('GET','/workers/scripts/'+name+'/subdomain')
   p.need(sub.get('enabled') is False and sub.get('previews_enabled') is False,'PRIVATE_PUBLIC_URL_DRIFT')
  body,kind=p.multipart(p.metadata(p.PUBLIC),module);result['version_upload_attempted']=True
  uploaded=api.call('POST','/workers/scripts/'+p.PUBLIC+'/versions',body,kind)
  ident=uploaded.get('id') if isinstance(uploaded,dict) else None
  p.need(isinstance(ident,str) and r.UUID.fullmatch(ident),'UPLOADED_VERSION_INVALID')
  result['uploaded_version']=ident
  p.need(ident!=CURRENT and bindings(ident) and active()==CURRENT,'UPLOAD_OR_CONCURRENT_DEPLOYMENT_DRIFT')
  result['deployment_attempted']=True
  api.call('POST','/workers/scripts/'+p.PUBLIC+'/deployments',{'strategy':'percentage','versions':[{'version_id':ident,'percentage':100}]})
  p.need(active()==ident and bindings(ident),'PUBLIC_DEPLOYMENT_NOT_CONFIRMED')
  for attempt in range(1,5):
   # Anonymous GET creates one bounded pending flow, but follows no IdP URL,
   # submits no credential and never receives an authentication callback.
   status,headers,_=api.probe('/auth/start');ok=valid_fresh_start(status,headers)
   result['anonymous_probe_observations'].append({'attempt':attempt,'status':status,'fixed_fresh_login_redirect':ok})
   if ok:break
   if attempt<4:pause(4)
  p.need(ok,'FRESH_LOGIN_REDIRECT_NOT_OBSERVED')
  status,headers,_=api.probe('/account/link')
  location={k.lower():v for k,v in headers.items()}.get('location')
  p.need(status==303 and location==p.HOST+'/auth/start','ANONYMOUS_ACCOUNT_ROUTE_NOT_CLOSED')
  status,_,raw=api.probe('/v1/customer/me')
  p.need(status==503 and json.loads(raw).get('release_qualified') is False,'BUSINESS_API_NOT_CLOSED')
  p.need(active()==ident and bindings(ident),'FINAL_PUBLIC_VERSION_DRIFT')
  result.update(status='FRESH_LOGIN_REQUEST_DEPLOYED_REAL_ACCEPTANCE_PENDING',active_version_verified=True,
   anonymous_account_route_denied=True,business_api_closed=True,anonymous_pending_flows_created=len(result['anonymous_probe_observations']))
 except Exception as e:
  result.update(status='PUBLIC_REFRESH_HOLD',reason_code=str(e) if isinstance(e,p.Stop) else 'UNEXPECTED_REFRESH_FAILURE')
  if result['deployment_attempted']:
   try:
    current=p.latest_version(api.call('GET','/workers/scripts/'+p.PUBLIC+'/deployments'))
    # Do not overwrite a concurrently deployed third-party version.
    p.need(current in [CURRENT,result.get('uploaded_version')],'CONCURRENT_VERSION_PRESERVED')
    if current!=CURRENT:api.call('POST','/workers/scripts/'+p.PUBLIC+'/deployments',{'strategy':'percentage','versions':[{'version_id':CURRENT,'percentage':100}]})
    result['rollback_verified']=p.latest_version(api.call('GET','/workers/scripts/'+p.PUBLIC+'/deployments'))==CURRENT and p.settings_match(p.PUBLIC,r.version(api,p.PUBLIC,CURRENT))
   except Exception:result['rollback_verified']=False
   if not result['rollback_verified']:result['status']='PUBLIC_STATE_REQUIRES_READBACK'
 result['provider_writes_attempted']=getattr(api,'writes_attempted',None)
 return result

def main():
 p.need(os.environ.get('GITHUB_REPOSITORY')=='evansmusitu/mft-axiom-build' and os.environ.get('GITHUB_REF')=='refs/heads/ops/axiom-customer-login-readback-20261129'
  and os.environ.get('AXIOM_FRESH_LOGIN_PROMPT_REFRESH')=='owner_requested_release_blocker_20261203','EXECUTION_CONTEXT_NOT_ADMITTED')
 build=Path('fresh-login-stage-build');manifest=json.loads((build/'manifest.json').read_text())
 p.need(manifest.get('source_commit')==os.environ.get('GITHUB_SHA'),'SOURCE_COMMIT_MISMATCH')
 report=refresh(API(os.environ.get('CLOUDFLARE_API_TOKEN','')),(build/'frontdoor.mjs').read_bytes(),manifest['sha256'],authorized=True)
 report['source_commit']=os.environ.get('GITHUB_SHA')
 Path('axiom-public-fresh-login-prompt-refresh-20261203.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n')
 print(json.dumps(report,sort_keys=True));return 0 if report['status']=='FRESH_LOGIN_REQUEST_DEPLOYED_REAL_ACCEPTANCE_PENDING' else 2

if __name__=='__main__':
 try:raise SystemExit(main())
 except p.Stop as e:print('FRESH_LOGIN_REFRESH_HOLD='+str(e));raise SystemExit(2)
