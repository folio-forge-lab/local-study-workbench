# -*- coding: utf-8 -*-
"""Calendar Sync：跨平台日历订阅与同步。

三种输出模式：

1. **GitHub Secret Gist（推荐）**：PATCH 一个仅含 ``gist`` 权限的 Token
   与 Gist ID，公网 / 手机 / 桌面客户端都能订阅；
2. **本地 Tokenized WebCal**：``/api/plugins/calendar_sync/feed.ics?token=``
   只读订阅源，局域网 / 组网设备可用，无需任何外部云服务；
3. **单次 .ics 下载**：``/api/plugins/calendar_sync/calendar.ics``。

事件驱动：宿主在 DDL 新增 / 修改 / 完成 / 删除或周期课表保存 / 删除后广播
``ddl.added`` / ``timetable.updated`` 等事件；插件带防抖地重建本地 ``.ics``，
并在已启用 Gist 目标时自动推送。凭证只写入 ``<工作区>/plugin_data/calendar_sync/``
或环境变量，绝不进入公开仓库。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from src.common.atomic import atomic_write_json, atomic_write_text
from src.common.locking import FileLock
from src.common import course_archive
from src.common import exams as exam_catalog
from src.common import timetable as timetable_mod
from src.common.workspace import Workspace
from src.planner.ddl import PlannerError, load_items, parse_due, parse_start
from src.planner.ics import escape_text, fold_line

PLUGIN_ID = "calendar_sync"
SCHEMA_VERSION = "1.0"
DATA_REL = Path("plugin_data") / PLUGIN_ID
CONFIG_FILE = DATA_REL / "config.json"
STATE_FILE = DATA_REL / "state.json"
ICS_FILE = DATA_REL / "schedule.ics"
TIMETABLE_ICS_FILE = DATA_REL / "timetable.ics"
DEFAULT_FILENAME = "schedule.ics"
DEFAULT_TIMETABLE_FILENAME = "timetable.ics"
DEFAULT_TZID = "Asia/Shanghai"
DEFAULT_OFFSET_MIN = 480
DEFAULT_ALARM_MIN = 30
PRODID = "-//FolioForge//calendar_sync//CN"
UID_SUFFIX = "folioforge.calendar_sync"
GIST_API = "https://api.github.com/gists"
TOKEN_ENVS = ("CALENDAR_SYNC_GIST_TOKEN", "GITHUB_TOKEN")
EVENT_DEBOUNCE_ENV = "CALENDAR_SYNC_DEBOUNCE_SEC"
GIST_ID_RE = re.compile(r"^[A-Za-z0-9]{6,64}$")
FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}\.ics$")
TZID_RE = re.compile(r"^[A-Za-z0-9_+\-/]{1,64}$")
DDL_EVENTS = {"ddl.added", "ddl.updated", "ddl.completed", "ddl.deleted"}
TIMETABLE_EVENTS = {"timetable.updated"}
SYNC_EVENTS = DDL_EVENTS | TIMETABLE_EVENTS

Poster = Callable[[str, dict, dict, int], tuple[int, str]]


# ------------------------------------------------------------ 基础工具 ----
def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _emit(key: str, value: str) -> list[str]:
    return fold_line(f"{key}:{value}")


def _utc_stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _offset_text(minutes: int) -> str:
    sign = "+" if minutes >= 0 else "-"
    minutes = abs(int(minutes))
    return f"{sign}{minutes // 60:02d}{minutes % 60:02d}"


def config_path(root: str | Path) -> Path:
    return Path(root) / CONFIG_FILE


def state_path(root: str | Path) -> Path:
    return Path(root) / STATE_FILE


def ics_path(root: str | Path) -> Path:
    return Path(root) / ICS_FILE


def timetable_ics_path(root: str | Path) -> Path:
    return Path(root) / TIMETABLE_ICS_FILE


# ------------------------------------------------------------ 配置读写 ----
def _blank_config() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": "",
        "gist": {"enabled": False, "gist_id": "",
                 "filename": DEFAULT_FILENAME, "token": "", "owner": ""},
        "webcal": {"enabled": True, "token": ""},
        "events": {"scope": "active", "timezone": DEFAULT_TZID,
                   "utc_offset_minutes": DEFAULT_OFFSET_MIN,
                   "alarm_minutes": DEFAULT_ALARM_MIN,
                   "include_exams": True, "include_timetable": True,
                   "calendar_mode": "merged"},
    }


def normalize_config(raw: Any) -> dict[str, Any]:
    cfg = _blank_config()
    if isinstance(raw, dict):
        gist = raw.get("gist") if isinstance(raw.get("gist"), dict) else {}
        webcal = raw.get("webcal") if isinstance(raw.get("webcal"), dict) else {}
        events = raw.get("events") if isinstance(raw.get("events"), dict) else {}
        cfg["gist"]["enabled"] = bool(gist.get("enabled"))
        cfg["gist"]["gist_id"] = str(gist.get("gist_id") or "").strip()
        filename = str(gist.get("filename") or DEFAULT_FILENAME).strip()
        cfg["gist"]["filename"] = (filename if FILENAME_RE.match(filename)
                                   else DEFAULT_FILENAME)
        cfg["gist"]["token"] = str(gist.get("token") or "").strip()
        cfg["gist"]["owner"] = str(gist.get("owner") or "").strip()[:64]
        cfg["webcal"]["enabled"] = bool(webcal.get("enabled", True))
        cfg["webcal"]["token"] = str(webcal.get("token") or "").strip()
        scope = str(events.get("scope") or "active").strip().lower()
        cfg["events"]["scope"] = scope if scope in ("active", "all") else "active"
        tzid = str(events.get("timezone") or DEFAULT_TZID).strip()
        cfg["events"]["timezone"] = (tzid if TZID_RE.match(tzid)
                                     else DEFAULT_TZID)
        try:
            offset = int(events.get("utc_offset_minutes",
                                    DEFAULT_OFFSET_MIN))
        except (TypeError, ValueError):
            offset = DEFAULT_OFFSET_MIN
        cfg["events"]["utc_offset_minutes"] = max(-720, min(840, offset))
        try:
            alarm = int(events.get("alarm_minutes", DEFAULT_ALARM_MIN))
        except (TypeError, ValueError):
            alarm = DEFAULT_ALARM_MIN
        cfg["events"]["alarm_minutes"] = max(0, min(7 * 24 * 60, alarm))
        cfg["events"]["include_exams"] = bool(events.get("include_exams", True))
        cfg["events"]["include_timetable"] = bool(
            events.get("include_timetable", True))
        mode = str(events.get("calendar_mode") or "merged").strip().lower()
        cfg["events"]["calendar_mode"] = (mode if mode in ("merged", "split")
                                          else "merged")
    if not cfg["webcal"]["token"]:
        cfg["webcal"]["token"] = secrets.token_urlsafe(24)
    return cfg


def ensure_config(root: str | Path) -> dict[str, Any]:
    """读取配置；首次访问时生成默认配置与 WebCal 访问令牌并落盘。"""
    path = config_path(root)
    with FileLock(str(path) + ".lock", tag="calendar-sync-config",
                  timeout=10.0):
        raw = _read_json(path, None)
        cfg = normalize_config(raw)
        token_missing = not isinstance(raw, dict) or not str(
            ((raw.get("webcal") or {}) if isinstance(raw.get("webcal"), dict)
             else {}).get("token") or "").strip()
        if token_missing:
            cfg["updated_at"] = _stamp()
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(path, cfg)
        return cfg


def _write_config(path: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    """写入配置（调用方需已持有该路径的 FileLock）。"""
    normalized = normalize_config(cfg)
    normalized["updated_at"] = _stamp()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, normalized)
    return normalized


def save_config(root: str | Path, cfg: dict[str, Any]) -> dict[str, Any]:
    path = config_path(root)
    with FileLock(str(path) + ".lock", tag="calendar-sync-config",
                  timeout=10.0):
        return _write_config(path, cfg)


def load_state(root: str | Path) -> dict[str, Any]:
    raw = _read_json(state_path(root), {})
    raw = raw if isinstance(raw, dict) else {}
    counts = raw.get("counts") if isinstance(raw.get("counts"), dict) else {}
    gist = raw.get("gist") if isinstance(raw.get("gist"), dict) else {}
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": str(raw.get("updated_at") or ""),
        "last_sync_at": str(raw.get("last_sync_at") or ""),
        "last_reason": str(raw.get("last_reason") or ""),
        "last_status": str(raw.get("last_status") or ""),
        "last_error": str(raw.get("last_error") or ""),
        "mode": str(raw.get("mode") or ""),
        "fingerprint": str(raw.get("fingerprint") or ""),
        "counts": {"ddl": int(counts.get("ddl") or 0),
                   "exams": int(counts.get("exams") or 0),
                   "timetable": int(counts.get("timetable") or 0)},
        "gist": {
            "gist_id": str(gist.get("gist_id") or ""),
            "filename": str(gist.get("filename") or ""),
            "owner": str(gist.get("owner") or ""),
            "pushed_at": str(gist.get("pushed_at") or ""),
            "status": str(gist.get("status") or ""),
        },
    }


def save_state(root: str | Path, state: dict[str, Any]) -> None:
    state = dict(state)
    state["schema_version"] = SCHEMA_VERSION
    state["updated_at"] = _stamp()
    path = state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, state)


# ------------------------------------------------------------ .ics 生成 ----
def _tz_context(tzid: str, fallback_offset: int,
                moment: datetime) -> tuple[int, str]:
    try:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo(tzid)
        local = moment.astimezone(zone)
        offset = local.utcoffset()
        minutes = (int(offset.total_seconds() // 60)
                   if offset is not None else fallback_offset)
        return max(-720, min(840, minutes)), (local.tzname() or "LOCAL")
    except Exception:  # noqa: BLE001 - 无 tzdata 时退回配置偏移
        return fallback_offset, "LOCAL"


DDL_TEST_MARKERS = ("演练", "联调", "测试课程")


def _archive_hidden(workspace: Workspace, moment: datetime):
    """与待办列表统一口径：软归档 / 重新激活复习课程的 DDL 默认不进日历。"""
    archive_now = (moment.astimezone().replace(tzinfo=None)
                   if moment.tzinfo is not None else moment)
    states, archive_ws = course_archive.states_for_ddls_path(
        workspace.root / "ddls.json", archive_now)

    def hidden(item: Any) -> bool:
        info = course_archive.state_for_course_ref(
            getattr(item, "course", ""), states, archive_ws)
        return bool(info and (info.get("archived")
                              or info.get("review_active")))

    return hidden


def _ddl_rows(workspace: Workspace, scope: str, *, now: datetime | None = None,
              include_archived: bool = False) -> list[Any]:
    path = workspace.root / "ddls.json"
    if not path.is_file():
        return []
    items = load_items(path)
    moment = now or datetime.now()
    hidden = None if include_archived else _archive_hidden(workspace, moment)
    active = workspace.active_semester or workspace.semester_id
    mapping = {
        binding.course_slug: (str(binding.semester or "").strip() or active)
        for binding in workspace.all_courses
    }
    rows = []
    for item in items:
        if item.status != "pending":
            continue
        # 默认过滤未确认（pending_confirm 已不在 pending）与演练/联调残留。
        if getattr(item, "due_confirmed", None) is False:
            continue
        title = str(item.title or "")
        if any(marker in title for marker in DDL_TEST_MARKERS):
            continue
        if hidden is not None and hidden(item):
            continue
        if scope == "active" and active:
            explicit = str(getattr(item, "semester", "") or "").strip()
            semester = explicit or mapping.get(item.course, active)
            if semester and semester != active:
                continue
        rows.append(item)
    return rows


def _ddl_event(item: Any, stamp: str, *, tzid: str,
               alarm_min: int, warnings: list[str]) -> list[str]:
    try:
        due = parse_due(item.due)
    except PlannerError as exc:
        warnings.append(f"DDL #{item.id} 跳过：{exc}")
        return []
    title = escape_text(item.title)
    lines = ["BEGIN:VEVENT"]
    lines += _emit("UID", f"ddl-{item.id}@{UID_SUFFIX}")
    lines += _emit("DTSTAMP", stamp)
    lines += _emit("SUMMARY", title)
    due_has_time = ":" in str(item.due).strip()
    start_raw = str(getattr(item, "start_at", "") or "").strip()
    start_dt = None
    if start_raw:
        try:
            start_dt = parse_start(start_raw)
        except PlannerError as exc:
            warnings.append(f"DDL #{item.id} 的开始时间已忽略：{exc}")
    if start_dt is not None:
        span_has_time = due_has_time or ":" in start_raw
        if span_has_time:
            end_dt = due if due > start_dt else start_dt + timedelta(minutes=30)
            lines += _emit(f"DTSTART;TZID={tzid}",
                           start_dt.strftime("%Y%m%dT%H%M%S"))
            lines += _emit(f"DTEND;TZID={tzid}",
                           end_dt.strftime("%Y%m%dT%H%M%S"))
        else:
            end_day = max(due.date(), start_dt.date()) + timedelta(days=1)
            lines += _emit("DTSTART;VALUE=DATE", start_dt.strftime("%Y%m%d"))
            lines += _emit("DTEND;VALUE=DATE", end_day.strftime("%Y%m%d"))
    elif due_has_time:
        lines += _emit(f"DTSTART;TZID={tzid}",
                       due.strftime("%Y%m%dT%H%M%S"))
        lines += _emit(f"DTEND;TZID={tzid}",
                       (due + timedelta(minutes=30)).strftime("%Y%m%dT%H%M%S"))
    else:
        lines += _emit("DTSTART;VALUE=DATE", due.strftime("%Y%m%d"))
        lines += _emit("DTEND;VALUE=DATE",
                       (due + timedelta(days=1)).strftime("%Y%m%d"))
    description = "；".join(part for part in (
        f"空间：{item.course}" if item.course else "",
        f"链接：{item.link}" if item.link else "",
        str(item.note or "")) if part)
    if description:
        lines += _emit("DESCRIPTION", escape_text(description))
    if alarm_min > 0:
        lines += ["BEGIN:VALARM", "ACTION:DISPLAY",
                  *_emit("DESCRIPTION", title),
                  *_emit("TRIGGER", f"-PT{int(alarm_min)}M"),
                  "END:VALARM"]
    lines.append("END:VEVENT")
    return lines


def _exam_events(workspace: Workspace, stamp: str, *,
                 alarm_min: int, warnings: list[str],
                 ddl_items: list[Any] | None = None) -> list[str]:
    lines: list[str] = []
    # 同门课已有（已输出的 pending）DDL 考试事件时，不再重复输出全天 exam-*。
    covered = exam_catalog.ddl_exam_covered_slugs(workspace, ddl_items or [])
    for binding in workspace.courses:
        if binding.course_slug in covered:
            continue
        meta_path = workspace.paths(binding.course_slug)["course_meta"]
        meta = _read_json(meta_path, {})
        exam = meta.get("exam") if isinstance(meta, dict) \
            and isinstance(meta.get("exam"), dict) else {}
        raw_date = str(exam.get("date") or "").strip()
        if not raw_date:
            continue
        try:
            day = datetime.strptime(raw_date[:10], "%Y-%m-%d")
        except ValueError:
            warnings.append(f"{binding.course_slug}：考试日期非法（{raw_date}）")
            continue
        name = str(meta.get("display_name") or binding.display_name
                   or binding.course_slug)
        title = escape_text(f"{name} · 考试")
        lines.append("BEGIN:VEVENT")
        lines += _emit("UID", f"exam-{binding.course_slug}@{UID_SUFFIX}")
        lines += _emit("DTSTAMP", stamp)
        lines += _emit("DTSTART;VALUE=DATE", day.strftime("%Y%m%d"))
        lines += _emit("DTEND;VALUE=DATE",
                       (day + timedelta(days=1)).strftime("%Y%m%d"))
        lines += _emit("SUMMARY", title)
        lines += _emit("DESCRIPTION",
                       escape_text(f"类型：{exam.get('kind') or 'final'}"))
        if alarm_min > 0:
            lines += ["BEGIN:VALARM", "ACTION:DISPLAY",
                      *_emit("DESCRIPTION", title),
                      *_emit("TRIGGER", f"-PT{int(alarm_min)}M"),
                      "END:VALARM"]
        lines.append("END:VEVENT")
    return lines


def _timetable_events(workspace: Workspace, stamp: str, *, tzid: str,
                      alarm_min: int, warnings: list[str]
                      ) -> tuple[list[str], int]:
    """周期课表 → VEVENT（连续教学周用标准 RRULE 表达）。"""
    semester_id = workspace.active_semester or workspace.semester_id
    start = timetable_mod.parse_start_date(
        workspace.semester_start_date(semester_id))
    entries = timetable_mod.entries_for(workspace.root, semester_id)
    if not entries:
        return [], 0
    if start is None:
        warnings.append("周期课表：当前学期未配置开学日期，已跳过。")
        return [], 0
    lines: list[str] = []
    count = 0
    for entry in entries:
        try:
            sh, sm = (int(part) for part in entry["start_time"].split(":"))
            eh, em = (int(part) for part in entry["end_time"].split(":"))
        except (KeyError, ValueError, TypeError):
            warnings.append(f"周期课表条目跳过：{entry.get('title')}（时间格式异常）")
            continue
        title = escape_text(str(entry.get("title") or "课程"))
        for run in timetable_mod.week_runs(entry.get("weeks") or []):
            first_day = timetable_mod.monday_of_week(start, run[0]) + timedelta(
                days=int(entry["weekday"]) - 1)
            begin = datetime(first_day.year, first_day.month, first_day.day,
                             sh, sm)
            end = datetime(first_day.year, first_day.month, first_day.day,
                           eh, em)
            lines.append("BEGIN:VEVENT")
            lines += _emit("UID",
                           f"tt-{entry['id']}-w{run[0]}@{UID_SUFFIX}")
            lines += _emit("DTSTAMP", stamp)
            lines += _emit("SUMMARY", title)
            if entry.get("location"):
                lines += _emit("LOCATION", escape_text(str(entry["location"])))
            lines += _emit("DESCRIPTION", escape_text(
                "每周固定课程；第 %s 教学周" % timetable_mod.weeks_to_text(run)))
            lines += _emit(f"DTSTART;TZID={tzid}",
                           begin.strftime("%Y%m%dT%H%M%S"))
            lines += _emit(f"DTEND;TZID={tzid}",
                           end.strftime("%Y%m%dT%H%M%S"))
            if len(run) > 1:
                byday = timetable_mod.WEEKDAY_RRULE[
                    int(entry["weekday"]) - 1]
                lines.append(f"RRULE:FREQ=WEEKLY;BYDAY={byday};COUNT={len(run)}")
            if alarm_min > 0:
                lines += ["BEGIN:VALARM", "ACTION:DISPLAY",
                          *_emit("DESCRIPTION", title),
                          *_emit("TRIGGER", f"-PT{int(alarm_min)}M"),
                          "END:VALARM"]
            lines.append("END:VEVENT")
            count += len(run)
    return lines, count


def build_ics(workspace: Workspace, config: dict[str, Any], *,
              now: datetime | None = None,
              sources: str = "all") -> dict[str, Any]:
    """生成 RFC 5545 日历：VTIMEZONE、VALARM、RRULE 与 CRLF 折行。

    ``sources``：``all``（课表 + DDL + 考试，默认单源合并）/ ``ddl``（仅待办
    与考试，用于分源订阅的主日历）/ ``timetable``（仅周期课表）。
    """
    moment = now or datetime.now().astimezone()
    events = config.get("events") or {}
    tzid = str(events.get("timezone") or DEFAULT_TZID)
    fallback = int(events.get("utc_offset_minutes") or DEFAULT_OFFSET_MIN)
    alarm_min = int(events.get("alarm_minutes", DEFAULT_ALARM_MIN))
    offset, tzname = _tz_context(tzid, fallback, moment)
    stamp = _utc_stamp(moment)
    warnings: list[str] = []
    calendar_name = ("FolioForge 课程表" if sources == "timetable"
                     else "FolioForge 日历订阅")

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]
    lines += _emit("X-WR-CALNAME", calendar_name)
    lines += _emit("X-WR-TIMEZONE", tzid)
    lines += ["REFRESH-INTERVAL;VALUE=DURATION:PT1H", "X-PUBLISHED-TTL:PT1H"]
    lines += [
        "BEGIN:VTIMEZONE",
        f"TZID:{tzid}",
        f"X-LIC-LOCATION:{tzid}",
        "BEGIN:STANDARD",
        "DTSTART:19700101T000000",
        f"TZOFFSETFROM:{_offset_text(offset)}",
        f"TZOFFSETTO:{_offset_text(offset)}",
        f"TZNAME:{tzname}",
        "END:STANDARD",
        "END:VTIMEZONE",
    ]

    ddl_count = 0
    exam_count = 0
    if sources in ("all", "ddl"):
        emitted_ddl: list[Any] = []
        scope = str(events.get("scope") or "active")
        include_archived = bool(events.get("include_archived", False))
        for item in _ddl_rows(workspace, scope, now=moment,
                              include_archived=include_archived):
            event = _ddl_event(item, stamp, tzid=tzid, alarm_min=alarm_min,
                               warnings=warnings)
            if event:
                lines.extend(event)
                ddl_count += 1
                emitted_ddl.append(item)
        exam_lines: list[str] = []
        if events.get("include_exams", True):
            exam_lines = _exam_events(workspace, stamp, alarm_min=alarm_min,
                                      warnings=warnings, ddl_items=emitted_ddl)
        exam_count = exam_lines.count("BEGIN:VEVENT")
        lines.extend(exam_lines)
    tt_count = 0
    if sources in ("all", "timetable") and events.get("include_timetable", True):
        tt_lines, tt_count = _timetable_events(
            workspace, stamp, tzid=tzid, alarm_min=alarm_min, warnings=warnings)
        lines.extend(tt_lines)
    if sources == "timetable":
        ddl_count = exam_count = 0
    lines.append("END:VCALENDAR")
    content = "\r\n".join(lines) + "\r\n"
    return {
        "content": content,
        "counts": {"ddl": ddl_count, "exams": exam_count,
                   "timetable": tt_count},
        "warnings": warnings,
        "timezone": {"id": tzid, "offset_minutes": offset, "name": tzname},
    }


# ---------------------------------------------------------- 可视化日历网格 ----
# 周 / 月网格数据只做只读聚合，供 ``web/calendar.js`` 渲染；写操作仍经宿主
# ``/api/action``（ddl.complete / ddl.update），由宿主广播事件后触发订阅同步。
GRID_MAX_WEEK = timetable_mod.MAX_WEEK


def _grid_semester_keep(workspace: Workspace):
    active = workspace.active_semester or workspace.semester_id
    mapping = {
        binding.course_slug: (str(binding.semester or "").strip() or active)
        for binding in workspace.all_courses
    }
    current = workspace.semester_id

    def keep(course: Any, explicit: Any) -> bool:
        value = str(explicit or "").strip() or mapping.get(
            str(course or "").strip(), active)
        return not value or value == current

    return keep


def _calendar_ddl_rows(workspace: Workspace, *, now: datetime | None = None,
                       include_archived: bool = False,
                       include_completed: bool = False) -> list[dict[str, Any]]:
    """学期范围内的全部待办（排除终态与待核验），按截止时间升序。

    pending_confirm（待核验）与 dropped/cancelled 同口径不进日历；
    ignored 与 dropped 同属终态；已软归档课程的 DDL 默认按待办列表同口径隐藏；
    completed 默认不进日历，仅在 ``include_completed=True`` 时返回。
    """
    path = workspace.root / "ddls.json"
    if not path.is_file():
        return []
    keep = _grid_semester_keep(workspace)
    moment = now or datetime.now()
    hidden = None if include_archived else _archive_hidden(workspace, moment)
    rows: list[dict[str, Any]] = []
    for item in load_items(path):
        status = str(item.status or "").strip().lower()
        if status in (
                "dropped", "cancelled", "archived", "deleted",
                "pending_confirm", "ignored"):
            continue
        if status == "completed" and not include_completed:
            continue
        if hidden is not None and hidden(item):
            continue
        if str(getattr(item, "kind", "") or "").strip().lower() == "notice":
            continue
        if getattr(item, "due_confirmed", None) is False:
            continue
        title = str(item.title or "")
        if any(marker in title for marker in DDL_TEST_MARKERS):
            continue
        if not keep(item.course, getattr(item, "semester", "")):
            continue
        try:
            due = parse_due(item.due)
        except PlannerError:
            continue
        start_raw = str(getattr(item, "start_at", "") or "").strip()
        start_dt = None
        if start_raw:
            try:
                start_dt = parse_start(start_raw)
            except PlannerError:
                start_dt = None
        due_has_time = ":" in str(item.due).strip()
        start_has_time = bool(start_dt is not None and ":" in start_raw)
        day_start = ""
        day_end = ""
        if start_dt is not None and (start_has_time or due_has_time):
            day_start = start_dt.strftime("%H:%M")
            span_end = (due if due > start_dt
                        else start_dt + timedelta(minutes=30))
            day_end = span_end.strftime("%H:%M")
        place = str(item.location or "").strip() or str(item.place or "").strip()
        rows.append({
            "id": int(item.id),
            "title": title,
            "course": str(item.course or ""),
            "kind": str(item.kind or ""),
            "time_precision": str(item.time_precision or ""),
            "is_exam": bool(exam_catalog.is_exam_ddl({
                "kind": item.kind, "title": title, "note": item.note,
                "summary": item.summary, "source_label": item.source_label,
                "category": item.category})),
            "place": place,
            "location": place,
            "due": str(item.due),
            "start_at": start_raw,
            "date": due.date().isoformat(),
            "time": due.strftime("%H:%M") if due_has_time else "",
            "start_date": (start_dt.date().isoformat()
                           if start_dt is not None else ""),
            "start_time": (start_dt.strftime("%H:%M")
                           if start_has_time else ""),
            "day_start": day_start,
            "day_end": day_end,
            "status": str(item.status or "pending"),
            "done": str(item.status or "") == "completed",
            "repeat": str(item.repeat or ""),
            # 备注原样透传到日历弹窗；上限放宽，避免「【课堂考情】」受控区块被 300 字截断。
            "note": str(item.note or "")[:4000],
        })
    rows.sort(key=lambda row: (row["date"], row["time"], row["id"]))
    return rows


def _unscheduled_ddl_summary(workspace: Workspace, *,
                             now: datetime | None = None,
                             include_archived: bool = False
                             ) -> dict[str, int]:
    """统计待处理且未明确排期或待确认的 DDL（排除 kind=notice）。"""
    path = workspace.root / "ddls.json"
    if not path.is_file():
        return {"total": 0, "unconfirmed": 0, "unscheduled": 0}
    keep = _grid_semester_keep(workspace)
    moment = now or datetime.now()
    hidden = None if include_archived else _archive_hidden(workspace, moment)
    unconfirmed = 0
    unscheduled = 0
    total = 0
    for item in load_items(path):
        status = str(item.status or "").strip().lower()
        if status in ("completed", "dropped", "cancelled", "archived",
                      "deleted", "pending_confirm", "ignored"):
            continue
        if str(getattr(item, "kind", "") or "").strip().lower() == "notice":
            continue
        if hidden is not None and hidden(item):
            continue
        title = str(item.title or "")
        if any(marker in title for marker in DDL_TEST_MARKERS):
            continue
        if not keep(item.course, getattr(item, "semester", "")):
            continue
        is_unconfirmed = getattr(item, "due_confirmed", None) is False
        prec = str(getattr(item, "time_precision", "") or "").strip().lower()
        due_ok = False
        try:
            parse_due(item.due)
            due_ok = True
        except PlannerError:
            due_ok = False
        is_unscheduled = (not due_ok) or prec in ("unscheduled", "tbd",
                                                  "fallback")
        if is_unconfirmed:
            unconfirmed += 1
        if is_unscheduled:
            unscheduled += 1
        if is_unconfirmed or is_unscheduled:
            total += 1
    return {
        "total": total,
        "unconfirmed": unconfirmed,
        "unscheduled": unscheduled,
    }


def _calendar_exam_rows(workspace: Workspace) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for binding in workspace.courses:
        meta_path = workspace.paths(binding.course_slug)["course_meta"]
        meta = _read_json(meta_path, {})
        exam = meta.get("exam") if isinstance(meta, dict) \
            and isinstance(meta.get("exam"), dict) else {}
        if not exam:
            exam = binding.exam if isinstance(binding.exam, dict) else {}
        raw_date = str(exam.get("date") or "").strip()
        if not raw_date:
            continue
        try:
            day = datetime.strptime(raw_date[:10], "%Y-%m-%d")
        except ValueError:
            continue
        name = str(meta.get("display_name") or binding.display_name
                   or binding.course_slug)
        rows.append({
            "slug": binding.course_slug,
            "name": name,
            "date": day.date().isoformat(),
            "kind": str(exam.get("kind") or "final"),
        })
    rows.sort(key=lambda row: (row["date"], row["slug"]))
    return rows


def _course_block(entry: dict[str, Any], week_no: int | None
                  ) -> dict[str, Any]:
    weeks = [int(w) for w in entry.get("weeks") or []]
    return {
        "id": str(entry.get("id") or ""),
        "title": str(entry.get("title") or "课程"),
        "space_id": str(entry.get("space_id") or ""),
        "start_time": str(entry.get("start_time") or ""),
        "end_time": str(entry.get("end_time") or ""),
        "location": str(entry.get("location") or ""),
        "weeks_text": timetable_mod.weeks_to_text(weeks),
        "weeks": weeks,
        "in_week": bool(week_no is not None and week_no in weeks),
        "color_key": str(entry.get("space_id") or entry.get("title") or ""),
        "note": str(entry.get("note") or ""),
    }


def _group_by_date(rows: list[dict[str, Any]]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(str(row.get("date") or ""), []).append(row)
    return grouped


def _expand_ddl_days(rows: list[dict[str, Any]]
                     ) -> dict[str, list[dict[str, Any]]]:
    """把带起止区间的待办展开到其覆盖的每一天，并给出当日起止时段。"""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        start_date = str(row.get("start_date") or "").strip()
        due_date = str(row.get("date") or "").strip()
        if not start_date or not due_date or start_date == due_date:
            grouped.setdefault(due_date, []).append(row)
            continue
        try:
            first = datetime.strptime(start_date, "%Y-%m-%d").date()
            last = datetime.strptime(due_date, "%Y-%m-%d").date()
        except ValueError:
            grouped.setdefault(due_date, []).append(row)
            continue
        if last < first or (last - first).days > 62:
            grouped.setdefault(due_date, []).append(row)
            continue
        timed = bool(row.get("day_start") and row.get("day_end"))
        cursor = first
        while cursor <= last:
            entry = dict(row)
            if timed:
                entry["day_start"] = (str(row["day_start"]) if cursor == first
                                      else "00:00")
                entry["day_end"] = (str(row["day_end"]) if cursor == last
                                    else "24:00")
            grouped.setdefault(cursor.isoformat(), []).append(entry)
            cursor += timedelta(days=1)
    return grouped


def _parse_month(value: Any) -> tuple[int, int] | None:
    match = re.match(r"^\s*(\d{4})-(\d{1,2})\s*$", str(value or ""))
    if not match:
        return None
    year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12:
        return None
    return year, month


def build_grid(workspace: Workspace, *, now: datetime | None = None,
               view: str = "week", week: Any = None,
               month: Any = None, date: Any = None,
               include_archived: bool = False,
               include_completed: bool = False) -> dict[str, Any]:
    """教学周推算 + 周 / 月可视化数据聚合（课程、待办、考试）。

    * 第 1 教学周从学期 ``start_date`` 当天（周一）开始；
    * 周视图默认定位当前教学周，按条目 ``weeks`` 过滤生效课程，
      非本周课程以 ``in_week: false`` 返回供前端「置灰预览」；
    * 月视图按自然月展开，逐日给出课程 / 待办 / 考试与计数角标；
    * 未配置开学日期时以今天所在自然周 / 自然月降级展示 DDL 与考试。
    """
    moment = now or datetime.now()
    today = moment.date()
    semester_id = workspace.semester_id
    entry = workspace.semester_entry(semester_id)
    start = timetable_mod.parse_start_date(
        workspace.semester_start_date(semester_id))
    entries = timetable_mod.entries_for(workspace.root, semester_id)
    current_week = (timetable_mod.teaching_week_of(start, today)
                    if start is not None else None)
    warnings: list[str] = []
    if start is None:
        warnings.append("当前学期未配置开学日期：课程无法展开，"
                        "仅展示待办与考试。")
    ddls = _calendar_ddl_rows(workspace, now=moment,
                              include_archived=include_archived,
                              include_completed=include_completed)
    exams = _calendar_exam_rows(workspace)
    ddl_by_date = _expand_ddl_days(ddls)
    exam_by_date = _group_by_date(exams)
    unscheduled_summary = _unscheduled_ddl_summary(
        workspace, now=moment, include_archived=include_archived)
    view = "month" if str(view or "").strip().lower() == "month" else "week"

    def day_row(day: Any, week_no: int | None,
                *, include_preview: bool) -> dict[str, Any]:
        iso = day.isoformat()
        blocks = []
        # 未配置开学日期时无法换算教学周，课程整体不展开。
        for row in (entries if week_no is not None else []):
            if int(row.get("weekday") or 0) != day.isoweekday():
                continue
            block = _course_block(row, week_no)
            if not block["in_week"] and not include_preview:
                continue
            blocks.append(block)
        blocks.sort(key=lambda item: (item["start_time"], item["id"]))
        return {
            "date": iso,
            "weekday": day.isoweekday(),
            "weekday_label": timetable_mod.WEEKDAY_CN[day.isoweekday() - 1],
            "teaching_week": week_no,
            "is_today": day == today,
            "courses": blocks,
            "ddls": ddl_by_date.get(iso, []),
            "exams": exam_by_date.get(iso, []),
        }

    payload: dict[str, Any] = {
        "ok": True,
        "semester": semester_id,
        "semester_name": str(entry.get("display_name") or semester_id),
        "start_date": start.isoformat() if start else "",
        "today": today.isoformat(),
        "now": moment.strftime("%H:%M"),
        "now_week": current_week,
        "view": view,
        "warnings": warnings,
        "unscheduled_summary": unscheduled_summary,
        "include_completed": bool(include_completed),
        "week": None,
        "month": None,
    }

    if view == "week":
        requested = None
        try:
            requested = int(week)
        except (TypeError, ValueError):
            requested = None
        target_date = None
        date_text = str(date or "").strip()[:10]
        if date_text:
            try:
                target_date = datetime.fromisoformat(date_text).date()
            except ValueError:
                target_date = None
        if start is None:
            ref = target_date or today
            anchor = ref - timedelta(days=ref.isoweekday() - 1)
            number = None
        else:
            if requested is None and target_date is not None:
                requested = ((target_date - start).days // 7) + 1
            if requested is None:
                requested = current_week if (current_week or 0) >= 1 else 1
            number = max(1, min(GRID_MAX_WEEK, int(requested)))
            anchor = timetable_mod.monday_of_week(start, number)
        days = []
        for offset in range(7):
            day = anchor + timedelta(days=offset)
            week_no = (timetable_mod.teaching_week_of(start, day)
                       if start is not None else None)
            days.append(day_row(day, week_no, include_preview=True))
        payload["week"] = {
            "number": number,
            "monday": anchor.isoformat(),
            "sunday": (anchor + timedelta(days=6)).isoformat(),
            "is_current": bool(number is not None and current_week == number),
            "days": days,
        }
        return payload

    parsed = _parse_month(month)
    year, month_no = parsed if parsed else (today.year, today.month)
    first = datetime(year, month_no, 1).date()
    if month_no == 12:
        following = datetime(year + 1, 1, 1).date()
    else:
        following = datetime(year, month_no + 1, 1).date()
    days = []
    cursor = first
    while cursor < following:
        week_no = (timetable_mod.teaching_week_of(start, cursor)
                   if start is not None else None)
        row = day_row(cursor, week_no, include_preview=False)
        row["course_count"] = len(row["courses"])
        row["ddl_count"] = len(row["ddls"])
        row["exam_count"] = len(row["exams"])
        days.append(row)
        cursor += timedelta(days=1)
    payload["month"] = {
        "year": year,
        "month": month_no,
        "label": f"{year}年{month_no}月",
        "first_weekday": first.isoweekday(),
        "is_current": (year, month_no) == (today.year, today.month),
        "days": days,
    }
    return payload


def get_grid(workspace: Workspace, payload: dict[str, Any] | None = None,
             query: dict[str, Any] | None = None) -> dict[str, Any]:
    query = query or {}

    def first(name: str) -> Any:
        values = query.get(name) or [""]
        return values[0] if isinstance(values, list) else values

    include_archived = str(first("include_archived") or "").strip().lower() in (
        "1", "true", "yes", "on")
    include_completed = str(first("include_completed") or "").strip().lower() in (
        "1", "true", "yes", "on")
    return build_grid(workspace, view=first("view"), week=first("week"),
                      month=first("month"), date=first("date"),
                      include_archived=include_archived,
                      include_completed=include_completed)


# ------------------------------------------------------------ Gist 推送 ----
def _fingerprint(content: str) -> str:
    stable = "\n".join(line for line in content.splitlines()
                       if not line.startswith("DTSTAMP:"))
    return hashlib.sha256(stable.encode("utf-8")).hexdigest()


def _gist_token(config: dict[str, Any]) -> tuple[str, str]:
    for name in TOKEN_ENVS:
        token = os.environ.get(name, "").strip()
        if token:
            return token, "env"
    token = str(((config.get("gist") or {}).get("token")) or "").strip()
    return (token, "config") if token else ("", "")


def _default_poster(url: str, payload: dict, headers: dict,
                    timeout: int) -> tuple[int, str]:
    request = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"User-Agent": "FolioForge-CalendarSync/1.0",
                 "Content-Type": "application/json", **headers},
        method="PATCH")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            # Gist 响应会把文件正文一起返回；读满 200KB，确保 owner 字段不被截断。
            return response.status, response.read(200_000).decode(
                "utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = exc.read(2000).decode("utf-8", "replace") if exc.fp else ""
        return exc.code, body


def _push_gist(config: dict[str, Any], state: dict[str, Any],
               files: dict[str, str], fingerprint: str, *, force: bool,
               poster: Poster | None) -> dict[str, Any]:
    gist = config.get("gist") or {}
    if not gist.get("enabled"):
        return {"status": "disabled"}
    gist_id = str(gist.get("gist_id") or "").strip()
    if not GIST_ID_RE.match(gist_id):
        return {"status": "missing_gist_id",
                "note": "请填写 Gist ID（一个仅含 gist 权限的私有 Gist）。"}
    token, token_source = _gist_token(config)
    if not token:
        return {"status": "missing_token",
                "note": "请在配置面板填写 Gist Token，或设置环境变量。"}
    previous = state.get("gist") or {}
    if not force and state.get("fingerprint") == fingerprint \
            and previous.get("gist_id") == gist_id:
        return {"status": "unchanged", "gist_id": gist_id,
                "owner": previous.get("owner") or "",
                "filename": previous.get("filename") or gist.get("filename"),
                "filenames": list(files)}
    payload = {"files": {name: {"content": text}
                         for name, text in files.items()}}
    headers = {"Authorization": f"Bearer {token}",
               "Accept": "application/vnd.github+json"}
    try:
        status, body = (poster or _default_poster)(
            f"{GIST_API}/{gist_id}", payload, headers, 15)
    except Exception as exc:  # noqa: BLE001 - 推送失败不阻断本地文件
        return {"status": "error",
                "error": f"{type(exc).__name__}: {exc}"[:200],
                "gist_id": gist_id}
    if not 200 <= int(status) < 300:
        return {"status": "error", "http_status": int(status),
                "gist_id": gist_id,
                "error": f"HTTP {int(status)}"}
    owner = ""
    try:
        data = json.loads(body) if body else {}
        owner = str(((data.get("owner") or {}).get("login")) or "")
    except (json.JSONDecodeError, AttributeError):
        owner = ""
    if not owner and body:
        match = re.search(r'"owner"\s*:\s*\{[^{}]*?"login"\s*:\s*"([^"]+)"',
                          body)
        owner = match.group(1) if match else ""
    if not owner:
        owner = str((gist.get("owner") or "")).strip()
    return {"status": "ok", "http_status": int(status), "gist_id": gist_id,
            "filename": next(iter(files), ""), "filenames": list(files),
            "owner": owner, "token_source": token_source}


# ------------------------------------------------------------ 同步主流程 ----
_HOST_APIS: dict[str, Any] = {}


def _report_health(root: Path, status: str, summary: str,
                   metrics: dict[str, Any]) -> None:
    api = _HOST_APIS.get(str(root))
    if api is None:
        try:
            from src.plugins.health import HostApi
            api = HostApi(root, PLUGIN_ID)
        except Exception:  # noqa: BLE001 - 健康上报可选
            return
    try:
        api.report_health("calendar_sync.sync", status, summary, metrics)
    except Exception:  # noqa: BLE001 - 健康上报失败不影响同步
        pass


def sync_now(workspace: Workspace, *, force: bool = False,
             reason: str = "manual", now: datetime | None = None,
             poster: Poster | None = None, push: bool = True
             ) -> dict[str, Any]:
    """重建本地 .ics；按需推送 Gist；持久化状态与健康心跳。

    合并单源（默认）：课表 + 已确认 DDL + 考试写进同一个 ``schedule.ics``，
    老订阅链接无需更换即可看到全部内容；分源：主日历只含 DDL / 考试，
    周期课表另写 ``timetable.ics``，同一个 Gist 一次 PATCH 两个文件。
    """
    root = Path(workspace.root)
    config = ensure_config(root)
    moment = now or datetime.now().astimezone()
    events = config.get("events") or {}
    mode = str(events.get("calendar_mode") or "merged")
    main_filename = str((config.get("gist") or {}).get("filename")
                        or DEFAULT_FILENAME)
    target = ics_path(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []
    if mode == "split":
        main = build_ics(workspace, config, now=moment, sources="ddl")
        tt = build_ics(workspace, config, now=moment, sources="timetable")
        files = {main_filename: main["content"],
                 DEFAULT_TIMETABLE_FILENAME: tt["content"]}
        fingerprint = _fingerprint(
            main["content"] + "\r\n--split--\r\n" + tt["content"])
        counts = {"ddl": main["counts"]["ddl"],
                  "exams": main["counts"]["exams"],
                  "timetable": tt["counts"]["timetable"]}
        warnings = main["warnings"] + tt["warnings"]
        atomic_write_text(target, main["content"])
        atomic_write_text(timetable_ics_path(root), tt["content"])
    else:
        built = build_ics(workspace, config, now=moment, sources="all")
        files = {main_filename: built["content"]}
        fingerprint = _fingerprint(built["content"])
        counts = built["counts"]
        warnings = built["warnings"]
        atomic_write_text(target, built["content"])

    state = load_state(root)
    previous_gist = state.get("gist") or {}
    if push:
        gist_result = _push_gist(config, state, files, fingerprint,
                                 force=force, poster=poster)
    else:
        gist_result = {"status": "skipped"}
    push_status = str(gist_result.get("status") or "")
    error = ""
    if push and push_status in ("error", "missing_gist_id", "missing_token"):
        status = "error"
        error = str(gist_result.get("error")
                    or gist_result.get("note") or push_status)
    else:
        status = "ok"

    gist_state = {
        "gist_id": str(gist_result.get("gist_id")
                       or previous_gist.get("gist_id") or ""),
        "filename": str(gist_result.get("filename")
                        or previous_gist.get("filename")
                        or main_filename),
        "owner": str(gist_result.get("owner")
                     or previous_gist.get("owner") or ""),
        "pushed_at": (_stamp(moment) if push_status in ("ok", "unchanged")
                      else str(previous_gist.get("pushed_at") or "")),
        "status": push_status,
    }
    new_state = {
        "last_sync_at": _stamp(moment),
        "last_reason": str(reason),
        "last_status": status,
        "last_error": error,
        "fingerprint": fingerprint,
        "counts": counts,
        "mode": mode,
        "gist": gist_state,
    }
    save_state(root, new_state)

    counts_text = (f"待办 {counts['ddl']} 条 / 考试 {counts['exams']} 场 / "
                   f"课表 {counts['timetable']} 节")
    if not push:
        health_status = "healthy"
        summary = f"已生成订阅文件：{counts_text}（未推送外部目标）。"
    elif status == "ok":
        health_status = "healthy"
        if push_status in ("disabled", "skipped"):
            summary = f"本地订阅已更新：{counts_text}（Gist 推送未启用）。"
        else:
            summary = f"Gist 同步成功：{counts_text}。"
    else:
        health_status = "degraded"
        summary = "Gist 推送失败：" + (error or "未知错误")
    _report_health(root, health_status, summary, {
        "ddl_events": counts["ddl"], "exam_events": counts["exams"],
        "timetable_events": counts["timetable"],
        "gist_status": push_status or "skipped", "mode": mode})
    return {
        "ok": status == "ok",
        "status": status,
        "reason": reason,
        "error": error,
        "mode": mode,
        "counts": counts,
        "warnings": warnings,
        "gist": gist_result,
        "synced_at": _stamp(moment),
    }


# ------------------------------------------------------ 事件驱动自动同步 ----
_TIMERS: dict[str, threading.Timer] = {}
_TIMER_LOCK = threading.Lock()


def _debounce_seconds() -> float:
    try:
        value = float(os.environ.get(EVENT_DEBOUNCE_ENV, "") or 1.5)
    except ValueError:
        value = 1.5
    return max(0.0, min(30.0, value))


def schedule_sync(root: str | Path, *, reason: str = "event",
                  delay: float | None = None) -> None:
    wait = _debounce_seconds() if delay is None else max(0.0, float(delay))
    key = str(Path(root).resolve())

    def fire() -> None:
        with _TIMER_LOCK:
            _TIMERS.pop(key, None)
        try:
            workspace = Workspace.open(Path(key))
            sync_now(workspace, reason=reason)
        except Exception:  # noqa: BLE001 - 后台同步失败由健康探针体现
            pass

    with _TIMER_LOCK:
        timer = _TIMERS.pop(key, None)
        if timer is not None:
            timer.cancel()
        timer = threading.Timer(wait, fire)
        timer.daemon = True
        _TIMERS[key] = timer
        timer.start()


def on_host_event(context: dict, event: str,
                  payload: dict[str, Any] | None = None) -> None:
    if str(event or "") not in SYNC_EVENTS:
        return
    root = str(context.get("workspace_root") or "").strip()
    if not root:
        return
    schedule_sync(root, reason=str(event))


# ------------------------------------------------------------ 生命周期 ----
def on_load(context: dict) -> None:
    root = str(context.get("workspace_root") or "")
    if root:
        _HOST_APIS[root] = context.get("host_api")
        try:
            ensure_config(root)
        except OSError:
            pass


def on_enable(context: dict) -> None:
    root = str(context.get("workspace_root") or "")
    if not root:
        return
    try:
        workspace = Workspace.open(Path(root))
        sync_now(workspace, reason="enable", push=False)
    except Exception:  # noqa: BLE001 - 启用时生成失败不阻止插件启用
        pass


def on_disable(context: dict) -> None:
    """停用只取消待执行的定时器，绝不清删订阅文件与配置。"""
    key = str(Path(str(context.get("workspace_root") or "")).resolve())
    with _TIMER_LOCK:
        timer = _TIMERS.pop(key, None)
        if timer is not None:
            timer.cancel()


def settings_entry(context: dict | None = None) -> dict[str, Any]:
    return {"id": "calendar_sync.settings"}


# ------------------------------------------------------------ 健康探针 ----
def health_calendar_sync(workspace: Workspace) -> dict[str, Any]:
    root = Path(workspace.root)
    try:
        config = ensure_config(root)
    except OSError as exc:
        return {"status": "error",
                "summary": f"配置目录不可写：{exc}"}
    state = load_state(root)
    gist_enabled = bool((config.get("gist") or {}).get("enabled"))
    webcal_enabled = bool((config.get("webcal") or {}).get("enabled"))
    counts = state.get("counts") or {}
    metrics = {
        "gist_enabled": gist_enabled,
        "webcal_enabled": webcal_enabled,
        "ddl_events": counts.get("ddl", 0),
        "exam_events": counts.get("exams", 0),
        "timetable_events": counts.get("timetable", 0),
        "mode": state.get("mode") or "",
        "last_sync_at": state.get("last_sync_at") or "",
    }
    if not gist_enabled and not webcal_enabled:
        return {"status": "healthy",
                "summary": "日历同步按需待命：暂未启用任何输出目标。",
                "metrics": metrics}
    if state.get("last_status") == "error":
        return {"status": "degraded",
                "summary": "最近同步失败：" + (state.get("last_error") or
                                              "未知错误")[:160],
                "metrics": metrics}
    last = str(state.get("last_sync_at") or "")
    if last:
        friendly = last[:16].replace("T", " ")
        return {"status": "healthy",
                "summary": (f"最近同步 {friendly}：待办 {counts.get('ddl', 0)} "
                            f"条 / 考试 {counts.get('exams', 0)} 场 / "
                            f"课表 {counts.get('timetable', 0)} 节。"),
                "metrics": metrics}
    return {"status": "healthy",
            "summary": "日历同步已就绪：尚未生成订阅文件，将按需生成。",
            "metrics": metrics}


# ------------------------------------------------------------ HTTP 接口 ----
def _public_state(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "last_sync_at": state.get("last_sync_at") or "",
        "last_reason": state.get("last_reason") or "",
        "last_status": state.get("last_status") or "",
        "last_error": state.get("last_error") or "",
        "mode": state.get("mode") or "",
        "counts": state.get("counts") or {"ddl": 0, "exams": 0,
                                          "timetable": 0},
        "gist": state.get("gist") or {},
    }


def _gist_raw_url(owner: str, gist_id: str, filename: str) -> str:
    if not (owner and gist_id and filename):
        return ""
    return ("https://gist.githubusercontent.com/"
            f"{owner}/{gist_id}/raw/{filename}")


def _links(config: dict[str, Any], state: dict[str, Any]
           ) -> dict[str, str]:
    gist = config.get("gist") or {}
    owner = str((state.get("gist") or {}).get("owner")
                or gist.get("owner") or "")
    filename = str(gist.get("filename") or DEFAULT_FILENAME)
    gist_id = str(gist.get("gist_id") or "")
    mode = str((config.get("events") or {}).get("calendar_mode") or "merged")
    https_url = _gist_raw_url(owner, gist_id, filename)
    timetable_url = _gist_raw_url(owner, gist_id, DEFAULT_TIMETABLE_FILENAME)
    token = str((config.get("webcal") or {}).get("token") or "")
    local_feed = ("/api/plugins/calendar_sync/feed.ics?token=" + token
                  if token else "")
    return {
        "mode": mode,
        "gist_https": https_url,
        "gist_webcal": ("webcal://" + https_url[len("https://"):]
                        if https_url else ""),
        "timetable_gist_https": timetable_url if mode == "split" else "",
        "timetable_gist_webcal": ("webcal://" + timetable_url[len("https://"):]
                                  if timetable_url and mode == "split" else ""),
        "local_feed": local_feed,
        "local_feed_ddl": local_feed + "&source=ddl" if local_feed else "",
        "local_feed_timetable": (local_feed + "&source=timetable"
                                 if local_feed else ""),
        "download": "/api/plugins/calendar_sync/calendar.ics",
        "download_timetable":
            "/api/plugins/calendar_sync/calendar.ics?source=timetable",
    }


def _config_payload(workspace: Workspace) -> dict[str, Any]:
    root = Path(workspace.root)
    config = ensure_config(root)
    state = load_state(root)
    token, token_source = _gist_token(config)
    gist = config.get("gist") or {}
    return {
        "ok": True,
        "config": {
            "gist": {
                "enabled": bool(gist.get("enabled")),
                "gist_id": str(gist.get("gist_id") or ""),
                "filename": str(gist.get("filename") or DEFAULT_FILENAME),
                "owner": str(gist.get("owner") or ""),
                "token_set": bool(token),
                "token_source": token_source,
            },
            "webcal": {
                "enabled": bool((config.get("webcal") or {}).get("enabled")),
                "token": str((config.get("webcal") or {}).get("token") or ""),
            },
            "events": dict(config.get("events") or {}),
        },
        "links": _links(config, state),
        "state": _public_state(state),
        "generated_at": _stamp(),
    }


def _coerce_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def post_config(workspace: Workspace, payload: dict[str, Any] | None = None,
                query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload if isinstance(payload, dict) else {}
    root = Path(workspace.root)
    path = config_path(root)
    with FileLock(str(path) + ".lock", tag="calendar-sync-config",
                  timeout=10.0):
        config = normalize_config(_read_json(path, None))
        gist_in = payload.get("gist") if isinstance(payload.get("gist"),
                                                    dict) else {}
        if "enabled" in gist_in:
            config["gist"]["enabled"] = bool(gist_in.get("enabled"))
        if "gist_id" in gist_in:
            gist_id = str(gist_in.get("gist_id") or "").strip()
            if gist_id and not GIST_ID_RE.match(gist_id):
                raise ValueError(
                    "Gist ID 格式不正确（应为 6-64 位字母数字）。")
            config["gist"]["gist_id"] = gist_id
        if "filename" in gist_in:
            filename = str(gist_in.get("filename") or "").strip()
            if not FILENAME_RE.match(filename):
                raise ValueError("文件名需形如 schedule.ics（仅字母数字 . _ -）。")
            config["gist"]["filename"] = filename
        if payload.get("clear_gist_token"):
            config["gist"]["token"] = ""
        token_in = str(gist_in.get("token") or "").strip()
        if token_in:
            config["gist"]["token"] = token_in
        if "owner" in gist_in:
            config["gist"]["owner"] = str(
                gist_in.get("owner") or "").strip()[:64]
        webcal_in = payload.get("webcal") if isinstance(payload.get("webcal"),
                                                        dict) else {}
        if "enabled" in webcal_in:
            config["webcal"]["enabled"] = bool(webcal_in.get("enabled"))
        events_in = payload.get("events") if isinstance(payload.get("events"),
                                                        dict) else {}
        if events_in:
            scope = str(events_in.get("scope")
                        or config["events"]["scope"]).strip().lower()
            if scope not in ("active", "all"):
                raise ValueError("事件范围只支持 active / all。")
            config["events"]["scope"] = scope
            tzid = str(events_in.get("timezone")
                       or config["events"]["timezone"]).strip()
            if not TZID_RE.match(tzid):
                raise ValueError("时区格式不正确（例如 Asia/Shanghai）。")
            config["events"]["timezone"] = tzid
            config["events"]["utc_offset_minutes"] = _coerce_int(
                events_in.get("utc_offset_minutes"),
                config["events"]["utc_offset_minutes"], -720, 840)
            config["events"]["alarm_minutes"] = _coerce_int(
                events_in.get("alarm_minutes"),
                config["events"]["alarm_minutes"], 0, 7 * 24 * 60)
            if "include_exams" in events_in:
                config["events"]["include_exams"] = bool(
                    events_in.get("include_exams"))
            if "include_timetable" in events_in:
                config["events"]["include_timetable"] = bool(
                    events_in.get("include_timetable"))
            if "calendar_mode" in events_in:
                mode = str(events_in.get("calendar_mode") or "").strip().lower()
                if mode not in ("merged", "split"):
                    raise ValueError("日历模式只支持 merged / split。")
                config["events"]["calendar_mode"] = mode
        _write_config(path, config)
    return _config_payload(workspace)


def post_sync(workspace: Workspace, payload: dict[str, Any] | None = None,
              query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload if isinstance(payload, dict) else {}
    result = sync_now(workspace, force=bool(payload.get("force", True)),
                      reason="manual")
    view = _config_payload(workspace)
    view["sync"] = result
    return view


def post_reset_token(workspace: Workspace,
                     payload: dict[str, Any] | None = None,
                     query: dict[str, Any] | None = None) -> dict[str, Any]:
    root = Path(workspace.root)
    path = config_path(root)
    with FileLock(str(path) + ".lock", tag="calendar-sync-config",
                  timeout=10.0):
        config = normalize_config(_read_json(path, None))
        config["webcal"]["token"] = secrets.token_urlsafe(24)
        _write_config(path, config)
    return _config_payload(workspace)


def get_config(workspace: Workspace, payload: dict[str, Any] | None = None,
               query: dict[str, Any] | None = None) -> dict[str, Any]:
    return _config_payload(workspace)


def _resolve_sources(config: dict[str, Any], query: dict[str, Any] | None
                     ) -> tuple[str, str]:
    """返回 (sources, 输出文件名)。

    ``?source=ddl`` / ``?source=timetable`` 显式选择；缺省按 calendar_mode：
    合并单源输出全部事件，分源模式主文件只含 DDL / 考试。
    """
    wanted = str(((query or {}).get("source") or [""])[0]).strip().lower()
    main_filename = str((config.get("gist") or {}).get("filename")
                        or DEFAULT_FILENAME)
    if wanted == "timetable":
        return "timetable", DEFAULT_TIMETABLE_FILENAME
    if wanted == "ddl":
        return "ddl", main_filename
    mode = str((config.get("events") or {}).get("calendar_mode") or "merged")
    return ("ddl" if mode == "split" else "all"), main_filename


def get_calendar(workspace: Workspace, payload: dict[str, Any] | None = None,
                 query: dict[str, Any] | None = None) -> dict[str, Any]:
    config = ensure_config(workspace.root)
    sources, filename = _resolve_sources(config, query)
    built = build_ics(workspace, config, sources=sources)
    return {
        "status": 200,
        "content_type": "text/calendar; charset=utf-8",
        "headers": {"Content-Disposition":
                    f'attachment; filename="{filename}"'},
        "body": built["content"],
    }


def get_feed(workspace: Workspace, payload: dict[str, Any] | None = None,
             query: dict[str, Any] | None = None) -> dict[str, Any]:
    config = ensure_config(workspace.root)
    if not bool((config.get("webcal") or {}).get("enabled")):
        return {"status": 404,
                "content_type": "text/plain; charset=utf-8",
                "body": "calendar feed disabled\n"}
    supplied = str(((query or {}).get("token") or [""])[0]).strip()
    expected = str((config.get("webcal") or {}).get("token") or "")
    if not expected or not supplied \
            or not secrets.compare_digest(supplied, expected):
        return {"status": 403,
                "content_type": "text/plain; charset=utf-8",
                "body": "forbidden\n"}
    sources, filename = _resolve_sources(config, query)
    built = build_ics(workspace, config, sources=sources)
    return {
        "status": 200,
        "content_type": "text/calendar; charset=utf-8",
        "headers": {"Content-Disposition":
                    f'inline; filename="{filename}"'},
        "body": built["content"],
    }
