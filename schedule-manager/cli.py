"""Print a local schedule preview from a JSON file."""
import argparse
import json
from pathlib import Path
import sys

from planner import build_plan, format_plan


def main():
    commands = {'setup', 'connect', 'register', 'plan', 'apply', 'sync', 'report', 'overview', 'task-plan', 'task-apply', 'doctor', 'run'}
    if len(sys.argv) > 1 and sys.argv[1] in commands:
        return connected_main()
    parser = argparse.ArgumentParser(description='릴스 일정 로컬 미리보기 (외부 변경 없음)')
    parser.add_argument('input', type=Path, help='계약·작업 날짜가 담긴 JSON 파일')
    parser.add_argument('--json', action='store_true', help='상위·하위 일정 구조를 JSON으로 출력')
    args = parser.parse_args()
    try:
        request = json.loads(args.input.read_text(encoding='utf-8'))
        plan = build_plan(request)
    except (OSError, UnicodeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(plan, ensure_ascii=False, indent=2) if args.json else format_plan(plan))


def connected_main():
    from planner import parse_date
    from runtime import HERE, load_config, components, doctor, tick
    from datetime import datetime
    from zoneinfo import ZoneInfo
    parser = argparse.ArgumentParser(description='노션 릴스 일정과 Slack 보고')
    parser.add_argument('command', choices=['setup', 'connect', 'register', 'plan', 'apply', 'sync', 'report', 'overview', 'task-plan', 'task-apply', 'doctor', 'run'])
    parser.add_argument('--config', type=Path, default=HERE / 'config.json')
    parser.add_argument('--state-dir', type=Path, default=HERE / 'state')
    parser.add_argument('--input', type=Path)
    parser.add_argument('--client-id')
    parser.add_argument('--parent-id')
    parser.add_argument('--today', help='보고 미리보기·시험 날짜 YYYY-MM-DD')
    parser.add_argument('--send', action='store_true', help='실제 Slack 보고 전송')
    parser.add_argument('--test-client', action='store_true', help='운영 보고에서 제외할 가상 시험 고객')
    parser.add_argument('--include-tests', action='store_true', help='테스트 고객 포함 보고')
    parser.add_argument('--slack', action='store_true', help='doctor에서 Slack 연결도 확인')
    parser.add_argument('--revision', type=int, default=0, help='명시적 정정 보고 번호 (기본 0)')
    parser.add_argument('--json', action='store_true', help='조회 결과를 구조화된 JSON으로 출력')
    args = parser.parse_args()
    service = None
    try:
        config = load_config(args.config)
        if args.command == 'task-plan':
            if not args.input or args.send:
                raise ValueError('task-plan은 --input을 사용하는 읽기 전용 미리보기입니다.')
            from adhoc import task_plan
            print(json.dumps(task_plan(json.loads(args.input.read_text()), config['work_source_id']), ensure_ascii=False, indent=2))
            return
        if args.command == 'overview':
            if args.send:
                raise ValueError('overview는 읽기 전용입니다. 전송은 report 경로를 사용하세요.')
            from notion_gateway import Gateway
            from work_overview import overview, render_overview
            gateway = Gateway(config)
            today = parse_date(args.today, '조회일') if args.today else datetime.now(ZoneInfo('Asia/Seoul')).date()
            value = overview(gateway.all_work(), gateway.customers(), today, args.include_tests)
            print(json.dumps(value, ensure_ascii=False, indent=2) if args.json else render_overview(value) or '기존·추가 미완료 업무 없음')
            return
        use_slack = (args.command == 'report' and args.send) or (args.command == 'doctor' and args.slack) or (args.command == 'run' and config.get('report', {}).get('enabled'))
        service = components(config, args.state_dir, use_slack)
        if args.command == 'setup':
            if not args.parent_id: raise ValueError('--parent-id가 필요합니다.')
            with service.state.lock(): result = service.gateway.setup_clients(args.parent_id, service.state)
            config.update(client_source_id=result['client_source_id'], client_database_id=result['database_id'])
            from state import State
            # Write config atomically using the same durable writer, then replace.
            storage = State(args.config.parent)
            storage.save('config-update', config)
            storage.path('config-update').replace(args.config)
        elif args.command == 'task-apply':
            if not args.input:
                raise ValueError('--input JSON 파일이 필요합니다.')
            from adhoc import register_tasks
            result = register_tasks(json.loads(args.input.read_text()), service.gateway, service.state)
        elif args.command == 'connect':
            with service.state.lock(): result = service.gateway.connect()
        elif args.command == 'register':
            if not args.input: raise ValueError('--input JSON 파일이 필요합니다.')
            with service.state.lock():
                result = service.gateway.register_customer(json.loads(args.input.read_text()), service.state, args.test_client)
        elif args.command in ('plan', 'apply'):
            if not args.client_id: raise ValueError('--client-id가 필요합니다.')
            result = service.preview(args.client_id) if args.command == 'plan' else service.apply(args.client_id)
        elif args.command == 'sync':
            result = service.sync(args.include_tests)
        elif args.command == 'report':
            today = parse_date(args.today, '보고일') if args.today else datetime.now(ZoneInfo('Asia/Seoul')).date()
            result = service.report(today, args.send, args.include_tests, args.revision)
            print(result['text'])
            if args.send: print(json.dumps({'sent': result['sent'], 'failures': result['failures']}, ensure_ascii=False))
            return
        elif args.command == 'doctor':
            result = doctor(service, args.slack)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            if not result['ok']: raise SystemExit(1)
            return
        else:
            result = tick(service, config)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, UnicodeError, ValueError, RuntimeError, KeyError) as exc:
        parser.error(str(exc))
    finally:
        if service and service.slack: service.slack.close()


if __name__ == '__main__':
    main()
