import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {loadClient,CLIENTS_ROOT} from '../clients.mjs';
import {draftProject,fileHash} from '../draft.mjs';
import {cutsFor,captionsFor} from '../draft-logic.mjs';

const defaults={cut_padding_seconds:.05,cut_silence_seconds:.12,caption_max_chars:16,caption_max_lines:1,start_silence_max_seconds:.1};
const word=(start,end,text)=>({start,end,text});
const words=[word(1.05,1.55,'가나다라마바사아'),word(1.55,2.05,'자차카타파하가'),word(2.17,3.17,'마지막')];
const transcript={words,speech:[{start:1.05,end:2.05},{start:2.17,end:3.17}]};
const hasCode=code=>e=>e.code===code;
async function temp(t){const dir=await fs.mkdtemp(path.join(os.tmpdir(),'reels-clients-'));t.after(()=>fs.rm(dir,{recursive:true,force:true}));return dir;}
async function fixture(root,folder='고객',patch={}){
 const directory=path.join(root,folder);await fs.mkdir(path.join(directory,'style'),{recursive:true});
 await fs.writeFile(path.join(directory,'style/font.otf'),'mock font; no renderer used');
 // Deliberately disagree with draft_defaults to verify their precedence.
 await fs.writeFile(path.join(directory,'style/style.json'),JSON.stringify({
  fonts:{title:{family:'fixture',file:'font.otf'},caption:{family:'fixture',file:'font.otf'}},
  caption:{max_chars_per_line:14,lines_max:2},cuts:{pause_keep_seconds:.3}
 }));
 const raw={schema_version:1,client_id:'fixture-client',version:'v1',video_style:{style_file:'style/style.json'},draft_defaults:{...defaults},...patch};
 const filename=path.join(directory,'client.json');await fs.writeFile(filename,JSON.stringify(raw));return {filename,directory,raw};
}
async function draft(t,{client=null,clientsRoot=CLIENTS_ROOT,styleFile,reviewFile}={}){
 const dir=await temp(t),input=path.join(dir,'camera.mp4');await fs.writeFile(input,'synthetic camera bytes');
 const sha=await fileHash(input),out=path.join(dir,'draft');
 const report=await draftProject({footage:[input],out,client,styleFile,reviewFile},{clientsRoot,runs:path.join(dir,'runs'),
  inspect:async()=>({duration:4,audioTrack:0}),
  transcribe:async()=>({...transcript,identity:{source_sha256:sha,audio_track:0}}),
  proxy:async(_source,target)=>fs.writeFile(target,'mock proxy'),check:async()=>({changed:false})
 });
 assert.deepEqual(JSON.parse(await fs.readFile(path.join(out,'draft-report.json'),'utf8')),JSON.parse(JSON.stringify(report)));
 assert.equal(await fileHash(input),sha);return report;
}

test('Hong production resolves by folder and ID with exact defaults and style hash',async()=>{
 const byFolder=await loadClient('홍프로덕션'),byId=await loadClient('hong-production');
 assert.deepEqual(byFolder,byId);assert.equal(byId.id,'hong-production');assert.equal(byId.folder,'홍프로덕션');
 for(const [key,value] of Object.entries(defaults))assert.equal(byId.draft_defaults[key],value);
 assert.equal(byId.style_file.sha256,await fileHash(byId.style_file.path));
 assert.equal(byId.style_file.path,await fs.realpath(path.join(CLIENTS_ROOT,'홍프로덕션/style/style.json')));
});

test('Hong settings keep .05-second handles and split even an exact .12-second pause on the frame grid',async()=>{
 const c=await loadClient('hong-production'),d=c.draft_defaults;
 const cuts=cutsFor({duration:4,...transcript},{padding:d.cut_padding_seconds,silence:d.cut_silence_seconds});
 assert.deepEqual(cuts.map(c=>[c.inFrame,c.outFrame]),[[30,63],[64,97]]);
 assert.ok(cuts.every(c=>c.reason.includes('0.05s handles per side')));
 assert.ok(Math.abs(words[0].start-cuts[0].inFrame/30-.05)<1e-7);
 assert.ok(Math.abs(cuts[0].outFrame/30-words[1].end-.05)<1e-7);
 const captions=captionsFor(words,cuts[0],{maxChars:d.caption_max_chars,maxLines:d.caption_max_lines});
 assert.deepEqual(captions.map(c=>c.lines),[['가나다라마바사아 자차카타파하가']]);
 const below={duration:4,words:[word(1,2,'첫째'),word(2.119,3.119,'둘째')],speech:[{start:1,end:2},{start:2.119,end:3.119}]};
 assert.equal(cutsFor(below,{padding:.05,silence:.12}).length,1);
});

