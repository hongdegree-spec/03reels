"""Pure per-request scheduling; inventories are supplied by the trusted coordinator."""
from copy import deepcopy
import json
import math
from pathlib import Path

POLICY = Path(__file__).resolve().parent.parent / 'device-setup/assignment-policy.json'


def number(value, minimum=0):
    if type(value) not in (int, float) or not math.isfinite(value) or value < minimum:
        raise ValueError('Invalid finite resource value')
    return value


def load_policy(path=POLICY):
    p = json.loads(Path(path).read_text(encoding='utf-8'))
    if p.get('schema_version') != 2 or p.get('coordinator') not in ('dot','mac'):
        raise ValueError('Central Dot policy v2 required')
    for key in ('availability_max_age_seconds', 'aging_seconds', 'disk_min_gib', 'load_max_ratio'):
        number(p[key], .001)
    return p


def explicit_device(text):
    """A hint only selects an approved device; never reads commands/paths/accounts."""
    import re
    pc = re.search(r'(?i)(?<![\w])(?:pc|피씨|컴퓨터)(?:로|에서)', text)
    mac = re.search(r'(?i)(?<![\w])(?:mac|맥북|맥)(?:으로|로|에서)', text)
    if pc and mac:
        return 'conflict'
    return 'pc' if pc else 'mac' if mac else None


def usage(worker, reservations):
    live = [j for j in reservations if j['device'] == worker['device']]
    reflected = [j for j in live if j.get('operation') in worker.get('active_operations', [])]
    bg = [j for j in live if not j['screen']]
    reflected_bg = [j for j in reflected if not j['screen']]
    # Only subtract reservations explicitly present in the heartbeat's operation
    # inventory. Unknown external work and unsent reservations must BOTH count.
    return {
        'screen': max(0, worker.get('screen_active', 0) - sum(j['screen'] for j in reflected)) + sum(j['screen'] for j in live),
        'background': max(0, worker.get('background_active', 0) - len(reflected_bg)) + len(bg),
        'weight': max(0, worker.get('background_weight', 0) - sum(j['weight'] for j in reflected_bg)) + sum(j['weight'] for j in bg),
        'active': max(0, worker.get('active_jobs', 0) - len(reflected)) + len(live),
        'total_weight': max(0, worker.get('active_weight', 0) - sum(j['weight'] for j in reflected)) + sum(j['weight'] for j in live),
    }


def reasons(job, w, reservations, p, now):
    if not w:
        return ['heartbeat_missing']
    errors = []
    if w.get('connection_first'):
        if not w.get('connected') or now>w.get('auth_expires_at',0):
            errors.append('connection_or_fresh_auth_missing')
        if not w.get('inventory_verified'):
            errors.append('cached_tool_access_inventory_unverified')
        if now>w.get('runtime_expires_at',0):
            errors.append('realtime_runtime_stale')
    if not w.get('ready') or not 0 <= now - w['observed_at'] <= p['availability_max_age_seconds']:
        errors.append('heartbeat_stale_or_not_ready')
    for field in ('capabilities', 'accounts', 'files', 'customer_scopes', 'tools'):
        if set(job.get(field, [])) - set(w.get(field, [])):
            errors.append('missing_' + field)
    if w.get('disk_free_gib', 0) < p['disk_min_gib']:
        errors.append('disk_below_minimum')
    if w.get('load_ratio', float('inf')) > p['load_max_ratio']:
        errors.append('cpu_load_above_limit')
    used = usage(w, reservations)
    if job['screen']:
        if w.get('screen_state') != 'free' or used['screen']:
            errors.append('screen_busy_locked_user_or_unknown')
    elif (used['background'] >= w['background_slots']
          or used['weight'] + job['weight'] > w['background_weight_limit']):
        errors.append('background_slots_or_weight_full')
    return errors


def plan(snapshot, policy=None, now=None):
    import time
    p = policy or load_policy()
    now = time.time() if now is None else number(now)
    if snapshot.get('ownership_verified') is not True:
        raise ValueError('Confirmed legacy ownership inventory required')
    workers = snapshot['workers']
    bindings = dict(snapshot['bindings'])
    reserved = deepcopy(snapshot['reservations'])
    blocked = set(snapshot['blocked_threads']) | {j['thread'] for j in reserved}
    # Same-thread FIFO is determined before cross-thread priority/aging.
    first = {}
    for job in sorted(snapshot['jobs'], key=lambda j: j['sequence']):
        first.setdefault(job['thread'], job['id'])
    jobs = sorted(snapshot['jobs'], key=lambda j: (
        -(j['priority'] + max(0, now - j['received_at']) / p['aging_seconds']),
        j['sequence'], j['id']))
    decisions = []
    for j in jobs:
        d = {'id': j['id'], 'state': 'waiting', 'device': None, 'reasons': {}}
        pin = j.get('explicit_device')
        owner = bindings.get(j['thread'])
        if j.get('paused'):
            d['reason'] = 'paused_or_held'
        elif j.get('stage') not in ('task', 'download', 'screen') or 'render' in j['capabilities']:
            d['reason'] = 'cloud_only_stage'
        elif j['thread'] in blocked:
            d['reason'] = 'thread_running_or_unconfirmed'
        elif first[j['thread']] != j['id']:
            d['reason'] = 'earlier_instruction_in_thread'
        elif pin == 'conflict' or (pin and owner and pin != owner):
            d['reason'] = 'explicit_device_context_handoff_required'
        else:
            candidates = [pin or owner] if pin or owner else sorted(workers)
            usable = []
            for device in candidates:
                why = reasons(j, workers.get(device), reserved, p, now)
                if why:
                    d['reasons'][device] = why
                else:
                    usable.append(device)
            if usable:
                d['candidate_scores'] = {}
                def score(device):
                    w = workers[device]
                    u = usage(w, reserved)
                    light = (.25 * min(w['load_ratio'], 1)
                             + .25 * min(w.get('ram_ratio', 0), 1)
                             + .25 * min(p['disk_min_gib'] / max(w['disk_free_gib'], 1), 1))
                    total=u['total_weight'] + w.get('queued_weight', 0) + .25 * u['active'] + light
                    d['candidate_scores'][device]={'total':total,'active_jobs':u['active'],'active_weight':u['total_weight'],
                        'queued_weight':w.get('queued_weight',0),'resource_adjustment':light,
                        'load_ratio':w['load_ratio'],'ram_ratio':w.get('ram_ratio',0),'disk_free_gib':w['disk_free_gib']}
                    return (total, device)
                device = min(usable, key=score)
                d.update(state='proposed', device=device, reason='explicit' if pin else 'thread_context' if owner else 'weighted_load_then_device_id')
                reserved.append({**j, 'device': device})
                bindings[j['thread']] = device
                blocked.add(j['thread'])
            else:
                d['reason'] = 'required_device_unavailable' if pin else 'context_device_unavailable' if owner else 'no_eligible_device'
        decisions.append(d)
    return {'schema_version': 2, 'mode': 'planning_only', 'decisions': decisions,
            'proposed_bindings': bindings}
