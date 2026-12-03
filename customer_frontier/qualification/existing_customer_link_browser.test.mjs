// Real local SQLite and real proof-module collaboration. Synthetic users/keys.
import test from 'node:test';
import assert from 'node:assert/strict';
import {DatabaseSync} from 'node:sqlite';
import {readFileSync} from 'node:fs';
import {createHash,randomBytes} from 'node:crypto';
import {handleExistingCustomerLink} from '../customer_control_plane/existing_customer_link_browser_candidate.mjs';
import {handleExistingCustomerProof} from '../customer_control_plane/existing_customer_ownership_verifier_candidate.mjs';
const origin='https://axiom-customer-staging.mftintelligence.com',issuer='https://musitu-whatsapp-staging-mpqgsc.eu1.zitadel.cloud';
const customer='e1928f2e-3841-4efb-a59a-d778c39bb446',otherCustomer='23c842c3-c7de-4331-89e5-583edbbd0557';
const key='synthetic-only-original-account-key-000000000001',otherKey='synthetic-only-original-account-key-000000000002';
const hash=x=>createHash('sha256').update(x).digest('hex');
function adapter(db){return {prepare(sql){let args=[];const q=db.prepare(sql);const self={bind(...p){args=p;return self;},first:async()=>q.get(...args)??null,
 all:async()=>({results:q.all(...args)}),run:async()=>({meta:{changes:q.run(...args).changes}}),_stmt:q,_args:()=>args};return self;},
 batch:async statements=>{db.exec('BEGIN IMMEDIATE');try{const r=statements.map(s=>({meta:{changes:s._stmt.run(...s._args()).changes}}));db.exec('COMMIT');return r;}catch(e){db.exec('ROLLBACK');throw e;}}};}
