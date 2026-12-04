"""Bounded live continuity inventory. Never export code, keys or customer rows."""
import email.parser
import email.policy
import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
import deploy_owner_login_stage_20261129 as common

AUTH='musitu-axiom-oauth'
PUBLIC='musitu-axiom-customer-staging'
PRIVATE='musitu-axiom-new-customer-staging-20261203'
ACCOUNT_DB='504029cc-f9a5-495e-818f-63c6144b4ea4'
STAGE_DB='ccc473f1-fbb5-4b8d-8a24-45f3696ac10f'
EXPECTED_PUBLIC='b6492a0a-f56e-4915-a62d-6e2d0efee9be'
EXPECTED_PRIVATE='a8f3a5e6-4671-4e94-b222-a8a74e0f225d'
PUBLISHED_BLOB='8ba0dbc1b6dd1533c6c26bff23991429e03a71a5'
TABLES=['customers','api_keys','oauth_clients','oauth_authorization_flows','oauth_authorization_codes','oauth_access_tokens','oauth_refresh_tokens','oauth_identity_claims','oauth_identity_links','oauth_identity_code_links','oauth_identity_token_links','oauth_oidc_signing_keys','oauth_oidc_flow_nonces','oauth_oidc_code_nonces']
SCHEMA="SELECT name,sql FROM sqlite_schema WHERE type='table' AND name IN ("+','.join("'"+n+"'" for n in TABLES)+") ORDER BY name"
COUNTERS={
 'customers':"SELECT count(*) AS customers,coalesce(sum(status='active'),0) AS active_customers FROM customers",
 'oauth_clients':"SELECT count(*) AS registered_clients FROM oauth_clients",
 'oauth_identity_links':"SELECT count(*) AS identity_links,coalesce(sum(state='active'),0) AS active_identity_links,coalesce(sum(state='revoked'),0) AS revoked_identity_links FROM oauth_identity_links",
 'oauth_identity_claims':"SELECT count(*) AS identity_claims,coalesce(sum(email_verified_at IS NOT NULL),0) AS verified_email_claims FROM oauth_identity_claims",
 'oauth_oidc_signing_keys':"SELECT count(*) AS signing_keys,coalesce(sum(retired_at IS NULL),0) AS active_signing_keys,coalesce(sum(retired_at IS NULL AND alg='RS256' AND kid='musitu_oidc_rs256_20260909'),0) AS expected_active_rs256_keys FROM oauth_oidc_signing_keys",
}
PUBLIC_URLS=[common.ISSUER+'/.well-known/openid-configuration',common.HOST+'/_health','https://auth.mftintelligence.com/.well-known/openid-configuration','https://auth.mftintelligence.com/.well-known/oauth-authorization-server','https://auth.mftintelligence.com/health','https://mcp.mftintelligence.com/.well-known/oauth-protected-resource']
class Hold(Exception):pass
def need(ok,code):
 if not ok:raise Hold(code)
def allowed(method,path,body=None):
 if method=='GET':
  if body is not None:return False
  if path=='/workers/scripts/'+AUTH:return True
  for name in [AUTH,PUBLIC,PRIVATE]:
   prefix='/workers/scripts/'+name
   if path in [prefix+'/deployments',prefix+'/subdomain']:return True
   if path.startswith(prefix+'/versions/') and common.UUID.fullmatch(path[len(prefix+'/versions/'):]):return True
  return False
 return method=='POST' and path=='/d1/database/'+ACCOUNT_DB+'/query' and isinstance(body,dict) and set(body)=={'sql','params'} and body['params']==[] and body['sql'] in [SCHEMA,*COUNTERS.values()]
def query_rows(value):
 need(isinstance(value,list) and len(value)==1 and isinstance(value[0],dict) and value[0].get('success') is True,'QUERY_RESULT_INVALID')
 meta=value[0].get('meta',{});need(meta.get('changed_db') is False and type(meta.get('changes')) is int and meta['changes']==0 and type(meta.get('rows_written')) is int and meta['rows_written']==0,'ZERO_WRITES_NOT_PROVEN')
 rows=value[0].get('results');need(isinstance(rows,list) and len(rows)<=len(TABLES) and all(isinstance(r,dict) for r in rows),'QUERY_ROWS_INVALID');return rows
