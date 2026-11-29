// Actual local workerd/D1, synthetic identity and executor; external egress denied.
import test,{after} from 'node:test';
import assert from 'node:assert/strict';
import {Miniflare} from 'miniflare';
import {MockAgent,setGlobalDispatcher} from 'undici';
import {fileURLToPath} from 'node:url';
import {mkdtempSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {setupContinuity,startFlow,consent,exchange} from '../tests/oauth_continuity_fixture.mjs';

const network=new MockAgent();network.disableNetConnect();
network.enableNetConnect(/^(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/);
setGlobalDispatcher(network);after(()=>network.close());
const root=fileURLToPath(new URL('../..',import.meta.url)),quote=s=>'"'+s.replaceAll('"','""')+'"';
async function install(target,source){
 const tables=source._sqlite.prepare("SELECT name,sql FROM sqlite_schema WHERE type='table' AND sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY rowid").all();
 await target.batch(tables.map(x=>target.prepare(x.sql)));
 for(const {name} of tables){
  const rows=source._sqlite.prepare('SELECT * FROM '+quote(name)).all();if(!rows.length)continue;
  const columns=Object.keys(rows[0]),sql='INSERT INTO '+quote(name)+' ('+columns.map(quote).join(',')+') VALUES ('+columns.map(()=>'?').join(',')+')';
  await target.batch(rows.map(row=>target.prepare(sql).bind(...columns.map(c=>row[c]))));
 }
 const policies=source._sqlite.prepare("SELECT sql FROM sqlite_schema WHERE type IN ('index','trigger') AND sql IS NOT NULL ORDER BY rowid").all();
 if(policies.length)await target.batch(policies.map(x=>target.prepare(x.sql)));
}
async function runtime(t){
 const seed=setupContinuity();
 const consented=await consent(seed.env,await startFlow(seed.env));assert.equal(consented.status,302);
 const issued=await exchange(seed.env,new URL(consented.headers.get('location')).searchParams.get('code'));
 assert.equal(issued.status,200);
 const f={tokens:issued.body,persist:mkdtempSync(join(tmpdir(),'axiom-refresh-')),executions:0};
 const bindings={CUSTOMER_IDENTITY_ISSUER:seed.env.CUSTOMER_IDENTITY_ISSUER,OAUTH_IDENTITY_ISSUER:seed.env.OAUTH_IDENTITY_ISSUER,
  OAUTH_KEYLESS_QUALIFIED:'qualified_private_binding',MCP_CANONICAL_QUALIFIED:'qualified_private_binding'};
 f.boot=async()=>{
  f.mf=new Miniflare({cf:false,host:'127.0.0.1',modules:true,modulesRoot:root,d1Persist:f.persist,
   scriptPath:fileURLToPath(new URL('fixtures/gate4_refresh_ingress.mjs',import.meta.url)),compatibilityDate:'2026-07-01',bindings,
   d1Databases:{AXIOM_DB:'local-only-refresh-oauth',CUSTOMER_DB:'local-only-refresh-canonical'},
   serviceBindings:{MCP_CORE:async request=>{f.executions++;const m=await request.json();return Response.json({jsonrpc:'2.0',id:m.id,
    result:{content:[{type:'text',text:'SYNTHETIC_LOCAL_EXECUTION'}],structuredContent:{synthetic:true},isError:false}});}},
   outboundService:()=>{throw Error('EXTERNAL_EGRESS_NOT_ADMITTED');}});
  await f.mf.ready;f.worker=await f.mf.getWorker();f.db=await f.mf.getD1Database('AXIOM_DB');
 };
 t.after(async()=>{await f.mf?.dispose();seed.close();rmSync(f.persist,{recursive:true,force:true});});
 await f.boot();await install(f.db,seed.db);await install(await f.mf.getD1Database('CUSTOMER_DB'),seed.portal);
 f.refresh=(token=f.tokens.refresh_token)=>f.worker.fetch('https://auth.mftintelligence.com/oauth/token',{method:'POST',
  body:new URLSearchParams({grant_type:'refresh_token',client_id:'chatgpt-client',resource:'https://mcp.mftintelligence.com',refresh_token:token})});
 f.userinfo=(token=f.tokens.access_token)=>f.worker.fetch('https://auth.mftintelligence.com/oauth/userinfo',{headers:{authorization:'Bearer '+token}});
 f.mcp=(token=f.tokens.access_token)=>f.worker.fetch('https://mcp.mftintelligence.com/mcp',{method:'POST',
  headers:{authorization:'Bearer '+token,'content-type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/call',
   params:{name:'musitu_axiom_execute',arguments:{operation:'arithmetic.evaluate',args:{expression:'40+2'}}}})});
 return f;
}
async function noNewCredentials(f){
 assert.equal((await f.db.prepare('SELECT count(*) n FROM api_keys').first()).n,1);
 assert.equal((await f.db.prepare('SELECT count(*) n FROM oauth_access_tokens').first()).n,1);
 assert.equal((await f.db.prepare('SELECT count(*) n FROM oauth_refresh_tokens').first()).n,1);
}

test('workerd: atomic refresh issues usable replacement and retires old credentials',{timeout:30000},async t=>{
 const f=await runtime(t),r=await f.refresh();assert.equal(r.status,200);const next=await r.json();
 assert.equal((await f.userinfo(next.access_token)).status,200);
 assert.equal((await f.mcp(next.access_token)).status,200);assert.equal(f.executions,1);
 assert.equal((await f.userinfo()).status,401);assert.equal((await f.refresh()).status,400);
});
for(const [label,sql] of [
 ['revoked status',"UPDATE api_keys SET status='revoked',revoked_at=CURRENT_TIMESTAMP"],
 ['revocation timestamp',"UPDATE api_keys SET revoked_at=CURRENT_TIMESTAMP"]
])test('workerd: '+label+' denies refresh and protected MCP execution',{timeout:30000},async t=>{
 const f=await runtime(t);await f.db.prepare(sql).run();
 assert.equal((await f.refresh()).status,400);await noNewCredentials(f);
 const denied=await f.mcp(),body=await denied.json();assert(body.error||body.result?.isError);assert.equal(f.executions,0);
});
test('workerd: persisted revocation denies old refresh after runtime restart',{timeout:30000},async t=>{
 const f=await runtime(t);await f.db.prepare("UPDATE api_keys SET status='revoked',revoked_at=CURRENT_TIMESTAMP").run();
 await f.mf.dispose();await f.boot();assert.equal((await f.refresh()).status,400);
 assert.equal((await f.userinfo()).status,401);await noNewCredentials(f);
});
test('workerd: issuance failure rolls back retirement and supports a later valid refresh',{timeout:30000},async t=>{
 const f=await runtime(t);
 await f.db.prepare("CREATE TRIGGER fail_refresh_insert BEFORE INSERT ON oauth_refresh_tokens BEGIN SELECT RAISE(ABORT,'synthetic_issuance_failure'); END").run();
 assert.equal((await f.refresh()).status,400);assert.equal((await f.userinfo()).status,200);
 assert.equal((await f.db.prepare('SELECT revoked_at FROM oauth_refresh_tokens').first()).revoked_at,null);
 await noNewCredentials(f);await f.mf.dispose();await f.boot();
 assert.equal((await f.userinfo()).status,200);await f.db.prepare('DROP TRIGGER fail_refresh_insert').run();
 assert.equal((await f.refresh()).status,200);
});
test('workerd: two concurrent refresh requests commit exactly one replacement',{timeout:30000},async t=>{
 const f=await runtime(t),results=await Promise.all([f.refresh(),f.refresh()]);
 assert.deepEqual(results.map(r=>r.status).sort(),[200,400]);
 const next=await results.find(r=>r.status===200).json();assert.equal((await f.userinfo(next.access_token)).status,200);
 assert.equal((await f.db.prepare('SELECT count(*) n FROM api_keys').first()).n,2);
 assert.equal((await f.refresh()).status,400);
});
