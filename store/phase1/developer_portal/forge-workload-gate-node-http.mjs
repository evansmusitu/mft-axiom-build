import {createServer} from 'node:http';
export function createForgeMetadataIngress(){const server=createServer((req,res)=>{res.writeHead(404);res.end();});return {listen:async port=>{await new Promise(r=>server.listen(port,'127.0.0.1',r));return server.address().port;},close:async()=>new Promise(r=>{server.close(r);server.closeAllConnections();})};}
