"""Video-only official CLI + registered same-task observer composition.

No app-config/CLI-ID guessing, default observer, credentials or new service.
Missing real bindings block before CLI creation; uncertainty is lookup-only.
"""
import json
from video_cloud import canonical,fingerprint,require
from video_journal import Journal


class VideoTaskPort(Journal):
    def __init__(self,database,*,cli,observer,verify_bundle,fixture=False):
        self.cli,self.observer,self.bundle,self.fixture=cli,observer,verify_bundle,fixture
        super().__init__(database)
        self.db.execute('CREATE TABLE IF NOT EXISTS video_cli_calls(id TEXT PRIMARY KEY,kind TEXT,payload TEXT,receipt TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS video_cli_tasks(task TEXT PRIMARY KEY,scope TEXT,receipt TEXT)')
    def capabilities(self):
        require(self.observer is not None and callable(self.bundle),'ACTUAL_CLOUD_OBSERVER_AND_TEMPLATE_BUNDLE_VERIFIER_REQUIRED')
        caps=self.observer.capabilities()
        require(caps.get('verification')==('fixture' if self.fixture else 'live') and caps.get('evidence')
                and all(caps.get(k) is True for k in ('read','poll','same_task_followup','task_binding_verified')),
                'VERIFIED_OFFICIAL_SAME_TASK_INTERFACES_REQUIRED')
        return dict(verification='fixture' if self.fixture else 'live',test_only=self.fixture,evidence=caps['evidence'])
    def _bind(self,key,payload,receipt):
        proof=self.observer.bind(receipt)
        require(proof.get('verified') is True and proof.get('task_id')==receipt['task_id']
                and proof.get('environment_id')==payload['environment_id'] and proof.get('evidence'),
                'ACTUAL_CLI_TASK_OBSERVER_MAPPING_REQUIRED')
        result=dict(operation_id=key,confirmed=True,task_id=receipt['task_id'],runtime='codexCloud',
                    observed_title=receipt['title'],title=receipt['title'],evidence=proof['evidence'])
        self.db.execute('INSERT OR IGNORE INTO video_cli_tasks VALUES(?,?,?)',(receipt['task_id'],fingerprint(payload['scope']),canonical(receipt)))
        self.db.execute('UPDATE video_cli_calls SET receipt=? WHERE id=?',(canonical(result),key));return result
    def invoke(self,key,kind,payload):
        self.capabilities();require(kind in ('submit','read','poll','followup','request_stop'),'VIDEO_CLOUD_ACTION_ONLY')
        if kind in ('read','poll'):
            require(self.db.execute('SELECT 1 FROM video_cli_tasks WHERE task=?',(payload.get('task_id'),)).fetchone(),'ACKNOWLEDGED_TASK_MAPPING_REQUIRED')
            return self.observer.invoke(key,kind,payload)
        if kind!='submit':
            require(self.db.execute('SELECT 1 FROM video_cli_tasks WHERE task=?',(payload.get('task_id'),)).fetchone(),'ORIGINAL_TASK_REQUIRED')
            if kind=='request_stop':require(self.observer.capabilities().get('request_stop') is True,'OFFICIAL_STOP_UNAVAILABLE_OBSERVE_ONLY')
        existing=self.db.execute('SELECT kind,payload FROM video_cli_calls WHERE id=?',(key,)).fetchone()
        if existing:
            require(existing['kind']==kind and existing['payload']==canonical(payload),'IMMUTABLE_VIDEO_CLOUD_OPERATION')
            return self.lookup(key)
        if kind=='submit':
            proof=self.bundle(payload)
            require(proof.get('verified') is True and proof.get('evidence') and proof.get('input')==payload['input']
                    and proof.get('template_binding')==payload.get('template_binding'),'PRIVATE_INPUT_TEMPLATE_BUNDLE_UNPROVEN')
            nonce=self.cli.release.get('trial_id')
            require(nonce and nonce in payload['title'],'APPROVED_CLOUD_TITLE_NONCE_REQUIRED')
        with self.transaction():
            old=self.db.execute('SELECT * FROM video_cli_calls WHERE id=?',(key,)).fetchone()
            require(not old or old['kind']==kind and old['payload']==canonical(payload),'IMMUTABLE_VIDEO_CLOUD_OPERATION')
            if not old:self.db.execute('INSERT INTO video_cli_calls VALUES(?,?,?,NULL)',(key,kind,canonical(payload)))
        if old:return self.lookup(key)
        if kind=='submit':
            request=dict(scope=payload['scope'],revision=payload['revision'],title=payload['title'],nonce=nonce,input=payload['input'],
                instruction='승인된 원격 Codex Cloud에서만 영상편집기능/editor/cloud_ffmpeg.py로 편집·렌더하세요. '
                '로컬 렌더/HyperFrames 금지. 승인 템플릿의 파일ID/버전/해시와 프로젝트·원음·한글 자막을 검증하세요.\n'
                +payload['instruction']+'\n승인 프로젝트: '+canonical(payload['project']))
            receipt=self.cli.submit(request);require(receipt.get('confirmed') is True,'CLOUD_SUBMISSION_UNCERTAIN_LOOKUP_ONLY')
            return self._bind(key,payload,receipt)
        return self.observer.invoke(key,kind,payload)
    def lookup(self,key):
        self.capabilities();row=self.db.execute('SELECT * FROM video_cli_calls WHERE id=?',(key,)).fetchone()
        if not row:return None
        if row['receipt']:return json.loads(row['receipt'])
        payload=json.loads(row['payload'])
        if row['kind']=='submit':
            receipt=self.cli.lookup(fingerprint(payload['scope']))
            return self._bind(key,payload,receipt) if receipt and receipt.get('confirmed') else None
        return self.observer.lookup(key)
