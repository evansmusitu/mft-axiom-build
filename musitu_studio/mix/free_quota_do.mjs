/** MUSITU Studio MIX — FREE-ONLY source qualification quota authority.
 *
 * Portable Cloudflare Durable Object SQLite storage interface. A *single*
 * provider-project actor ID must own every reservation in a hosted design;
 * partitioning this controller per tenant would defeat global accounting.
 *
 * This does not implement hosting, HTTP endpoints, Gemini/Modal calls, secret
 * retrieval, worker claims, billing changes, quota resets, or dispatch.
 * Provider and capability readers MUST be trusted server-side attestations,
 * NOT browser/client-submitted JSON, raw model-list metadata or dashboard caps.
 * A built-in $0 payable veto and non-executable result are irreversible here.
 * Initial model caps come solely from the owner's 2026-12-04 free-tier UI and
 * independently matched GET-only IDs; they are upper bounds, NOT live headroom.
 */

export class FreeQuotaClosed extends Error {}
export class FreeQuotaConflict extends Error {}

export const FREE_GENERATIVE_MODELS=Object.freeze({
  'gemini-2.5-flash-lite':Object.freeze({rpm:10,tpm:250000,rpd:20}),
  'gemini-3.1-flash-lite':Object.freeze({rpm:15,tpm:250000,rpd:500}),
  'gemini-3.5-flash-lite':Object.freeze({rpm:15,tpm:250000,rpd:500}),
  'gemini-3.5-transcribe':Object.freeze({rpm:3,tpm:10000,rpd:25}),
  'gemini-3.6-flash':Object.freeze({rpm:5,tpm:250000,rpd:20}),
  'gemini-3.8-flash':Object.freeze({rpm:5,tpm:250000,rpd:20}),
  'gemini-3.8-flash-lite-tts':Object.freeze({rpm:3,tpm:10000,rpd:10}),
  'gemini-3.8-flash-tts':Object.freeze({rpm:3,tpm:10000,rpd:10}),
  'gemini-4-hydrogen':Object.freeze({rpm:5,tpm:250000,rpd:20}),
  'gemini-robotics-er-2-preview':Object.freeze({rpm:5,tpm:250000,rpd:20}),
});
const ID=/^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/;
const HEX=/^[a-f0-9]{64}$/;
const INT=n=>Number.isSafeInteger(n)&&n>=0;
const FRESH=(proof,now)=>proof&&INT(proof.observedUnix)&&INT(proof.expiresUnix)&&
  proof.observedUnix>0&&proof.observedUnix<=now&&now<proof.expiresUnix&&
  proof.expiresUnix-proof.observedUnix<=60;

export class FreeOnlyQuotaController {
  get dispatchAuthorized(){return false;}

  constructor(storage,{expectedProjectId,expectedProjectNumber,
    authorizeStudio,verifyFreeProvider,readCurrentQuota,authorizeCapability,
    emergencyStopped,now}={}) {
    if (!storage?.sql?.exec || typeof storage.transactionSync!=='function')
      throw new FreeQuotaClosed('ATOMIC_DURABLE_STORAGE_REQUIRED');
    if (!ID.test(expectedProjectId??'') || !/^[1-9][0-9]{0,19}$/.test(expectedProjectNumber??'') ||
        [authorizeStudio,verifyFreeProvider,readCurrentQuota,authorizeCapability,emergencyStopped].some(x=>typeof x!=='function'))
      throw new FreeQuotaClosed('TRUSTED_STUDIO_ADAPTERS_REQUIRED');
    this.storage=storage;this.expectedProjectId=expectedProjectId;
    this.expectedProjectNumber=expectedProjectNumber;
    this.authorizeStudio=authorizeStudio;
    this.verifyFreeProvider=verifyFreeProvider;
    this.readCurrentQuota=readCurrentQuota;
    this.authorizeCapability=authorizeCapability;
    this.emergencyStopped=emergencyStopped;
    this.now=now??(()=>Math.floor(Date.now()/1000));
    this.storage.sql.exec(`CREATE TABLE IF NOT EXISTS mix_free_holds(
      tenant TEXT NOT NULL,project TEXT NOT NULL,submission_key TEXT NOT NULL,
      fingerprint TEXT NOT NULL, model TEXT NOT NULL,
      tokens_held INTEGER NOT NULL CHECK(tokens_held>0),
      created_unix INTEGER NOT NULL CHECK(created_unix>0),
      state TEXT NOT NULL DEFAULT 'QUALIFICATION_HOLD_NO_DISPATCH'
        CHECK(state='QUALIFICATION_HOLD_NO_DISPATCH'),
      PRIMARY KEY(tenant,project,submission_key))`);
    this.storage.sql.exec('CREATE INDEX IF NOT EXISTS mix_free_model_time_idx ON mix_free_holds(model,created_unix)');
  }

