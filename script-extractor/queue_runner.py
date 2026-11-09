"""Process a persistent queue of Instagram Reel URLs."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from extract_reel import extract_reel

DEFAULT_QUEUE = Path(__file__).with_name("urls.txt")
DEFAULT_OUTPUT_DIR = Path(__file__).with_name("results")


def _result_path(output_dir: Path, url: str) -> Path:
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:20]
    return output_dir / f"{digest}.json"


def _write_result(path: Path, result: dict) -> None:
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as temp_file:
        json.dump(result, temp_file, ensure_ascii=False, indent=2)
        temp_file.write("\n")
        temp_path = Path(temp_file.name)
    os.replace(temp_path, path)


def _log_failure(output_dir: Path, url: str, error: Exception, phase: str) -> None:
    failure = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "url": url,
        "phase": phase,
        "error": str(error),
    }
    with (output_dir / "failures.jsonl").open("a", encoding="utf-8") as log_file:
        log_file.write(json.dumps(failure, ensure_ascii=False) + "\n")


def process_queue(
    queue_path: Path,
    output_dir: Path,
    extractor: Callable[[str], dict[str, str]] = extract_reel,
) -> dict[str, int]:
    output_dir.mkdir(parents=True, exist_ok=True)
    lines = queue_path.read_text(encoding="utf-8").splitlines()
    urls = [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]
    counts = {"processed": 0, "skipped": 0, "failed": 0}
    seen: set[str] = set()

    for url in urls:
        if url in seen:
            counts["skipped"] += 1
            continue
        seen.add(url)
        path = _result_path(output_dir, url)

        if path.exists():
            counts["skipped"] += 1
            continue

        try:
            result = extractor(url)
        except Exception as error:
            counts["failed"] += 1
            _log_failure(output_dir, url, error, "extract")
            continue

        _write_result(path, result)
        counts["processed"] += 1

    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue", type=Path, default=DEFAULT_QUEUE)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args()

    try:
        counts = process_queue(args.queue, args.output_dir)
    except Exception as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(json.dumps(counts, ensure_ascii=False, indent=2))
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())