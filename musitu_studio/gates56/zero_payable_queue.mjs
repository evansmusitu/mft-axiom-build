/** C09 source-only queue guard. Never use a generic billing balance as proof.
 * Existing monthlyCapCents/remainingCents must denote provider-hard-enforced
 * covered compute exposure ONLY, not payable spending. The additional zero
 * payable limit and credit coverage must be independently attested by a
 * trusted readback adapter. No such adapter or hosted binding is supplied.
 * Inherits all C07 queue controls; no dispatch, reset, arm or fallback added.
 */
import { G56DurableQueueController, QueueGateClosed } from './durable_queue_controller.mjs';

export class ZeroPayableQueueController extends G56DurableQueueController {
  _providerBudget(at) {
    const cap=super._providerBudget(at);
    if (cap.payableCapCents !== 0 || cap.payableHardEnforced !== true ||
        cap.coveredComputeOnly !== true || cap.coveredComputeHardEnforced !== true ||
        !Number.isSafeInteger(cap.coverageExpiresUnix) || cap.coverageExpiresUnix <= at)
      throw new QueueGateClosed('MODAL_ZERO_PAYABLE_COVERAGE_NOT_VERIFIED');
    return cap;
  }
}
