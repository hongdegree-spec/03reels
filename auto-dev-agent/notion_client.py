"""Minimal Notion API client for the single script-extractor task page."""

from __future__ import annotations

import getpass
import json
import os
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib import error, parse, request

API_URL = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
KEYCHAIN_SERVICE = "com.cindy.03reels.auto-dev.notion"
STATUS_IN_PROGRESS = "진행 중"
STATUS_REVIEW = "검토요청"


class NotionError(RuntimeError):
    pass


def get_token() -> str:
    token = os.environ.get("NOTION_TOKEN", "").strip()
    if token:
        return token
    if os.name == "posix" and Path("/usr/bin/security").exists():
        result = subprocess.run(
            [
                "/usr/bin/security",
                "find-generic-password",
                "-a",
                getpass.getuser(),
                "-s",
                KEYCHAIN_SERVICE,
                "-w",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    raise NotionError(
        "Notion token is not configured. Store it in NOTION_TOKEN or macOS Keychain."
    )


def _api_request(method: str, path: str, payload: dict | None = None) -> dict:
    token = get_token()
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    api_request = request.Request(
        f"{API_URL}/{path.lstrip('/')}",
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        },
        method=method,
    )
    try:
        with request.urlopen(api_request, timeout=20) as response:
            raw = response.read()
    except error.HTTPError as exception:
        raise NotionError(f"Notion API returned HTTP {exception.code}") from None
    except (error.URLError, TimeoutError) as exception:
        raise NotionError(f"Notion API request failed: {exception}") from exception
    return json.loads(raw) if raw else {}


def _plain_text(block: dict) -> str:
    block_type = block.get("type", "")
    content = block.get(block_type, {})
    return "".join(item.get("plain_text", "") for item in content.get("rich_text", []))


def _property_text(properties: dict, name: str, kind: str) -> str:
    value = properties.get(name, {})
    items = value.get(kind, [])
    return "".join(item.get("plain_text", "") for item in items)


def _schema(page: dict) -> tuple[dict, str, str]:
    properties = page.get("properties", {})
    status = properties.get("상태", {})
    kind = status.get("type")
    if kind not in {"status", "select"}:
        raise NotionError("상태 must be a status or select property")
    for name in ("진행 방향", "현재 상황"):
        if properties.get(name, {}).get("type") != "rich_text":
            raise NotionError(f"{name} must be rich_text")
    titles = [name for name, value in properties.items() if value.get("type") == "title"]
    if len(titles) != 1:
        raise NotionError("Expected exactly one title property")
    return properties, kind, titles[0]


def _blocks(page_id: str) -> list[dict]:
    blocks = []
    cursor = None
    while True:
        query = {"page_size": 100}
        if cursor:
            query["start_cursor"] = cursor
        response = _api_request("GET", f"blocks/{page_id}/children?{parse.urlencode(query)}")
        blocks.extend(response.get("results", []))
        if not response.get("has_more"):
            return blocks
        next_cursor = response.get("next_cursor")
        if not next_cursor or next_cursor == cursor:
            raise NotionError("Invalid block pagination")
        cursor = next_cursor


def get_feature(page_id: str, history_limit: int = 6) -> dict[str, str]:
    page = _api_request("GET", f"pages/{page_id}")
    properties, kind, title_name = _schema(page)
    texts = [text for item in _blocks(page_id) if (text := _plain_text(item))]
    return {
        "title": _property_text(properties, title_name, "title"),
        "status": (properties["상태"].get(kind) or {}).get("name", ""),
        "direction": _property_text(properties, "진행 방향", "rich_text"),
        "situation": _property_text(properties, "현재 상황", "rich_text"),
        "history": "\n".join(texts[-5 * max(1, min(history_limit, 6)):])[-12000:],
    }


def validate_remote_setup(page_id: str) -> None:
    page = _api_request("GET", f"pages/{page_id}")
    properties, kind, title_name = _schema(page)
    if _property_text(properties, title_name, "title").strip() != "script-extractor":
        raise NotionError("Configured page is not script-extractor")
    parent = page.get("parent", {})
    if parent.get("type") != "database_id":
        raise NotionError("Expected a database task page")
    database = _api_request("GET", f"databases/{parent['database_id']}")
    options = database.get("properties", {}).get("상태", {}).get(kind, {}).get("options", [])
    if not {STATUS_IN_PROGRESS, STATUS_REVIEW}.issubset({option.get("name") for option in options}):
        raise NotionError("Required task states are missing")
    _blocks(page_id)


def _paragraph(text: str) -> list[dict]:
    chunks = [text[index : index + 1800] for index in range(0, max(len(text), 1), 1800)]
    return [
        {
            "object": "block",
            "type": "paragraph",
            "paragraph": {
                "rich_text": [{"type": "text", "text": {"content": chunk or "(empty)"}}]
            },
        }
        for chunk in chunks
    ]


def record_cycle(page_id: str, report: dict[str, str], status: str,
                 *, cycle_id: str = "", date: str = "") -> None:
    if status not in {STATUS_IN_PROGRESS, STATUS_REVIEW}:
        raise ValueError("Auto-dev may only keep a task in progress or request review")
    page = _api_request("GET", f"pages/{page_id}")
    properties, kind, title_name = _schema(page)
    if _property_text(properties, title_name, "title").strip() != "script-extractor":
        raise NotionError("Configured task changed")
    current_status = (properties["상태"].get(kind) or {}).get("name", "")
    today = date or datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d")
    heading_text = f"{today} | {status}" + (f" | {cycle_id}" if cycle_id else "")
    # Record history before status; retries find the cycle marker rather than
    # appending the same history again after a partial network failure.
    existing = _blocks(page_id) if cycle_id else []
    if not any(_plain_text(block) == heading_text for block in existing):
        heading = {"object": "block", "type": "heading_3", "heading_3": {
            "rich_text": [{"type": "text", "text": {"content": heading_text}}]}}
        children = [heading]
        for label, key in (("목표", "goal"), ("변경/이유", "change"),
                           ("검증", "verification"), ("다음", "next")):
            value = " ".join(report.get(key, "").split())[:1600]
            children.extend(_paragraph(f"{label}: {value}"))
        _api_request("PATCH", f"blocks/{page_id}/children", {"children": children})
    # A person may pause or complete the task while the model is working.
    # Preserve such a status rather than automatically reactivating it.
    if current_status != STATUS_IN_PROGRESS:
        return
    _api_request("PATCH", f"pages/{page_id}", {"properties": {
        "상태": {kind: {"name": status}},
        "현재 상황": {"rich_text": [{"type": "text", "text": {
            "content": report.get("situation", "")[:1800] or "(empty)"}}]},
    }})
