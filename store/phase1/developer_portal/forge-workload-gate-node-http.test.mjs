import test from 'node:test';
import assert from 'node:assert/strict';
import {request} from 'node:http';
import {createForgeMetadataIngress} from './forge-workload-gate-node-http.mjs';
const ORIGIN='https://store-qualification.mftintelligence.com';
function call(port,path,{method='GET',headers={},body,stall=false}={}){
 return new Promise((resolve,reject)=>{
  const req=request({host:'127.0.0.1',port,path,method,headers},res=>{
   const chunks=[];res.on('data',x=>chunks.push(x));res.on('end',()=>resolve({status:res.statusCode,headers:res.headers,body:Buffer.concat(chunks).toString()}));
  });
  req.on('error',reject);if(body!==undefined)req.write(body);
  if(stall)req.flushHeaders();else req.end();
 });
}
async function fixture(fn,extra={}){
 const calls=[];
 const handle=async req=>{calls.push({url:req.url,method:req.method,body:req.method==='POST'?await req.text():null,auth:req.headers.get('authorization')});return new Response(JSON.stringify({ok:true}),{status:200,headers:{'content-type':'application/json','cache-control':'no-store'}});};
 const ingress=createForgeMetadataIngress({origin:ORIGIN,handle,...extra});
 const port=await ingress.listen(0);
 try{return await fn(port,calls);}finally{await ingress.close();}
}
test('real metadata ingress uses fixed origin, rejects alternate raw paths and never serves binary routes',async()=>fixture(async(port,calls)=>{
 const r=await call(port,'/v1/forge/token',{method:'POST',headers:{'content-type':'application/json','host':'not-trusted.example','x-forwarded-host':'evil.example'},body:'{"assertion":"fixture"}'});
 assert.equal(r.status,200);assert.equal(r.headers['cache-control'],'no-store');
 assert.deepEqual(calls,[{url:ORIGIN+'/v1/forge/token',method:'POST',body:'{"assertion":"fixture"}',auth:null}]);
 for(const path of ['/v1/forge/../forge/token','/v1/forge/%74oken','//evil.example/v1/forge/token','/v1/forge/token?x=1','/v1/forge/admissions/12345678-1234-4234-9234-123456789abc/artifact','/v1/forge/publish']){
  const refused=await call(port,path,{method:'POST',headers:{'content-type':'application/json'},body:'{}'});assert.equal(refused.status,404,path);
 }
 assert.equal(calls.length,1);
}));
test('oversized, encoded, duplicate authorization and slow request bodies fail before handler',async()=>fixture(async(port,calls)=>{
 const bad=[
  await call(port,'/v1/forge/admissions',{method:'POST',headers:{'content-type':'application/json'},body:'x'.repeat(1025)}),
  await call(port,'/v1/forge/token',{method:'POST',headers:{'content-type':'application/json','content-encoding':'gzip'},body:'{}'}),
  await call(port,'/v1/forge/token',{method:'POST',headers:['Content-Type','application/json','Authorization','Bearer first','Authorization','Bearer second'],body:'{}'}),
  await call(port,'/v1/forge/token',{method:'POST',headers:{'content-type':'application/json','content-length':'20'},body:'{',stall:true})
 ];
 assert.deepEqual(bad.map(x=>x.status),[413,415,400,408]);assert.equal(calls.length,0);
},{requestDeadlineMs:200}));
test('concurrency limit rejects second request and returns to service after active work settles',async()=>{
 let release,entered;
 const ready=new Promise(r=>{entered=r;});
 const gate=new Promise(r=>{release=r;});
 const ingress=createForgeMetadataIngress({origin:ORIGIN,maxConcurrent:1,handle:async()=>{entered();await gate;return new Response('{}',{headers:{'content-type':'application/json'}});}});
 const port=await ingress.listen(0);
 try{
  const a=call(port,'/v1/forge/admissions/12345678-1234-4234-9234-123456789abc');
  await Promise.race([ready,a.then(()=>{throw Error('handler_not_entered');})]);
  const b=await call(port,'/v1/forge/admissions/12345678-1234-4234-9234-123456789abc');assert.equal(b.status,503);
  release();assert.equal((await a).status,200);
  assert.equal((await call(port,'/v1/forge/admissions/12345678-1234-4234-9234-123456789abc')).status,200);
 }finally{release();await ingress.close();}
});
test('ingress rejects non-owned HTTPS origins or invalid caps',()=>{
 for(const cfg of [{origin:'http://store-qualification.mftintelligence.com'},{origin:'https://store-qualification.mftintelligence.com.evil.example'},{maxConcurrent:0},{requestDeadlineMs:0}])
  assert.throws(()=>createForgeMetadataIngress({origin:ORIGIN,handle:async()=>new Response('{}'),...cfg}),/invalid_forge_ingress/);
});
