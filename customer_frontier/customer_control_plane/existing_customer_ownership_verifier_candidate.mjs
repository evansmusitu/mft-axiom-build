// STAGING CANDIDATE. A private, read-only legacy-account proof seam.
// It never receives a raw account key, writes production data, creates a customer,
// elevates a role, chooses a customer by email, or certifies a release.
const UUID=/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const HEX=/^[a-f0-9]{64}$/;
export const EXISTING_CUSTOMER_PROOF_SQL=`SELECT k.id AS source_key_id,c.id AS customer_id
 FROM api_keys k JOIN customers c ON c.id=k.customer_id
 WHERE k.key_hash=? AND k.status='active' AND k.revoked_at IS NULL
 AND c.status='active' AND (k.expires_at IS NULL OR k.expires_at>?)
 AND substr(k.id,1,13)!='oauth_access_' AND coalesce(k.label,'')!='chatgpt-oauth-access' LIMIT 2`;
const response=(status,body)=>Response.json(body,{status,headers:{'cache-control':'no-store','referrer-policy':'no-referrer','x-content-type-options':'nosniff'}});
async function readBody(request,activeOnly){
 if(request.headers.get('content-type')!=='application/json'||!request.body)throw Error('denied');
 const reader=request.body.getReader();const parts=[];let size=0;
 try{for(;;){const {value,done}=await reader.read();if(done)break;size+=value.byteLength;
  if(size>1024){await reader.cancel();throw Error('denied');}parts.push(value);}}
 finally{reader.releaseLock();}
 const bytes=new Uint8Array(size);let offset=0;for(const part of parts){bytes.set(part,offset);offset+=part.byteLength;}
 const text=new TextDecoder('utf-8',{fatal:true}).decode(bytes);
 if(text.includes('\\'))throw Error('denied');
 const p=JSON.parse(text);
 const fields=activeOnly?'challenge,customer_id,session_binding_sha256':'challenge,key_sha256,session_binding_sha256';
 if(!p||Array.isArray(p)||Object.keys(p).sort().join(',')!==fields)throw Error('denied');
 if(![p.challenge,p.session_binding_sha256].every(x=>typeof x==='string'&&HEX.test(x))||
  (activeOnly?!UUID.test(p.customer_id):!(typeof p.key_sha256==='string'&&HEX.test(p.key_sha256))))throw Error('denied');
 // Duplicate JSON keys are ambiguous. Require one occurrence of every accepted
 // key; no nested object or escaped equivalent is a valid contract here.
 for(const name of Object.keys(p))if(text.split('"'+name+'"').length!==2)throw Error('denied');
 return p;
}
export async function handleExistingCustomerProof(request,env,{clock=Date.now}={}){
 const url=new URL(request.url);
 if(url.origin!=='https://axiom-internal'||!['/account/ownership/prove','/account/ownership/active'].includes(url.pathname)||url.search)return response(404,{ok:false});
 if(request.method!=='POST')return response(405,{ok:false});
 if(env.EXISTING_CUSTOMER_PROOF_ADMITTED!=='qualified_staging'||!env.EXISTING_CUSTOMER_DB?.prepare)return response(503,{ok:false});
 try{
  if(request.headers.has('cookie')||request.headers.has('authorization')||request.headers.get('x-axiom-purpose')!=='existing-customer-ownership')throw Error('denied');
  const activeOnly=url.pathname.endsWith('/active'),input=await readBody(request,activeOnly),now=clock();
  if(!Number.isSafeInteger(now)||now<0)throw Error('denied');
  const result=activeOnly?
   await env.EXISTING_CUSTOMER_DB.prepare("SELECT id AS customer_id FROM customers WHERE id=? AND status='active'").bind(input.customer_id).all():
   await env.EXISTING_CUSTOMER_DB.prepare(EXISTING_CUSTOMER_PROOF_SQL).bind(input.key_sha256,new Date(now).toISOString()).all();
  if(result.results?.length!==1)throw Error('denied');
  const row=result.results[0];
  if(!UUID.test(row.customer_id)||(!activeOnly&&(typeof row.source_key_id!=='string'||row.source_key_id.length<1||row.source_key_id.length>160)))throw Error('denied');
  const finished=clock();if(!Number.isSafeInteger(finished)||finished<now||finished-now>5000)throw Error('denied');
  if(activeOnly)return response(200,{ok:true,schema:'musitu.axiom.existing-customer-active-status.v1',
   customer_id:row.customer_id,customer_status:'active',challenge:input.challenge,session_binding_sha256:input.session_binding_sha256,
   verified_at_ms:finished,expires_at_ms:Math.min(finished+10000,now+15000),release_qualified:false});
  return response(200,{ok:true,schema:'musitu.axiom.existing-customer-key-proof.v1',
   customer_id:row.customer_id,customer_status:'active',legacy_ownership_verified:true,
   challenge:input.challenge,session_binding_sha256:input.session_binding_sha256,
   verified_at_ms:finished,expires_at_ms:Math.min(finished+10000,now+15000),
   proof_id:'legacy-key-'+crypto.randomUUID(),authority_subject:'existing-production-customer-store',
   release_qualified:false});
 }catch{return response(401,{ok:false,error:'account_ownership_not_verified'});}
}
