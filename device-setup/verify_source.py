"""Verify a prepared source copy before upload or use on another device."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re

from prepare_source import IGNORE, selected

ATTRIBUTES = '* text=auto eol=lf\n*.sh text eol=lf\n*.py text eol=lf\n'


def verify(root: Path, expected_manifest: str | None = None, strict: bool = False) -> dict:
    if root.is_symlink():
        raise ValueError('Source root must not be a symlink.')
    root = root.resolve()
    manifest_path = root / 'SOURCE_MANIFEST.json'
    if manifest_path.is_symlink():
        raise ValueError('Manifest must not be a symlink.')
    raw = manifest_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if expected_manifest and digest != expected_manifest:
        raise ValueError('Manifest differs from the expected handoff hash.')
    data = json.loads(raw)
    if (data.get('schema_version') != 1 or data.get('runtime_configs_included') is not False
            or data.get('customer_run_data_included') is not False):
        raise ValueError('Unexpected source manifest policy.')
    rows = data.get('files')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 10000:
        raise ValueError('Invalid bounded manifest file list.')
    names = []
    total = 0
    for row in rows:
        name = row.get('path')
        if (not isinstance(name, str) or '\\' in name or not name
                or PurePosixPath(name).is_absolute()
                or '..' in PurePosixPath(name).parts or name != PurePosixPath(name).as_posix()):
            raise ValueError('Unsafe source manifest path.')
        if name in names:
            raise ValueError('Duplicate source manifest path: ' + name)
        names.append(name)
        path = root / name
        if (not path.resolve().is_relative_to(root) or path.is_symlink()
                or any(parent.is_symlink() for parent in path.parents if parent.is_relative_to(root))):
            raise ValueError('Symlink/escaping source: ' + name)
        content = path.read_bytes()
        if (type(row.get('bytes')) is not int or len(content) != row['bytes']
                or not isinstance(row.get('sha256'), str)
                or not re.fullmatch(r'[a-f0-9]{64}', row['sha256'])
                or hashlib.sha256(content).hexdigest() != row['sha256']):
            raise ValueError('Source hash/size mismatch: ' + name)
        total += len(content)
    # Reuse the exporter's policy and credential check rather than trust a changed manifest.
    allowed = {p.relative_to(root).as_posix() for p in selected(root)}
    if set(names) != allowed:
        raise ValueError('Manifest differs from the source allowlist.')
    for name, expected in {'.gitignore': IGNORE, '.gitattributes': ATTRIBUTES}.items():
        path = root / name
        if path.is_symlink() or path.read_text(encoding='utf-8') != expected:
            raise ValueError('Generated source policy changed: ' + name)
    if strict:
        expected = set(names) | {'.gitignore', '.gitattributes', 'SOURCE_MANIFEST.json'}
        actual = set()
        for path in root.rglob('*'):
            relative = path.relative_to(root)
            if path.is_symlink():
                raise ValueError('Unlisted symlink in source copy: ' + relative.as_posix())
            if relative.parts[0] == '.git':
                continue
            if path.is_file():
                actual.add(relative.as_posix())
        if actual != expected:
            raise ValueError('Unlisted or missing files in source copy: ' +
                             ', '.join(sorted(actual ^ expected)[:10]))
    return {'verified': True, 'manifest_sha256': digest, 'source_files': len(names),
            'source_bytes': total, 'strict': strict,
            'paths': sorted(names + ['.gitignore', '.gitattributes', 'SOURCE_MANIFEST.json']),
            'scope': 'Source integrity and export policy; not author authenticity or live operation.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--expected-manifest')
    parser.add_argument('--strict', action='store_true')
    args = parser.parse_args()
    result = verify(args.source, args.expected_manifest, args.strict)
    result.pop('paths')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
