import test,{after} from 'node:test';
import os from 'node:os';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {sessionStart,sessionStop,sessionStatus,sessionExtend} from '../session.mjs';
import {EDITOR,RUNS,normalizeProject,hash} from '../project.mjs';
const delay=ms=>new Promise(r=>setTimeout(r,ms));
const scratch=[];after(async()=>{await Promise.all(scratch.map(dir=>fs.rm(dir,{recursive:true,force:true})));});
async function fixture(){const dir=await fs.mkdtemp(path.join(process.env.REELS_TEST_TMP??os.tmpdir(),'reels-session-'));scratch.push(dir);const project=path.join(dir,'project');await fs.cp(path.resolve(EDITOR,'../.runs/stage1b/a'),project,{recursive:true});await fs.copyFile(path.resolve(EDITOR,'../.runs/stage1b/evidence/a-baseline.html'),path.join(project,'index.html'));return {project,runs:path.join(dir,'runs'),file:path.join(project,'index.html')};}
test('session starts on loopback free port; duplicate same/different project refused; stop releases locks',async()=>{
 const f=await fixture();try{
  const r=await sessionStart(f.project,{runs:f.runs,includeTailscale:false});assert.equal(r.state,'ready');assert.equal(r.originalWriteForbidden,true);assert.equal(r.ttlSeconds,7200);assert.ok(r.port>0);assert.equal((await fetch(r.url)).status,200);
  await assert.rejects(sessionStart(f.project,{runs:f.runs,includeTailscale:false}),e=>e.code==='SESSION_ACTIVE');
  await assert.rejects(sessionStart(path.resolve(EDITOR,'../.runs/stage1b/b'),{runs:f.runs,includeTailscale:false}),e=>e.code==='SESSION_ACTIVE');
  const original=await fs.readFile(f.file,'utf8');await assert.rejects(normalizeProject(f.project,{write:true,runs:f.runs,candidateHtml:original,expectedHash:hash(original)}),e=>e.code==='SESSION_WRITE_FORBIDDEN');assert.equal(await fs.readFile(f.file,'utf8'),original);
 }finally{await sessionStop(f.project,{runs:f.runs});}
 assert.equal((await sessionStatus(f.project,{runs:f.runs})).state,'stopped');
 assert.equal(await fs.stat(path.join(f.runs,'sessions/active.json')).catch(()=>null),null);
});
test('session TTL extends and automatically stops',async()=>{
 const f=await fixture();try{
  await sessionStart(f.project,{runs:f.runs,ttlSeconds:2,includeTailscale:false});const extended=await sessionExtend(f.project,{runs:f.runs,ttlSeconds:3});assert.ok(Date.parse(extended.expiresAt)>Date.now()+2000);
  await delay(1200);assert.equal((await sessionStatus(f.project,{runs:f.runs})).state,'ready');
  await delay(2500);assert.equal((await sessionStatus(f.project,{runs:f.runs})).state,'stopped');
 }finally{await sessionStop(f.project,{runs:f.runs});}
});
test('worker SIGKILL: status removes orphan preview and stale locks, then permits restart',async()=>{
 const f=await fixture();try{
  const r=await sessionStart(f.project,{runs:f.runs,includeTailscale:false});process.kill(r.pid,'SIGKILL');await delay(250);
  assert.equal((await sessionStatus(f.project,{runs:f.runs})).state,'stopped');
  await assert.rejects(fetch(r.url,{signal:AbortSignal.timeout(1000)}));
  const next=await sessionStart(f.project,{runs:f.runs,includeTailscale:false});assert.notEqual(next.token,r.token);
 }finally{await sessionStop(f.project,{runs:f.runs});}
});
test('invalid TTL rejected before session startup',async()=>{
 const f=await fixture();for(const ttlSeconds of [0,NaN,-1,86401])await assert.rejects(sessionStart(f.project,{runs:f.runs,ttlSeconds,includeTailscale:false}),e=>e.code==='INVALID_TTL');
});
