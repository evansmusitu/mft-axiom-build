// Actual local workerd and separate D1 stores; no external account or execution.
import test from 'node:test';
import assert from 'node:assert/strict';
import {Miniflare} from 'miniflare';
import {webcrypto,createHash,randomBytes} from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {execFileSync} from 'node:child_process';
import {mkdtempSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
const root=fileURLToPath(new URL('../..',import.meta.url)),source=p=>join(root,p);
const portal='https://axiom-customer-staging.mftintelligence.com',auth='https://auth.mftintelligence.com',resource='https://mcp.mftintelligence.com';
const issuer='https://musitu-whatsapp-staging-mpqgsc.eu1.zitadel.cloud',redirect='https://chatgpt.com/connector_platform_oauth_redirect',verifier='V'.repeat(43);
const hash=x=>createHash('sha256').update(x).digest('hex'),encode=x=>Buffer.from(JSON.stringify(x)).toString('base64url');
const cookie=(r,name)=>r.headers.getSetCookie().find(x=>x.startsWith(name+'='))?.split(';')[0];
const input=(s,name)=>new RegExp('name="'+name+'" value="([A-Za-z0-9_-]+)"').exec(s)?.[1];
function statements(path){return JSON.parse(execFileSync('python3',['-c',`import sqlite3,json,sys
parts=[];part=''
for line in open(sys.argv[1]):
 part+=line
 if sqlite3.complete_statement(part):parts.append(part);part=''
assert not part.strip()
print(json.dumps(parts))`,path],{encoding:'utf8'}));}
async function runtime(t){
 const persist=mkdtempSync(join(tmpdir(),'axiom-continuity-')),key=randomBytes(32).toString('base64url');let authorization,mf,browser,stage,prod,session;
 const keys=await webcrypto.subtle.generateKey({name:'RSASSA-PKCS1-v1_5',modulusLength:2048,publicExponent:new Uint8Array([1,0,1]),hash:'SHA-256'},true,['sign','verify']);
 const publicJwk={...await webcrypto.subtle.exportKey('jwk',keys.publicKey),kid:'musitu_oidc_rs256_20260909',use:'sig',alg:'RS256'},privateJwk={...await webcrypto.subtle.exportKey('jwk',keys.privateKey),kid:publicJwk.kid,use:'sig',alg:'RS256'};
 const provider=async req=>{
  if(req.url===issuer+'/oauth/v2/token'){
   const f=new URLSearchParams(await req.text());assert.equal(createHash('sha256').update(f.get('code_verifier')).digest('base64url'),authorization.searchParams.get('code_challenge'));assert.equal(f.has('client_secret'),false);assert.equal(req.headers.has('cookie'),false);
   const n=Math.floor(Date.now()/1000),claims={iss:issuer,sub:'local-continuity-owner',aud:'398295490183089708',nonce:authorization.searchParams.get('nonce'),iat:n,auth_time:n-1,exp:n+3600,amr:['pwd','mfa']};
   const message=encode({alg:'RS256',kid:publicJwk.kid})+'.'+encode(claims),sig=await webcrypto.subtle.sign('RSASSA-PKCS1-v1_5',keys.privateKey,Buffer.from(message));
   return Response.json({id_token:message+'.'+Buffer.from(sig).toString('base64url'),access_token:'synthetic-provider-access',token_type:'Bearer'});
  }
  if(req.url===issuer+'/oauth/v2/keys')return Response.json({keys:[publicJwk]});
  if(req.url===issuer+'/oidc/v1/userinfo')return Response.json({sub:'local-continuity-owner',email:'runtime-continuity@example.test',email_verified:true});
  throw Error('EXTERNAL_NETWORK_DENIED');
 };
 const flags={OAUTH_HANDOFF_QUALIFIED:'qualified_private_binding',OAUTH_NEW_SIGNUP_QUALIFIED:'qualified_private_binding',OAUTH_KEYLESS_QUALIFIED:'qualified_private_binding',
  CUSTOMER_IDENTITY_ISSUER:issuer,OAUTH_IDENTITY_ISSUER:issuer,OAUTH_OIDC_COMPATIBILITY:'published_20260909'};
 const denied=()=>{throw Error('EXTERNAL_NETWORK_DENIED');};
 const options={cf:false,host:'127.0.0.1',d1Persist:persist,workers:[
  {name:'handoff',modules:true,modulesRoot:root,scriptPath:source('auth/new_signup_handoff_worker_candidate.mjs'),compatibilityDate:'2026-07-01',bindings:flags,
   d1Databases:{OAUTH_HANDOFF_DB:'continuity-stage',IDP_SESSION_DB:'continuity-stage',CUSTOMER_DB:'continuity-stage',AXIOM_DB:'continuity-accounts'},outboundService:denied},
  {name:'signup',modules:true,modulesRoot:root,scriptPath:source('customer_frontier/qualification/new_customer_worker_candidate.mjs'),compatibilityDate:'2026-07-01',
   bindings:{NEW_CUSTOMER_STAGING_ADMITTED:'qualified_staging',NEW_CUSTOMER_FLOW_KEY:key,OAUTH_HANDOFF_QUALIFIED:'qualified_private_binding'},
   d1Databases:{NEW_CUSTOMER_STAGE_DB:'continuity-stage',NEW_CUSTOMER_ACCOUNT_DB:'continuity-accounts'},serviceBindings:{OAUTH_HANDOFF_INSPECTOR:{name:'handoff',entrypoint:'NewSignupOAuthInspector'}},outboundService:provider},
  {name:'public',modules:true,modulesRoot:root,scriptPath:source('customer_frontier/qualification/new_customer_frontdoor_candidate.mjs'),compatibilityDate:'2026-07-01',
   bindings:{NEW_CUSTOMER_ROUTE_ADMITTED:'qualified_private_binding',CUSTOMER_OAUTH_HANDOFF_ROUTE_ADMITTED:'qualified_private_binding',OAUTH_HANDOFF_QUALIFIED:'qualified_private_binding'},
   serviceBindings:{NEW_CUSTOMER_BROWSER:'signup',CUSTOMER_OAUTH_HANDOFF_BROWSER:{name:'handoff',entrypoint:'NewSignupOAuthBrowser'}},outboundService:denied},
  {name:'oauth',modules:true,modulesRoot:root,scriptPath:source('auth/new_signup_oauth_router_candidate.mjs'),compatibilityDate:'2026-07-01',bindings:flags,
   d1Databases:{AXIOM_DB:'continuity-accounts',CUSTOMER_DB:'continuity-stage'},serviceBindings:{OAUTH_SESSION_VERIFIER:{name:'handoff',entrypoint:'NewSignupOAuthHandoff'}},outboundService:denied},
  {name:'browser',modules:true,compatibilityDate:'2026-07-01',serviceBindings:{PUBLIC:'public',AUTH:'oauth',PRIVATE:'handoff'},outboundService:denied,
   script:`export default {fetch(r,e){const h=new Headers(r.headers);if(h.has('x-local-origin')){h.set('origin',h.get('x-local-origin'));h.delete('x-local-origin');}return (new URL(r.url).origin==='${auth}'?e.AUTH:e.PUBLIC).fetch(new Request(r,{headers:h,redirect:'manual'}));}}`},
 ]};
 const start=async()=>{mf=new Miniflare(options);await mf.ready;browser=await mf.getWorker('browser');stage=await mf.getD1Database('NEW_CUSTOMER_STAGE_DB','signup');prod=await mf.getD1Database('NEW_CUSTOMER_ACCOUNT_DB','signup');};
 await start();t.after(async()=>{await mf.dispose();rmSync(persist,{recursive:true,force:true});});
 for(const p of ['customer_frontier/customer_control_plane/schema.sql','customer_frontier/customer_control_plane/new_customer_accounts_candidate.sql','auth/new_signup_handoff_candidate.sql'])await stage.batch(statements(source(p)).map(s=>stage.prepare(s)));
 for(const p of ['customer_frontier/qualification/fixtures/new_customer_authority_observed_20261203.sql','customer_frontier/qualification/fixtures/website_chatgpt_oauth_observed_20261204.sql','auth/keyless_customer_link_candidate.sql','auth/keyless_token_revocation_candidate.sql','auth/new_signup_oauth_routes_candidate.sql'])await prod.batch(statements(source(p)).map(s=>prod.prepare(s)));
 await prod.prepare('INSERT INTO oauth_clients VALUES(?,?,?,?)').bind('existing-client',JSON.stringify([redirect]),'ChatGPT',new Date().toISOString()).run();
 await prod.prepare('INSERT INTO oauth_oidc_signing_keys VALUES(?,?,?,?,?,NULL)').bind(publicJwk.kid,JSON.stringify(privateJwk),JSON.stringify(publicJwk),'RS256',new Date().toISOString()).run();
 await prod.prepare("INSERT INTO customers(id,email,plan) VALUES('historical','retained@example.test','enterprise')").run();
 const request=(url,init={})=>browser.fetch(url,{...init,redirect:'manual'});
 const get=path=>request(portal+path,{headers:session?{cookie:session}:{}});
 const login=async(h)=>{const r=await get('/auth/start?intent=login'+(h?'&oauth_handoff='+h.id:''));assert.equal(r.status,303,await r.clone().text());authorization=new URL(r.headers.get('location'));
  const cb=await request(portal+'/auth/callback?state='+authorization.searchParams.get('state')+'&code=synthetic-code',{headers:{cookie:cookie(r,'__Host-axiom_signup_flow')+(session?'; '+session:'')}});assert.equal(cb.status,303,await cb.clone().text());session=cookie(cb,'__Host-axiom_signup');if(h)assert.equal(cb.headers.get('location'),h.href);return cb;};
 const signup=async()=>{await login();const r=await get('/account/setup'),form=await r.text();assert.equal(r.status,200,form);const p=await request(portal+'/account/setup',{method:'POST',headers:{cookie:session+'; '+cookie(r,'__Host-axiom_signup_csrf'),'x-local-origin':portal,'content-type':'application/x-www-form-urlencoded'},body:new URLSearchParams({csrf:input(form,'csrf'),consent:'create_new_account_20261203_v1'}).toString()});assert.equal(p.status,303,await p.clone().text());return (await get('/v1/customer/identity')).json();};
 const oauthStart=async(options={})=>{const q=new URLSearchParams({response_type:'code',client_id:'existing-client',redirect_uri:redirect,resource,scope:'openid email axiom.execute',state:'S'.repeat(32),nonce:'runtime-client-nonce',code_challenge:createHash('sha256').update(verifier).digest('base64url'),code_challenge_method:'S256',account_mode:'website'});
  if(options.ui_locales!==undefined)q.set('ui_locales',options.ui_locales);if(options.nonce===null)q.delete('nonce');
  const r=await request(auth+'/oauth/authorize?'+q);assert.equal(r.status,200,await r.clone().text());const html=await r.text(),href=/href="([^"]+)"/.exec(html)[1];return {href,id:new URL(href).searchParams.get('handoff'),cookie:cookie(r,'__Host-axiom_oauth_flow')};};
 const consent=async h=>{const r=await request(h.href,{headers:session?{cookie:session}:{}});if(r.status!==200)return r;assert.equal(r.headers.get('referrer-policy'),'same-origin');const html=await r.text();return {csrf:input(html,'csrf'),cookie:cookie(r,'__Host-axiom_oauth_consent')};};
 const approve=async(h,c)=>{const r=await request(h.href,{method:'POST',headers:{cookie:session+'; '+c.cookie,'x-local-origin':portal,'content-type':'application/x-www-form-urlencoded'},body:new URLSearchParams({csrf:c.csrf,consent:'approve'}).toString()});assert.equal(r.status,200,await r.clone().text());assert.equal(r.headers.get('referrer-policy'),'origin');return r.text();};
 const complete=async(h,html,origin=portal)=>request(auth+'/oauth/authorize',{method:'POST',headers:{cookie:h.cookie,'x-local-origin':origin,'content-type':'application/x-www-form-urlencoded'},body:new URLSearchParams({auth_mode:'verified_handoff',flow_id:input(html,'flow_id'),handoff_id:h.id,handoff_grant:input(html,'handoff_grant')}).toString()});
 const callback=async r=>{assert.equal(r.status,200,await r.clone().text());const html=await r.text();assert.match(html,/window\.location\.replace/);return new URL(/data-oauth-callback="([^"]+)"/.exec(html)[1].replaceAll('&amp;','&'));};
 const exchange=(code,cv=verifier)=>request(auth+'/oauth/token',{method:'POST',headers:{'content-type':'application/x-www-form-urlencoded'},body:new URLSearchParams({grant_type:'authorization_code',client_id:'existing-client',resource,code,redirect_uri:redirect,code_verifier:cv}).toString()});
 const refresh=token=>request(auth+'/oauth/token',{method:'POST',headers:{'content-type':'application/x-www-form-urlencoded'},body:new URLSearchParams({grant_type:'refresh_token',client_id:'existing-client',resource,refresh_token:token}).toString()});
 const info=token=>request(auth+'/oauth/userinfo',{headers:{authorization:'Bearer '+token}});
 return {get stage(){return stage;},get prod(){return prod;},request,get,login,signup,oauthStart,consent,approve,complete,callback,exchange,refresh,info,publicJwk,
  restart:async()=>{await mf.dispose();await start();},clearSession:()=>{session=undefined;},logout:()=>request(portal+'/auth/logout',{method:'POST',headers:{cookie:session,'x-local-origin':portal}}),
  privateIngress:async()=>{const p=await mf.getWorker('handoff');return p.fetch('https://axiom-internal/oauth/handoff/create',{method:'POST'});}};
}
test('actual named services preserve the website customer through consent, PKCE, RS256 ID token, UserInfo, refresh and revocation',{timeout:60000},async t=>{
 const f=await runtime(t),identity=await f.signup(),h=await f.oauthStart(),c=await f.consent(h),html=await f.approve(h,c);
 assert.equal((await f.complete(h,html,'null')).status,401);const dest=await f.callback(await f.complete(h,html));assert.equal(dest.searchParams.get('state'),'S'.repeat(32));assert.equal(dest.origin,'https://chatgpt.com');
 assert.equal((await f.exchange(dest.searchParams.get('code'),'X'.repeat(43))).status,400);const r=await f.exchange(dest.searchParams.get('code'));assert.equal(r.status,200,await r.clone().text());const tok=await r.json(),parts=tok.id_token.split('.'),claims=JSON.parse(Buffer.from(parts[1],'base64url'));
 const key=await webcrypto.subtle.importKey('jwk',f.publicJwk,{name:'RSASSA-PKCS1-v1_5',hash:'SHA-256'},false,['verify']);assert.equal(await webcrypto.subtle.verify('RSASSA-PKCS1-v1_5',key,Buffer.from(parts[2],'base64url'),Buffer.from(parts[0]+'.'+parts[1])),true);
 assert.equal(claims.nonce,'runtime-client-nonce');assert.equal(claims.sub,hash(auth+'\n'+identity.customer_id));assert.equal(claims.email_verified,true);assert.equal((await (await f.info(tok.access_token)).json()).sub,claims.sub);
 const link=await f.prod.prepare('SELECT customer_id,tenant_id FROM oauth_identity_token_links').first();assert.equal(link.customer_id,identity.customer_id);assert.equal(link.tenant_id,identity.tenant_id);
 const fresh=await f.refresh(tok.refresh_token);assert.equal(fresh.status,200);const next=await fresh.json();assert.equal((await f.info(tok.access_token)).status,401);assert.equal((await f.refresh(tok.refresh_token)).status,400);
 await f.request(auth+'/oauth/revoke',{method:'POST',headers:{'content-type':'application/x-www-form-urlencoded'},body:new URLSearchParams({token:next.access_token}).toString()});assert.equal((await f.info(next.access_token)).status,401);assert.equal((await f.refresh(next.refresh_token)).status,400);
 assert.equal((await f.prod.prepare("SELECT plan FROM customers WHERE id='historical'").first()).plan,'enterprise');assert.equal((await f.privateIngress()).status,404);
});
test('actual login resumes the same handoff and website logout denies its pending redemption',{timeout:60000},async t=>{
 const f=await runtime(t);await f.signup();f.clearSession();const h=await f.oauthStart(),r=await f.consent(h);assert.equal(r.status,303);assert.match(r.headers.get('location'),/intent=login&oauth_handoff=/);
 await f.login(h);const c=await f.consent(h),html=await f.approve(h,c);assert.equal((await f.logout()).status,303);assert.equal((await f.complete(h,html)).status,401);assert.equal((await f.prod.prepare('SELECT count(*) n FROM oauth_authorization_codes').first()).n,0);
});
test('persisted one-use handoff survives restart and concurrent completion/refresh each have one winner',{timeout:60000},async t=>{
 const f=await runtime(t);await f.signup();const h=await f.oauthStart(),html=await f.approve(h,await f.consent(h));await f.restart();
 const completed=await Promise.all([f.complete(h,html),f.complete(h,html)]);assert.equal(completed.filter(r=>r.status===200).length,1);assert.ok([400,401].includes(completed.find(r=>r.status!==200).status));
 assert.equal((await f.prod.prepare('SELECT count(*) n FROM oauth_authorization_codes').first()).n,1);assert.equal((await f.stage.prepare('SELECT status FROM oauth_signup_handoffs_v1').first()).status,'redeemed');
 const dest=await f.callback(completed.find(r=>r.status===200)),tok=await (await f.exchange(dest.searchParams.get('code'))).json();
 assert.ok([400,401].includes((await f.complete(h,html)).status));const results=await Promise.all([f.refresh(tok.refresh_token),f.refresh(tok.refresh_token)]);assert.deepEqual(results.map(r=>r.status).sort(),[200,400]);const next=await results.find(r=>r.status===200).json();
 await f.stage.prepare("UPDATE memberships SET status='revoked'").run();assert.equal((await f.info(next.access_token)).status,401);assert.equal((await f.refresh(next.refresh_token)).status,400);
});
test('actual D1 issuance failure rolls back new credentials and leaves historical customer unchanged',{timeout:60000},async t=>{
 const f=await runtime(t);await f.signup();const h=await f.oauthStart(),html=await f.approve(h,await f.consent(h)),dest=await f.callback(await f.complete(h,html));
 await f.prod.prepare("CREATE TRIGGER synthetic_issuance_failure BEFORE INSERT ON oauth_identity_token_links BEGIN SELECT RAISE(ABORT,'synthetic failure'); END").run();
 assert.equal((await f.exchange(dest.searchParams.get('code'))).status,400);for(const table of ['api_keys','oauth_access_tokens','oauth_refresh_tokens'])assert.equal((await f.prod.prepare('SELECT count(*) n FROM '+table).first()).n,0);
 assert.equal((await f.prod.prepare("SELECT status FROM customers WHERE id='historical'").first()).status,'active');assert.equal((await f.prod.prepare('SELECT count(*) n FROM oauth_identity_links').first()).n,1);
});
test('actual published ChatGPT locale and absent optional nonce preserve the canonical signed connection',{timeout:60000},async t=>{
 const f=await runtime(t),identity=await f.signup(),h=await f.oauthStart({ui_locales:'en-US',nonce:null}),html=await f.approve(h,await f.consent(h)),dest=await f.callback(await f.complete(h,html));
 assert.equal(dest.searchParams.get('state'),'S'.repeat(32));assert.equal((await f.exchange(dest.searchParams.get('code'),'X'.repeat(43))).status,400);
 const response=await f.exchange(dest.searchParams.get('code'));assert.equal(response.status,200,await response.clone().text());const tok=await response.json(),parts=tok.id_token.split('.'),claims=JSON.parse(Buffer.from(parts[1],'base64url'));
 const key=await webcrypto.subtle.importKey('jwk',f.publicJwk,{name:'RSASSA-PKCS1-v1_5',hash:'SHA-256'},false,['verify']);assert.equal(await webcrypto.subtle.verify('RSASSA-PKCS1-v1_5',key,Buffer.from(parts[2],'base64url'),Buffer.from(parts[0]+'.'+parts[1])),true);
 assert.equal('nonce' in claims,false);assert.equal(claims.sub,hash(auth+'\n'+identity.customer_id));assert.equal(claims.email_verified,true);assert.equal((await (await f.info(tok.access_token)).json()).sub,claims.sub);
 const link=await f.prod.prepare('SELECT customer_id,tenant_id FROM oauth_identity_token_links').first();assert.equal(link.customer_id,identity.customer_id);assert.equal(link.tenant_id,identity.tenant_id);
 const refreshed=await f.refresh(tok.refresh_token);assert.equal(refreshed.status,200);assert.equal((await f.refresh(tok.refresh_token)).status,400);
});
