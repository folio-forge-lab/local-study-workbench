# -*- coding: utf-8 -*-
"""宿主 Web 数据层：通用「空间 / 资料 / 事务」视图与宿主动作。

学习相关视图（冲刺 / 复习 / 看板 / 考试 / 速查表）由 Study Pack 插件
通过注册表提供；本模块不导入任何学习内核模块。
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..common.atomic import atomic_write_json
from ..common.locking import FileLock
from ..common import review_modes as review_mode_rules
from ..common import exams as exam_catalog
from ..common import semesters as semester_registry
from ..common.net import is_local_host
from ..common.workspace import (
    Workspace,
    request_read_cache,
    resolve_source_root,
    write_sessions_index,
)
from ..contracts.models import ContractError, load_watch_events
from ..notifier import channels as notifier_channels
from ..notifier.queue import list_queue, load_queue, pending_confirms
from ..onboarding import demo_status
from ..planner import (
    PlannerError,
    add_ddl,
    bucketize,
    build_brief,
    complete_ddl,
    list_ddls,
    parse_due,
    reopen_ddl,
    update_ddl,
)
from ..watchers import run_watch
from . import affairs_tools

MATERIAL_STATUSES = {"todo": "未做", "doing": "在做", "done": "已完成"}
MATERIAL_STATUS_ORDER = ("todo", "doing", "done")
MATERIAL_ROOTS = ("materials", "cheatsheets", "imports", "compendiums",
                  "exams", "upstream")
MATERIAL_CATEGORIES = ("真题", "讲义", "复习资料", "导入笔记", "其他")
SPACE_CATEGORY_LABELS = {
    "": "通用", "life": "生活", "project": "项目",
    "work": "工作", "study": "学习",
}
VIDEO_SUFFIXES = {".mp4", ".webm", ".mkv", ".mov", ".m4v"}
AUDIO_SUFFIXES = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"}
MEDIA_SUFFIXES = VIDEO_SUFFIXES | AUDIO_SUFFIXES
PREVIEW_SUFFIXES = {".pdf", ".md", ".markdown", ".txt", ".png", ".jpg",
                    ".jpeg", ".webp", ".gif"} | MEDIA_SUFFIXES
INLINE_SUFFIXES = PREVIEW_SUFFIXES
TIME_RANGE_RE = re.compile(
    r"(?<!\d)(\d{1,2}):([0-5]\d)(?::([0-5]\d))?\s*[-–—~至]\s*"
    r"(\d{1,2}):([0-5]\d)(?::([0-5]\d))?(?!\d)")
TIME_TOKEN_RE = re.compile(r"(?<!\d)(\d{1,2}):([0-5]\d)(?::([0-5]\d))?(?!\d)")
HEADING_MD_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
MEDIA_NAME_RE = re.compile(
    r"[\w\u4e00-\u9fff.\-（）()\[\] ]+\.(?:mp4|webm|mkv|mov|m4v|mp3|wav|m4a|"
    r"ogg|flac|aac)\b", re.I)
YEAR_RE = re.compile(r"(20\d{2})")
MATERIAL_KEY_SEP = "::"
STUDY_ACTIONS = {"bricks.build", "bricks.review", "compendium.build",
                 "exam.paper", "exam.hint", "exam.grade",
                 "review.mode", "independent.checklist",
                 "independent.resource", "coding.mark", "coding.rootcause"}


class WebError(RuntimeError):
    pass


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def space_category_label(category: str) -> str:
    text = str(category or "").strip()
    return SPACE_CATEGORY_LABELS.get(text, text)


def semester_context(workspace: Workspace) -> dict[str, Any]:
    entry = workspace.semester_entry()
    return {
        "id": workspace.semester_id,
        "display_name": str(entry.get("display_name") or workspace.semester_id),
        "start_date": str(entry.get("start_date") or ""),
        "teaching_week": workspace.teaching_week(),
        "active": workspace.semester_id == workspace.active_semester,
        "active_id": workspace.active_semester,
        "layout": workspace.layout_mode,
    }


def _ddl_in_semester(workspace: Workspace):
    active = workspace.active_semester
    mapping = {
        binding.course_slug: (semester_registry.normalize_id_safe(
            binding.semester) or active)
        for binding in workspace.all_courses
    }
    current = workspace.semester_id

    def keep(row: dict[str, Any]) -> bool:
        explicit = semester_registry.normalize_id_safe(row.get("semester"))
        if explicit:
            return explicit == current
        course = str(row.get("course") or "").strip()
        if course and course in mapping:
            return mapping[course] == current
        return current == active

    return keep


def _filter_ddl_buckets(workspace: Workspace, buckets: dict[str, list]
                        ) -> dict[str, list]:
    keep = _ddl_in_semester(workspace)
    return {key: [row for row in rows if keep(row)]
            for key, rows in buckets.items()}


# ------------------------------------------------------------ 空间资料 ----
def materials_state_path(root: Path) -> Path:
    return Path(root) / "state" / "materials_state.json"


def _load_material_status(root: Path) -> dict[str, str]:
    payload = _read_json(materials_state_path(root), {})
    items = payload.get("items") if isinstance(payload, dict) else {}
    if not isinstance(items, dict):
        return {}
    return {str(key): str(value) for key, value in items.items()
            if str(value) in MATERIAL_STATUSES}


def _save_material_status(root: Path, items: dict[str, str]) -> None:
    with FileLock(str(Path(root) / "state" / ".materials.lock"),
                  tag="materials", timeout=10.0):
        atomic_write_json(materials_state_path(root), {
            "schema_version": "1.0",
            "updated_at": _stamp(),
            "items": items,
        })


def _material_key(slug: str, root: str, source_id: str, rel: str) -> str:
    return MATERIAL_KEY_SEP.join((str(slug), str(root), str(source_id),
                                  str(rel).replace("\\", "/")))


def _category_for(folder: str, name: str) -> str:
    text = f"{folder} {name}".casefold()
    rules = (
        ("导入笔记", ("import", "导入")),
        ("真题", ("真题", "试卷", "考题", "exam", "paper", "midterm",
                  "final", "quiz")),
        ("讲义", ("讲义", "课件", "板书", "handout", "slide", "lecture",
                  "notes")),
        ("复习资料", ("复习", "速查", "总结", "摘要", "review", "cheat",
                      "summary", "compendium")),
    )
    for label, tokens in rules:
        if any(token in text for token in tokens):
            return label
    return "其他"


def _year_for(*values: str) -> str:
    for value in values:
        match = YEAR_RE.search(str(value or ""))
        if match:
            return match.group(1)
    return ""


def _media_kind(suffix: str) -> str:
    suffix = str(suffix or "").lower()
    if suffix == ".pdf":
        return "pdf"
    if suffix in (".md", ".markdown", ".txt"):
        return "text"
    if suffix in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        return "image"
    if suffix in VIDEO_SUFFIXES:
        return "video"
    if suffix in AUDIO_SUFFIXES:
        return "audio"
    return "file"


def _material_item(workspace: Workspace, binding, *, root: str, rel: str,
                   name: str, source_id: str = "", category: str = "",
                   year: str = "", title: str = "", status_map=None,
                   extra: dict[str, Any] | None = None) -> dict[str, Any]:
    suffix = Path(name).suffix.lower()
    status = (status_map or {}).get(
        _material_key(binding.course_slug, root, source_id, rel), "todo")
    item = {
        "key": _material_key(binding.course_slug, root, source_id, rel),
        "course": binding.course_slug,
        "course_name": binding.display_name or binding.course_slug,
        "root": root,
        "source_id": source_id,
        "path": rel,
        "name": name,
        "suffix": suffix,
        "category": category or _category_for("", name),
        "year": year or _year_for(name, rel),
        "title": title or Path(name).stem,
        "status": status if status in MATERIAL_STATUSES else "todo",
        "kind": _media_kind(suffix),
        "url": "/api/file?course=%s&root=%s&source=%s&path=%s" % (
            quote(binding.course_slug, safe=""), quote(root, safe=""),
            quote(source_id, safe=""),
            quote(rel.replace("\\", "/"), safe="/")),
        "size": 0,
        "mtime": "",
    }
    if extra:
        item.update(extra)
    return item


def _iter_space_materials(workspace: Workspace, binding,
                          status_map: dict[str, str]
                          ) -> list[dict[str, Any]]:
    course_dir = workspace.course_dir(binding.course_slug)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(item: dict[str, Any], absolute: Path) -> None:
        key = str(absolute.resolve()).casefold()
        if key in seen:
            return
        seen.add(key)
        try:
            stat = absolute.stat()
            item["size"] = int(stat.st_size)
            item["mtime"] = datetime.fromtimestamp(stat.st_mtime).isoformat(
                timespec="seconds")
        except OSError:
            pass
        items.append(item)

    for root_name in ("materials", "cheatsheets", "imports"):
        base = course_dir / root_name
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(base)
            if any(part.startswith(".") or part == "__pycache__"
                   for part in rel.parts):
                continue
            suffix = path.suffix.lower()
            if suffix not in PREVIEW_SUFFIXES:
                continue
            rel_text = rel.as_posix()
            folder = rel.parts[0] if len(rel.parts) > 1 else ""
            if root_name == "imports":
                category = "导入笔记"
            elif root_name == "cheatsheets":
                category = "复习资料"
            else:
                category = _category_for(folder, path.name)
            item = _material_item(
                workspace, binding, root=root_name, rel=rel_text,
                name=path.name, category=category, status_map=status_map)
            add(item, path)

    source_map = {source.source_id: source for source in binding.sources}
    for entry in _sessions_raw(workspace, binding.course_slug).get("sessions") or []:
        if not isinstance(entry, dict):
            continue
        pdf_rel = str(entry.get("notes_pdf") or "").strip()
        source_id = str(entry.get("source_id") or "")
        source = source_map.get(source_id)
        if not pdf_rel or source is None:
            continue
        root = resolve_source_root(source, workspace.root)
        absolute = (root / pdf_rel).resolve()
        try:
            absolute.relative_to(root.resolve())
        except ValueError:
            continue
        if not absolute.is_file():
            continue
        date = str(entry.get("lecture_date") or "")
        item = _material_item(
            workspace, binding, root="upstream", rel=pdf_rel,
            name=absolute.name, source_id=source_id, category="讲义",
            year=_year_for(date, pdf_rel),
            title=str(entry.get("title") or absolute.stem),
            status_map=status_map,
            extra={"lecture_stem": str(entry.get("session_id") or "")})
        add(item, absolute)

    rank = {key: index for index, key in enumerate(MATERIAL_CATEGORIES)}
    items.sort(key=lambda item: (
        rank.get(item["category"], len(rank)),
        -(int(item["year"]) if str(item["year"]).isdigit() else 0),
        item["name"].casefold()))
    return items


def _sessions_raw(workspace: Workspace, slug: str) -> dict[str, Any]:
    payload = _read_json(workspace.paths(slug)["sessions_index"], {})
    return payload if isinstance(payload, dict) else {}


def _lecture_kind(entry: dict[str, Any]) -> tuple[str, str]:
    source_kind = str(entry.get("source_kind") or "").strip()
    title = str(entry.get("title") or "")
    if any(token in title for token in ("真题", "试卷", "考题")):
        return "record", "真题"
    if source_kind == "recitation" or any(
            token in title for token in ("习题课", "习题", "复习课")):
        return "exercise", "习题"
    if source_kind in ("summary", "compendium") or any(
            token in title for token in ("摘要", "总结", "串讲", "速查")):
        return "summary", "摘要"
    return "note", "笔记"


def _space_lectures(workspace: Workspace, binding) -> list[dict[str, Any]]:
    sessions = _sessions_raw(workspace, binding.course_slug)
    source_map = {source.source_id: source for source in binding.sources}
    lectures = []
    for entry in sessions.get("sessions") or []:
        if not isinstance(entry, dict):
            continue
        kind, kind_label = _lecture_kind(entry)
        source_id = str(entry.get("source_id") or "")
        pdf_rel = str(entry.get("notes_pdf") or "").strip()
        pdf = None
        if pdf_rel and source_id in source_map:
            pdf = {
                "root": "upstream",
                "source_id": source_id,
                "path": pdf_rel,
                "name": Path(pdf_rel).name,
                "url": "/api/file?course=%s&root=upstream&source=%s&path=%s" % (
                    quote(binding.course_slug, safe=""),
                    quote(source_id, safe=""),
                    quote(pdf_rel, safe="/")),
            }
        lectures.append({
            "stem": str(entry.get("session_id") or ""),
            "date": entry.get("lecture_date"),
            "title": entry.get("title"),
            "source_kind": entry.get("source_kind"),
            "source_id": source_id,
            "notes_markdown": entry.get("notes_markdown"),
            "kind": kind,
            "kind_label": kind_label,
            "status": entry.get("status") or "",
            "pdf": pdf,
        })
    return lectures


def _space_row(workspace: Workspace, binding,
               status_map: dict[str, str]) -> dict[str, Any]:
    items = _iter_space_materials(workspace, binding, status_map)
    categories = {label: 0 for label in MATERIAL_CATEGORIES}
    statuses = {key: 0 for key in MATERIAL_STATUS_ORDER}
    for item in items:
        categories[item["category"]] = categories.get(item["category"], 0) + 1
        statuses[item["status"]] = statuses.get(item["status"], 0) + 1
    lectures = _space_lectures(workspace, binding)
    return {
        "slug": binding.course_slug,
        "name": binding.display_name or binding.course_slug,
        "category": str(binding.category or ""),
        "category_label": space_category_label(binding.category),
        "domain": binding.domain,
        "semester": binding.semester,
        "semester_id": workspace.semester_of(binding),
        "archived": bool(getattr(binding, "archived", False)),
        "exam": dict(binding.exam or {}),
        "items": items,
        "lectures": lectures,
        "categories": categories,
        "statuses": statuses,
        "years": sorted({item["year"] for item in items if item["year"]},
                        reverse=True),
    }


def spaces_view(workspace: Workspace, registry=None, slug: str = ""
                ) -> dict[str, Any]:
    status_map = _load_material_status(workspace.root)
    bindings = [workspace.binding(slug)] if str(slug or "").strip() else \
        list(workspace.courses)
    rows = [_space_row(workspace, binding, status_map)
            for binding in bindings]
    resolved = review_mode_rules.resolve_all(workspace)
    for row in rows:
        info = resolved.get(row["slug"]) or {}
        mode = str(info.get("review_mode")
                   or review_mode_rules.NO_EXAM_REVIEW_MODE)
        row["review_mode"] = mode
        row["review_mode_label"] = review_mode_rules.review_mode_label(mode)
        row["review_mode_source"] = str(info.get("source") or "")
    if registry is not None:
        rows = registry.extend_spaces(workspace, rows)
    return {"ok": True, "spaces": rows,
            "status_labels": MATERIAL_STATUSES,
            "category_labels": SPACE_CATEGORY_LABELS}


def materials_view(workspace: Workspace, slug: str = "") -> dict[str, Any]:
    """旧版 `/api/materials` 兼容视图（字段与 v1.5 契约一致）。"""
    view = spaces_view(workspace, None, slug)
    courses = [{
        "slug": row["slug"], "name": row["name"], "items": row["items"],
        "categories": row["categories"], "statuses": row["statuses"],
        "years": row["years"],
    } for row in view["spaces"]]
    return {"ok": True, "courses": courses,
            "status_labels": view["status_labels"]}


def _media_root_for(workspace: Workspace, binding) -> Path | None:
    """安全媒体根目录映射：workspace.json.media_roots[slug] -> 只读音视频目录。"""
    raw = (workspace.workspace or {}).get("media_roots")
    if not isinstance(raw, dict):
        return None
    value = raw.get(binding.course_slug) or raw.get(binding.display_name or "")
    if not value:
        return None
    base = Path(str(value)).expanduser()
    try:
        base = (base if base.is_absolute()
                else workspace.root / base).resolve()
    except OSError:
        return None
    return base if base.is_dir() else None


def resolve_material(workspace: Workspace, slug: str, root: str, rel: str,
                     source_id: str = "") -> dict[str, Any]:
    binding = workspace.binding(slug)
    course_dir = workspace.course_dir(binding.course_slug)
    root = str(root or "materials").strip()
    rel = str(rel or "").replace("\\", "/").strip()
    if not rel or "\x00" in rel or rel.startswith("/") or \
            ".." in rel.split("/"):
        raise WebError("资料路径非法。")
    if root in ("materials", "cheatsheets", "imports", "compendiums"):
        base = (course_dir / root).resolve()
        target = (base / rel).resolve()
    elif root == "exams":
        base = (course_dir / "bank" / "exams").resolve()
        target = (base / rel).resolve()
    elif root == "upstream":
        source = next((item for item in binding.sources
                       if item.source_id == str(source_id).strip()), None)
        if source is None:
            raise WebError(f"未找到上游源：{source_id}")
        base = resolve_source_root(source, workspace.root).resolve()
        target = (base / rel).resolve()
    elif root == "media":
        base = _media_root_for(workspace, binding)
        if base is None:
            raise WebError("该空间未配置安全媒体根目录或目录不存在。")
        target = (base / rel).resolve()
    else:
        raise WebError(f"不支持的资料根：{root}")
    try:
        target.relative_to(base)
    except ValueError:
        raise WebError("资料路径越界。") from None
    if not target.is_file():
        raise WebError("资料文件不存在。")
    suffix = target.suffix.lower()
    if root == "media" and suffix not in MEDIA_SUFFIXES:
        raise WebError("媒体根目录仅允许音视频文件。")
    if root == "exams" and suffix not in (".pdf", ".md", ".markdown", ".txt", ".html"):
        raise WebError("试卷目录仅允许读取 PDF / Markdown / HTML 文件。")
    if not (suffix == ".html" and root in ("exams", "compendiums")) \
            and suffix not in PREVIEW_SUFFIXES:
        raise WebError("该文件类型不支持内嵌预览。")
    if suffix not in MEDIA_SUFFIXES and \
            target.stat().st_size > 256 * 1024 * 1024:
        raise WebError("资料文件过大，无法内嵌预览。")
    return {"path": target, "suffix": suffix, "name": target.name}


def set_material_status(workspace: Workspace, slug: str, root: str, rel: str,
                        status: str, source_id: str = "") -> dict[str, Any]:
    status = str(status or "").strip()
    if status not in MATERIAL_STATUSES:
        raise WebError("资料状态必须是 todo / doing / done。")
    resolve_material(workspace, slug, root, rel, source_id)
    key = _material_key(workspace.binding(slug).course_slug, root,
                        source_id, rel)
    with FileLock(str(workspace.root / "state" / ".materials.lock"),
                  tag="materials", timeout=10.0):
        payload = _read_json(materials_state_path(workspace.root), {})
        items = payload.get("items") if isinstance(payload, dict) else {}
        if not isinstance(items, dict):
            items = {}
        items[key] = status
        atomic_write_json(materials_state_path(workspace.root), {
            "schema_version": "1.0",
            "updated_at": _stamp(),
            "items": items,
        })
    return {"ok": True, "key": key, "status": status,
            "status_label": MATERIAL_STATUSES[status]}


# ------------------------------------------------------------------ 概览 ----
def _exam_review_summary(workspace: Workspace, slug: str, mode: str
                         ) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """返回 (轻量复习摘要, 快捷入口)。只读课程目录里的报表文件，不依赖插件内核。"""
    paths = workspace.paths(slug)
    index = _read_json(paths["bricks_index"], {})
    sprint = None
    for lecture in (index.get("lectures") if isinstance(index, dict) else []) or []:
        if not isinstance(lecture, dict):
            continue
        stem = str(lecture.get("lecture_stem") or "")
        title = str(lecture.get("title") or "")
        if lecture.get("source_id") == "sprint" or "冲刺极简卡" in stem \
                or "期末冲刺" in title:
            brick_ids = [str(item.get("brick_id") or "")
                         for item in (lecture.get("bricks") or [])
                         if isinstance(item, dict) and item.get("brick_id")]
            total = len(brick_ids) or int(lecture.get("brick_count") or 0)
            mastery = _read_json(paths["mastery"], {})
            records = mastery.get("bricks") if isinstance(mastery, dict) else {}
            records = records if isinstance(records, dict) else {}
            counts = {"red": 0, "yellow": 0, "green": 0, "unrated": 0}
            for brick_id in brick_ids:
                record = records.get(brick_id)
                status = str(record.get("status") or "").strip().lower() \
                    if isinstance(record, dict) else ""
                counts[status if status in ("red", "yellow", "green")
                       else "unrated"] += 1
            if total > len(brick_ids):
                counts["unrated"] += total - len(brick_ids)
            sprint = {"total": total,
                      "graded": counts["red"] + counts["yellow"] + counts["green"],
                      **counts}
            break

    core_questions = None
    bank = _read_json(paths["question_bank"], {})
    questions = bank.get("questions") if isinstance(bank, dict) else bank
    if isinstance(questions, list):
        rows = [item for item in questions if isinstance(item, dict)]
        if any(str(item.get("exam_scope") or "").strip() for item in rows):
            core_questions = {
                "core": sum(1 for item in rows
                            if str(item.get("exam_scope") or "").strip().lower() == "core"),
                "total": len(rows),
            }

    review: dict[str, Any] | None = None
    if sprint and sprint["total"] > 0:
        review = {"kind": "sprint", **sprint}
    elif core_questions and core_questions["core"] > 0:
        review = {"kind": "core_bank", **core_questions}
    elif mode == "coding":
        review = {"kind": "coding"}

    compendiums_dir = workspace.course_dir(slug) / "compendiums"
    has_sprint_pdf = False
    if compendiums_dir.is_dir():
        has_sprint_pdf = any(
            path.is_file() and path.suffix.lower() == ".pdf"
            and "sprint" in path.name.lower()
            for path in compendiums_dir.iterdir())

    links: list[dict[str, str]] = []
    if has_sprint_pdf:
        links.append({"type": "pdf", "label": "冲刺 PDF"})
    if sprint or core_questions is not None or mode in ("written", "memorization"):
        links.append({"type": "recall", "label": "Recall"})
    if core_questions is not None or mode == "coding":
        links.append({"type": "mock", "label": "模考"})
    return review, links


def exam_rows(workspace: Workspace, *, now: datetime | None = None
              ) -> list[dict[str, Any]]:
    """当前学期考试清单：ddls 考试事件 > sprint_summary > course_meta，按日期+时段升序。"""
    rows = exam_catalog.collect_exam_catalog(workspace, now=now)
    for row in rows:
        review, links = _exam_review_summary(workspace, row["slug"],
                                             row["review_mode"])
        row["review"] = review
        row["links"] = links
    return rows


def overview(workspace: Workspace, registry=None, *,
             now: datetime | None = None,
             _spaces_payload: dict[str, Any] | None = None) -> dict[str, Any]:
    with request_read_cache():
        return _overview_impl(
            workspace, registry=registry, now=now,
            _spaces_payload=_spaces_payload)


def _overview_impl(workspace: Workspace, registry=None, *,
                   now: datetime | None = None,
                   _spaces_payload: dict[str, Any] | None = None
                   ) -> dict[str, Any]:
    now = now or datetime.now()
    rows = (_spaces_payload if _spaces_payload is not None
            else spaces_view(workspace, None))["spaces"]
    spaces = []
    material_total = 0
    for row in rows:
        material_total += len(row["items"])
        spaces.append({
            "slug": row["slug"],
            "name": row["name"],
            "category": row["category"],
            "category_label": row["category_label"],
            "domain": row["domain"],
            "semester": row["semester"],
            "items": len(row["items"]),
            "notes": len(row["lectures"]),
        })
    buckets = _filter_ddl_buckets(
        workspace, bucketize(workspace.root / "ddls.json", now))
    events_path = workspace.root / "watch_events.json"
    events = 0
    if events_path.is_file():
        try:
            events = len(load_watch_events(events_path))
        except ContractError:
            events = 0
    queue = load_queue(workspace.root)["items"]
    pending_action = _read_json(
        workspace.root / "state" / "pending_actions.json", {}).get("pending")
    payload = {
        "ok": True,
        "workspace": {
            "name": str(workspace.workspace.get("workspace_name")
                        or workspace.root.name),
        },
        "semester": semester_context(workspace),
        "spaces": spaces,
        "courses": [{"slug": row["slug"], "name": row["name"]}
                    for row in spaces],
        "totals": {"spaces": len(spaces), "materials": material_total,
                   "bricks": 0, "red": 0, "yellow": 0, "green": 0,
                   "unrated": 0},
        "ddls": {
            "overdue": len(buckets["overdue"]),
            "within_24h": len(buckets["within_24h"]),
            "within_7d": len(buckets["within_7d"]),
        },
        "exams": exam_rows(workspace, now=now),
        "events": events,
        "notify": {
            "queued": sum(1 for item in queue if item.get("status") == "queued"),
            "pending": sum(1 for item in queue if item.get("status") == "pending"),
            "sent": sum(1 for item in queue if item.get("status") == "sent"),
            "confirms": len(pending_confirms(workspace.root)),
        },
        "gateway_pending": bool(pending_action),
        "demo": demo_status(workspace),
        "plugins": registry.describe() if registry is not None
        else {"plugins": [], "nav_tabs": []},
        "widgets": registry.widgets(workspace) if registry is not None else [],
        "generated_at": _stamp(now),
    }
    if registry is not None:
        extension = registry.overview_extension(workspace)
        if isinstance(extension.get("courses"), list):
            payload["courses"] = extension["courses"]
        if isinstance(extension.get("totals"), dict):
            payload["totals"].update(extension["totals"])
        if isinstance(extension.get("study"), dict):
            payload["study"] = extension["study"]
    return payload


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
    stamp = _stamp(moment)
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
    completed_ddls.sort(
        key=lambda row: (str(row.get("completed_at") or ""),
                         str(row.get("due") or ""), int(row.get("id") or 0)),
        reverse=True)
    return {
        "ok": True,
        "semester": semester_context(workspace),
        "ddls": buckets,
        "pending_ddls": pending_ddls,
        "completed_ddls": completed_ddls,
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
        "generated_at": _stamp(now),
    }


def _clock_parts_seconds(first: str, second: str,
                         third: str | None = None) -> float:
    if third is not None:
        return float(int(first) * 3600 + int(second) * 60 + int(third))
    return float(int(first) * 60 + int(second))


def parse_timestamp(value: Any) -> float | None:
    """解析时间戳：秒数、mm:ss 或 hh:mm:ss；非法值返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return max(0.0, float(text))
    match = re.fullmatch(r"(\d{1,2}):([0-5]\d)(?::([0-5]\d))?", text)
    if not match:
        return None
    return _clock_parts_seconds(match.group(1), match.group(2),
                                match.group(3))


