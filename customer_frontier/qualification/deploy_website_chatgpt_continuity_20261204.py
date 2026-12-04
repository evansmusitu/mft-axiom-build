"""Apply the independently reviewed PR261 bundles and exact additive schemas.

Only three existing Workers, one new private Worker and two fixed D1 schemas
are in scope. No secret read/write, customer DML, DNS, MCP, billing or IAM API.
Mutations are never retried. Unknown outcomes require readback, not replay.
"""
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
import deploy_owner_login_stage_20261129 as common
import website_chatgpt_continuity_readonly_20261204 as inventory

ROOT=Path(__file__).resolve().parents[2]
REVIEWED='20fd1eca6407d269ef40c9b9b3d74ffdd99110be'
BRANCH='ops/axiom-website-chatgpt-rollout-20261204'
AUTH,PUBLIC,PRIVATE=inventory.AUTH,inventory.PUBLIC,inventory.PRIVATE
HANDOFF='musitu-axiom-signup-handoff-staging-20261204'
STAGE,ACCOUNTS=inventory.STAGE_DB,inventory.ACCOUNT_DB
PINS={AUTH:'cfb345fe-63a1-4b98-b27e-4019b24e6280',PUBLIC:inventory.EXPECTED_PUBLIC,PRIVATE:inventory.EXPECTED_PRIVATE}
PARTIAL_PRIVATE='4be12e4e-2b52-4fff-8587-d7153916331a'
PARTIAL_HANDOFF='3ee998a3-d18c-436a-b251-d577e38cf33e'
PARTIAL_SCHEMA_HASHES={ACCOUNTS:'1d66f338990899bc82994b73a9fa406f029734fbf33f836c9402505afde7eff6',STAGE:'054cbc46d8370eb2ad371457b81c18993e44962fbf65603153cbc38b787f9228'}
PREFIX='/workers/scripts/'
BUNDLES={'oauth.mjs':'21fdbd99f2068e5937092474481678900dacc78d77ee74c4043729b2d4ce76ef',
 'signup.mjs':'32c6184bc05416fa30cf69678f6bb6c35af5e160d93b0016f601616f28736350',
 'handoff.mjs':'2d33ea3799399d11c41a2ac82c5fe979bc00825aedadd2d374c9a97bdaff6c94',
 'public.mjs':'4dbbe8a6d6659423f2dabe6e6ebc1cd75ca0860f9f679bec7a9023e6ff5f085c'}
MIGRATION_PATHS={STAGE:['auth/new_signup_handoff_candidate.sql'],ACCOUNTS:['auth/keyless_customer_link_candidate.sql','auth/keyless_token_revocation_candidate.sql','auth/new_signup_oauth_routes_candidate.sql']}
SCHEMA="SELECT type,name,tbl_name,sql FROM sqlite_schema WHERE type IN ('table','index','trigger') AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '_cf_%' ORDER BY type,name"
ACCOUNT_COUNTS="SELECT (SELECT count(*) FROM customers) AS customers,(SELECT count(*) FROM customers WHERE status='active') AS active_customers,(SELECT count(*) FROM oauth_clients) AS clients,(SELECT count(*) FROM oauth_identity_claims) AS claims,(SELECT count(*) FROM oauth_oidc_signing_keys) AS signing_keys,(SELECT count(*) FROM oauth_oidc_signing_keys WHERE retired_at IS NULL AND kid='musitu_oidc_rs256_20260909' AND alg='RS256') AS active_expected_keys"
STAGE_COUNTS="SELECT (SELECT count(*) FROM customer_signup_reservations_v1) AS reservations,(SELECT count(*) FROM customer_signup_reservations_v1 WHERE status='active') AS active_reservations,(SELECT count(*) FROM canonical_customer_links) AS canonical_links,(SELECT count(*) FROM identities) AS identities,(SELECT count(*) FROM tenants) AS tenants,(SELECT count(*) FROM memberships) AS memberships,(SELECT count(*) FROM customer_signup_sessions_v1) AS signup_sessions,(SELECT count(*) FROM customer_signup_sessions_v1 WHERE status='active' AND expires_at_ms>unixepoch('now')*1000) AS fresh_sessions"
CLIENT="SELECT client_id,redirect_uris_json FROM oauth_clients ORDER BY created_at DESC LIMIT 1"
NEW_ACCOUNT_COUNTS="SELECT (SELECT count(*) FROM oauth_identity_links) AS identity_links,(SELECT count(*) FROM oauth_identity_code_links) AS code_links,(SELECT count(*) FROM oauth_identity_token_links) AS token_links,(SELECT count(*) FROM oauth_signup_flow_routes_v1) AS signup_routes"
NEW_STAGE_COUNTS="SELECT count(*) AS handoffs FROM oauth_signup_handoffs_v1"
READS={STAGE:{SCHEMA,STAGE_COUNTS,NEW_STAGE_COUNTS},ACCOUNTS:{SCHEMA,ACCOUNT_COUNTS,CLIENT,NEW_ACCOUNT_COUNTS}}

def need(ok,code):common.need(ok,code)
def migrations():return {db:'\n'.join((ROOT/p).read_text() for p in paths) for db,paths in MIGRATION_PATHS.items()}
def statement_list(sql):
 out=[];pending=''
 for line in sql.splitlines(keepends=True):
  pending+=line
  if sqlite3.complete_statement(pending):out.append(pending);pending=''
 need(not pending.strip(),'MIGRATION_INCOMPLETE');return out
