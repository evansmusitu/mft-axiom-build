import {WorkerEntrypoint} from 'cloudflare:workers';
import {handleExistingCustomerProof} from '../customer_control_plane/existing_customer_ownership_verifier_candidate.mjs';
// No public HTTP identity or account-provisioning endpoint.
export default {fetch(){return new Response('Not found.',{status:404,headers:{'cache-control':'no-store'}});}};
export class ExistingCustomerOwnershipService extends WorkerEntrypoint {
 fetch(request){return handleExistingCustomerProof(request,this.env);}
}
