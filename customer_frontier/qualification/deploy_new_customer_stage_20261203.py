"""Activate only a new private signup Worker and existing public staging ingress.

The additive schema is limited to new customer_signup_* objects on the staging
database. The deployment never writes a production customer or changes secrets
on any existing Worker. A separate new flow secret is generated in runner memory.
"""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
import deploy_owner_login_stage_20261129 as common
import deploy_existing_customer_link_stage_20261203 as prior
import existing_customer_ownership_prerequisites_readonly_20261203 as authority

PUBLIC=prior.PUBLIC
PRIVATE='musitu-axiom-new-customer-staging-20261203'
CURRENT='7823f402-236a-472d-8c27-afa7783cebd9'
STAGE=prior.STAGE_DB
BASE=prior.BASE
SCHEMA_PATH=Path('customer_frontier/customer_control_plane/new_customer_accounts_candidate.sql')
INVENTORY="SELECT type,name,tbl_name,sql FROM sqlite_schema WHERE type IN ('table','index','trigger') AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '_cf_%' ORDER BY type,name"
COUNTS="SELECT (SELECT count(*) FROM identities) AS identities,(SELECT count(*) FROM tenants) AS tenants,(SELECT count(*) FROM memberships) AS memberships,(SELECT count(*) FROM canonical_customer_links) AS canonical_links,(SELECT count(*) FROM customer_idp_flows_v1) AS old_flows,(SELECT count(*) FROM customer_idp_sessions_v1) AS old_sessions,(SELECT count(*) FROM customer_idp_sessions_v1 WHERE status='active' AND expires_at_ms>unixepoch('now')*1000) AS old_active_sessions"
NEW_COUNTS="SELECT (SELECT count(*) FROM customer_signup_flows_v1) AS new_flows,(SELECT count(*) FROM customer_signup_sessions_v1) AS new_sessions,(SELECT count(*) FROM customer_signup_reservations_v1) AS reservations"

def allowed(method,path,body=None,schema=None):
 if method=='GET':
  if path in ['/workers/domains','/workers/scripts/'+prior.IDP+'/settings','/d1/database/'+STAGE+'/time_travel/bookmark']:return body is None
  for name in [PUBLIC,PRIVATE]:
   if path in ['/workers/scripts/'+name+x for x in ['/settings','/subdomain','/deployments']]:return body is None
   if re.fullmatch(r'/workers/scripts/'+re.escape(name)+r'/versions/[0-9a-f-]{36}',path):return body is None
 if method=='PUT':return path=='/workers/scripts/'+PRIVATE and isinstance(body,bytes)
 if method=='POST':
  if path=='/workers/scripts/'+PRIVATE+'/subdomain':return body=={'enabled':False,'previews_enabled':False}
  if path=='/workers/scripts/'+PUBLIC+'/versions':return isinstance(body,bytes)
  if path=='/workers/scripts/'+PUBLIC+'/deployments':return isinstance(body,dict) and body.get('strategy')=='percentage' and isinstance(body.get('versions'),list) and len(body['versions'])==1 and body['versions'][0].get('percentage')==100 and common.UUID.fullmatch(str(body['versions'][0].get('version_id',''))) is not None
  if path=='/d1/database/'+STAGE+'/query':return isinstance(body,dict) and set(body)=={'sql','params'} and body['params']==[] and body['sql'] in {INVENTORY,COUNTS,NEW_COUNTS,schema}
 return False

