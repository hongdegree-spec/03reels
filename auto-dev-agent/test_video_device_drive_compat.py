"""Delta-only fixture composition: PR3 7db29fc output guards + completed 432572a.
No real Drive/Cloud/Slack/Pixel calls; fake provider and nonmedia bytes only.
"""
import copy
import hashlib
from pathlib import Path
import unittest

from video_cloud import fingerprint
from video_cloud_pipeline import Ports
from video_device_integration import FixtureHandoff
from video_drive_output import DriveMediaAdapter, PrivateDriveOutputs
from video_download_contract import private_input
import test_video_device_integration as integration
Remote=integration.Remote
OUTPUT=integration.OUTPUT
from test_video_drive_output import DriveFixture, TARGET


class Provider(DriveFixture):
    @staticmethod
    def metadata_template(file_id,name,mime):
        value=DriveFixture.metadata_template(file_id,name,mime)
        value.update(size=str(len(OUTPUT)),sha256Checksum=hashlib.sha256(OUTPUT).hexdigest())
        return value


class DriveRemote(Remote):
    def __init__(self,outputs,source,target):
        super().__init__();self.outputs=outputs;self.source=source;self.target=target
        self.published={};self.needs_review=False;self.transform=None
    def binding(self):
        return dict(environment_id=self.target['environment_id'],task_id=self.task,revision=self.revision,
                    input_sha256=self.input['sha256'],sha256=hashlib.sha256(OUTPUT).hexdigest(),bytes=len(OUTPUT))
    def invoke(self,key,kind,payload):
        result=super().invoke(key,kind,payload)
        if kind=='poll':
            binding=self.binding();operation=fingerprint(['compat-fixture-output',binding])
            if operation not in self.published:
                self.published[operation]=self.outputs.publish(operation,binding,self.source)['output']
            output=copy.deepcopy(self.published[operation])
            if self.transform:self.transform(output)
            result['output']=output
            if self.needs_review:result.pop('review',None)
            else:result['review']['output']=output
        return result


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.env=integration.IntegrationTests(methodName='runTest');self.env.setUp()
        self.inputs=self.env.media;self.provider=Provider();self.target={**TARGET,'environment_id':'fixture-cloud-only'}
        self.source=self.env.root/'neutral-compat-output.fixture';self.source.write_bytes(OUTPUT)
        def task(binding):
            valid=hasattr(self,'remote') and self.remote.task and self.remote.binding()==binding
            return dict(authenticated=bool(valid),verification='fixture',runtime='codexCloud',binding=binding,
                        evidence='fixture exact task/revision/input/output binding' if valid else '')
        self.outputs=PrivateDriveOutputs(self.env.root/'drive.sqlite3',self.env.root/'integration/recovered',
                        target=self.target,provider=self.provider,verify_task=task,fixture=True)
        self.remote=DriveRemote(self.outputs,self.source,self.target)
        self.media=DriveMediaAdapter(self.inputs,self.outputs)
        self.env.remote=self.remote
        self.env.ports=Ports(media=self.media,cloud=self.remote,returns=self.env.returns,fixture=True)
    def tearDown(self):
        self.outputs.close();self.env.tearDown()
    def assert_once(self):
        self.assertEqual(len(self.env.device.starts),1)
        self.assertEqual(self.inputs.calls.count('publish_inputs'),1)
        self.assertNotIn('receive_output',self.inputs.calls)
        self.assertEqual(self.remote.calls.count('submit'),1)
        self.assertEqual(self.provider.calls['upload'],1)
        # One independent private-publication byte check plus one host recovery.
        self.assertEqual(self.provider.calls['download'],2)
        self.assertEqual(len(self.env.returns.calls),1)
    def test_private_input_forwarding_rich_drive_output_and_restart_return_once(self):
        self.env.start();result=self.env.step();self.assertEqual(result['state'],'done',result)
        self.assert_once()
        reference=self.env.returns.calls[0]['output']
        self.assertEqual(reference['provider_id'],'google_drive');self.assertIn('binding',reference);self.assertIn('connection_id',reference)
        # The richer output-only contract must not silently weaken download input validation.
        with self.assertRaises(ValueError):private_input(reference)
        self.env.host.close();self.env.host=FixtureHandoff(self.env.store,self.env.route,self.env.q,self.env.device,
            self.env.ports,self.env.root/'integration',self.env.order)
        self.assertTrue(self.env.step()['duplicate']);self.assert_once()
    def test_shared_cached_output_needs_review_then_blocks_return_without_refetch(self):
        self.env.start();self.remote.needs_review=True
        first=self.env.step();self.assertEqual(first['blocked'],'PRODUCTION_REVIEW_REQUIRED')
        self.assertFalse(self.env.returns.calls)
        self.remote.needs_review=False
        self.provider.root['shared']=True
        blocked=self.env.step();self.assertIn('SHARED',blocked['blocked']);self.assertFalse(self.env.returns.calls)
        self.assertEqual(self.provider.calls['download'],2)
        self.provider.root['shared']=False
        self.assertEqual(self.env.step()['state'],'done');self.assert_once()
    def test_permission_revoked_between_recovery_and_final_return_is_rechecked(self):
        self.env.start();validate=self.media.validate_output;count=[0]
        def revoke(output,binding):
            count[0]+=1
            if count[0]==2:self.provider.files[output['object_id']]['shared']=True
            return validate(output,binding)
        self.media.validate_output=revoke
        first=self.env.step();self.assertIn('SHARED',first['blocked']);self.assertFalse(self.env.returns.calls)
        self.assertEqual(self.provider.calls['download'],2)
        for metadata in self.provider.files.values():metadata['shared']=False
        self.assertEqual(self.env.step()['state'],'done');self.assert_once()
    def test_missing_registered_output_validator_blocks_before_receive_or_return(self):
        self.env.ports.adapters['media']=self.inputs
        self.env.start();result=self.env.step()
        self.assertIn('PRIVATE_DRIVE_OUTPUT_VALIDATOR_REQUIRED',result['blocked'])
        self.assertFalse(self.env.returns.calls);self.assertNotIn('receive_output',self.inputs.calls)
        self.assertEqual(self.provider.calls['download'],1)  # publication verification only
    def test_wrong_task_revision_or_input_binding_never_consumes_cached_output(self):
        self.env.start()
        for key,value in (('task_id','wrong-fixture-task'),('revision',2),('input_sha256','0'*64)):
            self.remote.transform=lambda ref,k=key,v=value:ref['binding'].update({k:v})
            result=self.env.step();self.assertIn('DRIVE_REFERENCE_SCOPE_MISMATCH',result['blocked'])
            self.assertFalse(self.env.returns.calls);self.assertEqual(self.provider.calls['download'],1)
        self.remote.transform=None
        self.assertEqual(self.env.step()['state'],'done');self.assert_once()
    def test_legacy_existing_recovery_file_is_not_adopted_or_downloaded_again(self):
        self.env.start()
        # Represents an older host recovery with no matching new Drive read intent.
        video=fingerprint(self.env.order['scope'])
        old=self.env.root/'integration/recovered'/video/'1/review.mp4'
        old.parent.mkdir(parents=True,exist_ok=True);old.write_bytes(OUTPUT)
        result=self.env.step();self.assertIn('DRIVE_RECEIVE_TARGET_EXISTS',result['blocked'])
        again=self.env.step();self.assertIn('DRIVE_RECEIVE_NOT_STARTED',again['blocked'])
        self.assertEqual(len(self.env.device.starts),1);self.assertEqual(self.remote.calls.count('submit'),1)
        self.assertEqual(self.provider.calls['upload'],1);self.assertEqual(self.provider.calls['download'],1)
        self.assertFalse(self.env.returns.calls);self.assertEqual(old.read_bytes(),OUTPUT)
    def test_lost_publication_and_final_return_reconcile_without_duplicate_create(self):
        self.env.start();self.provider.lose='upload-after';self.env.returns.lose=True
        first=self.env.step();self.assertIn('blocked',first)
        self.provider.lose=''
        for _ in range(3):result=self.env.step()
        self.assertEqual(result['state'],'done',result);self.assert_once()
    def test_missing_input_verifier_does_not_pass_because_output_wrapper_is_present(self):
        self.inputs.verify_private_input=None
        self.env.start();result=self.env.step()
        self.assertIn('PRIVATE_INPUT_VERIFIER_REQUIRED',result['blocked'])
        self.assertEqual(self.remote.calls.count('submit'),0)
        self.assertEqual(self.provider.calls['upload'],0);self.assertFalse(self.env.returns.calls)


if __name__=='__main__':unittest.main()
