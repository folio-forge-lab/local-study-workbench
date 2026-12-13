# -*- coding: utf-8 -*-
"""Study Pack 数据视图：冲刺 / 复习 / 看板 / 考试与空间扩展。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from src.common.workspace import Workspace
from src.contracts.models import ContractError, load_question_bank
from .bricks import (
    daily_sprint,
    load_library,
    load_mastery,
    mastery_stats,
)
from .bricks.library import BricksError
from .bricks.mastery import parse_due as parse_mastery_due
from .compendium.compiler import load_compendium_context
from .exam import exam_stats

STATUS_LABELS = {"red": "红", "yellow": "黄", "green": "绿", "": "未评"}
KIND_LABELS = {
    "definition": "定义", "theorem": "定理", "method": "方法",
    "example": "例题", "pitfall": "易错", "code": "代码",
    "note": "笔记", "analysis": "分析",
}


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def _status_label(status: str) -> str:
    return STATUS_LABELS.get(status, "未评")


def _course_rows(workspace: Workspace):
    for binding in workspace.courses:
        yield binding, workspace.course_dir(binding.course_slug)


def _sessions_raw(workspace: Workspace, slug: str) -> dict[str, Any]:
    payload = _read_json(workspace.paths(slug)["sessions_index"], {})
    return payload if isinstance(payload, dict) else {}


def sprint_view(workspace: Workspace, *, now: datetime | None = None,
                course: str | None = None, offset: int = 0,
                limit: int | None = None) -> dict[str, Any]:
    """今日冲刺。

    * 默认（无 ``course``）保持桥接契约：每门课 5 条，不带正文；
    * 指定 ``course`` 时按 ``offset/limit`` 分页返回冲刺队列（含正文摘要），
      供前端「加载下一批」增量渲染，避免数千张卡片一次性塞入 DOM。
    """
    now = now or datetime.now()
    paged = bool(str(course or "").strip())
    wanted = str(course or "").strip()
    page_limit = max(1, min(int(limit or 18), 100)) if paged else 0
    start = max(0, int(offset or 0))
    courses = []
    for binding, course_dir in _course_rows(workspace):
        if paged and binding.course_slug != wanted:
            continue
        sprint = daily_sprint(
            course_dir,
            limit=(start + page_limit) if paged else 5,
            now=now, with_body=paged)
        raw_items = sprint.get("items") or []
        if paged:
            raw_items = raw_items[start:start + page_limit]
        items = []
        for item in raw_items:
            row = {
                "brick_id": item.get("brick_id"),
                "title": item.get("title"),
                "kind": item.get("kind"),
                "kind_label": KIND_LABELS.get(str(item.get("kind")), "砖块"),
                "status": item.get("status"),
                "status_label": item.get("status_label"),
                "section": item.get("section"),
                "lecture_stem": item.get("lecture_stem"),
                "date": item.get("date"),
                "due_at": item.get("due_at"),
                "wrong_count": item.get("wrong_count"),
                "reason": item.get("reason"),
            }
            if paged:
                row["body_md"] = str(item.get("body_md") or "")
            items.append(row)
        queue_total = int(sprint.get("queue_total") or len(items))
        entry = {
            "slug": binding.course_slug,
            "name": binding.display_name or binding.course_slug,
            "counts": sprint.get("mastery_counts") or {},
            "items": items,
            "warning": sprint.get("warning", ""),
            "queue_total": queue_total,
        }
        if paged:
            entry["offset"] = start
            entry["has_more"] = start + len(items) < queue_total
        courses.append(entry)
    result = {"ok": True, "courses": courses, "generated_at": _stamp(now)}
    if paged:
        result["queue"] = {"course": wanted, "offset": start,
                           "limit": page_limit}
    return result


def recall_view(workspace: Workspace, *, now: datetime | None = None
                ) -> dict[str, Any]:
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
                "body_md": str(brick.get("body_md") or "")[:800],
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
                "course_name": binding.display_name or binding.course_slug,
                "lecture_stem": stem,
                "date": lecture.get("date") or "",
                "title": lecture.get("title") or stem,
                "counts": counts,
                "total": sum(counts.values()),
            })
    return {"ok": True, "courses": courses, "heatmap": heatmap,
            "bricks": bricks}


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


def _artifact_index(workspace: Workspace, slug: str) -> dict[str, Any]:
    paths = workspace.paths(slug)
    sheet_dir = paths["cheatsheets_dir"]
    artifacts: dict[str, Any] = {}
    for key, name in (
            ("cheatsheet_md", f"{slug}_cheatsheet.md"),
            ("cheatsheet_tex", f"{slug}_cheatsheet.tex"),
            ("cheatsheet_pdf", f"{slug}_cheatsheet.pdf"),
            ("weak_md", f"{slug}_weak_pack.md"),
            ("weak_pdf", f"{slug}_weak_pack.pdf")):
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
            artifact["url"] = (
                "/api/file?course=%s&root=cheatsheets&source=&path=%s" % (
                    quote(slug, safe=""), quote(name, safe="")))
        artifacts[key] = artifact
    return artifacts


def _compendium_contexts(workspace: Workspace, slug: str,
                         sessions: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        contexts = load_compendium_context(workspace, slug)["contexts"]
    except (ContractError, OSError, ValueError):
        return []
    comp_pdf: dict[str, str] = {}
    for report in sessions.get("sources") or []:
        if not isinstance(report, dict):
            continue
        info = report.get("compendium")
        if isinstance(info, dict) and str(info.get("pdf") or "").strip():
            comp_pdf[str(report.get("source_id") or "")] = str(info["pdf"])
    for context in contexts:
        source_id = str(context.get("source_id") or "")
        rel = comp_pdf.get(source_id)
        if rel:
            context["pdf"] = rel
            context["pdf_url"] = (
                "/api/file?course=%s&root=upstream&source=%s&path=%s" % (
                    quote(slug, safe=""), quote(source_id, safe=""),
                    quote(rel, safe="/")))
    return contexts


def workshop_view(workspace: Workspace) -> dict[str, Any]:
    courses = []
    for binding, _course_dir in _course_rows(workspace):
        paths = workspace.paths(binding.course_slug)
        artifacts = _artifact_index(workspace, binding.course_slug)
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
        compendium = _compendium_contexts(
            workspace, binding.course_slug, sessions)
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
        exams_dir = course_dir / "bank" / "exams"
        if exams_dir.is_dir():
            for path in sorted(exams_dir.glob("*.json"),
                               key=lambda p: p.stat().st_mtime,
                               reverse=True)[:5]:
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


def cheatsheet_text(workspace: Workspace, slug: str) -> dict[str, Any]:
    binding = workspace.binding(slug)
    path = workspace.paths(binding.course_slug)["cheatsheets_dir"] / \
        f"{binding.course_slug}_cheatsheet.md"
    if not path.is_file():
        raise ValueError("速查表还没有生成。先在「空间与资料」里点「生成速查表」。")
    return {"ok": True, "course": binding.course_slug,
            "markdown": path.read_text(encoding="utf-8")[:200_000]}


# ------------------------------------------------------------ 宿主扩展 ----
def spaces_extension(workspace: Workspace, rows: list[dict[str, Any]],
                     ) -> list[dict[str, Any]]:
    """向宿主的空间视图追加学习相关产物（速查表 / 合订本 / 砖块数）。"""
    by_slug = {binding.course_slug: binding for binding in workspace.courses}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        slug = str(row.get("slug") or "")
        binding = by_slug.get(slug)
        if binding is None:
            continue
        paths = workspace.paths(slug)
        index_payload = _read_json(paths["bricks_index"], {})
        brick_counts: dict[str, int] = {}
        for item in index_payload.get("lectures") or []:
            if isinstance(item, dict):
                brick_counts[str(item.get("lecture_stem") or "")] = int(
                    item.get("brick_count") or 0)
        for lecture in row.get("lectures") or []:
            if isinstance(lecture, dict):
                lecture["brick_count"] = brick_counts.get(
                    str(lecture.get("stem") or ""), 0)
        row["artifacts"] = _artifact_index(workspace, slug)
        row["compendium"] = _compendium_contexts(
            workspace, slug, _sessions_raw(workspace, slug))
        row["study"] = True
    return rows


def overview_extension(workspace: Workspace) -> dict[str, Any]:
    """向宿主「概览」追加旧版课程/砖块统计（保持桥接契约）。"""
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
    return {"courses": courses, "totals": totals,
            "study": {"bricks": totals["bricks"]}}


def widget_due_recall(workspace: Workspace) -> dict[str, Any]:
    try:
        recall = recall_view(workspace)
    except (ContractError, OSError, ValueError):
        recall = {"due": [], "upcoming": []}
    items = []
    for row in (recall.get("due") or [])[:5]:
        items.append({
            "title": row.get("title") or row.get("brick_id"),
            "meta": " · ".join(part for part in (
                str(row.get("course_name") or ""),
                str(row.get("section") or ""),
                str(row.get("due_at") or "")[:10]) if part),
            "status": row.get("status") or "",
            "status_label": row.get("status_label") or "未评",
        })
    return {
        "id": "due_recall",
        "title": "到期复习",
        "tab": "recall",
        "stats": [
            {"label": "到期 / 薄弱", "value": len(recall.get("due") or [])},
            {"label": "7 天内", "value": len(recall.get("upcoming") or [])},
        ],
        "items": items,
        "empty": "今天没有到期砖块，去「复习」页建立队列。",
    }


def widget_exam_countdown(workspace: Workspace) -> dict[str, Any]:
    now = datetime.now()
    rows = []
    for binding in workspace.courses:
        date_text = str((binding.exam or {}).get("date") or "").strip()
        if not date_text:
            continue
        try:
            exam_dt = datetime.fromisoformat(date_text[:10])
        except ValueError:
            continue
        days_left = (exam_dt.date() - now.date()).days
        rows.append({
            "title": binding.display_name or binding.course_slug,
            "meta": f"{date_text[:10]} · " + (
                "今天" if days_left == 0 else
                f"还有 {days_left} 天" if days_left > 0 else f"已过 {-days_left} 天"),
            "days_left": days_left,
            "status": "red" if 0 <= days_left <= 7 else "",
            "status_label": "临近" if 0 <= days_left <= 7 else "",
        })
    rows.sort(key=lambda row: row["days_left"])
    upcoming = [row for row in rows if row["days_left"] >= 0]
    return {
        "id": "exam_countdown",
        "title": "考试倒计时",
        "tab": "exam",
        "stats": [{"label": "已排考试", "value": len(rows)}],
        "items": rows[:4],
        "empty": "还没有设置考试日期；可在空间的 course_meta.json 中补充 exam.date。",
        "hidden": not rows,
        "_upcoming": len(upcoming),
    }
