import test from 'node:test';
import assert from 'node:assert/strict';
import {generateKeyPairSync} from 'node:crypto';
import {createPostgresForgeClaim,createPostgresForgeSessions} from './forge-workload-gate-postgres.mjs';
import {createForgeAccessAuthority} from './forge-workload-gate-access.mjs';
const now=1796086800;
const permissions=['admissions:submit','artifacts:upload','admissions:read','receipts:read','review:request'];
const receipt={productId:'musitu-foundry-forge',repositoryId:'1475546994',ownerId:'285482095',
 issuer:'https://token.actions.githubusercontent.com',audience:'urn:musitu:store:forge:fixture',
 subject:'repo:evansmusitu/musitu_forge:environment:forge-store',environmentNodeId:'EN_fixture_identity',sourceCommit:'a'.repeat(40),
 expiresAt:now+240,replayDigest:'b'.repeat(64),permissions};
test('claim adapter binds all nine fields in fixed order and accepts only strict database boolean',async()=>{
 let call;
 const claim=createPostgresForgeClaim({query:async(...args)=>{call=args;return {rows:[{accepted:true}]};}});
 assert.equal(await claim(receipt),true);
 assert.match(call[0],/consume_workload_claim\(\$1,\$2,\$3,\$4,\$5,\$6,\$7,\$8,\$9,\$10\)/);
 assert.deepEqual(call[1],[receipt.productId,receipt.repositoryId,receipt.ownerId,receipt.issuer,receipt.audience,receipt.subject,receipt.environmentNodeId,receipt.sourceCommit,receipt.expiresAt,receipt.replayDigest]);
});
test('claim database errors, missing rows, strings and extra rows deny',async()=>{
 for(const query of [async()=>{throw Error('db');},async()=>({rows:[]}),async()=>({rows:[{accepted:'true'}]}),async()=>({rows:[{accepted:true},{accepted:true}]})])
 assert.equal(await createPostgresForgeClaim({query})(receipt),false);
});
test('session adapter parameterizes issue and lookup with exact tuple',async()=>{
 const calls=[];const s=createPostgresForgeSessions({query:async(...a)=>{calls.push(a);return {rows:[{accepted:true}]};}});
 const v={replayDigest:receipt.replayDigest,sessionDigest:'c'.repeat(64),sourceCommit:receipt.sourceCommit,expiresAt:now+100};
 assert.equal(await s.issue(v),true);assert.equal(await s.active(v),true);
 assert.match(calls[0][0],/issue_access_session\(\$1,\$2,\$3,\$4\)/);
 assert.match(calls[1][0],/access_session_active\(\$1,\$2,\$3,\$4\)/);
 assert.deepEqual(calls[0][1],[v.replayDigest,v.sessionDigest,v.sourceCommit,v.expiresAt]);assert.deepEqual(calls[1][1],calls[0][1]);
});
const keys=generateKeyPairSync('ed25519');
const pem=keys.privateKey.export({type:'pkcs8',format:'pem'});
const pub=keys.publicKey.export({type:'spki',format:'pem'});
function setup(overrides={}){
 const sessions=new Map();let enabled=true;let time=now;
 const authority=createForgeAccessAuthority({issuer:'urn:musitu:store:forge:access-fixture',audience:'urn:musitu:store:admission-fixture',keyId:'fixture-ed25519',privateKey:pem,publicKeys:{'fixture-ed25519':pub},
 now:()=>time*1000,verifyWorkload:async assertion=>{if(assertion!=='fixture-assertion')throw Error('denied');return receipt;},
 issue:async s=>{if(!enabled||sessions.size)return false;sessions.set(s.sessionDigest,s);return true;},
 active:async s=>enabled&&JSON.stringify(sessions.get(s.sessionDigest))===JSON.stringify(s),...overrides});
 return {authority,disable:()=>{enabled=false;},advance:n=>{time+=n;}};
}
test('exchange issues a signed scoped credential and checks durable session on every use',async()=>{
 const {authority,disable}=setup();
 const token=await authority.exchange('fixture-assertion');
 assert.equal(typeof token,'string');assert.equal(token.split('.').length,3);
 const identity=await authority.authorize(token,'admissions:submit');
 assert.equal(identity.productId,receipt.productId);assert.equal(identity.sourceCommit,receipt.sourceCommit);
 assert.equal(identity.expiresAt,now+120);
 await assert.rejects(authority.authorize(token,'publish'),/access_denied/);
 disable();await assert.rejects(authority.authorize(token,'admissions:read'),/access_denied/);
});
test('invalid assertions, duplicate issue, persistence failure, tampering and expiry fail closed',async()=>{
 const {authority,advance}=setup();
 await assert.rejects(authority.exchange('bad'),/access_denied/);
 const token=await authority.exchange('fixture-assertion');
 await assert.rejects(authority.exchange('fixture-assertion'),/access_denied/);
 const parts=token.split('.');parts[1]=Buffer.from('{"productId":"other"}').toString('base64url');
 await assert.rejects(authority.authorize(parts.join('.'),'admissions:read'),/access_denied/);
 advance(120);await assert.rejects(authority.authorize(token,'admissions:read'),/access_denied/);
 for(const issue of [async()=>false,async()=>{throw Error('db');}])
 await assert.rejects(setup({issue}).authority.exchange('fixture-assertion'),/access_denied/);
});
test('no active lookup or mismatched signing key cannot authorize a credential',async()=>{
 const {authority}=setup({active:async()=>({accepted:true})});
 const token=await authority.exchange('fixture-assertion');
 await assert.rejects(authority.authorize(token,'receipts:read'),/access_denied/);
 assert.throws(()=>setup({active:undefined}),/access_denied/);
 const other=generateKeyPairSync('ed25519').publicKey.export({type:'spki',format:'pem'});
 assert.throws(()=>setup({publicKeys:{'fixture-ed25519':other}}),/access_denied/);
});

test('metadata-only access token never carries binary upload or review authority',async()=>{
 const {authority}=setup({metadataOnly:true});
 const token=await authority.exchange('fixture-assertion');
 const claims=JSON.parse(Buffer.from(token.split('.')[1],'base64url'));
 assert.deepEqual(claims.scope,['admissions:submit','admissions:read']);
 assert.deepEqual((await authority.authorize(token,'admissions:submit')).permissions,claims.scope);
 for(const action of ['artifacts:upload','receipts:read','review:request'])
  await assert.rejects(authority.authorize(token,action),/access_denied/);
 const full=await setup().authority.exchange('fixture-assertion');
 await assert.rejects(authority.authorize(full,'admissions:submit'),/access_denied/);
});
