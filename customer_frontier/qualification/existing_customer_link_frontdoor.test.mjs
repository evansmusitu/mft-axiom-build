import test from 'node:test';
import assert from 'node:assert/strict';
import ingress from './existing_customer_link_frontdoor_candidate.mjs';
const origin='https://axiom-customer-staging.mftintelligence.com';
const env=service=>({CUSTOMER_LINK_ROUTE_ADMITTED:'qualified_private_binding',CUSTOMER_ACCOUNT_LINK_BROWSER:{fetch:service}});
test('account routes require a separately admitted private browser',async()=>{
 const r=await ingress.fetch(new Request(origin+'/account/link'),{});assert.equal(r.status,503);assert.equal((await r.json()).release_qualified,false);
});
test('account proxy preserves only bounded strict cookies and its fixed security headers',async()=>{
 const c='__Host-axiom_link_csrf='+'C'.repeat(43)+'; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=299';
 const r=await ingress.fetch(new Request(origin+'/account/link'),env(()=>new Response('<h1>Link your existing Axiom account</h1>',{headers:{'content-type':'text/html; charset=utf-8','set-cookie':c,'access-control-allow-origin':'*','x-private-debug':'private-value',refresh:'0;url=https://evil.invalid'}})));
 assert.equal(r.status,200);assert.equal(r.headers.get('set-cookie'),c);assert.equal(r.headers.get('cache-control'),'no-store');
 for(const h of ['x-private-debug','access-control-allow-origin','refresh'])assert.equal(r.headers.has(h),false);
 assert.match(r.headers.get('content-security-policy'),/form-action 'self'/);
});
test('unqualified private redirect, cookie, content type and response statuses are rejected',async()=>{
 for(const service of [
  ()=>new Response(null,{status:303,headers:{location:'https://evil.invalid'}}),
  ()=>new Response('x',{headers:{'content-type':'text/html; charset=utf-8','set-cookie':'__Host-axiom_customer=unexpected'}}),
  ()=>new Response('x',{headers:{'content-type':'text/html; charset=utf-8','set-cookie':'__Host-axiom_link_csrf='+'C'.repeat(43)+'; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=0'}}),
  ()=>new Response('x',{headers:{'content-type':'application/javascript'}}),
  ()=>new Response('x',{status:201,headers:{'content-type':'application/json'}}),
 ])assert.equal((await ingress.fetch(new Request(origin+'/account/link'),env(service))).status,503);
});
test('account redirects discard private response bodies',async()=>{
 const r=await ingress.fetch(new Request(origin+'/account/link'),env(()=>new Response('PRIVATE_VALUE',{status:303,headers:{location:origin+'/account'}})));
 assert.equal(r.status,303);assert.equal(await r.text(),'');
});
test('validated identity callback keeps host-only cookies and adds the fixed account continuation link',async()=>{
 const c='__Host-axiom_customer='+'S'.repeat(43)+'; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=299';
 const e={...env(()=>{throw Error('not used');}),CUSTOMER_IDP_STAGING_ADMITTED:'qualified_staging',CUSTOMER_IDP_ROUTE_ADMITTED:'qualified_private_binding',
  CUSTOMER_IDP_BROWSER:{fetch:()=>new Response(null,{status:303,headers:{location:origin+'/','set-cookie':c}})}};
 const r=await ingress.fetch(new Request(origin+'/auth/callback?code=PRIVATE_CODE'),e),html=await r.text();
 assert.equal(r.status,200);assert.equal(r.headers.get('set-cookie'),c);assert.match(html,/Identity sign-in complete/);assert.match(html,/href="\/account\/link"/);assert.ok(!html.includes('PRIVATE_CODE'));
});
test('business APIs, OAuth and wrong origin do not become authorized by the account-link route',async()=>{
 for(const path of ['/v1/customer/me','/v1/customer/orders','/auth/oauth/authorize']){
  const r=await ingress.fetch(new Request(origin+path),env(()=>{throw Error('must not call');}));assert.equal(r.status,503);
 }
 assert.equal((await ingress.fetch(new Request('https://evil.invalid/account/link'),env(()=>{throw Error('must not call');}))).status,404);
});
