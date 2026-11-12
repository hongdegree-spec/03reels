import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import {execFileSync} from 'node:child_process';
import {assemblyPlan,segmentProxy,assembleProject} from '../assembly.mjs';
import {fileHash} from '../draft.mjs';
import {verifyRenderedProbe} from '../render.mjs';
const style={cuts:{scales:[1,1.12]},caption:{maxChars:16,maxLines:1}};
const source=()=>({sha256:'a',duration:20,transcript:{words:[{start:1,end:2,text:'첫 문장.'},{start:8,end:9,text:'다음 문장.'},{start:10,end:11,text:'또 다음.'}],speech:[]}});
const review=()=>({sources:[{sha256:'a'}],script:[{id:'hook',section:'후킹',text:'첫 문장.'},{id:'body',section:'본문',text:'다음 문장.'},{id:'cta',section:'CTA',text:'마무리'}],takes:[{sourceIndex:0,firstWord:1,lastWord:2,scriptIds:['body'],reason:'마지막 완성 테이크'},{sourceIndex:0,firstWord:0,lastWord:0,scriptIds:['hook'],reason:'완성 후킹'}]});
test('explicit cross-source script order, silence trim, source coordinates, captions and missing CTA',()=>{
 const r=review(),s=[source(),{...source(),sha256:'b'}];r.sources.push({sha256:'b'});r.takes[0].sourceIndex=1;
 s[0].transcript.untranscribed_speech=[{start:15,end:15.2,reason:'no words'}];
 const p=assemblyPlan(s,r,style);
 assert.equal(p.recognitionDiagnostics[0].sourceIndex,0);assert.equal(p.comparison.uncertainties[0].type,'untranscribed_speech');
 r.untranscribedResolutions=[{sourceIndex:0,start:15,end:15.2,assessment:'nonverbal noise reviewed'}];
 assert.equal(assemblyPlan(s,r,style).comparison.uncertainties.length,0);
 assert.deepEqual(p.cuts.map(c=>c.sourceIndex),[1,1,0]);assert.deepEqual(p.cuts.map(c=>c.scale),[1,1,1.12]);
 assert.equal(p.comparison.missing[0].id,'cta');assert.equal(p.comparison.sentences[1].cutIds.length,2);
 assert.ok(p.cuts.every(c=>c.captions.length&&c.captions.every(cap=>cap.lines.length===1&&cap.lines[0].length<=16)));
 assert.equal(p.cuts[0].start,0);assert.equal(p.cuts[1].start,p.cuts[0].duration);
 assert.ok(p.removed.some(r=>r.sourceIndex===0&&r.sourceIn===0));
});
test('spelling correction joins split Korean prefix while preserving its complete speech interval',()=>{
 const s=source();s.transcript.words=[{start:1,end:1.2,text:'비'},{start:1.2,end:2,text:'전문가가'}];
 const r=review();r.takes=[{sourceIndex:0,firstWord:0,lastWord:1,scriptIds:['body'],reason:'완성 문장'}];
 r.corrections=[{sourceIndex:0,wordIndex:1,before:'전문가가',after:'전문가가',joinBefore:true}];
 const p=assemblyPlan([s],r,style);assert.equal(p.cuts[0].captions[0].lines[0],'비전문가가');
 assert.equal(p.cuts[0].captions[0].wordStart,1);assert.equal(p.cuts[0].captions[0].wordEnd,2);
});
test('continuous original sentences split at a common frame without repeating audio handles',()=>{
 const s=source();s.transcript.words=[{start:1,end:2,text:'첫 문장.'},{start:2,end:3,text:'다음 문장.'}];
 const r=review();r.takes=[{sourceIndex:0,firstWord:0,lastWord:0,scriptIds:['hook'],reason:'후킹'},{sourceIndex:0,firstWord:1,lastWord:1,scriptIds:['body'],reason:'본문'}];
 const p=assemblyPlan([s],r,style);
 assert.equal(p.cuts[0].outFrame,p.cuts[1].inFrame);assert.equal(p.frames,63);
 assert.equal(p.cuts[0].duration+p.cuts[1].duration,p.duration);
 assert.deepEqual(p.cuts.map(c=>c.scale),[1,1.12]);
});
test('independent speech protects syllables outside ASR edges and voiced gaps between words',()=>{
 const s=source();s.transcript.words=[{start:1,end:1.5,text:'첫'},{start:1.9,end:2.5,text:'문장.'}];s.transcript.speech=[{start:.9,end:2.6}];
 const r=review();r.takes=[{sourceIndex:0,firstWord:0,lastWord:1,scriptIds:['hook'],reason:'완성 발화'}];
 const p=assemblyPlan([s],r,style);assert.equal(p.cuts.length,1);assert.equal(p.cuts[0].inFrame,26);assert.equal(p.cuts[0].outFrame,80);
});
test('a selected retake never adds a padding frame from an immediately preceding NG word',()=>{
 const s=source();s.transcript.words=[{start:1,end:2,text:'실수'},{start:2,end:3,text:'완성 문장.'},{start:3,end:4,text:'다음 NG'}];
 const r=review();r.takes=[{sourceIndex:0,firstWord:1,lastWord:1,scriptIds:['hook'],reason:'완성 재촬영'}];
 const c=assemblyPlan([s],r,style).cuts[0];assert.equal(c.inFrame,60);assert.equal(c.outFrame,90);
});
test('VAD extensions on both sides of a short lexical gap share audio once at its midpoint',()=>{
 const s=source();s.transcript.words=[{start:1,end:2,text:'앞 문장.'},{start:2.06,end:3,text:'뒤 문장.'}];s.transcript.speech=[{start:.9,end:3.1}];
 const r=review();r.takes=[{sourceIndex:0,firstWord:0,lastWord:0,scriptIds:['hook'],reason:'앞'},{sourceIndex:0,firstWord:1,lastWord:1,scriptIds:['body'],reason:'뒤'}];
 const p=assemblyPlan([s],r,style);assert.equal(p.cuts[0].outFrame,61);assert.equal(p.cuts[1].inFrame,61);assert.equal(p.frames,69);
});
test('reject mismatched ASR source identity and audio track before assembling reviewed ranges',()=>{
 const s=source();s.transcript.identity={source_sha256:'other'};
 assert.throws(()=>assemblyPlan([s],review(),style),e=>e.code==='SOURCE_CHANGED');
 s.transcript.identity={source_sha256:'a',audio_track:1};s.audio={audioTrack:0};
 assert.throws(()=>assemblyPlan([s],review(),style),e=>e.code==='AUDIO_TRACK');
});
test('reject stale source/correction, overlapping reuse, invalid ranges and unknown script ids',()=>{
 for(const edit of [r=>r.sources[0].sha256='bad',r=>r.corrections=[{sourceIndex:0,wordIndex:0,before:'wrong',after:'교정'}],r=>r.takes.push(r.takes[0]),r=>r.takes[0].lastWord=999,r=>r.takes[0].scriptIds=['unknown']]){
  const r=review();edit(r);assert.throws(()=>assemblyPlan([source()],r,style));
 }
});
test('actual selected-only transcode maps nonzero source time and requested audio; preserves original and refuses overwrite',async t=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'assembly-'));t.after(()=>fs.rm(dir,{recursive:true,force:true}));
 const input=path.join(dir,'source.mp4'),output=path.join(dir,'selected.mp4');
 execFileSync('/opt/homebrew/bin/ffmpeg',['-v','error','-f','lavfi','-i','testsrc2=s=108x192:r=30','-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-f','lavfi','-i','sine=f=880:r=48000','-t','3','-map','0:v','-map','1:a','-map','2:a','-c:v','libx264','-c:a','aac',input]);
 const before=await fileHash(input);await segmentProxy(input,output,{inFrame:45,outFrame:75},{audioTrack:1});
 const r={sources:[{sha256:before}],script:[{id:'hook',section:'후킹',text:'안녕하세요.'}],takes:[{sourceIndex:0,firstWord:0,lastWord:0,scriptIds:['hook'],reason:'검토된 테이크'}]};
 const src={filename:input,sha256:before,duration:3,audio:{audioTrack:1},transcript:{words:[{start:.5,end:1.5,text:'안녕하세요.'}],speech:[]}};
 const project=path.join(dir,'project');const assembled=await assembleProject({sources:[src],review:r,out:project,title:'테스트 제목'});
 assert.equal(assembled.comparison.missing.length,0);assert.equal(assembled.cuts[0].sourceIn,14/30);
 assert.match(await fs.readFile(path.join(project,'index.html'),'utf8'),/테스트 제목/);
 assert.match(await fs.readFile(path.join(project,'cut1.html'),'utf8'),/data-media-start="0"/);

 const probe=JSON.parse(execFileSync('/opt/homebrew/bin/ffprobe',['-v','error','-show_streams','-show_format','-of','json',output]));
 assert.equal(verifyRenderedProbe(probe,1),true);assert.equal(await fileHash(input),before);
 const pcm=execFileSync('/opt/homebrew/bin/ffmpeg',['-v','error','-i',output,'-vn','-ac','1','-ar','16000','-f','f32le','-']);
 const samples=new Float32Array(pcm.buffer,pcm.byteOffset,pcm.byteLength/4);assert.ok(Math.sqrt(samples.reduce((n,v)=>n+v*v,0)/samples.length)>.01);
 await assert.rejects(segmentProxy(input,output,{inFrame:0,outFrame:30}));
});
test('failed assembly removes only reserved new project, never an existing output',async t=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'assembly-failure-'));t.after(()=>fs.rm(dir,{recursive:true,force:true}));
 const target=path.join(dir,'new');
 await assert.rejects(assembleProject({out:target,sources:[],review:{},styleFile:'/missing'}));
 await assert.rejects(fs.stat(target),e=>e.code==='ENOENT');
 await fs.mkdir(target);await fs.writeFile(path.join(target,'keep'),'keep');
 await assert.rejects(assembleProject({out:target}));assert.equal(await fs.readFile(path.join(target,'keep'),'utf8'),'keep');
});
