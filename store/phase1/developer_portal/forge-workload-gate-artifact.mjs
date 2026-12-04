// Private artifact quarantine candidate. Storage must supply immutable, private sealing.
// Ambiguous database commit retains sealed bytes for reconciliation; never destroy a possibly referenced object.
import {createHash} from 'node:crypto';
const PRODUCT='musitu-foundry-forge',PENDING='pending_artifact_verification',STATUS='quarantined_unscanned';
const SHA=/^[a-f0-9]{40}$/,DIGEST=/^[a-f0-9]{64}$/,ID=/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const KEY=/^private\/forge\/[a-f0-9]{48}$/,MAX=1073741824;
function valid(v,re){return typeof v==='string'&&re.test(v);}
function exact(o,keys){return o&&typeof o==='object'&&!Array.isArray(o)&&Object.keys(o).length===keys.length&&keys.every(k=>Object.hasOwn(o,k));}
function session(i){return i&&i.productId===PRODUCT&&valid(i.sourceCommit,SHA)&&valid(i.replayDigest,DIGEST)&&valid(i.sessionDigest,DIGEST)&&Number.isSafeInteger(i.expiresAt);}
function size(n){return Number.isSafeInteger(n)&&n>0&&n<=MAX;}
function admission(a,i){return session(i)&&exact(a,['id','productId','sourceCommit','artifactSha256','artifactBytes','status'])&&valid(a.id,ID)&&a.productId===PRODUCT&&a.sourceCommit===i.sourceCommit&&valid(a.artifactSha256,DIGEST)&&size(a.artifactBytes)&&a.status===PENDING;}
function receipt(r,i,aid,a){
 return session(i)&&exact(r,['id','admissionId','productId','sourceCommit','artifactSha256','artifactBytes','status'])&&valid(r.id,ID)&&r.admissionId===aid&&r.productId===PRODUCT&&r.sourceCommit===i.sourceCommit&&valid(r.artifactSha256,DIGEST)&&size(r.artifactBytes)&&r.status===STATUS&&(!a||(r.artifactSha256===a.artifactSha256&&r.artifactBytes===a.artifactBytes));
}
export function createPostgresForgeArtifacts({query}={}){
 if(typeof query!=='function')throw Error('invalid_forge_database');
 const tuple=i=>[i.replayDigest,i.sessionDigest,i.sourceCommit,i.expiresAt];
 return Object.freeze({
  async record(i,a,key){
   if(!admission(a,i)||!valid(key,KEY))return {kind:'denied'};
   try{
    const result=await query('SELECT store_forge_private.record_artifact($1,$2,$3,$4,$5,$6,$7,$8) AS record',[...tuple(i),a.id,a.artifactSha256,a.artifactBytes,key]);
    if(!Array.isArray(result?.rows)||result.rows.length!==1||!Object.hasOwn(result.rows[0],'record'))return {kind:'unknown'};
    const r=result.rows[0].record;
    if(r===null)return {kind:'denied'};
    return receipt(r,i,a.id,a)?{kind:'created',receipt:r}:{kind:'unknown'};
   }catch{return {kind:'unknown'};}
  },
  async read(i,aid){
   if(!session(i)||!valid(aid,ID))return null;
   try{
    const result=await query('SELECT store_forge_private.read_artifact_receipt($1,$2,$3,$4,$5) AS record',[...tuple(i),aid]);
    const r=result?.rows?.[0]?.record;
    return Array.isArray(result?.rows)&&result.rows.length===1&&receipt(r,i,aid)?r:null;
   }catch{return null;}
  }
 });
}
function denial(status){const e=Error('artifact_denied');e.httpStatus=status;return e;}
function refuse(status){throw denial(status);}
export async function intakeForgeArtifact({req,identity,admission:pending,storage,repository,revalidateSession}={}){
 if(!admission(pending,identity))refuse(404);
 if(req?.headers?.get('content-type')!=='application/octet-stream')refuse(415);
 const encoding=req.headers.get('content-encoding');
 if(encoding!==null&&encoding!=='identity')refuse(415);
 const length=req.headers.get('content-length');
 if(length!==null&&(!/^[1-9][0-9]*$/.test(length)||Number(length)!==pending.artifactBytes))refuse(413);
 if(!req.body?.getReader||typeof storage?.begin!=='function'||typeof storage?.revoke!=='function'||typeof repository?.record!=='function'||typeof revalidateSession!=='function')refuse(503);
 if(req.signal?.aborted)refuse(408);
 let stream=null,reader=null,key=null,commit='not_attempted',total=0,readerCancellation=null;
 const cancelReader=()=>{
  if(!reader)return;
  if(!readerCancellation){try{readerCancellation=Promise.resolve(reader.cancel()).catch(()=>{});}catch{readerCancellation=Promise.resolve();}}
 };
 let rejectAbort;
 const abortGate=new Promise((_,reject)=>{rejectAbort=reject;});
 void abortGate.catch(()=>{});
 const onAbort=()=>{cancelReader();rejectAbort(denial(408));};
 try{
  stream=await storage.begin({expectedBytes:pending.artifactBytes,expectedSha256:pending.artifactSha256,admissionId:pending.id});
  if(!stream||!['write','seal','abort'].every(k=>typeof stream[k]==='function'))refuse(503);
  reader=req.body.getReader();req.signal?.addEventListener('abort',onAbort,{once:true});
  if(req.signal?.aborted)refuse(408);
  const digest=createHash('sha256');
  for(;;){
   if(req.signal?.aborted)refuse(408);
   const chunk=await Promise.race([reader.read(),abortGate]);
   if(req.signal?.aborted)refuse(408);
   if(chunk.done)break;
   if(!(chunk.value instanceof Uint8Array))refuse(422);
   const data=Buffer.from(chunk.value);
   if(!data.length)continue;
   total+=data.length;if(total>pending.artifactBytes)refuse(413);
   digest.update(data);await stream.write(data);
  }
  if(total!==pending.artifactBytes||digest.digest('hex')!==pending.artifactSha256)refuse(422);
  if(req.signal?.aborted)refuse(408);
  if(await revalidateSession()!==true)refuse(401);
  key=await stream.seal();if(!valid(key,KEY))refuse(503);
  if(req.signal?.aborted)refuse(408);
  if(await revalidateSession()!==true)refuse(401);
  if(req.signal?.aborted)refuse(408);
  // From here on a lost acknowledgement may mean a committed receipt.
  commit='unknown';
  const result=await repository.record(identity,pending,key);
  if(result?.kind==='denied'){commit='not_attempted';refuse(409);}
  if(result?.kind!=='created'||!receipt(result.receipt,identity,pending.id,pending))refuse(503);
  commit='confirmed';return result.receipt;
 }catch(e){
  if(commit==='not_attempted'){
   try{await stream?.abort?.();}catch{}
   if(valid(key,KEY))try{await storage.revoke(key);}catch{}
  }
  throw e?.message==='artifact_denied'?e:denial(503);
 }finally{
  req.signal?.removeEventListener('abort',onAbort);
  if(reader){cancelReader();try{reader.releaseLock();}catch{}}
 }
}

