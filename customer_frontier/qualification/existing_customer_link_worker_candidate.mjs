import {handleExistingCustomerLink} from '../customer_control_plane/existing_customer_link_browser_candidate.mjs';
export default {fetch(request,env){return handleExistingCustomerLink(request,env);}};
