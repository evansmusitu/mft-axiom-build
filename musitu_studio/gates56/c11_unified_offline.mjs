/** Offline convergence candidate: retain C11's trusted-reader entry point and
 * transactional receipt settlement, never run the old writer against new SQL.
 * No hosted adapters, migration, dispatch, credential access or provider calls.
 * readFinalUsageV2 must yield the exact independently authenticated canonical
 * transactional receipt. Old receipts lack payload/evidence digests; fail closed.
 */
import {ReconciledQueueController} from './reconciled_queue.mjs';
import {QueueGateClosed} from './durable_queue_controller.mjs';
const ID=/^[A-Za-z0-9_-]{1,128}$/;
export class UnifiedC11OfflineController extends ReconciledQueueController {
 constructor(storage,options={}) {super(storage,options);this.readFinalUsageV2=options.readFinalUsageV2;}
 reconcileFinalUsage({proof,tenant,jid,receiptId}={}) {
  this._selector(tenant,jid);this._maintenance(proof);
  if(typeof receiptId!=='string'||!ID.test(receiptId)||typeof this.readFinalUsageV2!=='function')throw new QueueGateClosed('FINAL_USAGE_READER_UNAVAILABLE');
  let r;
  try{r=this.readFinalUsageV2({receiptId,jid,tenant,workspace:this.expectedWorkspace});}catch{throw new QueueGateClosed('FINAL_USAGE_RECEIPT_UNAVAILABLE');}
  if(!r||r.receiptId!==receiptId||r.jobId!==jid||r.tenant!==tenant||!['FAILED','CANCELED'].includes(r.terminalState))throw new QueueGateClosed('FINAL_USAGE_CANONICAL_RECEIPT_REQUIRED');
  // All writes, replay, proof binding and private artifact guards are owned by
  // the transactional branch. No legacy write path or nested transaction.
  return super.reconcile({proof,receipt:r});
 }
}
