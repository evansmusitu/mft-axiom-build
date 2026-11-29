"""Bounded staging identity sign-in activation; never customer/OAuth admission.

Only two fixed Workers in the existing source account may be changed. No DDL,
customer updates, token-policy changes, DNS/WAF changes, payment or A2 writes.
"""
import hashlib
import json
import os
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ACCOUNT='93f395f5121954671f92fffa453d6b61'
DATABASE='ccc473f1-fbb5-4b8d-8a24-45f3696ac10f'
PUBLIC='musitu-axiom-customer-staging'
PRIVATE='musitu-axiom-owner-login-staging'
HOST='https://axiom-customer-staging.mftintelligence.com'
ISSUER='https://musitu-whatsapp-staging-mpqgsc.eu1.zitadel.cloud'
CLIENT='398295490183089708'
BASE='https://api.cloudflare.com/client/v4/accounts/'+ACCOUNT
UUID=re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\Z')

class Stop(Exception): pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs): return None

def need(ok,code):
 if not ok: raise Stop(code)

def allowed(method,path):
 get={'/workers/scripts','/workers/domains'}
 for name in [PUBLIC,PRIVATE]:
  get.update('/workers/scripts/'+name+suffix for suffix in ['/settings','/deployments','/subdomain'])
 return ((method=='GET' and path in get) or
  (method=='PUT' and path in ['/workers/scripts/'+PUBLIC,'/workers/scripts/'+PRIVATE]) or
  (method=='POST' and path in ['/workers/scripts/'+PRIVATE+'/subdomain','/workers/scripts/'+PUBLIC+'/deployments']))

class API:
 def __init__(self,token):
  need(bool(token) and '\r' not in token and '\n' not in token,'SCOPED_TOKEN_MISSING')
  self.token=token; self.opener=urllib.request.build_opener(NoRedirect()); self.writes_attempted=0
 def call(self,method,path,body=None,content_type='application/json',missing=False):
  need(allowed(method,path),'PROVIDER_PATH_DENIED')
  if method!='GET': self.writes_attempted+=1
  data=body if isinstance(body,bytes) else (json.dumps(body,separators=(',',':')).encode() if body is not None else None)
  headers={'Authorization':'Bearer '+self.token,'Accept':'application/json'}
  if data is not None: headers['content-type']=content_type
  req=urllib.request.Request(BASE+path,method=method,data=data,headers=headers)
  try:
   with self.opener.open(req,timeout=25) as r: status=r.status;raw=r.read(1000001)
  except urllib.error.HTTPError as e:
   if missing and e.code==404:return None
   raise Stop('PROVIDER_HTTP_'+str(e.code)) from None
  except (OSError,TimeoutError):raise Stop('PROVIDER_OUTCOME_UNKNOWN') from None
  need(status==200 and len(raw)<=1000000,'PROVIDER_RESPONSE_INVALID')
  try: result=json.loads(raw)
  except (ValueError,UnicodeError):raise Stop('PROVIDER_JSON_INVALID') from None
  need(isinstance(result,dict) and result.get('success') is True,'PROVIDER_RESULT_UNQUALIFIED')
  return result.get('result')
 def probe(self,path):
  need(path in ['/auth/start','/v1/customer/me'],'PUBLIC_PATH_DENIED')
  req=urllib.request.Request(HOST+path,method='GET',headers={'User-Agent':'MUSITU-AXIOM-STAGING-LOGIN-QUALIFICATION'})
  try:
   with self.opener.open(req,timeout=20) as r:return r.status,dict(r.headers),r.read(8193)
  except urllib.error.HTTPError as e:return e.code,dict(e.headers),e.read(8193)
  except (OSError,TimeoutError):raise Stop('PUBLIC_READBACK_UNAVAILABLE') from None

