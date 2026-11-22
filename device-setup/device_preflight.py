"""Read-only Mac/WSL2 diagnostics. Optional fixture smoke never starts operations.

No listener, network request, login, device registration, screen manipulation,
queue repair, heartbeat publication, model, customer input or external return.
A local diagnostic sample is NOT an authenticated worker heartbeat.
"""
from __future__ import annotations
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
BRANCH = 'codex/dynamic-device-dispatch-20261122'
SMOKE_MODULES = ('test_device_dispatch', 'test_direct_slack', 'test_pc_dispatch', 'test_pc_route')


def git_value(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True,
                                  stderr=subprocess.DEVNULL, timeout=10).strip()


def device_kind(system=None, release=None, wsl=None):
    system = platform.system() if system is None else system
    release = platform.release() if release is None else release
    wsl = bool(os.environ.get('WSL_DISTRO_NAME')) if wsl is None else wsl
    if system == 'Darwin':
        return 'mac'
    if system == 'Linux' and wsl and 'wsl2' in release.lower():
        return 'pc'
    return None


def connection_summary(operational_root):
    """Only whitelisted booleans/counts leave this function; no auth/endpoint values."""
    if operational_root is None:
        return {'inspection':'not_requested', 'approved_connection_verified':False}
    root = Path(operational_root)
    targets = {'bridge':'auto-dev-agent/ide-bridge-config.json',
               'old_pc_direct':'device-setup/local/pc-direct-config.json'}
    reports = {}
    for label, name in targets.items():
        path = root / name
        row = {'present':path.is_file()}
        if path.is_symlink():
            row['inspection'] = 'symlink_not_followed'
        elif path.is_file():
            try:
                if path.stat().st_size > 1024 * 1024:
                    raise ValueError('oversized')
                cfg = json.loads(path.read_text())
                if not isinstance(cfg, dict):
                    raise ValueError('shape')
                row['inspection'] = 'nonsecret_fields_only'
                row['enabled'] = cfg.get('enabled') is True
                if label == 'bridge':
                    dispatch = cfg.get('device_dispatch')
                    remote = cfg.get('pc_remote')
                    row.update(dispatch_config_present=isinstance(dispatch, dict),
                               pc_remote_present=isinstance(remote, dict),
                               pc_remote_enabled=isinstance(remote, dict) and remote.get('enabled') is True)
                    if isinstance(dispatch, dict):
                        row.update(dispatch_enabled=dispatch.get('enabled') is True,
                                   migration_verified=dispatch.get('migration_verified') is True,
                                   registry_count=len(dispatch.get('devices', {})) if isinstance(dispatch.get('devices'),dict) else 0,
                                   profile_count=len(dispatch.get('profiles', {})) if isinstance(dispatch.get('profiles'),dict) else 0)
                # Neither endpoint names nor device/account identifiers are exported.
            except (OSError, ValueError, TypeError):
                row['inspection'] = 'unreadable_or_invalid'
        reports[label] = row
    return {'inspection':'existing_repository_config_status_only', 'files':reports,
            'approved_connection_verified':False, 'network_probe_attempted':False,
            'note':'Config presence cannot prove a live authenticated adapter; no credentials, SSH/VPN or ports were inspected or enabled.'}


