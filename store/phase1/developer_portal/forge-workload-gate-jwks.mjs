// Trust only the documented GitHub.com issuer's fixed TLS JWKS endpoint.
// Public-key cache is bounded and cannot fall back to expired or removed keys.
import {createPublicKey} from 'node:crypto';
import {createForgeWorkloadGate} from './forge-workload-gate.mjs';
const JWKS='https://token.actions.githubusercontent.com/.well-known/jwks';
const KID=/^[A-Za-z0-9_-]{3,200}$/;
const MAX_BODY=131072,TTL=60000,REFRESH_MIN=10000;
const deny=()=>Error('workload_denied');
function check(v){if(!v)throw deny();}
function object(o){return o!==null&&typeof o==='object'&&!Array.isArray(o);}
function decode(s,max){
 check(typeof s==='string'&&s.length>0&&s.length<=max&&/^[A-Za-z0-9_-]+$/.test(s));
 const b=Buffer.from(s,'base64url');check(b.toString('base64url')===s);return b;
}
function kidOf(assertion){
 check(typeof assertion==='string'&&assertion.length<=32768);
 const p=assertion.split('.');check(p.length===3);
 const h=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(decode(p[0],2048)));
 check(object(h)&&h.alg==='RS256'&&h.typ==='JWT'&&typeof h.kid==='string'&&KID.test(h.kid));
 check(Object.keys(h).every(k=>['alg','typ','kid','x5t','x5t#S256'].includes(k)));
 return h.kid;
}
async function readKeys(response){
 check(response?.ok===true&&response.status===200&&response.redirected===false&&response.url===JWKS);
 check(/^application\/(?:json|jwk-set\+json)(?:\s*;.*)?$/i.test(response.headers.get('content-type')||''));
 const len=response.headers.get('content-length');check(len===null||(/^\d+$/.test(len)&&Number(len)<=MAX_BODY));
 check(response.body);const reader=response.body.getReader();let size=0;const chunks=[];
 try{
  for(;;){const {done,value}=await reader.read();if(done)break;size+=value.byteLength;
   if(size>MAX_BODY){await reader.cancel();throw deny();}chunks.push(Buffer.from(value));}
 }finally{reader.releaseLock();}
 const doc=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(Buffer.concat(chunks,size)));
 check(object(doc)&&Array.isArray(doc.keys)&&doc.keys.length>0&&doc.keys.length<=32);
 const keys=Object.create(null);
 for(const k of doc.keys){
  check(object(k)&&k.kty==='RSA'&&k.alg==='RS256'&&k.use==='sig'&&typeof k.kid==='string'&&KID.test(k.kid)&&!Object.hasOwn(keys,k.kid));
  check(!['d','p','q','dp','dq','qi','oth'].some(v=>Object.hasOwn(k,v)));
  const n=decode(k.n,1024),e=decode(k.e,16);check(n.length>=256&&n.length<=512&&e.length===3);
  const key=createPublicKey({key:{kty:'RSA',n:k.n,e:k.e},format:'jwk'});
  check(key.asymmetricKeyType==='rsa'&&key.asymmetricKeyDetails?.modulusLength>=2048&&key.asymmetricKeyDetails.modulusLength<=4096&&key.asymmetricKeyDetails.publicExponent===65537n);
  keys[k.kid]=key.export({type:'spki',format:'pem'});
 }
 return Object.freeze(keys);
}
export function createGitHubForgeKeySource({fetchImpl=globalThis.fetch,now=Date.now}={}){
 check(typeof fetchImpl==='function'&&typeof now==='function');
 let cache=null,fetchedAt=-Infinity,lastAttempt=-Infinity,inflight=null;
 const clock=()=>{const t=now();check(Number.isSafeInteger(t)&&t>=0);return t;};
 async function refresh(){
  const started=clock();check(started>=lastAttempt&&started-lastAttempt>=REFRESH_MIN);lastAttempt=started;
  const response=await fetchImpl(JWKS,{method:'GET',redirect:'error',credentials:'omit',headers:{accept:'application/json'},signal:AbortSignal.timeout(5000)});
  const next=await readKeys(response),finished=clock();check(finished>=started);
  cache=next;fetchedAt=finished;
 }
 return async function load(assertion){
  try{
   const kid=kidOf(assertion),t=clock();
   check(t>=lastAttempt&&t>=fetchedAt);
   if(inflight)await inflight;
   else if(!(cache&&t-fetchedAt<TTL&&Object.hasOwn(cache,kid))){
    check(t-lastAttempt>=REFRESH_MIN);
    inflight=refresh().finally(()=>{inflight=null;});await inflight;
   }
   const end=clock();check(cache&&end>=fetchedAt&&end-fetchedAt<TTL&&Object.hasOwn(cache,kid));
   return cache;
  }catch{throw deny();}
 };
}
export function createGitHubForgeWorkloadGate({audience,subject,environmentNodeId,claim,now=Date.now,fetchImpl=globalThis.fetch,ownerControlled=false}={}){
 check(typeof ownerControlled==='boolean'&&typeof claim==='function');
 const load=createGitHubForgeKeySource({now,fetchImpl});
 let currentKeys=null,gate=null;
 return async assertion=>{
  try{
   const keys=await load(assertion);
   if(keys!==currentKeys){gate=createForgeWorkloadGate({audience,subject,environmentNodeId,claim,now,ownerControlled,publicKeys:keys});currentKeys=keys;}
   return await gate(assertion);
  }catch{throw deny();}
 };
}
