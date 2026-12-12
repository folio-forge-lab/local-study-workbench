# -*- coding: utf-8 -*-
"""Study Pack 插件入口：生命周期钩子 + 清单 handler 导出。

数据安全约定：``on_disable`` 绝不清删任何学习数据；停用只影响宿主是否
注册本插件的导航 / 接口 / 概览卡片，随时可以重新启用。
"""
from __future__ import annotations

from src.common.workspace import Workspace
from . import importer, routes, views

PLUGIN_ID = "study_pack"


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


def on_disable(context: dict) -> None:
    """停用只解除挂载；保留全部数据，随时可再启用。"""
    return None


def tab_board(context: dict | None = None) -> dict:
    return {"id": "board"}


def tab_recall(context: dict | None = None) -> dict:
    return {"id": "recall"}


def tab_exam(context: dict | None = None) -> dict:
    return {"id": "exam"}


# ------------------------------------------------------ 清单 handler 导出 ----
get_sprint = routes.get_sprint
get_recall = routes.get_recall
get_board = routes.get_board
get_exam = routes.get_exam
get_workshop = routes.get_workshop
get_cheatsheet = routes.get_cheatsheet
post_ingest_wrong_image = routes.post_ingest_wrong_image

action_bricks_build = routes.action_bricks_build
action_bricks_review = routes.action_bricks_review
action_compendium_build = routes.action_compendium_build
action_exam_paper = routes.action_exam_paper
action_exam_hint = routes.action_exam_hint
action_exam_grade = routes.action_exam_grade

hook_import_bricks = importer.hook_import_bricks
hook_import_questions = importer.hook_import_questions

widget_due_recall = views.widget_due_recall
widget_exam_countdown = views.widget_exam_countdown


def extend_spaces(workspace: Workspace, rows: list[dict]) -> list[dict]:
    return views.spaces_extension(workspace, rows)


def overview_extension(workspace: Workspace) -> dict:
    return views.overview_extension(workspace)
