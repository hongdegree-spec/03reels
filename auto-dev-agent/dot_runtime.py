"""One-shot composition for the existing authenticated host; no service installer.

Registered host objects, never message bodies, provide credentials, production
bindings and existing peer transport. The CLI is a read-only readiness audit.
No implicit Slack polling, module/command loading, credential discovery or ports.
"""
import argparse,json,re,sqlite3,time
from contextlib import closing
from pathlib import Path
from dot_task_hub import Hub,TERMINAL
from pixel_dot import PixelDot
from device_dispatch import WorkerJournal,raw
from video_cloud import fingerprint,require


class AuthenticatedSlackIngress:
    """Exact REST readback through the existing scoped Slack SDK/authentication.

    This is an alternative to receiving signing context from Dot's watcher. It
    never trusts a copied message or a Boolean from its caller, and does not
    change the watcher. Only operator-approved roots may be read/admitted.
    """
    def __init__(self,hub,slacks,roots):
        self.hub,self.slacks,self.roots=hub,slacks,json.loads(json.dumps(roots));self.proofs={}
        for row in hub.db.execute('SELECT t.destination FROM dot_tasks t JOIN dot_pixel_origins p ON p.task=t.id'):
            destination=json.loads(row[0])
            if destination['kind']=='slack':self.roots.setdefault(destination['channel_id'],[]).append(destination['parent'])
        hub.verifiers['slack']=self.verify
    def verify(self,credential,payload):
        proof=self.proofs.pop(id(credential),None)
        require(proof and proof[0] is credential and proof[1]['payload_sha256']==fingerprint(payload),
                'AUTHENTICATED_EXACT_SLACK_READBACK_REQUIRED')
        return proof[1]
    def accept(self,channel,parent,ts):
        require(channel in self.hub.config['channels'] and parent in self.roots.get(channel,[]),
                'APPROVED_ISOLATED_ROOT_REQUIRED')
        require(all(isinstance(v,str) and re.fullmatch(r'[1-9]\d*\.\d{6}',v) for v in (parent,ts)),
                'EXACT_SLACK_IDS_REQUIRED')
        slack=self.slacks.get(channel);require(slack is not None,'EXISTING_SCOPED_SLACK_SDK_MISSING')
        info=slack.verify_connection()
        require(info.get('team_id')==self.hub.config['workspace_id'] and info.get('channel_id')==channel
                and info.get('approver_id')==self.hub.config['author_id'],'APPROVED_SLACK_AUTH_SCOPE_REQUIRED')
        result=slack.call('conversations.replies',dict(channel=channel,ts=parent,oldest=ts,latest=ts,inclusive='true',limit=1))
        rows=result.get('messages',[])
        require(result.get('ok') is True and len(rows)==1 and not result.get('has_more')
                and not result.get('response_metadata',{}).get('next_cursor'),'EXACT_BOUNDED_SLACK_READ_REQUIRED')
        message=rows[0]
        require(message.get('ts')==ts and (message.get('thread_ts') or ts)==parent,'EXACT_MESSAGE_THREAD_REQUIRED')
        envelope=dict(team_id=info['team_id'],event_id='rest:'+fingerprint([channel,ts]),
                      event={**message,'type':'message','channel':channel})
        credential=object();self.proofs[id(credential)]=(credential,dict(authenticated=True,
            verification='fixture' if self.hub.fixture else 'live',payload_sha256=fingerprint(envelope),
            workspace_id=info['team_id'],principal=info['approver_id'],observed_at=self.hub.clock(),
            evidence='existing Slack auth.test/channel membership and exact HTTPS message readback'))
        try:return self.hub.slack(envelope,credential)
        finally:self.proofs.pop(id(credential),None)


