# -*- coding: utf-8 -*-
"""分级通知队列：优先级、去重键防抖、digest 折叠与待确认状态。"""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..common.atomic import atomic_write_json
from ..common.locking import FileLock
from ..contracts.models import NotifyItem

PRIORITY_CANONICAL = ("urgent", "normal", "digest")
PRIORITY_ALIASES = {
    "urgent": "urgent", "crit": "urgent", "critical": "urgent", "high": "urgent",
    "normal": "normal", "default": "normal",
    "digest": "digest", "low": "digest", "info": "digest",
}
ACTIVE_STATUSES = ("pending", "queued", "sending")
PRIORITY_RANK = {"urgent": 0, "normal": 1, "digest": 2}


class NotifierError(RuntimeError):
    pass


def normalize_priority(value: Any) -> str:
    key = str(value or "normal").strip().lower()
    return PRIORITY_ALIASES.get(key, "normal")


def queue_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / "notify_queue.json"


def state_dir(data_dir: str | Path) -> Path:
    return Path(data_dir) / "state"


def confirm_path(data_dir: str | Path) -> Path:
    return state_dir(data_dir) / "notify_pending_confirm.json"


def _lock(data_dir: str | Path) -> FileLock:
    return FileLock(str(state_dir(data_dir) / ".notifier.lock"),
                    tag="notifier", timeout=10.0)


def _now(now: datetime | None) -> datetime:
    return now or datetime.now()


def _stamp(now: datetime) -> str:
    return now.strftime("%Y-%m-%d %H:%M:%S")


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def load_queue(data_dir: str | Path) -> dict[str, Any]:
    raw = _read_json(queue_path(data_dir), {})
    if not isinstance(raw, dict):
        raw = {}
    items = raw.get("items")
    if not isinstance(items, list):
        items = []
    raw["version"] = raw.get("version") if isinstance(raw.get("version"), int) else 1
    raw["items"] = [dict(item) for item in items if isinstance(item, dict)]
    return raw


def save_queue(data_dir: str | Path, payload: dict[str, Any]) -> None:
    atomic_write_json(queue_path(data_dir), payload)


def _load_confirms(data_dir: str | Path) -> dict[str, Any]:
    raw = _read_json(confirm_path(data_dir), {})
    if not isinstance(raw, dict):
        raw = {}
    pending = raw.get("pending")
    raw["schema_version"] = raw.get("schema_version", "1.0") or "1.0"
    raw["pending"] = [dict(item) for item in pending or []
                      if isinstance(item, dict)]
    return raw


def _save_confirms(data_dir: str | Path, payload: dict[str, Any]) -> None:
    atomic_write_json(confirm_path(data_dir), payload)


