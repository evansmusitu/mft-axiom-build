"""Bounded PR264 OAuth-only update; read-only preparation is the default.

No SQL writes, secret operations, other Worker changes or upload retries.
The reviewed application's exact bundle is the only admitted upload.
"""
import hashlib
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REVIEWED='8e08c7ca7cc182db268e04e8057de3f027a409d5'
BRANCH='ops/axiom-chatgpt-locale-rollout-20261204'
SHA256='70eb08ea652a8b4d94fa10d94378eeb9fe795c7d77d0ce63439d9a8f82c5548a'
SIZE=86800
RECONCILED_UPLOAD='0975df29-1303-4701-a0ff-09802f61e186'
ACCOUNT='93f395f5121954671f92fffa453d6b61'
BASE='https://api.cloudflare.com/client/v4/accounts/'+ACCOUNT
AUTH='musitu-axiom-oauth'
PUBLIC='musitu-axiom-customer-staging'
PRIVATE='musitu-axiom-new-customer-staging-20261203'
HANDOFF='musitu-axiom-signup-handoff-staging-20261204'
ACCOUNTS='504029cc-f9a5-495e-818f-63c6144b4ea4'
STAGE='ccc473f1-fbb5-4b8d-8a24-45f3696ac10f'
PINS={AUTH:'3511cb1c-ecbb-4380-81a4-f6327db3809c',PUBLIC:'e5ceb46a-80f6-4975-8de9-3e5efda9f425',PRIVATE:'4be12e4e-2b52-4fff-8587-d7153916331a',HANDOFF:'3ee998a3-d18c-436a-b251-d577e38cf33e'}
PREFIX='/workers/scripts/'
HOST='https://axiom-customer-staging.mftintelligence.com'
ISSUER='https://auth.mftintelligence.com'
IDP='https://musitu-whatsapp-staging-mpqgsc.eu1.zitadel.cloud'
IDP_CLIENT='398295490183089708'
RESOURCE='https://mcp.mftintelligence.com'
UUID=re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\Z')
SCHEMA="SELECT type,name,tbl_name,sql FROM sqlite_schema WHERE type IN ('table','index','trigger') AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '_cf_%' ORDER BY type,name"
ACCOUNT_COUNTS="SELECT (SELECT count(*) FROM customers) AS customers,(SELECT count(*) FROM customers WHERE status='active') AS active_customers,(SELECT count(*) FROM oauth_clients) AS clients,(SELECT count(*) FROM oauth_identity_claims) AS claims,(SELECT count(*) FROM oauth_oidc_signing_keys) AS signing_keys,(SELECT count(*) FROM oauth_oidc_signing_keys WHERE retired_at IS NULL AND kid='musitu_oidc_rs256_20260909' AND alg='RS256') AS expected_keys,(SELECT count(*) FROM api_keys) AS api_keys,(SELECT count(*) FROM oauth_authorization_codes) AS codes,(SELECT count(*) FROM oauth_access_tokens) AS access_tokens,(SELECT count(*) FROM oauth_refresh_tokens) AS refresh_tokens,(SELECT count(*) FROM oauth_identity_links) AS identity_links,(SELECT count(*) FROM oauth_identity_code_links) AS code_links,(SELECT count(*) FROM oauth_identity_token_links) AS token_links"
STAGE_COUNTS="SELECT (SELECT count(*) FROM customer_signup_reservations_v1) AS reservations,(SELECT count(*) FROM customer_signup_reservations_v1 WHERE status='active') AS active_reservations,(SELECT count(*) FROM canonical_customer_links) AS canonical_links,(SELECT count(*) FROM identities) AS identities,(SELECT count(*) FROM tenants) AS tenants,(SELECT count(*) FROM memberships) AS memberships,(SELECT count(*) FROM customer_signup_sessions_v1) AS signup_sessions"
CLIENT="SELECT client_id,redirect_uris_json FROM oauth_clients ORDER BY created_at DESC LIMIT 1"
LATEST_HANDOFF="""SELECT h.status AS handoff_status,h.created_at_ms AS handoff_created_at_ms,h.expires_at_ms AS handoff_expires_at_ms,
 unixepoch('now')*1000 AS server_now_ms,h.expires_at_ms<=unixepoch('now')*1000 AS handoff_expired,
 h.session_hash IS NOT NULL AS session_bound,h.grant_sha256 IS NOT NULL AS grant_recorded,
 s.status AS session_status,s.auth_time_ms AS session_auth_time_ms,s.created_at_ms AS session_created_at_ms,s.expires_at_ms AS session_expires_at_ms,
 coalesce(s.expires_at_ms<=unixepoch('now')*1000,1) AS session_expired,
 r.status AS reservation_status,l.status AS canonical_link_status,m.status AS membership_status,m.role AS membership_role,t.status AS tenant_status,
 coalesce(s.verified_email=r.email,0) AS reserved_email_matches,
 coalesce(l.identity_id=r.identity_id AND l.customer_id=r.customer_id AND l.tenant_id=r.tenant_id AND l.proof_id=r.proof_id AND l.consent_id=r.consent_id AND l.link_kind='fresh' AND l.authority_subject='new-customer-consent-20261203',0) AS canonical_metadata_matches
 FROM oauth_signup_handoffs_v1 h LEFT JOIN customer_signup_sessions_v1 s ON s.session_hash=h.session_hash
 LEFT JOIN customer_signup_reservations_v1 r ON r.issuer=s.issuer AND r.subject=s.subject AND r.status='active'
 LEFT JOIN canonical_customer_links l ON l.identity_id=r.identity_id AND l.tenant_id=r.tenant_id AND l.customer_id=r.customer_id
 LEFT JOIN memberships m ON m.identity_id=r.identity_id AND m.tenant_id=r.tenant_id LEFT JOIN tenants t ON t.id=r.tenant_id
 ORDER BY h.created_at_ms DESC LIMIT 1"""