def latest_version(result):
 rows=result.get('deployments') if isinstance(result,dict) else None
 need(isinstance(rows,list) and 1<=len(rows)<=100,'ROLLBACK_DEPLOYMENT_MISSING')
 need(all(isinstance(x,dict) and isinstance(x.get('created_on'),str) for x in rows),'DEPLOYMENT_METADATA_INVALID')
 versions=max(rows,key=lambda x:x['created_on']).get('versions')
 need(isinstance(versions,list) and len(versions)==1 and versions[0].get('percentage')==100,'MIXED_DEPLOYMENT_HOLD')
 version=versions[0].get('version_id');need(isinstance(version,str) and UUID.fullmatch(version),'ROLLBACK_VERSION_INVALID')
 return version

def multipart(metadata,module):
 boundary='axiom-stage-'+secrets.token_hex(16)
 data=(('--'+boundary+'\r\nContent-Disposition: form-data; name="metadata"\r\nContent-Type: application/json\r\n\r\n').encode()+
  json.dumps(metadata,separators=(',',':')).encode()+
  ('\r\n--'+boundary+'\r\nContent-Disposition: form-data; name="main.mjs"; filename="main.mjs"\r\nContent-Type: application/javascript+module\r\n\r\n').encode()+module+
  ('\r\n--'+boundary+'--\r\n').encode())
 return data,'multipart/form-data; boundary='+boundary

def check_readiness(schema,counts):
 need(schema.get('schema_exact_match') is True and schema.get('source_d1')==DATABASE,'EXISTING_SCHEMA_NOT_MATCHED')
 for key in ['pending_flow_count','processing_flow_count','unexpired_active_session_count']:
  need(schema.get(key)==0,'EXISTING_SESSION_ACTIVITY_HOLD')
 need(counts.get('database_uuid')==DATABASE and counts.get('foreign_key_zero_violations') is True,'CANONICAL_DATABASE_UNQUALIFIED')
 active=counts.get('counts',{}).get('active',{})
 need(all(active.get(k)==0 for k in ['active_tenants','active_memberships','active_canonical_links','unexpired_active_sessions']),'EXISTING_ACTIVE_CUSTOMER_HOLD')

def private_settings_ok(settings):
 rows=settings.get('bindings') if isinstance(settings,dict) else None
 if not isinstance(rows,list) or len(rows)!=3:return False
 m={x.get('name'):x for x in rows if isinstance(x,dict)}
 return (set(m)=={'IDP_SESSION_DB','CUSTOMER_IDP_STAGING_ADMITTED','CUSTOMER_IDP_FLOW_KEY'} and
  m['IDP_SESSION_DB'].get('type')=='d1' and m['IDP_SESSION_DB'].get('id')==DATABASE and
  m['CUSTOMER_IDP_FLOW_KEY'].get('type')=='secret_text' and
  m['CUSTOMER_IDP_STAGING_ADMITTED'].get('type')=='plain_text' and m['CUSTOMER_IDP_STAGING_ADMITTED'].get('text')=='qualified_staging')

def public_settings_ok(settings):
 rows=settings.get('bindings') if isinstance(settings,dict) else None
 if not isinstance(rows,list) or len(rows)!=3:return False
 m={x.get('name'):x for x in rows if isinstance(x,dict)}
 return (set(m)=={'CUSTOMER_IDP_BROWSER','CUSTOMER_IDP_STAGING_ADMITTED','CUSTOMER_IDP_ROUTE_ADMITTED'} and
  m['CUSTOMER_IDP_BROWSER'].get('type')=='service' and m['CUSTOMER_IDP_BROWSER'].get('service')==PRIVATE and
  all(m[k].get('type')=='plain_text' and m[k].get('text')==v for k,v in [
   ('CUSTOMER_IDP_STAGING_ADMITTED','qualified_staging'),('CUSTOMER_IDP_ROUTE_ADMITTED','qualified_private_binding')]))

