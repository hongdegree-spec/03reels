import fs from 'node:fs/promises';
import sync from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import * as fontkit from 'fontkit';
import {assetReferences,normalizeHtml,ValidationError} from './normalizer.mjs';
import {sceneReferences,validateScene,normalizeNativeRoot} from './native-scene.mjs';

const exec=promisify(execFile);
export const EDITOR=path.dirname(fileURLToPath(import.meta.url));
export const RUNS=path.resolve(EDITOR,'../.runs');
export const hash=s=>crypto.createHash('sha256').update(s).digest('hex');
const cache=new Map();
export class ConflictError extends Error {constructor(){super('Project changed before atomic rename; no retry performed');this.code='HASH_CONFLICT';}}
export async function projectPath(project){return fs.realpath(project);}
export async function localAsset(project,url){
  if(!url || /^(?:[a-z]+:|\/\/)/i.test(url)||url.includes('?')||url.includes('#'))throw new ValidationError('LOCAL_ASSET_REQUIRED',url);
  const p=path.resolve(project,decodeURIComponent(url));
  if(!p.startsWith(project+path.sep))throw new ValidationError('ASSET_OUTSIDE_PROJECT',url);
  const real=await fs.realpath(p).catch(()=>{throw new ValidationError('ASSET_MISSING',url);});
  if(!real.startsWith(project+path.sep))throw new ValidationError('ASSET_OUTSIDE_PROJECT',url);
  return real;
}
export function mediaProbeTimeoutMs(env=process.env){
  const value=Number(env.REELS_MEDIA_PROBE_TIMEOUT_MS??15000);
  if(!Number.isInteger(value)||value<15000||value>120000)throw new ValidationError('MEDIA_PROBE_TIMEOUT_CONFIG_INVALID','REELS_MEDIA_PROBE_TIMEOUT_MS must be an integer from15000 to120000');
  return value;
}
export async function inspectAssets(project,html){
  const probeTimeoutMs=mediaProbeTimeoutMs();
  const refs=assetReferences(html),assets={media:{},fonts:{}},files=[];
  for(const kind of ['media','fonts'])for(const src of refs[kind]){
    const filename=await localAsset(project,src);const st=await fs.stat(filename);
    const key=`${filename}:${st.size}:${st.mtimeMs}:${st.ctimeMs}`;
    files.push({filename,size:st.size,mtimeMs:st.mtimeMs,ctimeMs:st.ctimeMs});
    let fact=cache.get(key);
    if(!fact){
      if(kind==='media'){
        let data;try{data=JSON.parse((await exec('/opt/homebrew/bin/ffprobe',['-v','error','-show_streams','-show_format','-of','json',filename],{timeout:probeTimeoutMs,killSignal:'SIGKILL',maxBuffer:2*1024*1024})).stdout);}catch(error){throw new ValidationError(error.killed===true?'MEDIA_PROBE_TIMEOUT':'MEDIA_INVALID',`${src}; probe code=${error.code??'none'} signal=${error.signal??'none'} killed=${Boolean(error.killed)} timeoutMs=${probeTimeoutMs}`);}
        fact={exists:true,duration:Number(data.format?.duration),hasAudio:data.streams?.some(s=>s.codec_type==='audio')};
      }else{
        try{const bytes=await fs.readFile(filename);fact={exists:true,font:fontkit.create(bytes),sha256:hash(bytes)};}catch{throw new ValidationError('FONT_INVALID',src);}
      }
      cache.set(key,fact);if(cache.size>128)cache.delete(cache.keys().next().value);
    }
    assets[kind][src]=kind==='fonts'?{exists:true,sha256:fact.sha256,missingGlyphs:refs.hangul.filter(c=>!fact.font.hasGlyphForCodePoint(c))}:fact;
  }
  return {assets,files};
}
export async function assertAssetsUnchanged(files){
  for(const old of files){let now;try{now=await fs.stat(old.filename);}catch{throw new ValidationError('ASSET_CHANGED',old.filename);}
    if(now.size!==old.size||now.mtimeMs!==old.mtimeMs||now.ctimeMs!==old.ctimeMs)throw new ValidationError('ASSET_CHANGED',old.filename);
  }
}
export async function acquireLock(project,kind,{runs=RUNS}={}){
  // macOS /var and /private/var (or any symlink) must share one lock.
  project=await fs.realpath(project);
  const dir=path.join(runs,'locks');await fs.mkdir(dir,{recursive:true});const filename=path.join(dir,`${hash(project).slice(0,20)}.${kind}.lock`);
  let handle;try{handle=await fs.open(filename,'wx',0o600);}catch(e){if(e.code==='EEXIST'){const error=new Error(`Existing ${kind} lock; do not remove without checking owner PID: ${filename}`);error.code='LOCKED';throw error;}throw e;}
  await handle.writeFile(JSON.stringify({pid:process.pid,project,kind,startedAt:new Date().toISOString()}));
  return async()=>{await handle.close();await fs.unlink(filename);};
}
export async function checkProject(project,{candidateHtml}={}){
  project=await projectPath(project);const filename=path.join(project,'index.html');const inputHtml=await fs.readFile(filename,'utf8');const html=candidateHtml??inputHtml;
  const inputHash=hash(inputHtml);const {assets,files}=await inspectAssets(project,html);const scenes={},sourceFiles=[];
  for(const src of new Set(sceneReferences(html))){
    const filename=await localAsset(project,src);const sceneHtml=await fs.readFile(filename,'utf8');
    const facts=await inspectAssets(path.dirname(filename),sceneHtml);
    scenes[src]=validateScene(sceneHtml,facts.assets);files.push(...facts.files);sourceFiles.push({filename,hash:hash(sceneHtml)});
  }
  const result=Object.keys(scenes).length?normalizeNativeRoot(html,{assets,scenes}):normalizeHtml(html,{assets});
  if(hash(await fs.readFile(filename))!==inputHash)throw new ConflictError();
  await assertSourcesUnchanged(sourceFiles);
  return {...result,changed:result.html!==inputHtml,project,filename,inputHash,outputHash:hash(result.html),inputHtml,assetFiles:files,sourceFiles};
}
export async function assertSourcesUnchanged(files=[]){for(const f of files)if(hash(await fs.readFile(f.filename))!==f.hash)throw new ConflictError();}
/** beforeCommit is a test seam for an external concurrent write, not a CLI option. */
export async function normalizeProject(project,{write=false,runs=RUNS,beforeCommit,candidateHtml,expectedHash}={}){
  project=await projectPath(project);const release=write?await acquireLock(project,'normalize',{runs}):null;
  try{
    if(write)await (await import('./session.mjs')).assertOriginalWriteAllowed(project,{runs});
    if(candidateHtml!==undefined&&(!write||!expectedHash))throw new ValidationError('EXPECTED_HASH_REQUIRED','Apply requires write and the original SHA-256');
    const result=await checkProject(project,{candidateHtml});
    if(expectedHash&&result.inputHash!==expectedHash)throw new ConflictError();
    if(!write||!result.changed)return {...result,written:false};
    const revision=path.join(runs,'revisions',hash(project).slice(0,20),`${new Date().toISOString().replaceAll(':','-')}-${crypto.randomUUID()}`);
    await fs.mkdir(revision,{recursive:true});
    await fs.writeFile(path.join(revision,'before.html'),result.inputHtml,{flag:'wx'});
    await fs.writeFile(path.join(revision,'revision.json'),JSON.stringify({inputHash:result.inputHash,outputHash:result.outputHash,project,changes:result.changes,summary:result.summary},null,2),{flag:'wx'});
    const temp=path.join(project,`.index.normalizer-${crypto.randomUUID()}.tmp`);
    try{
      const mode=(await fs.stat(result.filename)).mode & 0o777;const handle=await fs.open(temp,'wx',mode);
      try{await handle.writeFile(result.html);await handle.sync();}finally{await handle.close();}
      await beforeCommit?.(result);
      await assertAssetsUnchanged(result.assetFiles);
      await assertSourcesUnchanged(result.sourceFiles);
      await (await import('./session.mjs')).assertOriginalWriteAllowed(project,{runs});
      // No asynchronous operation between the final comparison and rename.
      if(hash(sync.readFileSync(result.filename))!==result.inputHash)throw new ConflictError();
      sync.renameSync(temp,result.filename);
      const directory=await fs.open(project,'r');try{await directory.sync();}finally{await directory.close();}
    }finally{await fs.unlink(temp).catch(e=>{if(e.code!=='ENOENT')throw e;});}
    return {...result,written:true,revision};
  }finally{await release?.();}
}
export function publicResult(r){return {status:r.changed&&!r.written?'needs_normalization':'passed',changed:r.changed,written:r.written,inputHash:r.inputHash,outputHash:r.outputHash,changes:r.changes,summary:r.summary,revision:r.revision};}

