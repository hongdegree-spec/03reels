import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import prepare_source
import publish_source


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        folder = Path(self.temp.name).resolve()
        project = folder / 'project'
        project.mkdir()
        (project / 'AGENTS.md').write_text('rules')
        self.source = folder / 'source'
        self.gh = folder / 'gh'
        self.gh.write_text('test executable placeholder')
        extra = patch.object(prepare_source, 'EXTRA', ('AGENTS.md',))
        extra.start()
        self.addCleanup(extra.stop)
        prepare_source.export(project, self.source)
        self.calls = []
        self.owner = 'hongdegree-spec'
        self.private = True
        self.missing = False
        self.branches = []
        self.timeout = False
        self.commit = 'a' * 40
        self.committed = False

    def fake_run(self, command, **kwargs):
        self.calls.append(command)
        if command[0] == str(self.gh):
            args = command[1:]
            if args == ['api', 'user']:
                data = {'login': self.owner}
            elif args == ['api', 'repos/hongdegree-spec/03reels']:
                if self.missing:
                    return subprocess.CompletedProcess(command, 1, '', 'gh: Not Found (HTTP 404)')
                data = {'private': self.private, 'owner': {'login': 'hongdegree-spec'}}
            elif args == ['api', 'repos/hongdegree-spec/03reels/branches?per_page=1']:
                data = self.branches
            elif args == ['api', 'repos/hongdegree-spec/03reels/branches/main']:
                data = {'commit': {'sha': self.commit}}
            elif args[:2] == ['repo', 'create']:
                self.missing = False
                data = {}
            else:
                raise AssertionError(args)
            return subprocess.CompletedProcess(command, 0, json.dumps(data), '')
        args = command[1:]
        if args[:3] == ['symbolic-ref', '--short', 'HEAD']:
            text = 'main\n'
        elif args[:3] == ['remote', 'get-url', 'origin']:
            return subprocess.CompletedProcess(command, 2, '', '')
        elif args[:3] == ['rev-parse', '--verify', 'HEAD']:
            return subprocess.CompletedProcess(command, 1, '', '')
        elif args[:2] == ['rev-parse', 'HEAD']:
            text = self.commit + '\n'
        elif args[:2] == ['diff', '--cached']:
            text = '\0'.join(['AGENTS.md', '.gitignore', '.gitattributes', 'SOURCE_MANIFEST.json']) + '\0'
        elif 'push' in args and self.timeout:
            raise subprocess.TimeoutExpired(command, 120)
        else:
            text = ''
        return subprocess.CompletedProcess(command, 0, text, '')

    def publish(self):
        with patch.object(publish_source, 'run', side_effect=self.fake_run):
            return publish_source.publish(self.source, self.gh, 'hongdegree-spec', '03reels', True)

    def test_plan_does_not_authenticate_commit_or_upload(self):
        with patch.object(publish_source, 'run') as mocked:
            result = publish_source.publish(self.source, self.gh, 'hongdegree-spec', '03reels')
        self.assertFalse(result['published'])
        mocked.assert_not_called()

    def test_create_private_commit_push_and_confirm_same_remote_head(self):
        self.missing = True
        result = self.publish()
        self.assertTrue(result['published'])
        creation = next(c for c in self.calls if c[1:3] == ['repo', 'create'])
        self.assertIn('--private', creation)
        self.assertEqual(result['commit'], self.commit)
        self.assertEqual(len([c for c in self.calls if 'push' in c]), 1)

    def test_wrong_account_public_repo_or_existing_branches_stop_before_commit(self):
        for mode in ('account', 'public', 'branches'):
            self.owner, self.private, self.branches = 'hongdegree-spec', True, []
            self.calls = []
            if mode == 'account':
                self.owner = 'someone-else'
            elif mode == 'public':
                self.private = False
            else:
                self.branches = [{'ref': 'refs/heads/main'}]
            expected = {'account': 'account does not match', 'public': 'private repository',
                        'branches': 'already has branches'}[mode]
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, expected):
                self.publish()
            self.assertFalse(any('commit' in c or 'push' in c for c in self.calls))

    def test_push_timeout_is_not_retried(self):
        self.timeout = True
        with self.assertRaisesRegex(RuntimeError, 'unknown'):
            self.publish()
        self.assertEqual(len([c for c in self.calls if 'push' in c]), 1)

    def test_unlisted_file_stops_before_any_network_call(self):
        (self.source / 'customer.json').write_text('private')
        with self.assertRaises(ValueError):
            self.publish()
        self.assertFalse(self.calls)


if __name__ == '__main__':
    unittest.main()
