"""Fixed channel consumers. No coordinator, RPC, RAM scoring, or queue transfer."""
import json
import os
from pathlib import Path
import platform

POLICY = Path(__file__).resolve().parent.parent / 'device-setup/channel-owners.json'


def owner(channel, path=POLICY):
    value = json.loads(Path(path).read_text(encoding='utf-8'))
    if value.get('schema_version') != 1 or value.get('transport') != 'direct_slack':
        raise ValueError('Unsupported channel ownership policy')
    for entry in value['channels'].values():
        if entry.get('device') not in ('mac', 'pc'):
            raise ValueError('Unsupported channel owner')
    return value['channels'].get(channel, {}).get('device')


def local_device():
    if platform.system() == 'Darwin':
        return 'mac'
    if (platform.system() == 'Linux' and os.environ.get('WSL_DISTRO_NAME')
            and 'wsl2' in platform.release().lower()):
        return 'pc'
    return None


def may_receive(channel):
    required = owner(channel)
    return required is None or required == local_device()
