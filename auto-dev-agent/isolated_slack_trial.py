"""Parent-gated one-request Slack trial preparation. No default I/O adapters.

The operator manifest and adapter proofs are trusted local inputs, never fields
parsed from Slack prose. Human channel messages are NEVER accepted here. The
ordinary Store.accept bot exclusion remains unchanged.
"""
import hashlib
from decimal import Decimal
import json
from pathlib import Path
import re
import time

from device_assignment import explicit_device
from device_dispatch import raw

KINDS=('control_post','download','cloud_create','render','return')
SOURCE_FIELDS=('trial_id','team_id','channel_id','bot_id','bot_user_id','source_folder_id','nonce','cloud_title')


def require(value,reason):
    if not value:raise ValueError(reason)


def trigger(manifest):
    return '03REELS_ISOLATED_SPM_V1 '+manifest['nonce']+' 다운로드·Cloud 짧은 검증 1건'


def readiness(m,now=None):
    now=time.time() if now is None else now
    missing=[]
    def need(ok,reason):
        if not ok:missing.append(reason)
    need(m.get('mode') in ('fixture','live_prepared'),'preparation_mode_no_execution')
    release=m.get('parent_release',{})
    need(release.get('approved') is True and release.get('evidence') and release.get('approved_by'),'parent_scope_and_posting_release_required')
    bot=m.get('bot_auth',{})
    need(bot.get('verified') is True and 0<=now-bot.get('observed_at',0)<=60,'fresh_existing_bot_auth_required')
    for dev in ('mac','pc'):
        proof=m.get('consumer_exclusion',{}).get(dev,{})
        need(proof.get('verified') is True and proof.get('evidence')
             and proof.get('mode') in ('bot_messages_excluded','no_active_consumer'),'actual_'+dev+'_consumer_exclusion_required')
    cli=m.get('official_cloud_cli',{})
    need(cli.get('login_verified') is True and 0<=now-cli.get('observed_at',0)<=60,'fresh_cli_auth_required')
    need(cli.get('environment_id') and cli.get('environment_id') in cli.get('observed_environment_ids',[])
         and cli.get('evidence_source')=='official_cli','actual_approved_cli_environment_required')
    need(cli.get('approved_target') is True,'cloud_target_scope_approval_required')
    for feature in ('same_task_followup','input_materialization','output_receipts','return_attachment'):
        need(m.get('interfaces',{}).get(feature) is True,'verified_'+feature+'_interface_required')
    need(m.get('prior_sample_exclusion',{}).get('verified') is True,'prior_spm_sample_exclusion_required')
    need(m.get('pc_download_profile_verified') is True,'pc_authenticated_download_profile_required')
    return dict(ready=not missing,blockers=missing,trigger=trigger(m),actual_e2e_verified=False)


