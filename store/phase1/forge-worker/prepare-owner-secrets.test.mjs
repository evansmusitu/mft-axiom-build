import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,mkdirSync,readFileSync,statSync,rmSync,symlinkSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createPrivateKey,createPublicKey} from 'node:crypto';
import {prepareOwnerBundle} from './prepare-owner-secrets.mjs';
test('fresh operator bundle is owner-only, correct keypair, fixed restricted database, no overwrite',()=>{
 const root=mkdtempSync(join(tmpdir(),'forge-owner-fixture-'));
 try{
  const dest=join(root,'new');
  assert.deepEqual(prepareOwnerBundle(dest),{bundleCreated:true});
  const file=join(dest,'worker-secrets.json');
  assert.equal(statSync(dest).mode&0o077,0);assert.equal(statSync(file).mode&0o077,0);
  const doc=JSON.parse(readFileSync(file,'utf8')),url=new URL(doc.FORGE_STAGE_DATABASE_URL);
  assert.equal(url.username,'store_forge_host_login');assert.equal(url.pathname,'/musitu_forge_private_admission');assert.equal(url.searchParams.get('sslmode'),'verify-full');assert.equal(url.password.length,64);
  const key=createPrivateKey(doc.FORGE_STAGE_ACCESS_PRIVATE_KEY);assert.equal(key.asymmetricKeyType,'ed25519');
  const pem=JSON.parse(doc.FORGE_STAGE_ACCESS_PUBLIC_KEYS)[doc.FORGE_STAGE_ACCESS_KEY_ID];
  assert.deepEqual(createPublicKey(key).export({type:'spki',format:'der'}),createPublicKey(pem).export({type:'spki',format:'der'}));
  assert.throws(()=>prepareOwnerBundle(dest),/owner_custody_denied/);
  assert.equal(JSON.parse(readFileSync(join(dest,'public-key.json'),'utf8')).publicKey,pem);
 }finally{rmSync(root,{recursive:true,force:true});}
});
test('reject relative, world accessible, symlink and repository-contained destinations',()=>{
 const root=mkdtempSync(join(tmpdir(),'forge-owner-fixture-'));
 try{
  assert.throws(()=>prepareOwnerBundle('relative'),/owner_custody_denied/);
  const pub=join(root,'public');mkdirSync(pub,{mode:0o755});assert.throws(()=>prepareOwnerBundle(join(pub,'new')),/owner_custody_denied/);
  const target=join(root,'target');mkdirSync(target,{mode:0o700});const link=join(root,'link');symlinkSync(target,link);
  assert.throws(()=>prepareOwnerBundle(join(link,'new')),/owner_custody_denied/);
  mkdirSync(join(root,'.git'),{mode:0o700});assert.throws(()=>prepareOwnerBundle(join(root,'new')),/owner_custody_denied/);
 }finally{rmSync(root,{recursive:true,force:true});}
});