def normalize(rows):return {r['name']:(r['type'],r['tbl_name'],' '.join((r['sql'] or '').split())) for r in rows}
def local_plan():
 plans={};sqls=migrations()
 for db in [STAGE,ACCOUNTS]:
  s=sqlite3.connect(':memory:');s.row_factory=sqlite3.Row
  bases=['customer_frontier/customer_control_plane/schema.sql','customer_frontier/customer_control_plane/new_customer_accounts_candidate.sql'] if db==STAGE else ['customer_frontier/qualification/fixtures/new_customer_authority_observed_20261203.sql','customer_frontier/qualification/fixtures/website_chatgpt_oauth_observed_20261204.sql']
  try:
   for path in bases:s.executescript((ROOT/path).read_text())
   before=normalize([dict(x) for x in s.execute(SCHEMA)])
   # Readonly local rehearsal; hosted SQL is exactly these reviewed CREATEs.
   s.executescript(sqls[db]);after=normalize([dict(x) for x in s.execute(SCHEMA)])
   plans[db]={'base':before,'added':{k:v for k,v in after.items() if k not in before},'sql':sqls[db]}
  finally:s.close()
 return plans
def allowed(method,path,body=None):
 if method=='GET' and body is None:
  if path=='/workers/domains':return True
  if path in ['/d1/database/'+db+'/time_travel/bookmark' for db in [STAGE,ACCOUNTS]]:return True
  for name in [AUTH,PUBLIC,PRIVATE,HANDOFF]:
   if path in [PREFIX+name+x for x in ['/settings','/subdomain','/deployments','/versions?per_page=2']]:return True
   if path.startswith(PREFIX+name+'/versions/') and common.UUID.fullmatch(path.rsplit('/',1)[-1]):return True
  return False
 if method=='PUT':return path==PREFIX+HANDOFF and isinstance(body,bytes) and 0<len(body)<150000
 if method!='POST':return False
 if path==PREFIX+HANDOFF+'/subdomain':return body=={'enabled':False,'previews_enabled':False}
 for name in PINS:
  suffix='/versions?bindings_inherit=strict' if name==PRIVATE else '/versions'
  if path==PREFIX+name+suffix:return isinstance(body,bytes) and 0<len(body)<200000
  if path==PREFIX+name+'/deployments':return isinstance(body,dict) and set(body)=={'strategy','versions'} and body['strategy']=='percentage' and isinstance(body['versions'],list) and len(body['versions'])==1 and set(body['versions'][0])=={'version_id','percentage'} and body['versions'][0]['percentage']==100 and common.UUID.fullmatch(str(body['versions'][0]['version_id'])) is not None
 for db in [STAGE,ACCOUNTS]:
  if path=='/d1/database/'+db+'/query':return isinstance(body,dict) and set(body)=={'sql','params'} and body['params']==[] and body['sql'] in READS[db]|{migrations()[db]}
 return False
class API:
 def __init__(self,token,readonly=False,resume_only=False):
  need(bool(token) and '\n' not in token and '\r' not in token,'EXISTING_CREDENTIAL_MISSING')
  self.token=token;self.opener=urllib.request.build_opener(common.NoRedirect());self.mutations=0;self.schema_writes=0;self.readonly=readonly;self.resume_only=resume_only
 def call(self,method,path,body=None,content_type='application/json',missing=False):
  need(allowed(method,path,body),'CONTINUITY_PROVIDER_OPERATION_DENIED')
  mutation=method!='GET' and not(path.endswith('/query') and body['sql'] in READS[path.split('/')[3]])
  need(not self.readonly or not mutation,'PARTIAL_READBACK_MUTATION_DENIED')
  if mutation and self.resume_only:need(method=='POST' and path in [PREFIX+n+'/deployments' for n in PINS]+[PREFIX+n+'/versions' for n in [PUBLIC,AUTH]],'PARTIAL_RESUME_OPERATION_DENIED')
  self.mutations+=int(mutation);self.schema_writes+=int(mutation and path.endswith('/query'))
  raw=body if isinstance(body,bytes) else json.dumps(body,separators=(',',':')).encode() if body is not None else None
  headers={'authorization':'Bearer '+self.token,'accept':'application/json'}
  if raw is not None:headers['content-type']=content_type
  try:
   with self.opener.open(urllib.request.Request(common.BASE+path,method=method,data=raw,headers=headers),timeout=25) as r:status=r.status;data=r.read(2000001)
  except urllib.error.HTTPError as e:
   if missing and e.code==404:return None
   try:codes=[str(x['code']) for x in json.loads(e.read(16000)).get('errors',[]) if isinstance(x,dict) and type(x.get('code')) is int]
   except Exception:codes=[]
   raise common.Stop('PROVIDER_HTTP_'+str(e.code)+'_CODES_'+','.join(codes)) from None
  except (OSError,TimeoutError):raise common.Stop('PROVIDER_OUTCOME_UNKNOWN') from None
  need(status==200 and len(data)<=2000000,'PROVIDER_RESPONSE_INVALID')
  try:p=json.loads(data)
  except (ValueError,UnicodeError):raise common.Stop('PROVIDER_JSON_INVALID') from None
  need(isinstance(p,dict) and p.get('success') is True,'PROVIDER_RESULT_UNQUALIFIED');return p.get('result')
 def probe(self,url):
  u=urllib.parse.urlsplit(url)
  need(u.scheme=='https' and not u.fragment and u.netloc in ['auth.mftintelligence.com','axiom-customer-staging.mftintelligence.com'],'CANARY_ORIGIN_DENIED')
  need(u.path in ['/','/_health','/account/setup','/v1/customer/orders','/auth/start','/auth/oauth/authorize','/oauth/authorize','/health','/.well-known/openid-configuration','/.well-known/oauth-authorization-server'],'CANARY_PATH_DENIED')
  try:
   with self.opener.open(urllib.request.Request(url,headers={'user-agent':'AXIOM-REVIEWED-CONTINUITY-CANARY','accept':'text/html,application/json'}),timeout=20) as r:return r.status,dict(r.headers),r.read(128001)
  except urllib.error.HTTPError as e:return e.code,dict(e.headers),e.read(128001)
  except (OSError,TimeoutError):raise common.Stop('CANARY_UNAVAILABLE') from None
