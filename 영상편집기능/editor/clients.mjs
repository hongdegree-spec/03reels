import fs from 'node:fs/promises';
import path from 'node:path';
import crypto from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {fail} from './draft-logic.mjs';

export const CLIENTS_ROOT=fileURLToPath(new URL('../clients/',import.meta.url));
const inside=(root,file)=>file.startsWith(root+path.sep);
const safeName=value=>typeof value==='string'&&value.trim().length>0&&!['.','..'].includes(value)&&!/[\\/\0]/u.test(value)&&!path.win32.isAbsolute(value);
const positive=value=>typeof value==='number'&&Number.isFinite(value)&&value>0;

async function readClient(root,folder){
 const directory=await fs.realpath(path.join(root,folder));
 if(!inside(root,directory))fail('CLIENT_INVALID','Client directory escapes clients root');
 const filename=await fs.realpath(path.join(directory,'client.json'));
 if(!inside(directory,filename))fail('CLIENT_INVALID','client.json escapes client directory');
 return {directory,raw:JSON.parse(await fs.readFile(filename,'utf8'))};
}

async function validateClient({directory,raw},folder){
 if(raw?.schema_version!==1||!safeName(raw.client_id)||typeof raw.version!=='string'||!raw.version.trim())fail('CLIENT_INVALID','Client schema_version 1, client_id and version required');
 const defaults=raw.draft_defaults;
 for(const key of ['cut_padding_seconds','cut_silence_seconds','caption_max_chars','caption_max_lines','start_silence_max_seconds']){
  if(!positive(defaults?.[key]))fail('CLIENT_INVALID',`draft_defaults.${key} must be a finite positive number`);
 }
 for(const key of ['caption_max_chars','caption_max_lines'])if(!Number.isSafeInteger(defaults[key]))fail('CLIENT_INVALID',`draft_defaults.${key} must be an integer`);
 if(defaults.punch_in_scale_alt!==undefined&&(!Array.isArray(defaults.punch_in_scale_alt)||!defaults.punch_in_scale_alt.length||!defaults.punch_in_scale_alt.every(positive)))fail('CLIENT_INVALID','Invalid draft_defaults.punch_in_scale_alt');
 const relative=raw.video_style?.style_file;
 if(typeof relative!=='string'||!relative||path.isAbsolute(relative)||path.win32.isAbsolute(relative))fail('CLIENT_INVALID','A relative video_style.style_file is required');
 const styleFile=await fs.realpath(path.resolve(directory,relative));
 if(!inside(directory,styleFile)||!(await fs.stat(styleFile)).isFile())fail('CLIENT_INVALID','style_file must be a file inside this client directory');
 const sha256=crypto.createHash('sha256').update(await fs.readFile(styleFile)).digest('hex');
 return {id:raw.client_id,folder,version:raw.version,draft_defaults:{...defaults},style_file:{path:styleFile,sha256}};
}

export async function loadClient(idOrFolder,{clientsRoot=CLIENTS_ROOT}={}){
 if(!safeName(idOrFolder))fail('CLIENT_INVALID','Client must be a folder name or client_id without path components');
 let root,entries;
 try{root=await fs.realpath(clientsRoot);entries=await fs.readdir(root,{withFileTypes:true});}
 catch(e){if(e.code==='ENOENT')fail('CLIENT_NOT_FOUND',`Client not found: ${idOrFolder}`);fail('CLIENT_INVALID',`Cannot read clients root: ${e.message}`);}
 try{
  // Folder lookup is strict: a broken registered folder never falls back.
  if(entries.some(e=>e.name===idOrFolder))return await validateClient(await readClient(root,idOrFolder),idOrFolder);
  const matches=[];let malformedRecord=false;
  for(const entry of entries){
   if(!entry.isDirectory()&&!entry.isSymbolicLink())continue;
   let candidate;
   try{candidate=await readClient(root,entry.name);}catch(e){
    // Prefer a valid matching record over unrelated broken JSON. If no ID
    // matches, broken JSON prevents safely claiming the client is unregistered.
    if(e instanceof SyntaxError){malformedRecord=true;continue;}
    if(e.code==='ENOENT')continue;
    throw e;
   }
   if(candidate.raw?.client_id===idOrFolder)matches.push({...candidate,folder:entry.name});
  }
  if(matches.length>1)fail('CLIENT_INVALID',`Duplicate client_id: ${idOrFolder}`);
  if(!matches.length&&malformedRecord)fail('CLIENT_INVALID','Malformed client.json prevents client ID lookup');
  if(!matches.length)fail('CLIENT_NOT_FOUND',`Client not found: ${idOrFolder}`);
  return await validateClient(matches[0],matches[0].folder);
 }catch(e){if(e.code==='CLIENT_NOT_FOUND'||e.code==='CLIENT_INVALID')throw e;fail('CLIENT_INVALID',`Invalid client ${idOrFolder}: ${e.message}`);}
}