LATEST_FLOW="""SELECT f.created_at AS flow_created_at,f.expires_at AS flow_expires_at,f.used_at IS NOT NULL AS flow_used,
 f.expires_at<=strftime('%Y-%m-%dT%H:%M:%fZ','now') AS flow_expired
 FROM oauth_authorization_flows f JOIN oauth_signup_flow_routes_v1 r ON r.flow_id=f.id ORDER BY f.created_at DESC LIMIT 1"""
CANONICAL_BRIDGE="""SELECT r.customer_id,r.tenant_id,l.customer_id AS canonical_customer_id,l.tenant_id AS canonical_tenant_id
 FROM customer_signup_reservations_v1 r JOIN canonical_customer_links l ON l.customer_id=r.customer_id AND l.tenant_id=r.tenant_id AND l.identity_id=r.identity_id
 JOIN memberships m ON m.identity_id=r.identity_id AND m.tenant_id=r.tenant_id JOIN tenants t ON t.id=r.tenant_id
 WHERE r.status='active' AND l.status='active' AND m.status='active' AND m.role='owner' AND t.status='active' ORDER BY r.created_at_ms DESC LIMIT 2"""
OAUTH_BRIDGE="SELECT customer_id,tenant_id FROM oauth_identity_links WHERE state='active' ORDER BY customer_id LIMIT 2"
LINKED_CREDENTIALS="""SELECT count(*) AS linked_credentials,count(DISTINCT t.customer_id) AS customers,count(DISTINCT t.tenant_id) AS tenants,
 coalesce(sum(CASE WHEN t.customer_id=l.customer_id AND t.tenant_id=l.tenant_id AND t.issuer=l.issuer AND t.subject_sha256=l.subject_sha256
 AND k.customer_id=t.customer_id AND a.customer_id=t.customer_id AND r.customer_id=t.customer_id AND a.client_id=r.client_id
 AND a.resource=r.resource AND a.resource='https://mcp.mftintelligence.com' AND a.issuer='https://auth.mftintelligence.com' AND a.scope=r.scope
 AND instr(' '||a.scope||' ',' openid ')>0 AND instr(' '||a.scope||' ',' email ')>0 AND instr(' '||a.scope||' ',' axiom.execute ')>0 THEN 1 ELSE 0 END),0) AS consistent_credentials,
 coalesce(sum(CASE WHEN l.state='active' AND c.status='active' AND k.status='active' AND k.revoked_at IS NULL AND a.revoked_at IS NULL AND r.revoked_at IS NULL
 AND (k.expires_at IS NULL OR k.expires_at>strftime('%Y-%m-%dT%H:%M:%fZ','now')) AND a.expires_at>strftime('%Y-%m-%dT%H:%M:%fZ','now') AND r.expires_at>strftime('%Y-%m-%dT%H:%M:%fZ','now')
 AND i.email_verified_at IS NOT NULL THEN 1 ELSE 0 END),0) AS active_verified_credentials
 FROM oauth_identity_token_links t JOIN oauth_identity_links l ON l.issuer=t.issuer AND l.subject_sha256=t.subject_sha256
 JOIN customers c ON c.id=t.customer_id JOIN api_keys k ON k.id=t.api_key_id JOIN oauth_access_tokens a ON a.api_key_id=t.api_key_id
 JOIN oauth_refresh_tokens r ON r.api_key_id=t.api_key_id LEFT JOIN oauth_identity_claims i ON i.customer_id=t.customer_id"""
