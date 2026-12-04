/** C10 source-only financial guard. Requires independently attested hard
 * coverage of all liabilities throughout a complete worst-case job horizon.
 * All new fields are internal evidence contracts, NOT provider API fields.
 * No live attestation adapter, dispatch, deployment or arming is supplied.
 */
import { ZeroPayableQueueController } from './zero_payable_queue.mjs';
import { QueueGateClosed } from './durable_queue_controller.mjs';

export class AllInCoverageQueueController extends ZeroPayableQueueController {
  _providerBudget(at) {
    const cap = super._providerBudget(at);
    if (cap.allInHardEnforced !== true || cap.storageCovered !== true ||
        cap.delayedUsageCovered !== true || cap.cancellationCovered !== true ||
        cap.providerRuntimeHardBounded !== true ||
        !Number.isSafeInteger(cap.maxLiabilitySeconds) || cap.maxLiabilitySeconds <= 0 ||
        cap.coverageExpiresUnix - at <= cap.maxLiabilitySeconds ||
        !Number.isSafeInteger(cap.allInRemainingCents) || cap.allInRemainingCents < 0)
      throw new QueueGateClosed('MODAL_ALL_IN_COVERAGE_NOT_VERIFIED');
    return cap;
  }

  _checkHeadroom(cap, additional = 0) {
    super._checkHeadroom(cap, additional);
    const need = this._reservedProviderExposure() + additional;
    if (!Number.isSafeInteger(need) || need > cap.allInRemainingCents)
      throw new QueueGateClosed('MODAL_ALL_IN_UNSETTLED_CAP');
  }
}
