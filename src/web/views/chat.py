# -*- coding: utf-8 -*-
"""AI 助手工具目录、本地会话历史裁剪、Gateway 转发与 HTTP 提交辅助。"""
from __future__ import annotations

import json
from datetime import datetime
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ...common.atomic import atomic_write_json
from ...common.locking import FileLock
from ...common.net import is_local_host
from ...common.workspace import Workspace
from .common import WebError, _read_json, resolve_facade_attr, resolve_stamp


def assistant_tools(workspace: Workspace, registry=None) -> list[dict[str, Any]]:
    """AI 助手抽屉展示的本地工具能力目录（宿主 + 已启用插件）。"""
    tools: list[dict[str, Any]] = [
        {"id": "status", "label": "工作区总览", "usage": "/status",
         "summary": "当前学期、空间与待办统计", "kind": "read",
         "plugin_id": ""},
        {"id": "today", "label": "今日待办", "usage": "/today",
         "summary": "今日待办与 24 小时内到期 DDL", "kind": "read",
         "plugin_id": ""},
        {"id": "ddl", "label": "待办清单", "usage": "/ddl [list] [bucket]",
         "summary": "查看 / 新增 / 更新 / 完成待办", "kind": "read",
         "plugin_id": ""},
        {"id": "exam_list", "label": "考试清单", "usage": "助手只读工具",
         "summary": "合并课程元数据、冲刺摘要与 DDL 考试事件，标出是否已在待办",
         "kind": "read", "plugin_id": ""},
        {"id": "ddl_get", "label": "按 #id 精确直查",
         "usage": "助手只读工具 ddl_get(id)",
         "summary": "按 #id 精确查询单条 DDL（绕过 kind/status/分页过滤，返回 location/time_precision/正文摘要）",
         "kind": "read", "plugin_id": ""},
        {"id": "resolve_exam_room", "label": "按学号解析考场",
         "usage": "助手只读工具 resolve_exam_room(ddl_id)",
         "summary": "读取本地私有学号与公告正文，按阈值/区间/其余规则确定性解析考场（不猜、不回显学号）",
         "kind": "read", "plugin_id": ""},
    ]
    enabled: set[str] = set()
    if registry is not None:
        try:
            enabled = {manifest.plugin_id
                       for manifest in registry.enabled_manifests()}
        except Exception:  # noqa: BLE001 - 插件状态不可读时仅展示宿主工具
            enabled = set()
    if registry is None or "study_pack" in enabled:
        tools.extend([
            {"id": "brick", "label": "知识砖检索与评级",
             "usage": "/brick <关键词或 brick_id>",
             "summary": "检索知识砖并按红 / 黄 / 绿标记掌握度",
             "kind": "read", "plugin_id": "study_pack"},
            {"id": "mock", "label": "模拟组卷",
             "usage": "/mock <课程> [题量]",
             "summary": "按题库生成笔试 / OJ 限时练习卷",
             "kind": "read", "plugin_id": "study_pack"},
        ])
    if registry is not None:
        try:
            for entry in registry.gateway_commands():
                name = str(entry.get("name") or "").strip()
                if not name:
                    continue
                usage = str(entry.get("usage") or ("/" + name))
                tools.append({
                    "id": "plugin:" + name,
                    "label": usage,
                    "usage": usage,
                    "summary": str(entry.get("summary") or ""),
                    "kind": "read" if entry.get("write") is False
                    else "write",
                    "plugin_id": str(entry.get("plugin_id") or ""),
                })
        except Exception:  # noqa: BLE001 - 单个插件指令异常不影响目录
            pass
    return tools


# -------------------------------------------------------------- 聊天隔离 ----
def chat_path(root: Path) -> Path:
    return root / "state" / "web_chat_history.json"


def load_chat(root: Path, session: str | None = None) -> list[dict[str, Any]]:
    payload = _read_json(chat_path(root), {})
    messages = payload.get("messages") if isinstance(payload, dict) else []
    rows = [dict(item) for item in messages or []
            if isinstance(item, dict) and item.get("content")]
    if session is not None:
        rows = [item for item in rows
                if str(item.get("session") or "web") == session]
    return rows


def append_chat(root: Path, user: str, assistant: str,
                *, now: datetime | None = None,
                session: str = "web",
                assistant_meta: dict[str, Any] | None = None) -> None:
    stamp = resolve_stamp(now)
    with FileLock(str(root / "state" / ".web.lock"), tag="web-chat",
                  timeout=10.0):
        payload = _read_json(chat_path(root), {})
        messages = payload.get("messages") if isinstance(payload, dict) else []
        messages = [dict(item) for item in messages or []
                    if isinstance(item, dict)]
        messages.append({"role": "user", "content": user, "at": stamp,
                         "session": session})
        assistant_row: dict[str, Any] = {
            "role": "assistant", "content": assistant,
            "at": stamp, "session": session,
        }
        if isinstance(assistant_meta, dict):
            from ...gateway import tool_trace as _tool_trace
            for key in ("traces", "index_map", "list_message_id",
                        "index_expires_at", "items_preview"):
                val = assistant_meta.get(key)
                if val in (None, [], {}):
                    continue
                if key == "traces":
                    compact = _tool_trace.compact_traces_for_history(val)
                    if compact:
                        assistant_row[key] = compact
                else:
                    assistant_row[key] = val
        messages.append(assistant_row)
        atomic_write_json(chat_path(root), {
            "schema_version": "1.0",
            "updated_at": stamp,
            "messages": messages[-200:],
        })


