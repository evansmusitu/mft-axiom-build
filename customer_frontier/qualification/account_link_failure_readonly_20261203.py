"""Diagnose an observed refusal with aggregate/schema/version metadata only.

No credential capture, reuse, per-key lookup, customer ID return or SQL mutation.
"""
import json
import os
from pathlib import Path
import existing_customer_ownership_prerequisites_readonly_20261203 as source
import deploy_existing_customer_link_stage_20261203 as deployed

def main():
 source.need(os.environ.get('GITHUB_REPOSITORY')=='evansmusitu/mft-axiom-build' and os.environ.get('GITHUB_REF')=='refs/heads/ops/axiom-customer-login-readback-20261129','EXECUTION_CONTEXT_NOT_ADMITTED')
 token=os.environ.get('CLOUDFLARE_API_TOKEN','');api=source.API(token)
 result=source.rows(api.call('POST','/d1/database/'+source.EXPECTED_CUSTOMER_DB+'/query',{'sql':source.UUID_COUNTS_SQL,'params':[]}))
 source.need(len(result)==1 and set(result[0])=={'eligible_accounts','canonical_uuid_eligible_accounts'} and all(type(x) is int and x>=0 for x in result[0].values()),'AGGREGATE_INVALID')
 source.need(result[0]['canonical_uuid_eligible_accounts']<=result[0]['eligible_accounts'],'AGGREGATE_INCONSISTENT')
 clock=source.rows(api.call('POST','/d1/database/'+source.STAGING_DB+'/query',{'sql':source.CLOCK_SQL,'params':[]}))
 source.need(len(clock)==1 and set(clock[0])=={'d1_clock_ms','portable_clock_ms'},'CLOCK_METADATA_INVALID')
 provider=deployed.API(token);versions={}
 for name in [deployed.PROOF,deployed.LINK,deployed.PUBLIC]:
  ident=deployed.latest_version(provider.call('GET','/workers/scripts/'+name+'/deployments'))
  value=provider.call('GET','/workers/scripts/'+name+'/versions/'+ident)
  resources=value.get('resources',{})
  versions[name]={'active_version':ident,'version_bindings_match':deployed.settings_match(name,resources)}
  if name==deployed.PROOF:
   handlers=resources.get('script',{}).get('named_handlers')
   versions[name]['proof_entrypoint_has_fetch']=any(isinstance(x,dict) and x.get('name')=='ExistingCustomerOwnershipService' and 'fetch' in (x.get('handlers') or []) for x in handlers) if isinstance(handlers,list) else None
 report={'schema':'musitu.axiom.account-link-refusal-readonly.v1','status':'AGGREGATE_AND_ACTIVE_VERSION_OBSERVED',
  'id_format_counts':result[0],'staging_database_clock':clock[0],'versions':versions,'canonical_counts':json.loads(Path('axiom-stage-canonical-aggregate-readonly.json').read_text()),
  'submitted_key_or_hash_read':False,'credential_replayed':False,'sql_writes':0,'provider_mutations':0,'customer_identifiers_returned':False,
  'customer_ownership_accepted':False,'release_status':'NOT_RELEASE'}
 Path('axiom-account-link-refusal-readonly-20261203.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps(report,sort_keys=True));return 0

if __name__=='__main__':
 try:raise SystemExit(main())
 except (source.Hold,deployed.Stop) as e:print('ACCOUNT_LINK_REFUSAL_READBACK_HOLD='+str(e));raise SystemExit(2)
