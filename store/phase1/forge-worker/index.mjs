import {neon} from '@neondatabase/serverless';
import {createWorker} from './worker.mjs';
export default createWorker({connect(raw){
 const sql=neon(raw,{fullResults:true,arrayMode:false});
 return (query,params)=>sql.query(query,params,{fetchOptions:{signal:AbortSignal.timeout(5000),redirect:'error'}});
}});
