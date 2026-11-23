"""Owner-only My Drive outputs via explicitly supplied authorized callbacks.

No HTTP, OAuth, credential discovery, permission changes or default destination.
The registered provider/task verifier are trust boundaries, not public APIs.
"""
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from video_cloud import canonical, file_identity, fingerprint, require

PROVIDER='google_drive'
IDENTIFIER=re.compile(r'[A-Za-z0-9_-]{1,180}')
BINDING={'environment_id','task_id','revision','input_sha256','sha256','bytes'}


class PrivateDriveOutputs:
    def __init__(self, database, work_root, *, target, provider, verify_task, fixture=False):
        self.target=dict(target);self.provider=provider;self.verify_task=verify_task;self.fixture=fixture
        require(set(target)=={'provider_id','connection_id','owner_id','root_id','parent_id','environment_id','authorization_evidence'}
                and target['provider_id']==PROVIDER and target['authorization_evidence'], 'DRIVE_APPROVED_TARGET_REQUIRED')
        require(all(isinstance(target[k],str) and IDENTIFIER.fullmatch(target[k]) for k in
                    ('connection_id','owner_id','root_id','parent_id','environment_id'))
                and target['parent_id']==target['root_id'] and target['root_id']!='root', 'DRIVE_EXACT_MY_DRIVE_ROOT_REQUIRED')
        require(callable(verify_task), 'AUTHENTICATED_CLOUD_VERIFIER_REQUIRED')
        self.root=Path(work_root).absolute()
        require(self.root.resolve()==self.root, 'DRIVE_WORK_ROOT_SYMLINK')
        self.root.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(database,timeout=10,isolation_level=None);self.db.row_factory=sqlite3.Row
        self.db.execute('CREATE TABLE IF NOT EXISTS drive_outputs(id TEXT PRIMARY KEY,request TEXT NOT NULL,file_id TEXT,receipt TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS drive_reads(id TEXT PRIMARY KEY)')
        self.db.execute('CREATE TABLE IF NOT EXISTS drive_publications(scope TEXT PRIMARY KEY,operation_id TEXT NOT NULL UNIQUE)')

    def close(self):self.db.close()

    def _binding(self,binding):
        require(isinstance(binding,dict) and set(binding)==BINDING
                and binding['environment_id']==self.target['environment_id']
                and isinstance(binding['task_id'],str) and bool(IDENTIFIER.fullmatch(binding['task_id']))
                and type(binding['revision']) is int and binding['revision']>0
                and type(binding['bytes']) is int and binding['bytes']>0
                and all(isinstance(binding[k],str) and re.fullmatch('[a-f0-9]{64}',binding[k])
                        for k in ('input_sha256','sha256')), 'DRIVE_TASK_REVISION_SHA_BINDING_REQUIRED')

    def _context(self,binding):
        self._binding(binding)
        identity=self.provider.identity()
        require(isinstance(identity,dict) and identity.get('authenticated') is True and identity.get('evidence')
                and identity.get('verification')==('fixture' if self.fixture else 'live')
                and all(identity.get(k)==self.target[k] for k in ('provider_id','connection_id','owner_id','root_id')),
                'DRIVE_AUTHENTICATED_CONNECTION_MISMATCH')
        proof=self.verify_task(dict(binding))
        require(isinstance(proof,dict) and proof.get('authenticated') is True and proof.get('evidence')
                and proof.get('runtime')=='codexCloud' and proof.get('binding')==binding
                and proof.get('verification')==('fixture' if self.fixture else 'live'), 'AUTHENTICATED_CLOUD_OUTPUT_BINDING_REQUIRED')
        self._private(self.provider.metadata(self.target['root_id']),folder=True)

    def _private(self,meta,*,folder=False):
        require(isinstance(meta,dict) and meta.get('id') and meta.get('ownedByMe') is True
                and meta.get('shared') is False and meta.get('trashed') is False
                and not meta.get('driveId') and isinstance(meta.get('capabilities'),dict)
                and meta['capabilities'].get('canShare') is True,
                'DRIVE_PRIVATE_OWNERSHIP_UNKNOWN_OR_SHARED')
        owners=meta.get('owners');permissions=meta.get('permissions')
        require(isinstance(owners,list) and len(owners)==1 and isinstance(owners[0],dict) and owners[0].get('me') is True
                and owners[0].get('permissionId')==self.target['owner_id']
                and isinstance(permissions,list) and len(permissions)==1 and isinstance(permissions[0],dict)
                and all(permissions[0].get(k)==v for k,v in
                        dict(id=self.target['owner_id'],type='user',role='owner').items()), 'DRIVE_OWNER_ONLY_PERMISSIONS_REQUIRED')
        if folder:
            require(meta['id']==self.target['root_id'] and meta.get('mimeType')=='application/vnd.google-apps.folder',
                    'DRIVE_ROOT_MISMATCH')
        return meta

    def _metadata(self,file_id,binding,*,name=None):
        require(isinstance(file_id,str) and bool(IDENTIFIER.fullmatch(file_id)), 'DRIVE_EXACT_FILE_ID_REQUIRED')
        meta=self._private(self.provider.metadata(file_id))
        require(meta['id']==file_id and meta.get('mimeType')=='video/mp4'
                and meta['capabilities'].get('canDownload') is True
                and meta.get('parents')==[self.target['root_id']]
                and str(meta.get('size',''))==str(binding['bytes'])
                and meta.get('sha256Checksum')==binding['sha256']
                and isinstance(meta.get('version'),str) and meta['version'].isdigit() and int(meta['version'])>0
                and isinstance(meta.get('name'),str) and bool(meta['name'])
                and (name is None or meta['name']==name), 'DRIVE_FILE_BYTES_VERSION_OR_TARGET_MISMATCH')
        return meta

    def validate_output(self,output,binding):
        self._context(binding)
        require(output.get('kind')=='private_media' and output.get('access')=='owner_private'
                and all(output.get(k)==self.target[k] for k in ('provider_id','connection_id','owner_id','root_id'))
                and output.get('binding')==binding and output.get('bytes')==binding['bytes']
                and output.get('sha256')==binding['sha256'], 'DRIVE_REFERENCE_SCOPE_MISMATCH')
        meta=self._metadata(output.get('object_id'),binding,name=output.get('name'))
        require(type(output.get('version')) is int and int(meta['version'])==output['version'], 'DRIVE_REFERENCE_VERSION_CHANGED')
        return meta

    def _claim(self,key,request):
        require(isinstance(key,str) and bool(re.fullmatch('[a-f0-9]{64}',key)), 'DRIVE_OPERATION_ID_REQUIRED')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            row=self.db.execute('SELECT * FROM drive_outputs WHERE id=?',(key,)).fetchone()
            require(not row or row['request']==canonical(request), 'DRIVE_OPERATION_CONFLICT')
            if request['kind']=='publish':
                scope=fingerprint([{k:request['binding'][k] for k in ('environment_id','task_id','revision')},
                                  {k:self.target[k] for k in
                                  ('provider_id','connection_id','owner_id','root_id')}])
                existing=self.db.execute('SELECT operation_id FROM drive_publications WHERE scope=?',(scope,)).fetchone()
                require(not existing or existing[0]==key, 'DRIVE_PUBLICATION_ALREADY_CLAIMED_REUSE_OPERATION')
                self.db.execute('INSERT OR IGNORE INTO drive_publications VALUES(?,?)',(scope,key))
            if not row:self.db.execute('INSERT INTO drive_outputs VALUES(?,?,NULL,NULL)',(key,canonical(request)))
            self.db.commit()
            return row is None
        except BaseException:self.db.rollback();raise

    def _bytes(self,path,binding,*,identity=None):
        require(path.resolve()==path and path.is_file() and not path.is_symlink()
                and path.stat().st_size==binding['bytes'], 'DRIVE_LOCAL_BYTES_PATH_OR_SIZE_MISMATCH')
        before=file_identity(path)
        if identity is not None:require(before==identity, 'DRIVE_VERIFIED_BYTES_CHANGED')
        else:
            with path.open('rb') as stream:require(hashlib.file_digest(stream,'sha256').hexdigest()==binding['sha256'], 'DRIVE_INDEPENDENT_BYTE_SHA_MISMATCH')
            require(file_identity(path)==before, 'DRIVE_BYTES_CHANGED_DURING_CHECK')
        return before

    def publish(self,operation_id,binding,local_path):
        """Private intermediate output only; never a review or customer return."""
        self._context(binding)
        source=Path(local_path).absolute()
        request=dict(kind='publish',binding=binding,source=str(source),target=self.target)
        fresh=self._claim(operation_id,request)
        if not fresh:return self.lookup(operation_id)
        self._bytes(source,binding)
        # Intent was committed before the sole create. A lost/error response can
        # only be reconciled by exact name/root/file metadata, never re-created.
        result=self.provider.upload(source,'codex-private-'+operation_id+'.mp4',self.target['root_id'])
        require(isinstance(result,dict) and isinstance(result.get('id'),str), 'DRIVE_UPLOAD_RESPONSE_UNCERTAIN')
        self.db.execute('UPDATE drive_outputs SET file_id=? WHERE id=?',(result['id'],operation_id))
        return self.lookup(operation_id)

    def invoke(self,operation_id,kind,payload):
        require(kind=='receive_output', 'DRIVE_OUTPUT_RECEIVE_ONLY')
        require(payload.get('owner_id')==self.target['owner_id'], 'DRIVE_RECEIVE_OWNER_MISMATCH')
        self.validate_output(payload['output'],payload['binding'])
        target=Path(payload['destination']).absolute()
        require(target.resolve()==target and target.is_relative_to(self.root), 'DRIVE_RECEIVE_DESTINATION_OUTSIDE_WORKSPACE')
        request=dict(kind='receive',binding=payload['binding'],output=payload['output'],destination=str(target),target=self.target)
        fresh=self._claim(operation_id,request)
        if not fresh:return self.lookup(operation_id)
        require(not target.exists(), 'DRIVE_RECEIVE_TARGET_EXISTS')
        target.parent.mkdir(parents=True,exist_ok=True)
        self.db.execute('INSERT INTO drive_reads VALUES(?)',('receive:'+operation_id,))
        self.provider.download(payload['output']['object_id'],target)
        return self.lookup(operation_id)

    def lookup(self,operation_id):
        row=self.db.execute('SELECT * FROM drive_outputs WHERE id=?',(operation_id,)).fetchone()
        if not row:return None
        request=json.loads(row['request']);binding=request['binding'];self._context(binding)
        require(request['target']==self.target, 'DRIVE_JOURNAL_TARGET_CHANGED')
        prior=json.loads(row['receipt']) if row['receipt'] else None
        if request['kind']=='publish':
            name='codex-private-'+operation_id+'.mp4';file_id=row['file_id']
            if not file_id:
                found=self.provider.find_exact(name,self.target['root_id'])
                require(isinstance(found,dict) and found.get('complete') is True and isinstance(found.get('files'),list), 'DRIVE_LOOKUP_INCOMPLETE')
                require(len(found['files'])==1, 'DRIVE_UPLOAD_UNCERTAIN_OR_AMBIGUOUS_NO_RETRY')
                require(isinstance(found['files'][0],dict) and isinstance(found['files'][0].get('id'),str), 'DRIVE_LOOKUP_FILE_ID_REQUIRED')
                file_id=found['files'][0]['id']
                self.db.execute('UPDATE drive_outputs SET file_id=? WHERE id=?',(file_id,operation_id))
            meta=self._metadata(file_id,binding,name=name)
            output=dict(kind='private_media',access='owner_private',provider_id=PROVIDER,
                        connection_id=self.target['connection_id'],owner_id=self.target['owner_id'],root_id=self.target['root_id'],
                        object_id=file_id,name=name,version=int(meta['version']),bytes=binding['bytes'],sha256=binding['sha256'],binding=binding)
            target=self.root/'drive-verification'/operation_id/'verified.mp4'
            marker='drive-download:'+operation_id
            started=self.db.execute('SELECT 1 FROM drive_reads WHERE id=?',(marker,)).fetchone()
            require(not target.exists() or prior or started, 'DRIVE_UNOWNED_VERIFICATION_FILE_EXISTS')
            if not target.exists() and not prior:
                # Independent read of the created object, not the upload input.
                # A separate durable intent also protects a lost download reply.
                fresh=self.db.execute('INSERT OR IGNORE INTO drive_reads VALUES(?)',(marker,)).rowcount
                require(fresh, 'DRIVE_DOWNLOAD_UNCERTAIN_NO_RETRY')
                target.parent.mkdir(parents=True,exist_ok=True);self.provider.download(file_id,target)
        else:
            output=request['output'];self.validate_output(output,binding)
            target=Path(request['destination'])
            require(self.db.execute('SELECT 1 FROM drive_reads WHERE id=?',('receive:'+operation_id,)).fetchone(),
                    'DRIVE_RECEIVE_NOT_STARTED')
        identity=self._bytes(target,binding,identity=prior['local_identity'] if prior else None)
        self.validate_output(output,binding)  # Re-read ACL/version after the transfer.
        receipt=dict(operation_id=operation_id,confirmed=True,evidence='configured Drive provider metadata and independent byte verification',
                     output=output,local_path=str(target),local_identity=identity,task_id=binding['task_id'],revision=binding['revision'],
                     decision='private_output_received_needs_review')
        require(prior is None or canonical(prior)==canonical(receipt), 'DRIVE_IMMUTABLE_RECEIPT_CONFLICT')
        self.db.execute('UPDATE drive_outputs SET receipt=? WHERE id=?',(canonical(receipt),operation_id))
        return receipt


