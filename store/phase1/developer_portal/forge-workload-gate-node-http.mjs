// Bounded metadata-only loopback ingress. A separately approved TLS reverse proxy is required.
// Binary/review routes deliberately excluded; do not bind this listener directly to the internet.
import {createServer} from 'node:http';
const ROUTE=/^\/v1\/forge\/admissions\/[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const ORIGIN=/^https:\/\/[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.mftintelligence\.com$/;
const critical=new Set(['authorization','content-type','content-encoding','content-length','transfer-encoding','host','expect']);
function deny(status){const e=Error('ingress_denied');e.status=status;return e;}
function checkedOrigin(origin){
 try{const u=new URL(origin);if(typeof origin==='string'&&ORIGIN.test(origin)&&u.origin===origin)return origin;}catch{}
 throw Error('invalid_forge_ingress');
}
function collect(req,max,signal){
 return new Promise((resolve,reject)=>{
  let size=0,done=false;const chunks=[];
  function finish(error,value){
   if(done)return;done=true;
   req.off('data',data);req.off('end',end);req.off('error',errorEvent);req.off('aborted',abort);
   signal.removeEventListener('abort',abort);
   if(error){req.pause();reject(error);}else resolve(value);
  }
  function data(chunk){size+=chunk.length;if(size>max){finish(deny(413));return;}chunks.push(chunk);}
  function end(){finish(null,Buffer.concat(chunks,size));}
  function errorEvent(){finish(deny(400));}
  function abort(){finish(deny(408));}
  req.on('data',data);req.once('end',end);req.once('error',errorEvent);req.once('aborted',abort);
  signal.addEventListener('abort',abort,{once:true});
  if(signal.aborted)abort();
 });
}
function reply(res,status,data){
 if(res.destroyed||res.writableEnded)return;
 const bytes=Buffer.from(JSON.stringify(data));
 res.writeHead(status,{'content-type':'application/json; charset=utf-8','content-length':bytes.length,'cache-control':'no-store','x-content-type-options':'nosniff','connection':'close'});
 res.end(bytes);
}
export function createForgeMetadataIngress({origin,handle,maxConcurrent=8,requestDeadlineMs=10000}={}){
 origin=checkedOrigin(origin);
 if(typeof handle!=='function'||!Number.isInteger(maxConcurrent)||maxConcurrent<1||maxConcurrent>64||
 !Number.isInteger(requestDeadlineMs)||requestDeadlineMs<100||requestDeadlineMs>30000)throw Error('invalid_forge_ingress');
 let active=0;
 const server=createServer({maxHeaderSize:16384,headersTimeout:10000,requestTimeout:30000,keepAliveTimeout:1000},async(req,res)=>{
  // No proxy/Host authority, query, normalization, encoded path, or alternative methods.
  const post=req.method==='POST'&&(req.url==='/v1/forge/token'||req.url==='/v1/forge/admissions');
  const get=req.method==='GET'&&ROUTE.test(req.url);
  const fail=status=>reply(res,status,{error:'ingress_denied'});
  if(!post&&!get){fail(404);return;}
  const seen=new Set();
  for(let i=0;i<req.rawHeaders.length;i+=2){
   const k=req.rawHeaders[i].toLowerCase();if(critical.has(k)&&seen.has(k)){fail(400);return;}seen.add(k);
  }
  const max=req.url==='/v1/forge/token'?33792:1024;
  const len=req.headers['content-length'],transfer=req.headers['transfer-encoding'],encoding=req.headers['content-encoding'];
  if(len!==undefined&&(!/^\d+$/.test(len)||Number(len)>max)){fail(413);return;}
  if(get&&((len!==undefined&&Number(len)!==0)||transfer!==undefined)){fail(400);return;}
  if(post&&(!/^application\/json(?:;\s*charset=utf-8)?$/i.test(req.headers['content-type']||'')||
    (encoding!==undefined&&encoding!=='identity'))){fail(415);return;}
  if(active>=maxConcurrent){fail(503);return;}
  active++;
  const controller=new AbortController();
  const aborted=()=>controller.abort();
  req.once('aborted',aborted);res.once('close',aborted);
  const timer=setTimeout(()=>{controller.abort();fail(408);},requestDeadlineMs);
  try{
   const bytes=post?await collect(req,max,controller.signal):undefined;
   if(controller.signal.aborted)throw deny(408);
   const headers=new Headers();
   for(const k of ['authorization','content-type','content-length'])if(typeof req.headers[k]==='string')headers.set(k,req.headers[k]);
   const request=new Request(origin+req.url,{method:req.method,headers,body:bytes,signal:controller.signal});
   const response=await handle(request);
   if(controller.signal.aborted)return;
   if(!(response instanceof Response))throw deny(503);
   const output=Buffer.from(await response.arrayBuffer());
   if(controller.signal.aborted)return;
   if(output.length>65536||!/^application\/json(?:\s*;.*)?$/i.test(response.headers.get('content-type')||''))throw deny(503);
   if(!res.destroyed&&!res.writableEnded){
    res.writeHead(response.status,{'content-type':'application/json; charset=utf-8','content-length':output.length,'cache-control':'no-store','x-content-type-options':'nosniff','connection':'close'});
    res.end(output);
   }
  }catch(e){fail([400,408,413].includes(e?.status)?e.status:503);}
  finally{clearTimeout(timer);req.off('aborted',aborted);res.off('close',aborted);active--;}
 });
 server.on('checkContinue',(_req,res)=>reply(res,417,{error:'ingress_denied'}));
 server.on('checkExpectation',(_req,res)=>reply(res,417,{error:'ingress_denied'}));
 return Object.freeze({
  async listen(port=0){
   if(!Number.isInteger(port)||port<0||port>65535)throw Error('invalid_forge_ingress');
   await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(port,'127.0.0.1',()=>{server.off('error',reject);resolve();});});
   return server.address().port;
  },
  async close(){await new Promise(resolve=>{server.close(resolve);server.closeAllConnections();});}
 });
}
