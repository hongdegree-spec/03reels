"""VS Code independent Slack Codex worker. Host owns all queue transitions."""
import json
import os
from pathlib import Path
import signal
import subprocess
import time
import uuid
import codex_task
import execution_metrics
import video_cloud

PROCESSES = {}
ROOT = Path(__file__).resolve().parent.parent
RULES = Path(__file__).with_name('CODEX_ORCHESTRATOR.md')


def binary(cfg):
    path = cfg.get('codex_path')
    if path:
        if not Path(path).is_file() or not os.access(path, os.X_OK):
            raise ValueError('Codex 실행 파일을 확인해야 합니다.')
        return path
    app = Path('/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex')
    return str(app) if app.is_file() else codex_task.codex_path()


def command(cfg, session, output):
    sandbox = cfg.get('sandbox_mode', 'danger-full-access')
    if sandbox not in ('workspace-write', 'read-only', 'danger-full-access'):
        raise ValueError('Unsupported Codex sandbox')
    cmd = [binary(cfg), 'exec'] + (['resume', session] if session else [])
    cmd += ['--skip-git-repo-check', '--json', '-c', 'approval_policy="never"',
            '-c', 'sandbox_mode=' + json.dumps(sandbox), '--output-last-message', str(output)]
    if cfg.get('network_access') is True and sandbox == 'workspace-write':
        cmd += ['-c', 'sandbox_workspace_write.network_access=true']
    for key, setting in [('model', 'model'), ('effort', 'model_reasoning_effort')]:
        if cfg.get(key): cmd += ['-c', setting + '=' + json.dumps(cfg[key])]
    return cmd + ['-']


def admission(cfg):
    if not cfg.get('resource_gate', True): return ''
    try:
        import shutil
        if cfg.get('memory_gate', True):
            pressure = int(subprocess.check_output(['/usr/sbin/sysctl', '-n', 'kern.memorystatus_vm_pressure_level'], text=True, timeout=5))
            if pressure != 1: return '메모리 압박: ' + str(pressure)
        if shutil.disk_usage(ROOT).free < 20 * 1024**3: return '디스크 여유 20GiB 미만'
        if os.getloadavg()[0] > (os.cpu_count() or 1) * .8: return 'CPU 부하 높음'
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return '자원 검사 실패: ' + type(exc).__name__
    return ''


def start(store, route, row, prompt, result_path):
    cfg = route.get('codex', {})
    job = store.directory / 'codex-jobs' / (row['ts'] + '-' + uuid.uuid4().hex[:8])
    job.mkdir(parents=True)
    session = store.get_meta('headless_codex_session:' + row['parent']) or ''
    cwd = route.get('native_thread_bindings', {}).get(row['parent'], {}).get('cwd', str(ROOT))
    body = RULES.read_text() + '\n' + prompt + video_cloud.local_instructions(route)
    (job / 'prompt.md').write_text(body)
    with (job / 'prompt.md').open() as source, (job / 'events.jsonl').open('w') as log:
        proc = subprocess.Popen(command(cfg, session, job / 'final.txt'), stdin=source,
                                stdout=log, stderr=subprocess.STDOUT, cwd=cwd, start_new_session=True,
                                env={k: v for k, v in os.environ.items() if k not in
                                     ('SLACK_BOT_TOKEN', 'SLACK_READ_TOKEN', 'SLACK_APP_TOKEN', 'REELS_PC_TOKEN')})
    PROCESSES[proc.pid] = proc
    manifest = dict(runner='codex_headless', pid=proc.pid, session_id=session, job_dir=str(job),
                    result_file=str(result_path), started_at=time.time(), turn_id='exec-' + uuid.uuid4().hex,
                    metrics_version=1)
    execution_metrics.observe(manifest)
    return manifest


def alive(manifest):
    pid = manifest.get('pid', 0)
    if not pid: return False
    proc = PROCESSES.get(pid)
    if proc is not None:
        if proc.poll() is None: return True
        PROCESSES.pop(pid, None)
        return False
    try:
        text = subprocess.check_output(['ps', '-p', str(pid), '-o', 'command='], text=True).strip()
    except subprocess.CalledProcessError: return False
    return 'codex' in text and 'exec' in text


