"""Neutral bytes and callback fixtures only. No Drive/Cloud/media requests."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from video_drive_output import DriveMediaAdapter, PrivateDriveOutputs

DATA=b'neutral fixture bytes; this is not an MP4'
SHA=hashlib.sha256(DATA).hexdigest()
TARGET=dict(provider_id='google_drive',connection_id='fixture-connection',owner_id='fixture-owner',
            root_id='fixture-root',parent_id='fixture-root',environment_id='fixture-environment',
            authorization_evidence='fixture-only approved existing target')
BIND=dict(environment_id=TARGET['environment_id'],task_id='fixture-task',revision=1,
          input_sha256='a'*64,sha256=SHA,bytes=len(DATA))


class DriveFixture:
    def __init__(self):
        self.calls=Counter();self.files={};self.data={};self.lose='';self.complete=True;self.on_download=None
        self.profile=dict(authenticated=True,verification='fixture',evidence='fixture authenticated identity',
                          **{k:TARGET[k] for k in ('provider_id','connection_id','owner_id','root_id')})
        self.root=self.metadata_template(TARGET['root_id'],'fixture root','application/vnd.google-apps.folder')

    @staticmethod
    def metadata_template(file_id,name,mime):
        return dict(id=file_id,name=name,mimeType=mime,ownedByMe=True,shared=False,trashed=False,
                    owners=[dict(permissionId=TARGET['owner_id'],me=True)],
                    permissions=[dict(id=TARGET['owner_id'],type='user',role='owner')],
                    capabilities=dict(canShare=True,canDownload=True),parents=[TARGET['root_id']],
                    size=str(len(DATA)),version='1',sha256Checksum=SHA)

    def identity(self):self.calls['identity']+=1;return copy.deepcopy(self.profile)
    def metadata(self,file_id):
        self.calls['metadata']+=1
        return copy.deepcopy(self.root if file_id==TARGET['root_id'] else self.files[file_id])

    def upload(self,path,name,parent):
        self.calls['upload']+=1
        if self.lose=='upload-before':raise TimeoutError('fixture no response before create')
        file_id='fixture-file-'+str(len(self.files)+1)
        self.data[file_id]=Path(path).read_bytes()
        self.files[file_id]=self.metadata_template(file_id,name,'video/mp4');self.files[file_id]['parents']=[parent]
        if self.lose=='upload-after':raise TimeoutError('fixture response lost after create')
        return dict(id=file_id)

    def download(self,file_id,path):
        self.calls['download']+=1
        if self.lose=='download-before':raise TimeoutError('fixture no download response')
        with Path(path).open('xb') as f:f.write(self.data[file_id])
        if self.on_download:self.on_download(file_id)
        if self.lose=='download-after':raise TimeoutError('fixture response lost after download')

    def find_exact(self,name,parent):
        self.calls['find']+=1
        return dict(complete=self.complete,files=[dict(id=k) for k,v in list(self.files.items())
                    if v['name']==name and v['parents']==[parent]])


class DriveOutputTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve()
        self.source=self.root/'neutral-output.mp4';self.source.write_bytes(DATA)
        self.provider=DriveFixture();self.proof_change=None
        def verifier(binding):
            proof=dict(authenticated=True,verification='fixture',runtime='codexCloud',binding=binding,evidence='fixture official task lookup')
            if self.proof_change:self.proof_change(proof)
            return proof
        self.verifier=verifier;self.outputs=self.make()

    def make(self,target=TARGET):
        return PrivateDriveOutputs(self.root/'journal.sqlite3',self.root/'workspace',target=target,
                provider=self.provider,verify_task=self.verifier,fixture=True)

    def tearDown(self):self.outputs.close();self.tmp.cleanup()
    def publish(self,key='1'*64,binding=BIND):return self.outputs.publish(key,copy.deepcopy(binding),self.source)

    def test_private_publish_and_independent_bytes_without_review_or_return(self):
        receipt=self.publish();ref=receipt['output']
        self.assertEqual(ref['binding'],BIND);self.assertEqual(ref['sha256'],SHA)
        self.assertEqual(ref['owner_id'],TARGET['owner_id']);self.assertEqual(ref['object_id'],'fixture-file-1')
        self.assertEqual(receipt['decision'],'private_output_received_needs_review');self.assertNotIn('review',receipt)
        self.assertEqual(self.provider.calls['upload'],1);self.assertEqual(self.provider.calls['download'],1)

    def test_restart_duplicate_reuses_same_file_without_create_or_download(self):
        first=self.publish();self.outputs.close();self.outputs=self.make()
        self.assertEqual(self.publish(),first)
        self.assertEqual(self.provider.calls['upload'],1);self.assertEqual(self.provider.calls['download'],1)

    def test_new_operation_id_cannot_duplicate_same_publication(self):
        self.publish()
        with self.assertRaisesRegex(ValueError,'ALREADY_CLAIMED'):self.publish('2'*64)
        self.assertEqual(self.provider.calls['upload'],1)

    def test_same_task_revision_cannot_change_input_or_output_under_new_operation(self):
        self.publish()
        for key in ('input_sha256','sha256'):
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,'ALREADY_CLAIMED'):
                self.publish('2'*64,{**BIND,key:'b'*64})
        self.assertEqual(self.provider.calls['upload'],1)

    def test_concurrent_connections_reserve_only_one_create(self):
        barrier=threading.Barrier(2);state=threading.local()
        def verify(binding):
            if not getattr(state,'arrived',False):state.arrived=True;barrier.wait(timeout=5)
            return dict(authenticated=True,verification='fixture',runtime='codexCloud',binding=binding,evidence='fixture')
        def attempt(_):
            outputs=PrivateDriveOutputs(self.root/'journal.sqlite3',self.root/'workspace',target=TARGET,
                provider=self.provider,verify_task=verify,fixture=True)
            try:
                try:return outputs.publish('1'*64,copy.deepcopy(BIND),self.source)
                except ValueError:return None  # The in-flight creator may not yet be discoverable.
            finally:outputs.close()
        with ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(attempt,range(2)))
        self.assertEqual(self.provider.calls['upload'],1)
        self.assertEqual(self.publish()['output']['sha256'],SHA)

    def test_lost_upload_reply_reconciles_exact_file_after_restart(self):
        self.provider.lose='upload-after'
        with self.assertRaises(TimeoutError):self.publish()
        self.outputs.close();self.outputs=self.make();self.provider.lose=''
        self.assertEqual(self.publish()['output']['object_id'],'fixture-file-1')
        self.assertEqual(self.provider.calls['upload'],1)

    def test_missing_or_incomplete_lookup_never_reuploads(self):
        self.provider.lose='upload-before'
        with self.assertRaises(TimeoutError):self.publish()
        for complete in (False,True):
            self.provider.complete=complete
            with self.assertRaises(ValueError):self.publish()
        self.assertEqual(self.provider.calls['upload'],1)

    def test_duplicate_lookup_candidates_block_without_guessing(self):
        self.provider.lose='upload-after'
        with self.assertRaises(TimeoutError):self.publish()
        extra=copy.deepcopy(self.provider.files['fixture-file-1']);extra['id']='fixture-file-2'
        self.provider.files['fixture-file-2']=extra
        with self.assertRaisesRegex(ValueError,'AMBIGUOUS'):self.publish()
        self.assertEqual(self.provider.calls['upload'],1);self.assertEqual(self.provider.calls['download'],0)

    def test_wrong_identity_unknown_acl_and_shared_root_block_before_upload(self):
        for key,value in [('shared',True),('shared',None),('permissions',None),('owners',[]),('driveId','fixture-shared-drive')]:
            with self.subTest(key=key):
                old=copy.deepcopy(self.provider.root);self.provider.root[key]=value
                with self.assertRaises(ValueError):self.publish()
                self.provider.root=old
        self.provider.profile['connection_id']='other-connection'
        with self.assertRaisesRegex(ValueError,'CONNECTION_MISMATCH'):self.publish()
        self.assertEqual(self.provider.calls['upload'],0)

    def test_task_environment_revision_and_sha_require_authenticated_verifier(self):
        for mutate in (lambda p:p.update(authenticated=False),lambda p:p.update(runtime='linux'),
                       lambda p:p.update(verification='live'),lambda p:p['binding'].update(task_id='other-task')):
            self.proof_change=mutate
            with self.assertRaises(ValueError):self.publish()
        self.assertEqual(self.provider.calls['upload'],0)

    def test_changed_acl_after_download_and_before_cached_use_blocks(self):
        self.provider.on_download=lambda file_id:self.provider.files[file_id].update(shared=True)
        with self.assertRaisesRegex(ValueError,'SHARED'):self.publish()
        self.assertEqual(self.provider.calls['upload'],1)
        self.provider.on_download=None;self.provider.files['fixture-file-1']['shared']=False
        receipt=self.publish();self.provider.files['fixture-file-1']['permissions'].append(dict(id='reader',type='user',role='reader'))
        with self.assertRaisesRegex(ValueError,'PERMISSIONS'):self.outputs.lookup(receipt['operation_id'])

    def test_missing_file_permissions_or_checksum_block_reference(self):
        ref=self.publish()['output'];file=self.provider.files[ref['object_id']]
        for key in ('permissions','owners','shared','sha256Checksum','version'):
            old=file.pop(key)
            with self.subTest(key=key),self.assertRaises(ValueError):self.outputs.validate_output(ref,BIND)
            file[key]=old

    def test_wrong_reference_task_file_version_or_target_is_rejected(self):
        ref=self.publish()['output']
        for key,value in [('connection_id','other'),('root_id','other'),('owner_id','other'),('version',2),('sha256','b'*64)]:
            with self.subTest(key=key),self.assertRaises(ValueError):self.outputs.validate_output({**ref,key:value},BIND)
        changed=copy.deepcopy(ref);changed['binding']['revision']=2
        with self.assertRaises(ValueError):self.outputs.validate_output(changed,BIND)

    def test_corrupt_independent_download_does_not_confirm(self):
        upload=self.provider.upload
        def corrupt(*args):
            result=upload(*args);self.provider.data[result['id']]=b'x'*len(DATA);return result
        self.provider.upload=corrupt
        with self.assertRaisesRegex(ValueError,'BYTE_SHA'):self.publish()
        self.assertIsNone(self.outputs.db.execute('SELECT receipt FROM drive_outputs').fetchone()[0])

    def test_lost_independent_download_reply_adopts_verified_bytes_without_redownload(self):
        self.provider.lose='download-after'
        with self.assertRaises(TimeoutError):self.publish()
        self.provider.lose='';self.publish()
        self.assertEqual(self.provider.calls['upload'],1);self.assertEqual(self.provider.calls['download'],1)

    def test_missing_download_reply_and_bytes_never_repeats_transfer(self):
        self.provider.lose='download-before'
        with self.assertRaises(TimeoutError):self.publish()
        self.provider.lose=''
        with self.assertRaisesRegex(ValueError,'UNCERTAIN_NO_RETRY'):self.publish()
        self.assertEqual(self.provider.calls['upload'],1);self.assertEqual(self.provider.calls['download'],1)

    def test_receive_lost_reply_is_lookup_only_and_output_is_immutable(self):
        ref=self.publish()['output'];dest=self.root/'workspace/received/review.mp4'
        payload=dict(output=ref,binding=BIND,destination=str(dest),owner_id=TARGET['owner_id'])
        self.provider.lose='download-after'
        with self.assertRaises(TimeoutError):self.outputs.invoke('2'*64,'receive_output',payload)
        self.provider.lose='';result=self.outputs.lookup('2'*64)
        self.assertEqual(result['local_path'],str(dest));self.assertEqual(self.provider.calls['download'],2)
        dest.write_bytes(b'x'*len(DATA))
        with self.assertRaisesRegex(ValueError,'CHANGED'):self.outputs.lookup('2'*64)

    def test_receive_does_not_adopt_existing_unowned_file_or_outside_path(self):
        ref=self.publish()['output'];dest=self.root/'workspace/existing.mp4';dest.write_bytes(DATA)
        payload=dict(output=ref,binding=BIND,destination=str(dest),owner_id=TARGET['owner_id'])
        with self.assertRaisesRegex(ValueError,'TARGET_EXISTS'):self.outputs.invoke('2'*64,'receive_output',payload)
        with self.assertRaisesRegex(ValueError,'NOT_STARTED'):self.outputs.lookup('2'*64)
        with self.assertRaisesRegex(ValueError,'OUTSIDE_WORKSPACE'):
            self.outputs.invoke('3'*64,'receive_output',{**payload,'destination':str(self.root/'outside.mp4')})

    def test_unconfigured_or_shared_target_cannot_be_created(self):
        for target in ({**TARGET,'parent_id':'other-folder'},{**TARGET,'provider_id':'unknown'},
                       {**TARGET,'authorization_evidence':''},{**TARGET,'root_id':'root','parent_id':'root'}):
            with self.assertRaises(ValueError):self.make(target)

    def test_json_command_bridge_validation_requires_bound_read_proof(self):
        from video_cloud_pipeline import CommandAdapter
        import sys
        ref=self.publish()['output'];media=DriveMediaAdapter(None,self.outputs)
        bridge=CommandAdapter([sys.executable],{})
        calls=[]
        def call(kind,payload):
            calls.append((kind,payload))
            return media.invoke(payload['operation_id'],kind,payload['request'])
        with patch.object(bridge,'_call',side_effect=call):
            self.assertEqual(bridge.validate_output(ref,BIND)['decision'],'owner_private_verified')
            self.provider.files[ref['object_id']]['shared']=True
            with self.assertRaises(ValueError):bridge.validate_output(ref,BIND)
        self.assertEqual([c[0] for c in calls],['validate_output','validate_output'])
        self.assertEqual(calls[0][1]['operation_id'],calls[1][1]['operation_id'])
        with patch.object(bridge,'_call',return_value=dict(confirmed=True,evidence='unbound')):
            with self.assertRaisesRegex(ValueError,'RESPONSE_MISMATCH'):bridge.validate_output(ref,BIND)


class DrivePipelineTests(unittest.TestCase):
    def setUp(self):
        from video_cloud import Ledger
        from video_cloud_pipeline import accepted_request,Pipeline,Ports
        from test_video_cloud_fair_queue import FixtureAdapters
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve()
        self.original=FixtureAdapters();self.provider=DriveFixture();self.ready=False
        self.ledger=Ledger(self.root/'ledger.sqlite3')
        scope=dict(client_id='neutral-client',video_id='neutral-video',order_id='200.123456')
        self.request=accepted_request(dict(label='영상편집',slack=dict(channel_id='C0CDRTGJU1K')),
            dict(ts=scope['order_id'],parent=scope['order_id'],text='중립 fixture',acked=1,
                 sender_id='neutral-user',accepted_evidence='fixture'),scope=scope,client='중립고객',subject='중립검증')
        self.plan=dict(environment_id=TARGET['environment_id'],project=dict(existing_remote_assembly='fixture'),
            devices=[dict(id='fixture-mac',platform='mac',connected=True,download_verified=True,evidence='fixture')],
            assets=[dict(**scope,file_id='neutral-file',parent_id='neutral-folder',order_root=str(self.root/'order'),
                destination='source/original.mp4',device_id='fixture-mac',role='original',evidence='fixture')])
        binding={**BIND,'task_id':'neutral-cloud-task',
                 'input_sha256':self.original.reference('input.zip',b'fixture input')['sha256']}
        self.outputs=PrivateDriveOutputs(self.root/'drive.sqlite3',self.root/'work',target=TARGET,provider=self.provider,
            verify_task=lambda b:dict(authenticated=True,verification='fixture',runtime='codexCloud',binding=b,evidence='fixture'),fixture=True)
        source=self.root/'neutral.mp4';source.write_bytes(DATA)
        self.reference=self.outputs.publish('9'*64,binding,source)['output']
        invoke=self.original.invoke
        def cloud(key,kind,payload):
            receipt=invoke(key,kind,payload)
            if kind=='submit':
                self.original.tasks['neutral-cloud-task']=self.original.tasks.pop(receipt['task_id'])
                receipt['task_id']='neutral-cloud-task'
            if kind=='poll':
                receipt['output']=copy.deepcopy(self.reference)
                receipt['worker_receipt']['output_sha256']=SHA
                if self.ready:receipt['review']['output']=copy.deepcopy(self.reference)
                else:receipt.pop('review')
            return receipt
        self.original.invoke=cloud
        self.media=DriveMediaAdapter(self.original,self.outputs)
        self.ports=Ports(download=self.original,media=self.media,cloud=self.original,returns=self.original,fixture=True)
        self.pipeline=Pipeline(self.ledger,self.ports,self.root/'work')

    def tearDown(self):self.ledger.close();self.outputs.close();self.tmp.cleanup()

    def test_private_recovery_needs_review_and_shared_cached_output_cannot_return(self):
        first=self.pipeline.tick(self.request,self.plan)
        self.assertEqual(first['blocked'],'PRODUCTION_REVIEW_REQUIRED')
        self.assertEqual(self.original.calls['return'],0)
        self.assertTrue(Path(first['mp4']).is_file())
        self.ready=True;self.provider.files[self.reference['object_id']]['shared']=True
        second=self.pipeline.tick(self.request,self.plan)
        self.assertIn('SHARED',second['blocked']);self.assertEqual(self.original.calls['return'],0)
        self.provider.files[self.reference['object_id']]['shared']=False
        self.assertEqual(self.pipeline.tick(self.request,self.plan)['state'],'done')
        self.pipeline.tick(self.request,self.plan)
        self.assertEqual(self.provider.calls['upload'],1);self.assertEqual(self.provider.calls['download'],2)
        self.assertEqual(self.original.calls['download'],1);self.assertEqual(self.original.calls['submit'],1)
        self.assertEqual(self.original.calls['return'],1)

    def test_google_drive_reference_without_registered_validator_is_blocked(self):
        self.ready=True;self.ports.adapters['media']=self.original
        result=self.pipeline.tick(self.request,self.plan)
        self.assertEqual(result['blocked'],'ValueError: PRIVATE_DRIVE_OUTPUT_VALIDATOR_REQUIRED')
        self.assertEqual(self.original.calls['receive_output'],0);self.assertEqual(self.original.calls['return'],0)


if __name__=='__main__':unittest.main()
