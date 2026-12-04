import test from 'node:test';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { readFileSync } from 'node:fs';
import { AllInCoverageQueueController } from './all_in_coverage_queue.mjs';

const schema=readFileSync(new URL('./durable_queue_schema.sql',import.meta.url),'utf8');
const NOW=1796025600;
function fixture(t) {
  const db=new DatabaseSync(':memory:'); t.after(()=>db.close()); db.exec(schema);
  db.exec("INSERT INTO g56_do_tenants VALUES('tenantA',150,450,2,10); UPDATE g56_do_control SET killed=0");
  const storage={sql:{exec(sql,...args){const s=db.prepare(sql);if(/^\s*(SELECT|PRAGMA)\b/i.test(sql))return s.all(...args);s.run(...args);return [];}},transactionSync(fn){db.exec('BEGIN IMMEDIATE');try{const x=fn();db.exec('COMMIT');return x;}catch(e){db.exec('ROLLBACK');throw e;}}};
  const cap={provider:'MODAL',workspace:'offline-workspace',controlId:'synthetic-control',hardEnforced:true,monthlyCapCents:1000,remainingCents:1000,checkedUnix:NOW,payableCapCents:0,payableHardEnforced:true,coveredComputeOnly:true,coveredComputeHardEnforced:true,coverageExpiresUnix:NOW+3600,allInHardEnforced:true,storageCovered:true,delayedUsageCovered:true,cancellationCovered:true,providerRuntimeHardBounded:true,allInRemainingCents:1000,maxLiabilitySeconds:600};
  let read=()=>cap;
  const queue=new AllInCoverageQueueController(storage,{authorizeUser:()=>true,authorizeProject:()=>true,authorizeClaim:()=>true,readProviderCap:()=>read(),verifyWorstCaseQuote:()=>true,expectedWorkspace:'offline-workspace',now:()=>NOW});
  const submit=(device='CPU',gpuType=null)=>queue.submit({principal:{},tenant:'tenantA',project:'projectA',submissionKey:'keyA',payloadSha256:'a'.repeat(64),maxCostCents:60,creditUnits:1,device,gpuType});
  const claim=(device='CPU',gpuType=null)=>queue.claim({proof:{},workerId:'workerA',device,gpuType});
  return {cap,submit,claim,setRead:f=>{read=f;},rows:()=>db.prepare('SELECT state,device,gpu_type,attempts FROM g56_do_jobs').all().map(x=>({...x}))};
}

test('requires all-in hard coverage and a full liability horizon before admission',t=>{
  for(const change of [{allInHardEnforced:false},{storageCovered:false},{delayedUsageCovered:false},{cancellationCovered:false},{providerRuntimeHardBounded:false},{maxLiabilitySeconds:0},{maxLiabilitySeconds:1.5},{coverageExpiresUnix:NOW+600},{allInRemainingCents:59}]){
    const f=fixture(t);Object.assign(f.cap,change);assert.throws(()=>f.submit(),/ALL_IN/);assert.deepEqual(f.rows(),[]);
  }
});
test('claim rechecks liability horizon and retains reservation if coverage has drifted',t=>{
  const f=fixture(t);f.submit();f.cap.coverageExpiresUnix=NOW+599;
  assert.throws(()=>f.claim(),/ALL_IN/);assert.deepEqual(f.rows(),[{state:'QUEUED',device:'CPU',gpu_type:null,attempts:0}]);
});
test('claim rechecks all-in headroom rather than only covered compute',t=>{
  const f=fixture(t);f.submit();f.cap.allInRemainingCents=59;
  assert.throws(()=>f.claim(),/ALL_IN/);assert.deepEqual(f.rows(),[{state:'QUEUED',device:'CPU',gpu_type:null,attempts:0}]);
});
test('valid synthetic full-horizon coverage retains explicit hardware selection',t=>{
  for(const [device,gpu] of [['CPU',null],['GPU','T4']]){const f=fixture(t);f.submit(device,gpu);assert.equal(f.claim(device==='CPU'?'GPU':'CPU',device==='CPU'?'T4':null),null);const result=f.claim(device,gpu);assert.equal(result.device,device);assert.equal(result.gpu_type,gpu);}
});
