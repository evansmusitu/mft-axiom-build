// Composed private service; no default credentials, hosted route or production activation.
import {createForgeWorkloadGate} from './forge-workload-gate.mjs';
import {createGitHubForgeWorkloadGate} from './forge-workload-gate-jwks.mjs';
import {createForgeAccessAuthority} from './forge-workload-gate-access.mjs';
import {createPostgresForgeClaim,createPostgresForgeSessions} from './forge-workload-gate-postgres.mjs';
import {createForgeAdmissionHttp,createPostgresForgeAdmissions} from './forge-workload-gate-admission.mjs';
import {createForgeArtifactHttp,createPostgresForgeArtifacts} from './forge-workload-gate-artifact.mjs';
import {createForgeReviewRequestHttp,createPostgresForgeReviewRequests} from './forge-workload-gate-review.mjs';
function compose({workload,access,query,artifactStorage,privateDeliveryOnly=false}={},buildVerify){
 if(!workload||!access||typeof query!=='function')throw Error('invalid_forge_service_configuration');
 const claim=createPostgresForgeClaim({query});
 const sessions=createPostgresForgeSessions({query});
 const verifyWorkload=buildVerify({...workload,claim,ownerControlled:privateDeliveryOnly===true});
 const authority=createForgeAccessAuthority({...access,verifyWorkload,issue:sessions.issue,active:sessions.active});
 const admissions=createPostgresForgeAdmissions({query,privateDeliveryOnly});
 const base=createForgeAdmissionHttp({authority,admissions,privateDeliveryOnly});
 if(artifactStorage===undefined)return base;
 if(privateDeliveryOnly)throw Error('private_delivery_artifact_not_authorized');
 const artifact=createForgeArtifactHttp({base,authority,admissions,repository:createPostgresForgeArtifacts({query}),storage:artifactStorage});
 return createForgeReviewRequestHttp({base:artifact,authority,repository:createPostgresForgeReviewRequests({query})});
}
// Explicit pinned-key qualification only. The hosted candidate uses the GitHub issuer source below.
export function createForgeService(config){return compose(config,createForgeWorkloadGate);}
export function createGitHubForgeService(config){
 if(!config?.workload||typeof config.workload.environmentNodeId!=='string'||!/^[A-Za-z0-9_+/=-]{8,200}$/.test(config.workload.environmentNodeId)||config.workload.subject!=='repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store'||Object.hasOwn(config.workload,'publicKeys')||config.artifactStorage!==undefined)throw Error('invalid_forge_service_configuration');
 return compose({...config,access:{...config.access,metadataOnly:true}},createGitHubForgeWorkloadGate);
}
