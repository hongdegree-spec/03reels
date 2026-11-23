"""One-tick host coordinator for accepted Slack/Pixel video jobs.

All external operations use explicitly supplied, existing host adapters. There
is no default network service, credential discovery, cloud creation or local
media renderer. Uncertain side effects are reconciled by operation ID, not replayed.
"""
import argparse
import copy
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

from video_cloud import Ledger, canonical, file_identity, fingerprint, require, select_downloader


class Blocked(RuntimeError):
    def __init__(self, code):
        self.code=code
        super().__init__(code)

def isolated_scope(route):
    cfg=route.get('video_execution',{});scope=cfg.get('isolated_test_scope') or {};slack=route.get('slack',{})
    return bool(scope.get('approved') is True and scope.get('approval_evidence')
        and scope.get('channel_id')==slack.get('channel_id') and scope.get('channel_id')!='C0CDRTGJU1K'
        and scope.get('owner_id')==slack.get('approver_id') and scope.get('workspace_id')==slack.get('team_id')
        and len(cfg.get('approved_new_roots',[]))==1 and cfg.get('admission_not_before'))


def accepted_request(route, row, *, scope, client, subject, pixel_receipt=None, legacy_state=None):
    """Called after existing ingress authentication/admission, never on raw web input."""
    require(route['label']=='영상편집' and (route['slack']['channel_id']=='C0CDRTGJU1K' or isolated_scope(route)), '영상 route가 아닙니다.')
    require(row.get('acked') and row.get('sender_id') and row.get('accepted_evidence'), '기존 접수 확인이 필요합니다.')
    require(not route['slack'].get('approver_id') or row['sender_id']==route['slack']['approver_id'],'APPROVED_VIDEO_OWNER_REQUIRED')
    require(scope['order_id']==row['parent'], '기존 오더 부모가 다릅니다.')
    if row.get('origin')=='pixel_owner':
        destination=dict(type='pixel',parent=row['parent'],receipt=pixel_receipt)
    else:
        require(row.get('origin') in (None,'slack'), '지원하지 않는 입력 경로입니다.')
        destination=dict(type='slack',channel=route['slack']['channel_id'],parent=row['parent'])
    return dict(event_id=route['slack']['channel_id']+':'+row['ts'],scope=scope,client=client,subject=subject,
                instruction=row['text'],destination=destination,authenticated=True,sender_id=row['sender_id'],
                legacy_state=legacy_state)


class Ports:
    """Host-provided adapters. Callbacks must implement invoke + lookup.

    lookup must return the same immutable receipt, None if no receipt is known,
    or raise. None is uncertainty and never authorizes a repeated side effect.
    """
    def __init__(self, *, download=None, media=None, cloud=None, returns=None, fixture=False):
        self.adapters=dict(download=download,media=media,cloud=cloud,returns=returns)
        self.fixture=fixture

    def preflight(self,skip_download=False):
        for name,adapter in self.adapters.items():
            if name=='download' and skip_download:continue
            if adapter is None:
                raise Blocked('ADAPTER_UNCONFIGURED_'+name.upper())
            caps=adapter.capabilities()
            if not caps.get('evidence') or caps.get('verification') != ('fixture' if self.fixture else 'live'):
                raise Blocked('ADAPTER_NOT_VERIFIED_'+name.upper())
            if name=='media' and not (caps.get('private_input') and caps.get('private_output')
                                       and caps.get('same_owner') and caps.get('owner_id')):
                raise Blocked('PRIVATE_MEDIA_ROUNDTRIP_UNAVAILABLE')
            if self.fixture and not caps.get('test_only'):
                raise Blocked('FIXTURE_CANNOT_USE_LIVE_ADAPTER')

    def get(self,name):
        return self.adapters[name]


