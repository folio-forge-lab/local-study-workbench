# -*- coding: utf-8 -*-
"""事务面板、监控事件已读状态、收件箱分拣、日历导出与附件投递。"""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import urllib.error
import urllib.parse

from ...common import course_archive
from ...common import exams as exam_catalog
from ...common.net import is_local_host
from .. import affairs_tools
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ...common.atomic import atomic_write_json
from ...common.locking import FileLock
from ...common.workspace import Workspace
from ...contracts.models import ContractError, load_watch_events
from ...notifier import channels as notifier_channels
from ...notifier.queue import list_queue, load_queue, pending_confirms
from ...planner import (
    PlannerError,
    add_ddl,
    bucketize,
    build_brief,
    list_ddls,
    parse_due,
)
from ...watchers import run_watch
from .common import (
    WebError,
    _ddl_in_semester,
    _filter_ddl_buckets,
    _read_json,
    _search_plugin_enabled,
    resolve_facade_attr,
    resolve_stamp,
    semester_context,
)
from .spaces import spaces_view
from .chat import _gateway_token, _post_json


# ------------------------------------------------------ 监控事件已读状态 ----
EVENTS_READ_FILE = Path("state") / "watch_events_read.json"
EVENT_NEW_TTL_SEC = 48 * 3600
MAX_EVENTS_READ = 2000


def events_read_path(root: str | Path) -> Path:
    return Path(root) / EVENTS_READ_FILE


def load_events_read(root: str | Path) -> dict[str, str]:
    payload = _read_json(events_read_path(root), {})
    items = payload.get("read") if isinstance(payload, dict) else {}
    return {str(key): str(value) for key, value in (items or {}).items()} \
        if isinstance(items, dict) else {}


def _parse_event_stamp(value: Any) -> datetime | None:
    text = str(value or "").strip().replace("Z", "+00:00")
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def event_is_new(row: dict[str, Any], read: dict[str, str],
                 now: datetime) -> bool:
    """``new`` 高亮：状态为 new、未被标记已读，且 48 小时内。"""
    if str(row.get("status") or "") != "new":
        return False
    event_id = str(row.get("event_id") or "")
    if event_id and event_id in read:
        return False
    detected = _parse_event_stamp(row.get("detected_at")) \
        or _parse_event_stamp(row.get("published_at"))
    if detected is None:
        return False
    moment = now
    if (detected.tzinfo is None) != (moment.tzinfo is None):
        detected = detected.replace(tzinfo=None)
        moment = moment.replace(tzinfo=None)
    return (moment - detected).total_seconds() <= EVENT_NEW_TTL_SEC


def mark_events_read(workspace: Workspace, *, ids: list[Any] | None = None,
                     all_events: bool = False, now: datetime | None = None
                     ) -> dict[str, Any]:
    """把监控事件标记为已读（只记录状态，不改写 watch_events.json）。"""
    moment = now or datetime.now()
    events_path = workspace.root / "watch_events.json"
    events: list[dict[str, Any]] = []
    if events_path.is_file():
        try:
            events = [event.to_dict() for event in load_watch_events(events_path)]
        except ContractError:
            events = []
    known = {str(row.get("event_id") or "") for row in events}
    wanted = {str(item) for item in (ids or []) if str(item).strip()}
    targets = [event_id for event_id in known
               if event_id and (all_events or event_id in wanted)]
    path = events_read_path(workspace.root)
    stamp = resolve_stamp(moment)
    with FileLock(str(path) + ".lock", tag="watch-events-read", timeout=10.0):
        store = load_events_read(workspace.root)
        for event_id in targets:
            store[event_id] = stamp
        store = {key: value for key, value in store.items() if key in known}
        if len(store) > MAX_EVENTS_READ:
            ordered = sorted(store.items(), key=lambda item: item[1],
                             reverse=True)
            store = dict(ordered[:MAX_EVENTS_READ])
        atomic_write_json(path, {
            "schema_version": "1.0",
            "updated_at": stamp,
            "read": store,
        })
    new_count = sum(1 for row in events
                    if event_is_new(row, store, moment))
    return {"ok": True, "read": len(targets), "new_count": new_count,
            "total": len(events)}


