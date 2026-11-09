"""Run one bounded development cycle in a feature-only staging directory."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from notion_client import STATUS_IN_PROGRESS, STATUS_REVIEW, get_feature, record_cycle

AGENT_DIR = Path(__file__).resolve().parent
ROOT_DIR = AGENT_DIR.parent
FEATURE_DIR = ROOT_DIR / "script-extractor"
RULES_PATH = AGENT_DIR / "AGENT_RULES.md"
COMMON_RULES_PATH = ROOT_DIR / "AGENTS.md"
CONFIG_PATH = AGENT_DIR / "config.json"
LOG_PATH = AGENT_DIR / "agent.log"
LOCK_PATH = AGENT_DIR / ".run.lock"
PENDING_PATH = AGENT_DIR / "pending-cycle.json"
REPORT_PREFIX = "AUTO_DEV_REPORT_JSON:"
EDITABLE_FILES = ("extract_reel.py", "queue_runner.py", "test_extract_reel.py")
CONTEXT_FILES = (*EDITABLE_FILES, "requirements.txt")
MAX_PROMPT_CHARS = 18000


class SetupError(RuntimeError):
    pass


def check_cli_budget(config: dict) -> None:
    """Read local help only; never spend credits or increase the user's budget."""
    cli = AGENT_DIR / "node_modules/.bin/copilot"
    if not cli.is_file() or not os.access(cli, os.X_OK):
        raise SetupError("Copilot CLI is missing")
    result = subprocess.run([str(cli), "--no-auto-update", "help", "limits"],
                            capture_output=True, text=True, timeout=20, check=False)
    match = re.search(r"Minimum:\s*([0-9.]+)\s*AI credits", result.stdout)
    if result.returncode or not match:
        raise SetupError("Cannot verify the CLI credit minimum")
    allocation = float(config["max_ai_credits"]) / (1 + int(config["max_repair_attempts"]))
    if allocation < float(match[1]):
        raise SetupError(f"CLI minimum={match[1]} credits/session; configured allocation={allocation:g}. Budget unchanged.")


def _child_environment() -> dict:
    # Only runtime variables are inherited. No API tokens, hooks, proxies,
    # tracing exporters, or permissive Copilot environment settings.
    return {key: value for key, value in os.environ.items()
            if key in {"HOME", "USER", "LOGNAME", "PATH", "TMPDIR", "LANG", "LC_ALL"}}


def _log(message: str) -> None:
    with LOG_PATH.open("a", encoding="utf-8") as stream:
        stream.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {message}\n")


def _config() -> dict:
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    if (AGENT_DIR / config["feature_directory"]).resolve() != FEATURE_DIR.resolve():
        raise ValueError("Only script-extractor is supported")
    if int(config["max_repair_attempts"]) not in (0, 1):
        raise ValueError("max_repair_attempts must be 0 or 1")
    if not 0 < float(config["max_ai_credits"]) <= 2:
        raise ValueError("AI credits must be between 0 and 2 per cycle")
    if not 0 <= int(config["max_autopilot_continues"]) <= 3:
        raise ValueError("autopilot continuations must be between 0 and 3")
    return config


def _load_rules() -> str:
    return COMMON_RULES_PATH.read_text(encoding="utf-8") + "\n\n" + RULES_PATH.read_text(encoding="utf-8")


def build_prompt(task: dict, rules: str, repair_output: str = "") -> str:
    operation = (
        "Repair only the preceding test failure. Do not start another milestone.\n"
        + repair_output[-5000:]
        if repair_output else "Choose and implement exactly one smallest unfinished milestone."
    )
    prompt = f"""You are the autonomous developer for exactly one feature: script-extractor.
Title: {task['title']}
Status: {task['status']}
Direction: {task['direction']}
Current situation: {task['situation']}
Recent page history:
{task['history']}

Rules:
{rules}

{operation}
This directory is a staging copy containing only extraction source and tests.
Edit only extract_reel.py, queue_runner.py and test_extract_reel.py. Do not create other files.
The runner executes focused tests independently after you finish; shell tools are unavailable.
Do not commit, push, deploy, access credentials, or change Notion.
At the end print exactly one final line starting with {REPORT_PREFIX} and one JSON object.
Required string keys: state (continue or review), goal, change, verification, next, situation.
Report review when ready or blocked. Never claim tests ran in this session.
"""
    if len(prompt) > MAX_PROMPT_CHARS:
        marker = "[Earlier history omitted to fit context]\n"
        remaining = len(task['history']) - (len(prompt) - MAX_PROMPT_CHARS) - len(marker)
        if remaining <= 0:
            raise SetupError("Task and rules exceed context limit; human review required")
        return build_prompt({**task, 'history': marker + task['history'][-remaining:]}, rules, repair_output)
    return prompt


