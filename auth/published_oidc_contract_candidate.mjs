// Preserves the deployed 8ba0dbc1b6dd1533c6c26bff23991429e03a71a5 OIDC
// subject/kid/claims and Android HTTP-200 callback contract. No key generation.
const KID='musitu_oidc_rs256_20260909';
export const publishedOidc=c=>c.keylessEnv?.OAUTH_OIDC_COMPATIBILITY==='published_20260909';
const sha=async s=>[...new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(s)))].map(x=>x.toString(16).padStart(2,'0')).join('');
const b64=x=>btoa(String.fromCharCode(...x)).replaceAll('+','-').replaceAll('/','_').replace(/=+$/,'');
const encoded=x=>b64(new TextEncoder().encode(JSON.stringify(x)));
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export function oidcMetadata(c){return {issuer:c.issuer,authorization_endpoint:c.issuer+'/oauth/authorize',token_endpoint:c.issuer+'/oauth/token',
 registration_endpoint:c.issuer+'/oauth/register',revocation_endpoint:c.issuer+'/oauth/revoke',userinfo_endpoint:c.issuer+'/oauth/userinfo',jwks_uri:c.issuer+'/.well-known/jwks.json',
 response_types_supported:['code'],grant_types_supported:['authorization_code','refresh_token'],token_endpoint_auth_methods_supported:['none'],code_challenge_methods_supported:['S256'],
 scopes_supported:['axiom.execute','billing.read','billing.write','openid','email'],subject_types_supported:['public'],id_token_signing_alg_values_supported:['RS256'],
 claims_supported:['iss','sub','aud','exp','iat','nonce','email','email_verified'],client_id_metadata_document_supported:false};}
export async function existingJwks(c){
 const rows=await c.db.prepare('SELECT public_jwk_json FROM oauth_oidc_signing_keys WHERE retired_at IS NULL ORDER BY created_at DESC').all(),keys=[];
 for(const r of rows.results||[]){const k=JSON.parse(r.public_jwk_json);if(k.kty==='RSA'&&k.kid&&k.n&&k.e&&k.alg==='RS256')keys.push({kty:'RSA',kid:k.kid,n:k.n,e:k.e,alg:'RS256',use:'sig'});}
 if(!keys.some(k=>k.kid===KID))throw Error('jwks_unavailable');return {keys};
}
export async function signExistingIdToken(c,row,clientId,scope,nonce=''){
 const scopes=new Set(scope.split(' '));if(!scopes.has('openid'))return '';
 const identity=await c.db.prepare(`SELECT c.email,i.email_verified_at FROM customers c LEFT JOIN oauth_identity_claims i ON i.customer_id=c.id
 WHERE c.id=? AND c.status='active'`).bind(row.customer_id).first();
 const signing=await c.db.prepare(`SELECT kid,private_jwk_json,alg FROM oauth_oidc_signing_keys WHERE kid=? AND retired_at IS NULL`).bind(KID).first();
 if(!identity||!signing||signing.alg!=='RS256')throw Error('oidc_identity_or_key_unavailable');
 const key=await crypto.subtle.importKey('jwk',JSON.parse(signing.private_jwk_json),{name:'RSASSA-PKCS1-v1_5',hash:'SHA-256'},false,['sign']);
 const now=Math.floor(Date.now()/1000),p={iss:c.issuer,sub:await sha(c.issuer+'\n'+row.customer_id),aud:clientId,exp:now+3600,iat:now};
 if(nonce)p.nonce=nonce;if(scopes.has('email')){p.email=String(identity.email||'');p.email_verified=Boolean(p.email&&identity.email_verified_at);}
 const message=encoded({alg:'RS256',typ:'JWT',kid:KID})+'.'+encoded(p),sig=await crypto.subtle.sign('RSASSA-PKCS1-v1_5',key,new TextEncoder().encode(message));
 return message+'.'+b64(new Uint8Array(sig));
}
export function publishedCallbackResponse(url,cookie){
 const u=new URL(url);if(u.origin!=='https://chatgpt.com'||u.username||u.password||u.hash||!(u.pathname.startsWith('/connector/oauth/')||u.pathname==='/connector_platform_oauth_redirect'))throw Error('invalid_callback');
 const h=esc(u.href),js=JSON.stringify(u.href).replaceAll('<','\\u003c').replaceAll('>','\\u003e').replaceAll('&','\\u0026');
 return new Response(`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="0;url=${h}"><title>Returning to ChatGPT</title></head><body><main><h1>Authorization approved</h1><p>Returning to ChatGPT…</p><a data-oauth-callback="${h}" href="${h}" rel="noreferrer">Continue to ChatGPT</a></main><script>window.location.replace(${js});</script></body></html>`,
  {status:200,headers:{'content-type':'text/html; charset=utf-8','cache-control':'no-store','pragma':'no-cache','referrer-policy':'no-referrer','x-content-type-options':'nosniff',
   'content-security-policy':"default-src 'none'; script-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",'set-cookie':cookie}});
}
