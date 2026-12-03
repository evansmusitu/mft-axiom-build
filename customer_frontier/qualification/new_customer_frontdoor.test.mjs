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
// Fetch Standard: no-referrer makes native form navigation POSTs send Origin:
// null. These two same-origin form pages must preserve Origin for their strict
// setup/logout handlers, while withholding referrers from every other origin.
test('native setup and logout form pages preserve same-origin POST verification',async()=>{
 for(const path of ['/account/setup','/account']){
  const r=await publicWorker.fetch(new Request(origin+path),env(()=>new Response('<form method="post"></form>',{headers:{'content-type':'text/html; charset=utf-8','referrer-policy':'no-referrer'}})));
  assert.equal(r.status,200);assert.equal(r.headers.get('referrer-policy'),'same-origin');
 }
});
test('callbacks, APIs, refusals and non-form responses retain no-referrer',async()=>{
 for(const [path,status,type,method] of [['/account/setup',403,'text/html; charset=utf-8','GET'],['/account',409,'text/html; charset=utf-8','GET'],['/v1/customer/identity',200,'application/json','GET'],['/auth/callback',400,'text/html; charset=utf-8','GET'],['/account/setup',200,'text/html; charset=utf-8','POST']]){
  const r=await publicWorker.fetch(new Request(origin+path,{method}),env(()=>new Response('synthetic',{status,headers:{'content-type':type,'referrer-policy':'unsafe-url'}})));
  assert.equal(r.status,status);assert.equal(r.headers.get('referrer-policy'),'no-referrer');
 }
});
