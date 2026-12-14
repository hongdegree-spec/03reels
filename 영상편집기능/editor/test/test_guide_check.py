import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
from types import SimpleNamespace

spec=importlib.util.spec_from_file_location('guide_check',Path(__file__).resolve().parents[1]/'guide_check.py')
g=importlib.util.module_from_spec(spec);spec.loader.exec_module(g)

class GuideTests(unittest.TestCase):
 def test_repeat_context_only_for_same_material_or_numbering(self):
  cues=[{'t':1,'file':'a'},{'t':2,'file':'a'}]
  self.assertEqual(len(g.repeated_sfx(cues)),1)
  for kind in ['same_material','numbering']:
   for c in cues:c['repeat_context']={'kind':kind,'id':'slide1'}
   self.assertEqual(g.repeated_sfx(cues),[])
   cues[1]['repeat_context']['id']='slide2';self.assertEqual(len(g.repeated_sfx(cues)),1)
 def test_invalid_times_context_and_missing_files(self):
  for cues in [{},[{'t':float('nan'),'file':'a'}],[{'t':-1,'file':'a'}],[{'t':True,'file':'a'}],[{'t':0,'file':''}],[{'t':0,'file':'a','repeat_context':{'kind':'anything','id':'a'}}]]:
   with self.assertRaises(ValueError):g.repeated_sfx(cues)
 def test_silence_measurement_failure_is_not_zero_silence(self):
  with patch.object(g,'run',return_value=SimpleNamespace(returncode=1,stderr='failure')):
   with self.assertRaisesRegex(ValueError,'무음 측정 실패'):g.silences('bad.mp4')
 def test_missing_sfx_cues_cannot_pass_but_explicit_empty_can(self):
  with patch.object(g,'has_audio',return_value=True),patch.object(g,'loudness',return_value=(-13,-1.5,[])),patch.object(g,'silences',return_value=[]):
   self.assertFalse(g.check('mock')['pass']);self.assertTrue(g.check('mock',[])['pass'])
 def test_nonfinite_peak_is_not_serialized_as_success(self):
  with patch.object(g,'run',return_value=SimpleNamespace(returncode=0,stderr='Summary:\nI: -13 LUFS\nPeak: -inf dBFS')):
   with self.assertRaises(ValueError):g.loudness('mock')
 def test_timeout_is_bounded_and_reported(self):
  import subprocess
  with patch.object(g.subprocess,'run',side_effect=subprocess.TimeoutExpired('ffmpeg',120)):
   with self.assertRaisesRegex(ValueError,'120'):g.run(['ffmpeg'])
 def test_loudness_range_matches_regular_guide(self):
  with patch.object(g,'has_audio',return_value=True),patch.object(g,'silences',return_value=[]):
   with patch.object(g,'loudness',return_value=(-13.2,-1.5,[])):
    self.assertTrue(g.check('mock',[])['pass'])
   for value in (-14.0,-13.6,-12.9):
    with patch.object(g,'loudness',return_value=(value,-1.5,[])):
     result=g.check('mock',[])
     self.assertFalse(result['pass']);self.assertTrue(any('통합 음량' in i for i in result['issues']))

if __name__=='__main__':unittest.main()
