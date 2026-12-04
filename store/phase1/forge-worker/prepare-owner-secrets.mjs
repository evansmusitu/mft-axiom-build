// Run ONLY on an operator-owned POSIX host with encrypted storage, outside any checkout.
// Creates an owner-only local bundle; does not contact Neon/Cloudflare or enable anything.
import {generateKeyPairSync,randomBytes} from 'node:crypto';
import {existsSync,mkdirSync,realpathSync,statSync,writeFileSync} from 'node:fs';
import {dirname,isAbsolute,resolve,join} from 'node:path';
import {pathToFileURL} from 'node:url';
const DB='musitu_forge_private_admission',LOGIN='store_forge_host_login';
const HOST='ep-rough-waterfall-b5ysd6at.c-7.us-east-2.aws.neon.tech';
const ORIGIN='https://forge-admission.mftintelligence.com';
function check(ok){if(!ok)throw Error('owner_custody_denied');}
export function prepareOwnerBundle(dest){
 check(process.platform!=='win32'&&typeof process.getuid==='function'&&typeof dest==='string'&&isAbsolute(dest)&&resolve(dest)===dest);
 const parent=dirname(dest);
 check(realpathSync(parent)===parent&&!existsSync(dest));
 const parentStat=statSync(parent);
 check(parentStat.isDirectory()&&parentStat.uid===process.getuid()&&(parentStat.mode&0o077)===0);
 for(let cursor=parent;;cursor=dirname(cursor)){check(!existsSync(join(cursor,'.git')));if(dirname(cursor)===cursor)break;}
 const password=randomBytes(48).toString('base64url');
 const keyId='forge-'+randomBytes(16).toString('hex');
 const pair=generateKeyPairSync('ed25519');
 const privateKey=pair.privateKey.export({type:'pkcs8',format:'pem'});
 const publicKey=pair.publicKey.export({type:'spki',format:'pem'});
 const bundle={
  FORGE_STAGE_DATABASE_URL:'postgresql://'+LOGIN+':'+encodeURIComponent(password)+'@'+HOST+'/'+DB+'?sslmode=verify-full',
  FORGE_STAGE_ACCESS_PRIVATE_KEY:privateKey,
  FORGE_STAGE_ACCESS_PUBLIC_KEYS:JSON.stringify({[keyId]:publicKey}),
  FORGE_STAGE_ACCESS_KEY_ID:keyId,
  FORGE_STAGE_WORKLOAD_AUDIENCE:'urn:musitu:store:forge:workload:v1',
  FORGE_STAGE_ACCESS_ISSUER:ORIGIN,
  FORGE_STAGE_ACCESS_AUDIENCE:'urn:musitu:store:forge:metadata:v1'
 };
 mkdirSync(dest,{mode:0o700});
 check(realpathSync(dest)===dest&&(statSync(dest).mode&0o077)===0);
 const path=join(dest,'worker-secrets.json');
 writeFileSync(path,JSON.stringify(bundle,null,2)+'\n',{mode:0o600,flag:'wx'});
 check((statSync(path).mode&0o077)===0);
 // Only public key and non-secret label; never print or return secret material.
 writeFileSync(join(dest,'public-key.json'),JSON.stringify({keyId,publicKey},null,2)+'\n',{mode:0o600,flag:'wx'});
 return Object.freeze({bundleCreated:true});
}
if(process.argv[1]&&pathToFileURL(resolve(process.argv[1])).href===import.meta.url){
 try{check(process.argv.length===3&&process.env.FORGE_OPERATOR_ENCRYPTED_STORAGE==='confirmed');prepareOwnerBundle(process.argv[2]);console.log('FORGE_OWNER_BUNDLE_CREATED_LOCALLY_NO_SECRETS_PRINTED');}
 catch{console.error('FORGE_OWNER_CUSTODY_DENIED');process.exitCode=1;}
}
