import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {mkdtemp,chmod,readdir,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createPrivateFilesystemForgeQuarantine} from './forge-workload-gate-artifact-filesystem.mjs';
import {intakeForgeArtifact,createPostgresForgeArtifacts} from './forge-workload-gate-artifact.mjs';
const bytes=Buffer.from('private disposable FORGE installable fixture bytes');
const sha=createHash('sha256').update(bytes).digest('hex');
const id='12345678-1234-4234-9234-123456789abc',receiptId='87654321-4321-4321-8321-cba987654321';
const identity={productId:'musitu-foundry-forge',sourceCommit:'a'.repeat(40),replayDigest:'b'.repeat(64),sessionDigest:'c'.repeat(64),expiresAt:1796086920};
const admission={id,productId:identity.productId,sourceCommit:identity.sourceCommit,artifactSha256:sha,artifactBytes:bytes.length,status:'pending_artifact_verification'};
const receipt={id:receiptId,admissionId:id,productId:identity.productId,sourceCommit:identity.sourceCommit,artifactSha256:sha,artifactBytes:bytes.length,status:'quarantined_unscanned'};
const request=(body=bytes,headers={})=>new Request('https://private.example/artifact',{method:'PUT',body,headers:{'content-type':'application/octet-stream',...headers}});
async function fixture(fn){
 const root=await mkdtemp(join(tmpdir(),'forge-quarantine-'));await chmod(root,0o700);
 try{
  const storage=await createPrivateFilesystemForgeQuarantine({root,maxBytes:1024*1024});
  return await fn({root,storage});
 }finally{await rm(root,{recursive:true,force:true});}
}
test('actual private filesystem stores exact bytes before durable quarantine receipt',async()=>fixture(async({root,storage})=>{
 let key;
 const result=await intakeForgeArtifact({req:request(),identity,admission,storage,revalidateSession:async()=>true,
  repository:{record:async(i,a,k)=>{assert.equal(i,identity);assert.equal(a,admission);key=k;
    assert.match(k,/^private\/forge\/[a-f0-9]{48}$/);
    const files=await readdir(root);assert.equal(files.length,1);assert.deepEqual(await readFile(join(root,files[0])),bytes);
    return {kind:'created',receipt};}}});
 assert.deepEqual(result,receipt);assert.ok(key);assert.equal((await readdir(root)).length,1);
}));
test('wrong bytes, wrong length, invalid encoding and revoked session never produce receipt or private orphan',async()=>fixture(async({root,storage})=>{
 let records=0;
 const repository={record:async()=>{records++;return {kind:'created',receipt};}};
 for(const [req,revalidateSession] of [
  [request(Buffer.alloc(bytes.length,1)),async()=>true],[request(bytes.subarray(0,bytes.length-1)),async()=>true],
  [request(bytes,{'content-encoding':'gzip'}),async()=>true],[request(bytes),async()=>false],
  [request(bytes,{'content-length':'1'}),async()=>true]]){
  await assert.rejects(intakeForgeArtifact({req,identity,admission,storage,repository,revalidateSession}),/artifact_denied/);
  assert.deepEqual(await readdir(root),[]);
 }
 assert.equal(records,0);
}));
test('definite DB denial cleans only own file; ambiguous commit preserves sealed private bytes without success',async()=>fixture(async({root,storage})=>{
 for(const kind of ['denied','unknown']){
  await assert.rejects(intakeForgeArtifact({req:request(),identity,admission,storage,revalidateSession:async()=>true,
    repository:{record:async()=>({kind})}}),/artifact_denied/);
  assert.equal((await readdir(root)).length,kind==='denied'?0:1);
 }
}));
test('artifact database adapter binds verified tuple and distinguishes denial from uncertain commit',async()=>{
 let call;const key='private/forge/'+'d'.repeat(48);
 const db=createPostgresForgeArtifacts({query:async(...a)=>{call=a;return {rows:[{record:receipt}]};}});
 assert.deepEqual(await db.record(identity,admission,key),{kind:'created',receipt});
 assert.match(call[0],/record_artifact\(\$1,\$2,\$3,\$4,\$5,\$6,\$7,\$8\)/);
 assert.deepEqual(call[1],[identity.replayDigest,identity.sessionDigest,identity.sourceCommit,identity.expiresAt,id,sha,bytes.length,key]);
 assert.deepEqual(await db.read(identity,id),receipt);
 assert.match(call[0],/read_artifact_receipt\(\$1,\$2,\$3,\$4,\$5\)/);
 assert.deepEqual(call[1],[identity.replayDigest,identity.sessionDigest,identity.sourceCommit,identity.expiresAt,id]);
 for(const [query,kind] of [[async()=>({rows:[{record:null}]}),'denied'],[async()=>{throw Error('lost acknowledgement');},'unknown'],
  [async()=>({rows:[{record:{...receipt,status:'approved'}}]}),'unknown']]){
  assert.deepEqual(await createPostgresForgeArtifacts({query}).record(identity,admission,key),{kind});
 }
});

test('aborted or stalled stream cannot leave an open private writer',async()=>fixture(async({root,storage})=>{
 const controller=new AbortController();let records=0;
 let started;
 const ready=new Promise(resolve=>{started=resolve;});
 const stalled=new ReadableStream({pull(){started();return new Promise(()=>{});},cancel(){return new Promise(()=>{});}});
 const req=new Request('https://private.example/artifact',{method:'PUT',body:stalled,duplex:'half',headers:{'content-type':'application/octet-stream'},signal:controller.signal});
 const promise=intakeForgeArtifact({req,identity,admission,storage,revalidateSession:async()=>true,repository:{record:async()=>{records++;return {kind:'created',receipt};}}});
 const denied=assert.rejects(promise,/artifact_denied/);
 await ready;controller.abort();await denied;
 assert.equal(records,0);assert.deepEqual(await readdir(root),[]);
}));
