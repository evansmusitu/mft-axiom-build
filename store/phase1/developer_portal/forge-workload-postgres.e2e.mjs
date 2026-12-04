// Real local HTTP + disposable PostgreSQL. Fixtures are NOT GitHub or Store credentials.
import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {createServer} from 'node:http';
import {Readable} from 'node:stream';
import {generateKeyPairSync,randomBytes,sign,createHash} from 'node:crypto';
import {mkdtemp,chmod,readdir,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createPrivateFilesystemForgeQuarantine} from './forge-workload-gate-artifact-filesystem.mjs';
import {createForgeMetadataIngress} from './forge-workload-gate-node-http.mjs';
import {createForgeMetadataRuntime} from './forge-workload-gate-runtime.mjs';
import * as service from './forge-workload-gate-service.mjs';
const {createForgeService}=service;
const require=createRequire(import.meta.url);
const {Pool}=require(process.env.FORGE_TEST_PG_MODULE);
const adminUrl=process.env.FORGE_TEST_DB_ADMIN_URL,runtimeUrl=process.env.FORGE_TEST_DB_RUNTIME_URL;
for(const url of [adminUrl,runtimeUrl])assert.equal(new URL(url).hostname,'127.0.0.1');
const product='musitu-foundry-forge',audience='urn:musitu:store:forge:e2e-fixture';
const environmentNodeId='EN_fixture_identity';
const subject='repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store';
const issuer='https://token.actions.githubusercontent.com';
const rsa=generateKeyPairSync('rsa',{modulusLength:2048}),ed=generateKeyPairSync('ed25519');
const config={
 workload:{audience,subject,environmentNodeId,publicKeys:{'fixture-rsa':rsa.publicKey.export({type:'spki',format:'pem'})}},
 access:{issuer:'urn:musitu:store:forge:e2e-access-fixture',audience:'urn:musitu:store:forge:e2e-admissions-fixture',keyId:'fixture-ed25519',
 privateKey:ed.privateKey.export({type:'pkcs8',format:'pem'}),publicKeys:{'fixture-ed25519':ed.publicKey.export({type:'spki',format:'pem'})}}
};
function assertion(commit='a'.repeat(40)){
 const now=Math.floor(Date.now()/1000);
 const c={iss:issuer,aud:audience,sub:subject,repository:'evansmusitu/musitu_forge',repository_id:'1475546994',
 repository_owner_id:'285482095',environment:'forge-store',environment_node_id:environmentNodeId,ref:'refs/heads/main',ref_type:'branch',ref_protected:'true',event_name:'workflow_dispatch',
 workflow_ref:'evansmusitu/musitu_forge/.github/workflows/forge-store-admission.yml@refs/heads/main',
 sha:commit,jti:randomBytes(24).toString('base64url'),iat:now-1,nbf:now-1,exp:now+240};
 const enc=v=>Buffer.from(JSON.stringify(v)).toString('base64url');
 const data=enc({alg:'RS256',typ:'JWT',kid:'fixture-rsa'})+'.'+enc(c);
 return data+'.'+sign('RSA-SHA256',Buffer.from(data),rsa.privateKey).toString('base64url');
}
async function serve(handle){
 const server=createServer(async(req,res)=>{
  try{
   const init={method:req.method,headers:req.headers};
   if(!['GET','HEAD'].includes(req.method)){init.body=Readable.toWeb(req);init.duplex='half';}
   const response=await handle(new Request('http://127.0.0.1'+req.url,init));
   res.writeHead(response.status,Object.fromEntries(response.headers));res.end(Buffer.from(await response.arrayBuffer()));
  }catch{res.writeHead(500);res.end();}
 });
 await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(0,'127.0.0.1',resolve);});
 const root='http://127.0.0.1:'+server.address().port;
 return {
  close:async()=>new Promise(resolve=>{server.close(resolve);server.closeAllConnections();}),
  upload:async(path,bytes,token)=>fetch(root+path,{method:'PUT',headers:{'content-type':'application/octet-stream',authorization:'Bearer '+token},body:bytes}),
  call:async(path,method='GET',body,token)=>fetch(root+path,{method,headers:{...(body?{'content-type':'application/json'}:{}),...(token?{authorization:'Bearer '+token}:{})},...(body?{body:JSON.stringify(body)}:{})})
 };
}
async function serveMetadata(handle){
 const ingress=createForgeMetadataIngress({origin:'https://store-qualification.mftintelligence.com',handle});
 const port=await ingress.listen(0);
 return {close:()=>ingress.close(),call:(path,method='GET',body,token)=>fetch('http://127.0.0.1:'+port+path,{method,headers:{...(body?{'content-type':'application/json'}:{}),...(token?{authorization:'Bearer '+token}:{})},...(body?{body:JSON.stringify(body)}:{})})};
}
test('real HTTP and PostgreSQL: one exchange, durable receipt, restart, revocation and cross-source denial',async()=>{
 const admin=new Pool({connectionString:adminUrl});let runtime,server;
 const artifact={artifactSha256:'c'.repeat(64),artifactBytes:209715200};
 try{
  await admin.query('INSERT INTO store_forge_private.workload_enrollment(product_id,repository_id,owner_id,issuer,audience,subject,environment_node_id,enabled) VALUES($1,$2,$3,$4,$5,$6,$7,true)',[product,'1475546994','285482095',issuer,audience,subject,environmentNodeId]);
  runtime=new Pool({connectionString:runtimeUrl});
  await assert.rejects(runtime.query('SELECT * FROM store_forge_private.workload_enrollment'),e=>e.code==='42501');
  await assert.rejects(runtime.query('SELECT * FROM store_forge_private.admission'),e=>e.code==='42501');
  const start=async()=>serve(createForgeService({...config,query:(sql,params)=>runtime.query(sql,params)}));
  server=await start();
  const a=assertion();
  const results=await Promise.all([server.call('/v1/forge/token','POST',{assertion:a}),server.call('/v1/forge/token','POST',{assertion:a})]);
  assert.deepEqual(results.map(r=>r.status).sort(),[200,401]);
  const response=results.find(r=>r.status===200);assert.equal(response.headers.get('cache-control'),'no-store');
  const token=(await response.json()).access_token;
  const submitted=await Promise.all([server.call('/v1/forge/admissions','POST',artifact,token),server.call('/v1/forge/admissions','POST',artifact,token)]);
  assert.deepEqual(submitted.map(r=>r.status),[200,200]);
  const [first,second]=await Promise.all(submitted.map(r=>r.json()));
  assert.deepEqual(first,second);assert.equal(first.status,'pending_artifact_verification');assert.equal(first.sourceCommit,'a'.repeat(40));
  assert.equal((await admin.query('SELECT count(*)::int AS n FROM store_forge_private.admission')).rows[0].n,1);
  await server.close();server=null;await runtime.end();runtime=null;
  runtime=new Pool({connectionString:runtimeUrl});server=await start();
  const afterRestart=await server.call('/v1/forge/admissions/'+first.id,'GET',undefined,token);
  assert.equal(afterRestart.status,200);assert.deepEqual(await afterRestart.json(),first);
  await admin.query('UPDATE store_forge_private.workload_enrollment SET enabled=false WHERE product_id=$1',[product]);
  assert.equal((await server.call('/v1/forge/admissions/'+first.id,'GET',undefined,token)).status,401);
  await admin.query('UPDATE store_forge_private.workload_enrollment SET enabled=true WHERE product_id=$1',[product]);
  assert.equal((await server.call('/v1/forge/admissions/'+first.id,'GET',undefined,token)).status,401);
  const newResponse=await server.call('/v1/forge/token','POST',{assertion:assertion('b'.repeat(40))});
  assert.equal(newResponse.status,200);const other=(await newResponse.json()).access_token;
  assert.equal((await server.call('/v1/forge/admissions/'+first.id,'GET',undefined,other)).status,404);
  assert.equal((await server.call('/v1/forge/admissions','POST',{...artifact,status:'approved'},other)).status,400);
  assert.equal((await server.call('/v1/forge/publish','POST',artifact,other)).status,404);
  assert.equal((await admin.query('SELECT count(*)::int AS n FROM store_forge_private.admission')).rows[0].n,1);
 }finally{
  if(server)await server.close();if(runtime)await runtime.end();
  await admin.query('DELETE FROM store_forge_private.review_request; DELETE FROM store_forge_private.artifact_receipt; DELETE FROM store_forge_private.admission; DELETE FROM store_forge_private.access_session; DELETE FROM store_forge_private.workload_claim; DELETE FROM store_forge_private.workload_enrollment');
  await admin.end();
 }
});

