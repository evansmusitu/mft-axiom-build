"""OAuth-only rollout guard and failure/rollback rehearsals; no live provider."""
import copy
import email.parser
import email.policy
import hashlib
import json
import unittest
from unittest.mock import patch
import deploy_chatgpt_locale_correction_20261204 as d

NEW='11111111-1111-4111-8111-111111111111'
FOREIGN='22222222-2222-4222-8222-222222222222'
MODULE=b'export default {}; // synthetic qualification module'
class Provider:
 def __init__(self):
  self.readonly=True;self.mutations=0;self.admitted_version=None;self.live=d.PINS.copy();self.latest={'id':d.PINS[d.AUTH],'number':21};self.history=[];self.probes=[]
  self.no_recovery=False;self.fail_canary=False;self.foreign=False;self.upload_error=False;self.promotion_error=False;self.binding_drift=False;self.lag=0;self.locale_stale=0;self.connected=False;self.acceptance_fault=None
 def call(self,method,path,body=None,content_type='application/json'):
  read=d.read_operation(method,path,body);assert read or not self.readonly
  self.mutations+=int(not read);self.history.append((method,path,body))
  if path=='/workers/domains':return [{'hostname':h,'service':n,'enabled':True} for h,n in [('auth.mftintelligence.com',d.AUTH),('axiom-customer-staging.mftintelligence.com',d.PUBLIC)]]
  if path.endswith('/time_travel/bookmark'):return {} if self.no_recovery else {'bookmark':'00000001-00000001-00005137-'+'a'*32}
  if path.endswith('/query'):
   sql=body['sql'];assert sql in d.READS[path.split('/')[3]]
   if sql==d.SCHEMA:rows=[{'type':'table','name':'retained','tbl_name':'retained','sql':'CREATE TABLE retained(id TEXT PRIMARY KEY)'}]
   elif sql==d.ACCOUNT_COUNTS:rows=[{'customers':13,'active_customers':11,'clients':48,'claims':2,'signing_keys':1,'expected_keys':1,'api_keys':10,'codes':2,'access_tokens':3,'refresh_tokens':3,'identity_links':0,'code_links':0,'token_links':0}]
   elif sql==d.STAGE_COUNTS:rows=[{'reservations':1,'active_reservations':1,'canonical_links':3,'identities':3,'tenants':3,'memberships':3,'signup_sessions':5}]
   elif sql==d.CLIENT:rows=[{'client_id':'synthetic-public-client','redirect_uris_json':'["https://chatgpt.com/connector/oauth/synthetic-callback"]'}]
   elif sql==d.LATEST_HANDOFF:rows=[{'handoff_status':'redeemed' if self.connected else 'consent','handoff_expired':1,'session_expired':1,'grant_recorded':int(self.connected),'canonical_metadata_matches':1}]
   elif sql==d.LATEST_FLOW:rows=[{'flow_used':int(self.connected),'flow_expired':0}]
   elif sql==d.CANONICAL_BRIDGE:rows=[{'customer_id':'synthetic-website-customer','tenant_id':'synthetic-workspace','canonical_customer_id':'synthetic-website-customer','canonical_tenant_id':'synthetic-workspace'}]
   elif sql==d.OAUTH_BRIDGE:rows=[{'customer_id':'synthetic-website-customer','tenant_id':'other-workspace' if self.acceptance_fault=='tenant' else 'synthetic-workspace'}] if self.connected else []
   elif sql==d.LINKED_CREDENTIALS:rows=[{'linked_credentials':int(self.connected),'customers':int(self.connected),'tenants':int(self.connected),'consistent_credentials':int(self.connected),'active_verified_credentials':int(self.connected and self.acceptance_fault!='inactive')}]
   elif sql==d.LINKED_CODES:rows=[{'linked_codes':int(self.connected),'consumed_codes':int(self.connected and self.acceptance_fault!='unused'),'consistent_codes':int(self.connected)}]
   else:raise AssertionError(sql)
   return [{'success':True,'meta':{'changed_db':False,'changes':0,'rows_written':0},'results':rows}]
  name=path.split('/')[3]
  if method=='GET' and path.endswith('/deployments'):return {'deployments':[{'created_on':'2026-12-04T00:00:00Z','versions':[{'version_id':self.live[name],'percentage':100}]}]}
  if method=='GET' and path.endswith('/subdomain'):return {'enabled':False,'previews_enabled':False}
  if method=='GET' and path.endswith('/versions?per_page=2'):return {'items':[self.latest]+([{'id':d.PINS[d.AUTH],'number':21}] if self.latest['id']==NEW else [])}
  if method=='GET' and '/versions/' in path:
   ident=path.rsplit('/',1)[-1]
   if ident==NEW and self.lag>0:self.lag-=1;raise d.Stop('PROVIDER_HTTP_404_CODES_100146')
   return {'id':ident,'resources':{'bindings':[] if self.binding_drift else copy.deepcopy(d.bindings(name)),'script_runtime':{'compatibility_date':'2026-09-05' if name==d.AUTH else '2026-07-01','usage_model':'standard'}}}
  if method=='POST' and path.endswith('/versions'):
   message=email.parser.BytesParser(policy=email.policy.default).parsebytes(('Content-Type: '+content_type+'\r\nMIME-Version: 1.0\r\n\r\n').encode()+body)
   parts={p.get_param('name',header='content-disposition'):p.get_payload(decode=True) for p in message.iter_parts()};self.metadata=json.loads(parts['metadata']);assert parts['main.mjs']==MODULE
   self.latest={'id':NEW,'number':22}
   if self.upload_error:raise d.Stop('PROVIDER_OUTCOME_UNKNOWN')
   return {'id':NEW}
  if method=='POST' and path.endswith('/deployments'):
   ident=body['versions'][0]['version_id'];assert ident in [NEW,d.PINS[d.AUTH]];self.live[d.AUTH]=ident
   if self.promotion_error:self.promotion_error=False;raise d.Stop('PROVIDER_OUTCOME_UNKNOWN')
   return {}
  raise AssertionError((method,path))
 def probe(self,url):
  assert not self.readonly;self.probes.append(url)
  if self.foreign:self.live[d.AUTH]=FOREIGN;return 503,{},b'Unavailable'
  if self.fail_canary:return 503,{},b'Unavailable'
  if url==d.ISSUER+'/health':return 200,{},json.dumps({'issuer':d.ISSUER,'registered_clients':48,'oidc':True}).encode()
  if '/.well-known/' in url:return 200,{},json.dumps({'issuer':d.ISSUER,'jwks_uri':d.ISSUER+'/.well-known/jwks.json','code_challenge_methods_supported':['S256']}).encode()
  if url.endswith('/v1/customer/orders'):return 503,{},b'{"release_qualified":false}'
  if url.startswith(d.ISSUER+'/oauth/authorize?'):
   q=d.urllib.parse.parse_qs(d.urllib.parse.urlsplit(url).query);assert q['ui_locales']==['en-US'] and 'nonce' not in q
   if q.get('account_mode')==['website']:
    if self.locale_stale>0:self.locale_stale-=1;return 400,{},b'Invalid OAuth authorization request.'
    return 200,{},('Sign in and connect <a href="'+d.HOST+'/auth/oauth/authorize?handoff='+'H'*43+'">Continue</a>').encode()
   return 200,{},b'Sign in with your AXIOM website account <input name="musitu_account_key">'
  if url==d.HOST+'/auth/oauth/authorize?handoff='+'H'*43:return 303,{'location':d.HOST+'/auth/start?intent=login&oauth_handoff='+'H'*43},b''
  if url==d.HOST+'/auth/start?intent=login&oauth_handoff='+'H'*43:return 303,{'location':d.IDP+'/oauth/v2/authorize?'+d.urllib.parse.urlencode({'client_id':d.IDP_CLIENT,'redirect_uri':d.HOST+'/auth/callback','prompt':'login','max_age':'300'})},b''
  raise AssertionError(url)

