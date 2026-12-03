// Actual local workerd, private service bindings and D1. Synthetic identities/keys.
import test from 'node:test';
import assert from 'node:assert/strict';
import {Miniflare} from 'miniflare';
import {fileURLToPath} from 'node:url';
import {execFileSync} from 'node:child_process';
import {createHash,randomBytes} from 'node:crypto';
const root=fileURLToPath(new URL('../..',import.meta.url)),origin='https://axiom-customer-staging.mftintelligence.com';
const issuer='https://musitu-whatsapp-staging-mpqgsc.eu1.zitadel.cloud',customer='e7c3b581-5582-456f-848f-21eb1bc285eb';
const key='local-workerd-synthetic-original-account-key-000001',hash=x=>createHash('sha256').update(x).digest('hex');
const source=p=>fileURLToPath(new URL('../'+p,import.meta.url));
function statements(path){return JSON.parse(execFileSync('python3',['-c',`import sqlite3,json,sys
parts=[];part=''
for line in open(sys.argv[1]):
 part+=line
 if sqlite3.complete_statement(part):parts.append(part);part=''
assert not part.strip()
print(json.dumps(parts))`,path],{encoding:'utf8'}));}
async function runtime(t){
 const deny=()=>{throw Error('EXTERNAL_NETWORK_NOT_ADMITTED');};
 const mf=new Miniflare({cf:false,host:'127.0.0.1',d1Persist:false,workers:[
  {name:'proof',modules:true,modulesRoot:root,scriptPath:source('qualification/existing_customer_ownership_worker_candidate.mjs'),compatibilityDate:'2026-07-01',
   d1Databases:{EXISTING_CUSTOMER_DB:'local-only-existing-customer-store'},bindings:{EXISTING_CUSTOMER_PROOF_ADMITTED:'qualified_staging'},outboundService:deny},
  {name:'account-link',modules:true,modulesRoot:root,scriptPath:source('qualification/existing_customer_link_worker_candidate.mjs'),compatibilityDate:'2026-07-01',
   d1Databases:{CUSTOMER_LINK_DB:'local-only-existing-link-store'},bindings:{CUSTOMER_LINK_STAGING_ADMITTED:'qualified_staging',EXISTING_CUSTOMER_PROOF_QUALIFIED:'qualified_private_binding'},
   serviceBindings:{EXISTING_CUSTOMER_PROOF:{name:'proof',entrypoint:'ExistingCustomerOwnershipService'}},outboundService:deny},
  {name:'public',modules:true,modulesRoot:root,scriptPath:source('qualification/existing_customer_link_frontdoor_candidate.mjs'),compatibilityDate:'2026-07-01',
   bindings:{CUSTOMER_LINK_ROUTE_ADMITTED:'qualified_private_binding'},serviceBindings:{CUSTOMER_ACCOUNT_LINK_BROWSER:'account-link'},outboundService:deny},
  {name:'local-test-ingress',modules:true,compatibilityDate:'2026-07-01',script:`export default {fetch(request,env){const h=new Headers(request.headers);if(h.has('x-local-test-origin')){h.set('origin',h.get('x-local-test-origin'));h.delete('x-local-test-origin');}return env.PUBLIC.fetch(new Request(request,{headers:h,redirect:'manual'}));}}`,
   serviceBindings:{PUBLIC:'public'},outboundService:deny},
 ]});t.after(()=>mf.dispose());await mf.ready;
 const db=await mf.getD1Database('CUSTOMER_LINK_DB','account-link'),production=await mf.getD1Database('EXISTING_CUSTOMER_DB','proof');
 for(const p of ['schema.sql','zitadel_session_broker_candidate.sql'])await db.batch(statements(source('customer_control_plane/'+p)).map(s=>db.prepare(s)));
 await production.batch([production.prepare('CREATE TABLE customers(id TEXT PRIMARY KEY,status TEXT)'),production.prepare('CREATE TABLE api_keys(id TEXT PRIMARY KEY,customer_id TEXT,key_hash TEXT,status TEXT,label TEXT,expires_at TEXT,revoked_at TEXT)'),
  production.prepare('INSERT INTO customers VALUES(?,?)').bind(customer,'active'),production.prepare('INSERT INTO api_keys VALUES(?,?,?,?,?,?,?)').bind('synthetic-legacy-key',customer,hash(key),'active','original',null,null)]);
 const raw=randomBytes(32).toString('base64url'),sessionHash=hash(raw),flowHash=hash(randomBytes(32).toString('hex')),now=Date.now();
 await db.prepare('INSERT INTO customer_idp_flows_v1(state_hash,browser_hash,sealed_payload,created_at_ms,expires_at_ms) VALUES(?,?,?,?,?)').bind(flowHash,'b'.repeat(64),'synthetic-sealed',now-1000,now+300000).run();
 await db.prepare("UPDATE customer_idp_flows_v1 SET status='processing',used_at_ms=? WHERE state_hash=?").bind(now,flowHash).run();
 await db.prepare('INSERT INTO customer_idp_sessions_v1(session_hash,flow_hash,issuer,subject,auth_time_ms,created_at_ms,expires_at_ms) VALUES(?,?,?,?,?,?,?)').bind(sessionHash,flowHash,issuer,'local-synthetic-owner',now,now,now+300000).run();
 await db.prepare("UPDATE customer_idp_flows_v1 SET status='complete' WHERE state_hash=?").bind(flowHash).run();
 const browser=await mf.getWorker('local-test-ingress'),authorityPublic=await mf.getWorker('proof'),sessionCookie='__Host-axiom_customer='+raw;
 const get=path=>browser.fetch(origin+path,{headers:{cookie:sessionCookie},redirect:'manual'});
 const form=async()=>{const r=await get('/account/link');assert.equal(r.status,200,await r.clone().text());const html=await r.text();return {csrf:html.match(/name="csrf" value="([A-Za-z0-9_-]{43})"/)[1],cookie:r.headers.get('set-cookie').split(';')[0]};};
 const post=(f,k=key,site=origin)=>browser.fetch(origin+'/account/link',{method:'POST',headers:{cookie:sessionCookie+'; '+f.cookie,'x-local-test-origin':site,'content-type':'application/x-www-form-urlencoded'},
  body:new URLSearchParams({csrf:f.csrf,consent:'link_existing_account_v1',musitu_account_key:k}).toString(),redirect:'manual'});
 return {mf,db,production,browser,authorityPublic,sessionCookie,get,form,post};
}
test('workerd account form and private D1 proof link the exact existing UUID without creating a production customer',{timeout:30000},async t=>{
 const f=await runtime(t),form=await f.form(),r=await f.post(form);assert.equal(r.status,303,await r.clone().text());assert.equal(r.headers.get('location'),origin+'/account');
 const p=await f.get('/account');assert.equal(p.status,200,await p.clone().text());assert.match(await p.text(),new RegExp(customer));
 assert.equal((await f.db.prepare('SELECT count(*) n FROM canonical_customer_links').first()).n,1);
 assert.equal((await f.production.prepare('SELECT count(*) n FROM customers').first()).n,1);
 assert.equal((await f.production.prepare('SELECT count(*) n FROM api_keys').first()).n,1);
 const identity=await f.get('/v1/customer/identity');assert.equal((await identity.json()).customer_id,customer);
});
test('workerd wrong keys, cross-origin consent and public private-authority invocation are rejected',{timeout:30000},async t=>{
 const f=await runtime(t),form=await f.form();assert.equal((await f.post(form,'synthetic-wrong-key-with-enough-length')).status,403);
 assert.equal((await f.post(form,key,'https://evil.invalid')).status,403);
 assert.equal((await f.authorityPublic.fetch('https://axiom-internal/account/ownership/prove',{method:'POST',body:'{}'})).status,404);
 assert.equal((await f.db.prepare('SELECT count(*) n FROM canonical_customer_links').first()).n,0);
});
test('actual D1 final session constraint aborts all identity and workspace inserts after an in-transaction revocation',{timeout:30000},async t=>{
 const f=await runtime(t),form=await f.form();
 await f.db.prepare("CREATE TRIGGER local_synthetic_revoke BEFORE INSERT ON tenants BEGIN UPDATE customer_idp_sessions_v1 SET status='revoked',session_version=session_version+1 WHERE status='active'; END").run();
 assert.equal((await f.post(form)).status,403);
 for(const table of ['identities','tenants','memberships','canonical_customer_links'])assert.equal((await f.db.prepare('SELECT count(*) n FROM '+table).first()).n,0);
});
test('actual portal-session revocation denies the old credential on the account page',{timeout:30000},async t=>{
 const f=await runtime(t);assert.equal((await f.post(await f.form())).status,303);
 await f.db.prepare("UPDATE customer_idp_sessions_v1 SET status='revoked',session_version=session_version+1 WHERE status='active'").run();
 const r=await f.get('/account');assert.equal(r.status,303);assert.equal(r.headers.get('location'),origin+'/auth/start');
});
test('actual production-account suspension blocks the mapped profile and unrelated customer APIs stay closed',{timeout:30000},async t=>{
 const f=await runtime(t);assert.equal((await f.post(await f.form())).status,303);await f.production.prepare("UPDATE customers SET status='suspended'").run();
 assert.equal((await f.get('/account')).status,403);assert.equal((await f.get('/v1/customer/me')).status,503);
 assert.equal((await f.get('/v1/customer/orders')).status,503);
});