def _workspace_gateway_config(root: Path) -> dict[str, Any]:
    try:
        payload = json.loads((root / "workspace.json").read_text(
            encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    gateway = payload.get("gateway") if isinstance(payload, dict) else None
    return gateway if isinstance(gateway, dict) else {}


def _gateway_base(root: Path | None = None) -> str:
    """显式配置的网关地址：环境变量优先，其次当前工作区 workspace.json.gateway.*。

    不再默认回退到 localhost:8766：否则自定义 --data-dir 的独立实例会串读
    同机其他工作区的网关会话。未显式配置时 chat() 始终走本地路由。
    """
    env = str(os.environ.get("STUDY_GATEWAY_URL") or "").strip()
    if env:
        return env.rstrip("/")
    if root is None:
        return ""
    config = _workspace_gateway_config(Path(root))
    for key in ("base_url", "url", "gateway_url", "endpoint", "command_url"):
        value = str(config.get(key) or "").strip()
        if value:
            return value.rstrip("/")
    return ""


def _gateway_token(root: Path) -> str:
    path = root / "state" / "gateway_token.txt"
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        token = ""
    if token:
        return token
    try:
        payload = json.loads((root / "workspace.json").read_text(
            encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return ""
    gateway = payload.get("gateway") if isinstance(payload, dict) else None
    return str((gateway or {}).get("token") or "").strip() \
        if isinstance(gateway, dict) else ""


def _post_json(url: str, payload: dict[str, Any], *, token: str = "",
               timeout: float = 75.0) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
        headers["X-Gateway-Token"] = token
    request = urllib.request.Request(url, data=body, headers=headers,
                                     method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        raw = resp.read()
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise WebError("远端接口返回格式异常。")
    return data


def chat(workspace: Workspace, message: str,
         session: str = "web",
         attachment_ids: list[Any] | None = None,
         mail_hook: Any = None,
         ui_context: dict[str, Any] | None = None,
         debug_trace: bool = False,
         request_id: str = "") -> dict[str, Any]:
    """网页助手：仅显式配置网关地址时转发，其余始终使用本工作区本地路由。"""
    from ...gateway import tool_trace

    text = str(message or "").strip()
    if not text:
        raise WebError("消息不能为空。")
    session = session or "web"
    ids = ([str(item).strip() for item in attachment_ids if str(item).strip()]
           if isinstance(attachment_ids, (list, tuple)) else [])
    ui_context = ui_context if isinstance(ui_context, dict) else None
    req_id = str(request_id or "").strip()
    response: dict[str, Any] | None = None
    gateway_base = resolve_facade_attr("_gateway_base", _gateway_base)(workspace.root)
    if gateway_base:
        try:
            remote_payload: dict[str, Any] = {"text": text, "session": session}
            if req_id:
                remote_payload["request_id"] = req_id
            if ids:
                remote_payload["attachment_ids"] = ids
            if ui_context:
                remote_payload["ui_context"] = ui_context
            if debug_trace:
                remote_payload["debug_trace"] = True
            token_fn = resolve_facade_attr("_gateway_token", _gateway_token)
            post_fn = resolve_facade_attr("_post_json", _post_json)
            remote = post_fn(
                gateway_base + "/api/bot/command",
                remote_payload,
                token=token_fn(workspace.root))
            if isinstance(remote, dict):
                response = remote
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
                OSError, json.JSONDecodeError, WebError):
            response = None
    if response is None:
        from ...gateway.router import CommandRouter
        local_payload: dict[str, Any] = {"text": text, "session": session}
        if req_id:
            local_payload["request_id"] = req_id
        if ids:
            local_payload["attachment_ids"] = ids
        if ui_context:
            local_payload["ui_context"] = ui_context
        if debug_trace:
            local_payload["debug_trace"] = True
        response = CommandRouter(workspace, mail_hook=mail_hook).handle(
            local_payload)
    reply = str(response.get("message") or "（无回复）")
    raw_traces = response.get("traces")
    if raw_traces is None and response.get("trace") is not None:
        raw_traces = response.get("trace")
    traces = tool_trace.sanitize_traces(raw_traces)
    assistant_meta: dict[str, Any] = {}
    if traces:
        assistant_meta["traces"] = traces
    for key in ("index_map", "list_message_id", "index_expires_at",
                "items_preview"):
        if response.get(key) not in (None, [], {}):
            assistant_meta[key] = response[key]
    append_chat(workspace.root, text, reply, session=session,
                assistant_meta=assistant_meta or None)
    result_payload = response.get("result")
    mail_draft = response.get("mail_draft")
    if mail_draft is None and isinstance(result_payload, dict):
        mail_draft = result_payload.get("mail_draft")
    return {"ok": True, "reply": reply, "response": response,
            "confirm": response.get("confirm"),
            "mail_draft": mail_draft,
            "attachment_ids": ids,
            "session": response.get("session") or session,
            "trace": response.get("trace"),
            "traces": traces,
            "index_map": response.get("index_map"),
            "list_message_id": response.get("list_message_id"),
            "index_expires_at": response.get("index_expires_at"),
            "items_preview": response.get("items_preview"),
            "history": load_chat(workspace.root, session)[-20:]}
