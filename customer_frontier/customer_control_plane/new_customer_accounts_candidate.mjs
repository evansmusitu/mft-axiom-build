// New accounts only. Production writes are INSERTs of a newly reserved UUID;
// no legacy keys, customer updates, copied entitlements or synthetic approvals.
export const NEW_CUSTOMER_ORIGIN='https://axiom-customer-staging.mftintelligence.com';
export const NEW_CUSTOMER_ISSUER='https://musitu-whatsapp-staging-mpqgsc.eu1.zitadel.cloud';
export const NEW_CUSTOMER_COHORT_START=Date.parse('2026-12-02T22:00:00Z');
const SESSION='__Host-axiom_signup',CSRF='__Host-axiom_signup_csrf';
const opaque=v=>typeof v==='string'&&/^[A-Za-z0-9_-]{43}$/.test(v);
const uuid=v=>typeof v==='string'&&/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(v);
const sha=async s=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(s))),n=>n.toString(16).padStart(2,'0')).join('');
const random=()=>btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32)))).replaceAll('+','-').replaceAll('/','_').replace(/=+$/,'');
class Refusal extends Error {constructor(code,status=403){super(code);this.status=status;}}
const deny=(code='signup_not_verified',status=403)=>{throw new Refusal(code,status);};
const h=()=>({'cache-control':'no-store','pragma':'no-cache','referrer-policy':'no-referrer','x-content-type-options':'nosniff'});
const redirect=path=>new Response(null,{status:303,headers:{...h(),location:NEW_CUSTOMER_ORIGIN+path}});
const cookie=(value,age)=>`${CSRF}=${value}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=${age}`;
export function newCustomerPage(title,content,{status=200,setCookie}={}){
 const headers=new Headers({...h(),'content-type':'text/html; charset=utf-8','content-security-policy':"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"});
 if(setCookie)headers.set('set-cookie',setCookie);
 return new Response('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+title+'</title><style>body{font:17px system-ui;margin:0;background:#f4f6f8;color:#142235}main{max-width:660px;margin:7vh auto;padding:30px;background:white;border:1px solid #d9e0e8;border-radius:16px}p{line-height:1.6}button{font:inherit;padding:13px 20px;border:0;border-radius:9px;background:#172e4d;color:white;cursor:pointer}a{color:#174f91}code{overflow-wrap:anywhere}</style></head><body><main><h1>'+title+'</h1>'+content+'</main></body></html>',{status,headers});
}
function credential(request,name){
 if(request.headers.has('authorization'))deny();const raw=request.headers.get('cookie')||'';if(raw.length>8192)deny();
 const values=raw.split(';').map(s=>s.trim()).filter(s=>s.split('=',1)[0]===name).map(s=>s.slice(name.length+1));
 if(values.length!==1||!opaque(values[0]))deny();return values[0];
}
function clockSource(clock){let last=0;return ()=>{const n=clock();if(!Number.isSafeInteger(n)||n<last||n<NEW_CUSTOMER_COHORT_START)deny();last=n;return n;};}
export async function newCustomerSession(request,db,now){
 const hash=await sha(credential(request,SESSION));
 const row=await db.prepare(`SELECT s.* FROM customer_signup_sessions_v1 s JOIN customer_signup_flows_v1 f ON f.state_hash=s.flow_hash
  WHERE s.session_hash=? AND s.status='active' AND f.status='complete' AND s.expires_at_ms>? AND s.created_at_ms<=? AND s.auth_time_ms<=?`).bind(hash,now,now,now).first();
 if(!row||row.issuer!==NEW_CUSTOMER_ISSUER||typeof row.subject!=='string'||row.subject.length<1||row.subject.length>240||/[\u0000-\u001f\u007f]/.test(row.subject)||
  typeof row.verified_email!=='string'||row.verified_email.length>254||!row.verified_email.includes('@')||/[\s\u0000-\u001f\u007f]/.test(row.verified_email)||
  ![row.auth_time_ms,row.created_at_ms,row.expires_at_ms,row.session_version].every(Number.isSafeInteger)||row.session_version<1||
  row.created_at_ms<NEW_CUSTOMER_COHORT_START||row.auth_time_ms>row.created_at_ms||row.expires_at_ms-row.auth_time_ms>300000)deny();
 return row;
}
async function fresh(request,db,prior,now){const s=await newCustomerSession(request,db,now);if(s.session_hash!==prior.session_hash||s.session_version!==prior.session_version||s.subject!==prior.subject||s.issuer!==prior.issuer||s.verified_email!==prior.verified_email)deny();return s;}
async function body(request){
 if(!request.body)deny();let size=0;const chunks=[],reader=request.body.getReader();
 try{for(;;){const {value,done}=await reader.read();if(done)break;size+=value.byteLength;if(size>1024){await reader.cancel();deny();}chunks.push(value);}}finally{reader.releaseLock();}
 const bytes=new Uint8Array(size);let i=0;for(const c of chunks){bytes.set(c,i);i+=c.byteLength;}return new TextDecoder('utf-8',{fatal:true}).decode(bytes);
}
async function reservation(db,s){
 const r=await db.prepare('SELECT * FROM customer_signup_reservations_v1 WHERE issuer=? AND subject=?').bind(s.issuer,s.subject).first();
 if(!r)return null;
 if(r.status==='revoked'||r.email!==s.verified_email.toLowerCase()||r.created_at_ms<NEW_CUSTOMER_COHORT_START||!uuid(r.customer_id)||!uuid(r.identity_id)||!uuid(r.tenant_id)||
  typeof r.proof_id!=='string'||!/^new-customer-[0-9a-f-]{36}$/.test(r.proof_id)||Date.parse(r.created_at)!==r.created_at_ms)deny('signup_needs_review',409);
 return r;
}
async function reserve(db,s,now){
 const previous=await reservation(db,s);if(previous)return previous;
 // Older identities and memberships are never rebound, reset or reactivated.
 if(await db.prepare('SELECT id FROM identities WHERE issuer=? AND external_sub=?').bind(s.issuer,s.subject).first())deny('signup_needs_review',409);
 const time=now(),r={issuer:s.issuer,subject:s.subject,email:s.verified_email.toLowerCase(),customer_id:crypto.randomUUID(),identity_id:crypto.randomUUID(),tenant_id:crypto.randomUUID(),
  proof_id:'new-customer-'+crypto.randomUUID(),consent_id:'new-account-consent-'+crypto.randomUUID(),created_at:new Date(time).toISOString(),created_at_ms:time};
 try{
  const result=await db.prepare(`INSERT INTO customer_signup_reservations_v1(issuer,subject,email,customer_id,identity_id,tenant_id,proof_id,consent_id,created_at,created_at_ms)
   SELECT ?,?,?,?,?,?,?,?,?,? WHERE EXISTS(SELECT 1 FROM customer_signup_sessions_v1 WHERE session_hash=? AND session_version=? AND status='active'
   AND expires_at_ms>CAST(unixepoch('subsec')*1000 AS INTEGER))`).bind(r.issuer,r.subject,r.email,r.customer_id,r.identity_id,r.tenant_id,r.proof_id,r.consent_id,r.created_at,r.created_at_ms,s.session_hash,s.session_version).run();
  if(result?.meta?.changes!==1)deny();
 }catch(e){const prior=await reservation(db,s);if(prior)return prior;if(e instanceof Refusal)throw e;deny('signup_needs_review',409);}
 return await reservation(db,s);
}
async function customer(db,r,{allowInsert=false}={}){
 const read=async()=>{
  const rows=(await db.prepare('SELECT id,email,status,created_at,plan FROM customers WHERE id=? OR lower(email)=? LIMIT 2').bind(r.customer_id,r.email).all()).results;
  if(!Array.isArray(rows)||rows.length>1)deny('email_already_registered',409);
  if(!rows.length)return null;const c=rows[0];
  if(c.id!==r.customer_id||c.email!==r.email||c.created_at!==r.created_at)deny('email_already_registered',409);
  if(c.status!=='active')deny('signup_needs_review',409);return c;
 };
 let existing=await read();if(existing)return existing;if(!allowInsert)deny('signup_needs_review',409);
 try{
  // Use the account store's existing developer default. No key, credit,
  // entitlement override, payment record or older customer is changed.
  await db.prepare(`INSERT INTO customers(id,email,name,status,created_at,updated_at)
   SELECT ?,?,'AXIOM customer','active',?,? WHERE NOT EXISTS(SELECT 1 FROM customers WHERE id=? OR lower(email)=?)`)
   .bind(r.customer_id,r.email,r.created_at,r.created_at,r.customer_id,r.email).run();
 }catch{existing=await read();if(existing)return existing;deny('signup_unavailable',503);}
 existing=await read();if(!existing)deny('signup_unavailable',503);return existing;
}
async function linked(db,s,r){
 const m=await db.prepare(`SELECT l.identity_id,l.tenant_id,l.customer_id,l.proof_id,l.status AS link_status,m.status AS membership_status,t.status AS tenant_status,m.role
  FROM canonical_customer_links l JOIN identities i ON i.id=l.identity_id JOIN memberships m ON m.identity_id=i.id AND m.tenant_id=l.tenant_id
  JOIN tenants t ON t.id=m.tenant_id WHERE i.issuer=? AND i.external_sub=?`).bind(s.issuer,s.subject).all();
 if(!m.results?.length)return null;
 const row=m.results[0];if(m.results.length!==1||row.link_status!=='active'||row.membership_status!=='active'||row.tenant_status!=='active'||
  row.identity_id!==r.identity_id||row.tenant_id!==r.tenant_id||row.customer_id!==r.customer_id||row.proof_id!==r.proof_id||row.role!=='owner')deny('signup_needs_review',409);
 return row;
}
async function activate(db,s,r){
 const prior=await linked(db,s,r);if(prior){if(r.status!=='active')deny('signup_needs_review',409);return prior;}
 if(r.status!=='prepared')deny('signup_needs_review',409);
 const digest=await sha(JSON.stringify(['axiom-new-account-consent-20261203-v1',r.issuer,r.subject,r.customer_id,r.tenant_id,r.proof_id,r.consent_id,r.created_at]));
 const guard=`EXISTS(SELECT 1 FROM customer_signup_sessions_v1 s JOIN customer_signup_flows_v1 f ON f.state_hash=s.flow_hash
  WHERE s.session_hash=? AND s.session_version=? AND s.status='active' AND f.status='complete'
  AND s.issuer=? AND s.subject=? AND s.expires_at_ms>CAST(unixepoch('subsec')*1000 AS INTEGER))`;
 try{
  const results=await db.batch([
   db.prepare("INSERT INTO tenants(id,name,status) VALUES(?,'My AXIOM workspace','active')").bind(r.tenant_id),
   db.prepare('INSERT INTO identities(id,issuer,external_sub) VALUES(?,?,?)').bind(r.identity_id,s.issuer,s.subject),
   db.prepare("INSERT INTO memberships(tenant_id,identity_id,role,status) VALUES(?,?,'owner','active')").bind(r.tenant_id,r.identity_id),
   db.prepare(`INSERT INTO canonical_customer_links(identity_id,tenant_id,customer_id,link_kind,proof_id,proof_sha256,consent_id,authority_subject)
    VALUES(?,?,CASE WHEN ${guard} THEN ? ELSE NULL END,'fresh',?,?,?,'new-customer-consent-20261203')`)
    .bind(r.identity_id,r.tenant_id,s.session_hash,s.session_version,s.issuer,s.subject,r.customer_id,r.proof_id,digest,r.consent_id),
   db.prepare("UPDATE customer_signup_reservations_v1 SET status='active' WHERE issuer=? AND subject=? AND customer_id=? AND status='prepared'").bind(s.issuer,s.subject,r.customer_id),
  ]);
  if(results.length!==5||results.some(x=>x?.meta?.changes!==1))deny();
 }catch(e){const saved=await reservation(db,s),m=saved&&await linked(db,s,saved);if(saved?.status==='active'&&m)return m;if(e instanceof Refusal)throw e;deny('signup_unavailable',503);}
 return await linked(db,s,{...r,status:'active'});
}
function failure(e){
 const code=e instanceof Refusal?e.message:'signup_unavailable',status=e instanceof Refusal?e.status:503;
 const text=code==='email_already_registered'?'This verified email is already registered. Use another verified identity to create a new account.':
  code==='signup_needs_review'?'This account setup needs support review before continuing.':'Account setup could not be completed. Your existing accounts have not been changed.';
 return newCustomerPage('Account setup needs attention','<p>'+text+'</p><p><a href="/auth/start?intent=login">Sign in</a></p>',{status,setCookie:cookie('',0)});
}
export async function handleNewCustomerAccount(request,env,{clock=Date.now}={}){
 const u=new URL(request.url);
 if(u.origin!==NEW_CUSTOMER_ORIGIN||!['/account/setup','/account','/v1/customer/identity'].includes(u.pathname)||u.search)return Response.json({ok:false},{status:404,headers:h()});
 if(!['GET','POST'].includes(request.method)||(request.method==='POST'&&u.pathname!=='/account/setup'))return new Response(null,{status:405,headers:h()});
 if(env.NEW_CUSTOMER_STAGING_ADMITTED!=='qualified_staging'||!env.NEW_CUSTOMER_STAGE_DB?.prepare||!env.NEW_CUSTOMER_STAGE_DB?.batch||!env.NEW_CUSTOMER_ACCOUNT_DB?.prepare)return newCustomerPage('Account setup unavailable','<p>Please try again later.</p>',{status:503});
 const db=env.NEW_CUSTOMER_STAGE_DB,now=clockSource(clock);let s;
 try{s=await newCustomerSession(request,db,now());}catch{return request.method==='GET'?redirect('/auth/start?intent=login'):newCustomerPage('Sign in to continue','<p>Your sign-in has expired. Sign in again to continue setting up your account.</p><a href="/auth/start?intent=login">Sign in</a>',{status:401,setCookie:cookie('',0)});}
 try{
  let r=await reservation(db,s);
  if(request.method==='GET'){
   if(r?.status==='active'){
    const m=await linked(db,s,r);if(!m)deny();await customer(env.NEW_CUSTOMER_ACCOUNT_DB,r);await fresh(request,db,s,now());
    if(u.pathname==='/v1/customer/identity')return Response.json({ok:true,customer_id:m.customer_id,tenant_id:m.tenant_id,role:'owner',account_kind:'new_20261203',release_qualified:false},{headers:h()});
    return newCustomerPage('Your AXIOM account is ready','<p>Your verified sign-in now opens your new personal workspace.</p><p>Account ID: <code>'+m.customer_id+'</code></p><p>Workspace features, payments and ChatGPT connection are still undergoing release verification.</p><form method="post" action="/auth/logout"><button type="submit">Sign out</button></form>');
   }
   if(u.pathname==='/account')return redirect('/account/setup');
   if(u.pathname==='/v1/customer/identity')return Response.json({ok:false,error:'account_setup_required',release_qualified:false},{status:409,headers:h()});
   const csrf=random(),age=Math.floor((s.expires_at_ms-now())/1000);if(age<1||age>300)deny();
   return newCustomerPage('Finish creating your AXIOM account','<p>Your identity and email have been verified. Create a new personal AXIOM account and workspace using this identity.</p><form method="post" action="/account/setup"><input type="hidden" name="csrf" value="'+csrf+'"><input type="hidden" name="consent" value="create_new_account_20261203_v1"><p>Choosing the button creates your account. Account keys and payment are not required for this setup.</p><button type="submit">Create my AXIOM account</button></form>',{setCookie:cookie(csrf,age)});
  }
  if(request.headers.get('origin')!==NEW_CUSTOMER_ORIGIN||(request.headers.has('sec-fetch-site')&&request.headers.get('sec-fetch-site')!=='same-origin')||
   !/^application\/x-www-form-urlencoded(?:;\s*charset=UTF-8)?$/i.test(request.headers.get('content-type')||''))deny();
  const p=new URLSearchParams(await body(request));if([...p.keys()].sort().join(',')!=='consent,csrf'||p.get('consent')!=='create_new_account_20261203_v1'||p.get('csrf')!==credential(request,CSRF))deny();
  r=await reserve(db,s,now);await fresh(request,db,s,now());
  await customer(env.NEW_CUSTOMER_ACCOUNT_DB,r,{allowInsert:true});await fresh(request,db,s,now());
  await activate(db,s,r);r=await reservation(db,s);await customer(env.NEW_CUSTOMER_ACCOUNT_DB,r);await fresh(request,db,s,now());
  const result=redirect('/account');result.headers.set('set-cookie',cookie('',0));return result;
 }catch(e){return failure(e);}
}
