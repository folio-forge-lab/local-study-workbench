# -*- coding: utf-8 -*-
"""Calendar Sync：跨平台日历订阅与同步。

三种输出模式：

1. **GitHub Secret Gist（推荐）**：PATCH 一个仅含 ``gist`` 权限的 Token
   与 Gist ID，公网 / 手机 / 桌面客户端都能订阅；
2. **本地 Tokenized WebCal**：``/api/plugins/calendar_sync/feed.ics?token=``
   只读订阅源，局域网 / 组网设备可用，无需任何外部云服务；
3. **单次 .ics 下载**：``/api/plugins/calendar_sync/calendar.ics``。

事件驱动：宿主在 DDL 新增 / 修改 / 完成 / 删除后广播
``ddl.added`` 等事件；插件带防抖地重建本地 ``.ics``，并在已启用 Gist
目标时自动推送。凭证只写入 ``<工作区>/plugin_data/calendar_sync/``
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
from src.common.workspace import Workspace
from src.planner.ddl import PlannerError, load_items, parse_due
from src.planner.ics import escape_text, fold_line

PLUGIN_ID = "calendar_sync"
SCHEMA_VERSION = "1.0"
DATA_REL = Path("plugin_data") / PLUGIN_ID
CONFIG_FILE = DATA_REL / "config.json"
STATE_FILE = DATA_REL / "state.json"
ICS_FILE = DATA_REL / "schedule.ics"
DEFAULT_FILENAME = "schedule.ics"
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


# ------------------------------------------------------------ 配置读写 ----
def _blank_config() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": "",
        "gist": {"enabled": False, "gist_id": "",
                 "filename": DEFAULT_FILENAME, "token": ""},
        "webcal": {"enabled": True, "token": ""},
        "events": {"scope": "active", "timezone": DEFAULT_TZID,
                   "utc_offset_minutes": DEFAULT_OFFSET_MIN,
                   "alarm_minutes": DEFAULT_ALARM_MIN,
                   "include_exams": True},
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
        "fingerprint": str(raw.get("fingerprint") or ""),
        "counts": {"ddl": int(counts.get("ddl") or 0),
                   "exams": int(counts.get("exams") or 0)},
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


def _ddl_rows(workspace: Workspace, scope: str) -> list[Any]:
    path = workspace.root / "ddls.json"
    if not path.is_file():
        return []
    items = load_items(path)
    active = workspace.active_semester or workspace.semester_id
    mapping = {
        binding.course_slug: (str(binding.semester or "").strip() or active)
        for binding in workspace.all_courses
    }
    rows = []
    for item in items:
        if item.status != "pending":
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
    if ":" in str(item.due).strip():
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
                 alarm_min: int, warnings: list[str]) -> list[str]:
    lines: list[str] = []
    for binding in workspace.courses:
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


def build_ics(workspace: Workspace, config: dict[str, Any], *,
              now: datetime | None = None) -> dict[str, Any]:
    """生成 RFC 5545 日历：标准 VTIMEZONE、提前提醒 VALARM、CRLF 折行。"""
    moment = now or datetime.now().astimezone()
    events = config.get("events") or {}
    tzid = str(events.get("timezone") or DEFAULT_TZID)
    fallback = int(events.get("utc_offset_minutes") or DEFAULT_OFFSET_MIN)
    alarm_min = int(events.get("alarm_minutes", DEFAULT_ALARM_MIN))
    offset, tzname = _tz_context(tzid, fallback, moment)
    stamp = _utc_stamp(moment)
    warnings: list[str] = []

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]
    lines += _emit("X-WR-CALNAME", "FolioForge 日历订阅")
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
    for item in _ddl_rows(workspace, str(events.get("scope") or "active")):
        event = _ddl_event(item, stamp, tzid=tzid, alarm_min=alarm_min,
                           warnings=warnings)
        if event:
            lines.extend(event)
            ddl_count += 1
    exam_lines: list[str] = []
    if events.get("include_exams", True):
        exam_lines = _exam_events(workspace, stamp, alarm_min=alarm_min,
                                  warnings=warnings)
    exam_count = exam_lines.count("BEGIN:VEVENT")
    lines.extend(exam_lines)
    lines.append("END:VCALENDAR")
    content = "\r\n".join(lines) + "\r\n"
    return {
        "content": content,
        "counts": {"ddl": ddl_count, "exams": exam_count},
        "warnings": warnings,
        "timezone": {"id": tzid, "offset_minutes": offset, "name": tzname},
    }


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
            return response.status, response.read(4000).decode(
                "utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = exc.read(2000).decode("utf-8", "replace") if exc.fp else ""
        return exc.code, body


def _push_gist(config: dict[str, Any], state: dict[str, Any], content: str,
               fingerprint: str, *, force: bool,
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
                "filename": previous.get("filename") or gist.get("filename")}
    filename = str(gist.get("filename") or DEFAULT_FILENAME)
    payload = {"files": {filename: {"content": content}}}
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
    return {"status": "ok", "http_status": int(status), "gist_id": gist_id,
            "filename": filename, "owner": owner,
            "token_source": token_source}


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
    """重建本地 .ics；按需推送 Gist；持久化状态与健康心跳。"""
    root = Path(workspace.root)
    config = ensure_config(root)
    moment = now or datetime.now().astimezone()
    built = build_ics(workspace, config, now=moment)
    content = built["content"]
    fingerprint = _fingerprint(content)
    target = ics_path(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(target, content)

    state = load_state(root)
    previous_gist = state.get("gist") or {}
    if push:
        gist_result = _push_gist(config, state, content, fingerprint,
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
                        or (config.get("gist") or {}).get("filename") or ""),
        "owner": str(gist_result.get("owner")
                     or previous_gist.get("owner") or ""),
        "pushed_at": (_stamp(moment) if push_status in ("ok", "unchanged")
                      else str(previous_gist.get("pushed_at") or "")),
        "status": push_status,
    }
    counts = built["counts"]
    new_state = {
        "last_sync_at": _stamp(moment),
        "last_reason": str(reason),
        "last_status": status,
        "last_error": error,
        "fingerprint": fingerprint,
        "counts": counts,
        "gist": gist_state,
    }
    save_state(root, new_state)

    if not push:
        health_status = "healthy"
        summary = (f"已生成订阅文件：待办 {counts['ddl']} 条 / "
                   f"考试 {counts['exams']} 场（未推送外部目标）。")
    elif status == "ok":
        health_status = "healthy"
        if push_status in ("disabled", "skipped"):
            summary = (f"本地订阅已更新：待办 {counts['ddl']} 条 / "
                       f"考试 {counts['exams']} 场（Gist 推送未启用）。")
        else:
            summary = (f"Gist 同步成功：待办 {counts['ddl']} 条 / "
                       f"考试 {counts['exams']} 场。")
    else:
        health_status = "degraded"
        summary = "Gist 推送失败：" + (error or "未知错误")
    _report_health(root, health_status, summary, {
        "ddl_events": counts["ddl"], "exam_events": counts["exams"],
        "gist_status": push_status or "skipped"})
    return {
        "ok": status == "ok",
        "status": status,
        "reason": reason,
        "error": error,
        "counts": counts,
        "warnings": built["warnings"],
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
    if str(event or "") not in DDL_EVENTS:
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
                            f"条 / 考试 {counts.get('exams', 0)} 场。"),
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
        "counts": state.get("counts") or {"ddl": 0, "exams": 0},
        "gist": state.get("gist") or {},
    }


def _links(config: dict[str, Any], state: dict[str, Any]
           ) -> dict[str, str]:
    gist = config.get("gist") or {}
    owner = str((state.get("gist") or {}).get("owner") or "")
    filename = str(gist.get("filename") or DEFAULT_FILENAME)
    gist_id = str(gist.get("gist_id") or "")
    https_url = ""
    if gist_id and owner:
        https_url = ("https://gist.githubusercontent.com/"
                     f"{owner}/{gist_id}/raw/{filename}")
    token = str((config.get("webcal") or {}).get("token") or "")
    return {
        "gist_https": https_url,
        "gist_webcal": ("webcal://" + https_url[len("https://"):]
                        if https_url else ""),
        "local_feed": ("/api/plugins/calendar_sync/feed.ics?token=" + token
                       if token else ""),
        "download": "/api/plugins/calendar_sync/calendar.ics",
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


def get_calendar(workspace: Workspace, payload: dict[str, Any] | None = None,
                 query: dict[str, Any] | None = None) -> dict[str, Any]:
    config = ensure_config(workspace.root)
    built = build_ics(workspace, config)
    filename = str((config.get("gist") or {}).get("filename")
                   or DEFAULT_FILENAME)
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
    built = build_ics(workspace, config)
    return {
        "status": 200,
        "content_type": "text/calendar; charset=utf-8",
        "headers": {"Content-Disposition": 'inline; filename="schedule.ics"'},
        "body": built["content"],
    }