test('existing default cuts retain minimum-duration expansion for short speech regions',()=>{
 const words=[[1.5,1.56],[2.1,2.21],[2.52,2.59],[3.01,3.88]].map(([start,end])=>word(start,end,'말'));
 const cuts=cutsFor({duration:5,words,speech:words},{padding:.075,silence:.23});
 assert.deepEqual(cuts.map(c=>[c.inFrame,c.outFrame]),[[42,119]]);
});

test('registered Hong draft uses its style, applies defaults and writes client provenance',async t=>{
 const report=await draft(t,{client:'홍프로덕션'}),client=await loadClient('hong-production');
 assert.equal(report.cutCount,2);assert.equal(report.cuts[0].sourceIn,1);assert.equal(report.cuts[0].sourceOut,2.1);
 assert.deepEqual(report.client,{id:'hong-production',folder:'홍프로덕션',version:client.version,
  applied_defaults:{cut_padding_seconds:.05,cut_silence_seconds:.12,caption_max_chars:16,caption_max_lines:1},style_file:client.style_file});
 assert.equal(report.layout.style.filename,client.style_file.path);
 assert.equal(report.layout.styleSha256,client.style_file.sha256);
 assert.deepEqual(report.cuts[0].captions.map(c=>c.lines),[['가나다라마바사아 자차카타파하가']]);
 assert.ok(!report.warnings.some(w=>w.startsWith('CLIENT_NOT_FOUND')));
});

test('unknown client retains the actual no-client draft behavior and adds a warning',async t=>{
 const root=await temp(t);await fixture(root);
 const baseline=await draft(t,{clientsRoot:root}),unknown=await draft(t,{client:'sample',clientsRoot:root});
 assert.deepEqual(unknown.cuts,baseline.cuts);assert.deepEqual(unknown.layout,baseline.layout);
 assert.equal(unknown.cutCount,1);assert.equal(unknown.cuts[0].sourceIn,29/30);assert.equal(unknown.cuts[0].sourceOut,98/30);
 assert.deepEqual(unknown.client,{id:'sample',folder:null,version:null,applied_defaults:{},style_file:null});
 assert.ok(unknown.warnings.some(w=>w.startsWith('CLIENT_NOT_FOUND: sample;')));assert.equal(baseline.client,null);
});

test('client defaults win over explicit style timing/captions; sequential clients never share defaults',async t=>{
 const root=await temp(t),a=await fixture(root,'A',{client_id:'a'});
 await fixture(root,'B',{client_id:'b',draft_defaults:{...defaults,cut_padding_seconds:.2,cut_silence_seconds:1,caption_max_chars:14,caption_max_lines:2}});
 const first=await draft(t,{client:'a',clientsRoot:root,styleFile:path.join(a.directory,'style/style.json')});
 const second=await draft(t,{client:'b',clientsRoot:root}),again=await draft(t,{client:'a',clientsRoot:root});
 assert.equal(first.cutCount,2);assert.equal(first.layout.style.caption.maxChars,16);assert.equal(first.layout.style.caption.maxLines,1);
 assert.equal(second.cutCount,1);assert.equal(second.cuts[0].sourceIn,25/30);assert.equal(second.layout.style.caption.maxLines,2);
 assert.deepEqual(first.cuts,again.cuts);assert.notEqual(first.client.style_file.path,second.client.style_file.path);
 assert.equal((await loadClient('a',{clientsRoot:root})).draft_defaults.cut_padding_seconds,.05);
});

test('unknown client warning survives an explicit empty review warnings list',async t=>{
 const root=await temp(t),reviewFile=path.join(root,'review.json');await fs.writeFile(reviewFile,JSON.stringify({warnings:[]}));
 const report=await draft(t,{client:'sample',clientsRoot:root,reviewFile});
 assert.equal(report.warnings.length,1);assert.match(report.warnings[0],/^CLIENT_NOT_FOUND/);
});