class DriveMediaAdapter:
    """Keep existing input publication; add only the strict output path."""
    def __init__(self,input_adapter,outputs,template_registry=None):
        self.inputs,self.outputs,self.templates=input_adapter,outputs,template_registry

    def validate_template(self,binding,project,scope):
        require(self.templates is not None,'APPROVED_TEMPLATE_REGISTRY_NOT_INSTALLED')
        return self.templates.validate(binding,project,scope)
    def validate_cloud_input(self,reference,environment_id,project):
        validate=getattr(self.inputs,'validate_cloud_input',None)
        require(callable(validate),'AUTHENTICATED_CLOUD_INPUT_READER_NOT_INSTALLED')
        return validate(reference,environment_id,project)

    def capabilities(self):
        caps=dict(self.inputs.capabilities())
        require(caps.get('owner_id')==self.outputs.target['owner_id'], 'DRIVE_INPUT_OUTPUT_OWNER_MISMATCH')
        require(caps.get('verification')==('fixture' if self.outputs.fixture else 'live'), 'DRIVE_ADAPTER_VERIFICATION_MISMATCH')
        return caps

    def validate_output(self,output,binding):
        self.outputs.validate_output(output,binding)
        return dict(confirmed=True,evidence='registered Drive provider ownership/version read',
                    decision='owner_private_verified',output=output,binding=binding)

    def invoke(self,operation_id,kind,payload):
        if kind=='validate_output':return dict(operation_id=operation_id,**self.validate_output(payload['output'],payload['binding']))
        if kind=='receive_output' and payload['output'].get('provider_id')==PROVIDER:
            return self.outputs.invoke(operation_id,kind,payload)
        return self.inputs.invoke(operation_id,kind,payload)

    def lookup(self,operation_id):
        if self.outputs.db.execute('SELECT 1 FROM drive_outputs WHERE id=?',(operation_id,)).fetchone():return self.outputs.lookup(operation_id)
        return self.inputs.lookup(operation_id)
