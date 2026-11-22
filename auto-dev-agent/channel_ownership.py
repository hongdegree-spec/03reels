"""Only the approved Mac coordinator consumes Slack; channels do not select workers."""
import json
import os
from pathlib import Path
import platform

POLICY = Path(__file__).resolve().parent.parent / 'device-setup/channel-owners.json'


def owner(channel, path=POLICY):
    value = json.loads(Path(path).read_text(encoding='utf-8'))
    if (value.get('schema_version') != 2 or value.get('transport') != 'central_dispatch'
            or value.get('coordinator') != 'mac' or value.get('channels') != {}):
        raise ValueError('Central intake policy required; migrate old channel owners explicitly')
    return None  # Work classification is independent of device selection.


def local_device():
    if platform.system() == 'Darwin':
        return 'mac'
    if (platform.system() == 'Linux' and os.environ.get('WSL_DISTRO_NAME')
            and 'wsl2' in platform.release().lower()):
        return 'pc'
    return None


def may_receive(channel):
    owner(channel)  # Fail closed on an unmigrated policy.
    return local_device() == 'mac'