def parse_timestamp_range(text: str) -> tuple[float | None, float | None]:
    """从文本中解析时间范围或单个起始时间戳。"""
    body = str(text or "")
    match = TIME_RANGE_RE.search(body)
    if match:
        start = _clock_parts_seconds(match.group(1), match.group(2),
                                     match.group(3))
        end = _clock_parts_seconds(match.group(4), match.group(5),
                                   match.group(6))
        return start, end if end >= start else None
    single = TIME_TOKEN_RE.search(body)
    if single:
        return _clock_parts_seconds(single.group(1), single.group(2),
                                    single.group(3)), None
    return None, None


def format_clock(seconds: float | None) -> str:
    if seconds is None:
        return ""
    total = int(max(0, round(float(seconds))))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _strip_time_markers(text: str) -> str:
    body = TIME_RANGE_RE.sub("", str(text or ""))
    body = TIME_TOKEN_RE.sub("", body)
    body = re.sub(r"[\[\(（【]\s*[-–—~至]?\s*[\]\)）】]", "", body)
    body = re.sub(r"\s{2,}", " ", body).strip(" -–—|·:：")
    return body.strip()


def extract_markdown_sections(markdown: str, *, min_level: int = 2,
                              max_level: int = 4) -> list[dict[str, Any]]:
    """提取 Markdown 标题大纲与时间戳元数据（无时间戳时向后兼容）。"""
    sections: list[dict[str, Any]] = []
    in_fence = False
    for raw_line in str(markdown or "").replace("\r\n", "\n").split("\n"):
        line = raw_line.strip()
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = HEADING_MD_RE.match(line)
        if not match:
            continue
        level = len(match.group(1))
        if level < min_level or level > max_level:
            continue
        raw_title = match.group(2).strip()
        start, end = parse_timestamp_range(raw_title)
        clean = _strip_time_markers(raw_title) or raw_title
        sections.append({
            "index": len(sections),
            "level": level,
            "title": clean,
            "raw_title": raw_title,
            "start_sec": start,
            "end_sec": end,
        })
    for index, section in enumerate(sections):
        if section["start_sec"] is None or section["end_sec"] is not None:
            continue
        for nxt in sections[index + 1:]:
            if nxt["start_sec"] is not None and \
                    nxt["start_sec"] > section["start_sec"]:
                section["end_sec"] = nxt["start_sec"]
                break
    for section in sections:
        section["time_label"] = format_clock(section["start_sec"])
    return sections


