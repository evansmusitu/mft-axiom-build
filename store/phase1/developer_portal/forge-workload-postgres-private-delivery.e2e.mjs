// Actual loopback HTTP and disposable PostgreSQL, fixture keys/assertions only.
import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {generateKeyPairSync,randomBytes,sign} from 'node:crypto';
import {createForgeMetadataRuntime} from './forge-workload-gate-runtime.mjs';
const {Pool}=createRequire(import.meta.url)(process.env.FORGE_TEST_PG_MODULE);
const adminUrl=process.env.FORGE_TEST_DB_ADMIN_URL, metadataUrl=process.env.FORGE_TEST_DB_METADATA_URL;
for(const url of [adminUrl,metadataUrl]){assert.equal(new URL(url).hostname,'127.0.0.1');assert.equal(new URL(url).pathname,'/storepilot');}
const product='musitu-foundry-forge',issuer='https://token.actions.githubusercontent.com',audience='urn:fixture:private-delivery',environmentNodeId='EN_fixture_identity';
const subject='repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store';
const source='a'.repeat(40),verifier='b'.repeat(40);
const p={sourceCommit:source,deliveryRunId:42,deliveryWorkflowId:43,receiptArtifactId:44,receiptArchiveSha256:'2'.repeat(64),readbackRunId:45,readbackWorkflowId:46,readbackAttempt:2,readbackCommit:'c'.repeat(40),releaseId:47,assetId:48,artifactSha256:'3'.repeat(64),artifactBytes:600901908};
const rsa=generateKeyPairSync('rsa',{modulusLength:2048}),ed=generateKeyPairSync('ed25519');
const access={issuer:'urn:fixture:access-issuer',audience:'urn:fixture:access-audience',keyId:'fixture-ed25519',privateKey:ed.privateKey.export({type:'pkcs8',format:'pem'}),publicKeys:{'fixture-ed25519':ed.publicKey.export({type:'spki',format:'pem'})}};
function assertion(commit=verifier,actor='evansmusitu',actorId='285482095'){
 const now=Math.floor(Date.now()/1000);
 const c={iss:issuer,aud:audience,sub:subject,actor,actor_id:actorId,repository:'evansmusitu/musitu_forge',repository_id:'1475546994',repository_owner_id:'285482095',environment:'forge-store',environment_node_id:environmentNodeId,ref:'refs/heads/main',ref_type:'branch',ref_protected:'true',event_name:'workflow_dispatch',workflow_ref:'evansmusitu/musitu_forge/.github/workflows/forge-store-admission.yml@refs/heads/main',sha:commit,jti:randomBytes(24).toString('base64url'),iat:now-1,nbf:now-1,exp:now+240};
 const enc=v=>Buffer.from(JSON.stringify(v)).toString('base64url');
 const data=enc({alg:'RS256',typ:'JWT',kid:'fixture-rsa'})+'.'+enc(c);
 return data+'.'+sign('RSA-SHA256',Buffer.from(data),rsa.privateKey).toString('base64url');
}
const fetchImpl=async(url,options)=>{
 assert.equal(url,issuer+'/.well-known/jwks');assert.equal(options.redirect,'error');
 const jwk={...rsa.publicKey.export({format:'jwk'}),kid:'fixture-rsa',alg:'RS256',use:'sig'};
 const res=new Response(JSON.stringify({keys:[jwk]}),{headers:{'content-type':'application/json'}});
 Object.defineProperty(res,'url',{value:url});return res;
};
test('real restricted metadata HTTP: approved exact historical provenance, fresh readback, restart and revocation',async()=>{
 const admin=new Pool({connectionString:adminUrl});let runtime,ingress,root;
 const call=(path,method='GET',body,token)=>fetch(root+path,{method,headers:{...(body?{'content-type':'application/json'}:{}),...(token?{authorization:'Bearer '+token}:{})},...(body?{body:JSON.stringify(body)}:{})});
 const start=async()=>{
  runtime=new Pool({connectionString:metadataUrl});
  const config={enabled:true,privateDeliveryOnly:true,origin:'https://store-qualification.mftintelligence.com',databaseName:'storepilot',databaseLogin:'store_forge_private_delivery_e2e',workload:{audience,subject,environmentNodeId,fetchImpl},access,query:(sql,params)=>runtime.query(sql,params)};
  await assert.rejects(createForgeMetadataRuntime({...config,query:(sql,params)=>admin.query(sql,params)}),/metadata_runtime_denied/);
  ingress=await createForgeMetadataRuntime(config);
  root='http://127.0.0.1:'+await ingress.listen(0);
 };
 const stop=async()=>{if(ingress)await ingress.close();ingress=null;if(runtime)await runtime.end();runtime=null;};
 const exchange=async(a=assertion())=>{const r=await call('/v1/forge/token','POST',{assertion:a});assert.equal(r.status,200);return (await r.json()).access_token;};
 try{
  await admin.query('INSERT INTO store_forge_private.workload_enrollment(product_id,repository_id,owner_id,issuer,audience,subject,environment_node_id,enabled) VALUES($1,$2,$3,$4,$5,$6,$7,true)',[product,'1475546994','285482095',issuer,audience,subject,environmentNodeId]);
  await start();
  for(const a of [assertion(verifier,'other','285482095'),assertion(verifier,'evansmusitu','1'),assertion(verifier,undefined,null)])assert.equal((await call('/v1/forge/token','POST',{assertion:a})).status,401);
  assert.equal((await admin.query('SELECT count(*)::int AS n FROM store_forge_private.workload_claim')).rows[0].n,0);
  const a=assertion(),token=await exchange(a);
  assert.equal((await call('/v1/forge/token','POST',{assertion:a})).status,401);
  assert.equal((await call('/v1/forge/admissions','POST',p,token)).status,403);
  await admin.query('INSERT INTO store_forge_private.private_delivery_authority(product_id,verifier_commit,enrollment_generation,provenance,approval_evidence_sha256) VALUES($1,$2,1,$3::jsonb,$4)',[product,verifier,JSON.stringify(p),'4'.repeat(64)]);
  assert.equal((await call('/v1/forge/admissions','POST',p,token)).status,403);
  await admin.query('UPDATE store_forge_private.private_delivery_authority SET enabled=true WHERE delivery_run_id=42');
  assert.equal((await call('/v1/forge/admissions','POST',{...p,assetId:99},token)).status,403);
  assert.equal((await call('/v1/forge/admissions','POST',{artifactSha256:p.artifactSha256,artifactBytes:p.artifactBytes},token)).status,400);
  const responses=await Promise.all([call('/v1/forge/admissions','POST',p,token),call('/v1/forge/admissions','POST',p,token)]);
  assert.deepEqual(responses.map(r=>r.status),[200,200]);
  const [r1,r2]=await Promise.all(responses.map(r=>r.json()));
  assert.deepEqual(r1,r2);assert.deepEqual(r1,{id:r1.id,productId:product,verifierCommit:verifier,...p,status:'pending_artifact_verification'});
  const route='/v1/forge/admissions/'+r1.id;
  const fresh=await exchange();assert.notEqual(fresh,token);
  const read=await call(route,'GET',undefined,fresh);assert.equal(read.status,200);assert.deepEqual(await read.json(),r1);
  await stop();await start();
  const after=await call(route,'GET',undefined,fresh);assert.equal(after.status,200);assert.deepEqual(await after.json(),r1);
  const wrong=await exchange(assertion(source));assert.equal((await call(route,'GET',undefined,wrong)).status,404);
  await assert.rejects(runtime.query('SELECT * FROM store_forge_private.private_delivery_authority'),e=>e.code==='42501');
  await assert.rejects(runtime.query('SELECT store_forge_private.submit_admission(NULL,NULL,NULL,NULL,NULL,NULL)'),e=>e.code==='42501');
  assert.equal((await call(route+'/artifact','PUT',{},fresh)).status,404);
  await admin.query('UPDATE store_forge_private.private_delivery_authority SET enabled=false WHERE delivery_run_id=42');
  assert.equal((await call(route,'GET',undefined,fresh)).status,404);
  await admin.query('UPDATE store_forge_private.workload_enrollment SET enabled=false WHERE product_id=$1',[product]);
  assert.equal((await call(route,'GET',undefined,fresh)).status,401);
  assert.equal((await admin.query('SELECT count(*)::int AS n FROM store_forge_private.admission')).rows[0].n,1);
 }finally{
  await stop();
  await admin.query('DELETE FROM store_forge_private.private_delivery_authority; DELETE FROM store_forge_private.review_request; DELETE FROM store_forge_private.artifact_receipt; DELETE FROM store_forge_private.admission; DELETE FROM store_forge_private.access_session; DELETE FROM store_forge_private.workload_claim; DELETE FROM store_forge_private.workload_enrollment');
  await admin.end();
 }
});