class CommandAdapter:
    """A narrow JSON-stdin bridge to an already authorized host executable.

    No shell/env credentials or HTTP endpoints are constructed here. This is a
    transport contract, not a claim that a suitable installed bridge exists.
    """
    def __init__(self, argv, capabilities, *, timeout=120):
        require(isinstance(argv,list) and argv and Path(argv[0]).is_absolute()
                and Path(argv[0]).is_file(), '기존 어댑터 실행 파일이 필요합니다.')
        self.argv,self.caps,self.timeout=argv,capabilities,timeout

    def capabilities(self):
        return self.caps

    def _call(self, operation, payload):
        import os
        # Authentication remains in the existing host adapter's own authorized
        # provider. Parent tokens are never copied into a subprocess environment.
        env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','TMPDIR','LANG','LC_ALL','SYSTEMROOT')}
        try:
            r=subprocess.run(self.argv,input=canonical(dict(operation=operation,payload=payload)),
                             text=True,capture_output=True,timeout=self.timeout,env=env)
            if r.returncode:
                raise Blocked('ADAPTER_FAILED_RECONCILE')
            result=json.loads(r.stdout)
            require(isinstance(result,dict), '어댑터 JSON 형식 오류')
            return result
        except (subprocess.TimeoutExpired,OSError,ValueError):
            raise Blocked('ADAPTER_RESPONSE_UNKNOWN') from None

    def invoke(self, operation_id, kind, payload):
        return self._call(kind,dict(operation_id=operation_id,request=payload))

    def lookup(self,operation_id):
        result=self._call('lookup',dict(operation_id=operation_id))
        return result.get('receipt')

    def validate_output(self,output,binding):
        # Read-only provider verification must run even when the transfer
        # receipt is cached. This is an internal bridge verb, not a public API.
        key=fingerprint(['private-drive-validation',output,binding])
        result=self.invoke(key,'validate_output',dict(output=output,binding=binding))
        require(result.get('operation_id')==key and result.get('confirmed') is True and result.get('evidence')
                and result.get('decision')=='owner_private_verified'
                and result.get('output')==output and result.get('binding')==binding,
                'DRIVE_BRIDGE_VALIDATION_RESPONSE_MISMATCH')
        return result


