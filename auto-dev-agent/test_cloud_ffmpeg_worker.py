"""Worker parser/command-path fixtures; no real FFmpeg/media runs on the Mac."""
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

spec=importlib.util.spec_from_file_location('cloud_ffmpeg',Path(__file__).resolve().parents[1]/'영상편집기능/editor/cloud_ffmpeg.py')
worker=importlib.util.module_from_spec(spec);spec.loader.exec_module(worker)
guide_spec=importlib.util.spec_from_file_location('worker_test_guide',Path(worker.__file__).with_name('guide_check.py'))
guide=importlib.util.module_from_spec(guide_spec);guide_spec.loader.exec_module(guide)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve()
        self.bundle=self.root/'bundle';self.bundle.mkdir()
        (self.bundle/'project/assets').mkdir(parents=True);(self.bundle/'qa').mkdir()
        files={'project/assets/cut1.mp4':b'fixture media 1','project/assets/cut2.mp4':b'fixture media 2',
               'project/assets/caption.png':b'fixture PNG','project/assets/title.png':b'fixture title',
               'project/assets/fullmix.wav':b'fixture audio',
               'project/index.html':b'<audio src="assets/fullmix.wav"></audio><script>t.set("#title",{autoAlpha:0},5)</script>'}
        cuts=[];bindings=[]
        for i in (1,2):
            cuts.append(dict(id=f'cut{i}',start=(i-1)*5,duration=5))
            bindings.append(dict(id=f'cut{i}',proxy_sha256=hashlib.sha256(files[f'project/assets/cut{i}.mp4']).hexdigest()))
            files[f'project/cut{i}.html']=(f'<style>transform:scale(1)</style><video src="assets/cut{i}.mp4" data-volume="0" data-media-start="0"></video>'
                '<img src="assets/caption.png" data-start="0" data-duration="5" data-track-index="2" '
                'style="left:0;top:0;width:1080px;height:1920px;">').encode()
        files['project/cuts.json']=json.dumps(dict(cuts=cuts,duration=10,frames=300)).encode()
        files['qa/source-binding.json']=json.dumps(dict(cuts=bindings,all_active_footage_and_voice='fixture source only')).encode()
        files['run/sfx-cues.json']=b'[]'
        for name,data in files.items():
            p=self.bundle/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
        manifest={'files':[dict(path=k,bytes=len(v),sha256=hashlib.sha256(v).hexdigest()) for k,v in files.items()]}
        (self.bundle/'manifest.json').write_text(json.dumps(manifest))
        self.archive=self.root/'input.zip'
        with zipfile.ZipFile(self.archive,'w') as z:
            for p in self.bundle.rglob('*'):
                if p.is_file():z.write(p,p.relative_to(self.bundle))
        self.args=dict(task_id='fixture-task',operation_id='a'*64,input_sha256=worker.digest(self.archive),revision=1,sample_seconds=6)

    def tearDown(self):self.tmp.cleanup()

    def test_existing_cut_png_timings_and_sample_trim(self):
        plan=worker.native_plan(self.bundle,sample_seconds=6)
        self.assertEqual([c['frames'] for c in plan['cuts']],[150,30])
        self.assertEqual(plan['frames'],180)
        self.assertEqual(plan['cuts'][1]['overlays'][0]['end'],30)
        self.assertEqual(len(plan['cuts'][0]['overlays']),2)
        self.assertEqual(len(plan['cuts'][1]['overlays']),1)

    def test_corrupted_input_rejected_before_media_process(self):
        (self.bundle/'project/assets/cut1.mp4').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'INPUT_SHA_MISMATCH'):
            worker.native_plan(self.bundle)

    def test_unsupported_scene_js_not_silently_ignored(self):
        p=self.bundle/'project/cut1.html';p.write_text(p.read_text()+'<script>x.to("body",{})</script>')
        manifest=json.loads((self.bundle/'manifest.json').read_text())
        for r in manifest['files']:
            if r['path']=='project/cut1.html':r.update(bytes=p.stat().st_size,sha256=worker.digest(p))
        (self.bundle/'manifest.json').write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError,'UNSUPPORTED_CAMERA'):
            worker.native_plan(self.bundle)

    def test_mac_and_windows_guard_before_any_process(self):
        for platform in ('darwin','win32'):
            with patch.object(worker.sys,'platform',platform),patch.object(worker.subprocess,'run') as proc:
                with self.assertRaisesRegex(ValueError,'CLOUD_LINUX_REQUIRED'):
                    worker.run(self.archive,self.root/'output',**self.args)
                proc.assert_not_called()

    def set_cues(self,cues,*,pinned=True,missing=False):
        source=self.bundle/'run/sfx-cues.json'
        if missing:source.unlink()
        else:source.write_text(json.dumps(cues,ensure_ascii=False,indent=2)+'\n')
        manifest=json.loads((self.bundle/'manifest.json').read_text())
        manifest['files']=[r for r in manifest['files'] if r['path']!='run/sfx-cues.json']
        if pinned and not missing:
            manifest['files'].append(dict(path='run/sfx-cues.json',bytes=source.stat().st_size,sha256=worker.digest(source)))
        (self.bundle/'manifest.json').write_text(json.dumps(manifest))
        with zipfile.ZipFile(self.archive,'w') as z:
            for p in self.bundle.rglob('*'):
                if p.is_file():z.write(p,p.relative_to(self.bundle))
        self.args['input_sha256']=worker.digest(self.archive)

    def run_worker(self,*,guide_result=None):
        commands=[]
        self.commands=commands
        def fake_run(argv,**kwargs):
            commands.append(argv)
            code=0
            if argv[0].endswith('ffprobe'):
                final=Path(argv[-1]).name=='review.mp4'
                n=round((self.args['sample_seconds'] if self.args['sample_seconds'] is not None else 10)*30) if final else 150
                data={'streams':[{'codec_type':'video','codec_name':'h264','width':1080,'height':1920,
                                  'r_frame_rate':'30/1','nb_frames':str(n)}, {'codec_type':'audio','codec_name':'aac'}],
                      'format':{'duration':str(n/30)}}
                out=json.dumps(data).encode()
            elif '-version' in argv:out=b'ffmpeg fixture version\n'
            elif '-n' in argv:
                Path(argv[-1]).write_bytes(b'fixture encoded bytes');out=b''
            elif 'guide_check.py' in ' '.join(argv):
                if guide_result is not None:
                    code,report=guide_result
                elif '--sfx-cues' not in argv:
                    code=2
                    report={'pass':False,'issues':['효과음 반복 검사 미실행: 큐 파일 필요']}
                else:
                    cues=json.loads(Path(argv[argv.index('--sfx-cues')+1]).read_text())
                    repeats=guide.repeated_sfx(cues)
                    code,report=(2 if repeats else 0),{'pass':not repeats,'repeated_sfx':repeats,'sfx_checked':True}
                out=report if isinstance(report,bytes) else (json.dumps(report,ensure_ascii=False)+'\n').encode()
            else:out=b''
            return SimpleNamespace(returncode=code,stdout=out,stderr=b'fixture diagnostics' if code else b'')
        with patch.object(worker.sys,'platform','linux'),patch.object(worker.shutil,'which',side_effect=lambda x:'/fixture/'+x), \
             patch.object(worker.shutil,'disk_usage',return_value=SimpleNamespace(free=10**12)), \
             patch.object(worker.os,'getloadavg',return_value=(0,0,0)),patch.object(worker.os,'cpu_count',return_value=8), \
             patch.object(worker.subprocess,'run',side_effect=fake_run):
            return worker.run(self.archive,self.root/'output',**self.args)

    def test_worker_control_path_with_stubbed_media_commands(self):
        receipt=self.run_worker()
        self.assertEqual(receipt['decision'],'needs_review')
        self.assertEqual(receipt['missing_reviews'],['visual','sync','whole_audio_asr','listening'])
        self.assertEqual(receipt['frames'],180)
        self.assertEqual(receipt['input_sha256'],self.args['input_sha256'])
        self.assertTrue(any('guide_check.py' in ' '.join(c) for c in self.commands))
        self.assertTrue(all('hyperframes' not in ' '.join(c).lower() for c in self.commands))
        self.assertTrue((self.root/'output/worker-receipt.json').is_file())

    def test_sample_cue_interval_uses_exact_output_end_frame(self):
        self.args['sample_seconds']=179/30
        end=179/30
        cues=[{'t':0,'file':'start.wav'}, {'t':178/30,'file':'last-frame.wav'},
              {'t':math.nextafter(end,-math.inf),'file':'just-inside.wav'},
              {'t':end,'file':'at-end.wav'}, {'t':math.nextafter(end,math.inf),'file':'after-end.wav'},
              {'t':6,'file':'outside.wav'}]
        self.set_cues(cues)
        receipt=self.run_worker()
        scoped=json.loads((self.root/'output/sample-sfx-cues.json').read_text())
        self.assertEqual(scoped,cues[:3])
        self.assertEqual(receipt['frames'],179)
        status=json.loads((self.root/'output/automatic-guide-status.json').read_text())
        self.assertEqual((status['frames'],status['fps'],status['interval']),(179,30,'[0, frames/fps)'))
        self.assertEqual(json.loads((self.root/'output.input/run/sfx-cues.json').read_text()),cues)

    def test_repeated_cues_outside_six_second_sample_become_explicit_empty_list(self):
        cues=[{'t':6,'file':'same.wav'},{'t':8,'file':'same.wav'},{'t':9,'file':'same.wav'}]
        self.assertTrue(guide.repeated_sfx(cues))
        self.set_cues(cues)
        receipt=self.run_worker()
        self.assertEqual(json.loads((self.root/'output/sample-sfx-cues.json').read_text()),[])
        self.assertEqual(receipt['automatic_checks'],'passed')

    def test_one_frame_fractional_end_excludes_exact_boundary_without_epsilon(self):
        end=1/30
        cues=[{'t':0,'file':'start.wav'},{'t':math.nextafter(end,-math.inf),'file':'inside.wav'},
              {'t':end,'file':'boundary.wav'},{'t':math.nextafter(end,math.inf),'file':'outside.wav'}]
        self.set_cues(cues)
        output=self.root/'cue-scope';output.mkdir()
        plan=worker.native_plan(self.bundle,sample_seconds=end)
        selected=worker.guide_cues(self.bundle,output,plan)
        self.assertEqual(json.loads(selected.read_text()),cues[:2])
        self.assertEqual(plan['frames'],1)

    def test_explicit_sample_equal_to_full_duration_uses_original_cues(self):
        cues=[{'t':0,'file':'start.wav'},{'t':10,'file':'full-boundary.wav'}]
        self.set_cues(cues)
        output=self.root/'cue-scope';output.mkdir()
        plan=worker.native_plan(self.bundle,sample_seconds=10)
        selected=worker.guide_cues(self.bundle,output,plan)
        self.assertEqual(selected,self.bundle/'run/sfx-cues.json')
        self.assertEqual(json.loads(selected.read_text()),cues)
        self.assertFalse((output/'sample-sfx-cues.json').exists())

    def test_full_render_preserves_original_cue_list_and_repetition_failure(self):
        cues=[{'t':8,'file':'same.wav'},{'t':9,'file':'same.wav'}]
        self.set_cues(cues)
        original=(self.bundle/'run/sfx-cues.json').read_bytes()
        self.args['sample_seconds']=None
        with self.assertRaisesRegex(ValueError,'GUIDE_CHECK_FAILED'):self.run_worker()
        argv=next(c for c in self.commands if 'guide_check.py' in ' '.join(c))
        path=Path(argv[argv.index('--sfx-cues')+1])
        self.assertEqual(path,self.root/'output.input/run/sfx-cues.json')
        self.assertEqual(path.read_bytes(),original)
        self.assertFalse((self.root/'output/sample-sfx-cues.json').exists())
        self.assertEqual(json.loads((self.root/'output/automatic-guide.json').read_text())['repeated_sfx'],[[8,9,'same.wav']])
        self.assertEqual(json.loads((self.root/'output/automatic-guide-status.json').read_text())['exit_code'],2)
        self.assertFalse((self.root/'output/worker-receipt.json').exists())

    def test_exit_two_preserves_false_report_and_blocks_success_receipt(self):
        report={'pass':False,'issues':['음량 실패'],'integrated_lufs':-30}
        with self.assertRaisesRegex(ValueError,'GUIDE_CHECK_FAILED'):self.run_worker(guide_result=(2,report))
        self.assertEqual(json.loads((self.root/'output/automatic-guide.json').read_text()),report)
        status=json.loads((self.root/'output/automatic-guide-status.json').read_text())
        self.assertEqual((status['decision'],status['exit_code']),('failed',2))
        self.assertEqual(status['task_id'],self.args['task_id'])
        self.assertFalse((self.root/'output/worker-receipt.json').exists())

    def test_exit_one_preserves_structured_error_and_stderr(self):
        report={'mp4':'fixture','error':'오디오 트랙 없음'}
        with self.assertRaisesRegex(ValueError,'GUIDE_CHECK_FAILED'):self.run_worker(guide_result=(1,report))
        self.assertEqual(json.loads((self.root/'output/automatic-guide.json').read_text()),report)
        status=json.loads((self.root/'output/automatic-guide-status.json').read_text())
        self.assertEqual((status['decision'],status['exit_code']),('failed',1))
        self.assertEqual((self.root/'output/automatic-guide.stderr.log').read_bytes(),b'fixture diagnostics')
        self.assertFalse((self.root/'output/worker-receipt.json').exists())

    def test_missing_original_cues_remains_missing_and_checker_blocks(self):
        self.set_cues(None,missing=True)
        with self.assertRaisesRegex(ValueError,'GUIDE_CHECK_FAILED'):self.run_worker()
        argv=next(c for c in self.commands if 'guide_check.py' in ' '.join(c))
        self.assertNotIn('--sfx-cues',argv)
        self.assertFalse((self.root/'output/sample-sfx-cues.json').exists())
        self.assertFalse(json.loads((self.root/'output/automatic-guide.json').read_text())['pass'])
        self.assertFalse((self.root/'output/worker-receipt.json').exists())

    def test_unpinned_archive_cues_are_never_used(self):
        self.set_cues([{'t':0,'file':'untrusted.wav'}],pinned=False)
        with self.assertRaisesRegex(ValueError,'UNPINNED_SFX_CUES'):self.run_worker()
        self.assertFalse(any('guide_check.py' in ' '.join(c) for c in self.commands))
        status=json.loads((self.root/'output/automatic-guide-status.json').read_text())
        self.assertFalse(status['command_executed'])
        self.assertEqual(status['code'],'SFX_CUE_INPUT_INVALID')
        self.assertFalse((self.root/'output/worker-receipt.json').exists())

    def test_invalid_structured_success_cannot_create_success_receipt(self):
        with self.assertRaisesRegex(ValueError,'GUIDE_CHECK_FAILED'):
            self.run_worker(guide_result=(0,{'error':'missing pass'}))
        self.assertFalse((self.root/'output/worker-receipt.json').exists())

    def test_archive_traversal_rejected_on_linux_before_process(self):
        with zipfile.ZipFile(self.archive,'a') as z:z.writestr('../escape',b'bad')
        args={**self.args,'input_sha256':worker.digest(self.archive)}
        with patch.object(worker.sys,'platform','linux'),patch.object(worker.shutil,'which',return_value='/fixture/ffmpeg'), \
             patch.object(worker.subprocess,'run') as proc:
            with self.assertRaisesRegex(ValueError,'ZIP_UNSAFE_MEMBER'):
                worker.run(self.archive,self.root/'output',**args)
            proc.assert_not_called()
        self.assertFalse((self.root/'escape').exists())


if __name__=='__main__':unittest.main()
