import net from 'node:net';
import path from 'node:path';
import {spawn} from 'node:child_process';
import {EDITOR} from './project.mjs';
import {sessionRecord,updateSession,clearSession} from './session.mjs';
const [token,project,runs]=process.argv.slice(2);let preview,timer,closing=false,record;
const delay=ms=>new Promise(r=>setTimeout(r,ms));
async function close(){if(closing)return;closing=true;clearInterval(timer);if(record?.pid===process.pid){try{process.kill(-process.pid,'SIGTERM');}catch{}}if(preview&&preview.exitCode===null){preview.kill('SIGTERM');for(let i=0;i<30&&preview.exitCode===null;i++)await delay(100);if(preview.exitCode===null)preview.kill('SIGKILL');}if(record)await clearSession(record,runs);}
process.on('SIGTERM',()=>void close());process.on('SIGINT',()=>void close());
try{
 for(let i=0;i<50;i++){record=await sessionRecord(runs);if(record?.token===token&&record.pid===process.pid)break;await delay(20);}
 if(record?.token!==token||record.pid!==process.pid)throw new Error('Session reservation mismatch');
 const socket=net.createServer();await new Promise((resolve,reject)=>{socket.once('error',reject);socket.listen(0,'127.0.0.1',resolve);});const port=socket.address().port;await new Promise(resolve=>socket.close(resolve));
 record={...record,port};await updateSession(record,runs);
 preview=spawn(path.join(EDITOR,'node_modules/.bin/hyperframes'),['preview',project,'--port',String(port),'--foreground','--no-open'],{stdio:'inherit',env:{...process.env,DO_NOT_TRACK:'1'}});
 await new Promise((resolve,reject)=>{preview.once('spawn',resolve);preview.once('error',reject);});
 record={...record,previewPid:preview.pid};await updateSession(record,runs);preview.once('exit',()=>void close());
 let ready=false;
 for(let i=0;i<160&&!closing;i++){
  try{const response=await fetch(`http://127.0.0.1:${port}/`,{signal:AbortSignal.timeout(500)});if(response.ok){ready=true;break;}}catch{}
  await delay(100);
 }
 if(!ready||closing)throw new Error('Preview not ready');
 record={...record,state:'ready',expiresAt:new Date(Date.now()+record.ttlSeconds*1000).toISOString()};await updateSession(record,runs);
 timer=setInterval(async()=>{try{const current=await sessionRecord(runs);if(current?.token!==token||Date.now()>=Date.parse(current.expiresAt))await close();}catch(e){console.error(e);await close();}},250);
}catch(e){console.error(e);await close();process.exitCode=1;}
