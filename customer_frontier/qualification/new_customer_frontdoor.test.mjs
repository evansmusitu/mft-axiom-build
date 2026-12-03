import test from 'node:test';
import assert from 'node:assert/strict';
import publicWorker from './new_customer_frontdoor_candidate.mjs';
import {ZITADEL_STAGING as IDP} from '../customer_control_plane/new_customer_idp_tokens_candidate.mjs';
const origin='https://axiom-customer-staging.mftintelligence.com';
const env=fetch=>({NEW_CUSTOMER_ROUTE_ADMITTED:'qualified_private_binding',NEW_CUSTOMER_BROWSER:{fetch}});
const auth=(prompt='create')=>IDP.issuer+'/oauth/v2/authorize?'+new URLSearchParams({client_id:IDP.client_id,redirect_uri:IDP.redirect_uri,response_type:'code',scope:'openid email urn:zitadel:iam:org:id:'+IDP.organization_id,
 state:'S'.repeat(43),nonce:'N'.repeat(43),code_challenge:'C'.repeat(43),code_challenge_method:'S256',max_age:'300',prompt});
const cookie='__Host-axiom_signup_flow='+'B'.repeat(43)+'; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=900';
test('customer landing offers new registration and sign-in without legacy-key instructions',async()=>{const r=await publicWorker.fetch(new Request(origin+'/'),{}),html=await r.text();assert.equal(r.status,200);assert.match(html,/Create account/);assert.match(html,/intent=register/);assert.ok(!html.includes('account key'));});
test('public registration preserves only fixed IdP destination and exact new flow cookie',async()=>{
 const r=await publicWorker.fetch(new Request(origin+'/auth/start?intent=register'),env(()=>new Response('private',{status:303,headers:{location:auth(),'set-cookie':cookie,'x-private':'private'}})));
 assert.equal(r.status,303);assert.equal(r.headers.get('location'),auth());assert.equal(r.headers.get('set-cookie'),cookie);assert.equal(r.headers.has('x-private'),false);assert.equal(await r.text(),'');
});
test('silent login, wrong organization, extra parameters and untrusted cookies are refused',async()=>{
 for(const [location,c] of [[auth('none'),cookie],[auth().replace(IDP.organization_id,'123'),cookie],[auth()+'&scope=openid',cookie],[auth(),cookie+'; Domain=mftintelligence.com']]){
  assert.equal((await publicWorker.fetch(new Request(origin+'/auth/start?intent=register'),env(()=>new Response(null,{status:303,headers:{location,'set-cookie':c}})))).status,503);
 }
});
test('callback errors expose a usable restart page without reflecting private detail',async()=>{
 const r=await publicWorker.fetch(new Request(origin+'/auth/callback?code=PRIVATE'),env(()=>new Response('PRIVATE_PROVIDER_VALUE',{status:400})));
 assert.equal(r.status,400);const html=await r.text();assert.match(html,/Start a new sign-in/);assert.ok(!html.includes('PRIVATE'));
});
test('missing admission, old linking routes, other business APIs and wrong origins remain closed',async()=>{
 assert.equal((await publicWorker.fetch(new Request(origin+'/account'),{})).status,503);
 for(const path of ['/account/link','/v1/customer/orders','/auth/oauth/authorize'])assert.equal((await publicWorker.fetch(new Request(origin+path),env(()=>{throw Error('must not call');}))).status,503);
 assert.equal((await publicWorker.fetch(new Request('https://evil.invalid/account'),{})).status,404);
});
