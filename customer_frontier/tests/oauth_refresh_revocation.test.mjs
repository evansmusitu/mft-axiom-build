// Offline candidate only: real SQLite, synthetic account and identity service.
import test from 'node:test';
import assert from 'node:assert/strict';
import worker from '../../auth/axiom_keyless_oauth_worker_candidate.mjs';
import {setupContinuity,startFlow,consent,exchange,refresh,userinfo,customer,sha} from './oauth_continuity_fixture.mjs';

async function connected(t,{legacy=false}={}){
 const f=setupContinuity();t.after(()=>f.close());
 let authorized;
 if(legacy){
  const key='synthetic-existing-account-key';
  f.db._sqlite.prepare("INSERT INTO api_keys(id,customer_id,key_hash,status) VALUES('legacy-source',?,?,'active')").run(customer,sha(key));
  const flow=await startFlow(f.env);
  authorized=await worker.fetch(new Request('https://auth.mftintelligence.com/oauth/authorize',{
   method:'POST',headers:{cookie:flow.cookie,origin:'https://auth.mftintelligence.com'},
   body:new URLSearchParams({flow_id:flow.flow.id,auth_mode:'legacy_key',musitu_account_key:key})}),f.env);
 }else authorized=await consent(f.env,await startFlow(f.env));
 assert.equal(authorized.status,302);
 const minted=await exchange(f.env,new URL(authorized.headers.get('location')).searchParams.get('code'));
 assert.equal(minted.status,200);
 return {...f,tokens:minted.body};
}
async function revoke(env,token){
 return worker.fetch(new Request('https://auth.mftintelligence.com/oauth/revoke',{
  method:'POST',body:new URLSearchParams({token})}),env);
}
const counts=f=>({
 keys:f.db._sqlite.prepare('SELECT count(*) n FROM api_keys').get().n,
 access:f.db._sqlite.prepare('SELECT count(*) n FROM oauth_access_tokens').get().n,
 refresh:f.db._sqlite.prepare('SELECT count(*) n FROM oauth_refresh_tokens').get().n
});

for(const [name,sql] of [
 ['revoked parent key',"UPDATE api_keys SET status='revoked',revoked_at=CURRENT_TIMESTAMP"],
 ['disabled parent key',"UPDATE api_keys SET status='disabled'"],
 ['revocation timestamp despite active status',"UPDATE api_keys SET revoked_at=CURRENT_TIMESTAMP"]
])test('refresh cannot restore access after '+name,async t=>{
 const f=await connected(t);f.db._sqlite.exec(sql);
 const response=await refresh(f.env,f.tokens.refresh_token);
 assert.equal(response.status,400);
 assert.deepEqual(await response.json(),{error:'invalid_grant'});
 assert.deepEqual(counts(f),{keys:1,access:1,refresh:1});
});

test('access expiry does not shorten a still-valid refresh grant',async t=>{
 const f=await connected(t);
 f.db._sqlite.exec("UPDATE api_keys SET expires_at='2000-01-01T00:00:00.000Z'; UPDATE oauth_access_tokens SET expires_at='2000-01-01T00:00:00.000Z'");
 assert.equal((await userinfo(f.env,f.tokens.access_token)).status,401);
 const r=await refresh(f.env,f.tokens.refresh_token);assert.equal(r.status,200);
 const next=await r.json();assert.equal((await userinfo(f.env,next.access_token)).status,200);
 assert.equal((await refresh(f.env,f.tokens.refresh_token)).status,400);
});

test('a completed public revocation before the issuance transaction wins the refresh race',async t=>{
 const f=await connected(t),batch=f.db.batch;let injected=false;
 f.db.batch=async statements=>{
  if(!injected){
   injected=true;
   assert.equal((await revoke(f.env,f.tokens.access_token)).status,200);
  }
  return batch(statements);
 };
 const r=await refresh(f.env,f.tokens.refresh_token);
 assert.equal(injected,true);assert.equal(r.status,400);
 assert.deepEqual(await r.json(),{error:'invalid_grant'});
 assert.deepEqual(counts(f),{keys:1,access:1,refresh:1});
 assert.equal((await userinfo(f.env,f.tokens.access_token)).status,401);
});

test('a failed refresh issuance rolls back retirement of the original credentials',async t=>{
 const f=await connected(t);
 f.db._sqlite.exec("CREATE TRIGGER fail_refresh_insert BEFORE INSERT ON oauth_refresh_tokens BEGIN SELECT RAISE(ABORT,'synthetic_issuance_failure'); END");
 const r=await refresh(f.env,f.tokens.refresh_token);assert.equal(r.status,400);
 assert.equal((await userinfo(f.env,f.tokens.access_token)).status,200);
 assert.equal(f.db._sqlite.prepare('SELECT revoked_at FROM oauth_refresh_tokens').get().revoked_at,null);
 assert.deepEqual(counts(f),{keys:1,access:1,refresh:1});
 f.db._sqlite.exec('DROP TRIGGER fail_refresh_insert');
 assert.equal((await refresh(f.env,f.tokens.refresh_token)).status,200);
});

test('concurrent refresh has one winner and rejects old access and refresh credentials',async t=>{
 const f=await connected(t);
 const results=await Promise.all([refresh(f.env,f.tokens.refresh_token),refresh(f.env,f.tokens.refresh_token)]);
 assert.deepEqual(results.map(r=>r.status).sort(),[200,400]);
 const next=await results.find(r=>r.status===200).json();
 assert.equal((await userinfo(f.env,next.access_token)).status,200);
 assert.equal((await userinfo(f.env,f.tokens.access_token)).status,401);
 assert.equal((await refresh(f.env,f.tokens.refresh_token)).status,400);
 assert.deepEqual(counts(f),{keys:2,access:2,refresh:2});
});

test('legacy OAuth refresh remains available and parent revocation still denies its replacement',async t=>{
 const f=await connected(t,{legacy:true});
 const r=await refresh(f.env,f.tokens.refresh_token);assert.equal(r.status,200);
 const next=await r.json();assert.equal((await userinfo(f.env,next.access_token)).status,200);
 f.db._sqlite.prepare("UPDATE api_keys SET status='revoked' WHERE key_hash=?").run(sha(next.access_token));
 assert.equal((await refresh(f.env,next.refresh_token)).status,400);
 assert.equal(f.db._sqlite.prepare("SELECT status FROM api_keys WHERE id='legacy-source'").get().status,'active');
});

test('refresh eligibility is rechecked when its expiry changes after the initial read',async t=>{
 const f=await connected(t),batch=f.db.batch;let injected=false;
 f.db.batch=async statements=>{
  if(!injected){injected=true;f.db._sqlite.exec("UPDATE oauth_refresh_tokens SET expires_at='2000-01-01T00:00:00.000Z'");}
  return batch(statements);
 };
 const r=await refresh(f.env,f.tokens.refresh_token);assert.equal(r.status,400);
 assert.equal(injected,true);assert.deepEqual(counts(f),{keys:1,access:1,refresh:1});
 assert.equal((await userinfo(f.env,f.tokens.access_token)).status,200);
});
