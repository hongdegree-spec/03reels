import json
import tempfile
import unittest
from pathlib import Path

from pipeline import AwaitingAgent, Pipeline, save
from topic_approval import proposal, approved


class TopicApprovalTests(unittest.TestCase):
    def setUp(self):
        self.page = {'id': 'new-task', 'properties': {'클라이언트': '고객'}}
        self.selection = {'topic': '승인할 세부 주제', 'references': [{'code': 'abc'}]}
        self.request = proposal(self.page, self.selection)
        self.receipt = dict(self.request, source='user', decision='approved', message='이 주제로 진행해')

    def test_exact_approval_and_changed_proposal(self):
        self.assertTrue(approved(self.request, self.receipt))
        for key, value in [('page_id', 'other-task'), ('client', '다른 고객'),
                           ('topic', '다른 주제'), ('source', 'model'), ('decision', 'review'),
                           ('message', '')]:
            with self.subTest(key=key):
                self.assertFalse(approved(self.request, dict(self.receipt, **{key: value})))
        self.assertFalse(approved(proposal(self.page, dict(self.selection, references=[])), self.receipt))
        self.assertFalse(approved(self.request, None))

    def test_stop_preserves_research_and_exact_receipt_resumes(self):
        with tempfile.TemporaryDirectory() as directory:
            d = Path(directory)
            save(d / 'selection.json', self.selection)
            save(d / 'research-after.json', {'body': '원문과 후보 보존'})
            before = (d / 'research-after.json').read_bytes()
            pipeline = Pipeline({'topic_approval_page_ids': [self.page['id']]}, None, None)
            with self.assertRaises(AwaitingAgent):
                pipeline.check_topic_approval(d, self.page)
            self.assertEqual((d / 'research-after.json').read_bytes(), before)
            self.assertFalse((d / 'draft.json').exists())
            save(d / 'topic-approval.json', self.receipt)
            pipeline.check_topic_approval(d, self.page)
            self.assertEqual(json.loads((d / 'topic-approval-request.json').read_text()), self.request)
            save(d / 'selection.json', dict(self.selection, topic='변경 주제'))
            with self.assertRaises(AwaitingAgent):
                pipeline.check_topic_approval(d, self.page)

    def test_unrelated_existing_tasks_are_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            Pipeline({'topic_approval_page_ids': ['other']}, None, None).check_topic_approval(Path(directory), self.page)


if __name__ == '__main__':
    unittest.main()