def journal_summary(path):
    """Read a snapshot without write/repair. Refuse WAL to avoid ignoring live data.

    This is a known-reservation count, never proof that external jobs are absent.
    Only state/screen/weight are projected; prompts/accounts/customer fields are not read.
    """
    path = Path(path)
    base = {'present':path.is_file(), 'external_activity_verified':False,
            'screen_state':'unknown', 'lock_state':'unknown', 'user_priority_state':'unknown',
            'screen_admission':False, 'background_admission':False}
    if path.is_symlink():
        return {**base, 'inspection':'symlink_not_followed'}
    if not path.is_file():
        return {**base, 'inspection':'no_local_journal', 'known_screen_reserved':0,
                'known_background_reserved':0, 'known_background_weight':0}
    if Path(str(path)+'-wal').exists():
        return {**base, 'inspection':'live_wal_requires_consistent_approved_snapshot'}
    try:
        uri = path.resolve().as_uri() + '?mode=ro&immutable=1'
        with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
            rows = db.execute("SELECT json_extract(job,'$.screen'),json_extract(job,'$.weight') FROM operations WHERE state='starting'").fetchall()
        if any(type(screen) is not int or screen not in (0,1) or type(weight) is not int or not 1 <= weight <= 4 for screen,weight in rows):
            raise ValueError('invalid reservation')
        screen = sum(r[0] for r in rows)
        return {**base, 'inspection':'readonly_snapshot', 'screen_state':'busy' if screen else 'unknown',
                'known_screen_reserved':screen,
                'known_background_reserved':sum(not r[0] for r in rows),
                'known_background_weight':sum(r[1] for r in rows if not r[0])}
    except (OSError, sqlite3.Error, ValueError):
        return {**base, 'inspection':'unreadable_or_invalid_snapshot'}


def dispatch_snapshot_summary(path):
    """Observe uncertainty/error counters only; never consume or alter a queue."""
    if path is None:
        return {'inspection':'not_requested','reconciliation_performed':False}
    path = Path(path)
    base = {'present':path.is_file(),'reconciliation_performed':False,
            'duplicate_or_late_receipt_correctness':'not_inferred_from_snapshot_counts'}
    if path.is_symlink():
        return {**base,'inspection':'symlink_not_followed'}
    if not path.is_file():
        return {**base,'inspection':'no_snapshot'}
    if Path(str(path)+'-wal').exists():
        return {**base,'inspection':'live_wal_requires_consistent_approved_snapshot'}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro&immutable=1',uri=True,timeout=2)) as db:
            states = dict(db.execute("SELECT CASE WHEN state IN ('queued','assigned','running','uncertain','finished','cancelled','stopped') THEN state ELSE 'unknown' END,count(*) FROM jobs GROUP BY 1"))
            deliveries = dict(db.execute("SELECT CASE WHEN state IN ('uncertain','delivered','superseded') THEN state ELSE 'unknown' END,count(*) FROM deliveries GROUP BY 1"))
            stops = dict(db.execute("SELECT CASE WHEN state IN ('pending','stopped') THEN state ELSE 'unknown' END,count(*) FROM stops GROUP BY 1"))
            errors = db.execute("SELECT count(*) FROM jobs WHERE json_extract(CASE WHEN json_valid(reason) THEN reason ELSE '{}' END,'$.reason') IN ('adapter_receipt_rejected_reconcile','original_destination_delivery_requires_reconcile') AND reason!=''").fetchone()[0]
        return {**base,'inspection':'readonly_snapshot','job_state_counts':states,
                'delivery_state_counts':deliveries,'stop_state_counts':stops,
                'recorded_adapter_or_return_errors':errors,
                'unconfirmed_work_rights':sum(states.get(state,0) for state in ('assigned','running','uncertain'))}
    except (OSError,sqlite3.Error,ValueError):
        return {**base,'inspection':'unreadable_or_invalid_snapshot'}


def source_summary(root, expected_revision):
    result = {'expected_revision':expected_revision, 'revision':None, 'clean':False,
              'pinned_version_verified':False, 'manifest_verified':False}
    try:
        revision = git_value(root, 'rev-parse', 'HEAD')
        if not re.fullmatch('[0-9a-f]{40}',revision):
            raise ValueError('revision')
        result.update(revision=revision, branch=git_value(root,'branch','--show-current'),
                      clean=not bool(git_value(root,'status','--porcelain')))
        result['pinned_version_verified'] = bool(expected_revision and revision == expected_revision and result['clean'])
        from verify_source import verify
        result['manifest_verified'] = verify(Path(root))['verified'] is True
    except (OSError, ValueError, subprocess.SubprocessError):
        result['inspection'] = 'source_or_manifest_not_verified'
    return result


