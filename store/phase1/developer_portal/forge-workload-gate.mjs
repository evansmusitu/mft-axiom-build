/**
 * Private Store workload assertion verifier, separate from human MFA.
 * NOT a token issuer or deployed endpoint. Only trusted operator configuration
 * supplies issuer-pinned keys, exact audience/subject and durable atomic claim.
 * A claim must atomically verify current enrollment and consume replayDigest.
 * Never use the test ledger or test keys outside disposable qualification.
 */
import {createHash,createPublicKey,verify} from 'node:crypto';
const ISSUER='https://token.actions.githubusercontent.com';
const REPO='evansmusitu/musitu_forge';
const REPO_ID='1475546994';
const OWNER_ID='285482095';
const REF='refs/heads/main';
const WORKFLOW=REPO+'/.github/workflows/forge-store-admission.yml@'+REF;
const SUBJECTS=new Set(['repo:'+REPO+':environment:forge-store',
 'repo:evansmusitu@'+OWNER_ID+'/musitu_forge@'+REPO_ID+':environment:forge-store']);
const PERMISSIONS=Object.freeze(['admissions:submit','artifacts:upload','admissions:read','receipts:read','review:request']);
const SHA=/^[a-f0-9]{40}$/;
const deny=()=>Error('workload_denied');
function check(ok){if(!ok)throw deny();}
function decode(part,max){
 check(typeof part==='string'&&part.length>0&&part.length<=max&&/^[A-Za-z0-9_-]+$/.test(part));
 const bytes=Buffer.from(part,'base64url');
 check(bytes.toString('base64url')===part);
 return bytes;
}
function object(bytes){
 const value=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes));
 check(value!==null&&typeof value==='object'&&!Array.isArray(value));
 return value;
}
export function createForgeWorkloadGate({audience,subject,environmentNodeId,publicKeys,claim,now=Date.now,ownerControlled=false}={}){
 check(typeof audience==='string'&&audience.length>=10&&audience.length<=256&&SUBJECTS.has(subject)&&typeof environmentNodeId==='string'&&/^[A-Za-z0-9_+/=-]{8,200}$/.test(environmentNodeId));
 check(typeof ownerControlled==='boolean'&&typeof claim==='function'&&typeof now==='function'&&publicKeys&&typeof publicKeys==='object'&&!Array.isArray(publicKeys));
 const keys=new Map();
 for(const [kid,pem] of Object.entries(publicKeys)){
  check(/^[A-Za-z0-9_-]{3,200}$/.test(kid)&&typeof pem==='string'&&pem.length<=8192);
  let key;try{key=createPublicKey(pem);}catch{throw deny();}
  check(key.asymmetricKeyType==='rsa'&&key.asymmetricKeyDetails?.modulusLength>=2048);
  keys.set(kid,key);
 }
 check(keys.size>0&&keys.size<=32);
 return async function verifyAndConsume(assertion){
  try{
   check(typeof assertion==='string'&&assertion.length<=32768);
   const parts=assertion.split('.');check(parts.length===3);
   const header=object(decode(parts[0],2048));
   check(header.alg==='RS256'&&header.typ==='JWT'&&typeof header.kid==='string'&&keys.has(header.kid));
   check(Object.keys(header).every(k=>['alg','typ','kid','x5t','x5t#S256'].includes(k)));
   const key=keys.get(header.kid),signature=decode(parts[2],2048);
   check(signature.length===Math.ceil(key.asymmetricKeyDetails.modulusLength/8));
   check(verify('RSA-SHA256',Buffer.from(parts[0]+'.'+parts[1]),key,signature));
   const c=object(decode(parts[1],24576)),time=Math.floor(now()/1000);
   check(Number.isSafeInteger(time)&&c.iss===ISSUER&&c.aud===audience&&c.sub===subject);
   check(c.repository===REPO&&c.repository_id===REPO_ID&&c.repository_owner_id===OWNER_ID);
   if(ownerControlled)check(c.actor==='evansmusitu'&&c.actor_id===OWNER_ID);
   check(c.environment==='forge-store'&&c.environment_node_id===environmentNodeId&&c.ref===REF&&c.ref_type==='branch'&&c.ref_protected==='true'&&c.event_name==='workflow_dispatch');
   check(c.workflow_ref===WORKFLOW&&(!Object.hasOwn(c,'job_workflow_ref')||c.job_workflow_ref===WORKFLOW));
   check(typeof c.sha==='string'&&SHA.test(c.sha)&&(!Object.hasOwn(c,'workflow_sha')||c.workflow_sha===c.sha));
   check(typeof c.jti==='string'&&/^[A-Za-z0-9_-]{12,200}$/.test(c.jti));
   check([c.iat,c.nbf,c.exp].every(Number.isSafeInteger)&&c.iat<=time&&c.nbf<=time&&c.exp>time&&
      c.exp>c.iat&&c.exp>c.nbf&&c.exp-c.iat<=300&&time-c.iat<=300);
   const replayDigest=createHash('sha256').update(ISSUER+'\0'+c.jti).digest('hex');
   const receipt=Object.freeze({productId:'musitu-foundry-forge',repositoryId:REPO_ID,
     ownerId:OWNER_ID,sourceCommit:c.sha,issuer:ISSUER,audience,subject,environmentNodeId,
     expiresAt:c.exp,replayDigest,permissions:PERMISSIONS});
   check(await claim(receipt)===true);
   check(Math.floor(now()/1000)<receipt.expiresAt);
   return receipt;
  }catch{throw deny();}
 };
}
