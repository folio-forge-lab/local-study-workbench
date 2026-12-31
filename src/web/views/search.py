# -*- coding: utf-8 -*-
"""跨空间/知识砖/DDL/资讯/习惯/题库的全文聚合检索。"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from ...common import course_archive
from ...common.workspace import Workspace
from ...planner import list_ddls
from .common import (
    WebError,
    _read_json,
    _search_plugin_enabled,
)
from .spaces import _iter_space_materials, _sessions_raw


SEARCH_SOURCE_LABELS = {
    "lecture": "讲次",
    "brick": "知识砖",
    "material": "资料",
    "ddl": "待办 DDL",
    "info_feed": "资讯",
    "clip": "剪藏",
    "habit": "习惯",
    "question": "题目",
}
SEARCH_SOURCE_CATEGORY = {
    "lecture": "notes", "brick": "notes", "material": "notes",
    "ddl": "ddl", "info_feed": "info_feed", "clip": "clips",
    "habit": "habits", "question": "questions",
}
SEARCH_CATEGORIES = (
    ("all", "全部"), ("notes", "讲义砖块"), ("ddl", "DDL"),
    ("info_feed", "信息流"), ("clips", "剪藏"), ("questions", "题库"),
    ("habits", "习惯"),
)


def _search_snippet(text: str, needle: str, width: int = 96) -> str:
    body = re.sub(r"\s+", " ", str(text or "")).strip()
    if not body:
        return ""
    index = body.casefold().find(str(needle or "").casefold())
    if index < 0:
        return body[:width] + ("…" if len(body) > width else "")
    start = max(0, index - width // 3)
    end = min(len(body), index + len(needle) + width)
    return ("…" if start else "") + body[start:end] + (
        "…" if end < len(body) else "")



def _decorate_search_item(item: dict[str, Any], *, source_type: str,
                          snippet: str = "", tags: list[str] | None = None,
                          anchor: dict[str, Any] | None = None
                          ) -> dict[str, Any]:
    row = dict(item)
    row["source_type"] = source_type
    row["type"] = row.get("type") or source_type
    row["category"] = SEARCH_SOURCE_CATEGORY.get(source_type, source_type)
    row["source_label"] = SEARCH_SOURCE_LABELS.get(source_type, source_type)
    row["snippet"] = str(row.get("snippet") or snippet
                         or row.get("meta") or "")
    row["tags"] = [str(tag) for tag in (tags or row.get("tags") or [])
                   if str(tag).strip()]
    row["anchor"] = anchor or row.get("anchor") or {}
    row["semester_id"] = str(row.get("semester_id") or "")
    return row


def _lecture_hits(workspace: Workspace, binding, query: str,
                  limit: int) -> list[dict[str, Any]]:
    needle = query.casefold()
    rows: list[dict[str, Any]] = []
    sessions = _sessions_raw(workspace, binding.course_slug)
    for entry in sessions.get("sessions") or []:
        if not isinstance(entry, dict) or len(rows) >= limit:
            continue
        title = str(entry.get("title") or entry.get("session_id") or "")
        stem = str(entry.get("session_id") or "")
        haystack = " ".join((title, stem, str(entry.get("section") or "")))
        if needle not in haystack.casefold():
            continue
        meta = " · ".join(part for part in (
            str(entry.get("lecture_date") or ""),
            str(entry.get("source_kind") or ""),
            stem) if part)
        rows.append({
            "type": "lecture",
            "semester_id": workspace.semester_of(binding),
            "course": binding.course_slug,
            "course_name": binding.display_name or binding.course_slug,
            "title": title,
            "stem": stem,
            "meta": meta,
            "snippet": meta,
            "tags": [part for part in (
                str(entry.get("source_kind") or ""),
                str(entry.get("section") or "")) if part],
            "anchor": {"tab": "notes", "course": binding.course_slug,
                       "stem": stem, "query": query.strip()},
        })
    return rows


def _brick_hits(workspace: Workspace, binding, query: str,
                limit: int) -> list[dict[str, Any]]:
    needle = query.casefold()
    rows: list[dict[str, Any]] = []
    index = _read_json(workspace.paths(binding.course_slug)["bricks_index"], {})
    for lecture in index.get("lectures") or []:
        if not isinstance(lecture, dict):
            continue
        for brick in lecture.get("bricks") or []:
            if len(rows) >= limit or not isinstance(brick, dict):
                continue
            title = str(brick.get("title") or "")
            if needle not in title.casefold():
                continue
            stem = str(lecture.get("lecture_stem") or "")
            meta = " · ".join(part for part in (
                str(lecture.get("date") or ""),
                "知识砖",
                str(brick.get("kind") or "")) if part)
            rows.append({
                "type": "brick",
                "brick_id": str(brick.get("brick_id") or ""),
                "semester_id": workspace.semester_of(binding),
                "course": binding.course_slug,
                "course_name": binding.display_name or binding.course_slug,
                "title": title,
                "stem": stem,
                "meta": meta,
                "snippet": meta,
                "tags": [str(brick.get("kind") or "")
                         if brick.get("kind") else ""],
                "anchor": {"tab": "board", "course": binding.course_slug,
                           "stem": stem,
                           "brick_id": str(brick.get("brick_id") or ""),
                           "query": query.strip()},
            })
    return rows


def _material_hits(workspace: Workspace, binding, query: str,
                   limit: int) -> list[dict[str, Any]]:
    needle = query.casefold()
    rows: list[dict[str, Any]] = []
    for item in _iter_space_materials(workspace, binding, {}):
        if len(rows) >= limit:
            break
        haystack = " ".join((str(item.get("name") or ""),
                             str(item.get("title") or ""),
                             str(item.get("category") or "")))
        if needle not in haystack.casefold():
            continue
        url = str(item.get("url") or "")
        meta = " · ".join(part for part in (
            str(item.get("category") or ""),
            str(item.get("year") or "")) if part)
        rows.append({
            "type": "material",
            "semester_id": workspace.semester_of(binding),
            "course": binding.course_slug,
            "course_name": binding.display_name or binding.course_slug,
            "title": str(item.get("name") or item.get("title") or ""),
            "stem": "",
            "url": url,
            "kind": str(item.get("kind") or ""),
            "meta": meta,
            "snippet": meta,
            "tags": [part for part in (
                str(item.get("category") or ""),
                str(item.get("year") or "")) if part],
            "anchor": {"tab": "spaces", "course": binding.course_slug,
                       "url": url, "kind": str(item.get("kind") or ""),
                       "query": query.strip()},
        })
    return rows


def _ddl_hits(workspace: Workspace, query: str,
              limit: int) -> list[dict[str, Any]]:
    needle = query.casefold()
    try:
        from ...planner.ddl import load_items
        entries = load_items(workspace.root / "ddls.json")
    except Exception:  # noqa: BLE001 - 数据缺失 / 损坏时容错降级
        return []
    names = {binding.course_slug: binding.display_name or binding.course_slug
             for binding in (workspace.all_courses or workspace.courses)}
    default_semester = workspace.semester_id or workspace.active_semester or ""
    rows: list[dict[str, Any]] = []
    for entry in entries:
        if len(rows) >= limit:
            break
        data = entry.to_dict() if hasattr(entry, "to_dict") else dict(entry)
        haystack = " ".join(str(data.get(key) or "") for key in (
            "title", "course", "place", "note", "summary", "source_label",
            "kind"))
        if needle not in haystack.casefold():
            continue
        course = str(data.get("course") or "")
        status = str(data.get("status") or "")
        meta = " · ".join(part for part in (
            names.get(course, course) or "通用",
            str(data.get("due") or ""),
            "已完成" if status == "completed" else "待办") if part)
        context = " ".join(part for part in (
            str(data.get("note") or ""), str(data.get("place") or ""),
            str(data.get("source_label") or "")) if part)
        rows.append(_decorate_search_item({
            "type": "ddl",
            "semester_id": str(data.get("semester") or default_semester),
            "course": course,
            "course_name": names.get(course, course),
            "title": str(data.get("title") or ""),
            "id": data.get("id"),
            "due": str(data.get("due") or ""),
            "start_at": str(data.get("start_at") or ""),
            "status": status,
            "meta": meta,
            "snippet": _search_snippet(context or str(data.get("title") or ""),
                                       query),
            "tags": [tag for tag in (
                str(data.get("kind") or ""),
                str(data.get("source_label") or ""),
                "已完成" if status == "completed" else "") if tag],
            "anchor": {"tab": "affairs", "id": data.get("id"),
                       "view": "list", "query": query.strip()},
        }, source_type="ddl"))
    return rows


def _info_feed_hits(workspace: Workspace, query: str,
                    limit: int) -> list[dict[str, Any]]:
    if not _search_plugin_enabled(workspace.root, "info_feed"):
        return []
    payload = _read_json(workspace.root / "state" / "feed_items.json", {})
    items = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return []
    catalog = _read_json(workspace.root / "state" / "feed_catalog.json", {})
    source_names: dict[str, str] = {}
    if isinstance(catalog, dict):
        for group in catalog.get("groups") or []:
            if not isinstance(group, dict):
                continue
            for source in group.get("sources") or []:
                if isinstance(source, dict) and source.get("id"):
                    source_names[str(source["id"])] = str(
                        source.get("name") or source["id"])
    needle = query.casefold()
    active_semester = workspace.semester_id or workspace.active_semester or ""
    rows: list[dict[str, Any]] = []
    for raw in items:
        if len(rows) >= limit:
            break
        if not isinstance(raw, dict):
            continue
        item_id = str(raw.get("id") or "").strip()
        title = str(raw.get("title") or "").strip()
        if not item_id or not title:
            continue
        source_name = str(raw.get("source_name") or source_names.get(
            str(raw.get("source_id") or ""), "") or raw.get("source_id") or "")
        summary = str(raw.get("summary") or raw.get("email_summary") or "")
        haystack = " ".join((title, summary, str(raw.get("email_body") or ""),
                             source_name, str(raw.get("category") or ""),
                             str(raw.get("location") or ""),
                             str(raw.get("course") or "")))
        if needle not in haystack.casefold():
            continue
        date = str(raw.get("published_at") or raw.get("event_time")
                   or raw.get("deadline") or "")[:10]
        rows.append(_decorate_search_item({
            "type": "info_feed",
            "semester_id": str(raw.get("semester") or active_semester),
            "course": str(raw.get("course") or ""),
            "course_name": "",
            "title": title,
            "id": item_id,
            "meta": " · ".join(part for part in (
                source_name, date, str(raw.get("category") or "")) if part),
            "snippet": _search_snippet(summary or title, query),
            "tags": [tag for tag in (
                str(raw.get("category") or ""), source_name) if tag],
            "anchor": {"tab": "info_feed", "id": item_id,
                       "query": query.strip()},
        }, source_type="info_feed"))
    return rows


def _clip_hits(workspace: Workspace, query: str,
               limit: int) -> list[dict[str, Any]]:
    if not _search_plugin_enabled(workspace.root, "quick_inbox"):
        return []
    payload = _read_json(workspace.root / "clips" / "clips.json", {})
    clips = payload.get("clips") if isinstance(payload, dict) else payload
    if not isinstance(clips, list):
        return []
    needle = query.casefold()
    active_semester = workspace.semester_id or workspace.active_semester or ""
    rows: list[dict[str, Any]] = []
    for raw in clips:
        if len(rows) >= limit:
            break
        if not isinstance(raw, dict):
            continue
        clip_id = str(raw.get("id") or "").strip()
        title = str(raw.get("title") or "").strip()
        content = str(raw.get("content") or "")
        if not clip_id or not (title or content):
            continue
        tags_raw = raw.get("tags") if isinstance(raw.get("tags"), list) else []
        haystack = " ".join((title, content, str(raw.get("url") or ""),
                             " ".join(str(tag) for tag in tags_raw)))
        if needle not in haystack.casefold():
            continue
        tags = [str(tag) for tag in tags_raw if str(tag).strip()]
        if raw.get("archived"):
            tags.append("已归档")
        heading = title or (content.strip().splitlines() or [clip_id])[0][:80]
        rows.append(_decorate_search_item({
            "type": "clip",
            "semester_id": str(raw.get("semester") or active_semester),
            "course": "",
            "course_name": "",
            "title": heading,
            "id": clip_id,
            "meta": " · ".join(part for part in (
                "链接" if raw.get("kind") == "link" else "文本",
                str(raw.get("created_at") or "")[:16].replace("T", " ")) if part),
            "snippet": _search_snippet(content or title, query),
            "tags": tags,
            "anchor": {"tab": "clips", "id": clip_id,
                       "query": query.strip()},
        }, source_type="clip"))
    return rows


def _habit_hits(workspace: Workspace, query: str,
                limit: int) -> list[dict[str, Any]]:
    if not _search_plugin_enabled(workspace.root, "habit_pulse"):
        return []
    payload = _read_json(workspace.root / "habits" / "habits.json", {})
    habits = payload.get("habits") if isinstance(payload, dict) else payload
    if not isinstance(habits, list):
        return []
    needle = query.casefold()
    active_semester = workspace.semester_id or workspace.active_semester or ""
    rows: list[dict[str, Any]] = []
    for raw in habits:
        if len(rows) >= limit:
            break
        if not isinstance(raw, dict) or raw.get("archived"):
            continue
        habit_id = str(raw.get("id") or "").strip()
        name = str(raw.get("name") or "").strip()
        if not habit_id or not name or needle not in name.casefold():
            continue
        period = str(raw.get("period") or "daily")
        period_label = "每天" if period == "daily" else "每周"
        checkins = []
        if isinstance(payload, dict) and isinstance(payload.get("checkins"), dict):
            checkins = payload["checkins"].get(habit_id) or []
        total = len(checkins) if isinstance(checkins, list) else 0
        rows.append(_decorate_search_item({
            "type": "habit",
            "semester_id": active_semester,
            "course": "",
            "course_name": "",
            "title": name,
            "id": habit_id,
            "meta": f"{period_label}习惯 · 累计打卡 {total} 次",
            "snippet": f"{period_label}习惯 · 累计打卡 {total} 次",
            "tags": [period_label],
            "anchor": {"tab": "habits", "id": habit_id,
                       "query": query.strip()},
        }, source_type="habit"))
    return rows


def _question_hits(workspace: Workspace, binding, query: str,
                   limit: int) -> list[dict[str, Any]]:
    if not _search_plugin_enabled(workspace.root, "study_pack"):
        return []
    try:
        bank_path = workspace.paths(binding.course_slug)["question_bank"]
    except (KeyError, OSError, ValueError):
        return []
    payload = _read_json(bank_path, {})
    questions = payload.get("questions") if isinstance(payload, dict) else payload
    if not isinstance(questions, list):
        return []
    needle = query.casefold()
    rows: list[dict[str, Any]] = []
    for raw in questions:
        if len(rows) >= limit:
            break
        if not isinstance(raw, dict):
            continue
        qid = str(raw.get("question_id") or "").strip()
        title = str(raw.get("title") or "").strip()
        stem = str(raw.get("stem_md") or "")
        answer = str(raw.get("answer_md") or "")
        tags_raw = raw.get("tags") if isinstance(raw.get("tags"), list) else []
        haystack = " ".join((qid, title, stem, answer,
                             str(raw.get("chapter") or ""),
                             " ".join(str(tag) for tag in tags_raw)))
        if needle not in haystack.casefold():
            continue
        tags = []
        if raw.get("chapter"):
            tags.append(str(raw.get("chapter")))
        tags.extend(str(tag) for tag in tags_raw if str(tag).strip())
        tags = list(dict.fromkeys(tags))
        rows.append(_decorate_search_item({
            "type": "question",
            "semester_id": workspace.semester_of(binding),
            "course": binding.course_slug,
            "course_name": binding.display_name or binding.course_slug,
            "title": title or qid,
            "id": qid,
            "question_id": qid,
            "meta": " · ".join(part for part in (
                binding.display_name or binding.course_slug, qid,
                str(raw.get("chapter") or "")) if part),
            "snippet": _search_snippet(stem or answer or title, query),
            "tags": tags,
            "anchor": {"tab": "exam", "course": binding.course_slug,
                       "question_id": qid, "query": query.strip()},
        }, source_type="question"))
    return rows


def _search_safe_collect(fn) -> list[dict[str, Any]]:
    try:
        rows = fn()
    except Exception:  # noqa: BLE001 - 单源失败不得影响其余来源
        return []
    return [row for row in rows or [] if isinstance(row, dict)]


def search_all(workspace: Workspace, query: str,
               *, limit: int = 40, course: str = "",
               archive_status: str = "",
               now: datetime | None = None) -> dict[str, Any]:
    """跨学期 / 跨插件统一搜索：讲次、砖块、资料、DDL、资讯、剪藏、习惯与题库。

    默认对已归档科目保持全量检索（archive_status 留空 = 全部）；
    可选 archive_status=active|archived 或 course=<slug/名称> 过滤。
    """
    from concurrent.futures import ThreadPoolExecutor

    text = str(query or "").strip()
    course_filter = str(course or "").strip()
    archive_filter = str(archive_status or "").strip().lower()
    if archive_filter not in ("active", "archived"):
        archive_filter = ""
    moment = now or datetime.now()
    empty_categories = [{"id": key, "label": label, "count": 0}
                        for key, label in SEARCH_CATEGORIES]
    if len(text) < 1:
        return {"ok": True, "q": text, "total": 0, "groups": [],
                "sections": [], "counts": {}, "categories": empty_categories}
    limit = max(1, min(int(limit or 40), 200))
    active_sid = workspace.semester_id or workspace.active_semester or ""
    semesters = [entry for entry in (workspace.semesters.get("semesters") or [])
                 if isinstance(entry, dict) and entry.get("id")]
    if not semesters:
        semesters = [{"id": active_sid, "display_name": active_sid or "当前学期"}]
    per_semester = max(6, limit // max(1, len(semesters)))
    per_source = max(4, limit // 3)
    tasks: list[tuple[str, Any]] = []
    # 归档状态解析 + 别名表（默认包含已归档课程，保证旧课知识砖可检索）。
    archive_lookup: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in semesters:
        semester_id = str(entry["id"])
        if semester_id == active_sid:
            view = workspace
        else:
            try:
                view = Workspace.open(workspace.root, semester=semester_id,
                                      include_archived=True)
            except Exception:  # noqa: BLE001 - 旧学期读取容错
                view = workspace
        try:
            states = course_archive.resolve_course_states(view, now=moment)
        except Exception:  # noqa: BLE001 - 归档解析失败按全部活跃处理
            states = {}
        for slug, info in states.items():
            archive_lookup[(semester_id, course_archive.normalize_course_key(slug))] = info
            for alias in (info.get("name"),):
                key = course_archive.normalize_course_key(alias)
                if key:
                    archive_lookup[(semester_id, key)] = info
        try:
            bindings = view.courses_for(semester_id, include_archived=True)
        except Exception:  # noqa: BLE001
            bindings = list(getattr(view, "courses", []) or [])
        for binding in bindings:
            info = states.get(binding.course_slug) or {}
            for alias in (binding.course_slug, binding.display_name,
                          getattr(binding, "prefix", "")):
                key = course_archive.normalize_course_key(alias)
                if key and info:
                    archive_lookup[(semester_id, key)] = info
        for binding in bindings:
            def legacy(view=view, binding=binding, sid=semester_id):
                rows: list[dict[str, Any]] = []
                for collector in (_lecture_hits, _brick_hits, _material_hits):
                    try:
                        rows.extend(collector(view, binding, text,
                                              per_semester))
                    except Exception:  # noqa: BLE001 - 单课程容错
                        continue
                out = []
                for row in rows:
                    source_type = str(row.get("type") or "material")
                    if not row.get("semester_id"):
                        row["semester_id"] = sid
                    decorated = _decorate_search_item(
                        row, source_type=source_type,
                        snippet=str(row.get("snippet") or row.get("meta") or ""),
                        tags=row.get("tags") or [],
                        anchor=row.get("anchor") or {})
                    out.append(decorated)
                return out
            tasks.append((semester_id, legacy))
            tasks.append((semester_id, lambda view=view, binding=binding:
                          _question_hits(view, binding, text, per_source)))
    tasks.append((active_sid, lambda: _ddl_hits(workspace, text, per_source)))
    tasks.append((active_sid, lambda: _info_feed_hits(workspace, text,
                                                      per_source)))
    tasks.append((active_sid, lambda: _clip_hits(workspace, text, per_source)))
    tasks.append((active_sid, lambda: _habit_hits(workspace, text,
                                                  per_source)))
    results: list[tuple[str, list[dict[str, Any]]]] = []
    if tasks:
        with ThreadPoolExecutor(max_workers=min(8, len(tasks))) as pool:
            futures = [(sid, pool.submit(_search_safe_collect, fn))
                       for sid, fn in tasks]
            for sid, future in futures:
                try:
                    rows = future.result(timeout=30)
                except Exception:  # noqa: BLE001 - 超时 / 异常按空结果降级
                    rows = []
                results.append((sid, rows))
    all_items: list[dict[str, Any]] = []
    for sid, rows in results:
        for row in rows:
            if not row.get("semester_id"):
                row["semester_id"] = sid or active_sid
            all_items.append(row)

    def _info_for(row: dict[str, Any]) -> dict[str, Any] | None:
        sid = str(row.get("semester_id") or active_sid)
        for key in (row.get("course"), row.get("course_name")):
            norm = course_archive.normalize_course_key(key)
            if norm and (sid, norm) in archive_lookup:
                return archive_lookup[(sid, norm)]
        return None

    course_keys = set()
    if course_filter:
        needle = course_archive.normalize_course_key(course_filter)
        if needle:
            course_keys.add(needle)
        for (sid, key), info in archive_lookup.items():
            if key == needle or (needle and (needle in key or key in needle)):
                course_keys.add(course_archive.normalize_course_key(
                    info.get("slug")))
                course_keys.add(course_archive.normalize_course_key(
                    info.get("name")))
        course_keys = {key for key in course_keys if key}
    filtered_items: list[dict[str, Any]] = []
    for row in all_items:
        info = _info_for(row)
        row["course_archived"] = bool(info.get("archived")) if info else False
        if info:
            row["archive_state"] = str(info.get("state") or "active")
            row["evergreen"] = bool(info.get("evergreen"))
            row["review_active"] = bool(info.get("review_active"))
        if archive_filter == "archived" and not row["course_archived"]:
            continue
        if archive_filter == "active" and row["course_archived"]:
            continue
        if course_filter:
            matched = False
            for key in (row.get("course"), row.get("course_name")):
                norm = course_archive.normalize_course_key(key)
                if norm and any(norm == needle_key or norm in needle_key
                                or needle_key in norm
                                for needle_key in course_keys):
                    matched = True
                    break
            if not matched:
                continue
        filtered_items.append(row)
    all_items = filtered_items
    sections: list[dict[str, Any]] = []
    counts: dict[str, int] = {key: 0 for key in SEARCH_SOURCE_LABELS}
    kept: list[dict[str, Any]] = []
    for source_type, label in SEARCH_SOURCE_LABELS.items():
        rows = [row for row in all_items
                if row.get("source_type") == source_type]
        rows.sort(key=lambda row: (
            0 if row.get("semester_id") == active_sid else 1,
            str(row.get("course_name") or ""),
            str(row.get("title") or "")))
        rows = rows[:per_source]
        if not rows:
            continue
        counts[source_type] = len(rows)
        kept.extend(rows)
        sections.append({
            "source_type": source_type,
            "label": label,
            "category": SEARCH_SOURCE_CATEGORY.get(source_type, source_type),
            "count": len(rows),
            "items": rows,
        })
    if len(kept) > limit:
        remaining = limit
        trimmed_sections = []
        for section in sections:
            section["items"] = section["items"][:max(0, remaining)]
            section["count"] = len(section["items"])
            remaining -= len(section["items"])
            if section["items"]:
                trimmed_sections.append(section)
            if remaining <= 0:
                break
        sections = trimmed_sections
        kept = [item for section in sections for item in section["items"]]
        counts = {key: 0 for key in counts}
        for item in kept:
            st = str(item.get("source_type") or "")
            counts[st] = counts.get(st, 0) + 1
    groups: list[dict[str, Any]] = []
    semester_lookup = {str(entry["id"]): entry for entry in semesters}
    ordered_sids = list(semester_lookup.keys())
    for item in kept:
        sid = str(item.get("semester_id") or active_sid)
        if sid not in semester_lookup:
            ordered_sids.append(sid)
            semester_lookup[sid] = {"id": sid, "display_name": sid or "当前学期"}
    for sid in ordered_sids:
        rows = [item for item in kept
                if str(item.get("semester_id") or active_sid) == sid]
        if not rows:
            continue
        entry = semester_lookup.get(sid) or {"id": sid}
        groups.append({
            "semester_id": sid,
            "display_name": str(entry.get("display_name") or sid or "当前学期"),
            "active": sid == active_sid,
            "items": rows,
        })
    groups.sort(key=lambda group: (not group["active"],
                                   str(group["semester_id"])))
    category_counts = {
        "all": len(kept),
        "notes": counts.get("lecture", 0) + counts.get("brick", 0)
        + counts.get("material", 0),
        "ddl": counts.get("ddl", 0),
        "info_feed": counts.get("info_feed", 0),
        "clips": counts.get("clip", 0),
        "questions": counts.get("question", 0),
        "habits": counts.get("habit", 0),
    }
    categories = [{"id": key, "label": label,
                   "count": category_counts.get(key, 0)}
                  for key, label in SEARCH_CATEGORIES]
    return {"ok": True, "q": text, "total": len(kept), "counts": counts,
            "categories": categories, "groups": groups, "sections": sections,
            "archive_status": archive_filter or "all",
            "course": course_filter}