class Pipeline:
    def __init__(self, ledger, ports, work_root, *, current_guard=None):
        self.ledger,self.ports=ledger,ports
        self.current_guard=current_guard
        self.root=Path(work_root).absolute()
        require(self.root.resolve()==self.root, '작업 경로 symlink를 허용하지 않습니다.')
        self.ledger.db.executescript('''
          CREATE TABLE IF NOT EXISTS cloud_effects(
            id TEXT PRIMARY KEY, request TEXT NOT NULL, receipt TEXT);
          CREATE TABLE IF NOT EXISTS cloud_plans(
            video TEXT NOT NULL, revision INTEGER NOT NULL, plan TEXT NOT NULL,
            PRIMARY KEY(video,revision));
          CREATE TABLE IF NOT EXISTS cloud_outputs(video TEXT,revision INTEGER,sha TEXT,PRIMARY KEY(video,revision));
        ''')

    def _current(self, video_id, revision):
        if self.current_guard:self.current_guard()
        v=self.ledger.video(video_id)
        if v['revision']!=revision or v['state'] in ('stopped','cancelled'):
            raise Blocked('LATEST_INSTRUCTION_CHANGED')
        return v

    def effect(self, adapter, kind, payload, *, video_id, revision, shared=False):
        key=fingerprint([video_id,None if shared else revision,adapter,kind,payload])
        body=canonical(dict(adapter=adapter,kind=kind,payload=payload))
        with self.ledger.transaction():
            self._current(video_id,revision)
            row=self.ledger.db.execute('SELECT * FROM cloud_effects WHERE id=?',(key,)).fetchone()
            if row and row['receipt']:
                return json.loads(row['receipt'])
            fresh=row is None
            if fresh:
                self.ledger.db.execute('INSERT INTO cloud_effects VALUES(?,?,NULL)',(key,body))
        port=self.ports.get(adapter)
        self._current(video_id,revision)
        receipt=port.invoke(key,kind,payload) if fresh else port.lookup(key)
        if receipt is None:
            raise Blocked('SIDE_EFFECT_UNCERTAIN_'+kind.upper())
        require(receipt.get('operation_id')==key and receipt.get('confirmed') is True
                and receipt.get('evidence'), '어댑터 실행 ID/확인 근거가 다릅니다.')
        with self.ledger.transaction():
            prior=self.ledger.db.execute('SELECT receipt FROM cloud_effects WHERE id=?',(key,)).fetchone()[0]
            require(prior is None or prior==canonical(receipt), '실행 영수증 충돌입니다.')
            self.ledger.db.execute('UPDATE cloud_effects SET receipt=? WHERE id=?',(canonical(receipt),key))
        self._current(video_id,revision)
        return receipt

    def _record_action(self, video_id, kind, payload, adapter, operation, *, revision):
        claim=self.ledger.claim(video_id,kind,payload)
        action=claim.get('action_id')
        if not action:
            return claim['receipt']
        row=self.ledger.db.execute('SELECT receipt FROM actions WHERE id=?',(action,)).fetchone()
        if row['receipt']:
            return json.loads(row['receipt'])
        self.ledger.preflight(action)
        receipt=self.effect(adapter,operation,payload,video_id=video_id,revision=revision)
        self.ledger.acknowledge(action,receipt)
        return receipt

    def _received(self, receipt, expected, target):
        require(receipt.get('output')==expected and receipt.get('local_path')==str(target), '회수 출력/경로가 다릅니다.')
        require(target.resolve()==target and target.is_file() and not target.is_symlink()
                and target.stat().st_size==expected['bytes'], '회수 파일 크기/경로 오류')
        # Cache only this exact immutable receipt and file identity. A changed
        # file is rejected instead of repeatedly hashing/rendering the source.
        key='received:'+fingerprint(receipt)
        prior=self.ledger.db.execute('SELECT receipt FROM cloud_effects WHERE id=?',(key,)).fetchone()
        ident=file_identity(target)
        if prior:
            require(json.loads(prior[0])==ident, '회수 파일이 변경됐습니다.')
        else:
            with target.open('rb') as stream:
                require(hashlib.file_digest(stream,'sha256').hexdigest()==expected['sha256'], '회수 파일 SHA 불일치')
            require(file_identity(target)==ident, '회수 검사 중 파일 변경')
            self.ledger.db.execute('INSERT INTO cloud_effects VALUES(?,?,?)',(key,'{}',canonical(ident)))

    def _drive_output(self,output,plan,task,revision,input_sha):
        if output.get('provider_id')!='google_drive':return None
        validate=getattr(self.ports.get('media'),'validate_output',None)
        require(callable(validate), 'PRIVATE_DRIVE_OUTPUT_VALIDATOR_REQUIRED')
        binding=dict(environment_id=plan['environment_id'],task_id=task,revision=revision,
                     input_sha256=input_sha,sha256=output['sha256'],bytes=output['bytes'])
        validate(output,binding)
        return binding

    def _reconcile_older_actions(self,video_id,revision):
        """Adopt only known late receipts; never invoke a superseded operation."""
        mapping={'download':('download','download'),'submit':('cloud','submit'),
                 'followup':('cloud','followup'),'return':('returns','return')}
        pending=list(self.ledger.db.execute("SELECT * FROM actions WHERE video=? AND revision<? AND status='pending'",
                                            (video_id,revision)))
        for action in pending:
            self._current(video_id,revision)
            adapter,kind=mapping[action['kind']]
            payload=json.loads(action['payload'])
            key=fingerprint([video_id,action['revision'],adapter,kind,payload])
            known=self.ledger.db.execute('SELECT receipt FROM cloud_effects WHERE id=?',(key,)).fetchone()
            receipt=json.loads(known[0]) if known and known[0] else self.ports.get(adapter).lookup(key)
            if receipt is None:raise Blocked('PREVIOUS_ACTION_UNCERTAIN_RECONCILE_ONLY')
            require(receipt.get('operation_id')==key, '이전 실행 영수증 ID가 다릅니다.')
            self.ledger.acknowledge(action['id'],receipt)

    def tick(self,request,plan):
        """A bounded tick. Remote running => continue; no blocking poll loop."""
        try:
            require(isinstance(plan,dict),'INVALID_VIDEO_PLAN')
            intake=self.ledger.intake(**request)
            vid,rev=intake['video_id'],intake['revision']
            self._current(vid,rev)
            with self.ledger.transaction():
                prior=self.ledger.db.execute('SELECT plan FROM cloud_plans WHERE video=? AND revision=?',(vid,rev)).fetchone()
                require(prior is None or prior[0]==canonical(plan), '동일 지시의 매체/편집 계획 충돌입니다.')
                self.ledger.db.execute('INSERT OR IGNORE INTO cloud_plans VALUES(?,?,?)',(vid,rev,canonical(plan)))
            self.ports.preflight(skip_download=bool(plan.get('approved_cloud_input')))
            binding=plan.get('template_binding')
            if not self.ports.fixture or binding is not None:
                validate=getattr(self.ports.get('media'),'validate_template',None)
                require(binding and callable(validate),'APPROVED_TEMPLATE_REGISTRY_NOT_INSTALLED')
                verified=validate(binding,plan['project'],request['scope'])
                require(verified.get('verified') is True and verified.get('binding')==binding,'APPROVED_PROJECT_TEMPLATE_REQUIRED')
            self._reconcile_older_actions(vid,rev)
            reference=plan.get('approved_cloud_input')
            if reference:
                from video_template_contract import private_input
                private_input(reference);validate=getattr(self.ports.get('media'),'validate_cloud_input',None)
                require(callable(validate),'AUTHENTICATED_CLOUD_INPUT_READ_UNPROVEN')
                proof=validate(reference,plan['environment_id'],plan['project'])
                require(proof.get('verified') is True and proof.get('input')==reference and proof.get('environment_id')==plan['environment_id']
                        and proof.get('evidence'),'AUTHENTICATED_CLOUD_INPUT_READ_UNPROVEN')
            else:
                device=select_downloader(plan['devices'] if self.ports.fixture else [d for d in plan['devices'] if d.get('platform')=='mac'])
                if not device:raise Blocked('VERIFIED_DOWNLOAD_DEVICE_UNAVAILABLE')
                require(plan['assets'], '정확한 원본 매핑이 필요합니다.')
            assets=[]
            # Stage ordering is durable: a single pending browser/dialog claim
            # blocks other downloads; completed originals are reused by identity.
            for mapping in ([] if reference else plan['assets']):
                require(mapping['device_id']==device, '검증된 다운로드 담당 기기가 다릅니다.')
                assets.append(self._record_action(vid,'download',mapping,'download','download',revision=rev))
            if not reference:
                published=self.effect('media','publish_inputs',dict(scope=request['scope'],assets=assets,
                    project=plan['project'],owner_id=self.ports.get('media').capabilities()['owner_id']),video_id=vid,revision=rev,shared=True)
                reference=published['input']
            self.ledger._library(reference)
            if reference.get('kind')=='private_media':
                require(reference['owner_id']==self.ports.get('media').capabilities()['owner_id'], '입력 매체 소유자가 다릅니다.')
            v=self._current(vid,rev)
            if not v['task']:
                submit=dict(title=v['title'],environment_id=plan['environment_id'],input=reference,
                            worker='영상편집기능/editor/cloud_ffmpeg.py',revision=rev,
                            instruction=request['instruction'],scope=request['scope'],
                            project=plan['project'],template_binding=plan.get('template_binding'))
                remote=self._record_action(vid,'submit',submit,'cloud','submit',revision=rev)
            else:
                # A previously acknowledged submission for this revision is
                # polled; a new instruction is sent to the same task only after
                # its old turn stopped normally.
                existing=self.ledger.db.execute("SELECT 1 FROM actions WHERE video=? AND revision=? AND kind IN ('submit','followup') AND status='confirmed'",(vid,rev)).fetchone()
                if not existing:
                    state=self.ports.get('cloud').invoke(fingerprint([vid,rev,'read']), 'read',dict(task_id=v['task']))
                    require(state.get('task_id')==v['task'], '다른 원격 작업의 상태입니다.')
                    if state.get('turn_state') not in ('completed','stopped'):
                        self.effect('cloud','request_stop',dict(task_id=v['task'],revision=rev,
                            reason='latest_accepted_followup'),video_id=vid,revision=rev)
                        return dict(state='continue',summary='기존 원격 작업 정상 종료 확인 중',question='',task_id=v['task'])
                    payload=dict(task_id=v['task'],previous_turn_stopped=True,input=reference,
                                 revision=rev,instruction=request['instruction'])
                    self._record_action(vid,'followup',payload,'cloud','followup',revision=rev)
            task=self._current(vid,rev)['task']
            snapshot=self.ports.get('cloud').invoke(fingerprint([vid,rev,'poll']),'poll',dict(task_id=task,revision=rev))
            require(snapshot.get('task_id')==task and snapshot.get('revision')==rev, '다른 원격 task/revision 응답입니다.')
            if snapshot.get('state')=='running':
                return dict(state='continue',summary='원격 FFmpeg 편집 중',question='',task_id=task)
            require(snapshot.get('state')=='completed', '원격 작업이 차단됐습니다.')
            proof=snapshot.get('review',{})
            self._current(vid,rev)
            output=snapshot.get('output') or proof['output']
            self.ledger._library(output)
            if output.get('kind')=='private_media':
                require(output['owner_id']==self.ports.get('media').capabilities()['owner_id'], '출력 매체 소유자가 다릅니다.')
            # Actual worker receipt must match input, output, task and revision.
            worker=snapshot['worker_receipt']
            require(worker.get('task_id')==task and worker.get('revision')==rev
                    and worker.get('input_sha256')==reference['sha256'] and worker.get('output_sha256')==output['sha256']
                    and worker.get('engine')=='ffmpeg' and worker.get('automatic_checks')=='passed', '원격 worker 결과 바인딩 오류')
            drive_binding=self._drive_output(output,plan,task,rev,reference['sha256'])
            target=self.root/vid/str(rev)/'review.mp4'
            receive=dict(output=output,destination=str(target),owner_id=self.ports.get('media').capabilities()['owner_id'])
            if drive_binding is not None:receive['binding']=drive_binding
            recovered=self.effect('media','receive_output',receive,video_id=vid,revision=rev)
            self._received(recovered,output,target)
            if proof.get('decision') not in ('review_ready','review_ready_with_limits'):
                return dict(state='continue',summary='원격 MP4 회수 완료 · 필수 제작 검수 대기',question='',
                            blocked='PRODUCTION_REVIEW_REQUIRED',task_id=task,mp4=str(target),
                            verification='fixture' if self.ports.fixture else 'remote_output_received')
            require(proof['output']==output, '검수한 출력과 회수한 출력이 다릅니다.')
            previous=self.ledger.db.execute('SELECT revision,sha FROM cloud_outputs WHERE video=? AND revision<? ORDER BY revision DESC LIMIT 1',(vid,rev)).fetchone()
            require(not previous or previous['sha']!=output['sha256'],'PREVIOUS_SAMPLE_REUSED_AFTER_FEEDBACK')
            self.ledger.db.execute('INSERT OR IGNORE INTO cloud_outputs VALUES(?,?,?)',(vid,rev,output['sha256']))
            state=self._current(vid,rev)['state']
            if state not in ('review_ready','return_pending','returned'):
                self.ledger.review(vid,rev,proof)
            if state=='returned':
                return dict(state='done',summary='원래 요청에 검토본 전달 확인',question='',task_id=task,mp4=str(target),duplicate=True)
            payload=dict(event_id=request['event_id'],destination=request['destination'],output=proof['output'],
                         local_path=str(target),limitations=proof.get('limitations',[]))
            # Permission changes must also block a cached/recovered output.
            self._drive_output(output,plan,task,rev,reference['sha256'])
            sent=self._record_action(vid,'return',payload,'returns','return',revision=rev)
            return dict(state='done',summary='원래 요청에 검토본 전달 확인',question='',task_id=task,
                        mp4=str(target),return_receipt=sent,verification='fixture' if self.ports.fixture else 'live')
        except (Blocked,ValueError,KeyError,OSError) as exc:
            code=exc.code if isinstance(exc,Blocked) else type(exc).__name__+': '+str(exc)
            return dict(state='continue',summary='영상 원격 인계 차단: '+code,question='',blocked=code,
                        verification='fixture' if self.ports.fixture else 'live_unverified')


