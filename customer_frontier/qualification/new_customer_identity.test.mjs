// Real RSA signatures and local SQLite; no real customer login or credentials.
import test from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto,randomBytes,createHash} from 'node:crypto';
import {openTestDB} from '../customer_control_plane/sqlite_d1_test_adapter.mjs';
import {handleNewCustomerIdentityBrowser as browser} from '../customer_control_plane/new_customer_identity_candidate.mjs';
import {ZITADEL_STAGING as IDP} from '../customer_control_plane/new_customer_idp_tokens_candidate.mjs';
const origin=new URL(IDP.redirect_uri).origin,encode=p=>Buffer.from(JSON.stringify(p)).toString('base64url');
const keys=await webcrypto.subtle.generateKey({name:'RSASSA-PKCS1-v1_5',modulusLength:2048,publicExponent:new Uint8Array([1,0,1]),hash:'SHA-256'},true,['sign','verify']);
const jwk={...await webcrypto.subtle.exportKey('jwk',keys.publicKey),kid:'synthetic-signup-key',use:'sig',alg:'RS256'};
function fixture(t){
 const db=openTestDB(new URL('../customer_control_plane/new_customer_accounts_candidate.sql',import.meta.url));t.after(()=>db.close());
 const f={db,time:Date.now(),patch:{},requests:[],authorize:null};
 f.env={NEW_CUSTOMER_STAGE_DB:db,NEW_CUSTOMER_STAGING_ADMITTED:'qualified_staging',NEW_CUSTOMER_FLOW_KEY:randomBytes(32).toString('base64url')};
 f.fetcher=async req=>{
  f.requests.push(req.url);
  if(req.url===IDP.issuer+'/oauth/v2/token'){
   const p=new URLSearchParams(await req.text());assert.equal(createHash('sha256').update(p.get('code_verifier')).digest('base64url'),f.authorize.searchParams.get('code_challenge'));
   assert.equal(p.get('redirect_uri'),IDP.redirect_uri);assert.equal(req.headers.has('cookie'),false);assert.equal(p.has('client_secret'),false);
   const n=Math.floor(f.time/1000),claims={iss:IDP.issuer,sub:'synthetic-signup-user',aud:IDP.client_id,iat:n,auth_time:n-10,exp:n+3600,nonce:f.authorize.searchParams.get('nonce'),amr:['pwd','mfa'],...f.patch};
   const unsigned=encode({alg:'RS256',kid:jwk.kid})+'.'+encode(claims),sig=await webcrypto.subtle.sign('RSASSA-PKCS1-v1_5',keys.privateKey,Buffer.from(unsigned));
   return Response.json({id_token:unsigned+'.'+Buffer.from(sig).toString('base64url'),access_token:'synthetic-token',token_type:'Bearer'});
  }
  if(req.url===IDP.jwks_uri)return Response.json({keys:[jwk]});
  if(req.url===IDP.userinfo_endpoint)return Response.json({sub:'synthetic-signup-user',email:'new@example.test',email_verified:true});
  throw Error('UNEXPECTED_DESTINATION');
 };
 f.start=async(intent='register')=>{const r=await browser(new Request(origin+'/auth/start?intent='+intent),f.env,{clock:()=>f.time});assert.equal(r.status,303);f.authorize=new URL(r.headers.get('location'));return r;};
 f.callback=start=>browser(new Request(IDP.redirect_uri+'?state='+f.authorize.searchParams.get('state')+'&code=synthetic-code',{headers:{cookie:start.headers.getSetCookie()[0].split(';')[0]}}),f.env,{clock:()=>f.time,fetcher:f.fetcher});
 return f;
}
test('new signup selects registration in the pinned organization and gives the pre-authentication flow fifteen minutes',async t=>{
 const f=fixture(t),r=await f.start();assert.equal(f.authorize.searchParams.get('prompt'),'create');assert.equal(f.authorize.searchParams.get('scope'),'openid email urn:zitadel:iam:org:id:'+IDP.organization_id);
 assert.equal(f.authorize.searchParams.get('max_age'),'300');assert.equal(f.authorize.searchParams.get('code_challenge_method'),'S256');assert.match(r.headers.get('set-cookie'),/Max-Age=900$/);
 const row=f.db._sqlite.prepare('SELECT * FROM customer_signup_flows_v1').get();assert.equal(row.expires_at_ms-row.created_at_ms,900000);
});
test('registration longer than five minutes accepts only fresh signed MFA and captures the verified provider email privately',async t=>{
 const f=fixture(t),start=await f.start();f.time+=480000;const r=await f.callback(start);assert.equal(r.status,303);assert.equal(r.headers.get('location'),origin+'/account/setup');
 const row=f.db._sqlite.prepare('SELECT * FROM customer_signup_sessions_v1').get();assert.equal(row.verified_email,'new@example.test');assert.equal(row.expires_at_ms-row.auth_time_ms,300000);
 assert.equal(row.subject,'synthetic-signup-user');assert.ok(!JSON.stringify(row).includes('synthetic-token'));assert.equal((await f.callback(start)).status,400);assert.equal(f.requests.filter(x=>x.endsWith('/token')).length,1);
});
test('stale authentication, absent MFA and expired registration state never mint an account session',async t=>{
 for(const kind of ['stale','mfa','expired']){const f=fixture(t),start=await f.start();if(kind==='stale')f.patch={auth_time:Math.floor(f.time/1000)-301};if(kind==='mfa')f.patch={amr:['pwd']};if(kind==='expired')f.time+=900000;
  assert.equal((await f.callback(start)).status,400);assert.equal(f.db._sqlite.prepare('SELECT count(*) n FROM customer_signup_sessions_v1').get().n,0);
 }
});
test('new-account sign-in requests explicit reauthentication rather than registration',async t=>{const f=fixture(t);await f.start('login');assert.equal(f.authorize.searchParams.get('prompt'),'login');});
