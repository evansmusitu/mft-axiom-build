// Hosted metadata candidate startup gate. No connection strings or signing keys are provisioned here.
import {createGitHubForgeService} from './forge-workload-gate-service.mjs';
const EXPECTED_MEMBERSHIPS=['store_forge_metadata_runtime'];
const EXPECTED_FUNCTIONS=['access_session_active','consume_workload_claim','issue_access_session','read_admission','submit_admission'];
const PRIVATE_FUNCTIONS=['access_session_active','consume_workload_claim','issue_access_session','read_private_delivery','submit_private_delivery'];
const preflightSql=`
SELECT current_user::text AS login, session_user::text AS session_login, current_database()::text AS database_name,
 r.rolcanlogin AND r.rolinherit AND NOT(r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls) AS restricted_role,
 NOT has_database_privilege(current_user,current_database(),'CREATE') AND
 current_user<>pg_get_userbyid((SELECT datdba FROM pg_database WHERE datname=current_database())) AS restricted_database,
 ARRAY(SELECT u.rolname::text FROM pg_roles u WHERE u.oid<>r.oid AND pg_has_role(r.oid,u.oid,'MEMBER') ORDER BY u.rolname) AS memberships,
 has_schema_privilege(current_user,'store_forge_private','USAGE') AND NOT has_schema_privilege(current_user,'store_forge_private','CREATE') AS restricted_schema,
 NOT EXISTS(SELECT 1 FROM pg_namespace n WHERE n.nspname NOT IN ('pg_catalog','information_schema')
 AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp_%' AND has_schema_privilege(current_user,n.oid,'CREATE')) AS no_schema_create,
 NOT EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp_%'
 AND c.relkind IN ('r','p','v','m','f') AND
 (has_table_privilege(current_user,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') OR
  has_any_column_privilege(current_user,c.oid,'SELECT,INSERT,UPDATE,REFERENCES'))) AS no_table_access,
 ARRAY(SELECT p.proname::text FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
 WHERE n.nspname='store_forge_private' AND has_function_privilege(current_user,p.oid,'EXECUTE') ORDER BY p.proname) AS allowed_functions,
 NOT EXISTS(SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
 WHERE n.nspname NOT IN ('pg_catalog','information_schema','store_forge_private') AND n.nspname NOT LIKE 'pg_temp_%'
 AND has_function_privilege(current_user,p.oid,'EXECUTE')) AS no_unrelated_functions
FROM pg_roles r WHERE r.rolname=current_user`;
const eq=(a,b)=>Array.isArray(a)&&a.length===b.length&&a.every((v,i)=>v===b[i]);
export async function createForgeMetadataHandler({enabled,databaseName,databaseLogin,workload,access,query,privateDeliveryOnly=false}={}){
 try{
  if(enabled!==true||typeof privateDeliveryOnly!=='boolean'||typeof databaseName!=='string'||!/^[a-z0-9_]{1,63}$/.test(databaseName)||
    typeof databaseLogin!=='string'||!/^store_forge_[a-z0-9_]{1,40}$/.test(databaseLogin)||typeof query!=='function')throw Error('denied');
  const out=await query(preflightSql,[]);
  const r=out?.rows?.[0];
  if(!Array.isArray(out?.rows)||out.rows.length!==1||r?.login!==databaseLogin||r.session_login!==databaseLogin||r.database_name!==databaseName||
    !['restricted_role','restricted_database','restricted_schema','no_schema_create','no_table_access','no_unrelated_functions'].every(k=>r[k]===true)||
    !eq(r.memberships,EXPECTED_MEMBERSHIPS)||!eq(r.allowed_functions,privateDeliveryOnly?PRIVATE_FUNCTIONS:EXPECTED_FUNCTIONS))throw Error('denied');
  return createGitHubForgeService({workload,access,query,privateDeliveryOnly});
 }catch{throw Error('metadata_runtime_denied');}
}