LINKED_CODES="""SELECT count(*) AS linked_codes,coalesce(sum(c.used_at IS NOT NULL),0) AS consumed_codes,
 coalesce(sum(CASE WHEN c.customer_id=x.customer_id AND l.customer_id=x.customer_id AND l.tenant_id=x.tenant_id THEN 1 ELSE 0 END),0) AS consistent_codes
 FROM oauth_identity_code_links x JOIN oauth_authorization_codes c ON c.code_hash=x.code_hash
 JOIN oauth_identity_links l ON l.issuer=x.issuer AND l.subject_sha256=x.subject_sha256"""
READS={ACCOUNTS:{SCHEMA,ACCOUNT_COUNTS,CLIENT,LATEST_FLOW,OAUTH_BRIDGE,LINKED_CREDENTIALS,LINKED_CODES},STAGE:{SCHEMA,STAGE_COUNTS,LATEST_HANDOFF,CANONICAL_BRIDGE}}

class Stop(Exception):pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs):return None
def need(ok,code):
 if not ok:raise Stop(code)
def flag(name,text='qualified_private_binding'):return {'name':name,'type':'plain_text','text':text}
def d1(name,ident):return {'name':name,'type':'d1','id':ident}
def service(name,entry):return {'name':name,'type':'service','service':HANDOFF,'environment':'production','entrypoint':entry}
def bindings(name):
 flags=[flag(n) for n in ['OAUTH_HANDOFF_QUALIFIED','OAUTH_NEW_SIGNUP_QUALIFIED','OAUTH_KEYLESS_QUALIFIED']]+[flag('OAUTH_OIDC_COMPATIBILITY','published_20260909')]+[flag(n,IDP) for n in ['CUSTOMER_IDENTITY_ISSUER','OAUTH_IDENTITY_ISSUER']]
 if name==AUTH:return [d1('AXIOM_DB',ACCOUNTS),flag('MCP_RESOURCE',RESOURCE),flag('OAUTH_ISSUER',ISSUER)]+flags+[d1('CUSTOMER_DB',STAGE),service('OAUTH_SESSION_VERIFIER','NewSignupOAuthHandoff')]
 if name==HANDOFF:return flags+[d1(n,STAGE) for n in ['OAUTH_HANDOFF_DB','IDP_SESSION_DB','CUSTOMER_DB']]+[d1('AXIOM_DB',ACCOUNTS)]
 if name==PRIVATE:return [d1('NEW_CUSTOMER_ACCOUNT_DB',ACCOUNTS),d1('NEW_CUSTOMER_STAGE_DB',STAGE),flag('NEW_CUSTOMER_STAGING_ADMITTED','qualified_staging'),{'name':'NEW_CUSTOMER_FLOW_KEY','type':'secret_text'},service('OAUTH_HANDOFF_INSPECTOR','NewSignupOAuthInspector'),flag('OAUTH_HANDOFF_QUALIFIED')]
 return [{'name':'NEW_CUSTOMER_BROWSER','type':'service','service':PRIVATE,'environment':'production'},flag('NEW_CUSTOMER_ROUTE_ADMITTED'),service('CUSTOMER_OAUTH_HANDOFF_BROWSER','NewSignupOAuthBrowser'),flag('CUSTOMER_OAUTH_HANDOFF_ROUTE_ADMITTED'),flag('OAUTH_HANDOFF_QUALIFIED')]
def matches(version,name):
 rows=version.get('resources',{}).get('bindings');want=bindings(name)
 if not isinstance(rows,list) or len(rows)!=len(want):return False
 actual={r.get('name'):r for r in rows}
 return len(actual)==len(want) and all(all(actual.get(b['name'],{}).get(k)==v or (k=='environment' and v=='production' and actual.get(b['name'],{}).get(k) is None) for k,v in b.items()) for b in want)
def read_operation(method,path,body):
 if method=='GET' and body is None:
  if path=='/workers/domains' or path in ['/d1/database/'+db+'/time_travel/bookmark' for db in READS]:return True
  for name in PINS:
   if path in [PREFIX+name+s for s in ['/deployments','/subdomain','/versions?per_page=2']]:return True
   if path.startswith(PREFIX+name+'/versions/') and UUID.fullmatch(path.rsplit('/',1)[-1]):return True
  return False
 return method=='POST' and any(path=='/d1/database/'+db+'/query' and isinstance(body,dict) and set(body)=={'sql','params'} and body['params']==[] and body['sql'] in READS[db] for db in READS)
