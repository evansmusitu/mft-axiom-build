"""Fixed new-signup counters and schema metadata. No credential/identity values or writes."""
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
import deploy_new_customer_stage_20261203 as deployed

BASE=deployed.BASE
STAGE=deployed.STAGE
ACCOUNT=deployed.prior.CUSTOMER_DB
PUBLIC_VERSION='b6492a0a-f56e-4915-a62d-6e2d0efee9be'
PRIVATE_VERSION='a8f3a5e6-4671-4e94-b222-a8a74e0f225d'
NOW="(CAST(strftime('%s','now') AS INTEGER)*1000+CAST(substr(strftime('%f','now'),4,3) AS INTEGER))"
QUERIES={
 'clock':(STAGE,"SELECT CAST(unixepoch('subsec') IS NOT NULL AS INTEGER) AS subsec_available, coalesce(abs(CAST(unixepoch('subsec')*1000 AS INTEGER)-"+NOW+"),0) AS clock_difference_ms"),
 'staging':(STAGE,"""SELECT
 (SELECT count(*) FROM customer_signup_flows_v1) AS flows,
 (SELECT count(*) FROM customer_signup_flows_v1 WHERE status='complete') AS complete_flows,
 (SELECT count(*) FROM customer_signup_flows_v1 WHERE status='failed') AS failed_flows,
 (SELECT count(*) FROM customer_signup_sessions_v1) AS sessions,
 (SELECT count(*) FROM customer_signup_sessions_v1 WHERE status='active' AND expires_at_ms>"""+NOW+""") AS fresh_sessions,
 (SELECT coalesce(max("""+NOW+"""-created_at_ms),0) FROM customer_signup_sessions_v1 WHERE created_at_ms=(SELECT max(created_at_ms) FROM customer_signup_sessions_v1)) AS newest_session_age_ms,
 (SELECT coalesce(min(expires_at_ms-created_at_ms),0) FROM customer_signup_sessions_v1) AS shortest_session_window_ms,
 (SELECT coalesce(max(expires_at_ms-created_at_ms),0) FROM customer_signup_sessions_v1) AS longest_session_window_ms,
 (SELECT coalesce(max(expires_at_ms-created_at_ms),0) FROM customer_signup_sessions_v1 WHERE created_at_ms=(SELECT max(created_at_ms) FROM customer_signup_sessions_v1)) AS newest_session_window_ms,
 (SELECT coalesce(max(created_at_ms-auth_time_ms),0) FROM customer_signup_sessions_v1 WHERE created_at_ms=(SELECT max(created_at_ms) FROM customer_signup_sessions_v1)) AS newest_session_auth_age_ms,
 (SELECT count(*) FROM customer_signup_reservations_v1) AS reservations,
 (SELECT count(*) FROM customer_signup_reservations_v1 WHERE status='prepared') AS prepared_reservations,
 (SELECT count(*) FROM customer_signup_reservations_v1 WHERE status='active') AS active_reservations,
 (SELECT count(*) FROM customer_signup_reservations_v1 r JOIN canonical_customer_links l ON l.customer_id=r.customer_id AND l.identity_id=r.identity_id AND l.tenant_id=r.tenant_id WHERE l.status='active') AS new_active_links,
 (SELECT count(*) FROM identities i WHERE EXISTS(SELECT 1 FROM customer_signup_sessions_v1 s WHERE s.issuer=i.issuer AND s.subject=i.external_sub)) AS signup_subjects_with_identity"""),
 'schema':(STAGE,"SELECT type,name,tbl_name,sql FROM sqlite_schema WHERE type IN ('table','trigger','index') AND tbl_name IN ('identities','tenants','memberships','canonical_customer_links','customer_signup_reservations_v1') ORDER BY type,name"),
 'accounts':(ACCOUNT,"SELECT count(*) AS customers,coalesce(sum(status='active'),0) AS active_customers,coalesce(sum(name='AXIOM customer' AND created_at>='2026-12-02T22:00:00.000Z'),0) AS cohort_customer_count FROM customers"),
}
EXPECTED={
 'staging':{'flows','complete_flows','failed_flows','sessions','fresh_sessions','newest_session_age_ms','shortest_session_window_ms','longest_session_window_ms','newest_session_window_ms','newest_session_auth_age_ms','reservations','prepared_reservations','active_reservations','new_active_links','signup_subjects_with_identity'},
 'accounts':{'customers','active_customers','cohort_customer_count'},
}
class Hold(Exception):pass
def need(ok,code):
 if not ok:raise Hold(code)
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*a,**kw):return None
def allowed(method,path,body=None):
 if method=='GET':
  return body is None and any(path=='/workers/scripts/'+name+'/deployments' or re.fullmatch('/workers/scripts/'+name+'/versions/[0-9a-f-]{36}',path) for name in [deployed.PUBLIC,deployed.PRIVATE])
 return method=='POST' and any(path=='/d1/database/'+db+'/query' and body=={'sql':sql,'params':[]} for db,sql in QUERIES.values())
