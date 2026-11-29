// Staging identity sign-in only. Customer APIs and OAuth handoff remain closed.
import {stagingIdentityRoute} from '../customer_control_plane/staging_identity_frontdoor.mjs';
const ORIGIN='https://axiom-customer-staging.mftintelligence.com';
const json=(body,status=200)=>new Response(JSON.stringify(body),{status,headers:{'content-type':'application/json','cache-control':'no-store','referrer-policy':'no-referrer','x-content-type-options':'nosniff'}});
function page(completed=false,cookies=[]){
 const nonce=btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(18))));
 const title=completed?'Identity sign-in complete':'Sign in to MUSITU Axiom';
 const content=completed?'<p>Your identity was verified. Ownership of your Axiom account must still be verified before account access is enabled.</p>':'<p>Continue with your existing identity account.</p><a href="/auth/start">Sign in</a>';
 const html='<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+title+'</title></head><body><main><h1>'+title+'</h1>'+content+'</main>'+(completed?'<script nonce="'+nonce+'">history.replaceState(null,"","/")</script>':'')+'</body></html>';
 const headers=new Headers({'content-type':'text/html; charset=utf-8','cache-control':'no-store','pragma':'no-cache','referrer-policy':'no-referrer','x-content-type-options':'nosniff','content-security-policy':"default-src 'none'; script-src 'nonce-"+nonce+"'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"});
 for(const cookie of cookies)headers.append('set-cookie',cookie);
 return new Response(html,{status:200,headers});
}
export default {async fetch(request,env){
 const url=new URL(request.url);
 if(url.origin!==ORIGIN)return json({ok:false,error:'not_found'},404);
 const result=await stagingIdentityRoute(request,env);
 if(result){
  // The reviewed adapter has already validated the private broker's redirect
  // and exact host-only cookies. Never infer success from query parameters.
  if(url.pathname==='/auth/callback'&&result.status===303&&result.headers.get('location')===ORIGIN+'/'){
   return page(true,result.headers.getSetCookie());
  }
  return result;
 }
 if(url.pathname==='/'&&request.method==='GET')return page();
 if(url.pathname==='/_health'&&request.method==='GET')return json({ok:true,stage:'identity_signin_test',identity_live_qualified:false,customer_ownership_qualified:false,oauth_upgrade_qualified:false,release_qualified:false});
 return json({ok:false,error:'account_ownership_not_qualified',release_qualified:false},503);
}};