def _markdown_media_name(markdown: str) -> str:
    for match in MEDIA_NAME_RE.finditer(str(markdown or "")):
        raw = match.group(0).strip().strip("`\"'“”‘’ ")
        name = Path(raw).name
        if name and Path(name).suffix.lower() in MEDIA_SUFFIXES:
            return name
    return ""


def _resolve_lecture_media(workspace: Workspace, binding, entry: dict[str, Any],
                           source_root: Path, notes_path: Path | None,
                           markdown: str) -> dict[str, Any] | None:
    stem_media_path = str(entry.get("media_path") or "").replace("\\", "/").strip()
    notes_dir = Path(notes_path).parent if notes_path is not None else None
    names: list[str] = []

    def add_name(candidate: str) -> None:
        name = Path(str(candidate or "").replace("\\", "/")).name
        if name and name not in names and \
                Path(name).suffix.lower() in MEDIA_SUFFIXES:
            names.append(name)

    if stem_media_path:
        add_name(stem_media_path)
    add_name(_markdown_media_name(markdown))
    manifest_rel = str(entry.get("manifest_path") or "").strip()
    if manifest_rel:
        try:
            manifest = _read_json((Path(source_root) / manifest_rel).resolve(),
                                  {})
            if isinstance(manifest, dict):
                source_meta = manifest.get("source")
                if isinstance(source_meta, dict):
                    add_name(str(source_meta.get("name") or ""))
        except Exception:  # noqa: BLE001 - 清单不可读时按其它线索降级
            pass
    resolved: tuple[str, str, str, str] | None = None
    media_root = _media_root_for(workspace, binding)
    if stem_media_path:
        materials_dir = (workspace.course_dir(binding.course_slug)
                         / "materials")
        candidates: list[tuple[str, Path]] = []
        if media_root is not None:
            candidates.append(("media", media_root))
        candidates.extend([("upstream", Path(source_root)),
                           ("materials", materials_dir)])
        for root_kind, base in candidates:
            base_resolved = base.resolve()
            try:
                target = (base_resolved / stem_media_path).resolve()
                target.relative_to(base_resolved)
            except (ValueError, OSError):
                continue
            if target.is_file() and target.suffix.lower() in MEDIA_SUFFIXES:
                rel = target.relative_to(base_resolved).as_posix()
                if root_kind == "upstream":
                    resolved = ("upstream", str(entry.get("source_id") or ""),
                                rel, target.name)
                elif root_kind == "media":
                    resolved = ("media", "", rel, target.name)
                else:
                    resolved = ("materials", "", rel, target.name)
                break
    if resolved is None:
        search_roots: list[Path] = []
        if notes_dir is not None:
            search_roots.append(notes_dir)
        if media_root is not None:
            search_roots.append(media_root)
        prefix = str(entry.get("notes_prefix") or binding.prefix or "").strip()
        if prefix:
            search_roots.append(Path(source_root) / prefix)
        search_roots.append(Path(source_root))
        search_roots.append(workspace.course_dir(binding.course_slug)
                            / "materials")
        materials_dir = (workspace.course_dir(binding.course_slug)
                         / "materials").resolve()
        source_resolved = Path(source_root).resolve()
        for name in names:
            found: Path | None = None
            for base in search_roots:
                try:
                    direct = base / name
                    if direct.is_file():
                        found = direct.resolve()
                        break
                    if base.is_dir():
                        for path in base.rglob(name):
                            if path.is_file():
                                found = path.resolve()
                                break
                except OSError:
                    continue
                if found is not None:
                    break
            if found is None:
                continue
            if media_root is not None:
                try:
                    rel = found.relative_to(media_root.resolve()).as_posix()
                    resolved = ("media", "", rel, found.name)
                    break
                except ValueError:
                    pass
            try:
                rel = found.relative_to(source_resolved).as_posix()
                resolved = ("upstream", str(entry.get("source_id") or ""),
                            rel, found.name)
                break
            except ValueError:
                pass
            try:
                rel = found.relative_to(materials_dir).as_posix()
                resolved = ("materials", "", rel, found.name)
                break
            except ValueError:
                continue
    duration = parse_timestamp(entry.get("duration_sec"))
    if resolved is None:
        if not names:
            return None
        return {
            "kind": _media_kind(Path(names[0]).suffix),
            "name": names[0],
            "url": "",
            "available": False,
            "media_path": stem_media_path,
            "duration_sec": duration,
            "start_sec": parse_timestamp(entry.get("media_start_sec")),
            "end_sec": parse_timestamp(entry.get("media_end_sec")),
        }
    root_kind, source_id, rel, name = resolved
    if root_kind == "upstream":
        url = "/api/file?course=%s&root=upstream&source=%s&path=%s" % (
            quote(binding.course_slug, safe=""), quote(source_id, safe=""),
            quote(rel, safe="/"))
    elif root_kind == "media":
        url = "/api/file?course=%s&root=media&path=%s" % (
            quote(binding.course_slug, safe=""), quote(rel, safe="/"))
    else:
        url = "/api/file?course=%s&root=materials&path=%s" % (
            quote(binding.course_slug, safe=""), quote(rel, safe="/"))
    return {
        "kind": _media_kind(Path(name).suffix),
        "name": name,
        "url": url,
        "available": True,
        "media_path": stem_media_path or rel,
        "duration_sec": duration,
        "start_sec": parse_timestamp(entry.get("media_start_sec")),
        "end_sec": parse_timestamp(entry.get("media_end_sec")),
    }


