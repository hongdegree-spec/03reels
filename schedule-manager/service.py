"""Coordinate registration, progress summaries, and durable daily reports."""
from datetime import datetime
from zoneinfo import ZoneInfo

from notion_gateway import encode, rich, WORK_FIELDS
from planner import build_plan
from shared import shared_module
from state import digest
from summary import period_id, summarize, summary_values, render_report, split_report, production_period
from work_overview import overview, render_overview


def customer_input(customer, first_number):
    p = customer['properties']
    return {'client': p['클라이언트명'], 'count': p['월 진행 수량'],
            'start': p['계약 시작일'], 'end': p['계약 마감일'],
            'writing': p['원고작성일'], 'filming': p['촬영일'],
            'first_upload': p['첫 업로드 가능일'], 'first_number': first_number}


def registration_plan(customer, preview, source):
    period = period_id(customer['id'], preview['start'], preview['end'])
    videos = []
    for reel in preview['reels']:
        registration_key = digest([period, reel['number']])
        def payload(title, deadline, position, parent=False):
            values = {'작업명': encode('title', title),
                      '클라이언트': encode('select', preview['client']),
                      '클라이언트 연결': encode('relation', [customer['id']]),
                      '작업 상태': encode('select', '대기'),
                      '마감일': encode('date', deadline),
                      '계약기간 ID': encode('rich_text', period),
                      '일정 생성 키': encode('rich_text', registration_key + ':' + str(position)),
                      '계약 시작일': encode('date', preview['start']),
                      '계약 마감일': encode('date', preview['end']),
                      '기간 목표 수량': encode('number', preview['count']),
                      '일정 규칙': encode('rich_text', 'v1:max-gap-' + str(preview['max_gap_days'])),
                      '스케줄 테스트': encode('checkbox', bool(customer['properties'].get('테스트용')))}
            if parent: values['상위 항목'] = encode('relation', ['$parent_id'])
            return {'parent': {'type': 'data_source_id', 'data_source_id': source},
                    'properties': values, 'children': []}
        videos.append({'number': reel['number'], 'registration_key': registration_key,
                       'parent': payload(reel['title'], reel['deadline'], 0),
                       'children': [payload(t['title'], t['deadline'], i+1, True) for i, t in enumerate(reel['tasks'])]})
    return {'client': preview['client'], 'period': period, 'videos': videos, 'collaboration': {}}


