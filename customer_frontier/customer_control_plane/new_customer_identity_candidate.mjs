// New-customer-only staging browser. Original IdP broker and its secret are unchanged.
// Registration state lasts 15 minutes; accepted signed MFA and portal sessions stay five minutes.
// Its host-only cookie cannot authenticate the production OAuth origin.
import {readHandoffText} from './oauth_handoff_contract_candidate.mjs';
import {ZITADEL_STAGING,parseIdentityJson,exchangeZitadelAuthorizationCode,verifyZitadelCodeTokens} from './new_customer_idp_tokens_candidate.mjs';
import {sha256} from './identity_session.mjs';
const ORIGIN=new URL(ZITADEL_STAGING.redirect_uri).origin;
const FLOW_COOKIE='__Host-axiom_signup_flow',SESSION_COOKIE='__Host-axiom_signup';
const TTL=300000,FLOW_TTL=900000,MAX_FLOWS=1024,encoder=new TextEncoder();
const deny=()=>{throw Error('identity_denied');};
const opaque=x=>typeof x==='string'&&/^[A-Za-z0-9_-]{43}$/.test(x);
const hex=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
const b64=x=>btoa(Array.from(x,b=>String.fromCharCode(b)).join('')).replaceAll('+','-').replaceAll('/','_').replace(/=+$/,'');
const random=()=>b64(crypto.getRandomValues(new Uint8Array(32)));
function decode(s){
 if(typeof s!=='string'||!/^[A-Za-z0-9_-]+$/.test(s)||s.length%4===1)deny();
 const bytes=Uint8Array.from(atob(s.replaceAll('-','+').replaceAll('_','/')+'='.repeat((4-s.length%4)%4)),c=>c.charCodeAt(0));
 if(b64(bytes)!==s)deny();return bytes;
}
function timeSource(clock){
 let last=0;return ()=>{const n=clock();if(!Number.isSafeInteger(n)||n<last)deny();last=n;return n;};
}
function admitted(env,privateBinding=false){
 if(env.NEW_CUSTOMER_STAGING_ADMITTED!=='qualified_staging'||!env.NEW_CUSTOMER_STAGE_DB?.prepare||!env.NEW_CUSTOMER_STAGE_DB?.batch||
  (privateBinding&&env.CUSTOMER_IDP_BINDING_ADMITTED!=='qualified_private_binding'))return false;
 return true;
}
// Use direct D1 bindings: without the Sessions API, reads go to the primary.
// first-primary sessions permit later replica reads and may miss revocations.
function response(status,body='Unable to complete sign-in.',extra={}){
 return new Response(body,{status,headers:{'cache-control':'no-store','pragma':'no-cache','referrer-policy':'no-referrer',
  'x-content-type-options':'nosniff','content-security-policy':"default-src 'none'; frame-ancestors 'none'",...extra}});
}
function redirect(location,cookies){const r=response(303,'', {location});for(const c of cookies)r.headers.append('set-cookie',c);return r;}
const cookie=(name,value,maxAge)=>`${name}=${value}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=${maxAge}`;
function credential(request,name,required=true){
 if(request.headers.get('authorization'))deny();
 const raw=request.headers.get('cookie')||'';if(raw.length>8192)deny();
 const values=raw.split(';').map(x=>x.trim()).filter(x=>x.split('=',1)[0]===name).map(x=>x.slice(name.length+1));
 if(values.length>1||(required&&values.length!==1)||(values.length&&!opaque(values[0])))deny();
 return values[0];
}
async function flowKey(env){
 if(!opaque(env.NEW_CUSTOMER_FLOW_KEY))deny();
 const bytes=decode(env.NEW_CUSTOMER_FLOW_KEY);if(bytes.length!==32)deny();
 return crypto.subtle.importKey('raw',bytes,'AES-GCM',false,['encrypt','decrypt']);
}
const aad=(state,browser)=>encoder.encode(JSON.stringify(['axiom-idp-flow-v1',ORIGIN,state,browser]));
async function seal(key,payload,state,browser){
 const iv=crypto.getRandomValues(new Uint8Array(12));
 const encrypted=await crypto.subtle.encrypt({name:'AES-GCM',iv,additionalData:aad(state,browser)},key,encoder.encode(JSON.stringify(payload)));
 return b64(iv)+'.'+b64(new Uint8Array(encrypted));
}
async function unseal(key,flow){
 if(flow.sealed_payload.length>4096)deny();const parts=flow.sealed_payload.split('.');if(parts.length!==2)deny();
 const iv=decode(parts[0]);if(iv.length!==12)deny();
 const bytes=await crypto.subtle.decrypt({name:'AES-GCM',iv,additionalData:aad(flow.state_hash,flow.browser_hash)},key,decode(parts[1]));
 const p=parseIdentityJson(new TextDecoder('utf-8',{fatal:true}).decode(bytes));
 if(!opaque(p?.nonce)||!opaque(p?.verifier)||Object.keys(p).some(k=>!['nonce','verifier','oauth_handoff'].includes(k))||
  (p.oauth_handoff!==undefined&&!opaque(p.oauth_handoff)))deny();return p;
}
function query(url,allowed){
 for(const key of url.searchParams.keys())if(!allowed.includes(key)||url.searchParams.getAll(key).length!==1)deny();
}
async function inspectHandoff(env,id){
 if(!opaque(id)||env.OAUTH_HANDOFF_QUALIFIED!=='qualified_private_binding'||!env.OAUTH_HANDOFF_INSPECTOR?.fetch)deny();
 const r=await env.OAUTH_HANDOFF_INSPECTOR.fetch(new Request('https://axiom-internal/oauth/handoff/inspect',{method:'POST',
  headers:{'content-type':'application/json'},body:JSON.stringify({handoff_id:id}),redirect:'manual',signal:AbortSignal.timeout(5000)}));
 if(r.status!==200)deny();const p=parseIdentityJson(await readHandoffText(r,1024));
 if(p.handoff_id!==id||Object.keys(p).sort().join(',')!=='expires_at_ms,handoff_id'||!Number.isSafeInteger(p.expires_at_ms))deny();
}
async function start(request,url,env,now){
 query(url,['intent','oauth_handoff']);if(url.searchParams.has('intent')&&!['login','register'].includes(url.searchParams.get('intent')))deny();
 const handoff=url.searchParams.get('oauth_handoff');if(handoff!==null)await inspectHandoff(env,handoff);
 const key=await flowKey(env),db=env.NEW_CUSTOMER_STAGE_DB,state=random(),browser=random(),nonce=random(),verifier=random();
 const stateHash=await sha256(state),browserHash=await sha256(browser),created=now();
 const payload=await seal(key,{nonce,verifier,...(handoff?{oauth_handoff:handoff}:{})},stateHash,browserHash);
 // Qualification-stage lifetime cap bounds anonymous durable writes. No cleanup
 // or paid capacity expansion is authorized by this candidate.
 const saved=await db.prepare(`INSERT INTO customer_signup_flows_v1(state_hash,browser_hash,sealed_payload,created_at_ms,expires_at_ms)
  SELECT ?,?,?,?,? WHERE (SELECT count(*) FROM customer_signup_flows_v1)<?`)
  .bind(stateHash,browserHash,payload,created,created+FLOW_TTL,MAX_FLOWS).run();
 if(saved?.meta?.changes!==1)return response(503);
 const dest=new URL(ZITADEL_STAGING.issuer+'/oauth/v2/authorize');
 dest.search=new URLSearchParams({client_id:ZITADEL_STAGING.client_id,redirect_uri:ZITADEL_STAGING.redirect_uri,response_type:'code',
  scope:'openid email urn:zitadel:iam:org:id:'+ZITADEL_STAGING.organization_id,prompt:url.searchParams.get('intent')==='register'?'create':'login',state,nonce,code_challenge:b64(new Uint8Array(await crypto.subtle.digest('SHA-256',encoder.encode(verifier)))),
  code_challenge_method:'S256',max_age:'300'}).toString();
 return redirect(dest.href,[cookie(FLOW_COOKIE,browser,900)]);
}
async function callback(request,url,env,now,fetcher){
 query(url,['state','code','error','error_description','error_uri','iss','session_state']);
 const state=url.searchParams.get('state');if(!opaque(state))deny();
 const browser=credential(request,FLOW_COOKIE),oldSession=credential(request,SESSION_COOKIE,false);
 const stateHash=await sha256(state),browserHash=await sha256(browser),db=env.NEW_CUSTOMER_STAGE_DB,claimed=now();
 // One winner before any provider call. Wrong-browser requests cannot consume it.
 const flow=await db.prepare(`UPDATE customer_signup_flows_v1 SET status='processing',used_at_ms=?
  WHERE state_hash=? AND browser_hash=? AND status='pending' AND expires_at_ms>? AND created_at_ms<=? RETURNING *`)
  .bind(claimed,stateHash,browserHash,claimed,claimed).first();
 if(!flow)deny();
 let mintedHash;
 try{
  if(url.searchParams.has('error')||!url.searchParams.has('code')||(url.searchParams.has('iss')&&url.searchParams.get('iss')!==ZITADEL_STAGING.issuer))deny();
  const secret=await unseal(await flowKey(env),flow);
  if(secret.oauth_handoff)await inspectHandoff(env,secret.oauth_handoff);
  const tokens=await exchangeZitadelAuthorizationCode({code:url.searchParams.get('code'),code_verifier:secret.verifier},{fetcher});
  const p=await verifyZitadelCodeTokens({...tokens,expected_nonce:secret.nonce},{fetcher,clock:now});
  const created=now(),expires=Math.min(p.token_expires_at_ms,p.auth_time_ms+TTL);
  if(created>=flow.expires_at_ms||created<flow.used_at_ms||p.auth_time_ms>created||expires<=created)deny();
  const raw=random(),hash=await sha256(raw),statements=[];mintedHash=hash;
  if(oldSession)statements.push(db.prepare("UPDATE customer_signup_sessions_v1 SET status='revoked',session_version=session_version+1 WHERE session_hash=? AND status='active'").bind(await sha256(oldSession)));
  statements.push(db.prepare(`INSERT INTO customer_signup_sessions_v1(session_hash,flow_hash,issuer,subject,verified_email,auth_time_ms,created_at_ms,expires_at_ms)
   VALUES(?,?,?,?,?,?,?,?)`).bind(hash,stateHash,p.issuer,p.subject,p.verified_email,p.auth_time_ms,created,expires));
  statements.push(db.prepare("UPDATE customer_signup_flows_v1 SET status='complete' WHERE state_hash=? AND status='processing' AND used_at_ms=?").bind(stateHash,flow.used_at_ms));
  const result=await db.batch(statements);
  if(result.length!==statements.length||result.at(-1)?.meta?.changes!==1||result.at(-2)?.meta?.changes!==1)deny();
  const finished=now(),seconds=Math.floor((expires-finished)/1000);
  if(finished>=flow.expires_at_ms||seconds<1)deny();
  return redirect(ORIGIN+(secret.oauth_handoff?'/auth/oauth/authorize?handoff='+secret.oauth_handoff:'/account/setup'),[cookie(SESSION_COOKIE,raw,seconds),cookie(FLOW_COOKIE,'',0)]);
 }catch{
  if(mintedHash)await db.prepare("UPDATE customer_signup_sessions_v1 SET status='revoked',session_version=session_version+1 WHERE session_hash=? AND status='active'").bind(mintedHash).run();
  // Ambiguous provider redemption is never retried, including worker crashes.
  await db.prepare("UPDATE customer_signup_flows_v1 SET status='failed' WHERE state_hash=? AND status='processing'").bind(stateHash).run();
  return response(400,undefined,{'set-cookie':cookie(FLOW_COOKIE,'',0)});
 }
}
async function logout(request,env){
 if(request.headers.get('origin')!==ORIGIN)deny();const raw=credential(request,SESSION_COOKIE);
 await env.NEW_CUSTOMER_STAGE_DB.prepare("UPDATE customer_signup_sessions_v1 SET status='revoked',session_version=session_version+1 WHERE session_hash=? AND status='active'")
  .bind(await sha256(raw)).run();
 return redirect(ORIGIN+'/',[cookie(SESSION_COOKIE,'',0),cookie(FLOW_COOKIE,'',0)]);
}
export async function handleNewCustomerIdentityBrowser(request,env,{clock=Date.now,fetcher=globalThis.fetch}={}){
 const url=new URL(request.url);
 if(url.origin!==ORIGIN||!['/auth/start','/auth/callback','/auth/logout'].includes(url.pathname))return response(404,'Not found.');
 if(!admitted(env))return response(503);
 const allowed=url.pathname==='/auth/logout'?'POST':'GET';if(request.method!==allowed)return response(405,undefined,{allow:allowed});
 try{
  const now=timeSource(clock);
  if(url.pathname==='/auth/start')return await start(request,url,env,now);
  if(url.pathname==='/auth/callback')return await callback(request,url,env,now,fetcher);
  return await logout(request,env);
 }catch{return response(400);}
}