class API:
 def __init__(self,token,schema):
  common.need(bool(token) and '\r' not in token and '\n' not in token,'EXISTING_CREDENTIAL_MISSING');self.token=token;self.schema=schema;self.writes_attempted=0;self.opener=urllib.request.build_opener(common.NoRedirect())
 def call(self,method,path,body=None,content_type='application/json',missing=False):
  common.need(allowed(method,path,body,self.schema),'NEW_COHORT_OPERATION_DENIED')
  if method!='GET' and not(path.endswith('/query') and body.get('sql') in [INVENTORY,COUNTS,NEW_COUNTS]):self.writes_attempted+=1
  data=body if isinstance(body,bytes) else json.dumps(body,separators=(',',':')).encode() if body is not None else None
  headers={'authorization':'Bearer '+self.token,'accept':'application/json'}
  if data is not None:headers['content-type']=content_type
  try:
   with self.opener.open(urllib.request.Request(BASE+path,method=method,data=data,headers=headers),timeout=25) as r:status=r.status;raw=r.read(1000001)
  except urllib.error.HTTPError as e:
   if missing and e.code==404:return None
   raise common.Stop('PROVIDER_HTTP_'+str(e.code)) from None
  except (OSError,TimeoutError):raise common.Stop('PROVIDER_OUTCOME_UNKNOWN') from None
  common.need(status==200 and len(raw)<=1000000,'PROVIDER_RESPONSE_INVALID')
  try:value=json.loads(raw)
  except (ValueError,UnicodeError):raise common.Stop('PROVIDER_JSON_INVALID') from None
  common.need(isinstance(value,dict) and value.get('success') is True,'PROVIDER_RESULT_UNQUALIFIED');return value.get('result')
 def probe(self,path):
  common.need(path in ['/','/auth/start?intent=register','/account/setup','/v1/customer/orders'],'PROBE_PATH_DENIED')
  try:
   with self.opener.open(urllib.request.Request(prior.HOST+path,headers={'User-Agent':'AXIOM-NEW-ACCOUNT-STAGING-QUALIFICATION'}),timeout=20) as r:return r.status,dict(r.headers),r.read(16001)
  except urllib.error.HTTPError as e:return e.code,dict(e.headers),e.read(16001)
  except (OSError,TimeoutError):raise common.Stop('PROBE_UNAVAILABLE') from None

def query(api,sql,readonly=True):
 out=api.call('POST','/d1/database/'+STAGE+'/query',{'sql':sql,'params':[]})
 common.need(isinstance(out,list) and len(out)>0 and all(isinstance(x,dict) and x.get('success') is True for x in out),'SCHEMA_QUERY_UNQUALIFIED')
 if readonly:
  for x in out:
   m=x.get('meta',{});common.need(m.get('changed_db') is False and m.get('changes')==0 and m.get('rows_written')==0,'ZERO_WRITES_NOT_PROVEN')
 return [row for x in out for row in x.get('results',[])]

def normalized(rows):return sorted((x['type'],x['name'],x['tbl_name'],' '.join((x['sql'] or '').split())) for x in rows)
def reviewed_schema(schema):
 db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
 try:db.executescript(schema);rows=[dict(x) for x in db.execute(INVENTORY)]
 finally:db.close()
 common.need(len(rows)>0 and all(x['name'].startswith('customer_signup_') and x['tbl_name'].startswith('customer_signup_') for x in rows),'MIGRATION_NAMESPACE_NOT_ISOLATED')
 return normalized(rows)
def public_bindings():return [{'type':'service','name':'NEW_CUSTOMER_BROWSER','service':PRIVATE,'environment':'production'},{'type':'plain_text','name':'NEW_CUSTOMER_ROUTE_ADMITTED','text':'qualified_private_binding'}]
def private_bindings(secret):return [{'type':'d1','name':'NEW_CUSTOMER_STAGE_DB','id':STAGE},{'type':'d1','name':'NEW_CUSTOMER_ACCOUNT_DB','id':prior.CUSTOMER_DB},{'type':'plain_text','name':'NEW_CUSTOMER_STAGING_ADMITTED','text':'qualified_staging'},{'type':'secret_text','name':'NEW_CUSTOMER_FLOW_KEY',**({'text':secret} if secret else {})}]
def matches(value,expected):
 actual=value.get('bindings') if isinstance(value,dict) else None
 if not isinstance(actual,list) or len(actual)!=len(expected):return False
 indexed={x.get('name'):x for x in actual if isinstance(x,dict)}
 if len(indexed)!=len(expected):return False
 for want in expected:
  for k,v in want.items():
   got=indexed.get(want['name'],{}).get(k)
   if k=='environment' and v=='production' and got in [None,'production']:continue
   if got!=v:return False
 return True
