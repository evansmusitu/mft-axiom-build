"""Refresh the existing public signup ingress only; preserve private code/data.

The strict request-Origin and CSRF checks remain unchanged. Only the two
same-origin HTML form pages use a policy compatible with native form POSTs.
"""
import hashlib
import json
import os
import time
from pathlib import Path
import deploy_new_customer_stage_20261203 as deployed
import new_customer_state_readonly_20261203 as state

common=deployed.common
CURRENT=state.PUBLIC_VERSION
PRIVATE_VERSION=state.PRIVATE_VERSION

def allowed(method,path,body=None):
 if method=='GET':
  if body is not None:return False
  for name in [deployed.PUBLIC,deployed.PRIVATE]:
   prefix='/workers/scripts/'+name
   if path in [prefix+'/deployments',prefix+'/subdomain']:return True
   if path.startswith(prefix+'/versions/') and common.UUID.fullmatch(path[len(prefix+'/versions/'):]):return True
  return False
 if method!='POST':return False
 if path=='/workers/scripts/'+deployed.PUBLIC+'/versions':return isinstance(body,bytes) and 0<len(body)<400000
 return path=='/workers/scripts/'+deployed.PUBLIC+'/deployments' and isinstance(body,dict) and set(body)=={'strategy','versions'} and body['strategy']=='percentage' and isinstance(body['versions'],list) and len(body['versions'])==1 and isinstance(body['versions'][0],dict) and set(body['versions'][0])=={'version_id','percentage'} and body['versions'][0]['percentage']==100 and common.UUID.fullmatch(str(body['versions'][0]['version_id'])) is not None

class API(deployed.API):
 def __init__(self,token):super().__init__(token,None)
 def call(self,method,path,body=None,*args,**kwargs):
  common.need(allowed(method,path,body),'PUBLIC_FORM_OPERATION_DENIED')
  return super().call(method,path,body,*args,**kwargs)

def refresh(api,module,digest,authorized=False,pause=time.sleep):
 report={'schema':'musitu.axiom.new-customer-public-form-origin-refresh.v1','status':'NOT_APPLIED','release_status':'NOT_RELEASE',
  'previous_public_version':CURRENT,'private_services_modified':False,'shared_tokens_modified':False,'authentication_lifetimes_modified':False,
  'production_workers_modified':False,'deployment_sql_writes':0,'real_customer_creation_accepted':False,
  'version_upload_attempted':False,'public_promotion_attempted':False,'rollback_verified':False,'anonymous_probes':[]}
 def active(name=deployed.PUBLIC):return deployed.active(api,name)
 def bindings(ident):return deployed.matches(deployed.version(api,deployed.PUBLIC,ident),deployed.public_bindings())
 try:
  common.need(authorized,'OWNER_RELEASE_BLOCKER_AUTHORIZATION_REQUIRED')
  common.need(isinstance(module,bytes) and 0<len(module)<300000 and hashlib.sha256(module).hexdigest()==digest,'TESTED_BUILD_DIGEST_MISMATCH')
  common.need(active()==CURRENT and bindings(CURRENT),'PUBLIC_VERSION_OR_BINDING_DRIFT')
  common.need(active(deployed.PRIVATE)==PRIVATE_VERSION and deployed.matches(deployed.version(api,deployed.PRIVATE,PRIVATE_VERSION),deployed.private_bindings(None)),'PRIVATE_VERSION_OR_BINDING_DRIFT')
  sub=api.call('GET','/workers/scripts/'+deployed.PRIVATE+'/subdomain')
  common.need(sub.get('enabled') is False and sub.get('previews_enabled') is False,'PRIVATE_PUBLIC_URL_DRIFT')
  metadata={'main_module':'main.mjs','compatibility_date':'2026-07-01','bindings':deployed.public_bindings(),
   'annotations':{'workers/commit_sha':os.environ.get('GITHUB_SHA',''),'workers/message':'Fix native signup/logout form Origin; NOT RELEASE'}}
  body,kind=common.multipart(metadata,module);report['version_upload_attempted']=True
  uploaded=api.call('POST','/workers/scripts/'+deployed.PUBLIC+'/versions',body,kind)
  ident=uploaded.get('id') if isinstance(uploaded,dict) else None
  common.need(isinstance(ident,str) and common.UUID.fullmatch(ident),'UPLOADED_VERSION_INVALID');report['uploaded_version']=ident
  common.need(ident!=CURRENT and bindings(ident) and active()==CURRENT,'UPLOAD_OR_CONCURRENT_VERSION_DRIFT')
  report['public_promotion_attempted']=True
  api.call('POST','/workers/scripts/'+deployed.PUBLIC+'/deployments',{'strategy':'percentage','versions':[{'version_id':ident,'percentage':100}]})
  common.need(active()==ident and bindings(ident),'PUBLIC_PROMOTION_UNCONFIRMED')
  ok=False
  for attempt in range(1,5):
   status,headers,raw=api.probe('/')
   ok=status==200 and b'Create account' in raw and {k.lower():v for k,v in headers.items()}.get('referrer-policy')=='no-referrer'
   report['anonymous_probes'].append({'attempt':attempt,'status':status,'landing_observed':ok})
   if ok:break
   if attempt<4:pause(4)
  common.need(ok,'PUBLIC_LANDING_NOT_OBSERVED')
  status,headers,_=api.probe('/account/setup')
  common.need(status==303 and {k.lower():v for k,v in headers.items()}.get('location')==deployed.prior.HOST+'/auth/start?intent=login','ANONYMOUS_SETUP_NOT_DENIED')
  status,_,raw=api.probe('/v1/customer/orders')
  common.need(status==503 and json.loads(raw).get('release_qualified') is False,'BUSINESS_ROUTE_NOT_CLOSED')
  common.need(active()==ident and bindings(ident) and active(deployed.PRIVATE)==PRIVATE_VERSION,'FINAL_ACTIVE_VERSION_DRIFT')
  report.update(status='PUBLIC_FORM_ORIGIN_REFRESHED_REAL_ACCEPTANCE_PENDING',uploaded_bundle_sha256=digest,active_version_verified=True,
   private_active_version=PRIVATE_VERSION,anonymous_setup_denied=True,business_routes_closed=True)
 except Exception as e:
  report.update(status='PUBLIC_FORM_REFRESH_HOLD',reason_code=str(e) if isinstance(e,common.Stop) else 'UNEXPECTED_REFRESH_FAILURE')
  if report['public_promotion_attempted']:
   try:
    live=active();common.need(live in [CURRENT,report.get('uploaded_version')],'CONCURRENT_VERSION_PRESERVED')
    if live!=CURRENT:api.call('POST','/workers/scripts/'+deployed.PUBLIC+'/deployments',{'strategy':'percentage','versions':[{'version_id':CURRENT,'percentage':100}]})
    report['rollback_verified']=active()==CURRENT and bindings(CURRENT)
   except Exception:report['rollback_verified']=False
   if not report['rollback_verified']:report['status']='PUBLIC_STATE_REQUIRES_READBACK'
 report['provider_mutations_attempted']=getattr(api,'writes_attempted',None)
 return report

