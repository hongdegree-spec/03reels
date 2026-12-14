import fs from 'node:fs/promises';
import {createReadStream} from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {EDITOR,RUNS,hash,checkProject} from './project.mjs';
import {verifyRenderedProbe} from './render.mjs';
const exec=promisify(execFile);
const BASE=path.resolve(EDITOR,'..');
const POLICY=path.join(BASE,'domains/전문직/edit-policy.json');
const skip=new Set(['node_modules','.runs','.git','.hyperframes','.thumbnails','.waveform-cache']);
const fail=message=>{throw new Error(`GUIDE_REVIEW: ${message}`);};
export async function fileDigest(filename){
 const before=await fs.stat(filename);if(!before.isFile())fail('regular file required');
 const h=crypto.createHash('sha256');for await(const chunk of createReadStream(filename))h.update(chunk);
 const after=await fs.stat(filename);if(before.size!==after.size||before.mtimeMs!==after.mtimeMs||before.ctimeMs!==after.ctimeMs)fail('file changed while hashing');
 return h.digest('hex');
}
export async function guideDefinition(){
 const files=[POLICY,path.join(BASE,'domains/전문직/EDITING_GUIDE.md'),path.join(BASE,'EDIT_GUIDE.md'),path.join(EDITOR,'guide_check.py'),path.join(EDITOR,'edit-guide.mjs')];
 const entries=await Promise.all(files.map(async f=>({file:path.relative(BASE,f),sha256:await fileDigest(f)})));
 const policy=JSON.parse(await fs.readFile(POLICY,'utf8'));
 return {version:policy.version,digest:hash(JSON.stringify(entries)),files:entries,manual_checks:policy.manual_checks};
}
export async function writeGuideContext(project){
 const guide=await guideDefinition();
 await fs.writeFile(path.join(project,'edit-guide-context.json'),JSON.stringify(guide,null,2),{flag:'wx'});
 const common=await fs.readFile(path.join(BASE,'domains/전문직/EDITING_GUIDE.md'),'utf8');
 const basic=await fs.readFile(path.join(BASE,'EDIT_GUIDE.md'),'utf8');
 await fs.writeFile(path.join(project,'edit-guide-context.md'),`${common}\n\n---\n\n${basic}`,{flag:'wx'});
 return guide;
}
// Hash every project file, including images, fonts, scripts and metadata; not only HTML/media.
// Reviews and evidence must live outside the project to avoid a self-referential digest.
export async function projectFingerprint(project){
 const root=await fs.realpath(project),files=[];
 async function walk(dir){
  const entries=(await fs.readdir(dir,{withFileTypes:true})).sort((a,b)=>a.name.localeCompare(b.name,'en'));
  for(const e of entries){
   if(skip.has(e.name)||e.name.startsWith('.index.normalizer-'))continue;
   const filename=path.join(dir,e.name);
   if(e.isSymbolicLink())fail('symlink project assets need an explicit frozen copy');
   if(e.isDirectory())await walk(filename);
   else if(e.isFile()){if(files.length>=10000)fail('project file limit10000');files.push({file:path.relative(root,filename),sha256:await fileDigest(filename)});}
   else fail('non-regular project asset');
  }
 }
 await walk(root);const contentDigest=hash(JSON.stringify(files));
 return {project:root,contentDigest,digest:hash(JSON.stringify({root,contentDigest})),files};
}
export async function automaticCheck(mp4,sfxCues,{signal}={}){
 const args=[path.join(EDITOR,'guide_check.py'),mp4];if(sfxCues)args.push('--sfx-cues',sfxCues);
 let stdout,code=0;
 try{({stdout}=await exec('python3',args,{env:{...process.env,PATH:'/opt/homebrew/bin:'+process.env.PATH},timeout:300000,killSignal:'SIGKILL',maxBuffer:2*1024*1024,signal}));}
 catch(e){stdout=e.stdout;code=e.code;if(code!==2)fail('audio/SFX measurement failed or cancelled; upload blocked');}
 let result;try{result=JSON.parse(stdout);}catch{fail('measurement response invalid');}
 if(result.error||typeof result.pass!=='boolean'||!Array.isArray(result.issues))fail('measurement did not finish');
 return {...result,exitCode:code};
}
function outsideProject(filename,project){if(filename===project||filename.startsWith(project+path.sep))fail('review/evidence must be outside the frozen project');}
async function evidenceValid(entry,base,project){
 if(!Array.isArray(entry?.evidence)||entry.evidence.length===0)return false;
 for(const e of entry.evidence){
  if(typeof e.path!=='string'||!/^[a-f0-9]{64}$/.test(e.sha256??''))return false;
  const real=await fs.realpath(path.resolve(base,e.path)).catch(()=>null);if(!real)return false;
  outsideProject(real,project);
  if(await fileDigest(real)!==e.sha256)return false;
 }
 return true;
}
const equal=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
export async function auditGuide(project,{renderResult,mp4,sfxCues,review,out,signal}={},deps={}){
 const checked=await (deps.checkProject||checkProject)(project);if(checked.changed)fail('normalize --check required before review');
 const fingerprint=await projectFingerprint(project),guide=await guideDefinition();
 const rendered=typeof renderResult==='string'?JSON.parse(await fs.readFile(renderResult,'utf8')):renderResult;
 mp4=await fs.realpath(mp4??rendered?.output??'');
 const outputHash=await fileDigest(mp4);let renderBound=false;
 if(rendered){
  if(rendered.status!=='passed'||await fs.realpath(rendered.output)!==mp4||rendered.revision!==checked.inputHash||rendered.normalizedRevision!==checked.inputHash)fail('render receipt does not match current normalized project');
  const snapshot=await projectFingerprint(path.join(rendered.outputDir,'project'));
  if(snapshot.contentDigest!==fingerprint.contentDigest)fail('render snapshot differs from project/assets');
  const probe=JSON.parse((await exec('/opt/homebrew/bin/ffprobe',['-v','error','-show_streams','-show_format','-of','json',mp4],{timeout:15000,killSignal:'SIGKILL',maxBuffer:2*1024*1024,signal})).stdout);
  verifyRenderedProbe(probe,checked.summary.durationSeconds);
  if(Math.abs(rendered.expectedDuration-checked.summary.durationSeconds)>1e-7)fail('render duration differs from current project');
  renderBound=true;
 }
 sfxCues=sfxCues?await fs.realpath(sfxCues):null;
 if(sfxCues&&renderBound){
  const cues=JSON.parse(await fs.readFile(sfxCues,'utf8'));
  if(!Array.isArray(cues)||cues.some(c=>!Number.isFinite(c?.t)||c.t<0||c.t>=checked.summary.durationSeconds))fail('SFX cue outside rendered duration');
 }
 const binding={project:fingerprint.project,projectDigest:fingerprint.digest,guideDigest:guide.digest,mp4,outputHash,sfxHash:sfxCues?await fileDigest(sfxCues):null};
 const automatic=await (deps.automaticCheck||automaticCheck)(mp4,sfxCues,{signal});
 let record=null,recordHash=null,base='';
 if(review){review=await fs.realpath(review);outsideProject(review,fingerprint.project);base=path.dirname(review);const bytes=await fs.readFile(review);recordHash=hash(bytes);record=JSON.parse(bytes);}
 const recordBound=record&&equal(record.binding,binding)&&typeof record.reviewer==='string'&&record.reviewer.trim()&&typeof record.reviewed_at==='string'&&/T.*(?:Z|[+-]\d{2}:\d{2})$/.test(record.reviewed_at)&&Number.isFinite(Date.parse(record.reviewed_at));
 const manual={};
 for(const [id,label] of Object.entries(guide.manual_checks)){
  const item=recordBound?record.checks?.[id]:null;
  const accepted=item&&['verified','not_applicable'].includes(item.state)&&typeof item.reason==='string'&&item.reason.trim()&&await evidenceValid(item,base,fingerprint.project);
  const unresolved=recordBound&&['pending','blocked','unsupported'].includes(item?.state)?item.state:'pending';
  manual[id]={label,state:accepted?item.state:unresolved,reason:accepted?item.reason:unresolved!=='pending'&&typeof item?.reason==='string'?item.reason:'현재 바인딩의 근거·직접 검수 필요'};
 }
 const acceptedSilences=[];
 for(const interval of automatic.silences??[]){
  const item=recordBound?record.silence_exceptions?.find(x=>equal(x.interval,interval)):null;
  if(item&&typeof item.reason==='string'&&item.reason.trim()&&await evidenceValid(item,base,fingerprint.project))acceptedSilences.push(item);
 }
 const hardFailures=[];
 if(!automatic.sfx_checked)hardFailures.push('SFX_CUES_MISSING');
 if(!Number.isFinite(automatic.integrated_lufs)||automatic.integrated_lufs < -13.5||automatic.integrated_lufs > -13.0)hardFailures.push('LOUDNESS');
 if(!Number.isFinite(automatic.true_peak_db)||automatic.true_peak_db > -1)hardFailures.push('TRUE_PEAK');
 if(!Number.isFinite(automatic.lead_silence)||automatic.lead_silence>.1)hardFailures.push('LEAD_SILENCE');
 if(!Array.isArray(automatic.quiet_spans)||automatic.quiet_spans.length)hardFailures.push('QUIET_SPANS');
 if(!Array.isArray(automatic.repeated_sfx)||automatic.repeated_sfx.length)hardFailures.push('REPEATED_SFX');
 if(!Array.isArray(automatic.silences)||(automatic.silences.length!==acceptedSilences.length))hardFailures.push('SILENCE_REVIEW');
 // Do not silently accept a future/unknown checker issue.
 const knownIssues=(automatic.silences?.length?1:0)+(!automatic.sfx_checked?1:0)+(hardFailures.includes('LOUDNESS')?1:0)+(hardFailures.includes('TRUE_PEAK')?1:0)+(hardFailures.includes('LEAD_SILENCE')?1:0)+(hardFailures.includes('QUIET_SPANS')?1:0)+(hardFailures.includes('REPEATED_SFX')?1:0);
 if(automatic.issues.length!==knownIssues)hardFailures.push('UNCLASSIFIED_MEASUREMENT_ISSUE');
 const pending=Object.entries(manual).filter(([,v])=>!['verified','not_applicable'].includes(v.state)).map(([k])=>k);
 if(!renderBound)pending.push('render_binding');
 const decision=hardFailures.length?'blocked':pending.length?'needs_review':acceptedSilences.length?'ready_with_exceptions':'ready';
 if(await fileDigest(mp4)!==outputHash||await projectFingerprint(project).then(x=>x.digest)!==fingerprint.digest)fail('project/output changed during review');
 if(review&&await fileDigest(review)!==recordHash)fail('review changed during validation');
 const template={binding,reviewer:'',reviewed_at:'',checks:Object.fromEntries(Object.keys(guide.manual_checks).map(id=>[id,{state:'pending',reason:'',evidence:[]}])),silence_exceptions:[]};
 const report={schema_version:1,created_at:new Date().toISOString(),decision,binding,guide,renderResult:rendered??null,sfxCues,review:review??null,reviewHash:recordHash,automatic,manual,acceptedSilences,hardFailures,pending,reviewTemplate:template};
 const filename=out?path.resolve(out):path.join(RUNS,'guide-reviews',hash(fingerprint.project).slice(0,20),`${crypto.randomUUID()}.json`);
 outsideProject(filename,fingerprint.project);await fs.mkdir(path.dirname(filename),{recursive:true});outsideProject(path.join(await fs.realpath(path.dirname(filename)),path.basename(filename)),fingerprint.project);await fs.writeFile(filename,JSON.stringify(report,null,2),{flag:'wx'});
 return {...report,reportFile:filename};
}
export async function resumeGuide(project,reportFile,{signal}={}){
 const previous=JSON.parse(await fs.readFile(reportFile,'utf8'));
 if(!['ready','ready_with_exceptions'].includes(previous.decision)||!previous.renderResult||!previous.review)fail('complete bound review required');
 // Re-run measurements and validate every binding/evidence. Never trust stored pass/decision flags alone.
 if(await fileDigest(previous.review)!==previous.reviewHash)fail('review record changed; create a new guide report');
 const current=await auditGuide(project,{renderResult:previous.renderResult,sfxCues:previous.sfxCues,review:previous.review,signal});
 if(!equal(previous.binding,current.binding)||!['ready','ready_with_exceptions'].includes(current.decision))fail('stale/incomplete guide report');
 return current;
}
export async function assertReviewCurrent(report){
 const b=report.binding;
 if(await projectFingerprint(b.project).then(x=>x.digest)!==b.projectDigest||await guideDefinition().then(x=>x.digest)!==b.guideDigest||await fileDigest(b.mp4)!==b.outputHash||(report.sfxCues?await fileDigest(report.sfxCues):null)!==b.sfxHash)fail('inputs changed before upload');
 if(!report.review||await fileDigest(report.review)!==report.reviewHash)fail('review changed before upload');
 const record=JSON.parse(await fs.readFile(report.review,'utf8'));
 for(const entry of [...Object.values(record.checks??{}),...(record.silence_exceptions??[])])if(!await evidenceValid(entry,path.dirname(report.review),b.project))fail('evidence changed before upload');
}