def query(api,db,sql,read=True):
 value=api.call('POST','/d1/database/'+db+'/query',{'sql':sql,'params':[]})
 need(isinstance(value,list) and value and all(isinstance(x,dict) and x.get('success') is True for x in value),'D1_QUERY_UNQUALIFIED')
 if read:
  for x in value:
   m=x.get('meta',{});need(m.get('changed_db') is False and m.get('changes')==0 and m.get('rows_written')==0,'ZERO_WRITES_NOT_PROVEN')
 return [r for x in value for r in x.get('results',[])]
def active(api,name):return common.latest_version(api.call('GET',PREFIX+name+'/deployments'))
def version(api,name,ident):
 need(common.UUID.fullmatch(str(ident)),'VERSION_ID_INVALID');v=api.call('GET',PREFIX+name+'/versions/'+ident)
 need(v.get('id')==ident and isinstance(v.get('resources'),dict),'VERSION_RESPONSE_INVALID');return v
def latest(api,name):
 rows=api.call('GET',PREFIX+name+'/versions?per_page=2').get('items')
 need(isinstance(rows,list) and rows and common.UUID.fullmatch(str(rows[0].get('id'))) and type(rows[0].get('number')) is int,'LATEST_UPLOAD_INVALID');return rows
def binding(name,kind,**other):return {'name':name,'type':kind,**other}
def service(name,entry):return binding(name,'service',service=HANDOFF,environment='production',entrypoint=entry)
def flag(name,value='qualified_private_binding'):return binding(name,'plain_text',text=value)
def old_bindings(name):
 if name==AUTH:return [binding('AXIOM_DB','d1',id=ACCOUNTS),flag('MCP_RESOURCE','https://mcp.mftintelligence.com'),flag('OAUTH_ISSUER','https://auth.mftintelligence.com')]
 if name==PUBLIC:return [binding('NEW_CUSTOMER_BROWSER','service',service=PRIVATE,environment='production'),flag('NEW_CUSTOMER_ROUTE_ADMITTED')]
 return [binding('NEW_CUSTOMER_ACCOUNT_DB','d1',id=ACCOUNTS),binding('NEW_CUSTOMER_STAGE_DB','d1',id=STAGE),flag('NEW_CUSTOMER_STAGING_ADMITTED','qualified_staging'),binding('NEW_CUSTOMER_FLOW_KEY','secret_text')]
def new_bindings(name):
 if name==PUBLIC:return old_bindings(name)+[service('CUSTOMER_OAUTH_HANDOFF_BROWSER','NewSignupOAuthBrowser'),flag('CUSTOMER_OAUTH_HANDOFF_ROUTE_ADMITTED'),flag('OAUTH_HANDOFF_QUALIFIED')]
 if name==PRIVATE:return old_bindings(name)+[service('OAUTH_HANDOFF_INSPECTOR','NewSignupOAuthInspector'),flag('OAUTH_HANDOFF_QUALIFIED')]
 flags=[flag(x) for x in ['OAUTH_HANDOFF_QUALIFIED','OAUTH_NEW_SIGNUP_QUALIFIED','OAUTH_KEYLESS_QUALIFIED']]+[flag('OAUTH_OIDC_COMPATIBILITY','published_20260909')]+[flag(x,common.ISSUER) for x in ['CUSTOMER_IDENTITY_ISSUER','OAUTH_IDENTITY_ISSUER']]
 if name==AUTH:return old_bindings(name)+flags+[binding('CUSTOMER_DB','d1',id=STAGE),service('OAUTH_SESSION_VERIFIER','NewSignupOAuthHandoff')]
 return flags+[binding(x,'d1',id=STAGE) for x in ['OAUTH_HANDOFF_DB','IDP_SESSION_DB','CUSTOMER_DB']]+[binding('AXIOM_DB','d1',id=ACCOUNTS)]
def matches(v,want):
 rows=v.get('resources',v).get('bindings');need(isinstance(rows,list),'BINDINGS_MISSING')
 if len(rows)!=len(want):return False
 actual={x.get('name'):x for x in rows}
 if len(actual)!=len(want):return False
 for b in want:
  for k,value in b.items():
   found=actual.get(b['name'],{}).get(k)
   if k=='environment' and found is None and value=='production':continue
   if found!=value:return False
 return True
def metadata(name,original=None):
 rows=new_bindings(name)
 if name==PRIVATE:rows=[binding('NEW_CUSTOMER_FLOW_KEY','inherit',version_id='latest') if b['name']=='NEW_CUSTOMER_FLOW_KEY' else b for b in rows]
 runtime=(original or {}).get('resources',{}).get('script_runtime',{})
 day=runtime.get('compatibility_date') or ('2026-09-05' if name==AUTH else '2026-07-01')
 need(day in ['2026-07-01','2026-09-05'] and not runtime.get('compatibility_flags'),'RUNTIME_CONFIGURATION_DRIFT')
 return {'main_module':'main.mjs','compatibility_date':day,'bindings':rows,'annotations':{'workers/commit_sha':REVIEWED,'workers/message':'PR261 independent review owner-confirmed; continuity acceptance pending; NOT RELEASE'}}
