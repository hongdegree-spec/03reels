"""Test harness ONLY for the retained pre-migration runner/observation contracts.

Production tick/advance/work never call these helpers. Central ingress is tested
without this harness in test_device_dispatch; old engine behavior is still covered.
"""
from unittest.mock import patch, Mock
import ide_bridge
import slack_dev


def tick(*args, **kwargs):
    if isinstance(ide_bridge.advance, Mock):
        result = ide_bridge.tick(*args, **kwargs)
    else:
        with patch.object(ide_bridge, 'advance', ide_bridge.legacy_advance):
            result = ide_bridge.tick(*args, **kwargs)
    return [r for r in result if 'channel' in r]


def work(store, slack, cfg, runner=None):
    runner = runner or slack_dev.CodexRunner()
    observed = slack_dev.work(store, slack, cfg, runner)
    if observed['state'] != 'central_dispatch_required':
        return observed
    def message_config(row):
        return runner.config_for(store,row,cfg) if callable(getattr(type(runner),'config_for',None)) else cfg
    return slack_dev.legacy_work_start(store,slack,message_config,runner)
