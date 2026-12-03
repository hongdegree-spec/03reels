import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

import episode_project as ep


class EpisodeProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        files = []
        for role, name in [('project', 'project/timeline.json'), ('renderer', 'workflow/render.py'),
                           ('adapter', 'workflow/adapter.py'), ('transcript', 'project/asr.json'),
                           ('restore', 'restore.py')]:
            raw = (role + ' synthetic fixture').encode()
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(raw)
            files.append({'path': name, 'role': role, 'bytes': len(raw),
                          'sha256': hashlib.sha256(raw).hexdigest()})
        self.data = {'schema_version': 1, 'client_id': 'fixture-client', 'episode_id': '01',
                     'revision': 'r1', 'media_mode': 'cloud_browser_ffmpeg',
                     'entrypoint': 'restore.py', 'files': files,
                     'storage': {'client_root_id': 'client-root', 'episode_folder_id': 'episode',
                                 'template_folder_id': 'template', 'source_folder_id': 'source'},
                     'external_sources': [{'file_id': 'original', 'parent_id': 'source',
                                           'filename': 'original.mp4', 'path': 'sources/original.mp4',
                                           'bytes': 100, 'sha256': 'a' * 64,
                                           'cuts': [{'cut_id': 'cut1', 'source_in': 1, 'source_out': 2}]}]}
        self.metadata = {k: {'id': k, 'mimeType': 'application/vnd.google-apps.folder',
                             'parents': [parent], 'trashed': False}
                         for k, parent in [('episode', 'client-root'), ('template', 'client-root'),
                                           ('source', 'episode')]}
        self.metadata['template']['name'] = '편집템플릿'
        self.metadata['original'] = {'id': 'original', 'parents': ['source'], 'trashed': False,
                                     'name': 'original.mp4', 'size': '100'}

    def test_relocatable_archive_excludes_original_and_targets_existing_episode(self):
        out = self.root / 'episode.zip'
        report = ep.pack(self.root, self.data, out)
        self.assertEqual(report['upload_parent_id'], 'episode')
        self.assertFalse(report['cloud_restore_verified'])
        with zipfile.ZipFile(out) as z:
            self.assertNotIn('sources/original.mp4', z.namelist())
        dest = ep.validate_destination(self.data, self.metadata)
        self.assertEqual(dest['upload_parent_id'], 'episode')
        self.assertFalse(dest['creates_folder'])

    def test_wrong_client_or_source_parent_blocks(self):
        for key in ('episode', 'template', 'source', 'original'):
            with self.subTest(key=key):
                bad = copy.deepcopy(self.metadata)
                bad[key]['parents'] = ['another-client']
                with self.assertRaises(ValueError):
                    ep.validate_destination(self.data, bad)

    def test_episode_cannot_use_template_as_destination(self):
        self.data['storage']['episode_folder_id'] = 'template'
        with self.assertRaisesRegex(ValueError, 'STORAGE'):
            ep.validate_manifest(self.data)

    def test_incomplete_actual_cloud_adapter_cannot_be_published_as_complete(self):
        self.data['files'] = [r for r in self.data['files'] if r['role'] != 'adapter']
        with self.assertRaisesRegex(ValueError, 'INCOMPLETE'):
            ep.pack(self.root, self.data, self.root / 'incomplete.zip')
        self.assertFalse((self.root / 'incomplete.zip').exists())

    def test_video_output_or_original_cannot_enter_archive(self):
        for extension in ('.mp4', '.MOV', '.zip', '.db'):
            self.data['files'][0]['path'] = 'project/forbidden' + extension
            with self.subTest(extension=extension), self.assertRaises(ValueError):
                ep.validate_manifest(self.data)

    def test_traversal_hidden_absolute_and_duplicate_paths_block(self):
        for name in ('../secret', '/absolute/file', 'project/../file', '.env', 'a\\b', 'restore.py'):
            with self.subTest(name=name):
                data = copy.deepcopy(self.data)
                data['files'][0]['path'] = name
                with self.assertRaises(ValueError):
                    ep.validate_manifest(data)

    def test_changed_source_hash_or_name_blocks(self):
        for key, value in [('sha256Checksum', 'b' * 64), ('name', 'different.mp4'), ('size', '101')]:
            with self.subTest(key=key):
                bad = copy.deepcopy(self.metadata)
                bad['original'][key] = value
                with self.assertRaises(ValueError):
                    ep.validate_destination(self.data, bad)

    def test_changed_local_input_and_symlink_block(self):
        target = self.root / self.data['files'][0]['path']
        target.write_text('changed')
        with self.assertRaisesRegex(ValueError, 'HASH_OR_SIZE'):
            ep.pack(self.root, self.data, self.root / 'changed.zip')
        target.unlink()
        target.symlink_to(self.root / 'restore.py')
        with self.assertRaisesRegex(ValueError, 'SYMLINK'):
            ep.pack(self.root, self.data, self.root / 'symlink.zip')

    def test_existing_archive_is_never_overwritten(self):
        out = self.root / 'episode.zip'
        out.write_bytes(b'preserve')
        with self.assertRaisesRegex(ValueError, 'OUTPUT_ALREADY_EXISTS'):
            ep.pack(self.root, self.data, out)
        self.assertEqual(out.read_bytes(), b'preserve')

    def test_missing_cut_mapping_and_nonfinite_range_block(self):
        for cuts in ([], [{'cut_id': 'x', 'source_in': 1, 'source_out': float('nan')}],
                     [{'cut_id': 'x', 'source_in': 2, 'source_out': 1}]):
            self.data['external_sources'][0]['cuts'] = cuts
            with self.assertRaises(ValueError):
                ep.validate_manifest(self.data)

    def test_unlisted_archive_file_blocks(self):
        out = self.root / 'episode.zip'
        ep.pack(self.root, self.data, out)
        with zipfile.ZipFile(out, 'a') as z:
            z.writestr('unexpected.txt', 'synthetic')
        with self.assertRaisesRegex(ValueError, 'UNDECLARED'):
            ep.verify(out)


if __name__ == '__main__':
    unittest.main()