class LocalWorkerPort:
    """Installed on its own device. Lookup never invokes an executor.

    The remote PC uses an existing authenticated transport implementing this same
    submit/lookup contract; the Mac must not instantiate a PC-local journal.
    """
    def __init__(self,journal,identity,executors,preflight,verify_grant,*,fixture=False):
        require(isinstance(journal,WorkerJournal) and identity and callable(preflight) and callable(verify_grant),'APPROVED_LOCAL_WORKER_REQUIRED')
        self.journal,self.identity,self.executors,self.preflight,self.fixture=journal,identity,executors,preflight,fixture
        self.verify_grant=verify_grant
    def capabilities(self):return dict(verification='fixture' if self.fixture else 'live',evidence='local WorkerJournal and registered bounded executors')
    def submit(self,device,operation,token,job):
        require(device==self.journal.device and job['assigned_device']==device,'LOCAL_WORKER_DEVICE_REQUIRED')
        proof=self.verify_grant(device,operation,token,job)
        require(proof.get('verified') is True and proof.get('evidence') and proof.get('payload_sha256')==fingerprint(job)
                and proof.get('operation')==operation and proof.get('device')==device and proof.get('identity')==self.identity
                and proof.get('verification')==('fixture' if self.fixture else 'live'),'AUTHENTICATED_WORK_GRANT_REQUIRED')
        executor=self.executors.get(job['feature']);require(callable(executor),'REGISTERED_WORKFLOW_EXECUTOR_MISSING')
        self.journal.execute(operation,job,executor,self.preflight)
        return self.lookup(device,operation)
    def lookup(self,device,operation):
        require(device==self.journal.device,'LOCAL_WORKER_DEVICE_REQUIRED')
        with closing(sqlite3.connect(self.journal.database.as_uri()+'?mode=ro',uri=True)) as db:
            row=db.execute('SELECT state,result FROM operations WHERE id=?',(operation,)).fetchone()
        if not row:return None
        answer=dict(identity=self.identity,operation=operation,acknowledged=True)
        if row[0]=='finished':answer['result']=json.loads(row[1])
        return answer


class DevicePorts:
    def __init__(self,ports,*,fixture=False):self.ports,self.fixture=ports,fixture
    def capabilities(self):
        require(bool(self.ports),'AUTHENTICATED_DEVICE_TRANSPORT_MISSING')
        for port in self.ports.values():
            require(port.capabilities().get('verification')==('fixture' if self.fixture else 'live'),'DEVICE_TRANSPORT_MODE_MISMATCH')
        return dict(verification='fixture' if self.fixture else 'live',evidence='registered existing authenticated device ports')
    def submit(self,device,*args):
        require(device in self.ports,'AUTHENTICATED_DEVICE_TRANSPORT_MISSING');return self.ports[device].submit(device,*args)
    def lookup(self,device,*args):
        require(device in self.ports,'AUTHENTICATED_DEVICE_TRANSPORT_MISSING');return self.ports[device].lookup(device,*args)
    def stop(self,device,*args):
        port=self.ports.get(device);require(callable(getattr(port,'stop',None)),'EXISTING_TARGETED_STOP_UNAVAILABLE')
        return port.stop(device,*args)
    def lookup_stop(self,device,*args):
        port=self.ports.get(device);require(callable(getattr(port,'lookup_stop',None)),'EXISTING_STOP_OBSERVER_UNAVAILABLE')
        return port.lookup_stop(device,*args)


