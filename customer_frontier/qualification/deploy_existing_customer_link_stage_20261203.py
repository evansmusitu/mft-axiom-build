"""Bounded staging account-link deployment. No customer/SQL/migration writes.

Two new private staging services and the existing staging ingress only. The
production-store binding is technically write capable; pinned application code
issues SELECT statements only. No production Worker, shared token or key edit.
"""
import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from deploy_owner_login_stage_20261129 import NoRedirect, Stop, need, latest_version, multipart, public_settings_ok, private_settings_ok

ACCOUNT='93f395f5121954671f92fffa453d6b61'
STAGE_DB='ccc473f1-fbb5-4b8d-8a24-45f3696ac10f'
CUSTOMER_DB='504029cc-f9a5-495e-818f-63c6144b4ea4'
PUBLIC='musitu-axiom-customer-staging'
IDP='musitu-axiom-owner-login-staging'
PROOF='musitu-axiom-existing-customer-proof-staging'
LINK='musitu-axiom-existing-customer-link-staging'
AUTH='musitu-axiom-oauth'
HOST='https://axiom-customer-staging.mftintelligence.com'
BASE='https://api.cloudflare.com/client/v4/accounts/'+ACCOUNT

def allowed(method,path):
 get={'/workers/domains','/workers/scripts/'+AUTH+'/settings','/workers/scripts/'+IDP+'/settings'}
 for name in [PUBLIC,PROOF,LINK]:get.update('/workers/scripts/'+name+suffix for suffix in ['/settings','/deployments','/subdomain'])
 if method=='GET' and any(re.fullmatch(r'/workers/scripts/'+re.escape(name)+r'/versions/[0-9a-f-]{36}',path) for name in [PUBLIC,PROOF,LINK]):return True
 return ((method=='GET' and path in get) or (method=='PUT' and path in ['/workers/scripts/'+name for name in [PUBLIC,PROOF,LINK]]) or
  (method=='POST' and path in ['/workers/scripts/'+PROOF+'/subdomain','/workers/scripts/'+LINK+'/subdomain','/workers/scripts/'+PUBLIC+'/deployments','/workers/scripts/'+PUBLIC+'/versions']))

class API:
 def __init__(self,token):
  need(bool(token) and '\r' not in token and '\n' not in token,'EXISTING_CREDENTIAL_MISSING')
  self.token=token;self.opener=urllib.request.build_opener(NoRedirect());self.writes_attempted=0
 def call(self,method,path,body=None,content_type='application/json',missing=False):
  need(allowed(method,path),'PROVIDER_OPERATION_DENIED')
  if method!='GET':self.writes_attempted+=1
  data=body if isinstance(body,bytes) else (json.dumps(body,separators=(',',':')).encode() if body is not None else None)
  h={'Authorization':'Bearer '+self.token,'Accept':'application/json'}
  if data is not None:h['content-type']=content_type
  try:
   with self.opener.open(urllib.request.Request(BASE+path,method=method,data=data,headers=h),timeout=25) as r:
    status=r.status;raw=r.read(1000001)
  except urllib.error.HTTPError as e:
   if missing and e.code==404:return None
   raise Stop('PROVIDER_HTTP_'+str(e.code)) from None
  except (OSError,TimeoutError):raise Stop('PROVIDER_OUTCOME_UNKNOWN') from None
  need(status==200 and len(raw)<=1000000,'PROVIDER_RESPONSE_INVALID')
  try:value=json.loads(raw)
  except (ValueError,UnicodeError):raise Stop('PROVIDER_JSON_INVALID') from None
  need(isinstance(value,dict) and value.get('success') is True,'PROVIDER_RESULT_UNQUALIFIED')
  return value.get('result')
 def probe(self,path):
  need(path in ['/account/link','/v1/customer/me'],'PUBLIC_PATH_DENIED')
  try:
   with self.opener.open(urllib.request.Request(HOST+path,headers={'User-Agent':'MUSITU-AXIOM-STAGING-ACCOUNT-QUALIFICATION'}),timeout=20) as r:return r.status,dict(r.headers),r.read(8193)
  except urllib.error.HTTPError as e:return e.code,dict(e.headers),e.read(8193)
  except (OSError,TimeoutError):raise Stop('PUBLIC_PROBE_UNAVAILABLE') from None