def valid_start(status,headers):
 h={k.lower():v for k,v in headers.items()}
 try:
  u=urllib.parse.urlsplit(h.get('location',''));q=urllib.parse.parse_qs(u.query,keep_blank_values=True)
  expected={'client_id','redirect_uri','response_type','scope','state','nonce','code_challenge','code_challenge_method','max_age'}
  return (status==303 and u.scheme+'://'+u.netloc==ISSUER and u.path=='/oauth/v2/authorize' and not u.fragment and
   set(q)==expected and all(len(v)==1 for v in q.values()) and q['client_id']==[CLIENT] and
   q['redirect_uri']==[HOST+'/auth/callback'] and q['response_type']==['code'] and q['scope']==['openid email'] and
   q['code_challenge_method']==['S256'] and q['max_age']==['300'] and
   all(re.fullmatch(r'[A-Za-z0-9_-]{43}',q[k][0]) for k in ['state','nonce','code_challenge']) and
   re.fullmatch(r'__Host-axiom_login=[A-Za-z0-9_-]{43}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=300',h.get('set-cookie','')) is not None)
 except (ValueError,KeyError,TypeError):return False

def activate(api,modules,schema,counts,authorized=False):
 report={'schema':'musitu.axiom.staging-identity-login-activation.v1','status':'NOT_APPLIED',
  'customer_ownership_accepted':False,'real_mfa_accepted':False,'customer_login_accepted':False,
  'oauth_handoff_enabled':False,'customer_api_enabled':False,'schema_mutations':0,'canonical_customer_records_modified':0,
  'shared_token_policies_modified':False,'production_touched':False,'release_status':'NOT_RELEASE',
  'private_update_attempted':False,'private_creation_confirmed':False,'public_update_attempted':False,'public_rollback_verified':False}
 old=None
 try:
  need(authorized,'OWNER_STAGING_LOGIN_AUTHORIZATION_REQUIRED');check_readiness(schema,counts)
  need(set(modules)=={'private','frontdoor'} and all(isinstance(x,bytes) and 0<len(x)<300000 for x in modules.values()),'BUNDLE_SCOPE_INVALID')
  report['uploaded_bundle_sha256']={k:hashlib.sha256(v).hexdigest() for k,v in modules.items()}
  domains=api.call('GET','/workers/domains')
  need(isinstance(domains,list) and sum(x.get('hostname')==urllib.parse.urlsplit(HOST).hostname and x.get('service')==PUBLIC and x.get('enabled') is True for x in domains if isinstance(x,dict))==1,'STAGING_DOMAIN_NOT_OWNED')
  current=api.call('GET','/workers/scripts/'+PUBLIC+'/settings')
  need(isinstance(current,dict) and current.get('bindings')==[],'STAGING_BINDING_DRIFT')
  need(api.call('GET','/workers/scripts/'+PRIVATE+'/settings',missing=True) is None,'PRIVATE_WORKER_ALREADY_EXISTS')
  old=latest_version(api.call('GET','/workers/scripts/'+PUBLIC+'/deployments'));report['previous_public_version']=old
  metadata={'main_module':'main.mjs','compatibility_date':'2026-07-01','bindings':[
   {'type':'d1','name':'IDP_SESSION_DB','id':DATABASE},
   {'type':'plain_text','name':'CUSTOMER_IDP_STAGING_ADMITTED','text':'qualified_staging'},
   {'type':'secret_text','name':'CUSTOMER_IDP_FLOW_KEY','text':secrets.token_urlsafe(32)}]}
  body,ctype=multipart(metadata,modules['private']);report['private_update_attempted']=True
  api.call('PUT','/workers/scripts/'+PRIVATE,body,ctype);report['private_creation_confirmed']=True
  api.call('POST','/workers/scripts/'+PRIVATE+'/subdomain',{'enabled':False,'previews_enabled':False})
  subdomain=api.call('GET','/workers/scripts/'+PRIVATE+'/subdomain')
  need(isinstance(subdomain,dict) and subdomain.get('enabled') is False and subdomain.get('previews_enabled') is False,'PRIVATE_URL_NOT_DISABLED')
  need(private_settings_ok(api.call('GET','/workers/scripts/'+PRIVATE+'/settings')),'PRIVATE_BINDINGS_NOT_MATCHED')
  need(api.call('GET','/workers/scripts/'+PUBLIC+'/settings').get('bindings')==[] and
   latest_version(api.call('GET','/workers/scripts/'+PUBLIC+'/deployments'))==old,'STAGING_CHANGED_BEFORE_UPDATE')
  metadata={'main_module':'main.mjs','compatibility_date':'2026-07-01','bindings':[
   {'type':'service','name':'CUSTOMER_IDP_BROWSER','service':PRIVATE,'environment':'production'},
   {'type':'plain_text','name':'CUSTOMER_IDP_STAGING_ADMITTED','text':'qualified_staging'},
   {'type':'plain_text','name':'CUSTOMER_IDP_ROUTE_ADMITTED','text':'qualified_private_binding'}]}
  body,ctype=multipart(metadata,modules['frontdoor']);report['public_update_attempted']=True
  api.call('PUT','/workers/scripts/'+PUBLIC,body,ctype)
  need(public_settings_ok(api.call('GET','/workers/scripts/'+PUBLIC+'/settings')),'PUBLIC_BINDINGS_NOT_MATCHED')
  report['anonymous_auth_flow_may_have_been_created']=True
  status,headers,_=api.probe('/auth/start');need(valid_start(status,headers),'STAGING_SIGNIN_START_NOT_VALIDATED')
  status,_,raw=api.probe('/v1/customer/me');need(status==503 and json.loads(raw).get('release_qualified') is False,'CUSTOMER_API_NOT_CLOSED')
  report.update(status='STAGING_SIGNIN_READY_FOR_REAL_MFA',public_bindings_verified=True,private_public_urls_disabled=True,
   registered_idp_redirect_verified=True,flow_secret_returned_or_logged=False,independent_secret_custody_proven=False)
 except Exception as e:
  report['status']='ACTIVATION_HOLD';report['reason_code']=str(e) if isinstance(e,Stop) else 'UNEXPECTED_ACTIVATION_FAILURE'
  report['unrouted_private_resource_may_remain']=report['private_update_attempted']
  if report['public_update_attempted'] and old:
   try:
    api.call('POST','/workers/scripts/'+PUBLIC+'/deployments',{'strategy':'percentage','versions':[{'version_id':old,'percentage':100}]})
    report['public_rollback_verified']=(latest_version(api.call('GET','/workers/scripts/'+PUBLIC+'/deployments'))==old and
     api.call('GET','/workers/scripts/'+PUBLIC+'/settings').get('bindings')==[])
   except Exception:report['public_rollback_verified']=False
   if not report['public_rollback_verified']:report['status']='PUBLIC_STATE_REQUIRES_OWNER_READBACK'
 report['provider_writes_attempted']=getattr(api,'writes_attempted',None)
 return report