def promote(api,name,ident):api.call('POST',PREFIX+name+'/deployments',{'strategy':'percentage','versions':[{'version_id':ident,'percentage':100}]})
def ensure_schema(api,db,plan,before):
 current=normalize(query(api,db,SCHEMA));need(current==before,'SCHEMA_CHANGED_BEFORE_MIGRATION')
 query(api,db,plan['sql'],read=False)
 after=normalize(query(api,db,SCHEMA));need(after==before|plan['added'],'ADDITIVE_SCHEMA_READBACK_FAILED')

def readback_partial(api):
 """Reconcile run 47405704631 without uploads, DDL, promotion or browser flows."""
 need(api.readonly,'READONLY_API_REQUIRED')
 report={'schema':'musitu.axiom.website-chatgpt-partial-readback.v1','status':'PARTIAL_READBACK_HOLD',
  'origin_run':47405704631,'release_status':'NOT_RELEASE','reviewed_source':REVIEWED,'active_versions':{},'latest_uploads':{},'pending_version_readable':False}
 try:
  for name,pin in PINS.items():
   ident=active(api,name);report['active_versions'][name]=ident;need(ident==pin,'PARTIAL_ACTIVE_VERSION_DRIFT')
   need(matches(version(api,name,pin),old_bindings(name)),'PARTIAL_ACTIVE_BINDING_DRIFT')
   sub=api.call('GET',PREFIX+name+'/subdomain');need(sub.get('enabled') is False and sub.get('previews_enabled') is False,'PARTIAL_PUBLIC_URL_DRIFT')
   report['latest_uploads'][name]=[{k:x[k] for k in ['id','number']} for x in latest(api,name)]
  need(active(api,HANDOFF)==PARTIAL_HANDOFF and matches(version(api,HANDOFF,PARTIAL_HANDOFF),new_bindings(HANDOFF)),'PARTIAL_HANDOFF_DRIFT')
  sub=api.call('GET',PREFIX+HANDOFF+'/subdomain');need(sub.get('enabled') is False and sub.get('previews_enabled') is False,'PARTIAL_HANDOFF_PUBLIC_URL_DRIFT')
  report['handoff_private_version']=PARTIAL_HANDOFF
  plans=local_plan()
  for db in [STAGE,ACCOUNTS]:
   current=normalize(query(api,db,SCHEMA));added=plans[db]['added'];need(all(current.get(k)==v for k,v in added.items()),'PARTIAL_ADDED_SCHEMA_DRIFT')
   before={k:v for k,v in current.items() if k not in added};digest=hashlib.sha256(json.dumps(before,sort_keys=True).encode()).hexdigest()
   need(digest==PARTIAL_SCHEMA_HASHES[db],'PARTIAL_ORIGINAL_SCHEMA_DRIFT')
   report.setdefault('schema_original_sha256',{})[db]=digest
  report['aggregate_counts']={ACCOUNTS:query(api,ACCOUNTS,ACCOUNT_COUNTS),STAGE:query(api,STAGE,STAGE_COUNTS)}
  need(report['aggregate_counts'][ACCOUNTS]==[{'customers':13,'active_customers':11,'clients':48,'claims':2,'signing_keys':1,'active_expected_keys':1}],'PARTIAL_ACCOUNT_COUNT_DRIFT')
  need(report['aggregate_counts'][STAGE]==[{'active_reservations':1,'canonical_links':3,'fresh_sessions':0,'identities':3,'memberships':3,'reservations':1,'signup_sessions':4,'tenants':3}],'PARTIAL_STAGE_COUNT_DRIFT')
  need(query(api,ACCOUNTS,NEW_ACCOUNT_COUNTS)==[{'identity_links':0,'code_links':0,'token_links':0,'signup_routes':0}] and query(api,STAGE,NEW_STAGE_COUNTS)==[{'handoffs':0}],'PARTIAL_NAMESPACE_ACTIVITY')
  v=version(api,PRIVATE,PARTIAL_PRIVATE);need(matches(v,new_bindings(PRIVATE)),'PARTIAL_UPLOAD_BINDING_DRIFT');report['pending_version_readable']=True
  recent=report['latest_uploads'][PRIVATE];need(len(recent)==2 and recent[0]['id']==PARTIAL_PRIVATE and recent[1]['id']==PINS[PRIVATE] and recent[0]['number']==recent[1]['number']+1,'PARTIAL_UPLOAD_CONCURRENCY_DRIFT')
  for name,pin in PINS.items():need(active(api,name)==pin,'PARTIAL_ACTIVE_CHANGED_DURING_READBACK')
  report['status']='PARTIAL_READBACK_MATCHED'
 except common.Stop as e:report['reason_code']=str(e)
 report['provider_mutations_attempted']=api.mutations;report['schema_batches_attempted']=api.schema_writes
 return report

def wait_version(api,name,ident,pause=time.sleep):
 """Only repeat a fixed GET for Cloudflare's just-uploaded version-not-found."""
 for attempt in range(6):
  try:return version(api,name,ident)
  except common.Stop as e:
   if str(e)!='PROVIDER_HTTP_404_CODES_100146' or attempt==5:raise
   pause(2)

