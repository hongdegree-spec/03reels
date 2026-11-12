import fs from 'node:fs/promises';
import sync from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import {spawn,execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {EDITOR,RUNS,hash,projectPath,acquireLock} from './project.mjs';
const exec=promisify(execFile);
const delay=ms=>new Promise(r=>setTimeout(r,ms));
const paths=runs=>({dir:path.join(runs,'sessions'),active:path.join(runs,'sessions/active.json'),mutex:path.join(runs,'sessions/manager.lock')});
const alive=pid=>{try{process.kill(pid,0);return true;}catch(e){return e.code==='EPERM';}};
const read=async f=>{try{return JSON.parse(await fs.readFile(f,'utf8'));}catch(e){if(e.code==='ENOENT')return null;throw e;}};
function error(code,message){return Object.assign(new Error(message),{code});}
function atomic(filename,value){const temp=filename+'.'+crypto.randomUUID()+'.tmp';const fd=sync.openSync(temp,'wx',0o600);try{sync.writeFileSync(fd,JSON.stringify(value,null,2));sync.fsyncSync(fd);}finally{sync.closeSync(fd);}sync.renameSync(temp,filename);}
async function control(runs,fn){
 const p=paths(runs);await fs.mkdir(p.dir,{recursive:true});
 let fd;try{fd=sync.openSync(p.mutex,'wx',0o600);}catch(e){
  if(e.code!=='EEXIST')throw e;
  const previous=sync.readFileSync(p.mutex,'utf8');let owner;try{owner=JSON.parse(previous);}catch{throw error('SESSION_LOCKED','Incomplete manager lock; inspect before removal');}
  if(alive(owner.pid))throw error('SESSION_LOCKED','Session manager operation in progress');
  if(sync.readFileSync(p.mutex,'utf8')!==previous)throw error('SESSION_LOCKED','Manager lock changed');
  sync.unlinkSync(p.mutex);fd=sync.openSync(p.mutex,'wx',0o600);
 }
 sync.writeFileSync(fd,JSON.stringify({pid:process.pid}));
 try{return await fn();}finally{sync.closeSync(fd);sync.unlinkSync(p.mutex);}
}
export async function sessionRecord(runs=RUNS){return read(paths(runs).active);}
export async function updateSession(record,runs=RUNS){
 const p=paths(runs),current=await read(p.active);if(current?.token!==record.token)throw error('SESSION_CHANGED','Session ownership changed');
 atomic(p.active,record);atomic(path.join(p.dir,hash(record.project).slice(0,20)+'.json'),record);
}
export async function clearSession(record,runs=RUNS){
 const p=paths(runs),current=await read(p.active);if(current?.token!==record.token)return;
 await fs.unlink(path.join(p.dir,hash(record.project).slice(0,20)+'.json')).catch(e=>{if(e.code!=='ENOENT')throw e;});
 // The global record is the lock; release it last.
 const latest=await read(p.active);if(latest?.token===record.token)await fs.unlink(p.active);
}
async function commandOf(pid){try{return (await exec('/bin/ps',['-p',String(pid),'-o','command='],{timeout:2000})).stdout.trim();}catch{return '';}}
async function workerAlive(r){return alive(r.pid)&&(r.state==='starting'&&r.launcherPid===r.pid || (await commandOf(r.pid)).includes(`session-worker.mjs ${r.token} `));}
async function cleanupStale(r,runs){
 if(!r||await workerAlive(r))return r;
 if(r.previewPid){const command=await commandOf(r.previewPid);if(command.includes('hyperframes')&&command.includes(r.project)&&command.includes(`--port ${r.port}`)){
  try{process.kill(-r.pid,'SIGTERM');}catch{}for(let i=0;i<30&&alive(r.previewPid);i++)await delay(100);
  if(alive(r.previewPid)){try{process.kill(-r.pid,'SIGKILL');}catch{}}
 }}
 await clearSession(r,runs);return null;
}
export async function assertOriginalWriteAllowed(project,{runs=RUNS}={}){
 const r=await sessionRecord(runs);
 if(r?.project===project)throw error('SESSION_WRITE_FORBIDDEN','Editor session owns this project. Stop the session before file edits or normalize --write.');
}
export async function tailscaleHint(port){
 const candidates=['/Applications/Tailscale.app/Contents/MacOS/Tailscale','/opt/homebrew/bin/tailscale','tailscale'];
 for(const bin of candidates){try{
  const {stdout}=await exec(bin,['status','--json'],{timeout:6000,maxBuffer:1024*1024});const state=JSON.parse(stdout);
  if(state.BackendState==='Running'&&state.Self?.Online!==false)return {status:'logged_in',command:`tailscale serve --bg --https=443 http://127.0.0.1:${port}`,executed:false};
  return {status:'logged_out',message:'맥북·iPad Tailscale 로그인 필요',executed:false};
 }catch(e){if(e.code==='ENOENT')continue;if(e.stdout){try{const s=JSON.parse(e.stdout);if(s.BackendState==='NeedsLogin')return {status:'logged_out',message:'맥북·iPad Tailscale 로그인 필요',executed:false};}catch{}}return {status:'unavailable',message:'Tailscale 상태 확인 불가. 맥북·iPad Tailscale 로그인 필요',executed:false};}}
 return {status:'unavailable',message:'맥북·iPad Tailscale 로그인 필요',executed:false};
}
export async function sessionStart(project,{runs=RUNS,ttlSeconds=7200,includeTailscale=true}={}){
 if(!Number.isFinite(ttlSeconds)||ttlSeconds<1||ttlSeconds>86400)throw error('INVALID_TTL','TTL must be 1..86400 seconds');
 project=await projectPath(project);await fs.access(path.join(project,'index.html'));
 const release=await acquireLock(project,'normalize',{runs});let record;
 try{record=await control(runs,async()=>{
  const current=await cleanupStale(await sessionRecord(runs),runs);if(current)throw error('SESSION_ACTIVE',`Only one editor session may run: ${current.project}`);
  const p=paths(runs),token=crypto.randomUUID();let r={token,pid:process.pid,launcherPid:process.pid,port:null,project,startedAt:new Date().toISOString(),expiresAt:null,ttlSeconds,state:'starting',originalWriteForbidden:true,watchMode:'check-only'};
  // Global exclusive lock plus per-project session record.
  await fs.writeFile(p.active,JSON.stringify(r),{flag:'wx',mode:0o600});atomic(path.join(p.dir,hash(project).slice(0,20)+'.json'),r);
  const log=sync.openSync(path.join(p.dir,token+'.log'),'ax',0o600);
  try{
   const child=spawn(process.execPath,[path.join(EDITOR,'session-worker.mjs'),token,project,path.resolve(runs)],{detached:true,stdio:['ignore',log,log],env:{...process.env,DO_NOT_TRACK:'1',PATH:'/opt/homebrew/bin:'+process.env.PATH}});
   await new Promise((resolve,reject)=>{child.once('spawn',resolve);child.once('error',reject);});
   r={...r,pid:child.pid};await updateSession(r,runs);child.unref();return r;
  }catch(e){await clearSession(r,runs);throw e;}finally{sync.closeSync(log);}
 });}finally{await release();}
 for(let i=0;i<200;i++){
  const r=await sessionRecord(runs);if(r?.token!==record.token)throw error('SESSION_START_FAILED','Preview worker exited; inspect session log');
  if(r.state==='ready')return {...r,url:`http://127.0.0.1:${r.port}`,tailscale:includeTailscale?await tailscaleHint(r.port):{status:'not_checked',executed:false}};
  if(!alive(r.pid))break;await delay(100);
 }
 await sessionStop(project,{runs});throw error('SESSION_START_TIMEOUT','Preview did not become ready in 20 seconds');
}
export async function sessionStatus(project,{runs=RUNS}={}){
 project=await projectPath(project);return control(runs,async()=>{const r=await cleanupStale(await sessionRecord(runs),runs);return r?.project===project?{...r,url:r.port?`http://127.0.0.1:${r.port}`:null}:{state:'stopped',project,otherProjectActive:!!r};});
}
export async function sessionStop(project,{runs=RUNS}={}){
 project=await projectPath(project);const r=await control(runs,async()=>{
  const r=await cleanupStale(await sessionRecord(runs),runs);if(!r||r.project!==project)return null;
  if(await workerAlive(r)){try{process.kill(-r.pid,'SIGTERM');}catch(e){if(e.code!=='ESRCH')throw e;}}return r;
 });
 if(r){for(let i=0;i<60;i++){if((await sessionRecord(runs))?.token!==r.token)break;await delay(100);}
  await control(runs,async()=>{const current=await sessionRecord(runs);if(current?.token!==r.token)return;
   if(await workerAlive(current)){try{process.kill(-current.pid,'SIGKILL');}catch{}await delay(100);}
   await cleanupStale(current,runs);
   if((await sessionRecord(runs))?.token===r.token)throw error('SESSION_STOP_FAILED','Session still active; inspect owner processes');
  });}
 return {state:'stopped',project};
}
export async function sessionExtend(project,{runs=RUNS,ttlSeconds=7200}={}){
 if(!Number.isFinite(ttlSeconds)||ttlSeconds<1||ttlSeconds>86400)throw error('INVALID_TTL','TTL must be 1..86400 seconds');
 project=await projectPath(project);return control(runs,async()=>{const r=await cleanupStale(await sessionRecord(runs),runs);if(!r||r.project!==project||r.state!=='ready')throw error('NO_SESSION','No ready session');
  r.expiresAt=new Date(Date.now()+ttlSeconds*1000).toISOString();r.ttlSeconds=ttlSeconds;await updateSession(r,runs);return r;
 });
}
