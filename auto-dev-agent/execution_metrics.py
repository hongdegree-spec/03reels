"""Read-only execution observations; no model calls, dispatch, or billing estimates."""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import time

MAX_LOG_BYTES = 64 * 1024 * 1024
MAX_LINE_BYTES = 2 * 1024 * 1024
TOKEN_KEYS = ('input_tokens', 'cached_input_tokens', 'output_tokens')


def codex_usage(path):
    """Sum per-turn CLI usage once per log scan; never infer usage from text length."""
    totals = dict.fromkeys(TOKEN_KEYS, 0)
    completed = started = failed = invalid = 0
    reason = ''
    try:
        with Path(path).open('rb') as stream:
            consumed = 0
            while True:
                line = stream.readline(MAX_LINE_BYTES + 1)
                if not line:
                    break
                consumed += len(line)
                if consumed > MAX_LOG_BYTES or len(line) > MAX_LINE_BYTES:
                    reason = 'log_limit_exceeded'
                    break
                try:
                    event = json.loads(line)
                except (ValueError, UnicodeError):
                    invalid += 1
                    continue
                if not isinstance(event, dict):
                    invalid += 1
                    continue
                kind = event.get('type')
                if kind == 'turn.started':
                    started += 1
                elif kind == 'turn.failed':
                    failed += 1
                elif kind == 'turn.completed':
                    usage = event.get('usage')
                    if (not isinstance(usage, dict)
                        or any(type(usage.get(k)) is not int or usage[k] < 0 for k in TOKEN_KEYS)
                        or usage['cached_input_tokens'] > usage['input_tokens']):
                        invalid += 1
                        continue
                    completed += 1
                    for key in TOKEN_KEYS:
                        totals[key] += usage[key]
    except OSError:
        reason = 'log_unavailable'
    complete = completed > 0 and not (reason or invalid or failed or started > completed)
    return {'state': 'observed' if complete else ('partial' if completed else 'unavailable'),
            'tokens': totals if complete else None, 'observed_tokens': totals if completed else None,
            'completed_turns': completed, 'failed_turns': failed, 'invalid_records': invalid,
            'reason': reason or ('incomplete_or_missing_usage' if not complete else ''),
            'reasoning_tokens': None, 'cost_usd': None,
            'scope': 'this CLI events.jsonl only; nested agents and external tools excluded',
            'accounting': 'cached input is a subset of input; reasoning is not added to output'}


def process_rss(pid):
    """Sample POSIX PID tree RSS without reading command lines or environment values."""
    if type(pid) is not int or pid <= 0:
        return {'state': 'unavailable', 'reason': 'invalid_pid'}
    if os.name != 'posix':
        return {'state': 'unavailable', 'reason': 'platform_not_supported'}
    try:
        result = subprocess.run(['ps', '-axo', 'pid=,ppid=,rss='], capture_output=True,
                                text=True, timeout=5, check=True)
        rows = [tuple(map(int, line.split())) for line in result.stdout.splitlines() if line.strip()]
        if any(len(row) != 3 or min(row) < 0 for row in rows):
            raise ValueError('invalid process table')
        if not any(row[0] == pid for row in rows):
            return {'state': 'unavailable', 'reason': 'process_exited'}
        descendants = {pid}
        while True:
            expanded = descendants | {child for child, parent, _ in rows if parent in descendants}
            if expanded == descendants:
                break
            descendants = expanded
        return {'state': 'observed', 'rss_kib': sum(rss for child, _, rss in rows if child in descendants),
                'process_count': len(descendants)}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {'state': 'unavailable', 'reason': 'process_sample_failed'}


def observe(manifest, *, finished=False):
    """Best effort telemetry never changes queue state, result validation, or retries."""
    if manifest.get('metrics_version') != 1:
        return
    path = Path(manifest['job_dir']) / 'execution-metrics.json'
    try:
        value = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {
            'schema_version': 1, 'os': platform.system(), 'started_at': manifest['started_at'],
            'rss_samples': 0, 'rss_first_kib': None, 'rss_sampled_peak_kib': None,
            'scope': 'Codex PID tree; existing Chrome/Ollama/app processes excluded; shared pages may be counted twice',
            'measurement': 'host-tick samples, not continuous peak or total machine RAM',
        }
        stamp = time.time()
        # Do not sample a departed PID that may already belong to another process.
        if not finished:
            sample = process_rss(manifest['pid'])
            value['last_rss_sample'] = sample
            if sample['state'] == 'observed':
                rss = sample['rss_kib']
                if value['rss_first_kib'] is None:
                    value['rss_first_kib'] = rss
                value['rss_sampled_peak_kib'] = max(value['rss_sampled_peak_kib'] or 0, rss)
                value['rss_samples'] += 1
        else:
            value['finished_at'] = stamp
            value['elapsed_seconds'] = max(0, stamp - manifest['started_at'])
            value['usage'] = codex_usage(Path(manifest['job_dir']) / 'events.jsonl')
        value['observed_at'] = stamp
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        temporary.replace(path)
    except (OSError, ValueError, KeyError, TypeError):
        # A telemetry failure must never turn accepted work into another execution.
        return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--events', type=Path, required=True, help='Explicitly selected CLI event log')
    args = parser.parse_args()
    print(json.dumps(codex_usage(args.events), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
