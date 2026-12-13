# -*- coding: utf-8 -*-
"""Habit Pulse 插件入口：生命周期钩子 + 清单 handler 导出。"""
from __future__ import annotations

import json
from pathlib import Path

from . import commands, routes, store, views

PLUGIN_ID = "habit_pulse"


def health_store(workspace) -> dict:
    path = store.store_path(workspace)
    if not path.is_file():
        return {"status": "healthy", "summary": "习惯存储为空，尚未写入记录。",
                "metrics": {"habits": 0}}
    try:
        json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "error",
                "summary": f"习惯存储不可读：{type(exc).__name__}",
                "metrics": {"readable": False}}
    stats = store.summary(workspace).get("stats") or {}
    return {"status": "healthy",
            "summary": f"习惯存储可用；共 {stats.get('total', 0)} 个习惯。",
            "metrics": {"readable": True, **stats}}


def on_load(context: dict) -> None:
    return None


def on_enable(context: dict) -> None:
    """只确保数据目录存在；绝不清删任何打卡记录。"""
    try:
        (Path(context["workspace_root"]) / "habits").mkdir(
            parents=True, exist_ok=True)
    except (KeyError, OSError):
        return
    host_api = context.get("host_api")
    if host_api is not None:
        try:
            from src.common.workspace import Workspace
            result = health_store(Workspace.open(context["workspace_root"]))
            host_api.report_health("habit_pulse.store", result["status"],
                                   result["summary"], result.get("metrics"))
        except Exception:  # noqa: BLE001 - 心跳失败不阻断启用
            pass


def on_disable(context: dict) -> None:
    return None


def tab_habits(context: dict | None = None) -> dict:
    return {"id": "habits"}


get_habits = routes.get_habits
post_create_habit = routes.post_create_habit
post_checkin = routes.post_checkin
action_checkin = routes.action_checkin
widget_today_habits = views.today_widget
gateway_command = commands.gateway_command
