"""Pinned staging flow timing counters only; no IDs, tokens, claims or writes."""
import json
import os
import urllib.request
import urllib.error
from pathlib import Path

BASE='https://api.cloudflare.com/client/v4/accounts/93f395f5121954671f92fffa453d6b61/d1/database/ccc473f1-fbb5-4b8d-8a24-45f3696ac10f/query'
QUERIES={
 'latest_flow':"""SELECT count(*) AS latest_flow_count,
 coalesce(sum(status='pending'),0) AS pending, coalesce(sum(status='processing'),0) AS processing,
 coalesce(sum(status='complete'),0) AS complete, coalesce(sum(status='failed'),0) AS failed,
 coalesce(sum(used_at_ms IS NOT NULL),0) AS claimed,
 coalesce(sum(expires_at_ms<=CAST(unixepoch('subsec')*1000 AS INTEGER)),0) AS expired,
 coalesce(max(expires_at_ms-created_at_ms),0) AS lifetime_ms,
 coalesce(max(CAST(unixepoch('subsec')*1000 AS INTEGER)-created_at_ms),0) AS age_ms
 FROM customer_idp_flows_v1 WHERE created_at_ms=(SELECT max(created_at_ms) FROM customer_idp_flows_v1)""",
 'totals':"""SELECT
 (SELECT count(*) FROM customer_idp_flows_v1) AS flows,
 (SELECT count(*) FROM customer_idp_sessions_v1) AS sessions,
 (SELECT count(*) FROM customer_idp_sessions_v1 WHERE status='active' AND expires_at_ms>CAST(unixepoch('subsec')*1000 AS INTEGER)) AS unexpired_active_sessions,
 (SELECT count(*) FROM canonical_customer_links WHERE status='active') AS active_canonical_links""",
}
EXPECTED={
 'latest_flow':{'latest_flow_count','pending','processing','complete','failed','claimed','expired','lifetime_ms','age_ms'},
 'totals':{'flows','sessions','unexpired_active_sessions','active_canonical_links'},
}
class Hold(Exception):pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*a,**kw):return None

def validate(kind,data):
 if kind not in EXPECTED or not isinstance(data,dict) or data.get('success') is not True:raise Hold('QUERY_UNQUALIFIED')
 rows=data.get('result')
 if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict) or rows[0].get('success') is not True:raise Hold('QUERY_UNQUALIFIED')
 meta=rows[0].get('meta',{})
 if meta.get('changed_db') is not False or type(meta.get('changes')) is not int or meta['changes']!=0 or type(meta.get('rows_written')) is not int or meta['rows_written']!=0:raise Hold('ZERO_WRITES_NOT_PROVEN')
 values=rows[0].get('results')
 if not isinstance(values,list) or len(values)!=1 or not isinstance(values[0],dict) or set(values[0])!=EXPECTED[kind] or any(type(x) is not int or x<0 for x in values[0].values()):raise Hold('COUNTERS_INVALID')
 r=values[0]
 if kind=='latest_flow' and (sum(r[k] for k in ['pending','processing','complete','failed'])!=r['latest_flow_count'] or r['claimed']>r['latest_flow_count'] or r['expired']>r['latest_flow_count']):raise Hold('COUNTERS_INCONSISTENT')
 return r

def inspect(token,opener=None):
 if not token or '\r' in token or '\n' in token:raise Hold('EXISTING_CREDENTIAL_MISSING')
 opener=opener or urllib.request.build_opener(NoRedirect());out={}
 for kind,sql in QUERIES.items():
  # No caller-supplied method, URL, SQL or parameters are accepted.
  req=urllib.request.Request(BASE,method='POST',data=json.dumps({'sql':sql,'params':[]},separators=(',',':')).encode(),headers={'Authorization':'Bearer '+token,'Content-Type':'application/json','Accept':'application/json'})
  try:
   with opener.open(req,timeout=20) as r:status=r.status;raw=r.read(16001)
  except urllib.error.HTTPError as e:raise Hold('PROVIDER_HTTP_'+str(e.code)) from None
  except (OSError,TimeoutError):raise Hold('PROVIDER_UNAVAILABLE') from None
  if status!=200 or len(raw)>16000:raise Hold('PROVIDER_RESPONSE_INVALID')
  try:data=json.loads(raw)
  except (ValueError,UnicodeError):raise Hold('PROVIDER_JSON_INVALID') from None
  out[kind]=validate(kind,data)
 return {'schema':'musitu.axiom.idp-flow-timing-readonly.v1','status':'TIMING_COUNTERS_OBSERVED','counts':out,
  'read_requests':2,'sql_writes':0,'provider_mutations':0,'credential_or_id_values_returned':False,'customer_login_accepted':False,'release_status':'NOT_RELEASE'}

def main():
 if os.environ.get('GITHUB_REPOSITORY')!='evansmusitu/mft-axiom-build' or os.environ.get('GITHUB_REF')!='refs/heads/ops/axiom-customer-login-readback-20261129':raise Hold('CONTEXT_DENIED')
 r=inspect(os.environ.get('CLOUDFLARE_API_TOKEN',''));r['source_commit']=os.environ.get('GITHUB_SHA')
 Path('axiom-idp-flow-timing-readonly-20261203.json').write_text(json.dumps(r,sort_keys=True,indent=2)+'\n');print(json.dumps(r,sort_keys=True))

if __name__=='__main__':
 try:main()
 except Hold as e:print('IDP_FLOW_TIMING_HOLD='+str(e));raise SystemExit(2)
