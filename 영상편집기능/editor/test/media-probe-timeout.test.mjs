import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {mediaProbeTimeoutMs,inspectAssets} from '../project.mjs';

test('media probe default stays15s and override has bounded integer limits',()=>{
  assert.equal(mediaProbeTimeoutMs({}),15000);
  assert.equal(mediaProbeTimeoutMs({REELS_MEDIA_PROBE_TIMEOUT_MS:'60000'}),60000);
  assert.equal(mediaProbeTimeoutMs({REELS_MEDIA_PROBE_TIMEOUT_MS:'120000'}),120000);
  for(const value of ['','0','14999','120001','60000.5','NaN','Infinity']){
    assert.throws(()=>mediaProbeTimeoutMs({REELS_MEDIA_PROBE_TIMEOUT_MS:value}),e=>e.code==='MEDIA_PROBE_TIMEOUT_CONFIG_INVALID');
  }
});

test('longer probe timeout still rejects corrupt media without accepting empty facts',async()=>{
  const dir=await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(),'reels-probe-check-')));
  const previous=process.env.REELS_MEDIA_PROBE_TIMEOUT_MS;
  try{
    process.env.REELS_MEDIA_PROBE_TIMEOUT_MS='60000';
    await fs.writeFile(path.join(dir,'broken.mp4'),'this is not a video');
    await assert.rejects(inspectAssets(dir,'<video src="broken.mp4"></video>'),e=>e.code==='MEDIA_INVALID'&&e.message.includes('probe code=1')&&e.message.includes('timeoutMs=60000'));
  }finally{
    if(previous===undefined)delete process.env.REELS_MEDIA_PROBE_TIMEOUT_MS;
    else process.env.REELS_MEDIA_PROBE_TIMEOUT_MS=previous;
    await fs.rm(dir,{recursive:true,force:true});
  }
});

test('an actual stalled local probe is reported as timeout rather than corrupt media',async()=>{
  const dir=await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(),'reels-probe-timeout-')));
  const previous=process.env.REELS_MEDIA_PROBE_TIMEOUT_MS;
  try{
    delete process.env.REELS_MEDIA_PROBE_TIMEOUT_MS;
    await promisify(execFile)('/usr/bin/mkfifo',[path.join(dir,'waiting.mp4')]);
    await assert.rejects(inspectAssets(dir,'<video src="waiting.mp4"></video>'),e=>e.code==='MEDIA_PROBE_TIMEOUT'&&e.message.includes('killed=true')&&e.message.includes('timeoutMs=15000'));
  }finally{
    if(previous===undefined)delete process.env.REELS_MEDIA_PROBE_TIMEOUT_MS;
    else process.env.REELS_MEDIA_PROBE_TIMEOUT_MS=previous;
    await fs.rm(dir,{recursive:true,force:true});
  }
});