def _material_priority(item: dict[str, Any]) -> tuple[int, int, str, str]:
    """关联资料排序权重：总复习 / CheatSheet / 真题 / 习题 / 复习 / 讲义，同级取最新。"""
    text = " ".join(str(item.get(key) or "") for key in
                    ("name", "title", "category", "path")).casefold()
    score = 0
    for weight, tokens in (
            (140, ("总复习", "期末总复习", "期末复习", "考前", "冲刺", "总览",
                   "全册", "compendium", "合订")),
            (130, ("cheatsheet", "cheat sheet", "cheat", "速查", "公式", "速记")),
            (120, ("真题", "试卷", "考题", "模拟", "mock", "past exam", "midterm",
                   "final exam")),
            (110, ("习题", "练习", "题集", "例题", "exercise", "problem", "quiz",
                   "homework")),
            (90, ("复习", "总结", "摘要", "串讲", "review", "summary")),
            (70, ("讲义", "课件", "handout", "slide", "lecture", "notes"))):
        if any(token in text for token in tokens):
            score = weight
            break
    year = str(item.get("year") or "")
    return (score, int(year) if year.isdigit() else 0,
            str(item.get("mtime") or ""), str(item.get("name") or ""))


def _select_ddl_materials(row: dict[str, Any], items: list[dict[str, Any]]
                          ) -> tuple[list[dict[str, Any]], int]:
    pdfs = [item for item in items or [] if item.get("kind") == "pdf"]
    if not pdfs:
        return [], 0
    hint = " ".join(str(row.get(key) or "")[:200] for key in
                    ("title", "kind", "note", "course"))
    exam_like = bool(re.search(
        r"考试|命题范围|复习范围|考试范围|考查范围|考察范围|考试大纲|复习提纲",
        hint))
    ordered = sorted(pdfs, key=_material_priority, reverse=True)
    limit = 4 if exam_like else 6
    return ordered[:limit], len(pdfs)


