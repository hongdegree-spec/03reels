import tempfile
import unittest
from pathlib import Path

import workflow_context as workflows


class WorkflowContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        paths = ['AGENTS.md', 'auto-dev-agent/WORKFLOW_ROUTING.md', 'auto-dev-agent/WORK_BROWSER.md']
        for profile in workflows.PROFILES.values():
            paths.extend(profile['inline'] + profile['required'])
        for name in paths:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('CURRENT ' + name, encoding='utf-8')

    def test_every_channel_gets_common_existing_feature_policy(self):
        for channel in ('개발지시', '원고작성', '영상편집', '스케줄관리', '영업채널'):
            with self.subTest(channel=channel):
                prompt = workflows.build(self.root, channel, '현재 상태 확인')
                self.assertIn('CURRENT AGENTS.md', prompt)
                self.assertIn('CURRENT auto-dev-agent/WORKFLOW_ROUTING.md', prompt)
                self.assertIn('CURRENT auto-dev-agent/WORK_BROWSER.md', prompt)
                self.assertIn(str(self.root.resolve()), prompt)
                self.assertIn('문서 연결은 실행 권한을 추가하지 않습니다', prompt)

    def test_writing_and_video_include_actual_current_workflow_bodies(self):
        writing = workflows.build(self.root, '원고작성', '계속')
        self.assertIn('CURRENT reel-writer/WORKFLOW.md', writing)
        self.assertIn('CURRENT content-pipeline/AGENTS.md', writing)
        self.assertIn('CURRENT script-extractor/AGENTS.md', writing)
        self.assertIn('CURRENT script-extractor/EXTRACTION_GUIDE.md', writing)
        self.assertIn(str(self.root / 'reel-writer/SENTENCE_GUIDE.md'), writing)
        self.assertNotIn('CURRENT 영상편집기능/SLACK_COMMANDS.md', writing)
        video = workflows.build(self.root, '영상편집', '계속')
        self.assertIn('CURRENT 영상편집기능/SLACK_COMMANDS.md', video)
        self.assertIn('CURRENT 영상편집기능/EDIT_GUIDE.md', video)

    def test_other_channels_also_receive_relevant_feature_guides(self):
        prompt = workflows.build(self.root, '개발지시', '원고작성과 영상편집 기준을 수정해')
        self.assertIn('CURRENT reel-writer/WORKFLOW.md', prompt)
        self.assertIn('CURRENT 영상편집기능/EDIT_GUIDE.md', prompt)

    def test_reference_and_extraction_orders_receive_the_required_extractor_contract(self):
        for text in ('레퍼런스 수집', '리퍼런스 음성추출', '음성 추출 진행'):
            with self.subTest(text=text):
                prompt = workflows.build(self.root, '개발지시', text)
                self.assertIn('CURRENT script-extractor/EXTRACTION_GUIDE.md', prompt)

    def test_missing_extractor_instructions_block_instead_of_silently_skipping_asr(self):
        (self.root / 'script-extractor/EXTRACTION_GUIDE.md').unlink()
        with self.assertRaisesRegex(ValueError, 'EXTRACTION_GUIDE'):
            workflows.build(self.root, '원고작성', '계속')

    def test_changed_policy_is_reloaded_for_next_instruction(self):
        first = workflows.build(self.root, '원고작성', '계속')
        (self.root / 'reel-writer/WORKFLOW.md').write_text('UPDATED WORKFLOW', encoding='utf-8')
        second = workflows.build(self.root, '원고작성', '계속')
        self.assertIn('UPDATED WORKFLOW', second)
        self.assertNotIn('CURRENT reel-writer/WORKFLOW.md', second)
        self.assertNotEqual(first, second)

    def test_missing_empty_and_invalid_utf8_guides_block_instead_of_fallback(self):
        path = self.root / 'reel-writer/HOOK_GUIDE.md'
        for content in (None, b' \n', b'\xff'):
            with self.subTest(content=content):
                if content is None:
                    path.unlink()
                else:
                    path.write_bytes(content)
                with self.assertRaisesRegex(ValueError, 'reel-writer/HOOK_GUIDE.md'):
                    workflows.build(self.root, '원고작성', '계속')

    def test_missing_work_browser_procedure_blocks_every_channel_before_dispatch(self):
        (self.root / 'auto-dev-agent/WORK_BROWSER.md').unlink()
        with self.assertRaisesRegex(ValueError, 'WORK_BROWSER.md'):
            workflows.build(self.root, '개발지시', '계속')


class EpisodeStoragePromptTests(unittest.TestCase):
    def test_episode_policy_is_attached_only_to_video(self):
        import episode_project
        from unittest.mock import patch
        root = Path('/synthetic-workspace')
        with patch.object(workflows, 'read_required', return_value='fixture'):
            video = workflows.build(root, '영상편집', 'continue')
            writing = workflows.build(root, '원고작성', 'continue')
            self.assertIn(episode_project.INSTRUCTIONS, video)
            self.assertNotIn(episode_project.INSTRUCTIONS, writing)
            self.assertIn('auto-dev-agent/EPISODE_PROJECTS.md', video)
        with patch.object(workflows, 'read_required', side_effect=ValueError('missing episode policy')):
            with self.assertRaises(ValueError):
                workflows.build(root, '영상편집', 'continue')


if __name__ == '__main__':
    unittest.main()