class ExistingWritingExecutor:
    """Reuse content-pipeline.Pipeline.process and its saved verification.

    A registered resolver binds logical task/revision to an existing approved
    pipeline run, directories and authenticated feedback application. No new
    Notion job, topic approval, credentials or write scope is synthesized here.
    """
    def __init__(self,resolve,verify_binding,apply_feedback,*,fixture=False):
        require(all(callable(v) for v in (resolve,verify_binding,apply_feedback)),'EXISTING_WRITING_BINDINGS_REQUIRED')
        self.resolve,self.verify,self.feedback=resolve,verify_binding,apply_feedback
        self.fixture=fixture
    def __call__(self,job):
        require(job['feature']=='writing','WRITING_ONLY')
        binding=self.resolve(job);proof=self.verify(job,binding)
        require(proof.get('verified') is True and proof.get('evidence') and proof.get('payload_sha256')==fingerprint(job)
                and proof.get('verification')==('fixture' if self.fixture else 'live'),
                'APPROVED_EXISTING_WRITING_RUN_REQUIRED')
        directory=Path(binding['directory']).absolute()
        require(directory.resolve()==directory,'WRITING_RUN_DIRECTORY_REQUIRED')
        # This registered bridge must validate same-thread topic approval or
        # update the existing run's feedback artifacts before processing it.
        self.feedback(job,binding)
        result=binding['pipeline'].process(binding['run_id'],directory)
        if result.get('state')=='complete':
            verified=json.loads((directory/'verification.json').read_text(encoding='utf-8'))
            draft=json.loads((directory/'draft.json').read_text(encoding='utf-8'))
            require(verified.get('verified') is True and isinstance(draft.get('script'),dict),'VERIFIED_EXISTING_FINAL_SCRIPT_REQUIRED')
            text='\n\n'.join(str(v) for v in draft['script'].values())
            require(text.strip(),'NONEMPTY_FINAL_SCRIPT_REQUIRED')
            return dict(state='done',summary=text,verification='기존 원고 pipeline 저장·재조회 검증',question='')
        question=result.get('reason') or '기존 원고 실행이 진행 중입니다. 같은 업무의 체크포인트를 확인해 이어가세요.'
        return dict(state='needs_input' if result.get('state')=='waiting' else 'continue',
                    summary='기존 원고 실행 체크포인트 보존',verification='기존 pipeline 상태 '+str(result.get('state')),question=question)


class SlackThreadPort:
    """One root or one Pixel follow-up through the existing durable text outbox."""
    def __init__(self,hub,slacks,bot_user_id):self.hub,self.slacks,self.bot=hub,slacks,bot_user_id
    def capabilities(self):return dict(verification='fixture' if self.hub.fixture else 'live',evidence='registered existing Slack scoped outbox')
    def invoke(self,key,kind,payload):
        require(kind in ('thread','pixel_feedback'),'BOUNDED_SLACK_THREAD_ACTION_REQUIRED')
        task=self.hub.task(payload['task_id'])
        self.hub._proof('return_release',dict(task_id=task['id'],revision=task['revision'],destination=payload['destination']))
        slack=self.slacks.get(task['channel']);require(slack is not None,'EXISTING_SCOPED_SLACK_SDK_MISSING')
        info=slack.verify_connection()
        require(info.get('bot_user_id')==self.bot and info.get('team_id')==self.hub.config['workspace_id']
                and info.get('channel_id')==task['channel'],'APPROVED_THREAD_BOT_REQUIRED')
        sent=slack.post('dot-link:'+key,payload['text'],'' if kind=='thread' else payload['destination']['parent'])
        require(sent.get('channel')==task['channel'] and re.fullmatch(r'[1-9]\d*\.\d{6}',sent.get('ts','')),'EXACT_THREAD_POST_RECEIPT_REQUIRED')
        return dict(operation_id=key,confirmed=True,evidence='existing scoped durable Slack outbox',parent=sent['ts'],channel=task['channel'])
    def lookup(self,key):
        row=self.hub.db.execute('SELECT kind,payload FROM dot_effects WHERE id=?',(key,)).fetchone()
        if not row:return None
        payload=json.loads(row['payload']);slack=self.slacks.get(self.hub.task(payload['task_id'])['channel'])
        if slack is None or not slack.db.execute('SELECT 1 FROM slack_outbox WHERE event_key=?',('dot-link:'+key,)).fetchone():return None
        return self.invoke(key,row['kind'],payload) # SDK duplicate path is lookup-only.


