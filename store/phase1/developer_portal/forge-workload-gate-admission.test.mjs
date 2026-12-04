import test from 'node:test';
import assert from 'node:assert/strict';
import {createForgeAdmissionHttp,createPostgresForgeAdmissions} from './forge-workload-gate-admission.mjs';
const id='12345678-1234-4234-9234-123456789abc';
const identity={productId:'musitu-foundry-forge',sourceCommit:'a'.repeat(40),replayDigest:'b'.repeat(64),sessionDigest:'c'.repeat(64),expiresAt:1796086920};
const input={artifactSha256:'d'.repeat(64),artifactBytes:123456};
const record={id,productId:identity.productId,sourceCommit:identity.sourceCommit,...input,status:'pending_artifact_verification'};
const request=(path,method='GET',body,token)=>new Request('https://private.example'+path,{method,headers:{...(body?{'content-type':'application/json'}:{}),...(token?{authorization:'Bearer '+token}:{})},...(body?{body:JSON.stringify(body)}:{})});
function setup(overrides={}){
 const calls=[];
 const authority={exchange:async x=>{if(x!=='assertion')throw Error('denied');return 'fixture.signed.token';},
 authorize:async(t,p)=>{calls.push(['authorize',p]);if(t!=='fixture.signed.token')throw Error('denied');return identity;}};
 const admissions={submit:async(i,v)=>{calls.push(['submit',i,v]);return record;},read:async(i,v)=>{calls.push(['read',i,v]);return record;}};
 return {handle:createForgeAdmissionHttp({authority,admissions,...overrides}),calls};
}
test('private exchange issues no-store credential and submission records pending, never approved',async()=>{
 const {handle,calls}=setup();
 const token=await handle(request('/v1/forge/token','POST',{assertion:'assertion'}));
 assert.equal(token.status,200);assert.equal(token.headers.get('cache-control'),'no-store');
 assert.deepEqual(await token.json(),{access_token:'fixture.signed.token',token_type:'Bearer'});
 const submit=await handle(request('/v1/forge/admissions','POST',input,'fixture.signed.token'));
 assert.equal(submit.status,200);assert.deepEqual(await submit.json(),record);
 assert.deepEqual(calls,[['authorize','admissions:submit'],['submit',identity,input]]);
 const read=await handle(request('/v1/forge/admissions/'+id,'GET',undefined,'fixture.signed.token'));
 assert.equal(read.status,200);assert.deepEqual(await read.json(),record);
 assert.deepEqual(calls.slice(-2),[['authorize','admissions:read'],['read',identity,id]]);
});
test('caller cannot set product, source commit, approval, unknown fields or oversized artifact',async()=>{
 const {handle,calls}=setup();
 for(const v of [{...input,productId:'other'},{...input,sourceCommit:'z'.repeat(40)},{...input,status:'approved'},{...input,artifactBytes:1073741825},{...input,artifactBytes:0},{...input,artifactSha256:'bad'}]){
  const response=await handle(request('/v1/forge/admissions','POST',v,'fixture.signed.token'));assert.equal(response.status,400);
 }
 assert.equal(calls.filter(x=>x[0]==='submit').length,0);
});
test('no bearer, invalid assertion, unknown route, overlarge body and revoked DB write are denied',async()=>{
 const {handle}=setup({admissions:{submit:async()=>null,read:async()=>null}});
 assert.equal((await handle(request('/v1/forge/admissions','POST',input))).status,401);
 assert.equal((await handle(request('/v1/forge/token','POST',{assertion:'bad'}))).status,401);
 assert.equal((await handle(request('/v1/forge/publish','POST',input,'fixture.signed.token'))).status,404);
 assert.equal((await handle(request('/v1/forge/admissions','POST',input,'fixture.signed.token'))).status,403);
 assert.equal((await handle(request('/v1/forge/admissions/'+id,'GET',undefined,'fixture.signed.token'))).status,404);
 assert.equal((await handle(request('/v1/forge/token','POST',{assertion:'a'.repeat(40000)}))).status,413);
});
test('database admission calls bind verified session and artifact data, reject unexpected records',async()=>{
 const calls=[];
 const db=createPostgresForgeAdmissions({query:async(...a)=>{calls.push(a);return {rows:[{record}]};}});
 assert.deepEqual(await db.submit(identity,input),record);assert.deepEqual(await db.read(identity,id),record);
 assert.match(calls[0][0],/submit_admission\(\$1,\$2,\$3,\$4,\$5,\$6\)/);
 assert.deepEqual(calls[0][1],[identity.replayDigest,identity.sessionDigest,identity.sourceCommit,identity.expiresAt,input.artifactSha256,input.artifactBytes]);
 assert.match(calls[1][0],/read_admission\(\$1,\$2,\$3,\$4,\$5\)/);
 assert.deepEqual(calls[1][1],[identity.replayDigest,identity.sessionDigest,identity.sourceCommit,identity.expiresAt,id]);
 const wrong=createPostgresForgeAdmissions({query:async()=>({rows:[{record:{...record,status:'approved'}}]})});
 assert.equal(await wrong.submit(identity,input),null);
});
