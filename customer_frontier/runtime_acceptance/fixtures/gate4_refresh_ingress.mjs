// LOCAL TEST INGRESS ONLY. No production route or deployment configuration.
import oauth from '../../../auth/axiom_keyless_oauth_worker_candidate.mjs';
import gateway from './gate4_mcp_gateway.mjs';
export default {fetch(request,env,ctx){
 return new URL(request.url).origin==='https://auth.mftintelligence.com'?
  oauth.fetch(request,env,ctx):gateway.fetch(request,env,ctx);
}};