def version(api,name,ident):
 common.need(isinstance(ident,str) and common.UUID.fullmatch(ident),'VERSION_ID_INVALID')
 v=api.call('GET','/workers/scripts/'+name+'/versions/'+ident);common.need(v.get('id')==ident and isinstance(v.get('resources'),dict),'VERSION_UNQUALIFIED');return v['resources']
def active(api,name):return common.latest_version(api.call('GET','/workers/scripts/'+name+'/deployments'))
def valid_registration(status,headers):
 try:
  h={k.lower():v for k,v in headers.items()};u=urllib.parse.urlsplit(h.get('location',''));q=urllib.parse.parse_qs(u.query,keep_blank_values=True)
  return status==303 and u.scheme+'://'+u.netloc==common.ISSUER and u.path=='/oauth/v2/authorize' and not u.fragment and set(q)=={'client_id','redirect_uri','response_type','scope','state','nonce','code_challenge','code_challenge_method','max_age','prompt'} and all(len(v)==1 for v in q.values()) and q['client_id']==[common.CLIENT] and q['redirect_uri']==[prior.HOST+'/auth/callback'] and q['scope']==['openid email urn:zitadel:iam:org:id:397931885717636395'] and q['prompt']==['create'] and q['response_type']==['code'] and q['max_age']==['300'] and q['code_challenge_method']==['S256'] and all(re.fullmatch(r'[A-Za-z0-9_-]{43}',q[k][0]) for k in ['state','nonce','code_challenge']) and re.fullmatch(r'__Host-axiom_signup_flow=[A-Za-z0-9_-]{43}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=900',h.get('set-cookie','')) is not None
 except (ValueError,TypeError,KeyError):return False

