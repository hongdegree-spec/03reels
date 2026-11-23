"""Exact new video trial read/ACK only; no download, render, post or routing.

Dot root alone posts the trigger. The approved runtime manifest chooses one
receiver. A Mac must reject a PC trial before any Slack read, and vice versa.
Credentials stay in the existing scoped Slack SDK. No OAuth/membership changes.
"""
import argparse,json,platform,re,sqlite3,subprocess,sys,time
from contextlib import closing
from decimal import Decimal
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'auto-dev-agent'),str(ROOT/'content-pipeline')]
from video_cloud import fingerprint,require

def device():
 if platform.system()=='Darwin':return 'mac'
 if platform.system()=='Windows' or platform.system()=='Linux' and 'wsl2' in platform.release().lower():return 'pc'
 return None

def source(expected):
 sha=subprocess.check_output(['git','-C',str(ROOT),'rev-parse','HEAD'],text=True).strip()
 remote=subprocess.check_output(['git','-C',str(ROOT),'remote','get-url','origin'],text=True).strip()
 clean=not subprocess.check_output(['git','-C',str(ROOT),'status','--porcelain'],text=True).strip()
 require(sha==expected and clean and remote=='https://github.com/hongdegree-spec/03reels.git','CLEAN_EXACT_OFFICIAL_VIDEO_SOURCE_REQUIRED')
 from verify_source import verify
 require(verify(ROOT).get('verified') is True,'VIDEO_SOURCE_MANIFEST_REQUIRED')
 return sha

def guard(manifest,actual_device):
 require(manifest.get('approved') is True and manifest.get('approval_evidence'),'EXACT_TRIAL_RELEASE_REQUIRED')
 require(manifest.get('receiver_device')==actual_device and actual_device in ('mac','pc'),'EXPLICIT_TRIAL_RECEIVER_MISMATCH')
 require(re.fullmatch('[a-f0-9]{32}',manifest.get('trial_id','')) and manifest.get('cutover')
         and manifest.get('expected_text') and manifest['trial_id'] in manifest['expected_text'],'BOUNDED_UNIQUE_TRIAL_TRIGGER_REQUIRED')
 require(manifest.get('channel_id')!='C0CDRTGJU1K','ISOLATED_VIDEO_CHANNEL_REQUIRED')
 require(manifest['expected_text'].startswith('PC로 ' if actual_device=='pc' else '맥북으로 '),'EXPLICIT_TRIGGER_DEVICE_REQUIRED')

def read_ack(manifest,slack,*,source_sha,actual_device,state_root,clock=time.time):
 guard(manifest,actual_device)
 auth=slack.verify_connection()
 require(all(auth.get(k)==manifest[k] for k in ('team_id','channel_id','approver_id')),'ACTUAL_TRIAL_SLACK_SCOPE_REQUIRED')
 ts=manifest.get('root_ts');require(isinstance(ts,str) and re.fullmatch(r'[1-9]\d*\.\d{6}',ts)
    and Decimal(str(manifest['cutover']))<Decimal(ts)<=Decimal(str(clock()+5)),'NEW_EXACT_TRIAL_ROOT_REQUIRED')
 result=slack.call('conversations.history',dict(channel=manifest['channel_id'],oldest=ts,latest=ts,inclusive='true',limit=1))
 rows=result.get('messages',[])
 require(result.get('ok') is True and len(rows)==1 and not result.get('has_more')
    and not result.get('response_metadata',{}).get('next_cursor'),'ONE_EXACT_TRIAL_MESSAGE_REQUIRED')
 message=rows[0]
 require(message.get('ts')==ts and message.get('user')==manifest['approver_id'] and not message.get('bot_id')
    and not message.get('subtype') and not message.get('edited') and message.get('text')==manifest['expected_text']
    and message.get('thread_ts') in (None,ts),'ACTUAL_OWNER_TRIAL_ROOT_REQUIRED')
 root=Path(state_root).absolute();require(root.resolve()==root,'ISOLATED_ACK_STATE_REQUIRED');root.mkdir(parents=True,exist_ok=True)
 key=fingerprint([manifest['trial_id'],manifest['channel_id'],ts,source_sha,actual_device])
 receipt=dict(acknowledged=True,stage='received_only',operation_id=key,source_sha=source_sha,device=actual_device,
              channel_id=manifest['channel_id'],root_ts=ts,download_started=False,cloud_started=False,slack_posted=False)
 with closing(sqlite3.connect(root/'video-trial-ack.sqlite3')) as db,db:
  db.execute('CREATE TABLE IF NOT EXISTS ack(trial TEXT PRIMARY KEY,event TEXT,receipt TEXT)')
  old=db.execute('SELECT event,receipt FROM ack WHERE trial=?',(manifest['trial_id'],)).fetchone()
  require(not old or old[0]==key,'TRIAL_ALREADY_BOUND_TO_ANOTHER_EVENT_OR_RELEASE')
  if not old:db.execute('INSERT INTO ack VALUES(?,?,?)',(manifest['trial_id'],key,json.dumps(receipt,sort_keys=True)))
 return dict(receipt,duplicate=bool(old))

if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--expected-sha',required=True);p.add_argument('--manifest',required=True)
 p.add_argument('--ack-state');args=p.parse_args()
 try:
  manifest=json.loads(Path(args.manifest).read_text(encoding='utf-8'));guard(manifest,device());sha=source(args.expected_sha)
  if not args.ack_state:print(json.dumps(dict(source_sha=sha,device=device(),source_preflight=True,actual_slack_ack=False)));raise SystemExit(0)
  from slack_api import Slack
  state=Path(args.ack_state).absolute();state.mkdir(parents=True,exist_ok=True)
  require(state.resolve()==state,'ISOLATED_ACK_STATE_REQUIRED')
  client=Slack({k:manifest[k] for k in ('team_id','channel_id','approver_id')},state/'readback-outbox.sqlite3')
  try:print(json.dumps(read_ack(manifest,client,source_sha=sha,actual_device=device(),state_root=state),ensure_ascii=False))
  finally:client.close()
 except (ValueError,RuntimeError,OSError,subprocess.CalledProcessError):
  print(json.dumps(dict(state='blocked',actual_slack_ack=False,reason='SOURCE_ROLE_OR_EXISTING_SLACK_AUTH_UNVERIFIED',new_permissions=False)));raise SystemExit(2)
