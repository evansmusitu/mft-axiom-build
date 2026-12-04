// Disposable locally signed fixtures; never a live GitHub credential.
import test from 'node:test';
import assert from 'node:assert/strict';
import {generateKeyPairSync,sign} from 'node:crypto';
import {createForgeWorkloadGate} from './forge-workload-gate.mjs';

const issuer='https://token.actions.githubusercontent.com';
const audience='urn:musitu:store:forge:ci-fixture';
const environmentNodeId='EN_fixture_identity';
const subject='repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store';
const now=1796086800;
const {privateKey,publicKey}=generateKeyPairSync('rsa',{modulusLength:2048});
const other=generateKeyPairSync('rsa',{modulusLength:2048});
const pem=publicKey.export({type:'spki',format:'pem'});
const base={iss:issuer,aud:audience,sub:subject,repository:'evansmusitu/musitu_forge',
 repository_id:'1475546994',repository_owner_id:'285482095',environment:'forge-store',environment_node_id:environmentNodeId,
 ref:'refs/heads/main',ref_type:'branch',ref_protected:'true',event_name:'workflow_dispatch',
 workflow_ref:'evansmusitu/musitu_forge/.github/workflows/forge-store-admission.yml@refs/heads/main',
 sha:'a'.repeat(40),jti:'fixture-jti-123456',iat:now-10,nbf:now-10,exp:now+240};
function jwt(changes={},headerChanges={},key=privateKey){
 const enc=o=>Buffer.from(JSON.stringify(o)).toString('base64url');
 const payload=enc({alg:'RS256',typ:'JWT',kid:'fixture-key',...headerChanges})+'.'+enc({...base,...changes});
 return payload+'.'+sign('RSA-SHA256',Buffer.from(payload),key).toString('base64url');
}
function setup(extra={}){
 const seen=new Set();
 return createForgeWorkloadGate({audience,subject,environmentNodeId,publicKeys:{'fixture-key':pem},now:()=>now*1000,
  claim:async receipt=>{if(seen.has(receipt.replayDigest))return false;seen.add(receipt.replayDigest);return true;},...extra});
}
test('valid signed workload yields only FORGE submission permissions',async()=>{
 const result=await setup()(jwt());
 assert.equal(result.productId,'musitu-foundry-forge');
 assert.equal(result.repositoryId,'1475546994');
 assert.equal(result.sourceCommit,base.sha);
 assert.deepEqual(result.permissions,['admissions:submit','artifacts:upload','admissions:read','receipts:read','review:request']);
 assert.equal(result.expiresAt,base.exp);
});
for(const [name,changes] of Object.entries({
 issuer:{iss:'https://other.example'}, audience:{aud:'other'}, arrayAudience:{aud:[audience]},
 subject:{sub:'other'}, repository:{repository:'other/musitu_forge'}, repoId:{repository_id:'1'},
 ownerId:{repository_owner_id:'1'}, environment:{environment:'other'},environmentIdentity:{environment_node_id:'EN_wrong_identity'},missingEnvironmentIdentity:{environment_node_id:undefined}, branch:{ref:'refs/heads/dev'},
 tag:{ref_type:'tag'}, unprotectedRef:{ref_protected:'false'}, missingProtection:{ref_protected:undefined}, wrongProtectionType:{ref_protected:true}, event:{event_name:'pull_request_target'}, workflow:{workflow_ref:'other'},
 sourceCommit:{sha:'bad'}, missingJti:{jti:undefined}, expired:{exp:now}, future:{nbf:now+1},
 overlong:{exp:now+900}, futureIat:{iat:now+1}, reusedWorkflow:{job_workflow_ref:'other/repo/.github/workflows/x.yml@refs/heads/main'}
})){
 test('reject signed assertion with wrong '+name,async()=>{
  let claims=0;
  await assert.rejects(setup({claim:async()=>{claims++;return true;}})(jwt(changes)),/workload_denied/);
  assert.equal(claims,0);
 });
}
test('reject wrong signature, unknown kid, injected key and algorithm confusion',async()=>{
 const gate=setup();
 for(const token of [jwt({}, {},other.privateKey),jwt({}, {kid:'other'}),jwt({}, {jwk:{kty:'RSA'}}),jwt({}, {alg:'HS256'}),jwt({}, {jku:'https://attacker.example'})])
  await assert.rejects(gate(token),/workload_denied/);
});
test('only one simultaneous exchange may consume the same assertion',async()=>{
 const gate=setup(),token=jwt(),out=await Promise.allSettled([gate(token),gate(token)]);
 assert.equal(out.filter(x=>x.status==='fulfilled').length,1);
 assert.equal(out.filter(x=>x.status==='rejected').length,1);
});
test('ledger unavailable or non-true result denies',async()=>{
 for(const claim of [async()=>false,async()=>({ok:true}),async()=>{throw Error('backend unavailable');}])
  await assert.rejects(setup({claim})(jwt()),/workload_denied/);
});
test('no trusted replay dependency means configuration fails closed',()=>{
 assert.throws(()=>setup({claim:undefined}),/workload_denied/);
});

test('owner-controlled signed workload denies wrong or missing actor before consuming any assertion',async()=>{
 let claims=0;
 const gate=setup({ownerControlled:true,claim:async()=>{claims++;return true;}});
 for(const changes of [{actor:'other',actor_id:'285482095'},{actor:'evansmusitu',actor_id:'1'},{actor:'evansmusitu'},{actor_id:'285482095'},{actor:'evansmusitu',actor_id:285482095}]){
  await assert.rejects(gate(jwt(changes)),/workload_denied/);
  assert.equal(claims,0);
 }
 const result=await gate(jwt({actor:'evansmusitu',actor_id:'285482095'}));
 assert.equal(result.productId,'musitu-foundry-forge');assert.equal(claims,1);
});
