// Only the new-account cohort is routed here. The retained legacy Worker,
// account rows and credentials are not edited or imported.
import {newCustomerPage,NEW_CUSTOMER_ORIGIN as ORIGIN} from '../customer_control_plane/new_customer_accounts_candidate.mjs';
import {ZITADEL_STAGING as IDP} from '../customer_control_plane/new_customer_idp_tokens_candidate.mjs';
import {oauthHandoffRoute} from '../customer_control_plane/oauth_handoff_frontdoor_candidate.mjs';
const allowed=new Set(['/auth/start','/auth/callback','/auth/logout','/account/setup','/account','/v1/customer/identity']);
const closed=()=>Response.json({ok:false,error:'new_account_service_unavailable',release_qualified:false},{status:503,headers:{'cache-control':'no-store','referrer-policy':'no-referrer'}});
function handoffResume(location){
 try{const u=new URL(location);return u.origin===ORIGIN&&!u.username&&!u.password&&!u.hash&&u.pathname==='/auth/oauth/authorize'&&
  u.searchParams.size===1&&u.searchParams.getAll('handoff').length===1&&/^[A-Za-z0-9_-]{43}$/.test(u.searchParams.get('handoff'));}catch{return false;}
}
function authorization(location,intent){
 let u;try{u=new URL(location);}catch{return false;}
 const keys=['client_id','redirect_uri','response_type','scope','state','nonce','code_challenge','code_challenge_method','max_age','prompt'];
 return u.origin===IDP.issuer&&u.pathname==='/oauth/v2/authorize'&&!u.hash&&!u.username&&!u.password&&u.searchParams.size===10&&keys.every(k=>u.searchParams.getAll(k).length===1)&&
  u.searchParams.get('client_id')===IDP.client_id&&u.searchParams.get('redirect_uri')===IDP.redirect_uri&&u.searchParams.get('response_type')==='code'&&
  u.searchParams.get('scope')==='openid email urn:zitadel:iam:org:id:'+IDP.organization_id&&u.searchParams.get('max_age')==='300'&&
  u.searchParams.get('prompt')===(intent==='register'?'create':'login')&&u.searchParams.get('code_challenge_method')==='S256'&&
  ['state','nonce','code_challenge'].every(k=>/^[A-Za-z0-9_-]{43}$/.test(u.searchParams.get(k)));
}
export default {async fetch(request,env){
 const u=new URL(request.url);if(u.origin!==ORIGIN)return new Response(null,{status:404});
 if(u.pathname==='/'&&request.method==='GET'&&!u.search)return newCustomerPage('Welcome to MUSITU AXIOM','<p>Create your account with a verified email and secure sign-in.</p><p><a href="/auth/start?intent=register">Create account</a></p><p>Already created a new AXIOM account? <a href="/auth/start?intent=login">Sign in</a></p>');
 if(u.pathname==='/_health'&&request.method==='GET'&&!u.search)return Response.json({ok:true,cohort:'new_accounts_20261203',release_qualified:false},{headers:{'cache-control':'no-store'}});
 if(u.pathname==='/auth/oauth/authorize'){
  if(env.NEW_CUSTOMER_ROUTE_ADMITTED!=='qualified_private_binding')return closed();
  return oauthHandoffRoute(request,env);
 }
 if(!allowed.has(u.pathname))return closed();
 if(env.NEW_CUSTOMER_ROUTE_ADMITTED!=='qualified_private_binding'||typeof env.NEW_CUSTOMER_BROWSER?.fetch!=='function')return closed();
 try{
  const r=await env.NEW_CUSTOMER_BROWSER.fetch(new Request(request,{redirect:'manual'}));
  if(![200,303,400,401,403,404,405,409,503].includes(r.status))return closed();
  const location=r.headers.get('location');
  if(r.status===303){if(u.pathname==='/auth/start'?!authorization(location,u.searchParams.get('intent')):
   ![ORIGIN+'/',ORIGIN+'/account/setup',ORIGIN+'/account',ORIGIN+'/auth/start?intent=login'].includes(location)&&
   !(u.pathname==='/auth/callback'&&handoffResume(location)))return closed();}
  else if(location)return closed();
  const cookies=r.headers.getSetCookie(),names=new Set();if(cookies.length>2)return closed();
  for(const c of cookies){const m=/^(__Host-axiom_signup(?:_flow|_csrf)?)=([A-Za-z0-9_-]{43}|); Path=\/; Secure; HttpOnly; SameSite=(Lax|Strict); Max-Age=(0|[1-9][0-9]{0,2})$/.exec(c);
   if(!m||names.has(m[1])||Number(m[4])>(m[1]==='__Host-axiom_signup_flow'?900:300)||(m[4]==='0')===(m[2].length>0)||m[3]!== (m[1]==='__Host-axiom_signup_csrf'?'Strict':'Lax'))return closed();names.add(m[1]);}
  if(u.pathname==='/auth/start'&&r.status===303&&(!names.has('__Host-axiom_signup_flow')||cookies.length!==1))return closed();
  if(u.pathname==='/auth/callback'&&r.status===303&&(!names.has('__Host-axiom_signup')||!names.has('__Host-axiom_signup_flow')))return closed();
  const headers=new Headers({'cache-control':'no-store','pragma':'no-cache','referrer-policy':'no-referrer','x-content-type-options':'nosniff'});
  for(const c of cookies)headers.append('set-cookie',c);
  if(r.status===303){headers.set('location',location);return new Response(null,{status:303,headers});}
  if(u.pathname==='/auth/callback'&&r.status===400){const result=newCustomerPage('Sign-in could not be completed','<p>The sign-in window may have expired. Start again when you are ready and complete verification in the same browser.</p><p><a href="/auth/start?intent=login">Start a new sign-in</a></p>',{status:400});for(const c of cookies)result.headers.append('set-cookie',c);return result;}
  const type=r.headers.get('content-type');if(!['text/html; charset=utf-8','application/json'].includes(type))return closed();
  // Native form POSTs under no-referrer send Origin: null. Preserve the exact
  // same-origin Origin required by setup/logout without disclosing a referrer
  // to another origin. All other responses retain no-referrer.
  if(request.method==='GET'&&r.status===200&&type==='text/html; charset=utf-8'&&['/account/setup','/account'].includes(u.pathname))headers.set('referrer-policy','same-origin');
  headers.set('content-type',type);headers.set('content-security-policy',"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'");
  return new Response(r.body,{status:r.status,headers});
 }catch{return closed();}
}};
