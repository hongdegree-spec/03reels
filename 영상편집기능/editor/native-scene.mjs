// Native scene hosts own the edit history. Only root placement is normalized.
import {documentModel,attributeEditor,assetReferences,ValidationError} from './normalizer.mjs';
export const attr=(n,k)=>n.attrs?.find(a=>a.name===k)?.value;
const has=(n,k)=>attr(n,k)!==undefined;
const fail=(code,message)=>{throw new ValidationError(code,message);};
const frames=x=>Math.round(x*30);
function num(n,k,fallback){const s=attr(n,k);if(s===undefined&&fallback!==undefined)return fallback;const v=Number(s);if(s===undefined||s.trim()===''||!Number.isFinite(v)||v<0)fail('INVALID_TIME',`${attr(n,'id')}: ${k}=${s}`);return v;}
function facts(html,assets){
 const refs=assetReferences(html);
 for(const src of refs.media)if(!assets.media[src]?.exists||!(assets.media[src].duration>0))fail('MEDIA_MISSING_OR_INVALID',src);
 for(const src of refs.fonts){if(!assets.fonts[src]?.exists)fail('FONT_MISSING',src);if(assets.fonts[src].missingGlyphs?.length)fail('FONT_GLYPH_MISSING',src);}
}
function times(nodes){for(const n of nodes)for(const k of ['data-start','data-duration','data-end','data-media-start','data-playback-start'])if(has(n,k))num(n,k);}
function offset(n){const x=num(n,has(n,'data-playback-start')?'data-playback-start':'data-media-start',0);if(has(n,'data-playback-start')&&has(n,'data-media-start')&&Math.abs(x-num(n,'data-media-start'))>1e-8)fail('OFFSET_CONFLICT','Conflicting offsets');return x;}
export function sceneReferences(html){return documentModel(html).nodes.filter(n=>has(n,'data-composition-src')).map(n=>attr(n,'data-composition-src'));}
export function validateScene(html,assets){
 facts(html,assets);const {nodes}=documentModel(html);times(nodes);
 const roots=nodes.filter(n=>has(n,'data-composition-id'));if(roots.length!==1||sceneReferences(html).length)fail('SCENE_DEPTH','Scene must be flat; one level of scene files only');
 const root=roots[0],duration=num(root,'data-duration');
 if(!duration||Math.abs(duration*30-frames(duration))>1e-6)fail('SCENE_FRAME_ALIGNMENT','Author scene source duration on a 30fps boundary');
 if(num(root,'data-fps',30)!==30||num(root,'data-start',0)!==0)fail('SCENE_SCHEMA','Scene must start at 0, 30fps');
 const video=nodes.filter(n=>n.tagName==='video');if(video.length!==1||nodes.some(n=>n.tagName==='audio'))fail('SCENE_MEDIA','Exactly one camera video with embedded audio per scene');
 const v=video[0],source=assets.media[attr(v,'src')];
 if(attr(v,'data-has-audio')!=='true'||has(v,'muted')||source.hasAudio===false)fail('CUT_AUDIO','Scene video needs embedded audio');
 if(num(v,'data-playback-rate',1)!==1||num(v,'data-start')!==0||num(v,'data-duration')!==duration)fail('SCENE_MEDIA','Video must span the source scene at 1x speed');
 // ffprobe durations are printed to microseconds (e.g. 112/30 -> 3.733333).
 if(offset(v)+duration>source.duration+1e-6)fail('SOURCE_RANGE','Scene exceeds media');
 for(const n of nodes.filter(n=>has(n,'data-start')&&n!==root)){
  const start=num(n,'data-start'),length=num(n,'data-duration');
  if(start+length>duration+1e-7)fail('SCENE_RANGE','Scene child exceeds source duration');
  if(Math.abs(start*30-frames(start))>1e-6||Math.abs(length*30-frames(length))>1e-6)fail('SCENE_FRAME_ALIGNMENT','Scene child times must be authored on frame boundaries');
 }
 return {duration,durationFrames:frames(duration)};
}
export function normalizeNativeRoot(html,{assets,scenes}){
 facts(html,assets);const {nodes}=documentModel(html);times(nodes);const hosts=nodes.filter(n=>has(n,'data-composition-src'));
 const roots=nodes.filter(n=>has(n,'data-composition-id')&&!has(n,'data-composition-src'));
 if(roots.length!==1)fail('NATIVE_ROOT','One root and external scene hosts required');
 const root=roots[0];if(num(root,'data-fps',30)!==30)fail('FPS_UNSUPPORTED','30fps only');
 const globals=nodes.filter(n=>attr(n,'data-role')==='global');
 const groups=nodes.filter(n=>attr(n,'data-role')==='block-group');
 for(const n of nodes.filter(n=>has(n,'data-start')))if(![root,...hosts,...globals,...groups].includes(n))fail('UNMANAGED_TIMED_ELEMENT','Root timed items must be scene hosts or globals');
 for(const n of hosts){let p=n.parentNode;while(p&&p!==root)p=p.parentNode;if(!p)fail('NATIVE_ROOT','Host outside root');}
 const e=attributeEditor(html);const range=(n,s,d)=>{e.num(n,'data-start',s,'native scene placement');e.num(n,'data-duration',d,'native scene duration');if(has(n,'data-end'))e.num(n,'data-end',s+d,'native scene end');};
 // Comparison alternatives are native hidden scene hosts, not main ripple cuts.
 // Their visibility is resolved into a separate main timeline before rendering.
 const cuts=hosts.filter(n=>attr(n,'data-role')!=='alternative').map(n=>{
  if(!attr(n,'id')||num(n,'data-playback-rate',1)!==1)fail('SCENE_HOST','Stable id and 1x rate required');
  const scene=scenes[attr(n,'data-composition-src')];if(!scene)fail('SCENE_MISSING',attr(n,'data-composition-src'));
  const start=num(n,'data-start'),length=num(n,'data-duration'),sourceIn=offset(n);
  if(length<=0||sourceIn+length>scene.duration+1e-7)fail('SOURCE_RANGE','Host exceeds source scene');
  const a=frames(sourceIn),b=frames(sourceIn+length);if(b<=a||b>scene.durationFrames)fail('SOURCE_RANGE','Rounded host exceeds source');
  return {n,start,length,a,b};
 }).sort((a,b)=>a.start-b.start);
 let cursor=0,previous=0;
 for(const c of cuts){if(c.start<previous-1e-7)fail('CUT_OVERLAP','Scene hosts overlap');const gap=attr(c.n,'data-keep-gap')==='true'?frames(c.start-previous):0;range(c.n,cursor+gap,c.b-c.a);e.num(c.n,'data-playback-start',c.a,'native source offset');if(has(c.n,'data-media-start'))e.num(c.n,'data-media-start',c.a,'native source offset');c.targetStart=cursor+gap;c.targetEnd=c.targetStart+c.b-c.a;cursor+=gap+c.b-c.a;previous=c.start+c.length;}
 for(const group of groups){
  const children=cuts.filter(c=>{let p=c.n.parentNode;while(p&&p!==group)p=p.parentNode;return p===group;});
  if(!children.length)fail('BLOCK_GROUP','Timed block group must contain main scenes');
  const a=Math.min(...children.map(c=>c.targetStart)),b=Math.max(...children.map(c=>c.targetEnd));range(group,a,b-a);
 }
 const previewFrames=Math.max(cursor,...hosts.filter(n=>attr(n,'data-role')==='alternative').map(n=>frames(num(n,'data-start')+num(n,'data-duration'))));
 range(root,0,previewFrames);
 for(const n of globals){if(['audio','video'].includes(n.tagName)&&offset(n)+cursor/30>assets.media[attr(n,'src')].duration+1e-7)fail('GLOBAL_SOURCE_RANGE','Global media too short');range(n,0,previewFrames);}
 const out=e.apply();return {html:out,changed:out!==html,changes:out===html?[]:e.changes,summary:{durationFrames:cursor,durationSeconds:cursor/30,previewFrames,mainCuts:cuts.length,structure:'external-native-scenes'},assets:assetReferences(html)};
}
