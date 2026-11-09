"""Read-only installation checks. Never prints credentials or calls a model."""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import subprocess
from pathlib import Path

from auto_dev_agent import AGENT_DIR, FEATURE_DIR, _config, _run_tests, check_cli_budget
from notion_client import KEYCHAIN_SERVICE, validate_remote_setup


def check_setup(local_only: bool = False) -> list[str]:
    blockers = []
    config = _config()
    try:
        check_cli_budget(config)
    except Exception as error:
        blockers.append(str(error))
    try:
        result = subprocess.run([os.sys.executable, "-m", "unittest", "discover", "-s", ".", "-v"],
                                cwd=AGENT_DIR, capture_output=True, text=True, timeout=120)
        if result.returncode:
            blockers.append("Agent tests failed; run unittest locally for details")
        code, _ = _run_tests(FEATURE_DIR)
        if code:
            blockers.append("Focused extractor tests failed")
    except Exception as error:
        blockers.append(f"Test preflight failed ({type(error).__name__})")
    try:
        with (AGENT_DIR / "com.cindy.03reels.auto-dev.plist").open("rb") as stream:
            plist = plistlib.load(stream)
        if plist["Label"] != "com.cindy.03reels.auto-dev" or plist["StartInterval"] != 1800:
            blockers.append("Unexpected development LaunchAgent configuration")
        if not os.access(AGENT_DIR / "install_agent.sh", os.X_OK):
            blockers.append("install_agent.sh is not executable")
    except Exception:
        blockers.append("Development LaunchAgent plist is invalid")
    if local_only:
        return blockers
    # Installer relies on Keychain, not a temporary shell environment token.
    try:
        import getpass
        result = subprocess.run(["/usr/bin/security", "find-generic-password", "-a", getpass.getuser(),
                                 "-s", KEYCHAIN_SERVICE, "-w"], capture_output=True, timeout=10)
        if result.returncode or not result.stdout.strip():
            blockers.append("Notion Keychain item is missing")
        else:
            previous = os.environ.pop("NOTION_TOKEN", None)
            try:
                validate_remote_setup(config["feature_page_id"])
            finally:
                if previous is not None:
                    os.environ["NOTION_TOKEN"] = previous
    except Exception as error:
        blockers.append(f"Notion remote schema/access unverified ({type(error).__name__})")
    try:
        login_path = Path.home() / ".copilot/config.json"
        data = json.loads(login_path.read_text()) if login_path.is_file() else {}
        if not (data.get("logged_in_users") or data.get("last_logged_in_user")):
            blockers.append("Copilot login metadata missing; run copilot login")
    except Exception:
        blockers.append("Copilot login metadata unreadable")
    return blockers


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-only", action="store_true")
    args = parser.parse_args()
    blockers = check_setup(args.local_only)
    for blocker in blockers:
        print("BLOCKED: " + blocker)
    if not blockers:
        print("Preflight passed (no model session started).")
    return int(bool(blockers))


if __name__ == "__main__":
    raise SystemExit(main())