def handoff_instruction(revision):
    if not isinstance(revision,str) or not re.fullmatch('[0-9a-f]{40}',revision):
        return None
    command = 'python3 -B device-setup/device_preflight.py --expected-device pc --expected-revision ' + revision + ' --smoke --handoff'
    return ('Windows 네이티브 Codex에서 hongdegree-spec/03reels PR #4의 '+BRANCH+' 커밋 '+revision+
            '을 WSL2의 별도 깨끗한 checkout으로 확인한 뒤 저장소 루트에서 `'+command+
            '`만 실행하고 JSON 결과를 이 대화로 반환하세요. 운영·기존 Slack/Pixel·고객·paused 작업·PR #3·화면은 건드리지 말고 포트/SSH/VPN/권한/비용을 새로 켜지 마세요. 내부 fixture 통과를 실제 Pixel UI 접수·실기기 양방향 연결 성공으로 보고하지 마세요.')


def diagnose(root=ROOT, expected_device=None, expected_revision=None, operational_root=None, worker_state=None, dispatch_state=None):
    now = time.time()
    device = device_kind()
    source = source_summary(root, expected_revision)
    policy = json.loads((Path(root)/'device-setup/assignment-policy.json').read_text())
    load = os.getloadavg()[0] / (os.cpu_count() or 1) if hasattr(os,'getloadavg') else None
    free = shutil.disk_usage(root).free / 2**30
    state = Path(worker_state) if worker_state else Path(root)/'device-setup/local/preflight-only'/('worker-'+str(device)+'.sqlite3')
    guards = journal_summary(state)
    identity_match = device is not None and (expected_device is None or device == expected_device)
    resources = {'load_ratio':round(load,3) if load is not None else None, 'disk_free_gib':round(free,2),
                 'cpu_load_limit':policy['load_max_ratio'], 'disk_min_gib':policy['disk_min_gib'],
                 'ram_gate':False, 'ram_observation':'not_collected_by_this_probe',
                 'existing_cpu_disk_gate_passed':load is not None and load <= policy['load_max_ratio'] and free >= policy['disk_min_gib']}
    return {
        'schema_version':1, 'mode':'readonly_preflight',
        'observed_at':datetime.fromtimestamp(now,timezone.utc).isoformat(),
        'device':{'kind':device, 'expected':expected_device, 'matches_expected':identity_match,
                  'fingerprint':hashlib.sha256(socket.gethostname().encode()).hexdigest()[:16],
                  'system':platform.system(), 'wsl2':device == 'pc',
                  'approval_identity_verified':False},
        'versions':{'python':platform.python_version(), 'sqlite':sqlite3.sqlite_version,
                    'python_supported':sys.version_info >= (3,10), 'git_available':shutil.which('git') is not None,
                    'codex_cli_on_path':shutil.which('codex') is not None,
                    'codex_login_or_model_execution_verified':False},
        'source':source, 'resources':resources,
        'heartbeat':{'local_sample_collected_at':now, 'local_sample_max_age_seconds':policy['availability_max_age_seconds'],
                     'local_sample_expires_at':now+policy['availability_max_age_seconds'],
                     'local_sample_fresh_at_collection':True, 'worker_heartbeat_verified':False,
                     'durable_sequence_verified':False, 'published':False,
                     'note':'Read-only local sample; never register this JSON as an authenticated worker heartbeat.'},
        'screen_and_slots':{**guards, 'screen_limit':1,
                            'default_background_slots':policy['default_background_slots'],
                            'default_background_weight_limit':policy['default_background_weight_limit']},
        'connections':connection_summary(operational_root),
        'receipt_observation':dispatch_snapshot_summary(dispatch_state),
        'validation':{'local_probe_ready':bool(identity_match and source['pinned_version_verified'] and source['manifest_verified'] and sys.version_info >= (3,10)),
                      'live_dispatch_ready':False, 'device_registration_performed':False,
                      'two_device_e2e_verified':False,
                      'slack_external_intake_or_return_verified':False,
                      'pixel_internal_ingress_fixture_verified':False,
                      'pixel_actual_ui_auth_intake_or_return_verified':False,
                      'customer_authorization_or_account_access_verified':False,
                      'fixture_smoke':'not_requested'},
        'blockers':['approved_authenticated_adapter_not_verified',
                    'durable_worker_heartbeat_not_verified',
                    'screen_lock_user_priority_and_external_slots_unknown',
                    'approved_test_scope_and_original_external_return_not_verified'],
    }