def events(manifest):
    values = []
    try:
        with (Path(manifest['job_dir']) / 'events.jsonl').open() as stream:
            for _ in range(100):
                line = stream.readline(1024 * 1024)
                if not line: break
                try: event = json.loads(line)
                except ValueError: continue
                values.append(event)
                if event.get('type') == 'thread.started': break
    except OSError: pass
    return values


def session(manifest):
    return next((e.get('thread_id', '') for e in events(manifest) if e.get('type') == 'thread.started'), manifest.get('session_id', ''))


def stop(manifest):
    if alive(manifest):
        try: os.killpg(manifest['pid'], signal.SIGTERM)
        except ProcessLookupError: pass


def result(manifest):
    value = json.loads(Path(manifest['result_file']).read_text())
    if (not isinstance(value, dict) or value.get('state') not in ('done','continue','needs_input')
        or any(not isinstance(value.get(k), str) for k in ('summary','verification','question'))
        or not value['summary'].strip() or not value['verification'].strip()
        or (value['state'] == 'needs_input' and not value['question'].strip())):
        raise ValueError('Codex 결과 JSON 형식 오류')
    return {k:value[k] for k in ('state','summary','verification','question')}


def pause(store, reason):
    """Host-owned stop; preserve queued work and never restart a paused route."""
    stopping = False
    for raw in store.db.execute("SELECT * FROM messages WHERE state IN ('ide_dispatching','ide_running')").fetchall():
        row = dict(raw)
        manifest = json.loads(store.get_meta('ide_job:' + row['ts']) or '{}')
        if manifest.get('runner') != 'codex_headless':
            stopping = True
            continue
        sid = session(manifest)
        if sid:
            with store.db: store.set_meta('headless_codex_session:' + row['parent'], sid)
        stop(manifest)
        if alive(manifest):
            stopping = True
            continue
        execution_metrics.observe(manifest, finished=True)
        with store.db:
            store.set_meta('pause_audit:' + row['ts'], json.dumps(
                {'reason': reason, 'manifest': manifest, 'at': time.time()}, ensure_ascii=False))
            store.change(row['ts'], state='cancelled', error=reason)
    return {'state': 'pausing' if stopping else 'paused', 'headless_started': 0, 'reason': reason}


