# -*- coding: utf-8 -*-
"""学年校历：多学期契约、来源优先级与可选「照片转校历」解析钩子。

状态文件：

* ``state/academic_calendar.json``     校历本体（含来源与优先级）
* ``state/academic_calendar_hook.json`` 可选本地视觉 / OCR 钩子配置

照片导入有两种模式：配置了本地钩子时可直接识别图片；未配置时由前端
「复制提示词 → 粘贴 JSON → 生成预览」走通用模式。钩子只允许本机地址，
避免把工作台变成任意 URL 的转发器。
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock
from src.common.workspace import Workspace

CALENDAR_FILE = Path("state") / "academic_calendar.json"
HOOK_FILE = Path("state") / "academic_calendar_hook.json"
EXAMPLE_FILE = "academic_calendar.example.json"
SCHEMA_VERSION = "1.0"
SOURCE_PRIORITIES = {"sync": 10, "image": 60, "import": 90, "manual": 100}
PROTECTED_PRIORITY = 50
MAX_SEMESTERS = 8
MAX_EVENTS = 80
MAX_IMAGE_BYTES = 1600 * 1024
HOOK_TIMEOUT_SEC = 30.0
HOOK_ENV = "STUDY_WORKBENCH_CALENDAR_HOOK"
WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class CalendarError(ValueError):
    """校历数据不合法（消息可直接展示给用户）。"""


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


def _parse_day(value: Any) -> date | None:
    text = str(value or "").strip()
    if not DATE_RE.match(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _day_text(day: date) -> str:
    return f"{day.month}月{day.day}日"


def _day_with_weekday(day: date) -> str:
    return f"{_day_text(day)} {WEEKDAYS[day.weekday()]}"


def _range(raw: Any, default_label: str) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    start = _parse_day(raw.get("start") or raw.get("date")
                       or raw.get("start_date"))
    if start is None:
        return None
    end_raw = raw.get("end") or raw.get("end_date") or ""
    end = _parse_day(end_raw) if str(end_raw).strip() else None
    if end is not None and end < start:
        start, end = end, start
    return {
        "label": _clean(raw.get("label") or raw.get("name"), 40)
        or default_label,
        "start": start.isoformat(),
        "end": end.isoformat() if end else "",
    }


def _event_list(raw: Any, default_label: str, *,
                with_end: bool) -> list[dict[str, str]]:
    events: list[dict[str, str]] = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, str):
            item = {"date": item}
        event = _range(item, default_label)
        if event is None:
            continue
        if not with_end:
            event["end"] = event["start"]
        events.append(event)
        if len(events) >= MAX_EVENTS:
            break
    events.sort(key=lambda row: row["start"])
    return events


def _normalize_semester(raw: Any, index: int) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    start = _parse_day(raw.get("start_date") or raw.get("start"))
    if start is None:
        return None
    try:
        weeks = int(raw.get("teaching_weeks") or 16)
    except (TypeError, ValueError):
        weeks = 16
    weeks = max(1, min(30, weeks))
    end = _parse_day(raw.get("end_date")) or (
        start + timedelta(days=weeks * 7 - 1))
    if end < start:
        end = start + timedelta(days=weeks * 7 - 1)
    semester_id = _clean(raw.get("id"), 60) or (
        f"semester-{index + 1}-{start.year}")
    semester = {
        "id": semester_id,
        "name": _clean(raw.get("name"), 40) or f"第{index + 1}学期",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "teaching_weeks": weeks,
        "closures": _event_list(raw.get("closures"), "停课", with_end=True),
        "makeups": _event_list(raw.get("makeups"), "照常上课",
                               with_end=False),
        "exam_weeks": _range(raw.get("exam_weeks"), "考试周"),
        "vacation": _range(raw.get("vacation"), "假期"),
    }
    return semester


def normalize_calendar(raw: Any) -> dict[str, Any]:
    payload = raw if isinstance(raw, dict) else {}
    academic_year = _clean(payload.get("academic_year"), 20)
    title = _clean(payload.get("title"), 80)
    if not title:
        title = f"{academic_year} 学年校历" if academic_year else "学年校历"
    semesters: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(payload.get("semesters") or []):
        semester = _normalize_semester(item, index)
        if semester is None or semester["id"] in seen:
            continue
        seen.add(semester["id"])
        semesters.append(semester)
        if len(semesters) >= MAX_SEMESTERS:
            break
    semesters.sort(key=lambda row: row["start_date"])
    return {
        "schema_version": SCHEMA_VERSION,
        "academic_year": academic_year,
        "title": title,
        "semesters": semesters,
    }


# ------------------------------------------------------------ 读写与视图 ----
def calendar_path(workspace: Workspace) -> Path:
    return Path(workspace.root) / CALENDAR_FILE


def hook_path(workspace: Workspace) -> Path:
    return Path(workspace.root) / HOOK_FILE


def _example_calendar() -> dict[str, Any]:
    payload = _read_json(_plugin_dir() / EXAMPLE_FILE, None)
    if payload is None:
        raise CalendarError(f"插件缺少示例文件：{EXAMPLE_FILE}")
    return normalize_calendar(payload)


def load_calendar(workspace: Workspace) -> dict[str, Any]:
    path = calendar_path(workspace)
    payload = _read_json(path, None)
    if not isinstance(payload, dict):
        payload = _example_calendar()
        payload.update({"source": "example", "source_priority": 0,
                        "saved_at": _stamp()})
        _write_calendar(workspace, payload)
        return payload
    normalized = normalize_calendar(payload)
    normalized["source"] = _clean(payload.get("source"), 20) or "manual"
    try:
        normalized["source_priority"] = int(payload.get("source_priority")
                                            or 0)
    except (TypeError, ValueError):
        normalized["source_priority"] = 0
    normalized["saved_at"] = _clean(payload.get("saved_at"), 40)
    return normalized


def _write_calendar(workspace: Workspace, payload: dict[str, Any]) -> None:
    path = calendar_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="info-feed-calendar",
                  timeout=10.0):
        atomic_write_json(path, payload)


def save_calendar(workspace: Workspace, raw: Any, *, source: str = "manual",
                  source_priority: int | None = None,
                  force: bool = False,
                  now: datetime | None = None) -> dict[str, Any]:
    """保存校历；低优先级来源不得覆盖高优先级（自动同步防误覆盖）。"""
    payload = raw.get("calendar") if isinstance(raw, dict) else None
    payload = payload if isinstance(payload, dict) else raw
    normalized = normalize_calendar(payload)
    if not normalized["semesters"]:
        raise CalendarError("校历至少需要一个包含开学日期的学期。")
    source = _clean(source, 20).lower()
    if source not in SOURCE_PRIORITIES:
        source = "manual"
    priority = source_priority
    if priority is None:
        priority = SOURCE_PRIORITIES[source]
    priority = max(0, min(100, int(priority)))
    current = load_calendar(workspace)
    current_priority = int(current.get("source_priority") or 0)
    if current_priority > priority and not force:
        return {
            "ok": False,
            "code": "calendar_protected",
            "message": (f"现有校历来源优先级 {current_priority} 高于本次 "
                        f"{priority}，已拒绝自动覆盖；如确需替换请手动导入。"),
            "source": current.get("source") or "",
            "source_priority": current_priority,
        }
    normalized.update({
        "source": source,
        "source_priority": priority,
        "saved_at": _stamp(now),
    })
    _write_calendar(workspace, normalized)
    return {"ok": True, "calendar": normalized,
            "source": source, "source_priority": priority}


# ------------------------------------------------------------ 当前周计算 ----
def _phase_of(semester: dict[str, Any], day: date) -> dict[str, Any]:
    start = date.fromisoformat(semester["start_date"])
    weeks = int(semester["teaching_weeks"])
    teaching_end = start + timedelta(days=weeks * 7 - 1)
    for event in semester["closures"]:
        begin = date.fromisoformat(event["start"])
        end = date.fromisoformat(event["end"] or event["start"])
        if begin <= day <= end:
            week = (day - start).days // 7 + 1
            return {"phase": "closure", "label": event["label"],
                    "week": week if 1 <= week <= weeks else None}
    for event in semester["makeups"]:
        begin = date.fromisoformat(event["start"])
        end = date.fromisoformat(event["end"] or event["start"])
        if begin <= day <= end:
            return {"phase": "makeup", "label": event["label"]}
    if day < start:
        return {"phase": "before", "label": "未开学"}
    week = (day - start).days // 7 + 1
    if week <= weeks:
        return {"phase": "teaching", "label": "", "week": week}
    exam = semester.get("exam_weeks") or {}
    if exam.get("start"):
        begin = date.fromisoformat(exam["start"])
        end = date.fromisoformat(exam["end"] or exam["start"])
        if begin <= day <= end:
            return {"phase": "exam", "label": exam["label"], "week": weeks}
    vacation = semester.get("vacation") or {}
    if vacation.get("start"):
        begin = date.fromisoformat(vacation["start"])
        end = (date.fromisoformat(vacation["end"])
               if vacation.get("end") else None)
        if day >= begin and (end is None or day <= end):
            return {"phase": "vacation", "label": vacation["label"],
                    "week": weeks}
    if day <= date.fromisoformat(semester["end_date"]):
        return {"phase": "teaching", "label": "", "week": weeks}
    return {"phase": "after", "label": "学期已结束", "week": weeks}


def _semester_contains(semester: dict[str, Any], day: date) -> bool:
    start = date.fromisoformat(semester["start_date"])
    end = date.fromisoformat(semester["end_date"])
    vacation = semester.get("vacation") or {}
    exam = semester.get("exam_weeks") or {}
    for item in (vacation, exam):
        if item.get("start"):
            tail = date.fromisoformat(item["start"])
            if item.get("end"):
                tail = max(tail, date.fromisoformat(item["end"]))
            elif not item.get("end"):
                tail = max(tail, date.fromisoformat(item["start"]))
            end = max(end, tail)
    return start <= day <= end


def _week_grid(semester: dict[str, Any], current_week: int | None
               ) -> list[dict[str, Any]]:
    start = date.fromisoformat(semester["start_date"])
    rows = []
    for index in range(1, int(semester["teaching_weeks"]) + 1):
        monday = start + timedelta(days=(index - 1) * 7)
        rows.append({
            "index": index,
            "monday": monday.isoformat(),
            "label": _day_text(monday),
            "is_current": current_week == index,
        })
    return rows


def view_calendar(workspace: Workspace, *,
                  now: datetime | None = None) -> dict[str, Any]:
    moment = now or datetime.now()
    today = moment.date()
    payload = load_calendar(workspace)
    chosen: dict[str, Any] | None = None
    chosen_phase: dict[str, Any] | None = None
    for semester in payload["semesters"]:
        if _semester_contains(semester, today):
            chosen = semester
            break
    if chosen is None:
        for semester in payload["semesters"]:
            if date.fromisoformat(semester["start_date"]) >= today:
                chosen = semester
                break
    if chosen is None and payload["semesters"]:
        chosen = payload["semesters"][-1]
    semesters_out = []
    for semester in payload["semesters"]:
        phase = _phase_of(semester, today)
        week = phase.get("week") if semester is chosen else None
        semesters_out.append({
            **semester,
            "weeks": _week_grid(semester, week),
        })
        if semester is chosen:
            chosen_phase = phase
    current: dict[str, Any] = {
        "date": today.isoformat(),
        "date_label": _day_with_weekday(today),
        "semester_id": "",
        "semester_name": "",
        "week": None,
        "phase": "unknown",
        "banner": "未配置校历",
    }
    if chosen is not None:
        phase = chosen_phase or {"phase": "unknown"}
        week = phase.get("week")
        name = chosen["name"]
        if phase["phase"] == "teaching" or phase["phase"] == "makeup":
            banner = (f"{name} · 第 {week} 周 · {_day_with_weekday(today)}"
                      if week else f"{name} · {_day_with_weekday(today)}")
        elif phase["phase"] == "closure":
            prefix = f"第 {week} 周 · " if week else ""
            banner = (f"{name} · {prefix}停课（{phase.get('label') or '假期'}）"
                      f" · {_day_with_weekday(today)}")
        elif phase["phase"] == "exam":
            banner = f"{name} · {phase.get('label') or '考试周'} · {_day_with_weekday(today)}"
        elif phase["phase"] == "vacation":
            banner = f"{name} · {phase.get('label') or '假期'} · {_day_with_weekday(today)}"
        elif phase["phase"] == "before":
            banner = f"{name} · 距开学还有 {(date.fromisoformat(chosen['start_date']) - today).days} 天"
        else:
            banner = f"{name} · {phase.get('label') or '学期已结束'}"
        current.update({
            "semester_id": chosen["id"],
            "semester_name": name,
            "week": week,
            "phase": phase["phase"],
            "phase_label": phase.get("label") or "",
            "banner": banner,
        })
    return {
        "ok": True,
        "calendar": {**payload, "semesters": semesters_out},
        "current": current,
        "protected": int(payload.get("source_priority") or 0)
        >= PROTECTED_PRIORITY,
        "hook_configured": _hook_config(workspace) is not None,
        "generated_at": _stamp(moment),
    }


# ------------------------------------------------------ 照片解析钩子 ----
def _local_webhook(url: str) -> str:
    text = str(url or "").strip()
    parts = urllib.parse.urlsplit(text)
    if parts.scheme not in ("http", "https"):
        return ""
    host = (parts.hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        return ""
    return text


def _hook_config(workspace: Workspace) -> dict[str, Any] | None:
    env_url = _local_webhook(os.environ.get(HOOK_ENV) or "")
    payload = _read_json(hook_path(workspace), {})
    payload = payload if isinstance(payload, dict) else {}
    url = _local_webhook(payload.get("webhook") or env_url)
    if not url:
        return None
    try:
        timeout = float(payload.get("timeout_sec") or HOOK_TIMEOUT_SEC)
    except (TypeError, ValueError):
        timeout = HOOK_TIMEOUT_SEC
    return {"webhook": url, "timeout_sec": max(3.0, min(120.0, timeout))}


def _decode_image(payload: dict[str, Any]) -> tuple[bytes, str]:
    raw = str(payload.get("image_base64") or payload.get("data") or "").strip()
    if not raw:
        raise CalendarError("缺少 image_base64 图片数据。")
    if raw.startswith("data:"):
        head, _, raw = raw.partition(",")
        mime = head[5:].split(";")[0] or "image/png"
    else:
        mime = str(payload.get("mime_type") or payload.get("mime")
                   or "image/png").strip().lower()
    if mime not in ("image/png", "image/jpeg", "image/webp", "image/gif"):
        raise CalendarError("只支持 PNG / JPEG / WEBP / GIF 图片。")
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise CalendarError("图片 base64 解码失败。") from None
    if not data:
        raise CalendarError("图片内容为空。")
    if len(data) > MAX_IMAGE_BYTES:
        raise CalendarError("图片超过 1.6 MB，请压缩后再试。")
    return data, mime


def parse_image(workspace: Workspace, payload: dict[str, Any], *,
                poster: Any = None) -> dict[str, Any]:
    """调用可选本地钩子识别校历照片，只返回预览，不落盘。"""
    data, mime = _decode_image(payload or {})
    hook = _hook_config(workspace)
    if hook is None:
        return {
            "ok": False,
            "code": "hook_unavailable",
            "message": ("未配置本地视觉 / OCR 钩子。可复制「校历识别提示词」"
                        "交给任意多模态助手识别，再把 JSON 粘贴回来生成预览。"),
        }
    body = json.dumps({
        "image_base64": base64.b64encode(data).decode("ascii"),
        "mime_type": mime,
        "expect": "academic_calendar",
    }, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        hook["webhook"], data=body,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        opener = poster or urllib.request.urlopen
        with opener(request, timeout=hook["timeout_sec"]) as response:
            text = response.read().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001 - 钩子不可用时降级为通用模式
        return {
            "ok": False,
            "code": "hook_failed",
            "message": (f"本地解析钩子调用失败（{type(exc).__name__}）。"
                        "请改用「复制提示词 + 粘贴 JSON」通用模式。"),
        }
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {
            "ok": False,
            "code": "hook_bad_response",
            "message": "解析钩子返回的不是合法 JSON，请改用通用模式。",
        }
    parsed = parsed if isinstance(parsed, dict) else {}
    if parsed.get("ok") is False and parsed.get("calendar") is None:
        return {
            "ok": False,
            "code": "hook_rejected",
            "message": _clean(parsed.get("message") or
                              "解析钩子未能识别出校历。", 300),
        }
    raw_calendar = parsed.get("calendar") if isinstance(
        parsed.get("calendar"), dict) else parsed
    calendar = normalize_calendar(raw_calendar)
    if not calendar["semesters"]:
        return {
            "ok": False,
            "code": "hook_empty",
            "message": "钩子返回的校历没有有效学期，请检查图片或改用通用模式。",
        }
    return {
        "ok": True,
        "calendar": calendar,
        "message": "已识别出校历预览，请核对后保存并应用。",
        "hook": "local",
    }