def resume_partial(api,modules,reviewed=False,pause=time.sleep):
 report={'schema':'musitu.axiom.website-chatgpt-continuity-reviewed-resume.v1','status':'CONTINUITY_ROLLOUT_HOLD',
  'origin_run':47405704631,'readback_run':47406448029,'release_status':'NOT_RELEASE','reviewed_source':REVIEWED,
  'review_confirmation':'owner_confirmed_independent_review_20261204','previous_versions':PINS.copy(),
  'schema_attempts':[],'promotions_attempted':[],'uploaded_versions':{},'rollback_verified':None,'real_chatgpt_accepted':False,
  'shared_secrets_read_or_rotated':False,'customer_dml_by_deployment':False,'mcp_or_execution_admission_modified':False}
 try:
  need(reviewed,'INDEPENDENT_REVIEW_CONFIRMATION_REQUIRED')
  need(api.readonly and api.resume_only,'RESTRICTED_RESUME_API_REQUIRED')
  need(set(modules)==set(BUNDLES) and all(isinstance(b,bytes) and hashlib.sha256(b).hexdigest()==BUNDLES[n] for n,b in modules.items()),'REVIEWED_BUNDLE_DIGEST_MISMATCH')
  checked=readback_partial(api);report['partial_readback']=checked;need(checked['status']=='PARTIAL_READBACK_MATCHED','PARTIAL_STATE_NOT_VERIFIED')
  for name in [PUBLIC,AUTH]:need(checked['latest_uploads'][name][0]['id']==PINS[name],'PARTIAL_OTHER_UPLOAD_DRIFT')
  old={name:version(api,name,pin) for name,pin in PINS.items()}
  for name,v in old.items():metadata(name,v)
  for db in [STAGE,ACCOUNTS]:
   recovery=api.call('GET','/d1/database/'+db+'/time_travel/bookmark');mark=recovery.get('bookmark') if isinstance(recovery,dict) else None
   need(isinstance(mark,str) and re.fullmatch(r'[0-9a-f-]{40,100}',mark),'DATABASE_RECOVERY_POINT_UNAVAILABLE')
   report.setdefault('recovery_bookmarks',{})[db]=mark
  for name,pin in PINS.items():need(active(api,name)==pin,'VERSION_CHANGED_BEFORE_PARTIAL_RESUME')
  need(latest(api,PRIVATE)[0]['id']==PARTIAL_PRIVATE,'PARTIAL_SECRET_BASE_CHANGED')
  report['handoff_private_version']=PARTIAL_HANDOFF;report['uploaded_versions'][PRIVATE]=PARTIAL_PRIVATE
  # All prior side effects were reconciled. Resume-only API still denies DDL,
  # private creation, URL changes, secret operations and another signup upload.
  api.readonly=False
  for name,module in [(PRIVATE,None),(PUBLIC,'public.mjs'),(AUTH,'oauth.mjs')]:
   need(active(api,name)==PINS[name],'CONCURRENT_VERSION_BEFORE_RESUMED_PROMOTION')
   if module:
    need(latest(api,name)[0]['id']==PINS[name],'CONCURRENT_UPLOAD_BEFORE_RESUME')
    body,kind=common.multipart(metadata(name,old[name]),modules[module]);uploaded=api.call('POST',PREFIX+name+'/versions',body,kind)
    ident=uploaded.get('id') if isinstance(uploaded,dict) else None;need(common.UUID.fullmatch(str(ident)),'UPLOAD_VERSION_UNCONFIRMED');report['uploaded_versions'][name]=ident
   else:ident=PARTIAL_PRIVATE
   need(matches(wait_version(api,name,ident,pause),new_bindings(name)),'UPLOADED_BINDING_READBACK_FAILED')
   need(latest(api,name)[0]['id']==ident,'CONCURRENT_UPLOAD_BEFORE_PROMOTION')
   need(active(api,name)==PINS[name],'CONCURRENT_VERSION_BEFORE_PROMOTION')
   report['promotions_attempted'].append(name);promote(api,name,ident);need(active(api,name)==ident,'PROMOTION_READBACK_FAILED')
  plans=local_plan()
  for db in [STAGE,ACCOUNTS]:
   current=normalize(query(api,db,SCHEMA));added=plans[db]['added'];need(all(current.get(k)==v for k,v in added.items()),'FINAL_ADDED_SCHEMA_DRIFT')
   before={k:v for k,v in current.items() if k not in added};need(hashlib.sha256(json.dumps(before,sort_keys=True).encode()).hexdigest()==PARTIAL_SCHEMA_HASHES[db],'FINAL_ORIGINAL_SCHEMA_DRIFT')
  report['aggregate_counts_after']={ACCOUNTS:query(api,ACCOUNTS,ACCOUNT_COUNTS),STAGE:query(api,STAGE,STAGE_COUNTS)}
  need(report['aggregate_counts_after']==checked['aggregate_counts'],'FINAL_HISTORICAL_COUNTS_DRIFT')
  report['canaries']=canaries(api,pause)
  for name,ident in report['uploaded_versions'].items():need(active(api,name)==ident and matches(wait_version(api,name,ident,pause),new_bindings(name)),'FINAL_ACTIVE_VERSION_OR_BINDING_DRIFT')
  need(query(api,ACCOUNTS,ACCOUNT_COUNTS)==checked['aggregate_counts'][ACCOUNTS],'FINAL_ACCOUNT_BASELINE_DRIFT')
  report.update(status='CONTINUITY_DEPLOYED_REAL_CHATGPT_ACCEPTANCE_PENDING',flow_secret_inherited_without_readback=True,historical_schema_and_counts_preserved=True,bundle_sha256=BUNDLES.copy(),oauth_runtime=old[AUTH]['resources'].get('script_runtime',{}))
 except Exception as e:
  report['reason_code']=str(e) if isinstance(e,common.Stop) else 'UNEXPECTED_ROLLOUT_FAILURE'
  if report['promotions_attempted']:
   ok=True
   for name in [AUTH,PUBLIC,PRIVATE]:
    if name not in report['promotions_attempted']:continue
    try:
     current=active(api,name);need(current in [PINS[name],report['uploaded_versions'].get(name)],'THIRD_PARTY_VERSION_PRESERVED')
     if current!=PINS[name]:promote(api,name,PINS[name])
     need(active(api,name)==PINS[name] and matches(version(api,name,PINS[name]),old_bindings(name)),'ROLLBACK_READBACK_FAILED')
    except Exception:ok=False
   report['rollback_verified']=ok
   if not ok:report['status']='CONTINUITY_STATE_REQUIRES_READBACK'
 report['provider_mutations_attempted']=api.mutations;report['schema_batches_attempted']=api.schema_writes
 return report