class API:
 def __init__(self,token,readonly=True,reuse_only=False):
  need(bool(token) and '\r' not in token and '\n' not in token,'EXISTING_CREDENTIAL_MISSING')
  self.token=token;self.readonly=readonly;self.mutations=0;self.opener=urllib.request.build_opener(NoRedirect());self.admitted_version=None;self.reuse_only=reuse_only
 def call(self,method,path,body=None,content_type='application/json'):
  read=read_operation(method,path,body)
  upload=not self.reuse_only and method=='POST' and path==PREFIX+AUTH+'/versions' and isinstance(body,bytes) and 0<len(body)<120000
  promote=method=='POST' and path==PREFIX+AUTH+'/deployments' and isinstance(body,dict) and set(body)=={'strategy','versions'} and body['strategy']=='percentage' and isinstance(body['versions'],list) and len(body['versions'])==1 and body['versions'][0] in [{'version_id':v,'percentage':100} for v in [PINS[AUTH],self.admitted_version] if v is not None]
  need(read or upload or promote,'LOCALE_PROVIDER_OPERATION_DENIED')
  need(read or not self.readonly,'LOCALE_READONLY_MUTATION_DENIED');self.mutations+=int(not read)
  raw=body if isinstance(body,bytes) else json.dumps(body,separators=(',',':')).encode() if body is not None else None
  headers={'authorization':'Bearer '+self.token,'accept':'application/json'}
  if raw is not None:headers['content-type']=content_type
  try:
   with self.opener.open(urllib.request.Request(BASE+path,method=method,data=raw,headers=headers),timeout=25) as r:status=r.status;data=r.read(2000001)
  except urllib.error.HTTPError as e:
   try:codes=[str(x['code']) for x in json.loads(e.read(16000)).get('errors',[]) if isinstance(x,dict) and type(x.get('code')) is int]
   except Exception:codes=[]
   raise Stop('PROVIDER_HTTP_'+str(e.code)+'_CODES_'+','.join(codes)) from None
  except (OSError,TimeoutError):raise Stop('PROVIDER_OUTCOME_UNKNOWN') from None
  need(status==200 and len(data)<=2000000,'PROVIDER_RESPONSE_INVALID')
  try:p=json.loads(data)
  except (ValueError,UnicodeError):raise Stop('PROVIDER_JSON_INVALID') from None
  need(isinstance(p,dict) and p.get('success') is True,'PROVIDER_RESULT_UNQUALIFIED');return p.get('result')
 def probe(self,url):
  u=urllib.parse.urlsplit(url)
  need(u.scheme=='https' and not u.fragment and u.netloc in ['auth.mftintelligence.com','axiom-customer-staging.mftintelligence.com'],'CANARY_ORIGIN_DENIED')
  need(u.path in ['/health','/.well-known/openid-configuration','/.well-known/oauth-authorization-server','/oauth/authorize','/auth/oauth/authorize','/auth/start','/v1/customer/orders'],'CANARY_PATH_DENIED')
  need(not self.readonly or u.path in ['/health','/.well-known/openid-configuration','/.well-known/oauth-authorization-server','/v1/customer/orders'],'LOCALE_READONLY_FLOW_DENIED')
  try:
   with self.opener.open(urllib.request.Request(url,headers={'user-agent':'AXIOM-PR264-LOCALE-CANARY','accept':'text/html,application/json'}),timeout=20) as r:return r.status,dict(r.headers),r.read(128001)
  except urllib.error.HTTPError as e:return e.code,dict(e.headers),e.read(128001)
  except (OSError,TimeoutError):raise Stop('CANARY_UNAVAILABLE') from None
def query(api,db,sql):
 value=api.call('POST','/d1/database/'+db+'/query',{'sql':sql,'params':[]})
 need(isinstance(value,list) and len(value)==1 and value[0].get('success') is True,'D1_QUERY_UNQUALIFIED')
 meta=value[0].get('meta',{});need(meta.get('changed_db') is False and meta.get('changes')==0 and meta.get('rows_written')==0,'ZERO_SQL_WRITES_NOT_PROVEN')
 rows=value[0].get('results');need(isinstance(rows,list),'D1_ROWS_INVALID');return rows
def active(api,name):
 rows=api.call('GET',PREFIX+name+'/deployments').get('deployments');need(isinstance(rows,list) and rows and all(isinstance(x,dict) and isinstance(x.get('created_on'),str) for x in rows),'DEPLOYMENTS_INVALID')
 versions=max(rows,key=lambda x:x['created_on']).get('versions');need(isinstance(versions,list) and len(versions)==1 and versions[0].get('percentage')==100 and UUID.fullmatch(str(versions[0].get('version_id'))),'ACTIVE_VERSION_INVALID');return versions[0]['version_id']
