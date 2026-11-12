#!/usr/bin/env node
import {normalizeProject,publicResult,watchProject} from './project.mjs';
import {renderProject} from './render.mjs';
import {sessionStart,sessionStop,sessionStatus,sessionExtend} from './session.mjs';
import fs from 'node:fs/promises';
import {deliverProject,editorLink} from './delivery.mjs';
import {draftProject,draftArgs} from './draft.mjs';
import {assembleProject} from './assembly.mjs';
import {buildComparison,swapComparison} from './compare.mjs';
import {auditGuide} from './edit-guide.mjs';
const [command,project,...flags]=process.argv.slice(2);
try{
  if(!project)throw new Error('Usage: normalize <project> --check|--write; watch <project>; render <project>');
  if(command==='compare'){
    if(flags.length)throw new Error('compare <config.json>');
    console.log(JSON.stringify(await buildComparison(JSON.parse(await fs.readFile(project,'utf8')))));
  }else if(command==='swap'){
    const options={};for(let i=0;i<flags.length;i++){const key=flags[i];if(!['--block','--take','--out','--allow-partial'].includes(key)||Object.hasOwn(options,key))throw new Error('Unknown or duplicate swap option');options[key]=key==='--allow-partial'?true:flags[++i];if(options[key]===undefined)throw new Error('Missing swap option value');}
    if(!options['--block']||options['--take']===undefined)throw new Error('swap <compare-project> --block N --take N [--out new-project] [--allow-partial]');
    console.log(JSON.stringify(await swapComparison(project,{block:Number(options['--block']),take:Number(options['--take']),out:options['--out'],allowPartial:!!options['--allow-partial']})));
  }else if(command==='assemble'){
    if(flags.length)throw new Error('assemble <config.json>');
    const config=JSON.parse(await fs.readFile(project,'utf8'));
    const sources=await Promise.all(config.sourceRecords.map(async filename=>JSON.parse(await fs.readFile(filename,'utf8'))));
    console.log(JSON.stringify(await assembleProject({...config,sources})));
  }else if(command==='draft'){
    console.log(JSON.stringify(await draftProject(draftArgs([project,...flags]))));
  }else if(command==='link'){
    if(flags.length)throw new Error('link <project>');
    console.log(JSON.stringify(await editorLink(project)));
  }else if(command==='guide'){
    const options={};for(let i=0;i<flags.length;i+=2){if(!['--render-result','--mp4','--sfx-cues','--review','--out'].includes(flags[i])||Object.hasOwn(options,flags[i])||!flags[i+1])throw new Error('Unknown, duplicate or missing guide option');options[flags[i]]=flags[i+1];}
    if(Boolean(options['--render-result'])===Boolean(options['--mp4']))throw new Error('guide <project> --render-result owner-result.json OR --mp4 audit-only.mp4 [--sfx-cues cues.json] [--review review.json] [--out new-report.json]');
    const result=await auditGuide(project,{renderResult:options['--render-result'],mp4:options['--mp4'],sfxCues:options['--sfx-cues'],review:options['--review'],out:options['--out']});
    console.log(JSON.stringify({decision:result.decision,reportFile:result.reportFile,pending:result.pending,hardFailures:result.hardFailures}));if(!['ready','ready_with_exceptions'].includes(result.decision))process.exitCode=4;
  }else if(command==='deliver'){
    if(flags.length%2)throw new Error('deliver <project> --channel C.. --thread-ts T.. [--guide-report report.json] [--sfx-cues cues.json]');
    const options={};for(let i=0;i<flags.length;i+=2){if(!['--channel','--thread-ts','--guide-report','--sfx-cues'].includes(flags[i])||Object.hasOwn(options,flags[i])||!flags[i+1])throw new Error('Unknown, duplicate or missing delivery option');options[flags[i]]=flags[i+1];}
    if(options['--guide-report']&&options['--sfx-cues'])throw new Error('Prepared report already pins its SFX cues');
    const controller=new AbortController(),abort=()=>controller.abort();process.on('SIGINT',abort);process.on('SIGTERM',abort);
    try{const result=await deliverProject(project,{channel:options['--channel'],threadTs:options['--thread-ts'],guideReport:options['--guide-report'],sfxCues:options['--sfx-cues'],signal:controller.signal});console.log(JSON.stringify(result));process.exitCode=result.exitCode;}finally{process.off('SIGINT',abort);process.off('SIGTERM',abort);}
  }else if(command==='session'){
    const action=project,target=flags[0],options=flags.slice(1);
    if(!target||!['start','stop','status','extend'].includes(action))throw new Error('session start|stop|status|extend <project> [--ttl-seconds n]');
    let ttlSeconds=7200;
    if(options.length){if(!['start','extend'].includes(action)||options.length!==2||options[0]!=='--ttl-seconds')throw new Error('Unknown session arguments');ttlSeconds=Number(options[1]);}
    const fn={start:sessionStart,stop:sessionStop,status:sessionStatus,extend:sessionExtend}[action];console.log(JSON.stringify(await fn(target,{ttlSeconds})));
  }else if(command==='normalize'){
    if(flags.length!==1||!['--check','--write'].includes(flags[0]))throw new Error('Choose exactly --check or --write');
    const r=await normalizeProject(project,{write:flags[0]==='--write'});console.log(JSON.stringify(publicResult(r)));if(flags[0]==='--check'&&r.changed)process.exitCode=2;
  }else if(command==='apply'){
    if(flags.length!==3||flags[1]!=='--expect-hash')throw new Error('apply <project> <candidate.html> --expect-hash <original SHA-256>');
    const r=await normalizeProject(project,{write:true,candidateHtml:await fs.readFile(flags[0],'utf8'),expectedHash:flags[2]});console.log(JSON.stringify(publicResult(r)));
  }else if(command==='watch'){
    if(flags.length)throw new Error('Unknown watch arguments');
    const watcher=await watchProject(project);let closing=false;
    const close=async()=>{if(closing)return;closing=true;await watcher.close();};
    process.on('SIGTERM',close);process.on('SIGINT',close);
  }else if(command==='render'){
    if(flags.length)throw new Error('Unknown render arguments');
    const controller=new AbortController();const abort=()=>controller.abort();process.on('SIGINT',abort);process.on('SIGTERM',abort);
    try{console.log(JSON.stringify(await renderProject(project,{signal:controller.signal})));}finally{process.off('SIGINT',abort);process.off('SIGTERM',abort);}
  }else throw new Error('Unknown command');
}catch(e){console.error(JSON.stringify({status:'blocked',code:e.code||'ERROR',message:e.message}));process.exitCode=1;}
