"""Dot is the canonical ingress; standalone local consumers fail closed."""
import json
import os
from pathlib import Path
import platform

POLICY = Path(__file__).resolve().parent.parent / 'device-setup/channel-owners.json'


def intake_role(path=None):
    value = json.loads(Path(path or POLICY).read_text(encoding='utf-8'))
    if (value.get('schema_version') != 2 or value.get('transport') != 'central_dispatch'
            or value.get('coordinator') not in ('dot','mac') or value.get('channels') != {}):
        raise ValueError('Central intake policy required; migrate old channel owners explicitly')
    return value['coordinator']


def owner(channel, path=None):
    intake_role(path)
    return None  # Work classification is independent of device selection.


def local_device():
    if platform.system() == 'Darwin':
        return 'mac'
    if (platform.system() == 'Linux' and os.environ.get('WSL_DISTRO_NAME')
            and 'wsl2' in platform.release().lower()):
        return 'pc'
    return None


def may_receive(channel):
    return intake_role()=='mac' and local_device()=='mac'  # legacy fixture/explicit migration only