def metadata(name):
 if name==PROOF:bindings=[{'type':'d1','name':'EXISTING_CUSTOMER_DB','id':CUSTOMER_DB},{'type':'plain_text','name':'EXISTING_CUSTOMER_PROOF_ADMITTED','text':'qualified_staging'}]
 elif name==LINK:bindings=[{'type':'d1','name':'CUSTOMER_LINK_DB','id':STAGE_DB},
  {'type':'service','name':'EXISTING_CUSTOMER_PROOF','service':PROOF,'environment':'production','entrypoint':'ExistingCustomerOwnershipService'},
  {'type':'plain_text','name':'CUSTOMER_LINK_STAGING_ADMITTED','text':'qualified_staging'},
  {'type':'plain_text','name':'EXISTING_CUSTOMER_PROOF_QUALIFIED','text':'qualified_private_binding'}]
 elif name==PUBLIC:bindings=[{'type':'service','name':'CUSTOMER_IDP_BROWSER','service':IDP,'environment':'production'},
  {'type':'plain_text','name':'CUSTOMER_IDP_STAGING_ADMITTED','text':'qualified_staging'},
  {'type':'plain_text','name':'CUSTOMER_IDP_ROUTE_ADMITTED','text':'qualified_private_binding'},
  {'type':'service','name':'CUSTOMER_ACCOUNT_LINK_BROWSER','service':LINK,'environment':'production'},
  {'type':'plain_text','name':'CUSTOMER_LINK_ROUTE_ADMITTED','text':'qualified_private_binding'}]
 else:raise Stop('UNAPPROVED_WORKER')
 return {'main_module':'main.mjs','compatibility_date':'2026-07-01','bindings':bindings}

def settings_match(name,value):
 actual=value.get('bindings') if isinstance(value,dict) else None
 if not isinstance(actual,list):return False
 expected=metadata(name)['bindings']
 if len(actual)!=len(expected) or len({x.get('name') for x in actual if isinstance(x,dict)})!=len(expected):return False
 indexed={x.get('name'):x for x in actual if isinstance(x,dict)}
 for want in expected:
  got=indexed.get(want['name'],{})
  for key,item in want.items():
   if key=='environment' and item=='production' and got.get(key) in [None,'production']:continue
   if got.get(key)!=item:return False
 return True

def prerequisites(schema,counts,owner):
 need(schema.get('source_d1')==STAGE_DB and schema.get('schema_exact_match') is True,'STAGING_SESSION_SCHEMA_NOT_MATCHED')
 need(counts.get('database_uuid')==STAGE_DB and counts.get('foreign_key_zero_violations') is True,'STAGING_CANONICAL_STORE_UNQUALIFIED')
 active=counts.get('counts',{}).get('active',{})
 need(all(active.get(k)==0 for k in ['active_tenants','active_memberships','active_canonical_links']),'EXISTING_CANONICAL_ACTIVITY_HOLD')
 need(owner.get('status')=='EXISTING_CUSTOMER_PROOF_PREREQUISITES_OBSERVED' and owner.get('current_oauth_database_matched') is True and
  owner.get('production_and_staging_storage_distinct') is True and owner.get('sql_writes')==0 and owner.get('provider_mutations')==0,'LIVE_CUSTOMER_AUTHORITY_NOT_MATCHED')

