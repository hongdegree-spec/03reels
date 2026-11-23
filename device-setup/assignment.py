"""Read-only scheduler CLI. Execution rights are issued only by device_dispatch.Ledger."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'auto-dev-agent'))
from device_assignment import load_policy, plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--policy', type=Path, default=Path(__file__).with_name('assignment-policy.json'))
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    value = json.dumps(plan(json.loads(args.snapshot.read_text()), load_policy(args.policy)), ensure_ascii=False, indent=2) + '\n'
    if args.out:
        with args.out.open('x') as out:
            out.write(value)
    print(value, end='')


if __name__ == '__main__':
    main()
