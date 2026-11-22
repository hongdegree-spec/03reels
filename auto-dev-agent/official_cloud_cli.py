"""Pinned official `codex cloud exec/list` adapter with one durable submission.

No unofficial API, browser control, key provisioning or guessed environment ID.
CLI follow-up/media APIs are NOT invented: unsupported follow-up is a typed block
that preserves the same task. A verified app-thread mapping is a separate path.
"""
import json
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit

from official_media_adapters import Journal
from video_cloud import fingerprint,require
from device_dispatch import raw

TASK_URL=re.compile(r'https://chatgpt\.com/codex/tasks/([A-Za-z0-9_-]+)')


class OfficialCloudCLI(Journal):
    def __init__(self,database,*,binary,workspace,target,release,runner=subprocess.run,clock=time.time,input_access=None):
        self.binary=Path(binary).absolute();self.workspace=Path(workspace).absolute();self.target=dict(target)
        self.command_counts={}
        self.release=dict(release);self.runner,self.clock,self.input_access=runner,clock,input_access
        require(self.binary.is_file() and self.binary.resolve()==self.binary and self.workspace.resolve()==self.workspace,
                'EXISTING_PINNED_CLI_AND_ISOLATED_WORKSPACE_REQUIRED')
        super().__init__(database)
        self.db.execute('CREATE TABLE IF NOT EXISTS official_cloud(scope TEXT PRIMARY KEY,request TEXT,candidate TEXT,receipt TEXT,trial TEXT UNIQUE)')
    def _run(self,args):
        kind='login_status' if args==['login','status'] else 'cloud_exec' if args[:2]==['cloud','exec'] else 'cloud_list'
        self.command_counts[kind]=self.command_counts.get(kind,0)+1
        try:return self.runner([str(self.binary),*args],cwd=self.workspace,capture_output=True,text=True,timeout=60)
        except (OSError,subprocess.TimeoutExpired):raise ValueError('OFFICIAL_CLI_RESPONSE_UNKNOWN_NO_RESUBMIT') from None
    def _gate(self):
        require(self.release.get('approved') is True and self.release.get('authorization_evidence'),'EXACT_CLOUD_EXECUTION_RELEASE_REQUIRED')
        require(self.target.get('namespace')=='official_cli' and self.target.get('environment_id')
            and self.target.get('discovery_source')=='official_cli_environment_picker'
            and self.target['environment_id'] in self.target.get('observed_environment_ids',[])
            and self.target.get('discovery_evidence') and self.target.get('approved') is True,
            'ACTUAL_APPROVED_CLI_ENVIRONMENT_REQUIRED_NO_APP_ID_SUBSTITUTION')
        login=self._run(['login','status'])
        require(login.returncode==0 and 'logged in' in (login.stdout+login.stderr).lower(),'OFFICIAL_CLI_EXECUTOR_AUTH_UNVERIFIED')
        remote=self._run(['cloud','list','--json','--limit','1','--env',self.target['environment_id']])
        require(remote.returncode==0,'FRESH_CLOUD_AUTHENTICATED_READ_FAILED')
        try:observed=json.loads(remote.stdout)
        except ValueError:raise ValueError('FRESH_CLOUD_AUTHENTICATED_READ_INVALID') from None
        require(isinstance(observed,dict) and isinstance(observed.get('tasks'),list),'FRESH_CLOUD_AUTHENTICATED_READ_INVALID')
    def submit(self,request):
        require(set(request)=={'scope','revision','title','nonce','input','instruction'} and request['scope']
            and type(request['revision']) is int and request['revision']>0
            and re.fullmatch('[a-f0-9]{32}',request['nonce']) and request['nonce'] in request['title']
            and re.search('[가-힣]',request['title']) and len(request['title'])<=200
            and not any(ord(c)<32 for c in request['title']),'EXACT_NEW_KOREAN_TITLE_SCOPE_AND_NONCE_REQUIRED')
        require(self.release.get('trial_id')==request['nonce'],'EXACT_ONE_TRIAL_CLOUD_RELEASE_REQUIRED')
        self._gate()
        scope=fingerprint(request['scope'])
        with self.transaction():
            claimed=self.db.execute('SELECT scope FROM official_cloud WHERE trial=?',(request['nonce'],)).fetchone()
            require(not claimed or claimed['scope']==scope,'TRIAL_ALREADY_HAS_ONE_CLOUD_SUBMISSION')
            old=self.db.execute('SELECT * FROM official_cloud WHERE scope=?',(scope,)).fetchone()
            if old:
                # A follow-up/reconnect never changes the original submission.
                require(old['request']==raw(request),'EXISTING_CLOUD_TASK_REQUIRES_SAME_TASK_FOLLOWUP')
            else:
                if request['input'] is None:
                    require(self.release.get('neutral_only') is True and request['instruction']=='Return exactly NEUTRAL_PROBE_OK. Do not read files, access networks, render, upload, or change repositories.',
                        'EXACT_NONMEDIA_NEUTRAL_PROBE_REQUIRED')
                    require(request['scope']=={'trial_id':request['nonce']} and request['title']=='비미디어 연결 검증 · '+request['nonce'],
                        'NEUTRAL_PROBE_CANNOT_INCLUDE_CUSTOMER_SCOPE_OR_CUSTOM_PROMPT_TITLE')
                else:
                    require(self.release.get('media') is True and callable(self.input_access),'CLOUD_PRIVATE_INPUT_ACCESS_ADAPTER_MISSING')
                    from video_download_contract import private_input
                    private_input(request['input'])
                    require(self.target.get('repository_source_verified') is True
                        and self.target.get('source_evidence') and self.target.get('remote_branch')
                        and re.fullmatch('[a-f0-9]{40}',self.target.get('remote_source_sha','')),
                        'PINNED_REMOTE_WORKER_SOURCE_REQUIRED')
                    proof=self.input_access(request['input'],self.target['environment_id'])
                    require(proof.get('verified') is True and proof.get('evidence') and proof.get('input')==request['input']
                        and proof.get('environment_id')==self.target['environment_id']
                        and proof.get('bytes')==request['input']['bytes'] and proof.get('sha256')==request['input']['sha256'],
                        'CLOUD_PRIVATE_INPUT_MATERIALIZATION_UNPROVEN')
                self.db.execute('INSERT INTO official_cloud VALUES(?,?,NULL,NULL,?)',(scope,raw(request),request['nonce']))
        if not old:
            prompt=('표시 제목을 다음과 정확히 설정하세요: '+request['title']+'\n'+request['instruction']+
                    '\n검증 바인딩: '+raw(dict(scope=request['scope'],revision=request['revision'],nonce=request['nonce'],input=request['input'])))
            args=['cloud','exec','--env',self.target['environment_id'],'--attempts','1']
            if self.target.get('remote_branch'):args+=['--branch',self.target['remote_branch']]
            result=self._run([*args,prompt])
            # Store a known task ID even on nonzero exit. Never expose raw stdout,
            # prompts, task summaries, bearer values, or signed URLs in receipts.
            candidates=set(TASK_URL.findall(result.stdout+'\n'+result.stderr))
            require(len(candidates)<=1,'CLI_SUBMISSION_AMBIGUOUS_NO_RESUBMIT')
            if candidates:self.db.execute('UPDATE official_cloud SET candidate=? WHERE scope=?',(next(iter(candidates)),scope))
            require(result.returncode==0,'CLI_SUBMISSION_FAILED_OR_UNCERTAIN_NO_RESUBMIT')
        return self.lookup(scope)
    def lookup(self,scope):
        row=self.db.execute('SELECT * FROM official_cloud WHERE scope=?',(scope,)).fetchone()
        if not row:return None
        request=json.loads(row['request'])
        require(self.release.get('trial_id')==request['nonce'],'EXACT_ONE_TRIAL_CLOUD_RELEASE_REQUIRED')
        self._gate();cursor=None;seen=set();matches=[]
        for _ in range(10):
            args=['cloud','list','--json','--limit','20','--env',self.target['environment_id']]
            if cursor:args+=['--cursor',cursor]
            result=self._run(args);require(result.returncode==0,'CLI_TASK_LOOKUP_UNAVAILABLE_NO_RESUBMIT')
            try:data=json.loads(result.stdout)
            except ValueError:raise ValueError('CLI_TASK_LOOKUP_INVALID_JSON') from None
            require(isinstance(data,dict) and isinstance(data.get('tasks'),list),'CLI_TASK_LOOKUP_INVALID_SHAPE')
            for task in data['tasks']:
                if not isinstance(task,dict):continue
                if row['candidate'] and task.get('id')==row['candidate'] or not row['candidate'] and request['nonce'] in str(task.get('title','')):
                    matches.append(task)
            cursor=data.get('cursor')
            if not cursor:break
            require(isinstance(cursor,str) and cursor not in seen,'CLI_TASK_LOOKUP_PAGINATION_LOOP');seen.add(cursor)
        else:raise ValueError('CLI_TASK_LOOKUP_INCOMPLETE_NO_RESUBMIT')
        if not matches:return dict(state='uncertain',scope=scope,task_id=row['candidate'],create_again=False)
        require(len(matches)==1,'CLI_TASK_LOOKUP_AMBIGUOUS_NO_RESUBMIT');task=matches[0]
        require(isinstance(task.get('id'),str) and bool(re.fullmatch('[A-Za-z0-9_-]+',task['id'])),'CLI_EXACT_TASK_ID_REQUIRED')
        if not row['candidate']:
            self.db.execute('UPDATE official_cloud SET candidate=? WHERE scope=?',(task['id'],scope))
        require(task.get('environment_id')==self.target['environment_id'] and task.get('title')==request['title'],
                'CLI_OBSERVED_TASK_ENVIRONMENT_OR_TITLE_MISMATCH_NO_REPLACEMENT')
        url=task.get('url');parsed=urlsplit(url or '')
        require(parsed.scheme=='https' and parsed.netloc=='chatgpt.com' and parsed.path=='/codex/tasks/'+task['id']
                and not parsed.query and not parsed.fragment,'CLI_TASK_URL_BINDING_MISMATCH')
        receipt=dict(confirmed=True,runtime='codexCloud',task_id=task['id'],environment_id=task['environment_id'],
            title=task['title'],url=url,scope=request['scope'],revision=request['revision'],input=request['input'],
            evidence='official CLI exec intent and exact scoped list readback',create_again=False)
        require(not row['receipt'] or row['receipt']==raw(receipt),'CLI_IMMUTABLE_TASK_RECEIPT_CONFLICT')
        self.db.execute('UPDATE official_cloud SET receipt=? WHERE scope=?',(raw(receipt),scope));return receipt
    def followup(self,scope,instruction):
        row=self.db.execute('SELECT candidate FROM official_cloud WHERE scope=?',(scope,)).fetchone()
        require(row,'EXISTING_TASK_RECORD_REQUIRED')
        # Observed CLI help declares exec/status/list/apply/diff only. `exec` is
        # NEVER substituted for a message to an existing task.
        return dict(state='blocked',task_id=row['candidate'],create_again=False,
            reason='OFFICIAL_CLI_FOLLOWUP_NOT_DECLARED_REQUIRES_AUTHORIZED_APP_THREAD_MAPPING')


