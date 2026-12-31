"""Scoped Slack REST transport. Credentials are read only from env/Keychain.

Sending uses a durable outbox; ambiguous failures require reconciliation rather
than an automatic second post. This module does not interpret approvals.
"""
import getpass
import json
import os
import re
import sqlite3
import subprocess
import time
import uuid
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from https_transport import Handler
from keychain_store import SLACK_SERVICE
from notion_api import tls_context

VIDEO_CHANNEL_ID = 'C0CDRTGJU1K'
VIDEO_BOT_USER_ID = 'U0C6UNG4ZUL'


def verify_video_sender(channel, auth):
    if channel == VIDEO_CHANNEL_ID and (
        auth.get('team_id') != 'T0C69EYP7EK' or auth.get('user_id') != VIDEO_BOT_USER_ID
        or auth.get('bot_id') != 'B0C6KNXSD61'
    ):
        raise ValueError('영상편집 피드백에는 03reels Script Review 봇 인증이 필요합니다.')


def token():
    value = os.environ.get('SLACK_BOT_TOKEN', '').strip()
    if not value:
        try:
            result = subprocess.run(
                ['/usr/bin/security', 'find-generic-password', '-a', getpass.getuser(),
                 '-s', SLACK_SERVICE, '-w'], capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired:
            raise RuntimeError('Slack 키체인 접근 확인이 필요합니다.') from None
        if result.returncode == 0:
            value = result.stdout.strip()
    if not re.fullmatch(r'xoxb-[A-Za-z0-9-]{20,}', value):
        raise RuntimeError('Slack 봇 인증이 없습니다. 키체인 연결을 확인하세요.')
    return value


def timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d+\.\d+', value):
        raise ValueError('Slack 메시지 시각 형식이 다릅니다.')
    return Decimal(value)


class Slack:
    def __init__(self, config, outbox):
        self.team_id = config['team_id']
        self.channel_id = config['channel_id']
        self.approver_id = config['approver_id']
        self._token = None
        self._video_sender_verified = False
        if not (re.fullmatch(r'T[A-Z0-9]{8,}', self.team_id)
                and re.fullmatch(r'C[A-Z0-9]{8,}', self.channel_id)
                and re.fullmatch(r'U[A-Z0-9]{8,}', self.approver_id)):
            raise ValueError('Slack 워크스페이스·채널·승인자 ID를 확인하세요.')
        path = Path(outbox)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute('''CREATE TABLE IF NOT EXISTS slack_outbox(
            event_key TEXT PRIMARY KEY, channel TEXT, parent TEXT, text TEXT,
            message_id TEXT UNIQUE, created REAL, state TEXT, ts TEXT)''')

    def close(self):
        self._token = None
        self._video_sender_verified = False
        self.db.close()

    def call(self, method, payload=None):
        allowed = {'auth.test', 'conversations.info', 'conversations.members',
                   'conversations.history', 'conversations.replies', 'chat.postMessage'}
        if method not in allowed:
            raise ValueError('허용되지 않은 Slack API입니다.')
        payload = dict(payload or {})
        if method != 'auth.test':
            if payload.get('channel', self.channel_id) != self.channel_id:
                raise ValueError('설정된 Slack 채널만 사용할 수 있습니다.')
            payload['channel'] = self.channel_id
        if self._token is None:
            self._token = token()
        headers = {'Authorization': 'Bearer ' + self._token}
        if method == 'chat.postMessage':
            headers['Content-Type'] = 'application/json; charset=utf-8'
            req = Request('https://slack.com/api/' + method,
                          data=json.dumps(payload, ensure_ascii=False).encode(),
                          headers=headers, method='POST')
        else:
            req = Request('https://slack.com/api/' + method + '?' + urlencode(payload),
                          headers=headers, method='GET')
        try:
            with build_opener(Handler(context=tls_context())).open(req, timeout=30) as response:
                result = json.load(response)
        except HTTPError as exc:
            if exc.code == 429:
                retry = exc.headers.get('Retry-After', '')
                raise RuntimeError('Slack 호출 제한. Retry-After=' + (retry if retry.isdigit() else '미확인')) from None
            raise RuntimeError('Slack HTTP ' + str(exc.code) + ': ' + method) from None
        except (URLError, TimeoutError, OSError, ValueError):
            raise RuntimeError('Slack 응답 미확인: ' + method + '. 전송 여부를 재조회하세요.') from None
        if not result.get('ok'):
            error = result.get('error', '')
            code = error if isinstance(error, str) and re.fullmatch(r'[a-z_]+', error) else 'unknown_error'
            raise RuntimeError('Slack ' + method + ': ' + code)
        return result

    def pages(self, method, key, **params):
        values, cursor, seen = [], '', set()
        for _ in range(20):
            result = self.call(method, {**params, 'limit': 100, **({'cursor': cursor} if cursor else {})})
            if not isinstance(result.get(key), list):
                raise RuntimeError('Slack 조회 결과가 불완전합니다.')
            values.extend(result[key])
            cursor = (result.get('response_metadata') or {}).get('next_cursor', '').strip()
            if not cursor:
                if result.get('has_more'):
                    raise RuntimeError('Slack 다음 페이지가 누락되었습니다. 자동 진행을 중단합니다.')
                return values
            if cursor in seen:
                raise RuntimeError('Slack 페이지 조회가 반복되었습니다.')
            seen.add(cursor)
        raise RuntimeError('Slack 조회 상한을 초과했습니다. 자동 진행을 중단합니다.')

    def verify_connection(self):
        auth = self.call('auth.test')
        verify_video_sender(self.channel_id, auth)
        if auth.get('team_id') != self.team_id:
            raise ValueError('다른 Slack 워크스페이스 인증입니다.')
        channel = self.call('conversations.info')['channel']
        if channel.get('id') != self.channel_id or not channel.get('is_member') or channel.get('is_archived'):
            raise ValueError('봇이 지정한 활성 채널에 참여하지 않았습니다.')
        members = self.pages('conversations.members', 'members')
        if self.approver_id not in members or auth.get('user_id') not in members:
            raise ValueError('지정한 승인자 또는 봇이 채널 멤버가 아닙니다.')
        return {'team_id': self.team_id, 'channel_id': self.channel_id,
                'channel_name': channel.get('name'), 'approver_id': self.approver_id,
                'bot_user_id': auth['user_id']}

    def replies(self, parent):
        timestamp(parent)
        rows = self.pages('conversations.replies', 'messages', ts=parent)
        for row in rows:
            timestamp(row.get('ts'))
        return sorted(rows, key=lambda x: timestamp(x['ts']))

    def approver_replies(self, parent, after):
        cutoff = timestamp(after)
        # Fetch every page before the caller is allowed to conclude no feedback.
        return [x for x in self.replies(parent) if x['ts'] != parent
                and timestamp(x['ts']) > cutoff and x.get('user') == self.approver_id
                and not x.get('bot_id') and not x.get('subtype')
                and x.get('thread_ts') == parent]

    def post(self, event_key, text, parent=''):
        if not isinstance(event_key, str) or not event_key.strip():
            raise ValueError('알림 중복 방지 키가 필요합니다.')
        if not isinstance(text, str) or not text.strip() or len(text) > 2900:
            raise ValueError('Slack 알림은 1~2900자로 작성하세요.')
        if parent:
            timestamp(parent)
        if self.channel_id == VIDEO_CHANNEL_ID and not self._video_sender_verified:
            verify_video_sender(self.channel_id, self.call('auth.test'))
            self._video_sender_verified = True
        message_id = str(uuid.uuid5(uuid.NAMESPACE_URL, '03reels:' + self.team_id + ':' + self.channel_id + ':' + event_key))
        with self.db:
            inserted = self.db.execute('INSERT OR IGNORE INTO slack_outbox VALUES(?,?,?,?,?,?,?,?)',
                (event_key, self.channel_id, parent, text, message_id, time.time(), 'pending', '')).rowcount
        row = dict(self.db.execute('SELECT * FROM slack_outbox WHERE event_key=?', (event_key,)).fetchone())
        if any(row[k] != v for k, v in (('channel', self.channel_id), ('parent', parent), ('text', text))):
            raise ValueError('같은 알림 키의 대상 또는 내용이 변경되었습니다.')
        if row['state'] == 'sent':
            return {'channel': row['channel'], 'ts': row['ts'], 'reused': True}
        if not inserted:
            rows = self.replies(parent) if parent else self.pages('conversations.history', 'messages', oldest=str(int(row['created']) - 15))
            found = [x for x in rows
                     if (self.channel_id != VIDEO_CHANNEL_ID or x.get('user') == VIDEO_BOT_USER_ID)
                     and (x.get('client_msg_id') == message_id or any(
                         b.get('block_id') == '03reels-' + message_id for b in x.get('blocks', [])))]
            same_content = len(found) == 1 and (found[0].get('text') == text or any(
                b.get('block_id') == '03reels-' + message_id and b.get('text', {}).get('text') == text
                for b in found[0].get('blocks', [])))
            if not same_content:
                raise RuntimeError('이전 Slack 전송 여부가 미확인입니다. 중복 전송하지 않고 확인 대기로 멈춥니다.')
            ts = found[0]['ts']
            reused = True
        else:
            # Never automatically retry this write after an ambiguous failure.
            result = self.call('chat.postMessage', {'text': text, 'client_msg_id': message_id,
                'blocks': [{'type': 'section', 'block_id': '03reels-' + message_id,
                            'text': {'type': 'mrkdwn', 'text': text}}],
                'unfurl_links': False, 'unfurl_media': False,
                **({'thread_ts': parent} if parent else {})})
            if result.get('channel') != self.channel_id:
                raise RuntimeError('Slack 전송 채널이 다릅니다. 결과 확인이 필요합니다.')
            ts, reused = result.get('ts'), False
        timestamp(ts)
        with self.db:
            self.db.execute("UPDATE slack_outbox SET state='sent',ts=? WHERE event_key=?", (ts, event_key))
        return {'channel': self.channel_id, 'ts': ts, 'reused': reused}
