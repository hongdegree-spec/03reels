"""Claude orchestrator -> Codex delegation. Prints only what Claude needs to review.

Blocking (wait for the result):
  python3 auto-dev-agent/codex_task.py --title "1차 구현: 랜딩 문구" [--fresh | --resume ID] [--read-only] < brief.md
Background (Claude keeps working meanwhile):
  python3 auto-dev-agent/codex_task.py --title "..." --background < brief.md   -> TASK=<n>
  python3 auto-dev-agent/codex_task.py --wait <n>      # blocks until that task finishes
  python3 auto-dev-agent/codex_task.py --status        # running/finished tasks
"""
import argparse
import glob
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODEX_GLOB = str(Path.home() / '.vscode/extensions/openai.chatgpt-*/bin/macos-aarch64/codex')
OUTPUT_LIMIT = 6000
MAX_PARALLEL = 2


def version_key(path):
    name = Path(path).parts[-4]
    return tuple(int(x) for x in name.split('-')[1].split('.') if x.isdigit())


def codex_path():
    configured = os.environ.get('REELS_CODEX_PATH', '')
    if configured and Path(configured).is_file(): return configured
    found = sorted((p for p in glob.glob(CODEX_GLOB) if os.access(p, os.X_OK)), key=version_key)
    if not found: raise RuntimeError('Codex 실행 파일을 찾을 수 없습니다.')
    return found[-1]


def command(session, read_only, output):
    sandbox = 'read-only' if read_only else 'danger-full-access'
    cmd = [codex_path(), 'exec']
    if session: cmd += ['resume', session]
    cmd += ['--skip-git-repo-check', '--json', '-c', 'approval_policy="never"',
            '-c', 'sandbox_mode="' + sandbox + '"', '--output-last-message', str(output)]
    if os.environ.get('REELS_CODEX_MODEL'): cmd += ['-c', 'model=' + json.dumps(os.environ['REELS_CODEX_MODEL'])]
    if os.environ.get('REELS_CODEX_EFFORT'):
        cmd += ['-c', 'model_reasoning_effort=' + json.dumps(os.environ['REELS_CODEX_EFFORT'])]
    return cmd + ['-']


def job_dir():
    job = Path(os.environ.get('REELS_JOB_DIR') or ROOT / 'auto-dev-agent/ide-bridge-state/manual-codex')
    (job / 'tasks').mkdir(parents=True, exist_ok=True)
    return job


def alive(pid):
    try: os.kill(pid, 0)
    except (OSError, TypeError): return False
    return True


def read_task(job, task):
    try: return json.loads((job / 'tasks' / f'{task}.json').read_text())
    except (OSError, json.JSONDecodeError): return {}


def write_task(job, task, value):
    path = job / 'tasks' / f'{task}.json'
    temporary = path.with_suffix('.tmp'); temporary.write_text(json.dumps(value, ensure_ascii=False) + '\n')
    os.replace(temporary, path)


def running(job):
    tasks = []
    for path in sorted((job / 'tasks').glob('*.json')):
        value = read_task(job, path.stem)
        if value.get('status') == 'running' and alive(value.get('worker_pid')): tasks.append(value)
    return tasks


def run(brief, title, session, read_only, job, timeout, task):
    """One Codex round. Records the Codex pid so stop/cleanup can end it."""
    events, output = job / f'codex-{task}.jsonl', job / f'codex-{task}.txt'
    with (job / 'progress.jsonl').open('a') as stream:
        stream.write(json.dumps({'round': task, 'title': title[:80], 'at': time.time()}, ensure_ascii=False) + '\n')
    with events.open('w') as log:
        process = subprocess.Popen(command(session, read_only, output), stdin=subprocess.PIPE, text=True,
                                   cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        write_task(job, task, {**read_task(job, task), 'codex_pid': process.pid})
        try:
            process.communicate(brief, timeout=timeout)
            code = process.returncode
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM); process.wait()
            code = 'timeout'
    started = ''
    for line in events.read_text(errors='replace').splitlines():
        try: record = json.loads(line)
        except json.JSONDecodeError: continue
        if record.get('type') == 'thread.started': started = record.get('thread_id', '')
    return code, started or session, output.read_text().strip() if output.exists() else ''


def execute(job, task):
    """Run a recorded task to completion (fallback to a fresh session once) and store the result."""
    spec = read_task(job, task)
    brief = (job / 'tasks' / f'{task}.brief').read_text()
    code, current, final = run(brief, spec['title'], spec['session'], spec['read_only'], job, spec['timeout'], task)
    fell_back = False
    if code != 0 and spec['session'] and not final:
        # A stale/foreign session must not block the work; start clean once.
        code, current, final = run(brief, spec['title'] + ' (새 세션)', '', spec['read_only'], job, spec['timeout'], task)
        fell_back = True
    write_task(job, task, {**read_task(job, task), 'status': 'done', 'exit': code, 'session': current,
                           'fell_back': fell_back, 'finished_at': time.time()})
    if spec['primary']:
        # Only the thread's main line of work becomes the session follow-ups resume.
        state_file = job / 'codex.json'
        state = json.loads(state_file.read_text()) if state_file.exists() else {}
        state.update(session=current, last_task=task, last_exit=code)
        state_file.write_text(json.dumps(state, ensure_ascii=False) + '\n')