def counters(api):
 return {kind:state.validate(kind,api.call('POST','/d1/database/'+db+'/query',{'sql':sql,'params':[]}))
  for kind,(db,sql) in state.QUERIES.items() if kind in ['staging','accounts']}

def main():
 common.need(os.environ.get('GITHUB_REPOSITORY')=='evansmusitu/mft-axiom-build' and os.environ.get('GITHUB_REF')=='refs/heads/ops/axiom-customer-login-readback-20261129'
  and os.environ.get('AXIOM_PUBLIC_FORM_REFRESH')=='owner_requested_release_blocker_20261203','EXECUTION_CONTEXT_DENIED')
 build=Path('new-customer-form-build');manifest=json.loads((build/'manifest.json').read_text())
 common.need(manifest.get('source_commit')==os.environ.get('GITHUB_SHA'),'BUILD_SOURCE_MISMATCH')
 token=os.environ.get('CLOUDFLARE_API_TOKEN','');before=state.inspect(state.API(token))['observations']
 report=refresh(API(token),(build/'frontdoor.mjs').read_bytes(),manifest['sha256'],authorized=True)
 report['source_commit']=os.environ.get('GITHUB_SHA')
 after=counters(state.API(token));report['aggregate_counters_before']={k:before[k] for k in after};report['aggregate_counters_after']=after
 report['production_customer_counts_equal']=before['accounts']==after['accounts']
 report['signup_reservation_counts_equal']=all(before['staging'][k]==after['staging'][k] for k in ['reservations','prepared_reservations','active_reservations','new_active_links'])
 Path('axiom-new-customer-form-origin-refresh-20261203.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n')
 print(json.dumps(report,sort_keys=True))
 return 0 if report['status']=='PUBLIC_FORM_ORIGIN_REFRESHED_REAL_ACCEPTANCE_PENDING' else 2

if __name__=='__main__':
 try:raise SystemExit(main())
 except (common.Stop,state.Hold) as e:print('PUBLIC_FORM_REFRESH_HOLD='+str(e));raise SystemExit(2)
