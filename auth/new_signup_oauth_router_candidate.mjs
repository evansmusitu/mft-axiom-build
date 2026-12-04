// NOT_RELEASE. Preserve the deployed issuer for existing clients/credentials.
// Only explicitly chosen website flows and their immutable linked credentials
// enter the qualified new-account path. No fallback on a private-service error.
import published from './continuity/published_oauth_20260909.mjs';
import signup from './axiom_keyless_oauth_worker_candidate.mjs';
import {readHandoffForm} from '../customer_frontier/customer_control_plane/oauth_handoff_contract_candidate.mjs';
const ORIGIN='https://auth.mftintelligence.com';
const sha=async s=>[...new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(s)))].map(x=>x.toString(16).padStart(2,'0')).join('');
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fail=(status=503)=>Response.json({error:'account_connection_unavailable'},{status,headers:{'cache-control':'no-store','referrer-policy':'no-referrer'}});
function newEnv(env){
 if(env.OAUTH_NEW_SIGNUP_QUALIFIED!=='qualified_private_binding'||env.OAUTH_OIDC_COMPATIBILITY!=='published_20260909'||
  env.OAUTH_HANDOFF_QUALIFIED!=='qualified_private_binding'||env.OAUTH_KEYLESS_QUALIFIED!=='qualified_private_binding'||
  !env.CUSTOMER_DB?.prepare||!env.OAUTH_SESSION_VERIFIER?.fetch)throw Error('new_signup_not_admitted');
 return {...env,OAUTH_REQUIRE_IDENTITY_LINK:'new_signup'};
}
async function linkedForm(request,env){
 const f=await readHandoffForm(request.clone());
 if([...f.keys()].some(k=>f.getAll(k).length!==1))throw Error('duplicate_form');
 return f;
}
export default {async fetch(request,env){
 const u=new URL(request.url);if(u.origin!==ORIGIN)return fail(404);
 try{
  if(u.pathname==='/oauth/authorize'&&request.method==='GET'){
   if(u.searchParams.getAll('account_mode').length>1)return fail(400);
   const mode=u.searchParams.get('account_mode');if(mode!==null&&!['website','account_key'].includes(mode))return fail(400);
   u.searchParams.delete('account_mode');
   if(mode==='website'){
    // ChatGPT supplies this advisory OIDC language preference. It cannot
    // choose an identity or alter consent; reject ambiguity, then ignore it.
    if(u.searchParams.getAll('ui_locales').length>1)return fail(400);
    u.searchParams.delete('ui_locales');
    return await signup.fetch(new Request(u,request),newEnv(env));
   }
   const clean=new Request(u,request);
   const r=await published.fetch(clean,env);
   if(r.status!==200||mode==='account_key')return r;
   // The original validates registration, redirect, resource and PKCE before
   // a website choice is shown. No browser-selected customer/tenant is accepted.
   const page=await r.text(),next=new URL(u);next.searchParams.set('account_mode','website');
   const marker='<form method="post" action="/oauth/authorize">';if(page.split(marker).length!==2)return fail();
   return new Response(page.replace(marker,'<p><a href="'+esc(next.href)+'">Sign in with your AXIOM website account</a></p>'+marker),{status:200,headers:r.headers});
  }
  if(u.pathname==='/oauth/authorize'&&request.method==='POST'){
   const f=await linkedForm(request,env),id=f.get('flow_id')||'';
   const route=await env.AXIOM_DB.prepare('SELECT flow_id FROM oauth_signup_flow_routes_v1 WHERE flow_id=?').bind(id).first();
   if(route||f.get('auth_mode')==='verified_handoff')return await signup.fetch(request,newEnv(env));
   return await published.fetch(request,env);
  }
  if(u.pathname==='/oauth/token'&&request.method==='POST'){
   const f=await linkedForm(request,env);let link;
   if(f.get('grant_type')==='authorization_code')link=await env.AXIOM_DB.prepare('SELECT code_hash FROM oauth_identity_code_links WHERE code_hash=?').bind(await sha(f.get('code')||'')).first();
   if(f.get('grant_type')==='refresh_token')link=await env.AXIOM_DB.prepare(`SELECT t.api_key_id FROM oauth_identity_token_links t JOIN oauth_refresh_tokens r ON r.api_key_id=t.api_key_id WHERE r.token_hash=?`).bind(await sha(f.get('refresh_token')||'')).first();
   return await (link?signup.fetch(request,newEnv(env)):published.fetch(request,env));
  }
  if(u.pathname==='/oauth/userinfo'&&['GET','POST'].includes(request.method)){
   const a=request.headers.get('authorization')||'',raw=a.startsWith('Bearer ')?a.slice(7):'';
   const link=await env.AXIOM_DB.prepare(`SELECT t.api_key_id FROM oauth_identity_token_links t JOIN oauth_access_tokens a ON a.api_key_id=t.api_key_id WHERE a.token_hash=?`).bind(await sha(raw)).first();
   return await (link?signup.fetch(request,newEnv(env)):published.fetch(request,env));
  }
  return await published.fetch(request,env);
 }catch{return fail();}
}};
