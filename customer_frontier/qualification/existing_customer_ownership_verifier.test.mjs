import test from 'node:test';
import assert from 'node:assert/strict';
import {DatabaseSync} from 'node:sqlite';
import {createHash} from 'node:crypto';
import {handleExistingCustomerProof} from '../customer_control_plane/existing_customer_ownership_verifier_candidate.mjs';
const customer='fc9fa0e1-2922-44ef-839d-88386046bef3';
const key='test-only-high-entropy-existing-key-0000000001';
const hash=x=>createHash('sha256').update(x).digest('hex');
const now=Date.UTC(2026,11,3,5,20,0);
const body=()=>({challenge:'a'.repeat(64),key_sha256:hash(key),session_binding_sha256:'b'.repeat(64)});
function fixture(t){
 const db=new DatabaseSync(':memory:');t.after(()=>db.close());
 db.exec(`CREATE TABLE customers(id TEXT PRIMARY KEY,status TEXT NOT NULL,email TEXT);
 CREATE TABLE api_keys(id TEXT PRIMARY KEY,customer_id TEXT,key_hash TEXT,status TEXT,label TEXT,expires_at TEXT,revoked_at TEXT);
 INSERT INTO customers VALUES('${customer}','active','not-ownership-proof@example.test');`);
 db.prepare('INSERT INTO api_keys VALUES(?,?,?,?,?,?,?)').run('legacy-owner-key',customer,hash(key),'active','original-account-key',new Date(now+60000).toISOString(),null);
 const queries=[];
 const env={EXISTING_CUSTOMER_PROOF_ADMITTED:'qualified_staging',EXISTING_CUSTOMER_DB:{prepare(sql){
  queries.push(sql);assert.match(sql,/^SELECT /);const s=db.prepare(sql);
  return {bind(...args){return {all:async()=>({results:s.all(...args)})};}};
 }}};
 const request=(patch={},options={})=>new Request('https://axiom-internal/account/ownership/prove',{
  method:'POST',headers:{'content-type':'application/json','x-axiom-purpose':'existing-customer-ownership',...options.headers},
  body:options.raw??JSON.stringify({...body(),...patch})});
 const call=(patch={},options={})=>handleExistingCustomerProof(request(patch,options),env,{clock:options.clock??(()=>now)});
 return {db,env,queries,request,call};
}
test('actual SQLite key lookup proves the same existing UUID without returning credentials or roles',async t=>{
 const f=fixture(t),r=await f.call(),p=await r.json();
 assert.equal(r.status,200);assert.equal(p.customer_id,customer);assert.equal(p.legacy_ownership_verified,true);
 assert.equal(p.challenge,body().challenge);assert.equal(p.session_binding_sha256,body().session_binding_sha256);
 assert.equal(p.release_qualified,false);assert.equal(p.expires_at_ms,now+10000);
 for(const secret of [key,hash(key),'legacy-owner-key','not-ownership-proof@example.test'])assert.ok(!JSON.stringify(p).includes(secret));
 assert.ok(!('role' in p));assert.ok(!('production_qualified' in p));assert.equal(f.queries.length,1);
 assert.equal(f.db.prepare('SELECT count(*) n FROM customers').get().n,1);
 assert.equal(f.db.prepare('SELECT count(*) n FROM api_keys').get().n,1);
 assert.equal(r.headers.get('cache-control'),'no-store');
});
test('unknown or unqualified private binding never reads the customer store',async t=>{
 const f=fixture(t);f.env.EXISTING_CUSTOMER_PROOF_ADMITTED='unqualified';
 assert.equal((await f.call()).status,503);assert.equal(f.queries.length,0);
 delete f.env.EXISTING_CUSTOMER_PROOF_ADMITTED;assert.equal((await f.call()).status,503);
});
test('expired, revoked, inactive and delegated OAuth keys cannot prove legacy account ownership',async t=>{
 for(const update of [
  "UPDATE api_keys SET expires_at='2026-12-03T05:20:00.000Z'",
  "UPDATE api_keys SET revoked_at='2026-12-03T05:19:00.000Z'",
  "UPDATE api_keys SET status='revoked'",
  "UPDATE customers SET status='suspended'",
  "UPDATE api_keys SET id='oauth_access_0123456789'",
  "UPDATE api_keys SET label='chatgpt-oauth-access'",
 ]){const f=fixture(t);f.db.exec(update);const r=await f.call();assert.equal(r.status,401);assert.deepEqual(await r.json(),{ok:false,error:'account_ownership_not_verified'});}
});
test('unrecognized key cannot choose a customer by email, administrator role or browser UUID',async t=>{
 const f=fixture(t);assert.equal((await f.call({key_sha256:hash('wrong-key')})).status,401);
 for(const patch of [{email:'not-ownership-proof@example.test'},{role:'owner'},{customer_id:customer},{legacy_ownership_verified:true}]){
  assert.equal((await f.call(patch)).status,401);
 }
 assert.equal(f.queries.length,1);
});
test('ambiguous key collision and noncanonical customer identifiers fail closed',async t=>{
 const f=fixture(t);f.db.exec(`INSERT INTO customers VALUES('dc99d16f-e18a-48d8-8444-135e837b2bae','active','other@example.test')`);
 f.db.prepare('INSERT INTO api_keys VALUES(?,?,?,?,?,?,?)').run('another-key','dc99d16f-e18a-48d8-8444-135e837b2bae',hash(key),'active','legacy',null,null);
 assert.equal((await f.call()).status,401);
 const g=fixture(t);g.db.exec("UPDATE customers SET id='fixture-customer'; UPDATE api_keys SET customer_id='fixture-customer'");
 assert.equal((await g.call()).status,401);
});
test('a private proof requires its purpose and rejects cookies and authorization credentials',async t=>{
 for(const headers of [{'x-axiom-purpose':'wrong-purpose'},{cookie:'unexpected-cookie'},{authorization:'Bearer unexpected'}]){
  const f=fixture(t);assert.equal((await f.call({}, {headers})).status,401);assert.equal(f.queries.length,0);
 }
});
test('duplicate and escaped JSON keys, raw keys and oversized bodies are never accepted',async t=>{
 const f=fixture(t),valid=JSON.stringify(body());
 for(const raw of [valid.replace('{','{"challenge":"'+'c'.repeat(64)+'",'),
  valid.replace('{','{"ch\\u0061llenge":"'+'c'.repeat(64)+'",'),
  JSON.stringify({musitu_account_key:key}),JSON.stringify({...body(),padding:'x'.repeat(1100)}),'{invalid', '[]']){
  const r=await f.call({}, {raw});assert.equal(r.status,401);assert.ok(!(await r.text()).includes(key));
 }
 assert.equal(f.queries.length,0);
});
test('time reversal, invalid time and slow verification cannot produce an ownership receipt',async t=>{
 for(const times of [[now,now-1],[now,now+5001],[NaN],[now,NaN]]){
  const f=fixture(t);let i=0;assert.equal((await f.call({}, {clock:()=>times[Math.min(i++,times.length-1)]})).status,401);
 }
});
test('database errors produce a fixed refusal without leaking provider or credential data',async t=>{
 const f=fixture(t);f.env.EXISTING_CUSTOMER_DB.prepare=()=>{throw Error('secret-provider-error '+key);};
 const r=await f.call();assert.equal(r.status,401);assert.deepEqual(await r.json(),{ok:false,error:'account_ownership_not_verified'});
});
test('public origin, query, unsupported path and method cannot invoke the private proof',async t=>{
 const f=fixture(t);
 for(const url of ['https://axiom-customer-staging.mftintelligence.com/account/ownership/prove','https://axiom-internal/account/ownership/prove?customer='+customer,'https://axiom-internal/other']){
  assert.equal((await handleExistingCustomerProof(new Request(url,{method:'POST'}),f.env)).status,404);
 }
 assert.equal((await handleExistingCustomerProof(new Request('https://axiom-internal/account/ownership/prove'),f.env)).status,405);
 assert.equal(f.queries.length,0);
});