def activate(api,modules,reviewed=False,pause=time.sleep):
 report={'schema':'musitu.axiom.website-chatgpt-continuity-reviewed-rollout.v1','status':'NOT_APPLIED','release_status':'NOT_RELEASE',
  'reviewed_source':REVIEWED,'review_confirmation':'owner_confirmed_independent_review_20261204','previous_versions':PINS.copy(),
  'shared_secrets_read_or_rotated':False,'customer_dml_by_deployment':False,'mcp_or_execution_admission_modified':False,
  'schema_attempts':[],'promotions_attempted':[],'uploaded_versions':{},'rollback_verified':None,'real_chatgpt_accepted':False}
 old={};before_schemas={};plans=local_plan();private_latest=None
 try:
  need(reviewed,'INDEPENDENT_REVIEW_CONFIRMATION_REQUIRED')
  need(set(modules)==set(BUNDLES) and all(isinstance(b,bytes) and hashlib.sha256(b).hexdigest()==BUNDLES[n] for n,b in modules.items()),'REVIEWED_BUNDLE_DIGEST_MISMATCH')
  for name,pin in PINS.items():
   need(active(api,name)==pin,'ACTIVE_VERSION_DRIFT_'+name);old[name]=version(api,name,pin);need(matches(old[name],old_bindings(name)),'BINDING_DRIFT_'+name)
   sub=api.call('GET',PREFIX+name+'/subdomain');need(sub.get('enabled') is False and sub.get('previews_enabled') is False,'PUBLIC_WORKERS_URL_DRIFT_'+name)
   metadata(name,old[name])
  private_latest=latest(api,PRIVATE)[0];need(private_latest['id']==PINS[PRIVATE],'SECRET_INHERITANCE_BASE_NOT_ACTIVE')
  need(api.call('GET',PREFIX+HANDOFF+'/settings',missing=True) is None,'NEW_PRIVATE_TARGET_COLLISION')
  domains=api.call('GET','/workers/domains')
  for host,name in [('auth.mftintelligence.com',AUTH),('axiom-customer-staging.mftintelligence.com',PUBLIC)]:
   need(sum(x.get('hostname')==host and x.get('service')==name and x.get('enabled') is True for x in domains)==1,'EXISTING_HOST_ROUTE_DRIFT')
  before_counts={ACCOUNTS:query(api,ACCOUNTS,ACCOUNT_COUNTS),STAGE:query(api,STAGE,STAGE_COUNTS)}
  need(before_counts[ACCOUNTS]==[{'customers':13,'active_customers':11,'clients':48,'claims':2,'signing_keys':1,'active_expected_keys':1}],'ACCOUNT_BASELINE_DRIFT')
  need(len(before_counts[STAGE])==1 and before_counts[STAGE][0]['fresh_sessions']==0 and before_counts[STAGE][0]['reservations']==1 and before_counts[STAGE][0]['active_reservations']==1,'SIGNUP_ACTIVITY_OR_RESERVATION_DRIFT')
  report['aggregate_counts_before']=before_counts
  for db in [STAGE,ACCOUNTS]:
   before_schemas[db]=normalize(query(api,db,SCHEMA));plan=plans[db]
   need(not(set(before_schemas[db])&set(plan['added'])),'MIGRATION_OBJECT_COLLISION')
   required=set(plan['base']) if db==ACCOUNTS else {'identities','tenants','memberships','canonical_customer_links','customer_signup_flows_v1','customer_signup_sessions_v1','customer_signup_reservations_v1'}
   need(all(before_schemas[db].get(k)==plan['base'].get(k) for k in required),'REVIEWED_BASE_SCHEMA_DRIFT_'+db)
   recovery=api.call('GET','/d1/database/'+db+'/time_travel/bookmark');mark=recovery.get('bookmark') if isinstance(recovery,dict) else None
   need(isinstance(mark,str) and re.fullmatch(r'[0-9a-f-]{40,100}',mark),'DATABASE_RECOVERY_POINT_UNAVAILABLE')
   report.setdefault('recovery_bookmarks',{})[db]=mark
   report.setdefault('schema_before_sha256',{})[db]=hashlib.sha256(json.dumps(before_schemas[db],sort_keys=True).encode()).hexdigest()
  for name,pin in PINS.items():need(active(api,name)==pin,'VERSION_CHANGED_BEFORE_MIGRATIONS')
  for db in [STAGE,ACCOUNTS]:
   report['schema_attempts'].append(db);ensure_schema(api,db,plans[db],before_schemas[db])
   report.setdefault('new_schema_objects',{})[db]=len(plans[db]['added'])
  need(query(api,ACCOUNTS,NEW_ACCOUNT_COUNTS)==[{'identity_links':0,'code_links':0,'token_links':0,'signup_routes':0}] and query(api,STAGE,NEW_STAGE_COUNTS)==[{'handoffs':0}],'NEW_NAMESPACE_NOT_EMPTY')
  need(query(api,ACCOUNTS,ACCOUNT_COUNTS)==before_counts[ACCOUNTS] and query(api,STAGE,STAGE_COUNTS)==before_counts[STAGE],'HISTORICAL_COUNTS_CHANGED_DURING_MIGRATION')
  body,kind=common.multipart(metadata(HANDOFF),modules['handoff.mjs']);report['private_creation_attempted']=True
  api.call('PUT',PREFIX+HANDOFF,body,kind);api.call('POST',PREFIX+HANDOFF+'/subdomain',{'enabled':False,'previews_enabled':False})
  ident=active(api,HANDOFF);need(matches(version(api,HANDOFF,ident),new_bindings(HANDOFF)),'NEW_PRIVATE_BINDING_READBACK_FAILED');report['handoff_private_version']=ident
  sub=api.call('GET',PREFIX+HANDOFF+'/subdomain');need(sub.get('enabled') is False and sub.get('previews_enabled') is False,'NEW_PRIVATE_PUBLIC_URL_NOT_DISABLED')
  for name,module in [(PRIVATE,'signup.mjs'),(PUBLIC,'public.mjs'),(AUTH,'oauth.mjs')]:
   need(active(api,name)==PINS[name],'CONCURRENT_VERSION_BEFORE_UPLOAD')
   if name==PRIVATE:need(latest(api,name)[0]==private_latest,'SECRET_INHERITANCE_BASE_CHANGED')
   body,kind=common.multipart(metadata(name,old[name]),modules[module]);suffix='/versions?bindings_inherit=strict' if name==PRIVATE else '/versions'
   uploaded=api.call('POST',PREFIX+name+suffix,body,kind);ident=uploaded.get('id') if isinstance(uploaded,dict) else None
   need(common.UUID.fullmatch(str(ident)),'UPLOAD_VERSION_UNCONFIRMED');report['uploaded_versions'][name]=ident
   need(matches(version(api,name,ident),new_bindings(name)),'UPLOADED_BINDING_READBACK_FAILED')
   if name==PRIVATE:
    recent=latest(api,name);need(len(recent)>=2 and recent[0]['id']==ident and recent[1]['id']==private_latest['id'] and recent[0]['number']==private_latest['number']+1,'SECRET_INHERITANCE_CONCURRENCY_HOLD')
   need(active(api,name)==PINS[name],'CONCURRENT_VERSION_BEFORE_PROMOTION')
   report['promotions_attempted'].append(name);promote(api,name,ident)
   need(active(api,name)==ident,'PROMOTION_READBACK_FAILED')
  for db in [STAGE,ACCOUNTS]:need(normalize(query(api,db,SCHEMA))==before_schemas[db]|plans[db]['added'],'FINAL_SCHEMA_DRIFT')
  report['aggregate_counts_after']= {ACCOUNTS:query(api,ACCOUNTS,ACCOUNT_COUNTS),STAGE:query(api,STAGE,STAGE_COUNTS)}
  need(report['aggregate_counts_after']==before_counts,'FINAL_HISTORICAL_COUNTS_DRIFT')
  report['canaries']=canaries(api,pause)
  for name,ident in report['uploaded_versions'].items():need(active(api,name)==ident and matches(version(api,name,ident),new_bindings(name)),'FINAL_ACTIVE_VERSION_OR_BINDING_DRIFT')
  need(query(api,ACCOUNTS,ACCOUNT_COUNTS)==before_counts[ACCOUNTS],'FINAL_ACCOUNT_BASELINE_DRIFT')
  report.update(status='CONTINUITY_DEPLOYED_REAL_CHATGPT_ACCEPTANCE_PENDING',flow_secret_inherited_without_readback=True,historical_schema_and_counts_preserved=True,
   bundle_sha256=BUNDLES.copy(),oauth_runtime=old[AUTH]['resources'].get('script_runtime',{}))
 except Exception as e:
  report.update(status='CONTINUITY_ROLLOUT_HOLD',reason_code=str(e) if isinstance(e,common.Stop) else 'UNEXPECTED_ROLLOUT_FAILURE')
  if report['promotions_attempted']:
   ok=True
   for name in [AUTH,PUBLIC,PRIVATE]:
    if name not in report['promotions_attempted']:continue
    try:
     current=active(api,name);need(current in [PINS[name],report['uploaded_versions'].get(name)],'THIRD_PARTY_VERSION_PRESERVED')
     if current!=PINS[name]:promote(api,name,PINS[name])
     need(active(api,name)==PINS[name] and matches(version(api,name,PINS[name]),old_bindings(name)),'ROLLBACK_READBACK_FAILED')
    except Exception:ok=False
   report['rollback_verified']=ok
   if not ok:report['status']='CONTINUITY_STATE_REQUIRES_READBACK'
  report['additive_schema_preserved_without_destructive_restore']=bool(report['schema_attempts'])
 report['provider_mutations_attempted']=api.mutations;report['schema_batches_attempted']=api.schema_writes
 return report

