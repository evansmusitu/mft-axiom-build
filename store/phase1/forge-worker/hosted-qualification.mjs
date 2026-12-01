// Isolated expiring diagnostic: boolean results only. No database calls, token issuance or admission.
import {createHash,createPrivateKey,createPublicKey,sign,verify,timingSafeEqual} from 'node:crypto';
const endpoint='https://forge-admission.mftintelligence.com/__forge-owner-qualification';
const reply=(status,obj)=>new Response(JSON.stringify(obj),{status,headers:{'content-type':'application/json','cache-control':'no-store','x-content-type-options':'nosniff'}});
const denied=()=>reply(503,{error:'ingress_denied'});
export default {async fetch(req,env){
 try{
  if(env.FORGE_STAGE_ENABLED!=='false'||req.url!==endpoint||req.method!=='GET')return denied();
  const deadline=Number(env.FORGE_QUALIFICATION_EXPIRY),now=Math.floor(Date.now()/1000);
  if(!Number.isSafeInteger(deadline)||deadline<=now||deadline-now>600)return denied();
  const auth=req.headers.get('authorization')||'';
  if(!/^Bearer [A-Za-z0-9_-]{43}$/.test(auth)||!/^[a-f0-9]{64}$/.test(env.FORGE_QUALIFICATION_HASH||''))return denied();
  const digest=createHash('sha256').update(auth.slice(7)).digest();
  if(!timingSafeEqual(digest,Buffer.from(env.FORGE_QUALIFICATION_HASH,'hex')))return denied();
  const id=env.FORGE_STAGE_ACCESS_KEY_ID, keyIdValid=typeof id==='string'&&/^[A-Za-z0-9_-]{3,200}$/.test(id);
  let keys,publicJsonValid=false,publicKeyForId=false,publicPemValid=false,privatePemValid=false,signatureVerified=false,tamperDenied=false,priv,pub;
  try{keys=JSON.parse(env.FORGE_STAGE_ACCESS_PUBLIC_KEYS);publicJsonValid=!!keys&&typeof keys==='object'&&!Array.isArray(keys)&&Object.keys(keys).length>=1&&Object.keys(keys).length<=16;}catch{}
  if(keyIdValid&&publicJsonValid)publicKeyForId=Object.hasOwn(keys,id);
  if(publicKeyForId)try{pub=createPublicKey(keys[id]);publicPemValid=pub.asymmetricKeyType==='ed25519';}catch{}
  try{priv=createPrivateKey(env.FORGE_STAGE_ACCESS_PRIVATE_KEY);privatePemValid=priv.asymmetricKeyType==='ed25519';}catch{}
  if(privatePemValid&&publicPemValid)try{const m=Buffer.from('MUSITU FORGE hosted key pair qualification v1; not an access token');const sig=sign(null,m,priv);signatureVerified=verify(null,m,pub,sig);tamperDenied=!verify(null,Buffer.from('tampered qualification message'),pub,sig);}catch{}
  let rateAllowed=0,rateDenied=false,rateBindingUsable=false;
  try{for(let i=0;i<45;i++){const r=await env.FORGE_RATE_LIMITER.limit({key:'forge-qualification-'+digest.toString('hex')});rateBindingUsable=true;if(r.success===true)rateAllowed++;else{rateDenied=true;break;} if(i===29)await new Promise(resolve=>setTimeout(resolve,1200)); else if(i>29)await new Promise(resolve=>setTimeout(resolve,100));}}catch{}
  return reply(200,{version:env.FORGE_QUALIFICATION_VERSION.id,keyIdValid,publicJsonValid,publicKeyForId,publicPemValid,privatePemValid,signatureVerified,tamperDenied,rateAllowed,rateDenied,rateBindingUsable});
 }catch{return denied();}
}};
