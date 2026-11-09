import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import github_source


class GitHubSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.checkout = self.root / 'device-setup/local/git-runs/version'
        self.checkout.mkdir(parents=True)
        self.config = self.root / github_source.CONFIG
        self.route = {'slack': {'channel_id': 'C1'}}
        self.row = {'parent': '100.1', 'ts': '101.1'}
        self.binding = {'enabled': True, 'activated_after': '100.5',
            'repository': github_source.REPOSITORY, 'commit': 'a' * 40,
            'manifest_sha256': 'b' * 64, 'checkout': str(self.checkout)}
        self.save()

    def save(self):
        self.config.write_text(json.dumps({'schema_version': 1,
            'bindings': {'C1:100.1': self.binding}}))

    def command(self, args):
        if 'rev-parse' in args:
            return 'a' * 40
        if 'remote' in args:
            return github_source.REPOSITORY
        if 'status' in args:
            return ''
        return json.dumps({'verified': True, 'manifest_sha256': 'b' * 64})

    def test_selected_thread_gets_verified_source_and_host_data_root(self):
        with patch.object(github_source, '_command', side_effect=self.command):
            result = github_source.resolve(self.root, self.route, self.row)
        self.assertEqual(result['checkout'], str(self.checkout))
        self.assertEqual(result['host_data_root'], str(self.root))
        self.assertIn('실제 모듈 경로', github_source.instructions(result))

    def test_other_threads_and_old_accepted_work_do_not_change_source(self):
        with patch.object(github_source, '_command') as command:
            self.assertIsNone(github_source.resolve(self.root, self.route, {'parent': '999.1', 'ts': '102.1'}))
            self.assertIsNone(github_source.resolve(self.root, self.route, {'parent': '100.1', 'ts': '100.4'}))
            self.config.unlink()
            self.assertIsNone(github_source.resolve(self.root, self.route, self.row))
        command.assert_not_called()

    def test_escaping_source_and_different_repository_are_rejected(self):
        for key, value in [('checkout', str(self.root)), ('repository', 'https://github.com/other/repo.git')]:
            old = self.binding[key]
            self.binding[key] = value
            self.save()
            with self.subTest(key=key), self.assertRaises(ValueError):
                github_source.resolve(self.root, self.route, self.row)
            self.binding[key] = old

    def test_wrong_commit_modified_checkout_or_failed_manifest_block(self):
        for kind in ('commit', 'dirty', 'manifest'):
            def command(args):
                if kind == 'commit' and 'rev-parse' in args:
                    return 'c' * 40
                if kind == 'dirty' and 'status' in args:
                    return ' M file.py'
                if kind == 'manifest' and 'verify_source.py' in ' '.join(args):
                    return json.dumps({'verified': False})
                return self.command(args)
            with self.subTest(kind=kind), patch.object(github_source, '_command', side_effect=command):
                with self.assertRaises(ValueError):
                    github_source.resolve(self.root, self.route, self.row)

    def test_existing_slack_prompt_uses_github_guides_and_keeps_host_data_path(self):
        import ide_bridge
        import workflow_context
        paths = ['AGENTS.md', 'auto-dev-agent/WORKFLOW_ROUTING.md',
                 'auto-dev-agent/WORK_BROWSER.md', 'content-pipeline/FINAL_HANDOFF.md']
        profile = workflow_context.PROFILES['writing']
        paths.extend(profile['inline'] + profile['required'])
        for directory, marker in [(self.root, 'HOST'), (self.checkout, 'GITHUB')]:
            for name in paths:
                path = directory / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(marker + ' ' + name)
        route = {**self.route, 'label': '원고작성'}
        row = {**self.row, 'text': '최신 원고 후속 지시'}
        with patch.object(ide_bridge, 'ROOT', self.root), \
             patch.object(github_source, '_command', side_effect=self.command):
            prompt = ide_bridge.job_prompt(route, row, self.root / 'result.json')
        self.assertIn('GITHUB reel-writer/WORKFLOW.md', prompt)
        self.assertIn('GITHUB content-pipeline/FINAL_HANDOFF.md', prompt)
        self.assertNotIn('HOST reel-writer/WORKFLOW.md', prompt)
        self.assertIn('"host_data_root": "' + str(self.root) + '"', prompt)


if __name__ == '__main__':
    unittest.main()
