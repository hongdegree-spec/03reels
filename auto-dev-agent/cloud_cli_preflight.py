"""Read-only official CLI probe. Never creates a task or exposes task contents.

An environment ID observed on a task is NOT an approved target/environment list.
No Dot/app environment IDs, credentials, guessed IDs, or private APIs are used.
"""
import argparse
import json
from pathlib import Path
import subprocess
import time


def probe(binary, *, runner=subprocess.run,clock=time.time):
    executable=Path(binary)
    if not executable.is_absolute() or not executable.is_file():raise ValueError('Existing absolute Codex CLI binary required')
    evidence=dict(observed_at=clock(),binary=str(executable),read_only=True,create_count=0,
                  actual_e2e_verified=False,approved_environment_id=None,commands={})
    def run(name,args):
        try:r=runner([str(executable),*args],capture_output=True,text=True,timeout=30)
        except (OSError,subprocess.TimeoutExpired):
            evidence['commands'][name]=dict(ok=False,error='probe_failed_or_timed_out');return None
        evidence['commands'][name]=dict(ok=r.returncode==0,returncode=r.returncode)
        return r if r.returncode==0 else None
    version=run('version',['--version'])
    if version:
        # Version output is constrained; arbitrary stdout/stderr is never emitted.
        import re
        match=re.fullmatch(r'codex-cli ([0-9A-Za-z.+_-]+)\s*',version.stdout)
        evidence['version']=match.group(1) if match else 'unrecognized'
    login=run('login',['login','status'])
    evidence['login_verified']=bool(login and 'logged in' in (login.stdout+login.stderr).lower())
    listing=run('list',['cloud','list','--json','--limit','1'])
    if listing:
        try:
            data=json.loads(listing.stdout);tasks=data.get('tasks') if isinstance(data,dict) else None
            if not isinstance(tasks,list):raise ValueError('Unexpected task listing')
            evidence['visible_task_count']=len(tasks)
            evidence['task_observed_environment_ids']=sorted({v['environment_id'] for v in tasks
                if isinstance(v,dict) and isinstance(v.get('environment_id'),str) and v['environment_id']})
        except (ValueError,KeyError,TypeError):evidence['commands']['list']['ok']=False
    help_result=run('cloud_help',['cloud','--help'])
    if help_result:
        import re
        evidence['declared_commands']=re.findall(r'^  (exec|status|list|apply|diff)\s',help_result.stdout,re.M)
    evidence['blockers']=['approved_cli_environment_mapping_unverified','same_task_followup_unverified',
        'private_input_materialization_unverified','bound_output_receipt_unverified','original_thread_attachment_unverified',
        'background_executor_auth_not_proven_by_user_session']
    return evidence


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--binary',required=True)
    args=p.parse_args();print(json.dumps(probe(args.binary),ensure_ascii=False,indent=2))


if __name__=='__main__':main()