def _safe_lecture_stem(stem: str) -> bool:
    text = str(stem or "").strip()
    if not text or text in (".", ".."):
        return False
    return not any(ch in text for ch in ("/", "\\", "\x00")) and ".." not in text


def _path_within_any(path: Path, roots: list[Path]) -> bool:
    resolved = path.resolve()
    for base in roots:
        try:
            resolved.relative_to(base.resolve())
            return True
        except ValueError:
            continue
    return False


def _resolve_lecture_transcript(workspace: Workspace, binding,
                                entry: dict[str, Any]
                                ) -> tuple[Path | None, int, bool]:
    """探测同讲次关联 transcript.md（严格限制在授权课程或只读源目录内）。"""
    stem = str(entry.get("session_id") or "").strip()
    if not _safe_lecture_stem(stem):
        return None, 0, True
    source_id = str(entry.get("source_id") or "")
    source = next((item for item in binding.sources
                   if item.source_id == source_id), None)
    course_dir = workspace.course_dir(binding.course_slug).resolve()
    allowed_roots = [course_dir]
    source_root: Path | None = None
    if source is not None:
        source_root = resolve_source_root(source, workspace.root).resolve()
        allowed_roots.append(source_root)
    candidates: list[Path] = []
    traversal_detected = False
    explicit_rel = str(entry.get("transcript_markdown") or "").strip()
    if explicit_rel and source_root is not None:
        cand = (source_root / explicit_rel).resolve()
        if _path_within_any(cand, [source_root, course_dir]):
            candidates.append(cand)
        else:
            traversal_detected = True
    manifest_rel = str(entry.get("manifest_path") or "").strip()
    if manifest_rel and source_root is not None:
        mpath = (source_root / manifest_rel).resolve()
        if _path_within_any(mpath, [source_root]):
            manifest_data = _read_json(mpath, {})
            art_rel = str((((manifest_data.get("artifacts") or {})
                            .get("transcript_markdown") or {})
                           .get("path")) or "").strip()
            if art_rel:
                acand = (source_root / art_rel).resolve()
                if _path_within_any(acand, [source_root]):
                    candidates.append(acand)
                else:
                    traversal_detected = True
            candidates.append((mpath.parent / "transcript.md").resolve())
    notes_rel = str(entry.get("notes_markdown") or "").strip()
    if notes_rel and source_root is not None:
        npath = (source_root / notes_rel).resolve()
        if _path_within_any(npath, [source_root]):
            candidates.append((npath.parent / "transcript.md").resolve())
            candidates.append(
                (npath.parent / f"{stem}.transcript.md").resolve())
    candidates.append((course_dir / "transcripts" / stem / "transcript.md").resolve())
    if source_root is not None:
        candidates.append((source_root / "transcripts" / stem / "transcript.md").resolve())
    for cand in candidates:
        if not _path_within_any(cand, allowed_roots):
            traversal_detected = True
            continue
        if cand.is_file() and cand.suffix.lower() in (".md", ".markdown", ".txt"):
            try:
                return cand, int(cand.stat().st_size), False
            except OSError:
                return cand, 0, False
    return None, 0, traversal_detected


