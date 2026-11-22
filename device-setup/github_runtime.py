"""Official GitHub source pin, transient checkout, and read-only offline guard.

No installation, copied credentials, default business runner or background daemon.
Both OS workers consume the same explicit repository/ref/SHA; caches are never
an editable authority. Old task IDs/state remain outside this temporary source.
"""
from contextlib import contextmanager
import argparse,json,re,shutil,subprocess,sys,tempfile
from pathlib import Path
from verify_source import verify

REPOSITORY='hongdegree-spec/03reels'
REMOTE='https://github.com/'+REPOSITORY+'.git'


def validate(ref,sha):
    if not isinstance(ref,str) or not re.fullmatch(r'refs/heads/[A-Za-z0-9][A-Za-z0-9/_-]*',ref):raise ValueError('OFFICIAL_BRANCH_REF_REQUIRED')
    if not isinstance(sha,str) or not re.fullmatch('[a-f0-9]{40}',sha):raise ValueError('EXPLICIT_COMMON_COMMIT_PIN_REQUIRED')


def command(root,args,*,runner=subprocess.run):
    git=shutil.which('git')
    if not git:raise ValueError('EXISTING_GIT_UNAVAILABLE')
    try:r=runner([git,'-C',str(root),*args],capture_output=True,text=True,timeout=45)
    except (OSError,subprocess.TimeoutExpired):raise ValueError('GITHUB_OR_GIT_UNAVAILABLE_NO_NEW_WORK') from None
    if r.returncode:raise ValueError('GITHUB_OR_GIT_UNAVAILABLE_NO_NEW_WORK')
    return r.stdout.strip()


def inspect(root,ref,sha,*,online=True,rollback=False,runner=subprocess.run,integrity=verify):
    validate(ref,sha);root=Path(root).absolute()
    if root.resolve()!=root:raise ValueError('TRANSIENT_SOURCE_SYMLINK_REJECTED')
    origin=command(root,['remote','get-url','origin'],runner=runner)
    if origin!=REMOTE:raise ValueError('ONLY_CANONICAL_GITHUB_REMOTE_ALLOWED')
    actual=command(root,['rev-parse','HEAD'],runner=runner)
    if actual!=sha or command(root,['status','--porcelain'],runner=runner):raise ValueError('CLEAN_EXACT_COMMON_PIN_REQUIRED')
    verified=integrity(root)
    if verified.get('verified') is not True:raise ValueError('SOURCE_INTEGRITY_REQUIRED')
    result=dict(repository=REPOSITORY,ref=ref,source_revision=sha,source_integrity_verified=True,
        source_manifest_sha256=verified.get('manifest_sha256'),online_verified=False,new_work_allowed=False,
        mode='offline_observe_only',business_execution_started=False)
    if not online:return result
    try:lines=command(root,['ls-remote','--exit-code','origin',ref],runner=runner).splitlines()
    except ValueError:
        result['reason']='GitHub 조회 불가 · 신규 접수/실행 금지 · 기존 작업 ID 관찰만';return result
    values=[line.split() for line in lines]
    if len(values)!=1 or len(values[0])!=2 or values[0][1]!=ref or not re.fullmatch('[a-f0-9]{40}',values[0][0]):raise ValueError('EXACT_REMOTE_REF_PROOF_REQUIRED')
    head=values[0][0]
    if not rollback and head!=sha:raise ValueError('REMOTE_REF_MOVED_REVIEW_NEW_PIN_FIRST')
    if rollback:
        command(root,['merge-base','--is-ancestor',sha,head],runner=runner)
    result.update(online_verified=True,new_work_allowed=True,remote_head=head,mode='explicit_rollback_pin' if rollback else 'verified_common_pin')
    return result


@contextmanager
def checkout(ref,sha,*,rollback=False,runner=subprocess.run):
    validate(ref,sha)
    # A fresh transient clone avoids mutable independent source copies and stale
    # executable pycache. Existing runtime databases/credentials are never copied.
    with tempfile.TemporaryDirectory(prefix='03reels-source-') as temp:
        root=Path(temp).resolve();git=shutil.which('git')
        if not git:raise ValueError('EXISTING_GIT_UNAVAILABLE')
        try:r=runner([git,'clone','--no-checkout','--branch',ref.removeprefix('refs/heads/'),REMOTE,str(root)],capture_output=True,text=True,timeout=90)
        except (OSError,subprocess.TimeoutExpired):raise ValueError('GITHUB_SOURCE_FETCH_FAILED_NO_FALLBACK_COPY') from None
        if r.returncode:raise ValueError('GITHUB_SOURCE_FETCH_FAILED_NO_FALLBACK_COPY')
        command(root,['checkout','--detach',sha],runner=runner)
        proof=inspect(root,ref,sha,rollback=rollback,runner=runner)
        if not proof['new_work_allowed']:raise ValueError('OFFLINE_NEW_WORK_BLOCKED')
        yield root,proof


def smoke(root,proof,*,runner=subprocess.run):
    if not proof.get('new_work_allowed'):raise ValueError('OFFLINE_NEW_WORK_BLOCKED')
    with tempfile.TemporaryDirectory(prefix='03reels-python-cache-') as cache:
        args=[sys.executable,'-I','-B','-X','utf8','-X','pycache_prefix='+cache,str(Path(root)/'device-setup/integration_smoke.py'),'--portable','--expected-sha',proof['source_revision']]
        r=runner(args,cwd=root,timeout=180)
        if r.returncode:raise ValueError('PINNED_SOURCE_SMOKE_FAILED')


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('operation',choices=('inspect','checkout-smoke'))
    p.add_argument('--ref',required=True);p.add_argument('--sha',required=True);p.add_argument('--root',default='.')
    p.add_argument('--offline',action='store_true');p.add_argument('--rollback',action='store_true');args=p.parse_args()
    try:
        if args.operation=='inspect':result=inspect(Path(args.root).resolve(),args.ref,args.sha,online=not args.offline,rollback=args.rollback)
        else:
            if args.offline:raise ValueError('OFFLINE_NEW_WORK_BLOCKED')
            with checkout(args.ref,args.sha,rollback=args.rollback) as (root,result):smoke(root,result)
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0 if result['new_work_allowed'] or args.offline else 2
    except ValueError as exc:print(json.dumps(dict(state='blocked',reason=str(exc),new_work_allowed=False),ensure_ascii=False));return 2


if __name__=='__main__':raise SystemExit(main())
