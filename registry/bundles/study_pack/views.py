# -*- coding: utf-8 -*-
"""Study Pack 数据视图：冲刺 / 复习 / 看板 / 考试与空间扩展。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from src.common import course_archive
from src.common import review_modes as review_mode_rules
from src.common.workspace import Workspace
from src.contracts.models import ContractError, load_question_bank
from . import coding as coding_mod, compendiums, review_state
from .bricks import (
    daily_sprint,
    load_library,
    load_mastery,
    mastery_stats,
)
from .bricks.library import BricksError, brick_tier, is_archived_brick
from .bricks.mastery import parse_due as parse_mastery_due
from .compendium.compiler import load_compendium_context
from .exam import exam_stats, scope_allowed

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


def _all_bindings(workspace: Workspace) -> list[Any]:
    try:
        return list(workspace.courses_for(workspace.semester_id,
                                          include_archived=True))
    except Exception:  # noqa: BLE001 - 兼容简化工作区对象
        return list(getattr(workspace, "all_courses", None)
                    or workspace.courses)


def _course_rows(workspace: Workspace, *, include_archived: bool = False,
                 now: datetime | None = None,
                 states: dict[str, dict[str, Any]] | None = None):
    moment = now or datetime.now()
    resolved = states if states is not None else \
        course_archive.resolve_course_states(workspace, now=moment)
    for binding in _all_bindings(workspace):
        info = resolved.get(binding.course_slug) or {}
        if info.get("archived") and not include_archived:
            continue
        try:
            course_dir = workspace.course_dir(binding.course_slug)
        except Exception:  # noqa: BLE001
            continue
        yield binding, course_dir


def _archive_fields(info: dict[str, Any] | None) -> dict[str, Any]:
    info = info if isinstance(info, dict) else {}
    return {
        "archived": bool(info.get("archived")),
        "course_archived": bool(info.get("archived")),
        "archive_state": str(info.get("state") or "active"),
        "archive_reason": str(info.get("archive_reason") or ""),
        "auto_archived": bool(info.get("auto_archived")),
        "review_active": bool(info.get("review_active")),
        "evergreen": bool(info.get("evergreen")),
        "exam_end_at": str(info.get("exam_end_at") or ""),
        "parent_course": info.get("parent_course"),
        "inherited_from": str(info.get("inherited_from") or ""),
    }


def _ordered_bindings(workspace: Workspace, *, include_archived: bool = False,
                      now: datetime | None = None
                      ) -> list[tuple[Any, dict[str, Any]]]:
    states = course_archive.resolve_course_states(workspace, now=now)
    rows = []
    for index, binding in enumerate(_all_bindings(workspace)):
        info = states.get(binding.course_slug) or {}
        if info.get("archived") and not include_archived:
            continue
        rows.append((binding, info, index))
    if include_archived:
        rows.sort(key=lambda item: (
            0 if item[1].get("evergreen") else 1,
            1 if item[1].get("archived") else 0,
            str(item[0].course_slug)))
    return [(binding, info) for binding, info, _index in rows]


def _sessions_raw(workspace: Workspace, slug: str) -> dict[str, Any]:
    payload = _read_json(workspace.paths(slug)["sessions_index"], {})
    return payload if isinstance(payload, dict) else {}


def _drill_unified_stats(workspace: Workspace, slug: str) -> dict[str, Any]:
    """顶部胶囊与课程首页共用的统一进度/错题口径（只读）。"""
    try:
        from .drill_core.session import course_unified_stats
        return course_unified_stats(workspace, slug)
    except Exception:  # noqa: BLE001 - 统计失败不影响冲刺主流程
        return {}


def sprint_view(workspace: Workspace, *, now: datetime | None = None,
                course: str | None = None, offset: int = 0,
                limit: int | None = None,
                include_archived: bool = False) -> dict[str, Any]:
    """今日冲刺。

    * 默认（无 ``course``）保持桥接契约：每门课 5 条，不带正文；
    * 指定 ``course`` 时按 ``offset/limit`` 分页返回冲刺队列（含正文摘要），
      供前端「加载下一批」增量渲染，避免数千张卡片一次性塞入 DOM；
    * 默认只纳入活跃备考课程；显式指定 ``course`` 时不受归档状态拦截。
    """
    now = now or datetime.now()
    paged = bool(str(course or "").strip())
    wanted = str(course or "").strip()
    page_limit = max(1, min(int(limit or 18), 100)) if paged else 0
    start = max(0, int(offset or 0))
    resolved = course_archive.resolve_modes_all(workspace)
    states = course_archive.resolve_course_states(workspace, now=now)
    courses = []
    for binding, course_dir in _course_rows(
            workspace, include_archived=(include_archived or paged),
            now=now, states=states):
        if paged and binding.course_slug != wanted:
            continue
        mode_info = resolved.get(binding.course_slug) or {}
        mode = str(mode_info.get("review_mode")
                   or review_mode_rules.NO_EXAM_REVIEW_MODE)
        if not review_mode_rules.is_tracked_mode(mode):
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
            "review_mode": mode,
            "review_mode_label": review_mode_rules.review_mode_label(mode),
            "review_mode_source": str(mode_info.get("source") or ""),
            "counts": sprint.get("mastery_counts") or {},
            "items": items,
            "warning": sprint.get("warning", ""),
            "queue_total": queue_total,
            "drill_stats": _drill_unified_stats(workspace, binding.course_slug),
            **_archive_fields(states.get(binding.course_slug)),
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


def recall_view(workspace: Workspace, *, now: datetime | None = None,
                include_archived: bool = False) -> dict[str, Any]:
    now = now or datetime.now()
    resolved = course_archive.resolve_modes_all(workspace)
    states = course_archive.resolve_course_states(workspace, now=now)
    due: list[dict[str, Any]] = []
    upcoming: list[dict[str, Any]] = []
    for binding, course_dir in _course_rows(
            workspace, include_archived=include_archived, now=now,
            states=states):
        mode_info = resolved.get(binding.course_slug) or {}
        mode = str(mode_info.get("review_mode")
                   or review_mode_rules.NO_EXAM_REVIEW_MODE)
        if not review_mode_rules.is_tracked_mode(mode):
            continue
        try:
            library = load_library(course_dir)
        except BricksError:
            continue
        mastery = load_mastery(workspace.paths(binding.course_slug)["mastery"])
        for brick in library["bricks"]:
            if is_archived_brick(brick):
                continue
            brick_id = str(brick.get("brick_id") or "")
            record = mastery.bricks.get(brick_id)
            status = record.status if record else ""
            due_dt = parse_mastery_due(record.due_at) if record else None
            row = {
                "course": binding.course_slug,
                "course_name": binding.display_name or binding.course_slug,
                "review_mode": mode,
                "brick_id": brick_id,
                "tier": brick_tier(brick),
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
                **_archive_fields(states.get(binding.course_slug)),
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


def board_view(workspace: Workspace, *, include_archived: bool = False,
               now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    resolved = course_archive.resolve_modes_all(workspace)
    states = course_archive.resolve_course_states(workspace, now=now)
    courses = []
    bricks: list[dict[str, Any]] = []
    heatmap: list[dict[str, Any]] = []
    ordered = _ordered_bindings(workspace, include_archived=include_archived,
                                now=now)
    for binding, info in ordered:
        mode_info = resolved.get(binding.course_slug) or {}
        mode = str(mode_info.get("review_mode")
                   or review_mode_rules.NO_EXAM_REVIEW_MODE)
        if not review_mode_rules.is_tracked_mode(mode):
            continue
        try:
            course_dir = workspace.course_dir(binding.course_slug)
        except Exception:  # noqa: BLE001
            continue
        courses.append({"slug": binding.course_slug,
                        "name": binding.display_name or binding.course_slug,
                        "review_mode": mode,
                        "review_mode_label":
                            review_mode_rules.review_mode_label(mode),
                        **_archive_fields(info)})
        try:
            library = load_library(course_dir)
        except BricksError:
            continue
        mastery = load_mastery(workspace.paths(binding.course_slug)["mastery"])
        lectures = {lecture.get("lecture_stem"): lecture
                    for lecture in library["index"].get("lectures") or []}
        counts_by_lecture: dict[str, dict[str, int]] = {}
        # 归档层（tier=archive_detail）只从冲刺/Recall 队列排除，看板与检索仍完整保留。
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
                "tier": brick_tier(brick),
                "section": brick.get("section"),
                "lecture_stem": stem,
                "date": brick.get("date") or lecture.get("date") or "",
                "status": status,
                "status_label": _status_label(status),
                "kp_hints": list(brick.get("kp_hints") or []),
                "body_md": str(brick.get("body_md") or "")[:1500],
                "course_archived": bool(info.get("archived")),
                "course_evergreen": bool(info.get("evergreen")),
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
                "course_archived": bool(info.get("archived")),
                "course_evergreen": bool(info.get("evergreen")),
            })
    return {"ok": True, "courses": courses, "heatmap": heatmap,
            "bricks": bricks,
            "include_archived": bool(include_archived)}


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


def workshop_view(workspace: Workspace, *,
                  include_archived: bool = False,
                  now: datetime | None = None) -> dict[str, Any]:
    courses = []
    states = course_archive.resolve_course_states(workspace, now=now)
    for binding, info in _ordered_bindings(
            workspace, include_archived=include_archived, now=now):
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
            **_archive_fields(info),
        })
    return {"ok": True, "courses": courses,
            "include_archived": bool(include_archived)}


def exam_view(workspace: Workspace, *, include_archived: bool = False,
              now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    resolved = course_archive.resolve_modes_all(workspace)
    states = course_archive.resolve_course_states(workspace, now=now)
    courses = []
    for binding, info in _ordered_bindings(
            workspace, include_archived=include_archived, now=now):
        try:
            course_dir = workspace.course_dir(binding.course_slug)
        except Exception:  # noqa: BLE001
            continue
        mode_info = resolved.get(binding.course_slug) or {}
        mode = str(mode_info.get("review_mode")
                   or review_mode_rules.NO_EXAM_REVIEW_MODE)
        if not review_mode_rules.is_tracked_mode(mode):
            continue
        try:
            stats = exam_stats(course_dir)
        except (ContractError, RuntimeError):
            stats = {"questions": 0, "wrong_questions": 0, "bricks": 0,
                     "mastery_counts": {"red": 0, "yellow": 0, "green": 0,
                                        "unrated": 0}}
        questions = []
        bank_path = workspace.paths(binding.course_slug)["question_bank"]
        all_custom_questions: list[dict[str, Any]] = []
        if bank_path.is_file():
            try:
                bank = load_question_bank(bank_path)
                questions = [{
                    "question_id": question.question_id,
                    "title": question.title,
                    "chapter": question.chapter,
                    "tags": list(question.tags),
                    "difficulty": question.difficulty,
                    "exam_scope": question.exam_scope,
                } for question in bank.questions
                    if scope_allowed(question)][:100]
                all_custom_questions = [{
                    "id": question.question_id,
                    "source_type": "question",
                    "title": question.title,
                    "chapter": question.chapter,
                    "tags": list(question.tags),
                    "difficulty": question.difficulty,
                    "exam_scope": question.exam_scope or "core",
                } for question in bank.questions][:200]
            except ContractError:
                questions = []
                all_custom_questions = []
        oj_questions: list[dict[str, Any]] = []
        oj_hint_total = 0
        if mode == "coding":
            oj_problems, oj_meta = coding_mod.load_oj_problems(course_dir)
            oj_hint_total = int(oj_meta.get("hint_count") or 0) or sum(
                int(row.get("hint_count") or 0) for row in oj_problems)
            oj_questions = [{
                "question_id": row["question_id"],
                "title": row["title"],
                "chapter": row["bucket"],
                "tags": ["oj", row["bucket"]],
                "difficulty": int(row.get("tier") or 1),
            } for row in oj_problems[:100]]
            stats = dict(stats)
            stats["questions"] = int(stats.get("questions") or 0) + len(
                oj_questions)
            questions = (questions + oj_questions)[:100]
            seen_custom = {item["id"] for item in all_custom_questions}
            for row in oj_problems[:100]:
                qid = str(row.get("question_id") or "")
                if qid and qid not in seen_custom:
                    seen_custom.add(qid)
                    all_custom_questions.append({
                        "id": qid,
                        "source_type": "question",
                        "title": row.get("title") or qid,
                        "chapter": row.get("bucket") or "",
                        "tags": ["oj", str(row.get("bucket") or "")],
                        "difficulty": int(row.get("tier") or 1),
                        "exam_scope": "core",
                    })
        custom_bricks: list[dict[str, Any]] = []
        try:
            lib = load_library(course_dir)
            brick_rows = [b for b in lib.get("bricks") or [] if isinstance(b, dict)]
            # 优先展示例题/习题类知识砖，其余类型作为补充附后
            brick_rows.sort(key=lambda b: (
                0 if str(b.get("kind") or "").lower() in ("example", "exercise") else 1,
                str(b.get("lecture_stem") or ""),
                str(b.get("brick_id") or ""),
            ))
            for b in brick_rows[:200]:
                bid = str(b.get("brick_id") or "").strip()
                if not bid:
                    continue
                custom_bricks.append({
                    "id": bid,
                    "source_type": "brick",
                    "kind": str(b.get("kind") or "note"),
                    "kind_label": KIND_LABELS.get(str(b.get("kind") or ""), "知识砖"),
                    "title": str(b.get("title") or bid),
                    "chapter": str(b.get("lecture_title") or b.get("section")
                                   or b.get("lecture_stem") or ""),
                    "tags": [str(b.get("kind") or "")],
                    "difficulty": 3,
                    "exam_scope": "core",
                })
        except BricksError:
            custom_bricks = []
        recent = []
        wrong_items: list[dict[str, str]] = []
        wb = _read_json(course_dir / "bank" / "wrong_book.json", {})
        for row in (wb.get("items") or []):
            if not isinstance(row, dict):
                continue
            qid = str(row.get("question_id") or "").strip()
            if not qid or str(row.get("status") or "").lower() in ("mastered", "cleared", "resolved"):
                continue
            wrong_items.append({
                "question_id": qid,
                "title": str(row.get("title") or qid),
                "chapter": str(row.get("chapter") or ""),
            })
        exams_dir = course_dir / "bank" / "exams"
        if exams_dir.is_dir():
            for path in sorted(exams_dir.glob("*.json"),
                               key=lambda p: p.stat().st_mtime,
                               reverse=True)[:5]:
                paper = _read_json(path, {})
                recent.append({
                    "exam_id": paper.get("exam_id") or path.stem,
                    "mode": paper.get("mode") or "",
                    "selection_mode": paper.get("selection_mode") or "random",
                    "generated_at": paper.get("generated_at") or "",
                    "questions": (paper.get("counts") or {}).get("questions", 0),
                    "artifacts": paper.get("artifacts") or [],
                })
        courses.append({
            "slug": binding.course_slug,
            "name": binding.display_name or binding.course_slug,
            "review_mode": mode,
            "review_mode_label": review_mode_rules.review_mode_label(mode),
            "archived": bool(info.get("archived")),
            "archive_state": str(info.get("state") or "active"),
            "archive_reason": str(info.get("archive_reason") or ""),
            "auto_archived": bool(info.get("auto_archived")),
            "review_active": bool(info.get("review_active")),
            "evergreen": bool(info.get("evergreen")),
            "exam_end_at": str(info.get("exam_end_at") or ""),
            **stats,
            "oj_questions": len(oj_questions),
            "oj_hint_count": oj_hint_total if mode == "coding" else 0,
            "questions_list": questions,
            "custom_questions": all_custom_questions,
            "custom_bricks": custom_bricks,
            "wrong_items": wrong_items[:100],
            "recent_exams": recent,
        })
    return {"ok": True, "courses": courses,
            "include_archived": bool(include_archived)}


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
                     now: datetime | None = None,
                     ) -> list[dict[str, Any]]:
    """向宿主的空间视图追加学习相关产物（速查表 / 合订本 / 砖块数）。"""
    by_slug = {binding.course_slug: binding for binding in _all_bindings(workspace)}
    resolved = course_archive.resolve_modes_all(workspace)
    states = course_archive.resolve_course_states(workspace, now=now)
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        slug = str(row.get("slug") or "")
        binding = by_slug.get(slug)
        if binding is None:
            continue
        mode_info = resolved.get(slug) or {}
        mode = str(mode_info.get("review_mode")
                   or review_mode_rules.NO_EXAM_REVIEW_MODE)
        row["review_mode"] = mode
        row["review_mode_label"] = review_mode_rules.review_mode_label(mode)
        row["review_mode_source"] = str(mode_info.get("source") or "")
        row.update(_archive_fields(states.get(slug)))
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


def overview_extension(workspace: Workspace, *,
                       now: datetime | None = None) -> dict[str, Any]:
    """向宿主「概览」追加旧版课程/砖块统计（保持桥接契约）。

    只在追踪模式（written / memorization / coding）且未归档/未过期的活跃课程上累计分母；
    none 与 independent 不计入总掌握度与砖块总数。
    """
    moment = now or datetime.now()
    resolved = course_archive.resolve_modes_all(workspace)
    states = course_archive.resolve_course_states(workspace, now=moment)
    courses = []
    archives: list[dict[str, Any]] = []
    totals = {"bricks": 0, "red": 0, "yellow": 0, "green": 0, "unrated": 0}
    skipped: list[str] = []
    for binding, course_dir in _course_rows(workspace):
        mode_info = resolved.get(binding.course_slug) or {}
        mode = str(mode_info.get("review_mode")
                   or review_mode_rules.NO_EXAM_REVIEW_MODE)
        if not review_mode_rules.is_tracked_mode(mode):
            skipped.append(binding.course_slug)
            continue
        stats = mastery_stats(course_dir)
        counts = stats.get("counts") or {}
        courses.append({
            "slug": binding.course_slug,
            "name": binding.display_name or binding.course_slug,
            "review_mode": mode,
            "review_mode_label": review_mode_rules.review_mode_label(mode),
            "bricks": int(stats.get("total") or 0),
            "counts": counts,
            **_archive_fields(states.get(binding.course_slug)),
        })
        totals["bricks"] += int(stats.get("total") or 0)
        for key in ("red", "yellow", "green", "unrated"):
            totals[key] += int(counts.get(key) or 0)
    for binding, info in _ordered_bindings(workspace, include_archived=True,
                                           now=moment):
        if not info.get("archived"):
            continue
        mode_info = resolved.get(binding.course_slug) or {}
        mode = str(mode_info.get("review_mode")
                   or review_mode_rules.NO_EXAM_REVIEW_MODE)
        if not review_mode_rules.is_tracked_mode(mode):
            continue
        archives.append({
            "slug": binding.course_slug,
            "name": binding.display_name or binding.course_slug,
            **_archive_fields(info),
        })
    return {"courses": courses, "totals": totals,
            "archived_courses": archives,
            "study": {"bricks": totals["bricks"],
                      "tracked_courses": len(courses),
                      "archived_courses": len(archives),
                      "excluded_courses": len(skipped)}}


def widget_due_recall(workspace: Workspace, *,
                      now: datetime | None = None) -> dict[str, Any]:
    try:
        recall = recall_view(workspace, now=now)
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
        "empty": "今天没有到期的活跃备考科目砖块；已考完科目可在归档视图查看。",
    }


def widget_exam_countdown(workspace: Workspace, *,
                          now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    states = course_archive.resolve_course_states(workspace, now=now)
    resolved = course_archive.resolve_modes_all(workspace)
    rows = []
    archived_count = 0
    for binding, info in _ordered_bindings(workspace, include_archived=True,
                                           now=now):
        mode_info = resolved.get(binding.course_slug) or {}
        mode = str(mode_info.get("review_mode")
                   or review_mode_rules.NO_EXAM_REVIEW_MODE)
        if not review_mode_rules.is_countdown_visible(mode):
            continue
        if info.get("archived"):
            archived_count += 1
            continue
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
            "review_mode": mode,
            "meta": f"{date_text[:10]} · " + (
                "今天" if days_left == 0 else
                f"还有 {days_left} 天" if days_left > 0 else f"已过 {-days_left} 天"),
            "days_left": days_left,
            "status": "red" if 0 <= days_left <= 7 else "",
            "status_label": "临近" if 0 <= days_left <= 7 else "",
            "evergreen": bool(info.get("evergreen")),
            "review_active": bool(info.get("review_active")),
        })
    rows.sort(key=lambda row: (not row.get("evergreen"), row["days_left"]))
    upcoming = [row for row in rows if row["days_left"] >= 0]
    return {
        "id": "exam_countdown",
        "title": "考试倒计时",
        "tab": "exam",
        "stats": [{"label": "活跃备考", "value": len(rows)},
                  {"label": "已结课/归档", "value": archived_count}],
        "items": rows[:4],
        "archived_count": archived_count,
        "empty": ("当前没有活跃的备考科目；已考完科目可在「已结课 / 归档」视图查看。"
                  if archived_count else
                  "还没有设置考试日期；可在空间的 course_meta.json 中补充 exam.date。"),
        "hidden": not rows,
        "_upcoming": len(upcoming),
    }


def _exam_countdown_row(binding: Any, now: datetime) -> dict[str, Any]:
    exam = binding.exam if isinstance(binding.exam, dict) else {}
    date_text = str(exam.get("date") or "").strip()
    days_left = None
    if date_text:
        try:
            exam_date = datetime.fromisoformat(date_text[:10]).date()
            days_left = (exam_date - now.date()).days
        except ValueError:
            days_left = None
    return {
        "exam_date": date_text[:10],
        "exam_kind": str(exam.get("kind") or ""),
        "days_left": days_left,
    }


def review_modes_view(workspace: Workspace, *,
                      now: datetime | None = None,
                      include_archived: bool = False) -> dict[str, Any]:
    """复习模式总览：模式枚举、各空间解析结果与独立备考卡片。"""
    now = now or datetime.now()
    resolved = course_archive.resolve_modes_all(workspace)
    modes = [{"value": mode,
              "label": review_mode_rules.review_mode_label(mode)}
             for mode in review_mode_rules.REVIEW_MODES]
    courses: list[dict[str, Any]] = []
    independent: list[dict[str, Any]] = []
    for binding, archive_info in _ordered_bindings(
            workspace, include_archived=include_archived, now=now):
        slug = binding.course_slug
        info = resolved.get(slug) or {}
        mode = str(info.get("review_mode")
                   or review_mode_rules.NO_EXAM_REVIEW_MODE)
        exam_info = _exam_countdown_row(binding, now)
        row = {
            "slug": slug,
            "name": binding.display_name or slug,
            "review_mode": mode,
            "review_mode_label": review_mode_rules.review_mode_label(mode),
            "review_mode_source": str(info.get("source") or ""),
            "exam": dict(binding.exam or {}),
            **_archive_fields(archive_info),
            **exam_info,
        }
        courses.append(row)
        if mode == "independent":
            payload = review_state.independent_view(workspace, slug)
            try:
                entries = compendiums.list_entries(workspace, slug)
            except Exception:  # noqa: BLE001 - 索引异常不阻断独立卡片
                entries = []
            material_rows = [{
                "id": str(entry.get("id") or ""),
                "title": str(entry.get("title") or ""),
                "kind": str(entry.get("kind") or ""),
                "kind_label": str(entry.get("kind_label") or ""),
                "pdf_url": str(entry.get("pdf_url") or ""),
                "page_count": int(entry.get("page_count") or 0),
            } for entry in entries[:30]]
            independent.append({
                "slug": slug,
                "name": binding.display_name or slug,
                **_archive_fields(archive_info),
                **exam_info,
                "independent": payload,
                "compendiums": material_rows,
            })
    return {
        "ok": True,
        "modes": modes,
        "labels": dict(review_mode_rules.REVIEW_MODE_LABELS),
        "courses": courses,
        "independent": independent,
        "include_archived": bool(include_archived),
        "generated_at": _stamp(now),
    }


def coding_board_view(workspace: Workspace, binding: Any, *,
                      now: datetime | None = None) -> dict[str, Any]:
    return coding_mod.coding_board(workspace, binding, now=now)