def main():
 need(os.environ.get('GITHUB_REPOSITORY')=='evansmusitu/mft-axiom-build' and
  os.environ.get('GITHUB_REF')=='refs/heads/ops/axiom-customer-login-readback-20261129' and
  os.environ.get('AXIOM_STAGING_LOGIN_ACTIVATION')=='owner_requested_20261129','EXECUTION_CONTEXT_NOT_ADMITTED')
 manifest=json.loads(Path('login-stage-build/manifest.json').read_text())
 need(manifest.get('source_commit')==os.environ.get('GITHUB_SHA'),'BUILD_SOURCE_MISMATCH')
 modules={}
 for name in ['private','frontdoor']:
  data=Path('login-stage-build/'+name+'.mjs').read_bytes()
  need(hashlib.sha256(data).hexdigest()==manifest['sha256'][name],'BUNDLE_DIGEST_MISMATCH');modules[name]=data
 schema=json.loads(Path('axiom-existing-staging-idp-schema-parity.json').read_text())
 counts=json.loads(Path('axiom-stage-canonical-aggregate-readonly.json').read_text())
 result=activate(API(os.environ.get('CLOUDFLARE_API_TOKEN','')),modules,schema,counts,authorized=True)
 result['source_commit']=os.environ.get('GITHUB_SHA');result['source_tree']=manifest.get('source_tree')
 Path('axiom-staging-login-activation.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
 print('AXIOM_STAGING_LOGIN_ACTIVATION='+result['status'])
 return 0 if result['status']=='STAGING_SIGNIN_READY_FOR_REAL_MFA' else 2

if __name__=='__main__':
 try:raise SystemExit(main())
 except Stop as e:print('AXIOM_STAGING_LOGIN_HOLD='+str(e));raise SystemExit(2)
