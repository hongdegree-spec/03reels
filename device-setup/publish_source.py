"""Publish a verified initial source copy to an empty private GitHub repository."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shlex
import subprocess

from verify_source import verify


def run(command, cwd=None, phase='command', timeout=60, check=True):
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if check and result.returncode:
        # Do not echo arbitrary stderr, URLs with credentials, or helper output.
        raise RuntimeError(phase + ' failed; inspect the named tool locally.')
    return result


def publish(source: Path, gh: Path, owner: str, repo: str, execute=False) -> dict:
    if not re.fullmatch(r'[A-Za-z0-9-]+', owner) or not re.fullmatch(r'[A-Za-z0-9_.-]+', repo):
        raise ValueError('Invalid explicit GitHub owner/repository.')
    check = verify(source, strict=True)
    source, gh = source.resolve(), gh.resolve()
    if not gh.is_file():
        raise ValueError('Verified GitHub CLI executable is required.')
    target = owner + '/' + repo
    url = 'https://github.com/' + target + '.git'
    result = {'target': target, 'source': str(source), 'source_manifest_sha256': check['manifest_sha256'],
              'files': len(check['paths']), 'published': False, 'mode': 'publish' if execute else 'plan'}
    if not execute:
        return result
    user = json.loads(run([str(gh), 'api', 'user'], phase='GitHub authentication').stdout)
    if user.get('login', '').casefold() != owner.casefold():
        raise ValueError('Authenticated GitHub account does not match the intended owner.')
    remote = run([str(gh), 'api', 'repos/' + target], phase='repository lookup', check=False)
    create = False
    if remote.returncode:
        if '(HTTP 404)' not in remote.stderr:
            raise RuntimeError('Repository lookup failed; creation was not attempted.')
        create = True
    else:
        metadata = json.loads(remote.stdout)
        if metadata.get('private') is not True or metadata.get('owner', {}).get('login', '').casefold() != owner.casefold():
            raise ValueError('Only a private repository owned by the intended account is allowed.')
        empty = run([str(gh), 'api', 'repos/' + target + '/branches?per_page=1'], check=False)
        if empty.returncode:
            if '(HTTP 409)' not in empty.stderr:
                raise RuntimeError('Could not establish that the target repository is empty.')
        elif json.loads(empty.stdout):
            raise ValueError('Remote already has branches. Preserve them and review before updating.')
    gitdir = source / '.git'
    if gitdir.is_symlink() or gitdir.is_file():
        raise ValueError('Only an isolated source repository is supported.')
    if not gitdir.exists():
        run(['git', 'init', '--initial-branch=main'], cwd=source, phase='source Git initialization')
    if run(['git', 'symbolic-ref', '--short', 'HEAD'], cwd=source).stdout.strip() != 'main':
        raise ValueError('Source branch must be main; existing branches are preserved.')
    origin = run(['git', 'remote', 'get-url', 'origin'], cwd=source, check=False)
    if origin.returncode == 0 and origin.stdout.strip() != url:
        raise ValueError('Source origin differs; no remote was changed.')
    head = run(['git', 'rev-parse', '--verify', 'HEAD'], cwd=source, check=False)
    if head.returncode == 0:
        # This helper handles only a fresh initial publication. Never push inherited history.
        raise ValueError('Source already has a commit. Verify its prior publication before resuming.')
    # All local checks precede repository creation or a commit.
    if create:
        run([str(gh), 'repo', 'create', target, '--private', '--description',
             '03reels shared writing code and device setup'], phase='private repository creation')
    # Recheck privacy after creation, immediately before uploading any content.
    metadata = json.loads(run([str(gh), 'api', 'repos/' + target], phase='repository privacy check').stdout)
    if metadata.get('private') is not True:
        raise ValueError('Repository privacy is unverified; no content uploaded.')
    verify(source, check['manifest_sha256'], strict=True)
    run(['git', 'add', '--', *check['paths']], cwd=source, phase='verified source staging')
    staged = set(run(['git', 'diff', '--cached', '--name-only', '-z'], cwd=source).stdout.rstrip('\0').split('\0'))
    if staged != set(check['paths']):
        raise ValueError('Staged source differs from the verified manifest.')
    run(['git', 'commit', '-m', 'Initialize shared writing source and device setup'], cwd=source,
        phase='initial source commit')
    commit = run(['git', 'rev-parse', 'HEAD'], cwd=source).stdout.strip()
    if origin.returncode:
        run(['git', 'remote', 'add', 'origin', url], cwd=source, phase='source origin configuration')
    helper = '!' + shlex.quote(str(gh)) + ' auth git-credential'
    try:
        pushed = run(['git', '-c', 'credential.helper=', '-c', 'credential.helper=' + helper,
                      'push', '--set-upstream', 'origin', 'main'], cwd=source, phase='initial push',
                     timeout=120, check=False)
    except subprocess.TimeoutExpired:
        raise RuntimeError('Push response unknown. Check the remote commit before any retry.') from None
    # Read the remote even after a failed response; never blindly repeat an upload.
    remote_head = run([str(gh), 'api', 'repos/' + target + '/branches/main'], check=False)
    if remote_head.returncode or json.loads(remote_head.stdout).get('commit', {}).get('sha') != commit:
        raise RuntimeError('Remote commit is not confirmed; preserve the source commit and inspect before retrying.')
    metadata = json.loads(run([str(gh), 'api', 'repos/' + target], phase='final privacy check').stdout)
    if metadata.get('private') is not True:
        raise RuntimeError('Remote commit exists but final privacy check failed.')
    result.update(published=True, commit=commit, url='https://github.com/' + target,
                  private=True, push_response_code=pushed.returncode,
                  verified_at=datetime.now(timezone.utc).isoformat())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--gh', required=True, type=Path)
    parser.add_argument('--owner', default='hongdegree-spec')
    parser.add_argument('--repo', default='03reels')
    parser.add_argument('--publish', action='store_true')
    parser.add_argument('--receipt', type=Path, required=True)
    args = parser.parse_args()
    source, receipt = args.source.resolve(), args.receipt.absolute()
    if receipt.exists() or receipt.resolve().is_relative_to(source):
        raise ValueError('Use a new receipt path outside the source repository.')
    code = 0
    try:
        result = publish(source, args.gh, args.owner, args.repo, args.publish)
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        result = {'target': args.owner + '/' + args.repo, 'source': str(source),
                  'publication_state': 'blocked_or_unconfirmed', 'published': None,
                  'reason': str(error), 'automatic_retry': False}
        code = 2
    receipt.parent.mkdir(parents=True, exist_ok=True)
    with receipt.open('x', encoding='utf-8') as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
        output.write('\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
