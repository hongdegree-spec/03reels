"""Retired device-fixed entry point must fail closed without side effects."""
import unittest
from unittest.mock import patch
import direct_slack as retired


class RetiredTests(unittest.TestCase):
    def test_no_intake_execution_or_listener(self):
        with patch('subprocess.run') as run:
            for entry in (retired.main, retired.advance, retired.worker_once, retired.server):
                with self.assertRaises(RuntimeError):
                    entry()
            run.assert_not_called()


if __name__ == '__main__': unittest.main()
