"""FFmpeg-only Linux worker for pinned native-editor PNG scenes.

No network/authentication/Slack/HyperFrames code. Cloud provenance is checked by
the caller's authenticated task adapter; Linux alone is not Cloud attestation.
"""
import argparse
from html.parser import HTMLParser
import importlib.util
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile
import os


def check(condition, code):
    if not condition:
        raise ValueError(code)


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def identity(path):
    s = path.stat()
    return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns]


def inside(root, name):
    check(isinstance(name, str) and not Path(name).is_absolute() and '..' not in Path(name).parts, 'ASSET_PATH')
    p = root / name
    check(p.resolve() == p and p.is_file(), 'ASSET_MISSING_OR_SYMLINK')
    return p


class Tags(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def frames(seconds, fps):
    value = float(seconds) * fps
    check(math.isfinite(value) and abs(value-round(value)) < 1e-5, 'NON_FRAME_TIME')
    return round(value)


def native_plan(bundle, *, sample_seconds=None):
    """Reuse existing cuts/source binding/PNG timings; never execute scene JS."""
    bundle = Path(bundle).resolve()
    manifest = json.loads(inside(bundle, 'manifest.json').read_text())
    pins = {}
    for item in manifest['files']:
        name = item['path']
        check(name not in pins, 'DUPLICATE_MANIFEST_PATH')
        p = inside(bundle, name)
        check(p.stat().st_size == item['bytes'] and digest(p) == item['sha256'], 'INPUT_SHA_MISMATCH')
        pins[name] = dict(sha256=item['sha256'], identity=identity(p))
    def asset(name):
        check(name in pins, 'UNPINNED_INPUT')
        return name
    cuts = json.loads(inside(bundle, asset('project/cuts.json')).read_text())
    binding_path = inside(bundle, 'qa/source-binding.json')
    binding = json.loads(binding_path.read_text())
    check(len(cuts['cuts']) == len(binding['cuts']) and binding.get('all_active_footage_and_voice'), 'SOURCE_BINDING')
    fps = 30
    total = frames(cuts['duration'], fps)
    check(total == cuts['frames'] and total > 0, 'TIMELINE_FRAME_COUNT')
    root_html = inside(bundle, asset('project/index.html')).read_text()
    root_tags = Tags(root_html).tags
    audio = [a for t,a in root_tags if t == 'audio']
    check(len(audio) == 1, 'UNSUPPORTED_AUDIO_LAYOUT')
    mix = asset('project/' + audio[0]['src'])
    title_end = re.search(r'\.set\("#title",\{autoAlpha:0\},([0-9.]+)\)', root_html)
    check(title_end and '.to(' not in root_html and '.fromTo(' not in root_html, 'UNSUPPORTED_GLOBAL_MOTION')
    end_title = frames(title_end[1], fps)
    title = asset('project/assets/title.png')
    limit = total if sample_seconds is None else frames(sample_seconds, fps)
    check(0 < limit <= total, 'SAMPLE_RANGE')
    result = []
    offset = 0
    for index, cut in enumerate(cuts['cuts']):
        check(re.fullmatch('[A-Za-z0-9_-]+', cut['id']), 'CUT_ID')
        duration = frames(cut['duration'], fps)
        check(duration > 0 and frames(cut['start'], fps) == offset, 'NONCONTIGUOUS_CUTS')
        html = inside(bundle, asset('project/' + cut['id'] + '.html')).read_text()
        tags = Tags(html).tags
        videos = [a for t,a in tags if t == 'video']
        check(len(videos) == 1 and videos[0].get('data-volume') == '0'
              and videos[0].get('data-media-start') == '0', 'UNSUPPORTED_SCENE_AUDIO_OR_SEEK')
        check(not any(t in ('audio','canvas','svg','iframe') for t,a in tags), 'UNSUPPORTED_SCENE_ELEMENT')
        check('transform:scale(1)' in html and '.to(' not in html, 'UNSUPPORTED_CAMERA')
        opening = '.fromTo(".camera",{scale:1.22},{scale:1,duration:0.1,ease:"power2.out"},0)'
        zoom = html.count('.fromTo(') == 1 and opening in html and index == 0
        check('.fromTo(' not in html or zoom, 'UNSUPPORTED_SCENE_MOTION')
        source = asset('project/' + videos[0]['src'])
        check(binding['cuts'][index]['id'] == cut['id']
              and binding['cuts'][index]['proxy_sha256'] == pins[source]['sha256'], 'PROXY_SOURCE_BINDING')
        overlays = []
        for a in sorted((a for t,a in tags if t == 'img'), key=lambda a:int(a['data-track-index'])):
            check(a.get('style','').replace(' ','') == 'left:0;top:0;width:1080px;height:1920px;', 'UNSUPPORTED_PNG_LAYOUT')
            start = frames(a['data-start'], fps)
            end = start + frames(a['data-duration'], fps)
            check(0 <= start < end <= duration, 'OVERLAY_RANGE')
            overlays.append(dict(path=asset('project/' + a['src']), start=start, end=end))
        if offset < end_title:
            overlays.append(dict(path=title, start=0, end=min(duration,end_title-offset)))
        if offset < limit:
            n = min(duration, limit-offset)
            result.append(dict(id=cut['id'], source=source, frames=n, opening_zoom=zoom,
                               overlays=[{**o,'end':min(o['end'],n)} for o in overlays if o['start'] < n]))
        offset += duration
    check(offset == total, 'TIMELINE_DURATION')
    return dict(schema_version=1, fps=fps, width=1080, height=1920, frames=limit,
                audio=mix, cuts=result, pins=pins,
                source_binding_sha256=digest(binding_path), source_binding=binding,
                full_project_frames=total)


def guide_cues(bundle, output, plan):
    """Use [0, actual frames/fps) for a shortened sample; preserve full input."""
    name='run/sfx-cues.json'
    source=bundle/name
    if not source.exists():
        return None  # Missing is not an explicit empty list; existing checker blocks it.
    check(name in plan['pins'], 'UNPINNED_SFX_CUES')
    source=inside(bundle,name)
    check(identity(source)==plan['pins'][name]['identity'], 'SFX_CUES_CHANGED')
    if plan['frames']==plan['full_project_frames']:
        return source
    cues=json.loads(source.read_text())
    # Reuse all existing cue validation, including malformed cues outside the
    # sample; never turn invalid input into an apparently valid empty list.
    spec=importlib.util.spec_from_file_location('cloud_guide_cue_validation',Path(__file__).with_name('guide_check.py'))
    checker=importlib.util.module_from_spec(spec);spec.loader.exec_module(checker)
    checker.validate_cues(cues)
    # No epsilon or rounding: an event at exactly frames/fps is outside.
    # Use the same division as the rendered timeline, including fractional fps times.
    end=plan['frames']/plan['fps']
    scoped=[c for c in cues if c['t']<end]
    dest=output/'sample-sfx-cues.json'
    dest.write_text(json.dumps(scoped,ensure_ascii=False,allow_nan=False,indent=2)+'\n')
    return dest


def audit_guide(bundle, output, plan, commands, binding):
    """Persist both successful and failed structured checker output before raising."""
    report_path=output/'automatic-guide.json'
    status_path=output/'automatic-guide-status.json'
    status=dict(schema_version=1,stage='automatic_guide',decision='failed',**binding,
                frames=plan['frames'],fps=plan['fps'],interval='[0, frames/fps)',
                full_project_frames=plan['full_project_frames'],exit_code=None,command_executed=False)
    def save_status():
        status_path.write_text(json.dumps(status,ensure_ascii=False,allow_nan=False,indent=2)+'\n')
    try:
        cue_path=guide_cues(bundle,output,plan)
    except (ValueError,OSError) as exc:
        report_path.write_text(json.dumps(dict(error=str(exc),stage='sfx_cues',**binding),ensure_ascii=False)+'\n')
        status['code']='SFX_CUE_INPUT_INVALID';save_status()
        raise
    guide=Path(__file__).with_name('guide_check.py')
    check(guide.is_file(), 'EXISTING_GUIDE_CHECK_MISSING')
    args=[sys.executable,'-B',str(guide),str(output/'review.mp4')]
    if cue_path is not None:args+=['--sfx-cues',str(cue_path)]
    status['cue_input']=(dict(path=str(cue_path),sha256=digest(cue_path),
                              scope='full' if cue_path==bundle/'run/sfx-cues.json' else 'sample')
                         if cue_path is not None else None)
    try:
        result=subprocess.run(args,capture_output=True,timeout=900)
    except (subprocess.TimeoutExpired,OSError) as exc:
        report_path.write_text(json.dumps(dict(error='GUIDE_EXECUTION_FAILED',kind=type(exc).__name__)))
        status['code']='GUIDE_EXECUTION_FAILED';save_status()
        commands.append(dict(argv=args,exit_code=None))
        raise ValueError('GUIDE_EXECUTION_FAILED') from exc
    commands.append(dict(argv=args,exit_code=result.returncode))
    status.update(exit_code=result.returncode,command_executed=True)
    (output/'automatic-guide.stdout.log').write_bytes(result.stdout)
    (output/'automatic-guide.stderr.log').write_bytes(result.stderr)
    try:
        report=json.loads(result.stdout)
        check(isinstance(report,dict), 'GUIDE_RESPONSE_NOT_STRUCTURED')
    except (ValueError,UnicodeError):
        report_path.write_text(json.dumps(dict(error='GUIDE_RESPONSE_NOT_STRUCTURED',exit_code=result.returncode)))
        status['code']='GUIDE_RESPONSE_NOT_STRUCTURED';save_status()
        raise ValueError('GUIDE_RESPONSE_NOT_STRUCTURED') from None
    # Preserve exit 2 pass:false and exit 1 {error:...} exactly as emitted.
    report_path.write_bytes(result.stdout)
    passed=result.returncode==0 and report.get('pass') is True
    status.update(decision='passed' if passed else 'failed',report_sha256=digest(report_path))
    if not passed:status['code']='GUIDE_CHECK_FAILED'
    save_status()
    check(passed,'GUIDE_CHECK_FAILED')
    return dict(report=report_path.name,sha256=status['report_sha256'],cue_input=status['cue_input'])


def run(archive, output, *, task_id, operation_id, input_sha256, revision, sample_seconds=None):
    # Enforced before any binary discovery or process creation. There is no CLI override.
    check(sys.platform == 'linux', 'CLOUD_LINUX_REQUIRED_NO_LOCAL_RENDER')
    check(task_id and re.fullmatch('[a-f0-9]{64}', operation_id)
          and type(revision) is int and revision>0, 'TASK_OPERATION_BINDING_REQUIRED')
    ff, fp = shutil.which('ffmpeg'), shutil.which('ffprobe')
    check(ff and fp, 'REMOTE_FFMPEG_MISSING')
    archive, output = Path(archive).absolute(), Path(output).absolute()
    check(output.resolve() == output and not output.exists(), 'OUTPUT_EXISTS_OR_SYMLINK')
    output.parent.mkdir(parents=True,exist_ok=True)
    check(archive.resolve()==archive and archive.is_file() and digest(archive)==input_sha256, 'PRIVATE_INPUT_SHA_MISMATCH')
    bundle=output.with_name(output.name+'.input')
    check(bundle.resolve()==bundle and not bundle.exists(), 'EXTRACTION_TARGET_EXISTS')
    with zipfile.ZipFile(archive) as z:
        names=[x.filename for x in z.infolist()]
        check(len(names)==len(set(names)) and 0<len(names)<=10000, 'ZIP_MEMBER_COUNT_OR_DUPLICATE')
        total=sum(x.file_size for x in z.infolist())
        check(total<=64*1024**3, 'ZIP_EXPANDED_SIZE')
        for member in z.infolist():
            p=Path(member.filename)
            mode=(member.external_attr>>16)&0o170000
            check(not p.is_absolute() and '..' not in p.parts and '\\' not in member.filename
                  and mode in (0,0o100000,0o040000), 'ZIP_UNSAFE_MEMBER')
        check(shutil.disk_usage(output.parent).free>=20*1024**3+total, 'REMOTE_DISK_WAIT')
        check(os.getloadavg()[0]<=(os.cpu_count() or 1)*.95, 'REMOTE_CPU_WAIT')
        bundle.mkdir()
        z.extractall(bundle)
    plan = native_plan(bundle, sample_seconds=sample_seconds)
    output.mkdir(parents=True)
    commands = []
    def execute(args):
        result = subprocess.run(args, capture_output=True, timeout=900)
        commands.append(dict(argv=args, exit_code=result.returncode))
        check(result.returncode == 0, 'REMOTE_MEDIA_COMMAND_FAILED')
        return result.stdout
    def probe(p):
        return json.loads(execute([fp,'-v','error','-show_streams','-show_format','-of','json',str(p)]))
    version = execute([ff,'-version']).decode().splitlines()[0]
    cut_outputs = []
    for index, cut in enumerate(plan['cuts']):
        p = inside(bundle,cut['source'])
        v = next(s for s in probe(p)['streams'] if s['codec_type'] == 'video')
        check((v['width'],v['height'],v['r_frame_rate']) == (1080,1920,'30/1'), 'PROXY_FORMAT')
        # Existing editor allows a one-frame end hold; reject larger gaps.
        check(int(v['nb_frames']) >= cut['frames']-1, 'PROXY_SHORTER_THAN_CUT')
        args=[ff,'-hide_banner','-nostdin','-nostats','-filter_complex_threads','1','-i',str(p)]
        for o in cut['overlays']:
            args += ['-loop','1','-framerate','30','-i',str(inside(bundle,o['path']))]
        chain=f"[0:v]fps=30,tpad=stop_mode=clone:stop_duration=0.034,trim=end_frame={cut['frames']},setpts=PTS-STARTPTS"
        if cut['opening_zoom']:
            scale='1+0.22*pow(max(0,1-n/3),3)'
            chain += f",scale=w='ceil(iw*({scale})/2)*2':h='ceil(ih*({scale})/2)*2':eval=frame,crop=1080:1920:(iw-1080)/2:(ih-1920)*0.42"
        filters=[chain+',setsar=1[v0]']
        for j,o in enumerate(cut['overlays'],1):
            enable=f"gte(t,{o['start']/30-1e-7:.9f})*lt(t,{o['end']/30-1e-7:.9f})"
            filters.append(f"[v{j-1}][{j}:v]overlay=0:0:eof_action=repeat:shortest=1:enable='{enable}'[v{j}]")
        dest=output/f'{index:03d}.mp4'
        args += ['-filter_complex',';'.join(filters),'-map',f"[v{len(cut['overlays'])}]",'-frames:v',str(cut['frames']),
                 '-an','-r','30','-fps_mode','cfr','-c:v','libx264','-preset','fast','-crf','18','-threads','2',
                 '-bf','0','-g','30','-pix_fmt','yuv420p','-video_track_timescale','90000','-movflags','+faststart','-n',str(dest)]
        execute(args)
        cut_outputs.append((dest,cut['frames']))
    concat=output/'cuts.ffconcat'
    check(all("'" not in str(p) and '\n' not in str(p) for p,n in cut_outputs), 'CONCAT_PATH')
    concat.write_text('ffconcat version 1.0\n'+''.join(f"file '{p}'\nduration {n/30:.9f}\n" for p,n in cut_outputs))
    mp4=output/'review.mp4'
    execute([ff,'-hide_banner','-nostdin','-nostats','-f','concat','-safe','0','-i',str(concat),
             '-i',str(inside(bundle,plan['audio'])),'-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','aac',
             '-b:a','192k','-ar','48000','-ac','2','-t',str(plan['frames']/30),'-map_metadata','-1','-movflags','+faststart','-n',str(mp4)])
    pr=probe(mp4)
    video=next(s for s in pr['streams'] if s['codec_type']=='video')
    audio=next(s for s in pr['streams'] if s['codec_type']=='audio')
    check(video['codec_name']=='h264' and audio['codec_name']=='aac' and int(video['nb_frames'])==plan['frames']
          and video['width']==1080 and video['height']==1920 and video['r_frame_rate']=='30/1'
          and abs(float(pr['format']['duration'])-plan['frames']/30)<=1/30+1e-6, 'OUTPUT_PROBE')
    execute([ff,'-v','error','-xerror','-i',str(mp4),'-f','null','-'])
    # Reuse the existing audio/silence/SFX checker; this does not certify visual/listening/ASR.
    automatic_guide=audit_guide(bundle,output,plan,commands,dict(task_id=task_id,operation_id=operation_id,
                               revision=revision,input_sha256=input_sha256))
    for name,pin in plan['pins'].items():
        check(identity(inside(bundle,name))==pin['identity'], 'INPUT_CHANGED_DURING_RENDER')
    receipt=dict(schema_version=1,task_id=task_id,operation_id=operation_id,engine='ffmpeg',revision=revision,
                 input_sha256=input_sha256,output_sha256=digest(mp4),
                 worker_platform=sys.platform,ffmpeg_version=version,commands=commands,
                 input_manifest_sha256=digest(bundle/'manifest.json'),source_binding_sha256=plan['source_binding_sha256'],
                 output=dict(name=mp4.name,bytes=mp4.stat().st_size,sha256=digest(mp4)),frames=plan['frames'],
                 duration=plan['frames']/30,automatic_checks='passed',decision='needs_review',
                 automatic_guide=automatic_guide,
                 missing_reviews=['visual','sync','whole_audio_asr','listening'],hyperframes_count=0)
    (output/'worker-receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')
    return receipt


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('archive',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--task-id',required=True)
    p.add_argument('--operation-id',required=True)
    p.add_argument('--input-sha256',required=True)
    p.add_argument('--revision',required=True,type=int)
    p.add_argument('--sample-seconds',type=float)
    a=p.parse_args()
    print(json.dumps(run(a.archive,a.output,task_id=a.task_id,operation_id=a.operation_id,
                         input_sha256=a.input_sha256,revision=a.revision,sample_seconds=a.sample_seconds),ensure_ascii=False))


if __name__=='__main__':
    main()
