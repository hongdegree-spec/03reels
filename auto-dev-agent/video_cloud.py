"""Durable video handoff ledger. No network, browser, media process or production DB writes.

The existing authenticated ingress supplies identities; supported tools perform
external actions between claim() and acknowledge(). An interrupted claim is never
automatically retried. This module deliberately cannot render or submit a task.
"""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import sqlite3

CHANNEL = 'C0CDRTGJU1K'
OPERATIONS = {'download', 'submit', 'followup', 'return'}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def file_identity(path):
    path = Path(path)
    require(path.is_file() and not path.is_symlink(), '완료된 일반 파일이 아닙니다.')
    s = path.stat()
    return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def title_for(client, video, subject):
    values = [client, video, subject]
    require(all(isinstance(x, str) and x.strip() and not any(ord(c) < 32 for c in x)
                for x in values), '고객·기존 영상번호·주제를 확인해야 합니다.')
    title = f'[영상편집] {client.strip()} {video.strip()} | {subject.strip()}'
    require(len(title) <= 160, '작업 제목이 너무 깁니다.')
    return title


def select_downloader(devices):
    """Only observed, working download adapters; never infer Windows support."""
    eligible = [d for d in devices if d.get('connected') is True
                and d.get('download_verified') is True
                and d.get('evidence') and d.get('platform') in ('mac', 'windows')]
    eligible.sort(key=lambda d: (d['platform'] != 'mac', d['id']))
    return eligible[0]['id'] if eligible else None


def local_instructions(route):
    if route.get('label') != '영상편집' or route.get('video_execution', {}).get('mode') != 'cloud_ffmpeg':
        return ''
    return ('\n영상 원격 실행 정책: 로컬의 무거운 단계는 정상 권한의 원본 다운로드만 허용합니다. '
            '현재 오더의 명시적 고객/영상/Drive ID/목적지를 확인하고 저장 버튼·경로·완료를 담당 실행기가 처리하세요. '
            'download 영수증과 진행 파일·저장 창을 먼저 확인해 재다운로드/저장창 중첩을 막으세요. '
            '로컬 전사·프록시·전체 디코딩·편집·FFmpeg 렌더·HyperFrames 및 로컬 편집 fallback은 금지합니다. '
            '같은 원본 전체 해시/디코딩을 반복하지 마세요. 상태 조회·파일 전송·경량 메타데이터 확인은 가능합니다. '
            'video_cloud.Ledger의 영상별 연결/최신 revision/미확인 claim을 확인한 뒤 공식 Codex Cloud 도구로 '
            '영상별 별도 작업을 사용하고 한국어 제목을 실제 조회해 확인하세요. 프롬프트 첫 줄은 제목 확인 증거가 아닙니다. '
            '입출력은 비공개 Library의 정확한 파일ID/버전/크기/해시로 고정하고 고객자료·렌더 자산·인증은 Git에 넣지 마세요. '
            '원격 FFmpeg와 기존 편집 가이드·원본 in/out·ASR·자막/음성/싱크·검수 절차를 재사용하세요. '
            '연결 불가/접수 미확인은 한국어로 차단을 기록하고 자동 재제출하지 마세요. '
            '기존 중단 작업을 재개하거나 Windows를 강제 배정하지 마세요. '
            '각 지시의 원래 Slack 스레드/픽셀 반환처를 유지하고 낡은 revision 결과는 전달하지 마세요.\n')


