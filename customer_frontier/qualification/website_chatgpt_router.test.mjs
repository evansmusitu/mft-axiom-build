import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createHash,webcrypto} from 'node:crypto';
import router from '../../auth/new_signup_oauth_router_candidate.mjs';
import published from '../../auth/continuity/published_oauth_20260909.mjs';
import {authorizeCanonicalMCP} from '../../auth/canonical_mcp_authorization_candidate.mjs';
import {signupContinuity,auth,portal,redirect,resource,verifier,nonce,input,cookie,hash,publicJwk} from './website_chatgpt_fixture.mjs';
const query=()=>new URLSearchParams({response_type:'code',client_id:'existing-chatgpt-client',redirect_uri:redirect,resource,scope:'openid email axiom.execute',state:'S'.repeat(32),code_challenge:createHash('sha256').update(verifier).digest('base64url'),code_challenge_method:'S256',nonce});
const cb=async r=>{assert.equal(r.status,200,await r.clone().text());return new URL(/data-oauth-callback="([^"]+)"/.exec(await r.text())[1].replaceAll('&amp;','&'));};
for(const [locale,clientNonce] of [['en-US',null],['fr-CA fr en',nonce]])test('ui_locales '+locale+' preserves canonical consent and signed code flow '+(clientNonce?'with nonce':'without optional nonce'),async t=>{
 const f=await signupContinuity(t,{oidc:true,oauthWorker:router,websiteChoice:true});await f.signup();const q=query();q.set('account_mode','website');q.set('ui_locales',locale);if(clientNonce===null)q.delete('nonce');
 const started=await f.fetch(new Request(auth+'/oauth/authorize?'+q));assert.equal(started.status,200,await started.clone().text());const page=await started.text(),href=/href="([^"]+)"/.exec(page)[1],h={href,id:new URL(href).searchParams.get('handoff'),oauthCookie:cookie(started,'__Host-axiom_oauth_flow')};
 const consent=await f.consent(h),approved=await f.approve(h,consent);assert.equal(approved.status,200);const dest=await cb(await f.complete(h,await approved.text()));assert.equal(dest.searchParams.get('state'),'S'.repeat(32));
 const response=await f.exchange(dest.searchParams.get('code'));assert.equal(response.status,200,await response.clone().text());const tok=await response.json(),parts=tok.id_token.split('.'),claims=JSON.parse(Buffer.from(parts[1],'base64url'));
 const key=await webcrypto.subtle.importKey('jwk',publicJwk,{name:'RSASSA-PKCS1-v1_5',hash:'SHA-256'},false,['verify']);assert.equal(await webcrypto.subtle.verify('RSASSA-PKCS1-v1_5',key,Buffer.from(parts[2],'base64url'),Buffer.from(parts[0]+'.'+parts[1])),true);
 assert.equal(claims.sub,hash(auth+'\n'+f.identity.customer_id));assert.equal(claims.email_verified,true);assert.equal(claims.nonce,clientNonce??undefined);assert.equal((await (await f.userinfo(tok.access_token)).json()).sub,claims.sub);
 const link=f.prod._sqlite.prepare('SELECT customer_id,tenant_id FROM oauth_identity_token_links').get();assert.equal(link.customer_id,f.identity.customer_id);assert.equal(link.tenant_id,f.identity.tenant_id);
});
for(const [name,value] of [['ui_locales','fr'],['client_id','other-client'],['code_challenge','X'.repeat(43)],['state','other-state'],['customer_id','historical-customer'],['prompt','none']])test('ui_locales compatibility still rejects ambiguous or unsupported '+name,async t=>{
 const f=await signupContinuity(t,{oidc:true,oauthWorker:router,websiteChoice:true}),q=query();q.set('account_mode','website');q.set('ui_locales','en-US');q.append(name,value);
 const response=await f.fetch(new Request(auth+'/oauth/authorize?'+q));assert.equal(response.status,400);assert.equal(f.prod._sqlite.prepare('SELECT count(*) n FROM oauth_authorization_flows').get().n,0);assert.equal(f.stage._sqlite.prepare('SELECT count(*) n FROM oauth_signup_handoffs_v1').get().n,0);assert.equal(f.prod._sqlite.prepare('SELECT count(*) n FROM oauth_identity_links').get().n,0);
});
test('retained issuer source is byte-exact to the deployed published blob',()=>{
 const b=readFileSync(new URL('../../auth/continuity/published_oauth_20260909.mjs',import.meta.url));assert.equal(createHash('sha1').update(Buffer.concat([Buffer.from('blob '+b.length+'\0'),b])).digest('hex'),'8ba0dbc1b6dd1533c6c26bff23991429e03a71a5');
});
test('existing registered client and account-key flow retains signed ID tokens and mobile callback while offering website sign-in',async t=>{
 const f=await signupContinuity(t,{oidc:true,oauthWorker:router});const start=await f.fetch(new Request(auth+'/oauth/authorize?'+query())),page=await start.text();assert.equal(start.status,200);assert.match(page,/Sign in with your AXIOM website account/);assert.match(page,/name="flow_nonce"/);
 const accepted=await f.fetch(new Request(auth+'/oauth/authorize',{method:'POST',headers:{'content-type':'application/x-www-form-urlencoded'},body:new URLSearchParams({flow_id:input(page,'flow_id'),flow_nonce:input(page,'flow_nonce'),musitu_account_key:' \u200esynthetic-legacy-key\u200e '})}));
 const dest=await cb(accepted),response=await f.exchange(dest.searchParams.get('code'));assert.equal(response.status,200,await response.clone().text());const tok=await response.json();assert.ok(tok.id_token);
 const p=JSON.parse(Buffer.from(tok.id_token.split('.')[1],'base64url'));assert.equal(p.sub,hash(auth+'\nhistorical-customer'));assert.equal(p.nonce,nonce);
 const fresh=await f.refresh(tok.refresh_token);assert.equal(fresh.status,200);assert.equal(f.prod._sqlite.prepare('SELECT count(*) n FROM oauth_signup_flow_routes_v1').get().n,0);
});
test('website choice routes code, refresh and UserInfo through canonical checks; unavailable qualification cannot downgrade them',async t=>{
 const f=await signupContinuity(t,{oidc:true,oauthWorker:router,websiteChoice:true}),a=await f.approved(),dest=await cb(await f.complete(a.h,a.html));
 const exchanged=await f.exchange(dest.searchParams.get('code'));assert.equal(exchanged.status,200,await exchanged.clone().text());const tok=await exchanged.json();assert.ok(tok.id_token);assert.equal((await f.userinfo(tok.access_token)).status,200);
 delete f.env.OAUTH_NEW_SIGNUP_QUALIFIED;assert.equal((await f.userinfo(tok.access_token)).status,503);assert.equal((await f.refresh(tok.refresh_token)).status,503);
 f.env.OAUTH_NEW_SIGNUP_QUALIFIED='qualified_private_binding';assert.equal((await f.refresh(tok.refresh_token)).status,200);
});
test('account-key form cannot bypass a website-marked flow even with its correct browser nonce',async t=>{
 const f=await signupContinuity(t,{oidc:true,oauthWorker:router,websiteChoice:true});await f.signup();const h=await f.start(),flow=f.prod._sqlite.prepare('SELECT * FROM oauth_authorization_flows ORDER BY rowid DESC LIMIT 1').get();
 const r=await f.fetch(new Request(auth+'/oauth/authorize',{method:'POST',headers:{'content-type':'application/x-www-form-urlencoded',cookie:h.oauthCookie+'; musitu_oauth_flow='+h.oauthCookie.split('=')[1]},body:new URLSearchParams({flow_id:flow.id,flow_nonce:h.oauthCookie.split('=')[1],musitu_account_key:'synthetic-legacy-key'})}));
 assert.equal(r.status,401);assert.equal(f.prod._sqlite.prepare('SELECT count(*) n FROM oauth_authorization_codes').get().n,0);
});
for(const [label,sql] of [['reservation',"UPDATE customer_signup_reservations_v1 SET status='revoked'"],['canonical membership',"UPDATE memberships SET status='revoked'"],['canonical mapping',"UPDATE canonical_customer_links SET status='revoked'"]])test(label+' revocation after issuance denies refresh and UserInfo',async t=>{
 const f=await signupContinuity(t,{oidc:true,oauthWorker:router,websiteChoice:true}),a=await f.approved(),dest=await cb(await f.complete(a.h,a.html)),tok=await (await f.exchange(dest.searchParams.get('code'))).json();
 f.stage._sqlite.exec(sql);assert.equal((await f.userinfo(tok.access_token)).status,401);assert.equal((await f.refresh(tok.refresh_token)).status,400);
});
test('new customer email change cannot inherit the previous verified-email assertion',async t=>{
 const f=await signupContinuity(t,{oidc:true,oauthWorker:router,websiteChoice:true}),a=await f.approved(),dest=await cb(await f.complete(a.h,a.html)),tok=await (await f.exchange(dest.searchParams.get('code'))).json();
 f.prod._sqlite.prepare("UPDATE customers SET email='changed@example.test' WHERE id=?").run(f.identity.customer_id);assert.equal((await f.userinfo(tok.access_token)).status,401);assert.equal((await f.refresh(tok.refresh_token)).status,400);
});
test('public metadata, existing client and JWKS contract remains that of the retained issuer',async t=>{
 const f=await signupContinuity(t,{oidc:true,oauthWorker:router});for(const path of ['/.well-known/openid-configuration','/.well-known/oauth-authorization-server','/.well-known/jwks.json','/health']){
  const a=await f.fetch(new Request(auth+path)),b=await published.fetch(new Request(auth+path),f.env);assert.equal(a.status,b.status);assert.deepEqual(await a.json(),await b.json());
 }
});
test('separately gated MCP identity check resolves the same website tenant without invoking execution',async t=>{
 const f=await signupContinuity(t,{oidc:true,oauthWorker:router,websiteChoice:true}),a=await f.approved(),dest=await cb(await f.complete(a.h,a.html)),tok=await (await f.exchange(dest.searchParams.get('code'))).json();
 const request=new Request(resource+'/mcp',{headers:{authorization:'Bearer '+tok.access_token}}),env={...f.env,OAUTH_REQUIRE_IDENTITY_LINK:'new_signup'};
 assert.deepEqual(await authorizeCanonicalMCP(request,env),{ok:false});env.MCP_CANONICAL_QUALIFIED='qualified_private_binding';
 assert.deepEqual(await authorizeCanonicalMCP(request,env),{ok:true,customer_id:f.identity.customer_id,tenant_id:f.identity.tenant_id});
 f.stage._sqlite.exec("UPDATE customer_signup_reservations_v1 SET status='revoked'");assert.deepEqual(await authorizeCanonicalMCP(request,env),{ok:false});
});
test('asynchronous database failure becomes a bounded public refusal without leaking internal errors',async t=>{
 const f=await signupContinuity(t,{oidc:true,oauthWorker:router,websiteChoice:true});f.prod.batch=async()=>{throw Error('SYNTHETIC_PRIVATE_DATABASE_FAILURE');};
 const q=query();q.set('account_mode','website');let r;
 await assert.doesNotReject(async()=>{r=await f.fetch(new Request(auth+'/oauth/authorize?'+q));});
 assert.equal(r.status,503);assert.doesNotMatch(await r.text(),/SYNTHETIC_PRIVATE|DATABASE_FAILURE/);
 assert.equal(f.prod._sqlite.prepare('SELECT count(*) n FROM oauth_authorization_flows').get().n,0);
});
