import {parse} from 'parse5';
import * as css from 'css-tree';

export class ValidationError extends Error {
  constructor(code,message){super(message);this.name='ValidationError';this.code=code;}
}
const fail=(code,message)=>{throw new ValidationError(code,message);};
export const FPS=30;
const frame=x=>Math.round(x*FPS);
const seconds=n=>String(Number((n/FPS).toFixed(9)));
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('"','&quot;').replaceAll('<','&lt;');
const value=(n,k)=>n.attrs?.find(a=>a.name===k)?.value;
const has=(n,k)=>value(n,k)!==undefined;
const number=(n,k,fallback)=>{
  const s=value(n,k);
  if(s===undefined && fallback!==undefined)return fallback;
  if(s===undefined || s.trim()==='' || !Number.isFinite(Number(s)) || Number(s)<0)fail('INVALID_TIME',`${value(n,'id')||n.tagName}: invalid ${k}=${s}`);
  return Number(s);
};
export function documentModel(html){
  const errors=[]; const doc=parse(html,{sourceCodeLocationInfo:true,onParseError:e=>errors.push(e)});const nodes=[];
  function walk(n){if(n.tagName)nodes.push(n);for(const c of n.childNodes||[])walk(c);if(n.content)walk(n.content);}
  walk(doc);
  if(errors.some(e=>e.code==='duplicate-attribute'))fail('HTML_DUPLICATE_ATTRIBUTE','Duplicate HTML attribute');
  const ids=new Set();for(const n of nodes){const id=value(n,'id');if(id){if(ids.has(id))fail('DUPLICATE_ID',id);ids.add(id);}}
  return {doc,nodes};
}
export function assetReferences(html){
  const {nodes}=documentModel(html);const media=new Set();const fonts=new Set();
  for(const n of nodes){
    if(['video','audio'].includes(n.tagName)){const src=value(n,'src');if(!src)fail('MEDIA_SRC_REQUIRED','Media needs direct src');media.add(src);}
    if(has(n,'data-source-src'))media.add(value(n,'data-source-src'));
    if(n.tagName==='link' && value(n,'rel')==='stylesheet')fail('EXTERNAL_STYLESHEET','Local inline @font-face required in this stage');
    if(n.tagName==='style'){
      let ast;try{ast=css.parse((n.childNodes||[]).map(c=>c.value||'').join(''));}catch{fail('INVALID_CSS','Cannot parse stylesheet');}
      css.walk(ast,{visit:'Atrule',enter(a){if(a.name.toLowerCase()!=='font-face')return;let count=0;css.walk(a,{visit:'Url',enter(u){fonts.add(u.value);count++;}});if(!count)fail('FONT_FILE_REQUIRED','@font-face must contain a file URL, not local() alone');}});
    }
  }
  const text=nodes.filter(n=>!['style','script'].includes(n.tagName)).flatMap(n=>(n.childNodes||[]).filter(c=>c.nodeName==='#text').map(c=>c.value)).join('');
  return {media:[...media],fonts:[...fonts],hangul:[...new Set([...text].map(c=>c.codePointAt(0)).filter(c=>(c>=0xac00&&c<=0xd7a3)||(c>=0x1100&&c<=0x11ff)||(c>=0x3130&&c<=0x318f)))]};
}

// Source-location patches leave every untouched byte (including styles/order) intact.
function editor(html){
  const updates=new Map(); const changes=[]; const extra=[];
  function set(n,k,v,reason){
    let m=updates.get(n);if(!m){m=new Map();updates.set(n,m);}
    const before=m.has(k)?m.get(k):value(n,k);if(before===v || (before===undefined && v===null))return;
    m.set(k,v);changes.push({id:value(n,'id')||n.tagName,attribute:k,before:before??null,after:v,reason});
  }
  function num(n,k,frames,reason){const old=value(n,k);if(old!==undefined && Number.isFinite(Number(old)) && Math.abs(Number(old)-frames/FPS)<1e-8)return;set(n,k,seconds(frames),reason);}
  function patches(){
    const patches=[...extra];
    for(const [n,m] of updates){
      const loc=n.sourceCodeLocation;if(!loc?.startTag)fail('HTML_LOCATION','Explicit element markup required');
      let added='';
      for(const [k,v] of m){const a=loc.attrs?.[k];if(a)patches.push({start:a.startOffset,end:a.endOffset,text:v===null?'':`${k}="${esc(v)}"`});else if(v!==null)added+=` ${k}="${esc(v)}"`;}
      if(added){const end=loc.startTag.endOffset;const pos=html[end-2]==='/'?end-2:end-1;patches.push({start:pos,end:pos,text:added});}
    }
    return patches;
  }
  function apply(start=0,end=html.length){let out=html.slice(start,end);for(const p of patches().filter(p=>p.start>=start&&p.end<=end).sort((a,b)=>b.start-a.start||b.end-a.end)){out=out.slice(0,p.start-start)+p.text+out.slice(p.end-start);}return out;}
  return {set,num,changes,extra,apply};
}
export {editor as attributeEditor};

