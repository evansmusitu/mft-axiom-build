// Fail-closed red-stage implementation. No issuance or hosted integration.
export function createForgeWorkloadGate({claim}={}){
 if(typeof claim!=='function')throw Error('workload_denied');
 return async()=>{throw Error('workload_denied');};
}
