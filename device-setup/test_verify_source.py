import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import prepare_source
from verify_source import verify


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.project = root / 'project'
        self.project.mkdir()
        (self.project / 'AGENTS.md').write_text('rules')
        self.target = root / 'copy'
        extra = patch.object(prepare_source, 'EXTRA', ('AGENTS.md',))
        extra.start()
        self.addCleanup(extra.stop)
        prepare_source.export(self.project, self.target)

    def test_valid_source_and_changed_payload(self):
        self.assertTrue(verify(self.target, strict=True)['verified'])
        (self.target / 'AGENTS.md').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'hash/size'):
            verify(self.target)

    def test_expected_manifest_and_policy_are_checked(self):
        with self.assertRaisesRegex(ValueError, 'handoff hash'):
            verify(self.target, '0' * 64)
        (self.target / '.gitignore').write_text('')
        with self.assertRaisesRegex(ValueError, 'policy changed'):
            verify(self.target)

    def test_added_private_file_and_symlink_are_rejected(self):
        path = self.target / 'customer.json'
        path.write_text('private')
        with self.assertRaisesRegex(ValueError, 'Unlisted'):
            verify(self.target, strict=True)
        path.unlink()
        path.symlink_to(self.project / 'AGENTS.md')
        with self.assertRaisesRegex(ValueError, 'symlink'):
            verify(self.target, strict=True)

    def test_manifest_cannot_add_private_data_or_escape(self):
        manifest = self.target / 'SOURCE_MANIFEST.json'
        original = json.loads(manifest.read_text())
        for path in ('../outside', '/outside', 'customer.json'):
            data = json.loads(json.dumps(original))
            payload = b'private'
            if path == 'customer.json':
                (self.target / path).write_bytes(payload)
            data['files'].append({'path': path, 'bytes': len(payload),
                                  'sha256': hashlib.sha256(payload).hexdigest()})
            manifest.write_text(json.dumps(data))
            with self.subTest(path=path), self.assertRaises(ValueError):
                verify(self.target)


if __name__ == '__main__':
    unittest.main()
