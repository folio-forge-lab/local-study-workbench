# -*- coding: utf-8 -*-
"""灵感剪藏插件入口：生命周期钩子 + 清单 handler 导出。"""
from __future__ import annotations

from pathlib import Path

from . import commands, routes, views

PLUGIN_ID = "quick_inbox"


def on_load(context: dict) -> None:
    return None


def on_enable(context: dict) -> None:
    """只确保数据目录存在；绝不清删任何剪藏记录。"""
    try:
        (Path(context["workspace_root"]) / "clips").mkdir(
            parents=True, exist_ok=True)
    except (KeyError, OSError):
        return


def on_disable(context: dict) -> None:
    return None


def tab_clips(context: dict | None = None) -> dict:
    return {"id": "clips"}


get_clips = routes.get_clips
post_create_clip = routes.post_create_clip
post_archive_clip = routes.post_archive_clip
post_save_to_space = routes.post_save_to_space
widget_recent_clips = views.recent_widget
gateway_clip = commands.gateway_clip
gateway_clips = commands.gateway_clips