def _copilot_command(prompt: str, config: dict, workspace: Path, credits: float) -> list[str]:
    command = [str(AGENT_DIR / "node_modules/.bin/copilot"), "-C", str(workspace),
               "--prompt", prompt, "--model", config["model"], "--autopilot",
               "--max-autopilot-continues", str(config["max_autopilot_continues"]),
               "--max-ai-credits", str(credits), "--no-ask-user", "--silent",
               "--no-auto-update", "--no-custom-instructions", "--disable-builtin-mcps",
               "--disallow-temp-dir", "--available-tools", "view,edit,grep,glob",
               "--allow-tool", "read", "--deny-tool", "shell", "--deny-tool", "url"]
    for name in EDITABLE_FILES:
        command.extend(["--allow-tool", f"write({workspace / name})"])
    return command


def _run_copilot(prompt: str, config: dict, workspace: Path, credits: float) -> tuple[int, str]:
    check_cli_budget(config)
    if len(prompt) > MAX_PROMPT_CHARS:
        raise SetupError("Prompt exceeds bounded context; human review required")
    completed = subprocess.run(_copilot_command(prompt, config, workspace, credits),
                               cwd=workspace, env=_child_environment(), capture_output=True,
                               text=True, timeout=1800, check=False)
    return completed.returncode, completed.stdout + "\n" + completed.stderr


def _parse_report(output: str) -> dict | None:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines or not lines[-1].startswith(REPORT_PREFIX):
        return None
    try:
        report = json.loads(lines[-1][len(REPORT_PREFIX):].strip())
    except json.JSONDecodeError:
        return None
    required = {"state", "goal", "change", "verification", "next", "situation"}
    if not isinstance(report, dict) or not required.issubset(report):
        return None
    if any(not isinstance(report[key], str) for key in required):
        return None
    if report["state"] not in {"continue", "review"}:
        return None
    return {key: report[key] for key in required}


def _sandbox_test_command(command: list[str], workspace: Path) -> list[str]:
    if sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file():
        raise SetupError("macOS test sandbox is required")
    quote = lambda path: json.dumps(str(Path(path).resolve()))
    # Generated Python tests must not be able to read the user's Keychain,
    # launch arbitrary commands, write source/user data, or access services.
    profile = f'''(version 1)
(allow default)
(deny network*)
(deny process-exec)
(allow process-exec (literal {quote(command[0])}) (literal {quote(Path(command[0]).resolve().parents[1] / 'Resources/Python.app/Contents/MacOS/Python')}))
(deny file-read* (subpath {quote(Path.home())}))
(allow file-read-metadata)
(allow file-read* (subpath {quote(workspace)}) (subpath {quote(FEATURE_DIR / '.venv')}) (subpath {quote(tempfile.gettempdir())}))
(deny file-write*)
(allow file-write* (subpath {quote(workspace)}) (subpath {quote(tempfile.gettempdir())}) (literal "/dev/null"))
'''
    return ["/usr/bin/sandbox-exec", "-p", profile, *command]


def _run_tests(workspace: Path = FEATURE_DIR) -> tuple[int, str]:
    python = FEATURE_DIR / ".venv/bin/python"
    command = [str(python if python.exists() else sys.executable),
                               "-m", "unittest", "discover", "-s", ".",
                               "-p", "test_extract_reel.py", "-v"]
    completed = subprocess.run(_sandbox_test_command(command, workspace),
                              cwd=workspace, capture_output=True, text=True,
                              timeout=300, check=False,
                              env=_child_environment())
    return completed.returncode, (completed.stdout + "\n" + completed.stderr)[-7000:]


def _blocked(task: dict, reason: str) -> dict:
    return dict(state="review", goal=task["direction"] or task["title"],
                change="개발 주기 중단 / 실행 조건 또는 검증 실패",
                verification=reason, next="실행 조건과 보관된 후보 변경을 검토",
                situation="자동 개발을 멈추고 검토를 요청합니다.")


def _flush_pending() -> int:
    pending = json.loads(PENDING_PATH.read_text(encoding="utf-8"))
    try:
        record_cycle(pending["page_id"], pending["report"], pending["status"],
                     cycle_id=pending["cycle_id"], date=pending["date"])
    except Exception as error:
        _log(f"Notion sync blocked ({type(error).__name__}); no new development")
        return 1
    PENDING_PATH.unlink()
    _log(f"Cycle recorded: {pending['status']}")
    return 0


