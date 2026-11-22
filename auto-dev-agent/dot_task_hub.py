"""One Dot-owned logical queue for trusted Slack events and Pixel controls.

No Slack polling, watcher registration, shell execution, listener or default I/O.
Live bootstrap requires installed verified adapters and explicit migration proof.
All host verifiers are callable registrations, never supplied in message bodies.
"""
from contextlib import contextmanager
from decimal import Decimal
import hashlib,json,re,sqlite3,time
from pathlib import Path

from connection_first import Broker
from device_dispatch import Ledger,raw
from device_assignment import explicit_device
from video_cloud import fingerprint,require,Ledger as VideoLedger
from video_download_contract import private_input,POLICY

STATES={'received':'접수','waiting':'대기','running':'실행','feedback':'피드백','done':'완료','stopped':'중지'}
REVIEW=('script','client_guide','cuts','korean_subtitles','motion','assets','sample','project')


def disconnected_snapshot():
    return dict(queue_connected=False,verification='unconnected',counts=None,tasks=[],utilization=None,
                reason='원 큐·실제 이벤트 수신 미연결')


class Hub:
    def __init__(self,state_root,source_revision,config,*,verifiers=None,fixture=False,clock=time.time):
        self.config,self.verifiers,self.fixture,self.clock=config,verifiers or {},fixture,clock
        self.source=source_revision;self.root=Path(state_root).absolute()
        require(self.root.resolve()==self.root and re.fullmatch('[a-f0-9]{40}',source_revision),'PINNED_ISOLATED_STATE_REQUIRED')
        if not fixture:
            require(config.get('enabled') is True and config.get('migration_verified') is True
                and config.get('legacy_consumers_excluded') and config.get('canonical_queue_id'),'DOT_LIVE_MIGRATION_NOT_VERIFIED')
            self._proof('main',{'queue_id':config['canonical_queue_id'],'source_revision':source_revision})
        self.root.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(self.root/'dot.sqlite3',isolation_level=None,timeout=10);self.db.row_factory=sqlite3.Row
        self.db.executescript('''
          PRAGMA synchronous=FULL;
          CREATE TABLE IF NOT EXISTS dot_identity(id INTEGER PRIMARY KEY CHECK(id=1),queue TEXT,source TEXT);
          CREATE TABLE IF NOT EXISTS dot_tasks(id TEXT PRIMARY KEY,channel TEXT,parent TEXT,destination TEXT,
            revision INTEGER,state TEXT,reason TEXT,owner TEXT,cloud_task TEXT,source_plan TEXT,last_slack TEXT,result TEXT);
          CREATE TABLE IF NOT EXISTS dot_aliases(channel TEXT,parent TEXT,task TEXT,PRIMARY KEY(channel,parent));
          CREATE TABLE IF NOT EXISTS dot_events(id TEXT PRIMARY KEY,digest TEXT,task TEXT,revision INTEGER,origin TEXT,instruction TEXT,text TEXT);
          CREATE TABLE IF NOT EXISTS dot_plans(task TEXT,revision INTEGER,profile TEXT,jid TEXT,PRIMARY KEY(task,revision));
          CREATE TABLE IF NOT EXISTS dot_effects(id TEXT PRIMARY KEY,task TEXT,revision INTEGER,kind TEXT,payload TEXT,receipt TEXT);
        ''')
        identity=(config['canonical_queue_id'],source_revision)
        with self.transaction():
            prior=self.db.execute('SELECT queue,source FROM dot_identity').fetchone()
            require(not prior or tuple(prior)==identity,'EXISTING_QUEUE_ID_OR_PIN_MISMATCH_NO_IMPLICIT_MIGRATION')
            self.db.execute('INSERT OR IGNORE INTO dot_identity VALUES(1,?,?)',identity)
        self.devices=Ledger(self.root/'devices',source_revision,config.get('devices',{}),clock=clock)
        self.broker=Broker(self.devices)
    def close(self):self.db.close()
    @contextmanager
    def transaction(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:yield;self.db.commit()
        except BaseException:self.db.rollback();raise
    def _proof(self,kind,payload,credential=None):
        verifier=self.verifiers.get(kind);require(callable(verifier),'VERIFIED_'+kind.upper()+'_ADAPTER_MISSING')
        proof=verifier(credential,payload)
        require(isinstance(proof,dict) and proof.get('authenticated') is True and proof.get('evidence')
            and proof.get('verification')==('fixture' if self.fixture else 'live')
            and proof.get('payload_sha256')==fingerprint(payload)
            and proof.get('workspace_id')==self.config['workspace_id']
            and proof.get('principal')==self.config['author_id']
            and 0<=self.clock()-proof.get('observed_at',0)<=60,'AUTHENTICATED_'+kind.upper()+'_PROOF_REQUIRED')
        if kind=='pixel':require(proof.get('csrf_valid') is True,'EXISTING_PIXEL_CSRF_VERIFICATION_REQUIRED')
        if kind=='main':require(proof.get('canonical_queue_id')==self.config['canonical_queue_id']
            and proof.get('source_revision')==self.source and proof.get('github_pin_verified') is True
            and proof.get('queue_connected') is True and 0<=self.clock()-proof.get('github_observed_at',0)<=60,
            'CANONICAL_QUEUE_AND_FRESH_GITHUB_PIN_REQUIRED')
        return proof
    def _connected(self):
        if self.fixture:return False
        try:self._proof('main',{'queue_id':self.config['canonical_queue_id'],'source_revision':self.source});return True
        except ValueError:return False
    def task(self,task_id):
        row=self.db.execute('SELECT * FROM dot_tasks WHERE id=?',(task_id,)).fetchone()
        require(row,'ORIGINAL_LOGICAL_TASK_MISSING');return dict(row)
    def _channel(self,channel):require(channel in self.config['channels'],'APPROVED_CHANNEL_REQUIRED')
    def slack(self,envelope,credential=None):
        if not self.fixture:require(self._connected(),'OFFLINE_DOT_ADMISSION_BLOCKED')
        self._proof('slack',envelope,credential)
        message=envelope.get('event',{})
        require(envelope.get('team_id')==self.config['workspace_id'] and envelope.get('event_id')
            and message.get('type')=='message' and message.get('user')==self.config['author_id']
            and not message.get('bot_id') and not message.get('subtype') and not message.get('edited')
            and not message.get('hidden'),'NORMALIZED_OWNER_SLACK_MESSAGE_REQUIRED')
        channel=message.get('channel');self._channel(channel)
        ts=message.get('ts');parent=message.get('thread_ts') or ts
        require(all(isinstance(x,str) and re.fullmatch(r'[1-9]\d*\.\d{6}',x) for x in (ts,parent)),'EXACT_SLACK_THREAD_REQUIRED')
        text=message.get('text');require(isinstance(text,str) and 0<len(text.strip())<=6000,'BOUNDED_TEXT_REQUIRED')
        alias=self.db.execute('SELECT task FROM dot_aliases WHERE channel=? AND parent=?',(channel,parent)).fetchone()
        require(alias or ts==parent,'ORIGINAL_ROOT_NOT_ADMITTED_NO_BACKLOG_REPLAY')
        task_id=alias[0] if alias else fingerprint([self.config['workspace_id'],channel,parent])
        body=dict(origin='slack',channel=channel,parent=parent,instruction=ts,text=text.strip())
        return self._accept('slack:'+fingerprint([self.config['workspace_id'],channel,ts]),body,task_id,
            dict(kind='slack',channel_id=channel,parent=parent),slack_stamp=ts)
    def pixel(self,payload,credential=None):
        if not self.fixture:require(self._connected(),'OFFLINE_DOT_ADMISSION_BLOCKED')
        self._proof('pixel',payload,credential)
        require(set(payload)<= {'request_id','task_id','channel_id','text','kind','base_revision'}
            and re.fullmatch('[a-f0-9]{32}',payload.get('request_id','')),'BOUNDED_PIXEL_CONTROL_REQUIRED')
        kind=payload.get('kind','instruction');require(kind in ('instruction','feedback','answer','stop'),'UNSUPPORTED_PIXEL_CONTROL')
        text=payload.get('text');require(isinstance(text,str) and 0<len(text.strip())<=6000,'BOUNDED_TEXT_REQUIRED')
        prior=self.task(payload['task_id']) if payload.get('task_id') else None
        require(kind!='stop' or prior and text=='중지','EXACT_STOP_OF_EXISTING_TASK_REQUIRED')
        channel=prior['channel'] if prior else payload.get('channel_id');self._channel(channel)
        parent=prior['parent'] if prior else 'pixel:'+payload['request_id']
        task_id=prior['id'] if prior else fingerprint([self.config['workspace_id'],channel,parent])
        body=dict(origin='pixel',channel=channel,parent=parent,instruction=payload['request_id'],text=text.strip(),kind=kind,
                  base_revision=payload.get('base_revision'))
        destination=json.loads(prior['destination']) if prior else dict(kind='pixel',receipt=payload['request_id'])
        return self._accept('pixel:'+payload['request_id'],body,task_id,destination,base_revision=payload.get('base_revision') if prior else None)
    def _accept(self,key,body,task_id,destination,*,slack_stamp=None,base_revision=None):
        digest=fingerprint(body)
        with self.transaction():
            old=self.db.execute('SELECT * FROM dot_events WHERE id=?',(key,)).fetchone()
            if old:
                require(old['digest']==digest,'CONFLICTING_DUPLICATE_EVENT');return dict(task_id=old['task'],revision=old['revision'],duplicate=True)
            prior=self.db.execute('SELECT * FROM dot_tasks WHERE id=?',(task_id,)).fetchone()
            if prior and body['origin']=='pixel':require(type(base_revision) is int and base_revision==prior['revision'],'STALE_PIXEL_FEEDBACK_REVISION')
            if prior and slack_stamp and prior['last_slack']:
                require(Decimal(slack_stamp)>Decimal(prior['last_slack']),'DELAYED_OLD_SLACK_EVENT_NO_NEW_REVISION')
            rev=prior['revision']+1 if prior else 1
            state='stopped' if body['text']=='중지' else 'feedback' if prior else 'received'
            if not prior:
                self.db.execute('INSERT INTO dot_tasks VALUES(?,?,?,?,?,?,?,NULL,NULL,NULL,?,NULL)',
                    (task_id,body['channel'],body['parent'],raw(destination),rev,state,'',slack_stamp))
                self.db.execute('INSERT INTO dot_aliases VALUES(?,?,?)',(body['channel'],body['parent'],task_id))
            else:self.db.execute('UPDATE dot_tasks SET revision=?,state=?,reason=?,last_slack=COALESCE(?,last_slack) WHERE id=?',
                    (rev,state,'',slack_stamp,task_id))
            self.db.execute('INSERT INTO dot_events VALUES(?,?,?,?,?,?,?)',(key,digest,task_id,rev,body['origin'],body['instruction'],body['text']))
        return dict(task_id=task_id,revision=rev,duplicate=False)
    def link_slack(self,task_id,channel,parent,credential=None):
        task=self.task(task_id);payload=dict(task_id=task_id,channel_id=channel,parent=parent)
        self._proof('link',payload,credential);self._channel(channel)
        require(channel==task['channel'] and re.fullmatch(r'[1-9]\d*\.\d{6}',parent),'SAME_APPROVED_CHANNEL_LINK_REQUIRED')
        with self.transaction():
            old=self.db.execute('SELECT task FROM dot_aliases WHERE channel=? AND parent=?',(channel,parent)).fetchone()
            require(not old or old[0]==task_id,'OTHER_TASK_THREAD_ALREADY_BOUND')
            self.db.execute('INSERT OR IGNORE INTO dot_aliases VALUES(?,?,?)',(channel,parent,task_id))
    def bind_video(self,task_id,plan,credential=None):
        self._proof('video_plan',dict(task_id=task_id,plan=plan),credential)
        task=self.task(task_id)
        require(set(plan)=={'scope','input','local_source','production','output_target'} and plan['scope']['order_id']==task['parent'],
                'APPROVED_VIDEO_ORDER_PLAN_REQUIRED')
        require(set(plan['production'])==set(REVIEW) and all(plan['production'].values()) and plan['output_target'],
                'SCRIPT_GUIDE_CUT_SUBTITLE_MOTION_ASSET_SAMPLE_PROJECT_PLAN_REQUIRED')
        if plan['input'] is not None:private_input(plan['input'])
        else:require(plan['local_source'] and all(plan['local_source'].get(k) for k in ('file_id','parent_id','mime','bytes','sha256')),'VERIFIED_ORIGINAL_SOURCE_METADATA_REQUIRED')
        with self.transaction():
            if task['source_plan']:require(task['source_plan']==raw(plan),'EXISTING_SOURCE_PLAN_REQUIRES_VERIFIED_HANDOFF')
            self.db.execute('UPDATE dot_tasks SET source_plan=? WHERE id=?',(raw(plan),task_id))
    def _wait(self,task_id,reason,revision=None):
        task=self.task(task_id)
        if revision is not None and task['revision']!=revision:return dict(state='superseded',reason='후속 지시가 앞선 결과를 대체함')
        self.db.execute("UPDATE dot_tasks SET state='waiting',reason=? WHERE id=? AND revision=?",(reason,task_id,task['revision']))
        return dict(state='waiting',reason=reason)
    def plan(self,task_id,revision,profile):
        if not self.fixture:require(self._connected(),'OFFLINE_DOT_NEW_WORK_BLOCKED')
        task=self.task(task_id);require(task['revision']==revision,'LATEST_FEEDBACK_REVISION_REQUIRED')
        require(profile in self.config['profiles'],'APPROVED_BOUNDED_WORKFLOW_PROFILE_REQUIRED')
        if task['state']=='stopped':return dict(state='stopped',reason='원 실행 종료 관찰 필요 · 자동 재시작 금지')
        if self.config['channels'][task['channel']].get('paused'):return self._wait(task_id,'기존 영업 중지 유지')
        profile_data=self.config['profiles'][profile]
        event=dict(self.db.execute('SELECT * FROM dot_events WHERE task=? AND revision=?',(task_id,revision)).fetchone())
        hint=explicit_device(event['text'])
        if hint=='conflict':return self._wait(task_id,'서로 다른 명시 기기 충돌')
        if task['owner'] and hint and hint!=task['owner']:return self._wait(task_id,'기존 담당과 명시 기기가 달라 안전한 인계 확인 필요')
        with self.transaction():
            old=self.db.execute('SELECT profile FROM dot_plans WHERE task=? AND revision=?',(task_id,revision)).fetchone()
            require(not old or old[0]==profile,'SAME_REVISION_PLAN_CONFLICT')
            self.db.execute('INSERT OR IGNORE INTO dot_plans VALUES(?,?,?,NULL)',(task_id,revision,profile))
        if profile.startswith('video_'):
            if not task['source_plan']:return self._wait(task_id,'승인된 원본·대본·고객 가이드·프로젝트 계획 미연결')
            source=json.loads(task['source_plan'])
            if task['cloud_task']:return dict(state='existing_cloud',task_id=task['cloud_task'],create_new_task=False)
            if source['input'] is not None:return dict(state='cloud_ready',local_download_required=False)
            if profile=='video_cloud':return self._wait(task_id,'원본 다운로드 확인 대기 · Cloud 중복 제출 금지')
        destination=json.loads(task['destination']);origin='pixel' if destination['kind']=='pixel' else 'slack'
        # Internal version IDs are sortable for exact stop; original Slack/Pixel
        # instruction IDs remain immutable in both events and this payload.
        job=dict(origin=origin,channel_id=task['channel'],parent=task['parent'],instruction_id=str(revision)+'.000001',revision=revision,
            original_instruction_id=event['instruction'],input_origin=event['origin'],
            text=event['text'],sender_id=self.config['author_id'],destination=destination,
            capabilities=profile_data['capabilities'],accounts=profile_data.get('accounts',[]),files=profile_data.get('files',[]),
            tools=profile_data.get('tools',[]),customer_scopes=profile_data.get('customer_scopes',[]),screen=profile_data['screen'],
            weight=profile_data['weight'],stage=profile_data['stage'],priority=profile_data.get('priority',0),feature=profile,
            logical_task_id=task_id,workflow_id=profile_data['workflow_id'])
        if profile=='video_download':
            source=json.loads(task['source_plan']);local=source['local_source'];job.update(result_policy=POLICY,
                download_source={**source['scope'],'file_id':local['file_id'],'parent_id':local['parent_id']},
                input_provider_id=source['output_target']['provider_id'],input_owner_id=source['output_target']['owner_id'],
                download_source_mime=local['mime'],download_source_sha256=local['sha256'],download_source_bytes=local['bytes'])
        accepted=self.devices.accept(job);jid=accepted['id']
        self.db.execute('UPDATE dot_plans SET jid=? WHERE task=? AND revision=?',(jid,task_id,revision));decisions=self.broker.reserve()
        row=self.devices.status(jid)
        if row['device']:self.db.execute('UPDATE dot_tasks SET owner=? WHERE id=?',(row['device'],task_id))
        if row['state']=='queued':return self._wait(task_id,'기기 연결·인증·명시 지정·도구·화면·슬롯 조건 대기: '+row['reason'])
        return dict(state='assigned',job_id=jid,device=row['device'],decision=json.loads(row['reason']))
    def _adapter(self,adapter):
        require(adapter is not None and callable(getattr(adapter,'capabilities',None)),'INSTALLED_APPROVED_ADAPTER_MISSING')
        caps=adapter.capabilities();require(caps.get('verification')==('fixture' if self.fixture else 'live') and caps.get('evidence'),
                'ADAPTER_VERIFICATION_MODE_MISMATCH')
    def _effect(self,task,kind,payload,adapter):
        self._adapter(adapter)
        key=fingerprint([task['id'],'create' if kind=='submit' else task['revision'],kind])
        with self.transaction():
            old=self.db.execute('SELECT * FROM dot_effects WHERE id=?',(key,)).fetchone()
            require(self.task(task['id'])['revision']==task['revision'],'LATEST_FEEDBACK_CHANGED_NO_OLD_EFFECT')
            if old:
                if kind!='submit':require(old['payload']==raw(payload),'IMMUTABLE_EFFECT_CONFLICT')
                if old['receipt']:return json.loads(old['receipt'])
            else:self.db.execute('INSERT INTO dot_effects VALUES(?,?,?,?,?,NULL)',(key,task['id'],task['revision'],kind,raw(payload)))
        receipt=adapter.lookup(key) if old else adapter.invoke(key,kind,payload)
        require(receipt and receipt.get('confirmed') is True and receipt.get('operation_id')==key and receipt.get('evidence'),
                'EXECUTION_UNCERTAIN_LOOKUP_ONLY_NO_RESTART')
        self.db.execute('UPDATE dot_effects SET receipt=? WHERE id=?',(raw(receipt),key));return receipt
    def tick(self,task_id,*,worker=None,cloud=None,returns=None):
        task=self.task(task_id);revision=task['revision']
        if not self.fixture and not self._connected():
            observation=None
            if task['cloud_task'] and cloud is not None:
                try:
                    self._adapter(cloud)
                    observed=cloud.invoke(fingerprint([task_id,'offline-observe']),'read',dict(task_id=task['cloud_task']))
                    require(observed.get('task_id')==task['cloud_task'],'EXISTING_CLOUD_TASK_STATE_MISMATCH')
                    observation=dict(task_id=task['cloud_task'],turn_state=observed.get('turn_state'))
                except (ValueError,KeyError,ConnectionError,TimeoutError,OSError):pass
            return dict(**self._wait(task_id,'Dot 원 큐·GitHub/인증 단절 · 신규 실행 금지',revision),observation=observation)
        if task['state']=='stopped':
            if worker is not None:
                try:
                    self._adapter(worker)
                    thread=raw([task['channel'],task['parent']])
                    stopped=self.devices.stop_before(thread,str(revision)+'.000001',worker)
                    return dict(state='stopped' if stopped else 'waiting',reason='종료 확인' if stopped else '기존 operation 종료 확인 대기')
                except (ValueError,ConnectionError,TimeoutError,OSError):pass
            return dict(state='stopped',reason='기존 작업 종료 관찰 필요 · 자동 재실행 없음')
        plan=self.db.execute('SELECT * FROM dot_plans WHERE task=? AND revision=?',(task_id,task['revision'])).fetchone()
        if not plan:return self._wait(task_id,'Dot의 승인된 업무 분류·단계 판단 대기')
        try:
            source=json.loads(task['source_plan']) if task['source_plan'] else None
            if plan['profile'].startswith('video_'):
                if not source:return self._wait(task_id,'원본·가이드 계획 미연결')
                if source['input'] is None:
                    require(plan['jid'],'LOCAL_DOWNLOAD_DEPENDENCY_WAIT')
                    self._adapter(worker);self.broker.drive(worker)
                    status=self.devices.status(plan['jid'])
                    if status['state']!='finished':return self._wait(task_id,'로컬 다운로드 미완료/단절 · 기존 operation만 조회')
                    receipt=json.loads(status['result'])['download_receipt'];private_input(receipt['input'])
                    self._proof('download_receipt',dict(task_id=task_id,receipt=receipt))
                    source['input']=receipt['input'];self.db.execute('UPDATE dot_tasks SET source_plan=? WHERE id=?',(raw(source),task_id))
                self._adapter(cloud)
                if not task['cloud_task']:
                    payload=dict(title='영상편집 · '+task['parent']+' · '+task['id'][:32],logical_task_id=task['id'],scope=source['scope'],revision=task['revision'],input=source['input'],
                        production=source['production'],engine='ffmpeg',local_render_count=0,hyperframes_count=0,output_target=source['output_target'])
                    remote=self._effect(task,'submit',payload,cloud)
                    require(remote.get('task_id') and remote.get('runtime')=='codexCloud' and remote.get('title')==payload['title'],
                            'EXACT_CLOUD_TASK_AND_KOREAN_TITLE_RECEIPT_REQUIRED')
                    self.db.execute('UPDATE dot_tasks SET cloud_task=? WHERE id=?',(remote['task_id'],task_id));task=self.task(task_id)
                    require(task['revision']==revision,'LATEST_FEEDBACK_CHANGED_NO_OLD_RESULT')
                submitted=self.db.execute("SELECT 1 FROM dot_effects WHERE task=? AND revision=? AND kind IN ('submit','followup') AND receipt IS NOT NULL",(task_id,task['revision'])).fetchone()
                if not submitted:
                    state=cloud.invoke(fingerprint([task_id,task['revision'],'read']),'read',dict(task_id=task['cloud_task']))
                    require(state.get('task_id')==task['cloud_task'],'EXISTING_CLOUD_TASK_STATE_MISMATCH')
                    if state.get('turn_state') not in ('completed','stopped'):return self._wait(task_id,'같은 Cloud 작업 상태·기존 턴 종료 확인 대기')
                    event=self.db.execute('SELECT text FROM dot_events WHERE task=? AND revision=?',(task_id,task['revision'])).fetchone()
                    self._effect(task,'followup',dict(task_id=task['cloud_task'],revision=task['revision'],instruction=event['text'],input=source['input']),cloud)
                self.db.execute("UPDATE dot_tasks SET state='running',reason='' WHERE id=? AND revision=?",(task_id,revision))
                snapshot=cloud.invoke(fingerprint([task_id,task['revision'],'poll']),'poll',dict(task_id=task['cloud_task'],revision=task['revision']))
                require(snapshot.get('task_id')==task['cloud_task'] and snapshot.get('revision')==task['revision'],'STALE_CLOUD_RESULT_NOT_RETURNABLE')
                if snapshot.get('state')!='completed':return dict(state='running',task_id=task['cloud_task'])
                proof=snapshot.get('worker_receipt',{});output=snapshot['output'];VideoLedger._library(output)
                require(output.get('kind')=='private_media' and output.get('access')=='owner_private','OWNER_PRIVATE_FINAL_OUTPUT_REQUIRED')
                require(output.get('provider_id')==source['output_target']['provider_id']
                    and output.get('owner_id')==source['output_target']['owner_id'],'APPROVED_PRIVATE_OUTPUT_TARGET_REQUIRED')
                previous=json.loads(task['result']) if task['result'] else None
                if previous and previous.get('kind')=='video' and previous['revision']<task['revision']:
                    require(output['sha256']!=previous['output']['sha256'],'PREVIOUS_SAMPLE_REUSED_AFTER_EDIT_FEEDBACK')
                require(proof.get('task_id')==task['cloud_task'] and proof.get('revision')==task['revision']
                    and proof.get('engine')=='ffmpeg' and proof.get('remote_runtime_verified') is True
                    and proof.get('local_render_count')==0 and proof.get('hyperframes_count')==0
                    and proof.get('input_sha256')==source['input']['sha256'] and proof.get('output_sha256')==output.get('sha256')
                    and proof.get('subtitles_language')=='ko' and proof.get('original_audio_verified') is True
                    and all(proof.get(k+'_verified') is True for k in REVIEW),'PRODUCTION_PROJECT_ASSET_KOREAN_AUDIO_REVIEW_REQUIRED')
                self._proof('output',dict(task_id=task_id,cloud_task_id=task['cloud_task'],revision=task['revision'],input=source['input'],output=output))
                result=dict(kind='video',output=output,task_id=task['cloud_task'],revision=task['revision'])
            else:
                require(plan['jid'],'ORIGINAL_DEVICE_JOB_MISSING');self._adapter(worker);self.broker.drive(worker)
                row=self.devices.status(plan['jid'])
                if row['state']!='finished':return self._wait(task_id,'원 담당 기기·실행 영수증 대기')
                result=json.loads(row['result'])
            # A newly admitted feedback revision wins over an old result.
            require(self.task(task_id)['revision']==task['revision'],'LATEST_FEEDBACK_CHANGED_NO_OLD_RETURN')
            destination=json.loads(task['destination']);sent=self._effect(task,'return',dict(destination=destination,result=result),returns)
            require(sent.get('destination')==destination,'ORIGINAL_RETURN_LOCATION_MISMATCH')
            if result.get('kind')=='video':require(sent.get('sha256')==result['output']['sha256'],'EXACT_RETURN_FILE_SHA_REQUIRED')
            changed=self.db.execute("UPDATE dot_tasks SET state='done',reason='',result=? WHERE id=? AND revision=?",(raw(result),task_id,revision)).rowcount
            require(changed,'LATEST_FEEDBACK_CHANGED_NO_OLD_RESULT');return dict(state='done',task_id=task_id,revision=revision)
        except (ValueError,KeyError,ConnectionError,TimeoutError,OSError) as exc:
            return self._wait(task_id,str(exc) if isinstance(exc,ValueError) else '기존 operation 응답 미확인 · 조회만 허용',revision)
    def snapshot(self):
        connected=self._connected();tasks=[]
        for row in self.db.execute('SELECT * FROM dot_tasks ORDER BY rowid DESC LIMIT 100'):
            task=dict(row);task.update(status=STATES[task['state']],destination=json.loads(task['destination']),
                result=json.loads(task['result']) if task['result'] else None);task.pop('source_plan');tasks.append(task)
        return dict(queue_connected=connected,verification='fixture' if self.fixture else 'live' if connected else 'unconnected',
            counts={s:sum(t['state']==s for t in tasks) for s in STATES} if connected or self.fixture else None,
            tasks=tasks,channels=self.config['channels'],utilization=None,source_revision=self.source,reason='' if connected else '실제 원 큐·이벤트/기기 왕복 미검증')