test('production-shaped composition accepts only the fixed GitHub JWKS source',async()=>{
 const admin=new Pool({connectionString:adminUrl});let runtime,server;
 try{
  await admin.query('INSERT INTO store_forge_private.workload_enrollment(product_id,repository_id,owner_id,issuer,audience,subject,environment_node_id,enabled) VALUES($1,$2,$3,$4,$5,$6,$7,true)',[product,'1475546994','285482095',issuer,audience,subject,environmentNodeId]);
  runtime=new Pool({connectionString:runtimeUrl});
  assert.equal(typeof service.createGitHubForgeService,'function');
  const fetchImpl=async(url,options)=>{
   assert.equal(url,'https://token.actions.githubusercontent.com/.well-known/jwks');assert.equal(options.redirect,'error');
   const jwk={...rsa.publicKey.export({format:'jwk'}),kid:'fixture-rsa',alg:'RS256',use:'sig'};
   const res=new Response(JSON.stringify({keys:[jwk]}),{headers:{'content-type':'application/json'}});
   Object.defineProperty(res,'url',{value:url});return res;
  };
  const workload={audience,subject,environmentNodeId,fetchImpl};
  const query=(sql,params)=>runtime.query(sql,params);
  assert.throws(()=>service.createGitHubForgeService({workload:{...workload,publicKeys:config.workload.publicKeys},access:config.access,query}),/invalid_forge_service_configuration/);
  assert.throws(()=>service.createGitHubForgeService({workload:{...workload,subject:'repo:evansmusitu/musitu_forge:environment:forge-store'},access:config.access,query}),/invalid_forge_service_configuration/);
  server=await serveMetadata(service.createGitHubForgeService({workload,access:config.access,query}));
  const res=await server.call('/v1/forge/token','POST',{assertion:assertion()});assert.equal(res.status,200);
  const token=(await res.json()).access_token;
  const admission=await server.call('/v1/forge/admissions','POST',{artifactSha256:'f'.repeat(64),artifactBytes:15},token);
  assert.equal(admission.status,200);assert.equal((await admission.json()).status,'pending_artifact_verification');
 }finally{
  if(server)await server.close();if(runtime)await runtime.end();
  await admin.query('DELETE FROM store_forge_private.review_request; DELETE FROM store_forge_private.artifact_receipt; DELETE FROM store_forge_private.admission; DELETE FROM store_forge_private.access_session; DELETE FROM store_forge_private.workload_claim; DELETE FROM store_forge_private.workload_enrollment');
  await admin.end();
 }
});

