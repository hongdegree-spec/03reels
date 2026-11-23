"""Connection-first preparation policy; no transport, credentials or task creation.

Only an existing authenticated host adapter may supply peer/auth/catalog proofs.
These methods are internal trust boundaries, never Slack message deserializers.
Catalog facts are cached; auth/runtime are refreshed independently.
"""
import json
import time

import device_assignment as allocation
from device_dispatch import raw

FACTS=('capabilities','accounts','files','customer_scopes','tools')
REFRESH={'initial','reconnected','configuration_changed','execution_error'}


class Broker:
    def __init__(self, ledger, *, auth_max_age=60, runtime_max_age=15):
        self.q=ledger;self.clock=ledger.clock
        self.auth_age=auth_max_age;self.runtime_age=runtime_max_age
        with ledger.db() as db:
            db.executescript('''
              CREATE TABLE IF NOT EXISTS peer_connections(device TEXT PRIMARY KEY,identity TEXT,epoch TEXT,
                configuration TEXT,online INTEGER,authenticated_at REAL,evidence TEXT,refresh_reason TEXT);
              CREATE TABLE IF NOT EXISTS peer_catalogs(device TEXT PRIMARY KEY,epoch TEXT,configuration TEXT,
                facts TEXT,evidence TEXT,refreshed_at REAL);
            ''')
            db.execute('INSERT OR REPLACE INTO metadata VALUES(?,?)',('connection_first_required','1'))

    def _identity(self,device,identity):
        if self.q.registry.get(device,{}).get('identity')!=identity:
            raise ValueError('Approved peer identity mismatch')

    def connection(self, device, identity, *, epoch, configuration, authenticated_at, evidence, online=True):
        self._identity(device,identity)
        now=self.clock()
        if (not epoch or not configuration or not evidence or type(online) is not bool
                or not 0 <= now-allocation.number(authenticated_at) <= self.auth_age):
            raise ValueError('Fresh authenticated connection proof required')
        with self.q.db() as db:
            old=db.execute('SELECT * FROM peer_connections WHERE device=?',(device,)).fetchone()
            if old and authenticated_at < old['authenticated_at']:
                raise ValueError('Delayed auth proof cannot refresh connection')
            reason=('initial' if not old else 'reconnected' if old['epoch']!=epoch or not old['online'] and online
                    else 'configuration_changed' if old['configuration']!=configuration else old['refresh_reason'])
            if reason in ('reconnected','configuration_changed'):
                db.execute('DELETE FROM peer_catalogs WHERE device=?',(device,))
            db.execute('INSERT OR REPLACE INTO peer_connections VALUES(?,?,?,?,?,?,?,?)',
                       (device,identity,epoch,configuration,int(online),authenticated_at,evidence,reason))

    def _peer(self,db,device):
        peer=db.execute('SELECT * FROM peer_connections WHERE device=?',(device,)).fetchone()
        if not peer or not peer['online'] or not 0 <= self.clock()-peer['authenticated_at'] <= self.auth_age:
            raise ValueError('Connection offline or authentication stale')
        return peer

    def refresh_reason(self,device):
        with self.q.db() as db:
            peer=self._peer(db,device)
            catalog=db.execute('SELECT * FROM peer_catalogs WHERE device=?',(device,)).fetchone()
            return peer['refresh_reason'] or ('initial' if not catalog else None)

    def context_ready(self,device):
        """Fresh explicit-device context, without fabricating a local work ACK."""
        try:
            with self.q.db() as db:
                peer=self._peer(db,device)
                row=db.execute('SELECT info FROM workers WHERE device=?',(device,)).fetchone()
                if not row:return False
                worker=json.loads(row[0])
                return bool(worker.get('ready') and worker.get('source_revision')==self.q.source
                    and 0<=self.clock()-worker.get('observed_at',0)<=self.runtime_age
                    and self._current_inventory(db,peer,worker))
        except ValueError:return False

    def execution_error(self,device,identity, *, operation,evidence):
        self._identity(device,identity)
        if not operation or not evidence:raise ValueError('Exact execution error evidence required')
        with self.q.db() as db:
            self._peer(db,device)
            job=db.execute('SELECT device,sent,state FROM jobs WHERE operation=?',(operation,)).fetchone()
            if not job or job['device']!=device or not job['sent'] or job['state'] not in ('running','uncertain'):
                raise ValueError('Exact accepted/in-flight device execution error required')
            # Only actual execution error invalidates facts, never mere queue waiting.
            db.execute("UPDATE peer_connections SET refresh_reason='execution_error' WHERE device=?",(device,))
            db.execute('DELETE FROM peer_catalogs WHERE device=?',(device,))

    def catalog(self,device,identity, *, reason,facts,evidence):
        self._identity(device,identity)
        if reason not in REFRESH or not evidence:raise ValueError('Supported inventory refresh reason required')
        with self.q.db() as db:
            peer=self._peer(db,device)
            existing=db.execute('SELECT * FROM peer_catalogs WHERE device=?',(device,)).fetchone()
            needed=peer['refresh_reason'] or ('initial' if not existing else None)
            if reason!=needed:raise ValueError('Inventory refresh not needed or reason mismatch')
            approved=self.q.registry[device]
            value={k:sorted(set(facts.get(k,[])) & set(approved.get(k,[]))) for k in FACTS}
            db.execute('INSERT OR REPLACE INTO peer_catalogs VALUES(?,?,?,?,?,?)',
                       (device,peer['epoch'],peer['configuration'],raw(value),evidence,self.clock()))
            db.execute("UPDATE peer_connections SET refresh_reason='' WHERE device=?",(device,))
        return value

    def runtime(self,device,identity,info):
        self._identity(device,identity)
        if not 0 <= self.clock()-allocation.number(info.get('collected_at')) <= self.runtime_age:
            raise ValueError('Realtime screen/load/memory/disk/queue snapshot required')
        mandatory={'sequence','collected_at','screen_state','screen_active','background_active','background_weight',
                   'active_jobs','active_weight','active_operations','queued_weight','load_ratio','ram_ratio','disk_free_gib'}
        if not mandatory <= set(info):raise ValueError('Incomplete realtime runtime observation')
        with self.q.db() as db:
            peer=self._peer(db,device)
            cat=db.execute('SELECT * FROM peer_catalogs WHERE device=?',(device,)).fetchone()
            if not cat or peer['refresh_reason'] or (cat['epoch'],cat['configuration'])!=(peer['epoch'],peer['configuration']):
                raise ValueError('Current cached tool/access inventory required')
            facts=json.loads(cat['facts']);expires=peer['authenticated_at']+self.auth_age
            generation=[cat['epoch'],cat['configuration'],cat['refreshed_at']]
        # Runtime-provided capability/account/path assertions never refresh facts.
        self.q.heartbeat(device,identity,{**info,**facts,'ready':info.get('ready',True)})
        with self.q.db() as db:
            row=db.execute('SELECT info FROM workers WHERE device=?',(device,)).fetchone()
            value=json.loads(row[0]);value.update(connection_first=True,connected=True,auth_expires_at=expires,
                runtime_expires_at=info['collected_at']+self.runtime_age,inventory_verified=True,
                inventory_generation=generation,tools=facts['tools'])
            db.execute('UPDATE workers SET info=? WHERE device=?',(raw(value),device))

    def reserve(self,**kwargs):
        # Persist current connection status into the same scheduler snapshot. The
        # scheduler rechecks expiries inside its atomic reservation transaction.
        with self.q.db() as db:
            for row in db.execute('SELECT device,info FROM workers').fetchall():
                value=json.loads(row['info'])
                try:
                    peer=self._peer(db,row['device'])
                    value['connected']=True
                    value['auth_expires_at']=peer['authenticated_at']+self.auth_age
                    value['inventory_verified']=self._current_inventory(db,peer,value)
                except ValueError:value['connected']=False
                db.execute('UPDATE workers SET info=? WHERE device=?',(raw(value),row['device']))
        return self.q.reserve(**kwargs)

    def _current_inventory(self,db,peer,worker):
        catalog=db.execute('SELECT * FROM peer_catalogs WHERE device=?',(peer['device'],)).fetchone()
        return bool(catalog and not peer['refresh_reason'] and worker.get('inventory_generation')==
                    [catalog['epoch'],catalog['configuration'],catalog['refreshed_at']])

    def drive(self,adapter,blocked_threads=(),admission_guard=None,submit_claim=None):
        def guard(row,job):
            if admission_guard is not None:
                allowed,reason=admission_guard(row,job)
                if not allowed:return False,reason
            try:
                with self.q.db() as db:
                    peer=self._peer(db,row['device'])
                    worker=db.execute('SELECT info FROM workers WHERE device=?',(row['device'],)).fetchone()
                    value=json.loads(worker[0]) if worker else None
                    if value:
                        value.update(connection_first=True,connected=True,
                            auth_expires_at=peer['authenticated_at']+self.auth_age,
                            inventory_verified=self._current_inventory(db,peer,value))
                    reservations=[{**json.loads(r['payload']),'device':r['device'],'operation':r['operation']}
                        for r in db.execute("SELECT * FROM jobs WHERE state IN ('assigned','running','uncertain') AND id!=?",(row['id'],))]
                if row['sent']:return True,''  # Same-operation lookup only; no new execution.
                errors=allocation.reasons(job,value,reservations,self.q.policy,self.clock())
                return not errors,','.join(errors)
            except ValueError:return False,'connection_offline_or_auth_stale'
        return self.q.drive(adapter,blocked_threads,admission_guard=guard,submit_claim=submit_claim)