class ExistingReturnAdapter:
    """Reuses existing Slack uploader or the host's Pixel result callback.

    No render fallback. Callback must preserve existing guide/attachment checks.
    Only an explicitly configured live host can instantiate this adapter.
    """
    def __init__(self, *, slack_upload, pixel_return, lookup, evidence):
        self.slack_upload,self.pixel_return,self._lookup,self.evidence=slack_upload,pixel_return,lookup,evidence

    def capabilities(self):
        return dict(verification='live',evidence=self.evidence)

    def lookup(self,operation_id):
        return self._lookup(operation_id)

    def invoke(self,operation_id,kind,payload):
        require(kind=='return', '반환 이외의 작업을 허용하지 않습니다.')
        dest=payload['destination']
        if dest['type']=='slack':
            result=self.slack_upload(payload['local_path'],dest['channel'],dest['parent'],
                '편집 검토본입니다.'+(' 직접 청취 미실행: '+', '.join(payload['limitations']) if payload['limitations'] else ''),
                expected_sha256=payload['output']['sha256'])
            require(result.get('status') in ('uploaded','duplicate'), '기존 Slack 업로더 결과 미확인')
        else:
            result=self.pixel_return(dest['receipt'],dest['parent'],payload['local_path'],operation_id)
            require(result.get('confirmed') is True, '기존 픽셀 결과 첨부 미확인')
        return dict(operation_id=operation_id,confirmed=True,evidence=canonical(result),
                    destination=dest,sha256=payload['output']['sha256'])


