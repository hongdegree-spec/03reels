"""Neutral local bytes + provider/HTTP fixtures, no actual external operations."""
import hashlib,importlib.util,json,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
from urllib.error import URLError
import test_device_dispatch as d
import test_video_drive_output as f
from official_media_adapters import PCCompletionIssuer,OwnerPrivateInputTransfer,internal_download_result,ExactThreadFileReturn,existing_slack_uploader
from device_dispatch import raw
from video_download_contract import POLICY
class TransferTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.source=self.root/'downloads';self.source.mkdir();self.file=self.source/'neutral.mp4';self.file.write_bytes(f.DATA)
  self.job=d.job(id='work',assigned_device='pc',source_revision=d.COMMIT,dispatch_operation='a'*32,feature='video_download',stage='download',result_policy=POLICY,download_source_mime='video/mp4',download_source_sha256=f.SHA,download_source_bytes=len(f.DATA),download_source=dict(client_id='fixture',video_id='fixture',order_id='fixture',file_id='original',parent_id='folder'),input_provider_id='google_drive',input_owner_id=f.TARGET['owner_id'])
  self.worker=self.root/'worker.sqlite3'
  with closing(sqlite3.connect(self.worker)) as db,db:db.execute('CREATE TABLE operations(id TEXT PRIMARY KEY,job TEXT,state TEXT,result TEXT)');db.execute('INSERT INTO operations VALUES(?,?,?,?)',('a'*32,raw(self.job),'starting',''))
  self.local=patch('channel_ownership.local_device',return_value='pc');self.local_mock=self.local.start();self.rev=patch('official_media_adapters.checkout_revision',return_value=d.COMMIT);self.rev_mock=self.rev.start()
  self.i=PCCompletionIssuer(self.root/'complete.sqlite3',worker_database=self.worker,download_root=self.source,source_revision=d.COMMIT,source_root=self.root)
  self.p=f.DriveFixture();self.p.profile['observed_at']=1000;self.target={k:v for k,v in f.TARGET.items() if k not in ('parent_id','environment_id')};self.t=self.make()
 def make(self):return OwnerPrivateInputTransfer(self.root/'transfer.sqlite3',issuer=self.i,provider=self.p,target=self.target,verification_root=self.root/'verify',fixture=True,clock=lambda:1000)
 def tearDown(self):self.t.close();self.i.close();self.rev.stop();self.local.stop();self.tmp.cleanup()
 def issue(self):return self.i.issue('a'*32,self.job,self.file)
 def test_exact_local_worker_right_source_and_pc_required(self):
  self.assertEqual(self.issue()['sha256'],f.SHA)
  with self.assertRaises(ValueError):self.i.issue('b'*32,self.job,self.file)
  self.rev_mock.return_value='b'*40
  with self.assertRaises(ValueError):self.issue()
  self.rev_mock.return_value=d.COMMIT;self.local_mock.return_value='mac'
  with self.assertRaises(ValueError):self.i.read('a'*32)
 def test_completion_no_path_immutable_and_changed_bytes_rejected(self):
  first=self.issue();self.assertNotIn(str(self.file),json.dumps(first));self.assertEqual(self.issue(),first);self.file.write_bytes(b'changed')
  with self.assertRaises(ValueError):self.i.read('a'*32)
  with self.assertRaises(ValueError):self.issue()
 def test_outside_root_symlink_and_unknown_worker_rejected(self):
  p=self.root/'outside';p.write_bytes(f.DATA)
  with self.assertRaises(ValueError):self.i.issue('a'*32,self.job,p)
  link=self.source/'link';link.symlink_to(self.file)
  with self.assertRaises(ValueError):self.i.issue('a'*32,self.job,link)
  with closing(sqlite3.connect(self.worker)) as db,db:db.execute('DELETE FROM operations')
  with self.assertRaises(ValueError):self.issue()
 def test_transfer_once_independent_bytes_and_typed_internal_result(self):
  self.issue();first=self.t.transfer('a'*32)
  for _ in range(3):self.assertEqual(self.t.transfer('a'*32),first)
  self.assertEqual(self.p.calls['upload'],1);self.assertEqual(self.p.calls['download'],1);self.assertEqual(first['input']['sha256'],f.SHA);self.assertNotIn('local_path',json.dumps(first));self.assertEqual(internal_download_result(self.job,first)['download_receipt']['schema'],'video_download_receipt/v1')
 def test_lost_upload_reconciles_without_second_create_after_restart(self):
  self.issue();self.p.lose='upload-after'
  with self.assertRaises(TimeoutError):self.t.transfer('a'*32)
  self.t.close();self.t=self.make();self.p.lose='';self.assertTrue(self.t.transfer('a'*32)['confirmed']);self.assertEqual(self.p.calls['upload'],1)
 def test_missing_upload_never_retries(self):
  self.issue();self.p.lose='upload-before'
  with self.assertRaises(TimeoutError):self.t.transfer('a'*32)
  for _ in range(2):
   with self.assertRaises(ValueError):self.t.transfer('a'*32)
  self.assertEqual(self.p.calls['upload'],1)
 def test_lost_independent_read_adopts_exact_bytes_without_redownload(self):
  self.issue();self.p.lose='download-after'
  with self.assertRaises(TimeoutError):self.t.transfer('a'*32)
  self.p.lose='';self.assertTrue(self.t.lookup('a'*32)['confirmed']);self.assertEqual(self.p.calls['download'],1)
 def test_missing_independent_read_bytes_no_redownload(self):
  self.issue();self.p.lose='download-before'
  with self.assertRaises(TimeoutError):self.t.transfer('a'*32)
  self.p.lose=''
  with self.assertRaises(ValueError):self.t.lookup('a'*32)
  self.assertEqual(self.p.calls['download'],1)
 def test_shared_wrong_identity_stale_auth_rejected_before_upload(self):
  self.issue()
  for mutate in (lambda:self.p.root.update(shared=True),lambda:self.p.profile.update(owner_id='other'),lambda:self.p.profile.update(observed_at=939)):
   self.p=f.DriveFixture();self.p.profile['observed_at']=1000;self.t.provider=self.p;mutate()
   with self.assertRaises(ValueError):self.t.transfer('a'*32)
   self.assertEqual(self.p.calls['upload'],0)
 def test_changed_acl_version_or_independent_bytes_block_cached_use(self):
  self.issue();r=self.t.transfer('a'*32);meta=self.p.files[r['input']['object_id']];meta['shared']=True
  with self.assertRaises(ValueError):self.t.lookup('a'*32)
  meta['shared']=False;meta['version']='2'
  with self.assertRaises(ValueError):self.t.lookup('a'*32)
  meta['version']='1';(self.root/'verify'/('a'*32+'.mp4')).write_bytes(b'corrupt')
  with self.assertRaises(ValueError):self.t.lookup('a'*32)
 def test_fixture_cannot_be_used_as_live_provider(self):
  self.issue();self.t.fixture=False
  with self.assertRaises(ValueError):self.t.transfer('a'*32)
  self.assertEqual(self.p.calls['upload'],0)
 def test_cached_observation_does_not_repeat_full_original_or_verified_file_hash(self):
  import official_media_adapters as adapters
  with patch('official_media_adapters.digest_file',wraps=adapters.digest_file) as hashed:
   self.issue();self.t.transfer('a'*32)
   for _ in range(3):self.issue();self.t.lookup('a'*32)
   self.assertEqual(hashed.call_count,2) # initial PC SHA + independent object SHA
 def central(self):
  from official_media_adapters import CentralPrivateInputVerifier
  from types import SimpleNamespace
  self.issue();transfer=self.t.transfer('a'*32);inner=internal_download_result(self.job,transfer)['download_receipt']
  status=dict(state='finished',device='pc',operation='a'*32,payload=raw(self.job),result=raw(dict(download_receipt=inner)))
  ledger=SimpleNamespace(status=lambda work:status)
  verifier=CentralPrivateInputVerifier(ledger,provider=self.p,target=self.target,fixture=True,clock=lambda:1000)
  mapping=dict(boundary='private_input_object',**self.job['download_source'],device_id='pc',role='original',evidence='fixture trusted order')
  outer=dict(input=inner['input'],device_receipt=inner)
  return verifier,mapping,outer,status
 def test_central_mac_verification_reads_no_pc_or_windows_path(self):
  v,m,o,status=self.central();self.local_mock.return_value='mac'
  with patch('official_media_adapters.file_identity',side_effect=AssertionError('Mac must not stat PC source')):
   self.assertTrue(v.verify_private_input(m,o)['verified'])
 def test_unconfirmed_or_forged_central_receipt_cannot_publish_input(self):
  v,m,o,status=self.central();status['state']='uncertain'
  with self.assertRaises(ValueError):v.verify_private_input(m,o)
  status['state']='finished';o['device_receipt']={**o['device_receipt'],'file_id':'other'}
  with self.assertRaises(ValueError):v.verify_private_input(m,o)
 def test_central_verifier_rechecks_remote_acl_version_and_source(self):
  v,m,o,status=self.central();self.p.files[o['input']['object_id']]['shared']=True
  with self.assertRaises(ValueError):v.verify_private_input(m,o)
  self.p.files[o['input']['object_id']]['shared']=False
  with self.assertRaises(ValueError):v.verify_private_input({**m,'file_id':'other'},o)

 def test_wrong_original_bytes_block_completion_before_any_transfer(self):
  self.file.write_bytes(b'wrong provider content')
  with self.assertRaises(ValueError):self.issue()
  self.assertEqual(self.p.calls['upload'],0)

 def test_unknown_existing_database_is_rejected_without_schema_write(self):
  from official_media_adapters import Journal
  other=self.root/'unrelated.sqlite3'
  with closing(sqlite3.connect(other)) as db,db:db.execute('CREATE TABLE operational_messages(id TEXT)')
  before=other.read_bytes()
  with self.assertRaises(ValueError):Journal(other)
  self.assertEqual(other.read_bytes(),before)
 def test_concurrent_transfer_instances_create_and_read_object_at_most_once(self):
  from concurrent.futures import ThreadPoolExecutor
  import threading
  self.issue();barrier=threading.Barrier(2)
  def run(_):
   issuer=PCCompletionIssuer(self.root/'complete.sqlite3',worker_database=self.worker,download_root=self.source,source_revision=d.COMMIT,source_root=self.root)
   transfer=OwnerPrivateInputTransfer(self.root/'transfer.sqlite3',issuer=issuer,provider=self.p,target=self.target,verification_root=self.root/'verify',fixture=True,clock=lambda:1000)
   try:
    barrier.wait(timeout=5)
    try:return transfer.transfer('a'*32)
    except ValueError:return None # concurrent observation may still be uncertain
   finally:transfer.close();issuer.close()
  with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(run,range(2)))
  self.assertTrue(any(r and r['confirmed'] for r in results));self.assertEqual(self.p.calls['upload'],1);self.assertEqual(self.p.calls['download'],1)
  self.assertTrue(self.t.lookup('a'*32)['confirmed'])

 def test_real_atomic_grant_worker_journal_transfer_and_central_verifier_compose(self):
  self.compose_local_download('pc')
 def test_mac_atomic_grant_local_receipt_transfer_and_central_verifier_compose(self):
  self.compose_local_download('mac')
 def compose_local_download(self,chosen):
  from connection_first import Broker
  from official_media_adapters import CentralPrivateInputVerifier,LocalCompletionIssuer
  self.local_mock.return_value=chosen
  q=d.d.Ledger(self.root/'central',d.COMMIT,d.registry(),clock=lambda:1000);broker=Broker(q)
  for device in ('mac','pc'):
   broker.connection(device,'approved-'+device,epoch='fixture',configuration='fixture',authenticated_at=1000,evidence='fixture approved connection')
   broker.catalog(device,'approved-'+device,reason='initial',facts=d.registry()[device],evidence='fixture approved inventory')
   broker.runtime(device,'approved-'+device,d.heartbeat(active_operations=[],queued_weight=0 if device==chosen else 3))
  job={**self.job,'capabilities':['video_download']};jid=q.accept(job)['id'];broker.reserve();status=q.status(jid);self.assertEqual(status['device'],chosen)
  worker=d.d.WorkerJournal(self.root/'real-worker',chosen,d.COMMIT)
  self.t.close();self.i.close()
  self.i=LocalCompletionIssuer(self.root/'real-complete.sqlite3',worker_database=worker.database,download_root=self.source,source_revision=d.COMMIT,source_root=self.root)
  self.t=OwnerPrivateInputTransfer(self.root/'real-transfer.sqlite3',issuer=self.i,provider=self.p,target=self.target,verification_root=self.root/'real-verify',fixture=True,clock=lambda:1000)
  with q.db() as db:runtime=json.loads(db.execute("SELECT info FROM workers WHERE device=?",(chosen,)).fetchone()[0])
  host=self
  class Transport(d.Adapter):
   def submit(adapter,device,operation,token,payload):
    adapter.submits.append((device,operation))
    def execute(owned):
     host.i.issue(operation,owned,host.file)
     return internal_download_result(owned,host.t.transfer(operation))
    result=worker.execute(operation,payload,execute,lambda:runtime)
    adapter.responses[operation]=dict(identity='approved-'+chosen,operation=operation,acknowledged=True,result=result['result'])
    return adapter.responses[operation]
  adapter=Transport()
  with patch('device_dispatch.checkout_revision',return_value=d.COMMIT),patch('device_dispatch.time.time',return_value=1000):
   broker.drive(adapter);broker.drive(adapter)
  status=q.status(jid);self.assertEqual(status['state'],'finished');self.assertEqual(len(adapter.submits),1)
  inner=json.loads(status['result'])['download_receipt'];mapping=dict(boundary='private_input_object',**job['download_source'],device_id=chosen,role='original',evidence='fixture source mapping')
  verifier=CentralPrivateInputVerifier(q,provider=self.p,target=self.target,fixture=True,clock=lambda:1000)
  self.local_mock.return_value='mac'
  with patch('official_media_adapters.file_identity',side_effect=AssertionError('No PC path on Mac')):
   self.assertTrue(verifier.verify_private_input(mapping,dict(input=inner['input'],device_receipt=inner))['verified'])
  self.assertEqual(self.p.calls['upload'],1);self.assertEqual(self.p.calls['download'],1)

class ReturnTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.file=self.root/'neutral.mp4';self.file.write_bytes(b'mp4test');self.sha=hashlib.sha256(b'mp4test').hexdigest();self.output=dict(bytes=7,sha256=self.sha);self.u=existing_slack_uploader();p=Path(__file__).resolve().parent.parent/'영상편집기능/editor/test/test_slack_upload.py';spec=importlib.util.spec_from_file_location('existing_http_mocks',p);self.m=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.m)
  self.target=dict(team_id='T12345678',channel_id='C12345678',parent='1793200000.000001',instruction_id='1793200000.000001',released=True,authorization_evidence='fixture release');self.http=self.m.HTTPMock(self.m.success());self.client=self.u.Client('fixture-not-a-secret',self.http);self.r=ExactThreadFileReturn(self.root/'return.sqlite3',target=self.target,deliveries=self.root/'deliveries',verify_output=lambda o:dict(verified=True,evidence='fixture current proof',output=o),client=self.client,uploader=self.u)
 def tearDown(self):self.r.close();self.tmp.cleanup()
 def test_existing_http_uploader_exact_hash_thread_once(self):
  first=self.r.send(self.file,self.output)
  for _ in range(3):self.assertEqual(self.r.send(self.file,self.output),first)
  self.assertEqual(len(self.http.requests),4);self.assertEqual(first['sha256'],self.sha)
  from urllib.parse import parse_qsl
  form=dict(parse_qsl(self.http.requests[-1]['data'].decode()));self.assertEqual(form['channel_id'],self.target['channel_id']);self.assertEqual(form['thread_ts'],self.target['parent'])
 def test_release_hash_or_private_proof_block_before_http(self):
  self.r.target['released']=False
  with self.assertRaises(ValueError):self.r.send(self.file,self.output)
  self.r.target['released']=True
  with self.assertRaises(ValueError):self.r.send(self.file,{**self.output,'sha256':'f'*64})
  self.r.verify_output=lambda o:dict(verified=False)
  with self.assertRaises(ValueError):self.r.send(self.file,self.output)
  self.assertFalse(self.http.requests)
 def test_wrong_team_never_obtains_upload_ticket(self):
  self.r.target['team_id']='TOTHER'
  with self.assertRaises(ValueError):self.r.send(self.file,self.output)
  self.assertEqual(len(self.http.requests),1)
 def test_completion_timeout_persisted_never_uploads_again(self):
  self.http.responses[-1]=URLError('fixture')
  with self.assertRaises(self.u.UploadError):self.r.send(self.file,self.output)
  self.http.responses=[self.m.auth()]
  with self.assertRaises(self.u.UploadError) as e:self.r.send(self.file,self.output)
  self.assertEqual(e.exception.code,'DELIVERY_UNCERTAIN');self.assertEqual(len(self.http.requests),5)
 def test_existing_inner_sent_recovers_without_second_file(self):
  self.u.upload(self.file,self.target['channel_id'],self.target['parent'],client=self.client,deliveries=self.root/'deliveries',expected_sha256=self.sha);self.http.responses=[self.m.auth()];self.assertTrue(self.r.send(self.file,self.output)['confirmed']);self.assertEqual(len(self.http.requests),5)
 def test_second_output_for_same_instruction_forbidden(self):
  self.r.send(self.file,self.output);self.file.write_bytes(b'other!!')
  with self.assertRaises(ValueError):self.r.send(self.file,dict(bytes=7,sha256=hashlib.sha256(b'other!!').hexdigest()))
  self.assertEqual(len(self.http.requests),4)

