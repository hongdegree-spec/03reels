// Source seconds are retained; frame integers are the only editing clock.
export const fail=(code,message)=>{throw Object.assign(new Error(message),{code});};
const floor=x=>Math.floor(x*30+1e-4),ceil=x=>Math.ceil(x*30-1e-7);
export function cutsFor({duration,words,speech,excluded=[]},{padding=.15,silence=1}={}){
 if(!Number.isFinite(duration)||duration<=0||!Number.isFinite(padding)||padding<0||!Number.isFinite(silence)||silence<=0)fail('DRAFT_TIME','Invalid cut settings');
 if(!words.length||!speech.length)fail('NO_SPEECH','No recognized speech');
 const intervals=[...speech,...words].map(w=>{
  if(!Number.isFinite(w.start)||!Number.isFinite(w.end)||w.start<0||w.end<w.start||w.end>duration+.034)fail('TRANSCRIPT_TIME','Invalid source timestamp');
  return {start:w.start,end:Math.min(duration,w.end)};
 }).sort((a,b)=>a.start-b.start);
 const regions=[];
 for(const w of intervals){const prev=regions.at(-1);if(prev&&w.start-prev.end<silence-1e-7)prev.end=Math.max(prev.end,w.end);else regions.push({...w});}
 const max=floor(duration),cuts=[];
 for(const [index,r] of regions.entries()){
  let a=Math.max(0,floor(r.start-padding)),b=Math.min(max,ceil(r.end+padding));
  if(b-a<18){b=Math.min(max,a+18);a=Math.max(0,b-18);}
  if(b-a<18)fail('SOURCE_TOO_SHORT','Speech clip shorter than minimum caption duration 0.6s');
  const prev=cuts.at(-1);
  // At short client pauses, outward frame rounding can consume the entire
  // removable gap. Tighten only rounded handles, never speech or minimum cuts.
  const prior=regions[index-1];
  if(prev&&a<=prev.outFrame&&r.start-prior.end>padding*2+1e-7&&prev.outFrame===Math.min(max,ceil(prior.end+padding))&&a===Math.max(0,floor(r.start-padding))){
   const end=floor(prior.end+padding),start=ceil(r.start-padding);
   if(end-prev.inFrame>=18&&b-start>=18&&start>end){prev.outFrame=end;a=start;}
  }
  if(prev&&a<=prev.outFrame){prev.outFrame=Math.max(prev.outFrame,b);continue;}
  cuts.push({inFrame:a,outFrame:b,reason:`protected speech + whole words; silence removed; ${padding}s handles per side`});
 }
 let kept=cuts;
 for(const e of excluded){
  const a=ceil(e.start),b=floor(e.end);
  kept=kept.flatMap(c=>b<=c.inFrame||a>=c.outFrame?[c]:[
   ...(a>c.inFrame?[{...c,outFrame:a}]:[]),...(b<c.outFrame?[{...c,inFrame:b}]:[])]);
 }
 if(!kept.length)fail('NO_SPEECH','No speech remains after reviewed exclusions');
 for(const c of kept)for(const w of words){if((w.start<c.inFrame/30-1e-7&&w.end>c.inFrame/30+1e-7)||(w.start<c.outFrame/30-1e-7&&w.end>c.outFrame/30+1e-7))fail('WORD_CUT','Cut crosses a recognized word');}
 return kept;
}
const chars=s=>Array.from(s);
export function wrap(text,maxChars=14){
 const tokens=text.trim().split(/\s+/u),lines=[];let line='';
 for(const token of tokens){
  if(chars(token).length>maxChars){if(line){lines.push(line);line='';}const c=chars(token);while(c.length>maxChars)lines.push(c.splice(0,maxChars).join(''));line=c.join('');continue;}
  if(chars(line+(line?' ':'')+token).length>maxChars){lines.push(line);line=token;}else line+=(line?' ':'')+token;
 }
 if(line)lines.push(line);return lines;
}
export function captionsFor(words,cut,{maxChars=14,maxLines=2,minFrames=18,sentenceBreak=false,fillHandles=false}={}){
 const included=words.filter(w=>(w.start+w.end)/2>=cut.inFrame/30&&(w.start+w.end)/2<cut.outFrame/30);
 const groups=[];let group=[];
 for(const w of included){
  if(group.length&&(w.captionBreakBefore||(sentenceBreak&&(/[.!?,。！？][’”'"]?$/u.test(group.at(-1).text)||w.start-group.at(-1).end>.25))||wrap([...group,w].map(w=>w.text).join(' '),maxChars).length>maxLines)){
   if(!group.length)fail('CAPTION_DENSITY','A word exceeds two 14-character lines');
   groups.push(group);group=[];
  }
  if(wrap(w.text,maxChars).length>maxLines)fail('CAPTION_DENSITY','One word exceeds caption capacity');
  group.push(w);
 }if(group.length)groups.push(group);
 const result=[];
 for(let i=0;i<groups.length;i++){
  const g=groups[i],a=Math.max(cut.inFrame,floor(g[0].start)),next=i+1<groups.length?floor(groups[i+1][0].start):cut.outFrame;
  const b=Math.min(cut.outFrame,next,Math.max(ceil(g.at(-1).end),a+minFrames));
  // Never silently break the 0.6s/readability contract or overwrite another caption.
  let start=a;if(b-start<minFrames)start=b-minFrames;
  if(start<cut.inFrame||start<(result.at(-1)?.endFrame??cut.inFrame)||a-start>3)fail('CAPTION_DENSITY','Speech too dense for 2x14 characters / 0.6s; manual grouping required');
  result.push({startFrame:start,endFrame:b,sourceStart:start/30,sourceEnd:b/30,wordStart:g[0].start,wordEnd:g.at(-1).end,lines:wrap(g.map(w=>w.text).join(' '),maxChars),words:g});
 }
 if(fillHandles&&result.length){
  result[0].startFrame=cut.inFrame;
  for(let i=0;i<result.length;i++){result[i].endFrame=i+1<result.length?result[i+1].startFrame:cut.outFrame;result[i].sourceStart=result[i].startFrame/30;result[i].sourceEnd=result[i].endFrame/30;}
 }
 return result;
}
export function retakeCandidates(sources){
 const seen=new Map(),result=[];
 for(const [sourceIndex,s] of sources.entries()){
  // Compare completed sentences, including repeats within a single ASR segment.
  let words=[];
  const flush=()=>{if(!words.length)return;const text=words.map(w=>w.text).join(' '),key=text.replace(/[\p{P}\p{Z}\s]/gu,'');
   const item={sourceIndex,start:words[0].start,end:words.at(-1).end,text};
   if(key.length>=4){if(seen.has(key))result.push({reason:'동일 문장 재촬영 후보 — 자동 삭제 안 함',first:seen.get(key),repeat:item});else seen.set(key,item);}words=[];};
  for(const w of s.words){if(words.length&&w.start-words.at(-1).end>=1)flush();words.push(w);if(/[.!?。！？]$/u.test(w.text))flush();}flush();
 }return result;
}

// Review is source-bound and changes text only; acoustic word timestamps stay intact.
export function applyReview(transcript,review,sha256){
 if(!review)return {...transcript,excluded:[]};
 if(review.source_sha256!==sha256)fail('REVIEW_SOURCE','Review belongs to another source');
 const words=transcript.words.map(w=>({...w})),excluded=review.exclude??[];
 for(const e of excluded){
  if(!Number.isFinite(e.start)||!Number.isFinite(e.end)||e.start<0||e.end<=e.start||!e.reason)fail('REVIEW_RANGE','Invalid excluded interval/reason');
  if(words.some(w=>(w.start<e.start&&w.end>e.start)||(w.start<e.end&&w.end>e.end)))fail('WORD_CUT','Reviewed deletion crosses a word');
 }
 for(const c of review.corrections??[]){
  const w=words[c.wordIndex];if(!w||w.text!==c.before||typeof c.after!=='string'||!c.after.trim())fail('REVIEW_CORRECTION','Correction must match original word and contain text');
  w.text=c.after;if(c.breakBefore)w.captionBreakBefore=true;
 }
 const included=words.filter(w=>!excluded.some(e=>w.start>=e.start&&w.end<=e.end));
 let speech=transcript.speech.map(s=>({...s}));
 for(const e of excluded)speech=speech.flatMap(s=>e.end<=s.start||e.start>=s.end?[s]:[...(e.start>s.start?[{start:s.start,end:e.start}]:[]),...(e.end<s.end?[{start:e.end,end:s.end}]:[])]);
 return {...transcript,words:included,speech,excluded};
}
export function removedRanges(duration,cuts,excluded=[]){
 const result=[];let cursor=0;
 for(const c of [...cuts,{inFrame:duration*30,outFrame:duration*30}]){
  const end=c.inFrame/30;
  if(end>cursor+1e-7){
   const boundaries=[cursor,end,...excluded.flatMap(e=>[e.start,e.end]).filter(t=>t>cursor&&t<end)].sort((a,b)=>a-b);
   for(let i=1;i<boundaries.length;i++){
    const a=boundaries[i-1],b=boundaries[i],mid=(a+b)/2,ng=excluded.find(e=>mid>=e.start&&mid<e.end);
    result.push({sourceIn:a,sourceOut:b,duration:b-a,reason:ng?.reason??(a>=Math.floor(duration*30+1e-4)/30?'subframe tail':'silence / breath outside protected speech and word handles')});
   }
  }
  cursor=c.outFrame/30;
 }
 return result;
}

// Reordering is explicit; source-bound scene splits preserve every audio frame.
export function arrangeCuts(cuts,review,words){
 let ordered=cuts;
 if(review?.order){
  if(review.order.length!==cuts.length||new Set(review.order).size!==cuts.length||review.order.some(i=>!Number.isInteger(i)||i<0||i>=cuts.length))fail('REVIEW_ORDER','Order must be a permutation of all retained cuts');
  ordered=review.order.map(i=>cuts[i]);
 }
 const breaks=review?.sceneBreaks??[];
 for(const f of breaks){
  if(!Number.isInteger(f)||!cuts.some(c=>f>c.inFrame&&f<c.outFrame))fail('REVIEW_SPLIT','Scene split must be an interior source frame');
  if(!words.some(w=>Math.abs(w.start-f/30)<=1/30))fail('REVIEW_SPLIT','Scene split must align with a word onset within one frame');
 }
 return ordered.flatMap(c=>{
  const points=[c.inFrame,...breaks.filter(f=>f>c.inFrame&&f<c.outFrame).sort((a,b)=>a-b),c.outFrame];
  return points.slice(1).map((end,i)=>({...c,inFrame:points[i],outFrame:end,reason:c.reason+(points.length>2?'; visual sentence split with continuous source audio':'')}));
 });
}

// ASR can assign a pause to the preceding/following word. Tighten only outer
// edges with the independent 100ms VAD; never cut an internal part of a word.
export function acousticWordEdges(transcript){
 if(!transcript.recognition_speech)return transcript;
 return {...transcript,words:transcript.words.map(w=>{
  const regions=transcript.speech.filter(s=>s.end>w.start&&s.start<w.end);
  if(!regions.length)return {...w,alignmentWarning:'no overlapping VAD speech; retained conservatively'};
  return {...w,asrStart:w.start,asrEnd:w.end,start:Math.max(w.start,regions[0].start),end:Math.min(w.end,regions.at(-1).end)};
 })};
}