def report(job, task):
    value = read_task(job, task)
    final_path = job / f'codex-{task}.txt'
    final = final_path.read_text().strip() if final_path.exists() else ''
    if len(final) > OUTPUT_LIMIT:
        final = final[:OUTPUT_LIMIT] + '\n…(이하 생략: 전체는 ' + str(final_path) + ')'
    print('TASK=' + str(task) + ' · ' + value.get('title', ''))
    print('CODEX_SESSION=' + value.get('session', ''))
    print('EXIT=' + str(value.get('exit')) + (' (기존 세션 실패 → 새 세션으로 재실행)' if value.get('fell_back') else ''))
    print('LOG=' + str(job / f'codex-{task}.jsonl'))
    print('--- Codex 최종 보고 ---\n' + (final or '(최종 보고 없음 — LOG 확인 필요)'))
    return 0 if value.get('exit') == 0 else 1


def submit(args, job):
    brief = sys.stdin.read().strip()
    if len(brief) < 20: raise SystemExit('작업 지시서(brief)를 stdin으로 전달하세요.')
    active = running(job)
    if len(active) >= MAX_PARALLEL:
        raise SystemExit(f'Codex 작업이 이미 {len(active)}개 진행 중입니다. --wait로 하나를 끝낸 뒤 맡기세요.')
    state = json.loads((job / 'codex.json').read_text()) if (job / 'codex.json').exists() else {}
    session = '' if args.fresh else (args.resume or state.get('session') or os.environ.get('REELS_CODEX_SESSION', ''))
    # One Codex session cannot run two turns at once: a parallel task gets its own session.
    busy = {t.get('session') for t in active}
    primary = not args.fresh and not active
    if session and session in busy: session, primary = '', False
    task = len(list((job / 'tasks').glob('*.brief'))) + 1
    (job / 'tasks' / f'{task}.brief').write_text(brief)
    write_task(job, task, {'task': task, 'title': args.title, 'session': session, 'read_only': args.read_only,
                           'timeout': args.timeout, 'primary': primary, 'status': 'running', 'started_at': time.time(),
                           'worker_pid': os.getpid()})
    if not args.background:
        execute(job, task)
        return report(job, task)
    worker = subprocess.Popen([sys.executable, __file__, '--run-task', str(task)], cwd=ROOT,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              start_new_session=True)
    write_task(job, task, {**read_task(job, task), 'worker_pid': worker.pid})
    print(f'TASK={task} 시작 · {args.title}\n완료 확인: python3 auto-dev-agent/codex_task.py --wait {task}')
    return 0


def wait(job, task, limit):
    deadline = time.time() + limit
    while True:
        value = read_task(job, task)
        if not value: raise SystemExit(f'TASK={task} 기록이 없습니다.')
        if value.get('status') == 'done': return report(job, task)
        if not alive(value.get('worker_pid')):
            write_task(job, task, {**value, 'status': 'done', 'exit': 'worker_lost'})
            return report(job, task)
        if time.time() > deadline:
            print(f'TASK={task} 아직 진행 중 ({int(time.time() - value["started_at"])}초 경과). 다시 --wait 하세요.')
            return 2
        time.sleep(5)


def stop_all(job):
    """Host cleanup: end every Codex worker/process still running for this job."""
    stopped = 0
    for path in sorted((job / 'tasks').glob('*.json')):
        value = read_task(job, path.stem)
        if value.get('status') != 'running': continue
        for key in ('codex_pid', 'worker_pid'):
            if alive(value.get(key)):
                try: os.killpg(value[key], signal.SIGTERM)
                except (ProcessLookupError, PermissionError): pass
        write_task(job, path.stem, {**value, 'status': 'done', 'exit': 'stopped'})
        stopped += 1
    return stopped


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--title', help='Slack 진행 한 줄에 쓰일 짧은 작업명')
    parser.add_argument('--resume', default='', help='이어갈 Codex 세션 ID (기본: 이 Slack 스레드의 세션)')
    parser.add_argument('--fresh', action='store_true', help='새 Codex 세션으로 시작')
    parser.add_argument('--read-only', action='store_true', help='조사·검토 전용 (파일 수정 금지)')
    parser.add_argument('--background', action='store_true', help='바로 반환하고 Codex는 뒤에서 실행')
    parser.add_argument('--wait', type=int, help='해당 TASK가 끝날 때까지 기다린 뒤 결과 출력')
    parser.add_argument('--wait-limit', type=int, default=3600)
    parser.add_argument('--status', action='store_true')
    parser.add_argument('--run-task', type=int, help=argparse.SUPPRESS)
    parser.add_argument('--timeout', type=int, default=int(os.environ.get('REELS_CODEX_TIMEOUT', '3600')))
    args = parser.parse_args()
    job = job_dir()
    if args.run_task: execute(job, args.run_task); return 0
    if args.wait: return wait(job, args.wait, args.wait_limit)
    if args.status:
        for path in sorted((job / 'tasks').glob('*.json'), key=lambda p: int(p.stem)):
            value = read_task(job, path.stem)
            print(f"TASK={value.get('task')} {value.get('status')} exit={value.get('exit', '-')} · {value.get('title')}")
        return 0
    if not args.title: parser.error('--title이 필요합니다.')
    return submit(args, job)


if __name__ == '__main__': raise SystemExit(main())