def load_ports(path):
    """No implicit credentials or default storage. Missing config stays blocked."""
    if path is None:
        return Ports()
    config=json.loads(Path(path).read_text())
    require(config.get('existing_private_adapters_verified') is True, '기존 매체 연결 검증 근거가 필요합니다.')
    require(set(config['adapters'])=={'download','media','cloud','returns'}, '네 단계 어댑터가 모두 필요합니다.')
    return Ports(**{k:CommandAdapter(v['argv'],v['capabilities']) for k,v in config['adapters'].items()})


def advance_host(store, slack, route, bridge, *, ports=None):
    """Opt-in existing host entry. Preserve all already assigned runners.

    No new execution is admitted until rollout evidence and existing adapters
    have been configured. Does not change Notion/business completion state.
    """
    cfg=route.get('video_execution',{})
    proof=cfg.get('rollout_evidence',{})
    if not all(proof.get(k) for k in ('actual_source_subtitle_roundtrip','reviewed','evidence_path')) and not isolated_scope(route):
        return dict(state='blocked',reason='REAL_MEDIA_ROUNDTRIP_REQUIRED',headless_started=0)
    # These receipts are a required operator boundary, not OS/tool attestation.
    try:
        ports=ports or load_ports(cfg.get('adapter_config'))
        ports.preflight(skip_download=True)
    except (Blocked,ValueError,OSError,KeyError) as exc:
        return dict(state='blocked',reason=exc.code if isinstance(exc,Blocked) else 'ADAPTER_CONFIGURATION_INVALID',headless_started=0)
    if not ports.fixture:
        cutover=cfg.get('admission_not_before');roots=cfg.get('approved_new_roots',[])
        if not cutover or not roots or not cfg.get('existing_video_consumer_exclusion'):
            return dict(state='blocked',reason='NEW_OWNER_VIDEO_SCOPE_AND_CUTOVER_REQUIRED',headless_started=0)
        try:
            auth=slack.verify_connection()
            require(auth.get('channel_id')==route['slack']['channel_id'] and auth.get('approver_id')==route['slack']['approver_id'],
                    'AUTHENTICATED_VIDEO_OWNER_CHANNEL_REQUIRED')
            require(not isolated_scope(route) or auth.get('team_id')==route['slack']['team_id'],'ACTUAL_TRIAL_WORKSPACE_REQUIRED')
        except (ValueError,RuntimeError,KeyError):return dict(state='blocked',reason='FRESH_VIDEO_AUTH_UNVERIFIED',headless_started=0)
    rows=bridge.eligible_queue(store,route)
    if not ports.fixture:
        rows=[row for row in rows if row['parent'] in roots and Decimal(row['ts'])>Decimal(str(cutover))]
    if not rows:return dict(state='idle',headless_started=0)
    limit=cfg.get('review_limit',8)
    if type(limit) is not int or not 1<=limit<=32:
        return dict(state='blocked',reason='INVALID_REVIEW_LIMIT',headless_started=0)
    # A bounded window of distinct parents, in existing FIFO order. A durable
    # cursor rotates the window so a blocked prefix cannot hide later orders.
    first={}
    for raw in rows:first.setdefault(raw['parent'],raw)
    parents=list(first)
    cursor=store.get_meta('video_cloud_host_cursor')
    if cursor in first:start=(parents.index(cursor)+1)%len(parents)
    else:
        try:start=next((i for i,p in enumerate(parents) if Decimal(p)>Decimal(cursor)),0) if cursor else 0
        except InvalidOperation:start=0
    ordered=parents[start:]+parents[:start]
    updates=[]
    for parent in ordered[:limit]:
        row=first[parent]
        # Record before external I/O, including a blocked or interrupted visit.
        with store.db:store.set_meta('video_cloud_host_cursor',parent)
        try:result=_advance_parent(store,slack,route,bridge,row,ports)
        except (ValueError,KeyError,TypeError,OSError):
            result=dict(state='blocked',reason='PARENT_CONFIGURATION_INVALID',headless_started=0)
        updates.append(dict(parent=parent,instruction=result.get('instruction_ts',row['ts']),**result))
    chosen=next((u for u in updates if u['state']=='reported'),None)
    chosen=chosen or next((u for u in updates if u['state']=='waiting_for_cloud'),updates[0])
    return {**chosen,'updates':updates,'checked_parents':len(updates),
            'unvisited_parents':max(0,len(parents)-len(updates)),'headless_started':0}


