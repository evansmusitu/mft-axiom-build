// Actual local workerd. Private provider replies are synthetic; no real login.
import test from 'node:test';
import assert from 'node:assert/strict';
import {Miniflare} from 'miniflare';
import {fileURLToPath} from 'node:url';
const origin='https://axiom-customer-staging.mftintelligence.com';
const issuer='https://musitu-whatsapp-staging-mpqgsc.eu1.zitadel.cloud';
async function runtime(t,mutate=()=>{}){
 const u=new URL(issuer+'/oauth/v2/authorize');u.search=new URLSearchParams({client_id:'398295490183089708',redirect_uri:origin+'/auth/callback',
 response_type:'code',scope:'openid email',state:'S'.repeat(43),nonce:'N'.repeat(43),code_challenge:'C'.repeat(43),code_challenge_method:'S256',max_age:'300'}).toString();mutate(u);
 const mf=new Miniflare({cf:false,host:'127.0.0.1',modules:true,modulesRoot:fileURLToPath(new URL('../..',import.meta.url)),
 scriptPath:fileURLToPath(new URL('../qualification/existing_customer_link_frontdoor_candidate.mjs',import.meta.url)),compatibilityDate:'2026-07-01',
 bindings:{CUSTOMER_IDP_STAGING_ADMITTED:'qualified_staging',CUSTOMER_IDP_ROUTE_ADMITTED:'qualified_private_binding'},
 serviceBindings:{CUSTOMER_IDP_BROWSER:()=>new Response(null,{status:303,headers:{location:u.href,
 'set-cookie':'__Host-axiom_login='+'B'.repeat(43)+'; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=300'}})},
 outboundService:()=>{throw Error('EGRESS_NOT_ADMITTED');}});
 t.after(()=>mf.dispose());await mf.ready;return mf.getWorker();
}
test('workerd public ingress adds only a fixed fresh-login prompt and retains S256 and max_age',{timeout:30000},async t=>{
 const w=await runtime(t),r=await w.fetch(origin+'/auth/start',{redirect:'manual'});assert.equal(r.status,303);
 const u=new URL(r.headers.get('location'));assert.equal(u.origin,issuer);assert.equal(u.searchParams.get('prompt'),'login');
 assert.equal(u.searchParams.get('max_age'),'300');assert.equal(u.searchParams.get('code_challenge_method'),'S256');
 assert.equal(u.searchParams.get('redirect_uri'),origin+'/auth/callback');assert.equal(u.searchParams.get('state'),'S'.repeat(43));
 assert.equal(u.searchParams.size,10);assert.equal(await r.text(),'');
});
test('workerd public ingress refuses a private attempt to request silent authentication',{timeout:30000},async t=>{
 const w=await runtime(t,u=>u.searchParams.set('prompt','none'));const r=await w.fetch(origin+'/auth/start',{redirect:'manual'});
 assert.equal(r.status,502);assert.equal(r.headers.has('location'),false);assert.equal(r.headers.has('set-cookie'),false);
});
