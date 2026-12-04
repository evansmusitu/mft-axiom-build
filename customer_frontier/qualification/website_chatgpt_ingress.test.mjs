// Browser Origin and redirect regressions; synthetic opaque values only.
import test from 'node:test';
import assert from 'node:assert/strict';
import front from './new_customer_frontdoor_candidate.mjs';
import {oauthHandoffRoute} from '../customer_control_plane/oauth_handoff_frontdoor_candidate.mjs';
const portal='https://axiom-customer-staging.mftintelligence.com',id='H'.repeat(43),csrf='C'.repeat(43),path='/auth/oauth/authorize?handoff='+id;
const env={NEW_CUSTOMER_ROUTE_ADMITTED:'qualified_private_binding',CUSTOMER_OAUTH_HANDOFF_ROUTE_ADMITTED:'qualified_private_binding',
 OAUTH_HANDOFF_QUALIFIED:'qualified_private_binding',NEW_CUSTOMER_BROWSER:{fetch:()=>{throw Error('WRONG_SERVICE');}},
 CUSTOMER_OAUTH_HANDOFF_BROWSER:{fetch:()=>Response.json({kind:'consent',handoff_id:id,csrf,scope:'openid email axiom.execute',expires_at_ms:Date.now()+200000})}};
test('public new-cohort ingress dispatches only the fixed handoff route to the separately admitted browser service',async()=>{
 const r=await front.fetch(new Request(portal+path),env);assert.equal(r.status,200);assert.match(await r.text(),/Allow ChatGPT connection/);
 assert.equal(r.headers.get('referrer-policy'),'same-origin');
 assert.equal((await front.fetch(new Request(portal+path),{...env,CUSTOMER_OAUTH_HANDOFF_ROUTE_ADMITTED:undefined})).status,503);
});
test('native same-origin consent retains Origin while final same-site cross-origin POST discloses only the portal origin',async()=>{
 const consent=await oauthHandoffRoute(new Request(portal+path),env);assert.equal(consent.headers.get('referrer-policy'),'same-origin');
 const complete=await oauthHandoffRoute(new Request(portal+path,{method:'POST',headers:{origin:portal}}),{...env,CUSTOMER_OAUTH_HANDOFF_BROWSER:{fetch:()=>Response.json({kind:'complete',handoff_id:id,flow_id:'flow_'+'F'.repeat(32),grant:'G'.repeat(43)})}});
 assert.equal(complete.status,200);assert.equal(complete.headers.get('referrer-policy'),'origin');
 assert.match(await complete.text(),/action="https:\/\/auth.mftintelligence.com\/oauth\/authorize"/);
 const bad=await oauthHandoffRoute(new Request(portal+path,{method:'POST',headers:{origin:'null'}}),env);assert.equal(bad.status,403);assert.equal(bad.headers.get('referrer-policy'),'no-referrer');
});
test('signed callback may resume only one opaque handoff on the fixed same-origin path',async()=>{
 const cookies=['__Host-axiom_signup='+'S'.repeat(43)+'; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=200','__Host-axiom_signup_flow=; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=0'];
 for(const [suffix,status] of [[path,303],[path+'&other=1',503],[path+'&handoff='+id,503],['/auth/oauth/authorize?handoff=short',503],['//foreign.invalid'+path,503]]){
  const h=new Headers({location:portal+suffix});for(const c of cookies)h.append('set-cookie',c);
  const r=await front.fetch(new Request(portal+'/auth/callback?state=synthetic&code=synthetic'),{...env,NEW_CUSTOMER_BROWSER:{fetch:()=>new Response(null,{status:303,headers:h})}});
  assert.equal(r.status,status,suffix);
 }
});
