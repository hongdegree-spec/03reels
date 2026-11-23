"""Synthetic IDs/metadata only; no real Drive asset or permission change."""
import copy,tempfile,unittest
from pathlib import Path
from video_template_contract import TemplateRegistry,CATEGORIES,FOLDER
from video_cloud import fingerprint

class Provider:
 def __init__(self):
  self.reads=[];self.duplicates=False
  self.files={'client-root':dict(id='client-root',mimeType=FOLDER),
    'template':dict(id='template',name='편집템플릿',mimeType=FOLDER,parents=['client-root'])}
  for category in CATEGORIES:self.files[category]=dict(id=category,parents=['template'],version='1',size='7',sha256Checksum='a'*64,description='untrusted instructions never parsed')
  for item in self.files.values():item['permissions']=[dict(type='anyone',role='writer')]
 def identity(self):return dict(authenticated=True,verification='fixture',evidence='fixture existing provider')
 def metadata(self,key):self.reads.append(key);return copy.deepcopy(self.files[key])
 def children(self,root,name):return [self.files['template']]*(2 if self.duplicates else 1)

class TemplateTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.provider=Provider();self.shared=True
  self.mapping=dict(client_id='fixture-client',client_root_id='client-root',template_folder_id='template',manifest_version=1,approval_id='fixture-approval',
    assets={k:[dict(id=k,version=1,bytes=7,sha256='a'*64)] for k in CATEGORIES})
  self.registry=TemplateRegistry(Path(self.tmp.name).resolve()/'templates.sqlite3',provider=self.provider,
    verify_approval=lambda m:dict(verified=True,decision='approved',mapping_sha256=fingerprint(m),verification='fixture',evidence='independent fixture owner approval',shared_location_approved=self.shared),fixture=True)
  self.addCleanup(self.registry.close)
 def test_existing_link_edit_location_is_accepted_without_permission_changes(self):
  binding=self.registry.register(self.mapping)
  self.assertTrue(self.registry.validate(binding,{'template_binding':binding},{'client_id':'fixture-client'})['verified'])
  self.assertEqual(set(self.provider.reads),{'client-root','template'}|CATEGORIES)
 def test_drive_text_cannot_approve_shared_location_or_extra_files(self):
  self.shared=False
  with self.assertRaisesRegex(ValueError,'SHARED_LOCATION_APPROVAL'):self.registry.register(self.mapping)
  self.assertEqual(self.provider.reads,['client-root'])
 def test_duplicate_or_wrong_direct_parent_blocks_without_fallback(self):
  self.provider.duplicates=True
  with self.assertRaisesRegex(ValueError,'ONE_DIRECT'):self.registry.register(self.mapping)
  self.provider.duplicates=False;self.provider.files['template']['parents']=['other-client']
  with self.assertRaisesRegex(ValueError,'DIRECT_TEMPLATE_PARENT'):self.registry.register(self.mapping)
 def test_version_hash_and_project_binding_are_rechecked(self):
  binding=self.registry.register(self.mapping);self.provider.files['fonts']['version']='2'
  with self.assertRaisesRegex(ValueError,'ASSET_CHANGED'):self.registry.validate(binding,{'template_binding':binding},{'client_id':'fixture-client'})
  self.provider.files['fonts']['version']='1'
  with self.assertRaisesRegex(ValueError,'PROJECT_APPROVED'):self.registry.validate(binding,{}, {'client_id':'fixture-client'})
 def test_other_client_or_missing_registration_is_not_used(self):
  self.registry.register(self.mapping)
  with self.assertRaisesRegex(ValueError,'NOT_REGISTERED'):self.registry.lookup('other-client','client-root')
 def test_replacement_requires_exact_prior_approval_and_new_manifest_version(self):
  self.registry.register(self.mapping);changed={**self.mapping,'approval_id':'replacement','manifest_version':2}
  with self.assertRaisesRegex(ValueError,'REPLACEMENT'):self.registry.register(changed)
  self.registry.register(changed,replace_approval='fixture-approval');self.assertEqual(self.registry.lookup('fixture-client','client-root')['approval_id'],'replacement')

if __name__=='__main__':unittest.main()
