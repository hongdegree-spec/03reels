"""Approved 편집템플릿 contract. No Drive create/move/share APIs.

The Drive-side owner registers IDs after checking the real client root containing
the script. Existing link-edit sharing is permitted only by independent owner
approval of this exact location and file/version/hash allowlist. Drive prose is
never interpreted as approval or execution instructions. No client fallback.
"""
import json,re
from video_journal import Journal
from video_cloud import canonical,fingerprint,require,Ledger

CATEGORIES={'design_guide','fonts','logo','motions','images','sfx'}
FOLDER='application/vnd.google-apps.folder'


def private_input(value):
    Ledger._library(value)
    require(value.get('kind')=='private_media' and value.get('access')=='owner_private','OWNER_PRIVATE_INPUT_REQUIRED')
    require(not any(v in value['object_id'] for v in ('/',':','\\')),'INPUT_OBJECT_ID_NOT_LOCAL_PATH')
    return value


class TemplateRegistry(Journal):
    def __init__(self,database,*,provider,verify_approval,fixture=False):
        require(provider is not None and callable(verify_approval),'REGISTERED_TEMPLATE_PROVIDER_AND_APPROVER_REQUIRED')
        self.provider,self.approval,self.fixture=provider,verify_approval,fixture
        super().__init__(database)
        self.db.execute('CREATE TABLE IF NOT EXISTS video_templates(root TEXT PRIMARY KEY,client TEXT UNIQUE,mapping TEXT,approval TEXT)')
    def _location(self,meta,shared_approved):
        permissions=meta.get('permissions',[])
        require(meta.get('trashed') is not True and permissions,'TEMPLATE_PERMISSION_METADATA_REQUIRED')
        shared=any(p.get('type')!='user' or p.get('role')!='owner' for p in permissions)
        require(not shared or shared_approved,'INDEPENDENT_SHARED_LOCATION_APPROVAL_REQUIRED')
    def _validate(self,mapping,shared_approved=False):
        require(set(mapping)=={'client_id','client_root_id','template_folder_id','manifest_version','approval_id','assets'}
                and type(mapping['manifest_version']) is int and mapping['manifest_version']>0
                and all(isinstance(mapping[k],str) and re.fullmatch('[A-Za-z0-9_-]{1,180}',mapping[k])
                    for k in ('client_id','client_root_id','template_folder_id','approval_id')),'EXACT_APPROVED_TEMPLATE_MAPPING_REQUIRED')
        identity=self.provider.identity()
        require(identity.get('authenticated') is True and identity.get('evidence')
                and identity.get('verification')==('fixture' if self.fixture else 'live'),'EXISTING_TEMPLATE_PROVIDER_AUTH_REQUIRED')
        root=self.provider.metadata(mapping['client_root_id']);self._location(root,shared_approved)
        require(root.get('id')==mapping['client_root_id'] and root.get('mimeType')==FOLDER,'ACTUAL_CLIENT_ROOT_REQUIRED')
        # Preserve the owner's explicitly approved existing sharing. Approval of
        # this location never approves arbitrary files or Drive instructions.
        folders=self.provider.children(mapping['client_root_id'],'편집템플릿')
        require(len(folders)==1 and folders[0].get('id')==mapping['template_folder_id'],'ONE_DIRECT_TEMPLATE_FOLDER_REQUIRED')
        folder=self.provider.metadata(mapping['template_folder_id']);self._location(folder,shared_approved)
        require(folder.get('name')=='편집템플릿' and folder.get('mimeType')==FOLDER
                and folder.get('parents')==[mapping['client_root_id']],'EXACT_DIRECT_TEMPLATE_PARENT_REQUIRED')
        require(set(mapping['assets'])==CATEGORIES,'ALL_APPROVED_TEMPLATE_CATEGORIES_REQUIRED')
        seen=set()
        for category,assets in mapping['assets'].items():
            require(isinstance(assets,list) and assets,'APPROVED_ASSET_VERSION_REQUIRED_'+category)
            for asset in assets:
                require(set(asset)=={'id','version','bytes','sha256'} and asset['id'] not in seen
                        and type(asset['version']) is int and asset['version']>0 and type(asset['bytes']) is int and asset['bytes']>0
                        and re.fullmatch('[a-f0-9]{64}',asset['sha256']),'EXACT_ASSET_ID_VERSION_HASH_REQUIRED')
                seen.add(asset['id']);meta=self.provider.metadata(asset['id']);self._location(meta,shared_approved)
                require(meta.get('id')==asset['id'] and meta.get('parents')==[mapping['template_folder_id']]
                        and int(meta.get('version',0))==asset['version'] and int(meta.get('size',0))==asset['bytes']
                        and meta.get('sha256Checksum')==asset['sha256'],'APPROVED_TEMPLATE_ASSET_CHANGED_OR_WRONG_PARENT')
        return mapping
    def register(self,mapping,*,replace_approval=None):
        proof=self.approval(mapping)
        require(proof.get('verified') is True and proof.get('evidence') and proof.get('decision')=='approved'
                and proof.get('mapping_sha256')==fingerprint(mapping)
                and proof.get('verification')==('fixture' if self.fixture else 'live'),'ACTUAL_TEMPLATE_APPROVAL_REQUIRED')
        shared=proof.get('shared_location_approved') is True
        self._validate(mapping,shared)
        approval=canonical(dict(approval_id=mapping['approval_id'],shared_location_approved=shared,evidence=proof['evidence']))
        with self.transaction():
            old=self.db.execute('SELECT mapping,approval FROM video_templates WHERE root=? OR client=?',
                                (mapping['client_root_id'],mapping['client_id'])).fetchall()
            require(len(old)<=1,'AMBIGUOUS_CLIENT_TEMPLATE_MAPPING')
            if old and old[0]['mapping']!=canonical(mapping):
                previous=json.loads(old[0]['mapping'])
                require(previous['client_id']==mapping['client_id'] and previous['client_root_id']==mapping['client_root_id']
                        and replace_approval==json.loads(old[0]['approval'])['approval_id'] and mapping['manifest_version']>previous['manifest_version'],
                        'EXPLICIT_SAME_CLIENT_TEMPLATE_REPLACEMENT_REQUIRED')
            self.db.execute('INSERT OR REPLACE INTO video_templates VALUES(?,?,?,?)',
                            (mapping['client_root_id'],mapping['client_id'],canonical(mapping),approval))
        return dict(mapping_sha256=fingerprint(mapping),approval_id=mapping['approval_id'],mapping=mapping)
    def lookup(self,client,root):
        row=self.db.execute('SELECT mapping,approval FROM video_templates WHERE client=? AND root=?',(client,root)).fetchone()
        require(row,'APPROVED_CLIENT_TEMPLATE_NOT_REGISTERED');mapping=json.loads(row[0]);self._validate(mapping,json.loads(row[1])['shared_location_approved'])
        return dict(mapping_sha256=fingerprint(mapping),approval_id=mapping['approval_id'],mapping=mapping)
    def validate(self,binding,project,scope):
        mapping=binding['mapping'];current=self.lookup(scope['client_id'],mapping['client_root_id'])
        require(current==binding and isinstance(project,dict) and project.get('template_binding')==binding,
                'PROJECT_APPROVED_TEMPLATE_BINDING_REQUIRED')
        return dict(verified=True,evidence='independently approved direct template and current asset versions',binding=current)