def affairs_view(workspace: Workspace, *, now: datetime | None = None,
                 _spaces_payload: dict[str, Any] | None = None
                 ) -> dict[str, Any]:
    now = now or datetime.now()
    buckets = bucketize(workspace.root / "ddls.json", now)
    buckets = _filter_ddl_buckets(workspace, buckets)
    material_courses = (_spaces_payload if _spaces_payload is not None
                        else spaces_view(workspace, None))["spaces"]
    attachments = {
        row["slug"]: [item for item in row["items"] if item["kind"] == "pdf"]
        for row in material_courses
    }

    def norm(text: Any) -> str:
        return exam_catalog.normalize_course_key(text)

    alias: dict[str, str] = {}
    for binding in workspace.courses:
        alias[norm(binding.course_slug)] = binding.course_slug
        if binding.display_name:
            alias[norm(binding.display_name)] = binding.course_slug

    def attach(row: dict[str, Any]) -> dict[str, Any]:
        raw = str(row.get("course") or "").strip()
        slug = alias.get(norm(raw), raw)
        selected, total = _select_ddl_materials(
            row, attachments.get(slug, []))
        row["attachments"] = selected
        row["attachments_total"] = total
        row["attachments_collapsed"] = total > len(selected)
        row["is_exam"] = bool(exam_catalog.is_exam_ddl(row))
        return row

    for key in buckets:
        buckets[key] = [attach(item) for item in buckets[key]]
    events_path = workspace.root / "watch_events.json"
    events: list[dict[str, Any]] = []
    if events_path.is_file():
        try:
            events = [event.to_dict() for event in load_watch_events(events_path)]
        except ContractError:
            events = []
    events.sort(key=lambda event: (event.get("detected_at") or "",
                                   event.get("event_id") or ""), reverse=True)
    read_store = load_events_read(workspace.root)
    events = [{**event, "is_new": event_is_new(event, read_store, now)}
              for event in events]
    events_new = sum(1 for event in events if event.get("is_new"))
    queue_items = list_queue(workspace.root)
    rules = _read_json(workspace.root / "watch_rules.json", {})
    calendar_path = workspace.root / "calendar.ics"
    pending_ddls = [attach(item) for item in
                    list_ddls(workspace.root / "ddls.json",
                              bucket="pending", now=now)]
    keep = _ddl_in_semester(workspace)
    pending_ddls = [row for row in pending_ddls if keep(row)]
    pending_ddls.sort(
        key=lambda row: (
            str(row.get("kind") or "").strip().lower() == "notice",
        ))
    completed_ddls = [attach(item) for item in
                      list_ddls(workspace.root / "ddls.json", bucket="all",
                                now=now)
                      if item.get("status") == "completed"]
    completed_ddls = [row for row in completed_ddls if keep(row)]

    def _completed_due_key(row: dict[str, Any]) -> datetime:
        for field_name in ("due", "start_at"):
            raw = str(row.get(field_name) or "").strip()
            if not raw:
                continue
            moment = course_archive.parse_local_dt(raw, end_of_day=True)
            if moment is not None:
                return moment
        return datetime.min

    completed_ddls.sort(
        key=lambda row: (_completed_due_key(row), int(row.get("id") or 0)),
        reverse=True)
    # 待核验收件箱：pending_confirm 不进提醒分桶/日历，但列表 API 必须返回，
    # 供前端「待确认（N 条）」条栏渲染；ignored 与 dropped 同属终态不返回。
    pending_confirm_ddls = [attach(item) for item in
                            list_ddls(workspace.root / "ddls.json",
                                      bucket="all", now=now)
                            if item.get("status") == "pending_confirm"]
    pending_confirm_ddls = [row for row in pending_confirm_ddls if keep(row)]
    pending_confirm_ddls.sort(
        key=lambda row: (str(row.get("published_at")
                             or row.get("timestamp") or ""),
                         str(row.get("due") or row.get("start_at") or ""),
                         int(row.get("id") or 0)))
    return {
        "ok": True,
        "semester": semester_context(workspace),
        "ddls": buckets,
        "pending_ddls": pending_ddls,
        "completed_ddls": completed_ddls,
        "pending_confirm_ddls": pending_confirm_ddls,
        "pending_confirm_count": len(pending_confirm_ddls),
        "brief": affairs_tools.latest_brief(workspace),
        "notify_detail": affairs_tools.notify_detail(workspace),
        "sync": affairs_tools.sync_summary(workspace),
        "parse_pending": affairs_tools.pending_parse_count(workspace),
        "events": events[:20],
        "events_new": events_new,
        "notify": {
            "items": queue_items[:10],
            "counts": {
                "queued": sum(1 for item in queue_items
                              if item.get("status") == "queued"),
                "pending": sum(1 for item in queue_items
                               if item.get("status") == "pending"),
                "sent": sum(1 for item in queue_items
                            if item.get("status") == "sent"),
                "failed": sum(1 for item in queue_items
                              if item.get("status") == "failed"),
            },
            "confirms": pending_confirms(workspace.root),
        },
        "watch": {
            "enabled": bool(rules.get("enabled")),
            "targets": [target.get("name")
                        for target in rules.get("targets") or []
                        if isinstance(target, dict)],
        },
        "calendar": {
            "url": "/api/calendar.ics",
            "exists": calendar_path.is_file(),
        },
        "generated_at": resolve_stamp(now),
    }


# ------------------------------------------------------------ 待确认收件箱 ----
TRIAGE_FILE = Path("state") / "triage.json"


def _triage_decided(root: Path) -> dict[str, dict[str, Any]]:
    payload = _read_json(root / TRIAGE_FILE, {})
    decided = payload.get("decided") if isinstance(payload, dict) else {}
    return {str(key): dict(value) for key, value in (decided or {}).items()
            if isinstance(value, dict)} if isinstance(decided, dict) else {}


def _triage_record(root: Path, key: str, action: str,
                   stamp: str) -> dict[str, dict[str, Any]]:
    decided = _triage_decided(root)
    decided[key] = {"action": action, "at": stamp}
    atomic_write_json(root / TRIAGE_FILE, {
        "schema_version": "1.0", "updated_at": stamp, "decided": decided})
    return decided