def context_route(context, *, scope, cloud_authenticated, local_authenticated):
    """Context is loaded from confirmed ownership records, never parsed from text.

    A Cloud task wins before local-device availability. Unknown local acceptance
    is never converted to a handoff/retry. This returns a route, not a launch.
    """
    if not context.get('ownership_verified') or context.get('scope')!=scope:
        return dict(action='wait',reason='confirmed_original_context_required')
    task=context.get('cloud_task_id')
    if task:
        if not context.get('cloud_task_binding_verified'):
            return dict(action='wait',task_id=task,reason='cloud_task_binding_unverified')
        return dict(action='same_cloud_task' if cloud_authenticated else 'observe_existing_cloud_when_reconnected',
                    task_id=task,create_new_task=False,reason='existing_cloud_precedes_local_device_state')
    owner=context.get('device')
    if context.get('download_completed') and context.get('private_input_verified'):
        return dict(action='reuse_verified_input',device=owner,redownload=False)
    if owner and local_authenticated.get(owner):
        return dict(action='same_local_context',device=owner,new_work_right=False)
    proof=context.get('handoff',{})
    safe=(proof.get('old_operation_fenced') is True and proof.get('safe_checkpoint_verified') is True
          and proof.get('target_source_access_verified') is True
          and proof.get('acceptance_state') in ('not_accepted','terminated') and proof.get('evidence'))
    if owner and safe:
        target=proof.get('target_device')
        if context.get('explicit_device') and context['explicit_device']!=target:
            return dict(action='wait',reason='explicit_device_prevents_handoff')
        if target!=owner and local_authenticated.get(target):
            return dict(action='verified_handoff_plan',device=target,old_device=owner,
                        execute=False,reason='termination_fence_checkpoint_and_access_verified')
    return dict(action='wait',device=owner,reason='local_acceptance_or_termination_handoff_unconfirmed')
