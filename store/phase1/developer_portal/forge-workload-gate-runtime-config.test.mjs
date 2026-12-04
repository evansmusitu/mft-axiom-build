import test from 'node:test';
import assert from 'node:assert/strict';
import {generateKeyPairSync} from 'node:crypto';
import {mkdtemp,writeFile,chmod,symlink,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {loadForgeMetadataStageConfig} from './forge-workload-gate-runtime-config.mjs';
async function fixture(fn){
 const root=await mkdtemp(join(tmpdir(),'forge-stage-'));await chmod(root,0o700);
 const keys=generateKeyPairSync('ed25519'),privateKey=keys.privateKey.export({type:'pkcs8',format:'pem'}),publicKey=keys.publicKey.export({type:'spki',format:'pem'});
 const keyPath=join(root,'private.pem'),publicPath=join(root,'public.json');
 await writeFile(keyPath,privateKey,{mode:0o600});await writeFile(publicPath,JSON.stringify({'fixture-stage-key':publicKey}),{mode:0o600});
 const env={FORGE_STAGE_MODE:'private-metadata-stage',FORGE_STAGE_ENABLED:'true',FORGE_STAGE_ARTIFACT_ENABLED:'false',FORGE_STAGE_REVIEW_ENABLED:'false',
 FORGE_STAGE_ORIGIN:'https://store-qualification.mftintelligence.com',FORGE_STAGE_PORT:'8080',
 FORGE_STAGE_DATABASE_HOST:'ep-fixture.us-east-2.aws.neon.tech',FORGE_STAGE_DATABASE_NAME:'store_forge_stage',
 FORGE_STAGE_DATABASE_LOGIN:'store_forge_metadata_gateway',FORGE_STAGE_DATABASE_URL:'postgresql://store_forge_metadata_gateway:disposable-fixture@ep-fixture.us-east-2.aws.neon.tech/store_forge_stage?sslmode=verify-full',
 FORGE_STAGE_ENVIRONMENT_NODE_ID:'EN_fixture_identity',FORGE_STAGE_WORKLOAD_AUDIENCE:'urn:musitu:store:forge:stage-fixture',FORGE_STAGE_ACCESS_ISSUER:'urn:musitu:store:forge:stage-access-fixture',
 FORGE_STAGE_ACCESS_AUDIENCE:'urn:musitu:store:forge:metadata-fixture',FORGE_STAGE_ACCESS_KEY_ID:'fixture-stage-key',
 FORGE_STAGE_ACCESS_PRIVATE_KEY_FILE:keyPath,FORGE_STAGE_ACCESS_PUBLIC_KEYS_FILE:publicPath};
 try{return await fn({env,keyPath,publicPath,root,privateKey,publicKey});}finally{await rm(root,{recursive:true,force:true});}
}
test('stage loader requires explicit disabled binary/review, owned origin, TLS-bound database and private keys',async()=>fixture(async({env,privateKey,publicKey})=>{
 const c=await loadForgeMetadataStageConfig(env);
 assert.equal(c.port,8080);assert.equal(c.runtime.enabled,true);assert.equal(c.runtime.origin,env.FORGE_STAGE_ORIGIN);
 assert.equal(c.runtime.databaseLogin,env.FORGE_STAGE_DATABASE_LOGIN);assert.equal(c.runtime.databaseName,env.FORGE_STAGE_DATABASE_NAME);
 assert.equal(c.runtime.workload.environmentNodeId,'EN_fixture_identity');assert.equal(c.runtime.workload.subject,'repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store');
 assert.equal(c.runtime.access.privateKey,privateKey);assert.equal(c.runtime.access.publicKeys['fixture-stage-key'],publicKey);
 assert.equal(c.pool.connectionString,env.FORGE_STAGE_DATABASE_URL);assert.equal(c.pool.ssl.rejectUnauthorized,true);
 assert.equal(c.pool.max,4);assert.ok(c.pool.statement_timeout<=5000);assert.ok(c.pool.connectionTimeoutMillis<=5000);
}));
test('stage loader rejects any implicit activation, unsafe database host, insecure TLS and invalid public origin',async()=>fixture(async({env})=>{
 for(const change of [
  {FORGE_STAGE_ENVIRONMENT_NODE_ID:undefined},{FORGE_STAGE_ENABLED:undefined},{FORGE_STAGE_MODE:'production'},{FORGE_STAGE_ARTIFACT_ENABLED:'true'},{FORGE_STAGE_REVIEW_ENABLED:undefined},
  {FORGE_STAGE_ORIGIN:'http://store-qualification.mftintelligence.com'},{FORGE_STAGE_ORIGIN:'https://other.example'},
  {FORGE_STAGE_DATABASE_URL:env.FORGE_STAGE_DATABASE_URL.replace('verify-full','require')},
  {FORGE_STAGE_DATABASE_URL:env.FORGE_STAGE_DATABASE_URL.replace('ep-fixture','ep-other')},
  {FORGE_STAGE_DATABASE_URL:env.FORGE_STAGE_DATABASE_URL+'&options=evil'},
  {FORGE_STAGE_DATABASE_URL:env.FORGE_STAGE_DATABASE_URL.replace('store_forge_metadata_gateway','postgres')},
  {FORGE_STAGE_ACCESS_AUDIENCE:env.FORGE_STAGE_WORKLOAD_AUDIENCE},{FORGE_STAGE_PORT:'0'}])
  await assert.rejects(loadForgeMetadataStageConfig({...env,...change}),/metadata_stage_configuration_denied/);
}));
test('stage loader rejects public private-key permissions, symlinks and untrusted key-set file',async()=>fixture(async({env,keyPath,publicPath,root})=>{
 await chmod(keyPath,0o644);
 await assert.rejects(loadForgeMetadataStageConfig(env),/metadata_stage_configuration_denied/);
 await chmod(keyPath,0o600);
 const link=join(root,'link.pem');await symlink(keyPath,link);
 await assert.rejects(loadForgeMetadataStageConfig({...env,FORGE_STAGE_ACCESS_PRIVATE_KEY_FILE:link}),/metadata_stage_configuration_denied/);
 await chmod(publicPath,0o666);
 await assert.rejects(loadForgeMetadataStageConfig(env),/metadata_stage_configuration_denied/);
 await chmod(publicPath,0o600);await writeFile(publicPath,JSON.stringify({'fixture-stage-key':42}));
 await assert.rejects(loadForgeMetadataStageConfig(env),/metadata_stage_configuration_denied/);
}));