def triage_view(workspace: Workspace, *, now: datetime | None = None,
                limit: int = 8) -> dict[str, Any]:
    """首屏待确认收件箱：资讯强行动项 + 未读监控事件。"""
    moment = now or datetime.now()
    root = workspace.root
    decided = _triage_decided(root)
    items: list[dict[str, Any]] = []
    if _search_plugin_enabled(root, "info_feed"):
        payload = _read_json(root / "state" / "feed_items.json", {})
        raw_items = payload.get("items") if isinstance(payload, dict) \
            else payload
        read_payload = _read_json(root / "state" / "feed_read.json", {})
        read_table = read_payload.get("items") if isinstance(
            read_payload, dict) else {}
        read_ids = set(read_table or {}) if isinstance(read_table, dict) else set()
        added_payload = _read_json(root / "state" / "feed_added.json", {})
        added_table = added_payload.get("items") if isinstance(
            added_payload, dict) else {}
        added_ids = set(added_table or {}) if isinstance(added_table, dict) \
            else set()
        for raw in raw_items or []:
            if not isinstance(raw, dict):
                continue
            item_id = str(raw.get("id") or "").strip()
            if not item_id or ("info_feed:" + item_id) in decided:
                continue
            if item_id in read_ids or item_id in added_ids:
                continue
            if str(raw.get("tier") or "").strip().lower() != "action":
                continue
            title = str(raw.get("title") or "").strip()
            if not title:
                continue
            source_name = str(raw.get("source_name")
                              or raw.get("source_id") or "资讯")
            when = str(raw.get("deadline") or raw.get("event_time")
                       or raw.get("published_at") or "")[:16]
            items.append({
                "id": item_id, "kind": "info_feed",
                "title": title,
                "meta": " · ".join(part for part in (
                    source_name, when, "强行动通知") if part),
                "source": source_name,
                "due": str(raw.get("deadline") or ""),
                "course": str(raw.get("course") or ""),
                "link": str(raw.get("url") or ""),
                "summary": str(raw.get("summary") or "")[:160],
                "tone": "amber",
            })
    try:
        events_path = root / "watch_events.json"
        events = load_watch_events(events_path) if events_path.is_file() else []
    except ContractError:
        events = []
    read_store = load_events_read(root)
    for event in events:
        row = event.to_dict()
        if not event_is_new(row, read_store, moment):
            continue
        event_id = str(row.get("event_id") or "").strip()
        if not event_id or ("watch_event:" + event_id) in decided:
            continue
        items.append({
            "id": event_id, "kind": "watch_event",
            "title": str(row.get("title") or event_id),
            "meta": " · ".join(part for part in (
                str(row.get("target") or "监控"),
                str(row.get("course") or ""),
                str(row.get("detected_at") or "")) if part),
            "source": str(row.get("target") or "监控"),
            "due": str(row.get("due") or ""),
            "course": str(row.get("course") or ""),
            "link": str(row.get("url") or ""),
            "summary": str(row.get("summary") or "")[:160],
            "tone": "blue",
        })
    items = items[:max(1, int(limit or 8))]
    return {"ok": True, "items": items, "count": len(items),
            "generated_at": resolve_stamp(moment)}


def _triage_default_due(now: datetime | None = None) -> str:
    return ((now or datetime.now()) + timedelta(days=1)).strftime(
        "%Y-%m-%d") + " 23:59"


def _triage_due(value: Any, now: datetime | None = None) -> str:
    text = str(value or "").strip()
    if text:
        try:
            parse_due(text)
            return text
        except PlannerError:
            pass
    return _triage_default_due(now)


