#!/usr/bin/env bash
# Run inside Ubuntu/WSL2. Does not install/start Slack or Notion workers.
set -euo pipefail
task_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ "$(uname -s)" != "Linux" || -z "${WSL_DISTRO_NAME:-}" ]]; then
  echo 'Run this in the PC Ubuntu WSL2 terminal.' >&2
  exit 2
fi
case "${1:---check}" in
  --install)
    sudo apt-get update
    sudo apt-get install -y git python3 python3-venv python3-pip ffmpeg
    ;;
  --extractor)
    python3 -m venv "$task_root/script-extractor/.venv"
    "$task_root/script-extractor/.venv/bin/python" -m pip install -r "$task_root/script-extractor/requirements.txt"
    ;;
  --check) ;;
  *) echo 'Usage: bootstrap-wsl.sh [--check|--install|--extractor]' >&2; exit 2 ;;
esac
python3 "$task_root/device-setup/check_device.py"
