# -*- coding: utf-8 -*-
"""Study Pack HTTP 处理器：清单 api_handlers / actions 的代码实现。"""
from __future__ import annotations

import base64
import binascii
import json
from typing import Any

from src.common import review_modes as review_mode_rules
from src.common.workspace import Workspace
from src.web.ocr import resolve_vision_hook
from . import compendiums, drill, notes, review_state, views, weakness
from .bricks import build_library, schedule_review
from .compendium import build_cheatsheet
from .exam import (
    create_basket_review_paper,
    create_paper,
    grade_answer,
    reveal_hint,
)
from .ingest import ingest_wrong_image


def _query_value(query: dict[str, Any] | None, name: str) -> str:
    values = (query or {}).get(name) or [""]
    return str(values[0] if values else "")


def _query_bool(query: dict[str, Any] | None, name: str) -> bool:
    value = _query_value(query, name).strip().lower()
    return value in ("1", "true", "yes", "on", "是")


def _require_course(workspace: Workspace, args: dict[str, Any] | None):
    slug = str((args or {}).get("course") or "").strip()
    if not slug:
        raise ValueError("缺少 course 参数。")
    return workspace.binding(slug)


# ------------------------------------------------------------ GET 接口 ----
def get_sprint(workspace: Workspace, payload: dict[str, Any] | None = None,
               query: dict[str, Any] | None = None) -> dict[str, Any]:
    course = _query_value(query, "course")
    offset_text = _query_value(query, "offset")
    limit_text = _query_value(query, "limit")
    try:
        offset = max(0, int(offset_text)) if offset_text else 0
    except ValueError:
        offset = 0
    try:
        limit = max(1, min(int(limit_text), 100)) if limit_text else None
    except ValueError:
        limit = None
    return views.sprint_view(workspace, course=course or None,
                             offset=offset, limit=limit,
                             include_archived=_query_bool(query, "include_archived"))


def get_recall(workspace: Workspace, payload: dict[str, Any] | None = None,
               query: dict[str, Any] | None = None) -> dict[str, Any]:
    return views.recall_view(
        workspace, include_archived=_query_bool(query, "include_archived"))


def get_board(workspace: Workspace, payload: dict[str, Any] | None = None,
              query: dict[str, Any] | None = None) -> dict[str, Any]:
    return views.board_view(
        workspace, include_archived=_query_bool(query, "include_archived"))


def get_exam(workspace: Workspace, payload: dict[str, Any] | None = None,
             query: dict[str, Any] | None = None) -> dict[str, Any]:
    return views.exam_view(
        workspace, include_archived=_query_bool(query, "include_archived"))


def get_review_modes(workspace: Workspace,
                     payload: dict[str, Any] | None = None,
                     query: dict[str, Any] | None = None) -> dict[str, Any]:
    return views.review_modes_view(
        workspace, include_archived=_query_bool(query, "include_archived"))


def get_weakness_summary(workspace: Workspace,
                         payload: dict[str, Any] | None = None,
                         query: dict[str, Any] | None = None
                         ) -> dict[str, Any]:
    """实时薄弱点聚合（只读）：活跃课程 mastery / wrong_book / 复习状态。"""
    return weakness.build_live_weakness_payload(workspace)


def get_coding_board(workspace: Workspace,
                     payload: dict[str, Any] | None = None,
                     query: dict[str, Any] | None = None) -> dict[str, Any]:
    course = _query_value(query, "course").strip()
    binding = _require_course(workspace, {"course": course})
    return views.coding_board_view(workspace, binding)


def get_workshop(workspace: Workspace, payload: dict[str, Any] | None = None,
                 query: dict[str, Any] | None = None) -> dict[str, Any]:
    return views.workshop_view(
        workspace, include_archived=_query_bool(query, "include_archived"))


def get_cheatsheet(workspace: Workspace,
                   payload: dict[str, Any] | None = None,
                   query: dict[str, Any] | None = None) -> dict[str, Any]:
    course = _query_value(query, "course")
    return views.cheatsheet_text(workspace, course)


def get_notes(workspace: Workspace, payload: dict[str, Any] | None = None,
              query: dict[str, Any] | None = None) -> dict[str, Any]:
    return notes.notes_view(workspace)