class Service:
    def __init__(self, gateway, state, slack=None):
        self.gateway, self.state, self.slack = gateway, state, slack

    def prepare(self, client_id):
        customer = self.gateway.customer(client_id)
        p = customer['properties']
        production_period(p)
        period = period_id(client_id, p['계약 시작일'], p['계약 마감일'])
        key = 'plan:' + period
        saved = self.state.read(key)
        if saved:
            request = customer_input(customer, saved['preview']['reels'][0]['number'])
            if digest(request) != saved['input_digest']:
                raise ValueError('기간의 작업 입력이 변경됐습니다. 기존 계획을 덮어쓰지 않습니다.')
            return customer, saved
        rows = self.gateway.work(client_id)
        if any(r['properties'].get('계약기간 ID') == period for r in rows):
            raise ValueError('이미 이 기간의 원격 작업이 있습니다. 로컬 계획 복구가 필요합니다.')
        request = customer_input(customer, self.gateway.next_number(p['클라이언트명']))
        preview = build_plan(request)
        if preview['warnings']:
            raise ValueError('실제 등록 전 일정 확인 필요: ' + ' / '.join(preview['warnings']))
        saved = {'input_digest': digest(request), 'preview': preview,
                 'registration': registration_plan(customer, preview, self.gateway.source)}
        return customer, saved

    def preview(self, client_id):
        with self.state.lock():
            return self.prepare(client_id)[1]['preview']

    def apply(self, client_id):
        with self.state.lock():
            customer, saved = self.prepare(client_id)
            plan = saved['registration']
            self.state.save('plan:' + plan['period'], saved)
            checkpoint_key = 'registration:' + plan['period']
            receipt_key = 'receipt:' + plan['period']
            receipt = self.state.read(receipt_key)
            if receipt:
                summary = summarize(customer, self.gateway.work(client_id),
                                    datetime.now(ZoneInfo('Asia/Seoul')).date())
                if summary['registered'] != saved['preview']['count'] or any('네 제작 단계' in issue for issue in summary['issues']):
                    raise ValueError('기존 등록 작업의 수량 또는 단계가 변경됐습니다.')
                return {**receipt, 'reused': True}
            # Recheck human input before any create. The local lock cannot lock Notion.
            current = self.gateway.customer(client_id)
            if current['edited'] != customer['edited']:
                raise ValueError('릴스 생성 전 고객 입력이 변경됐습니다.')
            self.gateway.ensure_client_option(customer['properties']['클라이언트명'])
            execute = shared_module('registration_executor').execute_registration
            receipt = execute(plan, self.state.read(checkpoint_key) or {},
                              lambda value: self.state.save(checkpoint_key, value),
                              self.gateway.find, self.gateway.create, self.gateway.verify)
            summary = summarize(customer, self.gateway.work(client_id),
                                datetime.now(ZoneInfo('Asia/Seoul')).date())
            if summary['registered'] != saved['preview']['count'] or any('네 제작 단계' in issue for issue in summary['issues']):
                raise ValueError('생성 후 전체 수량·관계 검증 실패입니다.')
            self.state.save(receipt_key, receipt)
            return {**receipt, 'reused': False}

    def report(self, today, send=False, include_tests=False, revision=0):
        if type(revision) is not int or revision < 0:
            raise ValueError('보고 정정 번호는 0 이상의 정수여야 합니다.')
        with self.state.lock():
            return self._report(today, send, include_tests, revision)

    def sync(self, include_tests=False, now=None):
        """Generate sets for newly registered/renewed clients; skip unchanged input."""
        now = now or datetime.now(ZoneInfo('Asia/Seoul'))
        results = []
        for customer in self.gateway.customers():
            if customer['properties'].get('테스트용') and not include_tests: continue
            key = 'sync:' + customer['id']
            request = customer_input(customer, 1)
            request.pop('first_number')
            signature = digest(request)
            with self.state.lock():
                previous = self.state.read(key) or {}
                if previous.get('signature') == signature:
                    if previous.get('status') == 'synced':
                        results.append({'client_id': customer['id'], 'status': 'unchanged'})
                        continue
                    if previous.get('attempts', 0) >= 3:
                        results.append({'client_id': customer['id'], 'status': 'retry_limit', 'error': previous.get('error')})
                        continue
                    if previous.get('last_attempt') and (now-datetime.fromisoformat(previous['last_attempt'])).total_seconds() < 600:
                        results.append({'client_id': customer['id'], 'status': 'retry_delay'})
                        continue
                else:
                    previous = {'signature': signature, 'attempts': 0}
                previous.update(attempts=previous['attempts']+1, last_attempt=now.isoformat(), status='attempting')
                self.state.save(key, previous)
            try:
                receipt = self.apply(customer['id'])
                previous.update(status='synced', reused=receipt['reused'])
            except (ValueError, RuntimeError) as exc:
                previous.update(status='failed', error=str(exc))
            with self.state.lock(): self.state.save(key, previous)
            results.append({'client_id': customer['id'], **previous})
        return results

    def _report(self, today, send, include_tests, revision=0):
        if send and self.slack is None:
            raise ValueError('Slack 연결이 필요합니다.')
        channel = self.slack.channel_id if self.slack else 'preview'
        key = f'report:{channel}:{today}:tests={include_tests}'
        if revision: key += ':revision=' + str(revision)
        saved = self.state.read(key) if send else None
        if not saved:
            summaries, failures = [], []
            extra = None
            try:
                customers = self.gateway.customers()
            except (ValueError, RuntimeError) as exc:
                customers = []
                failures.append({'client': '전체 클라이언트', 'error': str(exc)})
            for customer in customers:
                if customer['properties'].get('테스트용') and not include_tests: continue
                try:
                    s = summarize(customer, self.gateway.work(customer['id']), today)
                    if send:
                        stamp = datetime.now(ZoneInfo('Asia/Seoul')).replace(second=0, microsecond=0).isoformat(timespec='minutes')
                        self.gateway.update_summary(customer, summary_values(s, stamp))
                    summaries.append(s)
                except (ValueError, RuntimeError) as exc:
                    failures.append({'client': customer['properties'].get('클라이언트명', customer['id']), 'error': str(exc)})
            if not any(f['client'] == '전체 클라이언트' for f in failures):
                try:
                    extra = overview(self.gateway.all_work(), customers, today, include_tests)
                except (ValueError, RuntimeError) as exc:
                    failures.append({'client': '기존·추가 업무', 'error': str(exc)})
            text = render_report(summaries, today, failures, include_tests)
            extra_text = render_overview(extra) if extra else ''
            if extra_text:
                text = text.replace('등록된 운영 클라이언트 없음', '월 계약 등록 고객 없음')
                text += '\n\n' + extra_text
            if revision: text = f'[정정 보고 {revision}]\n' + text
            saved = {'text': text, 'chunks': split_report(text), 'summaries': summaries, 'overview': extra, 'failures': failures, 'sent': []}
            if send: self.state.save(key, saved)
        if send:
            parent = saved['sent'][0]['ts'] if saved['sent'] else ''
            for i, chunk in enumerate(saved['chunks']):
                if i < len(saved['sent']): continue
                result = self.slack.post(key + ':' + str(i), chunk, parent if i else '')
                if not i: parent = result['ts']
                saved['sent'].append(result)
                self.state.save(key, saved)
        return saved