def _load_lecture_bricks(workspace: Workspace, slug: str, stem: str
                         ) -> list[dict[str, Any]]:
    if not _safe_lecture_stem(stem):
        return []
    bricks_dir = workspace.paths(slug)["bricks_dir"].resolve()
    target = (bricks_dir / f"{stem}.bricks.json").resolve()
    if not _path_within_any(target, [bricks_dir]) or not target.is_file():
        return []
    payload = _read_json(target, {})
    rows = payload.get("bricks") if isinstance(payload, dict) else []
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        out.append({
            "brick_id": str(item.get("brick_id") or ""),
            "kind": str(item.get("kind") or ""),
            "title": str(item.get("title") or ""),
            "section": str(item.get("section") or ""),
            "body_md": str(item.get("body_md") or "")[:4000],
            "video_ref": item.get("video_ref")
            if isinstance(item.get("video_ref"), dict) else {},
        })
    return out


def lecture_view(workspace: Workspace, slug: str, stem: str) -> dict[str, Any]:
    binding = workspace.binding(slug)
    sessions = _sessions_raw(workspace, binding.course_slug)
    entry = next((item for item in sessions.get("sessions") or []
                  if isinstance(item, dict)
                  and item.get("session_id") == str(stem).strip()), None)
    if entry is None:
        raise WebError(f"未找到讲次：{stem}")
    notes = str(entry.get("notes_markdown") or "").strip()
    if not notes:
        raise WebError("该讲次没有可预览的 Markdown 讲义。")
    source_id = str(entry.get("source_id") or "")
    source = next((item for item in binding.sources
                   if item.source_id == source_id), None)
    if source is None:
        raise WebError(f"未找到来源绑定：{source_id}")
    root = resolve_source_root(source, workspace.root).resolve()
    path = (root / notes).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        raise WebError("讲义路径越出只读源根。") from None
    if not path.is_file():
        raise WebError(f"讲义文件不存在：{notes}")
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    try:
        media = _resolve_lecture_media(workspace, binding, entry, root, path,
                                       text)
    except Exception:  # noqa: BLE001 - 媒体解析失败不影响讲义阅读
        media = None
    sections = extract_markdown_sections(text)
    transcript_path, transcript_bytes, _ = _resolve_lecture_transcript(
        workspace, binding, entry)
    bricks = _load_lecture_bricks(
        workspace, binding.course_slug, str(entry.get("session_id") or stem))
    payload = {
        "ok": True,
        "course": binding.course_slug,
        "stem": str(stem),
        "title": entry.get("title") or stem,
        "date": entry.get("lecture_date") or "",
        "markdown": text[:200_000],
        "source": source_id,
        "media": media,
        "sections": sections,
        "has_transcript": bool(transcript_path is not None),
        "transcript_bytes": int(transcript_bytes),
        "bricks": bricks,
        "duration_sec": (media or {}).get("duration_sec")
        or parse_timestamp(entry.get("duration_sec")),
        "media_path": str(entry.get("media_path")
                          or (media or {}).get("media_path") or ""),
        "start_sec": (media or {}).get("start_sec")
        or parse_timestamp(entry.get("media_start_sec")),
        "end_sec": (media or {}).get("end_sec")
        or parse_timestamp(entry.get("media_end_sec")),
    }
    return payload


