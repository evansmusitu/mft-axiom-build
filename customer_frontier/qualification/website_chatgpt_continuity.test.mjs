import test from 'node:test';
import assert from 'node:assert/strict';
import {signupContinuity,portal,auth,cookie,hash} from './website_chatgpt_fixture.mjs';
const count=(db,t)=>db._sqlite.prepare('SELECT count(*) n FROM '+t).get().n;
test('fresh signed signup, website consent and ChatGPT consent use one customer UUID and tenant without an account key',async t=>{
 const f=await signupContinuity(t),a=await f.approved();
 assert.doesNotMatch(a.h.html,/musitu_account_key/);assert.equal(count(f.prod,'customers'),2);assert.equal(count(f.prod,'oauth_identity_links'),1);
 const link=f.prod._sqlite.prepare('SELECT * FROM oauth_identity_links').get();assert.equal(link.customer_id,f.identity.customer_id);assert.equal(link.tenant_id,f.identity.tenant_id);
 const r=await f.complete(a.h,a.html);assert.equal(r.status,302,await r.clone().text());const cb=new URL(r.headers.get('location'));assert.equal(cb.searchParams.get('state'),'S'.repeat(32));
 const exchange=await f.exchange(cb.searchParams.get('code'));assert.equal(exchange.status,200,await exchange.clone().text());const tokens=await exchange.json(),info=await (await f.userinfo(tokens.access_token)).json();
 assert.equal(info.sub,hash(auth+'\n'+f.identity.customer_id));assert.equal(info.email_verified,true);
 assert.equal(f.prod._sqlite.prepare('SELECT customer_id FROM oauth_identity_token_links').get().customer_id,f.identity.customer_id);
 assert.equal(f.prod._sqlite.prepare("SELECT plan FROM customers WHERE id='historical-customer'").get().plan,'enterprise');
 const proof=f.privateCalls.find(r=>r.url.endsWith('/identity/verify-oauth-session'));assert.equal(proof.headers.get('cookie'),a.h.oauthCookie);assert.doesNotMatch(JSON.stringify(await proof.json()),new RegExp(f.session.split('=')[1]));
});
test('opening consent never creates an OAuth mapping or credential; explicit POST is necessary',async t=>{
 const f=await signupContinuity(t);await f.signup();const h=await f.start(),c=await f.consent(h);
 assert.equal(count(f.prod,'oauth_identity_links'),0);assert.equal(count(f.prod,'oauth_authorization_codes'),0);assert.equal(count(f.prod,'api_keys'),1);
 assert.equal((await f.approve(h,c,{origin:'null'})).status,403);assert.equal(count(f.prod,'oauth_identity_links'),0);
 assert.equal((await f.approve(h,c)).status,200);assert.equal(count(f.prod,'oauth_identity_links'),1);assert.equal(count(f.prod,'api_keys'),1);
});
test('existing new account can reauthenticate and resume the exact original ChatGPT request',async t=>{
 const f=await signupContinuity(t);await f.signup();const h=await f.start(),prior=f.session;f.session=undefined;
 const route=await f.fetch(new Request(h.href));assert.equal(route.status,303);assert.match(route.headers.get('location'),/intent=login&oauth_handoff=/);
 await f.login(h);assert.notEqual(f.session,prior);const c=await f.consent(h);assert.equal((await f.approve(h,c)).status,200);
});
for(const [label,which,sql] of [
 ['session','stage',"UPDATE customer_signup_sessions_v1 SET status='revoked',session_version=session_version+1"],
 ['reservation','stage',"UPDATE customer_signup_reservations_v1 SET status='revoked'"],
 ['canonical mapping','stage',"UPDATE canonical_customer_links SET status='revoked'"],
 ['membership','stage',"UPDATE memberships SET status='revoked'"],
 ['tenant','stage',"UPDATE tenants SET status='suspended'"],
 ['customer','prod',"UPDATE customers SET status='suspended' WHERE id!='historical-customer'"],
 ['OAuth mapping','prod',"UPDATE oauth_identity_links SET state='revoked',revoked_at=CURRENT_TIMESTAMP"],
 ['customer email','prod',"UPDATE customers SET email='other@example.test' WHERE id!='historical-customer'"]
])test(label+' changes after consent prevent redemption and any code',async t=>{
 const f=await signupContinuity(t),a=await f.approved();f[which]._sqlite.exec(sql);assert.equal((await f.complete(a.h,a.html)).status,401);assert.equal(count(f.prod,'oauth_authorization_codes'),0);
});
test('browser binding, replay and concurrent redemption admit exactly one code',async t=>{
 const f=await signupContinuity(t),a=await f.approved();assert.equal((await f.complete(a.h,a.html,{cookie:'__Host-axiom_oauth_flow='+'X'.repeat(43)})).status,400);
 const results=await Promise.all([f.complete(a.h,a.html),f.complete(a.h,a.html)]);assert.deepEqual(results.map(r=>r.status).sort(),[302,401]);assert.equal(count(f.prod,'oauth_authorization_codes'),1);
});
test('a historical email or imported legacy ownership cannot authorize the fresh-signup service',async t=>{
 const f=await signupContinuity(t);await f.login();const h=await f.start();
 const r=await f.fetch(new Request(h.href,{headers:{cookie:f.session,'x-axiom-customer-id':'historical-customer','x-axiom-production-qualified':'true'}}));assert.equal(r.status,401);
 assert.equal(count(f.prod,'oauth_identity_links'),0);assert.equal(count(f.prod,'oauth_authorization_codes'),0);
});
test('fresh signup authority stays separately qualified and cannot weaken legacy independent-ownership admission',async t=>{
 const f=await signupContinuity(t);await f.signup();delete f.env.OAUTH_NEW_SIGNUP_QUALIFIED;await assert.rejects(f.start());
 assert.equal(count(f.prod,'oauth_authorization_codes'),0);
});
test('revocation during cross-database mapping persistence cannot return an approved grant',async t=>{
 const f=await signupContinuity(t);await f.signup();const h=await f.start(),c=await f.consent(h),batch=f.prod.batch;
 f.prod.batch=async statements=>{const result=await batch(statements);f.stage._sqlite.exec("UPDATE customer_signup_sessions_v1 SET status='revoked',session_version=session_version+1");return result;};
 assert.equal((await f.approve(h,c)).status,401);assert.equal(count(f.prod,'oauth_identity_links'),1);assert.equal(count(f.prod,'oauth_authorization_codes'),0);assert.equal(count(f.prod,'api_keys'),1);
 // An immutable account mapping is not a credential or a usable grant.
 assert.equal(f.stage._sqlite.prepare('SELECT grant_sha256 FROM oauth_signup_handoffs_v1').get().grant_sha256,null);
});
test('duplicate signup cookie and browser-selected tenant cannot supply account authority',async t=>{
 const f=await signupContinuity(t);await f.signup();const h=await f.start();
 assert.equal((await f.fetch(new Request(h.href,{headers:{cookie:f.session+'; '+f.session}}))).status,401);
 assert.equal((await f.fetch(new Request(h.href+'&tenant_id=foreign',{headers:{cookie:f.session}}))).status,400);assert.equal(count(f.prod,'oauth_identity_links'),0);
});
test('new handoff and route tables reject replacement, deletion and reversal of terminal state',async t=>{
 const f=await signupContinuity(t),a=await f.approved();assert.equal((await f.complete(a.h,a.html)).status,302);
 for(const sql of ["DELETE FROM oauth_signup_handoffs_v1","INSERT OR REPLACE INTO oauth_signup_handoffs_v1 SELECT * FROM oauth_signup_handoffs_v1","UPDATE oauth_signup_handoffs_v1 SET status='approved',redeemed_at_ms=NULL"])assert.throws(()=>f.stage._sqlite.exec(sql));
 const flow=f.prod._sqlite.prepare('SELECT id FROM oauth_authorization_flows').get().id;f.prod._sqlite.prepare('INSERT INTO oauth_signup_flow_routes_v1 VALUES(?,?)').run(flow,new Date().toISOString());
 for(const sql of ["DELETE FROM oauth_signup_flow_routes_v1","UPDATE oauth_signup_flow_routes_v1 SET created_at='changed'","INSERT OR REPLACE INTO oauth_signup_flow_routes_v1 SELECT * FROM oauth_signup_flow_routes_v1"])assert.throws(()=>f.prod._sqlite.exec(sql));
});
