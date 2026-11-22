"""Worker parser/command-path fixtures; no real FFmpeg/media runs on the Mac."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

spec=importlib.util.spec_from_file_location('cloud_ffmpeg',Path(__file__).resolve().parents[1]/'영상편집기능/editor/cloud_ffmpeg.py')
worker=importlib.util.module_from_spec(spec);spec.loader.exec_module(worker)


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

    def test_worker_control_path_with_stubbed_media_commands(self):
        commands=[]
        def fake_run(argv,**kwargs):
            commands.append(argv)
            if argv[0].endswith('ffprobe'):
                final=Path(argv[-1]).name=='review.mp4'
                n=180 if final else 150
                data={'streams':[{'codec_type':'video','codec_name':'h264','width':1080,'height':1920,
                                  'r_frame_rate':'30/1','nb_frames':str(n)}, {'codec_type':'audio','codec_name':'aac'}],
                      'format':{'duration':str(n/30)}}
                out=json.dumps(data).encode()
            elif '-version' in argv:out=b'ffmpeg fixture version\n'
            elif '-n' in argv:
                Path(argv[-1]).write_bytes(b'fixture encoded bytes');out=b''
            elif 'guide_check.py' in ' '.join(argv):out=b'{"pass":true}\n'
            else:out=b''
            return SimpleNamespace(returncode=0,stdout=out,stderr=b'')
        with patch.object(worker.sys,'platform','linux'),patch.object(worker.shutil,'which',side_effect=lambda x:'/fixture/'+x), \
             patch.object(worker.shutil,'disk_usage',return_value=SimpleNamespace(free=10**12)), \
             patch.object(worker.os,'getloadavg',return_value=(0,0,0)),patch.object(worker.os,'cpu_count',return_value=8), \
             patch.object(worker.subprocess,'run',side_effect=fake_run):
            receipt=worker.run(self.archive,self.root/'output',**self.args)
        self.assertEqual(receipt['decision'],'needs_review')
        self.assertEqual(receipt['missing_reviews'],['visual','sync','whole_audio_asr','listening'])
        self.assertEqual(receipt['frames'],180)
        self.assertEqual(receipt['input_sha256'],self.args['input_sha256'])
        self.assertTrue(any('guide_check.py' in ' '.join(c) for c in commands))
        self.assertTrue(all('hyperframes' not in ' '.join(c).lower() for c in commands))
        self.assertTrue((self.root/'output/worker-receipt.json').is_file())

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