def lecture_transcript_view(workspace: Workspace, slug: str, stem: str
                            ) -> tuple[int, dict[str, Any]]:
    """懒加载单讲 transcript.md（严格限制路径不越界到授权课程之外）。"""
    clean_stem = str(stem or "").strip()
    if not str(slug or "").strip() or not clean_stem:
        raise WebError("缺少 course 或 stem 参数。")
    if not _safe_lecture_stem(clean_stem):
        return 403, {
            "ok": False,
            "has_transcript": False,
            "transcript_bytes": 0,
            "markdown": "",
            "error": "原文稿路径越界。",
        }
    try:
        binding = workspace.binding(slug)
    except (ContractError, ValueError):
        return 404, {
            "ok": False,
            "has_transcript": False,
            "transcript_bytes": 0,
            "markdown": "",
            "error": f"未找到课程：{slug}",
        }
    sessions = _sessions_raw(workspace, binding.course_slug)
    entry = next((item for item in sessions.get("sessions") or []
                  if isinstance(item, dict)
                  and item.get("session_id") == clean_stem), None)
    if entry is None:
        return 404, {
            "ok": False,
            "has_transcript": False,
            "transcript_bytes": 0,
            "markdown": "",
            "error": f"未找到讲次：{clean_stem}",
        }
    transcript_path, transcript_bytes, traversal = _resolve_lecture_transcript(
        workspace, binding, entry)
    if traversal and transcript_path is None:
        return 403, {
            "ok": False,
            "has_transcript": False,
            "transcript_bytes": 0,
            "markdown": "",
            "error": "原文稿路径越出授权课程目录。",
        }
    if transcript_path is None:
        return 404, {
            "ok": False,
            "has_transcript": False,
            "transcript_bytes": 0,
            "markdown": "",
            "error": "该讲次暂无原文稿。",
        }
    text = transcript_path.read_text(encoding="utf-8-sig", errors="replace")
    return 200, {
        "ok": True,
        "course": binding.course_slug,
        "stem": clean_stem,
        "has_transcript": True,
        "transcript_bytes": int(transcript_bytes),
        "markdown": text[:400_000],
    }


# ------------------------------------------------------------------ 动作 ----
def run_action(workspace: Workspace, action: str,
               args: dict[str, Any] | None = None, registry=None
               ) -> dict[str, Any]:
    args = args if isinstance(args, dict) else {}
    action = str(action or "").strip()

    def require_course():
        slug = str(args.get("course") or "").strip()
        if not slug:
            raise WebError("缺少 course 参数。")
        return workspace.binding(slug)

    def notify(event: str, item: dict[str, Any]) -> None:
        if registry is None:
            return
        try:
            registry.notify_event(event, {
                "id": item.get("id"), "title": item.get("title"),
                "due": item.get("due"), "start_at": item.get("start_at"),
                "course": item.get("course"),
            })
        except Exception:  # noqa: BLE001 - 广播失败不得回滚写入
            pass

    if action == "material.status":
        binding = require_course()
        return set_material_status(
            workspace, binding.course_slug,
            str(args.get("root") or "materials"),
            str(args.get("path") or ""),
            str(args.get("status") or ""),
            str(args.get("source_id") or ""))
    if action == "ddl.add":
        note = (str(args.get("note")) if args.get("note") is not None
                else str(args.get("notes") or ""))
        source_ref = args.get("source_ref")
        item = add_ddl(
            workspace.root / "ddls.json",
            course=str(args.get("course") or ""),
            title=str(args.get("title") or ""),
            due=str(args.get("due") or ""),
            start_at=str(args.get("start_at") or ""),
            kind=str(args.get("kind") or ""),
            place=str(args.get("place") or ""),
            location=str(args.get("location") or ""),
            note=note,
            repeat=str(args.get("repeat") or ""),
            priority=str(args.get("priority") or ""),
            semester=str(args.get("semester")
                         or workspace.semester_id or ""),
            source_label=str(args.get("source_label") or "web"),
            due_confirmed=(bool(args["due_confirmed"])
                           if "due_confirmed" in args
                           and args["due_confirmed"] is not None else None),
            raw_time_phrase=str(args.get("raw_time_phrase") or ""),
            source_ref=source_ref if isinstance(source_ref, dict) else None)
        notify("ddl.added", item)
        return {"ok": True, "item": item}
    if action == "ddl.get":
        raw_id = args.get("id") if args.get("id") not in (None, "") \
            else args.get("ddl_id")
        try:
            target = int(str(raw_id).strip().lstrip("#＃"))
        except (TypeError, ValueError):
            raise WebError("ddl.get 需要整数 id。") from None
        from ..planner.ddl import load_items
        rows = [item.to_dict() for item in load_items(
            workspace.root / "ddls.json")]
        item = next((row for row in rows
                     if int(row.get("id") or 0) == target), None)
        if item is None:
            raise WebError(f"未找到 DDL #{target}。")
        view = dict(item)
        view["end_at"] = str(item.get("due") or "")
        view["notes"] = str(item.get("note") or "")
        view["location"] = (str(item.get("location") or "").strip()
                            or str(item.get("place") or "").strip())
        return {"ok": True, "item": view, **view}
    if action == "ddl.update":
        fields = {key: args[key] for key in (
            "course", "title", "due", "start_at", "status", "kind", "place",
            "location", "link", "note", "source_label", "time_precision",
            "repeat", "priority", "due_confirmed", "confirmed_at",
            "raw_time_phrase", "source_ref")
            if key in args and args[key] is not None}
        if "note" not in fields and "notes" in args \
                and args["notes"] is not None:
            fields["note"] = args["notes"]
        if not fields:
            raise WebError("没有可更新的字段。")
        item = update_ddl(workspace.root / "ddls.json", args.get("id"),
                          **fields)
        notify("ddl.updated", item)
        return {"ok": True, "item": item}
    if action == "ddl.complete":
        item = complete_ddl(workspace.root / "ddls.json", args.get("id"),
                            by="web")
        notify("ddl.completed", item)
        return {"ok": True, "item": item}
    if action in ("ddl.reopen", "ddl.uncomplete"):
        item = reopen_ddl(workspace.root / "ddls.json", args.get("id"),
                          remove_next_id=args.get("next_id"))
        notify("ddl.updated", item)
        return {"ok": True, "item": item}
    if action == "brief.build":
        return build_brief(workspace.root)
    if action == "watchers.run":
        return run_watch(
            workspace.root, targets=args.get("targets") or None,
            force=bool(args.get("force")),
            dry_run=bool(args.get("dry_run", True)))
    if action == "notifier.flush":
        return notifier_channels.flush(
            workspace.root, workspace, channel=args.get("channel") or None,
            limit=int(args.get("limit") or 10),
            dry_run=bool(args.get("dry_run", True)))
    if action == "sessions.refresh":
        binding = require_course()
        path, payload = write_sessions_index(workspace, binding.course_slug)
        return {"ok": True, "path": str(path),
                "counts": payload.get("counts", {})}

    if registry is not None:
        plugin_actions = registry.actions()
        handler = plugin_actions.get(action)
        if handler is not None:
            return handler(workspace, args)
    if action in STUDY_ACTIONS:
        raise WebError("该动作属于尚未启用的学习插件（Study Pack）；"
                       "请在右上角「插件中心」启用后重试。")
    raise WebError(f"不支持的控制台动作：{action}")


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
            "generated_at": _stamp(moment)}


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
    stamp = _stamp(moment)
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


# ------------------------------------------------------------ 学期与检索 ----
def semesters_view(workspace: Workspace) -> dict[str, Any]:
    payload = workspace.semester_view()
    for entry in payload.get("semesters") or []:
        entry["course_count"] = len(workspace.courses_for(entry["id"]))
    payload["ok"] = True
    return payload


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