def _triage_schedule(item: dict[str, Any], now: datetime | None = None
                     ) -> dict[str, Any]:
    """待确认收件箱转 DDL：保留时间段/类型，兜底时间一律标 fallback。"""
    moment = now or datetime.now()
    deadline = str(item.get("deadline") or "").strip()
    event_time = str(item.get("event_time") or "").strip()
    event_end = str(item.get("event_end") or "").strip()
    raw_due = deadline or event_end or event_time
    due = _triage_due(raw_due, moment)
    parsed_ok = False
    if raw_due:
        try:
            parse_due(due)
            parsed_ok = bool(raw_due == due)
        except PlannerError:
            parsed_ok = False
    precision = str(item.get("time_precision") or "").strip().lower()
    if not precision:
        precision = ("exact" if ":" in due else "date_only") \
            if (parsed_ok and raw_due) else "fallback"
    start_at = ""
    if event_end and event_time and ":" in event_time and event_time < due:
        start_at = event_time
    kind = "event" if str(item.get("kind") or "").strip().lower() \
        in ("exam", "exam_scope") else ""
    return {"due": due, "start_at": start_at,
            "time_precision": precision, "kind": kind}


def triage_act(workspace: Workspace, payload: dict[str, Any],
               *, now: datetime | None = None) -> dict[str, Any]:
    """待确认收件箱分流：keep（保留）/ convert（转任务）/ ignore（忽略归档）。"""
    payload = payload if isinstance(payload, dict) else {}
    item_id = str(payload.get("id") or "").strip()
    kind = str(payload.get("kind") or "").strip().lower()
    action = str(payload.get("action") or "").strip().lower()
    if not item_id or kind not in ("info_feed", "watch_event") or \
            action not in ("keep", "convert", "ignore"):
        raise WebError("参数无效：需要 id / kind / action(keep|convert|ignore)。")
    moment = now or datetime.now()
    stamp = resolve_stamp(moment)
    root = workspace.root
    key = f"{kind}:{item_id}"
    result: dict[str, Any] = {"ok": True, "id": item_id, "kind": kind,
                              "action": action}
    if kind == "info_feed":
        payload_data = _read_json(root / "state" / "feed_items.json", {})
        raw_items = payload_data.get("items") if isinstance(
            payload_data, dict) else payload_data
        item = next((row for row in raw_items or []
                     if isinstance(row, dict)
                     and str(row.get("id")) == item_id), None)
        if item is None:
            raise WebError(f"未找到待确认资讯：{item_id}")
        if action == "convert":
            plan = _triage_schedule(item, moment)
            ddl = add_ddl(
                root / "ddls.json",
                course=str(item.get("course") or ""),
                title=str(item.get("title") or "待办"),
                due=plan["due"], start_at=plan["start_at"],
                kind=plan["kind"], time_precision=plan["time_precision"],
                link=str(item.get("url") or ""),
                note=str(item.get("summary") or ""),
                source_label="info_feed",
                semester=str(item.get("semester")
                             or workspace.semester_id or ""),
                now=moment)
            added_path = root / "state" / "feed_added.json"
            added_payload = _read_json(added_path, {})
            table = added_payload.get("items") if isinstance(
                added_payload, dict) and isinstance(
                added_payload.get("items"), dict) else {}
            table = dict(table)
            table[item_id] = {"ddl_id": ddl.get("id"), "added_at": stamp,
                              "auto": False}
            atomic_write_json(added_path, {"schema_version": "1.0",
                                           "updated_at": stamp,
                                           "items": table})
            result["ddl"] = ddl
            result["message"] = f"已转为待办：{ddl.get('title') or ''}"
        elif action == "ignore":
            read_path = root / "state" / "feed_read.json"
            read_payload = _read_json(read_path, {})
            table = read_payload.get("items") if isinstance(
                read_payload, dict) and isinstance(
                read_payload.get("items"), dict) else {}
            table = dict(table)
            table[item_id] = {"read_at": stamp}
            atomic_write_json(read_path, {"schema_version": "1.0",
                                          "updated_at": stamp,
                                          "items": table})
            result["message"] = "已忽略并归档"
        else:
            result["message"] = "已保留，稍后继续处理"
    else:
        event = None
        try:
            events_path = root / "watch_events.json"
            events = load_watch_events(events_path) \
                if events_path.is_file() else []
            event = next((row.to_dict() for row in events
                          if str(row.event_id) == item_id), None)
        except ContractError:
            event = None
        if event is None:
            raise WebError(f"未找到监控事件：{item_id}")
        if action == "convert":
            plan = _triage_schedule(event, moment)
            ddl = add_ddl(
                root / "ddls.json",
                course=str(event.get("course") or ""),
                title=str(event.get("title") or "待办"),
                due=plan["due"], kind=plan["kind"],
                time_precision=plan["time_precision"],
                link=str(event.get("url") or ""),
                note=str(event.get("summary") or ""),
                source_label="watch",
                semester=str(workspace.semester_id or ""),
                now=moment)
            mark_events_read(workspace, ids=[item_id], now=moment)
            result["ddl"] = ddl
            result["message"] = f"已转为待办：{ddl.get('title') or ''}"
        elif action == "ignore":
            mark_events_read(workspace, ids=[item_id], now=moment)
            result["message"] = "已忽略并归档"
        else:
            result["message"] = "已保留，稍后继续处理"
    _triage_record(root, key, action, stamp)
    return result


