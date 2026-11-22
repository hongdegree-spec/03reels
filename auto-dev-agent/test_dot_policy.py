"""Portable default-source admission guards; does not open an operational queue."""
import json,unittest
from pathlib import Path
from unittest.mock import patch
import channel_ownership,device_ingress,pixel_office

class DotPolicyTests(unittest.TestCase):
 def test_default_intake_is_dot_no_mac_or_pc_standalone_receiver(self):
  self.assertEqual(channel_ownership.intake_role(),'dot')
  for device in ('mac','pc',None):
   with patch.object(channel_ownership,'local_device',return_value=device):self.assertFalse(channel_ownership.may_receive('C0CDRTGJU1K'))
  self.assertIsNone(channel_ownership.owner('C0CDRTGJU1K'))
 def test_legacy_pixel_paths_cannot_create_an_independent_queue(self):
  for callback,args in ((pixel_office.enqueue,(None,'a'*32,'지시')),(device_ingress.enqueue_pixel,(None,'owner',{'owner'},'a'*32,'지시'))):
   with self.assertRaisesRegex(ValueError,'DOT_CANONICAL_QUEUE_REQUIRED'):callback(*args)
 def test_source_config_contains_no_fixed_worker_or_enabled_runtime(self):
  root=Path(__file__).resolve().parent.parent;config=json.loads((root/'device-setup/dot-runtime.example.json').read_text(encoding='utf-8'))
  self.assertFalse(config['enabled']);self.assertFalse(config['migration_verified']);self.assertEqual(config['devices'],{})
  self.assertEqual(len(config['channels']),5);self.assertTrue(config['channels']['C0C73JAMFU2']['paused'])
  for row in config['channels'].values():self.assertNotIn('device',row)
if __name__=='__main__':unittest.main()