def code_summary(raw,content_type,etag=None):
 need(isinstance(raw,bytes) and 0<len(raw)<=2000000,'SCRIPT_SIZE_INVALID')
 parts=[]
 if content_type.lower().startswith('multipart/'):
  message=email.parser.BytesParser(policy=email.policy.default).parsebytes(('Content-Type: '+content_type+'\r\nMIME-Version: 1.0\r\n\r\n').encode()+raw)
  need(message.is_multipart(),'SCRIPT_MULTIPART_INVALID')
  for part in message.iter_parts():
   name=part.get_filename() or part.get_param('name',header='content-disposition')
   data=part.get_payload(decode=True)
   if name and name.endswith(('.mjs','.js')):
    need(re.fullmatch(r'[A-Za-z0-9_./-]{1,120}',name) is not None and isinstance(data,bytes),'SCRIPT_MODULE_INVALID');parts.append((name,data))
 else:
  need(content_type.split(';')[0].strip() in ['application/javascript','application/javascript+module','text/javascript','text/plain'],'SCRIPT_CONTENT_TYPE_INVALID');parts=[('script.mjs',raw)]
 need(1<=len(parts)<=20,'SCRIPT_MODULES_INVALID');joined='\n'.join(d.decode('utf-8') for _,d in parts)
 return {'modules':[{'name':name,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest(),'git_blob_sha1':hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()} for name,data in parts],
  'published_source_blob_present':any(hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()==PUBLISHED_BLOB for _,data in parts),
  'features':{'rs256': 'RS256' in joined,'jwks': '/.well-known/jwks.json' in joined,'id_token': 'id_token' in joined,'mobile_callback_document': 'window.location.replace' in joined,'oidc_nonce_tables':'oauth_oidc_flow_nonces' in joined and 'oauth_oidc_code_nonces' in joined,'keyless_handoff':'verified_handoff' in joined},
  'response_etag':etag if isinstance(etag,str) and re.fullmatch(r'"?[A-Za-z0-9_-]{1,160}"?',etag) else None}
class API:
 def __init__(self,token,opener=None):
  need(bool(token) and '\n' not in token and '\r' not in token,'EXISTING_CREDENTIAL_MISSING');self.token=token;self.opener=opener or urllib.request.build_opener(common.NoRedirect());self.calls=0
 def call(self,method,path,body=None):
  need(allowed(method,path,body),'READONLY_OPERATION_DENIED');self.calls+=1
  data=json.dumps(body,separators=(',',':')).encode() if body is not None else None
  req=urllib.request.Request(common.BASE+path,method=method,data=data,headers={'authorization':'Bearer '+self.token,'accept':'application/json','content-type':'application/json'})
  try:
   with self.opener.open(req,timeout=25) as response:status=response.status;raw=response.read(2000001);content_type=response.headers.get('content-type','');etag=response.headers.get('etag')
  except urllib.error.HTTPError as e:raise Hold('PROVIDER_HTTP_'+str(e.code)) from None
  except (OSError,TimeoutError):raise Hold('PROVIDER_READ_UNAVAILABLE') from None
  need(status==200 and len(raw)<=2000000,'PROVIDER_RESPONSE_INVALID')
  if path=='/workers/scripts/'+AUTH:return code_summary(raw,content_type,etag)
  try:value=json.loads(raw)
  except (ValueError,UnicodeError):raise Hold('PROVIDER_JSON_INVALID') from None
  need(isinstance(value,dict) and value.get('success') is True,'PROVIDER_RESULT_UNQUALIFIED');return value.get('result')
 def public(self,url):
  need(url in PUBLIC_URLS,'PUBLIC_URL_DENIED');self.calls+=1
  try:
   with self.opener.open(urllib.request.Request(url,headers={'accept':'application/json','user-agent':'AXIOM-CONTINUITY-READONLY'}),timeout=20) as r:status=r.status;raw=r.read(32001)
  except urllib.error.HTTPError as e:return {'http_status':e.code,'json_observed':False}
  except (OSError,TimeoutError):return {'http_status':0,'json_observed':False}
  need(len(raw)<=32000,'PUBLIC_METADATA_TOO_LARGE')
  try:p=json.loads(raw)
  except (ValueError,UnicodeError):return {'http_status':status,'json_observed':False}
  need(isinstance(p,dict),'PUBLIC_METADATA_INVALID')
  allow=['issuer','resource','authorization_endpoint','token_endpoint','registration_endpoint','userinfo_endpoint','jwks_uri','code_challenge_methods_supported','id_token_signing_alg_values_supported','scopes_supported','authorization_servers','authorization_response_iss_parameter_supported','client_id_metadata_document_supported','token_endpoint_auth_methods_supported','oidc','pkce_s256','registered_clients']
  return {'http_status':status,'json_observed':True,'metadata':{k:p[k] for k in allow if k in p}}
