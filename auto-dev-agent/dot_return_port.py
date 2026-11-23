"""Dot canonical returns using existing private Drive and Slack outboxes only.

No default SDK/account, permission changes, public links, or new server. The
existing authenticated Pixel host reads the same canonical result. Live return
release is a registered host verifier, never a field in a user's message.
"""
import hashlib,json,sqlite3
from contextlib import closing
from pathlib import Path
from device_dispatch import raw
from official_media_adapters import ExactThreadFileReturn
from video_cloud import fingerprint,require


class ExistingSlackTextReturn:
    def __init__(self,slack,*,expected_bot_user_id,verification='live'):
        self.slack,self.bot,self.verification=slack,expected_bot_user_id,verification
        require(expected_bot_user_id,'APPROVED_EXISTING_RETURN_BOT_REQUIRED')
    def capabilities(self):return dict(verification=self.verification,evidence='existing scoped Slack durable outbox')
    def _send(self,key,payload):
        dest=payload['destination'];result=payload['result'];info=self.slack.verify_connection()
        require(dest['kind']=='slack' and dest['channel_id']==self.slack.channel_id and info['bot_user_id']==self.bot,
                'APPROVED_RETURN_BOT_AND_ORIGINAL_CHANNEL_REQUIRED')
        text=result['summary']+('\n\n'+result['question'] if result.get('question') else '')+('\n검증: '+result['verification'] if result.get('verification') else '')
        require(0<len(text)<=2900,'EXISTING_SLACK_REPORT_LIMIT')
        try:sent=self.slack.post('dot:'+key,text,dest['parent'])
        except RuntimeError:raise ValueError('SLACK_TEXT_RETURN_UNKNOWN_LOOKUP_ONLY') from None
        require(sent.get('channel')==dest['channel_id'] and sent.get('ts'),'EXACT_SLACK_TEXT_RETURN_RECEIPT_REQUIRED')
        return dict(operation_id=key,confirmed=True,evidence='existing Slack durable post/readback',destination=dest,ts=sent['ts'])
    def invoke(self,key,kind,payload):require(kind=='return','RETURN_ONLY');return self._send(key,payload)
    def lookup(self,key,payload):
        # Never turn an outer crash-before-inner-write into a new Slack write.
        if not self.slack.db.execute('SELECT 1 FROM slack_outbox WHERE event_key=?',('dot:'+key,)).fetchone():return None
        return self._send(key,payload) # existing post's duplicate path is lookup only