export async function watchProject(project,{debounceMs=400,runs=RUNS,onEvent=event=>console.log(JSON.stringify(event))}={}){
  project=await projectPath(project);const release=await acquireLock(project,'watch',{runs});let timer,busy=false,again=false,stopped=false,paused=false,seen=null,own=null;
  const run=async()=>{
    if(stopped||paused)return;
    if(busy){again=true;return;}busy=true;
    try{
      const current=hash((await Promise.all((await fs.readdir(project)).filter(n=>n.endsWith('.html')).sort().map(n=>fs.readFile(path.join(project,n),'utf8')))).join('\u0000'));
      if(current===seen||current===own)return;
      seen=current;
      const r=await normalizeProject(project,{write:false,runs});seen=current;
      onEvent({event:'checked',mode:'read-only',...publicResult(r)});
    }catch(e){if(e.code==='HASH_CONFLICT')paused=true;onEvent({event:'error',status:'blocked',code:e.code||'ERROR',message:e.message,paused});}
    finally{busy=false;if(again&&!stopped){again=false;schedule();}}
  };
  const schedule=()=>{clearTimeout(timer);timer=setTimeout(()=>void run(),debounceMs);};
  let watcher;try{watcher=sync.watch(project,{recursive:true},(_,filename)=>{if(filename?.endsWith('.html')){seen=null;schedule();}});}catch(e){await release();throw e;}
  schedule();onEvent({event:'watch_started',project,pid:process.pid,debounceMs});
  return {async close(){stopped=true;clearTimeout(timer);watcher.close();while(busy)await new Promise(r=>setTimeout(r,20));await release();onEvent({event:'watch_stopped'});}};
}
