import test,{after} from 'node:test';
import os from 'node:os';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {normalizeNativeRoot,validateScene} from '../native-scene.mjs';
import {EDITOR,RUNS,normalizeProject,hash} from '../project.mjs';
const assets={media:{'v.mp4':{exists:true,duration:7,hasAudio:true}},fonts:{}};
const scenes={'one.html':{duration:7,durationFrames:210},'two.html':{duration:7,durationFrames:210}};
const host=(id,src,start,duration=7,offset=0,extra='')=>`<div id="${id}" data-composition-id="${id}" data-composition-src="${src}" data-start="${start}" data-duration="${duration}" data-playback-start="${offset}" ${extra}></div>`;
const doc=content=>`<!doctype html><div id="root" data-composition-id="main" data-start="0" data-duration="14">${content}</div>`;
const run=html=>normalizeNativeRoot(html,{assets,scenes});
const attr=(html,id,key)=>new RegExp(`id="${id}"[^>]*${key}="([^"]+)"`).exec(html)?.[1];
test('native deletion: second scene moves to 0, no child copies or caption regeneration',()=>{
 const r=run(doc(host('second','two.html',7)));assert.equal(r.summary.durationSeconds,7);assert.equal(attr(r.html,'second','data-start'),'0');assert.equal(attr(r.html,'root','data-duration'),'7');assert.equal(run(r.html).changed,false);
});
test('native split and trim: offset 3 kept; later scene moves 7 to 6, total 13',()=>{
 const r=run(doc(host('first','one.html',0,3)+host('part','one.html',3,3,3)+host('second','two.html',7)));
 assert.equal(r.summary.durationSeconds,13);assert.equal(attr(r.html,'part','data-playback-start'),'3');assert.equal(attr(r.html,'second','data-start'),'6');
});
test('native keep-gap and round frame boundaries',()=>{
 const r=run(doc(host('first','one.html',0,3.01)+host('second','two.html',4,7,0,'data-keep-gap="true"')));
 assert.equal(r.summary.durationSeconds,11);assert.equal(attr(r.html,'first','data-duration'),'3');assert.equal(attr(r.html,'second','data-start'),'4');
});
test('native rejects overlap, NaN, host source overflow, missing scene',()=>{
 for(const content of [host('a','one.html',0)+host('b','two.html',6),host('a','one.html','NaN'),host('a','one.html',0,7,1),host('a','missing.html',0)])assert.throws(()=>run(doc(content)));
});
test('native root preserves styles and untouched source bytes',()=>{
 const input=doc(host('a','one.html',0,7,0,"style='color: red' data-custom='x&amp;y'"));const r=run(input);assert.ok(r.html.includes("style='color: red' data-custom='x&amp;y'"));assert.equal(run(r.html).changes.length,0);
});
const scene='<div data-composition-id="one" data-duration="7"><video src="v.mp4" data-has-audio="true" data-start="0" data-duration="7"></video><p data-start="3.5" data-duration="3.3">한글</p></div>';
test('scene validation checks embedded audio, font, ranges and frame grid',()=>{
 assert.equal(validateScene(scene,assets).durationFrames,210);
 for(const bad of [scene.replace('true','false'),scene.replace('3.3','4'),scene.replace('3.5','3.51'),scene.replace('<p','<div data-composition-src="deep.html"></div><p')])assert.throws(()=>validateScene(bad,assets));
 assert.throws(()=>validateScene('<style>@font-face{src:url(missing.woff2)}</style>'+scene,assets),e=>e.code==='FONT_MISSING');
});
const scratch=[];after(async()=>{await Promise.all(scratch.map(dir=>fs.rm(dir,{recursive:true,force:true})));});
async function fixture(){const dir=await fs.mkdtemp(path.join(process.env.REELS_TEST_TMP??os.tmpdir(),'reels-native-'));scratch.push(dir);const project=path.join(dir,'project');await fs.cp(path.resolve(EDITOR,'../.runs/stage1b/a'),project,{recursive:true});await fs.copyFile(path.resolve(EDITOR,'../.runs/stage1b/evidence/a-baseline.html'),path.join(project,'index.html'));return {project,runs:path.join(dir,'runs'),file:path.join(project,'index.html')};}
test('natural candidate applies normalized root atomically; scene files stay byte-identical',async()=>{
 const f=await fixture(),before=await fs.readFile(f.file,'utf8'),child=await fs.readFile(path.join(f.project,'scene1.html'),'utf8');
 const candidate=before.replace(/<div[^>]*id="scene2"[^>]*><\/div>/,'');
 const r=await normalizeProject(f.project,{write:true,runs:f.runs,candidateHtml:candidate,expectedHash:hash(before)});
 assert.equal(r.summary.durationSeconds,7);assert.equal(await fs.readFile(path.join(f.project,'scene1.html'),'utf8'),child);assert.equal(await fs.readFile(path.join(r.revision,'before.html'),'utf8'),before);
 const again=await normalizeProject(f.project,{write:true,runs:f.runs});assert.equal(again.changed,false);
});
test('natural apply refuses stale hash and scene validation failures without a write',async()=>{
 const f=await fixture(),before=await fs.readFile(f.file,'utf8');
 await assert.rejects(normalizeProject(f.project,{write:true,runs:f.runs,candidateHtml:before,expectedHash:'stale'}),e=>e.code==='HASH_CONFLICT');
 await fs.unlink(path.join(f.project,'assets/Pretendard-Regular.woff2'));
 await assert.rejects(normalizeProject(f.project,{write:true,runs:f.runs,candidateHtml:before,expectedHash:hash(before)}));assert.equal(await fs.readFile(f.file,'utf8'),before);
});
test('scene changes before commit abort the root write',async()=>{
 const f=await fixture(),before=await fs.readFile(f.file,'utf8');
 await assert.rejects(normalizeProject(f.project,{write:true,runs:f.runs,beforeCommit:()=>fs.appendFile(path.join(f.project,'scene1.html'),'<!-- concurrent -->')}),e=>e.code==='HASH_CONFLICT');assert.equal(await fs.readFile(f.file,'utf8'),before);
});

test('scene media range tolerates ffprobe microsecond rounding, not an extra frame',()=>{
 const scene='<div data-composition-id="s" data-duration="3.733333333"><video src="v.mp4" data-has-audio="true" data-start="0" data-duration="3.733333333"></video></div>';
 assert.equal(validateScene(scene,{media:{'v.mp4':{exists:true,duration:3.733333,hasAudio:true}},fonts:{}}).durationFrames,112);
 assert.throws(()=>validateScene(scene,{media:{'v.mp4':{exists:true,duration:3.7,hasAudio:true}},fonts:{}}),e=>e.code==='SOURCE_RANGE');
});
