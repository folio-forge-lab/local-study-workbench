# -*- coding: utf-8 -*-
"""宿主 Web 数据层：通用「空间 / 资料 / 事务」视图与宿主动作。

学习相关视图（冲刺 / 复习 / 看板 / 考试 / 速查表）由 Study Pack 插件
通过注册表提供；本模块不导入任何学习内核模块。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..common.atomic import atomic_write_json
from ..common.locking import FileLock
from ..common import semesters as semester_registry
from ..common.workspace import (
    Workspace,
    resolve_source_root,
    write_sessions_index,
)
from ..contracts.models import ContractError, load_watch_events
from ..notifier import channels as notifier_channels
from ..notifier.queue import list_queue, load_queue, pending_confirms
from ..onboarding import demo_status
from ..planner import (
    add_ddl,
    bucketize,
    build_brief,
    complete_ddl,
    list_ddls,
    update_ddl,
)
from ..watchers import run_watch
from . import affairs_tools

MATERIAL_STATUSES = {"todo": "未做", "doing": "在做", "done": "已完成"}
MATERIAL_STATUS_ORDER = ("todo", "doing", "done")
MATERIAL_ROOTS = ("materials", "cheatsheets", "imports", "upstream")
MATERIAL_CATEGORIES = ("真题", "讲义", "复习资料", "导入笔记", "其他")
SPACE_CATEGORY_LABELS = {
    "": "通用", "life": "生活", "project": "项目",
    "work": "工作", "study": "学习",
}
PREVIEW_SUFFIXES = {".pdf", ".md", ".markdown", ".txt", ".png", ".jpg",
                    ".jpeg", ".webp", ".gif"}
INLINE_SUFFIXES = PREVIEW_SUFFIXES
YEAR_RE = re.compile(r"(20\d{2})")
MATERIAL_KEY_SEP = "::"
STUDY_ACTIONS = {"bricks.build", "bricks.review", "compendium.build",
                 "exam.paper", "exam.hint", "exam.grade"}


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
    if suffix == ".pdf":
        return "pdf"
    if suffix in (".md", ".markdown", ".txt"):
        return "text"
    if suffix in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        return "image"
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


def resolve_material(workspace: Workspace, slug: str, root: str, rel: str,
                     source_id: str = "") -> dict[str, Any]:
    binding = workspace.binding(slug)
    course_dir = workspace.course_dir(binding.course_slug)
    root = str(root or "materials").strip()
    rel = str(rel or "").replace("\\", "/").strip()
    if not rel or "\x00" in rel or rel.startswith("/") or \
            ".." in rel.split("/"):
        raise WebError("资料路径非法。")
    if root in ("materials", "cheatsheets", "imports"):
        base = (course_dir / root).resolve()
        target = (base / rel).resolve()
    elif root == "upstream":
        source = next((item for item in binding.sources
                       if item.source_id == str(source_id).strip()), None)
        if source is None:
            raise WebError(f"未找到上游源：{source_id}")
        base = resolve_source_root(source, workspace.root).resolve()
        target = (base / rel).resolve()
    else:
        raise WebError(f"不支持的资料根：{root}")
    try:
        target.relative_to(base)
    except ValueError:
        raise WebError("资料路径越界。") from None
    if not target.is_file():
        raise WebError("资料文件不存在。")
    if target.suffix.lower() not in PREVIEW_SUFFIXES:
        raise WebError("该文件类型不支持内嵌预览。")
    if target.stat().st_size > 256 * 1024 * 1024:
        raise WebError("资料文件过大，无法内嵌预览。")
    return {"path": target, "suffix": target.suffix.lower(),
            "name": target.name}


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
def overview(workspace: Workspace, registry=None, *,
             now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    rows = spaces_view(workspace, None)["spaces"]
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


def affairs_view(workspace: Workspace, *, now: datetime | None = None
                 ) -> dict[str, Any]:
    now = now or datetime.now()
    buckets = _filter_ddl_buckets(
        workspace, bucketize(workspace.root / "ddls.json", now))
    material_courses = spaces_view(workspace, None)["spaces"]
    attachments = {
        row["slug"]: [item for item in row["items"] if item["kind"] == "pdf"][:8]
        for row in material_courses
    }

    def norm(text: Any) -> str:
        return re.sub(r"[\s（）()【】\[\]_\-·.]+", "",
                      str(text or "")).casefold()

    alias: dict[str, str] = {}
    for binding in workspace.courses:
        alias[norm(binding.course_slug)] = binding.course_slug
        if binding.display_name:
            alias[norm(binding.display_name)] = binding.course_slug

    def attach(row: dict[str, Any]) -> dict[str, Any]:
        raw = str(row.get("course") or "").strip()
        slug = alias.get(norm(raw), raw)
        row["attachments"] = attachments.get(slug, [])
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
    queue_items = list_queue(workspace.root)
    rules = _read_json(workspace.root / "watch_rules.json", {})
    calendar_path = workspace.root / "calendar.ics"
    pending_ddls = [attach(item) for item in
                    list_ddls(workspace.root / "ddls.json",
                              bucket="pending", now=now)]
    keep = _ddl_in_semester(workspace)
    pending_ddls = [row for row in pending_ddls if keep(row)]
    return {
        "ok": True,
        "semester": semester_context(workspace),
        "ddls": buckets,
        "pending_ddls": pending_ddls,
        "brief": affairs_tools.latest_brief(workspace),
        "notify_detail": affairs_tools.notify_detail(workspace),
        "sync": affairs_tools.sync_summary(workspace),
        "parse_pending": affairs_tools.pending_parse_count(workspace),
        "events": events[:20],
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
    return {
        "ok": True,
        "course": binding.course_slug,
        "stem": str(stem),
        "title": entry.get("title") or stem,
        "date": entry.get("lecture_date") or "",
        "markdown": text[:200_000],
        "source": source_id,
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

    if action == "material.status":
        binding = require_course()
        return set_material_status(
            workspace, binding.course_slug,
            str(args.get("root") or "materials"),
            str(args.get("path") or ""),
            str(args.get("status") or ""),
            str(args.get("source_id") or ""))
    if action == "ddl.add":
        return {"ok": True, "item": add_ddl(
            workspace.root / "ddls.json",
            course=str(args.get("course") or ""),
            title=str(args.get("title") or ""),
            due=str(args.get("due") or ""),
            kind=str(args.get("kind") or ""),
            place=str(args.get("place") or ""),
            note=str(args.get("note") or ""),
            repeat=str(args.get("repeat") or ""),
            semester=str(args.get("semester")
                         or workspace.semester_id or ""),
            source_label=str(args.get("source_label") or "web"))}
    if action == "ddl.update":
        fields = {key: args[key] for key in (
            "course", "title", "due", "status", "kind", "place", "link",
            "note", "source_label", "time_precision", "repeat")
            if key in args and args[key] is not None}
        if not fields:
            raise WebError("没有可更新的字段。")
        return {"ok": True, "item": update_ddl(
            workspace.root / "ddls.json", args.get("id"), **fields)}
    if action == "ddl.complete":
        return {"ok": True, "item": complete_ddl(
            workspace.root / "ddls.json", args.get("id"), by="web")}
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


# ------------------------------------------------------------ 学期与检索 ----
def semesters_view(workspace: Workspace) -> dict[str, Any]:
    payload = workspace.semester_view()
    for entry in payload.get("semesters") or []:
        entry["course_count"] = len(workspace.courses_for(entry["id"]))
    payload["ok"] = True
    return payload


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
        rows.append({
            "type": "lecture",
            "semester_id": workspace.semester_of(binding),
            "course": binding.course_slug,
            "course_name": binding.display_name or binding.course_slug,
            "title": title,
            "stem": stem,
            "meta": " · ".join(part for part in (
                str(entry.get("lecture_date") or ""),
                str(entry.get("source_kind") or ""),
                stem) if part),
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
            rows.append({
                "type": "brick",
                "semester_id": workspace.semester_of(binding),
                "course": binding.course_slug,
                "course_name": binding.display_name or binding.course_slug,
                "title": title,
                "stem": str(lecture.get("lecture_stem") or ""),
                "meta": " · ".join(part for part in (
                    str(lecture.get("date") or ""),
                    "知识砖",
                    str(brick.get("kind") or "")) if part),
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
        rows.append({
            "type": "material",
            "semester_id": workspace.semester_of(binding),
            "course": binding.course_slug,
            "course_name": binding.display_name or binding.course_slug,
            "title": str(item.get("name") or item.get("title") or ""),
            "stem": "",
            "url": str(item.get("url") or ""),
            "kind": str(item.get("kind") or ""),
            "meta": " · ".join(part for part in (
                str(item.get("category") or ""),
                str(item.get("year") or "")) if part),
        })
    return rows


def search_all(workspace: Workspace, query: str,
               *, limit: int = 40) -> dict[str, Any]:
    """跨学期全局搜索：讲次标题、知识砖标题与资料文件名。"""
    text = str(query or "").strip()
    if len(text) < 1:
        return {"ok": True, "q": text, "total": 0, "groups": []}
    per_semester = max(6, limit // max(1, len(
        workspace.semesters.get("semesters") or [1])))
    groups: list[dict[str, Any]] = []
    total = 0
    for entry in workspace.semesters.get("semesters") or []:
        semester_id = entry["id"]
        view = Workspace.open(workspace.root, semester=semester_id)
        items: list[dict[str, Any]] = []
        for binding in view.courses:
            for collector in (_lecture_hits, _brick_hits, _material_hits):
                remaining = per_semester - len(items)
                if remaining <= 0:
                    break
                items.extend(collector(view, binding, text, remaining))
        if not items:
            continue
        total += len(items)
        groups.append({
            "semester_id": semester_id,
            "display_name": entry.get("display_name") or semester_id,
            "active": semester_id == workspace.active_semester,
            "items": items[:per_semester],
        })
    groups.sort(key=lambda group: (not group["active"], group["semester_id"]))
    return {"ok": True, "q": text, "total": total, "groups": groups}


# -------------------------------------------------------------- 日历导出 ----
def calendar_text(workspace: Workspace, *, now: datetime | None = None
                  ) -> str:
    from ..planner import build_calendar
    result = build_calendar(workspace, now=now, sync=False)
    return Path(result["ics_path"]).read_text(encoding="utf-8")


# -------------------------------------------------------------- 聊天隔离 ----
def chat_path(root: Path) -> Path:
    return root / "state" / "web_chat_history.json"


def load_chat(root: Path) -> list[dict[str, Any]]:
    payload = _read_json(chat_path(root), {})
    messages = payload.get("messages") if isinstance(payload, dict) else []
    return [dict(item) for item in messages or []
            if isinstance(item, dict) and item.get("content")]


def append_chat(root: Path, user: str, assistant: str,
                *, now: datetime | None = None) -> None:
    stamp = _stamp(now)
    with FileLock(str(root / "state" / ".web.lock"), tag="web-chat",
                  timeout=10.0):
        payload = _read_json(chat_path(root), {})
        messages = payload.get("messages") if isinstance(payload, dict) else []
        messages = [dict(item) for item in messages or []
                    if isinstance(item, dict)]
        messages.append({"role": "user", "content": user, "at": stamp})
        messages.append({"role": "assistant", "content": assistant, "at": stamp})
        atomic_write_json(chat_path(root), {
            "schema_version": "1.0",
            "updated_at": stamp,
            "messages": messages[-200:],
        })


def chat(workspace: Workspace, message: str) -> dict[str, Any]:
    text = str(message or "").strip()
    if not text:
        raise WebError("消息不能为空。")
    from ..gateway.router import CommandRouter
    response = CommandRouter(workspace).handle({"text": text})
    reply = str(response.get("message") or "（无回复）")
    append_chat(workspace.root, text, reply)
    return {"ok": True, "reply": reply, "response": response,
            "history": load_chat(workspace.root)[-20:]}
