"""Executable media boundaries for installed, explicitly authorized host adapters.

No provider discovery, credentials, new listener, local renderer, or default live
transfer. Source paths are resolved ONLY by the assigned device's local issuer. A remote
host receives object references via an existing authenticated transport, never a
path that it should stat. Missing adapters block before network/file transfer.
"""
from contextlib import contextmanager,closing
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import shutil
import time

import channel_ownership
from device_dispatch import raw,checkout_revision
from video_cloud import file_identity,fingerprint,require
from video_download_contract import private_input,SCOPE,POLICY
from video_drive_output import PrivateDriveOutputs


def digest_file(path):
    before=file_identity(path)
    with path.open('rb') as stream:sha=hashlib.file_digest(stream,'sha256').hexdigest()
    require(file_identity(path)==before,'LOCAL_BYTES_CHANGED_DURING_HASH')
    return sha,before


class Journal:
    def __init__(self,database):
        database=Path(database).absolute();owner=type(self).__name__
        require(database.resolve()==database and database.parent.is_dir(),'ISOLATED_ADAPTER_DATABASE_PATH_REQUIRED')
        if database.exists():
            with closing(sqlite3.connect(database.as_uri()+'?mode=ro',uri=True)) as existing:
                try:record=existing.execute('SELECT owner FROM official_adapter_ownership').fetchall()
                except sqlite3.Error:raise ValueError('UNRELATED_DATABASE_MUST_NOT_BE_OPENED_FOR_WRITING') from None
                require(record==[(owner,)],'DIFFERENT_ADAPTER_DATABASE_OWNER')
        self.db=sqlite3.connect(database,timeout=10,isolation_level=None)
        self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS official_adapter_ownership(owner TEXT PRIMARY KEY)')
        self.db.execute('INSERT OR IGNORE INTO official_adapter_ownership VALUES(?)',(owner,))
    @contextmanager
    def transaction(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:yield;self.db.commit()
        except BaseException:self.db.rollback();raise
    def close(self):self.db.close()


class LocalCompletionIssuer(Journal):
    """Called on the assigned Mac/PC inside its approved download executor.

    The WorkerJournal must already own this exact operation/job. Public claims
    are returned by read() only after an authenticated host invokes that method;
    possession of this JSON alone is NOT a remote-device attestation/signature.
    """
    def __init__(self,database,*,worker_database,download_root,source_revision,source_root,device=None):
        self.device=device or channel_ownership.local_device()
        require(self.device in ('mac','pc') and channel_ownership.local_device()==self.device,'LOCAL_ISSUER_DEVICE_MISMATCH')
        self.source=source_revision;self.source_root=Path(source_root)
        self.root=Path(download_root).absolute();self.worker=Path(worker_database).absolute()
        require(self.root.resolve()==self.root and self.worker.resolve()==self.worker and self.worker.is_file(),'EXISTING_PC_WORKER_AND_DOWNLOAD_ROOT_REQUIRED')
        super().__init__(database)
        self.db.execute('CREATE TABLE IF NOT EXISTS pc_completed(operation TEXT PRIMARY KEY,job TEXT,public TEXT,path TEXT,identity TEXT)')
    def _owned(self,operation,job):
        require(isinstance(operation,str) and re.fullmatch('[a-f0-9]{32}',operation)
            and checkout_revision(self.source_root)==self.source==job.get('source_revision')
            and job.get('assigned_device')==self.device and job.get('dispatch_operation')==operation
            and job.get('result_policy')==POLICY and job.get('stage')=='download'
            and job.get('download_source_mime')=='video/mp4'
            and re.fullmatch('[a-f0-9]{64}',job.get('download_source_sha256',''))
            and type(job.get('download_source_bytes')) is int and job['download_source_bytes']>0,
            'PINNED_PC_DOWNLOAD_WORK_RIGHT_AND_ORIGINAL_METADATA_REQUIRED')
        with closing(sqlite3.connect(self.worker.as_uri()+'?mode=ro',uri=True)) as db:
            row=db.execute('SELECT job,state FROM operations WHERE id=?',(operation,)).fetchone()
        require(row and row[0]==raw(job) and row[1] in ('starting','finished'),'EXACT_DURABLE_PC_WORKER_RIGHT_REQUIRED')
    def issue(self,operation,job,path):
        self._owned(operation,job)
        source=Path(path).absolute()
        require(source.resolve()==source and source.is_relative_to(self.root) and source.is_file()
                and not source.is_symlink() and source.stat().st_size>0,'COMPLETED_PC_LOCAL_FILE_REQUIRED')
        previous=self.db.execute('SELECT job,path FROM pc_completed WHERE operation=?',(operation,)).fetchone()
        if previous:
            require(previous['job']==raw(job) and previous['path']==str(source),'IMMUTABLE_PC_COMPLETION_CONFLICT')
            return self.local(operation)[0]
        sha,identity=digest_file(source);mapping=job['download_source']
        require(sha==job['download_source_sha256'] and identity[2]==job['download_source_bytes'],'ORIGINAL_PROVIDER_BYTES_OR_SHA_MISMATCH')
        public=dict(schema='pc_completed_download/v1' if self.device=='pc' else 'local_completed_download/v1',work_id=job['id'],dispatch_operation=operation,
            device=self.device,source_revision=self.source,file_id=mapping['file_id'],parent_id=mapping['parent_id'],
            scope={k:mapping[k] for k in SCOPE},bytes=identity[2],sha256=sha,download_only=True,completed=True)
        with self.transaction():
            prior=self.db.execute('SELECT * FROM pc_completed WHERE operation=?',(operation,)).fetchone()
            require(not prior or (prior['job'],prior['public'],prior['path'],prior['identity'])==
                    (raw(job),raw(public),str(source),raw(identity)),'IMMUTABLE_PC_COMPLETION_CONFLICT')
            self.db.execute('INSERT OR IGNORE INTO pc_completed VALUES(?,?,?,?,?)',(operation,raw(job),raw(public),str(source),raw(identity)))
        return public
    def local(self,operation):
        require(channel_ownership.local_device()==self.device,'LOCAL_BYTES_DEVICE_MISMATCH')
        row=self.db.execute('SELECT * FROM pc_completed WHERE operation=?',(operation,)).fetchone()
        require(row,'PC_COMPLETION_NOT_FOUND');job=json.loads(row['job']);self._owned(operation,job)
        path=Path(row['path']);require(path.resolve()==path and path.is_relative_to(self.root),'PC_LOCAL_PATH_CHANGED')
        identity=file_identity(path);public=json.loads(row['public'])
        require(raw(identity)==row['identity'],'PC_COMPLETED_BYTES_CHANGED')
        return public,path
    def read(self,operation):return self.local(operation)[0]


class PCCompletionIssuer(LocalCompletionIssuer):
    """Compatibility entry for already approved PC journals, never a Mac alias."""
    def __init__(self,*args,**kwargs):
        require(channel_ownership.local_device()=='pc','PC_LOCAL_ISSUER_ONLY')
        super().__init__(*args,device='pc',**kwargs)


class OwnerPrivateInputTransfer(Journal):
    """Assigned-device-local one-create transfer through the existing provider.

    upload/download/find_exact/identity/metadata are the same registered provider
    interface used by PrivateDriveOutputs, so no second OAuth/service is invented.
    A confirmed receipt requires an independent object download and exact SHA.
    """
    def __init__(self,database,*,issuer,provider,target,verification_root,fixture=False,clock=time.time):
        self.issuer,self.provider,self.target=issuer,provider,dict(target);self.fixture=fixture;self.clock=clock
        require(set(target)=={'provider_id','connection_id','owner_id','root_id','authorization_evidence'}
            and target['provider_id']=='google_drive' and target['root_id']!='root' and target['authorization_evidence'],
            'EXACT_APPROVED_PRIVATE_INPUT_TARGET_REQUIRED')
        require(all(isinstance(target[k],str) and re.fullmatch('[A-Za-z0-9_-]{1,180}',target[k])
                    for k in ('connection_id','owner_id','root_id')),'INVALID_PRIVATE_TARGET_ID')
        require(provider is not None and all(callable(getattr(provider,k,None)) for k in
                    ('identity','metadata','upload','download','find_exact')),'EXISTING_AUTHORIZED_DRIVE_PROVIDER_REQUIRED')
        self.root=Path(verification_root).absolute();require(self.root.resolve()==self.root,'PRIVATE_INPUT_WORKSPACE_REQUIRED')
        self.root.mkdir(parents=True,exist_ok=True)
        super().__init__(database)
        self.db.execute('CREATE TABLE IF NOT EXISTS private_inputs(operation TEXT PRIMARY KEY,request TEXT,file_id TEXT,read_started INTEGER,receipt TEXT,read_identity TEXT)')
    def _private(self,meta,*,folder=False):
        # Reuse the tested owner-only ACL guard from PR3 without changing it.
        return PrivateDriveOutputs._private(self,meta,folder=folder)
    def _context(self):
        identity=self.provider.identity()
        require(identity.get('authenticated') is True and identity.get('verification')==('fixture' if self.fixture else 'live')
            and identity.get('evidence') and 0<=self.clock()-identity.get('observed_at',0)<=60
            and all(identity.get(k)==self.target[k] for k in ('provider_id','connection_id','owner_id','root_id')),
            'FRESH_EXISTING_PRIVATE_INPUT_AUTH_REQUIRED')
        self._private(self.provider.metadata(self.target['root_id']),folder=True)
    def transfer(self,operation):
        self._context();completion,source=self.issuer.local(operation)
        request=dict(completion=completion,target=self.target)
        with self.transaction():
            old=self.db.execute('SELECT * FROM private_inputs WHERE operation=?',(operation,)).fetchone()
            require(not old or old['request']==raw(request),'PRIVATE_INPUT_OPERATION_CONFLICT')
            if not old:self.db.execute('INSERT INTO private_inputs VALUES(?,?,NULL,0,NULL,NULL)',(operation,raw(request)))
        if not old:
            # Freeze the owned file descriptor before the provider opens a path.
            # No repeated source hash: inode/size/mtime/ctime must still match the
            # issued SHA. The uploaded object is independently downloaded/hashed.
            self.issuer.local(operation)
            frozen=self.root/('upload-'+operation+'.mp4')
            expected=file_identity(source)
            with os.fdopen(os.open(source,os.O_RDONLY|os.O_NOFOLLOW),'rb') as stream, frozen.open('xb') as output:
                stat=os.fstat(stream.fileno())
                require([stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns]==expected,'SOURCE_CHANGED_BEFORE_FREEZE')
                shutil.copyfileobj(stream,output,1024*1024)
                output.flush();os.fsync(output.fileno())
                stat=os.fstat(stream.fileno())
                require([stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns]==expected,'SOURCE_CHANGED_DURING_FREEZE')
            self.issuer.local(operation)
            created=self.provider.upload(frozen,'codex-input-'+operation+'.mp4',self.target['root_id'])
            require(isinstance(created,dict) and created.get('id'),'PRIVATE_UPLOAD_UNCERTAIN_NO_RECREATE')
            self.db.execute('UPDATE private_inputs SET file_id=? WHERE operation=?',(created['id'],operation))
        return self.lookup(operation)
    def _metadata(self,file_id,completion):
        meta=self._private(self.provider.metadata(file_id))
        require(meta.get('id')==file_id and meta.get('parents')==[self.target['root_id']]
            and meta.get('name')=='codex-input-'+completion['dispatch_operation']+'.mp4'
            and meta.get('mimeType')=='video/mp4' and meta['capabilities'].get('canDownload') is True
            and str(meta.get('size'))==str(completion['bytes']) and meta.get('sha256Checksum')==completion['sha256']
            and str(meta.get('version','')).isdigit() and int(meta['version'])>0,'PRIVATE_INPUT_METADATA_SHA_SCOPE_MISMATCH')
        return meta
    def lookup(self,operation):
        self._context();row=self.db.execute('SELECT * FROM private_inputs WHERE operation=?',(operation,)).fetchone()
        if not row:return None
        request=json.loads(row['request']);require(request['target']==self.target,'PRIVATE_INPUT_TARGET_CHANGED')
        completion,path=self.issuer.local(operation);require(completion==request['completion'],'PC_COMPLETION_CHANGED')
        file_id=row['file_id']
        if not file_id:
            found=self.provider.find_exact('codex-input-'+operation+'.mp4',self.target['root_id'])
            require(found.get('complete') is True and len(found.get('files',[]))==1,'PRIVATE_UPLOAD_UNCERTAIN_OR_AMBIGUOUS_NO_RECREATE')
            file_id=found['files'][0]['id'];self.db.execute('UPDATE private_inputs SET file_id=? WHERE operation=?',(file_id,operation))
        meta=self._metadata(file_id,completion);target=self.root/(operation+'.mp4')
        if not row['read_started']:
            require(not target.exists(),'UNOWNED_PRIVATE_INPUT_VERIFICATION_FILE')
            with self.transaction():
                changed=self.db.execute('UPDATE private_inputs SET read_started=1 WHERE operation=? AND read_started=0',(operation,)).rowcount
            if changed:self.provider.download(file_id,target)
        require(target.is_file(),'PRIVATE_INPUT_READ_UNKNOWN_NO_REDOWNLOAD')
        require(target.resolve()==target and not target.is_symlink(),'PRIVATE_INPUT_VERIFICATION_PATH_CHANGED')
        if row['read_identity']:
            identity=file_identity(target);require(raw(identity)==row['read_identity'],'PRIVATE_INPUT_VERIFIED_BYTES_CHANGED')
            sha=completion['sha256']
        else:
            sha,identity=digest_file(target)
        require(sha==completion['sha256'] and identity[2]==completion['bytes'],'PRIVATE_INPUT_INDEPENDENT_BYTES_MISMATCH')
        self.issuer.local(operation);after=self._metadata(file_id,completion)
        require(after==meta,'PRIVATE_INPUT_METADATA_CHANGED_DURING_TRANSFER')
        ref=private_input(dict(kind='private_media',access='owner_private',provider_id='google_drive',owner_id=self.target['owner_id'],
            object_id=file_id,version=int(meta['version']),bytes=completion['bytes'],sha256=sha,name=meta['name']))
        receipt=dict(operation_id=fingerprint(['private_input',operation]),confirmed=True,input=ref,completion=completion,
            verification='fixture' if self.fixture else 'live',evidence='authenticated PC journal and Drive owner-only metadata plus independent SHA')
        require(not row['receipt'] or row['receipt']==raw(receipt),'PRIVATE_INPUT_IMMUTABLE_RECEIPT_CONFLICT')
        self.db.execute('UPDATE private_inputs SET receipt=?,read_identity=? WHERE operation=?',(raw(receipt),raw(identity),operation))
        return receipt


def internal_download_result(job,transfer_receipt):
    """Return the existing typed internal contract; never issue a final Slack reply."""
    from video_download_contract import result,SCHEMA
    completion=transfer_receipt['completion']
    require(transfer_receipt.get('confirmed') is True and completion.get('work_id')==job['id']
            and completion.get('dispatch_operation')==job['dispatch_operation']
            and completion.get('source_revision')==job['source_revision'] and completion.get('device')==job['assigned_device']
            and completion.get('completed') is True and completion.get('download_only') is True
            and completion.get('sha256')==transfer_receipt['input']['sha256']
            and completion.get('bytes')==transfer_receipt['input']['bytes'],'BOUND_COMPLETED_TRANSFER_REQUIRED')
    receipt=dict(schema=SCHEMA,work_id=job['id'],dispatch_operation=job['dispatch_operation'],source_revision=job['source_revision'],
        device=job['assigned_device'],file_id=completion['file_id'],parent_id=completion['parent_id'],scope=completion['scope'],
        input=transfer_receipt['input'],completed=True,evidence=transfer_receipt['evidence'])
    return result(dict(state='done',summary='원본 비공개 전송 확인',verification=transfer_receipt['verification'],question='',download_receipt=receipt),job)


class CentralPrivateInputVerifier:
    """Mac-side metadata verification of an already authenticated central result.

    This has no PC issuer, filesystem read, or local-path fallback. Authenticity
    comes from the existing Ledger.complete identity/token checks, not JSON from
    a Slack message or a manually copied receipt.
    """
    _context=OwnerPrivateInputTransfer._context
    _private=OwnerPrivateInputTransfer._private
    _metadata=OwnerPrivateInputTransfer._metadata
    def __init__(self,ledger,*,provider,target,fixture=False,clock=time.time):
        self.ledger,self.provider,self.target,self.fixture,self.clock=ledger,provider,dict(target),fixture,clock
        require(provider is not None and target.get('authorization_evidence') and target.get('root_id') not in (None,'root'),
                'APPROVED_CENTRAL_PRIVATE_METADATA_PROVIDER_REQUIRED')
    def verify_private_input(self,mapping,outer):
        from video_download_contract import mapping as validate_mapping,receipt as validate_receipt
        validate_mapping(mapping);inner=outer.get('device_receipt');require(isinstance(inner,dict),'INTERNAL_DEVICE_RECEIPT_REQUIRED')
        status=self.ledger.status(inner['work_id']);job=json.loads(status['payload'])
        require(status['state']=='finished' and status['device'] in ('mac','pc') and status['operation']==inner['dispatch_operation']
            and json.loads(status['result']).get('download_receipt')==inner,'AUTHENTICATED_CENTRAL_COMPLETION_REQUIRED')
        validate_receipt(inner,{**job,'assigned_device':status['device'],'dispatch_operation':status['operation']})
        require(all(mapping[k]==inner['scope'][k] for k in SCOPE) and mapping['device_id']==status['device']
            and mapping['file_id']==inner['file_id'] and mapping['parent_id']==inner['parent_id']
            and outer.get('input')==inner['input'],'ORIGINAL_SOURCE_MAPPING_REQUIRED')
        self._context();ref=inner['input']
        require(ref['provider_id']==self.target['provider_id'] and ref['owner_id']==self.target['owner_id'],'PRIVATE_INPUT_APPROVED_OWNER_REQUIRED')
        meta=self._metadata(ref['object_id'],{**inner,**{k:ref[k] for k in ('bytes','sha256')}})
        require(int(meta['version'])==ref['version'] and meta['name']==ref['name'],'PRIVATE_INPUT_REFERENCE_VERSION_CHANGED')
        return dict(verified=True,input=ref,scope=inner['scope'],file_id=inner['file_id'],evidence='authenticated central completion and current private object metadata')


class ReviewedTaskOutput:
    """Recheck existing Cloud Ledger review plus PR3 private output validation.

    The producer's text/JSON alone cannot authorize a return; the authenticated
    Cloud verifier inside PrivateDriveOutputs must also attest the binding.
    """
    def __init__(self,ledger,outputs,*,video_id,revision,task_id,input_sha256,excluded):
        self.ledger,self.outputs=ledger,outputs
        self.video_id,self.revision,self.task,self.input_sha=video_id,revision,task_id,input_sha256
        self.excluded=excluded
    def __call__(self,output):
        video=self.ledger.video(self.video_id)
        require(video['revision']==self.revision and video['task']==self.task
            and video['state'] in ('review_ready','return_pending','returned'),'LATEST_REVIEWED_TASK_REQUIRED')
        review=json.loads(video['detail']);binding=output.get('binding',{})
        require(review.get('output')==output and review.get('task_id')==self.task
            and review.get('engine')=='ffmpeg' and review.get('remote_runtime_verified') is True
            and review.get('local_render_count')==0 and review.get('hyperframes_count')==0
            and review.get('subtitles_language')=='ko' and review.get('subtitles_evidence')
            and review.get('original_audio_verified') is True
            and binding.get('task_id')==self.task and binding.get('revision')==self.revision
            and binding.get('input_sha256')==self.input_sha,'EXACT_CLOUD_KOREAN_SUBTITLE_AUDIO_OUTPUT_REQUIRED')
        require(self.excluded.get('verified') is True and self.task not in self.excluded.get('task_ids',[])
            and output.get('object_id') not in self.excluded.get('object_ids',[])
            and output.get('sha256') not in self.excluded.get('sha256',[]),'PRIOR_SAMPLE_EXCLUSION_REQUIRED')
        self.outputs.validate_output(output,binding)
        return dict(verified=True,evidence='current Cloud Ledger review and authenticated private output verifier',output=output)


def existing_slack_uploader():
    path=Path(__file__).resolve().parent.parent/'영상편집기능/editor/slack_upload.py'
    spec=importlib.util.spec_from_file_location('existing_slack_upload_for_trial',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


class ExactThreadFileReturn(Journal):
    """Reuse existing Slack uploader and its persisted unknown-write protection.

    Exact thread, owner-approved new output and return release are trusted host
    settings. No channel fallback, control message, normal-text link, or rendering.
    """
    def __init__(self,database,*,target,deliveries,verify_output,client=None,uploader=None):
        self.target=dict(target);self.deliveries=Path(deliveries);self.verify_output=verify_output
        self.uploader=uploader or existing_slack_uploader();self.client=client
        self.uploader.destination(target['channel_id'],target['parent'])
        require(callable(verify_output),'CURRENT_BOUND_PRIVATE_OUTPUT_VERIFIER_REQUIRED')
        super().__init__(database)
        self.db.execute('CREATE TABLE IF NOT EXISTS exact_returns(scope TEXT PRIMARY KEY,request TEXT,receipt TEXT)')
    def send(self,path,output):
        require(self.target.get('released') is True and self.target.get('authorization_evidence'),'EXACT_SLACK_FILE_SHARE_RELEASE_REQUIRED')
        verified=self.verify_output(output)
        require(verified.get('verified') is True and verified.get('evidence') and verified.get('output')==output,
                'CURRENT_TASK_PRIVATE_OUTPUT_PROOF_REQUIRED')
        local=Path(path).absolute()
        require(local.resolve()==local and not local.is_symlink(),'EXACT_RETURN_LOCAL_PATH_REQUIRED')
        scope=fingerprint([self.target['team_id'],self.target['channel_id'],self.target['parent'],self.target['instruction_id']])
        cached=self.db.execute('SELECT * FROM exact_returns WHERE scope=?',(scope,)).fetchone()
        if cached and cached['receipt']:
            expected=dict(target=self.target,output=output,path=str(local),identity=file_identity(local))
            require(cached['request']==raw(expected),'SECOND_RESULT_FOR_SAME_INSTRUCTION_FORBIDDEN')
            return json.loads(cached['receipt'])
        sha,identity=digest_file(local)
        require(local.resolve()==local and not local.is_symlink() and sha==output['sha256'] and local.stat().st_size==output['bytes'],
                'EXACT_RETURN_BYTES_REQUIRED')
        request=dict(target=self.target,output=output,path=str(local),identity=identity)
        with self.transaction():
            old=self.db.execute('SELECT * FROM exact_returns WHERE scope=?',(scope,)).fetchone()
            require(not old or old['request']==raw(request),'SECOND_RESULT_FOR_SAME_INSTRUCTION_FORBIDDEN')
            if old and old['receipt']:return json.loads(old['receipt'])
            if not old:self.db.execute('INSERT INTO exact_returns VALUES(?,?,NULL)',(scope,raw(request)))
        # The existing uploader reserves its own delivery key before upload APIs.
        # A lost completion remains needs_review; it never re-completes/reuploads.
        # A changed workspace must be rejected before obtaining an upload URL.
        base=self.client or self.uploader.Client.from_existing_modules()
        expected_team=self.target['team_id']
        class BoundClient:
            def __getattr__(self,name):return getattr(base,name)
            def check_permission(self):
                team=base.check_permission();require(team==expected_team,'SLACK_AUTHENTICATED_TEAM_MISMATCH');return team
        result=self.uploader.upload(local,self.target['channel_id'],self.target['parent'],'격리 검증 영상입니다.',
            client=BoundClient(),deliveries=self.deliveries,expected_sha256=sha)
        require(result.get('status') in ('uploaded','duplicate') and result.get('sha256')==sha and result.get('file_id')
            and result.get('channel')==self.target['channel_id'] and result.get('thread_ts')==self.target['parent'],
            'EXACT_SLACK_FILE_RECEIPT_REQUIRED')
        receipt=dict(confirmed=True,operation_id=scope,destination=dict(channel_id=self.target['channel_id'],parent=self.target['parent']),
            sha256=sha,file_id=result['file_id'],evidence='existing external uploader durable completion receipt')
        self.db.execute('UPDATE exact_returns SET receipt=? WHERE scope=?',(raw(receipt),scope))
        return receipt