test('missing client is CLIENT_NOT_FOUND, including a missing injectable root',async t=>{
 const root=await temp(t);await fixture(root);
 await assert.rejects(loadClient('absent',{clientsRoot:root}),hasCode('CLIENT_NOT_FOUND'));
 await assert.rejects(loadClient('absent',{clientsRoot:path.join(root,'missing')}),hasCode('CLIENT_NOT_FOUND'));
});

test('client lookup rejects traversal, absolute paths and invalid names',async t=>{
 const root=await temp(t);
 for(const id of ['../홍프로덕션','/tmp/client','고객/../다른고객','고객\\다른고객','C:\\client','C:/client','..','.','',null,'a\0b']){
  await assert.rejects(loadClient(id,{clientsRoot:root}),hasCode('CLIENT_INVALID'));
 }
});

test('malformed JSON and unsupported schema are CLIENT_INVALID; unrelated bad JSON is isolated',async t=>{
 const root=await temp(t),bad=await fixture(root,'bad');await fs.writeFile(bad.filename,'{broken');
 await assert.rejects(loadClient('bad',{clientsRoot:root}),hasCode('CLIENT_INVALID'));
 await assert.rejects(loadClient('fixture-client',{clientsRoot:root}),hasCode('CLIENT_INVALID'));
 await fixture(root,'unsupported',{client_id:'unsupported-id',schema_version:2});
 for(const id of ['unsupported','unsupported-id'])await assert.rejects(loadClient(id,{clientsRoot:root}),hasCode('CLIENT_INVALID'));
 await fixture(root,'good',{client_id:'good-id'});assert.equal((await loadClient('good-id',{clientsRoot:root})).folder,'good');
});

test('invalid numeric defaults fail instead of inheriting another client or global settings',async t=>{
 const root=await temp(t),f=await fixture(root);
 for(const key of Object.keys(defaults))for(const value of [0,-1,null,'0.05',1e309]){
  await fs.writeFile(f.filename,JSON.stringify({...f.raw,draft_defaults:{...defaults,[key]:value}}));
  await assert.rejects(loadClient('fixture-client',{clientsRoot:root}),hasCode('CLIENT_INVALID'));
 }
 for(const key of ['caption_max_chars','caption_max_lines']){
  await fs.writeFile(f.filename,JSON.stringify({...f.raw,draft_defaults:{...defaults,[key]:.5}}));
  await assert.rejects(loadClient('고객',{clientsRoot:root}),hasCode('CLIENT_INVALID'));
 }
});

test('missing style, non-file style, and cross-client style paths fail validation',async t=>{
 const root=await temp(t),f=await fixture(root);await fixture(root,'other');
 for(const relative of ['style/missing.json','style','../other/style/style.json',path.join(root,'other/style/style.json')]){
  await fs.writeFile(f.filename,JSON.stringify({...f.raw,video_style:{style_file:relative}}));
  await assert.rejects(loadClient('고객',{clientsRoot:root}),hasCode('CLIENT_INVALID'));
 }
});

test('symlinks cannot escape the clients root or substitute another client style',async t=>{
 const root=await temp(t),outside=await temp(t);await fixture(outside,'external');
 await fs.symlink(path.join(outside,'external'),path.join(root,'escape'));
 await assert.rejects(loadClient('escape',{clientsRoot:root}),hasCode('CLIENT_INVALID'));
 const f=await fixture(root,'local');await fs.unlink(path.join(f.directory,'style/style.json'));
 await fs.symlink(path.join(outside,'external/style/style.json'),path.join(f.directory,'style/style.json'));
 await assert.rejects(loadClient('local',{clientsRoot:root}),hasCode('CLIENT_INVALID'));
});

test('duplicate client IDs fail rather than selecting arbitrary defaults',async t=>{
 const root=await temp(t);await fixture(root,'one');await fixture(root,'two');
 await assert.rejects(loadClient('fixture-client',{clientsRoot:root}),hasCode('CLIENT_INVALID'));
});

test('invalid registered draft settings stop before media work and clean only the new output',async t=>{
 const root=await temp(t),f=await fixture(root);await fs.writeFile(f.filename,'{broken');
 for(const client of ['고객','fixture-client','../escape']){
  const out=path.join(root,'output');
  await assert.rejects(draftProject({client,footage:['unused'],out},{clientsRoot:root,inspect:()=>assert.fail('must stop before inspecting')}),hasCode('CLIENT_INVALID'));
  await assert.rejects(fs.stat(out),hasCode('ENOENT'));assert.equal(await fs.readFile(f.filename,'utf8'),'{broken');
 }
});
