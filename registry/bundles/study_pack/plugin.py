# -*- coding: utf-8 -*-
"""Study Pack 插件入口：生命周期钩子 + 清单 handler 导出。

数据安全约定：``on_disable`` 绝不清删任何学习数据；停用只影响宿主是否
注册本插件的导航 / 接口 / 概览卡片，随时可以重新启用。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.common.workspace import Workspace
from . import importer, routes, views

PLUGIN_ID = "study_pack"


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def health_bricks(workspace: Workspace) -> dict[str, Any]:
    lectures = bricks = 0
    empty: list[str] = []
    for binding in workspace.courses:
        index = _read_json(
            workspace.paths(binding.course_slug)["bricks_index"], {})
        counts = index.get("counts") if isinstance(index, dict) else {}
        lectures += int((counts or {}).get("lectures") or 0)
        bricks += int((counts or {}).get("bricks") or 0)
        if not (counts or {}).get("bricks"):
            empty.append(binding.course_slug)
    status = "healthy" if bricks else "stale"
    summary = (f"{len(workspace.courses)} 个课程、{lectures} 个讲次、"
               f"{bricks} 块知识砖。" if bricks
               else "尚未生成知识砖；导入讲义后可一键生成。")
    return {"status": status, "summary": summary,
            "metrics": {"courses": len(workspace.courses),
                        "lectures": lectures, "bricks": bricks,
                        "empty_courses": len(empty)}}


def health_questions(workspace: Workspace) -> dict[str, Any]:
    banks = fts = 0
    for binding in workspace.courses:
        paths = workspace.paths(binding.course_slug)
        bank = _read_json(paths["question_bank"], {})
        if (bank.get("questions") if isinstance(bank, dict) else None):
            banks += 1
        if paths["fts_db"].is_file():
            fts += 1
    if banks and fts >= banks:
        status = "healthy"
        summary = f"{banks} 个题库与 FTS5 索引可用。"
    elif banks:
        status = "degraded"
        summary = f"{banks} 个题库中仅 {fts} 个具备 FTS5 索引。"
    else:
        status = "stale"
        summary = "尚未导入题库。"
    return {"status": status, "summary": summary,
            "metrics": {"banks": banks, "fts": fts}}


def on_load(context: dict) -> None:
    """模块首次导入后的钩子（进程内一次）。"""
    return None


def on_enable(context: dict) -> None:
    """启用时补齐已注册空间的基础目录（幂等，不写任何学习数据）。"""
    try:
        workspace = Workspace.open(context.get("workspace_root"))
    except (OSError, ValueError):
        return
    for binding in workspace.courses:
        try:
            workspace.ensure_course_layout(binding.course_slug)
        except (OSError, ValueError):
            continue
    host_api = context.get("host_api")
    if host_api is not None:
        for check_id, handler in (("study_pack.bricks", health_bricks),
                                  ("study_pack.questions",
                                   health_questions)):
            try:
                result = handler(workspace)
                host_api.report_health(
                    check_id, result["status"], result["summary"],
                    result.get("metrics"))
            except Exception:  # noqa: BLE001 - 心跳失败不阻断启用
                continue


def on_disable(context: dict) -> None:
    """停用只解除挂载；保留全部数据，随时可再启用。"""
    return None


def tab_board(context: dict | None = None) -> dict:
    return {"id": "board"}


def tab_notes(context: dict | None = None) -> dict:
    return {"id": "notes"}


def tab_recall(context: dict | None = None) -> dict:
    return {"id": "recall"}


def tab_exam(context: dict | None = None) -> dict:
    return {"id": "exam"}


# ------------------------------------------------------ 清单 handler 导出 ----
get_sprint = routes.get_sprint
get_recall = routes.get_recall
get_board = routes.get_board
get_exam = routes.get_exam
get_review_modes = routes.get_review_modes
get_weakness_summary = routes.get_weakness_summary
get_coding_board = routes.get_coding_board
get_workshop = routes.get_workshop
get_cheatsheet = routes.get_cheatsheet
get_notes = routes.get_notes
get_notes_search = routes.get_notes_search
get_notes_export_zip = routes.get_notes_export_zip
get_compendiums = routes.get_compendiums
get_drill_buckets = routes.get_drill_buckets
get_drill_session = routes.get_drill_session
get_drill_tree = routes.get_drill_tree
get_drill_kp_digest = routes.get_drill_kp_digest
get_drill_kp_read_state = routes.get_drill_kp_read_state
post_drill_kp_read = routes.post_drill_kp_read
get_drill_kp = routes.get_drill_kp
get_drill_coverage = routes.get_drill_coverage
get_drill_weak = routes.get_drill_weak
get_drill_solution = routes.get_drill_solution
get_drill_job = routes.get_drill_job
post_drill_job_cancel = routes.post_drill_job_cancel
post_notes_pin = routes.post_notes_pin
post_notes_make_brick = routes.post_notes_make_brick
post_ingest_wrong_image = routes.post_ingest_wrong_image
post_compendium_upload = routes.post_compendium_upload
post_compendium_bind = routes.post_compendium_bind
post_compendium_build = routes.post_compendium_build
post_compendium_delete = routes.post_compendium_delete
post_exam_basket_export = routes.post_exam_basket_export

action_bricks_build = routes.action_bricks_build
action_bricks_review = routes.action_bricks_review
action_compendium_build = routes.action_compendium_build
action_exam_paper = routes.action_exam_paper
action_exam_basket_export = routes.action_exam_basket_export
action_exam_hint = routes.action_exam_hint
action_exam_grade = routes.action_exam_grade
action_review_mode = routes.action_review_mode
action_independent_checklist = routes.action_independent_checklist
action_independent_resource = routes.action_independent_resource
action_coding_mark = routes.action_coding_mark
action_coding_rootcause = routes.action_coding_rootcause
action_drill_start = routes.action_drill_start
action_drill_hint = routes.action_drill_hint
action_drill_reveal = routes.action_drill_reveal
action_drill_grade = routes.action_drill_grade
action_drill_skip = routes.action_drill_skip
action_drill_collapse = routes.action_drill_collapse
action_drill_nav = routes.action_drill_nav
action_drill_jump = routes.action_drill_jump
action_drill_redo = routes.action_drill_redo
action_drill_variant = routes.action_drill_variant
action_drill_variant_import = routes.action_drill_variant_import
action_drill_solution = routes.action_drill_solution
action_drill_reformat = routes.action_drill_reformat

hook_import_bricks = importer.hook_import_bricks
hook_import_questions = importer.hook_import_questions

widget_due_recall = views.widget_due_recall
widget_exam_countdown = views.widget_exam_countdown


def extend_spaces(workspace: Workspace, rows: list[dict]) -> list[dict]:
    return views.spaces_extension(workspace, rows)


def overview_extension(workspace: Workspace) -> dict:
    return views.overview_extension(workspace)
