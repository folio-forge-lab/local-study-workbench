# -*- coding: utf-8 -*-
"""考试清单归口：合并 course_meta / sprint_summary / ddls 考试事件，按课程去重。

优先级（高 -> 低）：ddls.json 的 kind=event 考试条目 > sprint_summary.json 的 exam
> course_meta.json 的 exam 日期；字段缺失时向下补齐，不编造精确时段。
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from . import course_archive
from . import review_modes

EXAM_TEXT_MARKERS = ("考试", "期末", "期中", "补考", "缓考", "机试", "机考", "笔试", "考核")
ROOM_RE = re.compile(r"([一二三四五六七八九十\d]{1,3}\s*(?:教|楼|馆)\s*[A-Za-z]?\s*\d{2,4})(?:教室|考场)?")
TIME_RANGE_RE = re.compile(r"(?<!\d)(\d{1,2})[:：](\d{2})\s*[-–—~至]\s*(\d{1,2})[:：](\d{2})(?!\d)")
TIME_SINGLE_RE = re.compile(r"(?<!\d)(\d{1,2})[:：](\d{2})(?!\d)")
DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def _read_json(path: str | Path, default: Any) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _norm_hhmm(hour: str, minute: str) -> str:
    return f"{int(hour):02d}:{int(minute):02d}"


def normalize_course_key(value: Any) -> str:
    """课程名归一化：NFKC（全角括号/字母转半角）+ 去空白与常见分隔符。"""
    text = unicodedata.normalize("NFKC", str(value or "")).strip().casefold()
    return re.sub(r"[\s\-_/·.,，。:：()\[\]（）]+", "", text)


def course_keys(binding: Any, meta: dict[str, Any] | None = None) -> set[str]:
    meta = meta if isinstance(meta, dict) else {}
    keys = {
        normalize_course_key(getattr(binding, "course_slug", "")),
        normalize_course_key(getattr(binding, "display_name", "")),
        normalize_course_key(getattr(binding, "prefix", "")),
        normalize_course_key(meta.get("course_slug")),
        normalize_course_key(meta.get("display_name")),
        normalize_course_key(meta.get("prefix")),
    }
    return {key for key in keys if key}


def is_exam_ddl(item: Any) -> bool:
    """判断 DDL 条目是否为考试事件（kind=event 且标题/备注/来源带考试语义）。"""
    if not isinstance(item, dict):
        return False
    kind = str(item.get("kind") or "").strip().lower()
    if kind not in ("event", "exam"):
        return False
    text = " ".join(str(item.get(key) or "") for key in (
        "title", "note", "summary", "source_label", "category"))
    if any(marker in text for marker in EXAM_TEXT_MARKERS):
        return True
    return "exam" in text.casefold()


def load_exam_ddls(workspace: Any, *, include_archived: bool = False
                   ) -> list[dict[str, Any]]:
    raw = _read_json(Path(workspace.root) / "ddls.json", [])
    if not isinstance(raw, list):
        return []
    # pending_confirm（待核验）不参与考试倒计时/冲刺聚合；ignored 与 dropped 同属终态。
    hidden = {"dropped", "cancelled", "canceled", "deleted", "ignored",
              "pending_confirm"}
    if not include_archived:
        hidden = hidden | {"archived"}
    rows: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict) or not is_exam_ddl(item):
            continue
        if str(item.get("status") or "pending").strip().lower() in hidden:
            continue
        rows.append(item)
    return rows


def _valid_date(value: Any) -> str:
    match = DATE_RE.match(str(value or "").strip())
    if not match:
        return ""
    try:
        datetime.strptime(match.group(1), "%Y-%m-%d")
    except ValueError:
        return ""
    return match.group(1)


def _time_from_value(value: Any) -> str:
    raw = str(value or "").strip()
    if ":" not in raw:
        return ""
    match = TIME_SINGLE_RE.search(raw)
    return _norm_hhmm(match.group(1), match.group(2)) if match else ""


def exam_event_date(item: dict[str, Any] | None) -> str:
    item = item if isinstance(item, dict) else {}
    return _valid_date(item.get("due")) or _valid_date(item.get("start_at"))


def _extract_range(text: Any) -> tuple[str, str]:
    raw = str(text or "")
    match = TIME_RANGE_RE.search(raw)
    if match:
        return (_norm_hhmm(match.group(1), match.group(2)),
                _norm_hhmm(match.group(3), match.group(4)))
    single = TIME_SINGLE_RE.search(raw)
    if single:
        return _norm_hhmm(single.group(1), single.group(2)), ""
    return "", ""


def _extract_rooms(text: Any) -> list[str]:
    rooms: list[str] = []
    for match in ROOM_RE.finditer(str(text or "")):
        room = re.sub(r"\s+", "", match.group(1))
        if room and room not in rooms:
            rooms.append(room)
    return rooms


def _extract_form(text: Any, *, closed_book: bool | None = None,
                  review_mode: str = "") -> str:
    raw = str(text or "")
    for token in ("闭卷", "开卷", "机试", "机考", "笔试", "口试", "面试"):
        if token in raw:
            return token
    if closed_book is True:
        return "闭卷"
    if closed_book is False:
        return "开卷"
    if review_mode == "coding":
        return "机试"
    if review_mode == "written":
        return "笔试"
    return ""


def _event_time(item: dict[str, Any]) -> tuple[str, str, str, str]:
    """返回 (date, time_text, time_status, precision)。"""
    due = str(item.get("due") or "").strip()
    start_at = str(item.get("start_at") or "").strip()
    precision = str(item.get("time_precision") or "").strip().lower()
    date = _valid_date(due) or _valid_date(start_at)
    start_t = _time_from_value(start_at)
    due_t = _time_from_value(due)
    if start_t and due_t:
        return date, f"{start_t}–{due_t}", "exact", precision or "exact"
    if start_t and not due_t:
        return date, f"{start_t} 开始（结束待确认）", "tentative", precision or "period"
    if due_t and not start_t:
        if precision == "exact":
            return date, due_t, "exact", precision
        return date, f"{due_t}（结束待确认）", "tentative", precision
    return date, "", "unspecified", precision or ("date_only" if date else "")


def _event_source_label(item: dict[str, Any], time_status: str) -> str:
    raw = str(item.get("source_label") or "").strip()
    note = str(item.get("note") or "")
    if raw.lower() in ("info_feed", "教学网", "通知") or "教学网" in note:
        base = "教学网通知原文"
    elif raw == "考试":
        base = "手工考试条目"
    elif raw:
        base = raw
    else:
        base = "DDL 考试事件"
    label = f"{base}（#{item.get('id')}）"
    if time_status == "tentative":
        label += " · 待核对"
    return label


def pick_primary_event(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not events:
        return None

    def rank(item: dict[str, Any]) -> tuple[int, int, int, int]:
        status = str(item.get("status") or "pending").strip().lower()
        precision = str(item.get("time_precision") or "").strip().lower()
        has_range = bool(str(item.get("start_at") or "").strip()) and ":" in str(item.get("start_at") or "")
        return (
            0 if status == "pending" else 1,
            0 if precision in ("exact", "period") or has_range else 1,
            0 if str(item.get("start_at") or "").strip() else 1,
            int(item.get("id") or 0),
        )

    return sorted(events, key=rank)[0]


def _sprint_exam(workspace: Any, slug: str) -> dict[str, Any]:
    course_dir = Path(workspace.course_dir(slug))
    payload = _read_json(course_dir / "sprint" / "sprint_summary.json", {})
    exam = payload.get("exam") if isinstance(payload, dict) else None
    return exam if isinstance(exam, dict) else {}


def collect_exam_catalog(workspace: Any, *, now: datetime | None = None,
                         include_archived: bool = False
                         ) -> list[dict[str, Any]]:
    """返回按日期+时段升序的考试清单（每门课一行，含时间/地点/来源/待办标记）。

    默认只返回当前活跃备考科目；考完/归档/自动过期科目需 ``include_archived=True``。
    """
    now = now or datetime.now()
    resolved = course_archive.resolve_modes_all(workspace)
    archive_states = course_archive.resolve_course_states(workspace, now=now)
    if include_archived:
        try:
            bindings = list(workspace.courses_for(
                workspace.semester_id, include_archived=True))
        except Exception:  # noqa: BLE001
            bindings = list(workspace.all_courses or workspace.courses)
    else:
        bindings = list(workspace.courses)
    metas: dict[str, dict[str, Any]] = {}
    keys_by_slug: dict[str, set[str]] = {}
    for binding in bindings:
        meta = _read_json(workspace.paths(binding.course_slug)["course_meta"], {})
        metas[binding.course_slug] = meta if isinstance(meta, dict) else {}
        keys_by_slug[binding.course_slug] = course_keys(binding, metas[binding.course_slug])

    events_by_slug: dict[str, list[dict[str, Any]]] = {}
    for item in load_exam_ddls(workspace, include_archived=include_archived):
        key = normalize_course_key(item.get("course"))
        matched = None
        if key:
            for binding in bindings:
                if key in keys_by_slug.get(binding.course_slug, set()):
                    matched = binding.course_slug
                    break
        if matched is not None:
            events_by_slug.setdefault(matched, []).append(item)

    rows: list[dict[str, Any]] = []
    for binding in bindings:
        slug = binding.course_slug
        archive_info = archive_states.get(slug) or {}
        if archive_info.get("archived") and not include_archived:
            continue
        meta = metas.get(slug) or {}
        info = resolved.get(slug) or {}
        mode = str(info.get("review_mode") or review_modes.NO_EXAM_REVIEW_MODE)
        if not review_modes.is_countdown_visible(mode):
            continue
        events = events_by_slug.get(slug) or []
        primary = pick_primary_event(events)
        sprint_exam = _sprint_exam(workspace, slug)
        meta_exam = meta.get("exam") if isinstance(meta.get("exam"), dict) else {}
        if not meta_exam and isinstance(binding.exam, dict):
            meta_exam = binding.exam

        sprint_date = _valid_date(sprint_exam.get("date"))
        sprint_time_text = str(sprint_exam.get("time") or sprint_exam.get("time_text") or "").strip()
        sprint_start, sprint_end = _extract_range(sprint_time_text)

        event_fields = _event_time(primary) if primary else ("", "", "unspecified", "")
        event_date, event_time_text, event_time_status, event_precision = event_fields
        date = event_date or sprint_date or _valid_date(meta_exam.get("date"))
        if not date:
            continue

        start_time, end_time = "", ""
        time_text, time_status, time_precision = "", "unspecified", ""
        time_source = "course_meta"
        source_label = "course_meta 暂定占位（仅日期）"
        if primary is not None and event_date:
            time_text, time_status, time_precision = event_time_text, event_time_status, event_precision
            time_source = "ddl"
            source_label = _event_source_label(primary, time_status)
            if start_time == "" and ":" in str(primary.get("start_at") or ""):
                start_time = _time_from_value(primary.get("start_at"))
            if ":" in str(primary.get("due") or ""):
                end_time = _time_from_value(primary.get("due"))
            # 仅有日期的 DDL 若 sprint_summary 给出同时段精确时段，则向下补齐（不覆盖 DDL 字段）。
            if time_status == "unspecified" and sprint_date == date and sprint_start:
                start_time, end_time = sprint_start, sprint_end or ""
                time_text = f"{start_time}–{end_time}" if end_time else f"{start_time}（结束待确认）"
                time_status = "exact" if end_time else "tentative"
                time_precision = "exact" if end_time else "period"
                time_source = "sprint_summary"
                source_label = f"{source_label} + 课堂记录（sprint_summary）"
        elif sprint_date:
            date = sprint_date
            start_time, end_time = sprint_start, sprint_end
            time_text = f"{start_time}–{end_time}" if start_time and end_time else (
                f"{start_time}（结束待确认）" if start_time else "")
            time_status = "exact" if time_text and "–" in time_text else ("tentative" if start_time else "unspecified")
            time_precision = "exact" if time_status == "exact" else ("period" if start_time else "")
            time_source = "sprint_summary"
            source_label = "课堂记录（sprint_summary）" if start_time else "sprint_summary（仅日期）"
        else:
            time_precision = "date_only"

        # 地点：location 优先，其次 DDL place，再退回 sprint/meta 可选字段。
        place = str((primary or {}).get("location") or "").strip()
        place_source = "ddl" if place else ""
        if not place:
            place = str((primary or {}).get("place") or "").strip()
            place_source = "ddl" if place else ""
        if not place and primary is not None:
            rooms = _extract_rooms(primary.get("note"))
            if rooms:
                place = " / ".join(rooms)
                if "学号" in str(primary.get("note") or ""):
                    place += "（按学号）"
                place_source = "ddl_note"
        if not place:
            place = str(sprint_exam.get("place") or sprint_exam.get("location") or "").strip()
            if not place:
                place = str(meta_exam.get("place") or meta_exam.get("location") or "").strip()
            if place:
                place_source = "sprint_summary" if sprint_exam.get("place") or sprint_exam.get("location") else "course_meta"

        event_text = " ".join(str((primary or {}).get(key) or "")
                              for key in ("title", "note", "summary", "source_label"))
        form = _extract_form(event_text,
                             closed_book=sprint_exam.get("closed_book"),
                             review_mode=mode)

        todo_ids = sorted(int(item.get("id") or 0) for item in events if item.get("id"))
        todo_status = str((primary or {}).get("status") or "") if primary else ""
        days_left = (datetime.strptime(date, "%Y-%m-%d").date() - now.date()).days
        primary_id = int((primary or {}).get("id") or 0)
        primary_title = str((primary or {}).get("title") or meta_exam.get("title")
                            or "期末考试")
        primary_notes = str((primary or {}).get("note") or "")
        primary_summary = str((primary or {}).get("summary") or "")
        source_excerpt = (primary_notes or primary_summary).strip()
        if len(source_excerpt) > 600:
            source_excerpt = source_excerpt[:600] + "…"
        rows.append({
            "slug": slug,
            "name": binding.display_name or slug,
            "course": binding.display_name or slug,
            "id": primary_id,
            "title": primary_title,
            "ddl_kind": str((primary or {}).get("kind") or "") if primary else "",
            "status": todo_status,
            "review_mode": mode,
            "kind": str(meta_exam.get("kind") or "final"),
            "date": date,
            "start_time": start_time,
            "end_time": end_time,
            "start_at": str((primary or {}).get("start_at") or ""),
            "end_at": str((primary or {}).get("due") or ""),
            "time_text": time_text,
            "time_status": time_status,
            "time_precision": time_precision,
            "time_source": time_source,
            "time_source_label": source_label,
            "place": place,
            "location": place,
            "place_source": place_source,
            "notes": primary_notes,
            "source_excerpt": source_excerpt,
            "form": form,
            "days_left": days_left,
            "in_todo": bool(events),
            "todo_ids": todo_ids,
            "todo_status": todo_status,
            "archived": bool(archive_info.get("archived")),
            "archive_state": str(archive_info.get("state") or "active"),
            "archive_reason": str(archive_info.get("archive_reason") or ""),
            "auto_archived": bool(archive_info.get("auto_archived")),
            "review_active": bool(archive_info.get("review_active")),
            "evergreen": bool(archive_info.get("evergreen")),
            "exam_end_at": str(archive_info.get("exam_end_at") or ""),
        })
    rows.sort(key=lambda row: (
        row["date"],
        row["start_time"] or "99:99",
        row["slug"],
    ))
    return rows


def ddl_exam_covered_slugs(workspace: Any, ddl_items: list[Any]) -> set[str]:
    """给定已输出的 pending DDL 条目，返回其中考试事件覆盖的课程 slug 集合。"""
    bindings = list(workspace.courses)
    keys_by_slug: dict[str, set[str]] = {}
    for binding in bindings:
        meta = _read_json(workspace.paths(binding.course_slug)["course_meta"], {})
        keys_by_slug[binding.course_slug] = course_keys(binding, meta if isinstance(meta, dict) else {})
    covered: set[str] = set()
    for item in ddl_items or []:
        if isinstance(item, dict):
            data = item
        else:
            data = {
                "kind": getattr(item, "kind", ""),
                "title": getattr(item, "title", ""),
                "note": getattr(item, "note", ""),
                "summary": getattr(item, "summary", ""),
                "source_label": getattr(item, "source_label", ""),
                "category": getattr(item, "category", ""),
                "course": getattr(item, "course", ""),
            }
        if not is_exam_ddl(data):
            continue
        key = normalize_course_key(data.get("course"))
        if not key:
            continue
        for binding in bindings:
            if key in keys_by_slug.get(binding.course_slug, set()):
                covered.add(binding.course_slug)
                break
    return covered
