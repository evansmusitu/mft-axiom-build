// Actual local workerd, both D1 databases and real signed synthetic IdP tokens.
// No real customer, credential, provider call or hosted record is used here.
import test from 'node:test';
import assert from 'node:assert/strict';
import {Miniflare} from 'miniflare';
import {fileURLToPath} from 'node:url';
import {execFileSync} from 'node:child_process';
import {webcrypto,randomBytes,createHash} from 'node:crypto';
const root=fileURLToPath(new URL('../..',import.meta.url)),origin='https://axiom-customer-staging.mftintelligence.com';
const issuer='https://musitu-whatsapp-staging-mpqgsc.eu1.zitadel.cloud';
const source=p=>fileURLToPath(new URL('../'+p,import.meta.url));
function statements(path){return JSON.parse(execFileSync('python3',['-c',`import sqlite3,json,sys
parts=[];part=''
for line in open(sys.argv[1]):
 part+=line
 if sqlite3.complete_statement(part):parts.append(part);part=''
assert not part.strip()
print(json.dumps(parts))`,path],{encoding:'utf8'}));}
async function runtime(t){
 let authorization;
 const keys=await webcrypto.subtle.generateKey({name:'RSASSA-PKCS1-v1_5',modulusLength:2048,publicExponent:new Uint8Array([1,0,1]),hash:'SHA-256'},true,['sign','verify']);
 const jwk={...await webcrypto.subtle.exportKey('jwk',keys.publicKey),kid:'local-new-customer-key',alg:'RS256',use:'sig'};
 const encode=x=>Buffer.from(JSON.stringify(x)).toString('base64url');
 const provider=async req=>{
  if(req.url===issuer+'/oauth/v2/token'){
   const form=new URLSearchParams(await req.text());assert.equal(form.get('client_id'),'398295490183089708');assert.equal(form.get('redirect_uri'),origin+'/auth/callback');
   assert.equal(createHash('sha256').update(form.get('code_verifier')).digest('base64url'),authorization.searchParams.get('code_challenge'));
   const n=Math.floor(Date.now()/1000),p={iss:issuer,sub:'local-only-new-customer',aud:'398295490183089708',nonce:authorization.searchParams.get('nonce'),iat:n,auth_time:n-1,exp:n+3600,amr:['pwd','mfa']};
   const data=encode({alg:'RS256',kid:jwk.kid})+'.'+encode(p),sig=await webcrypto.subtle.sign('RSASSA-PKCS1-v1_5',keys.privateKey,Buffer.from(data));
   return Response.json({id_token:data+'.'+Buffer.from(sig).toString('base64url'),access_token:'synthetic-access-only',token_type:'Bearer'});
  }
  if(req.url===issuer+'/oauth/v2/keys')return Response.json({keys:[jwk]});
  if(req.url===issuer+'/oidc/v1/userinfo')return Response.json({sub:'local-only-new-customer',email:'new-runtime@example.test',email_verified:true});
  throw Error('EXTERNAL_EGRESS_NOT_ADMITTED');
 };
 const mf=new Miniflare({cf:false,host:'127.0.0.1',d1Persist:false,workers:[
  {name:'signup',modules:true,modulesRoot:root,scriptPath:source('qualification/new_customer_worker_candidate.mjs'),compatibilityDate:'2026-07-01',
   d1Databases:{NEW_CUSTOMER_STAGE_DB:'local-signup-stage',NEW_CUSTOMER_ACCOUNT_DB:'local-customer-authority'},bindings:{NEW_CUSTOMER_STAGING_ADMITTED:'qualified_staging',NEW_CUSTOMER_FLOW_KEY:randomBytes(32).toString('base64url')},outboundService:provider},
  {name:'public',modules:true,modulesRoot:root,scriptPath:source('qualification/new_customer_frontdoor_candidate.mjs'),compatibilityDate:'2026-07-01',
   bindings:{NEW_CUSTOMER_ROUTE_ADMITTED:'qualified_private_binding'},serviceBindings:{NEW_CUSTOMER_BROWSER:'signup'},outboundService:()=>{throw Error('PUBLIC_EGRESS_DENIED');}},
  {name:'test-browser',modules:true,compatibilityDate:'2026-07-01',serviceBindings:{PUBLIC:'public'},script:`export default {fetch(request,env){const h=new Headers(request.headers);if(h.has('x-local-origin')){h.set('origin',h.get('x-local-origin'));h.delete('x-local-origin');}return env.PUBLIC.fetch(new Request(request,{headers:h,redirect:'manual'}));}}`},
 ]});t.after(()=>mf.dispose());await mf.ready;
 const db=await mf.getD1Database('NEW_CUSTOMER_STAGE_DB','signup'),prod=await mf.getD1Database('NEW_CUSTOMER_ACCOUNT_DB','signup');
 for(const p of ['customer_control_plane/schema.sql','customer_control_plane/new_customer_accounts_candidate.sql'])await db.batch(statements(source(p)).map(s=>db.prepare(s)));
 await prod.batch(statements(source('qualification/fixtures/new_customer_authority_observed_20261203.sql')).map(s=>prod.prepare(s)));
 await prod.prepare("INSERT INTO customers(id,email,plan,name) VALUES('historical','older@example.test','enterprise','Earlier owner')").run();
 const browser=await mf.getWorker('test-browser'),privateWorker=await mf.getWorker('signup');let session;
 const get=path=>browser.fetch(origin+path,{headers:session?{cookie:session}:{},redirect:'manual'});
 const login=async()=>{const start=await get('/auth/start?intent=register');assert.equal(start.status,303);authorization=new URL(start.headers.get('location'));assert.equal(authorization.searchParams.get('prompt'),'create');
  const r=await browser.fetch(origin+'/auth/callback?state='+authorization.searchParams.get('state')+'&code=synthetic-code',{headers:{cookie:start.headers.getSetCookie()[0].split(';')[0]},redirect:'manual'});
  assert.equal(r.status,303,await r.clone().text());session=r.headers.getSetCookie().find(c=>c.startsWith('__Host-axiom_signup=')).split(';')[0];return r;};
 const form=async()=>{const r=await get('/account/setup');assert.equal(r.status,200,await r.clone().text());assert.equal(r.headers.get('referrer-policy'),'same-origin');const html=await r.text();return {csrf:html.match(/name="csrf" value="([A-Za-z0-9_-]{43})"/)[1],cookie:r.headers.get('set-cookie').split(';')[0]};};
 const post=(f,requestOrigin=origin)=>browser.fetch(origin+'/account/setup',{method:'POST',headers:{cookie:session+'; '+f.cookie,'x-local-origin':requestOrigin,'content-type':'application/x-www-form-urlencoded'},body:new URLSearchParams({csrf:f.csrf,consent:'create_new_account_20261203_v1'}).toString(),redirect:'manual'});
 return {mf,db,prod,privateWorker,get,login,form,post,logout:()=>browser.fetch(origin+'/auth/logout',{method:'POST',headers:{cookie:session,'x-local-origin':origin},redirect:'manual'})};
}
test('workerd completes signed IdP callback, explicit signup, new UUID and durable logout without modifying the earlier customer',{timeout:60000},async t=>{
 const f=await runtime(t),before=await f.prod.prepare("SELECT * FROM customers WHERE id='historical'").first();await f.login();const form=await f.form();assert.equal((await f.post(form)).status,303);
 const identity=await f.get('/v1/customer/identity');assert.equal(identity.status,200);const p=await identity.json();assert.match(p.customer_id,/^[0-9a-f-]{36}$/);
 assert.equal((await f.prod.prepare('SELECT count(*) n FROM customers').first()).n,2);assert.equal((await f.prod.prepare('SELECT count(*) n FROM api_keys').first()).n,0);
 assert.deepEqual(await f.prod.prepare("SELECT * FROM customers WHERE id='historical'").first(),before);assert.equal((await f.post(form)).status,303);
 const account=await f.get('/account');assert.equal(account.status,200);assert.equal(account.headers.get('referrer-policy'),'same-origin');assert.equal((await f.logout()).status,303);assert.equal((await f.get('/account')).status,303);
});
test('opaque and foreign origins remain refused before reservation despite valid signed session and CSRF',{timeout:60000},async t=>{
 const f=await runtime(t);await f.login();const form=await f.form();
 for(const requestOrigin of ['null','https://evil.invalid'])assert.equal((await f.post(form,requestOrigin)).status,403);
 assert.equal((await f.db.prepare('SELECT count(*) n FROM customer_signup_reservations_v1').first()).n,0);
 assert.equal((await f.prod.prepare('SELECT count(*) n FROM customers').first()).n,1);
 assert.equal((await f.post(form)).status,303);
});
test('actual D1 rollback denies account activation after session revocation inside the workspace transaction',{timeout:60000},async t=>{
 const f=await runtime(t);await f.login();const form=await f.form();await f.db.prepare("CREATE TRIGGER synthetic_revoke BEFORE INSERT ON tenants BEGIN UPDATE customer_signup_sessions_v1 SET status='revoked',session_version=session_version+1; END").run();
 assert.equal((await f.post(form)).status,503);assert.equal((await f.db.prepare('SELECT count(*) n FROM canonical_customer_links').first()).n,0);
 assert.equal((await f.db.prepare('SELECT count(*) n FROM tenants').first()).n,0);assert.equal((await f.prod.prepare('SELECT count(*) n FROM customers').first()).n,2);
});
test('new private browser cannot be invoked at an internal public URL and production suspension denies the account',{timeout:60000},async t=>{
 const f=await runtime(t);assert.equal((await f.privateWorker.fetch('https://axiom-internal/account/setup')).status,404);
 await f.login();assert.equal((await f.post(await f.form())).status,303);await f.prod.prepare("UPDATE customers SET status='suspended' WHERE email='new-runtime@example.test'").run();
 assert.equal((await f.get('/account')).status,409);assert.equal((await f.get('/v1/customer/orders')).status,503);
});
