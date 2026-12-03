// Real local SQLite/D1 contract, synthetic identities only.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createHash,randomBytes} from 'node:crypto';
import {openTestDB} from '../customer_control_plane/sqlite_d1_test_adapter.mjs';
import {handleNewCustomerAccount,NEW_CUSTOMER_ORIGIN as origin,NEW_CUSTOMER_ISSUER as issuer} from '../customer_control_plane/new_customer_accounts_candidate.mjs';
import {handleNewCustomerIdentityBrowser} from '../customer_control_plane/new_customer_identity_candidate.mjs';
const hash=s=>createHash('sha256').update(s).digest('hex');
function fixture(t){
 const db=openTestDB(new URL('../customer_control_plane/schema.sql',import.meta.url));db._sqlite.exec(readFileSync(new URL('../customer_control_plane/new_customer_accounts_candidate.sql',import.meta.url),'utf8'));
 const prod=openTestDB(new URL('./fixtures/new_customer_authority_observed_20261203.sql',import.meta.url));t.after(()=>{db.close();prod.close();});
 prod._sqlite.prepare("INSERT INTO customers(id,email,name,plan,status) VALUES('historical-customer','older@example.test','Historical owner','enterprise','active')").run();
 const raw=randomBytes(32).toString('base64url'),sh=hash(raw),fh=hash(randomBytes(32).toString('hex')),now=Date.now();
 db._sqlite.prepare('INSERT INTO customer_signup_flows_v1(state_hash,browser_hash,sealed_payload,created_at_ms,expires_at_ms) VALUES(?,?,?,?,?)').run(fh,'b'.repeat(64),'synthetic-sealed',now-1000,now+900000);
 db._sqlite.prepare("UPDATE customer_signup_flows_v1 SET status='processing',used_at_ms=?").run(now);
 db._sqlite.prepare('INSERT INTO customer_signup_sessions_v1(session_hash,flow_hash,issuer,subject,verified_email,auth_time_ms,created_at_ms,expires_at_ms) VALUES(?,?,?,?,?,?,?,?)').run(sh,fh,issuer,'synthetic-new-owner','new@example.test',now,now,now+300000);
 db._sqlite.prepare("UPDATE customer_signup_flows_v1 SET status='complete'").run();
 const env={NEW_CUSTOMER_STAGE_DB:db,NEW_CUSTOMER_ACCOUNT_DB:prod,NEW_CUSTOMER_STAGING_ADMITTED:'qualified_staging'},session='__Host-axiom_signup='+raw;
 const f={db,prod,env,session,hash:sh};
 f.get=(path='/account/setup',headers={})=>handleNewCustomerAccount(new Request(origin+path,{headers:{cookie:session,...headers}}),env);
 f.form=async()=>{const r=await f.get();assert.equal(r.status,200,await r.clone().text());const html=await r.text();return {csrf:html.match(/name="csrf" value="([A-Za-z0-9_-]{43})"/)[1],cookie:r.headers.get('set-cookie').split(';')[0],html};};
 f.post=(form,patch={},headers={})=>handleNewCustomerAccount(new Request(origin+'/account/setup',{method:'POST',headers:{origin,'content-type':'application/x-www-form-urlencoded',cookie:session+'; '+form.cookie,...headers},body:new URLSearchParams({csrf:form.csrf,consent:'create_new_account_20261203_v1',...patch})}),env);
 f.count=(table,store=db)=>store._sqlite.prepare('SELECT count(*) n FROM '+table).get().n;
 return f;
}
test('verified identity and explicit consent create one new UUID and workspace without altering a historical account',async t=>{
 const f=fixture(t),before=f.prod._sqlite.prepare("SELECT * FROM customers WHERE id='historical-customer'").get(),form=await f.form();
 assert.doesNotMatch(form.html,/type="password"|musitu_account_key|name="email"|name="customer_id"/);
 const r=await f.post(form);assert.equal(r.status,303,await r.clone().text());assert.equal(f.count('customers',f.prod),2);assert.equal(f.count('api_keys',f.prod),0);
 assert.deepEqual(f.prod._sqlite.prepare("SELECT * FROM customers WHERE id='historical-customer'").get(),before);
 const p=await (await f.get('/v1/customer/identity')).json();assert.match(p.customer_id,/^[0-9a-f-]{36}$/);assert.equal(p.role,'owner');assert.equal(p.release_qualified,false);
 assert.equal(f.prod._sqlite.prepare('SELECT plan FROM customers WHERE id=?').get(p.customer_id).plan,'developer');assert.equal(f.count('canonical_customer_links'),1);
});
test('new signup rejects cross-origin, missing consent, duplicate fields and browser-selected authority',async t=>{
 const f=fixture(t),form=await f.form();for(const [patch,headers] of [[{}, {origin:'https://evil.invalid'}],[{}, {origin:'null'}],[{}, {origin:''}],[{consent:'no'},{}],[{customer_id:'historical-customer'},{}],[{role:'admin'},{}],[{email:'older@example.test'},{}],[{csrf:'X'.repeat(43)},{}],[{}, {'sec-fetch-site':'cross-site'}]]){
  assert.equal((await f.post(form,patch,headers)).status,403);
 }assert.equal(f.count('customers',f.prod),1);assert.equal(f.count('customer_signup_reservations_v1'),0);
});
test('concurrent retries create one reservation, customer and canonical mapping',async t=>{
 const f=fixture(t),form=await f.form();const out=await Promise.all([f.post(form),f.post(form),f.post(form)]);assert.deepEqual(out.map(x=>x.status),[303,303,303]);
 assert.equal(f.count('customers',f.prod),2);for(const table of ['identities','tenants','memberships','canonical_customer_links','customer_signup_reservations_v1'])assert.equal(f.count(table),1);
});
test('an already registered email cannot claim, update or reset its old customer',async t=>{
 const f=fixture(t);f.prod._sqlite.exec("INSERT INTO customers(id,email,plan) VALUES('another-old-customer','NEW@EXAMPLE.TEST','enterprise')");
 assert.equal((await f.post(await f.form())).status,409);assert.equal(f.count('customers',f.prod),2);assert.equal(f.count('canonical_customer_links'),0);
 assert.equal(f.prod._sqlite.prepare("SELECT plan FROM customers WHERE id='another-old-customer'").get().plan,'enterprise');
});
test('a preexisting identity is never silently rebound to a newly created customer',async t=>{
 const f=fixture(t);f.db._sqlite.prepare('INSERT INTO identities VALUES(?,?,?)').run('historical-identity',issuer,'synthetic-new-owner');
 assert.equal((await f.post(await f.form())).status,409);assert.equal(f.count('customers',f.prod),1);assert.equal(f.count('canonical_customer_links'),0);
});
test('failed customer insert leaves a resumable reservation and no active mapping',async t=>{
 const f=fixture(t),form=await f.form();f.prod._sqlite.exec("CREATE TRIGGER fail_insert BEFORE INSERT ON customers BEGIN SELECT RAISE(ABORT,'synthetic failure'); END");
 assert.equal((await f.post(form)).status,503);assert.equal(f.count('canonical_customer_links'),0);assert.equal(f.count('customers',f.prod),1);
 f.prod._sqlite.exec('DROP TRIGGER fail_insert');assert.equal((await f.post(form)).status,303);assert.equal(f.count('customers',f.prod),2);
});
test('session revocation at the final staging transaction aborts every workspace insert',async t=>{
 const f=fixture(t),form=await f.form();f.db._sqlite.exec("CREATE TRIGGER revoke_at_insert BEFORE INSERT ON tenants BEGIN UPDATE customer_signup_sessions_v1 SET status='revoked',session_version=session_version+1; END");
 assert.equal((await f.post(form)).status,503);for(const table of ['tenants','identities','memberships','canonical_customer_links'])assert.equal(f.count(table),0);
 // The separately committed customer remains reserved; no credential or access
 // was granted. This is the explicit cross-database failure boundary.
 assert.equal(f.count('customers',f.prod),2);assert.equal(f.db._sqlite.prepare('SELECT status FROM customer_signup_reservations_v1').get().status,'prepared');
});
test('production suspension and canonical revocation deny profile access and cannot self-reactivate',async t=>{
 for(const kind of ['customer','link']){const f=fixture(t),form=await f.form();assert.equal((await f.post(form)).status,303);
  if(kind==='customer')f.prod._sqlite.exec("UPDATE customers SET status='suspended' WHERE email='new@example.test'");else f.db._sqlite.exec("UPDATE canonical_customer_links SET status='revoked'");
  assert.equal((await f.get('/account')).status,409);assert.equal((await f.post(form)).status,409);assert.equal(f.count('customers',f.prod),2);
 }
});
test('real durable logout denies the previous session after sign-out',async t=>{
 const f=fixture(t);assert.equal((await f.post(await f.form())).status,303);
 const out=await handleNewCustomerIdentityBrowser(new Request(origin+'/auth/logout',{method:'POST',headers:{origin,cookie:f.session}}),f.env);
 assert.equal(out.status,303);assert.equal((await f.get('/account')).status,303);
 assert.throws(()=>f.db._sqlite.exec("UPDATE customer_signup_sessions_v1 SET status='active'"),/revocation_terminal/);
});
test('unadmitted service and a missing or duplicate session cannot create customers',async t=>{
 const f=fixture(t),form=await f.form();assert.equal((await f.post(form,{}, {cookie:''})).status,401);assert.equal((await f.post(form,{}, {cookie:f.session+'; '+f.session})).status,401);
 delete f.env.NEW_CUSTOMER_STAGING_ADMITTED;assert.equal((await f.get()).status,503);assert.equal(f.count('customers',f.prod),1);
});
