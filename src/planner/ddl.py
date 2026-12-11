# -*- coding: utf-8 -*-
"""DDL 生命周期管理：增删改查、完成标记与剩余天数分级（兼容数组结构）。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from ..common.atomic import atomic_write_json
from ..common.locking import FileLock
from ..contracts.models import ContractError, DdlItem, load_ddls
from ..watchers.dates import parse_due as parse_due_text


class PlannerError(RuntimeError):
    pass


def parse_due(value: str) -> datetime:
    parsed = parse_due_text(value)
    if parsed is None:
        raise PlannerError(f"无法解析截止时间：{value!r}（示例：2026-09-28 23:59）")
    return parsed


def load_items(path: str | Path) -> list[DdlItem]:
    target = Path(path)
    if not target.is_file():
        return []
    return load_ddls(target)


def save_items(path: str | Path, items: Iterable[DdlItem]) -> None:
    atomic_write_json(path, [item.to_dict() for item in items])


def _lock(path: str | Path) -> FileLock:
    return FileLock(str(path) + ".lock", tag="planner", timeout=10.0)


def _require_id(ddl_id: Any) -> int:
    try:
        value = int(ddl_id)
    except (TypeError, ValueError):
        raise PlannerError(f"非法 DDL id：{ddl_id!r}") from None
    if value <= 0:
        raise PlannerError(f"非法 DDL id：{ddl_id!r}")
    return value


def add_ddl(path: str | Path, *, course: str, title: str, due: str,
            kind: str = "", place: str = "", link: str = "", note: str = "",
            source_label: str = "", time_precision: str = "",
            now: datetime | None = None) -> dict[str, Any]:
    if not str(title or "").strip():
        raise PlannerError("DDL 标题不能为空。")
    parse_due(due)
    with _lock(path):
        items = load_items(path)
        next_id = max([item.id for item in items] + [0]) + 1
        item = DdlItem(
            id=next_id,
            course=str(course or "").strip(),
            title=str(title).strip(),
            due=str(due).strip(),
            status="pending",
            kind=str(kind or "").strip(),
            place=str(place or "").strip(),
            link=str(link or "").strip(),
            note=str(note or "").strip(),
            source_label=str(source_label or "").strip(),
            time_precision=str(time_precision or "").strip()
            or ("exact" if ":" in str(due) else "date_only"),
        )
        item.validate()
        items.append(item)
        save_items(path, items)
    return item.to_dict()


def update_ddl(path: str | Path, ddl_id: Any,
               **fields: Any) -> dict[str, Any]:
    allowed = {"course", "title", "due", "status", "kind", "place", "link",
               "note", "source_label", "time_precision", "completed_at",
               "completed_by"}
    unknown = set(fields) - allowed
    if unknown:
        raise PlannerError(f"不支持更新的字段：{sorted(unknown)}")
    target_id = _require_id(ddl_id)
    if "due" in fields and fields["due"] is not None:
        parse_due(fields["due"])
    if "title" in fields and not str(fields["title"] or "").strip():
        raise PlannerError("DDL 标题不能为空。")
    with _lock(path):
        items = load_items(path)
        item = next((entry for entry in items if entry.id == target_id), None)
        if item is None:
            raise PlannerError(f"未找到 DDL：#{target_id}")
        for key, value in fields.items():
            if value is None:
                continue
            setattr(item, key, str(value).strip() if isinstance(value, str)
                    else value)
        if item.status == "completed" and not item.completed_at:
            item.completed_at = datetime.now().strftime("%Y-%m-%d %H:%M")
        item.validate()
        save_items(path, items)
    return item.to_dict()


def complete_ddl(path: str | Path, ddl_id: Any, *, by: str = "manual",
                 now: datetime | None = None) -> dict[str, Any]:
    stamp = (now or datetime.now()).strftime("%Y-%m-%d %H:%M")
    return update_ddl(path, ddl_id, status="completed",
                      completed_at=stamp, completed_by=by)


def delete_ddl(path: str | Path, ddl_id: Any) -> dict[str, Any]:
    target_id = _require_id(ddl_id)
    with _lock(path):
        items = load_items(path)
        remaining = [item for item in items if item.id != target_id]
        if len(remaining) == len(items):
            raise PlannerError(f"未找到 DDL：#{target_id}")
        save_items(path, remaining)
    removed = next(item for item in items if item.id == target_id)
    return removed.to_dict()


def bucketize(path: str | Path, now: datetime | None = None,
              ) -> dict[str, list[dict[str, Any]]]:
    """未完成 DDL 分为互斥的四档：逾期 / 24h 内 / 7 天内 / 更晚。"""
    now = now or datetime.now()
    buckets: dict[str, list[dict[str, Any]]] = {
        "overdue": [], "within_24h": [], "within_7d": [], "later": []}
    for item in load_items(path):
        if item.status != "pending":
            continue
        due_dt = parse_due_text(item.due)
        if due_dt is None:
            continue
        if due_dt < now:
            buckets["overdue"].append(item.to_dict())
        elif due_dt <= now + timedelta(hours=24):
            buckets["within_24h"].append(item.to_dict())
        elif due_dt <= now + timedelta(days=7):
            buckets["within_7d"].append(item.to_dict())
        else:
            buckets["later"].append(item.to_dict())
    for key in buckets:
        buckets[key].sort(key=lambda entry: (str(entry.get("due") or ""),
                                             int(entry.get("id") or 0)))
    return buckets


def list_ddls(path: str | Path, *, bucket: str = "all",
              now: datetime | None = None) -> list[dict[str, Any]]:
    bucket = str(bucket or "all").strip().lower()
    if bucket not in ("all", "pending", "overdue", "24h", "7d"):
        raise PlannerError(
            f"不支持的筛选：{bucket!r}（可选 all/pending/overdue/24h/7d）")
    if bucket == "all":
        items = load_items(path)
    elif bucket == "pending":
        items = [item for item in load_items(path) if item.status == "pending"]
    else:
        key = {"overdue": "overdue", "24h": "within_24h",
               "7d": "within_7d"}[bucket]
        return bucketize(path, now)[key]
    items.sort(key=lambda item: (parse_due_text(item.due) or datetime.max,
                                 item.id))
    return [item.to_dict() for item in items]