def activate(api,modules,schema,authorized=False,pause=time.sleep):
 r={'schema':'musitu.axiom.new-customer-cohort-staging-activation.v1','status':'NOT_APPLIED','release_status':'NOT_RELEASE',
  'production_sql_writes_by_deployment':0,'legacy_records_modified':False,'existing_private_services_modified':False,'shared_tokens_modified':False,
  'real_customer_created':False,'real_registration_accepted':False,'chatgpt_continuity_accepted':False,'payments_accepted':False,
  'schema_write_attempted':False,'private_creation_attempted':False,'public_promotion_attempted':False,'rollback_verified':False,'anonymous_probe_observations':[]}
 try:
  common.need(authorized,'OWNER_NEW_ACCOUNT_AUTHORIZATION_REQUIRED');expected=reviewed_schema(schema)
  common.need(set(modules)=={'private','public'} and all(isinstance(v,bytes) and 0<len(v)<400000 for v in modules.values()),'BUILD_SCOPE_INVALID')
  common.need(active(api,PUBLIC)==CURRENT and prior.settings_match(PUBLIC,version(api,PUBLIC,CURRENT)),'PUBLIC_VERSION_DRIFT')
  common.need(api.call('GET','/workers/scripts/'+PRIVATE+'/settings',missing=True) is None,'NEW_PRIVATE_TARGET_ALREADY_EXISTS')
  common.need(common.private_settings_ok(api.call('GET','/workers/scripts/'+prior.IDP+'/settings')),'ORIGINAL_IDP_BINDING_DRIFT')
  domains=api.call('GET','/workers/domains');common.need(sum(x.get('hostname')=='axiom-customer-staging.mftintelligence.com' and x.get('service')==PUBLIC and x.get('enabled') is True for x in domains)==1,'STAGING_HOST_DRIFT')
  before=query(api,INVENTORY);counts=query(api,COUNTS);common.need(len(counts)==1 and counts[0]['old_active_sessions']==0,'OLD_ACTIVE_SESSION_HOLD')
  common.need(not any(x['name'].startswith('customer_signup_') or x['tbl_name'].startswith('customer_signup_') for x in before),'SCHEMA_NAMESPACE_COLLISION')
  bookmark=api.call('GET','/d1/database/'+STAGE+'/time_travel/bookmark');common.need(isinstance(bookmark,dict) and isinstance(bookmark.get('bookmark'),str) and len(bookmark['bookmark'])>8,'STAGING_RECOVERY_POINT_MISSING')
  r['staging_recovery_bookmark']=bookmark['bookmark'];r['previous_schema_sha256']=hashlib.sha256(json.dumps(normalized(before)).encode()).hexdigest();r['migration_sha256']=hashlib.sha256(schema.encode()).hexdigest()
  r['schema_write_attempted']=True;query(api,schema,readonly=False)
  after=query(api,INVENTORY);new=[x for x in after if x['tbl_name'].startswith('customer_signup_')];old=[x for x in after if not x['tbl_name'].startswith('customer_signup_')]
  common.need(normalized(old)==normalized(before) and normalized(new)==expected and query(api,COUNTS)==counts,'ADDITIVE_SCHEMA_NOT_VERIFIED')
  common.need(query(api,NEW_COUNTS)==[{'new_flows':0,'new_sessions':0,'reservations':0}],'NEW_NAMESPACE_NOT_EMPTY')
  r['new_schema_objects']=len(expected);r['original_schema_and_counts_unchanged']=True
  body,kind=common.multipart({'main_module':'main.mjs','compatibility_date':'2026-07-01','bindings':private_bindings(secrets.token_urlsafe(32))},modules['private']);r['private_creation_attempted']=True
  api.call('PUT','/workers/scripts/'+PRIVATE,body,kind);api.call('POST','/workers/scripts/'+PRIVATE+'/subdomain',{'enabled':False,'previews_enabled':False})
  pv=active(api,PRIVATE);common.need(matches(version(api,PRIVATE,pv),private_bindings(None)),'PRIVATE_BINDING_DRIFT')
  urls=api.call('GET','/workers/scripts/'+PRIVATE+'/subdomain');common.need(urls.get('enabled') is False and urls.get('previews_enabled') is False,'PRIVATE_PUBLIC_URL_ENABLED');r['private_active_version']=pv
  common.need(active(api,PUBLIC)==CURRENT,'PUBLIC_CHANGED_DURING_PREPARATION')
  body,kind=common.multipart({'main_module':'main.mjs','compatibility_date':'2026-07-01','bindings':public_bindings()},modules['public'])
  uploaded=api.call('POST','/workers/scripts/'+PUBLIC+'/versions',body,kind);ident=uploaded.get('id');common.need(matches(version(api,PUBLIC,ident),public_bindings()),'PUBLIC_VERSION_BINDING_DRIFT')
  r['uploaded_public_version']=ident;common.need(active(api,PUBLIC)==CURRENT,'PUBLIC_CHANGED_BEFORE_PROMOTION');r['public_promotion_attempted']=True
  api.call('POST','/workers/scripts/'+PUBLIC+'/deployments',{'strategy':'percentage','versions':[{'version_id':ident,'percentage':100}]})
  common.need(active(api,PUBLIC)==ident,'PUBLIC_PROMOTION_UNCONFIRMED')
  ok=False
  for attempt in range(1,5):
   status,headers,_=api.probe('/auth/start?intent=register');ok=valid_registration(status,headers);r['anonymous_probe_observations'].append({'attempt':attempt,'status':status,'registered_new_signup_redirect':ok})
   if ok:break
   if attempt<4:pause(4)
  common.need(ok,'NEW_REGISTRATION_ROUTE_NOT_OBSERVED')
  status,headers,_=api.probe('/account/setup');common.need(status==303 and {k.lower():v for k,v in headers.items()}.get('location')==prior.HOST+'/auth/start?intent=login','ANONYMOUS_SETUP_NOT_DENIED')
  status,_,raw=api.probe('/');common.need(status==200 and b'Create account' in raw and b'account key' not in raw,'NEW_LANDING_NOT_OBSERVED')
  status,_,raw=api.probe('/v1/customer/orders');common.need(status==503,'UNQUALIFIED_BUSINESS_API_ADMITTED')
  common.need(active(api,PUBLIC)==ident and matches(version(api,PUBLIC,ident),public_bindings()),'FINAL_PUBLIC_VERSION_DRIFT')
  r.update(status='NEW_ACCOUNT_SIGNUP_DEPLOYED_REAL_ACCEPTANCE_PENDING',private_public_urls_disabled=True,unauthenticated_setup_denied=True,
   old_account_key_required=False,preauthentication_window_seconds=900,authenticated_session_max_seconds=300,uploaded_bundle_sha256={k:hashlib.sha256(v).hexdigest() for k,v in modules.items()})
 except Exception as e:
  r.update(status='NEW_COHORT_ACTIVATION_HOLD',reason_code=str(e) if isinstance(e,common.Stop) else 'UNEXPECTED_ACTIVATION_FAILURE')
  if r['public_promotion_attempted']:
   try:
    live=active(api,PUBLIC);common.need(live in [CURRENT,r.get('uploaded_public_version')],'CONCURRENT_PUBLIC_VERSION_PRESERVED')
    if live!=CURRENT:api.call('POST','/workers/scripts/'+PUBLIC+'/deployments',{'strategy':'percentage','versions':[{'version_id':CURRENT,'percentage':100}]})
    r['rollback_verified']=active(api,PUBLIC)==CURRENT and prior.settings_match(PUBLIC,version(api,PUBLIC,CURRENT))
   except Exception:r['rollback_verified']=False
   if not r['rollback_verified']:r['status']='PUBLIC_STATE_REQUIRES_READBACK'
 r['provider_mutations_attempted']=getattr(api,'writes_attempted',None);return r

