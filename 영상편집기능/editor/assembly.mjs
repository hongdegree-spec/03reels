// Explicit, source-bound editorial decisions. ASR supplies timings, never approval
// to silently drop script sentences or pick a retake based only on similarity.
import fs from 'node:fs/promises';
import path from 'node:path';
import crypto from 'node:crypto';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {fileHash} from './draft.mjs';
import {fail,acousticWordEdges,captionsFor,removedRanges} from './draft-logic.mjs';
import {loadDraftStyle,copyStyleAssets,draftCss,titleMarkup,escapeHtml as esc} from './draft-style.mjs';
import {checkProject,RUNS} from './project.mjs';
const exec=promisify(execFile), sec=f=>String(Number((f/30).toFixed(9)));

export function assemblyPlan(sources,review,style){
 if(!review?.takes?.length)fail('ASSEMBLY_REVIEW','Reviewed takes required');
 const edited=sources.map((s,i)=>{
  if(s.sha256!==review.sources?.[i]?.sha256)fail('REVIEW_SOURCE','Assembly review source hash mismatch');
  if(s.transcript.identity?.source_sha256&&s.transcript.identity.source_sha256!==s.sha256)fail('SOURCE_CHANGED','Transcript belongs to another source hash');
  if(s.transcript.identity?.audio_track!==undefined&&s.transcript.identity.audio_track!==s.audio?.audioTrack)fail('AUDIO_TRACK','Selected and transcribed audio tracks differ');
  const t=acousticWordEdges(s.transcript);
  return {...t,words:t.words.map(w=>({...w}))};
 });
 for(const c of review.corrections??[]){
  const w=edited[c.sourceIndex]?.words[c.wordIndex];
  if(!w||w.text!==c.before||typeof c.after!=='string'||!c.after.trim())fail('REVIEW_CORRECTION','Correction must match source word');
  w.text=c.after;if(c.breakBefore)w.captionBreakBefore=true;if(c.joinBefore)w.captionJoinBefore=true;
 }
 let cursor=0;
 const cuts=review.takes.flatMap((take,takeIndex)=>{
  const s=sources[take.sourceIndex],t=edited[take.sourceIndex];
  if(!s||!take.reason||!take.scriptIds?.length||!Number.isInteger(take.firstWord)||!Number.isInteger(take.lastWord)||take.firstWord<0||take.lastWord<take.firstWord||take.lastWord>=t.words.length)fail('ASSEMBLY_TAKE','Invalid source, word range, script mapping or selection reason');
  const words=t.words.slice(take.firstWord,take.lastWord+1).map((w,j)=>({...w,sourceWordIndex:take.firstWord+j}));
  const duration=Number(s.probe?.format?.duration??s.duration);
  if(!Number.isFinite(duration)||words.some(w=>!Number.isFinite(w.start)||!Number.isFinite(w.end)||w.start<0||w.end<w.start||w.end>duration+.034))fail('TRANSCRIPT_TIME','Invalid assembly timestamp');
  // VAD can detect a leading/final syllable beyond ASR's word estimate.
  // Extend only within the selected lexical boundaries, never into an NG word.
  const head=words[0],tail=words.at(-1);
  const headSpeech=t.speech?.find(r=>r.end>head.start&&r.start<head.end);
  const tailSpeech=t.speech?.filter(r=>r.end>tail.start&&r.start<tail.end).at(-1);
  if(headSpeech)head.start=Math.min(head.start,Math.max(headSpeech.start,t.words[take.firstWord-1]?.end??0));
  if(tailSpeech)tail.end=Math.max(tail.end,Math.min(tailSpeech.end,t.words[take.lastWord+1]?.start??duration));
  // Keep the sentence intact; remove only independently detected pauses >=.22s
  // between complete words. Three frames of handles = 0.1s per removed pause.
  const groups=[];let g=[];
  for(const w of words){if(g.length&&w.start-g.at(-1).end>=.22&&!(t.speech??[]).some(r=>r.end>g.at(-1).end+.05&&r.start<w.start-.05)){groups.push(g);g=[];}g.push(w);}if(g.length)groups.push(g);
  return groups.map((group,part)=>{
   const previous=t.words[group[0].sourceWordIndex-1],next=t.words[group.at(-1).sourceWordIndex+1];
   const a=Math.max(0,Math.floor(group[0].start*30+1e-4)-1,previous?Math.round(previous.end*30):0),b=Math.min(Math.floor(duration*30+1e-4),Math.ceil(group.at(-1).end*30-1e-7)+2,next?Math.round(next.start*30):Infinity);
   if(b<=a)fail('ASSEMBLY_TAKE','Empty selected range');
   const c={id:'',sourceIndex:take.sourceIndex,sourceIn:a/30,sourceOut:b/30,inFrame:a,outFrame:b,start:cursor/30,duration:(b-a)/30,takeIndex,part,scriptIds:take.scriptIds,reason:take.reason,scale:style.cuts.scales[takeIndex%style.cuts.scales.length],spokenText:group.map(w=>w.text).join(' ')};
   const captionWords=[];
   for(const w of group){
    if(w.captionJoinBefore){const previous=captionWords.at(-1);if(!previous)fail('REVIEW_CORRECTION','Joined caption word requires preceding word in same speech group');previous.text+=w.text;previous.end=w.end;}
    else captionWords.push({...w});
   }
   c._captionWords=captionWords;c._speechStart=t.words[group[0].sourceWordIndex].start;c._speechEnd=t.words[group.at(-1).sourceWordIndex].end;
   return c;
  });
 });
 // Adjacent spoken sentences can touch in one continuous take. Split their
 // shared source frames once, instead of duplicating the 0.1s edge handles.
 for(let i=1;i<cuts.length;i++){
  const a=cuts[i-1],b=cuts[i];
  if(a.sourceIndex===b.sourceIndex&&a.outFrame>b.inFrame&&a._speechEnd<=b._speechStart+1e-7){
   const boundary=Math.round((a._speechEnd+b._speechStart)/2*30);
   if(boundary<=a.inFrame||boundary>=b.outFrame)fail('ASSEMBLY_OVERLAP','Invalid continuous sentence boundary');
   a.outFrame=boundary;b.inFrame=boundary;
   a.reason+='; 연속 원본 음성을 공유 경계에서 1회만 분할';b.reason+='; 연속 원본 음성을 공유 경계에서 1회만 분할';
  }
 }
 cuts.forEach((c,i)=>{
  c.id='cut'+(i+1);c.sourceIn=c.inFrame/30;c.sourceOut=c.outFrame/30;c.start=cursor/30;c.duration=(c.outFrame-c.inFrame)/30;
  c.captions=captionsFor(c._captionWords,c,{maxChars:style.caption.maxChars,maxLines:style.caption.maxLines,minFrames:9,sentenceBreak:true,fillHandles:true});
  delete c._captionWords;delete c._speechStart;delete c._speechEnd;cursor+=c.outFrame-c.inFrame;
 });
 // Reusing source audio twice is almost always an editorial mistake.
 for(let i=0;i<cuts.length;i++)for(let j=0;j<i;j++)if(cuts[i].sourceIndex===cuts[j].sourceIndex&&Math.min(cuts[i].outFrame,cuts[j].outFrame)>Math.max(cuts[i].inFrame,cuts[j].inFrame))fail('ASSEMBLY_OVERLAP',`Selected source ranges overlap: ${cuts[j].id} ${cuts[j].sourceIn}–${cuts[j].sourceOut}, ${cuts[i].id} ${cuts[i].sourceIn}–${cuts[i].sourceOut}`);
 const removed=sources.flatMap((s,i)=>removedRanges(Number(s.probe?.format?.duration??s.duration),cuts.filter(c=>c.sourceIndex===i).sort((a,b)=>a.inFrame-b.inFrame)).map(r=>{
  const text=s.transcript.words.filter(w=>(w.start+w.end)/2>=r.sourceIn&&(w.start+w.end)/2<r.sourceOut).map(w=>w.text).join(' ');
  return {...r,sourceIndex:i,text,reason:text?'중복·NG·리허설·잡담: 대본별 검토한 선택 테이크로 대체':'무음·호흡·대기',details:review.sources[i].excludedReason??null};
 }));
 const recognitionDiagnostics=sources.flatMap((s,i)=>(s.transcript.untranscribed_speech??[]).map(r=>({...r,sourceIndex:i,resolution:(review.untranscribedResolutions??[]).find(x=>x.sourceIndex===i&&Math.abs(x.start-r.start)<.001&&Math.abs(x.end-r.end)<.001)?.assessment??null})));
 const mapped=new Set(cuts.flatMap(c=>c.scriptIds));
 const script=review.script??[];
 if(script.some(s=>!s.id||!s.section||!s.text)||new Set(script.map(s=>s.id)).size!==script.length||[...mapped].some(id=>!script.some(s=>s.id===id)))fail('ASSEMBLY_SCRIPT','Invalid script mapping');
 return {cuts,removed,duration:cursor/30,frames:cursor,recognitionDiagnostics,comparison:{sentences:script.map(s=>({...s,status:mapped.has(s.id)?s.status??'included':s.status??'missing',cutIds:cuts.filter(c=>c.scriptIds.includes(s.id)).map(c=>c.id)})),missing:[...script.filter(s=>!mapped.has(s.id)),...(review.missingFragments??[])],uncertainties:[...(review.uncertainties??[]),...recognitionDiagnostics.filter(r=>!r.resolution).map(r=>({type:'untranscribed_speech',...r}))]}};
}

