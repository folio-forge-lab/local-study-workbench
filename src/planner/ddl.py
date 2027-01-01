# -*- coding: utf-8 -*-
"""DDL 生命周期管理：增删改查、完成标记与剩余天数分级（兼容数组结构）。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from ..common.atomic import atomic_write_json
from ..common import course_archive
from ..common.locking import FileLock
from ..contracts.models import ContractError, DdlItem, load_ddls, span_moment
from ..watchers.dates import parse_due as parse_due_text


class PlannerError(RuntimeError):
    pass


REPEAT_CHOICES = ("", "daily", "weekly", "monthly")


def parse_due(value: str) -> datetime:
    parsed = parse_due_text(value)
    if parsed is None:
        raise PlannerError(f"无法解析截止时间：{value!r}（示例：2026-09-28 23:59）")
    return parsed


def parse_start(value: str) -> datetime | None:
    """解析可选起始时间；空串返回 None，仅日期按当日 00:00 处理。"""
    raw = str(value or "").strip()
    if not raw:
        return None
    parsed = span_moment(raw, is_end=False)
    if parsed is None:
        raise PlannerError(f"无法解析开始时间：{value!r}（示例：2026-09-28 18:00）")
    return parsed


def validate_span(start_at: str, due: str) -> None:
    """校验可选的起止区间：同时存在时要求 start_at <= due。"""
    start = parse_start(start_at)
    if start is None:
        return
    end = parse_due(due)
    if start > end:
        raise PlannerError(
            f"开始时间（{str(start_at).strip()}）不能晚于结束时间（{str(due).strip()}）。")


def reminder_moment(item: Any) -> datetime | None:
    """提醒/排序/分桶锚点：kind=event 且有合法 start_at 时优先用开始时间，否则用 due。"""
    def field(name: str) -> Any:
        if isinstance(item, dict):
            return item.get(name)
        return getattr(item, name, "")

    due = parse_due_text(str(field("due") or "").strip())
    if due is None:
        return None
    if str(field("kind") or "").strip().lower() == "event":
        raw = str(field("start_at") or "").strip()
        if raw:
            start = parse_start(raw)
            if start is not None and start <= due:
                return start
    return due


def _add_months(moment: datetime, months: int = 1) -> datetime:
    month = moment.month - 1 + months
    year = moment.year + month // 12
    month = month % 12 + 1
    day = min(moment.day, [31, 29 if year % 4 == 0 and (
        year % 100 != 0 or year % 400 == 0) else 28, 31, 30, 31, 30, 31, 31,
        30, 31, 30, 31][month - 1])
    return moment.replace(year=year, month=month, day=day)


def next_repeat_due(due_text: str, repeat: str,
                    now: datetime | None = None) -> str:
    """按周期计算下一个未来截止时间，保留原有精度（日期或分钟）。"""
    repeat = str(repeat or "").strip().lower()
    if repeat not in ("daily", "weekly", "monthly"):
        raise PlannerError(f"不支持的重复周期：{repeat!r}")
    now = now or datetime.now()
    if repeat == "monthly":
        base = parse_due(due_text)
        months = 1
        nxt = _add_months(base, months)
        while nxt <= now:
            months += 1
            nxt = _add_months(base, months)
    else:
        step = timedelta(days=1 if repeat == "daily" else 7)
        base = parse_due(due_text)
        nxt = base + step
        if nxt <= now:
            periods = int((now - nxt).total_seconds()
                          // step.total_seconds()) + 1
            nxt += step * periods
    fmt = "%Y-%m-%d %H:%M" if ":" in str(due_text) else "%Y-%m-%d"
    return nxt.strftime(fmt)


def _normalize_repeat(value: Any) -> str:
    repeat = str(value or "").strip().lower()
    if repeat not in REPEAT_CHOICES:
        raise PlannerError(
            f"重复周期只支持 daily / weekly / monthly（或留空）：{value!r}")
    return repeat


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
            kind: str = "", place: str = "", location: str = "", link: str = "",
            note: str = "", source_label: str = "", time_precision: str = "",
            repeat: str = "", semester: str = "", priority: str = "",
            start_at: str = "", due_confirmed: bool | None = None,
            raw_time_phrase: str = "", source_ref: dict[str, Any] | None = None,
            now: datetime | None = None) -> dict[str, Any]:
    if not str(title or "").strip():
        raise PlannerError("DDL 标题不能为空。")
    parse_due(due)
    start_at = str(start_at or "").strip()
    validate_span(start_at, due)
    repeat = _normalize_repeat(repeat)
    with _lock(path):
        items = load_items(path)
        next_id = max([item.id for item in items] + [0]) + 1
        item = DdlItem(
            id=next_id,
            course=str(course or "").strip(),
            title=str(title).strip(),
            due=str(due).strip(),
            start_at=start_at,
            status="pending",
            kind=str(kind or "").strip(),
            place=str(place or "").strip(),
            location=str(location or "").strip(),
            link=str(link or "").strip(),
            note=str(note or "").strip(),
            source_label=str(source_label or "").strip(),
            time_precision=str(time_precision or "").strip()
            or ("exact" if ":" in str(due) else "date_only"),
            repeat=repeat,
            priority=str(priority or "").strip().lower(),
            semester=str(semester or "").strip(),
            due_confirmed=due_confirmed,
            raw_time_phrase=str(raw_time_phrase or "").strip(),
            source_ref=dict(source_ref) if isinstance(source_ref, dict) else None,
        )
        item.validate()
        items.append(item)
        save_items(path, items)
    return item.to_dict()


def update_ddl(path: str | Path, ddl_id: Any,
               **fields: Any) -> dict[str, Any]:
    allowed = {"course", "title", "due", "start_at", "status", "kind", "place",
               "location", "link", "note", "source_label", "time_precision",
               "completed_at", "completed_by", "repeat", "semester",
               "priority", "due_confirmed", "confirmed_at",
               "raw_time_phrase", "source_ref",
               "review_active", "evergreen", "archived_at", "archived_by",
               "archive_mode"}
    unknown = set(fields) - allowed
    if unknown:
        raise PlannerError(f"不支持更新的字段：{sorted(unknown)}")
    target_id = _require_id(ddl_id)
    if "due" in fields and fields["due"] is not None:
        parse_due(fields["due"])
    if "start_at" in fields and fields["start_at"] is not None:
        parse_start(fields["start_at"])
    if "title" in fields and not str(fields["title"] or "").strip():
        raise PlannerError("DDL 标题不能为空。")
    if "repeat" in fields and fields["repeat"] is not None:
        fields["repeat"] = _normalize_repeat(fields["repeat"])
    if "status" in fields and fields["status"] is not None:
        fields["status"] = str(fields["status"]).strip().lower()
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    with _lock(path):
        items = load_items(path)
        item = next((entry for entry in items if entry.id == target_id), None)
        if item is None:
            raise PlannerError(f"未找到 DDL：#{target_id}")
        for key, value in fields.items():
            if value is None:
                continue
            if key == "source_ref":
                setattr(item, key, dict(value) if isinstance(value, dict) else None)
            elif key in ("due_confirmed", "review_active", "evergreen"):
                if isinstance(value, str):
                    setattr(item, key, value.strip().lower() in (
                        "1", "true", "yes", "on", "是"))
                else:
                    setattr(item, key, bool(value))
            else:
                setattr(item, key, str(value).strip() if isinstance(value, str)
                        else value)
        validate_span(item.start_at, item.due)
        if fields.get("due_confirmed") is True and not item.confirmed_at:
            item.confirmed_at = datetime.now().strftime("%Y-%m-%d %H:%M")
        if str(item.status or "") == "pending":
            item.completed_at = ""
            item.completed_by = ""
            if fields.get("review_active") is True or "status" in fields:
                item.archived_at = ""
                item.archived_by = ""
                item.archive_mode = ""
        if item.status == "completed" and not item.completed_at:
            item.completed_at = datetime.now().strftime("%Y-%m-%d %H:%M")
        if item.status == "completed" and not item.completed_by and \
                "completed_by" not in fields:
            item.completed_by = "manual"
        if item.status == "archived":
            if not item.archived_at:
                item.archived_at = stamp
            if not item.archived_by:
                item.archived_by = "manual"
            if not item.archive_mode:
                item.archive_mode = "manual"
            if "review_active" not in fields:
                item.review_active = False
        item.validate()
        save_items(path, items)
    return item.to_dict()


def complete_ddl(path: str | Path, ddl_id: Any, *, by: str = "manual",
                 now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    stamp = now.strftime("%Y-%m-%d %H:%M")
    target_id = _require_id(ddl_id)
    spawned: dict[str, Any] | None = None
    with _lock(path):
        items = load_items(path)
        item = next((entry for entry in items if entry.id == target_id), None)
        if item is None:
            raise PlannerError(f"未找到 DDL：#{target_id}")
        if item.status == "completed":
            result = item.to_dict()
            result["next"] = None
            return result
        item.status = "completed"
        item.completed_at = stamp
        item.completed_by = by
        item.validate()
        repeat = str(item.repeat or "")
        if repeat in ("daily", "weekly", "monthly"):
            # 周期性琐事：完成本期后自动排下一期（同标题 / 空间 / 备注）。
            next_id = max([entry.id for entry in items] + [0]) + 1
            next_due = next_repeat_due(item.due, repeat, now)
            next_start = ""
            if item.start_at:
                try:
                    offset = parse_due(next_due) - parse_due(item.due)
                    shifted = parse_start(item.start_at) + offset
                    fmt = ("%Y-%m-%d %H:%M" if ":" in item.start_at
                           else "%Y-%m-%d")
                    next_start = shifted.strftime(fmt)
                except (PlannerError, TypeError, ValueError):
                    next_start = ""
            upcoming = DdlItem(
                id=next_id,
                course=item.course,
                title=item.title,
                due=next_due,
                start_at=next_start,
                status="pending",
                kind=item.kind,
                place=item.place,
                location=item.location,
                link=item.link,
                note=item.note,
                source_label=item.source_label or "repeat",
                time_precision=item.time_precision,
                repeat=repeat,
                semester=item.semester,
            )
            upcoming.validate()
            items.append(upcoming)
            spawned = upcoming.to_dict()
        save_items(path, items)
    done = item.to_dict()
    done["next"] = spawned
    return done


def reopen_ddl(path: str | Path, ddl_id: Any, *,
               remove_next_id: Any = None) -> dict[str, Any]:
    """把已完成 / 归档的待办恢复为 pending，并清除完成时间与完成人标记。"""
    target_id = _require_id(ddl_id)
    next_id = None
    if remove_next_id not in (None, ""):
        try:
            next_id = int(remove_next_id)
        except (TypeError, ValueError):
            next_id = None
    removed_next: dict[str, Any] | None = None
    with _lock(path):
        items = load_items(path)
        item = next((entry for entry in items if entry.id == target_id), None)
        if item is None:
            raise PlannerError(f"未找到 DDL：#{target_id}")
        item.status = "pending"
        item.completed_at = ""
        item.completed_by = ""
        item.validate()
        if next_id is not None and next_id != target_id:
            candidate = next((entry for entry in items
                              if entry.id == next_id), None)
            if candidate is not None and candidate.status == "pending" and \
                    candidate.repeat and candidate.repeat == item.repeat and \
                    candidate.title == item.title:
                items = [entry for entry in items if entry.id != next_id]
                removed_next = candidate.to_dict()
        save_items(path, items)
    result = item.to_dict()
    result["removed_next_id"] = (removed_next or {}).get("id")
    return result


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


def _require_pending_confirm(item: DdlItem | None, target_id: int) -> DdlItem:
    if item is None:
        raise PlannerError(f"未找到 DDL：#{target_id}")
    if item.status != "pending_confirm":
        raise PlannerError(
            f"DDL #{target_id} 当前状态为 {item.status or '(空)'}，"
            "不是 pending_confirm（待确认），无法执行该操作。")
    return item


def confirm_pending_ddl(path: str | Path, ddl_id: Any, *, due: str = "",
                        start_at: str = "", time_precision: str = "",
                        now: datetime | None = None) -> dict[str, Any]:
    """收件箱一键确认：pending_confirm → pending，可同时改 due/start_at。

    给了 due 时同步更新 time_precision（未显式指定则按是否含时刻推导）；
    确认即视为用户已核验时间，写入 due_confirmed=True。
    """
    target_id = _require_id(ddl_id)
    due_text = str(due or "").strip()
    start_text = str(start_at or "").strip()
    precision = str(time_precision or "").strip()
    if due_text:
        parse_due(due_text)
        precision = precision or ("exact" if ":" in due_text else "date_only")
    if start_text:
        parse_start(start_text)
    stamp = (now or datetime.now()).strftime("%Y-%m-%d %H:%M")
    with _lock(path):
        items = load_items(path)
        item = _require_pending_confirm(
            next((entry for entry in items if entry.id == target_id), None),
            target_id)
        if due_text:
            item.due = due_text
        if start_text:
            item.start_at = start_text
        if precision:
            item.time_precision = precision
        if not str(item.due or "").strip():
            raise PlannerError(
                f"DDL #{target_id} 缺少截止时间，确认时请提供 due。")
        validate_span(item.start_at, item.due)
        item.status = "pending"
        item.due_confirmed = True
        item.confirmed_at = stamp
        item.completed_at = ""
        item.completed_by = ""
        item.validate()
        save_items(path, items)
    return item.to_dict()


def ignore_pending_ddl(path: str | Path, ddl_id: Any) -> dict[str, Any]:
    """收件箱一键忽略：pending_confirm → ignored（与 dropped 同属终态）。"""
    target_id = _require_id(ddl_id)
    with _lock(path):
        items = load_items(path)
        item = _require_pending_confirm(
            next((entry for entry in items if entry.id == target_id), None),
            target_id)
        item.status = "ignored"
        item.validate()
        save_items(path, items)
    return item.to_dict()


def _is_notice_kind(item: Any) -> bool:
    kind = item.get("kind") if isinstance(item, dict) else getattr(item, "kind", "")
    return str(kind or "").strip().lower() == "notice"


def bucketize(path: str | Path, now: datetime | None = None,
              ) -> dict[str, list[dict[str, Any]]]:
    """未完成 DDL 分为互斥的四档：逾期 / 24h 内 / 7 天内 / 更晚。

    kind=notice（纯通知）不进入紧急 DDL 分桶；kind=event 且有 start_at 时以开始时间
    作为提醒锚点（due 仍是结束时间）。pending_confirm（待核验）与 ignored 等
    非 pending 状态一律不参与提醒分桶。
    """
    now = now or datetime.now()
    buckets: dict[str, list[dict[str, Any]]] = {
        "overdue": [], "within_24h": [], "within_7d": [], "later": []}
    states, ws = course_archive.states_for_ddls_path(path, now)
    for item in load_items(path):
        if item.status != "pending" or _is_notice_kind(item):
            continue
        data = item.to_dict()
        if course_archive.reminder_hidden(data, now, states, ws):
            # 归档/重新激活复习科目的 DDL 与考完超过 2 小时的考试退出主动提醒分桶。
            continue
        anchor = reminder_moment(item)
        if anchor is None:
            continue
        if anchor < now:
            buckets["overdue"].append(data)
        elif anchor <= now + timedelta(hours=24):
            buckets["within_24h"].append(data)
        elif anchor <= now + timedelta(days=7):
            buckets["within_7d"].append(data)
        else:
            buckets["later"].append(data)
    def _bucket_key(entry: dict[str, Any]):
        anchor = reminder_moment(entry) or datetime.max
        return (anchor, str(entry.get("due") or ""),
                int(entry.get("id") or 0))
    for key in buckets:
        buckets[key].sort(key=_bucket_key)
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
        moment = now or datetime.now()
        states, ws = course_archive.states_for_ddls_path(path, moment)
        items = []
        for item in load_items(path):
            if item.status != "pending":
                continue
            data = item.to_dict()
            if course_archive.reminder_hidden(data, moment, states, ws):
                continue
            items.append(item)
    else:
        key = {"overdue": "overdue", "24h": "within_24h",
               "7d": "within_7d"}[bucket]
        return bucketize(path, now)[key]
    items.sort(key=lambda item: (reminder_moment(item) or datetime.max,
                                 item.id))
    return [item.to_dict() for item in items]
