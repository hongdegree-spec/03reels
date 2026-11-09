"""Create/open native VS Code Codex tabs through the installed extension host."""
import json
import os
import shutil
import subprocess
from pathlib import Path


def panel_command(request):
    node = os.environ.get('REELS_IDE_NODE') or shutil.which('node') or '/opt/homebrew/bin/node'
    result = subprocess.run([node, str(Path(__file__).with_suffix('.mjs'))],
                            input=json.dumps(request), text=True, capture_output=True, timeout=45)
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[:400] or 'VS Code 대화 생성 응답 미확인')
    return json.loads(result.stdout)


def inherited_settings(path, cwd):
    latest = {}
    path = Path(path)
    if not path.exists() and Path(str(path) + '.zst').exists():
        zstd = shutil.which('zstd') or '/opt/homebrew/bin/zstd'
        result = subprocess.run([zstd, '-dc', str(path) + '.zst'],
                                capture_output=True, text=True, timeout=30, check=True)
        lines = result.stdout.split('\n')
    else:
        lines = path.read_text().split('\n')
    for line in lines:
        if not line.strip(): continue
        record = json.loads(line)
        if record.get('type') == 'turn_context':
            latest = record['payload']
    settings = {'cwd': str(cwd), 'persistExtendedHistory': True}
    if latest.get('model'): settings['model'] = latest['model']
    if latest.get('effort'): settings['config'] = {'model_reasoning_effort': latest['effort']}
    if latest.get('approval_policy'): settings['approvalPolicy'] = latest['approval_policy']
    sandbox = latest.get('sandbox_policy', {}).get('type')
    if sandbox in ('danger-full-access', 'workspace-write', 'read-only'): settings['sandbox'] = sandbox
    return settings


class IdePanels:
    def prepare(self, cwd):
        return panel_command({'mode':'prepare','cwd':str(cwd)})

    def native_status(self, cwd, thread):
        return panel_command({'mode': 'native_status', 'cwd': str(cwd), 'thread_id': thread})

    def interrupt_native(self, cwd, thread, turn, authorization):
        if not authorization.strip():
            raise ValueError('Explicit interruption authorization is required')
        return panel_command({'mode': 'interrupt_native', 'cwd': str(cwd), 'thread_id': thread,
                              'turn_id': turn, 'authorization': authorization})

    def probe(self, cwd):
        return panel_command({'mode': 'probe', 'cwd': str(cwd)})

    def create(self, cwd, settings, receipt, title):
        return panel_command({'mode': 'create', 'cwd': str(cwd), 'settings': settings,
                              'receipt': str(receipt), 'title': title})['thread_id']

    def open(self, cwd, thread, title=None):
        return panel_command({'mode': 'open', 'cwd': str(cwd), 'thread_id': thread, 'title': title})
