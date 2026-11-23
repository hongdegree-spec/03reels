"""Read-only release/rollback handoff inventory. Never resets or migrates a DB."""
import argparse,hashlib,json,re,sqlite3
from contextlib import closing
from pathlib import Path


def audit(root,new_source):
    if not re.fullmatch('[a-f0-9]{40}',new_source):raise ValueError('EXACT_NEW_RELEASE_REQUIRED')
    root=Path(root).absolute()
    if root.resolve()!=root:raise ValueError('STATE_ROOT_SYMLINK_REJECTED')
    paths={'hub':root/'dot.sqlite3','devices':root/'devices/dispatch.sqlite3'}
    if not all(p.is_file() and not p.is_symlink() for p in paths.values()):
        return dict(ready=False,reason='EXISTING_STATE_REQUIRED_NO_EMPTY_RESET',new_source=new_source,state_modified=False)
    with closing(sqlite3.connect(paths['hub'].as_uri()+'?mode=ro',uri=True)) as hub:
        identity=hub.execute('SELECT queue,source FROM dot_identity').fetchone()
        tasks=hub.execute('SELECT id,channel,parent,revision,state,owner,cloud_task FROM dot_tasks ORDER BY id').fetchall()
        receipts=hub.execute('SELECT id,task,revision,kind,payload,receipt FROM dot_effects ORDER BY id').fetchall()
        aliases=hub.execute('SELECT channel,parent,task FROM dot_aliases ORDER BY channel,parent').fetchall()
        tables={r[0] for r in hub.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        metadata=hub.execute('SELECT key,value FROM dot_metadata ORDER BY key').fetchall() if 'dot_metadata' in tables else []
        continuations=hub.execute('SELECT * FROM dot_continuations ORDER BY task,revision,attempt').fetchall() if 'dot_continuations' in tables else []
    with closing(sqlite3.connect(paths['devices'].as_uri()+'?mode=ro',uri=True)) as devices:
        source=devices.execute("SELECT value FROM metadata WHERE key='source'").fetchone()
        jobs=devices.execute('SELECT id,thread,state,device,operation,sent,result,payload FROM jobs ORDER BY id').fetchall()
        bindings=devices.execute('SELECT thread,device FROM bindings ORDER BY thread').fetchall()
    # Inventory hash covers original thread/operation/results without printing
    # message prose, tokens, source paths, credentials or result URLs.
    data=dict(identity=identity,device_source=source,tasks=tasks,receipts=receipts,aliases=aliases,jobs=jobs,bindings=bindings,
              metadata=metadata,continuations=continuations)
    digest=hashlib.sha256(json.dumps(data,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    active=[j[0] for j in jobs if j[2] not in ('finished','cancelled')]
    pending=[r[0] for r in receipts if r[-1] is None]
    matching=bool(identity and source and identity[1]==source[0]==new_source)
    return dict(ready=matching and not pending,source_matches=matching,new_source=new_source,
        current_source=identity[1] if identity else None,inventory_sha256=digest,task_count=len(tasks),job_count=len(jobs),
        preserved_thread_count=len(aliases),preserved_binding_count=len(bindings),active_job_ids=active,
        uncertain_effect_ids=pending,state_modified=False,empty_reset_allowed=False,
        reason='same pinned release; observe existing operations' if matching else 'RECONCILE_PINNED_RELEASE_KEEP_OLD_WORKER_NO_IMPLICIT_MIGRATION')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--state-root',required=True);p.add_argument('--new-sha',required=True)
    args=p.parse_args();print(json.dumps(audit(args.state_root,args.new_sha),ensure_ascii=False,indent=2))
