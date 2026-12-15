# -*- coding: utf-8 -*-
"""Study Pack HTTP 处理器：清单 api_handlers / actions 的代码实现。"""
from __future__ import annotations

import base64
import binascii
from typing import Any

from src.common.workspace import Workspace
from src.web.ocr import resolve_vision_hook
from . import compendiums, notes, views
from .bricks import build_library, schedule_review
from .compendium import build_cheatsheet
from .exam import create_paper, grade_answer, reveal_hint
from .ingest import ingest_wrong_image


def _query_value(query: dict[str, Any] | None, name: str) -> str:
    values = (query or {}).get(name) or [""]
    return str(values[0] if values else "")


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
                             offset=offset, limit=limit)


def get_recall(workspace: Workspace, payload: dict[str, Any] | None = None,
               query: dict[str, Any] | None = None) -> dict[str, Any]:
    return views.recall_view(workspace)


def get_board(workspace: Workspace, payload: dict[str, Any] | None = None,
              query: dict[str, Any] | None = None) -> dict[str, Any]:
    return views.board_view(workspace)


def get_exam(workspace: Workspace, payload: dict[str, Any] | None = None,
             query: dict[str, Any] | None = None) -> dict[str, Any]:
    return views.exam_view(workspace)


def get_workshop(workspace: Workspace, payload: dict[str, Any] | None = None,
                 query: dict[str, Any] | None = None) -> dict[str, Any]:
    return views.workshop_view(workspace)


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
    return compendiums.build_compilation(
        workspace, str(payload.get("course") or ""),
        title=str(payload.get("title") or ""),
        lecture_stems=payload.get("lecture_stems") or [],
        statuses=payload.get("statuses") or [],
        kinds=payload.get("kinds") or [])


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
    return create_paper(
        workspace.course_dir(binding.course_slug), binding.course_slug,
        chapters=list(args.get("chapters") or []),
        tags=list(args.get("tags") or []),
        limit=int(args["limit"]) if args.get("limit") else None,
        mode=str(args.get("mode") or "written"),
        duration_min=int(args["duration"]) if args.get("duration") else None,
        seed=args.get("seed"))


def action_exam_hint(workspace: Workspace,
                     args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return reveal_hint(workspace.course_dir(binding.course_slug),
                       str(args.get("question_id") or ""),
                       int(args.get("level") or 1))


def action_exam_grade(workspace: Workspace,
                      args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    binding = _require_course(workspace, args)
    return grade_answer(
        workspace.course_dir(binding.course_slug), binding.course_slug,
        str(args.get("question_id") or ""),
        result=str(args.get("result") or "wrong"),
        note=str(args.get("note") or "web"))