class DotRuntime:
    def __init__(self,hub,*,slacks,worker=None,cloud=None,returns=None,threads=None):
        self.hub,self.worker,self.cloud,self.returns,self.threads=hub,worker,cloud,returns,threads
        self.pixel=PixelDot(hub);self.ingress=AuthenticatedSlackIngress(hub,slacks,hub.config.get('isolated_roots',{}))
    def slack(self,channel,parent,ts):return self.ingress.accept(channel,parent,ts)
    def pixel_submit(self,body,credential=None):
        receipt=self.pixel.submit(body,credential);task=self.hub.task(receipt['task_id'])
        self._mirror(task)
        return receipt
    def _mirror(self,task):
        event=self.hub.db.execute('SELECT origin,text FROM dot_events WHERE task=? AND revision=?',(task['id'],task['revision'])).fetchone()
        if event['origin']!='pixel':return
        if self.hub.config.get('pixel_slack_required'):
            require(self.threads is not None,'PIXEL_SLACK_THREAD_PORT_MISSING')
            destination=json.loads(task['destination'])
            if destination['kind']=='pixel':
                event=self.hub.db.execute('SELECT text FROM dot_events WHERE task=? AND revision=1',(task['id'],)).fetchone()
                payload=dict(task_id=task['id'],destination=destination,text='픽셀 업무 · '+task['id'][:12]+'\n'+event[0].replace('<','&lt;').replace('>','&gt;'))
                linked=self.hub._effect(task,'thread',payload,self.threads)
                self.hub.link_slack(task['id'],linked['channel'],linked['parent'])
                # Register the verified created root as an exact input scope.
                self.ingress.roots.setdefault(linked['channel'],[])
                if linked['parent'] not in self.ingress.roots[linked['channel']]:self.ingress.roots[linked['channel']].append(linked['parent'])
            elif task['revision']>1:
                payload=dict(task_id=task['id'],destination=destination,text='픽셀 후속 · '+str(task['revision'])+'\n'+event['text'].replace('<','&lt;').replace('>','&gt;'))
                self.hub._effect(task,'pixel_feedback',payload,self.threads)
    def tick(self,task_id,profile):
        task=self.hub.task(task_id)
        self._mirror(task)
        if task['state']=='continue':
            continued=self.hub.continue_task(task_id)
            if continued.get('blocked'):return continued
            task=self.hub.task(task_id)
        self.hub.plan(task_id,task['revision'],profile)
        return self.hub.tick(task_id,worker=self.worker,cloud=self.cloud,returns=self.returns)


def assemble(state_root,source_revision,config,*,verifiers,slacks,worker=None,cloud=None,returns=None,bot_user_id=None,clock=time.time):
    """Existing authenticated host's installation entry. Never enables flags."""
    require(all(callable(verifiers.get(k)) for k in ('main','pixel','pixel_read','link','return_release')),
            'REGISTERED_EXISTING_HOST_AUTHENTICATION_REQUIRED')
    hub=Hub(state_root,source_revision,config,verifiers=verifiers,clock=clock)
    threads=SlackThreadPort(hub,slacks,bot_user_id) if bot_user_id else None
    return DotRuntime(hub,slacks=slacks,worker=worker,cloud=cloud,returns=returns,threads=threads)


def audit(config):
    missing=[key for key in ('enabled','migration_verified','legacy_consumers_excluded','source_revision','devices') if not config.get(key)]
    return dict(configuration_only=True,operational_ready=False,blockers=missing,
                required_host_bindings=['main/pixel/pixel_read/link/return_release verifiers','existing scoped Slack SDK',
                  'authenticated device transport and preflight/executors','same-task Cloud observer/private provider',
                  'existing writing run/feedback binding','existing Pixel HTTP host mount'],business_execution_started=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--audit-config',required=True)
    args=parser.parse_args();print(json.dumps(audit(json.loads(Path(args.audit_config).read_text(encoding='utf-8'))),ensure_ascii=False,indent=2))
