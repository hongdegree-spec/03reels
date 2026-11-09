"""Read-only writing-worker diagnostics; optional existing offline regression suite."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent


def diagnose(root=ROOT):
    posix = os.name == 'posix' and hasattr(signal, 'SIGALRM')
    writer = root / 'reel-writer/reel_writer.py'
    missing = [str(p.relative_to(root)) for p in [writer,
        root / 'reel-writer/hook_catalog.json', root / 'reel-writer/hook_research.json',
        *[root / 'reel-writer' / n for n in ('WRITING_GUIDE.md', 'VOICE_GUIDE.md',
            'MATERIAL_GUIDE.md', 'STRUCTURE_GUIDE.md', 'HOOK_EXAMPLES.md', 'SENTENCE_GUIDE.md')]]
        if not p.is_file()]
    deps = {name: importlib.util.find_spec(name) is not None
            for name in ('yt_dlp', 'faster_whisper', 'playwright', 'imageio_ffmpeg')}
    pressure = None
    if platform.system() == 'Darwin':
        try:
            pressure = int(subprocess.check_output(
                ['/usr/sbin/sysctl', '-n', 'kern.memorystatus_vm_pressure_level'],
                text=True, timeout=5).strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    free = round(shutil.disk_usage(root).free / 2**30, 2)
    load = os.getloadavg()[0] if hasattr(os, 'getloadavg') else None
    ready = sys.version_info >= (3, 10) and posix and not missing
    return {'schema_version': 1, 'observed_at': datetime.now(timezone.utc).isoformat(),
            'device_fingerprint': hashlib.sha256(socket.gethostname().encode()).hexdigest()[:16],
            'system': platform.system(), 'wsl': bool(os.environ.get('WSL_DISTRO_NAME')),
            'python': platform.python_version(), 'python_executable': sys.executable, 'project_root': str(root),
            'posix_writer_supported': posix, 'missing_source': missing,
            'git_available': bool(shutil.which('git')), 'code_cli_on_path': bool(shutil.which('code')),
            'codex_cli_on_path': bool(shutil.which('codex')), 'extractor_dependencies': deps,
            'disk_free_gib': free, 'mac_memory_pressure': pressure, 'load_1m': load,
            'cpu_count': os.cpu_count(), 'ready_for_offline_writer_checks': ready,
            'extractor_packages_present': all(deps.values()),
            'live_writing_verified': False, 'two_devices_verified': False,
            'note': 'Packages are checked in this Python only. CLI PATH absence does not prove the app is uninstalled. Offline checks do not verify login, browser, model, or Notion writes.'}


def smoke(root=ROOT):
    return subprocess.run([sys.executable, '-B', '-m', 'unittest',
        'test_reel_writer', 'test_creative_plan', 'test_writing_guides', 'test_hook_library', '-q'],
        cwd=root / 'reel-writer', capture_output=True, text=True, timeout=60,
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--smoke', action='store_true')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    report = diagnose()
    code = 0
    if args.smoke:
        if not report['ready_for_offline_writer_checks']:
            report['offline_checks'] = {'state': 'blocked', 'reason': 'source/POSIX/Python preflight'}
            code = 2
        else:
            result = smoke()
            report['offline_checks'] = {'state': 'passed' if result.returncode == 0 else 'failed',
                                        'returncode': result.returncode,
                                        'output': (result.stdout + result.stderr)[-6000:]}
            code = int(result.returncode != 0)
    text = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    if args.out:
        # Never overwrite an older diagnosis silently.
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open('x', encoding='utf-8') as out:
            out.write(text)
    print(text, end='')
    return code


if __name__ == '__main__':
    raise SystemExit(main())
