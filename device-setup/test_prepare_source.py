import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import prepare_source as source


class SourceExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'project'
        self.root.mkdir()
        (self.root / 'AGENTS.md').write_text('common rules', encoding='utf-8')
        (self.root / 'reel-writer').mkdir()
        (self.root / 'reel-writer/reel_writer.py').write_text('print("source")', encoding='utf-8')
        self.target = Path(self.temp.name) / 'export'
        self.extras = patch.object(source, 'EXTRA', ('AGENTS.md',))
        self.extras.start()
        self.addCleanup(self.extras.stop)

    def test_runtime_data_and_credentials_are_not_selected(self):
        for name in ['config.json', '.env', 'queue.db', 'customer.json']:
            (self.root / 'reel-writer' / name).write_text('do not share')
        (self.root / 'reel-writer/runs').mkdir()
        (self.root / 'reel-writer/runs/private.py').write_text('do not share')
        result = source.export(self.root, self.target)
        self.assertEqual(result['files'], 2)
        self.assertFalse((self.target / 'reel-writer/config.json').exists())
        self.assertFalse((self.target / 'reel-writer/runs').exists())

    def test_credential_in_source_blocks_before_copy_and_is_not_printed(self):
        token = 'xoxb-' + 'a' * 30
        (self.root / 'reel-writer/reel_writer.py').write_text(token)
        with self.assertRaises(ValueError) as caught:
            source.export(self.root, self.target)
        self.assertNotIn(token, str(caught.exception))
        self.assertFalse(self.target.exists())

    def test_symlink_and_existing_destination_are_rejected(self):
        link = self.root / 'reel-writer/linked.py'
        link.symlink_to(self.root / 'AGENTS.md')
        with self.assertRaises(ValueError):
            source.export(self.root, self.target)
        link.unlink()
        self.target.mkdir()
        marker = self.target / 'user.txt'
        marker.write_text('preserve')
        with self.assertRaises(ValueError):
            source.export(self.root, self.target)
        self.assertEqual(marker.read_text(), 'preserve')


if __name__ == '__main__':
    unittest.main()