class TrialInbox:
    def __init__(self,store,manifest, *, allowed_root,clock=time.time):
        self.store,self.m,self.clock=store,manifest,clock
        root=Path(allowed_root).absolute();directory=store.directory.absolute()
        require(root.resolve()==root and directory.resolve()==directory and directory.is_relative_to(root),
                'Isolated trial state root required; never use an operational queue')
        require(all(isinstance(manifest.get(k),str) and manifest[k] for k in SOURCE_FIELDS),'Exact trial scope required')
        require(re.fullmatch('[a-f0-9]{32}',manifest['trial_id']) and manifest['nonce']==manifest['trial_id'],'Unique trial nonce required')
        require(explicit_device(trigger(manifest)) is None,'Trial trigger cannot force a device')
        self.digest=hashlib.sha256(raw({k:manifest[k] for k in SOURCE_FIELDS}).encode()).hexdigest()
        with store.db:
            store.db.executescript('''
              CREATE TABLE IF NOT EXISTS isolated_trial(id TEXT PRIMARY KEY,digest TEXT,state TEXT,
                armed_at REAL,control_ts TEXT,cloud_candidate TEXT,selection TEXT);
              CREATE TABLE IF NOT EXISTS isolated_trial_proofs(stage TEXT PRIMARY KEY,body TEXT);
              CREATE TABLE IF NOT EXISTS isolated_trial_effects(kind TEXT PRIMARY KEY,id TEXT,request TEXT,receipt TEXT);
            ''')
            old=store.db.execute('SELECT digest FROM isolated_trial WHERE id=?',(manifest['trial_id'],)).fetchone()
            require(not store.db.execute('SELECT 1 FROM isolated_trial WHERE id!=?',(manifest['trial_id'],)).fetchone(),
                    'One trial per isolated database required')
            require(not old or old[0]==self.digest,'Immutable trial scope conflict')
            store.db.execute("INSERT OR IGNORE INTO isolated_trial VALUES(?,?,'prepared',0,NULL,NULL,NULL)",
                             (manifest['trial_id'],self.digest))

    def state(self):
        return dict(self.store.db.execute('SELECT * FROM isolated_trial WHERE id=?',(self.m['trial_id'],)).fetchone())

    def arm(self):
        check=readiness(self.m,self.clock());require(check['ready'],'Trial blockers: '+','.join(check['blockers']))
        with self.store.db:
            self.store.db.execute("UPDATE isolated_trial SET state='armed',armed_at=? WHERE id=? AND state='prepared'",(self.clock(),self.m['trial_id']))
        return check

    def accept_control(self, *, team_id,channel_id,message):
        require(readiness(self.m,self.clock())['ready'],'Trial is not currently released/ready')
        state=self.state();require(state['state'] in ('armed','accepted'),'Only one armed trial may receive')
        require((team_id,channel_id)==(self.m['team_id'],self.m['channel_id']),'Exact workspace/channel required')
        ts=message.get('ts');require(isinstance(ts,str) and re.fullmatch(r'\d+\.\d+',ts),'Exact new Slack message ID required')
        require(Decimal(ts)>=Decimal(str(state['armed_at'])),'Old Slack requests cannot be consumed')
        require(ts==self.m.get('approved_control_ts'),'Only the preapproved exact message ID may be accepted')
        require(message.get('thread_ts') in (None,ts) and not message.get('edited') and not message.get('hidden'),
                'Only an unedited new root test message is allowed')
        sender=message.get('user') or message.get('bot_profile',{}).get('user_id')
        require(message.get('bot_id')==self.m['bot_id'] and sender==self.m['bot_user_id'],'Verified existing bot origin required; human messages excluded')
        require(message.get('subtype') in (None,'bot_message') and message.get('text')==trigger(self.m),'Exact registered trial trigger required')
        with self.store.db:
            self.store.db.execute('BEGIN IMMEDIATE')
            current=self.state()
            require(not current['control_ts'] or current['control_ts']==ts,'Second test root is not allowed')
            prior=self.store.db.execute('SELECT * FROM messages WHERE ts=?',(ts,)).fetchone()
            if prior:
                require(prior['text']==message['text'] and prior['parent']==ts,'Conflicting duplicate control')
                return {'accepted':True,'duplicate':True,'parent':ts}
            self.store.db.execute('INSERT INTO messages(ts,parent,text,state,acked) VALUES(?,?,?,\'trial_accepted\',1)',(ts,ts,message['text']))
            self.store.set_meta('instruction_sender:'+ts,sender)
            self.store.set_meta('ide_origin:'+ts,'isolated_bot_control')
            self.store.set_meta('trial_authorized_by:'+ts,self.m['parent_release']['approved_by'])
            self.store.db.execute("UPDATE isolated_trial SET state='accepted',control_ts=? WHERE id=?",(ts,self.m['trial_id']))
        return {'accepted':True,'duplicate':False,'parent':ts}

    def read_once(self,slack):
        """Read exactly one preapproved root. Never poll history pages/replies.

        The parent binds this ID from the authorized bot post's confirmed receipt.
        A timeout/error never advances a cursor or searches other messages.
        """
        require(readiness(self.m,self.clock())['ready'],'Trial is not currently released/ready')
        ts=self.m.get('approved_control_ts')
        require(isinstance(ts,str) and re.fullmatch(r'\d+\.\d+',ts),'Preapproved exact control timestamp required before any read')
        require(getattr(slack,'channel_id',None)==self.m['channel_id'],'Exact configured test channel required')
        result=slack.call('conversations.history',dict(channel=self.m['channel_id'],oldest=ts,latest=ts,inclusive='true',limit=1))
        require(result.get('ok') is True and isinstance(result.get('messages'),list),'Exact read response required')
        rows=result['messages']
        require(len(rows)<=1 and not result.get('has_more') and not result.get('response_metadata',{}).get('next_cursor'),
                'Unbounded/ambiguous test read rejected; no pagination')
        if not rows:return dict(accepted=False,reason='exact_control_not_visible',read_requests=1)
        require(rows[0].get('ts')==ts,'Unexpected message is never admitted')
        return self.accept_control(team_id=self.m['team_id'],channel_id=self.m['channel_id'],message=rows[0])

    def validate_admission(self,route,row):
        require(readiness(self.m,self.clock())['ready'],'Trial admission expired or revoked')
        state=self.state();require(state['state']=='accepted','Accepted trial required')
        require(route.get('label')=='영상편집' and route.get('slack',{}).get('channel_id')==self.m['channel_id'],
                'Exact isolated video route required')
        ts=state['control_ts'];stored=self.store.message(ts)
        require(row.get('ts')==ts and row.get('parent')==ts and row.get('text')==stored['text']
                and row.get('sender_id')==self.m['bot_user_id'] and row.get('origin')=='isolated_bot_control'
                and row.get('accepted_evidence')=='isolated_trial:'+self.m['trial_id']
                and row.get('acked')==1,'Exact durable trial admission required')

    def video_request(self,route, *, scope,client='승인된 격리 시험',subject='단일 시험'):
        from video_cloud_pipeline import accepted_request
        ts=self.state()['control_ts'];require(ts,'Accepted control required')
        row={**self.store.message(ts),'sender_id':self.m['bot_user_id'],'origin':'isolated_bot_control',
             'accepted_evidence':'isolated_trial:'+self.m['trial_id']}
        return accepted_request(route,row,scope=scope,client=client,subject=subject,isolated_admission=self)

    def selection(self,ledger,jid):
        row=ledger.status(jid);job=json.loads(row['payload'])
        require(self.state()['control_ts']==job['parent'] and job['channel_id']==self.m['channel_id'],'Trial work/right scope mismatch')
        require(job.get('explicit_device') is None,'Forced PC instructions are not an automatic-selection test')
        decision=json.loads(row['reason'])
        require(decision.get('candidate_scores') and decision.get('reason')=='weighted_load_then_device_id','Recorded real comparison required')
        with self.store.db:
            self.store.db.execute('UPDATE isolated_trial SET selection=? WHERE id=?',(raw(decision),self.m['trial_id']))
        # This asserts the observed result AFTER selection; never changes weights,
        # eligibility or a binding to make PC win.
        require(row['device']=='pc','Actual automatic choice is not PC; do not force or relabel it')
        return decision

    def proof(self,stage,body, *, source):
        require(self.state()['state']=='accepted','Accepted isolated control required')
        mode='fixture' if self.m['mode']=='fixture' else 'official'
        require(body.get('verification')==mode and body.get('trial_id')==self.m['trial_id'] and not body.get('manual'),
                'Bound automatic receipt required; manual work is not automation evidence')
        if stage=='download':
            require(source=='existing_pc_download_adapter' and body.get('device')=='pc' and body.get('download_only') is True
                    and body.get('source_folder_id')==self.m['source_folder_id'] and body.get('source_file_id')
                    and re.fullmatch('[a-f0-9]{64}',body.get('sha256','')) and body.get('bytes',0)>0,
                    'Exact PC source/download-only receipt required')
        elif stage=='cloud':
            require(source=='official_cloud_cli_readback' and body.get('task_id'),'Official CLI task readback required')
            # Preserve the first observed task even if later title validation
            # fails. A different new task is never a retry/fix for this trial.
            with self.store.db:
                previous=self.state()['cloud_candidate']
                require(not previous or previous==body['task_id'],'Replacement Cloud task forbidden')
                self.store.db.execute('UPDATE isolated_trial SET cloud_candidate=? WHERE id=?',(body['task_id'],self.m['trial_id']))
            require(body.get('environment_id')==self.m['official_cloud_cli']['environment_id']
                    and body.get('title')==self.m['cloud_title'] and body.get('created_at',0)>=self.state()['armed_at'],
                    'Observed new Korean title/environment/time binding required')
            require(body['task_id'] not in self.m['prior_sample_exclusion'].get('task_ids',[]),'Prior SPM task cannot be reused as a new trial')
        elif stage=='render':
            download=self.get_proof('download');cloud=self.get_proof('cloud')
            require(source=='existing_cloud_task_verifier' and body.get('task_id')==cloud['task_id']
                    and body.get('input_sha256')==download['sha256'] and body.get('audio_source_sha256')==download['sha256']
                    and body.get('engine')=='ffmpeg' and body.get('local_render_count')==0 and body.get('hyperframes_count')==0
                    and body.get('subtitles_language')=='ko' and body.get('subtitles_evidence') and body.get('original_audio_verified') is True
                    and body.get('owner_private_verified') is True and re.fullmatch('[a-f0-9]{64}',body.get('output_sha256','')),
                    'Fresh Cloud FFmpeg/Korean subtitle/original-audio/private output evidence required')
            require(body['output_sha256'] not in self.m['prior_sample_exclusion'].get('sha256',[])
                    and body.get('artifact_id') and body['artifact_id'] not in self.m['prior_sample_exclusion'].get('artifact_ids',[]),
                    'Old SPM sample cannot be returned as a new output')
        else:raise ValueError('Unsupported evidence stage')
        with self.store.db:
            old=self.store.db.execute('SELECT body FROM isolated_trial_proofs WHERE stage=?',(stage,)).fetchone()
            require(not old or old[0]==raw(body),'Conflicting immutable trial receipt')
            self.store.db.execute('INSERT OR IGNORE INTO isolated_trial_proofs VALUES(?,?)',(stage,raw(body)))

    def get_proof(self,stage):
        row=self.store.db.execute('SELECT body FROM isolated_trial_proofs WHERE stage=?',(stage,)).fetchone()
        require(row,'Missing bound '+stage+' proof');return json.loads(row[0])

    def _prerequisite(self,kind):
        require(readiness(self.m,self.clock())['ready'],'Fresh connections and parent release are required')
        state=self.state();require(state['state'] in ('armed','accepted'),'Trial not armed')
        if kind!='control_post':require(state['control_ts'],'Exact registered control required')
        if kind in ('download','cloud_create','render','return'):
            require(state['selection'] and json.loads(state['selection']).get('device')=='pc','Observed automatic PC selection required')
        if kind in ('cloud_create','render','return'):self.get_proof('download')
        if kind in ('render','return'):self.get_proof('cloud')
        if kind=='return':self.get_proof('render')

    def effect(self,kind,payload,adapter):
        require(kind in KINDS,'Unsupported trial action')
        self._prerequisite(kind)
        require(adapter.verification==('fixture' if self.m['mode']=='fixture' else 'official'),'Fixture/live adapter mismatch')
        if kind=='control_post':
            require(payload=={'channel_id':self.m['channel_id'],'text':trigger(self.m)},'Only the registered control may be posted')
        if kind=='return':
            require(payload=={'channel_id':self.m['channel_id'],'parent':self.state()['control_ts'],
                              'sha256':self.get_proof('render')['output_sha256']},'Only one original test-thread video return is allowed')
        key=hashlib.sha256(raw([self.m['trial_id'],kind]).encode()).hexdigest()
        with self.store.db:
            self.store.db.execute('BEGIN IMMEDIATE')
            old=self.store.db.execute('SELECT * FROM isolated_trial_effects WHERE kind=?',(kind,)).fetchone()
            require(not old or old['request']==raw(payload),'Conflicting trial action')
            if old and old['receipt']:return json.loads(old['receipt'])
            if not old:
                current=self.state()
                require(not (kind=='control_post' and current['control_ts']), 'Registered root cannot be posted again')
                require(not (kind=='cloud_create' and current['cloud_candidate']), 'Existing Cloud task cannot be submitted again')
                require(not (kind in ('download','render') and self.store.db.execute(
                    'SELECT 1 FROM isolated_trial_proofs WHERE stage=?',(kind,)).fetchone()), 'Existing stage receipt cannot authorize a second execution')
                self.store.db.execute('INSERT INTO isolated_trial_effects VALUES(?,?,?,NULL)',(kind,key,raw(payload)))
        # No write retry. Unknown/error after the intent can only lookup this key.
        receipt=adapter.lookup(key) if old else adapter.invoke(key,kind,payload)
        if receipt is None:return {'state':'uncertain','operation_id':key}
        require(receipt.get('operation_id')==key and receipt.get('confirmed') is True,'Exact effect receipt required')
        if kind=='return':require(receipt.get('destination')==payload,'Original test-thread return receipt required')
        with self.store.db:
            self.store.db.execute('UPDATE isolated_trial_effects SET receipt=? WHERE kind=?',(raw(receipt),kind))
        return receipt


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description='Readiness only: no Slack read/write, Cloud execution, or queue arming')
    parser.add_argument('--manifest',required=True)
    args=parser.parse_args()
    print(json.dumps(readiness(json.loads(Path(args.manifest).read_text())),ensure_ascii=False,indent=2))
