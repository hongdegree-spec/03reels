#!/usr/bin/env python3.13
"""External Slack upload. No bridge/outbox changes; credentials never leave headers.

API: https://docs.slack.dev/reference/methods/files.getUploadURLExternal/
     https://docs.slack.dev/reference/methods/files.completeUploadExternal/
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

sys.dont_write_bytecode = True  # Imported protected modules remain read-only.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'content-pipeline'))
from slack_api import verify_video_sender

DELIVERIES = Path(__file__).resolve().parents[1] / '.runs/deliveries'
MAX_BYTES = 1_000_000_000
MISSING_SCOPE = 'Slack 앱에 files:write 추가·재설치 필요'


class UploadError(Exception):
    def __init__(self, code, message, exit_code=1):
        super().__init__(message)
        self.code, self.exit_code = code, exit_code


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise UploadError('HTTP_REDIRECT', 'Slack HTTP 리디렉션을 거절했습니다.')


class Client:
    def __init__(self, credential, opener):
        self._credential, self._opener = credential, opener

    @classmethod
    def from_existing_modules(cls):
        from slack_api import token
        from notion_api import tls_context
        from https_transport import Handler
        return cls(token(), build_opener(Handler(context=tls_context()), NoRedirect()))

    def request(self, req, phase):
        try:
            with self._opener.open(req, timeout=120 if phase == 'bytes' else 30) as response:
                status = response.status
                headers = response.headers
                body = response.read(2 * 1024 * 1024)
        except HTTPError as exc:
            raise UploadError('HTTP_ERROR', f'Slack {phase} HTTP {exc.code}. 전송 기록 확인 필요.') from None
        except (URLError, TimeoutError, OSError):
            raise UploadError('NETWORK_UNKNOWN', f'Slack {phase} 응답 미확인. 자동 재전송하지 않습니다.') from None
        if status != 200:
            raise UploadError('HTTP_ERROR', f'Slack {phase} HTTP {status}.')
        return body, headers

    def api(self, method, payload=None):
        if method not in {'auth.test', 'files.getUploadURLExternal', 'files.completeUploadExternal'}:
            raise UploadError('METHOD_FORBIDDEN', '허용되지 않은 Slack API입니다.')
        # files.getUploadURLExternal rejects JSON bodies (invalid_arguments); use form encoding.
        form = {k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for k, v in (payload or {}).items()}
        request = Request('https://slack.com/api/' + method,
                          data=urlencode(form).encode(), method='POST',
                          headers={'Authorization': 'Bearer ' + self._credential,
                                   'Content-Type': 'application/x-www-form-urlencoded'})
        body, headers = self.request(request, method)
        try:
            result = json.loads(body)
        except (ValueError, UnicodeError):
            raise UploadError('INVALID_RESPONSE', 'Slack JSON 응답 미확인.') from None
        if not isinstance(result, dict) or result.get('ok') is not True:
            raw = result.get('error', '') if isinstance(result, dict) else ''
            code = raw if isinstance(raw, str) and re.fullmatch(r'[a-z_]{1,80}', raw) else 'unknown_error'
            raise UploadError('API_ERROR', f'Slack {method}: {code}')
        return result, headers

    def check_permission(self, channel=None):
        auth, headers = self.api('auth.test')
        try:
            verify_video_sender(channel, auth)
        except ValueError as exc:
            raise UploadError('WRONG_VIDEO_SENDER', str(exc), 3) from None
        scopes = set(re.split(r'[,\s]+', headers.get('x-oauth-scopes', '').strip()))
        if 'files:write' not in scopes:
            raise UploadError('MISSING_FILES_WRITE', MISSING_SCOPE, 3)
        team = auth.get('team_id', '')
        if not isinstance(team, str) or not re.fullmatch(r'T[A-Z0-9]+', team):
            raise UploadError('INVALID_AUTH_RESPONSE', 'Slack 워크스페이스 확인 실패.')
        return team

    def upload_bytes(self, url, source, size):
        if not isinstance(url, str):
            raise UploadError('INVALID_UPLOAD_URL', 'Slack 업로드 URL 확인 실패.')
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.hostname != 'files.slack.com'
                or parsed.username or parsed.password or parsed.port not in (None, 443)):
            raise UploadError('INVALID_UPLOAD_URL', 'Slack 업로드 URL 확인 실패.')
        source.seek(0)
        # Bounded streaming; do not pass bearer credentials to the signed URL.
        chunks = iter(lambda: source.read(1024 * 1024), b'')
        req = Request(url, data=chunks, method='POST',
                      headers={'Content-Type': 'application/octet-stream', 'Content-Length': str(size)})
        self.request(req, 'bytes')


def destination(channel, thread_ts):
    if not isinstance(channel, str) or not re.fullmatch(r'C[A-Z0-9]{8,}', channel):
        raise UploadError('INVALID_CHANNEL', '원래 Slack 채널 ID가 필요합니다.')
    if not isinstance(thread_ts, str) or not re.fullmatch(r'[1-9]\d*\.\d{6}', thread_ts):
        raise UploadError('INVALID_THREAD', '원래 Slack 스레드 부모 thread_ts가 필요합니다.')


def upload(filename, channel, thread_ts, initial_comment='완성 MP4입니다.', *, client=None, deliveries=DELIVERIES, expected_sha256=None):
    destination(channel, thread_ts)
    if not isinstance(initial_comment, str) or len(initial_comment) > 2900:
        raise UploadError('INVALID_COMMENT', '첨부 설명은 2900자 이내여야 합니다.')
    filename = Path(filename)
    try:
        source = filename.open('rb')
    except OSError:
        raise UploadError('FILE_MISSING', '업로드 파일이 없거나 읽을 수 없습니다.') from None
    with source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
            raise UploadError('INVALID_FILE', '비어 있지 않은 일반 파일이 필요합니다.')
        if info.st_size > MAX_BYTES:
            raise UploadError('FILE_TOO_LARGE', '1GB를 넘는 파일은 전송할 수 없습니다.')
        client = client or Client.from_existing_modules()
        team = client.check_permission(channel)
        deliveries = Path(deliveries)
        deliveries.mkdir(parents=True, exist_ok=True)
        # Freeze the exact bytes that will be hashed and sent; no 1GB RAM allocation.
        with tempfile.TemporaryFile(dir=deliveries) as frozen:
            digest = hashlib.sha256(); size = 0
            while chunk := source.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise UploadError('FILE_TOO_LARGE', '1GB를 넘는 파일은 전송할 수 없습니다.')
                digest.update(chunk); frozen.write(chunk)
            if size != info.st_size or os.fstat(source.fileno()).st_mtime_ns != info.st_mtime_ns:
                raise UploadError('FILE_CHANGED', '읽는 동안 파일이 변경됐습니다. 재검증이 필요합니다.')
            sha = digest.hexdigest()
            if expected_sha256 is not None and sha != expected_sha256:
                raise UploadError('OUTPUT_SHA_MISMATCH', '검수·회수한 MP4와 전송 사본 해시가 다릅니다. 전송하지 않습니다.')
            key = hashlib.sha256(json.dumps([team, channel, thread_ts, sha]).encode()).hexdigest()
            db = sqlite3.connect(deliveries / 'deliveries.sqlite3', timeout=10)
            try:
                db.execute('PRAGMA synchronous=FULL')
                db.execute('''CREATE TABLE IF NOT EXISTS deliveries(
                    delivery_key TEXT PRIMARY KEY, team TEXT, channel TEXT, thread_ts TEXT,
                    sha256 TEXT, size INTEGER, state TEXT, file_id TEXT, created REAL, updated REAL,
                    error_code TEXT)''')
                with db:
                    inserted = db.execute('INSERT OR IGNORE INTO deliveries VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                        (key, team, channel, thread_ts, sha, size, 'reserved', '', time.time(), time.time(), '')).rowcount
                old = db.execute('SELECT state,file_id FROM deliveries WHERE delivery_key=?', (key,)).fetchone()
                base = {'sha256': sha, 'channel': channel, 'thread_ts': thread_ts, 'delivery_key': key}
                if not inserted:
                    if old[0] == 'sent':
                        return {**base, 'status': 'duplicate', 'file_id': old[1]}
                    raise UploadError('DELIVERY_UNCERTAIN', '이전 전송 기록 확인 필요. 중복 방지를 위해 자동 재전송하지 않습니다.')
                def state(value, file_id='', error_code=''):
                    with db:
                        db.execute('UPDATE deliveries SET state=?,file_id=?,updated=?,error_code=? WHERE delivery_key=?',
                                   (value, file_id, time.time(), error_code, key))
                file_id = ''
                try:
                    ticket, _ = client.api('files.getUploadURLExternal', {'filename': filename.name, 'length': size})
                    file_id = ticket.get('file_id', '')
                    if not isinstance(file_id, str) or not re.fullmatch(r'F[A-Z0-9]+', file_id):
                        raise UploadError('INVALID_RESPONSE', 'Slack 파일 ID 확인 실패.')
                    state('uploading', file_id)
                    client.upload_bytes(ticket.get('upload_url'), frozen, size)
                    state('completing', file_id)  # durable BEFORE potentially visible share
                    complete, _ = client.api('files.completeUploadExternal', {
                        'files': [{'id': file_id, 'title': filename.name}],
                        'channel_id': channel, 'thread_ts': thread_ts, 'initial_comment': initial_comment})
                    if not any(isinstance(f, dict) and f.get('id') == file_id for f in complete.get('files', [])):
                        raise UploadError('INVALID_RESPONSE', 'Slack 업로드 완료 응답 확인 필요.')
                    state('sent', file_id)
                    return {**base, 'status': 'uploaded', 'file_id': file_id}
                except Exception as exc:
                    state('needs_review', file_id, exc.code if isinstance(exc, UploadError) else 'UNKNOWN')
                    raise
            finally:
                db.close()


def main(argv=None, *, client=None):
    parser = argparse.ArgumentParser(description='Slack MP4 external upload; --auth-only never uploads')
    parser.add_argument('file', nargs='?')
    parser.add_argument('--channel')
    parser.add_argument('--thread-ts')
    parser.add_argument('--initial-comment', default='완성 MP4입니다.')
    parser.add_argument('--auth-only', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.auth_only:
            (client or Client.from_existing_modules()).check_permission(args.channel)
            result = {'status': 'permission_granted', 'files_write': True, 'upload_attempted': False}
        else:
            if not args.file:
                raise UploadError('FILE_REQUIRED', '업로드 파일이 필요합니다.')
            result = upload(args.file, args.channel, args.thread_ts, args.initial_comment, client=client)
        print(json.dumps(result, ensure_ascii=False)); return 0
    except UploadError as exc:
        print(json.dumps({'status': 'permission_missing' if exc.exit_code == 3 else 'blocked',
                          'code': exc.code, 'message': str(exc)}, ensure_ascii=False))
        return exc.exit_code
    except Exception:
        # No traceback, raw response, signed URL or token in CLI output.
        print(json.dumps({'status': 'blocked', 'code': 'UPLOAD_ERROR',
                          'message': 'Slack 인증·전송 처리 실패. 로컬 전송 기록 확인 필요.'}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
