// Version-pinned access to the installed VS Code extension's existing app-server.
// No additional Codex process or model is started here.
import fs from 'node:fs';
import {execFileSync} from 'node:child_process';

const request = JSON.parse(fs.readFileSync(0, 'utf8'));
if (Number(process.versions.node.split('.')[0]) < 22 || typeof WebSocket !== 'function'
    || typeof process.getBuiltinModule !== 'function') {
  console.error(`VS Code bridge requires Node.js 22+; selected ${process.version} (${process.execPath})`);
  process.exit(1);
}
const supportedVersions = new Set(['26.1002.51308', '26.51002.51308', '26.51007.21434', '26.51021.22027']);
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

class Inspector {
  constructor(socket) {
    this.socket = socket; this.sequence = 0; this.pending = new Map(); this.scripts = [];
    socket.addEventListener('message', event => {
      const message = JSON.parse(event.data);
      if (message.id) {
        const pending = this.pending.get(message.id);
        if (!pending) return;
        this.pending.delete(message.id); clearTimeout(pending.timer);
        message.error ? pending.reject(new Error(message.error.message)) : pending.resolve(message.result);
      }
      if (message.method === 'Debugger.scriptParsed') this.scripts.push(message.params);
      if (message.method === 'Debugger.paused') this.onPause?.(message.params);
    });
  }
  call(method, params = {}) {
    const id = ++this.sequence;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error('VS Code inspector response timeout')); }, 12000);
      this.pending.set(id, {resolve, reject, timer});
      this.socket.send(JSON.stringify({id, method, params}));
    });
  }
  async evaluate(expression) {
    const result = await this.call('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true});
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    return result.result.value;
  }
  close() { for (const p of this.pending.values()) clearTimeout(p.timer); this.socket.close(); }
}

async function attach() {
  const processes = execFileSync('/bin/ps', ['-axo', 'pid,command'], {encoding: 'utf8'})
    .split('\n').filter(line => line.includes('Code Helper (Plugin)') && line.includes('--utility-sub-type=node.mojom.NodeService'));
  for (const line of processes) {
    const pid = Number(line.trim().split(/\s+/)[0]);
    // Node's extension-host inspector binds to loopback on its configured random port.
    process._debugProcess(pid);
    await sleep(150);
    let listeners;
    try { listeners = execFileSync('/usr/sbin/lsof', ['-nP', '-a', '-p', String(pid), '-iTCP', '-sTCP:LISTEN', '-Fn'], {encoding: 'utf8'}); }
    catch { continue; }
    for (const match of listeners.matchAll(/^n127\.0\.0\.1:(\d+)$/gm)) {
      let inspector;
      try {
        const targets = await (await fetch(`http://127.0.0.1:${match[1]}/json/list`, {signal: AbortSignal.timeout(500)})).json();
        const target = targets.find(item => item.type === 'node');
        if (!target) continue;
        const socket = new WebSocket(target.webSocketDebuggerUrl);
        await new Promise((resolve, reject) => { socket.addEventListener('open', resolve, {once: true}); socket.addEventListener('error', reject, {once: true}); });
        inspector = new Inspector(socket);
        await inspector.call('Debugger.enable');
        const script = inspector.scripts.find(item => /openai\.chatgpt-[^/]+\/out\/extension\.js$/.test(item.url));
        if (!script) { inspector.close(); continue; }
        const extension = new URL(script.url).pathname;
        const packagePath = extension.replace(/\/out\/extension\.js$/, '/package.json');
        const version = JSON.parse(fs.readFileSync(packagePath, 'utf8')).version;
        if (!supportedVersions.has(version)) throw new Error(`Unsupported Codex extension version: ${version}`);
        const folders = await inspector.evaluate(`(()=>{globalThis.__reelsVscode=process.getBuiltinModule('module').createRequire(${JSON.stringify(extension)})('vscode');return __reelsVscode.workspace.workspaceFolders?.map(x=>x.uri.fsPath) || [];})()`);
        if (folders.length !== 1 || folders[0] !== request.cwd) { inspector.close(); continue; }
        return {inspector, extension, version, pid};
      } catch (error) {
        inspector?.close();
        if (error.message.startsWith('Unsupported')) throw error;
      }
    }
  }
  throw new Error('03reels VS Code extension host is unavailable');
}