def activate(api,modules,schema,counts,owner,authorized=False):
 result={'schema':'musitu.axiom.staging-existing-account-link-activation.v1','status':'NOT_APPLIED',
  'customer_key_possession_verified':False,'canonical_mapping_created':False,'customer_login_accepted':False,'chatgpt_continuity_accepted':False,
  'schema_mutations':0,'sql_writes_by_deployment':0,'production_records_modified':0,'production_workers_modified':False,
  'shared_token_policies_modified':False,'production_binding_technically_write_capable':True,
  'production_queries_limited_to_select_in_pinned_application':True,'release_status':'NOT_RELEASE',
  'public_update_attempted':False,'public_rollback_verified':False,'new_private_uploads_attempted':[]}
 old=None
 try:
  need(authorized,'OWNER_EXISTING_ACCOUNT_LINK_AUTHORIZATION_REQUIRED');prerequisites(schema,counts,owner)
  need(set(modules)=={'proof','link','frontdoor'} and all(isinstance(b,bytes) and 0<len(b)<300000 for b in modules.values()),'BUILD_SCOPE_INVALID')
  result['uploaded_bundle_sha256']={k:hashlib.sha256(v).hexdigest() for k,v in modules.items()}
  domains=api.call('GET','/workers/domains')
  need(isinstance(domains,list) and sum(x.get('hostname')=='axiom-customer-staging.mftintelligence.com' and x.get('service')==PUBLIC and x.get('enabled') is True for x in domains if isinstance(x,dict))==1,'STAGING_DOMAIN_NOT_OWNED')
  auth=api.call('GET','/workers/scripts/'+AUTH+'/settings')
  need(isinstance(auth,dict) and sum(x.get('name')=='AXIOM_DB' and x.get('type')=='d1' and x.get('id')==CUSTOMER_DB for x in auth.get('bindings',[]) if isinstance(x,dict))==1,'LIVE_CUSTOMER_BINDING_DRIFT')
  need(private_settings_ok(api.call('GET','/workers/scripts/'+IDP+'/settings')),'IDP_BINDING_DRIFT')
  need(public_settings_ok(api.call('GET','/workers/scripts/'+PUBLIC+'/settings')),'STAGING_INGRESS_DRIFT')
  for name in [PROOF,LINK]:need(api.call('GET','/workers/scripts/'+name+'/settings',missing=True) is None,'PRIVATE_TARGET_ALREADY_EXISTS')
  old=latest_version(api.call('GET','/workers/scripts/'+PUBLIC+'/deployments'));result['previous_public_version']=old
  for name,key in [(PROOF,'proof'),(LINK,'link')]:
   body,kind=multipart(metadata(name),modules[key]);result['new_private_uploads_attempted'].append(name)
   api.call('PUT','/workers/scripts/'+name,body,kind)
   api.call('POST','/workers/scripts/'+name+'/subdomain',{'enabled':False,'previews_enabled':False})
   sub=api.call('GET','/workers/scripts/'+name+'/subdomain')
   need(isinstance(sub,dict) and sub.get('enabled') is False and sub.get('previews_enabled') is False,'PRIVATE_PUBLIC_URL_NOT_DISABLED')
   need(settings_match(name,api.call('GET','/workers/scripts/'+name+'/settings')),'PRIVATE_BINDINGS_NOT_MATCHED')
  need(public_settings_ok(api.call('GET','/workers/scripts/'+PUBLIC+'/settings')) and
   latest_version(api.call('GET','/workers/scripts/'+PUBLIC+'/deployments'))==old,'STAGING_INGRESS_CHANGED_DURING_PREPARATION')
  body,kind=multipart(metadata(PUBLIC),modules['frontdoor']);result['public_update_attempted']=True
  api.call('PUT','/workers/scripts/'+PUBLIC,body,kind)
  need(settings_match(PUBLIC,api.call('GET','/workers/scripts/'+PUBLIC+'/settings')),'PUBLIC_BINDINGS_NOT_MATCHED')
  status,h,_=api.probe('/account/link');location={k.lower():v for k,v in h.items()}.get('location')
  need(status==303 and location==HOST+'/auth/start','UNAUTHENTICATED_ACCOUNT_LINK_NOT_DENIED')
  status,_,raw=api.probe('/v1/customer/me');need(status==503 and json.loads(raw).get('release_qualified') is False,'BUSINESS_API_NOT_CLOSED')
  need(private_settings_ok(api.call('GET','/workers/scripts/'+IDP+'/settings')),'IDP_CHANGED_AFTER_ACTIVATION')
  result.update(status='READY_FOR_REAL_ACCOUNT_KEY_PROOF',private_public_urls_disabled=True,public_bindings_verified=True,
   unauthenticated_account_link_denied=True,business_api_closed=True,owner_key_value_received_by_deployment=False)
 except Exception as e:
  result.update(status='ACTIVATION_HOLD',reason_code=str(e) if isinstance(e,Stop) else 'UNEXPECTED_ACTIVATION_FAILURE')
  result['unrouted_private_resources_may_remain']=bool(result['new_private_uploads_attempted'])
  if result['public_update_attempted'] and old:
   try:
    api.call('POST','/workers/scripts/'+PUBLIC+'/deployments',{'strategy':'percentage','versions':[{'version_id':old,'percentage':100}]})
    result['public_rollback_verified']=latest_version(api.call('GET','/workers/scripts/'+PUBLIC+'/deployments'))==old and public_settings_ok(api.call('GET','/workers/scripts/'+PUBLIC+'/settings'))
   except Exception:result['public_rollback_verified']=False
   if not result['public_rollback_verified']:result['status']='PUBLIC_STATE_REQUIRES_OWNER_READBACK'
 result['provider_writes_attempted']=getattr(api,'writes_attempted',None)
 return result

def main():
 need(os.environ.get('GITHUB_REPOSITORY')=='evansmusitu/mft-axiom-build' and os.environ.get('GITHUB_REF')=='refs/heads/ops/axiom-customer-login-readback-20261129' and
  os.environ.get('AXIOM_EXISTING_ACCOUNT_LINK_ACTIVATION')=='owner_requested_existing_account_20261203','EXECUTION_CONTEXT_NOT_ADMITTED')
 build=Path('account-link-stage-build');manifest=json.loads((build/'manifest.json').read_text());need(manifest.get('source_commit')==os.environ.get('GITHUB_SHA'),'SOURCE_COMMIT_MISMATCH')
 modules={}
 for name in ['proof','link','frontdoor']:
  value=(build/(name+'.mjs')).read_bytes();need(hashlib.sha256(value).hexdigest()==manifest['sha256'][name],'BUILD_DIGEST_MISMATCH');modules[name]=value
 result=activate(API(os.environ.get('CLOUDFLARE_API_TOKEN','')),modules,
  json.loads(Path('axiom-existing-staging-idp-schema-parity.json').read_text()),
  json.loads(Path('axiom-stage-canonical-aggregate-readonly.json').read_text()),
  json.loads(Path('axiom-existing-customer-ownership-prerequisites-20261203.json').read_text()),authorized=True)
 result.update(source_commit=os.environ.get('GITHUB_SHA'),source_tree=manifest.get('source_tree'))
 Path('axiom-existing-account-link-activation-20261203.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
 print('AXIOM_EXISTING_ACCOUNT_LINK_ACTIVATION='+result['status']);return 0 if result['status']=='READY_FOR_REAL_ACCOUNT_KEY_PROOF' else 2

if __name__=='__main__':
 try:raise SystemExit(main())
 except Stop as e:print('AXIOM_EXISTING_ACCOUNT_LINK_HOLD='+str(e));raise SystemExit(2)
