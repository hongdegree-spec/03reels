"""Portable episode archives. No media processing, Drive writes, or task execution."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat
import zipfile

MAX_FILES = 5000
MAX_BYTES = 512 * 1024 * 1024
INSTRUCTIONS = (
    '\n영상 프로젝트 보관·복원: 공통 디자인은 기존 고객 편집템플릿, 개별 수정용 프로젝트는 '
    '기존 에피소드 폴더에 직접 버전별 보관하세요. 편집템플릿 아래 에피소드 폴더를 만들지 마세요. '
    'auto-dev-agent/EPISODE_PROJECTS.md와 episode_project.py의 묶음·대상 검증 절차를 적용하세요. '
    '원본 촬영 영상은 제외하고 실제 Drive 파일명·file_id·parent_id·bytes/SHA256·컷별 원본 in/out을 기록하세요. '
    '최신 편집 수치·전체 전사·필수 자산·실제 Cloud FFmpeg renderer/adapter·복원 진입점을 보존하세요. '
    '실제 코드를 확보하지 못했으면 복원 가능한 프로젝트로 게시하거나 완료로 표시하지 마세요. '
    '기존 에피소드 ID와 촬영본 부모 관계를 재조회하고 업로드 후 부모·bytes/SHA256을 확인하세요. '
    'Mac 경로는 Cloud 접근 증거가 아닙니다. ZIP 생성/Drive 게시와 실제 Cloud 재연결·수정/출력 성공을 구분하세요. '
    '기존 영상·원본·보류·공유 권한은 유지하며 미확정 MP4 Drive 업로드 금지는 계속 적용하세요.'
)
ROLES = {'project', 'renderer', 'adapter', 'transcript', 'guide', 'font',
         'license', 'image', 'audio', 'restore'}
VIDEO = {'.mp4', '.mov', '.m4v', '.mkv', '.webm', '.avi', '.mts', '.mxf'}
SECRET = re.compile(rb'(?:xox[baprs]-[A-Za-z0-9-]{20,}|ntn_[A-Za-z0-9_]{30,}|'
                    rb'sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{32,}|'
                    rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def relative_path(value):
    require(isinstance(value, str) and value and '\\' not in value, 'INVALID_RELATIVE_PATH')
    p = PurePosixPath(value)
    require(not p.is_absolute() and '..' not in p.parts and value == p.as_posix()
            and not any(part.startswith('.') for part in p.parts), 'UNSAFE_RELATIVE_PATH')
    return value


def record(row):
    relative_path(row.get('path'))
    require(type(row.get('bytes')) is int and row['bytes'] > 0
            and re.fullmatch('[a-f0-9]{64}', row.get('sha256', '')), 'INVALID_FILE_RECORD')


def validate_manifest(data):
    require(data.get('schema_version') == 1 and data.get('media_mode') == 'cloud_browser_ffmpeg',
            'INVALID_PROJECT_POLICY')
    for key in ('client_id', 'episode_id', 'revision'):
        require(isinstance(data.get(key), str) and data[key].strip(), 'MISSING_' + key)
    storage = data.get('storage', {})
    keys = ('client_root_id', 'episode_folder_id', 'template_folder_id', 'source_folder_id')
    require(all(isinstance(storage.get(k), str) and storage[k] for k in keys)
            and len({storage[k] for k in keys}) == len(keys), 'INVALID_STORAGE_BINDING')
    files = data.get('files')
    require(isinstance(files, list) and 1 <= len(files) <= MAX_FILES, 'INVALID_FILES')
    paths = set()
    roles = set()
    for row in files:
        record(row)
        name = row['path']
        require(name not in paths and name != 'episode-project.json', 'DUPLICATE_OR_RESERVED_PATH')
        require(row.get('role') in ROLES and PurePosixPath(name).suffix.lower() not in VIDEO,
                'VIDEO_OR_UNSUPPORTED_ASSET_IN_ARCHIVE')
        require(PurePosixPath(name).suffix.lower() not in {'.zip', '.gz', '.sqlite', '.db', '.key', '.pem'},
                'NESTED_ARCHIVE_OR_PRIVATE_STATE')
        paths.add(name)
        roles.add(row['role'])
    require({'project', 'renderer', 'adapter', 'transcript', 'restore'} <= roles,
            'INCOMPLETE_REEDIT_INPUTS')
    require(sum(r['bytes'] for r in files) <= MAX_BYTES, 'ARCHIVE_INPUT_TOO_LARGE')
    entry = relative_path(data.get('entrypoint'))
    require(entry in paths and any(r['path'] == entry and r['role'] == 'restore' for r in files),
            'RESTORE_ENTRYPOINT_MISSING')
    sources = data.get('external_sources')
    require(isinstance(sources, list) and sources, 'ORIGINAL_MAPPING_MISSING')
    source_paths, source_ids = set(), set()
    for source in sources:
        record(source)
        require(source.get('file_id') and source['file_id'] not in source_ids
                and source.get('parent_id') == storage['source_folder_id'], 'WRONG_OR_DUPLICATE_SOURCE')
        require(source['path'] not in paths | source_paths and source.get('filename'), 'SOURCE_PATH_COLLISION')
        cuts = source.get('cuts')
        require(isinstance(cuts, list) and cuts, 'SOURCE_CUT_MAPPING_MISSING')
        for cut in cuts:
            start, end = cut.get('source_in'), cut.get('source_out')
            require(type(start) in (int, float) and type(end) in (int, float)
                    and 0 <= start < end < float('inf') and cut.get('cut_id'), 'INVALID_SOURCE_CUT')
        source_paths.add(source['path'])
        source_ids.add(source['file_id'])
    return data


def validate_destination(data, metadata):
    """Caller supplies current provider metadata, not labels guessed from a message."""
    validate_manifest(data)
    s = data['storage']
    for key, parent_key in (('episode_folder_id', 'client_root_id'),
                            ('template_folder_id', 'client_root_id'),
                            ('source_folder_id', 'episode_folder_id')):
        item = metadata.get(s[key], {})
        require(item.get('id') == s[key] and item.get('mimeType') == 'application/vnd.google-apps.folder'
                and item.get('parents') == [s[parent_key]] and item.get('trashed') is False,
                'DRIVE_PARENT_OR_ID_MISMATCH')
    require(metadata[s['template_folder_id']].get('name') == '편집템플릿', 'WRONG_TEMPLATE_FOLDER')
    for source in data['external_sources']:
        item = metadata.get(source['file_id'], {})
        require(item.get('id') == source['file_id'] and item.get('name') == source['filename']
                and item.get('parents') == [source['parent_id']] and item.get('trashed') is False
                and str(item.get('size')) == str(source['bytes']), 'DRIVE_SOURCE_MISMATCH')
        checksum = item.get('sha256Checksum')
        require(checksum is None or checksum == source['sha256'], 'DRIVE_SOURCE_HASH_MISMATCH')
    return {'upload_parent_id': s['episode_folder_id'], 'creates_folder': False,
            'changes_sharing': False, 'source_download_required': True}


def checked_bytes(content, row):
    require(len(content) == row['bytes'] and hashlib.sha256(content).hexdigest() == row['sha256'],
            'INPUT_HASH_OR_SIZE_MISMATCH: ' + row['path'])
    require(not SECRET.search(content), 'CREDENTIAL_IN_ARCHIVE: ' + row['path'])
    return content


def pack(root, data, output):
    validate_manifest(data)
    root, output = Path(root), Path(output)
    require(not root.is_symlink(), 'SYMLINK_ROOT')
    root = root.resolve()
    require(not output.exists() and not output.is_symlink(), 'OUTPUT_ALREADY_EXISTS')
    payload = []
    for row in data['files']:
        path = root / row['path']
        require(path.resolve().is_relative_to(root)
                and not any(p.is_symlink() for p in (path, *path.parents) if p.is_relative_to(root)),
                'SYMLINK_OR_ESCAPING_INPUT')
        payload.append((row['path'], checked_bytes(path.read_bytes(), row)))
    manifest = {**data, 'archive_state': 'packaged_not_cloud_restore_verified',
                'original_video_included': False, 'review_video_included': False}
    raw = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode()
    require(not SECRET.search(raw), 'CREDENTIAL_IN_MANIFEST')
    with output.open('xb') as stream:
        with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('episode-project.json', raw)
            for name, content in payload:
                archive.writestr(name, content)
    return verify(output)


def verify(archive):
    with zipfile.ZipFile(archive) as z:
        entries = z.infolist()
        names = [relative_path(i.filename) for i in entries]
        require(len(entries) <= MAX_FILES + 1 and len(names) == len(set(names))
                and sum(i.file_size for i in entries) <= MAX_BYTES + 4 * 1024 * 1024,
                'DUPLICATE_OR_OVERSIZED_ARCHIVE')
        require(all(not stat.S_ISLNK(i.external_attr >> 16) for i in entries), 'ZIP_SYMLINK')
        data = validate_manifest(json.loads(z.read('episode-project.json')))
        require(set(names) == {'episode-project.json'} | {r['path'] for r in data['files']},
                'UNDECLARED_OR_MISSING_FILE')
        require(data.get('original_video_included') is False and data.get('review_video_included') is False
                and data.get('archive_state') == 'packaged_not_cloud_restore_verified', 'INVALID_ARCHIVE_STATE')
        for row in data['files']:
            checked_bytes(z.read(row['path']), row)
    content = Path(archive).read_bytes()
    return {'verified': True, 'bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest(),
            'files': len(entries), 'upload_parent_id': data['storage']['episode_folder_id'],
            'cloud_restore_verified': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    build = sub.add_parser('pack')
    build.add_argument('--root', required=True)
    build.add_argument('--manifest', required=True)
    build.add_argument('--out', required=True)
    check = sub.add_parser('verify')
    check.add_argument('--archive', required=True)
    args = parser.parse_args()
    if args.command == 'pack':
        result = pack(args.root, json.loads(Path(args.manifest).read_text()), args.out)
    else:
        result = verify(args.archive)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
