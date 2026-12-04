-- C11 isolated additive migration. No hosted migration or authorization.
CREATE TABLE IF NOT EXISTS g56_do_settlements(
 job_id TEXT PRIMARY KEY REFERENCES g56_do_jobs(id),
 receipt_id TEXT NOT NULL UNIQUE,
 provider_call_id TEXT NOT NULL UNIQUE,
 receipt_json TEXT NOT NULL,
 reconciled_at INTEGER NOT NULL
);
CREATE TRIGGER IF NOT EXISTS g56_do_settlement_immutable_update
 BEFORE UPDATE ON g56_do_settlements
 BEGIN SELECT RAISE(ABORT,'G56_SETTLEMENT_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS g56_do_settlement_immutable_delete
 BEFORE DELETE ON g56_do_settlements
 BEGIN SELECT RAISE(ABORT,'G56_SETTLEMENT_IMMUTABLE'); END;
-- Ordinary queue writers cannot terminalize an attempted job without the
-- exact matching receipt row in the same transaction. Privileged SQL access
-- remains a trusted boundary; this is not cryptographic provider verification.
CREATE TRIGGER IF NOT EXISTS g56_do_attempted_terminal_requires_final_receipt
 BEFORE UPDATE OF state ON g56_do_jobs
 WHEN NEW.state IN ('COMPLETED','FAILED','CANCELED')
  AND (OLD.attempts>0 OR OLD.current_fence IS NOT NULL OR OLD.provider_call_id IS NOT NULL)
  AND NOT EXISTS (SELECT 1 FROM g56_do_settlements s WHERE s.job_id=NEW.id
   AND s.provider_call_id=NEW.provider_call_id
   AND json_extract(s.receipt_json,'$.terminalState')=NEW.state
   AND json_extract(s.receipt_json,'$.coveredCostCents')=NEW.charged_cents
   AND json_extract(s.receipt_json,'$.creditCharge')=NEW.credit_charge
   AND json_extract(s.receipt_json,'$.fence')=OLD.current_fence)
 BEGIN SELECT RAISE(ABORT,'G56_FINAL_RECEIPT_REQUIRED'); END;
