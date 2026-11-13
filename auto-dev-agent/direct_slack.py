"""Separate PC consumes its fixed Slack channel directly, using existing intake/runner.

No Mac RPC server, SSH tunnel, Socket Mode connection sharing, or remote queue.
Cutover requires an explicit Mac intake/start release receipt, not a timeout.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time

import channel_ownership
import headless_codex
import ide_bridge
import pc_dispatch
from slack_dev import Store, poll, clean
from slack_api import Slack, timestamp

ROOT = Path(__file__).resolve().parent.parent
CHANNEL = 'C0C6JKKBCHH'
CONFIG = ROOT / 'device-setup/local/pc-direct-config.json'


class DirectSlack(Slack):
    """Bot posts; optional authorized user credential reads public channel threads.

    Slack bot-token thread access varies. Doctor tests the actual read permissions.
    A user read token is never used for sending and is scoped to the same channel.
    """
    def __init__(self, config, outbox):
        super().__init__(config, outbox)
        bot = os.environ.get('SLACK_BOT_TOKEN', '').strip()
        if not re.fullmatch(r'xoxb-[A-Za-z0-9-]{20,}', bot):
            self.close()
            raise ValueError('Configure the PC Slack bot credential locally before enrollment')
        self._token = bot
        self.read_token = os.environ.get('SLACK_READ_TOKEN', '').strip()
        if self.read_token and not re.fullmatch(r'xoxp-[A-Za-z0-9-]{20,}', self.read_token):
            self.close()
            raise ValueError('Invalid locally configured Slack read credential')

    def call(self, method, payload=None):
        if self.read_token and method in ('conversations.history', 'conversations.replies'):
            old = self._token
            self._token = self.read_token
            try:
                return super().call(method, payload)
            finally:
                self._token = old
        return super().call(method, payload)

    def close(self):
        self.read_token = ''
        super().close()


def load_config(path=CONFIG):
    path = Path(path)
    if path.is_symlink():
        raise ValueError('Direct receiver config must not be a symlink')
    cfg = json.loads(path.read_text(encoding='utf-8'))
    if (cfg.get('schema_version') != 1 or cfg.get('device') != 'pc'
            or type(cfg.get('enabled')) is not bool
            or cfg.get('slack', {}).get('channel_id') != CHANNEL
            or channel_ownership.owner(CHANNEL) != 'pc'
            or not re.fullmatch('[0-9a-f]{40}', cfg.get('source_revision', ''))
            or not re.fullmatch('[0-9a-f]{16}', cfg.get('expected_fingerprint', ''))):
        raise ValueError('Explicit PC identity, writing channel, source, and enable flag required')
    if timestamp(cfg['cutover_at']) <= 0:
        raise ValueError('A real positive cutover timestamp is required')
    # This service owns one state directory. Never accept another host's DB path.
    state = Path(cfg['state_directory']).resolve()
    allowed = (ROOT / 'device-setup/local/pc-direct').resolve()
    if not state.is_relative_to(allowed) or state == allowed:
        raise ValueError('Use a separate PC direct state generation inside local/pc-direct')
    if 'start_thread_allowlist' in cfg:
        if not isinstance(cfg['start_thread_allowlist'], list):
            raise ValueError('Thread allowlist must be an explicit list')
        for parent in cfg['start_thread_allowlist']: timestamp(parent)
    return cfg


def release_receipt(cfg):
    path = Path(cfg['mac_release_receipt'])
    if path.is_symlink():
        raise ValueError('Mac release receipt must not be a symlink')
    receipt = json.loads(path.read_text(encoding='utf-8'))
    if (receipt.get('device') != 'mac' or receipt.get('channel_id') != CHANNEL
            or receipt.get('common_source_revision') != cfg['source_revision']
            or receipt.get('cutover_at') != cfg['cutover_at']
            or receipt.get('new_intake_disabled') is not True
            or receipt.get('new_starts_disabled') is not True
            or not re.fullmatch('[0-9a-f]{16}', receipt.get('device_fingerprint', ''))
            or not isinstance(receipt.get('held_threads'), list)):
        raise ValueError('Verified Mac intake/start release at this exact cutover is required')
    for parent in receipt['held_threads']: timestamp(parent)
    return receipt


def doctor(cfg, slack):
    info = pc_dispatch.readiness(ROOT)
    if info['id'] != cfg['expected_fingerprint'] or info['revision'] != cfg['source_revision']:
        raise ValueError('Local PC fingerprint/source does not match the enrollment')
    verified = slack.verify_connection()
    # Reads only. A bot-token failure must not be mistaken for working thread intake.
    rows = slack.call('conversations.history', {'limit': 15}).get('messages', [])
    probe = next((r for r in rows if r.get('subtype') in (None, 'bot_message') and r.get('ts')), None)
    if not probe:
        raise ValueError('A known channel message is needed to verify thread-read permissions')
    slack.pages('conversations.replies', 'messages', ts=probe.get('thread_ts') or probe['ts'])
    return {**info, 'channel_id': verified['channel_id'], 'bot_user_id': verified['bot_user_id'],
            'slack_read_verified': True, 'slack_write_verified': False,
            'mac_handoff_verified': False, 'live_writing_verified': False,
            'note': 'Doctor is read-only; handoff and a live PC reply/model run are separate checks.'}


def route_for(cfg, verified):
    route = {'label': '원고작성', 'orchestrator': 'codex_headless',
             'conversation_mode': 'slack_thread', 'scheduling': 'thread_fifo',
             'instruction_senders': 'channel_members',
             'slack': {**cfg['slack'], 'bot_user_id': verified['bot_user_id']},
             'codex': {'codex_path': shutil.which('codex'), 'sandbox_mode': 'workspace-write',
                       'network_access': True, 'parallel': None,
                       'memory_gate': False, 'resource_gate': True},
             'browsing': {'provider': 'chatgpt_work_cloud', 'local_fallback': True}}
    if 'start_thread_allowlist' in cfg:
        route['start_thread_allowlist'] = cfg['start_thread_allowlist']
    return route


def tick(cfg, store, slack, verified, now=None):
    if not cfg['enabled']:
        return {'state': 'disabled'}
    if channel_ownership.local_device() != 'pc':
        raise ValueError('Only the actual WSL2 PC can receive this channel')
    receipt = release_receipt(cfg)
    if pc_dispatch.revision(ROOT) != cfg['source_revision']:
        raise ValueError('Source changed; preserve the queue and reconcile before starting')
    now = time.time() if now is None else now
    if timestamp(cfg['cutover_at']) > now:
        raise ValueError('Cutover is in the future')
    with store.db:
        old = store.get_meta('direct_cutover')
        if old and old != cfg['cutover_at']:
            raise ValueError('Existing PC state belongs to another cutover')
        store.set_meta('direct_cutover', cfg['cutover_at'])
        if store.get_meta('start') is None:
            store.set_meta('start', cfg['cutover_at'])
            store.set_meta('cursor', cfg['cutover_at'])
    route = route_for(cfg, verified)
    # Keep old/uncertain threads on hold even if a new parent arrives with their ID.
    route['held_threads'] = {p: 'Mac legacy ownership not released' for p in receipt['held_threads']}
    last_poll = float(store.get_meta('last_poll') or 0)
    retry_at = float(store.get_meta('direct_retry_at') or 0)
    if now >= retry_at and now - last_poll >= 60:
        try:
            poll(store, slack, verified['bot_user_id'], label='PC 원고작성', event_prefix='pc-direct',
                 sender_policy='channel_members', members_since=cfg['cutover_at'])
        except RuntimeError as error:
            reason = str(error)
            retry = reason.removeprefix('Slack 호출 제한. Retry-After=')
            if retry == reason or not retry.isdigit(): raise
            with store.db: store.set_meta('direct_retry_at', str(now + max(1, int(retry))))
    for raw in store.db.execute("SELECT ts,parent FROM messages WHERE state='queued'").fetchall():
        if timestamp(raw['parent']) <= timestamp(cfg['cutover_at']) or raw['parent'] in route['held_threads']:
            store.change(raw['ts'], state='pc_legacy_hold')
            slack.post('pc-direct:legacy-hold:' + raw['ts'],
                       '기존 맥북 담당 스레드입니다. 이전 실행·결과·인계를 확인할 때까지 PC에서 중복 실행하지 않습니다.', raw['parent'])
    # Call the existing runner directly; never invoke the old Mac RPC adapter.
    result = headless_codex.advance(store, slack, route, None, ROOT, float('inf'), ide_bridge)
    return {**result, 'device': 'pc', 'intake': 'direct_slack'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('doctor', 'run', 'once', 'status'))
    parser.add_argument('--config', type=Path, default=CONFIG)
    args = parser.parse_args()
    cfg = load_config(args.config)
    state = Path(cfg['state_directory'])
    if args.mode == 'status':
        # Do not create a DB or call Slack just to show enrollment status.
        print(json.dumps({'device': 'pc', 'enabled': cfg['enabled'], 'source_revision': cfg['source_revision'],
                          'state_exists': (state / 'inbox.sqlite3').exists()}))
        return
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state / 'receiver.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        slack = DirectSlack(cfg['slack'], state / 'outbox.sqlite3')
        store = None
        try:
            verified = doctor(cfg, slack)
            if args.mode == 'doctor':
                print(json.dumps(verified)); return
            if not cfg['enabled']:
                print(json.dumps({'state': 'disabled'})); return
            release_receipt(cfg)
            store = Store(state)
            while True:
                print(json.dumps(tick(cfg, store, slack, verified), ensure_ascii=False), flush=True)
                if args.mode == 'once': break
                time.sleep(5)
        finally:
            if store: store.close()
            slack.close()


if __name__ == '__main__':
    main()
