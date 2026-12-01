// Node loopback adapter; shared database preflight also used by the private Worker candidate.
import {createForgeMetadataHandler} from './forge-workload-gate-metadata-handler.mjs';
import {createForgeMetadataIngress} from './forge-workload-gate-node-http.mjs';
export async function createForgeMetadataRuntime(config={}){
 try{
  const handle=await createForgeMetadataHandler(config);
  return createForgeMetadataIngress({origin:config.origin,handle,maxConcurrent:config.maxConcurrent,requestDeadlineMs:config.requestDeadlineMs});
 }catch{throw Error('metadata_runtime_denied');}
}