class CanonicalReturnPort:
    def __init__(self,hub,*,private_outputs=None,slack_client=None,generic_slack=None,fixture=False):
        self.hub,self.outputs,self.client,self.generic=hub,private_outputs,slack_client,generic_slack
        self.fixture=fixture;self.files={}
    def close(self):
        for adapter in self.files.values():adapter.close()
    def capabilities(self):return dict(verification='fixture' if self.fixture else 'live',evidence='canonical intent and registered exact return release')
    def _context(self,key,payload):
        record=self.hub.db.execute("SELECT * FROM dot_effects WHERE id=? AND kind='return'",(key,)).fetchone()
        require(record and record['payload']==raw(payload),'CANONICAL_RETURN_INTENT_REQUIRED')
        task=self.hub.task(record['task'])
        require(task['revision']==record['revision'] and task['state']!='stopped'
            and json.loads(task['destination'])==payload['destination'],'LATEST_ORIGINAL_RETURN_BINDING_REQUIRED')
        self.hub._proof('return_release',dict(task_id=task['id'],revision=task['revision'],destination=payload['destination']))
        return task
    def _video(self,task,output):
        require(self.outputs is not None and self.outputs.fixture==self.fixture,'REGISTERED_PRIVATE_OUTPUT_PROVIDER_REQUIRED')
        source=json.loads(task['source_plan']);binding=output.get('binding',{})
        require(binding.get('task_id')==task['cloud_task'] and binding.get('revision')==task['revision']
            and binding.get('input_sha256')==source['input']['sha256'],'CURRENT_TASK_REVISION_INPUT_OUTPUT_BINDING_REQUIRED')
        self.outputs.validate_output(output,binding)
    def invoke(self,key,kind,payload):
        require(kind=='return','RETURN_ONLY');task=self._context(key,payload);result=payload['result'];destination=payload['destination']
        if result.get('kind')=='video':
            output=result['output'];self._video(task,output)
            if destination['kind']=='pixel':
                # No Slack mirror and no extra media transfer. The same queue's
                # authenticated Pixel projection exposes this owner-private object.
                return dict(operation_id=key,confirmed=True,evidence='canonical Pixel result with private Drive verification',destination=destination,sha256=output['sha256'])
            target=self.outputs.root/task['id']/str(task['revision'])/'dot-review.mp4'
            recovered=self.outputs.invoke(fingerprint([key,'private-receive']),'receive_output',dict(output=output,binding=output['binding'],owner_id=output['owner_id'],destination=str(target)))
            directory=self.hub.root/'returns';directory.mkdir(exist_ok=True)
            if key not in self.files:
                def verify(value):
                    current=self.hub.task(task['id']);require(current['revision']==task['revision'],'LATEST_FEEDBACK_CHANGED_NO_OLD_RETURN')
                    self._video(current,value);return dict(verified=True,output=value,evidence='current canonical review and private output verifier')
                self.files[key]=ExactThreadFileReturn(directory/(key+'.sqlite3'),target=dict(team_id=self.hub.config['workspace_id'],
                    channel_id=destination['channel_id'],parent=destination['parent'],instruction_id=str(task['revision']),released=True,
                    authorization_evidence='registered exact parent return release'),deliveries=directory/'slack-outbox',verify_output=verify,client=self.client)
            try:receipt=self.files[key].send(recovered['local_path'],output)
            except self.files[key].uploader.UploadError as exc:raise ValueError('SLACK_FILE_RETURN_'+exc.code+'_LOOKUP_ONLY') from None
            return dict(operation_id=key,confirmed=True,evidence=receipt['evidence'],destination=destination,sha256=receipt['sha256'],file_id=receipt['file_id'])
        if destination['kind']=='pixel':return dict(operation_id=key,confirmed=True,evidence='canonical authenticated Pixel result',destination=destination)
        require(self.generic is not None,'APPROVED_EXISTING_SLACK_TEXT_RETURN_NOT_BOUND')
        caps=self.generic.capabilities();require(caps.get('verification')==('fixture' if self.fixture else 'live'),'RETURN_ADAPTER_VERIFICATION_MODE_MISMATCH')
        return self.generic.invoke(key,kind,payload)
    def lookup(self,key):
        row=self.hub.db.execute('SELECT payload FROM dot_effects WHERE id=?',(key,)).fetchone()
        if not row:return None
        payload=json.loads(row['payload']);self._context(key,payload)
        if payload['destination']['kind']=='pixel':return self.invoke(key,'return',payload)
        if payload['result'].get('kind')=='video':
            # No inner receipt is NOT permission to start a transfer/share from
            # lookup. Both inner durable intents must already exist.
            if self.outputs is None:return None
            recovered=self.outputs.lookup(fingerprint([key,'private-receive']))
            if not recovered:return None
            output=payload['result']['output'];dest=payload['destination']
            database=self.hub.root/'returns/slack-outbox/deliveries.sqlite3'
            if not database.is_file() or database.is_symlink():return None
            delivery=hashlib.sha256(json.dumps([self.hub.config['workspace_id'],dest['channel_id'],dest['parent'],output['sha256']]).encode()).hexdigest()
            with closing(sqlite3.connect(database.as_uri()+'?mode=ro',uri=True)) as db:
                if not db.execute('SELECT 1 FROM deliveries WHERE delivery_key=?',(delivery,)).fetchone():return None
            return self.invoke(key,'return',payload) # existing inner receipt/unknown path, never new upload
        require(self.generic is not None,'APPROVED_EXISTING_SLACK_TEXT_RETURN_NOT_BOUND')
        return self.generic.lookup(key,payload)