def main():
 common.need(os.environ.get('GITHUB_REPOSITORY')=='evansmusitu/mft-axiom-build' and os.environ.get('GITHUB_REF')=='refs/heads/ops/axiom-customer-login-readback-20261129' and os.environ.get('AXIOM_NEW_ACCOUNT_ACTIVATION')=='owner_requested_new_accounts_20261203','EXECUTION_CONTEXT_DENIED')
 build=Path('new-customer-stage-build');m=json.loads((build/'manifest.json').read_text());common.need(m['source_commit']==os.environ.get('GITHUB_SHA'),'BUILD_SOURCE_MISMATCH')
 modules={k:(build/(k+'.mjs')).read_bytes() for k in ['private','public']};common.need(all(hashlib.sha256(v).hexdigest()==m['sha256'][k] for k,v in modules.items()),'BUILD_DIGEST_MISMATCH')
 token=os.environ.get('CLOUDFLARE_API_TOKEN','');base=authority.inspect(authority.API(token));common.need(base.get('status')=='EXISTING_CUSTOMER_PROOF_PREREQUISITES_OBSERVED','CURRENT_CUSTOMER_AUTHORITY_NOT_MATCHED')
 api=API(token,SCHEMA_PATH.read_text());report=activate(api,modules,api.schema,authorized=True);report['source_commit']=os.environ.get('GITHUB_SHA');report['production_account_counts_before']=base['counts']
 after=authority.rows(authority.API(token).call('POST','/d1/database/'+prior.CUSTOMER_DB+'/query',{'sql':authority.COUNT_SQL,'params':[]}))
 report['production_account_counts_unchanged']=after==[base['counts']]
 Path('axiom-new-customer-cohort-activation-20261203.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n');print(json.dumps(report,sort_keys=True))
 return 0 if report['status']=='NEW_ACCOUNT_SIGNUP_DEPLOYED_REAL_ACCEPTANCE_PENDING' and report['production_account_counts_unchanged'] else 2

if __name__=='__main__':
 try:raise SystemExit(main())
 except (common.Stop,authority.Hold) as e:print('NEW_CUSTOMER_ACTIVATION_HOLD='+str(e));raise SystemExit(2)