/** Pure given immutable asset facts; I/O and ffprobe live in project.mjs. */
export function normalizeHtml(html,{assets,minimumCaptionFrames=2}={}){
  if(!assets)fail('ASSET_FACTS_REQUIRED','Validated asset manifest is required');
  if(!Number.isInteger(minimumCaptionFrames)||minimumCaptionFrames<1)fail('INVALID_POLICY','Invalid minimum caption frames');
  const {nodes}=documentModel(html);const refs=assetReferences(html);
  for(const src of refs.media){const a=assets.media?.[src];if(!a?.exists || !Number.isFinite(a.duration)||a.duration<=0)fail('MEDIA_MISSING_OR_INVALID',src);}
  for(const src of refs.fonts){const a=assets.fonts?.[src];if(!a?.exists)fail('FONT_MISSING',src);if(a.missingGlyphs?.length)fail('FONT_GLYPH_MISSING',`${src}: ${a.missingGlyphs.join(',')}`);}
  const roots=nodes.filter(n=>has(n,'data-composition-id'));if(roots.length!==1)fail('COMPOSITION_UNSUPPORTED','Exactly one flat composition required');
  const root=roots[0];if(number(root,'data-fps',FPS)!==FPS)fail('FPS_UNSUPPORTED','Only 30fps is supported');
  const mains=nodes.filter(n=>value(n,'data-role')==='main');
  const captions=nodes.filter(n=>has(n,'data-cut-id')&&value(n,'data-role')!=='main'&&!has(n,'data-normalizer-fragment-of'));
  const fragments=nodes.filter(n=>has(n,'data-normalizer-fragment-of'));
  const globals=nodes.filter(n=>value(n,'data-role')==='global');
  for(const n of nodes.filter(n=>has(n,'data-start'))){
    number(n,'data-start');number(n,'data-duration');
    for(const k of ['data-media-start','data-playback-start','data-end'])if(has(n,k))number(n,k);
    if(![root,...mains,...captions,...fragments,...globals].includes(n))fail('UNMANAGED_TIMED_ELEMENT',value(n,'id')||n.tagName);
  }
  const e=editor(html);
  const range=(n,start,duration,why)=>{e.num(n,'data-start',start,why);e.num(n,'data-duration',duration,why);if(has(n,'data-end'))e.num(n,'data-end',start+duration,why);};
  const visibility=(n,visible)=>{
    if(!visible && !has(n,'hidden')){e.set(n,'hidden','','outside visible source range');e.set(n,'data-normalizer-hidden','owned','restore on undo');}
    if(visible && value(n,'data-normalizer-hidden')==='owned'){e.set(n,'hidden',null,'source visible again');e.set(n,'data-normalizer-hidden',null,'source visible again');}
  };
  const ordered=mains.map(n=>{
    if(n.tagName!=='video'||!value(n,'id')||!value(n,'data-cut-id'))fail('CUT_SCHEMA','Main video needs id and data-cut-id');
    if(value(n,'data-has-audio')!=='true'||has(n,'muted'))fail('CUT_AUDIO','Main video must retain its own audio');
    if(number(n,'data-playback-rate',1)!==1)fail('SPEED_UNSUPPORTED','Playback-rate other than 1 is unsupported');
    const start=number(n,'data-start'),duration=number(n,'data-duration');
    if(duration<=0||frame(duration)<1)fail('CUT_EMPTY','Main video duration must be >=1 frame');
    const offset=number(n,has(n,'data-playback-start')?'data-playback-start':'data-media-start',0);
    if(has(n,'data-media-start')&&has(n,'data-playback-start')&&Math.abs(number(n,'data-media-start')-number(n,'data-playback-start'))>1e-8)fail('OFFSET_CONFLICT','Conflicting media offsets');
    const src=value(n,'src'),asset=assets.media[src];
    if(asset.hasAudio===false)fail('CUT_AUDIO','Main media has no audio stream');
    if(offset+duration>asset.duration+1e-7)fail('SOURCE_RANGE','Cut extends beyond source media');
    const a=frame(offset),b=frame(offset+duration);if(b<=a||b/FPS>asset.duration+1e-7)fail('SOURCE_RANGE','Rounded cut exceeds source or collapses');
    return {n,start,duration,src,sourceIn:a,sourceOut:b,family:value(n,'data-cut-id')};
  }).sort((a,b)=>a.start-b.start);
  let cursor=0,previousEnd=0;
  for(const cut of ordered){
    if(cut.start<previousEnd-1e-7)fail('CUT_OVERLAP','Main video clips overlap');
    const gap=value(cut.n,'data-keep-gap')==='true'?frame(cut.start-previousEnd):0;
    cut.output=cursor+gap;cut.frames=cut.sourceOut-cut.sourceIn;
    range(cut.n,cut.output,cut.frames,'compact main timeline / frame align');
    e.num(cut.n,'data-media-start',cut.sourceIn,'frame-align source offset');
    if(has(cut.n,'data-playback-start'))e.num(cut.n,'data-playback-start',cut.sourceIn,'frame-align source offset');
    cursor=cut.output+cut.frames;previousEnd=cut.start+cut.duration;
  }
  range(root,0,cursor,'main timeline duration');
  for(const n of globals){
    if(['audio','video'].includes(n.tagName)){
      const available=assets.media[value(n,'src')].duration;
      if(number(n,'data-media-start',0)+cursor/FPS>available+1e-7)fail('GLOBAL_SOURCE_RANGE','Global media too short; explicit longer asset required');
    }
    range(n,0,cursor,'global timeline duration');visibility(n,cursor>0);
  }
  const knownIds=new Set(nodes.map(n=>value(n,'id')).filter(Boolean));
  const generated=[];
  for(const caption of captions){
    const id=value(caption,'id');if(!id)fail('CAPTION_ID','Caption needs stable id');
    const source=value(caption,'data-source-src');if(!source)fail('CAPTION_SOURCE','Caption needs data-source-src');
    const a=number(caption,'data-source-in'),b=number(caption,'data-source-out');
    if(b<=a||b>assets.media[source].duration+1e-7)fail('CAPTION_RANGE',id);
    const family=value(caption,'data-cut-id');const related=ordered.filter(c=>c.family===family);
    if(related.some(c=>c.src!==source))fail('CUT_SOURCE_CONFLICT',family);
    const intervals=[];
    for(const cut of related){
      const left=Math.max(frame(a),cut.sourceIn),right=Math.min(frame(b),cut.sourceOut);
      if(right>left)intervals.push([cut.output+left-cut.sourceIn,cut.output+right-cut.sourceIn]);
    }
    const merged=[];for(const [start,end] of intervals){const last=merged.at(-1);if(last&&start<=last[1])last[1]=Math.max(last[1],end);else merged.push([start,end]);}
    const visible=merged.filter(([a,b])=>b-a>=minimumCaptionFrames);
    range(caption,visible[0]?.[0]??0,visible.length?visible[0][1]-visible[0][0]:0,'map source caption interval');visibility(caption,visible.length>0);
    if(visible.length>1){
      const loc=caption.sourceCodeLocation;if(!loc?.endTag)fail('CAPTION_MARKUP','Caption requires closing tag');
      const base=e.apply(loc.startOffset,loc.endOffset);let additions='';
      for(let i=1;i<visible.length;i++){
        const fragmentId=`${id}__segment_${i}`;
        if(knownIds.has(fragmentId)&&!fragments.some(n=>value(n,'id')===fragmentId&&value(n,'data-normalizer-fragment-of')===id))fail('FRAGMENT_ID_CONFLICT',fragmentId);
        const clone=documentModel(base).nodes.find(n=>value(n,'id')===id),ce=editor(base);
        ce.set(clone,'id',fragmentId,'caption fragment');ce.set(clone,'data-hf-id',fragmentId,'caption fragment');ce.set(clone,'data-normalizer-fragment-of',id,'caption fragment');
        ce.num(clone,'data-start',visible[i][0],'caption fragment');ce.num(clone,'data-duration',visible[i][1]-visible[i][0],'caption fragment');
        if(has(clone,'data-end'))ce.num(clone,'data-end',visible[i][1],'caption fragment');
        additions+=ce.apply();generated.push(fragmentId);
      }
      e.extra.push({start:loc.endOffset,end:loc.endOffset,text:additions});
    }
  }
  for(const fragment of fragments){if(!captions.some(c=>value(c,'id')===value(fragment,'data-normalizer-fragment-of')))fail('ORPHAN_FRAGMENT','Generated caption has no source template');const l=fragment.sourceCodeLocation;e.extra.push({start:l.startOffset,end:l.endOffset,text:''});}
  const output=e.apply();
  // Regenerated identical fragments must count as no change.
  return {html:output,changed:output!==html,changes:output===html?[]:e.changes,summary:{durationFrames:cursor,durationSeconds:cursor/FPS,mainCuts:ordered.length,captionTemplates:captions.length,generatedFragments:generated,minimumCaptionFrames},assets:refs};
}
