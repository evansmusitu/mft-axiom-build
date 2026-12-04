import test from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
import {signupContinuity,auth,hash,nonce,publicJwk,redirect} from './website_chatgpt_fixture.mjs';
const callback=async r=>{assert.equal(r.status,200,await r.clone().text());const s=await r.text();assert.match(s,/window\.location\.replace/);assert.match(s,/http-equiv="refresh"/);return new URL(/data-oauth-callback="([^"]+)"/.exec(s)[1].replaceAll('&amp;','&'));};
async function claims(jwt){const [h,p,s]=jwt.split('.'),header=JSON.parse(Buffer.from(h,'base64url'));assert.equal(header.alg,'RS256');assert.equal(header.kid,publicJwk.kid);
 const key=await webcrypto.subtle.importKey('jwk',publicJwk,{name:'RSASSA-PKCS1-v1_5',hash:'SHA-256'},false,['verify']);assert.equal(await webcrypto.subtle.verify('RSASSA-PKCS1-v1_5',key,Buffer.from(s,'base64url'),Buffer.from(h+'.'+p)),true);return JSON.parse(Buffer.from(p,'base64url'));}
test('published RS256 subject, nonce and Android callback contract survives website handoff and refresh',async t=>{
 const f=await signupContinuity(t,{oidc:true}),a=await f.approved(),cb=await callback(await f.complete(a.h,a.html));assert.equal(cb.origin,new URL(redirect).origin);assert.equal(cb.pathname,new URL(redirect).pathname);assert.equal(cb.searchParams.get('state'),'S'.repeat(32));
 const r=await f.exchange(cb.searchParams.get('code'));assert.equal(r.status,200,await r.clone().text());const tok=await r.json(),p=await claims(tok.id_token);
 assert.equal(p.iss,auth);assert.equal(p.aud,'existing-chatgpt-client');assert.equal(p.sub,hash(auth+'\n'+f.identity.customer_id));assert.equal(p.nonce,nonce);assert.equal(p.email,'continuity-new@example.test');assert.equal(p.email_verified,true);
 assert.equal((await (await f.userinfo(tok.access_token)).json()).sub,p.sub);
 const refreshed=await f.refresh(tok.refresh_token);assert.equal(refreshed.status,200,await refreshed.clone().text());const next=await refreshed.json(),rp=await claims(next.id_token);assert.equal(rp.sub,p.sub);assert.equal('nonce' in rp,false);
 assert.equal((await f.userinfo(tok.access_token)).status,401);assert.equal((await f.refresh(tok.refresh_token)).status,400);
});
test('nonce substitution after original handoff is created cannot issue a code',async t=>{
 const f=await signupContinuity(t,{oidc:true}),a=await f.approved();f.prod._sqlite.prepare("UPDATE oauth_oidc_flow_nonces SET nonce='substituted'").run();assert.equal((await f.complete(a.h,a.html)).status,401);
 assert.equal(f.prod._sqlite.prepare('SELECT count(*) n FROM oauth_authorization_codes').get().n,0);
});
test('missing issuer signing key fails closed without creating a replacement or active credentials',async t=>{
 const f=await signupContinuity(t,{oidc:true}),a=await f.approved(),cb=await callback(await f.complete(a.h,a.html));f.prod._sqlite.exec('DELETE FROM oauth_oidc_signing_keys');
 assert.equal((await f.exchange(cb.searchParams.get('code'))).status,400);assert.equal(f.prod._sqlite.prepare('SELECT count(*) n FROM oauth_oidc_signing_keys').get().n,0);
 assert.equal(f.prod._sqlite.prepare("SELECT count(*) n FROM api_keys WHERE id!='historical-key' AND status='active'").get().n,0);
});
test('OIDC metadata and JWKS expose only public key material without a database mutation',async t=>{
 const f=await signupContinuity(t,{oidc:true}),before=f.prod._sqlite.prepare('SELECT count(*) n FROM oauth_oidc_signing_keys').get().n;
 const md=await (await f.fetch(new Request(auth+'/.well-known/openid-configuration'))).json();assert.equal(md.jwks_uri,auth+'/.well-known/jwks.json');assert.deepEqual(md.id_token_signing_alg_values_supported,['RS256']);
 const jwks=await (await f.fetch(new Request(md.jwks_uri))).json();assert.equal(jwks.keys[0].n,publicJwk.n);for(const key of jwks.keys)for(const field of ['d','p','q','dp','dq','qi'])assert.equal(field in key,false);
 assert.equal(f.prod._sqlite.prepare('SELECT count(*) n FROM oauth_oidc_signing_keys').get().n,before);
});
