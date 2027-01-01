# -*- coding: utf-8 -*-
"""双层指令路由：确定性斜杠命令 + 可选自然语言确认状态机（按域拆分门面）。"""
from __future__ import annotations

import hashlib
import re
import threading
import time
from datetime import datetime
from typing import Any, Callable

from ..bricks import resolve_llm  # noqa: F401
from ..common.llm import load_llm_config
from ..common.workspace import Workspace
from ..plugins import PluginRegistry
from . import assistant as assistant_ops
from . import assistant_state
from . import tool_trace
from .agent import AgentEngine, sanitize_session_id
from .agent_hook import resolve_agent_hook
from .router_parts.constants import (  # noqa: F401
    ALL_ACTIONS,
    BASE_HELP_TEXT,
    CANCEL_WORDS,
    CONFIRM_WORDS,
    DDL_HIDDEN_BY_DEFAULT,
    HELP_TEXT,
    INFLIGHT_MAX_AGE_SEC,
    LIGHT_WRITE_FIELDS,
    MAIL_CONFIRM_WORDS,
    NL_SYSTEM,
    PLUGIN_DISABLED_MESSAGE,
    READ_ACTIONS,
    STRICT_CANCEL_WORDS,
    STRICT_CONFIRM_WORDS,
    STUDY_ACTIONS,
    TIMETABLE_ACTIONS,
    UNDO_WORDS,
    WRITE_ACTIONS,
    GatewayError,
    _EXACT_ID_QUERY_RE,
    _INFLIGHT_LOCK,
    _INFLIGHT_NATURAL,
    _INDEX_CMD_RE,
    _MULTI_INDEX_AMBIGUOUS_RE,
    _STUDENT_ROOM_FAST_RE,
    _help_text,
    _norm_word,
    _now_default,
    _read_json,
    _split_args,
)
from .router_parts.ddl_actions import DdlActionsMixin
from .router_parts.slash_nl import SlashNlMixin
from .router_parts.status_study import StatusStudyMixin
from .router_parts.timetable_memory import TimetableMemoryMixin
from .router_parts.write_gate import WriteGateMixin


