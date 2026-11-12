import fs from 'node:fs/promises';
import path from 'node:path';
import crypto from 'node:crypto';
import {spawn,execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {EDITOR,RUNS,hash,projectPath,acquireLock,checkProject,normalizeProject,assertAssetsUnchanged,assertSourcesUnchanged,mediaProbeTimeoutMs} from './project.mjs';
const exec=promisify(execFile);
export async function renderProject(project,{runs=RUNS,timeoutMs=600000,signal,onStart}={}){
  project=await projectPath(project);
  const {comparisonManifest,swapComparison}=await import('./compare.mjs');
  if(await comparisonManifest(project)){
    const frozen=path.join(runs,'comparison-renders',crypto.randomUUID());await fs.mkdir(path.dirname(frozen),{recursive:true});
    const resolved=await swapComparison(project,{out:frozen});
    const result=await renderProject(resolved.project,{runs,timeoutMs,signal,onStart});
    return {...result,comparison:{sourceProject:project,chosen:resolved.chosen,sourceRevision:resolved.sourceRevision}};
  }
  const release=await acquireLock(project,'render',{runs});let child,outputDir;
  try{
    let checked=await checkProject(project);const sourceRevision=checked.inputHash;
    if(checked.summary.durationFrames===0){const e=new Error('No main clips to render');e.code='EMPTY_PROJECT';throw e;}
    outputDir=path.join(runs,'renders',hash(project).slice(0,20),`${new Date().toISOString().replaceAll(':','-')}-${crypto.randomUUID()}`);
    const snapshot=path.join(outputDir,'project');await fs.mkdir(outputDir,{recursive:true});
    await fs.cp(project,snapshot,{recursive:true,filter:src=>{const rel=path.relative(project,src);return !rel.split(path.sep).some(p=>['node_modules','.runs','.hyperframes','.thumbnails','.waveform-cache'].includes(p)||p.startsWith('.index.normalizer-'));}});
    if(hash(await fs.readFile(path.join(project,'index.html')))!==checked.inputHash)throw new Error('Project changed while freezing render snapshot');
    await assertAssetsUnchanged(checked.assetFiles);
    await assertSourcesUnchanged(checked.sourceFiles);
    if(hash(await fs.readFile(path.join(snapshot,'index.html')))!==sourceRevision)throw new Error('Snapshot root differs from validated source');
    for(const source of checked.sourceFiles)if(hash(await fs.readFile(path.join(snapshot,path.relative(project,source.filename))))!==source.hash)throw new Error('Snapshot scene differs from validated source');
    await normalizeProject(snapshot,{write:true,runs});
    checked=await checkProject(snapshot);if(checked.changed)throw new Error('Frozen render failed normalize --check');
    const output=path.join(outputDir,'video.mp4');const log=await fs.open(path.join(outputDir,'render.log'),'wx');
    const command=[path.join(EDITOR,'node_modules/.bin/hyperframes'),'render',snapshot,'--output',output,'--fps','30','--workers','1','--no-browser-gpu','--experimental-fast-capture=false'];
    const started=Date.now();let timedOut=false,aborted=false;
    try{
      if(signal?.aborted)throw new Error('Render aborted');
      child=spawn(command[0],command.slice(1),{env:{...process.env,PATH:'/opt/homebrew/bin:'+process.env.PATH,DO_NOT_TRACK:'1'},stdio:['ignore',log.fd,log.fd],detached:true});
      const finished=new Promise((resolve,reject)=>{child.once('error',reject);child.once('close',resolve);});
      let killTimer;
      const stop=()=>{try{process.kill(-child.pid,'SIGTERM');}catch{}killTimer=setTimeout(()=>{try{process.kill(-child.pid,'SIGKILL');}catch{}},5000);};
      const abort=()=>{aborted=true;stop();};signal?.addEventListener('abort',abort,{once:true});if(signal?.aborted)abort();
      const timer=setTimeout(()=>{timedOut=true;stop();},timeoutMs);
      let code;try{await onStart?.({pid:child.pid,outputDir});code=await finished;}catch(e){stop();await finished.catch(()=>{});throw e;}finally{clearTimeout(timer);clearTimeout(killTimer);signal?.removeEventListener('abort',abort);}
      if(code!==0||timedOut||aborted)throw new Error(`Render unsuccessful: exit=${code}, timeout=${timedOut}, aborted=${aborted}`);
    }finally{await log.close();}
    const probe=JSON.parse((await exec('/opt/homebrew/bin/ffprobe',['-v','error','-show_streams','-show_format','-of','json',output],{timeout:mediaProbeTimeoutMs(),killSignal:'SIGKILL'})).stdout);
    verifyRenderedProbe(probe,checked.summary.durationSeconds);
    const result={status:'passed',output,outputDir,seconds:(Date.now()-started)/1000,revision:sourceRevision,normalizedRevision:checked.inputHash,originalWritten:false,expectedDuration:checked.summary.durationSeconds,command,probe};
    await fs.writeFile(path.join(outputDir,'result.json'),JSON.stringify(result,null,2));return result;
  }catch(e){if(outputDir){await fs.rm(path.join(outputDir,'video.mp4'),{force:true});await fs.writeFile(path.join(outputDir,'failure.json'),JSON.stringify({status:'failed',error:e.message}));}throw e;}
  finally{await release();}
}

export function verifyRenderedProbe(probe,expectedDuration){
 const video=probe.streams?.filter(s=>s.codec_type==='video'),audio=probe.streams?.filter(s=>s.codec_type==='audio');
 const v=video?.[0],a=audio?.[0];
 if(video?.length!==1||audio?.length!==1||Math.abs(Number(probe.format?.duration)-expectedDuration)>1/30+1e-7||!Number.isFinite(Number(probe.format?.duration))||v.codec_name!=='h264'||v.width!==1080||v.height!==1920||v.r_frame_rate!=='30/1'||v.pix_fmt!=='yuv420p'||a.codec_name!=='aac'||Number(v.side_data_list?.find(s=>s.rotation!==undefined)?.rotation??v.tags?.rotate??0)!==0)throw new Error('Rendered stream/duration verification failed');
 return true;
}