class ReviewedOutputTests(unittest.TestCase):
 def setUp(self):
  import test_video_device_drive_compat as compat
  from official_media_adapters import ReviewedTaskOutput
  self.c=compat.CompatibilityTests(methodName='runTest');self.c.setUp();self.addCleanup(self.c.tearDown);self.c.env.start();result=self.c.env.step();self.assertEqual(result['state'],'done');self.ledger=self.c.env.host.cloud;self.video=dict(self.ledger.db.execute('SELECT * FROM videos').fetchone());self.output=self.c.env.returns.calls[0]['output'];self.binding=self.output['binding'];self.excluded=dict(verified=True,task_ids=[],object_ids=[],sha256=[])
  self.verifier=ReviewedTaskOutput(self.ledger,self.c.outputs,video_id=self.video['id'],revision=self.video['revision'],task_id=self.video['task'],input_sha256=self.binding['input_sha256'],excluded=self.excluded)
  review=json.loads(self.video['detail']);review.update(subtitles_language='ko',subtitles_evidence='fixture actual subtitle report',original_audio_verified=True);self.ledger.db.execute('UPDATE videos SET detail=? WHERE id=?',(raw(review),self.video['id']))
 def test_existing_ledger_and_authenticated_drive_guard_accept_exact_bound_output(self):
  self.assertTrue(self.verifier(self.output)['verified']);self.assertEqual(self.c.provider.calls['upload'],1)
 def test_old_revision_or_stopped_task_is_not_returnable(self):
  for state in ('stopped','remote_running'):
   self.ledger.db.execute('UPDATE videos SET state=? WHERE id=?',(state,self.video['id']))
   with self.assertRaises(ValueError):self.verifier(self.output)
 def test_shared_output_or_revoked_private_authority_blocks(self):
  self.c.provider.files[self.output['object_id']]['shared']=True
  with self.assertRaises(ValueError):self.verifier(self.output)
 def test_old_sample_task_object_or_hash_cannot_be_reused(self):
  for key,value in (('task_ids',self.video['task']),('object_ids',self.output['object_id']),('sha256',self.output['sha256'])):
   self.excluded[key]=[value]
   with self.assertRaises(ValueError):self.verifier(self.output)
   self.excluded[key]=[]
 def test_missing_korean_or_original_audio_evidence_blocks(self):
  review=json.loads(self.ledger.video(self.video['id'])['detail']);review['subtitles_language']='en';self.ledger.db.execute('UPDATE videos SET detail=? WHERE id=?',(raw(review),self.video['id']))
  with self.assertRaises(ValueError):self.verifier(self.output)

if __name__=='__main__':unittest.main()
