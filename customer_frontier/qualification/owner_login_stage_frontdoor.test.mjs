import test from 'node:test';
import assert from 'node:assert/strict';
import worker from './owner_login_stage_frontdoor_candidate.mjs';
import {ZITADEL_STAGING as idp} from '../customer_control_plane/zitadel_provider_tokens_candidate.mjs';
const origin='https://axiom-customer-staging.mftintelligence.com';
const active=fetch=>({CUSTOMER_IDP_STAGING_ADMITTED:'qualified_staging',CUSTOMER_IDP_ROUTE_ADMITTED:'qualified_private_binding',CUSTOMER_IDP_BROWSER:{fetch}});
const cookie='__Host-axiom_customer='+'S'.repeat(43)+'; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=299';
test('public landing cannot claim sign-in or customer ownership',async()=>{
 const r=await worker.fetch(new Request(origin+'/'),{}),text=await r.text();
 assert.equal(r.status,200);assert(text.includes('href="/auth/start"'));assert(!text.includes('Identity sign-in complete'));
 const api=await worker.fetch(new Request(origin+'/v1/customer/me'),{});
 assert.equal(api.status,503);assert.equal((await api.json()).release_qualified,false);
});
test('missing private admission never renders a callback success page',async()=>{
 const r=await worker.fetch(new Request(origin+'/auth/callback?code=forged&state=forged'),{});
 assert.equal(r.status,503);assert(!(await r.text()).includes('Identity sign-in complete'));
});
test('only the validated private callback can acknowledge identity, with ownership still pending',async()=>{
 const env=active(async()=>new Response(null,{status:303,headers:{location:origin+'/','set-cookie':cookie}}));
 const r=await worker.fetch(new Request(origin+'/auth/callback?code=PRIVATE_CODE&state=PRIVATE_STATE'),env),text=await r.text();
 assert.equal(r.status,200);assert(text.includes('Identity sign-in complete'));
 assert(text.includes('Ownership of your Axiom account must still be verified'));
 assert(text.includes('history.replaceState(null,"","/")'));
 assert(!text.includes('PRIVATE_CODE'));assert(!text.includes('PRIVATE_STATE'));
 assert.equal(r.headers.get('set-cookie'),cookie);assert.equal(r.headers.get('referrer-policy'),'no-referrer');
});
test('unvalidated private redirects cannot create a sign-in-success page',async()=>{
 const env=active(async()=>new Response(null,{status:303,headers:{location:'https://example.invalid/','set-cookie':cookie}}));
 const r=await worker.fetch(new Request(origin+'/auth/callback'),env);
 assert.equal(r.status,502);assert(!(await r.text()).includes('Identity sign-in complete'));
});
test('private sign-in errors remain errors and cannot reflect provider values',async()=>{
 const env=active(async()=>new Response('PRIVATE_PROVIDER_VALUE',{status:401}));
 const r=await worker.fetch(new Request(origin+'/auth/callback'),env),text=await r.text();
 assert.equal(r.status,401);assert(!text.includes('PRIVATE_PROVIDER_VALUE'));assert(!text.includes('Identity sign-in complete'));
});
test('the exact registered IdP authorization flow remains a validated redirect',async()=>{
 const dest=new URL(idp.issuer+'/oauth/v2/authorize');dest.search=new URLSearchParams({client_id:idp.client_id,redirect_uri:idp.redirect_uri,response_type:'code',scope:'openid email',state:'S'.repeat(43),nonce:'N'.repeat(43),code_challenge:'C'.repeat(43),code_challenge_method:'S256',max_age:'300'});
 const env=active(async()=>new Response(null,{status:303,headers:{location:dest.href,'set-cookie':'__Host-axiom_login='+'B'.repeat(43)+'; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=300'}}));
 const r=await worker.fetch(new Request(origin+'/auth/start'),env);assert.equal(r.status,303);
 dest.searchParams.set('prompt','login');assert.equal(r.headers.get('location'),dest.href);
});
test('another origin cannot reach sign-in, callbacks or customer APIs',async()=>{
 for(const path of ['/','/auth/start','/auth/callback','/v1/customer/me']){
  const r=await worker.fetch(new Request('https://example.invalid'+path),active(()=>{throw Error('must not call');}));assert.equal(r.status,404);
 }
});