def get_notes_search(workspace: Workspace,
                     payload: dict[str, Any] | None = None,
                     query: dict[str, Any] | None = None) -> dict[str, Any]:
    return notes.search_notes(
        workspace, _query_value(query, "q"),
        course=_query_value(query, "course"))


def get_compendiums(workspace: Workspace,
                    payload: dict[str, Any] | None = None,
                    query: dict[str, Any] | None = None) -> dict[str, Any]:
    course = _query_value(query, "course")
    return {"ok": True, "course": course,
            "entries": compendiums.list_entries(workspace, course)}


def get_notes_export_zip(workspace: Workspace,
                         payload: dict[str, Any] | None = None,
                         query: dict[str, Any] | None = None) -> dict[str, Any]:
    import re as _re
    from urllib.parse import quote as _quote

    course = _query_value(query, "course")
    raw_stems = [s for s in _query_value(query, "stems").split(",") if s.strip()]
    raw_tx = _query_value(query, "include_transcript").strip().lower()
    include_tx = raw_tx in ("1", "true", "yes", "on")
    data, filename, meta = compendiums.export_lectures_zip(
        workspace, course, stems=raw_stems, include_transcript=include_tx)
    binding = workspace.binding(meta["course"])
    display = _re.sub(r'[\\/:*?"<>|\r\n]+', "_",
                      str(binding.display_name or binding.course_slug).strip())
    dl_name = f"{display}_lectures.zip" if display else filename
    ascii_fallback = _re.sub(r"[^A-Za-z0-9._-]", "_", filename) or "lectures.zip"
    return {
        "body": data,
        "content_type": "application/zip",
        "headers": {
            "Cache-Control": "no-store",
            "Content-Disposition": (
                f'attachment; filename="{ascii_fallback}"; '
                f"filename*=UTF-8''{_quote(dl_name, safe='')}"
            ),
        },
    }


# ----------------------------------------------------------- POST 接口 ----
def post_notes_pin(workspace: Workspace,
                   payload: dict[str, Any] | None = None,
                   query: dict[str, Any] | None = None) -> dict[str, Any]:
    return notes.toggle_pin(workspace, payload or {})


def post_notes_make_brick(workspace: Workspace,
                          payload: dict[str, Any] | None = None,
                          query: dict[str, Any] | None = None) -> dict[str, Any]:
    return notes.create_quick_brick(workspace, payload or {})


def post_ingest_wrong_image(workspace: Workspace,
                            payload: dict[str, Any] | None = None,
                            query: dict[str, Any] | None = None
                            ) -> dict[str, Any]:
    payload = payload or {}
    image_bytes = None
    encoded = str(payload.get("image_base64") or "").strip()
    if encoded:
        try:
            image_bytes = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("image_base64 不是合法 Base64") from None
    return ingest_wrong_image(
        workspace, str(payload.get("course") or ""),
        image_bytes=image_bytes,
        text=str(payload.get("text") or ""),
        question_id=str(payload.get("question_id") or ""),
        brick_ids=[str(item) for item in payload.get("brick_ids") or []],
        vision_hook=resolve_vision_hook(workspace))


def post_compendium_upload(workspace: Workspace,
                           payload: dict[str, Any] | None = None,
                           query: dict[str, Any] | None = None
                           ) -> dict[str, Any]:
    payload = payload or {}
    body = payload.get("body")
    if not isinstance(body, (bytes, bytearray)) or not body:
        raise ValueError("上传请求必须是 PDF 二进制流。")
    return {"ok": True, "entry": compendiums.upload_pdf(
        workspace, _query_value(query, "course"),
        filename=_query_value(query, "filename"),
        title=_query_value(query, "title"),
        kind=_query_value(query, "kind"),
        data=bytes(body))}


def post_compendium_bind(workspace: Workspace,
                         payload: dict[str, Any] | None = None,
                         query: dict[str, Any] | None = None
                         ) -> dict[str, Any]:
    payload = payload or {}
    return compendiums.bind_pdfs(
        workspace, str(payload.get("course") or ""),
        title=str(payload.get("title") or ""),
        kind=str(payload.get("kind") or "compendium"),
        sources=payload.get("sources") or [])