# -------------------------------------------------------------- 日历导出 ----
def calendar_text(workspace: Workspace, *, now: datetime | None = None
                  ) -> str:
    from ...planner import build_calendar
    result = build_calendar(workspace, now=now, sync=False)
    return Path(result["ics_path"]).read_text(encoding="utf-8")


def submit_webhook(root: Path) -> str:
    """读取 ``workspace.json.ddl.submit_webhook``（可选外部投递地址）。"""
    try:
        payload = json.loads((root / "workspace.json").read_text(
            encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return ""
    if not isinstance(payload, dict):
        return ""
    ddl = payload.get("ddl") if isinstance(payload.get("ddl"), dict) else {}
    url = str((ddl or {}).get("submit_webhook") or "").strip()
    if not url:
        url = str(payload.get("submit_webhook") or "").strip()
    return url


def submit_webhook_configured(root: Path) -> bool:
    return bool(submit_webhook(root))


def submit_ddl_attachment(workspace: Workspace, payload: dict[str, Any]) -> dict[str, Any]:
    """把 DDL 附件 POST 给本地投递钩子；只允许本机地址。"""
    webhook = submit_webhook(workspace.root)
    if not webhook:
        raise WebError("未配置 DDL 外部投递钩子（workspace.json.ddl.submit_webhook）。")
    parsed = urllib.parse.urlsplit(webhook)
    if parsed.scheme not in ("http", "https") or not parsed.hostname \
            or not is_local_host(parsed.hostname):
        raise WebError("投递钩子只允许本机回环地址。")
    ddl_id = payload.get("ddl_id")
    title = str(payload.get("title") or "").strip()
    course_id = str(payload.get("course_id") or "").strip()
    name = str(payload.get("filename") or "attachment").strip()[:200]
    data_b64 = str(payload.get("filedata_b64") or "").strip()
    if not data_b64:
        raise WebError("缺少附件内容。")
    try:
        raw = base64.b64decode(data_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise WebError("附件不是合法的 Base64。") from exc
    if not raw or len(raw) > 25 * 1024 * 1024:
        raise WebError("附件大小需在 25MB 以内。")
    body = {
        "course_id": course_id,
        "ddl_id": ddl_id,
        "title": title,
        "filename": os.path.basename(name) or "attachment",
        "filedata_b64": base64.b64encode(raw).decode("ascii"),
        "submitted_at": datetime.now().astimezone().isoformat(
            timespec="seconds"),
    }
    try:
        token_fn = resolve_facade_attr("_gateway_token", _gateway_token)
        post_fn = resolve_facade_attr("_post_json", _post_json)
        remote = post_fn(webhook, body,
                         token=token_fn(workspace.root),
                         timeout=90.0)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
            OSError, json.JSONDecodeError) as exc:
        raise WebError(f"投递钩子调用失败：{exc}") from exc
    if not remote.get("ok"):
        error = remote.get("error") or remote.get("message") or "未知错误"
        raise WebError(f"投递失败：{error}")
    return {"ok": True, "reply": str(remote.get("message") or "已投递。"),
            "remote": remote.get("result") or {}}