  _row(sql,...values){return Array.from(this.storage.sql.exec(sql,...values))[0]??null;}
  _checkEvidence(model,now){
    let provider,quota;
    try {provider=this.verifyFreeProvider();quota=this.readCurrentQuota(model);}
    catch {throw new FreeQuotaClosed('TRUSTED_PROVIDER_EVIDENCE_UNAVAILABLE');}
    if (!FRESH(provider,now)||provider.projectId!==this.expectedProjectId ||
      provider.projectNumber!==this.expectedProjectNumber ||
      provider.credentialSecretName!=='STUDIO_GEMINI_API_KEY'||
      provider.tier!=='FREE'||provider.additionalPayableBudgetMicrousd!==0||
      provider.payableSpendMicrousd!==0)
      throw new FreeQuotaClosed('ZERO_PAYABLE_FREE_TIER_REQUIRED');
    if (!FRESH(quota,now)||quota.projectId!==this.expectedProjectId||quota.model!==model||
        ![quota.remainingRpm,quota.remainingRpd,quota.remainingTpm].every(n=>INT(n)&&n>0))
      throw new FreeQuotaClosed('PROVIDER_QUOTA_NOT_VERIFIED');
    return quota;
  }

  reserveOffline({principal,tenant,project,submissionKey,model,capability,
    payloadSha256,inputTokens,outputTokens}={}){
    if (![tenant,project,submissionKey].every(s=>typeof s==='string'&&ID.test(s)) ||
      typeof payloadSha256!=='string'||!HEX.test(payloadSha256)||
      !Number.isSafeInteger(inputTokens)||inputTokens<=0||
      !Number.isSafeInteger(outputTokens)||outputTokens<=0 ||
      inputTokens+outputTokens>Number.MAX_SAFE_INTEGER)
      throw new FreeQuotaClosed('STUDIO_RESERVATION_INVALID');
    let authorized,stopped,capabilityVerified;
    try {authorized=this.authorizeStudio(principal,tenant,project);}
    catch {throw new FreeQuotaClosed('STUDIO_AUTH_UNAVAILABLE');}
    if (authorized!==true)
      throw new FreeQuotaClosed('STUDIO_PERMISSION_DENIED');
    try {stopped=this.emergencyStopped();}
    catch {throw new FreeQuotaClosed('STUDIO_STOP_STATE_UNAVAILABLE');}
    if (stopped!==false)
      throw new FreeQuotaClosed('STUDIO_EMERGENCY_STOP');
    if (!Object.hasOwn(FREE_GENERATIVE_MODELS,model))
      throw new FreeQuotaClosed('FREE_MODEL_NOT_PINNED');
    try {capabilityVerified=this.authorizeCapability(model,capability);}
    catch {throw new FreeQuotaClosed('MODEL_CAPABILITY_UNAVAILABLE');}
    if (typeof capability!=='string' || capabilityVerified!==true)
      throw new FreeQuotaClosed('MODEL_CAPABILITY_UNVERIFIED');
    const now=this.now();
    if (!Number.isSafeInteger(now)||now<=0)
      throw new FreeQuotaClosed('TRUSTED_CLOCK_INVALID');
    const quota=this._checkEvidence(model,now);
    const ceiling=FREE_GENERATIVE_MODELS[model];
    const tokens=inputTokens+outputTokens;
    const fp=JSON.stringify({model,capability,payloadSha256,inputTokens,outputTokens});
    // All consistency checks and the insert use one SQLite DO transaction.
    // This is atomic for ONE actor. Routing to multiple actors is prohibited.
    return this.storage.transactionSync(()=>{
      const previous=this._row('SELECT fingerprint,model,tokens_held FROM mix_free_holds WHERE tenant=? AND project=? AND submission_key=?',
        tenant,project,submissionKey);
      if (previous){
        if (previous.fingerprint!==fp)throw new FreeQuotaConflict('RESERVATION_IDEMPOTENCY_CONFLICT');
        return {state:'QUALIFICATION_HOLD_NO_DISPATCH',model,tokensHeld:previous.tokens_held,
                costHeldMicrousd:0,replayed:true,dispatchAuthorized:false};
      }
      // Rolling windows remain stricter than provider day reset assumptions.
      // Deliberately NEVER free unverified or timed-out reservations on retry.
      const min=this._row('SELECT COUNT(*) AS requests,COALESCE(SUM(tokens_held),0) AS tokens FROM mix_free_holds WHERE model=? AND created_unix>?',
        model,now-60);
      const day=this._row('SELECT COUNT(*) AS requests FROM mix_free_holds WHERE model=? AND created_unix>?',
        model,now-86400);
      const rpm=Math.min(quota.remainingRpm,ceiling.rpm);
      const rpd=Math.min(quota.remainingRpd,ceiling.rpd);
      const tpm=Math.min(quota.remainingTpm,ceiling.tpm);
      if (min.requests+1>rpm||day.requests+1>rpd||min.tokens+tokens>tpm)
        throw new FreeQuotaClosed('MODEL_WINDOW_CAPACITY_EXHAUSTED');
      this.storage.sql.exec('INSERT INTO mix_free_holds(tenant,project,submission_key,fingerprint,model,tokens_held,created_unix) VALUES(?,?,?,?,?,?,?)',
        tenant,project,submissionKey,fp,model,tokens,now);
      return {state:'QUALIFICATION_HOLD_NO_DISPATCH',model,tokensHeld:tokens,
              costHeldMicrousd:0,replayed:false,dispatchAuthorized:false};
    });
  }
}