test('real HTTP, PostgreSQL and private filesystem: exact artifact quarantine and receipt readback',async()=>{
 const admin=new Pool({connectionString:adminUrl});let runtime,server;
 const root=await mkdtemp(join(tmpdir(),'forge-http-quarantine-'));await chmod(root,0o700);
 try{
  await admin.query('INSERT INTO store_forge_private.workload_enrollment(product_id,repository_id,owner_id,issuer,audience,subject,environment_node_id,enabled) VALUES($1,$2,$3,$4,$5,$6,$7,true)',[product,'1475546994','285482095',issuer,audience,subject,environmentNodeId]);
  runtime=new Pool({connectionString:runtimeUrl});
  await assert.rejects(runtime.query('SELECT * FROM store_forge_private.artifact_receipt'),e=>e.code==='42501');
  const artifactStorage=await createPrivateFilesystemForgeQuarantine({root,maxBytes:1024*1024});
  server=await serve(createForgeService({...config,query:(sql,params)=>runtime.query(sql,params),artifactStorage}));
  const response=await server.call('/v1/forge/token','POST',{assertion:assertion()});assert.equal(response.status,200);
  const token=(await response.json()).access_token;
  const bytes=Buffer.from('disposable private FORGE installer bytes for E2E only');
  const artifact={artifactSha256:createHash('sha256').update(bytes).digest('hex'),artifactBytes:bytes.length};
  const submitted=await server.call('/v1/forge/admissions','POST',artifact,token);assert.equal(submitted.status,200);
  const pending=await submitted.json(),path='/v1/forge/admissions/'+pending.id;
  assert.equal((await server.call(path+'/artifact-receipt','GET',undefined,token)).status,404);
  assert.equal((await server.upload(path+'/artifact',Buffer.alloc(bytes.length,1),token)).status,422);
  assert.deepEqual(await readdir(root),[]);
  assert.equal((await admin.query('SELECT count(*)::int AS n FROM store_forge_private.artifact_receipt')).rows[0].n,0);
  assert.equal((await server.call(path+'/review-request','POST',{artifactReceiptId:'12345678-1234-4234-9234-123456789abc'},token)).status,403);
  assert.equal((await server.call(path+'/review-request','GET',undefined,token)).status,404);
  const upload=await server.upload(path+'/artifact',bytes,token);assert.equal(upload.status,200);
  const receipt=await upload.json();assert.equal(receipt.status,'quarantined_unscanned');assert.equal(receipt.admissionId,pending.id);
  assert.equal(receipt.artifactSha256,artifact.artifactSha256);assert.equal(receipt.artifactBytes,bytes.length);
  assert.equal(Object.hasOwn(receipt,'objectKey'),false);
  const files=await readdir(root);assert.equal(files.length,1);assert.deepEqual(await readFile(join(root,files[0])),bytes);
  assert.equal((await admin.query('SELECT count(*)::int AS n FROM store_forge_private.artifact_receipt')).rows[0].n,1);
  const read=await server.call(path+'/artifact-receipt','GET',undefined,token);assert.equal(read.status,200);assert.deepEqual(await read.json(),receipt);
  assert.equal((await server.upload(path+'/artifact',bytes,token)).status,409);assert.deepEqual(await readdir(root),files);
  const reviewBody={artifactReceiptId:receipt.id};
  assert.equal((await server.call(path+'/review-request','POST',{...reviewBody,status:'approved'},token)).status,400);
  assert.equal((await server.call(path+'/review-request','POST',{artifactReceiptId:'12345678-1234-4234-9234-123456789abc'},token)).status,403);
  const requests=await Promise.all([server.call(path+'/review-request','POST',reviewBody,token),server.call(path+'/review-request','POST',reviewBody,token)]);
  assert.deepEqual(requests.map(r=>r.status),[200,200]);
  const reviews=await Promise.all(requests.map(r=>r.json()));
  assert.deepEqual(reviews[0],reviews[1]);assert.equal(reviews[0].status,'requested_unreviewed');assert.equal(reviews[0].artifactReceiptId,receipt.id);
  const reviewRead=await server.call(path+'/review-request','GET',undefined,token);assert.equal(reviewRead.status,200);assert.deepEqual(await reviewRead.json(),reviews[0]);
  assert.equal((await admin.query('SELECT count(*)::int AS n FROM store_forge_private.review_request')).rows[0].n,1);
  await assert.rejects(runtime.query('SELECT * FROM store_forge_private.review_request'),e=>e.code==='42501');
  await admin.query('UPDATE store_forge_private.workload_enrollment SET enabled=false WHERE product_id=$1',[product]);
  assert.equal((await server.call(path+'/review-request','GET',undefined,token)).status,401);
  assert.equal((await server.call(path+'/artifact-receipt','GET',undefined,token)).status,401);
  assert.equal((await server.upload(path+'/artifact',bytes,token)).status,401);
  await admin.query('UPDATE store_forge_private.workload_enrollment SET enabled=true WHERE product_id=$1',[product]);
  const otherResponse=await server.call('/v1/forge/token','POST',{assertion:assertion('b'.repeat(40))});assert.equal(otherResponse.status,200);
  const other=(await otherResponse.json()).access_token;
  assert.equal((await server.call(path+'/review-request','GET',undefined,other)).status,404);
  assert.equal((await server.call(path+'/review-request','POST',reviewBody,other)).status,403);
  assert.equal((await server.call(path+'/artifact-receipt','GET',undefined,other)).status,404);
  assert.equal((await server.upload(path+'/artifact',bytes,other)).status,404);
  assert.deepEqual(await readdir(root),files);
 }finally{
  if(server)await server.close();if(runtime)await runtime.end();
  await admin.query('DELETE FROM store_forge_private.review_request; DELETE FROM store_forge_private.artifact_receipt; DELETE FROM store_forge_private.admission; DELETE FROM store_forge_private.access_session; DELETE FROM store_forge_private.workload_claim; DELETE FROM store_forge_private.workload_enrollment');
  await admin.end();await rm(root,{recursive:true,force:true});
 }
});

