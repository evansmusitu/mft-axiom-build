import test from 'node:test';
import assert from 'node:assert/strict';
import {createForgeAdmissionHttp,createPostgresForgeAdmissions} from './forge-workload-gate-admission.mjs';
const id='12345678-1234-4234-9234-123456789abc', verifier='b'.repeat(40);
const identity={productId:'musitu-foundry-forge',sourceCommit:verifier,replayDigest:'d'.repeat(64),sessionDigest:'e'.repeat(64),expiresAt:1796086920};
const input={sourceCommit:'a'.repeat(40),deliveryRunId:42,deliveryWorkflowId:43,receiptArtifactId:44,receiptArchiveSha256:'2'.repeat(64),readbackRunId:45,readbackWorkflowId:46,readbackAttempt:2,readbackCommit:'c'.repeat(40),releaseId:47,assetId:48,artifactSha256:'3'.repeat(64),artifactBytes:600901908};
const record={id,productId:identity.productId,verifierCommit:verifier,...input,status:'pending_artifact_verification'};
const request=(path,method='GET',body)=>new Request('https://private.example'+path,{method,headers:{authorization:'Bearer fixture.signed.token',...(body?{'content-type':'application/json'}:{})},...(body?{body:JSON.stringify(body)}:{})});
const authority={exchange:async()=> 'fixture.signed.token',authorize:async()=>identity};
test('private delivery accepts exact separate source and verifier, refuses legacy and caller-selected authority',async()=>{
 const calls=[];
 const admissions={submit:async(i,v)=>{calls.push([i,v]);return record;},read:async()=>record};
 const handle=createForgeAdmissionHttp({authority,admissions,privateDeliveryOnly:true});
 const res=await handle(request('/v1/forge/admissions','POST',input));
 assert.equal(res.status,200);assert.deepEqual(await res.json(),record);assert.deepEqual(calls,[[identity,input]]);
 const read=await handle(request('/v1/forge/admissions/'+id));assert.deepEqual(await read.json(),record);
 for(const invalid of [{artifactSha256:input.artifactSha256,artifactBytes:input.artifactBytes},{...input,verifierCommit:verifier},{...input,productId:identity.productId},{...input,readbackAttempt:0},{...input,assetId:Number.MAX_SAFE_INTEGER+1},{...input,status:'approved'}]){
  assert.equal((await handle(request('/v1/forge/admissions','POST',invalid))).status,400);
 }
 assert.equal(calls.length,1);
});
test('private delivery database adapter binds exact session and provenance; mismatched readbacks denied',async()=>{
 const calls=[];
 const db=createPostgresForgeAdmissions({privateDeliveryOnly:true,query:async(...args)=>{calls.push(args);return {rows:[{record}]};}});
 assert.deepEqual(await db.submit(identity,input),record);
 assert.match(calls[0][0],/submit_private_delivery\(/);
 assert.deepEqual(calls[0][1],[identity.replayDigest,identity.sessionDigest,verifier,identity.expiresAt,JSON.stringify(input)]);
 assert.deepEqual(await db.read(identity,id),record);assert.match(calls[1][0],/read_private_delivery\(/);
 const wrong=createPostgresForgeAdmissions({privateDeliveryOnly:true,query:async()=>({rows:[{record:{...record,verifierCommit:input.sourceCommit}}]})});
 assert.equal(await wrong.submit(identity,input),null);assert.equal(await wrong.read(identity,id),null);
});

test('private hosted startup requires only the new metadata functions; old grants fail closed',async()=>{
 const {generateKeyPairSync}=await import('node:crypto');
 const {createForgeMetadataHandler}=await import('./forge-workload-gate-metadata-handler.mjs');
 const pair=generateKeyPairSync('ed25519');
 const old=['access_session_active','consume_workload_claim','issue_access_session','read_admission','submit_admission'];
 const newer=['access_session_active','consume_workload_claim','issue_access_session','read_private_delivery','submit_private_delivery'];
 const row={login:'store_forge_fixture',session_login:'store_forge_fixture',database_name:'fixture_db',restricted_role:true,restricted_database:true,restricted_schema:true,no_schema_create:true,no_table_access:true,no_unrelated_functions:true,memberships:['store_forge_metadata_runtime']};
 const cfg={enabled:true,privateDeliveryOnly:true,databaseName:'fixture_db',databaseLogin:'store_forge_fixture',workload:{audience:'urn:fixture:workload',environmentNodeId:'fixture-environment',subject:'repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store'},access:{issuer:'urn:fixture:issuer',audience:'urn:fixture:access',keyId:'fixture-key',privateKey:pair.privateKey.export({type:'pkcs8',format:'pem'}),publicKeys:{'fixture-key':pair.publicKey.export({type:'spki',format:'pem'})}}};
 await assert.rejects(createForgeMetadataHandler({...cfg,query:async()=>({rows:[{...row,allowed_functions:old}]})}),/metadata_runtime_denied/);
 const handle=await createForgeMetadataHandler({...cfg,query:async()=>({rows:[{...row,allowed_functions:newer}]})});
 assert.equal(typeof handle,'function');
});
