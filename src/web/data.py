# -*- coding: utf-8 -*-
"""Web 控制台数据层：五标签页视图、只读讲义、聊天隔离、动作与图片录题。"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..bricks import (
    daily_sprint,
    load_library,
    load_mastery,
    mastery_stats,
    schedule_review,
)
from ..bricks.library import BricksError
from ..bricks.mastery import parse_due as parse_mastery_due
from ..common.atomic import atomic_write_json
from ..common.locking import FileLock
from ..common.workspace import Workspace, resolve_source_root, write_sessions_index
from ..compendium import build_cheatsheet
from ..compendium.compiler import load_compendium_context
from ..contracts.models import (
    ContractError,
    QuestionBank,
    QuestionItem,
    load_question_bank,
    load_watch_events,
)
from ..exam import create_paper, exam_stats, grade_answer, reveal_hint
from ..ingest.fts import build_index
from ..notifier import channels as notifier_channels
from ..notifier.queue import list_queue, load_queue, pending_confirms
from ..onboarding import demo_status
from ..planner import add_ddl, bucketize, complete_ddl, list_ddls
from ..watchers import run_watch
from .ocr import OcrUnavailable, ocr_image, resolve_vision_hook

STATUS_LABELS = {"red": "红", "yellow": "黄", "green": "绿", "": "未评"}
KIND_LABELS = {
    "definition": "定义", "theorem": "定理", "method": "方法",
    "example": "例题", "pitfall": "易错", "code": "代码",
    "note": "笔记", "analysis": "分析",
}
MATERIAL_STATUSES = {"todo": "未做", "doing": "在做", "done": "已完成"}
MATERIAL_STATUS_ORDER = ("todo", "doing", "done")
MATERIAL_ROOTS = ("materials", "cheatsheets", "imports", "upstream")
MATERIAL_CATEGORIES = ("真题", "讲义", "复习资料", "导入笔记", "其他")
PREVIEW_SUFFIXES = {".pdf", ".md", ".markdown", ".txt", ".png", ".jpg",
                    ".jpeg", ".webp", ".gif"}
INLINE_SUFFIXES = PREVIEW_SUFFIXES
YEAR_RE = re.compile(r"(20\d{2})")
MATERIAL_KEY_SEP = "::"


class WebError(RuntimeError):
    pass


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def _status_label(status: str) -> str:
    return STATUS_LABELS.get(status, "未评")


# ------------------------------------------------------------ 课程资料 ----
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


def _iter_course_materials(workspace: Workspace, binding,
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


def materials_view(workspace: Workspace, slug: str = "") -> dict[str, Any]:
    status_map = _load_material_status(workspace.root)
    bindings = [workspace.binding(slug)] if str(slug or "").strip() else \
        list(workspace.courses)
    courses = []
    for binding in bindings:
        items = _iter_course_materials(workspace, binding, status_map)
        categories = {label: 0 for label in MATERIAL_CATEGORIES}
        statuses = {key: 0 for key in MATERIAL_STATUS_ORDER}
        for item in items:
            categories[item["category"]] = categories.get(item["category"], 0) + 1
            statuses[item["status"]] = statuses.get(item["status"], 0) + 1
        courses.append({
            "slug": binding.course_slug,
            "name": binding.display_name or binding.course_slug,
            "items": items,
            "categories": categories,
            "statuses": statuses,
            "years": sorted({item["year"] for item in items if item["year"]},
                            reverse=True),
        })
    return {"ok": True, "courses": courses,
            "status_labels": MATERIAL_STATUSES}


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


def _course_rows(workspace: Workspace):
    for binding in workspace.courses:
        yield binding, workspace.course_dir(binding.course_slug)


def overview(workspace: Workspace, *, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    courses = []
    totals = {"bricks": 0, "red": 0, "yellow": 0, "green": 0, "unrated": 0}
    for binding, course_dir in _course_rows(workspace):
        stats = mastery_stats(course_dir)
        counts = stats.get("counts") or {}
        courses.append({
            "slug": binding.course_slug,
            "name": binding.display_name or binding.course_slug,
            "bricks": int(stats.get("total") or 0),
            "counts": counts,
        })
        totals["bricks"] += int(stats.get("total") or 0)
        for key in ("red", "yellow", "green", "unrated"):
            totals[key] += int(counts.get(key) or 0)
    buckets = bucketize(workspace.root / "ddls.json", now)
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
    return {
        "ok": True,
        "workspace": {
            "name": str(workspace.workspace.get("workspace_name")
                        or workspace.root.name),
        },
        "courses": courses,
        "totals": totals,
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
        "generated_at": _stamp(now),
    }


def sprint_view(workspace: Workspace, *, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    courses = []
    for binding, course_dir in _course_rows(workspace):
        sprint = daily_sprint(course_dir, limit=5, now=now)
        items = []
        for item in sprint.get("items") or []:
            items.append({
                "brick_id": item.get("brick_id"),
                "title": item.get("title"),
                "kind": item.get("kind"),
                "kind_label": KIND_LABELS.get(str(item.get("kind")), "砖块"),
                "status": item.get("status"),
                "status_label": item.get("status_label"),
                "section": item.get("section"),
                "reason": item.get("reason"),
            })
        courses.append({
            "slug": binding.course_slug,
            "name": binding.display_name or binding.course_slug,
            "counts": sprint.get("mastery_counts") or {},
            "items": items,
            "warning": sprint.get("warning", ""),
        })
    return {"ok": True, "courses": courses, "generated_at": _stamp(now)}


def recall_view(workspace: Workspace, *, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    due: list[dict[str, Any]] = []
    upcoming: list[dict[str, Any]] = []
    for binding, course_dir in _course_rows(workspace):
        try:
            library = load_library(course_dir)
        except BricksError:
            continue
        mastery = load_mastery(workspace.paths(binding.course_slug)["mastery"])
        for brick in library["bricks"]:
            brick_id = str(brick.get("brick_id") or "")
            record = mastery.bricks.get(brick_id)
            status = record.status if record else ""
            due_dt = parse_mastery_due(record.due_at) if record else None
            row = {
                "course": binding.course_slug,
                "course_name": binding.display_name or binding.course_slug,
                "brick_id": brick_id,
                "title": brick.get("title"),
                "kind": brick.get("kind"),
                "kind_label": KIND_LABELS.get(str(brick.get("kind")), "砖块"),
                "section": brick.get("section"),
                "status": status,
                "status_label": _status_label(status),
                "due_at": record.due_at if record else "",
                "days_left": (due_dt.date() - now.date()).days if due_dt else None,
                "ease_factor": record.ease_factor if record else None,
                "wrong_count": record.wrong_count if record else 0,
            }
            if status in ("red", "yellow") or (due_dt and due_dt <= now):
                due.append(row)
            elif due_dt and due_dt <= now + timedelta(days=7):
                upcoming.append(row)
    rank = {"red": 0, "yellow": 1, "green": 2, "": 3}
    due.sort(key=lambda row: (rank.get(row["status"], 3),
                              row.get("due_at") or "", row["brick_id"]))
    upcoming.sort(key=lambda row: (row.get("due_at") or "", row["brick_id"]))
    return {"ok": True, "due": due[:60], "upcoming": upcoming[:30],
            "generated_at": _stamp(now)}


def board_view(workspace: Workspace) -> dict[str, Any]:
    courses = []
    bricks: list[dict[str, Any]] = []
    heatmap: list[dict[str, Any]] = []
    for binding, course_dir in _course_rows(workspace):
        courses.append({"slug": binding.course_slug,
                        "name": binding.display_name or binding.course_slug})
        try:
            library = load_library(course_dir)
        except BricksError:
            continue
        mastery = load_mastery(workspace.paths(binding.course_slug)["mastery"])
        lectures = {lecture.get("lecture_stem"): lecture
                    for lecture in library["index"].get("lectures") or []}
        counts_by_lecture: dict[str, dict[str, int]] = {}
        for brick in library["bricks"]:
            brick_id = str(brick.get("brick_id") or "")
            record = mastery.bricks.get(brick_id)
            status = record.status if record else ""
            stem = str(brick.get("lecture_stem") or "")
            lecture = lectures.get(stem) or {}
            counts = counts_by_lecture.setdefault(
                stem, {"red": 0, "yellow": 0, "green": 0, "unrated": 0})
            counts[status if status in counts else "unrated"] += 1
            bricks.append({
                "course": binding.course_slug,
                "course_name": binding.display_name or binding.course_slug,
                "brick_id": brick_id,
                "title": brick.get("title"),
                "kind": brick.get("kind"),
                "kind_label": KIND_LABELS.get(str(brick.get("kind")), "砖块"),
                "section": brick.get("section"),
                "lecture_stem": stem,
                "date": brick.get("date") or lecture.get("date") or "",
                "status": status,
                "status_label": _status_label(status),
                "kp_hints": list(brick.get("kp_hints") or []),
                "body_md": str(brick.get("body_md") or "")[:1500],
            })
        for stem, counts in sorted(counts_by_lecture.items()):
            lecture = lectures.get(stem) or {}
            heatmap.append({
                "course": binding.course_slug,
                "lecture_stem": stem,
                "date": lecture.get("date") or "",
                "title": lecture.get("title") or stem,
                "counts": counts,
                "total": sum(counts.values()),
            })
    return {"ok": True, "courses": courses, "heatmap": heatmap,
            "bricks": bricks}


def _sessions_raw(workspace: Workspace, slug: str) -> dict[str, Any]:
    payload = _read_json(workspace.paths(slug)["sessions_index"], {})
    return payload if isinstance(payload, dict) else {}


def _lecture_kind(entry: dict[str, Any]) -> tuple[str, str]:
    source_kind = str(entry.get("source_kind") or "").strip()
    title = str(entry.get("title") or "")
    if any(token in title for token in ("真题", "试卷", "考题")):
        return "exam", "真题"
    if source_kind == "recitation" or any(
            token in title for token in ("习题课", "习题", "复习课")):
        return "recitation", "习题课"
    if source_kind in ("summary", "compendium") or any(
            token in title for token in ("摘要", "总结", "串讲", "速查")):
        return "summary", "摘要"
    return "lecture", "讲义"


def workshop_view(workspace: Workspace) -> dict[str, Any]:
    courses = []
    for binding, _course_dir in _course_rows(workspace):
        paths = workspace.paths(binding.course_slug)
        sheet_dir = paths["cheatsheets_dir"]
        artifacts = {}
        for key, name in (
                ("cheatsheet_md", f"{binding.course_slug}_cheatsheet.md"),
                ("cheatsheet_tex", f"{binding.course_slug}_cheatsheet.tex"),
                ("cheatsheet_pdf", f"{binding.course_slug}_cheatsheet.pdf"),
                ("weak_md", f"{binding.course_slug}_weak_pack.md"),
                ("weak_pdf", f"{binding.course_slug}_weak_pack.pdf")):
            path = sheet_dir / name
            exists = path.is_file()
            artifact = {
                "exists": exists,
                "size": path.stat().st_size if exists else 0,
                "mtime": datetime.fromtimestamp(path.stat().st_mtime)
                .isoformat(timespec="seconds") if exists else "",
                "url": "",
            }
            if exists and path.suffix.lower() in (".pdf", ".md"):
                artifact["url"] = "/api/file?course=%s&root=cheatsheets&source=&path=%s" % (
                    quote(binding.course_slug, safe=""), quote(name, safe=""))
            artifacts[key] = artifact
        sessions = _sessions_raw(workspace, binding.course_slug)
        source_map = {source.source_id: source for source in binding.sources}
        brick_counts: dict[str, int] = {}
        index_payload = _read_json(paths["bricks_index"], {})
        for row in index_payload.get("lectures") or []:
            if isinstance(row, dict):
                brick_counts[str(row.get("lecture_stem") or "")] = int(
                    row.get("brick_count") or 0)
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
            stem = str(entry.get("session_id") or "")
            lectures.append({
                "stem": stem,
                "date": entry.get("lecture_date"),
                "title": entry.get("title"),
                "source_kind": entry.get("source_kind"),
                "source_id": source_id,
                "notes_markdown": entry.get("notes_markdown"),
                "kind": kind,
                "kind_label": kind_label,
                "brick_count": brick_counts.get(stem, 0),
                "status": entry.get("status") or "",
                "pdf": pdf,
            })
        compendium = load_compendium_context(
            workspace, binding.course_slug)["contexts"]
        comp_pdf: dict[str, str] = {}
        for report in sessions.get("sources") or []:
            if not isinstance(report, dict):
                continue
            info = report.get("compendium")
            if isinstance(info, dict) and str(info.get("pdf") or "").strip():
                comp_pdf[str(report.get("source_id") or "")] = str(info["pdf"])
        for context in compendium:
            source_id = str(context.get("source_id") or "")
            rel = comp_pdf.get(source_id)
            if rel:
                context["pdf"] = rel
                context["pdf_url"] = (
                    "/api/file?course=%s&root=upstream&source=%s&path=%s" % (
                        quote(binding.course_slug, safe=""),
                        quote(source_id, safe=""), quote(rel, safe="/")))
        courses.append({
            "slug": binding.course_slug,
            "name": binding.display_name or binding.course_slug,
            "domain": binding.domain,
            "semester": binding.semester,
            "artifacts": artifacts,
            "lectures": lectures,
            "compendium": compendium,
        })
    return {"ok": True, "courses": courses}


def exam_view(workspace: Workspace) -> dict[str, Any]:
    courses = []
    for binding, course_dir in _course_rows(workspace):
        try:
            stats = exam_stats(course_dir)
        except ContractError:
            stats = {"questions": 0, "wrong_questions": 0, "bricks": 0,
                     "mastery_counts": {"red": 0, "yellow": 0, "green": 0,
                                        "unrated": 0}}
        questions = []
        bank_path = workspace.paths(binding.course_slug)["question_bank"]
        if bank_path.is_file():
            try:
                bank = load_question_bank(bank_path)
                questions = [{
                    "question_id": question.question_id,
                    "title": question.title,
                    "chapter": question.chapter,
                    "tags": list(question.tags),
                    "difficulty": question.difficulty,
                } for question in bank.questions[:100]]
            except ContractError:
                questions = []
        recent = []
        for path in sorted((course_dir / "bank" / "exams").glob("*.json"),
                           key=lambda p: p.stat().st_mtime, reverse=True)[:5] \
                if (course_dir / "bank" / "exams").is_dir() else []:
            paper = _read_json(path, {})
            recent.append({
                "exam_id": paper.get("exam_id") or path.stem,
                "mode": paper.get("mode") or "",
                "generated_at": paper.get("generated_at") or "",
                "questions": (paper.get("counts") or {}).get("questions", 0),
            })
        courses.append({
            "slug": binding.course_slug,
            "name": binding.display_name or binding.course_slug,
            **stats,
            "questions_list": questions,
            "recent_exams": recent,
        })
    return {"ok": True, "courses": courses}


def affairs_view(workspace: Workspace, *, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    buckets = bucketize(workspace.root / "ddls.json", now)
    material_courses = materials_view(workspace)["courses"]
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
    return {
        "ok": True,
        "ddls": buckets,
        "pending_ddls": [attach(item) for item in
                         list_ddls(workspace.root / "ddls.json",
                                   bucket="pending", now=now)],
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


def cheatsheet_text(workspace: Workspace, slug: str) -> dict[str, Any]:
    binding = workspace.binding(slug)
    path = workspace.paths(binding.course_slug)["cheatsheets_dir"] / \
        f"{binding.course_slug}_cheatsheet.md"
    if not path.is_file():
        raise WebError("速查表还没有生成。先在工坊点「生成速查表」。")
    return {"ok": True, "course": binding.course_slug,
            "markdown": path.read_text(encoding="utf-8")[:200_000]}


# ------------------------------------------------------------------ 动作 ----
def run_action(workspace: Workspace, action: str,
               args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args if isinstance(args, dict) else {}
    action = str(action or "").strip()

    def require_course():
        slug = str(args.get("course") or "").strip()
        if not slug:
            raise WebError("缺少 course 参数。")
        return workspace.binding(slug)

    if action == "bricks.build":
        from ..bricks import build_library
        return build_library(workspace, require_course().course_slug)
    if action == "bricks.review":
        binding = require_course()
        record = schedule_review(
            workspace.paths(binding.course_slug)["mastery"],
            str(args.get("brick_id") or ""), str(args.get("rating") or ""),
            course_id=binding.course_slug)
        return {"ok": True, "record": record}
    if action == "compendium.build":
        binding = require_course()
        return build_cheatsheet(
            data_dir=workspace.root, course=binding.course_slug,
            only_kinds=list(args.get("only_kinds") or []),
            weak_only=bool(args.get("weak_only")),
            build_pdf=bool(args.get("build_pdf", False)))
    if action == "exam.paper":
        binding = require_course()
        return create_paper(
            workspace.course_dir(binding.course_slug), binding.course_slug,
            chapters=list(args.get("chapters") or []),
            tags=list(args.get("tags") or []),
            limit=int(args["limit"]) if args.get("limit") else None,
            mode=str(args.get("mode") or "written"),
            duration_min=int(args["duration"]) if args.get("duration") else None,
            seed=args.get("seed"))
    if action == "exam.hint":
        binding = require_course()
        return reveal_hint(workspace.course_dir(binding.course_slug),
                           str(args.get("question_id") or ""),
                           int(args.get("level") or 1))
    if action == "exam.grade":
        binding = require_course()
        return grade_answer(
            workspace.course_dir(binding.course_slug), binding.course_slug,
            str(args.get("question_id") or ""),
            result=str(args.get("result") or "wrong"),
            note=str(args.get("note") or "web"))
    if action == "material.status":
        binding = require_course()
        return set_material_status(
            workspace, binding.course_slug,
            str(args.get("root") or "materials"),
            str(args.get("path") or ""),
            str(args.get("status") or ""),
            str(args.get("source_id") or ""))
    if action == "ddl.complete":
        return {"ok": True, "item": complete_ddl(
            workspace.root / "ddls.json", args.get("id"), by="web")}
    if action == "ddl.add":
        return {"ok": True, "item": add_ddl(
            workspace.root / "ddls.json",
            course=str(args.get("course") or ""),
            title=str(args.get("title") or ""),
            due=str(args.get("due") or ""),
            source_label=str(args.get("source_label") or "web"))}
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
    raise WebError(f"不支持的控制台动作：{action}")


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


# ---------------------------------------------------------- 图片错题入库 ----
def _next_question_id(bank: QuestionBank) -> tuple[str, int]:
    next_number = max(1, int(bank.next_id or 1))
    for question in bank.questions:
        suffix = question.question_id.rsplit("-", 1)[-1]
        if suffix.isdigit():
            next_number = max(next_number, int(suffix) + 1)
    return f"q-{next_number:04d}", next_number + 1


def ingest_wrong_image(workspace: Workspace, slug: str, *,
                       image_bytes: bytes | None = None, text: str = "",
                       question_id: str = "",
                       brick_ids: list[str] | None = None,
                       vision_hook=None,
                       now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    binding = workspace.binding(slug)
    course_dir = workspace.course_dir(binding.course_slug)
    paths = workspace.paths(binding.course_slug)
    extracted = str(text or "").strip()
    used = "manual"
    if not extracted and image_bytes:
        if vision_hook is not None:
            try:
                extracted = str(vision_hook(image_bytes) or "").strip()
                used = "vision_hook"
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "status": "vision_error",
                        "error": f"视觉转写失败：{exc}"}
        if not extracted:
            try:
                extracted = ocr_image(image_bytes)
                used = "ocr"
            except OcrUnavailable as exc:
                return {"ok": False, "status": "needs_text", "error": str(exc)}
    if not extracted:
        return {"ok": False, "status": "needs_text",
                "error": "未获得题目文本；请手动输入题干，或配置本地 OCR / 视觉钩子。"}

    ids = [str(item).strip() for item in brick_ids or [] if str(item).strip()]
    bank_path = paths["question_bank"]
    bank = load_question_bank(bank_path) if bank_path.is_file() \
        else QuestionBank(course_slug=binding.course_slug)
    question = next((item for item in bank.questions
                     if item.question_id == str(question_id).strip()), None)
    created = False
    if question is None:
        qid = str(question_id).strip()
        if qid:
            qid_number = 0
        else:
            qid, qid_number = _next_question_id(bank)
        title = next((line.strip() for line in extracted.splitlines()
                      if line.strip()), qid)[:60]
        question = QuestionItem(
            question_id=qid, title=title, stem_md=extracted,
            hints=["", "", ""], tags=[], brick_ids=ids,
            difficulty=1, source={"kind": f"web_{used}", "file": "", "ref": ""},
            created_at=_stamp(now), updated_at=_stamp(now))
        question.validate()
        bank.questions.append(question)
        bank.next_id = max(int(bank.next_id or 1),
                           (qid_number or int(bank.next_id or 1)))
        created = True
    elif ids:
        question.brick_ids = ids
        question.updated_at = _stamp(now)
    bank.updated_at = _stamp(now)
    bank.validate()
    atomic_write_json(bank_path, bank.to_dict())
    build_index(paths["fts_db"], bank.questions)

    grade = grade_answer(course_dir, binding.course_slug, question.question_id,
                         result="wrong", note="图片错题入库", now=now)
    linked = set(grade.get("linked_bricks") or [])
    extra_updates = []
    for brick_id in ids:
        if brick_id in linked:
            continue
        try:
            extra_updates.append(schedule_review(
                paths["mastery"], brick_id, "again",
                course_id=binding.course_slug, now=now, increment_wrong=True))
        except (ValueError, OSError):
            continue
    return {
        "ok": True,
        "course": binding.course_slug,
        "question_id": question.question_id,
        "created_question": created,
        "used": used,
        "extracted_text": extracted,
        "wrong_book": grade.get("wrong_book"),
        "linked_bricks": sorted(linked),
        "extra_mastery_updates": extra_updates,
    }