test('hosted metadata runtime uses a dedicated restricted login and refuses broader authority',async()=>{
 const admin=new Pool({connectionString:adminUrl});let runtime,lab,ingress;
 try{
  await admin.query('INSERT INTO store_forge_private.workload_enrollment(product_id,repository_id,owner_id,issuer,audience,subject,environment_node_id,enabled) VALUES($1,$2,$3,$4,$5,$6,$7,true)',[product,'1475546994','285482095',issuer,audience,subject,environmentNodeId]);
  const metadataUrl=process.env.FORGE_TEST_DB_METADATA_URL;assert.equal(new URL(metadataUrl).hostname,'127.0.0.1');
  runtime=new Pool({connectionString:metadataUrl});lab=new Pool({connectionString:runtimeUrl});
  const fetchImpl=async(url)=>{
   assert.equal(url,'https://token.actions.githubusercontent.com/.well-known/jwks');
   const jwk={...rsa.publicKey.export({format:'jwk'}),kid:'fixture-rsa',alg:'RS256',use:'sig'};
   const res=new Response(JSON.stringify({keys:[jwk]}),{headers:{'content-type':'application/json'}});
   Object.defineProperty(res,'url',{value:url});return res;
  };
  const runtimeConfig={enabled:true,origin:'https://store-qualification.mftintelligence.com',databaseName:'storepilot',databaseLogin:'store_forge_metadata_e2e',
   workload:{audience,subject,environmentNodeId,fetchImpl},access:config.access,query:(sql,params)=>runtime.query(sql,params)};
  await assert.rejects(createForgeMetadataRuntime({...runtimeConfig,enabled:false}),/metadata_runtime_denied/);
  await assert.rejects(createForgeMetadataRuntime({...runtimeConfig,query:(sql,params)=>admin.query(sql,params)}),/metadata_runtime_denied/);
  await assert.rejects(createForgeMetadataRuntime({...runtimeConfig,databaseLogin:'forge_e2e',query:(sql,params)=>lab.query(sql,params)}),/metadata_runtime_denied/);
  ingress=await createForgeMetadataRuntime(runtimeConfig);
  const port=await ingress.listen(0),root='http://127.0.0.1:'+port;
  const tokenResponse=await fetch(root+'/v1/forge/token',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({assertion:assertion()})});
  assert.equal(tokenResponse.status,200);const token=(await tokenResponse.json()).access_token;
  assert.deepEqual(JSON.parse(Buffer.from(token.split('.')[1],'base64url')).scope,['admissions:submit','admissions:read']);
  const admission=await fetch(root+'/v1/forge/admissions',{method:'POST',headers:{'content-type':'application/json',authorization:'Bearer '+token},body:JSON.stringify({artifactSha256:'f'.repeat(64),artifactBytes:15})});
  assert.equal(admission.status,200);const receipt=await admission.json();
  assert.equal(receipt.status,'pending_artifact_verification');
  await assert.rejects(runtime.query('SELECT * FROM store_forge_private.admission'),e=>e.code==='42501');
  await assert.rejects(runtime.query('SELECT store_forge_private.record_artifact(NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL)'),e=>e.code==='42501');
  await assert.rejects(runtime.query('SELECT store_forge_private.request_review(NULL,NULL,NULL,NULL,NULL,NULL)'),e=>e.code==='42501');
  assert.equal((await fetch(root+'/v1/forge/admissions/'+receipt.id+'/artifact',{method:'PUT',body:'fixture'})).status,404);
  assert.equal((await fetch(root+'/v1/forge/admissions/'+receipt.id+'/review-request',{method:'POST',body:'{}'})).status,404);
 }finally{
  if(ingress)await ingress.close();if(runtime)await runtime.end();if(lab)await lab.end();
  await admin.query('DELETE FROM store_forge_private.review_request; DELETE FROM store_forge_private.artifact_receipt; DELETE FROM store_forge_private.admission; DELETE FROM store_forge_private.access_session; DELETE FROM store_forge_private.workload_claim; DELETE FROM store_forge_private.workload_enrollment');await admin.end();
 }
});

