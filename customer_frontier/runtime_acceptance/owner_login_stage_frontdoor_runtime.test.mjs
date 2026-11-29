// Actual local workerd; synthetic private-service responses, no real IdP login.
import test from 'node:test';
import assert from 'node:assert/strict';
import {Miniflare} from 'miniflare';
import {fileURLToPath} from 'node:url';
const root=fileURLToPath(new URL('../..',import.meta.url));
const origin='https://axiom-customer-staging.mftintelligence.com';
async function runtime(t,service,admitted=true){
 const mf=new Miniflare({cf:false,host:'127.0.0.1',modules:true,modulesRoot:root,
  scriptPath:fileURLToPath(new URL('../qualification/owner_login_stage_frontdoor_candidate.mjs',import.meta.url)),
  compatibilityDate:'2026-07-01',bindings:{CUSTOMER_IDP_STAGING_ADMITTED:admitted?'qualified_staging':'not_admitted',CUSTOMER_IDP_ROUTE_ADMITTED:'qualified_private_binding'},
  serviceBindings:{CUSTOMER_IDP_BROWSER:service},outboundService:()=>{throw Error('EGRESS_NOT_ADMITTED');}});
 t.after(()=>mf.dispose());await mf.ready;return mf.getWorker();
}
test('workerd staging ingress rejects callbacks before private admission',{timeout:30000},async t=>{
 const w=await runtime(t,()=>{throw Error('must not call');},false);
 const r=await w.fetch(origin+'/auth/callback?code=synthetic');assert.equal(r.status,503);
 assert(!(await r.text()).includes('Identity sign-in complete'));
});
test('workerd preserves validated host-only cookies and strips callback values from its fixed identity result',{timeout:30000},async t=>{
 const cookie='__Host-axiom_customer='+'S'.repeat(43)+'; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=299';
 const w=await runtime(t,()=>new Response(null,{status:303,headers:{location:origin+'/','set-cookie':cookie}}));
 const r=await w.fetch(origin+'/auth/callback?code=SYNTHETIC_PRIVATE_CODE&state=SYNTHETIC_PRIVATE_STATE');
 assert.equal(r.status,200);assert.equal(r.headers.get('set-cookie'),cookie);
 const html=await r.text();assert(html.includes('Identity sign-in complete'));assert(html.includes('Ownership of your Axiom account must still be verified'));
 assert(!html.includes('SYNTHETIC_PRIVATE'));assert(html.includes('history.replaceState(null,"","/")'));
});
test('workerd customer API stays closed even while the sign-in adapter is admitted',{timeout:30000},async t=>{
 const w=await runtime(t,()=>{throw Error('must not call');});
 const r=await w.fetch(origin+'/v1/customer/me');assert.equal(r.status,503);
 const b=await r.json();assert.equal(b.release_qualified,false);assert.equal(b.error,'account_ownership_not_qualified');
});
