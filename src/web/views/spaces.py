# -*- coding: utf-8 -*-
"""空间、课程资料索引与安全文件解析视图。"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from ...common import review_modes as review_mode_rules
from typing import Any
from urllib.parse import quote

from ...common.atomic import atomic_write_json
from ...common.locking import FileLock
from ...common.workspace import Workspace, resolve_source_root
from ...common.paths import resolve_workspace_path
from .common import (
    AUDIO_SUFFIXES,
    MATERIAL_CATEGORIES,
    MATERIAL_KEY_SEP,
    MATERIAL_STATUSES,
    MATERIAL_STATUS_ORDER,
    MEDIA_SUFFIXES,
    PREVIEW_SUFFIXES,
    SPACE_CATEGORY_LABELS,
    VIDEO_SUFFIXES,
    YEAR_RE,
    WebError,
    _read_json,
    resolve_stamp,
    space_category_label,
)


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
            "updated_at": resolve_stamp(),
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
    base = Path(str(resolve_workspace_path(value, workspace.root))
                ).expanduser()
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
            "updated_at": resolve_stamp(),
            "items": items,
        })
    return {"ok": True, "key": key, "status": status,
            "status_label": MATERIAL_STATUSES[status]}
