"""Optional, bounded, read-only Claude consultation for the Codex coordinator."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import claude_runner


def command(cfg):
    return [claude_runner.claude_path(cfg), '-p', '--output-format', 'json',
            '--model', cfg.get('model','opus'), '--effort', cfg.get('effort','medium'),
            '--tools', 'Read,Grep,Glob', '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}', '--max-turns', '3',
            '--append-system-prompt', '읽기 전용 검토만 한다. 파일/인증/큐/DB 변경·Slack 전송·다른 세션/하위모델 실행을 하지 않는다. 검토 결과만 반환한다.']


def consult(prompt, cfg, timeout=180):
    process = subprocess.Popen(command(cfg),stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE,text=True,start_new_session=True)
    try:
        out, err = process.communicate(prompt,timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid,signal.SIGTERM)
        try: process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGKILL); process.communicate()
        return {'ok':False,'error':'Claude 검토 시간 초과'}
    try: value=json.loads(out)
    except ValueError: return {'ok':False,'error':'Claude 응답 형식 오류','exit_code':process.returncode}
    if process.returncode or value.get('is_error'):
        return {'ok':False,'error':str(value.get('result','Claude 실행 실패'))[:500]}
    return {'ok':True,'result':value.get('result','')}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--timeout',type=int,default=180)
    args=parser.parse_args()
    cfg=json.loads(Path(__file__).with_name('ide-bridge-config.json').read_text()).get('claude',{})
    value=consult(sys.stdin.read(),cfg,max(1,min(args.timeout,300)))
    print(json.dumps(value,ensure_ascii=False));return 0 if value['ok'] else 1

if __name__=='__main__': raise SystemExit(main())