async function captureProvider(inspector, extension) {
  if (await inspector.evaluate('!!globalThis.__reelsProvider')) return;
  const source = fs.readFileSync(extension, 'utf8');
  const marker = 'async createNewPanel(){';
  if (!source.includes(marker)) throw new Error('Installed new-panel interface changed');
  const prefix = source.slice(0, source.indexOf(marker) + marker.length).split('\n');
  const bp = await inspector.call('Debugger.setBreakpointByUrl', {url: new URL(`file://${extension}`).href, lineNumber: prefix.length - 1, columnNumber: prefix.at(-1).length});
  let paused = false;
  const pause = new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('VS Code new-panel capture timeout')), 8000);
    inspector.onPause = event => { clearTimeout(timer); paused = true; resolve(event); };
  });
  const opening = inspector.evaluate("__reelsVscode.commands.executeCommand('chatgpt.newCodexPanel')");
  opening.catch(() => {});
  try {
    const event = await pause;
    await inspector.call('Debugger.evaluateOnCallFrame', {callFrameId: event.callFrames[0].callFrameId,
      expression: 'globalThis.__reelsProvider=this;true', returnByValue: true});
  } finally {
    await inspector.call('Debugger.removeBreakpoint', {breakpointId: bp.breakpointId});
    if (paused) await inspector.call('Debugger.resume');
    inspector.onPause = null;
  }
  await opening;
}

function rpcExpression(method, params, receipt) {
  return `new Promise((resolve,reject)=>{
    const c=__reelsProvider.codexMcpConnection;
    const name='reels-panels-'+process.getBuiltinModule('crypto').randomUUID();
    const disposable=c.registerProvider(name,{onResult:r=>{
      if(r.error){
        ${receipt ? `const fs=process.getBuiltinModule('fs');const path=${JSON.stringify(receipt)};
          fs.writeFileSync(path+'.tmp',JSON.stringify({error:r.error.message || JSON.stringify(r.error)}));fs.renameSync(path+'.tmp',path);` : ''}
        disposable.dispose();reject(new Error(r.error.message || JSON.stringify(r.error)));return;
      }
      const result=r.result;
      ${receipt ? `const fs=process.getBuiltinModule('fs');const path=${JSON.stringify(receipt)};
        fs.writeFileSync(path+'.tmp',JSON.stringify({thread_id:result.thread.id}));fs.renameSync(path+'.tmp',path);` : ''}
      disposable.dispose();resolve(result);
    }});
    c.sendRequest(name,'request',${JSON.stringify(method)},${JSON.stringify(params)});
  })`;
}

let inspector;
try {
  const attached = await attach(); inspector = attached.inspector;
  if (request.mode === 'probe') {
    console.log(JSON.stringify({available: true, version: attached.version, pid: attached.pid}));
  } else if (request.mode === 'prepare') {
    await captureProvider(inspector, attached.extension);
    const ready = await inspector.evaluate('!!globalThis.__reelsProvider?.codexMcpConnection');
    if (!ready) throw new Error('VS Code Codex connection not ready');
    console.log(JSON.stringify({available:true,version:attached.version,pid:attached.pid,prepared:true}));
  } else if (['native_status', 'interrupt_native'].includes(request.mode)) {
    if (!/^[0-9a-f-]{36}$/.test(request.thread_id)) throw new Error('Invalid native thread ID');
    // Use the existing server connection without loading conversation history or opening a panel.
    if (!await inspector.evaluate('!!globalThis.__reelsProvider')) throw new Error('Existing native connection unavailable');
    if (request.mode === 'native_status') {
      const status = await inspector.evaluate(rpcExpression('thread/read', {threadId: request.thread_id, includeTurns: false})
        + '.then(r=>({thread_id:r.thread.id,status:r.thread.status}))');
      console.log(JSON.stringify(status));
    } else {
      if (!request.authorization?.trim() || !/^[0-9a-f-]{36}$/.test(request.turn_id)) throw new Error('Explicit targeted interruption is required');
      const result = await inspector.evaluate(rpcExpression('turn/interrupt', {threadId: request.thread_id, turnId: request.turn_id}));
      console.log(JSON.stringify({thread_id: request.thread_id, result}));
    }
  } else {
    await captureProvider(inspector, attached.extension);
    let thread = request.thread_id;
    if (request.mode === 'create') {
      const result = await inspector.evaluate(rpcExpression('thread/start', request.settings, request.receipt));
      thread = result.thread.id;
      if (request.title) await inspector.evaluate(rpcExpression('thread/name/set', {threadId: thread, name: request.title}));
    } else if (request.mode !== 'open') throw new Error('Invalid panel operation');
    if (!/^[0-9a-f-]{36}$/.test(thread)) throw new Error('Invalid native thread ID');
    await inspector.evaluate(`__reelsVscode.commands.executeCommand('vscode.openWith',__reelsVscode.Uri.parse(${JSON.stringify('openai-codex://route/local/' + thread)}),'chatgpt.conversationEditor',{viewColumn:__reelsVscode.ViewColumn.Active,preserveFocus:false,preview:false})`);
    if (request.title) await inspector.evaluate(`(()=>{for(const [panel,metadata] of __reelsProvider.editorPanels){if(metadata.initialRoute===${JSON.stringify('/local/' + thread)})panel.title=${JSON.stringify(request.title)};}return true;})()`);
    console.log(JSON.stringify({thread_id: thread, version: attached.version}));
  }
} catch (error) {
  console.error(error.message); process.exitCode = 1;
} finally { inspector?.close(); }
