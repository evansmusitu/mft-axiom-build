// Parameterized PostgreSQL boundary. Only strict successful single-row results authorize.
function bind(query,sql){
 if(typeof query!=='function')throw Error('invalid_forge_database');
 return async values=>{
  try{const result=await query(sql,values);return Array.isArray(result?.rows)&&result.rows.length===1&&result.rows[0]?.accepted===true;}
  catch{return false;}
 };
}
export function createPostgresForgeClaim({query}={}){
 const consume=bind(query,'SELECT store_forge_private.consume_workload_claim($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) AS accepted');
 return async r=>consume([r?.productId,r?.repositoryId,r?.ownerId,r?.issuer,r?.audience,r?.subject,r?.environmentNodeId,r?.sourceCommit,r?.expiresAt,r?.replayDigest]);
}
export function createPostgresForgeSessions({query}={}){
 const issue=bind(query,'SELECT store_forge_private.issue_access_session($1,$2,$3,$4) AS accepted');
 const active=bind(query,'SELECT store_forge_private.access_session_active($1,$2,$3,$4) AS accepted');
 const tuple=s=>[s?.replayDigest,s?.sessionDigest,s?.sourceCommit,s?.expiresAt];
 return Object.freeze({issue:async s=>issue(tuple(s)),active:async s=>active(tuple(s))});
}
