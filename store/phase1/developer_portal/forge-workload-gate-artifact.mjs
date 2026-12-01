export async function intakeForgeArtifact(){throw Error('artifact_denied');}
export function createPostgresForgeArtifacts(){return {record:async()=>({kind:'denied'}),read:async()=>null};}
