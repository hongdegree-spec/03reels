"""Opt-in, pinned GitHub source for selected Slack threads; host state stays local."""
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import subprocess
import sys

REPOSITORY = 'https://github.com/hongdegree-spec/03reels.git'
CONFIG = 'device-setup/local/slack-github-source.json'


def _command(args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=15)
    if result.returncode:
        raise ValueError('GitHub 소스 검증 실패; 원본 코드로 우회하지 않습니다.')
    return result.stdout.strip()


def resolve(root, route, row):
    """Never changes queues, conversations, a running checkout, or a remote ref."""
    root = Path(root).resolve()
    config = root / CONFIG
    if not config.exists():
        return None
    if config.is_symlink():
        raise ValueError('GitHub 소스 설정의 심볼릭 링크를 허용하지 않습니다.')
    value = json.loads(config.read_text(encoding='utf-8'))
    if value.get('schema_version') != 1:
        raise ValueError('GitHub 소스 설정 버전을 확인하세요.')
    key = route.get('slack', {}).get('channel_id', '') + ':' + str(row['parent'])
    binding = value.get('bindings', {}).get(key)
    if not binding or binding.get('enabled') is not True:
        return None
    try:
        # Previously accepted work and its continuations keep the prior source.
        if Decimal(str(row['ts'])) <= Decimal(binding['activated_after']):
            return None
    except (InvalidOperation, KeyError, TypeError):
        raise ValueError('GitHub 소스 적용 시각을 확인하세요.') from None
    if (binding.get('repository') != REPOSITORY
            or not re.fullmatch(r'[a-f0-9]{40}', binding.get('commit', ''))
            or not re.fullmatch(r'[a-f0-9]{64}', binding.get('manifest_sha256', ''))):
        raise ValueError('허용된 GitHub 저장소·고정 버전이 아닙니다.')
    raw = Path(binding.get('checkout', ''))
    checkout = raw.resolve()
    allowed = (root / 'device-setup/local/git-runs').resolve()
    if raw.is_symlink() or not checkout.is_relative_to(allowed) or checkout == allowed:
        raise ValueError('GitHub 전용 소스 폴더가 아닙니다.')
    if _command(['git', '-C', str(checkout), 'rev-parse', 'HEAD']) != binding['commit']:
        raise ValueError('GitHub 소스 커밋이 고정 버전과 다릅니다.')
    if _command(['git', '-C', str(checkout), 'remote', 'get-url', 'origin']) != REPOSITORY:
        raise ValueError('GitHub 소스 원격 저장소가 다릅니다.')
    if _command(['git', '-C', str(checkout), 'status', '--porcelain']):
        raise ValueError('GitHub 소스의 변경사항을 보존하고 시작을 보류합니다.')
    report = json.loads(_command([sys.executable, '-B', str(root / 'device-setup/verify_source.py'),
        str(checkout), '--expected-manifest', binding['manifest_sha256'], '--strict']))
    if report.get('verified') is not True or report.get('manifest_sha256') != binding['manifest_sha256']:
        raise ValueError('GitHub 소스 파일 검증이 확인되지 않았습니다.')
    return {**binding, 'checkout': str(checkout), 'channel_parent': key,
            'host_data_root': str(root)}


def instructions(source):
    return ('\nGitHub 연결 실행: 이 Slack 스레드의 코드·공통 가이드·검증기는 아래 고정 소스에서 실행합니다. '
            'GitHub가 실행 서버가 되는 것은 아니며 맥북에서 이 체크아웃의 실제 진입점을 호출합니다. '
            '기존 담당 대화·운영 접수·큐·인증은 유지합니다. 원문·고객 자료·실행 결과는 '
            'host_data_root의 작업별 폴더에 보존하고, 검증된 소스 폴더 안에는 쓰지 마세요. '
            '스크립트는 checkout 아래 절대 경로로 실행하고 실제 모듈 경로·커밋·검사 결과를 남기세요. '
            '출처·원문·승인·내용 검수·최신 페이지 재조회 기준은 동일하게 적용합니다. '
            '코드 검증 실패를 기존 원본 코드 실행으로 조용히 대체하지 마세요.\n'
            + json.dumps(source, ensure_ascii=False) + '\n')
