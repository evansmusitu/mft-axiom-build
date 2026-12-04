import test from 'node:test';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { readFileSync } from 'node:fs';
import { AllInCoverageQueueController } from './all_in_coverage_queue.mjs';
// The new controller is loaded if present; red exercises the actual parent seam.
let Controller=AllInCoverageQueueController;
try { Controller=(await import('./final_usage_reconciliation.mjs')).FinalUsageQueueController; }
catch(e){if(e.code!=='ERR_MODULE_NOT_FOUND'||!e.message.includes('final_usage_reconciliation.mjs'))throw e;}
const NOW=1796025600;
function fixture(t){
 const db=new DatabaseSync(':memory:');t.after(()=>db.close());
 db.exec(readFileSync(new URL('./durable_queue_schema.sql',import.meta.url),'utf8'));
 db.exec("INSERT INTO g56_do_tenants VALUES('tenantA',150,450,2,10); UPDATE g56_do_control SET killed=0");
 const storage={sql:{exec(sql,...args){const s=db.prepare(sql);if(/^\s*(SELECT|PRAGMA)\b/i.test(sql))return s.all(...args);s.run(...args);return [];}},transactionSync(fn){db.exec('BEGIN IMMEDIATE');try{const x=fn();db.exec('COMMIT');return x;}catch(e){db.exec('ROLLBACK');throw e;}}};
 const cap={provider:'MODAL',workspace:'offline-workspace',controlId:'synthetic-control',hardEnforced:true,monthlyCapCents:1000,remainingCents:1000,checkedUnix:NOW,payableCapCents:0,payableHardEnforced:true,coveredComputeOnly:true,coveredComputeHardEnforced:true,coverageExpiresUnix:NOW+3600,allInHardEnforced:true,storageCovered:true,delayedUsageCovered:true,cancellationCovered:true,providerRuntimeHardBounded:true,allInRemainingCents:1000,maxLiabilitySeconds:600};
 let clock=NOW, receipt;
 const queue=new Controller(storage,{authorizeUser:()=>true,authorizeProject:()=>true,authorizeClaim:()=>true,authorizeMaintenance:p=>p==='maintainer',readProviderCap:()=>cap,verifyWorstCaseQuote:()=>true,expectedWorkspace:'offline-workspace',now:()=>clock,readFinalUsage:()=>receipt});
 const j=queue.submit({principal:{},tenant:'tenantA',project:'projectA',submissionKey:'keyA',payloadSha256:'a'.repeat(64),maxCostCents:60,creditUnits:1,device:'CPU',gpuType:null});
 const claim=queue.claim({proof:{},workerId:'workerA',device:'CPU',gpuType:null});
 queue.cancel({principal:{},tenant:'tenantA',jid:j.job_id});
 receipt={receiptId:'receipt-001',provider:'MODAL',workspace:'offline-workspace',jobId:j.job_id,tenant:'tenantA',project:'projectA',fence:claim.fence,providerCallId:'fc-verified',device:'CPU',gpuType:null,attempt:1,terminal:'CANCELED',providerStopped:true,usageFinal:true,storageFinal:true,noOutstandingLiability:true,chargedCents:20,creditCharge:1,payableCents:0,observedUnix:NOW};
 const settle=(extra={})=>queue.reconcileFinalUsage({proof:'maintainer',tenant:'tenantA',jid:j.job_id,receiptId:'receipt-001',...extra});
 return {db,queue,j,receipt,settle,row:()=>db.prepare('SELECT * FROM g56_do_jobs WHERE id=?').get(j.job_id),advance:n=>clock+=n,setReceipt:r=>receipt=r};
}
test('final verified cancellation settles once; replay cannot change amounts',t=>{
 const f=fixture(t);assert.equal(f.settle().state,'CANCELED');assert.equal(f.row().charged_cents,20);assert.equal(f.row().credit_charge,1);
 f.receipt.chargedCents=0;assert.equal(f.settle().state,'CANCELED');assert.equal(f.row().charged_cents,20);
 assert.equal(f.db.prepare("SELECT count(*) n FROM g56_do_events WHERE event='FINAL_USAGE_RECONCILED'").get().n,1);
 assert.throws(()=>f.settle({receiptId:'other-receipt'}),/RECEIPT_CONFLICT/);
});
test('reject unauthenticated, stale, mismatched, payable or incomplete receipts without releasing holds',t=>{
 for(const change of [{providerStopped:false},{usageFinal:false},{storageFinal:false},{noOutstandingLiability:false},{payableCents:1},{chargedCents:61},{creditCharge:2},{fence:'other'},{workspace:'other'},{jobId:'other'},{device:'GPU'},{gpuType:'T4'},{attempt:2},{observedUnix:NOW-61},{terminal:'COMPLETED'},{receiptId:'different'}]){
  const f=fixture(t);Object.assign(f.receipt,change);assert.throws(()=>f.settle(),/FINAL_USAGE/);assert.equal(f.row().state,'CANCEL_REQUESTED');assert.equal(f.row().charged_cents,null);
 }
 const f=fixture(t);assert.throws(()=>f.settle({proof:'untrusted'}),/MAINTENANCE/);assert.equal(f.row().credit_charge,null);
 f.setReceipt(null);assert.throws(()=>f.settle(),/FINAL_USAGE/);
});
test('crash-quarantined attempt can be reconciled without retry or losing its fence',t=>{
 const f=fixture(t);f.advance(61);assert.equal(f.queue.quarantineStale({proof:'maintainer'}),1);assert.equal(f.row().state,'NEEDS_REVIEW');f.receipt.observedUnix=NOW+61;
 assert.equal(f.settle().state,'CANCELED');assert.equal(f.row().attempts,1);assert.equal(f.row().provider_call_id,'fc-verified');
});
test('transaction rolls back when persistence fails; reservation remains',t=>{
 const f=fixture(t);f.db.exec("CREATE TRIGGER reject_receipt BEFORE INSERT ON g56_do_events WHEN NEW.event='FINAL_USAGE_RECONCILED' BEGIN SELECT RAISE(ABORT,'TEST_WRITE_FAILURE'); END;");
 assert.throws(()=>f.settle(),/TEST_WRITE_FAILURE/);assert.equal(f.row().state,'CANCEL_REQUESTED');assert.equal(f.row().charged_cents,null);assert.equal(f.row().provider_call_id,null);
});
