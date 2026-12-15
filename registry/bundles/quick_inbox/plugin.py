# -*- coding: utf-8 -*-
"""灵感剪藏插件入口：生命周期钩子 + 清单 handler 导出。"""
from __future__ import annotations

import json
from pathlib import Path

from . import commands, routes, store, views

PLUGIN_ID = "quick_inbox"


def health_store(workspace) -> dict:
    path = store.store_path(workspace)
    if not path.is_file():
        return {"status": "healthy", "summary": "剪藏存储为空，尚未写入记录。",
                "metrics": {"total": 0, "today": 0, "archived": 0}}
    try:
        json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "error",
                "summary": f"剪藏存储不可读：{type(exc).__name__}",
                "metrics": {"readable": False}}
    stats = store.summary(workspace).get("stats") or {}
    return {"status": "healthy",
            "summary": f"剪藏存储可用；共 {stats.get('total', 0)} 条记录。",
            "metrics": {"readable": True, **stats}}


def on_load(context: dict) -> None:
    return None


def on_enable(context: dict) -> None:
    """只确保数据目录存在；绝不清删任何剪藏记录。"""
    try:
        (Path(context["workspace_root"]) / "clips").mkdir(
            parents=True, exist_ok=True)
    except (KeyError, OSError):
        return
    host_api = context.get("host_api")
    if host_api is not None:
        try:
            from src.common.workspace import Workspace
            result = health_store(Workspace.open(context["workspace_root"]))
            host_api.report_health("quick_inbox.store", result["status"],
                                   result["summary"], result.get("metrics"))
        except Exception:  # noqa: BLE001 - 心跳失败不阻断启用
            pass


def on_disable(context: dict) -> None:
    return None


def tab_clips(context: dict | None = None) -> dict:
    return {"id": "clips"}


get_clips = routes.get_clips
post_create_clip = routes.post_create_clip
post_archive_clip = routes.post_archive_clip
post_save_to_space = routes.post_save_to_space
post_clips_to_ddl = routes.post_to_ddl
post_clips_to_note = routes.post_to_note
widget_recent_clips = views.recent_widget
gateway_clip = commands.gateway_clip
gateway_clips = commands.gateway_clips
