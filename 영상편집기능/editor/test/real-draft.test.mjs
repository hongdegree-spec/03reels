import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import {execFileSync} from 'node:child_process';
import {selectAudioTrack,proxyFootage,inspectProbe,draftArgs,draftProject} from '../draft.mjs';
import {applyReview,arrangeCuts,acousticWordEdges,cutsFor,captionsFor,removedRanges} from '../draft-logic.mjs';
import {loadDraftStyle,draftCss,titleMarkup} from '../draft-style.mjs';
import {verifyRenderedProbe} from '../render.mjs';
const ff='/opt/homebrew/bin/ffmpeg',fp='/opt/homebrew/bin/ffprobe';
async function temp(t){const p=await fs.mkdtemp(path.join(process.env.REELS_TEST_TMP??os.tmpdir(),'reels-real-draft-'));t.after(()=>fs.rm(p,{recursive:true,force:true}));return p;}
const w=(start,end,text)=>({start,end,text});

test('actual multi-track decoder selects louder second track and preserves portrait rotation and aspect in proxy',async t=>{
 const p=await temp(t),input=path.join(p,'camera.mp4'),rotated=path.join(p,'rotated.mp4'),proxy=path.join(p,'proxy.mp4');
 execFileSync(ff,['-v','error','-f','lavfi','-i','color=red:s=64x32:r=30','-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-f','lavfi','-i','sine=f=880:r=48000','-map','0:v','-map','1:a','-map','2:a','-vf','drawbox=x=32:y=0:w=32:h=32:color=blue:t=fill','-t','1','-c:v','libx264','-c:a','aac',input]);
 execFileSync(ff,['-v','error','-display_rotation:v:0','90','-i',input,'-map','0','-c','copy',rotated]);
 const selected=await selectAudioTrack(rotated,2);assert.equal(selected.audioTrack,1);assert.ok(selected.levels[1].meanDb>selected.levels[0].meanDb+20);
 assert.equal((await selectAudioTrack(rotated,2,0)).audioTrack,0);
 await assert.rejects(selectAudioTrack(rotated,2,2),e=>e.code==='AUDIO_TRACK');
 await proxyFootage(rotated,proxy,1,selected);
 const probe=JSON.parse(execFileSync(fp,['-v','error','-show_streams','-show_format','-of','json',proxy]));
 assert.equal(verifyRenderedProbe(probe,1),true);assert.equal(probe.streams[0].sample_aspect_ratio,'1:1');
 const pixels=execFileSync(ff,['-v','error','-i',proxy,'-frames:v','1','-pix_fmt','rgb24','-f','rawvideo','-'],{maxBuffer:8*1024*1024});
 const rgb=(x,y)=>[...pixels.subarray((y*1080+x)*3,(y*1080+x)*3+3)];
 assert.ok(rgb(540,360)[2]>200);assert.ok(rgb(540,1560)[0]>200);assert.ok(rgb(10,1000).every(x=>x<30));
 const levels=await selectAudioTrack(proxy,1);assert.ok(levels.levels[0].meanDb>-40);
 await assert.rejects(proxyFootage(rotated,proxy,1,selected)); // no overwrite
});
test('inspect and CLI reject invalid track and record selected AV offset',()=>{
 assert.equal(draftArgs(['a','--out','b','--audio-track','1','--style','s','--script','t','--review','r','--model','medium']).audioTrack,1);
 for(const value of ['-1','1.5','NaN'])assert.throws(()=>draftArgs(['a','--out','b','--audio-track',value]));
 const p={streams:[{codec_type:'video',duration:'1',width:64,height:32},{codec_type:'audio'},{codec_type:'audio',start_time:'.2'}]};
 assert.throws(()=>inspectProbe(p,[],{audioTrack:1}),e=>e.code==='AV_START_OFFSET');
 assert.throws(()=>inspectProbe(p,[],{audioTrack:2}),e=>e.code==='AUDIO_TRACK');
});
test('review refuses another source, changed correction, or deletion through a word; keeps spoken timestamps',()=>{
 const t={words:[w(.2,1,'팔레'),w(2,3,'반복')],speech:[w(.2,1),w(2,3)]};
 const review={source_sha256:'source',corrections:[{wordIndex:0,before:'팔레',after:'판례'}],exclude:[{start:1.5,end:3.1,reason:'NG'}]};
 const e=applyReview(t,review,'source');assert.deepEqual(e.words,[w(.2,1,'판례')]);assert.equal(t.words[0].text,'팔레');
 assert.throws(()=>applyReview(t,review,'other'),e=>e.code==='REVIEW_SOURCE');
 assert.throws(()=>applyReview(t,{...review,exclude:[{start:.5,end:3.1,reason:'NG'}]},'source'),e=>e.code==='WORD_CUT');
 assert.throws(()=>applyReview(t,{...review,corrections:[{wordIndex:0,before:'other',after:'판례'}]},'source'),e=>e.code==='REVIEW_CORRECTION');
});
test('acoustic edges release ASR-held silence and retain an internal pause within a word',()=>{
 const t={words:[w(1,2,'문장.'),w(2,3,'다음')],speech:[w(1,1.7),w(2.3,3)],recognition_speech:[w(1,3)]};
 const e=acousticWordEdges(t),cuts=cutsFor({duration:4,...e},{padding:.05,silence:.22});
 assert.equal(e.words[0].end,1.7);assert.equal(e.words[1].start,2.3);
 assert.deepEqual(cuts.map(c=>[c.inFrame,c.outFrame]),[[28,53],[67,92]]);
 const joined=acousticWordEdges({...t,words:[w(1,3,'한단어')]});assert.deepEqual([joined.words[0].start,joined.words[0].end],[1,3]);
});
test('cuts reorder explicitly and visual splits retain every source audio frame; removed report accounts for source',()=>{
 const cuts=[{inFrame:30,outFrame:90},{inFrame:150,outFrame:210}];
 const result=arrangeCuts(cuts,{order:[1,0],sceneBreaks:[60]},[w(1,2,'첫'),w(2,3,'둘'),w(5,7,'마지막')]);
 assert.deepEqual(result.map(c=>[c.inFrame,c.outFrame]),[[150,210],[30,60],[60,90]]);
 const removed=removedRanges(8,cuts,[{start:3.5,end:4.5,reason:'NG'}]);
 assert.equal(removed.reduce((n,r)=>n+r.duration,0),4);assert.ok(removed.some(r=>r.reason==='NG'));
 for(const order of [[0,0],[0],[0,2]])assert.throws(()=>arrangeCuts(cuts,{order},[]));
 assert.throws(()=>arrangeCuts(cuts,{sceneBreaks:[65]},[w(1,3,'단어')]),e=>e.code==='REVIEW_SPLIT');
});
test('single-line phrase captions follow punctuation, fill edge handles and never repeat a boundary word',()=>{
 const words=[w(.1,.8,'AI로'),w(.8,1.4,'딸깍하면'),{...w(1.4,2,'다'),captionBreakBefore:true},w(2,2.8,'되겠냐고요?'),w(2.8,3.4,'안 돼!')];
 const c=captionsFor(words,{inFrame:0,outFrame:105},{maxChars:16,maxLines:1,minFrames:9,sentenceBreak:true,fillHandles:true});
 assert.deepEqual(c.map(x=>x.lines[0]),['AI로 딸깍하면','다 되겠냐고요?','안 돼!']);assert.equal(c[0].startFrame,0);assert.equal(c.at(-1).endFrame,105);
 assert.ok(c.every(x=>x.lines.length===1&&Array.from(x.lines[0]).length<=16));
 const boundary=[w(1.99,2.4,'경계')];assert.equal(captionsFor(boundary,{inFrame:0,outFrame:60}).length,0);
});
test('style pins font assets, exact positions, single-line captions, title escaping and fails on missing font before media work',async t=>{
 const p=await temp(t);await fs.writeFile(path.join(p,'font.otf'),'fixture');const stylePath=path.join(p,'style.json');
 const raw={fonts:{title:{family:'title',file:'font.otf',weight:900},caption:{family:'caption',file:'font.otf',weight:700}},title:{top_y:300,font_size:78,accent:{font_size:92,color:'#FFFFFF'}},caption:{baseline_y:1150,font_size:56,lines_max:1,max_chars_per_line:16,stroke:null},cuts:{pause_keep_seconds:.1,punch_in:{scale_alt:[1,1.12]}}};
 await fs.writeFile(stylePath,JSON.stringify(raw));const s=await loadDraftStyle(stylePath),css=draftCss(s,1.12);
 assert.match(css,/top:300px/);assert.match(css,/font-size:92px/);assert.match(css,/scale\(1.12\)/);assert.equal(s.caption.maxChars,16);assert.ok(!titleMarkup('<x>\n둘째',s).includes('<x>'));
 assert.throws(()=>titleMarkup('1\n2\n3',s),e=>e.code==='TITLE_LINES');
 await fs.unlink(path.join(p,'font.otf'));
 await assert.rejects(draftProject({footage:['unused'],out:path.join(p,'draft'),styleFile:stylePath},{inspect:()=>assert.fail('missing font must stop before media')}),e=>e.code==='FONT_MISSING');
 await assert.rejects(fs.stat(path.join(p,'draft')),e=>e.code==='ENOENT');
});
test('render verification rejects wrong size, rotation, missing audio and nonfinite duration',()=>{
 const good={format:{duration:'1'},streams:[{codec_type:'video',codec_name:'h264',width:1080,height:1920,r_frame_rate:'30/1',pix_fmt:'yuv420p'},{codec_type:'audio',codec_name:'aac'}]};
 assert.equal(verifyRenderedProbe(good,1),true);
 for(const v of [{width:1920},{height:1080},{r_frame_rate:'30000/1001'},{side_data_list:[{rotation:90}]}])assert.throws(()=>verifyRenderedProbe({...good,streams:[{...good.streams[0],...v},good.streams[1]]},1));
 assert.throws(()=>verifyRenderedProbe({...good,format:{duration:'NaN'}},1));assert.throws(()=>verifyRenderedProbe({...good,streams:[good.streams[0]]},1));
});
