# -*- coding: utf-8 -*-
"""斯诺克排名插件入口：清单 handler 导出与生命周期钩子。

上游静态 JSON 只在 8766 网关进程经 ``GET /api/snooker_rankings/summary``
读取并缓存；该路由标记 ``gateway_only``，8765 Web 仅做本机代理，手机 /
Tailscale 访问 8765 即可，不直接暴露网关。
"""
from __future__ import annotations

from pathlib import Path

from src.common.workspace import Workspace

from . import service

PLUGIN_ID = service.PLUGIN_ID


def on_load(context: dict) -> None:
    return None


def on_enable(context: dict) -> None:
    """只确保缓存目录存在并上报健康；不主动联网，绝不清删旧缓存。"""
    root = str(context.get("workspace_root") or "").strip()
    if not root:
        return
    try:
        service.cache_dir(Path(root)).mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    host_api = context.get("host_api")
    if host_api is not None:
        try:
            report = service.health_cache(Workspace.open(root))
            host_api.report_health("snooker_rankings.cache", report["status"],
                                   report["summary"], report.get("metrics"))
        except Exception:  # noqa: BLE001 - 心跳失败不影响启用
            pass


def on_disable(context: dict) -> None:
    """停用只解除挂载；本地缓存保留。"""
    return None


def tab_snooker(context: dict | None = None) -> dict:
    return {"id": "snooker"}


def get_summary(workspace: Workspace, payload: dict | None = None,
                query: dict | None = None) -> dict:
    """只读摘要：默认走 TTL 缓存；``?refresh=1`` 强制网关重新拉取并更新缓存。"""
    force = service.truthy_query((query or {}).get("refresh"))
    return service.build_payload(workspace, force=force)


def health_cache(workspace: Workspace) -> dict:
    return service.health_cache(workspace)
