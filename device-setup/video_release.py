"""Video-only reversible source overlay. Never changes config, queue or service.

Plan before applying; retain preexisting untracked Mac edits. Existing source is
three-way merged except the two small video host hooks, which are insert-only.
"""
import ast,hashlib,json,os,re,subprocess,tempfile
from pathlib import Path

BASE='c3d851e0a37c1334314beea7f86ba7bea693e458'
MODIFIED=('auto-dev-agent/ide_bridge.py','auto-dev-agent/headless_codex.py','영상편집기능/editor/slack_upload.py')
NEW=('auto-dev-agent/video_cloud.py','auto-dev-agent/video_cloud_pipeline.py','auto-dev-agent/video_drive_output.py',
 'auto-dev-agent/video_journal.py','auto-dev-agent/video_official_cli.py','auto-dev-agent/video_task_port.py',
 'auto-dev-agent/video_template_contract.py','auto-dev-agent/CLOUD_VIDEO.md','영상편집기능/editor/cloud_ffmpeg.py',
 'device-setup/video_release.py','device-setup/video_smoke.py','device-setup/video-cloud.example.json','device-setup/video_trial_preflight.py')
TESTS=('test_video_cloud.py','test_video_cloud_pipeline.py','test_video_cloud_fair_queue.py','test_video_drive_output.py',
 'test_cloud_ffmpeg_worker.py','test_video_official_cli.py','test_video_template_contract.py','test_video_release.py','test_video_task_port.py','test_video_trial_preflight.py')

def sha(data):return hashlib.sha256(data).hexdigest()

def overlay(path,local,base,desired):
 if local==desired:return local
 if local==base:return desired
 if path=='auto-dev-agent/ide_bridge.py':
  signature=next(l for l in desired.splitlines(keepends=True) if l.startswith(b'def advance('))
  start=desired.index(signature)+len(signature);end=desired.index(b"    if route.get('execution_target')",start);addition=desired[start:end]
  if addition in local:return local
  if local.count(signature)!=1:raise ValueError('AMBIGUOUS_LOCAL_ADVANCE')
  return local.replace(signature,signature+addition,1)
 if path=='auto-dev-agent/headless_codex.py':
  old=b"body = RULES.read_text() + '\\n' + prompt";new=old+b' + video_cloud.local_instructions(route)'
  if new in local:return local
  if local.count(old)!=1 or local.count(b'import execution_metrics\n')!=1:raise ValueError('LOCAL_HEADLESS_HOOK_CONFLICT')
  value=local.replace(old,new,1)
  return value if b'import video_cloud\n' in value else value.replace(b'import execution_metrics\n',b'import execution_metrics\nimport video_cloud\n',1)
 with tempfile.TemporaryDirectory() as temp:
  paths=[Path(temp)/name for name in ('local','base','desired')]
  for p,data in zip(paths,(local,base,desired)):p.write_bytes(data)
  result=subprocess.run(['git','merge-file','-p',*map(str,paths)],capture_output=True)
  if result.returncode:raise ValueError('LOCAL_SOURCE_MERGE_CONFLICT:'+path)
  return result.stdout

def plan(source,operating):
 source=Path(source).resolve();operating=Path(operating).resolve();result={}
 for path in (*MODIFIED,*NEW,*(str(Path('auto-dev-agent')/n) for n in TESTS)):
  target=operating/path
  if target.is_symlink() or not target.resolve().is_relative_to(operating):raise ValueError('LOCAL_SOURCE_SYMLINK')
  desired=(source/path).read_bytes();before=target.read_bytes() if target.exists() else None
  if before is not None and path in MODIFIED:
   base=subprocess.check_output(['git','-C',str(source),'show',BASE+':'+path]);desired=overlay(path,before,base,desired)
  elif before is not None and before!=desired:raise ValueError('EXISTING_UNTRACKED_VIDEO_SOURCE_CONFLICT:'+path)
  if path.endswith('.py'):ast.parse(desired.decode('utf-8'),filename=path)
  if before!=desired:result[path]=dict(before=before,after=desired)
 return result

def apply(changes,operating,backup,*,main_sha):
 if not re.fullmatch('[a-f0-9]{40}',main_sha):raise ValueError('EXACT_MAIN_RELEASE_REQUIRED')
 operating=Path(operating).resolve();backup=Path(backup).absolute()
 if backup.exists() or backup.resolve()!=backup:raise ValueError('NEW_PRIVATE_BACKUP_REQUIRED')
 for path,entry in changes.items():
  target=operating/path;now=target.read_bytes() if target.exists() else None
  if now!=entry['before']:raise ValueError('LOCAL_SOURCE_CHANGED_SINCE_PLAN:'+path)
 backup.mkdir(parents=True,mode=0o700);records={}
 # Save every original before replacing any code. No credentials/DB/config or
 # customer assets are selected by this manifest.
 for path,entry in changes.items():
  if entry['before'] is not None:
   target=backup/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(entry['before']);target.chmod(0o600)
  records[path]=dict(before_sha256=sha(entry['before']) if entry['before'] is not None else None,after_sha256=sha(entry['after']))
 receipt=dict(source_repository='hongdegree-spec/03reels',source_ref='refs/heads/main',source_sha=main_sha,
              files=records,config_changed=False,queue_changed=False,service_restarted=False,cloud_activated=False)
 (backup/'receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
 for path,entry in changes.items():
  target=operating/path;target.parent.mkdir(parents=True,exist_ok=True)
  if (target.read_bytes() if target.exists() else None)!=entry['before']:raise ValueError('LOCAL_SOURCE_CHANGED_DURING_APPLY:'+path)
  with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as stream:stream.write(entry['after']);temp=Path(stream.name)
  temp.chmod(target.stat().st_mode & 0o777 if target.exists() else 0o644);os.replace(temp,target)
 return receipt

def restore(backup,operating):
 backup=Path(backup).resolve();operating=Path(operating).resolve();receipt=json.loads((backup/'receipt.json').read_text(encoding='utf-8'))
 for path,record in receipt['files'].items():
  target=operating/path;current=sha(target.read_bytes()) if target.exists() else None
  if current not in (record['before_sha256'],record['after_sha256']):raise ValueError('USER_EDIT_AFTER_RELEASE_REFUSE_ROLLBACK:'+path)
  if record['before_sha256'] is not None and sha((backup/path).read_bytes())!=record['before_sha256']:raise ValueError('BACKUP_CHANGED')
 for path,record in receipt['files'].items():
  target=operating/path
  if record['before_sha256'] is None:
   if target.exists():target.unlink() # Only our exact newly-created source hash.
  else:target.write_bytes((backup/path).read_bytes())
 return dict(restored=True,config_changed=False,queue_changed=False)
