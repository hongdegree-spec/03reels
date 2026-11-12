import test,{after} from 'node:test';
import os from 'node:os';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {EDITOR,RUNS,normalizeProject,acquireLock,watchProject,hash} from '../project.mjs';
import {renderProject} from '../render.mjs';

const source=path.resolve(EDITOR,'../.runs/stage1/project');
const original=await fs.readFile(path.resolve(EDITOR,'../lab/stage1/template.html'),'utf8');
const remove=(s,id)=>s.replace(new RegExp(`<video\\b[^>]*id="${id}"[^>]*>[\\s\\S]*?</video>`),'');
const scratch=[];after(async()=>{await Promise.all(scratch.map(dir=>fs.rm(dir,{recursive:true,force:true})));});
async function fixture(){const dir=await fs.mkdtemp(path.join(process.env.REELS_TEST_TMP??os.tmpdir(),'reels-project-'));scratch.push(dir);await fs.cp(source,path.join(dir,'project'),{recursive:true,filter:p=>!p.includes('.hyperframes')&&!p.includes('.thumbnails')});await fs.writeFile(path.join(dir,'project/index.html'),original);return {dir,project:path.join(dir,'project'),runs:path.join(dir,'.runs'),filename:path.join(dir,'project/index.html')};}
const wait=async predicate=>{const end=Date.now()+6000;while(Date.now()<end){if(await predicate())return;await new Promise(r=>setTimeout(r,30));}throw new Error('Timed out waiting for evidence');};

test('check is read-only; write saves exact before snapshot; second write has zero changes',async()=>{
 const f=await fixture();const input=remove(original,'cut1');await fs.writeFile(f.filename,input);
 const check=await normalizeProject(f.project);assert.equal(check.changed,true);assert.equal(await fs.readFile(f.filename,'utf8'),input);
 const out=await normalizeProject(f.project,{write:true,runs:f.runs});assert.equal(out.written,true);assert.equal(await fs.readFile(path.join(out.revision,'before.html'),'utf8'),input);assert.equal(out.summary.durationSeconds,7);
 const second=await normalizeProject(f.project,{write:true,runs:f.runs});assert.equal(second.written,false);assert.equal(second.changes.length,0);
});
test('hash conflict retains external edit, preserves snapshot, removes temp and releases lock',async()=>{
 const f=await fixture();const input=remove(original,'cut1');await fs.writeFile(f.filename,input);const concurrent=input+'<!-- concurrent user change -->';
 await assert.rejects(normalizeProject(f.project,{write:true,runs:f.runs,beforeCommit:()=>fs.writeFile(f.filename,concurrent)}),e=>e.code==='HASH_CONFLICT');
 assert.equal(await fs.readFile(f.filename,'utf8'),concurrent);assert.ok(!(await fs.readdir(f.project)).some(n=>n.endsWith('.tmp')));
 const release=await acquireLock(f.project,'normalize',{runs:f.runs});await release();
});
test('missing font refuses disk write despite installed OS font',async()=>{
 const f=await fixture();const input=remove(original,'cut1');await fs.writeFile(f.filename,input);await fs.unlink(path.join(f.project,'assets/Pretendard-Regular.woff2'));
 await assert.rejects(normalizeProject(f.project,{write:true,runs:f.runs}),e=>e.code==='ASSET_MISSING');assert.equal(await fs.readFile(f.filename,'utf8'),input);
});
test('corrupt media refuses disk write',async()=>{
 const f=await fixture();await fs.writeFile(path.join(f.project,'assets/cut1.mp4'),'not a video');
 await assert.rejects(normalizeProject(f.project,{write:true,runs:f.runs}),e=>e.code==='MEDIA_INVALID');assert.equal(await fs.readFile(f.filename,'utf8'),original);
});
test('missing media and invalid source range never change project',async()=>{
 const f=await fixture();await fs.unlink(path.join(f.project,'assets/cut2.mp4'));
 await assert.rejects(normalizeProject(f.project,{write:true,runs:f.runs}),e=>e.code==='ASSET_MISSING');assert.equal(await fs.readFile(f.filename,'utf8'),original);
});
test('render lock rejects simultaneous request to same project before spawning CLI',async()=>{
 const f=await fixture();const release=await acquireLock(f.project,'render',{runs:f.runs});
 try{await assert.rejects(renderProject(f.project,{runs:f.runs}),e=>e.code==='LOCKED');}finally{await release();}
});
test('render normalizes a copy without changing the original and refuses empty timeline',async()=>{
 const f=await fixture();await fs.writeFile(f.filename,remove(original,'cut1'));
 const raw=await fs.readFile(f.filename,'utf8');const controller=new AbortController();let frozen;
 await assert.rejects(renderProject(f.project,{runs:f.runs,signal:controller.signal,onStart:async({outputDir})=>{frozen=await fs.readFile(path.join(outputDir,'project/index.html'),'utf8');controller.abort();}}));
 assert.match(frozen,/data-duration="7"/);assert.equal(await fs.readFile(f.filename,'utf8'),raw);
 await fs.writeFile(f.filename,remove(remove(original,'cut1'),'cut2'));await normalizeProject(f.project,{write:true,runs:f.runs});
 await assert.rejects(renderProject(f.project,{runs:f.runs}),e=>e.code==='EMPTY_PROJECT');
});
test('watch checks only; never rewrites editor history, including an undo to previous input',async()=>{
 const f=await fixture();const events=[];const watcher=await watchProject(f.project,{runs:f.runs,debounceMs:80,onEvent:e=>events.push(e)});
 try{
  await wait(()=>events.some(e=>e.event==='checked'));
  const raw=remove(original,'cut1');await fs.writeFile(f.filename,raw+'\n');await fs.writeFile(f.filename,raw);
  await wait(()=>events.some(e=>e.changed));
  await new Promise(r=>setTimeout(r,250));assert.equal(events.filter(e=>e.written).length,0);
  assert.equal(await fs.readFile(f.filename,'utf8'),raw);
  await fs.writeFile(f.filename,original);await wait(()=>events.at(-1)?.changed===false);
  assert.equal(await fs.readFile(f.filename,'utf8'),original);
  await assert.rejects(watchProject(f.project,{runs:f.runs}),e=>e.code==='LOCKED');
 }finally{await watcher.close();}
});
test('render abort removes partial artifact and releases per-project lock',async()=>{
 const f=await fixture();const controller=new AbortController();let runDir;
 await assert.rejects(renderProject(f.project,{runs:f.runs,signal:controller.signal,onStart:({outputDir})=>{runDir=outputDir;controller.abort();}}));
 assert.ok(runDir);assert.equal(await fs.stat(path.join(runDir,'video.mp4')).catch(()=>null),null);
 assert.equal(JSON.parse(await fs.readFile(path.join(runDir,'failure.json'),'utf8')).status,'failed');
 const release=await acquireLock(f.project,'render',{runs:f.runs});await release();
});
