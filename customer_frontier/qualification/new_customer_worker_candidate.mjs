import {handleNewCustomerIdentityBrowser} from '../customer_control_plane/new_customer_identity_candidate.mjs';
import {handleNewCustomerAccount} from '../customer_control_plane/new_customer_accounts_candidate.mjs';
export default {fetch(request,env){
 const u=new URL(request.url);
 if(u.pathname.startsWith('/auth/'))return handleNewCustomerIdentityBrowser(request,env);
 return handleNewCustomerAccount(request,env);
}};