function fixture(t,{age=0,subject='synthetic-owner'}={}){
 const db=new DatabaseSync(':memory:'),production=new DatabaseSync(':memory:');t.after(()=>{db.close();production.close();});
 db.exec(readFileSync(new URL('../customer_control_plane/schema.sql',import.meta.url),'utf8'));
 db.exec(readFileSync(new URL('../customer_control_plane/zitadel_session_broker_candidate.sql',import.meta.url),'utf8'));
 production.exec('CREATE TABLE customers(id TEXT PRIMARY KEY,status TEXT); CREATE TABLE api_keys(id TEXT PRIMARY KEY,customer_id TEXT,key_hash TEXT,status TEXT,label TEXT,expires_at TEXT,revoked_at TEXT)');
 production.prepare('INSERT INTO customers VALUES(?,?)').run(customer,'active');production.prepare('INSERT INTO customers VALUES(?,?)').run(otherCustomer,'active');
 production.prepare('INSERT INTO api_keys VALUES(?,?,?,?,?,?,?)').run('original-key',customer,hash(key),'active','original',null,null);
 production.prepare('INSERT INTO api_keys VALUES(?,?,?,?,?,?,?)').run('other-original-key',otherCustomer,hash(otherKey),'active','original',null,null);
 const store=adapter(db),prod=adapter(production),requests=[];
 const proofEnv={EXISTING_CUSTOMER_PROOF_ADMITTED:'qualified_staging',EXISTING_CUSTOMER_DB:prod};
 const f={db,production,store,prod,requests,proofEnv,proofHook:null};
 f.seed=(sub,delta=0)=>{const raw=randomBytes(32).toString('base64url'),sh=hash(raw),fh=hash(randomBytes(32).toString('hex')),now=Date.now()-delta;
  db.prepare('INSERT INTO customer_idp_flows_v1(state_hash,browser_hash,sealed_payload,created_at_ms,expires_at_ms) VALUES(?,?,?,?,?)').run(fh,'b'.repeat(64),'synthetic-sealed-payload',now-1000,now+300000);
  db.prepare("UPDATE customer_idp_flows_v1 SET status='processing',used_at_ms=? WHERE state_hash=?").run(now,fh);
  db.prepare('INSERT INTO customer_idp_sessions_v1(session_hash,flow_hash,issuer,subject,auth_time_ms,created_at_ms,expires_at_ms) VALUES(?,?,?,?,?,?,?)').run(sh,fh,issuer,sub,now,now,now+300000);
  db.prepare("UPDATE customer_idp_flows_v1 SET status='complete' WHERE state_hash=?").run(fh);
  return {cookie:'__Host-axiom_customer='+raw,hash:sh,subject:sub};};
 f.session=f.seed(subject,age);
 f.env={CUSTOMER_LINK_DB:store,CUSTOMER_LINK_STAGING_ADMITTED:'qualified_staging',EXISTING_CUSTOMER_PROOF_QUALIFIED:'qualified_private_binding',
  EXISTING_CUSTOMER_PROOF:{fetch:async req=>{requests.push({url:req.url,body:await req.clone().text(),headers: [...req.headers.keys()]});await f.proofHook?.(req);return handleExistingCustomerProof(req,proofEnv);}}};
 f.get=(path='/account/link',s=f.session)=>handleExistingCustomerLink(new Request(origin+path,{headers:{cookie:s.cookie}}),f.env);
 f.form=async(s=f.session)=>{const r=await f.get('/account/link',s);assert.equal(r.status,200,await r.clone().text());const html=await r.text();
  return {csrf:html.match(/name="csrf" value="([A-Za-z0-9_-]{43})"/)[1],cookie:r.headers.get('set-cookie').split(';')[0],html};};
 f.post=(form,credential=key,{s=f.session,originHeader=origin,patch={},headers={},raw}={})=>{
  const data=new URLSearchParams({csrf:form.csrf,consent:'link_existing_account_v1',musitu_account_key:credential,...patch});
  return handleExistingCustomerLink(new Request(origin+'/account/link',{method:'POST',headers:{cookie:s.cookie+'; '+form.cookie,origin:originHeader,'content-type':'application/x-www-form-urlencoded',...headers},body:raw??data.toString()}),f.env);};
 f.count=table=>db.prepare('SELECT count(*) n FROM '+table).get().n;
 return f;
}
test('fresh MFA-backed session and original account key link the same existing UUID without production writes',async t=>{
 const f=fixture(t),form=await f.form(),r=await f.post(form);assert.equal(r.status,303,await r.clone().text());assert.equal(r.headers.get('location'),origin+'/account');
 const profile=await f.get('/account');assert.equal(profile.status,200);const html=await profile.text();assert.match(html,/Existing Axiom account linked/);assert.ok(html.includes(customer));
 assert.equal(f.count('canonical_customer_links'),1);assert.equal(f.count('tenants'),1);assert.equal(f.production.prepare('SELECT count(*) n FROM customers').get().n,2);
 assert.equal(f.production.prepare('SELECT count(*) n FROM api_keys').get().n,2);
 const stored=JSON.stringify(f.db.prepare('SELECT * FROM canonical_customer_links').all());for(const secret of [key,hash(key),form.csrf])assert.ok(!stored.includes(secret));
 for(const req of f.requests){assert.ok(!req.body.includes(key));assert.ok(!req.headers.includes('cookie'));assert.ok(!req.headers.includes('authorization'));}
 const api=await (await f.get('/v1/customer/identity')).json();assert.equal(api.customer_id,customer);assert.equal(api.scope,'staging_account_identity');assert.equal(api.release_qualified,false);
});
test('credential form has host-only strict CSRF, explicit consent and no identity selector',async t=>{
 const f=fixture(t),form=await f.form();assert.match(form.html,/Link my existing account/);assert.match(form.html,/type="password" autocomplete="off"/);
 for(const field of ['customer_id','tenant_id','role','email'])assert.ok(!form.html.includes('name="'+field+'"'));
 const r=await f.get();assert.match(r.headers.get('set-cookie'),/Path=\/; Secure; HttpOnly; SameSite=Strict; Max-Age=/);assert.ok(!r.headers.get('set-cookie').includes('Domain='));
 assert.match(r.headers.get('content-security-policy'),/form-action 'self'/);assert.equal(r.headers.get('cache-control'),'no-store');
});
test('absent, expired and revoked sign-ins never reach key verification',async t=>{
 for(const kind of ['absent','expired','revoked']){const f=fixture(t,{age:kind==='expired'?310000:0});if(kind==='absent')f.session.cookie='';
  if(kind==='revoked')f.db.prepare("UPDATE customer_idp_sessions_v1 SET status='revoked',session_version=session_version+1").run();
  const r=await f.get();assert.equal(r.status,303);assert.equal(r.headers.get('location'),origin+'/auth/start');assert.equal(f.requests.length,0);assert.equal(f.count('canonical_customer_links'),0);
 }
});
test('wrong key, expired legacy key and suspended customer create no stage identity or mapping',async t=>{
 for(const kind of ['wrong','expired','suspended']){const f=fixture(t),form=await f.form();
  if(kind==='expired')f.production.prepare('UPDATE api_keys SET expires_at=?').run(new Date(Date.now()-1000).toISOString());
  if(kind==='suspended')f.production.exec("UPDATE customers SET status='suspended'");
  const r=await f.post(form,kind==='wrong'?'synthetic-wrong-account-key-000000000':key);assert.equal(r.status,403);
  for(const table of ['identities','tenants','memberships','canonical_customer_links'])assert.equal(f.count(table),0);
  assert.ok(!(await r.text()).includes(key));
 }
});
test('CSRF, origin, consent, duplicate fields and browser-selected account metadata cannot create a link',async t=>{
 const f=fixture(t),form=await f.form();
 const cases=[{originHeader:'https://evil.invalid'},{patch:{csrf:'x'.repeat(43)}},{patch:{consent:'no'}},{patch:{customer_id:customer}},{patch:{role:'owner'}},
  {raw:new URLSearchParams({csrf:form.csrf,consent:'link_existing_account_v1',musitu_account_key:key}).toString()+'&csrf='+form.csrf},
  {headers:{'sec-fetch-site':'cross-site'}},{headers:{'content-type':'application/json'}}];
 for(const options of cases){assert.equal((await f.post(form,key,options)).status,403);}
 assert.equal(f.count('canonical_customer_links'),0);assert.equal(f.requests.length,0);
});
test('duplicate session credentials, bearer credentials and stale service admission are denied',async t=>{
 const f=fixture(t),form=await f.form();
 assert.equal((await f.post(form,key,{headers:{cookie:f.session.cookie+'; '+f.session.cookie+'; '+form.cookie}})).status,401);
 assert.equal((await f.post(form,key,{headers:{authorization:'Bearer synthetic-credential'}})).status,401);
 delete f.env.EXISTING_CUSTOMER_PROOF_QUALIFIED;assert.equal((await f.get()).status,503);assert.equal(f.requests.length,0);
});
test('canonical account collision cannot bind another subject or leave an orphan workspace',async t=>{
 const f=fixture(t);assert.equal((await f.post(await f.form())).status,303);
 const other=f.seed('another-synthetic-person'),form=await f.form(other);assert.equal((await f.post(form,key,{s:other})).status,403);
 for(const table of ['identities','tenants','memberships','canonical_customer_links'])assert.equal(f.count(table),1);
});
test('replays are idempotent and cannot switch an existing mapping to a different account',async t=>{
 const f=fixture(t),form=await f.form();assert.equal((await f.post(form)).status,303);assert.equal((await f.post(form)).status,303);
 assert.equal((await f.post(form,otherKey)).status,403);assert.equal(f.count('canonical_customer_links'),1);
 assert.equal(f.db.prepare('SELECT customer_id FROM canonical_customer_links').get().customer_id,customer);
});
test('concurrent valid requests create one mapping and one workspace',async t=>{
 const f=fixture(t),form=await f.form();const out=await Promise.all([f.post(form),f.post(form)]);
 assert.deepEqual(out.map(r=>r.status),[303,303]);for(const table of ['identities','tenants','memberships','canonical_customer_links'])assert.equal(f.count(table),1);
});
test('revoked canonical link or membership cannot be silently reactivated',async t=>{
 for(const action of ["UPDATE canonical_customer_links SET status='revoked'","UPDATE memberships SET status='revoked'","UPDATE tenants SET status='suspended'"]){
  const f=fixture(t),form=await f.form();assert.equal((await f.post(form)).status,303);f.db.exec(action);
  assert.equal((await f.post(form)).status,403);assert.equal((await f.get('/account')).status,403);assert.equal(f.count('canonical_customer_links'),1);
 }
});
test('preexisting unlinked identity requires review instead of guessing a tenant or role',async t=>{
 const f=fixture(t),form=await f.form();f.db.prepare('INSERT INTO identities VALUES(?,?,?)').run('historical-identity',issuer,f.session.subject);
 assert.equal((await f.post(form)).status,403);assert.equal(f.count('canonical_customer_links'),0);assert.equal(f.count('tenants'),0);
});
test('session revocation before D1 commit aborts the entire new mapping transaction',async t=>{
 const f=fixture(t),form=await f.form(),batch=f.store.batch;
 f.store.batch=async statements=>{f.db.prepare("UPDATE customer_idp_sessions_v1 SET status='revoked',session_version=session_version+1").run();return batch(statements);};
 assert.equal((await f.post(form)).status,403);for(const table of ['identities','tenants','memberships','canonical_customer_links'])assert.equal(f.count(table),0);
});
test('failed proof recheck revokes an unexposed mapping instead of reporting success',async t=>{
 const f=fixture(t),form=await f.form();let calls=0;
 f.proofHook=async req=>{if(req.url.endsWith('/prove')&&++calls===2)f.production.exec("UPDATE api_keys SET status='revoked',revoked_at='2026-12-03T00:00:00Z'");};
 assert.equal((await f.post(form)).status,403);assert.equal(f.count('canonical_customer_links'),1);
 assert.equal(f.db.prepare('SELECT status FROM canonical_customer_links').get().status,'revoked');assert.equal((await f.get('/account')).status,403);
});
test('post-persistence session revocation also contains the newly created mapping',async t=>{
 const f=fixture(t),form=await f.form();let calls=0;
 f.proofHook=async req=>{if(req.url.endsWith('/prove')&&++calls===2)f.db.prepare("UPDATE customer_idp_sessions_v1 SET status='revoked',session_version=session_version+1").run();};
 assert.equal((await f.post(form)).status,403);assert.equal(f.db.prepare('SELECT status FROM canonical_customer_links').get().status,'revoked');
});
test('lost D1 response resolves only from exact committed mapping and a fresh authority recheck',async t=>{
 const f=fixture(t),form=await f.form(),batch=f.store.batch;f.store.batch=async statements=>{await batch(statements);throw Error('synthetic-lost-response');};
 assert.equal((await f.post(form)).status,303);assert.equal(f.count('canonical_customer_links'),1);assert.equal((await f.get('/account')).status,200);
});
test('account suspension in the production authority denies subsequent profile access',async t=>{
 const f=fixture(t);assert.equal((await f.post(await f.form())).status,303);f.production.exec("UPDATE customers SET status='suspended'");
 assert.equal((await f.get('/account')).status,403);assert.equal((await f.get('/v1/customer/identity')).status,403);
});
test('substituted or stale private proof and provider redirect never create a mapping',async t=>{
 for(const kind of ['challenge','binding','customer','stale','extra','redirect']){const f=fixture(t),form=await f.form(),fetch=f.env.EXISTING_CUSTOMER_PROOF.fetch;
  f.env.EXISTING_CUSTOMER_PROOF.fetch=async req=>{if(kind==='redirect')return new Response(null,{status:302,headers:{location:'https://evil.invalid'}});
   const r=await fetch(req),p=await r.json();if(kind==='challenge')p.challenge='0'.repeat(64);if(kind==='binding')p.session_binding_sha256='0'.repeat(64);
   if(kind==='customer')p.customer_id='browser-selected-invalid';if(kind==='stale')p.expires_at_ms=Date.now()-1;if(kind==='extra')p.role='owner';return Response.json(p);};
  assert.equal((await f.post(form)).status,403);assert.equal(f.count('canonical_customer_links'),0);
 }
});