def order_binding(store, cfg, row):
    """Freeze a trusted configured order; never resolve paths/task IDs from prose."""
    key='video_cloud_order:'+row['parent']
    prior=store.get_meta(key)
    if prior:return json.loads(prior)
    origin=store.get_meta('ide_origin:'+row['ts']) or 'slack'
    if origin=='pixel_owner':
        # The authenticated Pixel caller supplies only a request receipt. A
        # trusted operator maps that FIRST receipt to an already known order.
        # Replies inherit the frozen parent binding, not their own text/receipt.
        direct=cfg.get('orders',{}).get(row['parent'])
        require(direct or store.get_meta('ide_origin:'+row['parent'])=='pixel_owner', '픽셀 원 접수 확인이 필요합니다.')
        receipt=store.get_meta('pixel_receipt:'+row['parent'])
        name=cfg.get('pixel_orders',{}).get(receipt)
        template=direct or (cfg.get('orders',{}).get(name) if name else None)
        if not template:return None
        binding=copy.deepcopy(template)
        old=binding['scope']['order_id']
        binding['scope']['order_id']=row['parent']
        for asset in binding['plan']['assets']:
            require(asset['order_id']==old, '기존 주문 원본 범위가 다릅니다.')
            asset['order_id']=row['parent']
    else:
        require(origin=='slack', '지원하지 않는 접수 경로입니다.')
        binding=copy.deepcopy(cfg.get('orders',{}).get(row['parent']))
        if not binding:return None
    require(binding['scope']['order_id']==row['parent'], '기존 주문 부모가 다릅니다.')
    # Persistent host metadata is an operator boundary, not user message data.
    with store.db:store.set_meta(key,canonical(binding))
    return binding


