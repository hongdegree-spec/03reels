"""Create a reviewed source-only copy. No commit, push, network, or runtime-state copy."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parent.parent
FOLDERS = ('auto-dev-agent', 'content-pipeline', 'reel-writer',
           'reference-collector', 'script-extractor', 'schedule-manager', 'device-setup')
DOCS = {
    'AGENTS.md', 'README.md', 'WORKFLOW_ROUTING.md', 'WORK_BROWSER.md', 'CODEX_ORCHESTRATOR.md',
    'CLOUD_WINDOWS_PLAN.md', 'DEVELOPMENT_PLAN.md', 'TEST_REPORT.md',
    'WORKFLOW.md', 'WRITING_GUIDE.md', 'VOICE_GUIDE.md', 'MATERIAL_GUIDE.md',
    'STRUCTURE_GUIDE.md', 'HOOK_GUIDE.md', 'HOOK_EXAMPLES.md', 'HOOK_RESEARCH.md',
    'SENTENCE_GUIDE.md', 'STRUCTURE_RESEARCH.md', 'GUIDE_HISTORY.md',
    'EXTRACTION_GUIDE.md', 'SLACK_WRITING_RULES.md', 'SLACK_DEV_RULES.md',
    'AGENT_RULES.md', 'FINAL_HANDOFF.md', 'ASSIGNMENT.md', 'PC_ROUTING.md', 'PC_DIRECT.md',
    'DYNAMIC_ASSIGNMENT.md', 'DEVICE_SMOKE.md', 'DYNAMIC_ASSIGNMENT_REPORT.md',
    'CLOUD_VIDEO.md', 'VIDEO_DEVICE_INTEGRATION.md', 'VIDEO_DEVICE_DRIVE_COMPAT.md',
    'CONNECTION_FIRST_SPM_PREP.md', 'OFFICIAL_ADAPTER_PREP.md',
}
EXTRA = (
    'AGENTS.md', 'reel-writer/hook_catalog.json', 'reel-writer/hook_research.json',
    'reel-writer/hook-research/2026-10-28-instagram-observations.json',
    'script-extractor/requirements.txt',
    'device-setup/bootstrap-wsl.sh',
    'device-setup/assignment-policy.json',
    'device-setup/channel-owners.json',
    'device-setup/pc-slack-app-manifest.json',
    'device-setup/dynamic-dispatch.example.json',
    'device-setup/isolated-slack-trial.example.json',
    'device-setup/official-adapters.example.json',
    'device-setup/official-cloud-cli.example.json',
    'device-setup/dot-runtime.example.json',
    'device-setup/windows-macos-smoke.workflow.example.yml',
    'auto-dev-agent/pixel_dot_panel.html',
    '03릴스개발/README.md', '03릴스개발/통합운영.md', '03릴스개발/검증기록.md',
    'auto-dev-agent/package.json', 'auto-dev-agent/package-lock.json',
)
EXTRA = EXTRA + ('영상편집기능/editor/README.txt', '영상편집기능/editor/assembly.mjs', '영상편집기능/editor/cli.mjs', '영상편집기능/editor/clients.mjs', '영상편집기능/editor/compare.mjs', '영상편집기능/editor/delivery.mjs', '영상편집기능/editor/draft-logic.mjs', '영상편집기능/editor/draft-style.mjs', '영상편집기능/editor/draft.mjs', '영상편집기능/editor/edit-guide.mjs', '영상편집기능/editor/guide_check.py', '영상편집기능/editor/native-scene.mjs', '영상편집기능/editor/normalizer.mjs', '영상편집기능/editor/package-lock.json', '영상편집기능/editor/package.json', '영상편집기능/editor/project.mjs', '영상편집기능/editor/render.mjs', '영상편집기능/editor/session-worker.mjs', '영상편집기능/editor/session.mjs', '영상편집기능/editor/slack_upload.py', '영상편집기능/editor/test/assembly.test.mjs', '영상편집기능/editor/test/clients.test.mjs', '영상편집기능/editor/test/compare.test.mjs', '영상편집기능/editor/test/delivery.test.mjs', '영상편집기능/editor/test/draft.test.mjs', '영상편집기능/editor/test/edit-guide.test.mjs', '영상편집기능/editor/test/media-probe-timeout.test.mjs', '영상편집기능/editor/test/native-scene.test.mjs', '영상편집기능/editor/test/normalizer.test.mjs', '영상편집기능/editor/test/project.test.mjs', '영상편집기능/editor/test/real-draft.test.mjs', '영상편집기능/editor/test/session.test.mjs', '영상편집기능/editor/test/test_guide_check.py', '영상편집기능/editor/test/test_slack_upload.py', '영상편집기능/editor/test/test_transcribe.py', '영상편집기능/editor/transcribe.py', 'WORKFLOW_INDEX.md')
SECRET = re.compile(rb'(?:xox[baprs]-[A-Za-z0-9-]{20,}|ntn_[A-Za-z0-9_]{30,}|'
                    rb'sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{32,}|'
                    rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)')
IGNORE = '''.DS_Store
__pycache__/
*.pyc
.venv/
node_modules/
.env
.env.*
*.sqlite*
*.db
*.db-*
*.log
*.lock
*.pem
*.key
**/runs/
**/state/
**/*-state/
**/collector-data/
**/outputs/
**/results/
**/hook-library/
**/learnings/
**/source-reels/
**/config.json
**/*-config.json
**/notion_config.json
**/slack-manifest.json
.codex/
.claude/
device-setup/local/
'''


EXTRA = EXTRA + ('영상편집기능/editor/cloud_ffmpeg.py',)


def selected(root: Path) -> list[Path]:
    names = set(EXTRA)
    for folder in FOLDERS:
        directory = root / folder
        if directory.is_symlink():
            raise ValueError('Source directory is a symlink: ' + folder)
        for p in directory.iterdir() if directory.exists() else []:
            if p.suffix in ('.py', '.mjs') or p.name in DOCS:
                names.add(p.relative_to(root).as_posix())
    result = []
    for name in sorted(names):
        p = root / name
        if not p.exists() or not p.is_file():
            raise ValueError('Missing selected source: ' + name)
        # Check all components; an in-tree symlink is rejected as well.
        if any(parent.is_symlink() for parent in [p, *p.parents] if parent != root.parent):
            raise ValueError('Symlink source rejected: ' + name)
        if not p.resolve().is_relative_to(root.resolve()):
            raise ValueError('Source escapes project: ' + name)
        if SECRET.search(p.read_bytes()):
            raise ValueError('Credential-like value; inspect locally: ' + name)
        result.append(p)
    return result


def export(root: Path, target: Path) -> dict:
    root, target = root.resolve(), target.absolute()
    sources = selected(root)  # Validate before writing anything.
    if target.exists() or target.is_symlink():
        raise ValueError('Destination must not exist; no existing copy is overwritten.')
    target.mkdir(parents=True)
    records = []
    try:
        for source in sources:
            relative = source.relative_to(root)
            dest = target / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = source.read_bytes()
            # Repeat the credential check in case a file changed after selection.
            if SECRET.search(data):
                raise ValueError('Source changed; credential check failed: ' + str(relative))
            dest.write_bytes(data)
            records.append({'path': relative.as_posix(), 'bytes': len(data),
                            'sha256': hashlib.sha256(data).hexdigest()})
        (target / '.gitignore').write_text(IGNORE, encoding='utf-8', newline='\n')
        (target / '.gitattributes').write_text('* text=auto eol=lf\n*.sh text eol=lf\n*.py text eol=lf\n', encoding='utf-8', newline='\n')
        manifest = {'schema_version': 1, 'scope': 'writing, automation and video editor code; restricted guides and templates excluded',
                    'runtime_configs_included': False, 'customer_run_data_included': False,
                    'files': records}
        (target / 'SOURCE_MANIFEST.json').write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
        return {'files': len(records), 'bytes': sum(r['bytes'] for r in records),
                'target': str(target), 'published': False}
    except BaseException:
        shutil.rmtree(target)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(export(ROOT, args.out), ensure_ascii=False))


if __name__ == '__main__':
    main()
