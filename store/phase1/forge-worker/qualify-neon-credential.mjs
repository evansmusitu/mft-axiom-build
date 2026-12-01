// Qualification only. No enrollment, secrets transfer, admission or deployment.
import {neon} from '@neondatabase/serverless';
import {generateKeyPairSync} from 'node:crypto';
import {createForgeMetadataHandler} from '../developer_portal/forge-workload-gate-metadata-handler.mjs';
const LOGIN='store_forge_host_login',DB='musitu_forge_private_admission';
const HOST='ep-rough-waterfall-b5ysd6at.c-7.us-east-2.aws.neon.tech';
function check(ok,reason){if(!ok)throw Error(reason);}
function url(){
 const raw=process.env.FORGE_STAGE_DATABASE_URL;
 check(typeof raw==='string'&&raw.length>0&&raw.length<=8192,'SECRET_MISSING_OR_OVERSIZED');
 let u;try{u=new URL(raw);}catch{throw Error('SECRET_URL_INVALID');}
 check(raw===raw.trim()&&['postgresql:','postgres:'].includes(u.protocol)&&u.hostname===HOST&&(!u.port||u.port==='5432')&&u.pathname==='/'+DB&&!u.hash,'SECRET_DATABASE_TARGET_DENIED');
 check(decodeURIComponent(u.username)===LOGIN&&u.password.length>=12&&!/^\*+$/.test(decodeURIComponent(u.password)),'SECRET_ROLE_OR_PASSWORD_DENIED');
 const params=[...u.searchParams.keys()];
 check(new Set(params).size===params.length&&params.every(k=>['sslmode','channel_binding'].includes(k))&&['require','verify-full'].includes(u.searchParams.get('sslmode'))&&(!u.searchParams.has('channel_binding')||u.searchParams.get('channel_binding')==='require'),'SECRET_TLS_OPTIONS_DENIED');
 // Strict HTTPS Neon HTTP driver, fixed host, no redirects. Canonicalize only known provider options.
 u.port='';u.search='?sslmode=verify-full';
 return u.toString();
}
let stage='SECRET_URL_INVALID';
try{
 const raw=url();console.log('FORGE_ENVIRONMENT_SECRET_TARGET=PASS');
 if(process.argv[2]==='--shape-only')process.exit(0);
 stage='ACTUAL_RESTRICTED_DB_AUTHENTICATION_DENIED';
 const sql=neon(raw,{fullResults:true,arrayMode:false});
 const query=(q,params=[])=>sql.query(q,params,{fetchOptions:{signal:AbortSignal.timeout(6000),redirect:'error'}});
 const r=await query('SELECT current_user AS login,session_user AS session_login,current_database() AS db');
 check(r.rows.length===1&&r.rows[0].login===LOGIN&&r.rows[0].session_login===LOGIN&&r.rows[0].db===DB,stage);
 console.log('FORGE_ACTUAL_RESTRICTED_LOGIN=PASS');
 stage='EXACT_RUNTIME_PREFLIGHT_DENIED';
 // Ephemeral fixture keys solely for constructing the real runtime preflight, no token exchange.
 const pair=generateKeyPairSync('ed25519');
 const privateKey=pair.privateKey.export({type:'pkcs8',format:'pem'}),pem=pair.publicKey.export({type:'spki',format:'pem'});
 const handler=await createForgeMetadataHandler({enabled:true,databaseName:DB,databaseLogin:LOGIN,query,
  workload:{audience:'urn:fixture:workload',environmentNodeId:'EN_kwDOV_MPcs8AAAAGwa78ow',subject:'repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store'},
  access:{issuer:'urn:fixture:issuer',audience:'urn:fixture:metadata',keyId:'fixture-ci-only',privateKey,publicKeys:{'fixture-ci-only':pem}}});
 check(typeof handler==='function',stage);console.log('FORGE_ACTUAL_RUNTIME_PREFLIGHT=PASS');
 stage='DISABLED_ENROLLMENT_OR_PERMISSION_TEST_FAILED';
 const t=Math.floor(Date.now()/1000)+60,sha='0'.repeat(40),claim='0'.repeat(64),session='1'.repeat(64);
 const a=await query('SELECT store_forge_private.consume_workload_claim($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) AS accepted',['musitu-foundry-forge','1475546994','285482095','https://token.actions.githubusercontent.com','urn:forge:disabled-qualification','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','EN_kwDOV_MPcs8AAAAGwa78ow',sha,t,claim]);
 check(a.rows.length===1&&a.rows[0].accepted===false,stage);
 const s=await query('SELECT store_forge_private.issue_access_session($1,$2,$3,$4) AS accepted',[claim,session,sha,t]);
 check(s.rows.length===1&&s.rows[0].accepted===false,stage);
 const d=await query('SELECT store_forge_private.submit_admission($1,$2,$3,$4,$5,$6) IS NULL AS denied',[claim,session,sha,t,'2'.repeat(64),1]);
 check(d.rows.length===1&&d.rows[0].denied===true,stage);
 let denied=false;try{await query('SELECT count(*) FROM store_forge_private.workload_enrollment');}catch(e){denied=e?.code==='42501';}
 check(denied,stage);
 const h=await query("SELECT has_database_privilege(current_user,'musitu_store_v2_staging','CONNECT') AS cloned_stage_connect");
 check(h.rows[0]?.cloned_stage_connect===false,stage);
 console.log('FORGE_DISABLED_ENROLLMENT_AND_DATA_DENIAL=PASS');
 console.log('FORGE_AUTHENTICATED_NEON_QUALIFICATION=PASS');
}catch(e){
 const safe=['SECRET_MISSING_OR_OVERSIZED','SECRET_URL_INVALID','SECRET_DATABASE_TARGET_DENIED','SECRET_ROLE_OR_PASSWORD_DENIED','SECRET_TLS_OPTIONS_DENIED'];
 console.error('FORGE_QUALIFICATION_DENIED='+(safe.includes(e?.message)?e.message:stage));
 process.exitCode=1;
}
