// Reuse the exact deployed identity ingress. Only the separately admitted account
// browser is added; production OAuth and general customer APIs stay closed.
import identityIngress from './owner_login_stage_frontdoor_candidate.mjs';
const ORIGIN='https://axiom-customer-staging.mftintelligence.com';
const paths=new Set(['/account','/account/link','/v1/customer/identity']);
const closed=()=>Response.json({ok:false,error:'account_link_not_available',release_qualified:false},{status:503,headers:{'cache-control':'no-store','referrer-policy':'no-referrer'}});
export default {async fetch(request,env){
 const url=new URL(request.url);
 if(url.origin!==ORIGIN)return Response.json({ok:false},{status:404});
 const admitted=env.CUSTOMER_LINK_ROUTE_ADMITTED==='qualified_private_binding'&&typeof env.CUSTOMER_ACCOUNT_LINK_BROWSER?.fetch==='function';
 if(paths.has(url.pathname)){
  if(!admitted)return closed();
  try{
   const r=await env.CUSTOMER_ACCOUNT_LINK_BROWSER.fetch(request);
   if(![200,303,400,401,403,404,405,409,503].includes(r.status))return closed();
   const location=r.headers.get('location');
   if(r.status===303&&![ORIGIN+'/auth/start',ORIGIN+'/account'].includes(location))return closed();
   if(r.status!==303&&location)return closed();
   const cookies=r.headers.getSetCookie();if(cookies.length>1)return closed();
   for(const c of cookies){const m=/^__Host-axiom_link_csrf=([A-Za-z0-9_-]{43}|); Path=\/; Secure; HttpOnly; SameSite=Strict; Max-Age=(0|[1-9][0-9]{0,2})$/.exec(c);
    if(!m||Number(m[2])>300||(m[2]==='0')===(m[1].length>0))return closed();}
   const h=new Headers({'cache-control':'no-store','pragma':'no-cache','referrer-policy':'no-referrer','x-content-type-options':'nosniff'});
   if(r.status===303)h.set('location',location);
   else{const type=r.headers.get('content-type');if(!['text/html; charset=utf-8','application/json'].includes(type))return closed();h.set('content-type',type);
    h.set('content-security-policy',"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'");}
   for(const c of cookies)h.append('set-cookie',c);
   return new Response(r.status===303?null:r.body,{status:r.status,headers:h});
  }catch{return closed();}
 }
 const r=await identityIngress.fetch(request,env);
 if(admitted&&request.method==='GET'&&((url.pathname==='/auth/callback'&&r.status===200)||(url.pathname==='/'&&r.status===200))&&r.headers.get('content-type')?.startsWith('text/html')){
  const html=await r.text();
  const result=new Response(html.replace('</main>','<p><a href="/account/link">Continue to my Axiom account</a></p></main>'),{status:r.status,headers:r.headers});
  return result;
 }
 return r;
}};