class Ledger:
    def __init__(self, path, *, private_input_verifier=None):
        self.private_input_verifier = private_input_verifier
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, isolation_level=None, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
          PRAGMA foreign_keys=ON;
          CREATE TABLE IF NOT EXISTS videos(
            id TEXT PRIMARY KEY, scope TEXT NOT NULL, title TEXT NOT NULL,
            revision INTEGER NOT NULL, state TEXT NOT NULL, task TEXT,
            title_evidence TEXT, detail TEXT NOT NULL DEFAULT '');
          CREATE TABLE IF NOT EXISTS events(
            id TEXT PRIMARY KEY, video TEXT NOT NULL REFERENCES videos(id),
            body TEXT NOT NULL, revision INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS actions(
            id TEXT PRIMARY KEY, video TEXT NOT NULL REFERENCES videos(id),
            revision INTEGER NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
            status TEXT NOT NULL, receipt TEXT);
          CREATE UNIQUE INDEX IF NOT EXISTS one_submit ON actions(video)
            WHERE kind='submit';
          CREATE TABLE IF NOT EXISTS assets(
            file_id TEXT PRIMARY KEY, mapping TEXT NOT NULL, receipt TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS dialog(
            id INTEGER PRIMARY KEY CHECK(id=1), action TEXT NOT NULL UNIQUE);
          CREATE TABLE IF NOT EXISTS download_dialogs(
            device_id TEXT PRIMARY KEY, action TEXT NOT NULL UNIQUE);
        ''')

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            yield
            self.db.execute('COMMIT')
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def video(self, video_id):
        row = self.db.execute('SELECT * FROM videos WHERE id=?', (video_id,)).fetchone()
        require(row is not None, '등록되지 않은 영상입니다.')
        return dict(row)

    def intake(self, *, event_id, scope, client, subject, instruction, destination, authenticated, sender_id,
               legacy_state=None):
        require(authenticated is True, '기존 접수기의 인증된 지시만 허용합니다.')
        require(isinstance(sender_id, str) and sender_id, '확인된 실제 발신자가 필요합니다.')
        require(legacy_state not in ('stopped', 'cancelled', 'held', 'running', 'uncertain'),
                '기존 중단·보류·실행·미확인 작업은 자동 인계하지 않습니다.')
        require(set(scope) == {'client_id', 'video_id', 'order_id'}
                and all(isinstance(v, str) and v for v in scope.values()), '명시적 기존 오더 매핑이 필요합니다.')
        require(isinstance(event_id, str) and event_id and isinstance(instruction, str)
                and instruction.strip(), '접수 ID와 원문이 필요합니다.')
        if destination.get('type') == 'slack':
            require(set(destination) == {'type', 'channel', 'parent'}
                    and destination['channel'] == CHANNEL
                    and destination['parent'] == scope['order_id']
                    and re.fullmatch(r'\d+\.\d+', destination['parent']), '원 Slack 부모가 아닙니다.')
        else:
            require(set(destination) == {'type', 'parent', 'receipt'}
                    and destination['type'] == 'pixel'
                    and destination['parent'] == scope['order_id']
                    and re.fullmatch(r'[0-9a-f]{32}', destination['receipt']), '원 픽셀 접수가 아닙니다.')
        body = canonical(dict(scope=scope, client=client, subject=subject,
                              instruction=instruction, destination=destination, sender_id=sender_id))
        video_id = fingerprint(scope)
        with self.transaction():
            old = self.db.execute('SELECT * FROM events WHERE id=?', (event_id,)).fetchone()
            if old:
                require(old['body'] == body, '동일 접수 ID의 내용 충돌입니다.')
                return dict(video_id=old['video'], revision=old['revision'], duplicate=True)
            video = self.db.execute('SELECT * FROM videos WHERE id=?', (video_id,)).fetchone()
            require(not video or video['state'] not in ('stopped', 'cancelled'), '중지된 영상을 자동 재개하지 않습니다.')
            revision = video['revision'] + 1 if video else 1
            self.db.execute('''INSERT INTO videos(id,scope,title,revision,state) VALUES(?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,state=excluded.state''',
                (video_id, canonical(scope), title_for(client, scope['video_id'], subject), revision,
                 'stopped' if instruction.strip() == '중지' else 'received'))
            self.db.execute('INSERT INTO events VALUES(?,?,?,?)', (event_id, video_id, body, revision))
        return dict(video_id=video_id, revision=revision, duplicate=False)

    def claim(self, video_id, kind, payload):
        require(kind in OPERATIONS, '지원하지 않는 단계입니다.')
        with self.transaction():
            video = self.video(video_id)
            require(video['state'] not in ('stopped', 'cancelled'), '중지된 작업입니다.')
            revision = video['revision']
            action_id = fingerprint([video_id, revision, kind, payload])
            existing = self.db.execute('SELECT * FROM actions WHERE id=?', (action_id,)).fetchone()
            if existing:
                if kind == 'download' and existing['receipt']:
                    prior = json.loads(existing['receipt'])
                    self._download_valid(payload, prior)
                return dict(action_id=action_id, execute=False, status=existing['status'])
            pending = self.db.execute("SELECT * FROM actions WHERE video=? AND status='pending'", (video_id,)).fetchone()
            require(not pending, '이전 단계의 실제 결과를 먼저 재조회해야 합니다.')
            if kind == 'submit':
                require(not video['task'] and not self.db.execute(
                    "SELECT 1 FROM actions WHERE video=? AND kind='submit'", (video_id,)).fetchone(),
                    '기존 제출/미확인 제출을 재생성하지 않습니다.')
                require(payload.get('title') == video['title'] and payload.get('environment_id'), '제목/실행 환경이 필요합니다.')
                self._library(payload.get('input', {}))
            elif kind == 'followup':
                require(video['task'] and payload.get('task_id') == video['task'], '기존 영상별 작업만 이어 씁니다.')
                require(payload.get('previous_turn_stopped') is True, '기존 원격 turn의 정상 종료 확인이 필요합니다.')
            elif kind == 'download':
                self._mapping(payload)
                scope = json.loads(video['scope'])
                require(all(payload[k] == scope[k] for k in scope), '다른 영상의 원본 매핑입니다.')
                previous = self.db.execute('SELECT * FROM assets WHERE file_id=?', (payload['file_id'],)).fetchone()
                if previous:
                    require(previous['mapping'] == canonical(payload), '같은 원본 ID의 매핑이 달라졌습니다.')
                    receipt = json.loads(previous['receipt'])
                    self._download_valid(payload, receipt)
                    return dict(execute=False, status='complete', receipt=receipt)
                require(payload.get('device_id'), '검증된 다운로드 기기가 필요합니다.')
                require(not self.db.execute('SELECT 1 FROM download_dialogs WHERE device_id=?',
                            (payload['device_id'],)).fetchone(), '기존 저장창/전송을 먼저 확인해야 합니다.')
                # Preserve prior-schema reservations until a confirmed receipt
                # releases them. Unknown legacy ownership blocks every device.
                for prior in self.db.execute('SELECT a.payload FROM dialog d LEFT JOIN actions a ON a.id=d.action'):
                    old=json.loads(prior[0]) if prior[0] else {}
                    require(isinstance(old,dict) and old.get('device_id')
                            and old['device_id']!=payload['device_id'], '기존 저장창/전송을 먼저 확인해야 합니다.')
                self.db.execute('INSERT INTO download_dialogs VALUES(?,?)', (payload['device_id'],action_id))
            else:
                require(video['state'] == 'review_ready' and video['task'], '최신 원격 결과와 제작 검수가 필요합니다.')
                event = self.db.execute('SELECT * FROM events WHERE id=? AND video=? AND revision=?',
                                        (payload.get('event_id'), video_id, revision)).fetchone()
                require(event is not None, '낡은 지시의 반환은 금지합니다.')
                require(payload.get('destination') == json.loads(event['body'])['destination'], '원래 반환처와 다릅니다.')
                self._library(payload.get('output', {}))
                require(payload['output'] == json.loads(video['detail'])['output'], '검수한 출력과 다릅니다.')
            self.db.execute('INSERT INTO actions VALUES(?,?,?,?,?,?,NULL)',
                            (action_id, video_id, revision, kind, canonical(payload), 'pending'))
            self.db.execute('UPDATE videos SET state=? WHERE id=?', (kind + '_pending', video_id))
        return dict(action_id=action_id, execute=True, status='pending')

    @staticmethod
    def _library(value):
        identity_ok = (bool(value.get('library_file_id') and value.get('file_id'))
                       or (value.get('kind')=='private_media' and value.get('access')=='owner_private'
                           and all(isinstance(value.get(k), str) and value[k] and '://' not in value[k]
                                   and '?' not in value[k] for k in ('provider_id','object_id','owner_id'))))
        require(identity_ok and all(value.get(k) for k in ('name', 'sha256'))
                and type(value.get('version')) is int and value['version'] >= 0
                and type(value.get('bytes')) is int and value['bytes'] > 0
                and re.fullmatch('[0-9a-f]{64}', value['sha256']), '검증된 비공개 매체 ID/버전/크기/해시가 필요합니다.')

    @staticmethod
    def _mapping(payload):
        if payload.get('boundary')=='private_input_object':
            from video_download_contract import mapping
            mapping(payload)
            return
        require(all(payload.get(k) for k in ('file_id', 'parent_id', 'client_id', 'video_id',
                                            'order_id', 'order_root', 'destination', 'device_id', 'evidence')),
                '원본 파일/부모/기존 목적지 매핑이 필요합니다.')
        p = Path(payload['destination'])
        root = Path(payload['order_root'])
        require(root.is_absolute() and not root.is_symlink() and root.resolve() == root
                and not p.is_absolute() and '..' not in p.parts and payload.get('role') == 'original',
                '기존 오더 안의 원본 목적지만 허용합니다.')

    def _download_valid(self, payload, receipt):
        if payload.get('boundary')=='private_input_object':
            from video_download_contract import mapping, private_input, SCOPE
            mapping(payload)
            require(callable(self.private_input_verifier), '승인된 비공개 입력 객체 검증기가 필요합니다.')
            require(receipt.get('completed') is True and receipt.get('file_id')==payload['file_id']
                    and receipt.get('parent_id')==payload['parent_id']
                    and receipt.get('device_id')==payload['device_id']
                    and receipt.get('scope')=={k:payload[k] for k in SCOPE}, '비공개 원본 기기/scope 영수증 불일치')
            obj=private_input(receipt.get('input'))
            proof=self.private_input_verifier(payload,receipt)
            require(isinstance(proof,dict) and proof.get('verified') is True
                    and proof.get('input')==obj and proof.get('scope')==receipt['scope']
                    and proof.get('file_id')==payload['file_id'] and proof.get('evidence'),
                    '비공개 원본 객체/해시/소유권 조회 미확인')
            return
        require(file_identity(receipt['local_path']) == receipt['file_identity'],
                '완료 원본이 변경됐습니다. 기존 검증 경로로 재확인해야 합니다.')

    def acknowledge(self, action_id, receipt):
        with self.transaction():
            action = self.db.execute('SELECT * FROM actions WHERE id=?', (action_id,)).fetchone()
            require(action is not None, '등록되지 않은 실행입니다.')
            if action['receipt']:
                require(action['receipt'] == canonical(receipt), '기존 영수증과 충돌합니다.')
                return
            require(receipt.get('confirmed') is True and receipt.get('evidence'), '실제 대상 조회 증거가 필요합니다.')
            video = self.video(action['video'])
            payload = json.loads(action['payload'])
            if action['kind'] == 'submit':
                require(receipt.get('task_id') and receipt.get('title') == video['title']
                        and receipt.get('runtime') == 'codexCloud', '실제 원격 task ID/한국어 표시 제목 확인이 필요합니다.')
                self.db.execute('UPDATE videos SET task=?,title_evidence=? WHERE id=?',
                                (receipt['task_id'], receipt['evidence'], video['id']))
            elif action['kind'] == 'download':
                if payload.get('boundary')=='private_input_object':
                    self._download_valid(payload,receipt)
                else:
                    target = Path(payload['order_root']) / payload['destination']
                    require(receipt.get('file_id') == payload['file_id'] and receipt.get('completed') is True
                            and receipt.get('destination') == payload['destination']
                            and receipt.get('bytes', 0) > 0 and receipt.get('file_identity')
                            and re.fullmatch('[0-9a-f]{64}', receipt.get('sha256', '')),
                            '동일 원본의 완료 파일·크기·해시·파일 identity 확인이 필요합니다.')
                    require(str(target) == receipt.get('local_path') and target.resolve() == target
                            and file_identity(target) == receipt['file_identity']
                            and target.stat().st_size == receipt['bytes'], '완료 파일 경로/identity/크기 불일치입니다.')
                self.db.execute('INSERT INTO assets VALUES(?,?,?)',
                                (payload['file_id'], canonical(payload), canonical(receipt)))
                self.db.execute('DELETE FROM dialog WHERE action=?', (action_id,))
                self.db.execute('DELETE FROM download_dialogs WHERE action=?', (action_id,))
            elif action['kind'] == 'return':
                require(receipt.get('destination') == payload['destination']
                        and receipt.get('sha256') == payload['output']['sha256'], '동일 출력의 원래 반환처 첨부 확인이 필요합니다.')
            else:
                require(receipt.get('task_id') == video['task'], '다른 원격 작업의 응답입니다.')
            self.db.execute("UPDATE actions SET status='confirmed',receipt=? WHERE id=?", (canonical(receipt), action_id))
            # Late acknowledgements remain evidence, but cannot revive superseded/stopped work.
            if video['revision'] == action['revision'] and video['state'] not in ('stopped', 'cancelled'):
                self.db.execute('UPDATE videos SET state=? WHERE id=?',
                                ({'submit':'remote_running', 'followup':'remote_running',
                                  'download':'downloaded', 'return':'returned'}[action['kind']], video['id']))

    def preflight(self, action_id):
        """Recheck after external preparation, immediately before the external action."""
        action = self.db.execute('SELECT * FROM actions WHERE id=?', (action_id,)).fetchone()
        require(action is not None and action['status'] == 'pending', '새로 실행할 단계가 아닙니다.')
        video = self.video(action['video'])
        require(video['revision'] == action['revision'] and video['state'] not in ('stopped', 'cancelled'),
                '최신 지시가 바뀌었습니다. 낡은 실행을 보내지 않습니다.')
        return dict(action_id=action_id, payload=json.loads(action['payload']), revision=action['revision'])

    def review(self, video_id, revision, evidence):
        with self.transaction():
            video = self.video(video_id)
            require(video['revision'] == revision and video['state'] == 'remote_running', '낡거나 중단된 원격 결과입니다.')
            require(evidence.get('task_id') == video['task'] and evidence.get('engine') == 'ffmpeg'
                    and evidence.get('remote_runtime_verified') is True
                    and evidence.get('local_render_count') == 0 and evidence.get('hyperframes_count') == 0,
                    '원격 FFmpeg 실행 근거가 필요합니다.')
            require(evidence.get('decision') in ('review_ready', 'review_ready_with_limits')
                    and evidence.get('guide_report') and evidence.get('source_binding')
                    and evidence.get('visual_sync_checked') is True and evidence.get('whole_audio_asr') is True,
                    '기존 필수 제작 검수와 전체 음성 ASR 근거가 필요합니다.')
            if evidence['decision'] == 'review_ready_with_limits':
                require(evidence.get('audio_tool_unsupported') and evidence.get('limitations'), '직접 청취 제약 근거를 남겨야 합니다.')
            else:
                require(evidence.get('listened') is True, '직접 청취 검수가 필요합니다.')
            self._library(evidence.get('output', {}))
            self.db.execute("UPDATE videos SET state='review_ready',detail=? WHERE id=?", (canonical(evidence), video_id))

    def status(self, video_id):
        video = self.video(video_id)
        labels = {'received':'접수', 'download_pending':'원본 다운로드 확인 중', 'downloaded':'원본 확보',
                  'submit_pending':'원격 접수 확인 필요', 'followup_pending':'원격 후속 확인 필요',
                  'remote_running':'원격 편집 중', 'review_ready':'검토본 준비',
                  'return_pending':'결과 전달 확인 필요', 'returned':'결과 전달 확인', 'stopped':'중지'}
        return {'title':video['title'], 'status':labels.get(video['state'], '차단'),
                'revision':video['revision'], 'task_id':video['task'], 'detail':video['detail']}


def main():
    import argparse
    import sys
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True, type=Path)
    parser.add_argument('operation', choices=('intake', 'claim', 'acknowledge', 'preflight', 'review', 'status'))
    args = parser.parse_args()
    ledger = Ledger(args.database)
    try:
        request = json.load(sys.stdin)
        result = getattr(ledger, args.operation)(**request)
        print(json.dumps(result, ensure_ascii=False))
    finally:
        ledger.close()


if __name__ == '__main__':
    main()
