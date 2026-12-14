# -*- coding: utf-8 -*-
"""投递队列：外部 Bot 推送的通知投递摘要与最近记录（只读面板）。

状态文件：``state/delivery_queue.json``

契约刻意保持通用：

* ``summary``：``total / pending / sent / dropped`` 四个计数；
* ``records[]``：``id / source / status / timestamp / title / detail``。

工作台只负责存储、过滤与展示，不参与实际发送；外部 Bot（如本机通知队列
同步脚本）通过 ``POST /api/info_feed/delivery-queue`` 推送数据。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock
from src.common.workspace import Workspace

DELIVERY_FILE = Path("state") / "delivery_queue.json"
EXAMPLE_FILE = "delivery_queue.example.json"
SCHEMA_VERSION = "1.0"
STATUSES = ("sent", "pending", "dropped")
STATUS_LABELS = {"sent": "已发", "pending": "待发", "dropped": "丢弃"}
MAX_RECORDS = 300
MAX_TEXT = 300


class DeliveryError(ValueError):
    """投递队列数据不合法（消息可直接展示给用户）。"""


def _plugin_dir() -> Path:
    return Path(__file__).resolve().parent


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _stamp(moment: datetime | None = None) -> str:
    return (moment or datetime.now()).astimezone().isoformat(timespec="seconds")


def _clean(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _int(value: Any) -> int | None:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def delivery_path(workspace: Workspace) -> Path:
    return Path(workspace.root) / DELIVERY_FILE


def normalize_queue(raw: Any, *, now: datetime | None = None
                    ) -> dict[str, Any]:
    payload = raw if isinstance(raw, dict) else {}
    records: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(payload.get("records") or []):
        if not isinstance(item, dict):
            continue
        status = _clean(item.get("status"), 12).lower()
        if status in ("queued", "sending", "wait", "waiting"):
            status = "pending"
        if status not in STATUSES:
            continue
        record_id = _clean(item.get("id"), 80) or f"rec-{index + 1}"
        if record_id in seen:
            continue
        seen.add(record_id)
        records.append({
            "id": record_id,
            "source": _clean(item.get("source"), 80),
            "status": status,
            "timestamp": _clean(item.get("timestamp"), 40),
            "title": _clean(item.get("title"), 160) or "投递记录",
            "detail": _clean(item.get("detail"), MAX_TEXT),
        })
        if len(records) >= MAX_RECORDS:
            break
    records.sort(key=lambda row: (row["timestamp"], row["id"]), reverse=True)
    computed = {
        "total": len(records),
        "pending": sum(1 for row in records if row["status"] == "pending"),
        "sent": sum(1 for row in records if row["status"] == "sent"),
        "dropped": sum(1 for row in records if row["status"] == "dropped"),
    }
    summary_raw = payload.get("summary") if isinstance(
        payload.get("summary"), dict) else {}
    summary = {}
    provided = False
    for key in ("total", "pending", "sent", "dropped"):
        value = _int(summary_raw.get(key))
        if value is not None:
            summary[key] = value
            provided = True
        else:
            summary[key] = computed[key]
    if not provided:
        summary = computed
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _clean(payload.get("updated_at"), 40) or _stamp(now),
        "summary": summary,
        "records": records,
    }


def _example_queue() -> dict[str, Any]:
    payload = _read_json(_plugin_dir() / EXAMPLE_FILE, None)
    if payload is None:
        raise DeliveryError(f"插件缺少示例文件：{EXAMPLE_FILE}")
    return normalize_queue(payload)


def load_queue(workspace: Workspace) -> dict[str, Any]:
    path = delivery_path(workspace)
    payload = _read_json(path, None)
    if not isinstance(payload, dict):
        payload = _example_queue()
        _write_queue(workspace, payload)
        return payload
    return normalize_queue(payload)


def _write_queue(workspace: Workspace, payload: dict[str, Any]) -> None:
    path = delivery_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="info-feed-delivery",
                  timeout=10.0):
        atomic_write_json(path, payload)


def save_queue(workspace: Workspace, raw: Any, *,
               now: datetime | None = None) -> dict[str, Any]:
    payload = normalize_queue(raw, now=now)
    raw_dict = raw if isinstance(raw, dict) else {}
    if not payload["records"] and not isinstance(
            raw_dict.get("summary"), dict):
        raise DeliveryError("请至少提供 summary 或 records。")
    _write_queue(workspace, payload)
    return payload


def view_queue(workspace: Workspace, *, status: str = "", query: str = ""
               ) -> dict[str, Any]:
    payload = load_queue(workspace)
    wanted = _clean(status, 12).lower()
    if wanted not in STATUSES:
        wanted = ""
    keyword = _clean(query, 120).casefold()
    records = []
    for row in payload["records"]:
        if wanted and row["status"] != wanted:
            continue
        if keyword:
            haystack = " ".join((row["title"], row["source"],
                                 row["detail"])).casefold()
            if keyword not in haystack:
                continue
        records.append(row)
    return {
        "ok": True,
        "summary": payload["summary"],
        "status_labels": STATUS_LABELS,
        "records": records,
        "filter": wanted,
        "query": _clean(query, 120),
        "updated_at": payload["updated_at"],
    }
