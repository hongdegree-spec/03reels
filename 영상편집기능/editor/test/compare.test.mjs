import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import {validateBlocks,resolveComparison,swapComparison} from '../compare.mjs';
import {normalizeNativeRoot} from '../native-scene.mjs';
const host=(id,start,duration,extra='')=>`<div id="${id}" data-composition-id="${id}" data-composition-src="./${id}.html" data-start="${start}" data-duration="${duration}" data-playback-start="0" data-track-index="0" ${extra}></div>`;
const html=()=>`<html><body><div id="root" data-composition-id="main" data-fps="30" data-start="0" data-duration="4"><div id="B1-main" data-hf-group="" style="display:contents">${host('a',0,1)}${host('b',1,1)}</div><div id="B2-main" data-hf-group="">${host('c',2,2)}</div>${host('B1-take1',0,3,'data-hidden="" data-role="alternative" data-label="候補" style="z-index:1"')}${host('B1-take2',0,1,'data-hidden="" data-role="alternative"')}<p id="title" data-role="global" data-start="0" data-duration="4" style="top:123px">사용자 제목</p></div></body></html>`;
const manifest=()=>({blocks:[{id:1,label:'첫 블록',mainIds:['a','b'],scriptIds:['s1'],candidates:[{id:'B1-take1',number:1,complete:true,frames:90,firstWord:0,lastWord:3},{id:'B1-take2',number:2,complete:false,frames:30,firstWord:4,lastWord:5,note:'끝 문장 없음'}]},{id:2,label:'다음',mainIds:['c'],scriptIds:['s2'],candidates:[]}]});
test('blocks partition the main track and partial candidates follow complete candidates',()=>{
 assert.doesNotThrow(()=>validateBlocks(manifest().blocks,['a','b','c']));
 for(const ids of [['b','a','c'],['a','b'],['a','b','c','d']])assert.throws(()=>validateBlocks(manifest().blocks,ids),e=>e.code==='COMPARE_BLOCKS');
 const m=manifest();m.blocks[0].candidates.reverse();assert.throws(()=>validateBlocks(m.blocks,['a','b','c']));
});
test('default comparison retains exact duration, all main scenes and current title; strips every alternative',()=>{
 const r=resolveComparison(html(),manifest());assert.equal(r.frames,120);assert.deepEqual(r.chosen,[]);assert.ok(!r.html.includes('data-role="alternative"'));assert.ok(r.html.includes('id="c"'));assert.ok(r.html.includes('style="top:123px">사용자 제목'));
});
test('explicit replacement removes a whole block, ripples later scenes and global duration in frame units',()=>{
 const r=resolveComparison(html(),manifest(),{selections:{1:1}});assert.equal(r.frames,150);assert.equal(r.duration,5);assert.ok(!r.html.includes('id="a"'));assert.ok(!r.html.includes('id="b"'));assert.match(r.html,/id="c"[^>]+data-start="3"/);assert.match(r.html,/id="title"[^>]+data-duration="5"/);assert.match(r.html,/id="B1-take1"[^>]+data-track-index="0"/);assert.ok(!r.html.includes('data-hidden'));assert.equal(r.chosen[0].oldFrames,60);
});
test('visible native layer is the same selection as CLI; multiple visible candidates fail safely',()=>{
 const visible=html().replace('data-hidden="" data-role="alternative" data-label','data-role="alternative" data-label');
 assert.deepEqual(resolveComparison(visible,manifest()).chosen,resolveComparison(html(),manifest(),{selections:{1:1}}).chosen);
 assert.throws(()=>resolveComparison(html().replaceAll('data-hidden=""',''),manifest()),e=>e.code==='COMPARE_AMBIGUOUS');
});
test('partial swap requires explicit allowance and reports missing content',()=>{
 assert.throws(()=>resolveComparison(html(),manifest(),{selections:{1:2}}),e=>e.code==='COMPARE_PARTIAL');
 const r=resolveComparison(html(),manifest(),{selections:{1:2},allowPartial:true});assert.equal(r.frames,90);assert.equal(r.chosen[0].note,'끝 문장 없음');
});
test('missing scene, user timing changes, trimmed candidate and hidden main with no replacement are rejected',()=>{
 assert.throws(()=>resolveComparison(html().replace('id="a"','id="deleted"'),manifest()),e=>e.code==='COMPARE_STALE');
 assert.throws(()=>resolveComparison(html().replace('id="c" data-composition-id="c" data-composition-src="./c.html" data-start="2"','id="c" data-composition-id="c" data-composition-src="./c.html" data-start="3"'),manifest()),e=>e.code==='COMPARE_STALE');
 assert.throws(()=>resolveComparison(html().replace('id="B1-main"','id="B1-main" data-hidden=""'),manifest()),e=>e.code==='COMPARE_EMPTY');
 assert.throws(()=>resolveComparison(html().replace('data-duration="3"','data-duration="2.5"'),manifest(),{selections:{1:1}}),e=>e.code==='COMPARE_STALE');
 assert.throws(()=>resolveComparison(html(),manifest(),{selections:{1:99}}),e=>e.code==='COMPARE_TAKE');
});
test('native main normalization ignores overlapping alternatives without lengthening baseline',()=>{
 const scenes=Object.fromEntries(['a','b','c','B1-take1','B1-take2'].map(id=>['./'+id+'.html',{duration:id==='B1-take1'?3:2,durationFrames:id==='B1-take1'?90:60}]));
 const r=normalizeNativeRoot(html(),{assets:{media:{},fonts:{}},scenes});assert.equal(r.summary.durationFrames,120);assert.equal(r.summary.mainCuts,3);
});
test('swap refuses unsafe destinations/existing output and stale Studio changes without touching source',async t=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'compare-test-'));t.after(()=>fs.rm(dir,{recursive:true,force:true}));const src=path.join(dir,'source');await fs.mkdir(src);await fs.writeFile(path.join(src,'index.html'),html());await fs.writeFile(path.join(src,'compare.json'),JSON.stringify(manifest()));
 await assert.rejects(swapComparison(src,{block:1,take:1,out:src}),e=>e.code==='COMPARE_OUTPUT');
 const out=path.join(dir,'existing');await fs.mkdir(out);await fs.writeFile(path.join(out,'keep'),'keep');await assert.rejects(swapComparison(src,{block:1,take:1,out}));assert.equal(await fs.readFile(path.join(out,'keep'),'utf8'),'keep');
 await assert.rejects(swapComparison(src,{block:1,take:1,out:path.join(dir,'stale'),check:async()=>({assetFiles:[],sourceFiles:[]}),beforeCopy:()=>fs.writeFile(path.join(src,'index.html'),html()+'<!-- saved -->')}),e=>e.code==='HASH_CONFLICT');
 assert.ok((await fs.readFile(path.join(src,'index.html'),'utf8')).endsWith('<!-- saved -->'));await assert.rejects(fs.stat(path.join(dir,'stale')),e=>e.code==='ENOENT');
});
test('actual candidate transcode keeps exact frames and embedded audio; swap copy preserves manual scene and original',async t=>{
 const {execFileSync}=await import('node:child_process');const {buildComparison}=await import('../compare.mjs');const {fileHash}=await import('../draft.mjs');
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'compare-media-'));t.after(()=>fs.rm(dir,{recursive:true,force:true}));
 const src=path.join(dir,'source');await fs.mkdir(path.join(src,'assets'),{recursive:true});
 const {loadDraftStyle,copyStyleAssets}=await import('../draft-style.mjs');await copyStyleAssets(await loadDraftStyle(),src);
 const raw=path.join(dir,'raw.mp4');execFileSync('/opt/homebrew/bin/ffmpeg',['-v','error','-f','lavfi','-i','testsrc2=s=108x192:r=30','-f','lavfi','-i','sine=f=700:r=48000','-t','3','-c:v','libx264','-c:a','aac',raw]);
 await fs.copyFile(raw,path.join(src,'assets/main.mp4'));const sha256=await fileHash(raw);
 const record={filename:raw,sha256,audio:{audioTrack:0},duration:3,transcript:{words:[{start:.23,end:1.91,text:'완성된 연속 후보.'}],speech:[]}};
 const recordFile=path.join(dir,'record.json');await fs.writeFile(recordFile,JSON.stringify(record));
 const scene='<html><head><style>.caption{left:13px}</style></head><body><div data-composition-id="a" data-start="0" data-duration="1" data-fps="30"><video id="v" src="assets/main.mp4" data-has-audio="true" data-start="0" data-duration="1"></video><p id="manual-caption" class="caption" data-start="0" data-duration="1">내가 옮긴 자막</p></div></body></html>';
 await fs.writeFile(path.join(src,'a.html'),scene);
 await fs.writeFile(path.join(src,'index.html'),`<html><body><div data-composition-id="main" data-fps="30" data-start="0" data-duration="1">${host('a',0,1)}<p id="title" data-role="global" data-start="0" data-duration="1" style="top:123px">수동 제목</p></div></body></html>`);
 const report={duration:1,sources:[{path:raw,sha256,transcriptRecord:recordFile}],review:{sources:[{sha256}],script:[{id:'s',section:'본문',text:'완성된 연속 후보.'}],corrections:[]}};const reportFile=path.join(dir,'report.json');await fs.writeFile(reportFile,JSON.stringify(report));
 const compare=path.join(dir,'compare');const made=await buildComparison({sourceProject:src,report:reportFile,out:compare,blocks:[{id:1,label:'블록',mainIds:['a'],scriptIds:['s'],candidates:[{number:1,sourceIndex:0,firstWord:0,lastWord:0,complete:true}]}]});assert.equal(made.baselineFrames,30);
 const m=JSON.parse(await fs.readFile(path.join(compare,'compare.json'))),candidate=m.blocks[0].candidates[0];assert.equal(Number(candidate.probe.streams.find(s=>s.codec_type==='video').nb_frames),candidate.frames);assert.ok(candidate.probe.streams.some(s=>s.codec_type==='audio'));
 const swapped=await swapComparison(compare,{block:1,take:1,out:path.join(dir,'swapped')});assert.equal(swapped.frames,candidate.frames);assert.equal(await fs.readFile(path.join(swapped.project,'a.html'),'utf8'),scene);assert.match(await fs.readFile(path.join(swapped.project,'index.html'),'utf8'),/top:123px/);assert.equal(await fileHash(raw),sha256);
 const audit=JSON.parse(await fs.readFile(path.join(swapped.project,'cuts.json'),'utf8'));assert.equal(audit.frames,candidate.frames);assert.equal(audit.cuts[0].sceneId,candidate.id);assert.equal(audit.review,undefined);
 assert.ok((await fs.readFile(path.join(compare,'index.html'),'utf8')).includes('data-hidden'));
 const raced=path.join(dir,'asset-race');await assert.rejects(swapComparison(compare,{block:1,take:1,out:raced,beforeCopy:()=>fs.appendFile(path.join(compare,'assets/main.mp4'),'changed during freeze')}),e=>e.code==='ASSET_CHANGED');await assert.rejects(fs.stat(raced),e=>e.code==='ENOENT');assert.equal(await fileHash(raw),sha256);
});
test('timed block groups follow ripple; preview can extend for a long hidden tail without changing main duration',()=>{
 let h=html().replace('id="B1-main" data-hf-group=""','id="B1-main" data-hf-group="" data-role="block-group" data-start="0" data-duration="2"').replace('id="B2-main" data-hf-group=""','id="B2-main" data-hf-group="" data-role="block-group" data-start="2" data-duration="2"');
 h=h.replace('data-start="0" data-duration="3"','data-start="3" data-duration="3"').replace('data-duration="4"','data-duration="6"');
 const scenes=Object.fromEntries(['a','b','c','B1-take1','B1-take2'].map(id=>['./'+id+'.html',{duration:3,durationFrames:90}]));
 const r=normalizeNativeRoot(h,{assets:{media:{},fonts:{}},scenes});assert.equal(r.summary.durationFrames,120);assert.equal(r.summary.previewFrames,180);
 const swapped=resolveComparison(h,manifest(),{selections:{1:1}});assert.equal(swapped.frames,150);assert.ok(!swapped.html.includes('id="B1-main"'));assert.match(swapped.html,/id="B2-main"[^>]+data-start="3"/);
});
