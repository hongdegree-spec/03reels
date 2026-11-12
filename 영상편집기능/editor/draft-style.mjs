import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import crypto from 'node:crypto';
import {fail} from './draft-logic.mjs';
export const escapeHtml=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const number=(v,def,min,max)=>{v=v??def;if(typeof v!=='number'||!Number.isFinite(v)||v<min||v>max)fail('STYLE_INVALID',`Invalid style number: ${v}`);return v;};
const css=v=>{if(typeof v!=='string'||/[;{}<>\\]/u.test(v))fail('STYLE_INVALID','Unsafe CSS value');return v;};
export async function loadDraftStyle(filename){
 const bytes=filename?await fs.readFile(filename,'utf8'):null;
 const styleSha256=bytes?crypto.createHash('sha256').update(bytes).digest('hex'):null;
 const raw=bytes?JSON.parse(bytes):{},base=filename?path.dirname(path.resolve(filename)):os.homedir();
 const fonts={};
 for(const role of ['title','caption']){
  const f=raw.fonts?.[role]??{family:'Pretendard',file:'Library/Fonts/Pretendard-ExtraBold.otf',weight:800};
  if(!f.file||!f.family)fail('STYLE_INVALID','Font file and family required');
  const source=path.resolve(base,f.file);
  try{if(!(await fs.stat(source)).isFile())throw new Error();}catch{fail('FONT_MISSING',source);}
  fonts[role]={...f,source,asset:`assets/${role}${path.extname(source)}`,weight:number(f.weight,800,100,1000)};
 }
 const t=raw.title??{},c=raw.caption??{},cut=raw.cuts??{};
 const title={text:t.text,fontSize:number(t.font_size,78,24,160),secondSize:number(t.accent?.font_size??Number(/font_size\s+(\d+)/.exec(t.accent?.note??'')?.[1]||t.font_size||78),78,24,160),top:number(t.top_y,300,0,1400),center:number(t.center_x,540,100,980),lineHeight:number(t.line_height,1.25,1,2),color:css(t.color??'#FFFFFF'),accent:css(t.accent?.color??'#FFE36B'),accentLine:number(t.accent?.line,2,1,2),shadow:css(t.shadow??'0 3px 12px rgba(0,0,0,.8)'),spacing:css(t.letter_spacing??'-.02em')};
 const caption={fontSize:number(c.font_size,64,24,120),baseline:number(c.baseline_y,1500,200,1750),center:number(c.center_x,540,100,980),color:css(c.color??'#FFFFFF'),shadow:css(c.shadow??'0 3px 6px rgba(0,0,0,.9)'),stroke:c.stroke===null?'0px':css(c.stroke??'2px #000000'),maxChars:number(c.max_chars_per_line,14,4,24),maxLines:number(c.lines_max,1,1,2)};
 const pause=number(cut.pause_keep_seconds,.15,0,.4),scales=cut.punch_in?.scale_alt??[1,1];
 if(!Array.isArray(scales)||!scales.length)fail('STYLE_INVALID','punch_in.scale_alt must contain scales');
 scales.forEach(v=>number(v,1,1,1.4));
 return {styleSha256,filename:filename?path.resolve(filename):null,raw,fonts,title,caption,cuts:{pause,scales}};
}
export async function copyStyleAssets(style,target){for(const f of Object.values(style.fonts))await fs.copyFile(f.source,path.join(target,f.asset));}
export function draftCss(s,scale=1){
 const {title:t,caption:c,fonts:f}=s;
 return `@font-face{font-family:DraftTitle;src:url('${f.title.asset}');font-weight:${f.title.weight}}@font-face{font-family:DraftCaption;src:url('${f.caption.asset}');font-weight:${f.caption.weight}}*{box-sizing:border-box;margin:0}html,body{width:1080px;height:1920px;overflow:hidden;background:#000}.clip{position:absolute}.scene,.camera{width:1080px;height:1920px;overflow:hidden}.camera video{width:1080px;height:1920px;object-fit:contain;transform:scale(${scale});transform-origin:50% 42%}.caption{left:${c.center-480}px;top:${c.baseline-c.fontSize*1.15}px;width:960px;font-family:DraftCaption;font-weight:${f.caption.weight};font-size:${c.fontSize}px;line-height:1.3;color:${c.color};text-align:center;white-space:pre-line;text-shadow:${c.shadow};-webkit-text-stroke:${c.stroke};paint-order:stroke fill}.title{left:${t.center-480}px;top:${t.top}px;width:960px;font-family:DraftTitle;font-weight:${f.title.weight};font-size:${t.fontSize}px;line-height:${t.lineHeight};color:${t.color};text-align:center;white-space:pre-line;text-shadow:${t.shadow};letter-spacing:${t.spacing};z-index:10}.title-accent{font-size:${t.secondSize}px;color:${t.accent}}`;
}
export function titleMarkup(text,style){
 const lines=String(text).split('\n');if(lines.length>2)fail('TITLE_LINES','Title must fit within two authored lines');
 return lines.map((s,i)=>`<span${i+1===style.title.accentLine?' class="title-accent"':''}>${escapeHtml(s)}</span>`).join('<br>');
}
