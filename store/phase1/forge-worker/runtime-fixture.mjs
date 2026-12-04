// Local workerd qualification only. No real database, credentials or issuer network.
import {createForgeWorkloadGate} from '../developer_portal/forge-workload-gate.mjs';
import {createForgeAccessAuthority} from '../developer_portal/forge-workload-gate-access.mjs';
import {createGitHubForgeKeySource} from '../developer_portal/forge-workload-gate-jwks.mjs';
import {createWorker} from './worker.mjs';
const subject='repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store';
export default {async fetch(req,env){
 try{
  const keys=JSON.parse(env.FIXTURE_JWKS);
  const source=createGitHubForgeKeySource({fetchImpl:async()=>({ok:true,status:200,redirected:false,url:'https://token.actions.githubusercontent.com/.well-known/jwks',headers:new Headers({'content-type':'application/json'}),body:new Response(JSON.stringify(keys)).body})});
  const trusted=await source(env.FIXTURE_ASSERTION);
  const consumed=new Set(),sessions=new Set();
  const gate=createForgeWorkloadGate({audience:env.FORGE_STAGE_WORKLOAD_AUDIENCE,subject,environmentNodeId:env.FORGE_STAGE_ENVIRONMENT_NODE_ID,publicKeys:trusted,
   claim:async r=>{if(consumed.has(r.replayDigest))return false;consumed.add(r.replayDigest);return true;}});
  const authority=createForgeAccessAuthority({issuer:env.FORGE_STAGE_ACCESS_ISSUER,audience:env.FORGE_STAGE_ACCESS_AUDIENCE,keyId:env.FORGE_STAGE_ACCESS_KEY_ID,privateKey:env.FORGE_STAGE_ACCESS_PRIVATE_KEY,publicKeys:JSON.parse(env.FORGE_STAGE_ACCESS_PUBLIC_KEYS),metadataOnly:true,verifyWorkload:gate,
   issue:async r=>{sessions.add(r.sessionDigest);return true;},active:async r=>sessions.has(r.sessionDigest)});
  const worker=createWorker({connect:()=>async()=>({rows:[]}),createHandler:async()=>async r=>{
   try{
    const input=await r.json();
    const token=await authority.exchange(input.assertion);
    const authenticated=await authority.authorize(token,'admissions:read');
    let replayDenied=false,artifactDenied=false;
    try{await authority.exchange(input.assertion);}catch{replayDenied=true;}
    try{await authority.authorize(token,'artifacts:upload');}catch{artifactDenied=true;}
    return Response.json({authenticated:authenticated.productId==='musitu-foundry-forge',replayDenied,artifactDenied});
   }catch{return Response.json({error:'fixture_denied'},{status:401});}
  }});
  return await worker.fetch(req,{...env,FORGE_RATE_LIMITER:{limit:async()=>({success:true})}});
 }catch{return Response.json({error:'runtime_fixture_denied'},{status:500});}
}};
