import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {execFileSync} from 'node:child_process';
import {cutsFor,captionsFor,wrap,retakeCandidates} from '../draft-logic.mjs';
import {draftArgs,draftProject,inspectFootage,inspectProbe,fileHash} from '../draft.mjs';
const word=(start,end,text='자막')=>({start,end,text});
test('cut long silence: manually expected 1–3 and 5–7 seconds, not a 7-second continuous cut',()=>{
 const r=cutsFor({duration:8,words:[word(1.15,2.85),word(5.15,6.85)],speech:[{start:1.2,end:2.8},{start:5.2,end:6.8}]});
 assert.deepEqual(r.map(c=>[c.inFrame,c.outFrame]),[[30,90],[150,210]]);
});
test('VAD tail protects final syllable beyond ASR; short pauses stay',()=>{
 const r=cutsFor({duration:6,words:[word(1.2,2),word(2.5,3)],speech:[{start:1.15,end:3.25}]});
 assert.deepEqual(r.map(c=>[c.inFrame,c.outFrame]),[[30,102]]);
});
test('padding clamps source boundaries and quantizes outward',()=>{
 const r=cutsFor({duration:2,words:[word(.02,.3),word(1.7,1.98)],speech:[{start:.02,end:.3},{start:1.7,end:1.98}]});
 assert.deepEqual(r.map(c=>[c.inFrame,c.outFrame]),[[0,18],[42,60]]);
});
test('exact 1-second unpadded silence splits; custom padding can merge touching cuts',()=>{
 const data={duration:4,words:[word(0,1),word(2,3)],speech:[{start:0,end:1},{start:2,end:3}]};
 assert.equal(cutsFor(data).length,2);assert.deepEqual(cutsFor(data,{padding:.6}).map(c=>[c.inFrame,c.outFrame]),[[0,108]]);
});
test('reject empty speech, invalid ranges and <0.6 second source',()=>{
 for(const x of [ {duration:3,words:[],speech:[]}, {duration:3,words:[word(-1,2)],speech:[word(0,2)]}, {duration:3,words:[word(1,NaN)],speech:[word(1,2)]}, {duration:.4,words:[word(.1,.3)],speech:[word(.1,.3)]}])assert.throws(()=>cutsFor(x));
});
test('caption wrapping is 14 characters per line; no HTML is interpreted here',()=>{
 assert.deepEqual(wrap('가나다라마바사아자차카타파하 다음 줄'),['가나다라마바사아자차카타파하','다음 줄']);
 const r=captionsFor([word(1.2,1.4,'짧은 말')],{inFrame:30,outFrame:90});
 assert.deepEqual([r[0].startFrame,r[0].endFrame,r[0].sourceStart,r[0].sourceEnd],[36,54,1.2,1.8]);
});
test('two captions retain source word times and never overlap',()=>{
 const r=captionsFor([word(.3,1,'가나다라마바사아자차카타파하'),word(1,2,'거너더러머버서어저처커터퍼허'),word(2.3,2.6,'마지막')],{inFrame:0,outFrame:120});
 assert.equal(r.length,2);assert.deepEqual(r.map(c=>[c.startFrame,c.endFrame]),[[9,60],[69,87]]);assert.deepEqual(r[0].lines,['가나다라마바사아자차카타파하','거너더러머버서어저처커터퍼허']);
});
test('caption at cut end shifts at most 100ms; overly dense captions are explicitly rejected',()=>{
 const r=captionsFor([word(.5,.9)],{inFrame:0,outFrame:30});assert.deepEqual([r[0].startFrame,r[0].endFrame],[12,30]);
 assert.throws(()=>captionsFor([word(.7,.95)],{inFrame:0,outFrame:30}),e=>e.code==='CAPTION_DENSITY');
});
test('retake flags matching sentences within one source and across sources without deleting words',()=>{
 const sources=[{words:[word(0,1,'오늘은 시작합니다.'),word(3,4,'오늘은 시작합니다.')]},{words:[word(0,1,'오늘은 시작합니다.')]}];
 const r=retakeCandidates(sources);assert.equal(r.length,2);assert.equal(r[0].repeat.start,3);assert.equal(r[1].repeat.sourceIndex,1);assert.equal(sources[0].words.length,2);
});
test('draft CLI supports multiple files, spaced title, client and rejects unknown/duplicate flags',()=>{
 assert.deepEqual(draftArgs(['a.mp4','b.mp4','--out','new','--title','제목 한 줄','--client','sample']),{footage:['a.mp4','b.mp4'],out:'new',title:'제목 한 줄',client:'sample'});
 for(const args of [['a'],['a','--out','x','--out','y'],['a','--bad','x']])assert.throws(()=>draftArgs(args));
});
const probe={streams:[{codec_type:'video',width:1920,height:1080,duration:'3',avg_frame_rate:'30/1',side_data_list:[{rotation:90}]},{codec_type:'audio'}]};
test('inspection records rotation and actual VFR frame deltas; rejects AV offsets',()=>{
 assert.equal(inspectProbe(probe,[{best_effort_timestamp_time:'0'},{best_effort_timestamp_time:'.033333'},{best_effort_timestamp_time:'.1'}]).vfr,true);
 assert.equal(inspectProbe(probe,[{best_effort_timestamp_time:'0'},{best_effort_timestamp_time:'.033333'}]).rotation,90);
 assert.throws(()=>inspectProbe({...probe,streams:[probe.streams[0],{codec_type:'audio',start_time:'.2'}]},[]),e=>e.code==='AV_START_OFFSET');
});
async function temp(t){const dir=await fs.mkdtemp(path.join(os.tmpdir(),'draft-test-'));t.after(()=>fs.rm(dir,{recursive:true,force:true}));return dir;}
test('existing output is refused without touching files or inspecting input',async t=>{
 const dir=await temp(t);await fs.writeFile(path.join(dir,'keep'),'untouched');
 await assert.rejects(draftProject({footage:['anything'],out:dir},{inspect:()=>assert.fail('must not inspect')}),e=>e.code==='OUTPUT_EXISTS');assert.equal(await fs.readFile(path.join(dir,'keep'),'utf8'),'untouched');
});
test('real decoder rejects corrupted MP4 and video with no audio',async t=>{
 const dir=await temp(t),bad=path.join(dir,'bad.mp4'),silentVideo=path.join(dir,'no-audio.mp4');await fs.writeFile(bad,'not an mp4');
 await assert.rejects(inspectFootage(bad),e=>e.code==='MEDIA_INVALID');
 execFileSync('/opt/homebrew/bin/ffmpeg',['-v','error','-f','lavfi','-i','color=size=32x32:rate=30','-t','1','-c:v','libx264',silentVideo]);
 await assert.rejects(inspectFootage(silentVideo),e=>e.code==='NO_AUDIO');
});
test('failed speech detection removes only its new output; original remains byte identical',async t=>{
 const dir=await temp(t),input=path.join(dir,'camera.mp4'),out=path.join(dir,'new');await fs.writeFile(input,'camera bytes');const sha=await fileHash(input);
 await assert.rejects(draftProject({footage:[input],out},{inspect:async()=>({duration:2}),transcribe:async()=>({identity:{source_sha256:sha},words:[],speech:[]})}),e=>e.code==='NO_SPEECH');
 assert.equal(await fileHash(input),sha);await assert.rejects(fs.stat(out),e=>e.code==='ENOENT');
});
