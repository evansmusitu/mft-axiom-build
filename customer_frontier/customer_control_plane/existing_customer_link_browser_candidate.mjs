// Isolated staging legacy-account linkage. No production writes or OAuth minting.
const ORIGIN='https://axiom-customer-staging.mftintelligence.com';
const ISSUER='https://musitu-whatsapp-staging-mpqgsc.eu1.zitadel.cloud';
const SESSION='__Host-axiom_customer',CSRF='__Host-axiom_link_csrf';
const UUID=/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const OPAQUE=/^[A-Za-z0-9_-]{43}$/;
const sha=async value=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(value))),x=>x.toString(16).padStart(2,'0')).join('');
const random=()=>btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32)))).replaceAll('+','-').replaceAll('/','_').replace(/=+$/,'');
const cookie=(value,age)=>`${CSRF}=${value}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=${age}`;
const headers=()=>({'cache-control':'no-store','pragma':'no-cache','referrer-policy':'no-referrer','x-content-type-options':'nosniff'});
const redirect=path=>new Response(null,{status:303,headers:{...headers(),location:ORIGIN+path}});
const json=(value,status=200)=>Response.json(value,{status,headers:headers()});
const deny=()=>{throw Error('account_link_denied');};
function clockSource(clock){let last=0;return ()=>{const n=clock();if(!Number.isSafeInteger(n)||n<last)deny();last=n;return n;};}
function credential(request,name,required=true){
 if(request.headers.has('authorization'))deny();
 const raw=request.headers.get('cookie')||'';if(raw.length>8192)deny();
 const values=raw.split(';').map(x=>x.trim()).filter(x=>x.split('=',1)[0]===name).map(x=>x.slice(name.length+1));
 if(values.length>1||(required&&values.length!==1)||(values.length&&!OPAQUE.test(values[0])))deny();return values[0];
}
async function textBody(request,limit){
 if(!request.body)deny();const reader=request.body.getReader();let size=0;const parts=[];
 try{for(;;){const {value,done}=await reader.read();if(done)break;size+=value.byteLength;if(size>limit){await reader.cancel();deny();}parts.push(value);}}
 finally{reader.releaseLock();}
 const bytes=new Uint8Array(size);let i=0;for(const p of parts){bytes.set(p,i);i+=p.byteLength;}
 return new TextDecoder('utf-8',{fatal:true}).decode(bytes);
}
function page(title,content,{status=200,setCookie}={}){
 const html='<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+title+'</title><style>body{font:17px system-ui;margin:0;background:#f4f6f8;color:#142235}main{max-width:620px;margin:7vh auto;padding:30px;background:white;border:1px solid #d9e0e8;border-radius:16px}label{display:block;margin:22px 0 8px;font-weight:650}input,button{box-sizing:border-box;width:100%;font:inherit;padding:13px;border-radius:9px;border:1px solid #8b9aae}button{margin-top:20px;background:#172e4d;color:white;cursor:pointer}p{line-height:1.55}code{overflow-wrap:anywhere}a{color:#174f91}</style></head><body><main><h1>'+title+'</h1>'+content+'</main></body></html>';
 const h=new Headers({...headers(),'content-type':'text/html; charset=utf-8','content-security-policy':"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"});
 if(setCookie)h.set('set-cookie',setCookie);return new Response(html,{status,headers:h});
}
async function session(db,hash,now){
 const row=await db.prepare(`SELECT s.* FROM customer_idp_sessions_v1 s JOIN customer_idp_flows_v1 f ON f.state_hash=s.flow_hash
  WHERE s.session_hash=? AND s.status='active' AND f.status='complete' AND s.expires_at_ms>? AND s.created_at_ms<=? AND s.auth_time_ms<=?`)
  .bind(hash,now,now,now).first();
 if(!row||row.issuer!==ISSUER||typeof row.subject!=='string'||row.subject.length<1||row.subject.length>240||/[\u0000-\u001f\u007f]/.test(row.subject)||
  ![row.auth_time_ms,row.created_at_ms,row.expires_at_ms,row.session_version].every(Number.isSafeInteger)||
  row.session_version<1||row.expires_at_ms-row.auth_time_ms>300000||row.auth_time_ms>row.created_at_ms)deny();
 return row;
}
async function sameSession(db,prior,now){
 const next=await session(db,prior.session_hash,now);
 if(next.issuer!==prior.issuer||next.subject!==prior.subject||next.session_version!==prior.session_version)deny();return next;
}
async function mapping(db,s){
 const identity=await db.prepare('SELECT id FROM identities WHERE issuer=? AND external_sub=?').bind(s.issuer,s.subject).first();
 if(!identity)return null;
 const rows=await db.prepare(`SELECT i.id AS identity_id,l.tenant_id,l.customer_id,l.proof_id,l.proof_sha256,l.status AS link_status,
  m.role,m.status AS membership_status,t.status AS tenant_status FROM identities i
  LEFT JOIN canonical_customer_links l ON l.identity_id=i.id LEFT JOIN memberships m ON m.identity_id=i.id AND m.tenant_id=l.tenant_id
  LEFT JOIN tenants t ON t.id=l.tenant_id WHERE i.id=?`).bind(identity.id).all();
 const row=rows.results?.[0];
 if(rows.results?.length!==1||!row||row.link_status!=='active'||row.membership_status!=='active'||row.tenant_status!=='active'||!UUID.test(row.customer_id))deny();
 return row;
}
async function authority(env,s,csrf,now,{keyHash,customer}={}){
 const challenge=await sha(random()),binding=await sha(JSON.stringify(['axiom-existing-account-consent-v1',ORIGIN,s.issuer,s.subject,s.session_hash,s.session_version,csrf]));
 const start=now(),activeOnly=keyHash===undefined;
 const r=await env.EXISTING_CUSTOMER_PROOF.fetch(new Request('https://axiom-internal/account/ownership/'+(activeOnly?'active':'prove'),{
  method:'POST',headers:{'content-type':'application/json','x-axiom-purpose':'existing-customer-ownership'},
  body:JSON.stringify({challenge,session_binding_sha256:binding,...(activeOnly?{customer_id:customer}:{key_sha256:keyHash})}),redirect:'manual',signal:AbortSignal.timeout(5000)}));
 if(r.status!==200)deny();const p=JSON.parse(await textBody(r,4096));
 const expected=(activeOnly?'challenge,customer_id,customer_status,expires_at_ms,ok,release_qualified,schema,session_binding_sha256,verified_at_ms':
  'authority_subject,challenge,customer_id,customer_status,expires_at_ms,legacy_ownership_verified,ok,proof_id,release_qualified,schema,session_binding_sha256,verified_at_ms');
 const current=now();
 if(!p||Object.keys(p).sort().join(',')!==expected||p.ok!==true||p.release_qualified!==false||p.challenge!==challenge||p.session_binding_sha256!==binding||
  !UUID.test(p.customer_id)||p.customer_status!=='active'||p.schema!==(activeOnly?'musitu.axiom.existing-customer-active-status.v1':'musitu.axiom.existing-customer-key-proof.v1')||
  !Number.isSafeInteger(p.verified_at_ms)||!Number.isSafeInteger(p.expires_at_ms)||p.verified_at_ms<start||p.verified_at_ms>current||
  p.expires_at_ms<=current||p.expires_at_ms-p.verified_at_ms>10000||current-start>5000||
  (activeOnly?p.customer_id!==customer:(p.legacy_ownership_verified!==true||p.authority_subject!=='existing-production-customer-store'||!/^legacy-key-[0-9a-f-]{36}$/.test(p.proof_id))))deny();
 return p;
}
async function link(db,s,p,now,binding,prepared){
 const existing=await mapping(db,s);
 if(existing){if(existing.customer_id!==p.customer_id)deny();return {...existing,created:false};}
 const tenant=crypto.randomUUID(),identity=crypto.randomUUID(),consent='consent-'+crypto.randomUUID();
 const digest=await sha(JSON.stringify({schema:'musitu.axiom.existing-account-staging-consent.v1',issuer:s.issuer,subject:s.subject,
  customer_id:p.customer_id,tenant_id:tenant,identity_id:identity,proof_id:p.proof_id,consent_id:consent,
  authority_subject:p.authority_subject,session_binding_sha256:binding,verified_at_ms:p.verified_at_ms,origin:ORIGIN}));
 const planned={identity_id:identity,tenant_id:tenant,customer_id:p.customer_id,proof_id:p.proof_id,proof_sha256:digest,role:'owner',created:true};
 prepared(planned);
 // This final conditional NOT NULL value makes any session revocation/expiry
 // inside the D1 batch abort the entire transaction, including tenant/membership.
 // The source IdP session and canonical mapping use the SAME staging D1 here.
 const guard=`EXISTS(SELECT 1 FROM customer_idp_sessions_v1 s JOIN customer_idp_flows_v1 f ON f.state_hash=s.flow_hash
  WHERE s.session_hash=? AND s.session_version=? AND s.status='active' AND f.status='complete'
   AND s.issuer=? AND s.subject=? AND s.expires_at_ms>CAST(unixepoch('subsec')*1000 AS INTEGER)
   AND s.created_at_ms<=CAST(unixepoch('subsec')*1000 AS INTEGER))`;
 try{
  const result=await db.batch([
   db.prepare('INSERT INTO tenants(id,name,status) VALUES(?,?,?)').bind(tenant,'AXIOM workspace','active'),
   db.prepare('INSERT INTO identities(id,issuer,external_sub) VALUES(?,?,?)').bind(identity,s.issuer,s.subject),
   db.prepare('INSERT INTO memberships(tenant_id,identity_id,role,status) VALUES(?,?,?,?)').bind(tenant,identity,'owner','active'),
   db.prepare(`INSERT INTO canonical_customer_links(identity_id,tenant_id,customer_id,link_kind,proof_id,proof_sha256,consent_id,authority_subject)
    VALUES(?,?,CASE WHEN ${guard} THEN ? ELSE NULL END,'legacy',?,?,?,?)`)
    .bind(identity,tenant,s.session_hash,s.session_version,s.issuer,s.subject,p.customer_id,p.proof_id,digest,consent,p.authority_subject),
  ]);
  if(result.length!==4||result.some(x=>x?.meta?.changes!==1))deny();
 }catch{
  // Another genuinely authorized request may have won. It may not select a
  // different account or resurrect a revoked mapping. Failed batches add no rows.
  const prior=await mapping(db,s);if(prior&&prior.customer_id===p.customer_id)return {...prior,created:prior.identity_id===identity&&prior.proof_id===p.proof_id};deny();
 }
 return planned;
}
async function revokeUnexposedLink(db,row){
 if(!row?.created)return;
 await db.prepare("UPDATE canonical_customer_links SET status='revoked' WHERE identity_id=? AND proof_id=? AND status='active'")
  .bind(row.identity_id,row.proof_id).run();
}
export async function handleExistingCustomerLink(request,env,{clock=Date.now}={}){
 const url=new URL(request.url);
 if(url.origin!==ORIGIN||!['/account','/account/link','/v1/customer/identity'].includes(url.pathname)||url.search)return json({ok:false},404);
 if(!['GET','POST'].includes(request.method)||(request.method==='POST'&&url.pathname!=='/account/link'))return json({ok:false},405);
 if(env.CUSTOMER_LINK_STAGING_ADMITTED!=='qualified_staging'||env.EXISTING_CUSTOMER_PROOF_QUALIFIED!=='qualified_private_binding'||
  !env.CUSTOMER_LINK_DB?.prepare||!env.CUSTOMER_LINK_DB?.batch||!env.EXISTING_CUSTOMER_PROOF?.fetch)return json({ok:false,error:'account_link_not_available',release_qualified:false},503);
 const db=env.CUSTOMER_LINK_DB,now=clockSource(clock);let linked;
 try{
  let s;
  try{s=await session(db,await sha(credential(request,SESSION)),now());}catch{return request.method==='GET'?redirect('/auth/start'):page('Sign-in required','<p>Sign in again before linking your existing account.</p><a href="/auth/start">Sign in</a>',{status:401});}
  if(request.method==='GET'){
   const m=await mapping(db,s);
   if(m){
    await authority(env,s,'account-read',now,{customer:m.customer_id});await sameSession(db,s,now());
    const fresh=await mapping(db,s);if(!fresh||fresh.customer_id!==m.customer_id||fresh.proof_id!==m.proof_id)deny();await sameSession(db,s,now());
    if(now()>=s.expires_at_ms)deny();
    if(url.pathname==='/v1/customer/identity')return json({ok:true,customer_id:fresh.customer_id,tenant_id:fresh.tenant_id,role:fresh.role,scope:'staging_account_identity',release_qualified:false});
    return page('Existing Axiom account linked','<p>You are signed in with your verified identity and linked existing Axiom account.</p><p>Account ID: <code>'+fresh.customer_id+'</code></p><p>This staging page confirms your account link. ChatGPT continuity and customer workspace features still require acceptance.</p><form method="post" action="/auth/logout"><button type="submit">Sign out</button></form>');
   }
   if(url.pathname==='/v1/customer/identity')return json({ok:false,error:'account_ownership_required',release_qualified:false},409);
   const csrf=random(),age=Math.min(300,Math.floor((s.expires_at_ms-now())/1000));if(age<1)deny();
   return page('Link your existing Axiom account','<p>Your identity is verified. Enter the original MUSITU Axiom account key to confirm control of your existing account.</p><form method="post" action="/account/link"><input type="hidden" name="csrf" value="'+csrf+'"><input type="hidden" name="consent" value="link_existing_account_v1"><label for="account-key">MUSITU Axiom account key</label><input id="account-key" name="musitu_account_key" type="password" autocomplete="off" required maxlength="512"><p>By choosing “Link my existing account”, you connect this verified sign-in to the existing account identified by your key. The key is used only for verification and is not stored.</p><button type="submit">Link my existing account</button></form><p><a href="/auth/start">Sign in again</a></p>',{setCookie:cookie(csrf,age)});
  }
  if(request.headers.get('origin')!==ORIGIN||(request.headers.has('sec-fetch-site')&&request.headers.get('sec-fetch-site')!=='same-origin')||
   !/^application\/x-www-form-urlencoded(?:;\s*charset=UTF-8)?$/i.test(request.headers.get('content-type')||''))deny();
  const form=new URLSearchParams(await textBody(request,2048));
  if([...form.keys()].sort().join(',')!=='consent,csrf,musitu_account_key'||form.get('consent')!=='link_existing_account_v1')deny();
  const csrf=credential(request,CSRF);if(form.get('csrf')!==csrf)deny();
  const key=form.get('musitu_account_key');if(typeof key!=='string'||key.length<24||key.length>512||!/^[\x21-\x7e]+$/.test(key))deny();
  const keyHash=await sha(key),proof=await authority(env,s,csrf,now,{keyHash});await sameSession(db,s,now());
  linked=await link(db,s,proof,now,proof.session_binding_sha256,value=>{linked=value;});
  // Recheck the original key and live session after persistence before exposing
  // success. An unavailable/revoked proof never leaves a newly usable mapping.
  const confirmed=await authority(env,s,csrf,now,{keyHash});if(confirmed.customer_id!==linked.customer_id)deny();
  await sameSession(db,s,now());const current=await mapping(db,s);
  if(!current||current.customer_id!==linked.customer_id||current.proof_id!==linked.proof_id||now()>=s.expires_at_ms)deny();
  const r=redirect('/account');r.headers.set('set-cookie',cookie('',0));return r;
 }catch{
  try{await revokeUnexposedLink(db,linked);}catch{
   return page('Account link needs review','<p>The outcome could not be confirmed. Contact support before trying again.</p>',{status:503,setCookie:cookie('',0)});
  }
  return page('Unable to link account','<p>Your account link could not be verified. Check your original account key or contact support.</p><a href="/account/link">Return to account linking</a>',{status:403,setCookie:cookie('',0)});
 }
}
