"""Retired entry point. Reconcile old receipts using the pinned legacy release.

Central intake is device_route; work rights are device_dispatch. This tombstone
starts no worker, Slack consumer, listener or tunnel. Old state is never deleted.
"""


def main(*args, **kwargs):
    raise RuntimeError('Retired device-fixed runner; preserve old receipts and use verified central dispatch')


advance = worker_once = server = main

if __name__ == '__main__':
    main()
