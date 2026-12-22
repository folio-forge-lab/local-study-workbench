# -*- coding: utf-8 -*-
"""可选的原生 Agent 运行时钩子解析。

私有桥接层可以通过环境变量 ``STUDY_WORKBENCH_AGENT_HOOK``（或
``workspace.json`` 的 ``assistant.agent_hook``）注入一个模块，提供::

    respond(router, text, *, session_id, request_id, attachments,
            mail_draft, ui_context, debug_trace) -> dict | None
    reset(session_id) -> None            # 可选

返回 dict 时接管本轮自然语言对话（如本机常驻 SDK 的原生工具循环）；
返回 None、导入失败或抛异常时自动回退到内置的 JSON 协议 AgentEngine——
``llm_mode=api`` 与手动 fallback 通道因此不受影响。
"""
from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
from typing import Any

AGENT_HOOK_ENV = "STUDY_WORKBENCH_AGENT_HOOK"


def _hook_spec(root: str | Path) -> str:
    spec = str(os.environ.get(AGENT_HOOK_ENV) or "").strip()
    if spec:
        return spec
    try:
        payload = json.loads((Path(root) / "workspace.json").read_text(
            encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return ""
    assistant = payload.get("assistant") if isinstance(payload, dict) else None
    if not isinstance(assistant, dict):
        return ""
    return str(assistant.get("agent_hook") or "").strip()


def resolve_agent_hook(root: str | Path) -> Any:
    """返回提供 respond() 的钩子模块；未配置/不可用时返回 None。"""
    spec = _hook_spec(root)
    if not spec:
        return None
    try:
        module = importlib.import_module(spec)
    except Exception:  # noqa: BLE001 - 钩子导入失败按未启用处理（回退旧引擎）
        return None
    if not callable(getattr(module, "respond", None)):
        return None
    return module
