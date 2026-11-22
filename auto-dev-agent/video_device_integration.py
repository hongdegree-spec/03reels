"""Explicit fixture-only composition of PR4 download rights and PR3 Cloud Pipeline.

No production entry, service, provider discovery or default adapters. The host's
real Slack/Pixel queues are not opened here: callers supply an isolated Store and
fixture ports. The input boundary is an approved private object, never a PC path.
"""
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from device_assignment import explicit_device
from device_dispatch import raw
from video_cloud import Ledger as CloudLedger, canonical, fingerprint, require
from video_cloud_pipeline import Pipeline, Ports, Blocked, accepted_request
from video_download_contract import POLICY, SCOPE


class DownloadReceiptPort:
    def __init__(self, integration):
        self.host=integration

    def capabilities(self):
        return dict(verification='fixture',test_only=True,evidence='internal granted download receipt only')

    def _read(self, key, payload):
        row=self.host.devices.status(self.host.download_job)
        if row['state']!='finished':
            return None  # ACK/running/uncertain is not permission to redownload.
        result=json.loads(row['result'])
        receipt=result['download_receipt']
        mapping=self.host.mapping(row['device'])
        require(payload==mapping, 'Different download mapping requested')
        return dict(operation_id=key,confirmed=True,evidence='fixture confirmed internal device receipt',
                    completed=True,file_id=receipt['file_id'],parent_id=receipt['parent_id'],
                    device_id=receipt['device'],scope=receipt['scope'],input=receipt['input'],
                    device_receipt=receipt)

    def invoke(self,key,kind,payload):
        require(kind=='download','Internal download receipts only')
        with self.host.devices.db() as db:
            old=db.execute('SELECT payload FROM integration_download_effects WHERE id=?',(key,)).fetchone()
            require(old is None or old[0]==raw(payload),'Conflicting internal download operation')
            db.execute('INSERT OR IGNORE INTO integration_download_effects VALUES(?,?)',(key,raw(payload)))
        return self._read(key,payload)

    def lookup(self,key):
        with self.host.devices.db() as db:
            row=db.execute('SELECT payload FROM integration_download_effects WHERE id=?',(key,)).fetchone()
        return self._read(key,json.loads(row[0])) if row else None


