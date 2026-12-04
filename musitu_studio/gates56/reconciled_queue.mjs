/** C11 source-only: exactly-once local settlement of an independently verified
 * final provider receipt. No provider calls, payment API, artifact upload,
 * arming, hosted routing or real evidence verifier is supplied. In particular
 * a claimed job with no provable external call cannot be settled here.
 */
import {AllInCoverageQueueController} from './all_in_coverage_queue.mjs';
import {QueueGateClosed,QueueConflict} from './durable_queue_controller.mjs';
const NAME=/^[A-Za-z0-9_-]{1,128}$/;
const HASH=/^[a-f0-9]{64}$/;
const CALL=/^[A-Za-z0-9_-]{1,256}$/;
const valid=(s,re)=>typeof s==='string'&&re.test(s);
const uint=n=>Number.isSafeInteger(n)&&n>=0;
const states=new Set(['COMPLETED','FAILED','CANCELED']);
const pending=new Set(['RUNNING','CANCEL_REQUESTED','NEEDS_REVIEW']);
const files=['preview.png','scene.blend','scene.glb'];
const receiptKeys=['receiptId','provider','workspace','tenant','project','jobId','fence','attempt','payloadSha256','device','gpuType','providerCallId','terminalState','finalUsage','providerTerminated','allLiabilitiesSettled','payableCents','coveredCostCents','creditCharge','checkedUnix','evidenceSha256','artifacts'];
function exactKeys(o,keys){return o!==null&&typeof o==='object'&&!Array.isArray(o)&&Object.keys(o).length===keys.length&&keys.every(k=>Object.hasOwn(o,k));}
function receiptSnapshot(r){
 if(!exactKeys(r,receiptKeys))throw new QueueGateClosed('FINAL_RECEIPT_SHAPE_INVALID');
 const v=Object.fromEntries(receiptKeys.map(k=>[k,r[k]]));
 if(![v.receiptId,v.workspace,v.tenant,v.project,v.jobId,v.fence].every(x=>valid(x,NAME))||!valid(v.providerCallId,CALL)||!valid(v.payloadSha256,HASH)||!valid(v.evidenceSha256,HASH)||v.provider!=='MODAL'||v.attempt!==1||!states.has(v.terminalState)||!((v.device==='CPU'&&v.gpuType===null)||(v.device==='GPU'&&v.gpuType==='T4'))||v.finalUsage!==true||v.providerTerminated!==true||v.allLiabilitiesSettled!==true||v.payableCents!==0||!uint(v.coveredCostCents)||!uint(v.creditCharge)||!uint(v.checkedUnix))throw new QueueGateClosed('FINAL_RECEIPT_FIELDS_INVALID');
 if(!Array.isArray(v.artifacts)||v.artifacts.length!==(v.terminalState==='COMPLETED'?3:0))throw new QueueGateClosed('FINAL_ARTIFACT_SET_INVALID');
 v.artifacts=v.artifacts.map(a=>{
  if(!exactKeys(a,['filename','sha256','bytes','privateKey'])||!files.includes(a.filename)||!valid(a.sha256,HASH)||!uint(a.bytes)||a.bytes<1024||a.bytes>67108864||a.privateKey!==`private/${v.tenant}/${v.project}/${v.jobId}/${a.filename}`)throw new QueueGateClosed('FINAL_ARTIFACT_BINDING_INVALID');
  return Object.freeze({filename:a.filename,sha256:a.sha256,bytes:a.bytes,privateKey:a.privateKey});
 }).sort((a,b)=>a.filename.localeCompare(b.filename));
 if(v.artifacts.length&&new Set(v.artifacts.map(a=>a.filename)).size!==3)throw new QueueGateClosed('FINAL_ARTIFACT_SET_INVALID');
 Object.freeze(v.artifacts);return Object.freeze(v);
}
export class ReconciledQueueController extends AllInCoverageQueueController {
 constructor(storage,options={}){super(storage,options);this.verifyFinalReceipt=options.verifyFinalReceipt;this.verifyPrivateArtifacts=options.verifyPrivateArtifacts;}
 reconcile({proof,receipt}={}){
  this._maintenance(proof);
  const r=receiptSnapshot(receipt), canonical=JSON.stringify(r), at=this._time();
  if(r.workspace!==this.expectedWorkspace)throw new QueueGateClosed('FINAL_RECEIPT_WORKSPACE_MISMATCH');
  return this.storage.transactionSync(()=>{
   const row=this._job(r.tenant,r.jobId);
   const prior=this._row('SELECT * FROM g56_do_settlements WHERE job_id=? OR receipt_id=? OR provider_call_id=?',r.jobId,r.receiptId,r.providerCallId);
   if(prior){if(prior.job_id!==r.jobId||prior.receipt_json!==canonical)throw new QueueConflict('FINAL_SETTLEMENT_IDENTITY_CONFLICT');return this._safe(row);}
   if(!pending.has(row.state)||row.project!==r.project||row.payload_sha256!==r.payloadSha256||row.device!==r.device||row.gpu_type!==r.gpuType||row.attempts!==1||row.current_fence!==r.fence||(row.provider_call_id!==null&&row.provider_call_id!==r.providerCallId)||r.coveredCostCents>row.reserved_cents||r.creditCharge>row.credit_hold||r.checkedUnix>at||at-r.checkedUnix>60)throw new QueueGateClosed('FINAL_RECEIPT_JOB_BINDING_INVALID');
   const attempt=this._row('SELECT * FROM g56_do_attempts WHERE job_id=? AND attempt_no=1',r.jobId);
   if(!attempt||attempt.fence!==r.fence||attempt.started>r.checkedUnix||(attempt.provider_call_id!==null&&attempt.provider_call_id!==r.providerCallId))throw new QueueGateClosed('FINAL_RECEIPT_ATTEMPT_BINDING_INVALID');
   if(this._row('SELECT id FROM g56_do_jobs WHERE provider_call_id=? AND id<>?',r.providerCallId,r.jobId)||this._row('SELECT job_id FROM g56_do_attempts WHERE provider_call_id=? AND job_id<>?',r.providerCallId,r.jobId))throw new QueueConflict('FINAL_SETTLEMENT_CALL_CONFLICT');
   // These synchronous trusted adapters must validate previously obtained
   // independently authenticated provider and storage evidence, not caller flags.
   if(typeof this.verifyFinalReceipt!=='function'||this.verifyFinalReceipt(r)!==true)throw new QueueGateClosed('FINAL_RECEIPT_NOT_VERIFIED');
   if(r.artifacts.length&&(typeof this.verifyPrivateArtifacts!=='function'||this.verifyPrivateArtifacts(r)!==true))throw new QueueGateClosed('FINAL_ARTIFACT_NOT_VERIFIED');
   for(const a of r.artifacts)this._run('INSERT INTO g56_do_artifacts(job_id,filename,sha256,bytes,private_key) VALUES(?,?,?,?,?)',r.jobId,a.filename,a.sha256,a.bytes,a.privateKey);
   this._run('INSERT INTO g56_do_settlements(job_id,receipt_id,provider_call_id,receipt_json,reconciled_at) VALUES(?,?,?,?,?)',r.jobId,r.receiptId,r.providerCallId,canonical,at);
   this._run("UPDATE g56_do_attempts SET state='STOPPED_VERIFIED',provider_call_id=?,finished=? WHERE job_id=? AND attempt_no=1",r.providerCallId,at,r.jobId);
   this._run('UPDATE g56_do_jobs SET state=?,charged_cents=?,credit_charge=?,provider_call_id=?,lease_until=NULL,progress=?,outcome_code=?,updated=? WHERE id=?',r.terminalState,r.coveredCostCents,r.creditCharge,r.providerCallId,r.terminalState==='COMPLETED'?100:row.progress,'FINAL_PROVIDER_RECEIPT',at,r.jobId);
   this._event(r.jobId,'FINAL_RECEIPT_RECONCILED',at);
   return this._safe(this._job(r.tenant,r.jobId));
  });
 }
}
