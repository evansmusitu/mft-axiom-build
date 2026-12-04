// Synthetic signed MFA, real local SQLite and exact observed OAuth schemas.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {webcrypto,createHash,randomBytes} from 'node:crypto';
import {openTestDB} from '../customer_control_plane/sqlite_d1_test_adapter.mjs';
import {handleNewCustomerIdentityBrowser} from '../customer_control_plane/new_customer_identity_candidate.mjs';
import {handleNewCustomerAccount} from '../customer_control_plane/new_customer_accounts_candidate.mjs';
import {ZITADEL_STAGING as IDP} from '../customer_control_plane/new_customer_idp_tokens_candidate.mjs';
import {handleOAuthHandoffPrivate,handleOAuthHandoffBrowser} from '../../auth/oauth_session_handoff_candidate.mjs';
import front from './new_customer_frontdoor_candidate.mjs';
import oauth from '../../auth/axiom_keyless_oauth_worker_candidate.mjs';
export const portal=new URL(IDP.redirect_uri).origin,auth='https://auth.mftintelligence.com',resource='https://mcp.mftintelligence.com';
export const redirect='https://chatgpt.com/connector_platform_oauth_redirect',verifier='V'.repeat(43),nonce='synthetic-oidc-client-nonce';
export const hash=x=>createHash('sha256').update(x).digest('hex');
export const cookie=(r,name)=>r.headers.getSetCookie().find(x=>x.startsWith(name+'='))?.split(';')[0];
export const input=(s,name)=>new RegExp('name="'+name+'" value="([A-Za-z0-9_-]+)"').exec(s)?.[1];
const encode=x=>Buffer.from(JSON.stringify(x)).toString('base64url');
const pair=await webcrypto.subtle.generateKey({name:'RSASSA-PKCS1-v1_5',modulusLength:2048,publicExponent:new Uint8Array([1,0,1]),hash:'SHA-256'},true,['sign','verify']);
export const publicJwk={...await webcrypto.subtle.exportKey('jwk',pair.publicKey),kid:'musitu_oidc_rs256_20260909',use:'sig',alg:'RS256'};
const privateJwk={...await webcrypto.subtle.exportKey('jwk',pair.privateKey),kid:publicJwk.kid,use:'sig',alg:'RS256'};
export async function signupContinuity(t,{oidc=false,oauthWorker=oauth,websiteChoice=false}={}){
 const stage=openTestDB(new URL('../customer_control_plane/schema.sql',import.meta.url)),prod=openTestDB(new URL('./fixtures/new_customer_authority_observed_20261203.sql',import.meta.url));
 for(const p of ['../customer_control_plane/new_customer_accounts_candidate.sql','../../auth/new_signup_handoff_candidate.sql'])stage._sqlite.exec(readFileSync(new URL(p,import.meta.url),'utf8'));
 for(const p of ['./fixtures/website_chatgpt_oauth_observed_20261204.sql','../../auth/keyless_customer_link_candidate.sql','../../auth/keyless_token_revocation_candidate.sql','../../auth/new_signup_oauth_routes_candidate.sql'])prod._sqlite.exec(readFileSync(new URL(p,import.meta.url),'utf8'));
 prod._sqlite.prepare('INSERT INTO oauth_clients VALUES(?,?,?,?)').run('existing-chatgpt-client',JSON.stringify([redirect]),'ChatGPT',new Date().toISOString());
 prod._sqlite.prepare('INSERT INTO oauth_oidc_signing_keys VALUES(?,?,?,?,?,NULL)').run(publicJwk.kid,JSON.stringify(privateJwk),JSON.stringify(publicJwk),'RS256',new Date().toISOString());
 prod._sqlite.prepare("INSERT INTO customers(id,email,plan,name) VALUES('historical-customer','earlier@example.test','enterprise','Retained customer')").run();
 prod._sqlite.prepare("INSERT INTO api_keys(id,customer_id,key_hash,key_prefix,label,status,created_at) VALUES('historical-key','historical-customer',?,'synthetic','retained','active',?)").run(hash('synthetic-legacy-key'),new Date().toISOString());
 const f={stage,prod,offset:0,session:undefined,providerPatch:{},providerCalls:[],privateCalls:[]};
 f.env={NEW_CUSTOMER_STAGE_DB:stage,NEW_CUSTOMER_ACCOUNT_DB:prod,NEW_CUSTOMER_STAGING_ADMITTED:'qualified_staging',NEW_CUSTOMER_FLOW_KEY:randomBytes(32).toString('base64url'),
  NEW_CUSTOMER_ROUTE_ADMITTED:'qualified_private_binding',CUSTOMER_OAUTH_HANDOFF_ROUTE_ADMITTED:'qualified_private_binding',OAUTH_HANDOFF_QUALIFIED:'qualified_private_binding',
  OAUTH_NEW_SIGNUP_QUALIFIED:'qualified_private_binding',OAUTH_KEYLESS_QUALIFIED:'qualified_private_binding',OAUTH_IDENTITY_ISSUER:IDP.issuer,CUSTOMER_IDENTITY_ISSUER:IDP.issuer,
  OAUTH_HANDOFF_DB:stage,IDP_SESSION_DB:stage,CUSTOMER_DB:stage,AXIOM_DB:prod,...(oidc?{OAUTH_OIDC_COMPATIBILITY:'published_20260909'}:{})};
 const now=()=>Date.now()+f.offset;
 f.fetcher=async request=>{
  f.providerCalls.push(request.url);
  if(request.url===IDP.issuer+'/oauth/v2/token'){
   const form=new URLSearchParams(await request.text());assert.equal(form.get('client_id'),IDP.client_id);assert.equal(form.get('redirect_uri'),IDP.redirect_uri);
   assert.equal(createHash('sha256').update(form.get('code_verifier')).digest('base64url'),f.authorization.searchParams.get('code_challenge'));
   assert.equal(request.headers.has('cookie'),false);assert.equal(form.has('client_secret'),false);
   const n=Math.floor(now()/1000),claims={iss:IDP.issuer,sub:'synthetic-signup-continuity-owner',aud:IDP.client_id,nonce:f.authorization.searchParams.get('nonce'),iat:n,auth_time:n-1,exp:n+3600,amr:['pwd','mfa'],...f.providerPatch};
   const message=encode({alg:'RS256',kid:publicJwk.kid})+'.'+encode(claims),sig=await webcrypto.subtle.sign('RSASSA-PKCS1-v1_5',pair.privateKey,Buffer.from(message));
   return Response.json({id_token:message+'.'+Buffer.from(sig).toString('base64url'),access_token:'synthetic-provider-access',token_type:'Bearer'});
  }
  if(request.url===IDP.jwks_uri)return Response.json({keys:[publicJwk]});
  if(request.url===IDP.userinfo_endpoint)return Response.json({sub:'synthetic-signup-continuity-owner',email:'continuity-new@example.test',email_verified:true});
  throw Error('EXTERNAL_NETWORK_NOT_ADMITTED');
 };
 f.env.NEW_CUSTOMER_BROWSER={fetch:r=>new URL(r.url).pathname.startsWith('/auth/')?handleNewCustomerIdentityBrowser(r,f.env,{clock:now,fetcher:f.fetcher}):handleNewCustomerAccount(r,f.env,{clock:now})};
 f.env.OAUTH_SESSION_VERIFIER={fetch:r=>{f.privateCalls.push(r.clone());return handleOAuthHandoffPrivate(r,f.env,{newSignup:true,clock:now});}};
 f.env.OAUTH_HANDOFF_INSPECTOR={fetch:r=>handleOAuthHandoffPrivate(r,f.env,{newSignup:true,inspectOnly:true,clock:now})};
 f.env.CUSTOMER_OAUTH_HANDOFF_BROWSER={fetch:r=>handleOAuthHandoffBrowser(r,f.env,{newSignup:true,clock:now})};
 f.fetch=r=>new URL(r.url).origin===auth?oauthWorker.fetch(r,f.env):front.fetch(r,f.env);
 f.login=async(h)=>{
  const r=await f.fetch(new Request(portal+'/auth/start?intent=login'+(h?'&oauth_handoff='+h.id:'')));assert.equal(r.status,303,await r.clone().text());f.authorization=new URL(r.headers.get('location'));
  const cb=await f.fetch(new Request(IDP.redirect_uri+'?code=synthetic-code&state='+f.authorization.searchParams.get('state'),{headers:{cookie:cookie(r,'__Host-axiom_signup_flow')+(f.session?'; '+f.session:'')}}));
  assert.equal(cb.status,303,await cb.clone().text());f.session=cookie(cb,'__Host-axiom_signup');if(h)assert.equal(cb.headers.get('location'),h.href);return cb;
 };
 f.signup=async()=>{await f.login();const r=await f.fetch(new Request(portal+'/account/setup',{headers:{cookie:f.session}})),html=await r.text();assert.equal(r.status,200,html);
  const saved=await f.fetch(new Request(portal+'/account/setup',{method:'POST',headers:{origin:portal,cookie:f.session+'; '+cookie(r,'__Host-axiom_signup_csrf'),'content-type':'application/x-www-form-urlencoded'},body:new URLSearchParams({csrf:input(html,'csrf'),consent:'create_new_account_20261203_v1'})}));assert.equal(saved.status,303,await saved.clone().text());
  f.identity=await (await f.fetch(new Request(portal+'/v1/customer/identity',{headers:{cookie:f.session}}))).json();
 };
 f.start=async()=>{const q=new URLSearchParams({response_type:'code',client_id:'existing-chatgpt-client',redirect_uri:redirect,resource,scope:'openid email axiom.execute',state:'S'.repeat(32),code_challenge:createHash('sha256').update(verifier).digest('base64url'),code_challenge_method:'S256',...(oidc?{nonce}:{}),...(websiteChoice?{account_mode:'website'}:{})});
  const r=await f.fetch(new Request(auth+'/oauth/authorize?'+q));assert.equal(r.status,200,await r.clone().text());const html=await r.text(),href=/href="([^"]+)"/.exec(html)[1];return {id:new URL(href).searchParams.get('handoff'),href,oauthCookie:cookie(r,'__Host-axiom_oauth_flow'),html};};
 f.consent=async h=>{const r=await f.fetch(new Request(h.href,{headers:{cookie:f.session}}));assert.equal(r.status,200,await r.clone().text());const html=await r.text();return {csrf:input(html,'csrf'),cookie:cookie(r,'__Host-axiom_oauth_consent'),html};};
 f.approve=(h,c,patch={})=>f.fetch(new Request(h.href,{method:'POST',headers:{origin:portal,cookie:f.session+'; '+c.cookie,'content-type':'application/x-www-form-urlencoded',...patch},body:new URLSearchParams({csrf:c.csrf,consent:'approve'})}));
 f.complete=(h,html,patch={})=>f.fetch(new Request(auth+'/oauth/authorize',{method:'POST',headers:{origin:portal,cookie:h.oauthCookie,'content-type':'application/x-www-form-urlencoded',...patch},body:new URLSearchParams({auth_mode:'verified_handoff',flow_id:input(html,'flow_id'),handoff_id:h.id,handoff_grant:input(html,'handoff_grant')})}));
 f.approved=async()=>{await f.signup();const h=await f.start(),c=await f.consent(h),r=await f.approve(h,c);assert.equal(r.status,200,await r.clone().text());return {h,c,html:await r.text()};};
 f.exchange=(code,patch={})=>f.fetch(new Request(auth+'/oauth/token',{method:'POST',body:new URLSearchParams({grant_type:'authorization_code',client_id:'existing-chatgpt-client',resource,code,redirect_uri:redirect,code_verifier:verifier,...patch})}));
 f.refresh=token=>f.fetch(new Request(auth+'/oauth/token',{method:'POST',body:new URLSearchParams({grant_type:'refresh_token',client_id:'existing-chatgpt-client',resource,refresh_token:token})}));
 f.userinfo=token=>f.fetch(new Request(auth+'/oauth/userinfo',{headers:{authorization:'Bearer '+token}}));
 t.after(()=>{stage.close();prod.close();});return f;
}