test('durable rate limits serialize concurrent distinct claims and admissions without blocking exact receipt retry',async()=>{
 const admin=new Pool({connectionString:adminUrl});let runtime,server;
 try{
  await admin.query('INSERT INTO store_forge_private.workload_enrollment(product_id,repository_id,owner_id,issuer,audience,subject,environment_node_id,enabled,max_claims_per_hour,max_admissions_per_hour,max_admissions_total,max_quarantine_bytes) VALUES($1,$2,$3,$4,$5,$6,$7,true,2,1,2,10)',[product,'1475546994','285482095',issuer,audience,subject,environmentNodeId]);
  runtime=new Pool({connectionString:runtimeUrl});
  server=await serve(createForgeService({...config,query:(sql,params)=>runtime.query(sql,params)}));
  const tokens=await Promise.all([1,2,3].map(()=>server.call('/v1/forge/token','POST',{assertion:assertion()})));
  assert.deepEqual(tokens.map(r=>r.status).sort(),[200,200,401]);
  const token=(await tokens.find(r=>r.status===200).json()).access_token;
  const artifacts=[{artifactSha256:'a'.repeat(64),artifactBytes:5},{artifactSha256:'b'.repeat(64),artifactBytes:6}];
  const submitted=await Promise.all(artifacts.map(a=>server.call('/v1/forge/admissions','POST',a,token)));
  assert.deepEqual(submitted.map(r=>r.status).sort(),[200,403]);
  const record=await submitted.find(r=>r.status===200).json();
  const same=artifacts.find(a=>a.artifactSha256===record.artifactSha256);
  const retry=await server.call('/v1/forge/admissions','POST',same,token);
  assert.equal(retry.status,200);assert.deepEqual(await retry.json(),record);
  assert.equal((await admin.query('SELECT count(*)::int AS n FROM store_forge_private.workload_claim')).rows[0].n,2);
  assert.equal((await admin.query('SELECT count(*)::int AS n FROM store_forge_private.admission')).rows[0].n,1);
  await admin.query('UPDATE store_forge_private.workload_enrollment SET enabled=false WHERE product_id=$1',[product]);
  await admin.query('UPDATE store_forge_private.workload_enrollment SET enabled=true WHERE product_id=$1',[product]);
  assert.equal((await server.call('/v1/forge/token','POST',{assertion:assertion()})).status,401);
 }finally{
  if(server)await server.close();if(runtime)await runtime.end();
  await admin.query('DELETE FROM store_forge_private.review_request; DELETE FROM store_forge_private.artifact_receipt; DELETE FROM store_forge_private.admission; DELETE FROM store_forge_private.access_session; DELETE FROM store_forge_private.workload_claim; DELETE FROM store_forge_private.workload_enrollment');await admin.end();
 }
});