def post_compendium_build(workspace: Workspace,
                          payload: dict[str, Any] | None = None,
                          query: dict[str, Any] | None = None
                          ) -> dict[str, Any]:
    payload = payload or {}
    raw_include = payload.get("include_answers")
    include_answers = True if raw_include is None else bool(raw_include)
    only_kinds = payload.get("only_kinds")
    answer_placement = payload.get("answer_placement")
    return compendiums.build_compilation(
        workspace, str(payload.get("course") or ""),
        title=str(payload.get("title") or ""),
        lecture_stems=payload.get("lecture_stems") or [],
        statuses=payload.get("statuses") or [],
        kinds=payload.get("kinds") or [],
        include_answers=include_answers,
        only_kinds=only_kinds,
        answer_placement=answer_placement)


def post_compendium_delete(workspace: Workspace,
                           payload: dict[str, Any] | None = None,
                           query: dict[str, Any] | None = None
                           ) -> dict[str, Any]:
    payload = payload or {}
    return compendiums.delete_entry(
        workspace, str(payload.get("course") or ""),
        str(payload.get("id") or ""))


# -------------------------------------------------------------- 动作 ----
def action_bricks_build(workspace: Workspace,
                        args: dict[str, Any] | None = None) -> dict[str, Any]:
    binding = _require_course(workspace, args)
    return build_library(workspace, binding.course_slug)


def action_bricks_review(workspace: Workspace,
                         args: dict[str, Any] | None = None
                         ) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    record = schedule_review(
        workspace.paths(binding.course_slug)["mastery"],
        str(args.get("brick_id") or ""), str(args.get("rating") or ""),
        course_id=binding.course_slug)
    return {"ok": True, "record": record}


def action_compendium_build(workspace: Workspace,
                            args: dict[str, Any] | None = None
                            ) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return build_cheatsheet(
        data_dir=workspace.root, course=binding.course_slug,
        only_kinds=list(args.get("only_kinds") or []),
        weak_only=bool(args.get("weak_only")),
        build_pdf=bool(args.get("build_pdf", False)))


