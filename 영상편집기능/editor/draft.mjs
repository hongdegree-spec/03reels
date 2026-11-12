import fs from 'node:fs/promises';
import sync from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {EDITOR,RUNS,checkProject} from './project.mjs';
import {cutsFor,captionsFor,retakeCandidates,applyReview,removedRanges,arrangeCuts,acousticWordEdges,fail} from './draft-logic.mjs';
import {loadDraftStyle,copyStyleAssets,draftCss,titleMarkup,escapeHtml as esc} from './draft-style.mjs';
import {loadClient,CLIENTS_ROOT} from './clients.mjs';
const exec=promisify(execFile),FFMPEG='/opt/homebrew/bin/ffmpeg',FFPROBE='/opt/homebrew/bin/ffprobe';
const PYTHON=path.resolve(EDITOR,'../../script-extractor/.venv/bin/python');
export async function fileHash(filename){const h=crypto.createHash('sha256');for await(const chunk of sync.createReadStream(filename))h.update(chunk);return h.digest('hex');}
const json=async(bin,args,opts={})=>JSON.parse((await exec(bin,args,{timeout:120000,maxBuffer:64*1024*1024,...opts})).stdout);
export function inspectProbe(p,frames,{audioTrack=0}={}){
 const video=p.streams?.filter(s=>s.codec_type==='video'&&!s.disposition?.attached_pic),audio=p.streams?.filter(s=>s.codec_type==='audio');
 if(video?.length!==1)fail('VIDEO_STREAM','Exactly one video stream is required');
 if(!audio?.length)fail('NO_AUDIO','촬영본에 오디오 트랙이 없습니다');
 if(!Number.isInteger(audioTrack)||audioTrack<0||audioTrack>=audio.length)fail('AUDIO_TRACK','Audio track is zero-based and must exist');
 const v=video[0],a=audio[audioTrack],duration=Number(v.duration??p.format?.duration);
 if(!Number.isFinite(duration)||duration<=0||!v.width||!v.height)fail('MEDIA_INVALID','Invalid video duration or size');
 if(Math.abs(Number(a.start_time??0)-Number(v.start_time??0))>1/30)fail('AV_START_OFFSET','Audio/video start offset >1 frame; align explicitly before drafting');
 const times=frames.map(f=>Number(f.best_effort_timestamp_time));
 if(times.length<2||times.some(x=>!Number.isFinite(x)))fail('MEDIA_INVALID','Missing video timestamps');
 const deltas=times.slice(1).map((t,i)=>t-times[i]);if(deltas.some(x=>x<=0))fail('MEDIA_INVALID','Non-monotonic video timestamps');
 const lo=deltas.reduce((a,b)=>Math.min(a,b),Infinity),hi=deltas.reduce((a,b)=>Math.max(a,b),0);
 const rotation=Number(v.side_data_list?.find(s=>s.rotation!==undefined)?.rotation??v.tags?.rotate??0);
 if(!Number.isFinite(rotation)||Math.abs(rotation%90)>1e-6)fail('ROTATION_UNSUPPORTED','Only quarter-turn camera rotation supported');
 return {audioTrack,audioTrackCount:audio.length,duration,width:v.width,height:v.height,rotation,vfr:hi-lo>.001,frameDeltaMin:lo,frameDeltaMax:hi,avgFps:v.avg_frame_rate,sourceStart:Number(v.start_time??0),audioStart:Number(a.start_time??0)};
}
export async function selectAudioTrack(filename,count,requested){
 if(requested!==undefined){if(!Number.isInteger(requested)||requested<0||requested>=count)fail('AUDIO_TRACK','Audio track is zero-based and must exist');return {audioTrack:requested,selection:'explicit'};}
 const levels=[];
 for(let i=0;i<count;i++){
  const r=await exec(FFMPEG,['-hide_banner','-nostats','-i',filename,'-map',`0:a:${i}`,'-vn','-sn','-dn','-af','volumedetect','-f','null','-'],{timeout:600000,maxBuffer:2*1024*1024});
  const mean=Number(/mean_volume: (-?[\d.]+) dB/.exec(r.stderr)?.[1]);
  if(!Number.isFinite(mean))fail('AUDIO_MEASURE','Cannot measure audio track');levels.push({audioTrack:i,meanDb:mean});
 }
 return {audioTrack:levels.reduce((a,b)=>b.meanDb>a.meanDb?b:a).audioTrack,selection:'largest full-track mean volume',levels};
}
export async function inspectFootage(filename,{audioTrack}={}){
 try{
  const p=await json(FFPROBE,['-v','error','-show_streams','-show_format','-of','json',filename]);
  const count=p.streams?.filter(s=>s.codec_type==='audio').length??0;if(!count)fail('NO_AUDIO','촬영본에 오디오 트랙이 없습니다');
  const selected=await selectAudioTrack(filename,count,audioTrack);
  // show_frames decodes every frame: a 15-min 1080p take needs ~160s, so allow 15 min.
  const f=await json(FFPROBE,['-v','error','-select_streams','v:0','-show_frames','-show_entries','frame=best_effort_timestamp_time','-of','json',filename],{timeout:900000});
  const info={...inspectProbe(p,f.frames??[],selected),audioSelection:selected};
  // ffprobe can read a header even when the payload is corrupt; decode every packet.
  await exec(FFMPEG,['-v','error','-xerror','-i',filename,'-map','0:v:0','-map',`0:a:${info.audioTrack}`,'-f','null','-'],{timeout:600000,maxBuffer:2*1024*1024});
  return info;
 }catch(e){if(e.code&&typeof e.code==='string')throw e;fail('MEDIA_INVALID','ffprobe/decode rejected input');}
}
export async function transcribeFootage(filename,{runs=RUNS,audioTrack=0,model='small'}={}){
 return json(PYTHON,[path.join(EDITOR,'transcribe.py'),filename,'--cache',path.join(runs,'transcripts'),'--audio-track',String(audioTrack),'--model',model],{timeout:1800000,env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',HF_HUB_OFFLINE:'1'}}).catch(e=>{fail('TRANSCRIPTION_FAILED',e.stderr?.trim()||e.message);});
}
export async function proxyFootage(filename,output,duration,{audioTrack=0}={}){
 const frames=Math.floor(duration*30+1e-4);
 try{await fs.lstat(output);fail('OUTPUT_EXISTS','Proxy output already exists');}catch(e){if(e.code!=='ENOENT')throw e;}
 const temp=path.join(path.dirname(output),`.proxy-${crypto.randomUUID()}.mp4`);
 try{
 await exec(FFMPEG,['-v','error','-xerror','-i',filename,'-map','0:v:0','-map',`0:a:${audioTrack}`,'-vf',
  'fps=30,scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1',
  '-frames:v',String(frames),'-t',String(frames/30),'-c:v','libx264','-preset','fast','-crf','20','-pix_fmt','yuv420p','-c:a','aac','-ar','48000','-ac','2','-movflags','+faststart','-map_metadata','-1','-n',temp],{timeout:1800000,maxBuffer:2*1024*1024});
 await fs.link(temp,output); // exclusive publish: no partial file and no replacement
 }finally{await fs.rm(temp,{force:true});}
}
export function draftArgs(args){
 const footage=[],options={};
 for(let i=0;i<args.length;i++){
  const arg=args[i];if(arg.startsWith('--')){
   const name={'--out':'out','--client':'client','--title':'title','--audio-track':'audioTrack','--style':'styleFile','--script':'scriptFile','--review':'reviewFile','--model':'model'}[arg];
   if(!name||options[name]!==undefined||!args[i+1]||args[i+1].startsWith('--'))fail('DRAFT_ARGS','draft <footage...> --out <new directory> [--client id] [--title text]');
   options[name]=args[++i];
  }else footage.push(arg);
 }
 if(options.audioTrack!==undefined){if(!/^\d+$/.test(options.audioTrack))fail('AUDIO_TRACK','Expected zero-based audio index');options.audioTrack=Number(options.audioTrack);}
 if(options.model&&!['small','medium'].includes(options.model))fail('DRAFT_ARGS','Use cached small or medium model');
 if(!footage.length||!options.out)fail('DRAFT_ARGS','At least one footage and --out required');return {footage,...options};
}
const sec=f=>String(Number((f/30).toFixed(9)));
const html=(id,body,style,scale=1)=>`<!doctype html><html lang="ko"><head><meta charset="utf-8"><script src="assets/gsap.min.js"></script><style>${draftCss(style,scale)}</style></head><body>${body}<script>window.__timelines=window.__timelines||{};window.__timelines[${JSON.stringify(id)}]=gsap.timeline({paused:true});</script></body></html>`;
export async function draftProject({footage,out,client=null,title='',audioTrack,styleFile,scriptFile,reviewFile,model='small'},{runs=RUNS,clientsRoot=CLIENTS_ROOT,inspect=inspectFootage,transcribe=transcribeFootage,proxy=proxyFootage,check=checkProject}={}){
 if(!footage?.length||!out)fail('DRAFT_ARGS','footage and new output required');
 const target=path.resolve(out);
 try{await fs.lstat(target);fail('OUTPUT_EXISTS','출력 디렉터리가 이미 있습니다');}catch(e){if(e.code!=='ENOENT')throw e;}
 // Reserve the output name with mkdir (no replace/merge of an existing project).
 await fs.mkdir(path.dirname(target),{recursive:true});await fs.mkdir(target);
 let finished=false;
 try{
  const editingGuide=await (await import('./edit-guide.mjs')).writeGuideContext(target);
  let registeredClient=null;
  const clientWarnings=[];
  if(client!==null){
   try{registeredClient=await loadClient(client,{clientsRoot});}
   catch(e){if(e.code!=='CLIENT_NOT_FOUND')throw e;clientWarnings.push(`CLIENT_NOT_FOUND: ${client}; existing draft defaults retained (metadata only).`);}
  }
  if(registeredClient&&!styleFile)styleFile=registeredClient.style_file.path;
  if(!styleFile){const candidate=path.resolve(path.dirname(footage[0]),'../style.json');try{await fs.access(candidate);styleFile=candidate;}catch(e){if(e.code!=='ENOENT')throw e;}}
  const style=await loadDraftStyle(styleFile);title=style.title.text??title;
  const defaults=registeredClient?.draft_defaults;
  const appliedDefaults=defaults?Object.fromEntries(['cut_padding_seconds','cut_silence_seconds','caption_max_chars','caption_max_lines'].map(key=>[key,defaults[key]])):{};
  const clientReport=client===null?null:{id:registeredClient?.id??client,folder:registeredClient?.folder??null,version:registeredClient?.version??null,applied_defaults:appliedDefaults,style_file:registeredClient?.style_file??null};
  const cutOptions=defaults?{padding:defaults.cut_padding_seconds,silence:defaults.cut_silence_seconds}:{padding:style.cuts.pause/2,silence:Math.max(.22,style.cuts.pause+.08)};
  if(defaults){style.caption.maxChars=defaults.caption_max_chars;style.caption.maxLines=defaults.caption_max_lines;}
  const review=reviewFile?JSON.parse(await fs.readFile(reviewFile,'utf8')):null;
  const script=scriptFile?await fs.readFile(scriptFile,'utf8'):null;
  const sources=[];
  for(const file of footage){
   const filename=await fs.realpath(file);if(!(await fs.stat(filename)).isFile())fail('MEDIA_INVALID','Input is not a regular file');
   const sha256=await fileHash(filename),info=await inspect(filename,{audioTrack}),transcript=await transcribe(filename,{runs,audioTrack:info.audioTrack??0,model});
   if(transcript.identity.source_sha256!==sha256)fail('SOURCE_CHANGED','Transcription source differs from inspected footage');
   if(transcript.identity.audio_track!==undefined&&transcript.identity.audio_track!==(info.audioTrack??0))fail('AUDIO_TRACK','ASR and proxy audio must match');
   const edited=acousticWordEdges(applyReview(transcript,review?.sources?.[sources.length],sha256));
   const cuts=cutsFor({duration:info.duration,...edited},cutOptions);
   const arranged=arrangeCuts(cuts,review?.sources?.[sources.length],edited.words);
   sources.push({path:filename,sha256,info,transcript,edited,cuts:arranged});
  }
  const assets=path.join(target,'assets');await fs.mkdir(assets);
  // Reuse audited local assets, not the live editor session's mutable files.
  const assetsFrom=path.join(RUNS,'stage0/project/assets');
  for(const name of ['Pretendard-LICENSE.txt','gsap.min.js'])await fs.copyFile(path.join(assetsFrom,name),path.join(assets,name));
  await copyStyleAssets(style,target);
  const fontSha256=await fileHash(path.join(target,style.fonts.caption.asset));
  const fontHashes=Object.fromEntries(await Promise.all(Object.entries(style.fonts).map(async([role,f])=>[role,await fileHash(path.join(target,f.asset))])));
  let cursor=0;const hosts=[],cutReport=[];
  for(const [i,s] of sources.entries()){
   const media=`assets/source-${i+1}-proxy.mp4`;await proxy(s.path,path.join(target,media),s.info.duration,{audioTrack:s.info.audioTrack??0});
   for(const c of s.cuts){
    const id=`cut${cutReport.length+1}`,duration=c.outFrame-c.inFrame,captions=captionsFor(s.edited.words,c,{maxChars:style.caption.maxChars,maxLines:style.caption.maxLines,minFrames:9,sentenceBreak:true,fillHandles:true});
    const captionHtml=captions.map((cap,j)=>`<p id="${id}-caption${j+1}" class="caption clip" data-cut-id="${id}" data-source-start="${cap.sourceStart}" data-source-end="${cap.sourceEnd}" data-word-start="${cap.wordStart}" data-word-end="${cap.wordEnd}" data-start="${sec(cap.startFrame-c.inFrame)}" data-duration="${sec(cap.endFrame-cap.startFrame)}" data-track-index="1">${esc(cap.lines.join('\n'))}</p>`).join('\n');
    await fs.writeFile(path.join(target,`${id}.html`),html(id,`<div id="${id}-root" data-composition-id="${id}" data-start="0" data-duration="${sec(duration)}" data-fps="30" data-width="1080" data-height="1920"><div class="camera"><video id="${id}-video" class="clip" src="${media}" data-has-audio="true" data-start="0" data-duration="${sec(duration)}" data-media-start="${sec(c.inFrame)}" data-track-index="0"></video></div>${captionHtml}</div>`,style,style.cuts.scales[cutReport.length%style.cuts.scales.length]));
    hosts.push(`<div id="${id}" class="scene clip" data-composition-id="${id}" data-composition-src="./${id}.html" data-start="${sec(cursor)}" data-duration="${sec(duration)}" data-playback-start="0" data-width="1080" data-height="1920" data-track-index="0"></div>`);
    cutReport.push({id,sourceIndex:i,sourceIn:c.inFrame/30,sourceOut:c.outFrame/30,start:cursor/30,duration:duration/30,reason:c.reason,scale:style.cuts.scales[cutReport.length%style.cuts.scales.length],captions});cursor+=duration;
   }
   if(await fileHash(s.path)!==s.sha256)fail('SOURCE_CHANGED','Source changed while building draft');
  }
  const titleHtml=title?`<p id="title" class="title clip" data-role="global" data-start="0" data-duration="${sec(cursor)}" data-track-index="3">${titleMarkup(title,style)}</p>`:'';
  await fs.writeFile(path.join(target,'index.html'),html('main',`<div id="root" data-composition-id="main" data-start="0" data-duration="${sec(cursor)}" data-fps="30" data-width="1080" data-height="1920">${hosts.join('\n')}${titleHtml}</div>`,style));
  const checked=await check(target);if(checked.changed)fail('DRAFT_CHECK','Generated draft requires normalization');
  const originalDuration=sources.reduce((n,s)=>n+s.info.duration,0),draftDuration=cursor/30;
  const report={version:1,status:'passed',project:target,client:clientReport,title,layout:{id:'portrait-caption',version:2,fontSha256,fontHashes,style,styleSha256:style.styleSha256},cutCount:cutReport.length,originalDuration,draftDuration,removedSeconds:originalDuration-draftDuration,removedSilenceSeconds:originalDuration-draftDuration,frameTailDiscardSeconds:sources.reduce((n,s)=>n+Math.max(0,s.info.duration-Math.floor(s.info.duration*30+1e-4)/30),0),retakeCandidates:retakeCandidates(sources.map(s=>s.transcript)),sources:sources.map(s=>({path:s.path,sha256:s.sha256,...s.info,cacheHit:s.transcript.cache_hit,cacheKey:s.transcript.cache_key,transcription:s.transcript.identity,originalCopied:false,proxy:'derived H.264/AAC 1080x1920 30fps aspect-preserving fit, rotation applied'})),cuts:cutReport,removed:sources.flatMap((s,i)=>removedRanges(s.info.duration,[...s.cuts].sort((a,b)=>a.inFrame-b.inFrame),s.edited.excluded).map(r=>({...r,sourceIndex:i}))),script:script?{path:path.resolve(scriptFile),sha256:await fileHash(scriptFile),text:script}:null,review:review??null,normalized:true,warnings:[...(review?.warnings??['ASR text/word alignment and retake candidates need review.']),...clientWarnings]};
  // Separate subframe tail rounding from actual trimmed silence.
  report.removedSilenceSeconds=report.removed.filter(r=>r.reason.startsWith('silence')).reduce((n,r)=>n+r.duration,0);
  report.editingGuide=editingGuide;
  await fs.writeFile(path.join(target,'draft-report.json'),JSON.stringify(report,null,2));
  await fs.writeFile(path.join(target,'cuts.json'),JSON.stringify({cuts:cutReport,removed:report.removed},null,2));
  await fs.writeFile(path.join(target,'transcripts.json'),JSON.stringify(sources.map(s=>({original:s.transcript,edited:s.edited})),null,2));
  finished=true;return report;
 }finally{if(!finished)await fs.rm(target,{recursive:true,force:true});}
}