def inspect(api):
 report={'schema':'musitu.axiom.website-chatgpt-continuity-prerequisites-readonly.v1','status':'READONLY_OBSERVED','provider_mutations':0,'sql_writes':0,'credentials_or_customer_rows_returned':False,'release_status':'NOT_RELEASE'}
 versions={};resources={}
 for name,pin in [(PUBLIC,EXPECTED_PUBLIC),(PRIVATE,EXPECTED_PRIVATE),(AUTH,None)]:
  ident=common.latest_version(api.call('GET','/workers/scripts/'+name+'/deployments'))
  need(pin is None or ident==pin,'CUSTOMER_ACTIVE_VERSION_DRIFT');versions[name]=ident
  value=api.call('GET','/workers/scripts/'+name+'/versions/'+ident)
  need(isinstance(value,dict) and value.get('id')==ident and isinstance(value.get('resources'),dict),'ACTIVE_VERSION_METADATA_INVALID')
  resources[name]=value['resources']
  bindings=value['resources'].get('bindings',[])
  need(isinstance(bindings,list),'ACTIVE_BINDINGS_INVALID')
  report.setdefault('bindings',{})[name]=[{k:b[k] for k in ['name','type','id','service','entrypoint','environment'] if k in b} for b in bindings]
 report['active_versions']=versions
 need(any(b.get('name')=='AXIOM_DB' and b.get('type')=='d1' and b.get('id')==ACCOUNT_DB for b in resources[AUTH].get('bindings',[])),'OAUTH_ACCOUNT_AUTHORITY_DRIFT')
 rows=query_rows(api.call('POST','/d1/database/'+ACCOUNT_DB+'/query',{'sql':SCHEMA,'params':[]}))
 need(all(set(r)=={'name','sql'} and r['name'] in TABLES and isinstance(r['sql'],str) for r in rows),'SCHEMA_METADATA_INVALID')
 report['oauth_schema']={r['name']:r['sql'] for r in rows};report['missing_tables']=sorted(set(TABLES)-set(report['oauth_schema']))
 report['counts']={}
 for name,sql in COUNTERS.items():
  if name not in report['oauth_schema']:continue
  values=query_rows(api.call('POST','/d1/database/'+ACCOUNT_DB+'/query',{'sql':sql,'params':[]}))
  need(len(values)==1 and all(type(x) is int and x>=0 for x in values[0].values()),'COUNTERS_INVALID');report['counts'][name]=values[0]
 report['oauth_script_current_read']=api.call('GET','/workers/scripts/'+AUTH)
 expected_etag=resources[AUTH].get('script',{}).get('etag');got=report['oauth_script_current_read']['response_etag']
 report['script_read_matches_active_version_etag']=bool(isinstance(expected_etag,str) and got and expected_etag.strip('"')==got.strip('"'))
 report['public_metadata']={url:api.public(url) for url in PUBLIC_URLS}
 for name,ident in versions.items():need(common.latest_version(api.call('GET','/workers/scripts/'+name+'/deployments'))==ident,'ACTIVE_VERSION_CHANGED_DURING_READBACK')
 report['requests']=api.calls;return report
def main():
 need(os.environ.get('GITHUB_REPOSITORY')=='evansmusitu/mft-axiom-build' and os.environ.get('GITHUB_REF')=='refs/heads/ops/axiom-customer-login-readback-20261129','CONTEXT_DENIED')
 result=inspect(API(os.environ.get('CLOUDFLARE_API_TOKEN','')));result['source_commit']=os.environ.get('GITHUB_SHA')
 Path('axiom-website-chatgpt-continuity-prerequisites-20261204.json').write_text(json.dumps(result,sort_keys=True,indent=2)+'\n');print(json.dumps(result,sort_keys=True))
if __name__=='__main__':
 try:main()
 except (Hold,common.Stop) as e:print('CONTINUITY_READONLY_HOLD='+str(e));raise SystemExit(2)
