// Cloudflare metadata-only candidate. No deployment, credentials or default enablement.
import {createForgeMetadataHandler} from '../developer_portal/forge-workload-gate-metadata-handler.mjs';
import {createPrivateKey,createPublicKey} from 'node:crypto';
const ORIGIN='https://forge-admission.mftintelligence.com';
const DB='musitu_forge_private_admission',LOGIN='store_forge_host_login';
const HOST='ep-rough-waterfall-b5ysd6at.c-7.us-east-2.aws.neon.tech';
const ENV_ID='EN_kwDOV_MPcs8AAAAGwa78ow';
const SUBJECT='repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store';
const READ=/^\/v1\/forge\/admissions\/[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const KID=/^[A-Za-z0-9_-]{3,200}$/;
const deny=()=>Error('worker_configuration_denied');
function check(v){if(!v)throw deny();}
function label(s){return typeof s==='string'&&s.length>=10&&s.length<=256&&/^[\x21-\x7e]+$/.test(s);}
function config(env){
 check(env?.FORGE_STAGE_MODE==='private-metadata-stage'&&env.FORGE_STAGE_ENABLED==='true'&&
  env.FORGE_STAGE_ARTIFACT_ENABLED==='false'&&env.FORGE_STAGE_REVIEW_ENABLED==='false'&&env.FORGE_STAGE_ORIGIN===ORIGIN&&
  env.FORGE_STAGE_ENVIRONMENT_NODE_ID===ENV_ID);
 const raw=env.FORGE_STAGE_DATABASE_URL;check(typeof raw==='string'&&raw.length<=8192);
 const u=new URL(raw);
 check(['postgresql:','postgres:'].includes(u.protocol)&&u.hostname===HOST&&!u.port&&decodeURIComponent(u.username)===LOGIN&&
  u.password.length>0&&u.pathname==='/'+DB&&!u.hash&&[...u.searchParams].length===1&&u.searchParams.get('sslmode')==='verify-full');
 const audience=env.FORGE_STAGE_WORKLOAD_AUDIENCE,issuer=env.FORGE_STAGE_ACCESS_ISSUER,accessAudience=env.FORGE_STAGE_ACCESS_AUDIENCE,keyId=env.FORGE_STAGE_ACCESS_KEY_ID;
 check([audience,issuer,accessAudience].every(label)&&new Set([audience,issuer,accessAudience]).size===3&&typeof keyId==='string'&&KID.test(keyId));
 const privateKey=env.FORGE_STAGE_ACCESS_PRIVATE_KEY,publicJson=env.FORGE_STAGE_ACCESS_PUBLIC_KEYS;
 check(typeof privateKey==='string'&&privateKey.length<=8192&&typeof publicJson==='string'&&publicJson.length<=131072);
 const publicKeys=JSON.parse(publicJson);
 check(publicKeys&&typeof publicKeys==='object'&&!Array.isArray(publicKeys)&&Object.hasOwn(publicKeys,keyId)&&Object.keys(publicKeys).length<=16);
 const signing=createPrivateKey(privateKey);check(signing.asymmetricKeyType==='ed25519');
 for(const [id,pem] of Object.entries(publicKeys)){
  check(KID.test(id)&&typeof pem==='string'&&pem.length<=8192);
  const k=createPublicKey(pem);check(k.asymmetricKeyType==='ed25519');
  if(id===keyId)check(k.export({type:'spki',format:'der'}).equals(createPublicKey(signing).export({type:'spki',format:'der'})));
 }
 return {raw,enabled:true,privateDeliveryOnly:true,databaseName:DB,databaseLogin:LOGIN,workload:{audience,environmentNodeId:ENV_ID,subject:SUBJECT},
  access:{issuer,audience:accessAudience,keyId,privateKey,publicKeys}};
}
const headers={'content-type':'application/json; charset=utf-8','cache-control':'no-store','x-content-type-options':'nosniff','referrer-policy':'no-referrer','x-robots-tag':'noindex, nofollow, noarchive'};
const reply=(status)=>new Response(JSON.stringify({error:'ingress_denied'}),{status,headers});
async function bounded(req,max){
 const reader=req.body?.getReader();if(!reader)throw Error('body_required');
 let count=0;const chunks=[];
 try{
  for(;;){const {done,value}=await reader.read();if(done)break;count+=value.byteLength;
   if(count>max){void reader.cancel().catch(()=>{});return null;}chunks.push(value);}
  const bytes=new Uint8Array(count);let offset=0;for(const c of chunks){bytes.set(c,offset);offset+=c.byteLength;}return bytes;
 }finally{reader.releaseLock();}
}
export function createWorker({connect,createHandler=createForgeMetadataHandler}={}){
 check(typeof connect==='function'&&typeof createHandler==='function');
 return {async fetch(req,env){
  try{
   if(env?.FORGE_STAGE_ENABLED!=='true')return reply(503);
   const u=new URL(req.url);
   if(u.origin!==ORIGIN||u.search||u.hash||req.url!==ORIGIN+u.pathname)return reply(404);
   const token=req.method==='POST'&&u.pathname==='/v1/forge/token',submit=req.method==='POST'&&u.pathname==='/v1/forge/admissions',read=req.method==='GET'&&READ.test(u.pathname);
   if(!token&&!submit&&!read)return reply(404);
   if((submit||read)&&!/^Bearer [A-Za-z0-9_.-]{1,8192}$/.test(req.headers.get('authorization')||''))return reply(401);
   const max=token?33792:1024,len=req.headers.get('content-length'),enc=req.headers.get('content-encoding');
   if(len!==null&&(!/^\d+$/.test(len)||Number(len)>max))return reply(413);
   if(req.headers.has('transfer-encoding')||req.headers.has('expect')||(enc!==null&&enc!=='identity'))return reply(400);
   if(read&&(req.body!==null||(len!==null&&Number(len)!==0)))return reply(400);
   if(!read&&!/^application\/json(?:;\s*charset=utf-8)?$/i.test(req.headers.get('content-type')||''))return reply(415);
   // Provider-side per-location limiter mandatory; database enrollment quotas remain authoritative.
   if(typeof env.FORGE_RATE_LIMITER?.limit!=='function')return reply(503);
   const ip=req.headers.get('cf-connecting-ip');
   if(typeof ip!=='string'||ip.length<2||ip.length>64||!/^[0-9a-f:.]+$/i.test(ip))return reply(503);
   const limited=await env.FORGE_RATE_LIMITER.limit({key:ip});
   if(limited?.success!==true)return reply(429);
   const cfg=config(env);
   const bytes=read?undefined:await bounded(req,max);if(bytes===null)return reply(413);
   if(!read&&len!==null&&Number(len)!==bytes.length)return reply(400);
   const h=new Headers();for(const k of ['authorization','content-type','content-length'])if(req.headers.has(k))h.set(k,req.headers.get(k));
   const sanitized=new Request(ORIGIN+u.pathname,{method:req.method,headers:h,body:bytes,signal:req.signal});
   const query=connect(cfg.raw);
   const handler=await createHandler({...cfg,query});
   const result=await handler(sanitized);
   if(!(result instanceof Response)||!/^application\/json(?:\s*;.*)?$/i.test(result.headers.get('content-type')||''))return reply(503);
   const out=await bounded(result,65536);if(out===null)return reply(503);
   return new Response(out,{status:result.status,headers});
  }catch{return reply(503);}
 }};
}