def _search_plugin_enabled(root: Path, plugin_id: str) -> bool:
    """可选插件搜索容错：状态文件缺失时按数据存在性尝试，明确停用则跳过。"""
    state_file = Path(root) / "state" / "plugins.json"
    if not state_file.is_file():
        return True
    payload = _read_json(state_file, None)
    if not isinstance(payload, dict):
        return True
    plugins = payload.get("plugins")
    table = plugins if isinstance(plugins, dict) else payload
    entry = table.get(plugin_id)
    if isinstance(entry, dict) and isinstance(entry.get("enabled"), bool):
        return bool(entry.get("enabled"))
    return False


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
        from ..planner.ddl import load_items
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
               *, limit: int = 40) -> dict[str, Any]:
    """跨学期 / 跨插件统一搜索：讲次、砖块、资料、DDL、资讯、剪藏、习惯与题库。"""
    from concurrent.futures import ThreadPoolExecutor

    text = str(query or "").strip()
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
    for entry in semesters:
        semester_id = str(entry["id"])
        view = workspace if semester_id == active_sid else Workspace.open(
            workspace.root, semester=semester_id)
        for binding in view.courses:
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
            "categories": categories, "groups": groups, "sections": sections}


def assistant_tools(workspace: Workspace, registry=None) -> list[dict[str, Any]]:
    """AI 助手抽屉展示的本地工具能力目录（宿主 + 已启用插件）。"""
    tools: list[dict[str, Any]] = [
        {"id": "status", "label": "工作区总览", "usage": "/status",
         "summary": "当前学期、空间与待办统计", "kind": "read",
         "plugin_id": ""},
        {"id": "today", "label": "今日待办", "usage": "/today",
         "summary": "今日待办与 24 小时内到期 DDL", "kind": "read",
         "plugin_id": ""},
        {"id": "ddl", "label": "待办清单", "usage": "/ddl [list] [bucket]",
         "summary": "查看 / 新增 / 更新 / 完成待办", "kind": "read",
         "plugin_id": ""},
        {"id": "exam_list", "label": "考试清单", "usage": "助手只读工具",
         "summary": "合并课程元数据、冲刺摘要与 DDL 考试事件，标出是否已在待办",
         "kind": "read", "plugin_id": ""},
        {"id": "ddl_get", "label": "按 #id 精确直查",
         "usage": "助手只读工具 ddl_get(id)",
         "summary": "按 #id 精确查询单条 DDL（绕过 kind/status/分页过滤，返回 location/time_precision/正文摘要）",
         "kind": "read", "plugin_id": ""},
        {"id": "resolve_exam_room", "label": "按学号解析考场",
         "usage": "助手只读工具 resolve_exam_room(ddl_id)",
         "summary": "读取本地私有学号与公告正文，按阈值/区间/其余规则确定性解析考场（不猜、不回显学号）",
         "kind": "read", "plugin_id": ""},
    ]
    enabled: set[str] = set()
    if registry is not None:
        try:
            enabled = {manifest.plugin_id
                       for manifest in registry.enabled_manifests()}
        except Exception:  # noqa: BLE001 - 插件状态不可读时仅展示宿主工具
            enabled = set()
    if registry is None or "study_pack" in enabled:
        tools.extend([
            {"id": "brick", "label": "知识砖检索与评级",
             "usage": "/brick <关键词或 brick_id>",
             "summary": "检索知识砖并按红 / 黄 / 绿标记掌握度",
             "kind": "read", "plugin_id": "study_pack"},
            {"id": "mock", "label": "模拟组卷",
             "usage": "/mock <课程> [题量]",
             "summary": "按题库生成笔试 / OJ 限时练习卷",
             "kind": "read", "plugin_id": "study_pack"},
        ])
    if registry is not None:
        try:
            for entry in registry.gateway_commands():
                name = str(entry.get("name") or "").strip()
                if not name:
                    continue
                usage = str(entry.get("usage") or ("/" + name))
                tools.append({
                    "id": "plugin:" + name,
                    "label": usage,
                    "usage": usage,
                    "summary": str(entry.get("summary") or ""),
                    "kind": "read" if entry.get("write") is False
                    else "write",
                    "plugin_id": str(entry.get("plugin_id") or ""),
                })
        except Exception:  # noqa: BLE001 - 单个插件指令异常不影响目录
            pass
    return tools


# -------------------------------------------------------------- 日历导出 ----
def calendar_text(workspace: Workspace, *, now: datetime | None = None
                  ) -> str:
    from ..planner import build_calendar
    result = build_calendar(workspace, now=now, sync=False)
    return Path(result["ics_path"]).read_text(encoding="utf-8")


# -------------------------------------------------------------- 聊天隔离 ----
def chat_path(root: Path) -> Path:
    return root / "state" / "web_chat_history.json"


def load_chat(root: Path, session: str | None = None) -> list[dict[str, Any]]:
    payload = _read_json(chat_path(root), {})
    messages = payload.get("messages") if isinstance(payload, dict) else []
    rows = [dict(item) for item in messages or []
            if isinstance(item, dict) and item.get("content")]
    if session is not None:
        rows = [item for item in rows
                if str(item.get("session") or "web") == session]
    return rows


def append_chat(root: Path, user: str, assistant: str,
                *, now: datetime | None = None,
                session: str = "web",
                assistant_meta: dict[str, Any] | None = None) -> None:
    stamp = _stamp(now)
    with FileLock(str(root / "state" / ".web.lock"), tag="web-chat",
                  timeout=10.0):
        payload = _read_json(chat_path(root), {})
        messages = payload.get("messages") if isinstance(payload, dict) else []
        messages = [dict(item) for item in messages or []
                    if isinstance(item, dict)]
        messages.append({"role": "user", "content": user, "at": stamp,
                         "session": session})
        assistant_row: dict[str, Any] = {
            "role": "assistant", "content": assistant,
            "at": stamp, "session": session,
        }
        if isinstance(assistant_meta, dict):
            from ..gateway import tool_trace as _tool_trace
            for key in ("traces", "index_map", "list_message_id",
                        "index_expires_at", "items_preview"):
                val = assistant_meta.get(key)
                if val in (None, [], {}):
                    continue
                if key == "traces":
                    compact = _tool_trace.compact_traces_for_history(val)
                    if compact:
                        assistant_row[key] = compact
                else:
                    assistant_row[key] = val
        messages.append(assistant_row)
        atomic_write_json(chat_path(root), {
            "schema_version": "1.0",
            "updated_at": stamp,
            "messages": messages[-200:],
        })


