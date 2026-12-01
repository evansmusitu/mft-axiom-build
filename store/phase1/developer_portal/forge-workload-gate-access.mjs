// Candidate only. Operator-provisioned signing keys and durable DB functions are mandatory.
// An Actions assertion is not an access token. Exchange consumes it before issuing a session.
import {createHash,createPrivateKey,createPublicKey,randomBytes,sign,verify} from 'node:crypto';
const PRODUCT='musitu-foundry-forge',REPO='1475546994',OWNER='285482095';
const SCOPE=Object.freeze(['admissions:submit','artifacts:upload','admissions:read','receipts:read','review:request']);
const SHA=/^[a-f0-9]{40}$/,DIGEST=/^[a-f0-9]{64}$/,KID=/^[A-Za-z0-9_-]{3,200}$/;
const deny=()=>Error('access_denied');
function check(ok){if(!ok)throw deny();}
function encode(o){return Buffer.from(JSON.stringify(o)).toString('base64url');}
function decode(s,max){
 check(typeof s==='string'&&s.length>0&&s.length<=max&&/^[A-Za-z0-9_-]+$/.test(s));
 const b=Buffer.from(s,'base64url');check(b.toString('base64url')===s);return b;
}
function object(s,max){
 const o=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(decode(s,max)));
 check(o&&typeof o==='object'&&!Array.isArray(o));return o;
}
function exact(o,keys){return Object.keys(o).length===keys.length&&keys.every(k=>Object.hasOwn(o,k));}
function label(x){return typeof x==='string'&&x.length>=10&&x.length<=256;}
function digest(issuer,jti){return createHash('sha256').update(issuer+'\0'+jti).digest('hex');}
export function createForgeAccessAuthority({issuer,audience,keyId,privateKey,publicKeys,verifyWorkload,issue,active,metadataOnly=false,now=Date.now}={}){
 const issuedScope=metadataOnly===true?Object.freeze(['admissions:submit','admissions:read']):SCOPE;
 let signing,keys=new Map();
 try{
  check(typeof metadataOnly==='boolean'&&label(issuer)&&label(audience)&&KID.test(keyId)&&typeof verifyWorkload==='function'&&typeof issue==='function'&&typeof active==='function'&&typeof now==='function');
  check(typeof privateKey==='string'&&privateKey.length<=8192&&publicKeys&&typeof publicKeys==='object'&&!Array.isArray(publicKeys));
  signing=createPrivateKey(privateKey);check(signing.asymmetricKeyType==='ed25519');
  for(const [id,pem] of Object.entries(publicKeys)){
   check(KID.test(id)&&typeof pem==='string'&&pem.length<=8192);
   const k=createPublicKey(pem);check(k.asymmetricKeyType==='ed25519');keys.set(id,k);
  }
  check(keys.size<=16&&keys.has(keyId)&&createPublicKey(signing).export({type:'spki',format:'der'}).equals(keys.get(keyId).export({type:'spki',format:'der'})));
 }catch{throw deny();}
 const clock=()=>{const t=Math.floor(now()/1000);check(Number.isSafeInteger(t));return t;};
 function tuple(c){return Object.freeze({replayDigest:c.claim,sessionDigest:digest(issuer,c.jti),sourceCommit:c.commit,expiresAt:c.exp});}
 return Object.freeze({
  async exchange(assertion){
   try{
    const r=await verifyWorkload(assertion),t=clock();
    check(r&&r.productId===PRODUCT&&r.repositoryId===REPO&&r.ownerId===OWNER&&SHA.test(r.sourceCommit)&&DIGEST.test(r.replayDigest));
    check(Array.isArray(r.permissions)&&r.permissions.length===SCOPE.length&&SCOPE.every((p,i)=>r.permissions[i]===p));
    check(Number.isSafeInteger(r.expiresAt)&&r.expiresAt>t&&r.expiresAt<=t+300);
    const c={iss:issuer,aud:audience,sub:PRODUCT,repo:REPO,owner:OWNER,commit:r.sourceCommit,claim:r.replayDigest,
     jti:randomBytes(32).toString('base64url'),iat:t,exp:Math.min(t+120,r.expiresAt),scope:issuedScope};
    const data=encode({alg:'EdDSA',typ:'at+jwt',kid:keyId})+'.'+encode(c);
    const token=data+'.'+sign(null,Buffer.from(data),signing).toString('base64url');
    check(await issue(tuple(c))===true&&clock()<c.exp);
    return token;
   }catch{throw deny();}
  },
  async authorize(token,permission){
   try{
    check(issuedScope.includes(permission)&&typeof token==='string'&&token.length<=8192);
    const p=token.split('.');check(p.length===3);
    const h=object(p[0],1024);
    check(exact(h,['alg','typ','kid'])&&h.alg==='EdDSA'&&h.typ==='at+jwt'&&typeof h.kid==='string'&&keys.has(h.kid));
    const sig=decode(p[2],128);check(sig.length===64&&verify(null,Buffer.from(p[0]+'.'+p[1]),keys.get(h.kid),sig));
    const c=object(p[1],6144),t=clock();
    check(exact(c,['iss','aud','sub','repo','owner','commit','claim','jti','iat','exp','scope']));
    check(c.iss===issuer&&c.aud===audience&&c.sub===PRODUCT&&c.repo===REPO&&c.owner===OWNER);
    check(typeof c.commit==='string'&&SHA.test(c.commit)&&typeof c.claim==='string'&&DIGEST.test(c.claim));
    check(typeof c.jti==='string'&&decode(c.jti,64).length===32);
    check(Number.isSafeInteger(c.iat)&&Number.isSafeInteger(c.exp)&&c.iat<=t&&c.exp>t&&c.exp>c.iat&&c.exp-c.iat<=120);
    check(Array.isArray(c.scope)&&c.scope.length===issuedScope.length&&issuedScope.every((v,i)=>c.scope[i]===v));
    const session=tuple(c);check(await active(session)===true&&clock()<c.exp);
    return Object.freeze({productId:PRODUCT,repositoryId:REPO,ownerId:OWNER,...session,permissions:issuedScope});
   }catch{throw deny();}
  }
 });
}
