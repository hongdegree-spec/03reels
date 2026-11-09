import unittest

from auto_dev_agent import _parse_report, build_prompt


class AgentPromptTests(unittest.TestCase):
    def test_report_parser_requires_valid_final_schema(self):
        valid = (
            'AUTO_DEV_REPORT_JSON: {"state":"continue","goal":"g","change":"c",'
            '"verification":"v","next":"n","situation":"s"}'
        )
        self.assertEqual(_parse_report(valid)["state"], "continue")
        self.assertIsNone(_parse_report("no report"))
        self.assertIsNone(
            _parse_report('AUTO_DEV_REPORT_JSON: {"state":"done"}')
        )

    def test_prompt_is_limited_to_the_feature_and_recent_context(self):
        task = {
            "title": "script-extractor",
            "status": "진행 중",
            "direction": "Extract captions and speech from public Reels",
            "situation": "Implement batch queue",
            "history": "recent test passed",
        }
        prompt = build_prompt(task, "Use small changes")
        self.assertIn("exactly one feature: script-extractor", prompt)
        self.assertIn("recent test passed", prompt)
        self.assertIn("Do not commit, push, deploy", prompt)


if __name__ == "__main__":
    unittest.main()