class CommandRouter(
    SlashNlMixin,
    StatusStudyMixin,
    DdlActionsMixin,
    TimetableMemoryMixin,
    WriteGateMixin,
):
    def __init__(self, workspace: Workspace, *, llm=None,
                 now_provider: Callable[[], datetime] | None = None,
                 confirmation_ttl_sec: int = 60,
                 registry: PluginRegistry | None = None,
                 mail_hook=None) -> None:
        self.workspace = workspace
        self.registry = registry or PluginRegistry(workspace.root)
        self.study_enabled = self.registry.enabled("study_pack")
        self.llm_config = load_llm_config(workspace)
        self.llm = resolve_llm(workspace) if llm is None else llm
        self.now_provider = now_provider or _now_default
        self.confirmation_ttl_sec = max(1, int(confirmation_ttl_sec))
        self.mail_hook = (mail_hook if mail_hook is not None
                          else assistant_ops.resolve_mail_hook(workspace.root))
        # 可选的原生工具循环钩子（私有桥接层注入）；未配置/不可用时为 None，
        # 自然语言对话回退到内置 JSON 协议 AgentEngine。
        self.agent_hook = resolve_agent_hook(workspace.root)
        self.agent = AgentEngine(self, self.llm_config) if self.llm else None

    def help_text(self) -> str:
        text = _help_text(self.study_enabled)
        lines = []
        for entry in self.registry.gateway_commands():
            usage = str(entry.get("usage") or ("/" + entry["name"]))
            summary = str(entry.get("summary") or "")
            lines.append("%-32s%s" % (usage, summary))
        if lines:
            text += "\n插件指令：\n" + "\n".join(lines)
        if self.llm is None:
            text += ("\n自然语言助手：未启用（可在 Web「设置」或初始化向导中接入 "
                     "HTTP API / 本机 CLI）。")
        return text

    # ------------------------------------------------------------------ 入口 ----
    def handle(self, payload: dict[str, Any] | None) -> dict[str, Any]:
        payload = payload if isinstance(payload, dict) else {}
        request_id = str(payload.get("request_id") or "")
        session_id = sanitize_session_id(
            payload.get("session") or payload.get("session_id")
            or payload.get("conversation_id") or "default")
        text = str(payload.get("text") or "").strip()
        command = str(payload.get("command") or "").strip()
        args = payload.get("args") if isinstance(payload.get("args"), dict) else {}

        if not text and command and not command.startswith("/"):
            return self._legacy(command, args, request_id)
        raw = text or (command + (" " + str(args.get("text") or "")
                                  if args.get("text") else ""))
        raw = re.sub(r"\s+", " ", raw).strip()
        if not raw:
            return self._error("empty_request", "请输入指令，例如 /help", request_id)

        word = _norm_word(raw)
        attachment_ids = payload.get("attachment_ids")
        if not isinstance(attachment_ids, list):
            attachment_ids = []
        attachments = assistant_ops.resolve_attachment_ids(
            self.workspace.root, attachment_ids)
        active_draft = assistant_ops.get_active_draft(
            self.workspace.root, self.mail_hook, session_id)
        mail_updated: dict[str, Any] | None = None
        if active_draft is not None and attachments:
            upd = assistant_ops.handle_mail_draft(
                self.workspace.root, self.mail_hook, "update",
                {"session": session_id,
                 "add_attachment_ids": [item["id"] for item in attachments]})
            if upd.get("ok") and upd.get("mail_draft"):
                active_draft = upd["mail_draft"]
                mail_updated = active_draft
        if active_draft is not None and (
                word in MAIL_CONFIRM_WORDS or word in CANCEL_WORDS):
            action = "confirm" if word in MAIL_CONFIRM_WORDS else "cancel"
            result = assistant_ops.handle_mail_draft(
                self.workspace.root, self.mail_hook, action,
                {"session": session_id})
            reply = str(result.get("message") or result.get("reason") or "")
            draft = result.get("mail_draft")
            response = self._response(
                True, raw, reply, {
                    "mode": "mail", "mail_action": action,
                    "sent": bool(result.get("sent")),
                    "blocked": bool(result.get("blocked")),
                    "code": str(result.get("code") or ""),
                    "mail_draft": draft,
                }, request_id=request_id)
            if isinstance(draft, dict):
                response["mail_draft"] = draft
            response["intent"] = "mail"
            return self._with_session(response, session_id)
        if word in CONFIRM_WORDS or word in CANCEL_WORDS:
            if self._load_pending(session_id) is not None:
                return self._with_session(
                    self._resolve_pending(word in CONFIRM_WORDS, request_id,
                                          raw, session_id),
                    session_id)
            if word in STRICT_CONFIRM_WORDS or word in STRICT_CANCEL_WORDS:
                return self._with_session(
                    self._response(True, raw,
                                   "当前没有待确认操作（可能已过期）。",
                                   {"pending": None}, request_id=request_id),
                    session_id)

        if raw.startswith("/"):
            return self._with_session(self._slash(raw, request_id, session_id),
                                      session_id)

        ui_context = payload.get("ui_context")
        if not isinstance(ui_context, dict):
            ui_context = {}
        debug_trace = bool(payload.get("debug_trace"))
        target_message_id = str(
            payload.get("target_message_id")
            or ui_context.get("target_message_id") or "").strip()

        inflight_key = self._begin_natural_inflight(session_id, raw,
                                                    attachment_ids)
        if inflight_key is None:
            return self._with_session(
                self._duplicate_inflight_response(raw, request_id), session_id)
        try:
            index_handled = self._try_index_reference(
                raw, session_id=session_id, request_id=request_id,
                target_message_id=target_message_id)
            if index_handled is not None:
                return self._with_session(index_handled, session_id)

            # 课程归档/常青/撤销属于确定性高危语义：先于 LLM 与钩子解析，
            # 统一进入 60 秒确认，确认后落盘并登记可撤销快照。
            if self._is_undo_request(raw) and self._load_pending(session_id) is None:
                return self._with_session(
                    self._undo_light_or_last(request_id, raw),
                    session_id)
            archive_nl = self._archive_nl_intent(raw)
            if archive_nl is not None and self._load_pending(session_id) is None:
                return self._with_session(
                    self._propose_archive_nl(archive_nl, request_id, raw,
                                             session_id),
                    session_id)

            # 原生工具循环钩子（私有 SDK 运行时）：在确定性快路径之前接管自然语言，
            # 不再让旧正则快路径拦截主流程；返回 None/异常时回退旧引擎。
            if self.agent_hook is not None:
                hooked = self._call_agent_hook(
                    raw, session_id=session_id, request_id=request_id,
                    attachments=attachments, mail_draft=active_draft,
                    ui_context=ui_context, debug_trace=debug_trace)
                if hooked is not None:
                    if mail_updated is not None and not hooked.get("mail_draft"):
                        hooked["mail_draft"] = mail_updated
                    return self._with_session(hooked, session_id)

            # 确定性快路径（旧引擎）：裸撤回 / 纯 #id 查询不经过模型。
            if self._is_undo_request(raw) and self._load_pending(session_id) is None:
                return self._with_session(
                    self._undo_light_or_last(request_id, raw),
                    session_id)
            exact = _EXACT_ID_QUERY_RE.match(raw)
            if exact:
                return self._with_session(
                    self._exact_id_query(int(exact.group(1)), request_id, raw),
                    session_id)
            room_fast = _STUDENT_ROOM_FAST_RE.match(raw)
            if room_fast:
                room_id = int(room_fast.group(1) or room_fast.group(2))
                return self._with_session(
                    self._student_room_fast_path(room_id, request_id, raw,
                                                 session_id),
                    session_id)

            if self.llm is None or self.agent is None:
                guidance_traces = self._record_router_trace(
                    raw=raw, route="guidance", tool="chat_guidance",
                    args={}, ok=True, result_count=0,
                    write_tier="read_only")
                return self._with_session(self._response(
                    True, raw,
                    "当前是零依赖纯指令模式（workspace.json 的 llm.enabled=false）。"
                    "想直接聊天的话，到 Web 右上角「设置 → AI 助手」启用，"
                    "或在上次初始化向导里接入 HTTP API / 本机 CLI。\n"
                    "先可以直接用这些斜杠指令：\n" + self.help_text(),
                    {"handled": False, "guidance": True}, request_id=request_id,
                    traces=guidance_traces),
                    session_id)

            response = self.agent.respond(
                raw, session_id=session_id, request_id=request_id,
                attachments=attachments, mail_draft=active_draft,
                ui_context=ui_context, debug_trace=debug_trace)
            if mail_updated is not None and not response.get("mail_draft"):
                response["mail_draft"] = mail_updated
                result = response.get("result")
                if isinstance(result, dict):
                    result["mail_draft"] = mail_updated
            return self._with_session(response, session_id)
        finally:
            self._end_natural_inflight(inflight_key)

    def _natural_inflight_key(self, session_id: str, text: str,
                              attachment_ids: list[Any]) -> tuple:
        digest = hashlib.sha1(
            (str(text) + "\x00" + ",".join(sorted(str(x) for x in attachment_ids)))
            .encode("utf-8", "replace")).hexdigest()
        return (str(self.workspace.root), str(session_id), digest)

    def _begin_natural_inflight(self, session_id: str, text: str,
                                attachment_ids: list[Any]
                                ) -> tuple | None:
        """登记同会话 in-flight 消息；已有完全相同的在途请求时返回 None。"""
        key = self._natural_inflight_key(session_id, text, attachment_ids)
        now = time.monotonic()
        with _INFLIGHT_LOCK:
            for stale in [k for k, started in _INFLIGHT_NATURAL.items()
                          if now - started > INFLIGHT_MAX_AGE_SEC]:
                _INFLIGHT_NATURAL.pop(stale, None)
            if key in _INFLIGHT_NATURAL:
                return None
            _INFLIGHT_NATURAL[key] = now
        return key

    @staticmethod
    def _end_natural_inflight(key: tuple | None) -> None:
        if key is None:
            return
        with _INFLIGHT_LOCK:
            _INFLIGHT_NATURAL.pop(key, None)

    def _duplicate_inflight_response(self, raw: str,
                                     request_id: str) -> dict[str, Any]:
        message = "同一条消息正在处理中，已忽略重复提交；请稍候查看结果。"
        response = self._response(True, raw, message, {
            "handled": True, "duplicate_inflight": True,
            "mode": "dedupe"}, request_id=request_id)
        response["intent"] = "duplicate_inflight"
        tool_trace.append_trace(self.workspace.root, {
            "entry": "web", "user_query_preview": raw, "route": "dedupe",
            "tool_name": "duplicate_inflight", "sanitized_args": {},
            "status": "skipped", "write_tier": "read_only",
            "raw_mode": "dedupe"})
        return response

    @staticmethod
    def _with_session(response: dict[str, Any], session_id: str
                      ) -> dict[str, Any]:
        response.setdefault("session", session_id)
        return response

    def _call_agent_hook(self, raw: str, *, session_id: str,
                         request_id: str,
                         attachments: list[dict[str, Any]],
                         mail_draft: dict[str, Any] | None,
                         ui_context: dict[str, Any],
                         debug_trace: bool) -> dict[str, Any] | None:
        """把本轮自然语言交给私有钩子（原生工具循环）；失败返回 None 回退旧引擎。"""
        try:
            response = self.agent_hook.respond(
                self, raw, session_id=session_id, request_id=request_id,
                attachments=attachments, mail_draft=mail_draft,
                ui_context=ui_context, debug_trace=debug_trace)
        except Exception:  # noqa: BLE001 - 钩子故障必须回退旧引擎，绝不拖垮对话
            return None
        if not isinstance(response, dict):
            return None
        response.setdefault("ok", True)
        response.setdefault("request_id", request_id)
        response.setdefault("command", raw)
        response.setdefault("message", "")
        response.setdefault("result", {})
        response.setdefault("error", None)
        response.setdefault("warnings", [])
        response.setdefault("confirm", None)
        response.setdefault("session", session_id)
        return response

    # ------------------------------------------------------------ 响应构造 ----
    def _record_router_trace(self, *, raw: str, route: str, tool: str,
                             args: dict[str, Any] | None = None,
                             ok: bool = True, result_count: int = 0,
                             matched_ids: list[int] | None = None,
                             status: str = "", error: str = "",
                             write_tier: str = "read_only",
                             undo_id: str = "",
                             diff_summary: Any = None,
                             latency_ms: int = 0
                             ) -> list[dict[str, Any]]:
        entry = tool_trace.append_trace(self.workspace.root, {
            "entry": "web",
            "user_query_preview": raw,
            "route": route,
            "model": "none",
            "latency_ms": int(latency_ms or 0),
            "tool_name": tool,
            "sanitized_args": args or {},
            "result_count": int(result_count or 0),
            "matched_ids": list(matched_ids or []),
            "status": status or ("ok" if ok else "error"),
            "error": error,
            "write_tier": write_tier,
            "undo_id": undo_id,
            "diff_summary": diff_summary,
        })
        return tool_trace.sanitize_traces([entry])

    def _response(self, ok: bool, command: str, message: str,
                  result: dict[str, Any] | None = None,
                  error: dict[str, str] | None = None,
                  warnings: list[str] | None = None,
                  confirm: dict[str, Any] | None = None,
                  request_id: str = "",
                  traces: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        payload = {
            "ok": bool(ok),
            "request_id": request_id,
            "command": command,
            "message": message,
            "result": result or {},
            "error": error,
            "warnings": warnings or [],
            "confirm": confirm,
        }
        if traces is not None:
            payload["traces"] = tool_trace.sanitize_traces(traces)
        return payload

    def _error(self, code: str, message: str,
               request_id: str = "") -> dict[str, Any]:
        return self._response(False, "", message,
                              {"code": code, "message": message},
                              error={"code": code, "message": message},
                              request_id=request_id)