class LocaleRollout(unittest.TestCase):
 def run_it(self,p,apply=True,reviewed=True,module=MODULE):
  with patch.object(d,'SHA256',hashlib.sha256(MODULE).hexdigest()),patch.object(d,'SIZE',len(MODULE)):return d.run(p,module,reviewed=reviewed,apply=apply,pause=lambda _:None)
 def test_missing_review_or_bad_digest_stops_before_provider_access(self):
  for reviewed,module in [(False,MODULE),(True,b'wrong')]:
   p=Provider();r=self.run_it(p,reviewed=reviewed,module=module);self.assertEqual(r['status'],'LOCALE_CORRECTION_HOLD');self.assertEqual(p.history,[])
 def test_readonly_preparation_performs_no_mutations_or_flow_creating_probes(self):
  p=Provider();r=self.run_it(p,apply=False,reviewed=False);self.assertEqual(r['status'],'LOCALE_READONLY_READY',r);self.assertEqual(p.mutations,0);self.assertEqual(p.probes,[]);self.assertTrue(p.readonly)
 def test_success_changes_only_oauth_immutable_version_and_preserves_all_bindings_and_sql(self):
  p=Provider();r=self.run_it(p);self.assertEqual(r['status'],'LOCALE_CORRECTION_DEPLOYED_REAL_CHATGPT_PENDING',r);self.assertEqual(p.mutations,2);self.assertEqual(p.live,{**d.PINS,d.AUTH:NEW})
  mutations=[(m,path) for m,path,b in p.history if not d.read_operation(m,path,b)];self.assertEqual(mutations,[('POST',d.PREFIX+d.AUTH+'/versions'),('POST',d.PREFIX+d.AUTH+'/deployments')]);self.assertEqual(p.metadata['bindings'],d.bindings(d.AUTH));self.assertEqual(p.metadata['compatibility_date'],'2026-09-05');self.assertNotIn('secrets',json.dumps(p.metadata))
 def test_active_binding_and_upload_drift_stop_without_mutations(self):
  for kind in ['version','binding','upload']:
   p=Provider()
   if kind=='version':p.live[d.PUBLIC]=FOREIGN
   elif kind=='binding':p.binding_drift=True
   else:p.latest={'id':FOREIGN,'number':22}
   r=self.run_it(p);self.assertEqual(r['status'],'LOCALE_CORRECTION_HOLD');self.assertEqual(p.mutations,0)
 def test_missing_backup_bookmark_denies_upload(self):
  p=Provider();p.no_recovery=True;r=self.run_it(p);self.assertEqual(r['reason_code'],'RECOVERY_BOOKMARK_UNAVAILABLE');self.assertEqual(p.mutations,0)
 def test_just_uploaded_version_get_retries_without_upload_or_promotion_replay(self):
  p=Provider();p.lag=2;r=self.run_it(p);self.assertEqual(r['status'],'LOCALE_CORRECTION_DEPLOYED_REAL_CHATGPT_PENDING',r);self.assertEqual(p.mutations,2);self.assertEqual(sum(m=='POST' and path.endswith('/versions') for m,path,_ in p.history),1)
 def test_canary_failure_rolls_back_only_known_oauth_version(self):
  p=Provider();p.fail_canary=True;r=self.run_it(p);self.assertEqual(r['status'],'LOCALE_CORRECTION_HOLD');self.assertTrue(r['rollback_verified']);self.assertEqual(p.live,d.PINS);self.assertEqual(p.mutations,3)
 def test_concurrent_third_party_live_version_is_preserved(self):
  p=Provider();p.foreign=True;r=self.run_it(p);self.assertEqual(r['status'],'LOCALE_STATE_REQUIRES_READBACK');self.assertFalse(r['rollback_verified']);self.assertEqual(p.live[d.AUTH],FOREIGN);self.assertEqual(p.mutations,2)
 def test_ambiguous_upload_is_not_retried_or_promoted(self):
  p=Provider();p.upload_error=True;r=self.run_it(p);self.assertEqual(r['reason_code'],'PROVIDER_OUTCOME_UNKNOWN');self.assertFalse(r['promotion_attempted']);self.assertEqual(p.mutations,1);self.assertEqual(p.live,d.PINS)
 def test_ambiguous_promotion_is_read_back_and_rolled_back_without_upload_retry(self):
  p=Provider();p.promotion_error=True;r=self.run_it(p);self.assertTrue(r['rollback_verified']);self.assertEqual(p.live,d.PINS);self.assertEqual(p.mutations,3)
 def test_production_api_denies_sql_dml_secrets_other_workers_and_unapproved_promotions(self):
  p=d.API('synthetic-provider-token',readonly=False)
  for method,path,body in [('POST','/d1/database/'+d.ACCOUNTS+'/query',{'sql':'DELETE FROM customers','params':[]}),('GET',d.PREFIX+d.PRIVATE+'/secrets',None),('POST',d.PREFIX+d.PUBLIC+'/versions',b'code'),('PUT',d.PREFIX+d.AUTH,b'code'),('POST','/d1/database/'+d.STAGE+'/time_travel/restore',{}),('POST',d.PREFIX+d.AUTH+'/deployments',{'strategy':'percentage','versions':[{'version_id':FOREIGN,'percentage':100}]}),('PUT','/workers/domains',{})]:
   with self.assertRaisesRegex(d.Stop,'LOCALE_PROVIDER_OPERATION_DENIED'):p.call(method,path,body)
  self.assertEqual(p.mutations,0)
 def test_readonly_api_denies_admitted_upload_and_rollback_before_network(self):
  p=d.API('synthetic-provider-token')
  for method,path,body in [('POST',d.PREFIX+d.AUTH+'/versions',b'code'),('POST',d.PREFIX+d.AUTH+'/deployments',{'strategy':'percentage','versions':[{'version_id':d.PINS[d.AUTH],'percentage':100}]})]:
   with self.assertRaisesRegex(d.Stop,'LOCALE_READONLY_MUTATION_DENIED'):p.call(method,path,body)
  with self.assertRaisesRegex(d.Stop,'LOCALE_READONLY_FLOW_DENIED'):p.probe(d.ISSUER+'/oauth/authorize')
  self.assertEqual(p.mutations,0)
 def reused_provider(self):
  p=Provider();p.reuse_only=True;p.latest={'id':NEW,'number':22};return p
 def run_reuse(self,p,apply=True,reviewed=True):
  with patch.object(d,'SHA256',hashlib.sha256(MODULE).hexdigest()),patch.object(d,'SIZE',len(MODULE)),patch.object(d,'RECONCILED_UPLOAD',NEW):return d.run(p,MODULE,apply=apply,reviewed=reviewed,reuse=True,pause=lambda _:None)
 def test_fixed_uploaded_version_can_be_reconciled_readonly_without_a_flow_or_mutation(self):
  p=self.reused_provider();r=self.run_reuse(p,apply=False,reviewed=False);self.assertEqual(r['status'],'LOCALE_UPLOAD_RECONCILED',r);self.assertEqual(p.mutations,0);self.assertEqual(p.probes,[]);self.assertFalse(r['upload_attempted'])
 def test_reused_version_is_promoted_only_after_exact_reconciliation_without_another_upload(self):
  p=self.reused_provider();r=self.run_reuse(p);self.assertEqual(r['status'],'LOCALE_CORRECTION_DEPLOYED_REAL_CHATGPT_PENDING',r);self.assertEqual(p.mutations,1);self.assertFalse(r['upload_attempted']);self.assertTrue(r['reused_existing_upload']);self.assertFalse(any(m=='POST' and path.endswith('/versions') for m,path,_ in p.history))
 def test_reuse_refuses_review_or_latest_version_drift_before_mutation(self):
  for kind in ['review','version']:
   p=self.reused_provider()
   if kind=='version':p.latest={'id':FOREIGN,'number':23}
   r=self.run_reuse(p,reviewed=kind!='review');self.assertEqual(r['status'],'LOCALE_CORRECTION_HOLD');self.assertEqual(p.mutations,0)
 def test_bounded_canary_tolerates_old_edge_response_then_requires_actual_success(self):
  p=self.reused_provider();p.locale_stale=2;r=self.run_reuse(p);self.assertEqual(r['status'],'LOCALE_CORRECTION_DEPLOYED_REAL_CHATGPT_PENDING',r);self.assertEqual(p.mutations,1);seen=r['locale_canary_observations'];self.assertEqual([x['http_status'] for x in seen],[400,400,200]);self.assertTrue(seen[-1]['expected_handoff_page'])
 def test_persistent_locale_refusal_stops_after_eight_reads_and_rolls_back(self):
  p=self.reused_provider();p.locale_stale=100;r=self.run_reuse(p);self.assertEqual(r['reason_code'],'CHATGPT_LOCALE_CANARY_FAILED');self.assertTrue(r['rollback_verified']);self.assertEqual(p.live,d.PINS);self.assertEqual(p.mutations,2);self.assertEqual(len(r['locale_canary_observations']),8);self.assertNotIn('synthetic-public-client',json.dumps(r))
 def test_reuse_only_api_rejects_another_upload_even_after_mutations_admitted(self):
  p=d.API('synthetic-provider-token',readonly=False,reuse_only=True)
  with self.assertRaisesRegex(d.Stop,'LOCALE_PROVIDER_OPERATION_DENIED'):p.call('POST',d.PREFIX+d.AUTH+'/versions',b'code')
  self.assertEqual(p.mutations,0)
 def test_consent_diagnostic_returns_only_state_timing_and_booleans_without_writes(self):
  p=Provider();p.live[d.AUTH]=NEW
  with patch.object(d,'RECONCILED_UPLOAD',NEW):r=d.inspect_consent(p)
  self.assertEqual(r['status'],'CONSENT_READONLY_OBSERVED',r);self.assertEqual(p.mutations,0);self.assertEqual(p.probes,[]);self.assertEqual(r['latest_handoff'][0]['grant_recorded'],0);self.assertNotIn('synthetic-public-client',json.dumps(r))
 def test_consent_diagnostic_rejects_mutation_capability_and_active_version_drift(self):
  p=Provider();p.readonly=False
  with self.assertRaisesRegex(d.Stop,'READONLY_DIAGNOSTIC_REQUIRED'):d.inspect_consent(p)
  p=Provider();p.live[d.AUTH]=FOREIGN
  with patch.object(d,'RECONCILED_UPLOAD',NEW):r=d.inspect_consent(p)
  self.assertEqual(r['status'],'CONSENT_READONLY_HOLD');self.assertEqual(p.mutations,0)
 def test_connection_acceptance_requires_matching_website_oauth_workspace_and_consumed_grant(self):
  p=Provider();p.live[d.AUTH]=NEW;p.connected=True
  with patch.object(d,'RECONCILED_UPLOAD',NEW):r=d.inspect_consent(p)
  self.assertEqual(r['status'],'WEBSITE_CHATGPT_CONNECTION_ACCEPTED_READONLY',r);self.assertTrue(r['connection_acceptance']['accepted']);self.assertEqual(p.mutations,0);self.assertEqual(p.probes,[])
  self.assertNotIn('synthetic-website-customer',json.dumps(r));self.assertNotIn('synthetic-workspace',json.dumps(r))
 def test_connection_acceptance_denies_cross_tenant_inactive_or_unconsumed_records(self):
  for fault in ['tenant','inactive','unused']:
   p=Provider();p.live[d.AUTH]=NEW;p.connected=True;p.acceptance_fault=fault
   with patch.object(d,'RECONCILED_UPLOAD',NEW):r=d.inspect_consent(p)
   self.assertEqual(r['status'],'CONSENT_READONLY_OBSERVED',r);self.assertFalse(r['connection_acceptance']['accepted']);self.assertEqual(p.mutations,0)
if __name__=='__main__':unittest.main()
