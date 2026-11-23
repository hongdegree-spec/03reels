"""Source overlay/rollback fixtures. No actual operational tree or service."""
import tempfile,unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'device-setup'))
from video_release import overlay,apply,restore

class ReleaseTests(unittest.TestCase):
 def test_headless_hook_preserves_untracked_local_customization(self):
  base=b"import execution_metrics\ndef start():\n    body = RULES.read_text() + '\\n' + prompt\n"
  local=base+b'# existing user customization\n';desired=base.replace(b' + prompt',b' + prompt + video_cloud.local_instructions(route)')
  merged=overlay('auto-dev-agent/headless_codex.py',local,base,desired)
  self.assertIn(b'# existing user customization',merged);self.assertEqual(merged.count(b'local_instructions(route)'),1)
  self.assertEqual(overlay('auto-dev-agent/headless_codex.py',merged,base,desired),merged)
 def test_missing_context_blocks_instead_of_overwriting(self):
  with self.assertRaises(ValueError):overlay('auto-dev-agent/headless_codex.py',b'user edits',b'base',b'new')
 def test_backup_restores_only_our_changes_and_preserves_other_files(self):
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp).resolve();op=root/'op';op.mkdir();(op/'old.py').write_bytes(b'old');(op/'config.json').write_bytes(b'keep')
   changes={'old.py':dict(before=b'old',after=b'new'),'new.py':dict(before=None,after=b'new source')}
   receipt=apply(changes,op,root/'backup',main_sha='a'*40);self.assertFalse(receipt['cloud_activated']);restore(root/'backup',op)
   self.assertEqual((op/'old.py').read_bytes(),b'old');self.assertFalse((op/'new.py').exists());self.assertEqual((op/'config.json').read_bytes(),b'keep')
 def test_concurrent_user_edit_blocks_apply_and_rollback(self):
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp).resolve();op=root/'op';op.mkdir();file=op/'source.py';file.write_bytes(b'old')
   changes={'source.py':dict(before=b'old',after=b'new')};apply(changes,op,root/'backup',main_sha='a'*40);file.write_bytes(b'user changed')
   with self.assertRaisesRegex(ValueError,'USER_EDIT'):restore(root/'backup',op)
   with self.assertRaisesRegex(ValueError,'CHANGED_SINCE'):apply(changes,op,root/'backup2',main_sha='a'*40)

if __name__=='__main__':unittest.main()
