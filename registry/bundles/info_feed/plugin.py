# -*- coding: utf-8 -*-
"""资讯与公告聚合插件：生命周期钩子与清单 handler 导出。"""
from __future__ import annotations

from pathlib import Path

from src.common.workspace import Workspace
from . import routes, store

PLUGIN_ID = "info_feed"


def on_load(context: dict) -> None:
    root = str(context.get("workspace_root") or "").strip()
    if not root:
        return
    store.bind_host_api(root, context.get("host_api"))
    try:
        store.ensure_state(Workspace.open(root))
    except Exception:  # noqa: BLE001 - 首次读取失败不阻断插件加载
        pass


def on_enable(context: dict) -> None:
    """只确保 state/ 下四份状态文件存在，绝不清空既有订阅与条目。"""
    root = str(context.get("workspace_root") or "").strip()
    if not root:
        return
    store.bind_host_api(root, context.get("host_api"))
    try:
        store.ensure_state(Workspace.open(root))
    except Exception:  # noqa: BLE001
        return
    host_api = context.get("host_api")
    if host_api is not None:
        try:
            workspace = Workspace.open(root)
            report = store.health(workspace)
            host_api.report_health("info_feed.store", report["status"],
                                   report["summary"],
                                   report.get("metrics"))
        except Exception:  # noqa: BLE001 - 心跳失败不影响启用
            pass


def on_disable(context: dict) -> None:
    """停用只解除挂载；订阅、条目与加待办映射全部保留。"""
    return None


def tab_feed(context: dict | None = None) -> dict:
    return {"id": "info_feed"}


def health_feed(workspace: Workspace) -> dict:
    return store.health(workspace)


def nav_badge(workspace_root: str) -> dict:
    """导航标签未读角标：资讯页未读条目数。"""
    try:
        workspace = Workspace.open(workspace_root)
        return {"info_feed": store.unread_count(workspace)}
    except Exception:  # noqa: BLE001 - 角标失败不影响页面
        return {}


get_feed = routes.get_feed
post_subscriptions = routes.post_subscriptions
post_custom_source = routes.post_custom_source
post_preview_custom_source = routes.post_preview_custom_source
post_delete_custom_source = routes.post_delete_custom_source
post_add_ddl = routes.post_add_ddl
post_sync = routes.post_sync
post_catalog = routes.post_catalog
post_read = routes.post_read
post_read_all = routes.post_read_all
post_notify = routes.post_notify
get_academic_calendar = routes.get_academic_calendar
post_academic_calendar = routes.post_academic_calendar
post_calendar_parse_image = routes.post_calendar_parse_image
get_delivery_queue = routes.get_delivery_queue
post_delivery_queue = routes.post_delivery_queue
get_widget = routes.get_widget
post_widget = routes.post_widget
post_widget_refresh = routes.post_widget_refresh
gateway_feed = routes.gateway_feed