def canaries(api,pause):
 out=[]
 for attempt in range(4):
  status,headers,raw=api.probe(common.HOST+'/');ok=status==200 and b'Create account' in raw
  if ok:break
  if attempt<3:pause(3)
 need(ok,'PUBLIC_LANDING_CANARY_FAILED');out.append({'path':'portal/','status':status})
 status,h,_=api.probe(common.HOST+'/account/setup');need(status==303 and next((v for k,v in h.items() if k.lower()=='location'),None)==common.HOST+'/auth/start?intent=login','ANONYMOUS_ACCOUNT_DENIAL_FAILED')
 status,_,raw=api.probe(common.HOST+'/v1/customer/orders');need(status==503 and json.loads(raw).get('release_qualified') is False,'EXECUTION_OR_BUSINESS_ADMISSION_CHANGED')
 for path in ['/health','/.well-known/openid-configuration','/.well-known/oauth-authorization-server']:
  status,_,raw=api.probe('https://auth.mftintelligence.com'+path);p=json.loads(raw)
  need(status==200 and p.get('issuer')=='https://auth.mftintelligence.com','OAUTH_METADATA_CANARY_FAILED')
  if path=='/health':need(p.get('registered_clients')==48 and p.get('oidc') is True,'EXISTING_OAUTH_CLIENTS_DRIFT')
  else:need(p.get('jwks_uri')=='https://auth.mftintelligence.com/.well-known/jwks.json' and p.get('code_challenge_methods_supported')==['S256'],'EXISTING_OIDC_CONTRACT_DRIFT')
  out.append({'path':path,'status':status})
 rows=query(api,ACCOUNTS,CLIENT);need(len(rows)==1 and isinstance(rows[0].get('client_id'),str),'REGISTERED_CANARY_CLIENT_UNAVAILABLE')
 registered=json.loads(rows[0]['redirect_uris_json']);target=next((x for x in registered if isinstance(x,str) and (x.startswith('https://chatgpt.com/connector/oauth/') or x=='https://chatgpt.com/connector_platform_oauth_redirect')),None)
 need(target is not None,'REGISTERED_CHATGPT_CALLBACK_UNAVAILABLE')
 q=urllib.parse.urlencode({'response_type':'code','client_id':rows[0]['client_id'],'redirect_uri':target,'resource':'https://mcp.mftintelligence.com','scope':'openid email axiom.execute','state':'S'*32,'nonce':'continuity-deployment-canary','code_challenge':'C'*43,'code_challenge_method':'S256','account_mode':'website'})
 status,h,raw=api.probe('https://auth.mftintelligence.com/oauth/authorize?'+q)
 need(status==200 and b'Sign in and connect' in raw and b'musitu_account_key' not in raw,'LIVE_WEBSITE_OAUTH_HANDOFF_NOT_OBSERVED')
 href=re.search(rb'href="(https://axiom-customer-staging\.mftintelligence\.com/auth/oauth/authorize\?handoff=[A-Za-z0-9_-]{43})"',raw);need(href is not None,'LIVE_HANDOFF_LINK_INVALID')
 status,h,_=api.probe(href.group(1).decode());location=next((v for k,v in h.items() if k.lower()=='location'),None)
 need(status==303 and isinstance(location,str) and location==common.HOST+'/auth/start?intent=login&oauth_handoff='+href.group(1).decode().split('handoff=')[1],'LIVE_HANDOFF_LOGIN_NOT_OBSERVED')
 status,h,_=api.probe(location);location=next((v for k,v in h.items() if k.lower()=='location'),None);u=urllib.parse.urlsplit(location or '');q=urllib.parse.parse_qs(u.query)
 need(status==303 and u.scheme+'://'+u.netloc==common.ISSUER and u.path=='/oauth/v2/authorize' and q.get('client_id')==[common.CLIENT] and q.get('redirect_uri')==[common.HOST+'/auth/callback'] and q.get('prompt')==['login'] and q.get('max_age')==['300'],'LIVE_INSPECTOR_AND_SEALED_LOGIN_NOT_OBSERVED')
 out.append({'path':'registered OAuth -> named handoff -> portal login -> named inspector -> pinned IdP','status':status,'anonymous_only':True,'code_or_token_issued':False})
 return out
