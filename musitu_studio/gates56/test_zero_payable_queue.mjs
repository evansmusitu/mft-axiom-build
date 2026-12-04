import test from 'node:test';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { readFileSync } from 'node:fs';
import { ZeroPayableQueueController } from './zero_payable_queue.mjs';

const schema=readFileSync(new URL('./durable_queue_schema.sql',import.meta.url),'utf8');
const NOW=1796025600;
function fixture(t) {
  const db=new DatabaseSync(':memory:'); t.after(()=>db.close()); db.exec(schema);
  db.exec("INSERT INTO g56_do_tenants VALUES('tenantA',150,450,2,10); UPDATE g56_do_control SET killed=0");
  const storage={sql:{exec(sql,...args){const s=db.prepare(sql);if(/^\s*(SELECT|PRAGMA)\b/i.test(sql))return s.all(...args);s.run(...args);return [];}},transactionSync(fn){db.exec('BEGIN IMMEDIATE');try{const x=fn();db.exec('COMMIT');return x;}catch(e){db.exec('ROLLBACK');throw e;}}};
  const cap={provider:'MODAL',workspace:'offline-workspace',controlId:'synthetic-control',hardEnforced:true,monthlyCapCents:1000,remainingCents:1000,checkedUnix:NOW,payableCapCents:0,payableHardEnforced:true,coveredComputeOnly:true,coveredComputeHardEnforced:true,coverageExpiresUnix:NOW+120};
  let read=()=>cap;
  const queue=new ZeroPayableQueueController(storage,{authorizeUser:()=>true,authorizeProject:()=>true,authorizeClaim:()=>true,readProviderCap:()=>read(),verifyWorstCaseQuote:()=>true,expectedWorkspace:'offline-workspace',now:()=>NOW});
  const submit=(device='CPU',gpuType=null)=>queue.submit({principal:{},tenant:'tenantA',project:'projectA',submissionKey:'keyA',payloadSha256:'a'.repeat(64),maxCostCents:60,creditUnits:1,device,gpuType});
  const claim=(device='CPU',gpuType=null)=>queue.claim({proof:{},workerId:'workerA',device,gpuType});
  return {cap,submit,claim,setRead:f=>{read=f;},rows:()=>db.prepare('SELECT state,device,gpu_type,attempts FROM g56_do_jobs').all().map(x=>({...x}))};
}

test('positive payable cap is denied before reservation',t=>{const f=fixture(t);f.cap.payableCapCents=1;assert.throws(()=>f.submit(),/ZERO_PAYABLE/);assert.deepEqual(f.rows(),[]);});
test('legacy positive compute budget alone cannot admit a render',t=>{const f=fixture(t);delete f.cap.payableCapCents;assert.throws(()=>f.submit(),/ZERO_PAYABLE/);assert.deepEqual(f.rows(),[]);});
test('covered compute under separately enforced zero payable cap preserves explicit hardware',t=>{for(const [device,gpu] of [['CPU',null],['GPU','T4']]){const f=fixture(t);f.submit(device,gpu);assert.equal(f.claim(device==='CPU'?'GPU':'CPU',device==='CPU'?'T4':null),null);const result=f.claim(device,gpu);assert.equal(result.device,device);assert.equal(result.gpu_type,gpu);}});
test('payable guard drift at claim preserves the queued reservation',t=>{const f=fixture(t);f.submit();f.cap.payableCapCents=10;assert.throws(()=>f.claim(),/ZERO_PAYABLE/);assert.deepEqual(f.rows(),[{state:'QUEUED',device:'CPU',gpu_type:null,attempts:0}]);});
test('missing or stale covered-credit guard denies admission',t=>{for(const change of [{payableHardEnforced:false},{coveredComputeOnly:false},{coveredComputeHardEnforced:false},{coverageExpiresUnix:NOW},{payableCapCents:'0'},{payableCapCents:-1}]){const f=fixture(t);Object.assign(f.cap,change);assert.throws(()=>f.submit(),/ZERO_PAYABLE/);assert.deepEqual(f.rows(),[]);}});