// Optional laboratory HTTP extension. Hosted service deliberately does not enable
// binary intake until a separately qualified private object-storage adapter exists.
export function createForgeArtifactHttp({base,authority,admissions,repository,storage}={}){
 if(typeof base!=='function'||typeof authority?.authorize!=='function'||typeof admissions?.read!=='function'||
    typeof repository?.record!=='function'||typeof repository?.read!=='function'||typeof storage?.begin!=='function'||typeof storage?.revoke!=='function')
  throw Error('invalid_forge_artifact_configuration');
 const reply=(status,value)=>new Response(JSON.stringify(value),{status,headers:{'content-type':'application/json; charset=utf-8','cache-control':'no-store','x-content-type-options':'nosniff'}});
 const fail=status=>reply(status,{error:'artifact_denied'});
 return async req=>{
  try{
   const url=new URL(req.url);
   const match=/^\/v1\/forge\/admissions\/([a-f0-9-]+)\/(artifact|artifact-receipt)$/.exec(url.pathname);
   if(!match||!valid(match[1],ID))return base(req);
   const upload=match[2]==='artifact'&&req.method==='PUT';
   const read=match[2]==='artifact-receipt'&&req.method==='GET';
   if(url.search||url.hash||(!upload&&!read))return fail(404);
   const bearer=/^Bearer ([A-Za-z0-9_.-]{1,8192})$/.exec(req.headers.get('authorization')||'');
   if(!bearer)return fail(401);
   const permission=upload?'artifacts:upload':'receipts:read';
   let identity;
   try{identity=await authority.authorize(bearer[1],permission);}catch{return fail(401);}
   if(!session(identity))return fail(401);
   if(read){
    const found=await repository.read(identity,match[1]);
    return receipt(found,identity,match[1])?reply(200,found):fail(404);
   }
   const pending=await admissions.read(identity,match[1]);
   if(!admission(pending,identity)||pending.id!==match[1])return fail(404);
   const revalidateSession=async()=>{
    try{
     const next=await authority.authorize(bearer[1],permission);
     return session(next)&&['productId','sourceCommit','replayDigest','sessionDigest','expiresAt'].every(k=>next[k]===identity[k]);
    }catch{return false;}
   };
   const result=await intakeForgeArtifact({req,identity,admission:pending,storage,repository,revalidateSession});
   return reply(200,result);
  }catch(e){
   const allowed=[401,404,408,409,413,415,422,503];
   return fail(allowed.includes(e?.httpStatus)?e.httpStatus:503);
  }
 };
}
