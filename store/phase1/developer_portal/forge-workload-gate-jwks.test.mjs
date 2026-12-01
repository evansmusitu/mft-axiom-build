import test from 'node:test';
import assert from 'node:assert/strict';
import {generateKeyPairSync,sign} from 'node:crypto';
import {createGitHubForgeKeySource,createGitHubForgeWorkloadGate} from './forge-workload-gate-jwks.mjs';
const URL='https://token.actions.githubusercontent.com/.well-known/jwks';
const one=generateKeyPairSync('rsa',{modulusLength:2048}),two=generateKeyPairSync('rsa',{modulusLength:2048});
const jwk=(key,kid)=>({...key.publicKey.export({format:'jwk'}),kid,alg:'RS256',use:'sig'});
const a=jwk(one,'key-one'),b=jwk(two,'key-two');
function header(kid,extra={}){return Buffer.from(JSON.stringify({alg:'RS256',typ:'JWT',kid,...extra})).toString('base64url')+'.e30.YQ';}
function response(keys,overrides={}){
 const r=new Response(JSON.stringify({keys}),{headers:{'content-type':'application/json'},...overrides});
 Object.defineProperty(r,'url',{value:URL});return r;
}
test('fixed issuer endpoint only, cached keys and bounded refresh on rotation',async()=>{
 let t=100000,calls=0,set=[a];
 const load=createGitHubForgeKeySource({now:()=>t,fetchImpl:async(url,options)=>{
  assert.equal(url,URL);assert.equal(options.redirect,'error');assert.equal(options.credentials,'omit');assert.ok(options.signal);
  calls++;return response(set);
 }});
 assert.match((await load(header('key-one')))['key-one'],/BEGIN PUBLIC KEY/);
 assert.equal(calls,1);await load(header('key-one'));assert.equal(calls,1);
 set=[b];await assert.rejects(load(header('key-two')),/workload_denied/);assert.equal(calls,1);
 t+=10001;assert.ok((await load(header('key-two')))['key-two']);assert.equal(calls,2);
 await assert.rejects(load(header('key-one')),/workload_denied/);assert.equal(calls,2);
});
test('expired key cache fails closed on network error and untrusted headers do not trigger fetch',async()=>{
 let t=100000,calls=0,offline=false;
 const load=createGitHubForgeKeySource({now:()=>t,fetchImpl:async()=>{calls++;if(offline)throw Error('offline');return response([a]);}});
 await assert.rejects(load(header('key-one',{jku:'https://attacker.example'})),/workload_denied/);assert.equal(calls,0);
 await load(header('key-one'));offline=true;t+=60001;
 await assert.rejects(load(header('key-one')),/workload_denied/);assert.equal(calls,2);
 await assert.rejects(load(header('key-one')),/workload_denied/);assert.equal(calls,2);
});
test('reject duplicate, private or invalid JWKS, redirected response and oversized payload',async()=>{
 const bad=[()=>response([a,a]),()=>response([{...a,d:'private'}]),()=>response([{...a,alg:'HS256'}]),()=>response([{...a,n:'bad'}]),
 ()=>{const r=response([a]);Object.defineProperty(r,'redirected',{value:true});return r;},
 ()=>response([{...a,x5c:['x'.repeat(140000)]}])];
 for(const fetchImpl of bad)await assert.rejects(createGitHubForgeKeySource({fetchImpl})(header('key-one')),/workload_denied/);
});
test('concurrent first requests share one issuer fetch',async()=>{
 let calls=0;
 const load=createGitHubForgeKeySource({fetchImpl:async()=>{calls++;await new Promise(r=>setImmediate(r));return response([a]);}});
 await Promise.all([load(header('key-one')),load(header('key-one')),load(header('key-one'))]);assert.equal(calls,1);
});
test('rotating issuer source still enforces signature, exact workload claims and durable replay',async()=>{
 const environmentNodeId='EN_fixture_identity',now=1796086800,audience='urn:musitu:store:forge:fixture',subject='repo:evansmusitu/musitu_forge:environment:forge-store';
 let claims=0;
 const gate=createGitHubForgeWorkloadGate({audience,subject,environmentNodeId,now:()=>now*1000,fetchImpl:async()=>response([a]),claim:async()=>++claims===1});
 const base={iss:'https://token.actions.githubusercontent.com',aud:audience,sub:subject,repository:'evansmusitu/musitu_forge',
 repository_id:'1475546994',repository_owner_id:'285482095',environment:'forge-store',environment_node_id:environmentNodeId,ref:'refs/heads/main',ref_type:'branch',ref_protected:'true',
 event_name:'workflow_dispatch',workflow_ref:'evansmusitu/musitu_forge/.github/workflows/forge-store-admission.yml@refs/heads/main',
 sha:'a'.repeat(40),jti:'fixture-jti-987654',iat:now-1,nbf:now-1,exp:now+240};
 function token(c,key){const data=header('key-one').split('.')[0]+'.'+Buffer.from(JSON.stringify(c)).toString('base64url');return data+'.'+sign('RSA-SHA256',Buffer.from(data),key.privateKey).toString('base64url');}
 await assert.rejects(gate(token({...base,repository_id:'0'},one)),/workload_denied/);
 await assert.rejects(gate(token(base,two)),/workload_denied/);assert.equal(claims,0);
 assert.equal((await gate(token(base,one))).productId,'musitu-foundry-forge');
 await assert.rejects(gate(token(base,one)),/workload_denied/);assert.equal(claims,2);
});
