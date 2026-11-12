import test from 'node:test';
import assert from 'node:assert/strict';
import {normalizeHtml,documentModel} from '../normalizer.mjs';

const assets={media:{'a.mp4':{exists:true,duration:8,hasAudio:true},'b.mp4':{exists:true,duration:8,hasAudio:true},'bgm.wav':{exists:true,duration:30}},fonts:{'font.woff2':{exists:true,missingGlyphs:[]}}};
const cut=(id,family,start,duration=6,offset=0,more='')=>`<video id="${id}" data-role="main" data-cut-id="${family}" src="${family==='a'?'a':'b'}.mp4" data-has-audio="true" data-start="${start}" data-duration="${duration}" data-media-start="${offset}" ${more}></video>`;
const caption=(id,family,a=1,b=4)=>`<p id="${id}" data-cut-id="${family}" data-source-src="${family}.mp4" data-source-in="${a}" data-source-out="${b}" data-start="1" data-duration="3" style='color: white; font-size:72px' data-custom='A&amp;B'>한글</p>`;
const fixture=(cuts=[cut('one','a',0),cut('two','b',6)],caps=[caption('ca','a'),caption('cb','b')])=>`<!doctype html><html lang='ko'><head><!--untouched--><style>@font-face{font-family:Pretendard;src:url('font.woff2')}</style></head><body><div id="root" data-composition-id="main" data-fps="30" data-start="0" data-duration="12">${cuts.join('')}<audio id="bgm" data-role="global" src="bgm.wav" data-start="0" data-duration="12"></audio><h1 id="title" data-role="global" data-start="0" data-duration="12" style='top: 40px; color:red'>제목</h1>${caps.join('')}</div></body></html>`;
const norm=(html,options={})=>normalizeHtml(html,{assets,...options});
const rows=html=>Object.fromEntries(documentModel(html).nodes.filter(n=>n.attrs?.some(a=>a.name==='id')).map(n=>[n.attrs.find(a=>a.name==='id').value,Object.fromEntries(n.attrs.map(a=>[a.name,a.value]))]));
const error=(html,code,options)=>assert.throws(()=>norm(html,options),e=>e.code===code);