class API:
 def __init__(self,token,opener=None):
  need(bool(token) and '\r' not in token and '\n' not in token,'EXISTING_CREDENTIAL_MISSING')
  self.token=token;self.opener=opener or urllib.request.build_opener(NoRedirect());self.calls=0
 def call(self,method,path,body=None):
  need(allowed(method,path,body),'READONLY_OPERATION_DENIED');self.calls+=1
  data=json.dumps(body,separators=(',',':')).encode() if body is not None else None
  req=urllib.request.Request(BASE+path,method=method,data=data,headers={'Authorization':'Bearer '+self.token,'Content-Type':'application/json','Accept':'application/json'})
  try:
   with self.opener.open(req,timeout=25) as r:status=r.status;raw=r.read(160001)
  except urllib.error.HTTPError as e:
   kind=next((k for k,(db,sql) in QUERIES.items() if path=='/d1/database/'+db+'/query' and body=={'sql':sql,'params':[]}), 'worker_metadata')
   try:
    error=json.loads(e.read(16001));codes=[x['code'] for x in error.get('errors',[]) if isinstance(x,dict) and type(x.get('code')) is int]
    messages=' '.join(x.get('message','') for x in error.get('errors',[]) if isinstance(x,dict) and isinstance(x.get('message'),str)).lower()
   except (ValueError,UnicodeError,AttributeError):codes=[];messages=''
   classification=next((x for x in ['no such table','no such column','no such function','syntax error','not authorized','not allowed','not supported','time travel','invalid'] if x in messages),'unclassified')
   raise Hold('PROVIDER_HTTP_'+str(e.code)+'_REQUEST_'+str(self.calls)+'_'+kind+'_CODES_'+','.join(map(str,codes))+'_CLASS_'+classification.replace(' ','_')) from None
  except (OSError,TimeoutError):raise Hold('PROVIDER_READBACK_UNAVAILABLE') from None
  need(status==200 and len(raw)<=160000,'PROVIDER_RESPONSE_INVALID')
  try:p=json.loads(raw)
  except (ValueError,UnicodeError):raise Hold('PROVIDER_JSON_INVALID') from None
  need(isinstance(p,dict) and p.get('success') is True,'PROVIDER_RESULT_UNQUALIFIED');return p.get('result')
def rows(value):
 need(isinstance(value,list) and len(value)==1 and value[0].get('success') is True,'QUERY_UNQUALIFIED')
 meta=value[0].get('meta',{})
 need(meta.get('changed_db') is False and type(meta.get('changes')) is int and meta['changes']==0 and type(meta.get('rows_written')) is int and meta['rows_written']==0,'ZERO_WRITES_NOT_PROVEN')
 r=value[0].get('results');need(isinstance(r,list) and len(r)<=100 and all(isinstance(x,dict) for x in r),'QUERY_ROWS_INVALID');return r
def validate(kind,value):
 r=rows(value)
 if kind=='schema':
  need(all(set(x)=={'type','name','tbl_name','sql'} and x['tbl_name'] in ['identities','tenants','memberships','canonical_customer_links','customer_signup_reservations_v1'] and x['type'] in ['table','index','trigger'] and all(v is None or isinstance(v,str) for v in x.values()) for x in r),'SCHEMA_METADATA_INVALID');return r
 need(len(r)==1,'COUNTERS_INVALID');r=r[0]
 if kind=='clock':
  need(set(r)=={'subsec_available','clock_difference_ms'} and type(r['subsec_available']) is int and r['subsec_available'] in [0,1] and type(r['clock_difference_ms']) is int and r['clock_difference_ms']>=0,'CLOCK_METADATA_INVALID')
 else:need(kind in EXPECTED and set(r)==EXPECTED[kind] and all(type(v) is int and v>=0 for v in r.values()),'COUNTERS_INVALID')
 return r
def inspect(api):
 for name,expected,bindings in [(deployed.PUBLIC,PUBLIC_VERSION,deployed.public_bindings()),(deployed.PRIVATE,PRIVATE_VERSION,deployed.private_bindings(None))]:
  ident=deployed.active(api,name);need(ident==expected,'ACTIVE_VERSION_DRIFT')
  need(deployed.matches(deployed.version(api,name,ident),bindings),'ACTIVE_BINDING_DRIFT')
 out={}
 for kind,(db,sql) in QUERIES.items():
  try:out[kind]=validate(kind,api.call('POST','/d1/database/'+db+'/query',{'sql':sql,'params':[]}))
  except Hold:
   print('NEW_SIGNUP_READONLY_PARTIAL='+json.dumps({'completed_queries':list(out),'observations':out,'sql_writes':0,'provider_mutations':0},sort_keys=True));raise
 return {'schema':'musitu.axiom.new-customer-state-readonly.v1','status':'NEW_SIGNUP_STATE_OBSERVED','observations':out,'requests':api.calls,'sql_writes':0,'provider_mutations':0,'credential_or_identity_values_returned':False,'customer_login_accepted':False,'release_status':'NOT_RELEASE'}
def main():
 need(os.environ.get('GITHUB_REPOSITORY')=='evansmusitu/mft-axiom-build' and os.environ.get('GITHUB_REF')=='refs/heads/ops/axiom-customer-login-readback-20261129','CONTEXT_DENIED')
 r=inspect(API(os.environ.get('CLOUDFLARE_API_TOKEN','')));r['source_commit']=os.environ.get('GITHUB_SHA')
 Path('axiom-new-customer-state-readonly-20261203.json').write_text(json.dumps(r,sort_keys=True,indent=2)+'\n');print(json.dumps(r,sort_keys=True))
if __name__=='__main__':
 try:main()
 except (Hold,deployed.common.Stop) as e:print('NEW_CUSTOMER_STATE_HOLD='+str(e));raise SystemExit(2)
