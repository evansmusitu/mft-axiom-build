// Separate fresh-signup services. The legacy ownership service is unchanged.
import {WorkerEntrypoint} from 'cloudflare:workers';
import {handleOAuthHandoffPrivate,handleOAuthHandoffBrowser} from './oauth_session_handoff_candidate.mjs';
export default {fetch(){return new Response('Not found.',{status:404});}};
export class NewSignupOAuthHandoff extends WorkerEntrypoint {fetch(r){return handleOAuthHandoffPrivate(r,this.env,{newSignup:true});}}
export class NewSignupOAuthInspector extends WorkerEntrypoint {fetch(r){return handleOAuthHandoffPrivate(r,this.env,{newSignup:true,inspectOnly:true});}}
export class NewSignupOAuthBrowser extends WorkerEntrypoint {fetch(r){return handleOAuthHandoffBrowser(r,this.env,{newSignup:true});}}
