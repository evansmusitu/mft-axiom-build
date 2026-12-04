// NOT_RELEASE. Fresh-account authority only: the signed signup session, durable
// explicit-signup reservation and canonical proof must all name the same UUID.
// This path cannot import legacy ownership decisions or match accounts by email.
import {sha256} from '../customer_frontier/customer_control_plane/identity_session.mjs';
import {ZITADEL_STAGING} from '../customer_frontier/customer_control_plane/new_customer_idp_tokens_candidate.mjs';
const deny=()=>{throw Error('new_signup_authority_denied');};
const uuid=x=>typeof x==='string'&&/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(x);
const hex=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
export async function newSignupOAuthAuthority(env,hash,now,{requireOAuthLink=false}={}){
 if(!hex(hash)||!Number.isSafeInteger(now))deny();
 const s=await env.IDP_SESSION_DB.prepare(`SELECT s.* FROM customer_signup_sessions_v1 s
 JOIN customer_signup_flows_v1 f ON f.state_hash=s.flow_hash
 WHERE s.session_hash=? AND s.status='active' AND f.status='complete'
 AND s.created_at_ms<=? AND s.expires_at_ms>? AND s.auth_time_ms<=?`).bind(hash,now,now,now).first();
 if(!s||s.issuer!==ZITADEL_STAGING.issuer||!s.subject||s.expires_at_ms-s.auth_time_ms>300000||now-s.auth_time_ms>300000)deny();
 return {...await signupAccount(env,s,now,requireOAuthLink),session:s};
}
async function signupAccount(env,s,now,requireOAuthLink){
 const r=await env.CUSTOMER_DB.prepare(`SELECT * FROM customer_signup_reservations_v1
 WHERE issuer=? AND subject=? AND status='active'`).bind(s.issuer,s.subject).first();
 if(!r||!uuid(r.customer_id)||!uuid(r.identity_id)||!uuid(r.tenant_id)||(s.verified_email!==undefined&&s.verified_email!==r.email)||
  !Number.isSafeInteger(r.created_at_ms)||r.created_at_ms>now||Date.parse(r.created_at)!==r.created_at_ms)deny();
 const rows=await env.CUSTOMER_DB.prepare(`SELECT l.*,i.issuer,i.external_sub,m.role FROM canonical_customer_links l
 JOIN identities i ON i.id=l.identity_id JOIN memberships m ON m.identity_id=i.id AND m.tenant_id=l.tenant_id
 JOIN tenants t ON t.id=m.tenant_id WHERE i.issuer=? AND i.external_sub=?
 AND l.status='active' AND m.status='active' AND t.status='active'`).bind(s.issuer,s.subject).all();
 if(rows.results?.length!==1)deny();const c=rows.results[0];
 const proof=await sha256(JSON.stringify(['axiom-new-account-consent-20261203-v1',r.issuer,r.subject,r.customer_id,r.tenant_id,r.proof_id,r.consent_id,r.created_at]));
 if(c.identity_id!==r.identity_id||c.customer_id!==r.customer_id||c.tenant_id!==r.tenant_id||c.link_kind!=='fresh'||c.role!=='owner'||
  c.authority_subject!=='new-customer-consent-20261203'||c.proof_id!==r.proof_id||c.consent_id!==r.consent_id||c.proof_sha256!==proof)deny();
 const customer=await env.AXIOM_DB.prepare('SELECT id,email,status,created_at FROM customers WHERE id=?').bind(r.customer_id).first();
 if(!customer||customer.status!=='active'||customer.email!==r.email||customer.created_at!==r.created_at)deny();
 const subhash=await sha256(s.issuer+'\n'+s.subject);
 const witness=await sha256(JSON.stringify(['axiom-new-signup-oauth-authority-v1',s.issuer,subhash,r.identity_id,r.customer_id,r.tenant_id,proof,r.created_at]));
 const links=await env.AXIOM_DB.prepare(`SELECT * FROM oauth_identity_links
 WHERE (issuer=? AND subject_sha256=?) OR customer_id=?`).bind(s.issuer,subhash,r.customer_id).all();
 if(links.results?.length>1)deny();const link=links.results?.[0];
 if(link&&(link.state!=='active'||link.issuer!==s.issuer||link.subject_sha256!==subhash||link.customer_id!==r.customer_id||link.tenant_id!==r.tenant_id||link.witness_sha256!==witness))deny();
 if(requireOAuthLink&&!link)deny();
 const mapping=await sha256(JSON.stringify(['axiom-new-signup-handoff-mapping-v1',witness,proof,r.customer_id,r.tenant_id]));
 return {tenant:r.tenant_id,mapping,customer:r.customer_id,subject_sha256:subhash,witness,reservation:r,linked:Boolean(link)};
}
// Long-lived OAuth grants outlive the five-minute website login. Recheck the
// durable account authority on refresh/UserInfo without requiring that cookie.
export async function assertNewSignupOAuthLink(env,link){
 if(env.OAUTH_NEW_SIGNUP_QUALIFIED!=='qualified_private_binding')deny();
 const r=await env.CUSTOMER_DB.prepare('SELECT issuer,subject FROM customer_signup_reservations_v1 WHERE customer_id=? AND tenant_id=? AND status=\'active\'')
  .bind(link.customer_id,link.tenant_id).first();
 if(!r||r.issuer!==link.issuer||r.issuer!==ZITADEL_STAGING.issuer)deny();
 const p=await signupAccount(env,r,Date.now(),true);
 if(p.subject_sha256!==link.subject_sha256||p.customer!==link.customer_id||p.tenant!==link.tenant_id)deny();
 return p;
}
// Called only after same-origin POST consent, session/CSRF and handoff binding.
// A cross-database failure may leave this immutable mapping, never a code/token.
// Its witness is explicitly a fresh-signup receipt, not an independent decision.
export async function consentNewSignupOAuthLink(env,hash,now){
 const p=await newSignupOAuthAuthority(env,hash,now),r=p.reservation;
 if(!p.linked){
  try{await env.AXIOM_DB.batch([
   env.AXIOM_DB.prepare(`INSERT INTO oauth_identity_links(issuer,subject_sha256,tenant_id,customer_id,witness_sha256)
    SELECT ?,?,?,?,? FROM customers WHERE id=? AND email=? AND created_at=? AND status='active'`)
    .bind(p.session.issuer,p.subject_sha256,p.tenant,p.customer,p.witness,p.customer,r.email,r.created_at),
   env.AXIOM_DB.prepare(`INSERT INTO oauth_identity_claims(customer_id,email_verified_at,created_at,updated_at)
    SELECT ?,?,?,? WHERE EXISTS(SELECT 1 FROM oauth_identity_links l JOIN customers c ON c.id=l.customer_id
    WHERE l.issuer=? AND l.subject_sha256=? AND l.customer_id=? AND l.tenant_id=? AND l.witness_sha256=? AND l.state='active'
    AND c.status='active' AND c.email=? AND c.created_at=?) AND NOT EXISTS(SELECT 1 FROM oauth_identity_claims WHERE customer_id=?)`)
    .bind(p.customer,new Date(now).toISOString(),new Date(now).toISOString(),new Date(now).toISOString(),p.session.issuer,p.subject_sha256,p.customer,p.tenant,p.witness,r.email,r.created_at,p.customer)
  ]);}catch{
   // Only an identical, still-active first-writer mapping may be resumed.
   await newSignupOAuthAuthority(env,hash,now,{requireOAuthLink:true});
  }
 }
 return newSignupOAuthAuthority(env,hash,now,{requireOAuthLink:true});
}
