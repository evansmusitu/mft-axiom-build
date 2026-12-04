/** Offline qualification of one-per-Gemini-project durable quota authority.
 * This test harness is not a hosted service and never invokes a provider. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { readFileSync } from 'node:fs';
import { FreeOnlyQuotaController, FreeQuotaClosed, FreeQuotaConflict, FREE_GENERATIVE_MODELS } from './free_quota_do.mjs';

function fixture({ model='gemini-3.5-flash-lite', remainingRpm=2,remainingRpd=3,remainingTpm=2000 }={}) {
  const db = new DatabaseSync(':memory:');
  const store = {
    sql:{ exec(sql,...params) {const s=db.prepare(sql);
      if (/^\s*(SELECT|PRAGMA)\b/i.test(sql)) return s.all(...params);
      s.run(...params); return [];
    }},
    transactionSync(fn) {db.exec('BEGIN IMMEDIATE');try{const x=fn();db.exec('COMMIT');return x;}
      catch(e){db.exec('ROLLBACK');throw e;}}
  };
  let time=1800000000;
  let tier='FREE';
  let stopped=false;
  let auth=true;
  let expireAt=time+30;
  const controller=new FreeOnlyQuotaController(store,{
    expectedProjectId:'studio-project',expectedProjectNumber:'123456789',
    authorizeStudio:(principal,tenant,project)=>auth&&principal==='studio-owner'&&tenant==='tenant1'&&project==='scene1',
    verifyFreeProvider:()=>({projectId:'studio-project',projectNumber:'123456789',
      credentialSecretName:'STUDIO_GEMINI_API_KEY',tier,
      additionalPayableBudgetMicrousd:0,payableSpendMicrousd:0,
      observedUnix:time-3,expiresUnix:expireAt}),
    readCurrentQuota:()=>({projectId:'studio-project',model,
      remainingRpm,remainingRpd,remainingTpm,
      observedUnix:time-3,expiresUnix:expireAt}),
    authorizeCapability:(m,capability)=>m===model&&capability==='structured_scene',
    emergencyStopped:()=>stopped,
    now:()=>time,
  });
  const args=(key='request1',extra={})=>({principal:'studio-owner',tenant:'tenant1',project:'scene1',submissionKey:key,
    model,capability:'structured_scene',payloadSha256:'a'.repeat(64),inputTokens:200,outputTokens:200,
    ...extra});
  return {controller,db,args,setTime:x=>{time=x;expireAt=x+30;},setTimeWithoutRefreshing:x=>{time=x;},setTier:x=>tier=x,
    setStopped:x=>stopped=x,setAuth:x=>auth=x,
    rowCount:()=>db.prepare('SELECT COUNT(*) AS n FROM mix_free_holds').get().n};
}

test('candidate catalog pins exclusively metadata-matched free-tier generative model IDs',()=>{
  assert.equal(Object.keys(FREE_GENERATIVE_MODELS).length,10);
  assert.ok(FREE_GENERATIVE_MODELS['gemini-3.5-flash-lite']);
  assert.equal(FREE_GENERATIVE_MODELS['gemini-3.1-pro'],undefined);
  assert.equal(FREE_GENERATIVE_MODELS['gemini-decision-1'],undefined);
});
test('fail closed if trusted backend adapters absent',()=>{
  const db=new DatabaseSync(':memory:');
  const store={sql:{exec(sql,...p){const s=db.prepare(sql);if(/^SELECT/.test(sql))return s.all(...p);s.run(...p);return [];}},transactionSync:cb=>cb()};
  assert.throws(()=>new FreeOnlyQuotaController(store,{expectedProjectId:'studio-project',expectedProjectNumber:'123456789'}),/TRUSTED_STUDIO_ADAPTERS_REQUIRED/);
});
test('one hold is non executable, replay is idempotent and never adds usage',()=>{
  const f=fixture();let first=f.controller.reserveOffline(f.args());
  assert.equal(first.state,'QUALIFICATION_HOLD_NO_DISPATCH');assert.equal(first.costHeldMicrousd,0);
  assert.equal(first.replayed,false);assert.equal(f.controller.dispatchAuthorized,false);
  let second=f.controller.reserveOffline(f.args());assert.equal(second.replayed,true);
  assert.equal(f.rowCount(),1);
});
test('atomic admission counts each request against the same Durable Object storage',()=>{
  const f=fixture();
  assert.equal(f.controller.reserveOffline(f.args('a')).replayed,false);
  assert.equal(f.controller.reserveOffline(f.args('b')).replayed,false);
  assert.throws(()=>f.controller.reserveOffline(f.args('c')),/MODEL_WINDOW_CAPACITY_EXHAUSTED/);
  assert.equal(f.rowCount(),2);
});
test('RPM, TPM and RPD are distinct conservative rolling windows',()=>{
  const m=fixture({remainingRpm:10,remainingRpd:2,remainingTpm:800});
  m.controller.reserveOffline(m.args('one'));m.controller.reserveOffline(m.args('two'));
  assert.throws(()=>m.controller.reserveOffline(m.args('three')),/MODEL_WINDOW_CAPACITY_EXHAUSTED/);
  const t=fixture({remainingRpm:10,remainingRpd:10,remainingTpm:400});
  t.controller.reserveOffline(t.args('one'));
  assert.throws(()=>t.controller.reserveOffline(t.args('two')),/MODEL_WINDOW_CAPACITY_EXHAUSTED/);
});
test('never exceed owner-supplied dashboard ceilings even if provider attestation is larger',()=>{
  const f=fixture({model:'gemini-3.8-flash-tts',remainingRpm:100,remainingRpd:100,remainingTpm:100000});
  f.controller.reserveOffline(f.args('one'));f.controller.reserveOffline(f.args('two'));
  f.controller.reserveOffline(f.args('three'));
  assert.throws(()=>f.controller.reserveOffline(f.args('four')),/MODEL_WINDOW_CAPACITY_EXHAUSTED/);
});
test('paid tier or stale proof denied with no hold',()=>{
  const f=fixture();f.setTier('PAID');
  assert.throws(()=>f.controller.reserveOffline(f.args()),/ZERO_PAYABLE_FREE_TIER_REQUIRED/);
  assert.equal(f.rowCount(),0);
  f.setTier('FREE');f.setTimeWithoutRefreshing(1800001000);
  assert.throws(()=>f.controller.reserveOffline(f.args()),/ZERO_PAYABLE_FREE_TIER_REQUIRED/);
  f.setTime(0); // invalid local trusted time
  assert.throws(()=>f.controller.reserveOffline(f.args()),/TRUSTED_CLOCK_INVALID/);
});
test('unauthorized project and emergency stop deny without side effects',()=>{
  const f=fixture();f.setAuth(false);
  assert.throws(()=>f.controller.reserveOffline(f.args()),/STUDIO_PERMISSION_DENIED/);
  f.setAuth(true);f.setStopped(true);
  assert.throws(()=>f.controller.reserveOffline(f.args()),/STUDIO_EMERGENCY_STOP/);
  assert.equal(f.rowCount(),0);
});
test('unmatched model, paid-only model, and unverified capability all denied',()=>{
  const f=fixture();
  assert.throws(()=>f.controller.reserveOffline(f.args('x',{model:'gemini-3.1-pro'})),/FREE_MODEL_NOT_PINNED/);
  assert.throws(()=>f.controller.reserveOffline(f.args('x',{model:'gemini-decision-1'})),/FREE_MODEL_NOT_PINNED/);
  assert.throws(()=>f.controller.reserveOffline(f.args('x',{capability:'speech_generation'})),/MODEL_CAPABILITY_UNVERIFIED/);
  assert.equal(f.rowCount(),0);
});
test('same submission key cannot mutate its model, scene SHA or token ceiling',()=>{
  const f=fixture();f.controller.reserveOffline(f.args());
  assert.throws(()=>f.controller.reserveOffline(f.args('request1',{payloadSha256:'b'.repeat(64)})),/RESERVATION_IDEMPOTENCY_CONFLICT/);
  assert.throws(()=>f.controller.reserveOffline(f.args('request1',{inputTokens:201})),/RESERVATION_IDEMPOTENCY_CONFLICT/);
  assert.equal(f.rowCount(),1);
});
test('quota evidence failure is not replaced with cached dashboard free capacity',()=>{
  const f=fixture({remainingRpm:0});
  assert.throws(()=>f.controller.reserveOffline(f.args()),/PROVIDER_QUOTA_NOT_VERIFIED/);
  assert.equal(f.rowCount(),0);
});

test('published free-only caps exactly match the pinned owner/GET catalog for every generative model',()=>{
  const snapshot=JSON.parse(readFileSync(new URL('./registry_snapshot_20261204.json',import.meta.url),'utf8'));
  const expected=Object.fromEntries(snapshot.matches.filter(m=>m.supports_generate_content).map(m=>[
    m.api_name.slice('models/'.length),{rpm:m.dashboard_max_rpm,tpm:m.dashboard_max_tpm,rpd:m.dashboard_max_rpd}
  ]));
  assert.deepEqual(FREE_GENERATIVE_MODELS,expected);
  assert.equal(snapshot.conditions.dispatch_authorized,false);
  assert.equal(snapshot.conditions.provider_writes,false);
});

test('token integer overflow and malformed submission identifiers are rejected',()=>{
  const f=fixture();
  assert.throws(()=>f.controller.reserveOffline(f.args('test',{inputTokens:Number.MAX_SAFE_INTEGER,outputTokens:2})),/STUDIO_RESERVATION_INVALID/);
  assert.throws(()=>f.controller.reserveOffline(f.args('../escape')), /STUDIO_RESERVATION_INVALID/);
  assert.throws(()=>f.controller.reserveOffline(f.args('test',{inputTokens:1.5})),/STUDIO_RESERVATION_INVALID/);
  assert.equal(f.rowCount(),0);
});

test('uncertain canceled or failed offline holds are never refunded automatically',()=>{
  const f=fixture({remainingRpm:1});
  f.controller.reserveOffline(f.args('x'));
  // No release, cancel, settle or retry API intentionally exists here.
  assert.equal(typeof f.controller.cancel,'undefined');
  assert.equal(typeof f.controller.dispatch,'undefined');
  assert.throws(()=>f.controller.reserveOffline(f.args('y')),/MODEL_WINDOW_CAPACITY_EXHAUSTED/);
  assert.equal(f.rowCount(),1);
});

test('RPD reservation remains held across minute reset, but expires after conservative rolling day',()=>{
  const f=fixture({remainingRpm:1,remainingRpd:1});
  f.controller.reserveOffline(f.args('x'));
  f.setTime(1800000061);
  assert.throws(()=>f.controller.reserveOffline(f.args('y')),/MODEL_WINDOW_CAPACITY_EXHAUSTED/);
  f.setTime(1800086401);
  assert.equal(f.controller.reserveOffline(f.args('y')).replayed,false);
  assert.equal(f.rowCount(),2);
});

test('trusted identity adapter failure never leaks its error text or admits work',()=>{
  const f=fixture();
  f.controller.authorizeStudio=()=>{throw new Error('private-auth-internal-detail');};
  assert.throws(()=>f.controller.reserveOffline(f.args()),e=>
    e instanceof FreeQuotaClosed && e.message==='STUDIO_AUTH_UNAVAILABLE');
  assert.equal(f.rowCount(),0);
});

test('trusted capability verifier failure never becomes an implied model permission',()=>{
  const f=fixture();
  f.controller.authorizeCapability=()=>{throw new Error('private-capability-internal-detail');};
  assert.throws(()=>f.controller.reserveOffline(f.args()),e=>
    e instanceof FreeQuotaClosed && e.message==='MODEL_CAPABILITY_UNAVAILABLE');
  assert.equal(f.rowCount(),0);
});

test('project-wide candidate quota cannot be partitioned into separate tenant allowances',()=>{
  const f=fixture({remainingRpm:2,remainingRpd:2});
  f.controller.authorizeStudio=(principal,tenant,project)=>principal==='studio-owner'&&
      ['tenant1','tenant2'].includes(tenant)&&project==='scene1';
  f.controller.reserveOffline(f.args('reqA',{tenant:'tenant1'}));
  f.controller.reserveOffline(f.args('reqB',{tenant:'tenant2'}));
  assert.throws(()=>f.controller.reserveOffline(f.args('reqC',{tenant:'tenant2'})),/MODEL_WINDOW_CAPACITY_EXHAUSTED/);
  assert.equal(f.rowCount(),2);
});

test('new controller instance over the same durable storage preserves prior reservations',()=>{
  const f=fixture({remainingRpm:1});
  const first=f.controller.reserveOffline(f.args('first'));
  assert.equal(first.replayed,false);
  const restart=new FreeOnlyQuotaController(f.controller.storage,{
    expectedProjectId:'studio-project',expectedProjectNumber:'123456789',
    authorizeStudio:f.controller.authorizeStudio,
    verifyFreeProvider:f.controller.verifyFreeProvider,
    readCurrentQuota:f.controller.readCurrentQuota,
    authorizeCapability:f.controller.authorizeCapability,
    emergencyStopped:f.controller.emergencyStopped,
    now:f.controller.now,
  });
  assert.equal(restart.reserveOffline(f.args('first')).replayed,true);
  assert.throws(()=>restart.reserveOffline(f.args('second')),/MODEL_WINDOW_CAPACITY_EXHAUSTED/);
  assert.equal(f.rowCount(),1);
});
