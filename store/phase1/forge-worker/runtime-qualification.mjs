import {createRequire} from 'node:module';
import {resolve,dirname} from 'node:path';
import {generateKeyPairSync,sign} from 'node:crypto';
import assert from 'node:assert/strict';
const [harness,productionBundle,fixtureBundle]=process.argv.slice(2);
const require=createRequire(resolve(harness,'package.json'));
const {Miniflare}=require('miniflare');
const origin='https://forge-admission.mftintelligence.com',url=origin+'/v1/forge/token';
const rsa=generateKeyPairSync('rsa',{modulusLength:2048}),ed=generateKeyPairSync('ed25519');
const now=Math.floor(Date.now()/1000),aud='urn:fixture:workload',envId='EN_kwDOV_MPcs8AAAAGwa78ow';
const subject='repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store';
const enc=o=>Buffer.from(JSON.stringify(o)).toString('base64url');
const data=enc({alg:'RS256',typ:'JWT',kid:'fixture-rsa'})+'.'+enc({iss:'https://token.actions.githubusercontent.com',aud,sub:subject,repository:'evansmusitu/musitu_forge',repository_id:'1475546994',repository_owner_id:'285482095',environment:'forge-store',environment_node_id:envId,ref:'refs/heads/main',ref_type:'branch',ref_protected:'true',event_name:'workflow_dispatch',workflow_ref:'evansmusitu/musitu_forge/.github/workflows/forge-store-admission.yml@refs/heads/main',sha:'a'.repeat(40),jti:'fixture-random-1234',iat:now-1,nbf:now-1,exp:now+240});
const assertion=data+'.'+sign('RSA-SHA256',Buffer.from(data),rsa.privateKey).toString('base64url');
const opts={modules:true,compatibilityDate:'2025-11-01',compatibilityFlags:['nodejs_compat'],cf:false};
const prod=new Miniflare({...opts,modulesRoot:dirname(resolve(productionBundle)),scriptPath:resolve(productionBundle)});
try{const response=await prod.dispatchFetch(url,{method:'POST',body:'{}'});assert.equal(response.status,503);console.log('WORKER_PRODUCTION_DISABLED=PASS');}finally{await prod.dispose();}
const mf=new Miniflare({...opts,modulesRoot:dirname(resolve(fixtureBundle)),scriptPath:resolve(fixtureBundle),bindings:{
 FORGE_STAGE_MODE:'private-metadata-stage',FORGE_STAGE_ENABLED:'true',FORGE_STAGE_ARTIFACT_ENABLED:'false',FORGE_STAGE_REVIEW_ENABLED:'false',
 FORGE_STAGE_ORIGIN:origin,FORGE_STAGE_ENVIRONMENT_NODE_ID:envId,FORGE_STAGE_DATABASE_URL:'postgresql://store_forge_host_login:fixture-not-a-secret@ep-rough-waterfall-b5ysd6at.c-7.us-east-2.aws.neon.tech/musitu_forge_private_admission?sslmode=verify-full',
 FORGE_STAGE_WORKLOAD_AUDIENCE:aud,FORGE_STAGE_ACCESS_ISSUER:'urn:fixture:issuer',FORGE_STAGE_ACCESS_AUDIENCE:'urn:fixture:access',FORGE_STAGE_ACCESS_KEY_ID:'fixture-ed',
 FORGE_STAGE_ACCESS_PRIVATE_KEY:ed.privateKey.export({type:'pkcs8',format:'pem'}),FORGE_STAGE_ACCESS_PUBLIC_KEYS:JSON.stringify({'fixture-ed':ed.publicKey.export({type:'spki',format:'pem'})}),
 FIXTURE_JWKS:JSON.stringify({keys:[{...rsa.publicKey.export({format:'jwk'}),kid:'fixture-rsa',alg:'RS256',use:'sig'}]}),FIXTURE_ASSERTION:assertion
}});
try{
 const body=JSON.stringify({assertion});
 const response=await mf.dispatchFetch(url,{method:'POST',headers:{'content-type':'application/json','content-length':String(Buffer.byteLength(body)),'cf-connecting-ip':'192.0.2.1'},body});
 assert.equal(response.status,200);assert.deepEqual(await response.json(),{authenticated:true,replayDenied:true,artifactDenied:true});
 console.log('WORKER_RSA_JWKS_ED25519_METADATA_REPLAY=PASS');
}finally{await mf.dispose();}
