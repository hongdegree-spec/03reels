import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {deliverProject,editorLink,verifyProbe} from '../delivery.mjs';

const options={channel:'C12345678',threadTs:'1793200000.000001'};
const validProbe=()=>({format:{duration:'7.000000'},streams:[{codec_type:'video',codec_name:'h264',width:1080,height:1920,r_frame_rate:'30/1'},{codec_type:'audio',codec_name:'aac'}]});
async function fixture(t){
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'reels-delivery-test-'));t.after(()=>fs.rm(dir,{recursive:true,force:true}));
 const output=path.join(dir,'video.mp4');await fs.writeFile(output,'mock MP4 bytes');const events=[];
 const deps={
  sessionStatus:async()=>{events.push('status');return {state:'ready'};},
  sessionStop:async()=>{events.push('stop');},
  render:async()=>{events.push('render');return {status:'passed',output,expectedDuration:7};},
  probe:async()=>{events.push('probe');return validProbe();},
  auditGuide:async()=>{events.push('guide');return {decision:'ready',reportFile:'/isolated/mock-guide.json'};},
  assertReviewCurrent:async()=>{events.push('guard');},
  upload:async(file,destination)=>{events.push('upload');assert.equal(file,output);assert.equal(destination.channel,options.channel);assert.equal(destination.threadTs,options.threadTs);return {exitCode:0,upload:{status:'uploaded',file_id:'F12345678'}};}
 };return {output,events,deps};
}
test('deliver stops only the requested session, renders and verifies before mocked upload',async t=>{
 const f=await fixture(t);const result=await deliverProject('/isolated/mock-project',options,f.deps);
 assert.deepEqual(f.events,['status','stop','render','probe','guide','guard','upload']);assert.equal(result.mp4,f.output);assert.equal(result.durationSeconds,7);assert.equal(result.status,'delivered');
});
test('deliver without an active session does not call stop',async t=>{
 const f=await fixture(t);f.deps.sessionStatus=async()=>({state:'stopped'});await deliverProject('/isolated/mock-project',options,f.deps);assert.ok(!f.events.includes('stop'));
});
test('permission missing preserves rendered MP4 and returns exit code 3',async t=>{
 const f=await fixture(t);f.deps.upload=async()=>({exitCode:3,upload:{status:'permission_missing',message:'Slack 앱에 files:write 추가·재설치 필요'}});
 const result=await deliverProject('/isolated/mock-project',options,f.deps);assert.equal(result.exitCode,3);assert.equal(result.status,'rendered_not_delivered');assert.ok((await fs.stat(result.mp4)).isFile());
});
test('duplicate result is returned without inventing a new upload',async t=>{
 const f=await fixture(t);f.deps.upload=async()=>({exitCode:0,upload:{status:'duplicate',file_id:'F12345678'}});
 const result=await deliverProject('/isolated/mock-project',options,f.deps);assert.equal(result.upload.status,'duplicate');assert.equal(result.exitCode,0);
});
test('failed render or failed ffprobe never reaches uploader',async t=>{
 const f=await fixture(t);f.deps.render=async()=>{throw new Error('render failed');};await assert.rejects(deliverProject('/isolated/mock-project',options,f.deps),/render failed/);assert.ok(!f.events.includes('upload'));
 const g=await fixture(t);g.deps.probe=async()=>({...validProbe(),format:{duration:'99'}});await assert.rejects(deliverProject('/isolated/mock-project',options,g.deps),/ffprobe/);assert.ok(!g.events.includes('upload'));
});
test('NaN, wrong codecs, fps or size fail the upload gate',()=>{
 for(const duration of ['NaN','0','-1'])assert.throws(()=>verifyProbe({...validProbe(),format:{duration}},7));
 for(const [key,value] of [['codec_name','vp9'],['r_frame_rate','60/1'],['width',1920]]){const p=validProbe();p.streams[0][key]=value;assert.throws(()=>verifyProbe(p,7));}
 const p=validProbe();p.streams.pop();assert.throws(()=>verifyProbe(p,7));
});
test('invalid destination fails before session or render side effects',async t=>{
 const f=await fixture(t);await assert.rejects(deliverProject('/isolated/mock-project',{...options,threadTs:'wrong'},f.deps));assert.deepEqual(f.events,[]);
});
test('cancelled delivery never calls uploader',async t=>{
 const f=await fixture(t),controller=new AbortController();controller.abort();await assert.rejects(deliverProject('/isolated/mock-project',{...options,signal:controller.signal},f.deps),/cancelled/);assert.ok(!f.events.includes('upload'));
});
test('link returns a loopback URL and only a tailnet http8080 command draft',async()=>{
 const result=await editorLink('/isolated/mock-project',{start:async()=>({project:'/isolated/mock-project',url:'http://127.0.0.1:51234',expiresAt:'future',tailscale:{status:'logged_in',command:'unused'}})});
 assert.equal(result.localUrl,'http://127.0.0.1:51234');assert.equal(result.tailscale.command,'tailscale serve --bg --http=8080 http://127.0.0.1:51234');assert.equal(result.serveExecuted,false);
});

test('incomplete guide retains MP4 and never uploads',async t=>{
 const f=await fixture(t);f.deps.auditGuide=async()=>({decision:'needs_review',reportFile:'/mock/report',pending:['framing'],hardFailures:[]});
 const r=await deliverProject('/isolated/mock-project',options,f.deps);assert.equal(r.exitCode,4);assert.equal(r.upload.code,'GUIDE_REVIEW_REQUIRED');assert.ok(!f.events.includes('upload'));assert.equal(await fs.readFile(f.output,'utf8'),'mock MP4 bytes');
});
test('prepared review reuses exact reviewed MP4 without render; stale review never uploads',async t=>{
 const f=await fixture(t);f.deps.resumeGuide=async()=>({decision:'ready',reportFile:'/mock/report',renderResult:{status:'passed',output:f.output,expectedDuration:7}});
 await deliverProject('/isolated/mock-project',{...options,guideReport:'/mock/report'},f.deps);assert.ok(!f.events.includes('render'));assert.ok(f.events.includes('upload'));
 const g=await fixture(t);g.deps.resumeGuide=async()=>{throw new Error('stale evidence');};await assert.rejects(deliverProject('/isolated/mock-project',{...options,guideReport:'/mock/report'},g.deps),/stale/);assert.ok(!g.events.includes('upload'));assert.ok(!g.events.includes('render'));
});
test('last input guard failure never calls transport',async t=>{
 const f=await fixture(t);f.deps.assertReviewCurrent=async()=>{throw new Error('image changed');};await assert.rejects(deliverProject('/isolated/mock-project',options,f.deps),/image changed/);assert.ok(!f.events.includes('upload'));
});
