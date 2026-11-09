"""Daily reporting clock and configuration. No installation on import."""
from datetime import datetime
import json
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

from notion_gateway import Gateway, CLIENT_PROPERTIES, WORK_PROPERTIES, relation, same_id
from service import Service
from shared import shared_module
from state import State


HERE = Path(__file__).resolve().parent


def load_config(path):
    config = json.loads(Path(path).read_text())
    if not isinstance(config, dict):
        raise ValueError('설정은 JSON 객체여야 합니다.')
    for key in ('work_source_id', 'client_source_id'):
        value = config.get(key)
        if value is not None:
            try: UUID(value)
            except (ValueError, TypeError, AttributeError):
                raise ValueError('설정 ID 오류: ' + key) from None
    if not config.get('work_source_id'):
        raise ValueError('업무DB 설정이 필요합니다.')
    report = config.get('report', {})
    if type(report.get('enabled', False)) is not bool:
        raise ValueError('보고 enabled는 true/false여야 합니다.')
    if type(config.get('schedule', {}).get('enabled', False)) is not bool:
        raise ValueError('일정 enabled는 true/false여야 합니다.')
    for key, default, maximum in (('hour', 9, 23), ('minute', 0, 59)):
        value = report.get(key, default)
        if type(value) is not int or not 0 <= value <= maximum:
            raise ValueError('보고 시각 설정 오류: ' + key)
    return config


def components(config, state_dir, use_slack=False):
    state = State(state_dir)
    gateway = Gateway(config)
    slack = shared_module('slack_api').Slack(config['slack'], state.directory / 'slack-outbox.sqlite3') if use_slack else None
    return Service(gateway, state, slack)


def doctor(service, check_slack=False):
    checks = {}
    for label, action in (
        ('업무DB', service.gateway.validate_base),
        ('클라이언트DB', lambda: service.gateway.schema(service.gateway.clients) if service.gateway.clients else (_ for _ in ()).throw(ValueError('클라이언트 DB 미연결'))),
        ('고객목록', service.gateway.customers),
    ):
        try:
            result = action()
            checks[label] = {'ok': True}
            if label == '고객목록':
                checks[label]['production_clients'] = sum(not c['properties'].get('테스트용') for c in result)
        except (ValueError, RuntimeError) as exc:
            checks[label] = {'ok': False, 'error': str(exc)}
    if checks['업무DB']['ok'] and checks['클라이언트DB']['ok']:
        try:
            for source, properties in ((service.gateway.source, {**WORK_PROPERTIES, '클라이언트 연결': relation(service.gateway.clients)}),
                                       (service.gateway.clients, {**CLIENT_PROPERTIES, '업무 연결': relation(service.gateway.source)})):
                existing = service.gateway.schema(source)['properties']
                for name, definition in properties.items():
                    expected = next(iter(definition))
                    if existing.get(name, {}).get('type') != expected:
                        raise ValueError('스케줄 속성 미연결: ' + name)
                    if expected == 'relation' and not same_id(existing[name]['relation'].get('data_source_id'), definition['relation']['data_source_id']):
                        raise ValueError('스케줄 관계 대상 불일치: ' + name)
            checks['스케줄속성'] = {'ok': True}
        except (ValueError, RuntimeError) as exc:
            checks['스케줄속성'] = {'ok': False, 'error': str(exc)}
    if check_slack:
        try:
            checks['Slack'] = {'ok': True, **service.slack.verify_connection()}
        except (ValueError, RuntimeError) as exc:
            checks['Slack'] = {'ok': False, 'error': str(exc)}
    return {'ok': all(c['ok'] for c in checks.values()), 'checks': checks}


def run_once(service, report_config, now=None):
    """One tick; one report/day, bounded retries, no backlog flood on restart."""
    if not report_config.get('enabled', False): return {'status': 'disabled'}
    now = (now or datetime.now(ZoneInfo('Asia/Seoul'))).astimezone(ZoneInfo('Asia/Seoul'))
    if (now.hour, now.minute) < (report_config.get('hour', 9), report_config.get('minute', 0)):
        return {'status': 'before_report_time'}
    if service.slack is None: raise ValueError('예약 보고에 Slack 연결이 필요합니다.')
    key = 'tick:' + service.slack.channel_id + ':' + now.date().isoformat()
    with service.state.lock():
        previous = service.state.read(key) or {'attempts': 0}
        if previous.get('status') == 'sent': return {'status': 'already_sent'}
        if previous['attempts'] >= 3: return {'status': 'retry_limit', 'error': previous.get('error')}
        if previous.get('last_attempt') and (now-datetime.fromisoformat(previous['last_attempt'])).total_seconds() < 600:
            return {'status': 'retry_delay'}
        previous.update(attempts=previous['attempts']+1, last_attempt=now.isoformat(), status='attempting')
        service.state.save(key, previous)
        try:
            result = service._report(now.date(), True, False)
            previous['status'] = 'sent'
            previous['message_count'] = len(result['sent'])
        except (ValueError, RuntimeError) as exc:
            previous.update(status='failed', error=str(exc))
        service.state.save(key, previous)
        return previous


def tick(service, config, now=None):
    result = {}
    if config.get('schedule', {}).get('enabled', False):
        result['sync'] = service.sync(now=now)
    result['report'] = run_once(service, config.get('report', {}), now)
    return result