def later_instructions(store, row):
    # Pixel IDs have nanoseconds. REAL/float loses that ordering at current
    # Unix timestamps and can otherwise let an already accepted reply be missed.
    return sorted((dict(r) for r in store.db.execute(
        "SELECT * FROM messages WHERE parent=? AND state IN ('queued','control')",(row['parent'],))
        if Decimal(r['ts'])>Decimal(row['ts'])),key=lambda r:Decimal(r['ts']))


def merge_cloud_replies(store, route, row):
    """Supersede queued instructions only; Pipeline stops the SAME remote task.

    Queue supersession is not a remote termination receipt or completed work.
    Never take over a local runner or an uncertain separately assigned reply.
    """
    if route.get('followup_policy')!='interrupt_and_merge':return row
    owner=route['slack'].get('approver_id')
    replies=[r for r in later_instructions(store,row) if r['state']=='queued']
    def verified(item):
        origin=store.get_meta('ide_origin:'+item['ts'])
        return (store.get_meta('instruction_sender:'+item['ts']) and
                (not origin or (origin=='pixel_owner' and store.get_meta('pixel_receipt:'+item['ts']))))
    targets=[r for r in replies if r['acked'] and owner
             and store.get_meta('instruction_sender:'+r['ts'])==owner and verified(r)]
    if not targets:return row
    selected=[r for r in replies if Decimal(r['ts'])<=Decimal(targets[-1]['ts'])]
    if any(not r['acked'] or not verified(r) or store.get_meta('ide_job:'+r['ts']) for r in selected):return row
    if store.db.execute("SELECT 1 FROM messages WHERE parent=? AND state IN "
            "('ide_dispatching','ide_running','ide_result_missing','ide_stalled','control')",(row['parent'],)).fetchone():return row
    assigned=json.loads(store.get_meta('ide_job:'+row['ts']) or '{}')
    if assigned and assigned.get('runner')!='video_cloud':return row
    target=selected[-1]
    chain=json.loads(store.get_meta('video_cloud_chain:'+row['ts']) or '[]')
    known={r['ts'] for r in chain}
    for item in [row]+selected:
        if item['ts'] not in known:
            chain.append(dict(ts=item['ts'],text=item['text'],sender=store.get_meta('instruction_sender:'+item['ts']),
                              origin=store.get_meta('ide_origin:'+item['ts']) or 'slack'))
    with store.db:
        store.set_meta('video_cloud_chain:'+target['ts'],canonical(chain))
        for item in [row]+selected[:-1]:
            store.set_meta('superseded_by:'+item['ts'],target['ts'])
            store.db.execute("UPDATE messages SET state='superseded',error=? WHERE ts=? AND state='queued'",
                             ('영상 Cloud 최신 접수로 통합 · 원격 종료/완료 판정 아님',item['ts']))
    return target


