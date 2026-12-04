// Isolated private API candidate, not a hosted deployment. Admission metadata is not artifact verification.
const PRODUCT='musitu-foundry-forge',STATUS='pending_artifact_verification';
const SHA=/^[a-f0-9]{40}$/,DIGEST=/^[a-f0-9]{64}$/,ID=/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const MAX_BYTES=1073741824;
function object(o){return o!==null&&typeof o==='object'&&!Array.isArray(o);}
function exact(o,keys){return object(o)&&Object.keys(o).length===keys.length&&keys.every(k=>Object.hasOwn(o,k));}
function digest(x){return typeof x==='string'&&DIGEST.test(x);}
function id(x){return typeof x==='string'&&ID.test(x);}
function artifact(v){return exact(v,['artifactSha256','artifactBytes'])&&digest(v.artifactSha256)&&Number.isSafeInteger(v.artifactBytes)&&v.artifactBytes>0&&v.artifactBytes<=MAX_BYTES;}

const PRIVATE_FIELDS=Object.freeze(['sourceCommit','deliveryRunId','deliveryWorkflowId','receiptArtifactId','receiptArchiveSha256','readbackRunId','readbackWorkflowId','readbackAttempt','readbackCommit','releaseId','assetId','artifactSha256','artifactBytes']);
const PRIVATE_IDS=['deliveryRunId','deliveryWorkflowId','receiptArtifactId','readbackRunId','readbackWorkflowId','readbackAttempt','releaseId','assetId'];
function privateArtifact(v){
 return exact(v,PRIVATE_FIELDS)&&typeof v.sourceCommit==='string'&&SHA.test(v.sourceCommit)&&typeof v.readbackCommit==='string'&&SHA.test(v.readbackCommit)&&digest(v.receiptArchiveSha256)&&digest(v.artifactSha256)&&
 PRIVATE_IDS.every(k=>Number.isSafeInteger(v[k])&&v[k]>0)&&Number.isSafeInteger(v.artifactBytes)&&v.artifactBytes>0&&v.artifactBytes<=MAX_BYTES;
}
function privateRecord(r,i,expected){
 if(!exact(r,['id','productId','verifierCommit','status',...PRIVATE_FIELDS])||!id(r.id)||r.productId!==PRODUCT||r.verifierCommit!==i.sourceCommit||r.status!==STATUS)return null;
 const p=Object.fromEntries(PRIVATE_FIELDS.map(k=>[k,r[k]]));
 if(!privateArtifact(p))return null;
 if(typeof expected==='string'&&r.id!==expected)return null;
 if(object(expected)&&PRIVATE_FIELDS.some(k=>p[k]!==expected[k]))return null;
 return r;
}
function session(i){return object(i)&&i.productId===PRODUCT&&typeof i.sourceCommit==='string'&&SHA.test(i.sourceCommit)&&digest(i.replayDigest)&&digest(i.sessionDigest)&&Number.isSafeInteger(i.expiresAt);}
function record(r,i,expected){
 if(!exact(r,['id','productId','sourceCommit','artifactSha256','artifactBytes','status'])||!id(r.id)||r.productId!==PRODUCT||r.sourceCommit!==i.sourceCommit||r.status!==STATUS||
 !artifact({artifactSha256:r.artifactSha256,artifactBytes:r.artifactBytes}))return null;
 if(typeof expected==='string'&&r.id!==expected)return null;
 if(object(expected)&&(r.artifactSha256!==expected.artifactSha256||r.artifactBytes!==expected.artifactBytes))return null;
 return r;
}
export function createPostgresForgeAdmissions({query,privateDeliveryOnly=false}={}){
 if(typeof query!=='function'||typeof privateDeliveryOnly!=='boolean')throw Error('invalid_forge_database');
 const tuple=i=>[i.replayDigest,i.sessionDigest,i.sourceCommit,i.expiresAt];
 const valid=privateDeliveryOnly?privateArtifact:artifact;
 const checkRecord=privateDeliveryOnly?privateRecord:record;
 async function run(sql,values,i,expected){
  try{const r=await query(sql,values);return Array.isArray(r?.rows)&&r.rows.length===1?checkRecord(r.rows[0]?.record,i,expected):null;}catch{return null;}
 }
 return Object.freeze({
  submit:async(i,v)=>session(i)&&valid(v)?(privateDeliveryOnly?run('SELECT store_forge_private.submit_private_delivery($1,$2,$3,$4,$5::jsonb) AS record',[...tuple(i),JSON.stringify(v)],i,v):run('SELECT store_forge_private.submit_admission($1,$2,$3,$4,$5,$6) AS record',[...tuple(i),v.artifactSha256,v.artifactBytes],i,v)):null,
  read:async(i,v)=>session(i)&&id(v)?run(privateDeliveryOnly?'SELECT store_forge_private.read_private_delivery($1,$2,$3,$4,$5) AS record':'SELECT store_forge_private.read_admission($1,$2,$3,$4,$5) AS record',[...tuple(i),v],i,v):null
 });
}
function reply(status,value){
 return new Response(JSON.stringify(value),{status,headers:{'content-type':'application/json; charset=utf-8','cache-control':'no-store','x-content-type-options':'nosniff'}});
}
const err=(status)=>reply(status,{error:({400:'invalid_request',401:'access_denied',403:'admission_denied',404:'not_found',413:'request_too_large',503:'service_unavailable'})[status]});
class BodyError extends Error{constructor(status){super('request_denied');this.status=status;}}
export async function readForgeJsonBody(req,max){
 if(!/^application\/json(?:;\s*charset=utf-8)?$/i.test(req.headers.get('content-type')||''))throw new BodyError(400);
 const length=req.headers.get('content-length');
 if(length!==null&&(!/^\d+$/.test(length)||Number(length)>max))throw new BodyError(413);
 if(!req.body)throw new BodyError(400);
 const chunks=[];let count=0;const reader=req.body.getReader();
 try{
  for(;;){const {done,value}=await reader.read();if(done)break;count+=value.byteLength;
   if(count>max){await reader.cancel();throw new BodyError(413);}chunks.push(Buffer.from(value));}
  const o=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(Buffer.concat(chunks,count)));
  if(!object(o))throw new BodyError(400);return o;
 }catch(e){if(e instanceof BodyError)throw e;throw new BodyError(400);}
 finally{reader.releaseLock();}
}
export function createForgeAdmissionHttp({authority,admissions,privateDeliveryOnly=false}={}){
 const valid=privateDeliveryOnly?privateArtifact:artifact;
 const checkRecord=privateDeliveryOnly?privateRecord:record;
 if(typeof privateDeliveryOnly!=='boolean'||typeof authority?.exchange!=='function'||typeof authority?.authorize!=='function'||typeof admissions?.submit!=='function'||typeof admissions?.read!=='function')throw Error('invalid_forge_http_configuration');
 return async function handle(req){
  try{
   const url=new URL(req.url);if(url.search||url.hash)return err(404);
   const path=url.pathname;
   if(path==='/v1/forge/token'&&req.method==='POST'){
    const v=await readForgeJsonBody(req,33792);
    if(!exact(v,['assertion'])||typeof v.assertion!=='string'||!v.assertion.length||v.assertion.length>32768)return err(400);
    let token;try{token=await authority.exchange(v.assertion);}catch{return err(401);}
    if(typeof token!=='string'||!token.length||token.length>8192)return err(503);
    return reply(200,{access_token:token,token_type:'Bearer'});
   }
   const submit=path==='/v1/forge/admissions'&&req.method==='POST';
   const read=path.startsWith('/v1/forge/admissions/')&&req.method==='GET'&&id(path.slice('/v1/forge/admissions/'.length));
   if(!submit&&!read)return err(404);
   const header=req.headers.get('authorization')||'';
   const match=/^Bearer ([A-Za-z0-9_.-]{1,8192})$/.exec(header);if(!match)return err(401);
   let identity;try{identity=await authority.authorize(match[1],submit?'admissions:submit':'admissions:read');}catch{return err(401);}
   if(!session(identity))return err(401);
   if(submit){
    const v=await readForgeJsonBody(req,2048);if(!valid(v))return err(400);
    const result=checkRecord(await admissions.submit(identity,v),identity,v);
    return result?reply(200,result):err(403);
   }
   const idValue=path.slice('/v1/forge/admissions/'.length);
   const result=checkRecord(await admissions.read(identity,idValue),identity,idValue);
   return result?reply(200,result):err(404);
  }catch(e){return err(e instanceof BodyError?e.status:503);}
 };
}
