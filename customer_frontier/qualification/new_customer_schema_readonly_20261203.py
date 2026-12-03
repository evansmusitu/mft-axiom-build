"""New-account write prerequisites: fixed schema metadata only, zero mutations."""
import json
import os
from pathlib import Path
import existing_customer_ownership_prerequisites_readonly_20261203 as p
def main():
 p.need(os.environ.get('GITHUB_REPOSITORY')=='evansmusitu/mft-axiom-build' and os.environ.get('GITHUB_REF')=='refs/heads/ops/axiom-customer-login-readback-20261129','CONTEXT_DENIED')
 api=p.API(os.environ.get('CLOUDFLARE_API_TOKEN',''))
 base=p.inspect(api)
 p.need(base.get('status')=='EXISTING_CUSTOMER_PROOF_PREREQUISITES_OBSERVED','CURRENT_ACCOUNT_AUTHORITY_NOT_MATCHED')
 rows=p.rows(api.call('POST','/d1/database/'+p.EXPECTED_CUSTOMER_DB+'/query',{'sql':p.SCHEMA_SQL,'params':[]}))
 p.need(all(set(x)=={'type','name','tbl_name','sql'} for x in rows),'SCHEMA_METADATA_INVALID')
 report={'schema':'musitu.axiom.new-customer-schema-readonly.v1','source_commit':os.environ.get('GITHUB_SHA'),
  'status':'SCHEMA_OBSERVED_NOT_PROVISIONED','customer_database_matched':True,'account_counts':base['counts'],
  'schema_metadata':rows,'sql_writes':0,'provider_mutations':0,'customer_row_values_read':False,
  'customer_created':False,'release_status':'NOT_RELEASE'}
 Path('axiom-new-customer-schema-readonly-20261203.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps(report,sort_keys=True))
if __name__=='__main__':
 try:main()
 except p.Hold as e:print('NEW_CUSTOMER_SCHEMA_HOLD='+str(e));raise SystemExit(2)
