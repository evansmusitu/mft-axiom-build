// Machine request journal only; no approval, scanner, publication, or reviewer authority.
import {readForgeJsonBody} from './forge-workload-gate-admission.mjs';
const PRODUCT='musitu-foundry-forge',STATUS='requested_unreviewed';
const ID=/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const SHA=/^[a-f0-9]{40}$/,DIGEST=/^[a-f0-9]{64}$/;
const valid=(v,re)=>typeof v==='string'&&re.test(v);
const exact=(o,keys)=>o&&typeof o==='object'&&!Array.isArray(o)&&Object.keys(o).length===keys.length&&keys.every(k=>Object.hasOwn(o,k));
const session=i=>i&&i.productId===PRODUCT&&valid(i.sourceCommit,SHA)&&valid(i.replayDigest,DIGEST)&&valid(i.sessionDigest,DIGEST)&&Number.isSafeInteger(i.expiresAt);
function record(r,i,admissionId,artifactId){
 return session(i)&&exact(r,['id','admissionId','artifactReceiptId','productId','sourceCommit','artifactSha256','artifactBytes','status'])&&
 valid(r.id,ID)&&r.admissionId===admissionId&&valid(r.artifactReceiptId,ID)&&(artifactId===undefined||r.artifactReceiptId===artifactId)&&
 r.productId===PRODUCT&&r.sourceCommit===i.sourceCommit&&valid(r.artifactSha256,DIGEST)&&
 Number.isSafeInteger(r.artifactBytes)&&r.artifactBytes>0&&r.artifactBytes<=1073741824&&r.status===STATUS?r:null;
}
export function createPostgresForgeReviewRequests({query}={}){
 if(typeof query!=='function')throw Error('invalid_forge_database');
 const tuple=i=>[i.replayDigest,i.sessionDigest,i.sourceCommit,i.expiresAt];
 async function run(sql,values,i,aid,rid){
  try{const q=await query(sql,values);return Array.isArray(q?.rows)&&q.rows.length===1?record(q.rows[0]?.record,i,aid,rid):null;}catch{return null;}
 }
 return Object.freeze({
  request:async(i,aid,rid)=>session(i)&&valid(aid,ID)&&valid(rid,ID)?run('SELECT store_forge_private.request_review($1,$2,$3,$4,$5,$6) AS record',[...tuple(i),aid,rid],i,aid,rid):null,
  read:async(i,aid)=>session(i)&&valid(aid,ID)?run('SELECT store_forge_private.read_review_request($1,$2,$3,$4,$5) AS record',[...tuple(i),aid],i,aid):null
 });
}
export function createForgeReviewRequestHttp({base,authority,repository}={}){
 if(typeof base!=='function'||typeof authority?.authorize!=='function'||typeof repository?.request!=='function'||typeof repository?.read!=='function')throw Error('invalid_forge_review_configuration');
 const reply=(status,value)=>new Response(JSON.stringify(value),{status,headers:{'content-type':'application/json; charset=utf-8','cache-control':'no-store','x-content-type-options':'nosniff'}});
 const fail=status=>reply(status,{error:'review_request_denied'});
 return async req=>{
  try{
   const u=new URL(req.url),match=/^\/v1\/forge\/admissions\/([a-f0-9-]+)\/review-request$/.exec(u.pathname);
   if(!match||!valid(match[1],ID))return base(req);
   const post=req.method==='POST',read=req.method==='GET';
   if(u.search||u.hash||(!post&&!read))return fail(404);
   const bearer=/^Bearer ([A-Za-z0-9_.-]{1,8192})$/.exec(req.headers.get('authorization')||'');if(!bearer)return fail(401);
   let i;try{i=await authority.authorize(bearer[1],post?'review:request':'receipts:read');}catch{return fail(401);}
   if(!session(i))return fail(401);
   const aid=match[1];
   if(read){
    const r=record(await repository.read(i,aid),i,aid);
    return r?reply(200,r):fail(404);
   }
   const input=await readForgeJsonBody(req,1024);
   if(!exact(input,['artifactReceiptId'])||!valid(input.artifactReceiptId,ID))return fail(400);
   const r=record(await repository.request(i,aid,input.artifactReceiptId),i,aid,input.artifactReceiptId);
   return r?reply(200,r):fail(403);
  }catch(e){return fail([400,413].includes(e?.status)?e.status:503);}
 };
}