def fixture_smoke(root):
    try:
        result = subprocess.run([sys.executable,'-B','-m','unittest',*SMOKE_MODULES,'-q'],
                                cwd=Path(root)/'auto-dev-agent',capture_output=True,text=True,timeout=60,
                                env={**{k:os.environ[k] for k in ('PATH','LANG','LC_ALL','SYSTEMROOT','TEMP','TMP','TMPDIR','WSL_DISTRO_NAME') if k in os.environ},'PYTHONDONTWRITEBYTECODE':'1'})
        output = result.stdout + result.stderr
        count = re.search(r'Ran (\d+) tests?',output)
        return {'state':'passed' if result.returncode == 0 else 'failed',
                'returncode':result.returncode, 'tests_run':int(count[1]) if count else None,
                'output_sha256':hashlib.sha256(output.encode()).hexdigest(),
                'scope':'temporary noncustomer fixture DBs and mock transport/UI; no external execution or return'}
    except (OSError, subprocess.SubprocessError):
        return {'state':'failed_or_timed_out','scope':'local fixture subprocess only'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected-device',choices=('mac','pc'),required=True)
    parser.add_argument('--expected-revision',required=True)
    parser.add_argument('--operational-root',type=Path,help='Inspect only known nonsecret config status; never start it')
    parser.add_argument('--worker-state',type=Path,help='Optional approved read-only worker snapshot; no repair')
    parser.add_argument('--dispatch-state',type=Path,help='Optional approved ledger snapshot; count uncertainty/errors only')
    parser.add_argument('--smoke',action='store_true',help='Opt-in local temporary fixtures, no real device or service work')
    parser.add_argument('--handoff',action='store_true',help='Include one-line Windows native Codex handoff')
    parser.add_argument('--out',type=Path,help='Write a new report exclusively; existing files are never overwritten')
    args = parser.parse_args()
    if not re.fullmatch('[0-9a-f]{40}',args.expected_revision):
        parser.error('expected-revision must be a verified full 40-hex commit')
    report = diagnose(expected_device=args.expected_device,expected_revision=args.expected_revision,
                      operational_root=args.operational_root,worker_state=args.worker_state,dispatch_state=args.dispatch_state)
    if args.smoke:
        if report['validation']['local_probe_ready']:
            smoke = fixture_smoke(ROOT)
            report['fixture_smoke'] = smoke
            report['validation']['fixture_smoke'] = smoke['state']
            report['validation']['pixel_internal_ingress_fixture_verified'] = smoke['state'] == 'passed'
        else:
            report['validation']['fixture_smoke'] = 'blocked_unverified_local_source_or_device'
    if args.handoff:
        report['windows_native_codex_handoff'] = handoff_instruction(report['source']['revision']) if report['validation']['local_probe_ready'] else None
    text = json.dumps(report,ensure_ascii=False,indent=2)+'\n'
    if args.out:
        # Export is explicit and separate from the read-only diagnostic. No mkdir,
        # overwrite or writes into the declared operational root are permitted.
        if args.operational_root and args.out.resolve().is_relative_to(args.operational_root.resolve()):
            parser.error('report export cannot write into the operational root')
        with args.out.open('x',encoding='utf-8') as out:
            out.write(text)
    print(text,end='')
    return 0 if report['validation']['local_probe_ready'] and report['validation']['fixture_smoke'] not in ('failed','failed_or_timed_out','blocked_unverified_local_source_or_device') else 2


if __name__ == '__main__':
    raise SystemExit(main())
