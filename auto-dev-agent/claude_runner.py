"""Slack instruction -> headless Claude orchestrator (delegates to Codex) -> concise Slack report."""
import glob
import json
import os
import re
import signal
import subprocess
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RULES = HERE / 'CLAUDE_ORCHESTRATOR.md'
CLAUDE_GLOB = str(Path.home() / '.vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude')
TOOLS = ['Bash', 'Read', 'Grep', 'Glob', 'Write', 'Edit', 'WebFetch', 'WebSearch',
         # Google Drive: read source footage/scripts; create_file only for user-confirmed final uploads.
         *('mcp__claude_ai_Google_Drive__' + t for t in (
             'search_files', 'list_recent_files', 'get_file_metadata', 'read_file_content',
             'download_file_content', 'create_file'))]
DENIED = ['Bash(git push:*)', 'Bash(git commit:*)', 'Bash(git reset:*)', 'Bash(rm -rf:*)',
          *('mcp__claude_ai_Google_Drive__' + t for t in ('share_file', 'trash_file', 'update_file'))]
STATES = ('done', 'continue', 'needs_input')
MARK = {'done': '✅ 완료', 'continue': '🔄 진행 중', 'needs_input': '❓ 답변 필요'}


def claude_path(cfg):
    if cfg.get('claude_path') and Path(cfg['claude_path']).is_file(): return cfg['claude_path']
    key = lambda p: tuple(int(x) for x in Path(p).parts[-4].split('-')[2].split('.') if x.isdigit())
    found = sorted((p for p in glob.glob(CLAUDE_GLOB) if os.access(p, os.X_OK)), key=key)
    if not found: raise RuntimeError('Claude Code 실행 파일을 찾을 수 없습니다.')
    return found[-1]


def result_contract(result_path):
    return ('\n\n[결과 기록 — 반드시 마지막에 작성]\n'
            '아래 파일 하나에 JSON을 Write로 기록하고 종료하세요: ' + str(result_path) + '\n'
            '{"state": "done|continue|needs_input", "headline": "한 줄 결론(40자 내외)", '
            '"results": ["핵심 결과 최대 4개, 각 1줄"], "remaining": ["남은 일 최대 3개(없으면 빈 배열)"], '
            '"question": "사용자가 답해야 할 질문 또는 빈 문자열", "links": ["결과 URL·노션 링크"], '
            '"verification": "실행한 검증 1~2줄", "body": "사용자가 직접 읽어야 하는 본문(원고·후보안) 또는 빈 문자열"}\n'
            'needs_input이면 question에 추천안과 선택지를 넣으세요. 호스트가 이 JSON을 Slack 보고 형식으로 바꿉니다.')


def validate(result):
    if not isinstance(result, dict) or result.get('state') not in STATES:
        raise ValueError('Claude 결과 기록의 state를 확인해야 합니다.')
    text = lambda k: result.get(k, '') if isinstance(result.get(k, ''), str) else ''
    items = lambda k, n: [str(x).strip() for x in (result.get(k) or []) if str(x).strip()][:n] \
        if isinstance(result.get(k), list) else []
    value = {'state': result['state'], 'headline': text('headline').strip(), 'results': items('results', 6),
             'remaining': items('remaining', 4), 'question': text('question').strip(),
             'links': items('links', 6), 'verification': text('verification').strip(), 'body': text('body').strip()}
    if not value['headline'] or not value['verification']:
        raise ValueError('Claude 결과 기록에 headline/verification이 없습니다.')
    if value['state'] == 'needs_input' and not value['question']:
        raise ValueError('답변 필요 결과에 질문이 없습니다.')
    return value


def slack_markup(text):
    """Model Markdown -> Slack mrkdwn so reports don't show raw ** or [](url)."""
    text = re.sub(r'\[([^\]\n]+)\]\((https?://[^)\s]+)\)', r'<\2|\1>', text)
    text = re.sub(r'\*\*([^*\n]+)\*\*', r'*\1*', text)
    return re.sub(r'(?m)^#{1,6}\s+(.+)$', r'*\1*', text)


def render(result):
    """Fixed Slack shape: status line -> bullets -> decision -> links -> one-line check -> body."""
    result = {k: slack_markup(v) if isinstance(v, str) else [slack_markup(x) for x in v] for k, v in result.items()}
    lines = [MARK[result['state']] + ' · *' + result['headline'].replace('*', '') + '*']
    if result['results']: lines += [''] + ['• ' + x for x in result['results']]
    if result['question']: lines += ['', '*결정 필요*', result['question']]
    if result['remaining']: lines += ['', '*남은 일*'] + ['• ' + x for x in result['remaining']]
    if result['links']: lines += [''] + ['🔗 ' + x for x in result['links']]
    lines += ['', '_검증: ' + result['verification'].replace('\n', ' ') + '_']
    if result['body']: lines += ['', '────────', result['body']]
    return '\n'.join(lines)


def legacy(result):
    """Stored form compatible with prior-result context of other runners."""
    summary = result['headline'] + ('\n' + '\n'.join('- ' + x for x in result['results']) if result['results'] else '')
    if result['remaining']: summary += '\n남은 일: ' + '; '.join(result['remaining'])
    if result['links']: summary += '\n' + ' '.join(result['links'])
    return {'state': result['state'], 'summary': summary, 'verification': result['verification'],
            'question': result['question']}