test('delete first: cut2 and its caption move, source caption is retained hidden',()=>{
 const r=rows(norm(fixture([cut('two','b',6)])).html);
 assert.equal(r.two['data-start'],'0');assert.equal(r.cb['data-start'],'1');assert.equal(r.cb['data-duration'],'3');
 assert.equal(r.ca.hidden,'');assert.equal(r.ca['data-source-in'],'1');assert.equal(r.ca['data-source-out'],'4');assert.equal(r.root['data-duration'],'6');assert.equal(r.bgm['data-duration'],'6');assert.equal(r.title['data-duration'],'6');
});
test('restored cut unhides source caption without stale derived timing',()=>{
 const deleted=norm(fixture([cut('two','b',6)])).html;
 const restored=deleted.replace('<video id="two"',cut('one','a',0)+'<video id="two"').replace('id="two" data-role="main" data-cut-id="b" src="b.mp4" data-has-audio="true" data-start="0"','id="two" data-role="main" data-cut-id="b" src="b.mp4" data-has-audio="true" data-start="6"');
 const r=rows(norm(restored).html);assert.equal(r.ca.hidden,undefined);assert.equal(r.ca['data-duration'],'3');assert.equal(r.cb['data-start'],'7');assert.equal(r.root['data-duration'],'12');
});
test('split across caption boundary merges contiguous visible caption interval',()=>{
 const r=rows(norm(fixture([cut('one','a',0,3),cut('one-split','a',3,3,3),cut('two','b',6)])).html);
 assert.equal(r.ca['data-start'],'1');assert.equal(r.ca['data-duration'],'3');assert.equal(r.ca__segment_1,undefined);
});
test('trim head/tail intersects source interval and closes later gap',()=>{
 const r=rows(norm(fixture([cut('one','a',0,4,2),cut('two','b',6)])).html);
 assert.equal(r.ca['data-start'],'0');assert.equal(r.ca['data-duration'],'2');assert.equal(r.two['data-start'],'4');assert.equal(r.cb['data-start'],'5');assert.equal(r.root['data-duration'],'10');
});
test('reorder uses timeline placement but preserves DOM element order',()=>{
 const out=norm(fixture([cut('one','a',6),cut('two','b',0)])).html,r=rows(out);
 assert.equal(r.ca['data-start'],'7');assert.equal(r.cb['data-start'],'1');assert.ok(out.indexOf('id="one"')<out.indexOf('id="two"'));
});
test('delete last cut shrinks globals without deleting captions',()=>{
 const r=rows(norm(fixture([cut('one','a',0)])).html);assert.equal(r.root['data-duration'],'6');assert.equal(r.cb.hidden,'');assert.ok(r.ca);
});
test('delete all cuts produces a zero-length editable project with hidden globals/captions',()=>{
 const r=rows(norm(fixture([])).html);assert.equal(r.root['data-duration'],'0');for(const id of ['bgm','title','ca','cb']){assert.equal(r[id].hidden,'');assert.equal(r[id]['data-duration'],'0');}
});
test('explicit keep-gap retains only the marked gap',()=>{
 const r=rows(norm(fixture([cut('one','a',2,3),cut('two','b',8,3,0,'data-keep-gap="true"')])).html);
 assert.equal(r.one['data-start'],'0');assert.equal(r.two['data-start'],'6');assert.equal(r.root['data-duration'],'9');
});
test('round to 30fps boundaries',()=>{
 const r=rows(norm(fixture([cut('one','a',0.01,2.011,0.01)])).html);
 assert.equal(r.one['data-start'],'0');assert.equal(r.one['data-duration'],'2.033333333');assert.equal(r.one['data-media-start'],'0');
});
test('one-frame caption remainder is hidden, not deleted',()=>{
 const r=rows(norm(fixture([cut('one','a',0,2,119/30)], [caption('ca','a',1,4)])).html);assert.equal(r.ca.hidden,'');assert.equal(r.ca['data-duration'],'0');
});
test('two-frame remainder remains visible',()=>{
 const r=rows(norm(fixture([cut('one','a',0,2,118/30)], [caption('ca','a',1,4)])).html);assert.equal(r.ca.hidden,undefined);assert.equal(r.ca['data-duration'],'0.066666667');
});
test('separated split segments create deterministic caption fragments; idempotent',()=>{
 const out=norm(fixture([cut('one','a',0,3),cut('two','b',3),cut('one-split','a',9,3,3)]));const r=rows(out.html);
 assert.equal(r.ca['data-start'],'1');assert.equal(r.ca['data-duration'],'2');assert.equal(r.ca__segment_1['data-start'],'9');assert.equal(r.ca__segment_1['data-duration'],'1');
 const again=norm(out.html);assert.equal(again.html,out.html);assert.equal(again.changed,false);assert.deepEqual(again.changes,[]);
});
test('normalization is byte-idempotent and preserves unrelated markup/style',()=>{
 const out=norm(fixture());assert.ok(out.html.includes("style='color: white; font-size:72px' data-custom='A&amp;B'"));assert.ok(out.html.includes('<!--untouched-->'));
 const again=norm(out.html);assert.equal(again.html,out.html);assert.equal(again.changes.length,0);
});
test('respect originally authored hidden attribute on restored caption',()=>{
 const r=rows(norm(fixture().replace('id="ca"','id="ca" hidden')).html);assert.equal(r.ca.hidden,'');assert.equal(r.ca['data-normalizer-hidden'],undefined);
});
test('missing font rejects even when OS could substitute it',()=>error(fixture(),'FONT_MISSING',{assets:{...assets,fonts:{}}}));
test('missing Hangul glyph rejects',()=>error(fixture(),'FONT_GLYPH_MISSING',{assets:{...assets,fonts:{'font.woff2':{exists:true,missingGlyphs:[0xac00]}}}}));
test('missing media rejects',()=>error(fixture(),'MEDIA_MISSING_OR_INVALID',{assets:{...assets,media:{}}}));
test('negative time rejects',()=>error(fixture([cut('one','a',-1)]),'INVALID_TIME'));
test('NaN time rejects',()=>error(fixture([cut('one','a','NaN')]),'INVALID_TIME'));
test('overlapping main clips reject instead of guessing a repair',()=>error(fixture([cut('one','a',0),cut('two','b',5)]),'CUT_OVERLAP'));
test('source out-of-range rejects',()=>error(fixture([cut('one','a',0,6,3)]),'SOURCE_RANGE'));
test('caption source out-of-range rejects',()=>error(fixture(undefined,[caption('ca','a',1,9)]),'CAPTION_RANGE'));
test('global audio too short rejects',()=>error(fixture(),'GLOBAL_SOURCE_RANGE',{assets:{...assets,media:{...assets.media,'bgm.wav':{exists:true,duration:5}}}}));
test('muted camera footage rejects',()=>error(fixture([cut('one','a',0,6,0,'muted')]),'CUT_AUDIO'));
test('speed, nested composition, and ambiguous offset fail explicitly',()=>{
 error(fixture([cut('one','a',0,6,0,'data-playback-rate="2"')]),'SPEED_UNSUPPORTED');
 error(fixture().replace('id="title"','id="title" data-composition-id="nested"'),'COMPOSITION_UNSUPPORTED');
 error(fixture([cut('one','a',0,6,0,'data-playback-start="1"')]),'OFFSET_CONFLICT');
});
test('duplicate id/attributes reject',()=>{
 error(fixture([cut('one','a',0),cut('one','b',6)]),'DUPLICATE_ID');error(fixture().replace('data-fps="30"','data-fps="30" data-fps="60"'),'HTML_DUPLICATE_ATTRIBUTE');
});
