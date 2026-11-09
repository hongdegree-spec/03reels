"""Route owner requests in the writing channel to scoped writing or development."""
import re

from slack_dev import CodexRunner, ROOT


def explicit_kind(text):
    first = text.strip().splitlines()[0] if text.strip() else ''
    if first.startswith(('>', '```')): return None
    if re.match(r'^(?:원고|원고작성)\s*[:：]', first):
        return 'writing'
    if re.match(r'^(?:개발(?:\s*(?:요청|지시|모드))?|코드\s*수정)(?:\s*[:：]|\s*$)', first):
        return 'development'
    # Only the owner's first instruction line is inspected, never attached source data.
    project = r'(?:03reels|03\s*릴스|schedule-manager|content-pipeline|auto-dev-agent|reel-writer|reference-collector|script-extractor)'
    if re.search(project, first, re.I) and re.search(r'개발|코드\s*수정|버그\s*수정|구현', first):
        return 'development'
    if (re.search(r'개발\s*(?:규칙|지침)|(?:실행기|호스트|코드)\s*(?:로직|설정|수정)|코덱스\s*(?:채팅|히스토리)|채팅창.*히스토리', first)
            and re.search(r'적용|반영|수정|고쳐|개발(?:해|하|진행)|구현|연결', first)):
        return 'development'
    return None


class ChannelRunner:
    def __init__(self, writing_factory, development_factory=CodexRunner):
        self.writing_factory = writing_factory
        self.development_factory = development_factory

    def config_for(self, store, message, cfg):
        if type(cfg.get('development_enabled', False)) is not bool:
            raise ValueError('development_enabled는 boolean이어야 합니다.')
        key = 'channel_message_kind:' + message['ts']
        kind = store.get_meta(key)
        if not kind:
            kind = explicit_kind(message['text']) or store.get_meta('channel_active_kind:' + message['parent']) or 'writing'
            with store.db:
                store.set_meta(key, kind)
        if kind not in ('writing', 'development'):
            raise ValueError('알 수 없는 채널 작업 경로입니다.')
        result = {**cfg, 'task_kind': kind, 'label': '개발' if kind == 'development' else cfg.get('label', '원고작성')}
        if kind == 'development':
            result['max_prompt_chars'] = min(cfg['max_prompt_chars'], 60000)
        return result

    def run(self, store, message, cfg, progress):
        cfg = self.config_for(store, message, cfg)
        kind = cfg['task_kind']
        if kind == 'development':
            if not cfg.get('development_enabled', False):
                raise ValueError('이 채널의 프로젝트 개발이 허용되지 않았습니다.')
            workspace = (ROOT / 'content-pipeline' / cfg.get('workspace', '..')).resolve()
            if workspace != ROOT:
                raise ValueError('개발 작업폴더는 03reels만 허용합니다.')
        parent = message['parent']
        active_key = 'channel_active_kind:' + parent
        active = store.get_meta(active_key) or 'writing'
        # Keep separate sessions when an existing writing thread switches to development.
        # Resuming a development session as writing would retain irrelevant tool history.
        with store.db:
            store.set_meta('channel_session:' + active + ':' + parent, store.thread(parent)['session'] or '')
            if active != kind:
                restored = store.get_meta('channel_session:' + kind + ':' + parent) or ''
                if restored and not re.fullmatch(r'[0-9a-f-]{36}', restored):
                    raise ValueError('저장된 Codex 대화 ID 형식 오류')
                store.db.execute('UPDATE threads SET session=? WHERE parent=?', (restored, parent))
            store.set_meta(active_key, kind)
        try:
            runner = self.development_factory() if kind == 'development' else self.writing_factory()
            return runner.run(store, message, cfg, progress)
        finally:
            with store.db:
                store.set_meta('channel_session:' + kind + ':' + parent, store.thread(parent)['session'] or '')
