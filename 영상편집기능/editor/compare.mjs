// Studio comparison lanes use native data-hidden (picture AND embedded sound).
// Rendering resolves the visible selection into ordinary, non-overlapping scenes.
import fs from 'node:fs/promises';
import path from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {documentModel,attributeEditor} from './normalizer.mjs';
import {attr} from './native-scene.mjs';
import {assemblyPlan} from './assembly.mjs';
import {loadDraftStyle,draftCss,escapeHtml as esc} from './draft-style.mjs';
import {fileHash} from './draft.mjs';
import {hash,checkProject,acquireLock,assertAssetsUnchanged,assertSourcesUnchanged} from './project.mjs';
const exec=promisify(execFile),fps=30;
const fail=(code,message)=>{throw Object.assign(new Error(message),{code});};
const has=(n,k)=>attr(n,k)!==undefined;
const frame=(n,k)=>Math.round(Number(attr(n,k))*fps);
const sceneHosts=html=>documentModel(html).nodes.filter(n=>has(n,'data-composition-src'));
const skip=src=>!path.relative('.',src).split(path.sep).some(x=>['node_modules','.hyperframes','.thumbnails','.waveform-cache'].includes(x));
export async function comparisonManifest(project){try{return JSON.parse(await fs.readFile(path.join(project,'compare.json'),'utf8'));}catch(e){if(e.code==='ENOENT')return null;throw e;}}
export function validateBlocks(blocks,mainIds){
 if(!Array.isArray(blocks)||!blocks.length)fail('COMPARE_BLOCKS','Blocks required');
 const flat=blocks.flatMap(b=>b.mainIds??[]);
 if(JSON.stringify(flat)!==JSON.stringify(mainIds)||new Set(flat).size!==flat.length)fail('COMPARE_BLOCKS','Blocks must partition the current main scenes once, in order');
 if(new Set(blocks.map(b=>b.id)).size!==blocks.length)fail('COMPARE_BLOCKS','Duplicate block');
 for(const b of blocks){
  if(!Number.isInteger(b.id)||b.id<1||!b.label||!b.mainIds.length||!b.scriptIds?.length||!Array.isArray(b.candidates)||b.candidates.length>5)fail('COMPARE_BLOCKS','Invalid block or candidate count');
  if(b.candidates.some((c,i)=>c.number!==i+1||typeof c.complete!=='boolean'||!Number.isInteger(c.firstWord)||!Number.isInteger(c.lastWord)||c.lastWord<c.firstWord))fail('COMPARE_TAKE','Invalid candidate numbering/range');
  if(b.candidates.some((c,i)=>c.complete&&b.candidates.slice(0,i).some(p=>!p.complete)))fail('COMPARE_ORDER','Partial candidates must follow complete ones');
 }
}
// Only edits placement and duration attributes. Retains current scene files,
// typography, title markup, drag offsets and unrelated Studio edits verbatim.
export function resolveComparison(html,manifest,{selections={},allowPartial=false}={}){
 const hosts=sceneHosts(html),byId=new Map(hosts.map(n=>[attr(n,'id'),n]));
 const mainIds=manifest.blocks.flatMap(b=>b.mainIds);
 for(const id of mainIds)if(!byId.has(id))fail('COMPARE_STALE',`Main scene ${id} was deleted; rebuild block bindings before swapping`);
 const alternatives=new Set(manifest.blocks.flatMap(b=>b.candidates.map(c=>c.id)));
 if(hosts.some(n=>!mainIds.includes(attr(n,'id'))&&!alternatives.has(attr(n,'id'))))fail('COMPARE_STALE','Unbound scene added in Studio');
 const root=documentModel(html).nodes.find(n=>attr(n,'data-composition-id')==='main'&&!has(n,'data-composition-src'));
 if(!root)fail('COMPARE_ROOT','Missing main root');
 let cursor=0,previousEnd=0;const placements=[],chosen=[];
 for(const b of manifest.blocks){
  const main=b.mainIds.map(id=>byId.get(id));
  // Refuse to interpret user-created gaps/overlaps as an implicit ripple edit.
  for(const n of main){if(frame(n,'data-start')!==previousEnd)fail('COMPARE_STALE','Main timing changed; refresh block bindings first');previousEnd+=frame(n,'data-duration');}
  const visible=b.candidates.filter(c=>{const n=byId.get(c.id);if(!n)fail('COMPARE_STALE',`Missing candidate ${c.id}`);return !has(n,'data-hidden');});
  const explicit=Object.hasOwn(selections,String(b.id));
  const number=explicit?Number(selections[b.id]):visible[0]?.number??0;
  if(!explicit&&visible.length>1)fail('COMPARE_AMBIGUOUS',`B${b.id}: more than one candidate visible; leave exactly one on`);
  const take=number===0?null:b.candidates.find(c=>c.number===number);
  if(number!==0&&!take)fail('COMPARE_TAKE',`Unknown block ${b.id} candidate ${number}`);
  if(take&&!take.complete&&!allowPartial)fail('COMPARE_PARTIAL',`B${b.id} candidate ${number} omits block content: ${take.note}. Use --allow-partial only when this omission is intended.`);
  const group=documentModel(html).nodes.find(n=>attr(n,'id')===`B${b.id}-main`);
  if(!take&&(main.some(n=>has(n,'data-hidden'))||group&&has(group,'data-hidden')))fail('COMPARE_EMPTY',`B${b.id}: main hidden without a replacement`);
  const blockStart=cursor;
  if(take){
   const n=byId.get(take.id);
   if(frame(n,'data-duration')!==take.frames||frame(n,'data-playback-start')!==0)fail('COMPARE_STALE','Candidate trimmed in Studio; rebuild timing/caption binding before swap');
   placements.push({n,start:cursor,frames:take.frames,main:true});chosen.push({block:b.id,take:number,id:take.id,complete:take.complete,note:take.note,oldFrames:main.reduce((s,n)=>s+frame(n,'data-duration'),0),newFrames:take.frames});cursor+=take.frames;
  }else for(const n of main){placements.push({n,start:cursor,frames:frame(n,'data-duration'),main:true});cursor+=frame(n,'data-duration');}
  if(group&&has(group,'data-start'))placements.push({n:group,start:blockStart,frames:cursor-blockStart,group:true});
 }
 const editor=attributeEditor(html);
 editor.num(root,'data-duration',cursor,'resolved comparison duration');
 for(const n of documentModel(html).nodes.filter(n=>attr(n,'data-role')==='global'))editor.num(n,'data-duration',cursor,'global duration after block ripple');
 // attributeEditor has frame units; removals are applied separately below.
 for(const p of placements){editor.num(p.n,'data-start',p.start,'block ripple');if(p.group)editor.num(p.n,'data-duration',p.frames,'block duration');else editor.set(p.n,'data-track-index','0','resolved main lane');}
 let out=editor.apply();
 // Parse again after length-changing patches; never use stale string offsets.
 const keep=new Set(placements.map(p=>attr(p.n,'id'))),parsed=documentModel(out);
 const removals=parsed.nodes.filter(n=>has(n,'data-composition-src')&&!keep.has(attr(n,'id'))).map(n=>[n.sourceCodeLocation.startOffset,n.sourceCodeLocation.endOffset]);
 for(const [a,b] of removals.sort((a,b)=>b[0]-a[0]))out=out.slice(0,a)+out.slice(b);
 // Native visibility belongs to preview selection, not to the resolved main.
 out=out.replace(/(<div\b[^>]*\bid="(?:B\d+-main|B\d+-take\d+)"[^>]*)(>)/g,(all,tag,end)=>tag.replace(/\sdata-hidden(?:="[^"]*")?/g,'').replace(/\sdata-role="alternative"/g,'')+end);
 // A replaced block's old group is empty; remove that wrapper only.
 const finalNodes=documentModel(out).nodes,remainingHosts=finalNodes.filter(n=>has(n,'data-composition-src'));
 const empty=finalNodes.filter(n=>attr(n,'data-role')==='block-group'&&!remainingHosts.some(h=>{let p=h.parentNode;while(p&&p!==n)p=p.parentNode;return p===n;}));
 for(const n of empty.sort((a,b)=>b.sourceCodeLocation.startOffset-a.sourceCodeLocation.startOffset))out=out.slice(0,n.sourceCodeLocation.startOffset)+out.slice(n.sourceCodeLocation.endOffset);
 return {html:out,frames:cursor,duration:cursor/fps,chosen};
}
export function resolvedCutReport(report,manifest,resolved){
 const cuts=[];
 for(const host of sceneHosts(resolved.html).sort((a,b)=>frame(a,'data-start')-frame(b,'data-start'))){
  const id=attr(host,'id'),start=frame(host,'data-start')/30;
  const candidate=manifest.blocks.flatMap(b=>b.candidates).find(c=>c.id===id);
  if(candidate){for(const [i,c] of candidate.plan.entries())cuts.push({...c,id:`${id}-part${i+1}`,sceneId:id,start:start+c.start,scale:candidate.scales?.[i]??report.style?.cuts?.punch_in?.scale_alt?.[i%(report.style?.cuts?.punch_in?.scale_alt?.length||1)]??c.scale});}
  else {const c=report.cuts?.find(c=>c.id===id);if(!c)fail('COMPARE_AUDIT','Scene has no source mapping');cuts.push({...c,sceneId:id,start});}
 }
 const comparison={...report.comparison};
 if(comparison.sentences)comparison.sentences=comparison.sentences.map(s=>({...s,cutIds:cuts.filter(c=>c.scriptIds.includes(s.id)).map(c=>c.id)}));
 comparison.uncertainties=[...(comparison.uncertainties??[]),...resolved.chosen.map(c=>({block:c.block,take:c.take,type:c.complete?'spoken_block_variant':'partial_block_replacement',note:c.note}))];
 return {...report,cuts,duration:resolved.duration,frames:resolved.frames,comparison,review:undefined,previousReview:report.review,reviewNote:'Current native HTML is authoritative. previousReview belongs to the pre-swap edit; do not replay it.',swap:resolved.chosen};
}
async function htmlRevision(project){
 const names=(await fs.readdir(project)).filter(f=>f.endsWith('.html')||f==='compare.json').sort();
 return hash((await Promise.all(names.map(async f=>f+'\0'+await fs.readFile(path.join(project,f),'utf8')))).join('\0'));
}
export async function swapComparison(project,{block,take,out,allowPartial=false,selections={},beforeCopy,check=checkProject}={}){
 project=await fs.realpath(project);const manifest=await comparisonManifest(project);if(!manifest)fail('COMPARE_REQUIRED','Project has no compare.json');
 if(block!==undefined){if(!manifest.blocks.some(b=>b.id===Number(block))||!Number.isInteger(Number(take))||Number(take)<0)fail('COMPARE_TAKE','Known block and nonnegative take required');selections={...selections,[block]:Number(take)};}
 const requested=path.resolve(out??`${project}-swap-${Date.now()}`);
 const target=path.join(await fs.realpath(path.dirname(requested)),path.basename(requested));
 if(target===project||target.startsWith(project+path.sep)||project.startsWith(target+path.sep))fail('COMPARE_OUTPUT','Swap writes a separate sibling project; --out must be outside input');
 const release=await acquireLock(project,'compare');let reserved=false,success=false;
 try{
  const sourceCheck=await check(project);
  const revision=await htmlRevision(project),html=await fs.readFile(path.join(project,'index.html'),'utf8');
  const resolved=resolveComparison(html,manifest,{selections,allowPartial});
  await beforeCopy?.();await fs.mkdir(target);reserved=true;
  await fs.cp(project,target,{recursive:true,filter:skip});
  await assertAssetsUnchanged(sourceCheck.assetFiles);await assertSourcesUnchanged(sourceCheck.sourceFiles);
  if(await htmlRevision(project)!==revision||await htmlRevision(target)!==revision)fail('HASH_CONFLICT','Studio saved while freezing swap; source untouched, retry after save');
  await fs.writeFile(path.join(target,'index.html'),resolved.html);
  await fs.rename(path.join(target,'compare.json'),path.join(target,'comparison-origin.json'));
  // cuts.json in a resolved copy is an audit of its new main timeline.
  const audit={version:1,sourceProject:project,sourceRevision:revision,...resolved,html:undefined};
  await fs.writeFile(path.join(target,'swap.json'),JSON.stringify(audit,null,2));
  const report=JSON.parse(await fs.readFile(path.join(target,'cuts.json'),'utf8'));
  await fs.writeFile(path.join(target,'cuts.json'),JSON.stringify(resolvedCutReport(report,manifest,resolved),null,2));
  const verified=await check(target);if(verified.changed||verified.summary.durationFrames!==resolved.frames)fail('COMPARE_CHECK','Resolved project requires unexpected normalization');
  success=true;return {project:target,sourceWritten:false,...audit};
 }finally{if(reserved&&!success)await fs.rm(target,{recursive:true,force:true});await release();}
}
async function fastSegment(source,output,cut,audioTrack){
 await exec('/opt/homebrew/bin/ffmpeg',['-v','error','-xerror','-hwaccel','videotoolbox','-ss',String(cut.inFrame/30),'-i',source,'-map','0:v:0','-map',`0:a:${audioTrack}`,'-t',String((cut.outFrame-cut.inFrame)/30),'-vf',`setpts=PTS-STARTPTS,fps=30,scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,tpad=stop_mode=clone:stop_duration=0.1,trim=end_frame=${cut.outFrame-cut.inFrame}`,'-frames:v',String(cut.outFrame-cut.inFrame),'-c:v','h264_videotoolbox','-b:v','6000k','-profile:v','high','-pix_fmt','yuv420p','-c:a','aac','-ar','48000','-ac','2','-map_metadata','-1','-movflags','+faststart','-n',output],{timeout:600000,maxBuffer:2e6});
}
export function candidatePlan(b,c,sources,report,style){
 const source=sources[c.sourceIndex];if(!source)fail('COMPARE_TAKE','Unknown candidate source');
 const corrections=(report.review.corrections??[]).filter(x=>x.sourceIndex===c.sourceIndex&&x.wordIndex>=c.firstWord&&x.wordIndex<=c.lastWord);
 for(let i=c.firstWord;i<=c.lastWord;i++){
  if(corrections.some(x=>x.wordIndex===i))continue;
  const before=source.transcript.words[i].text,after=before.replace(/팔레/g,'판례').replace(/승수|순서(?=를?\s*(?:하|할))/g,'승소').replace(/페레소나/g,'페르소나').replace(/팔로워하고/g,'팔로우하고').replace(/없다니깐요/g,'없다니까요').replace(/,$/u,'');
  if(before!==after)corrections.push({sourceIndex:c.sourceIndex,wordIndex:i,before,after});
 }
 const review={sources:report.review.sources,script:report.review.script,corrections,takes:[{sourceIndex:c.sourceIndex,firstWord:c.firstWord,lastWord:c.lastWord,scriptIds:b.scriptIds,reason:c.note||'연속 블록 후보'}]};
 return assemblyPlan(sources,review,style);
}
async function candidateScene(target,b,c,sources,report,style){
 const source=sources[c.sourceIndex],plan=candidatePlan(b,c,sources,report,style),id=`B${b.id}-take${c.number}`;
 const parts=[];
 for(let i=0;i<plan.cuts.length;i++){
  const cut=plan.cuts[i],file=path.join(target,'assets',`${id}-p${i}.mp4`);
  await fastSegment(source.filename,file,cut,source.audio.audioTrack);parts.push(file);
 }
 const media=`assets/${id}.mp4`,output=path.join(target,media);
 if(parts.length===1)await fs.rename(parts[0],output);
 else {
  // Decode+reset each AAC segment; stream-copy concatenation can repeat priming.
  const filter=parts.map((_,i)=>`[${i}:v]setpts=PTS-STARTPTS[v${i}];[${i}:a]asetpts=N/SR/TB[a${i}]`).join(';')+';'+parts.map((_,i)=>`[v${i}][a${i}]`).join('')+`concat=n=${parts.length}:v=1:a=1[v][a]`;
  await exec('/opt/homebrew/bin/ffmpeg',['-v','error','-xerror',...parts.flatMap(f=>['-i',f]),'-filter_complex',filter,'-map','[v]','-map','[a]','-r','30','-c:v','h264_videotoolbox','-b:v','6000k','-pix_fmt','yuv420p','-c:a','aac','-ar','48000','-ac','2','-t',String(plan.duration),'-movflags','+faststart','-n',output],{timeout:600000,maxBuffer:2e6});
  await Promise.all(parts.map(f=>fs.unlink(f)));
 }
 const probe=JSON.parse((await exec('/opt/homebrew/bin/ffprobe',['-v','error','-show_streams','-show_format','-of','json',output])).stdout);
 const v=probe.streams.find(s=>s.codec_type==='video');if(v.width!==1080||v.height!==1920||v.r_frame_rate!=='30/1'||Math.abs(Number(v.nb_frames)-plan.frames)>0)fail('COMPARE_MEDIA',`Candidate ${id}: actual ${v.nb_frames} vs plan ${plan.frames}, ${JSON.stringify(plan.cuts.map(c=>({in:c.inFrame,out:c.outFrame})))}`);
 let capIndex=0;
 const caps=plan.cuts.flatMap(cut=>cut.captions.map(cap=>`<p id="${id}-caption${capIndex++}" class="caption clip" data-start="${cut.start+(cap.startFrame-cut.inFrame)/30}" data-duration="${(cap.endFrame-cap.startFrame)/30}" data-track-index="1">${esc(cap.lines.join('\n'))}</p>`)).join('\n');
 const scales=plan.cuts.map((cut,i)=>`tl.set('#${id}-camera',{scale:${style.cuts.scales[i%style.cuts.scales.length]},transformOrigin:'50% 42%'},${cut.start});`).join('');
 const html=`<!doctype html><html lang="ko"><head><meta charset="utf-8"><script src="assets/gsap.min.js"></script><style>${draftCss(style)}#${id}-camera{transform-origin:50% 42%}</style></head><body><div id="${id}-root" data-composition-id="${id}" data-start="0" data-duration="${plan.duration}" data-fps="30" data-width="1080" data-height="1920"><div id="${id}-camera" class="camera"><video id="${id}-video" class="clip" playsinline src="${media}" data-has-audio="true" data-start="0" data-duration="${plan.duration}" data-media-start="0" data-track-index="0"></video></div>${caps}</div><script>window.__timelines=window.__timelines||{};(()=>{const tl=gsap.timeline({paused:true});${scales}window.__timelines[${JSON.stringify(id)}]=tl;})();</script></body></html>`;
 await fs.writeFile(path.join(target,id+'.html'),html);
 return {...c,scales:plan.cuts.map((_,i)=>style.cuts.scales[i%style.cuts.scales.length]),id,scene:'./'+id+'.html',media,frames:plan.frames,duration:plan.duration,rawStart:source.transcript.words[c.firstWord].start,rawEnd:source.transcript.words[c.lastWord].end,sourceFile:path.basename(source.filename),sourceSha256:source.sha256,transcript:source.transcript.words.slice(c.firstWord,c.lastWord+1).map(w=>w.text).join(' '),plan:plan.cuts,probe};
}
export async function buildComparison(config){
 const source=await fs.realpath(config.sourceProject),target=path.resolve(config.out);
 if(target===source||target.startsWith(source+path.sep))fail('COMPARE_OUTPUT','Comparison must be a separate sibling copy');
 const report=JSON.parse(await fs.readFile(config.report,'utf8')),html=await fs.readFile(path.join(source,'index.html'),'utf8');
 validateBlocks(config.blocks,sceneHosts(html).map(n=>attr(n,'id')));
 const sources=await Promise.all(report.sources.map(async s=>JSON.parse(await fs.readFile(s.transcriptRecord,'utf8'))));
 for(let i=0;i<sources.length;i++)if(sources[i].sha256!==report.sources[i].sha256||await fileHash(sources[i].filename)!==sources[i].sha256)fail('SOURCE_CHANGED','Original differs from transcript identity');
 const style=await loadDraftStyle(config.styleFile),revision=await htmlRevision(source);
 for(const b of config.blocks)for(const c of b.candidates)candidatePlan(b,c,sources,report,style);
 let reserved=false,success=false;
 try{
  await fs.mkdir(target);reserved=true;await fs.cp(source,target,{recursive:true,filter:skip});
  if(await htmlRevision(source)!==revision||await htmlRevision(target)!==revision)fail('HASH_CONFLICT','Source changed during copy');
  await fs.writeFile(path.join(target,'cuts.json'),JSON.stringify(report,null,2));
  const blocks=[];let lane=4;
  for(const b of config.blocks){
   const main=sceneHosts(html).filter(n=>b.mainIds.includes(attr(n,'id'))),startFrame=frame(main[0],'data-start'),mainFrames=main.reduce((s,n)=>s+frame(n,'data-duration'),0);
   const candidates=[];
   for(const c of b.candidates){const take=await candidateScene(target,b,c,sources,report,style);take.trackIndex=lane++;take.deltaFrames=take.frames-mainFrames;take.label=`B${b.id}-후보${c.number}${c.complete?'':' [부분]'} (${take.sourceFile.replace('.mp4','')} ${Math.floor(take.rawStart/60)}:${(take.rawStart%60).toFixed(1).padStart(4,'0')}, ${take.duration.toFixed(1)}초, 메인대비 ${take.deltaFrames>=0?'+':''}${(take.deltaFrames/30).toFixed(1)}초)`;candidates.push(take);}
   blocks.push({...b,startFrame,mainFrames,candidates});
   process.stderr.write(`B${b.id}: ${candidates.length} candidates ready\n`);
  }
  let out=html;
  // Untimed native groups permit one eye toggle per main block in Layers.
  for(const b of [...blocks].reverse()){
   const nodes=sceneHosts(out).filter(n=>b.mainIds.includes(attr(n,'id'))),a=nodes[0].sourceCodeLocation.startOffset,z=nodes.at(-1).sourceCodeLocation.endOffset;
   out=out.slice(0,a)+`<div id="B${b.id}-main" data-hf-group="" data-role="block-group" data-start="${b.startFrame/30}" data-duration="${b.mainFrames/30}" data-track-index="0" data-label="B${b.id}-${esc(b.label)} 메인" style="display:contents">`+out.slice(a,z)+'</div>'+out.slice(z);
  }
  const alternatives=blocks.flatMap(b=>b.candidates.map(c=>`<div id="${c.id}" class="scene clip" data-role="alternative" data-label="${esc(c.label)}" data-timeline-label="${esc(c.label)}" data-composition-id="${c.id}" data-composition-src="${c.scene}" data-start="${b.startFrame/30}" data-duration="${c.duration}" data-playback-start="0" data-width="1080" data-height="1920" data-track-index="${c.trackIndex}" data-hidden="" style="z-index:1"></div>`)).join('\n');
  const root=documentModel(out).nodes.find(n=>attr(n,'data-composition-id')==='main'&&!has(n,'data-composition-src'));
  const at=root.sourceCodeLocation.endTag.startOffset;out=out.slice(0,at)+alternatives+out.slice(at);
  const previewFrames=Math.max(Math.round(report.duration*30),...blocks.flatMap(b=>b.candidates.map(c=>b.startFrame+c.frames)));
  const rootEd=attributeEditor(out);rootEd.num(root,'data-duration',previewFrames,'comparison preview envelope');
  for(const g of documentModel(out).nodes.filter(n=>attr(n,'data-role')==='global'))rootEd.num(g,'data-duration',previewFrames,'comparison title envelope');out=rootEd.apply();
  await fs.writeFile(path.join(target,'index.html'),out);
  const manifest={version:1,kind:'native-block-comparison',sourceProject:source,sourceRevision:revision,baselineFrames:Math.round(report.duration*30),sources:report.sources,styleSha256:style.styleSha256,blocks,instructions:'Layers에서 B번호 메인을 숨기고 후보 하나만 표시. CLI render는 표시 후보를 블록 교체하고 ripple. 부분 후보는 --allow-partial 필요. Studio 자체 Export는 ripple 교체를 하지 않음.',nativeContract:{version:'0.8.211',visibility:'data-hidden',label:'data-timeline-label / data-label',lane:'data-track-index',stacking:'CSS z-index',singleToggleSolo:false}};
  await fs.writeFile(path.join(target,'compare.json'),JSON.stringify(manifest,null,2));
  const verified=await checkProject(target);if(verified.changed)fail('COMPARE_CHECK','Baseline main timeline requires normalization');
  const baseline=resolveComparison(out,manifest);if(baseline.frames!==manifest.baselineFrames)fail('COMPARE_CHECK','Baseline duration differs from frozen main');
  success=true;return {project:target,blocks:blocks.map(b=>({id:b.id,label:b.label,candidates:b.candidates.length,complete:b.candidates.filter(c=>c.complete).length})),baselineFrames:manifest.baselineFrames};
 }finally{if(reserved&&!success)await fs.rm(target,{recursive:true,force:true});}
}
