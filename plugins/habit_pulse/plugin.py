# -*- coding: utf-8 -*-
"""Habit Pulse 插件入口：生命周期钩子 + 清单 handler 导出。"""
from __future__ import annotations

from pathlib import Path

from . import commands, routes, views

PLUGIN_ID = "habit_pulse"


def on_load(context: dict) -> None:
    return None


def on_enable(context: dict) -> None:
    """只确保数据目录存在；绝不清删任何打卡记录。"""
    try:
        (Path(context["workspace_root"]) / "habits").mkdir(
            parents=True, exist_ok=True)
    except (KeyError, OSError):
        return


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