def _workspace_gateway_config(root: Path) -> dict[str, Any]:
    try:
        payload = json.loads((root / "workspace.json").read_text(
            encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    gateway = payload.get("gateway") if isinstance(payload, dict) else None
    return gateway if isinstance(gateway, dict) else {}


def _gateway_base(root: Path | None = None) -> str:
    """显式配置的网关地址：环境变量优先，其次当前工作区 workspace.json.gateway.*。

    不再默认回退到 localhost:8766：否则自定义 --data-dir 的独立实例会串读
    同机其他工作区的网关会话。未显式配置时 chat() 始终走本地路由。
    """
    env = str(os.environ.get("STUDY_GATEWAY_URL") or "").strip()
    if env:
        return env.rstrip("/")
    if root is None:
        return ""
    config = _workspace_gateway_config(Path(root))
    for key in ("base_url", "url", "gateway_url", "endpoint", "command_url"):
        value = str(config.get(key) or "").strip()
        if value:
            return value.rstrip("/")
    return ""


def _gateway_token(root: Path) -> str:
    path = root / "state" / "gateway_token.txt"
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        token = ""
    if token:
        return token
    try:
        payload = json.loads((root / "workspace.json").read_text(
            encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return ""
    gateway = payload.get("gateway") if isinstance(payload, dict) else None
    return str((gateway or {}).get("token") or "").strip() \
        if isinstance(gateway, dict) else ""


def _post_json(url: str, payload: dict[str, Any], *, token: str = "",
               timeout: float = 75.0) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
        headers["X-Gateway-Token"] = token
    request = urllib.request.Request(url, data=body, headers=headers,
                                     method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        raw = resp.read()
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise WebError("远端接口返回格式异常。")
    return data


def chat(workspace: Workspace, message: str,
         session: str = "web",
         attachment_ids: list[Any] | None = None,
         mail_hook: Any = None,
         ui_context: dict[str, Any] | None = None,
         debug_trace: bool = False,
         request_id: str = "") -> dict[str, Any]:
    """网页助手：仅显式配置网关地址时转发，其余始终使用本工作区本地路由。"""
    from ..gateway import tool_trace

    text = str(message or "").strip()
    if not text:
        raise WebError("消息不能为空。")
    session = session or "web"
    ids = ([str(item).strip() for item in attachment_ids if str(item).strip()]
           if isinstance(attachment_ids, (list, tuple)) else [])
    ui_context = ui_context if isinstance(ui_context, dict) else None
    req_id = str(request_id or "").strip()
    response: dict[str, Any] | None = None
    gateway_base = _gateway_base(workspace.root)
    if gateway_base:
        try:
            remote_payload: dict[str, Any] = {"text": text, "session": session}
            if req_id:
                remote_payload["request_id"] = req_id
            if ids:
                remote_payload["attachment_ids"] = ids
            if ui_context:
                remote_payload["ui_context"] = ui_context
            if debug_trace:
                remote_payload["debug_trace"] = True
            remote = _post_json(
                gateway_base + "/api/bot/command",
                remote_payload,
                token=_gateway_token(workspace.root))
            if isinstance(remote, dict):
                response = remote
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
                OSError, json.JSONDecodeError, WebError):
            response = None
    if response is None:
        from ..gateway.router import CommandRouter
        local_payload: dict[str, Any] = {"text": text, "session": session}
        if req_id:
            local_payload["request_id"] = req_id
        if ids:
            local_payload["attachment_ids"] = ids
        if ui_context:
            local_payload["ui_context"] = ui_context
        if debug_trace:
            local_payload["debug_trace"] = True
        response = CommandRouter(workspace, mail_hook=mail_hook).handle(
            local_payload)
    reply = str(response.get("message") or "（无回复）")
    raw_traces = response.get("traces")
    if raw_traces is None and response.get("trace") is not None:
        raw_traces = response.get("trace")
    traces = tool_trace.sanitize_traces(raw_traces)
    assistant_meta: dict[str, Any] = {}
    if traces:
        assistant_meta["traces"] = traces
    for key in ("index_map", "list_message_id", "index_expires_at",
                "items_preview"):
        if response.get(key) not in (None, [], {}):
            assistant_meta[key] = response[key]
    append_chat(workspace.root, text, reply, session=session,
                assistant_meta=assistant_meta or None)
    result_payload = response.get("result")
    mail_draft = response.get("mail_draft")
    if mail_draft is None and isinstance(result_payload, dict):
        mail_draft = result_payload.get("mail_draft")
    return {"ok": True, "reply": reply, "response": response,
            "confirm": response.get("confirm"),
            "mail_draft": mail_draft,
            "attachment_ids": ids,
            "session": response.get("session") or session,
            "trace": response.get("trace"),
            "traces": traces,
            "index_map": response.get("index_map"),
            "list_message_id": response.get("list_message_id"),
            "index_expires_at": response.get("index_expires_at"),
            "items_preview": response.get("items_preview"),
            "history": load_chat(workspace.root, session)[-20:]}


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
        remote = _post_json(webhook, body,
                            token=_gateway_token(workspace.root),
                            timeout=90.0)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
            OSError, json.JSONDecodeError) as exc:
        raise WebError(f"投递钩子调用失败：{exc}") from exc
    if not remote.get("ok"):
        error = remote.get("error") or remote.get("message") or "未知错误"
        raise WebError(f"投递失败：{error}")
    return {"ok": True, "reply": str(remote.get("message") or "已投递。"),
            "remote": remote.get("result") or {}}


UI_PREFS_FILE = Path("state") / "ui_prefs.json"
_UI_PREFS_LOCK = threading.Lock()
_UI_PREF_AFFAIRS_VIEWS = {"list", "calendar"}
_UI_PREF_TRACE_LEVELS = {"concise", "detailed", "compact", "detail", "full"}
MAX_EXAM_BASKET_ITEMS = 100
DEFAULT_UI_PREFS = {
    "affairs_view": "list",
    "cal_compact_hours": False,
    "chat_trace_level": "concise",
    "exam_basket": [],
}


def _normalize_exam_basket(items: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in items:
        if not isinstance(raw, dict):
            continue
        item_id = str(
            raw.get("item_id") or raw.get("id")
            or raw.get("question_id") or raw.get("brick_id") or ""
        ).strip()[:120]
        if not item_id:
            continue
        kind = (str(raw.get("kind") or raw.get("source_type")
                    or "question").strip().lower()[:40] or "question")
        course = str(raw.get("course") or "").strip()[:80]
        dedupe_kind = "question" if kind == "question" else "brick"
        dedupe_key = (course, dedupe_kind, item_id)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        title = str(raw.get("title") or item_id).strip()[:200]
        source_stem = str(
            raw.get("source_stem") or raw.get("lecture_stem")
            or raw.get("stem") or ""
        ).strip()[:120]
        raw_blank = raw.get("blank_lines", 2)
        if isinstance(raw_blank, bool):
            blank_lines = 2
        else:
            try:
                blank_lines = max(0, min(8, int(round(float(raw_blank)))))
            except (ValueError, TypeError):
                blank_lines = 2
        normalized.append({
            "item_id": item_id,
            "kind": kind,
            "course": course,
            "title": title,
            "source_stem": source_stem,
            "blank_lines": blank_lines,
        })
        if len(normalized) >= MAX_EXAM_BASKET_ITEMS:
            break
    return normalized


def _default_ui_prefs() -> dict[str, Any]:
    return {
        "affairs_view": DEFAULT_UI_PREFS["affairs_view"],
        "cal_compact_hours": DEFAULT_UI_PREFS["cal_compact_hours"],
        "chat_trace_level": DEFAULT_UI_PREFS["chat_trace_level"],
        "exam_basket": [],
    }


def _validate_ui_pref_entry(key: str, value: Any, *, strict: bool) -> Any:
    if key == "affairs_view":
        text = str(value or "").strip().lower() if isinstance(value, str) else ""
        if text in _UI_PREF_AFFAIRS_VIEWS:
            return text
        if strict:
            raise WebError("affairs_view 仅支持 list 或 calendar。")
        return DEFAULT_UI_PREFS["affairs_view"]
    if key == "cal_compact_hours":
        if isinstance(value, bool):
            return value
        if strict:
            raise WebError("cal_compact_hours 必须是布尔值。")
        return DEFAULT_UI_PREFS["cal_compact_hours"]
    if key == "chat_trace_level":
        text = str(value or "").strip().lower() if isinstance(value, str) else ""
        if text in _UI_PREF_TRACE_LEVELS:
            return text
        if strict:
            raise WebError("chat_trace_level 仅支持 concise / detailed / full。")
        return DEFAULT_UI_PREFS["chat_trace_level"]
    if key == "exam_basket":
        if isinstance(value, list) and all(isinstance(row, dict) for row in value):
            return _normalize_exam_basket(value)
        if strict:
            raise WebError("exam_basket 必须是对象数组。")
        return []
    return None


def _read_ui_prefs_locked(root: Path) -> dict[str, Any]:
    path = root / UI_PREFS_FILE
    base = _default_ui_prefs()
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return base
    source = raw.get("prefs") if isinstance(raw, dict) and isinstance(
        raw.get("prefs"), dict) else raw
    if not isinstance(source, dict):
        return base
    for key in DEFAULT_UI_PREFS:
        if key in source:
            base[key] = _validate_ui_pref_entry(key, source[key], strict=False)
    return base


def get_ui_prefs(workspace: Workspace) -> dict[str, Any]:
    """读取跨设备 UI 偏好（state/ui_prefs.json），缺省或损坏时返回安全默认值。"""
    with _UI_PREFS_LOCK:
        return _read_ui_prefs_locked(Path(workspace.root))


def update_ui_prefs(workspace: Workspace,
                    payload: dict[str, Any]) -> dict[str, Any]:
    """局部更新跨设备 UI 偏好：仅接收白名单键，未知键按前向兼容规则静默忽略。"""
    if not isinstance(payload, dict):
        raise WebError("请求体必须是 JSON 对象。")
    incoming = payload.get("prefs") if isinstance(
        payload.get("prefs"), dict) else payload
    root = Path(workspace.root)
    with _UI_PREFS_LOCK:
        prefs = _read_ui_prefs_locked(root)
        changed = False
        for key in DEFAULT_UI_PREFS:
            if key in incoming:
                prefs[key] = _validate_ui_pref_entry(
                    key, incoming[key], strict=True)
                changed = True
        if changed or not (root / UI_PREFS_FILE).is_file():
            atomic_write_json(
                root / UI_PREFS_FILE,
                {"schema_version": "1.0", "prefs": prefs},
            )
        return prefs

