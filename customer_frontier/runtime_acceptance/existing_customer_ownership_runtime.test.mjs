// Actual local workerd/D1, synthetic account fixture. No hosted owner proof.
import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {Miniflare} from 'miniflare';
const root=fileURLToPath(new URL('../..',import.meta.url));
const customer='82e99bd3-a937-469b-9ca6-0d49e40c4ea1';
const hash=createHash('sha256').update('local-runtime-synthetic-existing-key').digest('hex');
async function runtime(t){
 const deny=()=>{throw Error('NO_EXTERNAL_NETWORK_AUTHORITY');};
 const mf=new Miniflare({cf:false,host:'127.0.0.1',d1Persist:false,workers:[
  {name:'ownership',modules:true,modulesRoot:root,
   scriptPath:fileURLToPath(new URL('../qualification/existing_customer_ownership_worker_candidate.mjs',import.meta.url)),
   compatibilityDate:'2026-07-01',d1Databases:{EXISTING_CUSTOMER_DB:'local-only-ownership-fixture'},
   bindings:{EXISTING_CUSTOMER_PROOF_ADMITTED:'qualified_staging'},outboundService:deny},
  {name:'private-caller',modules:true,script:'export default {fetch(request,env){return env.PROOF.fetch(request);}}',
   compatibilityDate:'2026-07-01',serviceBindings:{PROOF:{name:'ownership',entrypoint:'ExistingCustomerOwnershipService'}},outboundService:deny},
 ]});
 t.after(()=>mf.dispose());await mf.ready;
 const db=await mf.getD1Database('EXISTING_CUSTOMER_DB','ownership');
 await db.batch([
  db.prepare('CREATE TABLE customers(id TEXT PRIMARY KEY,status TEXT NOT NULL)'),
  db.prepare('CREATE TABLE api_keys(id TEXT PRIMARY KEY,customer_id TEXT,key_hash TEXT,status TEXT,label TEXT,expires_at TEXT,revoked_at TEXT)'),
  db.prepare('INSERT INTO customers VALUES(?,?)').bind(customer,'active'),
  db.prepare('INSERT INTO api_keys VALUES(?,?,?,?,?,?,?)').bind('local-only-original-key',customer,hash,'active','original-account',null,null),
 ]);
 const client=await mf.getWorker('private-caller'),publicClient=await mf.getWorker('ownership');
 const body={challenge:'c'.repeat(64),key_sha256:hash,session_binding_sha256:'d'.repeat(64)};
 const call=(c=client,p=body)=>c.fetch('https://axiom-internal/account/ownership/prove',{
  method:'POST',headers:{'content-type':'application/json','x-axiom-purpose':'existing-customer-ownership'},body:JSON.stringify(p)});
 return {mf,db,client,publicClient,body,call};
}
test('workerd named service proves the exact existing account through real D1 without adding rows',{timeout:30000},async t=>{
 const f=await runtime(t),r=await f.call();assert.equal(r.status,200,await r.clone().text());
 const p=await r.json();assert.equal(p.customer_id,customer);assert.equal(p.legacy_ownership_verified,true);
 assert.equal(p.release_qualified,false);assert.equal(p.challenge,f.body.challenge);
 assert.equal((await f.db.prepare('SELECT count(*) n FROM customers').first()).n,1);
 assert.equal((await f.db.prepare('SELECT count(*) n FROM api_keys').first()).n,1);
 assert.ok(!JSON.stringify(p).includes(hash));assert.ok(!JSON.stringify(p).includes('local-only-original-key'));
});
test('workerd default public handler cannot dispatch the private proof even with valid request metadata',{timeout:30000},async t=>{
 const f=await runtime(t);assert.equal((await f.call(f.publicClient)).status,404);
});
test('workerd proof immediately denies wrong keys, account suspension and credential revocation',{timeout:30000},async t=>{
 const f=await runtime(t);assert.equal((await f.call(f.client,{...f.body,key_sha256:'0'.repeat(64)})).status,401);
 await f.db.prepare("UPDATE api_keys SET status='revoked',revoked_at=?").bind(new Date().toISOString()).run();
 assert.equal((await f.call()).status,401);
 const g=await runtime(t);await g.db.prepare("UPDATE customers SET status='suspended'").run();
 assert.equal((await g.call()).status,401);
});
