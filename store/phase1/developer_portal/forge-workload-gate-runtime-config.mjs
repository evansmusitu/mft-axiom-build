// Operator-supplied private stage configuration. No defaults, secrets, deployment, or production enablement.
import {createPrivateKey,createPublicKey} from 'node:crypto';
import {open,realpath} from 'node:fs/promises';
import {constants as F} from 'node:fs';
import {isAbsolute,resolve} from 'node:path';
const deny=()=>Error('metadata_stage_configuration_denied');
const check=v=>{if(!v)throw deny();};
const ORIGIN=/^https:\/\/[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.mftintelligence\.com$/;
const HOST=/^ep-[a-z0-9-]+(?:\.[a-z0-9-]+)+\.neon\.tech$/;
const KID=/^[A-Za-z0-9_-]{3,200}$/;
function label(s){return typeof s==='string'&&s.length>=10&&s.length<=256&&/^[\x21-\x7e]+$/.test(s);}
async function readTrusted(path,max,secret){
 check(typeof path==='string'&&isAbsolute(path)&&resolve(path)===path&&!path.includes('\0')&&await realpath(path)===path);
 const h=await open(path,F.O_RDONLY|F.O_NOFOLLOW|F.O_NONBLOCK);
 try{
  const st=await h.stat();
  check(st.isFile()&&st.nlink===1&&st.size>0&&st.size<=max&&
    (typeof process.getuid!=='function'||st.uid===process.getuid())&&
    (secret?(st.mode&0o077)===0:(st.mode&0o022)===0));
  const bytes=await h.readFile();check(bytes.length===st.size&&bytes.length<=max);
  return new TextDecoder('utf-8',{fatal:true}).decode(bytes);
 }finally{await h.close();}
}
export async function loadForgeMetadataStageConfig(env=process.env){
 try{
  check(env.FORGE_STAGE_MODE==='private-metadata-stage'&&env.FORGE_STAGE_ENABLED==='true'&&
    env.FORGE_STAGE_ARTIFACT_ENABLED==='false'&&env.FORGE_STAGE_REVIEW_ENABLED==='false');
  const origin=env.FORGE_STAGE_ORIGIN;
  check(typeof origin==='string'&&ORIGIN.test(origin)&&new URL(origin).origin===origin);
  const portText=env.FORGE_STAGE_PORT;
  check(typeof portText==='string'&&/^[1-9][0-9]{3,4}$/.test(portText));
  const port=Number(portText);check(port>=1024&&port<=65535);
  const databaseName=env.FORGE_STAGE_DATABASE_NAME,databaseLogin=env.FORGE_STAGE_DATABASE_LOGIN,host=env.FORGE_STAGE_DATABASE_HOST;
  check(typeof databaseName==='string'&&/^[a-z0-9_]{1,63}$/.test(databaseName)&&typeof databaseLogin==='string'&&/^store_forge_[a-z0-9_]{1,40}$/.test(databaseLogin));
  check(typeof host==='string'&&HOST.test(host));
  const raw=env.FORGE_STAGE_DATABASE_URL;check(typeof raw==='string'&&raw.length<=8192);
  const db=new URL(raw);
  check(['postgresql:','postgres:'].includes(db.protocol)&&db.hostname===host&&(!db.port||db.port==='5432')&&
    decodeURIComponent(db.username)===databaseLogin&&db.password.length>0&&db.pathname==='/'+databaseName&&!db.hash&&
    [...db.searchParams].length===1&&db.searchParams.get('sslmode')==='verify-full');
  const environmentNodeId=env.FORGE_STAGE_ENVIRONMENT_NODE_ID;
  check(typeof environmentNodeId==='string'&&/^[A-Za-z0-9_+/=-]{8,200}$/.test(environmentNodeId));
  const audience=env.FORGE_STAGE_WORKLOAD_AUDIENCE,issuer=env.FORGE_STAGE_ACCESS_ISSUER,accessAudience=env.FORGE_STAGE_ACCESS_AUDIENCE,keyId=env.FORGE_STAGE_ACCESS_KEY_ID;
  check([audience,issuer,accessAudience].every(label)&&new Set([audience,issuer,accessAudience]).size===3&&typeof keyId==='string'&&KID.test(keyId));
  const privateKey=await readTrusted(env.FORGE_STAGE_ACCESS_PRIVATE_KEY_FILE,8192,true);
  const publicKeys=JSON.parse(await readTrusted(env.FORGE_STAGE_ACCESS_PUBLIC_KEYS_FILE,131072,false));
  check(publicKeys&&typeof publicKeys==='object'&&!Array.isArray(publicKeys)&&Object.hasOwn(publicKeys,keyId)&&Object.keys(publicKeys).length<=16);
  const signing=createPrivateKey(privateKey);check(signing.asymmetricKeyType==='ed25519');
  for(const [id,pem] of Object.entries(publicKeys)){
   check(KID.test(id)&&typeof pem==='string'&&pem.length<=8192);
   const key=createPublicKey(pem);check(key.asymmetricKeyType==='ed25519');
   if(id===keyId)check(key.export({type:'spki',format:'der'}).equals(createPublicKey(signing).export({type:'spki',format:'der'})));
  }
  return Object.freeze({port,pool:Object.freeze({connectionString:raw,ssl:{rejectUnauthorized:true},max:4,
    connectionTimeoutMillis:5000,statement_timeout:5000,query_timeout:6000,idleTimeoutMillis:10000,application_name:'store_forge_metadata_stage'}),
   runtime:Object.freeze({enabled:true,privateDeliveryOnly:true,origin,databaseName,databaseLogin,
    workload:Object.freeze({audience,environmentNodeId,subject:'repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store'}),
    access:Object.freeze({issuer,audience:accessAudience,keyId,privateKey,publicKeys:Object.freeze(publicKeys)}),maxConcurrent:8,requestDeadlineMs:10000})});
 }catch{throw deny();}
}
