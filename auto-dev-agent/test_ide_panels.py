import json
import unittest
from unittest.mock import Mock, patch

from ide_panels import panel_command


class IdePanelRuntimeTests(unittest.TestCase):
    def test_pinned_runtime_overrides_launchd_path(self):
        result = Mock(returncode=0, stdout='{"available": true}')
        with patch.dict('os.environ', {'REELS_IDE_NODE': '/known/node22'}), \
                patch('ide_panels.shutil.which', return_value='/old/node19'), \
                patch('ide_panels.subprocess.run', return_value=result) as run:
            self.assertEqual(panel_command({'mode': 'probe'}), {'available': True})
        self.assertEqual(run.call_args.args[0][0], '/known/node22')
        self.assertEqual(json.loads(run.call_args.kwargs['input']), {'mode': 'probe'})

    def test_invalid_runtime_reports_actual_error_without_fallback(self):
        result = Mock(returncode=1, stderr='VS Code bridge requires Node.js 22+; selected v19.9.0')
        with patch.dict('os.environ', {'REELS_IDE_NODE': '/old/node19'}), \
                patch('ide_panels.subprocess.run', return_value=result) as run:
            with self.assertRaisesRegex(RuntimeError, 'requires Node.js 22'):
                panel_command({'mode': 'probe'})
        self.assertEqual(run.call_count, 1)


if __name__ == '__main__':
    unittest.main()
