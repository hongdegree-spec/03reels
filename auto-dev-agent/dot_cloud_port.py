"""Dot Hub -> existing official Cloud CLI + authenticated same-task observer.

No default observer, new API/service or CLI task/app-thread ID guessing. The
observer must already be authorized to read/poll, and independently bind IDs.
If official same-task follow-up is unavailable, wait without a replacement exec.
"""
import json,re,sqlite3
from official_media_adapters import Journal
from video_cloud import fingerprint,require
from video_download_contract import private_input
from device_dispatch import raw


class OfficialCloudPort(Journal):
    def __init__(self,database,*,cli,observer,verify_production,fixture=False):
        self.cli,self.observer,self.verify_production,self.fixture=cli,observer,verify_production,fixture
        require(callable(verify_production),'REGISTERED_PRODUCTION_GUIDE_PROJECT_VERIFIER_REQUIRED')
        super().__init__(database)
        self.db.execute('CREATE TABLE IF NOT EXISTS dot_cloud_calls(id TEXT PRIMARY KEY,kind TEXT,payload TEXT,scope TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS dot_cloud_tasks(task TEXT PRIMARY KEY,scope TEXT UNIQUE,receipt TEXT)')
    def capabilities(self):
        require(self.observer is not None and callable(getattr(self.observer,'capabilities',None)),'AUTHENTICATED_CLOUD_OBSERVER_NOT_INSTALLED')
        caps=self.observer.capabilities()
        require(caps.get('verification')==('fixture' if self.fixture else 'live') and caps.get('evidence')
            and caps.get('read') is True and caps.get('poll') is True and caps.get('task_binding_verified') is True,
            'AUTHENTICATED_SAME_TASK_READ_POLL_REQUIRED')
        return dict(verification='fixture' if self.fixture else 'live',evidence='official CLI with registered authenticated task observer')
    def invoke(self,key,kind,payload):
        self.capabilities();require(kind in ('submit','read','poll','followup'),'BOUNDED_CLOUD_ACTION_REQUIRED')
        if kind in ('read','poll'):
            require(self.db.execute('SELECT 1 FROM dot_cloud_tasks WHERE task=?',(payload.get('task_id'),)).fetchone(),
                    'ACKNOWLEDGED_CLI_TASK_MAPPING_REQUIRED')
            return self.observer.invoke(key,kind,payload)
        if kind=='followup':
            known=self.db.execute('SELECT receipt FROM dot_cloud_tasks WHERE task=?',(payload.get('task_id'),)).fetchone()
            require(known and json.loads(known[0])['input']==payload.get('input'),'EXISTING_TASK_INPUT_MAPPING_REQUIRED')
        scope=fingerprint(payload['scope']) if kind=='submit' else None
        with self.transaction():
            old=self.db.execute('SELECT * FROM dot_cloud_calls WHERE id=?',(key,)).fetchone()
            require(not old or old['kind']==kind and old['payload']==raw(payload),'IMMUTABLE_CLOUD_PORT_OPERATION')
            if not old:self.db.execute('INSERT INTO dot_cloud_calls VALUES(?,?,?,?)',(key,kind,raw(payload),scope))
        if old:return self.lookup(key)
        if kind=='submit':
            require(payload.get('engine')=='ffmpeg' and payload.get('local_render_count')==0 and payload.get('hyperframes_count')==0,
                    'REMOTE_CODEX_FFMPEG_ONLY')
            private_input(payload['input']);nonce=payload['logical_task_id'][:32]
            require(re.fullmatch('[a-f0-9]{32}',nonce),'LOGICAL_TASK_NONCE_REQUIRED')
            proof=self.verify_production(payload)
            require(proof.get('verified') is True and proof.get('evidence') and proof.get('payload_sha256')==fingerprint(payload),
                    'SCRIPT_CLIENT_GUIDE_PROJECT_ASSETS_NOT_VERIFIED')
            request=dict(scope=payload['scope'],revision=payload['revision'],title=payload['title'],nonce=nonce,input=payload['input'],
                instruction='기존 Cloud worker 영상편집기능/editor/cloud_ffmpeg.py와 검증된 대본·클라이언트 가이드를 사용하세요. '
                '원격 Codex Cloud FFmpeg만 허용합니다. 로컬 렌더/HyperFrames는 금지합니다. 컷·실제 한글 자막·원음·모션·자료·샘플·'
                '프로젝트 검증과 비공개 출력의 task/revision/input/output SHA 영수증을 남기세요. '
                '시간순 지시 중 최신 승인 후속의 변경·취소 범위를 우선하세요.\n승인된 원 지시: '+payload['instruction']+'\n승인된 계획: '+raw(payload['production']))
            receipt=self.cli.submit(request)
            require(receipt.get('confirmed') is True,'CLI_SUBMISSION_UNCERTAIN_LOOKUP_ONLY')
            return self._bind(key,scope,receipt)
        caps=self.observer.capabilities()
        require(caps.get('same_task_followup') is True and caps.get('task_binding_verified') is True,
                'OFFICIAL_SAME_TASK_FOLLOWUP_UNAVAILABLE_NO_REPLACEMENT_EXEC')
        return self.observer.invoke(key,kind,payload)
    def lookup(self,key):
        self.capabilities();row=self.db.execute('SELECT * FROM dot_cloud_calls WHERE id=?',(key,)).fetchone()
        if not row:return None
        if row['kind']=='submit':
            receipt=self.cli.lookup(row['scope'])
            if receipt and receipt.get('confirmed'):return self._bind(key,row['scope'],receipt)
            return dict(**receipt,operation_id=key) if receipt else None
        caps=self.observer.capabilities()
        require(caps.get('same_task_followup') is True and caps.get('task_binding_verified') is True,
                'OFFICIAL_SAME_TASK_FOLLOWUP_UNAVAILABLE_NO_REPLACEMENT_EXEC')
        return self.observer.lookup(key)
    def _bind(self,key,scope,receipt):
        require(receipt.get('runtime')=='codexCloud' and receipt.get('task_id') and fingerprint(receipt.get('scope'))==scope,
                'AUTHENTICATED_CLI_TASK_SCOPE_RECEIPT_REQUIRED')
        with self.transaction():
            old=self.db.execute('SELECT receipt FROM dot_cloud_tasks WHERE task=? OR scope=?',(receipt['task_id'],scope)).fetchone()
            require(not old or old[0]==raw(receipt),'ORIGINAL_CLI_TASK_MAPPING_IMMUTABLE')
            self.db.execute('INSERT OR IGNORE INTO dot_cloud_tasks VALUES(?,?,?)',(receipt['task_id'],scope,raw(receipt)))
        return dict(**receipt,operation_id=key)