def alive(pid):
    if not pid: return False
    try:
        os.kill(pid, 0)
        waited = os.waitpid(pid, os.WNOHANG)
        if waited[0] == pid: return False
    except ChildProcessError:
        pass
    except OSError:
        return False
    command = subprocess.run(['ps', '-p', str(pid), '-o', 'command='], capture_output=True, text=True).stdout
    return 'claude' in command


def start(store, route, row, prompt, cfg, result_path, codex_session='', fork=False):
    """Spawn one detached Claude turn; the bridge polls its result file on later ticks.
    fork: another job of this thread is running, so branch a copy of its conversation instead of resuming it."""
    job = (store.directory / 'claude-jobs' / (row['ts'] + '-' + uuid.uuid4().hex[:8])).resolve()
    job.mkdir(parents=True)
    session = store.get_meta('claude_session:' + row['parent'])
    # A session that never got persisted (early failure) cannot be resumed.
    if session and not glob.glob(str(Path.home() / '.claude/projects/*' / (session + '.jsonl'))): session = ''
    claude = cfg.get('claude', {})
    cmd = [claude_path(claude), '-p', '--output-format', 'json', '--model', claude.get('model', 'opus'),
           '--effort', claude.get('effort', 'medium'), '--append-system-prompt-file', str(RULES),
           '--allowedTools', *TOOLS, '--disallowedTools', *DENIED]
    fresh = not session
    base, session = session, (str(uuid.uuid4()) if fork or not session else session)
    cmd += ['--session-id', session] if fresh else (['--resume', base, '--fork-session', '--session-id', session] if fork else ['--resume', session])
    (job / 'prompt.md').write_text(prompt + result_contract(result_path))
    codex = cfg.get('codex', {})
    env = {k: v for k, v in os.environ.items() if k in ('HOME', 'USER', 'LOGNAME', 'PATH', 'TMPDIR', 'LANG', 'LC_ALL')}
    env.update(REELS_JOB_DIR=str(job), REELS_CODEX_SESSION=codex_session, PATH=env.get('PATH', '/usr/bin:/bin'),
               REELS_CODEX_MODEL=codex.get('model', ''), REELS_CODEX_EFFORT=codex.get('effort', ''),
               # One blocking codex_task.py call may wait for a whole Codex run (its own limit is 60 min).
               BASH_DEFAULT_TIMEOUT_MS='3900000', BASH_MAX_TIMEOUT_MS='3900000')
    with (job / 'prompt.md').open() as stdin, (job / 'claude.json').open('w') as out, (job / 'claude.err').open('w') as err:
        process = subprocess.Popen(cmd, stdin=stdin, stdout=out, stderr=err, cwd=ROOT, env=env, start_new_session=True)
    if not fork:
        with store.db: store.set_meta('claude_session:' + row['parent'], session)
    return {'runner': 'claude', 'pid': process.pid, 'session_id': session, 'job_dir': str(job),
            'result_file': str(result_path), 'turn_id': 'claude-' + session[:8] + '-' + str(int(time.time())),
            'thread_id': route['thread_id'], 'posted_progress': 0, 'started_at': time.time(), 'finished': False}


def progress(manifest):
    path = Path(manifest['job_dir']) / 'progress.jsonl'
    if not path.exists(): return []
    lines = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    return lines[manifest.get('posted_progress', 0):]


def usage(manifest):
    try: data = json.loads((Path(manifest['job_dir']) / 'claude.json').read_text())
    except (OSError, json.JSONDecodeError): return {}
    return {'claude_cost_usd': data.get('total_cost_usd'), 'claude_turns': data.get('num_turns'),
            'claude_error': data.get('is_error', False)}


def codex_session(manifest):
    path = Path(manifest['job_dir']) / 'codex.json'
    try: return json.loads(path.read_text()).get('session', '')
    except (OSError, json.JSONDecodeError): return ''


def quick_failure(manifest, now=None):
    """Claude exited early before delegating any work (limit/auth/start error)."""
    elapsed = (now or time.time()) - manifest.get('started_at', 0)
    return elapsed < 300 and not (Path(manifest['job_dir']) / 'progress.jsonl').exists()


LIMIT = re.compile(r'hit your .*limit|usage limit|rate limit|credit balance|overloaded|not logged in|authenticat|login', re.I)


def limit_failure(reason):
    """Claude itself is unavailable (usage limit/auth), not the task failing — Codex can take over."""
    return bool(LIMIT.search(reason or ''))


def transcript(manifest):
    found = glob.glob(str(Path.home() / '.claude/projects/*' / (manifest.get('session_id', '') + '.jsonl')))
    return found[0] if manifest.get('session_id') and found else ''


def failure_reason(manifest):
    try:
        data = json.loads((Path(manifest['job_dir']) / 'claude.json').read_text())
        text = data.get('result') if data.get('is_error') else ''
    except (OSError, json.JSONDecodeError):
        text = ''
    if not text:
        try: text = (Path(manifest['job_dir']) / 'claude.err').read_text().strip().splitlines()[-1]
        except (OSError, IndexError): text = ''
    return str(text)[:200]


def stop_codex(manifest):
    """End Codex tasks the Claude job left running (stop, timeout, or exit without --wait)."""
    import codex_task
    job = Path(manifest['job_dir'])
    return codex_task.stop_all(job) if (job / 'tasks').exists() else 0


def stop(manifest):
    try: os.killpg(manifest['pid'], signal.SIGTERM)
    except (ProcessLookupError, PermissionError): pass
    return stop_codex(manifest)