export async function segmentProxy(filename,output,cut,{audioTrack=0}={}){
 if(!Number.isInteger(cut.inFrame)||!Number.isInteger(cut.outFrame)||cut.inFrame<0||cut.outFrame<=cut.inFrame||!Number.isInteger(audioTrack)||audioTrack<0)fail('ASSEMBLY_RANGE','Invalid segment frames/audio track');
 try{await fs.lstat(output);fail('OUTPUT_EXISTS','Segment output already exists');}catch(e){if(e.code!=='ENOENT')throw e;}
 const temp=path.join(path.dirname(output),`.segment-${crypto.randomUUID()}.mp4`);
 try{
 // Input seek decodes the selected GOP, avoiding full 4K source transcoding.
 await exec('/opt/homebrew/bin/ffmpeg',['-v','error','-xerror','-ss',sec(cut.inFrame),'-i',filename,'-map','0:v:0','-map',`0:a:${audioTrack}`,'-t',sec(cut.outFrame-cut.inFrame),'-vf','fps=30,scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1','-c:v','libx264','-preset','veryfast','-crf','18','-pix_fmt','yuv420p','-c:a','aac','-ar','48000','-ac','2','-map_metadata','-1','-movflags','+faststart','-n',temp],{timeout:600000,maxBuffer:2*1024*1024});
 await fs.link(temp,output);
 }finally{await fs.rm(temp,{force:true});}
}
const html=(id,body,style,scale=1)=>`<!doctype html><html lang="ko"><head><meta charset="utf-8"><script src="assets/gsap.min.js"></script><style>${draftCss(style,scale)}</style></head><body>${body}<script>window.__timelines=window.__timelines||{};window.__timelines[${JSON.stringify(id)}]=gsap.timeline({paused:true});</script></body></html>`;
export async function assembleProject({sources,review,out,styleFile,title},{proxy=segmentProxy,check=checkProject}={}){
 const target=path.resolve(out);await fs.mkdir(target);let finished=false;
 try{
  const editingGuide=await (await import('./edit-guide.mjs')).writeGuideContext(target);
  const style=await loadDraftStyle(styleFile),plan=assemblyPlan(sources,review,style);
  for(const s of sources)if(await fileHash(s.filename)!==s.sha256)fail('SOURCE_CHANGED','Source changed before assembly');
  const assets=path.join(target,'assets');await fs.mkdir(assets);await copyStyleAssets(style,target);
  await fs.copyFile(path.join(RUNS,'stage0/project/assets/gsap.min.js'),path.join(assets,'gsap.min.js'));
  const hosts=[];
  for(const c of plan.cuts){
   const s=sources[c.sourceIndex],media=`assets/${c.id}.mp4`;
   await proxy(s.filename,path.join(target,media),c,{audioTrack:s.audio.audioTrack});
   const caps=c.captions.map((cap,j)=>`<p id="${c.id}-caption${j}" class="caption clip" data-start="${sec(cap.startFrame-c.inFrame)}" data-duration="${sec(cap.endFrame-cap.startFrame)}" data-track-index="1">${esc(cap.lines.join('\n'))}</p>`).join('\n');
   await fs.writeFile(path.join(target,`${c.id}.html`),html(c.id,`<div id="${c.id}-root" data-composition-id="${c.id}" data-start="0" data-duration="${c.duration}" data-fps="30" data-width="1080" data-height="1920"><div class="camera"><video id="${c.id}-video" class="clip" src="${media}" data-has-audio="true" data-start="0" data-duration="${c.duration}" data-media-start="0" data-track-index="0"></video></div>${caps}</div>`,style,c.scale));
   hosts.push(`<div id="${c.id}" class="scene clip" data-composition-id="${c.id}" data-composition-src="./${c.id}.html" data-start="${c.start}" data-duration="${c.duration}" data-playback-start="0" data-width="1080" data-height="1920" data-track-index="0"></div>`);
  }
  await fs.writeFile(path.join(target,'index.html'),html('main',`<div id="root" data-composition-id="main" data-start="0" data-duration="${plan.duration}" data-fps="30" data-width="1080" data-height="1920">${hosts.join('\n')}<p id="title" class="title clip" data-role="global" data-start="0" data-duration="${plan.duration}" data-track-index="3">${titleMarkup(title,style)}</p></div>`,style));
  const checked=await check(target);if(checked.changed)fail('ASSEMBLY_CHECK','Assembly requires normalization');
  for(const s of sources)if(await fileHash(s.filename)!==s.sha256)fail('SOURCE_CHANGED','Source changed during assembly');
  const report={version:1,title,...plan,sources:sources.map(s=>({path:s.filename,sha256:s.sha256,audio:s.audio,validation:'full audio transcribed; selected video segments decoded; unselected 4K video payload not decoded'})),style:style.raw,styleSha256:style.styleSha256,review};
  report.editingGuide=editingGuide;
  await fs.writeFile(path.join(target,'cuts.json'),JSON.stringify(report,null,2));
  finished=true;return report;
 }finally{if(!finished)await fs.rm(target,{recursive:true,force:true});}
}