def _advance_parent(store,slack,route,bridge,raw,ports):
    """One parent per visit; preserve its original serial/ownership guards."""
    cfg=route['video_execution']
    row=dict(raw)
    if store.get_meta('ide_origin:'+row['ts'])=='pixel_owner':
        return dict(state='blocked',reason='VIDEO_RELEASE_SLACK_ONLY',headless_started=0)
    binding=order_binding(store,cfg,row)
    if not binding:
        newer=any(r['acked'] for r in later_instructions(store,row))
        return dict(state='blocked',reason='LATEST_ACCEPTED_FOLLOWUP_MUST_BE_MERGED' if newer else 'EXPLICIT_ORDER_BINDING_REQUIRED',headless_started=0)
    row=merge_cloud_replies(store,route,row)
    newer=any(r['acked'] for r in later_instructions(store,row))
    if newer:
        # A newer unmerged/assigned/non-owner instruction blocks stale output.
        return dict(state='blocked',reason='LATEST_ACCEPTED_FOLLOWUP_MUST_BE_MERGED',headless_started=0)
    assigned=json.loads(store.get_meta('ide_job:'+row['ts']) or '{}')
    if assigned and assigned.get('runner')!='video_cloud':
        return dict(state='blocked',reason='EXISTING_RUNNER_PRESERVED',headless_started=0)
    others=store.db.execute("SELECT 1 FROM messages WHERE parent=? AND ts<>? AND state IN ('ide_dispatching','ide_running','ide_result_missing','ide_stalled')",
                            (row['parent'],row['ts'])).fetchone()
    if others:return dict(state='blocked',reason='SAME_PARENT_OWNER_PRESERVED',headless_started=0)
    # Resolve actual identity from the same existing ingress metadata, never
    # invent a Slack sender or treat a synthetic Pixel parent as a Slack thread.
    row['origin']=store.get_meta('ide_origin:'+row['ts']) or 'slack'
    row['sender_id']=store.get_meta('instruction_sender:'+row['ts']) or ''
    row['accepted_evidence']='existing Store ack:'+row['ts'] if row.get('acked') else ''
    try:
        request=accepted_request(route,row,scope=binding['scope'],client=binding['client'],subject=binding['subject'],
                  pixel_receipt=store.get_meta('pixel_receipt:'+row['ts']),legacy_state=binding.get('legacy_state'))
        chain=store.get_meta('video_cloud_chain:'+row['ts'])
        if chain:request['instruction']=('시간순 원문과 발신자를 보존한 최신 통합 지시입니다. 최신 지시가 취소·축소한 범위를 다시 수행하지 마세요. '
                    '영향 없는 원본·검증 체크포인트를 재사용하세요. 원격 turn의 종료 확인은 실행기가 별도로 처리합니다.\n'+chain)
    except (ValueError,KeyError):
        return dict(state='blocked',reason='ACCEPTED_IDENTITY_OR_SCOPE_REQUIRED',headless_started=0)
    ledger=Ledger(store.directory/'video-cloud.sqlite3')
    def guard():
        # Recheck accepted ingress before/after external effects, not only at
        # admission. Newly received replies cannot wait behind an old transfer.
        current=store.message(row['ts'])
        if current['state']!='queued' or not current['acked']:
            raise Blocked('LATEST_INSTRUCTION_CHANGED')
        if any(r['acked'] for r in later_instructions(store,row)):
            raise Blocked('LATEST_ACCEPTED_FOLLOWUP_MUST_BE_MERGED')
    try:
        result=Pipeline(ledger,ports,store.directory/'video-cloud-files',current_guard=guard).tick(request,binding['plan'])
    finally:
        ledger.close()
    # An exact stop may have been accepted while an adapter call was in flight.
    # Never turn the cancelled/superseded row back into a queued continuation.
    if store.message(row['ts'])['state']!='queued':
        return dict(state='blocked',reason='QUEUE_INSTRUCTION_CHANGED',instruction_ts=row['ts'],headless_started=0)
    manifest=dict(runner='video_cloud',task_id=result.get('task_id'),source='existing_authenticated_ingress')
    with store.db:store.set_meta('ide_job:'+row['ts'],canonical(manifest))
    key='video-cloud:'+row['ts']+':'+fingerprint(result)
    bridge.send_public(slack,row,'final_answer' if result['state']=='done' else 'commentary',result['summary'],key)
    # Queue reporting is separate from customer/business DB completion.
    store.change(row['ts'],state='reported' if result['state']=='done' else 'queued',result=canonical(result))
    return dict(state='reported' if result['state']=='done' else 'waiting_for_cloud',result=result,instruction_ts=row['ts'],headless_started=0)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--database',required=True,type=Path)
    p.add_argument('--work-root',required=True,type=Path)
    p.add_argument('--adapter-config',type=Path)
    a=p.parse_args()
    packet=json.load(sys.stdin)
    ports=load_ports(a.adapter_config)
    ledger=Ledger(a.database)
    try:
        print(json.dumps(Pipeline(ledger,ports,a.work_root).tick(packet['request'],packet['plan']),ensure_ascii=False))
    finally:
        ledger.close()


if __name__=='__main__':
    main()
