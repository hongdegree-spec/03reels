import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {execFileSync} from 'node:child_process';
import {fileDigest,guideDefinition,projectFingerprint,writeGuideContext,auditGuide,resumeGuide,assertReviewCurrent} from '../edit-guide.mjs';
import {assembleProject} from '../assembly.mjs';
import {draftProject} from '../draft.mjs';
import {renderProject} from '../render.mjs';
import {loadDraftStyle} from '../draft-style.mjs';
const ff='/opt/homebrew/bin/ffmpeg';
async function temp(t){const dir=await fs.mkdtemp(path.join(os.tmpdir(),'reels-guide-'));t.after(()=>fs.rm(dir,{recursive:true,force:true}));return dir;}
async function unitFixture(t){
 const dir=await temp(t),project=path.join(dir,'project');await fs.mkdir(project);await fs.writeFile(path.join(project,'index.html'),'fixture');await fs.writeFile(path.join(project,'photo.png'),'photo original');
 const mp4=path.join(dir,'audit-only.mp4'),cues=path.join(dir,'cues.json');await fs.writeFile(mp4,'mock video');await fs.writeFile(cues,'[]');
 const deps={checkProject:async()=>({changed:false}),automaticCheck:async()=>({pass:true,issues:[],integrated_lufs:-13,true_peak_db:-1.5,lead_silence:0,silences:[],quiet_spans:[],repeated_sfx:[],sfx_checked:true})};
 return {dir,project,mp4,cues,deps};
}
async function record(f,report){
 const evidence=path.join(f.dir,'synthetic-evidence.txt');await fs.writeFile(evidence,'Synthetic test assertions; not customer visual/listening QA.');
 const template=report.reviewTemplate;template.reviewer='Automated synthetic fixture';template.reviewed_at=new Date().toISOString();
 for(const item of Object.values(template.checks))Object.assign(item,{state:'verified',reason:'Synthetic assertions only, not a customer approval',evidence:[{path:evidence,sha256:await fileDigest(evidence)}]});
 const review=path.join(f.dir,'review.json');await fs.writeFile(review,JSON.stringify(template));return {review,evidence,template};
}
test('pinned context is immutable; guide digest covers policy, documentation and checker',async t=>{
 const f=await unitFixture(t),guide=await writeGuideContext(f.project);assert.equal(guide.version,'2026-11-12.1');assert.equal(Object.keys(guide.manual_checks).length,8);assert.equal(guide.files.length,5);
 assert.match(await fs.readFile(path.join(f.project,'edit-guide-context.md'),'utf8'),/PD 디렉팅/);await assert.rejects(writeGuideContext(f.project),e=>e.code==='EEXIST');
 const a=await projectFingerprint(f.project);await fs.appendFile(path.join(f.project,'photo.png'),'edited');assert.notEqual((await projectFingerprint(f.project)).digest,a.digest);
 const other=path.join(f.dir,'other');await fs.cp(f.project,other,{recursive:true});assert.notEqual((await projectFingerprint(other)).digest,(await projectFingerprint(f.project)).digest);
 await fs.symlink(f.mp4,path.join(f.project,'external.mp4'));await assert.rejects(projectFingerprint(f.project),/symlink/);
});
test('missing/blank/stale reviewer or missing evidence never passes; legacy mp4 is audit-only',async t=>{
 const f=await unitFixture(t),opts={mp4:f.mp4,sfxCues:f.cues};
 const initial=await auditGuide(f.project,opts,f.deps);assert.equal(initial.decision,'needs_review');assert.equal(initial.pending.length,9);
 const r=await record(f,initial),reviewed=await auditGuide(f.project,{...opts,review:r.review},f.deps);assert.deepEqual(reviewed.pending,['render_binding']);
 r.template.checks.framing.reason='';await fs.writeFile(r.review,JSON.stringify(r.template));const blank=await auditGuide(f.project,{...opts,review:r.review},f.deps);assert.ok(blank.pending.includes('framing'));
 r.template.checks.source_touchups={state:'unsupported',reason:'Actual fixture has no skin correction engine',evidence:[]};await fs.writeFile(r.review,JSON.stringify(r.template));const unsupported=await auditGuide(f.project,{...opts,review:r.review},f.deps);assert.equal(unsupported.manual.source_touchups.state,'unsupported');assert.ok(unsupported.pending.includes('source_touchups'));
 await fs.symlink(f.project,path.join(f.dir,'project-alias'));await assert.rejects(auditGuide(f.project,{...opts,out:path.join(f.dir,'project-alias','illegal-report.json')},f.deps),/outside/);await assert.rejects(fs.stat(path.join(f.project,'illegal-report.json')),e=>e.code==='ENOENT');
 r.template.binding.guideDigest='stale';await fs.writeFile(r.review,JSON.stringify(r.template));assert.equal((await auditGuide(f.project,{...opts,review:r.review},f.deps)).pending.length,9);
});
test('silence exception is interval-specific with evidence; hard failures cannot be waived',async t=>{
 const f=await unitFixture(t);f.deps.automaticCheck=async()=>({pass:false,issues:['-32dB 무음1곳'],integrated_lufs:-13,true_peak_db:-1.5,lead_silence:0,silences:[[1,1.2]],quiet_spans:[],repeated_sfx:[],sfx_checked:true});
 const opts={mp4:f.mp4,sfxCues:f.cues},initial=await auditGuide(f.project,opts,f.deps),r=await record(f,initial);
 assert.ok(initial.hardFailures.includes('SILENCE_REVIEW'));r.template.silence_exceptions=[{interval:[1,1.3],reason:'wrong interval',evidence:r.template.checks.framing.evidence}];await fs.writeFile(r.review,JSON.stringify(r.template));assert.ok((await auditGuide(f.project,{...opts,review:r.review},f.deps)).hardFailures.includes('SILENCE_REVIEW'));
 r.template.silence_exceptions[0].interval=[1,1.2];await fs.writeFile(r.review,JSON.stringify(r.template));const accepted=await auditGuide(f.project,{...opts,review:r.review},f.deps);assert.equal(accepted.acceptedSilences.length,1);assert.equal(accepted.automatic.pass,false);assert.equal(accepted.hardFailures.length,0);
 f.deps.automaticCheck=async()=>({...initial.automatic,true_peak_db:0,issues:['-32dB 무음1곳','최대0dB']});assert.ok((await auditGuide(f.project,{...opts,review:r.review},f.deps)).hardFailures.includes('TRUE_PEAK'));
 f.deps.automaticCheck=async()=>({...initial.automatic,integrated_lufs:-14,issues:['-32dB 무음1곳','통합 음량 -14 LUFS']});const quietTarget=await auditGuide(f.project,{...opts,review:r.review},f.deps);assert.ok(quietTarget.hardFailures.includes('LOUDNESS'));assert.equal(quietTarget.hardFailures.length,1);
});
test('actual assembly, owner render, audio measurement and review resume; every stale input blocks',async t=>{
 const dir=await temp(t),input=path.join(dir,'source.mp4'),project=path.join(dir,'project');
 execFileSync(ff,['-v','error','-f','lavfi','-i','color=c=navy:s=108x192:r=30','-f','lavfi','-i','sine=f=880:r=48000','-t','4','-af','volume=2.5','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',input]);
 const sha256=await fileDigest(input),src={filename:input,sha256,duration:4,audio:{audioTrack:0},transcript:{words:[{start:0,end:4,text:'합성 검증'}],speech:[]}};
 const assembled=await assembleProject({sources:[src],review:{sources:[{sha256}],script:[{id:'hook',section:'후킹',text:'합성 검증'}],takes:[{sourceIndex:0,firstWord:0,lastWord:0,scriptIds:['hook'],reason:'Synthetic test only'}]},out:project,title:''});assert.equal(assembled.editingGuide.version,'2026-11-12.1');
 const rendered=await renderProject(project,{runs:path.join(dir,'runs')}),cues=path.join(dir,'cues.json');await fs.writeFile(cues,'[]');
 const initial=await auditGuide(project,{renderResult:rendered,sfxCues:cues,out:path.join(dir,'initial.json')});assert.equal(initial.automatic.pass,true);assert.equal(initial.decision,'needs_review');
 const f={dir,project,mp4:rendered.output},r=await record(f,initial);
 const ready=await auditGuide(project,{renderResult:rendered,sfxCues:cues,review:r.review,out:path.join(dir,'ready.json')});assert.equal(ready.decision,'ready');await assertReviewCurrent(ready);
 const resumed=await resumeGuide(project,ready.reportFile);assert.equal(resumed.binding.outputHash,ready.binding.outputHash);
 const outputBytes=await fs.readFile(rendered.output);await fs.appendFile(rendered.output,'tampered bytes');await assert.rejects(resumeGuide(project,ready.reportFile),/stale|incomplete/);await fs.writeFile(rendered.output,outputBytes);
 const fake=path.join(dir,'fake-report.json');await fs.writeFile(fake,JSON.stringify({...initial,decision:'ready'}));await assert.rejects(resumeGuide(project,fake),/complete bound/);
 const other=path.join(dir,'other-project');await fs.cp(project,other,{recursive:true});await assert.rejects(resumeGuide(other,ready.reportFile),/stale|incomplete/);
 await fs.appendFile(r.evidence,'changed');await assert.rejects(resumeGuide(project,ready.reportFile),/stale|incomplete/);await assert.rejects(assertReviewCurrent(ready),/evidence/);
 await fs.writeFile(r.evidence,'Synthetic test assertions; not customer visual/listening QA.');
 await fs.writeFile(cues,'[{"t":4,"file":"a.wav"}]');await assert.rejects(resumeGuide(project,ready.reportFile),/outside rendered duration/);await fs.writeFile(cues,'[]');
 await fs.writeFile(cues,'[{"t":0,"file":"a.wav"}]');await assert.rejects(resumeGuide(project,ready.reportFile),/stale|incomplete/);await fs.writeFile(cues,'[]');
 await fs.appendFile(path.join(project,'assets/gsap.min.js'),'\n//changed');await assert.rejects(resumeGuide(project,ready.reportFile),/snapshot/);
});
test('draft pins guide context without requiring new ASR or rendering in this test; default title avoids top orange zone',async t=>{
 const dir=await temp(t),input=path.join(dir,'source.mp4');await fs.writeFile(input,'mock footage');const sha=await fileDigest(input),out=path.join(dir,'draft');
 const report=await draftProject({footage:[input],out,title:''},{inspect:async()=>({duration:1,audioTrack:0}),transcribe:async()=>({identity:{source_sha256:sha,audio_track:0},words:[{start:0,end:1,text:'검증'}],speech:[{start:0,end:1}]}),proxy:async(s,p)=>fs.writeFile(p,'mock proxy'),check:async()=>({changed:false})});
 assert.equal(report.editingGuide.digest,(await guideDefinition()).digest);assert.equal((await loadDraftStyle()).title.top,300);assert.equal((await loadDraftStyle()).cuts.scales[0],1);
});
