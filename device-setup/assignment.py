"""Deterministic central allocation planning. Never launches or transfers a task.

Snapshot ownership/locks come from the coordinator's confirmed execution records.
The caller must atomically persist/recheck a decision before any remote dispatch.
This file is a planning core, not a distributed lock or worker transport.
"""
from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import time

POLICY = Path(__file__).with_name('assignment-policy.json')


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('Expected a finite number')
    return value


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError('Slack timestamp must be a string')
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise ValueError('Invalid Slack timestamp') from error
    if not result.is_finite() or result <= 0:
        raise ValueError('Invalid Slack timestamp')
    return result


def thread_key(job):
    channel = job['channel_id']
    if not isinstance(channel, str) or not channel or ':' in channel:
        raise ValueError('Invalid channel ID')
    timestamp(job['parent'])
    return channel + ':' + job['parent']


def load_policy(path=POLICY):
    policy = json.loads(Path(path).read_text(encoding='utf-8'))
    if policy['schema_version'] != 1 or policy['coordinator'] != 'mac':
        raise ValueError('Unsupported allocation policy')
    devices = set(policy['capabilities'])
    if devices != {'mac', 'pc'}:
        raise ValueError('Expected mac and pc')
    if number(policy['availability_max_age_seconds']) <= 0:
        raise ValueError('Invalid availability age')
    if any(not isinstance(channel, str) or not channel or device not in devices
           for channel, device in policy.get('required_channel_devices', {}).items()):
        raise ValueError('Invalid required channel device')
    for kind in ('writing', 'development', 'other'):
        order = policy['tie_order'][kind]
        if len(order) != len(devices) or set(order) != devices:
            raise ValueError('Invalid device tie order')
    return policy


def plan(snapshot, policy=None, now=None):
    """Return proposals only; ready means a confirmed usable worker + disk/CPU checks.

    No AI classification, polling, RAM checks, runtime estimates, or execution cap.
    A blocked/uncertain owner is never replaced, including after heartbeat expiry.
    """
    policy = load_policy() if policy is None else policy
    now = time.time() if now is None else number(now)
    if snapshot.get('ownership_verified') is not True:
        raise ValueError('Confirmed central ownership inventory is required')
    owners = dict(snapshot['bindings'])
    if any(not isinstance(owner, str) or not owner for owner in owners.values()):
        raise ValueError('An existing thread must have a confirmed owner')
    blocked = set(snapshot['blocked_threads'])  # running, dispatching, uncertain, missing result
    locks = dict(snapshot['resource_locks'])
    workers = snapshot['workers']
    counts, available = {}, set()
    for device in policy['capabilities']:
        worker = workers.get(device)
        if worker is None:
            continue
        count = worker['active_jobs']
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError('Invalid active job count')
        counts[device] = count
        age = now - number(worker['observed_at'])
        if worker.get('ready') is True and 0 <= age <= policy['availability_max_age_seconds']:
            available.add(device)

    jobs, instructions = [], set()
    for job in snapshot['jobs']:
        key = thread_key(job)
        identity = (job['channel_id'], job['ts'])
        if identity in instructions:
            raise ValueError('Duplicate instruction in snapshot')
        instructions.add(identity)
        if timestamp(job['ts']) < timestamp(job['parent']):
            raise ValueError('Instruction precedes its Slack parent')
        if job['kind'] not in policy['tie_order']:
            raise ValueError('Unsupported work kind; use confirmed feature routing')
        if not isinstance(job['channel'], str) or not isinstance(job.get('paused', False), bool):
            raise ValueError('Invalid channel state')
        resources = job['resources']
        if not isinstance(resources, list) or any(not isinstance(r, str) or not r for r in resources):
            raise ValueError('Explicit resource inventory is required')
        jobs.append((job, key))

    jobs.sort(key=lambda item: (
        -policy['channel_priority'].get(item[0]['channel'], 0),
        timestamp(item[0]['parent']), timestamp(item[0]['ts']), item[0]['channel_id']))
    decisions, seen = [], set()
    for job, key in jobs:
        decision = {'channel_id': job['channel_id'], 'parent': job['parent'],
                    'ts': job['ts'], 'device': None, 'state': 'waiting'}
        reason = ''
        if job.get('paused', False) or job['channel'] in policy['paused_channels']:
            reason = 'channel_paused'
        elif key in blocked:
            reason = 'thread_running_or_unconfirmed'
        elif key in seen:
            reason = 'earlier_instruction_in_thread'
        elif any(resource in locks for resource in job['resources']):
            reason = 'shared_resource_busy'
        else:
            owner = owners.get(key)
            required = policy.get('required_channel_devices', {}).get(job['channel_id'])
            # Preserve an existing owner even if not in today's eligible device list.
            candidates = [owner] if owner is not None else list(available)
            candidates = [device for device in candidates if device in available
                          and job['kind'] in policy['capabilities'][device]]
            if required:
                candidates = [device for device in candidates if device == required]
            if not candidates:
                reason = ('owner_handoff_required' if required and owner and owner != required
                          else 'required_device_unavailable' if required
                          else 'owner_unavailable_or_unsupported' if owner is not None else 'no_ready_device')
            else:
                order = policy['tie_order'][job['kind']]
                device = min(candidates, key=lambda d: (counts[d], order.index(d)))
                counts[device] += 1  # Include proposals immediately to avoid a batch pile-up.
                owners[key] = device
                blocked.add(key)
                for resource in job['resources']:
                    locks[resource] = key
                decision.update(device=device, state='proposed')
                reason = ('existing_owner' if owner is not None else
                          'required_channel_device' if required else 'least_active_then_tie_order')
        seen.add(key)  # A waiting earlier comment must not be overtaken by its follow-up.
        decision['reason'] = reason
        decisions.append(decision)
    return {'schema_version': 1, 'mode': 'planning_only', 'dispatched': False,
            'decisions': decisions, 'proposed_bindings': owners}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--policy', type=Path, default=POLICY)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    result = plan(json.loads(args.snapshot.read_text(encoding='utf-8')), load_policy(args.policy))
    output = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    if args.out:
        with args.out.open('x', encoding='utf-8') as target:
            target.write(output)
    print(output, end='')


if __name__ == '__main__':
    main()
