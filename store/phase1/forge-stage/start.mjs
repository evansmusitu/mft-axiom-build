// Private metadata stage process. Listen only on loopback; TLS ingress is external.
import pg from 'pg';
import {loadForgeMetadataStageConfig} from '../developer_portal/forge-workload-gate-runtime-config.mjs';
import {createForgeMetadataRuntime} from '../developer_portal/forge-workload-gate-runtime.mjs';
let pool,ingress,stopping=false;
async function stop(exitCode){
 if(stopping)return;stopping=true;process.exitCode=exitCode;
 if(ingress)try{await ingress.close();}catch{process.exitCode=1;}
 if(pool)try{await pool.end();}catch{process.exitCode=1;}
}
try{
 const cfg=await loadForgeMetadataStageConfig();
 pool=new pg.Pool(cfg.pool);
 pool.on('error',()=>{console.error('FORGE_METADATA_STAGE_DATABASE_DENIED');void stop(1);});
 ingress=await createForgeMetadataRuntime({...cfg.runtime,query:(sql,params)=>pool.query(sql,params)});
 if(stopping)throw Error('startup_denied');
 await ingress.listen(cfg.port);
 process.once('SIGINT',()=>{void stop(0);});
 process.once('SIGTERM',()=>{void stop(0);});
 console.log('FORGE_METADATA_STAGE_LISTENING_LOOPBACK_ONLY');
}catch{
 console.error('FORGE_METADATA_STAGE_STARTUP_DENIED');
 await stop(1);
}
