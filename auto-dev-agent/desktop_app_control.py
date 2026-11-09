"""On-demand desktop app lease. Never force-quits or adopts a pre-existing app."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time

HERE=Path(__file__).resolve().parent
APP=Path('/Applications/ChatGPT.app')
BUNDLE='com.openai.codex'
STATE=HERE/'desktop-control-state'/'control.json'


def app_pid():
    rows=subprocess.check_output(['ps','-axo','pid=,comm='],text=True).splitlines()
    values=[int(r.split(None,1)[0]) for r in rows if len(r.split(None,1))==2 and r.split(None,1)[1]==str(APP/'Contents/MacOS/ChatGPT')]
    if len(values)>1:raise RuntimeError('앱 프로세스가 여러 개여서 종료하지 않습니다.')
    return values[0] if values else None


def snapshot():
    """Read only thread IDs and rollout file stat, never messages or credentials."""
    home=Path.home()/'.codex';root=(home/'sessions').resolve()
    dbpath=home/'state_5.sqlite'
    with sqlite3.connect(dbpath.resolve().as_uri()+'?mode=ro',uri=True) as db:
        rows=db.execute('SELECT id,rollout_path FROM threads WHERE archived=0 LIMIT 1201').fetchall()
    if len(rows)>1200:raise RuntimeError('대화 상태 조사 범위를 넘어 종료를 보류합니다.')
    result={}
    for tid,raw in rows:
        p=Path(raw).resolve()
        if not p.is_relative_to(root):raise RuntimeError('대화 저장 경로 확인 실패')
        if not p.exists() and Path(str(p)+'.zst').exists():p=Path(str(p)+'.zst')
        try:
            st=p.stat();stamp=[st.st_ino,st.st_size,st.st_mtime_ns]
        except FileNotFoundError:stamp=None
        result[tid]={'path':str(p),'stamp':stamp}
    return result


def terminal(path):
    """Bounded operational markers only; unknown or compressed state blocks quit."""
    p=Path(path)
    if p.suffix!='.jsonl':return False
    try:
        with p.open('rb') as stream:
            stream.seek(0,2);size=stream.tell();stream.seek(max(0,size-1024*1024))
            data=stream.read(1024*1024)
    except OSError:return False
    state=None
    if not data.endswith(b'\n'):return False
    lines=data.splitlines()
    if size>1024*1024:lines=lines[1:]
    for line in lines:
        try:value=json.loads(line)
        except (ValueError,UnicodeError):return False
        if not isinstance(value,dict):return False
        if value.get('type')!='event_msg':continue
        payload=value.get('payload',{})
        if not isinstance(payload,dict):return False
        kind=payload.get('type')
        if kind in ('task_started','task_complete','turn_aborted'):state=kind
    return state in ('task_complete','turn_aborted')


def launch():
    if not APP.is_dir():raise RuntimeError('설치된 앱이 없어 자동 설치하지 않습니다.')
    subprocess.run(['/usr/bin/open','-g','-b',BUNDLE],check=True,timeout=10)
    for _ in range(20):
        pid=app_pid()
        if pid:return pid
        time.sleep(.25)
    raise RuntimeError('앱 시작 확인 실패; 종료 소유권을 추정하지 않습니다.')


def normal_quit():
    # Normal application Quit (no kill/pkill); app can refuse or show its own prompt.
    subprocess.run(['/usr/bin/osascript','-e','tell application id "com.openai.codex" to quit'],
                   check=True,capture_output=True,timeout=10)


def acquire(state,task):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,96}',task):raise ValueError('영문/숫자/_/- 작업ID가 필요합니다.')
    pid=app_pid()
    if state.get('pid')!=pid:state.clear()
    if not pid:
        before=snapshot()
        pid=launch();state.update(owned=True,pid=pid,before=before,leases={})
    else:
        state.setdefault('owned',False);state.setdefault('pid',pid);state.setdefault('leases',{})
    state['leases'][task] = {'released':False}
    return {'state':'ready','owned':state['owned'],'task':task,'preexisting_app_preserved':not state['owned']}


def release(state,task):
    if task not in state.get('leases',{}):return {'state':'blocked','reason':'이 기능의 작업 소유권이 없습니다.'}
    # Keep this lease until a verified quit, so a transient busy/unknown state can be retried.
    state['leases'][task]['released'] = True
    other={k for k,v in state['leases'].items() if k!=task and not v.get('released')}
    if other:return {'state':'blocked','reason':'다른 앱 작업이 남아 있습니다.','other_tasks':len(other)}
    if not state.get('owned'):
        state['leases'].pop(task)
        return {'state':'preserved','reason':'사용자가 이미 열어둔 앱은 종료하지 않습니다.'}
    if app_pid()!=state.get('pid'):
        state.clear();return {'state':'preserved','reason':'프로세스가 변경돼 종료하지 않습니다.'}
    caller=''  # No caller exemption: an active VS Code turn also blocks early quit.
    before=state.get('before',{})
    for _ in range(2):
        current=snapshot()
        changed=[tid for tid,v in current.items() if tid!=caller and v!=before.get(tid)]
        if any(not terminal(current[tid]['path']) for tid in changed):
            return {'state':'blocked','reason':'실행 중이거나 종료 미확인인 대화가 있어 앱을 보존합니다.'}
        # Changes between these checks are re-inspected, not silently accepted.
    if app_pid()!=state.get('pid'):return {'state':'preserved','reason':'종료 직전 프로세스가 변경됐습니다.'}
    normal_quit()
    if app_pid():return {'state':'quit_pending','reason':'앱이 종료를 보류했습니다. 강제 종료하지 않았습니다.'}
    state.clear();return {'state':'closed'}



def finish_instruction(ts):
    """Host callback after a terminal report. A cleanup failure never reruns work."""
    task='slack_'+ts.replace('.','_')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,96}',task):return {'state':'blocked','reason':'invalid instruction'}
    if not STATE.exists():return {'state':'unused'}
    try:
        value=json.loads(STATE.read_text())
        if task not in value.get('leases',{}):return {'state':'unused'}
        done=subprocess.run([os.sys.executable,str(Path(__file__).resolve()),'release','--task',task],
                            capture_output=True,text=True,timeout=15)
        result=json.loads(done.stdout) if done.stdout.strip() else None
        return result if isinstance(result,dict) else {'state':'blocked','reason':'cleanup response unavailable'}
    except (OSError,ValueError,TypeError,AttributeError,subprocess.SubprocessError):
        return {'state':'blocked','reason':'cleanup observation failed; app preserved'}


def main():
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['status','acquire','release']);p.add_argument('--task')
    a=p.parse_args();STATE.parent.mkdir(exist_ok=True)
    with STATE.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        try:state=json.loads(STATE.read_text()) if STATE.exists() else {}
        except (ValueError,OSError):raise SystemExit('앱 제어 기록이 손상돼 자동 종료하지 않습니다.')
        if not isinstance(state,dict) or not isinstance(state.get('leases',{}),dict):raise SystemExit('앱 제어 기록 형식이 손상돼 종료하지 않습니다.')
        if a.mode=='status':value={'state':'running' if app_pid() else 'closed','owned':state.get('owned',False),'leases':len(state.get('leases',{}))}
        else:
            if not a.task:p.error('--task is required')
            # Ownership is saved only after a confirmed launch; an uncertain app stays pre-existing.
            try:value=acquire(state,a.task) if a.mode=='acquire' else release(state,a.task)
            except (OSError,ValueError,RuntimeError,sqlite3.Error,subprocess.SubprocessError) as exc:
                value={'state':'blocked','reason':str(exc)[:300]}
            temp=STATE.with_suffix('.tmp');temp.write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n');temp.chmod(0o600);temp.replace(STATE)
    print(json.dumps(value,ensure_ascii=False))
    return 0 if value['state'] in ('ready','running','closed','preserved') else 75
if __name__=='__main__':raise SystemExit(main())
