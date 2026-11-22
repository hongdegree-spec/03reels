import unittest
import assignment


class PolicyTests(unittest.TestCase):
    def test_no_channel_or_task_device_mapping(self):
        p=assignment.load_policy()
        self.assertEqual(p['coordinator'],'dot')
        for key in ('required_channel_devices','capabilities','tie_order'):
            self.assertNotIn(key,p)
        self.assertEqual(p['availability_max_age_seconds'],60)
        self.assertEqual(p['default_background_slots'],2)


if __name__ == '__main__': unittest.main()