def advance(store, slack, route, ipc, home, slots, bridge, instruction_ts=None):
    updates = []
    running = list(store.db.execute("SELECT * FROM messages WHERE state IN ('ide_dispatching','ide_running') ORDER BY CAST(parent AS REAL),CAST(ts AS REAL)"))
    if instruction_ts is not None: running = [r for r in running if r['ts'] == instruction_ts]
    for raw in running:
        row = dict(raw); manifest = json.loads(store.get_meta('ide_job:' + row['ts']) or '{}')
        if manifest.get('runner') != 'codex_headless':
            updates.append(bridge._advance(store, slack, route, ipc, home, False, None, row['ts'], False))
            continue
        key = 'headless:' + row['ts'] + ':' + manifest.get('turn_id', '')
        if row['state'] == 'ide_dispatching':
            bridge.send_public(slack,row,'final_answer','시작 접수가 미확인입니다. 중복 실행을 막기 위해 재실행하지 않았습니다.',key+':uncertain')
            store.change(row['ts'],state='ide_result_missing'); continue
        control = store.db.execute("SELECT ts FROM messages WHERE parent=? AND state='control' AND acked=1 AND CAST(ts AS REAL)>CAST(? AS REAL)",(row['parent'],row['ts'])).fetchone()
        live = alive(manifest)
        if control or (live and time.time()-manifest['started_at'] > route.get('codex',{}).get('max_seconds',10800)):
            stop(manifest)
            if not alive(manifest): execution_metrics.observe(manifest, finished=True)
            if control: store.change(control['ts'],state='reported')
            bridge.send_public(slack,row,'final_answer','실행을 중지했습니다. 이미 저장된 파일은 보존했습니다.',key+':stop')
            store.change(row['ts'],state='cancelled'); continue
        if live:
            execution_metrics.observe(manifest)
            warning = admission(route.get('codex',{}))
            manifest['resource_warning'] = warning
            with store.db: store.set_meta('ide_job:' + row['ts'], json.dumps(manifest))
            updates.append({'state':'ide_running','runner':'codex_headless','resource_warning':warning})
            continue
        execution_metrics.observe(manifest, finished=True)
        sid = session(manifest)
        if sid:
            with store.db: store.set_meta('headless_codex_session:' + row['parent'], sid)
        try: value = result(manifest)
        except (OSError,ValueError) as exc:
            bridge.send_public(slack,row,'final_answer','Codex가 유효한 결과 없이 종료됐습니다. 중복 실행하지 않았습니다. 원인: '+type(exc).__name__,key+':failure')
            store.change(row['ts'],state='ide_result_missing'); continue
        text = value['summary'] + '\n\n검증: ' + value['verification']
        if value['question']: text += '\n\n' + value['question']
        bridge.send_public(slack,row,'final_answer',text,key+':final')
        state = 'reported'
        if value['state'] == 'continue':
            import hashlib
            digest = hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()
            repeat = manifest.get('no_progress_count',0)+1 if digest == manifest.get('continuation_digest') else 0
            count = manifest.get('continuations',0)+1
            manifest.update(continuation_digest=digest,no_progress_count=repeat,continuations=count)
            state = 'ide_stalled' if repeat >= 2 or count > 5 else 'queued'
        with store.db: store.set_meta('ide_job:' + row['ts'],json.dumps(manifest))
        store.change(row['ts'],state=state,result=json.dumps(value,ensure_ascii=False))
        updates.append({'state':state,'runner':'codex_headless'})
    active = set(r[0] for r in store.db.execute("SELECT parent FROM messages WHERE state IN ('ide_dispatching','ide_running','ide_result_missing','ide_stalled')"))
    started = 0
    for raw in bridge.eligible_queue(store,route):
        if started >= slots: break
        row = dict(raw)
        if instruction_ts is not None and row['ts'] != instruction_ts: continue
        if row['parent'] in active: continue
        reason = admission(route.get('codex',{}))
        if reason: return {'state':'waiting_for_resources','reason':reason,'headless_started':started}
        old = json.loads(store.get_meta('ide_job:' + row['ts']) or '{}')
        # Accepted native/Claude continuations retain their original runner.
        if old and old.get('runner') != 'codex_headless':
            legacy_route = {**route, 'orchestrator':'claude'} if old.get('runner') == 'claude' else route
            update = bridge._advance(store,slack,legacy_route,ipc,home,True,None,row['ts'],True)
            updates.append(update)
            if update['state']=='started': started+=1; active.add(row['parent'])
            continue
        bridge.instruction_identity(store,route,row)
        result_path = (store.directory/'results'/(row['ts']+'-'+str(uuid.uuid4())+'.json')).resolve()
        result_path.parent.mkdir(parents=True,exist_ok=True)
        prompt = bridge.instruction_prompt(store,route,row,result_path,'codex',home)
        if route.get('legacy_running') and route.get('codex', {}).get('parallel', 1) is not None:
            prompt += '\n이행 중 기존 실행이 ' + str(route['legacy_running']) + '건 등록돼 있습니다. 상태 확인·사용자 응답·명시적 복구/중지 지시는 처리하되, 빌드·영상처리·학습 등 새로운 무거운 로컬 작업은 기존 실행의 종료를 확인하기 전 시작하지 마세요. 기존 작업을 임의 중단하지 마세요.'
        carried = {k:old[k] for k in ('continuation_digest','continuations','no_progress_count') if k in old}
        # Durable intent before subprocess spawn: never retry an uncertain start.
        with store.db: store.set_meta('ide_job:'+row['ts'],json.dumps({'runner':'codex_headless','pid':0,**carried}))
        store.change(row['ts'],state='ide_dispatching')
        manifest = start(store,route,row,prompt,result_path)
        manifest.update(carried)
        with store.db: store.set_meta('ide_job:'+row['ts'],json.dumps(manifest))
        store.change(row['ts'],state='ide_running')
        started+=1; active.add(row['parent'])
        updates.append({'state':'started','runner':'codex_headless'})
    return {**(updates[-1] if updates else {'state':'idle'}),'headless_started':started}