def main():
 need(os.environ.get('GITHUB_REPOSITORY')=='evansmusitu/mft-axiom-build' and os.environ.get('GITHUB_REF')=='refs/heads/'+BRANCH and os.environ.get('AXIOM_CONTINUITY_REVIEW')==REVIEWED,'REVIEWED_EXECUTION_CONTEXT_REQUIRED')
 if sys.argv[1:]==['--readback-partial']:
  report=readback_partial(API(os.environ.get('CLOUDFLARE_API_TOKEN',''),readonly=True));report['readback_commit']=os.environ.get('GITHUB_SHA')
  Path('axiom-website-chatgpt-continuity-rollout-20261204.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n');print(json.dumps(report,sort_keys=True))
  return 0 if report['status']=='PARTIAL_READBACK_MATCHED' else 2
 if sys.argv[1:]==['--resume-partial']:
  modules={name:(Path('website-chatgpt-continuity-build')/name).read_bytes() for name in BUNDLES}
  report=resume_partial(API(os.environ.get('CLOUDFLARE_API_TOKEN',''),readonly=True,resume_only=True),modules,reviewed=True);report['deployment_commit']=os.environ.get('GITHUB_SHA')
  Path('axiom-website-chatgpt-continuity-rollout-20261204.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n');print(json.dumps(report,sort_keys=True))
  return 0 if report['status']=='CONTINUITY_DEPLOYED_REAL_CHATGPT_ACCEPTANCE_PENDING' else 2
 need(not sys.argv[1:],'EXECUTION_MODE_DENIED')
 build=Path('website-chatgpt-continuity-build');modules={name:(build/name).read_bytes() for name in BUNDLES}
 report=activate(API(os.environ.get('CLOUDFLARE_API_TOKEN','')),modules,reviewed=True);report['deployment_commit']=os.environ.get('GITHUB_SHA')
 Path('axiom-website-chatgpt-continuity-rollout-20261204.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n');print(json.dumps(report,sort_keys=True))
 return 0 if report['status']=='CONTINUITY_DEPLOYED_REAL_CHATGPT_ACCEPTANCE_PENDING' else 2
if __name__=='__main__':
 try:raise SystemExit(main())
 except common.Stop as e:print('CONTINUITY_ROLLOUT_HOLD='+str(e));raise SystemExit(2)