class FixtureHandoff:
    """One existing video order, explicit isolated fixture state only.

    device_transport exposes authenticated fake device submit/lookup; the media
    port additionally verifies a private-object catalog. A live provider cannot be
    enabled by route JSON or user text through this harness.
    """
    def __init__(self, store, route, devices, device_transport, cloud_ports, work_root, order):
        require(cloud_ports.fixture is True,'This integration candidate is fixture-only')
        self.store,self.route,self.devices,self.transport=store,route,devices,device_transport
        self.order=order
        require(route['label']=='영상편집' and route['slack']['channel_id']=='C0CDRTGJU1K','Video route required')
        require(set(order['scope'])==set(SCOPE),'Trusted existing order scope required')
        require(order.get('file_id') and order.get('parent_id'),'Trusted original source IDs required')
        self.parent=order['scope']['order_id']
        self.download_job=None
        self.root=Path(work_root)
        self.media=cloud_ports.get('media')
        require(callable(getattr(self.media,'verify_private_input',None)),'Approved private input verifier required')
        self.cloud=CloudLedger(self.root/'cloud.sqlite3',private_input_verifier=self.verify_input)
        self.ports=Ports(download=DownloadReceiptPort(self),media=self.media,
                         cloud=cloud_ports.get('cloud'),returns=cloud_ports.get('returns'),fixture=True)
        self.ports.preflight()
        with devices.db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS integration_assets(id TEXT PRIMARY KEY,payload TEXT,mapping TEXT,jid TEXT);
                CREATE TABLE IF NOT EXISTS integration_download_effects(id TEXT PRIMARY KEY,payload TEXT);
            ''')
            asset=fingerprint([self.order['scope'],self.order['file_id'],self.order['parent_id']])
            entry=db.execute('SELECT payload,jid FROM integration_assets WHERE id=?',(asset,)).fetchone()
            if entry:
                self.download_job=entry['jid']
                if not self.download_job:
                    # Reconcile the accept→binding-write crash gap without enqueueing
                    # new work, including when the next admitted request is a stop.
                    digest=hashlib.sha256(entry['payload'].encode()).hexdigest()
                    accepted=db.execute('SELECT id FROM jobs WHERE digest=?',(digest,)).fetchone()
                    if accepted:self.download_job=accepted[0]

    def close(self):
        self.cloud.close()

    def mapping(self,device):
        return dict(boundary='private_input_object',**self.order['scope'],file_id=self.order['file_id'],
                    parent_id=self.order['parent_id'],device_id=device,role='original',evidence='trusted fixture order binding')

    def requests(self):
        records=[]
        for source in self.store.db.execute('SELECT * FROM messages WHERE parent=?',(self.parent,)):
            if not source['acked']:
                continue
            sender=self.store.get_meta('instruction_sender:'+source['ts'])
            require(sender,'Actual admitted sender required; no approver fallback')
            if source['state'] in ('ide_dispatching','ide_running','ide_result_missing','pc_queued'):
                raise Blocked('EXISTING_OWNER_REQUIRES_RECONCILIATION')
            records.append((dict(source),sender))
        records.sort(key=lambda r:Decimal(r[0]['ts']))
        result=[]
        for index,(source,sender) in enumerate(records):
            origin=self.store.get_meta('ide_origin:'+source['ts'])
            row={**source,'sender_id':sender,'accepted_evidence':'existing Store ACK and sender metadata',
                 'origin':'pixel_owner' if origin=='pixel_owner' else 'slack'}
            pixel=self.store.get_meta('pixel_receipt:'+source['ts']) if origin=='pixel_owner' else None
            if pixel:
                require(self.store.get_meta('pixel_request:'+pixel)==source['ts'],'Original Pixel receipt binding required')
            row['text']=canonical([dict(ts=r['ts'],sender_id=s,text=r['text']) for r,s in records[:index+1]])
            # Exact stop remains an exact stop, never converted to prose history.
            if source['text'].strip()=='중지':row['text']='중지'
            request=accepted_request(self.route,row,scope=self.order['scope'],client='비고객 fixture',
                                     subject='기기·Cloud 경계 검사',pixel_receipt=pixel)
            result.append((source,request))
        return result

    def latest_guard(self,ts):
        if self.route.get('paused') or self.parent in self.route.get('held_threads',{}):
            raise Blocked('PAUSED_OR_HELD')
        latest=self.requests()
        if not latest or latest[-1][0]['ts']!=ts or latest[-1][0]['state']=='cancelled':
            raise Blocked('LATEST_ACCEPTED_INSTRUCTION_CHANGED')

    def ensure_download(self,source,request):
        asset=fingerprint([self.order['scope'],self.order['file_id'],self.order['parent_id']])
        destination=({'kind':'pixel','receipt':request['destination']['receipt']} if request['destination']['type']=='pixel'
                     else {'kind':'slack','channel_id':self.route['slack']['channel_id'],'parent':self.parent})
        origin='pixel' if destination['kind']=='pixel' else 'slack'
        payload=dict(origin=origin,channel_id=self.route['slack']['channel_id'],parent=self.parent,
                     instruction_id=source['ts'],revision=0,text=source['text'],sender_id=request['sender_id'],
                     destination=destination,capabilities=['video_download'],accounts=self.order.get('accounts',[]),
                     files=self.order.get('files',[]),customer_scopes=self.order.get('customer_scopes',[]),
                     screen=True,weight=1,stage='download',priority=0,feature='video_download',
                     result_policy=POLICY,download_source={**self.order['scope'],'file_id':self.order['file_id'],'parent_id':self.order['parent_id']},
                     input_provider_id=self.order['provider_id'],input_owner_id=self.order['owner_id'])
        # Persist the FIRST accepted request body before a separate Queue.accept.
        # Crashes/concurrent followups converge on the same deterministic work ID.
        binding=raw([self.order['scope'],self.order['file_id'],self.order['parent_id'],self.order['provider_id'],self.order['owner_id']])
        with self.devices.db() as db:
            db.execute('INSERT OR IGNORE INTO integration_assets VALUES(?,?,?,NULL)',(asset,raw(payload),binding))
            entry=db.execute('SELECT * FROM integration_assets WHERE id=?',(asset,)).fetchone()
            require(entry['mapping']==binding,'Trusted original mapping changed')
            payload=json.loads(entry['payload'])
        jid=self.devices.accept(payload)['id']
        with self.devices.db() as db:
            db.execute('UPDATE integration_assets SET jid=? WHERE id=? AND (jid IS NULL OR jid=?)',(jid,asset,jid))
        self.download_job=jid
        status=self.devices.status(jid)
        explicit=explicit_device(source['text'])
        pinned=status['device'] or explicit_device(payload['text'])
        if explicit=='conflict' or (explicit and pinned and explicit!=pinned):
            raise Blocked('EXPLICIT_DEVICE_CONTEXT_HANDOFF_REQUIRED')
        return status

    def verify_input(self,mapping,receipt):
        require(receipt.get('device_receipt'),'PR4 internal receipt required')
        raw_receipt=receipt['device_receipt']
        status=self.devices.status(raw_receipt['work_id'])
        require(status['state']=='finished' and json.loads(status['payload']).get('result_policy')==POLICY,
                'Confirmed internal download work right required')
        require(json.loads(status['result'])['download_receipt']==raw_receipt,'Different/forged device receipt')
        require(mapping==self.mapping(status['device']),'Different source/assigned device mapping')
        return self.media.verify_private_input(mapping,receipt)

    def tick(self):
        try:
            if self.route.get('paused') or self.parent in self.route.get('held_threads',{}):
                raise Blocked('PAUSED_OR_HELD')
            requests=self.requests()
            if not requests:return dict(state='idle')
            # Latest revisions are persisted before any download or Cloud action.
            for _,request in requests:self.cloud.intake(**request)
            source,request=requests[-1]
            if source['text'].strip()=='중지':
                if self.download_job:
                    status=self.devices.status(self.download_job)
                    self.devices.stop_before(status['thread'],source['ts'],self.transport)
                raise Blocked('LATEST_INSTRUCTION_STOPPED')
            self.latest_guard(source['ts'])
            status=self.ensure_download(source,request)
            self.devices.reserve()
            self.latest_guard(source['ts'])
            self.devices.drive(self.transport)
            status=self.devices.status(self.download_job)
            if not status['device']:
                return dict(state='waiting_for_download_device',reason=json.loads(status['reason']))
            require(status['state'] not in ('cancelled','stopped'),'Download is stopped; no automatic restart')
            with self.store.db:
                self.store.db.execute("UPDATE messages SET state='video_device_processing' WHERE ts=? AND state='queued'",(source['ts'],))
            device=status['device']
            # The PR3 downloader sees ONLY the already granted device, no second selection.
            plan=dict(environment_id='fixture-cloud-only',project={'existing_remote_assembly':'fixture-only'},
                      devices=[dict(id=device,platform='windows' if device=='pc' else 'mac',connected=True,
                                    download_verified=True,evidence='PR4 granted fixture work right')],assets=[self.mapping(device)])
            result=Pipeline(self.cloud,self.ports,self.root/'recovered',
                            current_guard=lambda:self.latest_guard(source['ts'])).tick(request,plan)
            if result.get('state')=='done':
                self.store.change(source['ts'],state='reported',result=canonical(result))
            return {**result,'download_job_id':self.download_job,'download_device':device}
        except (Blocked,ValueError,KeyError) as exc:
            return dict(state='blocked',reason=exc.code if isinstance(exc,Blocked) else str(exc))
