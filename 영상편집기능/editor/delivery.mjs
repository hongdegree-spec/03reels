import fs from 'node:fs/promises';
import path from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {EDITOR} from './project.mjs';
import {renderProject} from './render.mjs';
import {sessionStatus,sessionStop,sessionStart} from './session.mjs';
import {auditGuide,resumeGuide,assertReviewCurrent} from './edit-guide.mjs';
const exec=promisify(execFile);
export function validateDestination(channel,threadTs){
 if(!/^C[A-Z0-9]{8,}$/.test(channel||'')||!/^([1-9]\d*)\.\d{6}$/.test(threadTs||''))throw new Error('Original Slack channel and parent thread_ts are required');
}
export async function probeFile(filename){
 return JSON.parse((await exec('/opt/homebrew/bin/ffprobe',['-v','error','-show_streams','-show_format','-of','json',filename],{timeout:15000,maxBuffer:2*1024*1024})).stdout);
}
export function verifyProbe(probe,expected){
 const duration=Number(probe.format?.duration),video=probe.streams?.find(s=>s.codec_type==='video'),audio=probe.streams?.find(s=>s.codec_type==='audio');
 if(!Number.isFinite(expected)||expected<=0||!Number.isFinite(duration)||duration<=0||Math.abs(duration-expected)>1/30+1e-7||video?.codec_name!=='h264'||audio?.codec_name!=='aac'||video?.r_frame_rate!=='30/1'||video?.width!==1080||video?.height!==1920)throw new Error('MP4 ffprobe verification failed; upload not attempted');
 return duration;
}
export async function pythonUpload(filename,{channel,threadTs,signal}={}){
 const args=[path.join(EDITOR,'slack_upload.py'),filename,'--channel',channel,'--thread-ts',threadTs];
 let stdout,exitCode=0;
 try{({stdout}=await exec('python3.13',args,{env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'},timeout:600000,maxBuffer:1024*1024,signal}));}
 catch(e){stdout=e.stdout;exitCode=e.code===3?3:1;}
 let result;try{result=JSON.parse(stdout);}catch{return {exitCode:1,upload:{status:'blocked',code:'UPLOAD_PROCESS_UNKNOWN',message:'Python 3.13 업로더 실행/응답 확인 필요. 자동 재전송하지 않습니다.'}};}
 if(!['uploaded','duplicate','permission_missing','blocked'].includes(result.status))return {exitCode:1,upload:{status:'blocked',code:'INVALID_UPLOAD_RESULT'}};
 if(!['uploaded','duplicate'].includes(result.status)&&exitCode===0)exitCode=1;
 return {exitCode,upload:result};
}
// Injected dependencies are test seams only; no CLI/environment bypass of real upload.
export async function deliverProject(project,{channel,threadTs,signal,guideReport,sfxCues}={},deps={}){
 validateDestination(channel,threadTs);
 const status=await (deps.sessionStatus||sessionStatus)(project);
 if(status.state!=='stopped')await (deps.sessionStop||sessionStop)(project);
 if(signal?.aborted)throw new Error('Delivery cancelled before render/review');
 let quality=null;
 if(guideReport)quality=await (deps.resumeGuide||resumeGuide)(project,guideReport,{signal});
 const rendered=quality?.renderResult??await (deps.render||renderProject)(project,{signal});
 if(rendered.status!=='passed')throw new Error('Render did not pass; upload not attempted');
 const st=await fs.stat(rendered.output);if(!st.isFile()||st.size===0)throw new Error('Rendered MP4 is missing or empty');
 const duration=verifyProbe(await (deps.probe||probeFile)(rendered.output),rendered.expectedDuration);
 if(!quality)quality=await (deps.auditGuide||auditGuide)(project,{renderResult:rendered,sfxCues,signal});
 if(!['ready','ready_with_exceptions'].includes(quality.decision))return {status:'rendered_not_delivered',exitCode:4,mp4:rendered.output,durationSeconds:duration,guideReport:quality.reportFile,quality:quality.decision,pending:quality.pending,hardFailures:quality.hardFailures,upload:{status:'blocked',code:'GUIDE_REVIEW_REQUIRED'}};
 await (deps.assertReviewCurrent||assertReviewCurrent)(quality);
 if(signal?.aborted)throw new Error('Delivery cancelled before upload');
 const uploaded=await (deps.upload||pythonUpload)(rendered.output,{channel,threadTs,signal});
 return {status:uploaded.exitCode===0?'delivered':'rendered_not_delivered',mp4:rendered.output,durationSeconds:duration,guideReport:quality.reportFile,quality:quality.decision,channel,thread_ts:threadTs,...uploaded};
}
export async function editorLink(project,deps={}){
 const session=await (deps.start||sessionStart)(project);
 const tailscale=session.tailscale?.status==='logged_in'?{...session.tailscale,command:`tailscale serve --bg --http=8080 ${session.url}`,executed:false}:session.tailscale;
 return {status:'ready',project:session.project,localUrl:session.url,expiresAt:session.expiresAt,tailscale,serveExecuted:false};
}