def run_once() -> int:
    if PENDING_PATH.exists():
        return _flush_pending()
    config = _config()
    page_id = config["feature_page_id"]
    try:
        task = get_feature(page_id, config["history_entries_in_prompt"])
    except Exception as error:
        _log(f"Notion read blocked ({type(error).__name__})")
        return 1
    if task["status"] != STATUS_IN_PROGRESS:
        _log("Skipped; task is not in progress")
        return 0
    if task["title"].strip() != "script-extractor":
        _log("Blocked; configured task is not script-extractor")
        return 1

    # No Git initialization or commits required; preserve the original files and
    # all user data until a tested, conflict-free candidate is ready.
    workspace = Path(tempfile.mkdtemp(prefix="cycle-", dir=AGENT_DIR))
    originals = {}
    report = _blocked(task, "개발 실행 미완료")
    try:
        check_cli_budget(config)
        for name in CONTEXT_FILES:
            source = FEATURE_DIR / name
            if source.is_symlink():
                raise ValueError("feature inputs must not be symlinks")
            originals[name] = source.read_bytes()
            (workspace / name).write_bytes(originals[name])
        repair_output = ""
        repaired = False
        tests_passed = False
        attempts = 1 + int(config["max_repair_attempts"])
        # Divide the configured budget across initial work and the possible repair.
        credits = float(config["max_ai_credits"]) / attempts
        baseline_exit, _ = _run_tests(workspace)
        if baseline_exit:
            raise SetupError("Baseline tests fail; no model call made")
        for attempt in range(attempts):
            code, output = _run_copilot(build_prompt(task, _load_rules(), repair_output),
                                        config, workspace, credits)
            candidate = _parse_report(output)
            if code != 0 or candidate is None:
                report = _blocked(task, f"Copilot exit={code}; valid report={candidate is not None}")
                break
            report = candidate
            test_code, test_output = _run_tests(workspace)
            report["verification"] = f"독립 추출기 테스트 exit={test_code}"
            if test_code == 0:
                tests_passed = True
                break
            if attempt + 1 < attempts:
                repaired = True
                repair_output = test_output
            else:
                report = _blocked(task, "제한된 수정 후 테스트 실패. 후보 폴더에서 실패를 재현하세요.")
        if repaired:
            report["state"] = "review"
            report["next"] = "테스트 수정 1회 완료 후 변경을 검토"
        if tests_passed:
            for name in CONTEXT_FILES:
                if (FEATURE_DIR / name).is_symlink() or (FEATURE_DIR / name).read_bytes() != originals[name]:
                    raise ValueError("source changed during cycle; candidate retained")
                if (workspace / name).is_symlink() or not (workspace / name).is_file():
                    raise ValueError("candidate input removed or replaced by symlink")
            if (workspace / "requirements.txt").read_bytes() != originals["requirements.txt"]:
                raise ValueError("read-only requirements changed")
            changed = [name for name in EDITABLE_FILES
                       if (workspace / name).read_bytes() != originals[name]]
            if not changed and report["state"] == "continue":
                report = _blocked(task, "변경 없이 종료되어 반복 개발을 멈춥니다.")
            for name in EDITABLE_FILES:
                data = (workspace / name).read_bytes()
                if data != originals[name]:
                    temporary = FEATURE_DIR / ("." + name + ".auto-dev-tmp")
                    with temporary.open("xb") as stream:
                        stream.write(data)
                    os.replace(temporary, FEATURE_DIR / name)
    except SetupError as error:
        report = _blocked(task, str(error))
    except Exception as error:
        report = _blocked(task, f"실행 중단: {type(error).__name__}. 후보 폴더 보관.")
    _log(f"Candidate retained: {workspace.name}")
    pending = dict(page_id=page_id, report=report,
                   status=STATUS_REVIEW if report["state"] == "review" else STATUS_IN_PROGRESS,
                   cycle_id=str(uuid.uuid4()), date=datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d"))
    temporary = PENDING_PATH.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(pending, stream, ensure_ascii=False)
    os.replace(temporary, PENDING_PATH)
    return _flush_pending()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if not args.once:
        parser.error("use --once")
    with LOCK_PATH.open("a") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        return run_once()


if __name__ == "__main__":
    raise SystemExit(main())
