// Temporary zero-traffic qualification version. Never issue a token or accept a real admission.
import worker from './index.mjs';
import {createHash,createPrivateKey,createPublicKey,sign,verify,timingSafeEqual} from 'node:crypto';
const origin='https://forge-admission.mftintelligence.com',endpoint=origin+'/__forge-owner-qualification';
const reply=(status,obj)=>new Response(JSON.stringify(obj),{status,headers:{'content-type':'application/json','cache-control':'no-store','x-content-type-options':'nosniff'}});
const denied=()=>reply(503,{error:'ingress_denied'});
export default {async fetch(req,env){
 let authenticated=false,stage='request';
 try{
  if(env.FORGE_STAGE_ENABLED!=='false'||req.url!==endpoint||req.method!=='GET')return denied();
  const deadline=Number(env.FORGE_QUALIFICATION_EXPIRY), now=Math.floor(Date.now()/1000);
  if(!Number.isSafeInteger(deadline)||deadline<=now||deadline-now>600)return denied();
  const token=req.headers.get('authorization')||'';
  if(!/^Bearer [A-Za-z0-9_-]{43}$/.test(token)||!/^[a-f0-9]{64}$/.test(env.FORGE_QUALIFICATION_HASH||''))return denied();
  const digest=createHash('sha256').update(token.slice(7)).digest();
  if(!timingSafeEqual(digest,Buffer.from(env.FORGE_QUALIFICATION_HASH,'hex')))return denied();
  authenticated=true;stage='key_format';
  const id=env.FORGE_STAGE_ACCESS_KEY_ID,keys=JSON.parse(env.FORGE_STAGE_ACCESS_PUBLIC_KEYS);
  if(!/^[A-Za-z0-9_-]{3,200}$/.test(id)||!keys||typeof keys!=='object'||Array.isArray(keys)||!Object.hasOwn(keys,id)||Object.keys(keys).length>16)throw Error();
  const priv=createPrivateKey(env.FORGE_STAGE_ACCESS_PRIVATE_KEY),pub=createPublicKey(keys[id]);
  if(priv.asymmetricKeyType!=='ed25519'||pub.asymmetricKeyType!=='ed25519')throw Error();
  stage='key_signature';
  const m=Buffer.from('MUSITU FORGE hosted key pair qualification v1; not an access token');
  const sig=sign(null,m,priv);
  if(!verify(null,m,pub,sig)||verify(null,Buffer.from('tampered qualification message'),pub,sig))throw Error();
  stage='gateway_denials';
  // Only the following fixed, intentionally invalid fixtures can reach the real gateway.
  const ip=req.headers.get('cf-connecting-ip');
  if(!ip)throw Error();
  const e={...env,FORGE_STAGE_ENABLED:'true'};
  const bad=await worker.fetch(new Request(origin+'/v1/forge/token',{method:'POST',headers:{'content-type':'application/json','cf-connecting-ip':ip},body:'{"assertion":"invalid"}'}),e);
  const anon=await worker.fetch(new Request(origin+'/v1/forge/admissions',{method:'POST',headers:{'content-type':'application/json','cf-connecting-ip':ip},body:'{}'}),e);
  const noArtifact=await worker.fetch(new Request(origin+'/v1/forge/artifacts',{method:'POST',headers:{'content-type':'application/json','cf-connecting-ip':ip},body:'{}'}),e);
  const invalidToken=await worker.fetch(new Request(origin+'/v1/forge/admissions',{method:'POST',headers:{'content-type':'application/json','cf-connecting-ip':ip,'authorization':'Bearer invalid.invalid.invalid'},body:'{}'}),e);
  stage='rate_limit';
  let allowed=0,blocked=false;
  for(let i=0;i<31;i++){const r=await env.FORGE_RATE_LIMITER.limit({key:'forge-qualification-'+digest.toString('hex')});if(r.success===true)allowed++;else{blocked=true;break;}}
  return reply(200,{version:env.FORGE_QUALIFICATION_VERSION.id,ed25519:true,tamperDenied:true,invalidAssertionStatus:bad.status,anonymousStatus:anon.status,artifactStatus:noArtifact.status,invalidAccessStatus:invalidToken.status,rateAllowed:allowed,rateDenied:blocked});
 }catch{return authenticated?reply(422,{stage}):denied();}
}};