def version(api,name,ident,pause=time.sleep):
 need(UUID.fullmatch(str(ident)),'VERSION_ID_INVALID')
 for attempt in range(6):
  try:
   v=api.call('GET',PREFIX+name+'/versions/'+ident);need(v.get('id')==ident and matches(v,name),'VERSION_BINDINGS_DRIFT');return v
  except Stop as e:
   if str(e)!='PROVIDER_HTTP_404_CODES_100146' or attempt==5:raise
   pause(2)
def latest(api):
 items=api.call('GET',PREFIX+AUTH+'/versions?per_page=2').get('items');need(isinstance(items,list) and items and all(UUID.fullmatch(str(x.get('id'))) and type(x.get('number')) is int for x in items),'LATEST_UPLOAD_INVALID');return items
def schema_digest(rows):return hashlib.sha256(json.dumps(rows,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def snapshot(api):
 counts={ACCOUNTS:query(api,ACCOUNTS,ACCOUNT_COUNTS),STAGE:query(api,STAGE,STAGE_COUNTS)}
 need(all(len(v)==1 and all(type(x) is int and x>=0 for x in v[0].values()) for v in counts.values()),'COUNTS_INVALID')
 a=counts[ACCOUNTS][0];need(a['customers']>=13 and a['active_customers']>=11 and a['clients']>=48 and a['signing_keys']==1 and a['expected_keys']==1,'ACCOUNT_AUTHORITY_DRIFT')
 s=counts[STAGE][0];need(s['reservations']>=1 and s['active_reservations']>=1 and s['canonical_links']>=3,'SIGNUP_AUTHORITY_DRIFT')
 return {'counts':counts,'schema_sha256':{db:schema_digest(query(api,db,SCHEMA)) for db in READS}}
def preflight(api,reuse=False):
 need(api.readonly,'READONLY_PREFLIGHT_REQUIRED')
 current={}
 for name,pin in PINS.items():
  need(active(api,name)==pin,'ACTIVE_VERSION_DRIFT_'+name);current[name]=version(api,name,pin)
  sub=api.call('GET',PREFIX+name+'/subdomain');need(sub.get('enabled') is False and sub.get('previews_enabled') is False,'PUBLIC_URL_DRIFT')
 runtime=current[AUTH]['resources'].get('script_runtime',{});need(runtime.get('compatibility_date')=='2026-09-05' and not runtime.get('compatibility_flags') and runtime.get('usage_model','standard')=='standard','OAUTH_RUNTIME_DRIFT')
 recent=latest(api);newest=recent[0]
 if reuse:
  need(api.reuse_only and len(recent)==2 and newest['id']==RECONCILED_UPLOAD and recent[1]['id']==PINS[AUTH] and newest['number']==recent[1]['number']+1,'FIXED_UPLOAD_RECONCILIATION_FAILED')
  pending=version(api,AUTH,RECONCILED_UPLOAD);runtime=pending['resources'].get('script_runtime',{})
  need(runtime.get('compatibility_date')=='2026-09-05' and not runtime.get('compatibility_flags') and runtime.get('usage_model','standard')=='standard','RECONCILED_UPLOAD_RUNTIME_DRIFT')
 else:need(newest['id']==PINS[AUTH],'UNRECONCILED_OAUTH_UPLOAD')
 domains=api.call('GET','/workers/domains')
 for host,name in [('auth.mftintelligence.com',AUTH),('axiom-customer-staging.mftintelligence.com',PUBLIC)]:need(sum(x.get('hostname')==host and x.get('service')==name and x.get('enabled') is True for x in domains)==1,'EXISTING_HOST_ROUTE_DRIFT')
 before=snapshot(api);marks={}
 for db in READS:
  r=api.call('GET','/d1/database/'+db+'/time_travel/bookmark');mark=r.get('bookmark') if isinstance(r,dict) else None;need(isinstance(mark,str) and re.fullmatch(r'[0-9a-f-]{40,100}',mark),'RECOVERY_BOOKMARK_UNAVAILABLE');marks[db]=mark
 for name,pin in PINS.items():need(active(api,name)==pin,'VERSION_CHANGED_DURING_PREFLIGHT')
 return before,marks,newest
def multipart(module):
 metadata={'main_module':'main.mjs','compatibility_date':'2026-09-05','usage_model':'standard','bindings':bindings(AUTH),'annotations':{'workers/commit_sha':REVIEWED,'workers/message':'PR264 locale-only correction; NOT RELEASE'}}
 boundary='axiom-pr264-'+secrets.token_hex(12)
 raw=(('--'+boundary+'\r\nContent-Disposition: form-data; name="metadata"\r\nContent-Type: application/json\r\n\r\n').encode()+json.dumps(metadata,separators=(',',':')).encode()+('\r\n--'+boundary+'\r\nContent-Disposition: form-data; name="main.mjs"; filename="main.mjs"\r\nContent-Type: application/javascript+module\r\n\r\n').encode()+module+('\r\n--'+boundary+'--\r\n').encode())
 return raw,'multipart/form-data; boundary='+boundary
def promote(api,ident):return api.call('POST',PREFIX+AUTH+'/deployments',{'strategy':'percentage','versions':[{'version_id':ident,'percentage':100}]})
def canaries(api,expected_clients,pause=time.sleep,observations=None):
 for path in ['/health','/.well-known/openid-configuration','/.well-known/oauth-authorization-server']:
  status,_,raw=api.probe(ISSUER+path);p=json.loads(raw);need(status==200 and p.get('issuer')==ISSUER,'OAUTH_METADATA_CANARY_FAILED')
  if path=='/health':need(p.get('registered_clients')==expected_clients and p.get('oidc') is True,'OAUTH_CLIENT_CONTRACT_DRIFT')
  else:need(p.get('jwks_uri')==ISSUER+'/.well-known/jwks.json' and p.get('code_challenge_methods_supported')==['S256'],'OIDC_PKCE_CONTRACT_DRIFT')
 status,_,raw=api.probe(HOST+'/v1/customer/orders');need(status==503 and json.loads(raw).get('release_qualified') is False,'EXECUTION_ADMISSION_CHANGED')
 rows=query(api,ACCOUNTS,CLIENT);need(len(rows)==1 and isinstance(rows[0].get('client_id'),str),'REGISTERED_CLIENT_UNAVAILABLE')
 redirects=json.loads(rows[0]['redirect_uris_json']);target=next((s for s in redirects if isinstance(s,str) and (s.startswith('https://chatgpt.com/connector/oauth/') or s=='https://chatgpt.com/connector_platform_oauth_redirect')),None);need(target is not None,'REGISTERED_CALLBACK_UNAVAILABLE')
 q=urllib.parse.urlencode({'response_type':'code','client_id':rows[0]['client_id'],'redirect_uri':target,'resource':RESOURCE,'scope':'openid email axiom.execute','state':'S'*32,'code_challenge':'C'*43,'code_challenge_method':'S256','ui_locales':'en-US'})
 status,_,raw=api.probe(ISSUER+'/oauth/authorize?'+q);need(status==200 and b'Sign in with your AXIOM website account' in raw and b'musitu_account_key' in raw,'LEGACY_CHOICE_CANARY_FAILED')
 observations=[] if observations is None else observations
 for attempt in range(8):
  status,_,raw=api.probe(ISSUER+'/oauth/authorize?'+q+'&account_mode=website')
  ok=status==200 and b'Sign in and connect' in raw and b'musitu_account_key' not in raw
  observations.append({'attempt':attempt+1,'http_status':status,'body_bytes':len(raw),'body_sha256':hashlib.sha256(raw).hexdigest(),'expected_handoff_page':ok,'invalid_authorization_request':b'Invalid OAuth authorization request.' in raw,'handoff_unavailable':b'Unable to connect.' in raw,'router_unavailable':b'account_connection_unavailable' in raw,'account_key_page':b'musitu_account_key' in raw})
  if ok:break
  need(active(api,AUTH)==api.admitted_version,'CONCURRENT_ACTIVE_VERSION_DURING_CANARY')
  if attempt<7:pause(3)
 need(ok,'CHATGPT_LOCALE_CANARY_FAILED')
 href=re.search(rb'href="(https://axiom-customer-staging\.mftintelligence\.com/auth/oauth/authorize\?handoff=[A-Za-z0-9_-]{43})"',raw);need(href is not None,'HANDOFF_URL_INVALID')
 status,h,_=api.probe(href[1].decode());start=next((v for k,v in h.items() if k.lower()=='location'),None);need(status==303 and start==HOST+'/auth/start?intent=login&oauth_handoff='+href[1].decode().split('handoff=')[1],'ANONYMOUS_HANDOFF_LOGIN_FAILED')
 status,h,_=api.probe(start);location=next((v for k,v in h.items() if k.lower()=='location'),None);u=urllib.parse.urlsplit(location or '');p=urllib.parse.parse_qs(u.query)
 need(status==303 and u.scheme+'://'+u.netloc==IDP and u.path=='/oauth/v2/authorize' and p.get('client_id')==[IDP_CLIENT] and p.get('redirect_uri')==[HOST+'/auth/callback'] and p.get('prompt')==['login'] and p.get('max_age')==['300'],'PINNED_IDP_INSPECTOR_FAILED')
 return {'metadata':True,'registered_client_count':expected_clients,'account_key_choice_retained':True,'ui_locales_accepted_without_nonce':True,'named_handoff_and_inspector':True,'execution_admission_closed':True,'anonymous_only':True,'code_or_token_issued':False}
def run(api,module,reviewed=False,apply=False,pause=time.sleep,reuse=False):
 report={'schema':'musitu.axiom.chatgpt-locale-correction.v1','status':'LOCALE_CORRECTION_HOLD','release_status':'NOT_RELEASE','source':REVIEWED,'bundle_sha256':SHA256,'previous_versions':PINS.copy(),'real_chatgpt_accepted':False,'sql_writes':0,'secret_operations':0,'upload_attempted':False,'promotion_attempted':False,'rollback_verified':None}
 try:
  need(not apply or reviewed,'PR264_INDEPENDENT_REVIEW_CONFIRMATION_REQUIRED')
  need(isinstance(module,bytes) and len(module)==SIZE and hashlib.sha256(module).hexdigest()==SHA256,'QUALIFIED_BUNDLE_MISMATCH')
  before,marks,newest=preflight(api,reuse=reuse);report.update(before=before,recovery_bookmarks=marks)
  if reuse:report['fixed_upload_reconciled']=RECONCILED_UPLOAD
  if not apply:report['status']='LOCALE_UPLOAD_RECONCILED' if reuse else 'LOCALE_READONLY_READY';return report
  for name,pin in PINS.items():need(active(api,name)==pin,'VERSION_CHANGED_BEFORE_UPLOAD')
  need(latest(api)[0]==newest,'UPLOAD_CHANGED_BEFORE_APPLY')
  predecessor=latest(api)[1] if reuse else newest
  api.readonly=False
  if reuse:ident=RECONCILED_UPLOAD;report['reused_existing_upload']=True
  else:
   body,kind=multipart(module);report['upload_attempted']=True
   response=api.call('POST',PREFIX+AUTH+'/versions',body,kind);ident=response.get('id') if isinstance(response,dict) else None;need(UUID.fullmatch(str(ident)),'UPLOADED_VERSION_UNCONFIRMED')
  report['uploaded_version']=ident
  v=version(api,AUTH,ident,pause);runtime=v['resources'].get('script_runtime',{});need(runtime.get('compatibility_date')=='2026-09-05' and not runtime.get('compatibility_flags'),'UPLOADED_RUNTIME_DRIFT')
  recent=latest(api);need(len(recent)==2 and recent[0]['id']==ident and recent[1]['id']==predecessor['id'] and recent[0]['number']==predecessor['number']+1,'UPLOAD_CONCURRENCY_DRIFT')
  for name,pin in PINS.items():need(active(api,name)==pin,'VERSION_CHANGED_BEFORE_PROMOTION')
  api.admitted_version=ident;report['promotion_attempted']=True;promote(api,ident);need(active(api,AUTH)==ident,'PROMOTION_READBACK_FAILED')
  report['locale_canary_observations']=[]
  report['canaries']=canaries(api,before['counts'][ACCOUNTS][0]['clients'],pause,report['locale_canary_observations']);need(snapshot(api)==before,'HISTORICAL_COUNTS_OR_SCHEMA_CHANGED')
  for name,pin in PINS.items():need(active(api,name)==(ident if name==AUTH else pin),'FINAL_ACTIVE_VERSION_DRIFT');version(api,name,ident if name==AUTH else pin,pause)
  sub=api.call('GET',PREFIX+AUTH+'/subdomain');need(sub.get('enabled') is False and sub.get('previews_enabled') is False,'PUBLIC_URL_CHANGED')
  report['status']='LOCALE_CORRECTION_DEPLOYED_REAL_CHATGPT_PENDING'
 except Exception as e:
  report['reason_code']=str(e) if isinstance(e,Stop) else 'UNEXPECTED_CORRECTION_FAILURE'
  if report['promotion_attempted']:
   try:
    current=active(api,AUTH);need(current in [PINS[AUTH],report.get('uploaded_version')],'THIRD_PARTY_VERSION_PRESERVED')
    if current!=PINS[AUTH]:
     try:promote(api,PINS[AUTH])
     except Stop:pass # Confirm ambiguous rollback by GET; never repeat the write.
    need(active(api,AUTH)==PINS[AUTH],'ROLLBACK_VERSION_NOT_CONFIRMED');version(api,AUTH,PINS[AUTH],pause);report['rollback_verified']=True
   except Exception:report.update(status='LOCALE_STATE_REQUIRES_READBACK',rollback_verified=False)
 finally:report['provider_mutations_attempted']=api.mutations
 return report
def inspect_consent(api):
 """Return only latest state/timing and authority booleans, never identifiers."""
 need(api.readonly,'READONLY_DIAGNOSTIC_REQUIRED')
 report={'schema':'musitu.axiom.chatgpt-consent-diagnostic.v1','status':'CONSENT_READONLY_HOLD','source':REVIEWED,'release_status':'NOT_RELEASE','real_chatgpt_accepted':False}
 try:
  for name,pin in PINS.items():
   expected=RECONCILED_UPLOAD if name==AUTH else pin;need(active(api,name)==expected,'DIAGNOSTIC_ACTIVE_VERSION_DRIFT');version(api,name,expected)
  report['aggregate_snapshot']=snapshot(api);report['latest_handoff']=query(api,STAGE,LATEST_HANDOFF);report['latest_website_flow']=query(api,ACCOUNTS,LATEST_FLOW)
  need(len(report['latest_handoff'])<=1 and len(report['latest_website_flow'])<=1,'DIAGNOSTIC_BOUNDS_FAILED')
  website=query(api,STAGE,CANONICAL_BRIDGE);oauth=query(api,ACCOUNTS,OAUTH_BRIDGE)
  same_website=len(website)==1 and website[0]['customer_id']==website[0]['canonical_customer_id'] and website[0]['tenant_id']==website[0]['canonical_tenant_id']
  same_oauth=same_website and len(oauth)==1 and oauth[0]['customer_id']==website[0]['customer_id'] and oauth[0]['tenant_id']==website[0]['tenant_id']
  # Identifier pairs exist only in runner memory; never attach them to report.
  credentials=query(api,ACCOUNTS,LINKED_CREDENTIALS);codes=query(api,ACCOUNTS,LINKED_CODES)
  need(len(credentials)==1 and len(codes)==1,'ACCEPTANCE_AGGREGATES_INVALID')
  k=credentials[0];c=codes[0];h=report['latest_handoff'];f=report['latest_website_flow']
  accepted=bool(same_oauth and k['customers']==1 and k['tenants']==1 and k['active_verified_credentials']>=1 and k['consistent_credentials']==k['linked_credentials'] and c['linked_codes']>=1 and c['consumed_codes']==c['linked_codes'] and c['consistent_codes']==c['linked_codes'] and len(h)==1 and h[0]['handoff_status']=='redeemed' and h[0]['grant_recorded']==1 and len(f)==1 and f[0]['flow_used']==1)
  report['connection_acceptance']={'website_reservation_matches_owner_canonical_link':same_website,'oauth_customer_and_workspace_match_website':same_oauth,'credentials':credentials,'codes':codes,'accepted':accepted,'identifiers_exported':False}
  report['status']='WEBSITE_CHATGPT_CONNECTION_ACCEPTED_READONLY' if accepted else 'CONSENT_READONLY_OBSERVED'
 except Stop as e:report['reason_code']=str(e)
 report['provider_mutations_attempted']=api.mutations;report['sql_writes']=0;return report
def main():
 need(os.environ.get('GITHUB_REPOSITORY')=='evansmusitu/mft-axiom-build' and os.environ.get('GITHUB_REF')=='refs/heads/'+BRANCH,'EXECUTION_CONTEXT_DENIED')
 if sys.argv[1:]==['--inspect-consent']:
  report=inspect_consent(API(os.environ.get('CLOUDFLARE_API_TOKEN','')));report['operational_commit']=os.environ.get('GITHUB_SHA')
  Path('axiom-chatgpt-locale-correction-20261204.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n');print(json.dumps(report,sort_keys=True))
  return 0 if report['status'] in ['CONSENT_READONLY_OBSERVED','WEBSITE_CHATGPT_CONNECTION_ACCEPTED_READONLY'] else 2
 need(sys.argv[1:] in [['--read-only'],['--apply'],['--reconcile-upload'],['--reuse-upload']],'EXECUTION_MODE_DENIED')
 apply=sys.argv[1:] in [['--apply'],['--reuse-upload']];reuse=sys.argv[1:] in [['--reconcile-upload'],['--reuse-upload']];reviewed=os.environ.get('AXIOM_LOCALE_REVIEW')==REVIEWED
 module=Path('oauth-locale-hotfix-build/oauth.mjs').read_bytes();report=run(API(os.environ.get('CLOUDFLARE_API_TOKEN',''),reuse_only=reuse),module,reviewed=reviewed,apply=apply,reuse=reuse);report['operational_commit']=os.environ.get('GITHUB_SHA')
 Path('axiom-chatgpt-locale-correction-20261204.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n');print(json.dumps(report,sort_keys=True))
 return 0 if report['status'] in ['LOCALE_READONLY_READY','LOCALE_UPLOAD_RECONCILED','LOCALE_CORRECTION_DEPLOYED_REAL_CHATGPT_PENDING'] else 2
if __name__=='__main__':
 try:raise SystemExit(main())
 except Stop as e:print('LOCALE_CORRECTION_HOLD='+str(e));raise SystemExit(2)
