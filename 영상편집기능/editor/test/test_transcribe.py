import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import sys
sys.dont_write_bytecode = True
spec=importlib.util.spec_from_file_location('draft_transcribe',Path(__file__).resolve().parents[1]/'transcribe.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class TranscribeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.source=self.root/'original.mp4';self.source.write_bytes(b'camera')
        self.cache=self.root/'cache';self.model=self.root/'snapshot-revision';self.calls=0
    def infer(self,*args):
        self.calls+=1
        return dict(words=[dict(start=.2,end=1,text='안녕하세요')],segments=[],speech=[dict(start=.2,end=1)])
    def test_cache_skips_second_inference_even_for_another_path(self):
        a=m.transcribe(self.source,self.cache,self.model,self.infer)
        other=self.root/'renamed.mp4';other.write_bytes(b'camera')
        b=m.transcribe(other,self.cache,self.model,self.infer)
        self.assertFalse(a['cache_hit']);self.assertTrue(b['cache_hit']);self.assertEqual(self.calls,1)
        self.assertEqual(b['words'][0]['start'],.2)
    def test_changed_source_model_settings_invalidate_cache(self):
        keys=[m.transcribe(self.source,self.cache,self.model,self.infer)['cache_key']]
        self.source.write_bytes(b'other')
        keys.append(m.transcribe(self.source,self.cache,self.model,self.infer)['cache_key'])
        keys.append(m.transcribe(self.source,self.cache,self.root/'new-revision',self.infer)['cache_key'])
        with patch.dict(m.SETTINGS,beam_size=1):
            keys.append(m.transcribe(self.source,self.cache,self.model,self.infer)['cache_key'])
        self.assertEqual(len(set(keys)),4)
    def test_source_change_during_inference_is_not_cached(self):
        def change(*a):
            self.source.write_bytes(b'changed');return self.infer()
        with self.assertRaisesRegex(ValueError,'SOURCE_CHANGED'):m.transcribe(self.source,self.cache,self.model,change)
        self.assertEqual(list(self.cache.glob('*.json')),[]);self.assertEqual(list(self.cache.glob('*.lock')),[])
    def test_real_vad_rejects_all_silent_audio_without_loading_whisper(self):
        silent=self.root/'silent.mp4'
        subprocess.run(['/opt/homebrew/bin/ffmpeg','-v','error','-f','lavfi','-i','color=size=32x32:rate=30','-f','lavfi','-i','anullsrc=r=16000:cl=mono','-t','2','-c:v','libx264','-c:a','aac',str(silent)],check=True)
        with self.assertRaisesRegex(ValueError,'NO_SPEECH'):m.infer(silent,self.root/'nonexistent-model')
    def test_audio_selection_has_separate_cache_and_reaches_inference(self):
        tracks=[]
        def infer(*args):
            tracks.append(args[2]);return self.infer()
        a=m.transcribe(self.source,self.cache,self.model,infer,audio_track=0)
        b=m.transcribe(self.source,self.cache,self.model,infer,audio_track=1)
        self.assertNotEqual(a['cache_key'],b['cache_key']);self.assertEqual(tracks,[0,1])
        self.assertEqual(b['identity']['audio_track'],1)
        with self.assertRaisesRegex(ValueError,'AUDIO_TRACK'):m.transcribe(self.source,self.cache,self.model,infer,audio_track=-1)
    def test_long_source_keeps_offsets_and_diagnoses_empty_region_without_losing_later_words(self):
        import numpy as np
        from types import SimpleNamespace as Obj
        class Model:
            def __init__(self): self.calls = 0
            def transcribe(self, audio, **settings):
                self.calls += 1
                if self.calls == 1: return iter([]), None
                w = Obj(start=.15, end=.55, word='마지막 문장', probability=.99)
                return iter([Obj(start=.15, end=.55, text='마지막 문장', words=[w])]), None
        model = Model()
        result = m.recognize_regions(np.zeros(621*16000, dtype=np.float32),
                                    [dict(start=1600, end=8000), dict(start=620*16000, end=int(620.6*16000))], model)
        self.assertEqual(model.calls, 2)
        self.assertEqual(result['untranscribed_speech'][0]['start'], .1)
        self.assertEqual(result['words'][0]['start'], 620)
        self.assertAlmostEqual(result['words'][0]['end'], 620.4)
        self.assertEqual(result['words'][0]['text'], '마지막 문장')

    def test_missing_model_is_blocked_without_network(self):
        with patch.object(Path,'home',return_value=self.root):
            with self.assertRaisesRegex(ValueError,'MODEL_CACHE_MISSING'):m.local_model()
if __name__=='__main__':unittest.main()
