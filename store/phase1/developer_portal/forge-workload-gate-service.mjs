// Composed private service; no default credentials, hosted route or production activation.
import {createForgeWorkloadGate} from './forge-workload-gate.mjs';
import {createForgeAccessAuthority} from './forge-workload-gate-access.mjs';
import {createPostgresForgeClaim,createPostgresForgeSessions} from './forge-workload-gate-postgres.mjs';
import {createForgeAdmissionHttp,createPostgresForgeAdmissions} from './forge-workload-gate-admission.mjs';
export function createForgeService({workload,access,query}={}){
 if(!workload||!access||typeof query!=='function')throw Error('invalid_forge_service_configuration');
 const claim=createPostgresForgeClaim({query});
 const sessions=createPostgresForgeSessions({query});
 const verifyWorkload=createForgeWorkloadGate({...workload,claim});
 const authority=createForgeAccessAuthority({...access,verifyWorkload,issue:sessions.issue,active:sessions.active});
 return createForgeAdmissionHttp({authority,admissions:createPostgresForgeAdmissions({query})});
}