def _parse_iso(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _expired(expires: datetime | None, now: datetime) -> bool:
    if expires is None:
        return False
    if (expires.tzinfo is None) != (now.tzinfo is None):
        expires = expires.replace(tzinfo=None)
        now = now.replace(tzinfo=None)
    return expires <= now


def _sweep_locked(data_dir: Path, payload: dict[str, Any],
                  confirms: dict[str, Any], now: datetime) -> int:
    """过期未确认的条目自动丢弃；返回处理条数（就地修改）。"""
    active: list[dict[str, Any]] = []
    expired = 0
    items = payload["items"]
    stamp = _stamp(now)
    for record in confirms.get("pending") or []:
        expires = _parse_iso(record.get("expires_at"))
        if _expired(expires, now):
            item = next((entry for entry in items
                         if entry.get("id") == record.get("item_id")), None)
            if item is not None and item.get("status") == "pending":
                item["status"] = "dropped"
                item["last_cause"] = "confirm_expired"
                item["last_error"] = ""
                item["updated"] = stamp
                expired += 1
            continue
        active.append(record)
    confirms["pending"] = active
    return expired


def sweep_expired(data_dir: str | Path, *, now: datetime | None = None) -> int:
    data_dir = Path(data_dir)
    with _lock(data_dir):
        payload = load_queue(data_dir)
        confirms = _load_confirms(data_dir)
        expired = _sweep_locked(data_dir, payload, confirms, _now(now))
        if expired:
            save_queue(data_dir, payload)
            _save_confirms(data_dir, confirms)
        return expired


def _find_by_key(items: list[dict[str, Any]], key: str) -> dict[str, Any] | None:
    if not key:
        return None
    for item in items:
        if item.get("key") != key or item.get("archived"):
            continue
        if item.get("status") in ("pending", "queued", "sending", "sent"):
            return item
    return None


def enqueue(data_dir: str | Path, *, content: str, priority: str = "normal",
            target: str = "", tag: str = "", key: str = "",
            origin: str = "cli", confirm: bool = False, ttl_sec: int = 300,
            title: str = "", force: bool = False,
            now: datetime | None = None) -> dict[str, Any]:
    text = str(content or "").strip()
    if not text:
        raise NotifierError("通知内容不能为空。")
    data_dir = Path(data_dir)
    priority = normalize_priority(priority)
    now = _now(now)
    stamp = _stamp(now)
    with _lock(data_dir):
        payload = load_queue(data_dir)
        confirms = _load_confirms(data_dir)
        _sweep_locked(data_dir, payload, confirms, now)
        items = payload["items"]

        if key and not force:
            existing = _find_by_key(items, key)
            if existing is not None:
                save_queue(data_dir, payload)
                _save_confirms(data_dir, confirms)
                return {"ok": True, "deduped": True, "folded": False,
                        "item": dict(existing), "confirm_id": ""}

        if priority == "digest" and not force:
            for item in items:
                if item.get("archived") or item.get("status") not in (
                        "pending", "queued"):
                    continue
                if normalize_priority(item.get("priority")) != "digest":
                    continue
                if item.get("target") == target and item.get("tag") == tag:
                    item["content"] = (str(item.get("content") or "")
                                       + "\n\n---\n\n" + text)
                    item["updated"] = stamp
                    item["reused"] = True
                    save_queue(data_dir, payload)
                    _save_confirms(data_dir, confirms)
                    return {"ok": True, "deduped": False, "folded": True,
                            "item": dict(item), "confirm_id": ""}

        item_id = now.strftime("%Y%m%d%H%M%S") + "-" + secrets.token_hex(6)
        sender_opts = {"title": title} if title else {}
        item = NotifyItem(
            id=item_id, target=target, content=text, priority=priority,
            timestamp=stamp, status="pending" if confirm else "queued",
            origin=origin, tag=tag, key=key, sender_opts=sender_opts)
        item.validate()
        record = item.to_dict()
        items.append(record)

        confirm_id = ""
        if confirm:
            confirm_id = "confirm-" + secrets.token_hex(6)
            confirms["pending"].append({
                "confirm_id": confirm_id,
                "item_id": item_id,
                "tag": tag,
                "summary": text[:120],
                "created_at": now.astimezone().isoformat(timespec="seconds"),
                "expires_at": (now + timedelta(seconds=max(1, int(ttl_sec)))
                               ).astimezone().isoformat(timespec="seconds"),
            })
            confirms["updated_at"] = now.astimezone().isoformat(timespec="seconds")
        save_queue(data_dir, payload)
        _save_confirms(data_dir, confirms)
    return {"ok": True, "deduped": False, "folded": False, "item": record,
            "confirm_id": confirm_id}


def resolve_confirm(data_dir: str | Path, confirm_id: str, *, approve: bool,
                    now: datetime | None = None) -> dict[str, Any]:
    data_dir = Path(data_dir)
    now = _now(now)
    stamp = _stamp(now)
    with _lock(data_dir):
        payload = load_queue(data_dir)
        confirms = _load_confirms(data_dir)
        _sweep_locked(data_dir, payload, confirms, now)
        record = next((entry for entry in confirms["pending"]
                       if entry.get("confirm_id") == confirm_id), None)
        if record is None:
            raise NotifierError(f"待确认记录不存在或已过期：{confirm_id}")
        item = next((entry for entry in payload["items"]
                     if entry.get("id") == record.get("item_id")), None)
        if item is None:
            raise NotifierError(f"队列条目不存在：{record.get('item_id')}")
        if approve:
            if item.get("status") == "pending":
                item["status"] = "queued"
            item["last_error"] = ""
            item["last_cause"] = ""
        else:
            item["status"] = "dropped"
            item["last_cause"] = "user_cancelled"
        item["updated"] = stamp
        confirms["pending"] = [entry for entry in confirms["pending"]
                               if entry.get("confirm_id") != confirm_id]
        save_queue(data_dir, payload)
        _save_confirms(data_dir, confirms)
    return {"ok": True, "approved": bool(approve), "item": dict(item)}


def fold_digest(data_dir: str | Path, *, now: datetime | None = None) -> dict[str, Any]:
    """把同 (target, tag) 的 digest 待发条目折叠为一条。"""
    data_dir = Path(data_dir)
    now = _now(now)
    stamp = _stamp(now)
    folded = 0
    with _lock(data_dir):
        payload = load_queue(data_dir)
        groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for item in payload["items"]:
            if item.get("archived") or item.get("priority") != "digest":
                continue
            if item.get("status") not in ("pending", "queued"):
                continue
            groups.setdefault((str(item.get("target") or ""),
                               str(item.get("tag") or "")), []).append(item)
        remove_ids: set[str] = set()
        for items in groups.values():
            if len(items) < 2:
                continue
            keeper = items[0]
            extra = [str(item.get("content") or "") for item in items[1:]]
            keeper["content"] = "\n\n---\n\n".join(
                [str(keeper.get("content") or "")] + extra)
            keeper["updated"] = stamp
            keeper["reused"] = True
            remove_ids.update(str(item.get("id")) for item in items[1:])
            folded += len(items) - 1
        if remove_ids:
            payload["items"] = [item for item in payload["items"]
                                if item.get("id") not in remove_ids]
            confirms = _load_confirms(data_dir)
            confirms["pending"] = [entry for entry in confirms.get("pending") or []
                                   if entry.get("item_id") not in remove_ids]
            save_queue(data_dir, payload)
            _save_confirms(data_dir, confirms)
    return {"ok": True, "folded": folded}


def apply_send_result(data_dir: str | Path, item_id: str, *, ok: bool,
                      error: str = "", cause: str = "",
                      count_attempt: bool = True, max_attempts: int = 3,
                      now: datetime | None = None) -> dict[str, Any]:
    data_dir = Path(data_dir)
    now = _now(now)
    stamp = _stamp(now)
    with _lock(data_dir):
        payload = load_queue(data_dir)
        item = next((entry for entry in payload["items"]
                     if entry.get("id") == item_id), None)
        if item is None:
            raise NotifierError(f"队列条目不存在：{item_id}")
        if count_attempt:
            item["attempts"] = int(item.get("attempts") or 0) + 1
        if ok:
            item["status"] = "sent"
            item["sent_at"] = stamp
            item["last_error"] = ""
            item["last_cause"] = ""
        else:
            item["last_error"] = str(error or "")[:300]
            item["last_cause"] = str(cause or "send_failed")
            if count_attempt and int(item.get("attempts") or 0) >= max(1, max_attempts):
                item["status"] = "failed"
        item["updated"] = stamp
        save_queue(data_dir, payload)
    return dict(item)


def list_queue(data_dir: str | Path, *, status: str = "",
               priority: str = "") -> list[dict[str, Any]]:
    items = load_queue(data_dir)["items"]
    if status:
        items = [item for item in items if item.get("status") == status]
    if priority:
        wanted = normalize_priority(priority)
        items = [item for item in items
                 if normalize_priority(item.get("priority")) == wanted]
    return sorted(items, key=lambda item: (PRIORITY_RANK.get(
        normalize_priority(item.get("priority")), 1),
        str(item.get("timestamp") or ""), str(item.get("id") or "")))


def pending_confirms(data_dir: str | Path) -> list[dict[str, Any]]:
    return _load_confirms(data_dir)["pending"]