def action_exam_paper(workspace: Workspace,
                      args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    mode = str(args.get("mode") or "").strip()
    if not mode:
        resolved_mode, _source = review_mode_rules.resolve_binding_mode(
            workspace, binding)
        mode = "oj" if resolved_mode == "coding" else "written"
    weak = bool(args.get("weak"))
    prefer_ids = [str(item) for item in args.get("prefer_ids") or []
                  if str(item).strip()]
    if weak and mode == "oj" and not prefer_ids:
        state = review_state.coding_view(workspace, binding.course_slug)
        wrong_book = views._read_json(
            workspace.course_dir(binding.course_slug)
            / "bank" / "wrong_book.json", {})
        wrong_items = wrong_book.get("items") if isinstance(
            wrong_book, dict) else []
        prefer_ids = review_state.weak_problem_ids(
            {"coding": state}, wrong_items if isinstance(wrong_items, list)
            else [])
    raw_export_pdf = args.get("export_pdf")
    export_pdf = True if raw_export_pdf is None else bool(raw_export_pdf)
    selected_items = args.get("selected_items")
    return create_paper(
        workspace.course_dir(binding.course_slug), binding.course_slug,
        chapters=list(args.get("chapters") or []),
        tags=list(args.get("tags") or []),
        limit=int(args["limit"]) if args.get("limit") else None,
        mode=mode,
        duration_min=int(args["duration"]) if args.get("duration") else None,
        seed=args.get("seed"), weak=weak,
        prefer_ids=prefer_ids or None,
        include_prereq=bool(args.get("include_prereq") or args.get("include-prereq")),
        selected_items=list(selected_items) if isinstance(selected_items, list) else None,
        paper_title=str(args.get("paper_title") or ""),
        export_pdf=export_pdf,
        pdf_backend=args.get("pdf_backend"))


def post_exam_basket_export(workspace: Workspace,
                           payload: dict[str, Any] | None = None,
                           query: dict[str, Any] | None = None
                           ) -> dict[str, Any]:
    return action_exam_basket_export(workspace, payload or {})


def action_exam_basket_export(workspace: Workspace,
                              args: dict[str, Any] | None = None
                              ) -> dict[str, Any]:
    args = args or {}
    selected_items = args.get("selected_items")
    if not isinstance(selected_items, list) or not selected_items:
        raise ValueError("请先向组卷篮加入至少 1 道题目或知识砖。")
    raw_course = str(args.get("course") or "").strip()
    if not raw_course or raw_course == "all":
        for row in selected_items:
            if isinstance(row, dict) and str(row.get("course") or "").strip():
                raw_course = str(row.get("course") or "").strip()
                break
    binding = _require_course(workspace, {"course": raw_course})
    mode = str(args.get("mode") or "written").strip() or "written"
    raw_export_pdf = args.get("export_pdf")
    export_pdf = True if raw_export_pdf is None else bool(raw_export_pdf)
    extra_dirs = {
        row.course_slug: workspace.course_dir(row.course_slug)
        for row in workspace.courses
    }
    return create_basket_review_paper(
        workspace.course_dir(binding.course_slug),
        binding.course_slug,
        selected_items=selected_items,
        paper_title=str(args.get("paper_title") or ""),
        answer_placement=str(args.get("answer_placement") or "appendix"),
        duration_min=int(args["duration"]) if args.get("duration") else None,
        mode=mode,
        export_pdf=export_pdf,
        pdf_backend=args.get("pdf_backend"),
        extra_course_dirs=extra_dirs,
    )


def action_exam_hint(workspace: Workspace,
                     args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    question_id = str(args.get("question_id") or "")
    level = int(args.get("level") or 1)
    result = reveal_hint(workspace.course_dir(binding.course_slug),
                         question_id, level)
    if question_id.strip().startswith("oj-"):
        review_state.record_hint(
            workspace, binding.course_slug, question_id, level)
    return result


def action_exam_grade(workspace: Workspace,
                      args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    question_id = str(args.get("question_id") or "")
    result_name = str(args.get("result") or "wrong")
    result = grade_answer(
        workspace.course_dir(binding.course_slug), binding.course_slug,
        question_id, result=result_name,
        note=str(args.get("note") or "web"))
    if question_id.strip().startswith("oj-"):
        result["coding_state"] = review_state.record_exam_grade(
            workspace, binding.course_slug, question_id, result_name)
    return result


def action_review_mode(workspace: Workspace,
                       args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    raw_mode = args.get("review_mode")
    if raw_mode is None:
        raw_mode = args.get("mode")
    raw_text = str(raw_mode or "").strip()
    normalized = review_mode_rules.normalize_review_mode(raw_text)
    if raw_text and not normalized:
        raise ValueError(
            f"不支持的复习模式：{raw_text!r}（可选 "
            f"{' / '.join(review_mode_rules.REVIEW_MODES)}）")
    review_mode_rules.save_workspace_override(
        workspace, binding.course_slug, normalized)
    resolved, source = review_mode_rules.resolve_binding_mode(
        workspace, binding)
    return {
        "ok": True,
        "course": binding.course_slug,
        "review_mode": resolved,
        "review_mode_label": review_mode_rules.review_mode_label(resolved),
        "review_mode_source": source,
        "override": normalized,
    }


def action_independent_checklist(
        workspace: Workspace, args: dict[str, Any] | None = None
) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return review_state.update_checklist(
        workspace, binding.course_slug, args)


def action_independent_resource(
        workspace: Workspace, args: dict[str, Any] | None = None
) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return review_state.update_resources(
        workspace, binding.course_slug, args)


def action_coding_mark(workspace: Workspace,
                       args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return review_state.mark_problem(
        workspace, binding.course_slug,
        str(args.get("problem_id") or ""), str(args.get("state") or ""))


def action_coding_rootcause(
        workspace: Workspace, args: dict[str, Any] | None = None
) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    tags = args.get("tags")
    if isinstance(tags, str):
        tags = [tags]
    return review_state.set_root_cause(
        workspace, binding.course_slug,
        str(args.get("target_type") or ""),
        str(args.get("target_id") or ""),
        verdict=str(args.get("verdict") or ""),
        tags=list(tags or []))


# ------------------------------------------------------------ 梯度刷题 ----
def get_drill_buckets(workspace: Workspace,
                      payload: dict[str, Any] | None = None,
                      query: dict[str, Any] | None = None) -> dict[str, Any]:
    slug = _query_value(query, "course")
    if not slug:
        raise ValueError("缺少 course 参数。")
    workspace.binding(slug)
    return drill.buckets_view(workspace, slug)


def get_drill_session(workspace: Workspace,
                      payload: dict[str, Any] | None = None,
                      query: dict[str, Any] | None = None) -> dict[str, Any]:
    slug = _query_value(query, "course")
    if not slug:
        raise ValueError("缺少 course 参数。")
    workspace.binding(slug)
    return drill.get_session(workspace, slug)


def get_drill_kp(workspace: Workspace,
                 payload: dict[str, Any] | None = None,
                 query: dict[str, Any] | None = None) -> dict[str, Any]:
    slug = _query_value(query, "course")
    if not slug:
        raise ValueError("缺少 course 参数。")
    workspace.binding(slug)
    return drill.kp_view(workspace, slug, _query_value(query, "problem_id"))


def get_drill_coverage(workspace: Workspace,
                       payload: dict[str, Any] | None = None,
                       query: dict[str, Any] | None = None) -> dict[str, Any]:
    slug = _query_value(query, "course")
    if not slug:
        raise ValueError("缺少 course 参数。")
    workspace.binding(slug)
    return drill.coverage_view(workspace, slug)


def get_drill_weak(workspace: Workspace,
                   payload: dict[str, Any] | None = None,
                   query: dict[str, Any] | None = None) -> dict[str, Any]:
    slug = _query_value(query, "course")
    if not slug:
        raise ValueError("缺少 course 参数。")
    workspace.binding(slug)
    return drill.weak_view(workspace, slug)


def get_drill_solution(workspace: Workspace,
                       payload: dict[str, Any] | None = None,
                       query: dict[str, Any] | None = None) -> dict[str, Any]:
    slug = _query_value(query, "course")
    if not slug:
        raise ValueError("缺少 course 参数。")
    workspace.binding(slug)
    return drill.solution_view(
        workspace, slug, _query_value(query, "problem_id"))


def get_drill_tree(workspace: Workspace,
                   payload: dict[str, Any] | None = None,
                   query: dict[str, Any] | None = None) -> dict[str, Any]:
    slug = _query_value(query, "course")
    if not slug:
        raise ValueError("缺少 course 参数。")
    workspace.binding(slug)
    return drill.tree_view(workspace, slug)


def get_drill_kp_digest(workspace: Workspace,
                        payload: dict[str, Any] | None = None,
                        query: dict[str, Any] | None = None) -> dict[str, Any]:
    slug = _query_value(query, "course")
    if not slug:
        raise ValueError("缺少 course 参数。")
    workspace.binding(slug)
    include_raw = _query_value(query, "include_excluded").strip().lower()
    return drill.kp_digest(
        workspace, slug,
        chapter_id=_query_value(query, "chapter_id"),
        section_id=_query_value(query, "section_id"),
        include_excluded=include_raw in ("1", "true", "yes", "on"))


def get_drill_kp_read_state(workspace: Workspace,
                            payload: dict[str, Any] | None = None,
                            query: dict[str, Any] | None = None
                            ) -> dict[str, Any]:
    slug = _query_value(query, "course")
    if not slug:
        raise ValueError("缺少 course 参数。")
    return drill.kp_read_state(workspace, slug)


def post_drill_kp_read(workspace: Workspace,
                       payload: dict[str, Any] | None = None,
                       query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    slug = str(payload.get("course")
               or _query_value(query, "course")).strip()
    if not slug:
        raise ValueError("缺少 course 参数。")
    viewed = payload.get("viewed", True)
    if isinstance(viewed, str):
        viewed = viewed.strip().lower() not in ("0", "false", "no")
    return drill.mark_kp_read(
        workspace, slug,
        section_id=str(payload.get("section_id")
                       or _query_value(query, "section_id")).strip(),
        status=str(payload.get("status")
                   or _query_value(query, "status")).strip(),
        chapter_id=str(payload.get("chapter_id")
                       or _query_value(query, "chapter_id")).strip(),
        viewed=bool(viewed))


def get_drill_job(workspace: Workspace,
                  payload: dict[str, Any] | None = None,
                  query: dict[str, Any] | None = None) -> dict[str, Any]:
    slug = _query_value(query, "course")
    if not slug:
        raise ValueError("缺少 course 参数。")
    workspace.binding(slug)
    job_id = _query_value(query, "id") or _query_value(query, "job_id")
    return drill.get_job(workspace, slug, job_id)


def post_drill_job_cancel(workspace: Workspace,
                          payload: dict[str, Any] | None = None,
                          query: dict[str, Any] | None = None
                          ) -> dict[str, Any]:
    payload = payload or {}
    slug = str(payload.get("course") or _query_value(query, "course")).strip()
    if not slug:
        raise ValueError("缺少 course 参数。")
    workspace.binding(slug)
    job_id = str(payload.get("id") or payload.get("job_id")
                 or _query_value(query, "id") or "").strip()
    return drill.cancel_job(workspace, slug, job_id)


def action_drill_start(workspace: Workspace,
                       args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return drill.start_session(
        workspace, binding.course_slug,
        mode=str(args.get("mode") or "gradient"),
        bucket=str(args.get("bucket") or ""),
        screen=int(args.get("screen") if args.get("screen") is not None else 2),
        per_tier=int(args.get("per_tier") if args.get("per_tier") is not None else 2),
        count=int(args.get("count") if args.get("count") is not None else 6),
        seed=args.get("seed"),
        force=bool(args.get("force")),
        sources=str(args.get("sources") or "all"),
        include_variants=bool(args.get("include_variants", True)),
        chapter_id=str(args.get("chapter_id") or ""),
        section_id=str(args.get("section_id") or ""),
        paper_id=str(args.get("paper_id") or ""))


def action_drill_hint(workspace: Workspace,
                      args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return drill.reveal_hint(workspace, binding.course_slug)


def action_drill_reveal(workspace: Workspace,
                        args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return drill.reveal_all(workspace, binding.course_slug)


def action_drill_grade(workspace: Workspace,
                       args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return drill.grade(
        workspace, binding.course_slug,
        rating=str(args.get("rating") or ""),
        brick_id=str(args.get("brick_id") or ""),
        write=bool(args.get("write", True)))


def action_drill_skip(workspace: Workspace,
                      args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return drill.skip(workspace, binding.course_slug)


def action_drill_collapse(workspace: Workspace,
                          args: dict[str, Any] | None = None
                          ) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return drill.collapse_answer(workspace, binding.course_slug)


def action_drill_nav(workspace: Workspace,
                     args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return drill.navigate(workspace, binding.course_slug,
                          str(args.get("dir") or ""))


def action_drill_jump(workspace: Workspace,
                      args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return drill.jump_to_problem(
        workspace, binding.course_slug, str(args.get("problem_id") or ""))


def action_drill_redo(workspace: Workspace,
                      args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return drill.redo_weak(workspace, binding.course_slug)


def action_drill_variant(workspace: Workspace,
                         args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return drill.submit_variant_job(
        workspace, binding.course_slug,
        problem_id=str(args.get("problem_id") or ""),
        mode=str(args.get("mode") or "auto"))


def action_drill_variant_import(workspace: Workspace,
                                args: dict[str, Any] | None = None
                                ) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    problem = args.get("problem")
    if isinstance(problem, str):
        text = problem.strip()
        try:
            problem = json.loads(text)
        except ValueError:
            # 新协议：允许直接粘贴 <<<STEM>>>... 分段 Markdown 文本导入
            problem = text
    return drill.import_variant(
        workspace, binding.course_slug,
        origin_problem_id=str(args.get("origin_problem_id") or ""),
        problem=problem)


def action_drill_solution(workspace: Workspace,
                          args: dict[str, Any] | None = None
                          ) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return drill.submit_solution_job(
        workspace, binding.course_slug,
        problem_id=str(args.get("problem_id") or ""),
        mode=str(args.get("mode") or "auto"))


def action_drill_reformat(workspace: Workspace,
                          args: dict[str, Any] | None = None
                          ) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return drill.submit_reformat_job(
        workspace, binding.course_slug,
        problem_id=str(args.get("problem_id") or ""),
        mode=str(args.get("mode") or "auto"))