def neutral_request(nonce):
    require(isinstance(nonce,str) and re.fullmatch('[a-f0-9]{32}',nonce),'EXACT_NEUTRAL_TRIAL_NONCE_REQUIRED')
    return dict(scope={'trial_id':nonce},revision=1,nonce=nonce,title='비미디어 연결 검증 · '+nonce,input=None,
        instruction='Return exactly NEUTRAL_PROBE_OK. Do not read files, access networks, render, upload, or change repositories.')


def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation',choices=('neutral-submit','lookup','followup-status'))
    for key in ('database','binary','workspace','config','trial-id'):parser.add_argument('--'+key,required=True)
    args=parser.parse_args();adapter=None
    try:
        config=json.loads(Path(args.config).read_text())
        adapter=OfficialCloudCLI(args.database,binary=args.binary,workspace=args.workspace,target=config['target'],release=config['release'])
        request=neutral_request(args.trial_id);scope=fingerprint(request['scope'])
        result=adapter.submit(request) if args.operation=='neutral-submit' else adapter.lookup(scope) if args.operation=='lookup' else adapter.followup(scope,'')
        print(json.dumps(result,ensure_ascii=False));return 0
    except ValueError as exc:
        print(json.dumps(dict(state='blocked',reason=str(exc),create_again=False,
            command_counts=adapter.command_counts if adapter else {}),ensure_ascii=False));return 2
    except Exception:
        print(json.dumps(dict(state='blocked',reason='OFFICIAL_CLI_ADAPTER_CONFIGURATION_OR_RESPONSE_ERROR',create_again=False)));return 2
    finally:
        if adapter:adapter.close()


if __name__=='__main__':raise SystemExit(main())
