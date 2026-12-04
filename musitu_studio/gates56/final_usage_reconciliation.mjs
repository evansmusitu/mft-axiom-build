/** C11 source-only failure/cancellation reconciliation. No provider adapter,
 * network call, success/artifact settlement, dispatch, arming or live migration.
 * readFinalUsage must be a trusted synchronous backend snapshot reader, never
 * caller data. Its internal receipt schema is not a Modal API schema. */
import { AllInCoverageQueueController } from './all_in_coverage_queue.mjs';
import { QueueGateClosed, QueueConflict } from './durable_queue_controller.mjs';
const ID=/^[A-Za-z0-9_-]{1,128}$/;
const validId=x=>typeof x==='string'&&ID.test(x);
export class FinalUsageQueueController extends AllInCoverageQueueController {
  constructor(storage,options={}) {
    super(storage,options);
    this.readFinalUsage=options.readFinalUsage;
  }
  reconcileFinalUsage({proof,tenant,jid,receiptId}={}) {
    this._selector(tenant,jid);
    this._maintenance(proof);
    if(!validId(receiptId))throw new QueueGateClosed('FINAL_USAGE_RECEIPT_INVALID');
    return this.storage.transactionSync(()=>{
      const row=this._job(tenant,jid);
      const existing=this._row("SELECT job_id,detail FROM g56_do_events WHERE event='FINAL_USAGE_RECONCILED' AND job_id=?",jid);
      if(existing){
        if(existing.detail!==receiptId)throw new QueueConflict('FINAL_USAGE_RECEIPT_CONFLICT');
        if(!['FAILED','CANCELED'].includes(row.state))throw new QueueConflict('FINAL_USAGE_STATE_CONFLICT');
        return this._safe(row);
      }
      if(!['RUNNING','CANCEL_REQUESTED','NEEDS_REVIEW'].includes(row.state)||row.attempts!==1||!validId(row.current_fence))
        throw new QueueGateClosed('FINAL_USAGE_ATTEMPT_UNVERIFIED');
      if(this._row("SELECT job_id FROM g56_do_events WHERE event='FINAL_USAGE_RECONCILED' AND detail=?",receiptId))
        throw new QueueConflict('FINAL_USAGE_RECEIPT_CONFLICT');
      const attempt=this._row('SELECT * FROM g56_do_attempts WHERE job_id=? AND attempt_no=1',jid);
      if(!attempt||attempt.fence!==row.current_fence||typeof this.readFinalUsage!=='function'||!validId(this.expectedWorkspace))
        throw new QueueGateClosed('FINAL_USAGE_ATTEMPT_UNVERIFIED');
      let r;
      try{r=this.readFinalUsage({receiptId,jid,tenant,workspace:this.expectedWorkspace});}
      catch{throw new QueueGateClosed('FINAL_USAGE_RECEIPT_UNAVAILABLE');}
      const at=this._time();
      if(!r||r.receiptId!==receiptId||r.provider!=='MODAL'||r.workspace!==this.expectedWorkspace||
        r.jobId!==jid||r.tenant!==tenant||r.project!==row.project||r.fence!==row.current_fence||r.attempt!==1||
        r.device!==row.device||r.gpuType!==row.gpu_type||!validId(r.providerCallId)||
        (row.provider_call_id!==null&&row.provider_call_id!==r.providerCallId)||
        (attempt.provider_call_id!==null&&attempt.provider_call_id!==r.providerCallId)||
        !['FAILED','CANCELED'].includes(r.terminal)||r.providerStopped!==true||r.usageFinal!==true||
        r.storageFinal!==true||r.noOutstandingLiability!==true||r.payableCents!==0||
        !Number.isSafeInteger(r.chargedCents)||r.chargedCents<0||r.chargedCents>row.reserved_cents||
        !Number.isSafeInteger(r.creditCharge)||r.creditCharge<0||r.creditCharge>row.credit_hold||
        !Number.isSafeInteger(r.observedUnix)||r.observedUnix<attempt.started||r.observedUnix>at||at-r.observedUnix>60)
        throw new QueueGateClosed('FINAL_USAGE_RECEIPT_UNVERIFIED');
      if(this._row('SELECT id FROM g56_do_jobs WHERE provider_call_id=? AND id<>?',r.providerCallId,jid)||
        this._row('SELECT job_id FROM g56_do_attempts WHERE provider_call_id=? AND job_id<>?',r.providerCallId,jid))
        throw new QueueConflict('FINAL_USAGE_PROVIDER_CALL_CONFLICT');
      this._run("UPDATE g56_do_attempts SET provider_call_id=?,state='STOPPED_VERIFIED',finished=? WHERE job_id=? AND attempt_no=1",r.providerCallId,at,jid);
      this._run(`UPDATE g56_do_jobs SET state=?,provider_call_id=?,charged_cents=?,credit_charge=?,lease_until=NULL,
        outcome_code='FINAL_USAGE_VERIFIED',updated=? WHERE id=? AND tenant=?`,r.terminal,r.providerCallId,r.chargedCents,r.creditCharge,at,jid,tenant);
      this._run("INSERT INTO g56_do_events(job_id,at,event,detail) VALUES(?,?,'FINAL_USAGE_RECONCILED',?)",jid,at,receiptId);
      return this._safe(this._job(tenant,jid));
    });
  }
}
