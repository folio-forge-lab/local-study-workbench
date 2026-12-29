# -*- coding: utf-8 -*-
"""双层指令路由：确定性斜杠命令 + 可选自然语言确认状态机。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shlex
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from ..bricks import (
    daily_sprint,
    find_brick,
    mastery_stats,
    resolve_llm,
    schedule_review,
    search_bricks,
)
from ..bricks.library import BricksError
from ..bricks.mastery import normalize_rating
from ..common import semesters as semester_registry
from ..common import exams as exam_catalog
from ..common import timetable as timetable_mod
from ..common.atomic import atomic_write_json
from ..common.llm import load_llm_config
from ..common.locking import FileLock
from ..common.workspace import Workspace, WorkspaceError, write_sessions_index
from ..contracts.models import (
    ContractError,
    load_watch_events,
)
from ..exam import ExamError, create_paper, reveal_hint
from ..notifier.queue import NotifierError
from ..notifier.queue import enqueue as enqueue_notification
from ..notifier.queue import load_queue, normalize_priority
from ..planner import (
    PlannerError,
    add_ddl,
    bucketize,
    complete_ddl,
    delete_ddl,
    list_ddls,
    update_ddl,
)
from ..plugins import PluginRegistry
from ..plugins.health import collect_health
from . import assistant as assistant_ops
from . import assistant_state
from . import exam_room
from . import tool_trace
from .agent import AgentEngine, sanitize_session_id
from .agent_hook import resolve_agent_hook

CONFIRM_WORDS = {"确认", "确定", "confirm", "yes", "y", "是", "好", "ok",
                 "发吧", "发", "行", "可以", "执行"}
MAIL_CONFIRM_WORDS = CONFIRM_WORDS | {"发送"}
STRICT_CONFIRM_WORDS = {"确认", "确定", "confirm"}
CANCEL_WORDS = {"取消", "放弃", "cancel", "no", "n", "不", "算了", "不用了"}
STRICT_CANCEL_WORDS = {"取消", "放弃", "cancel"}
UNDO_WORDS = {"撤回", "undone", "undo", "撤销", "回滚"}
WRITE_ACTIONS = {"ddl_add", "ddl_update", "ddl_complete", "ddl_delete",
                 "brick_mark", "queue_notify", "plugin_command",
                 "timetable_add", "timetable_update", "timetable_delete",
                 "course_archive", "course_restore", "memory_add",
                 "memory_delete", "memory_note_add", "undo_last"}
LIGHT_WRITE_FIELDS = {"title", "location", "note", "notes"}
DDL_HIDDEN_BY_DEFAULT = {"dropped", "cancelled", "archived", "deleted"}
# 同会话 in-flight 去重：重复到达的完全相同自然语言消息直接返回提示，
# 避免原请求仍在处理时排队再执行多遍（HTTP 重试 / 连点 / 多端重复提交）。
_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT_NATURAL: dict[tuple, float] = {}
INFLIGHT_MAX_AGE_SEC = 180.0
_EXACT_ID_QUERY_RE = re.compile(
    r"^\s*(?:查(?:一下|看|询)?|看(?:一下|看)?|查看|查询)?\s*[#＃]\s*(\d+)\s*"
    r"(?:这条|那条|的详情|详情)?\s*$")
_STUDENT_ROOM_FAST_RE = re.compile(
    r"^\s*(?:请)?按学号\s*(?:填写|填|查询|查|核对|解析|更新|改)(?:一下)?\s*"
    r"(?:[#＃]\s*(\d+)\s*(?:这?条|那?条)?\s*(?:的)?\s*(?:考场|地点)"
    r"|(?:考场|地点)\s*[#＃]\s*(\d+))\s*[。.!！?？]?\s*$")
_MULTI_INDEX_AMBIGUOUS_RE = re.compile(
    r"(?:^|\s)(?:第?\s*\d{1,2}\s*(?:和|与|、|,|，)\s*第?\s*\d{1,2}\s*(?:条|个|项)?"
    r"|前[两二三四五1-9][条个项]|这[两三几][条个项]).*(?:完成|删除|删掉|删|推迟|延后|延期|改到)"
)
_INDEX_CMD_RE = re.compile(
    r"^\s*(?:把|将)?\s*(?:第\s*)?(\d{1,2})\s*(?:条|个|项|号)?\s*"
    r"(完成|标记完成|已交|做完|done|删掉|删除|移除|del|delete|"
    r"转通知|转为通知|设为通知|改成通知|"
    r"(?:\+|推迟|延后|延期|改到|改为).+?)\s*[。.!！]?\s*$", re.I
)
TIMETABLE_ACTIONS = {"timetable_add", "timetable_update", "timetable_delete"}
READ_ACTIONS = {"status", "today", "timetable", "brick_search",
                "brick_detail", "ddl_list", "ddl_get", "exam_list",
                "resolve_exam_room", "memory_list",
                "mock_paper", "mock_hint", "help"}
ALL_ACTIONS = WRITE_ACTIONS | READ_ACTIONS
STUDY_ACTIONS = {"brick_search", "brick_detail", "brick_mark",
                 "mock_paper", "mock_hint"}

BASE_HELP_TEXT = """FolioForge 指令帮助
/status                         工作区总览
/today                          今日待办 + 24h 内 DDL
/ddl [list] [pending|overdue|24h|7d|all]  DDL 列表
/ddl add <空间> <截止> <标题…>    新增 DDL
/ddl update <id> 字段=值 …        更新 DDL
/ddl done <id>                   标记完成
/ddl delete <id>                 删除 DDL
/reset                          清空当前会话的多轮对话上下文
/help                           显示本帮助"""

HELP_TEXT = """FolioForge 指令帮助
/status                         工作区总览
/today                          今日冲刺拆包 + 24h DDL
/brick <关键词或 brick_id>       检索砖块
/brick <brick_id> red|yellow|green  标记掌握度
/brick mark <课程> <brick_id> <评级>  显式标记
/mock <课程> [题量]              生成笔试练习卷
/mock oj <课程> [题量]           生成 OJ 限时练习卷
/mock hint <课程> <题目ID> [1-3] 展开渐进提示
/ddl [list] [pending|overdue|24h|7d|all]  DDL 列表
/ddl add <课程> <截止> <标题…>    新增 DDL
/ddl update <id> 字段=值 …        更新 DDL
/ddl done <id>                   标记完成
/ddl delete <id>                 删除 DDL
/reset                          清空当前会话的多轮对话上下文
/help                           显示本帮助"""

PLUGIN_DISABLED_MESSAGE = (
    "学习插件（Study Pack）未启用：请在 Web 右上角「插件中心」启用后重试。")


def _help_text(study_enabled: bool) -> str:
    return HELP_TEXT if study_enabled else BASE_HELP_TEXT

NL_SYSTEM = (
    "你是 FolioForge 本地复习工作台的指令解析器。只输出 JSON："
    "{\"action\":\"...\",\"args\":{...},\"reply\":\"一句话确认\"}。"
    "可用 action：status, today, brick_search, brick_detail, brick_mark, "
    "ddl_list, ddl_add, ddl_update, ddl_complete, ddl_delete, mock_paper, "
    "mock_hint, queue_notify, help, none。"
    "写入类动作必须给出完整 args；不确定时 action=none。不要输出其他文字。")


class GatewayError(RuntimeError):
    pass


def _now_default() -> datetime:
    return datetime.now()


def _norm_word(text: str) -> str:
    return re.sub(r"[\s。！!，,.]", "", str(text or "")).casefold()


def _split_args(text: str) -> list[str]:
    try:
        return shlex.split(text, posix=True)
    except ValueError:
        return text.split()


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


class CommandRouter:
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
            if word in UNDO_WORDS and self._load_pending(session_id) is None:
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

    # ------------------------------------------------------------ 斜杠命令 ----
    def _slash(self, text: str, request_id: str,
               session_id: str = "default") -> dict[str, Any]:
        parts = _split_args(text)
        name = parts[0][1:].lower() if parts else ""
        rest = parts[1:]
        try:
            if name in ("reset", "clear-context", "context-reset"):
                cleared = self.agent.store.reset(session_id) if self.agent else 0
                assistant_state.clear_list_index_map(
                    self.workspace.root, session_id, now=self.now_provider())
                if self.agent_hook is not None:
                    reset_fn = getattr(self.agent_hook, "reset", None)
                    if callable(reset_fn):
                        try:
                            reset_fn(session_id)
                        except Exception:  # noqa: BLE001 - 钩子清理失败不影响回执
                            pass
                traces = self._record_router_trace(
                    raw=text, route="slash", tool="session_reset",
                    args={}, ok=True, result_count=cleared)
                return self._response(
                    True, text,
                    "已清空当前会话的多轮上下文（%d 条历史）。" % cleared
                    if cleared else "当前会话没有需要清空的上下文。",
                    {"reset": True, "cleared": cleared},
                    request_id=request_id, traces=traces)
            if name in ("help", "h", "?"):
                traces = self._record_router_trace(
                    raw=text, route="slash", tool="help", args={}, ok=True)
                return self._response(True, text, self.help_text(),
                                      {"help": True},
                                      request_id=request_id, traces=traces)
            if name in ("undo", "撤回", "撤销"):
                return self._undo_light_or_last(request_id, text)
            if name == "status":
                return self._pack("status", self._execute("status", {}),
                                  text, request_id, session_id=session_id)
            if name == "today":
                return self._pack("today", self._execute("today", {}),
                                  text, request_id, session_id=session_id)
            if name == "brick":
                if not self.study_enabled:
                    return self._plugin_disabled(text, request_id)
                return self._slash_brick(rest, text, request_id,
                                         session_id=session_id)
            if name == "mock":
                if not self.study_enabled:
                    return self._plugin_disabled(text, request_id)
                return self._slash_mock(rest, text, request_id,
                                        session_id=session_id)
            if name == "ddl":
                return self._slash_ddl(rest, text, request_id,
                                       session_id=session_id)
            plugin_command = self.registry.gateway_command(name)
            if plugin_command is not None:
                return self._run_plugin_command(plugin_command, rest, text,
                                                request_id, session_id)
            if self.registry.known_gateway_command(name):
                return self._plugin_disabled(text, request_id)
            traces = self._record_router_trace(
                raw=text, route="slash", tool="unknown_command",
                args={"command": name}, ok=False, error="unknown_command")
            return self._response(
                False, text, f"未知指令：/{name}\n" + self.help_text(),
                {"code": "unknown_command"},
                error={"code": "unknown_command", "message": name},
                request_id=request_id, traces=traces)
        except (WorkspaceError, BricksError, PlannerError, ContractError,
                ExamError, NotifierError, ValueError, OSError) as exc:
            return self._response(
                False, text, f"指令失败：{exc}", {"code": "command_failed"},
                error={"code": "command_failed", "message": str(exc)},
                request_id=request_id)

    def _run_plugin_command(self, entry: dict[str, Any], argv: list[str],
                            text: str, request_id: str,
                            session_id: str = "default") -> dict[str, Any]:
        handler = entry.get("handler")
        try:
            outcome = handler(self.workspace, list(argv))
        except Exception as exc:  # noqa: BLE001 - 第三方插件异常不得拖垮网关
            return self._response(
                False, text, f"插件指令执行失败：{exc}",
                {"code": "plugin_command_failed"},
                error={"code": "plugin_command_failed",
                       "message": f"{type(exc).__name__}: {exc}"},
                request_id=request_id)
        if not isinstance(outcome, dict):
            return self._response(
                False, text, "插件指令没有返回结果",
                {"code": "plugin_bad_response"},
                error={"code": "plugin_bad_response",
                       "message": "handler 必须返回 dict"},
                request_id=request_id)
        ok = bool(outcome.get("ok", True))
        message = str(outcome.get("message") or "")
        result = outcome.get("result")
        result = result if isinstance(result, dict) else {}
        error = outcome.get("error")
        if not isinstance(error, dict):
            error = None if ok else {"code": "command_failed",
                                     "message": message}
        confirm_spec = outcome.get("confirm")
        if ok and isinstance(confirm_spec, dict):
            summary = str(confirm_spec.get("summary") or message)[:160]
            pending = self._create_pending(
                "plugin_command",
                {"name": entry["name"],
                 "argv": [str(item) for item in confirm_spec.get("argv") or []
                          if str(item).strip()][:20],
                 "token": str(confirm_spec.get("token") or "")},
                summary, session_id)
            prompt = message or ""
            if "回复「确认" not in prompt:
                prompt = (prompt + "\n\n" if prompt else "") + (
                    "回复「确认 / 发吧 / 行」在 %d 秒内执行，回复「取消」放弃。"
                    % self.confirmation_ttl_sec)
            return self._response(
                True, text, prompt,
                {**result, "pending": pending.get("id"),
                 "preview": True},
                confirm={"id": pending.get("id"), "summary": summary,
                         "expires_at": pending.get("expires_at")},
                request_id=request_id)
        return self._response(ok, text, message, result, error,
                              request_id=request_id)

    def _plugin_disabled(self, text: str,
                         request_id: str = "") -> dict[str, Any]:
        return self._response(
            False, text, PLUGIN_DISABLED_MESSAGE,
            {"code": "plugin_disabled"},
            error={"code": "plugin_disabled",
                   "message": PLUGIN_DISABLED_MESSAGE},
            request_id=request_id)

    def _pack(self, action: str, outcome: tuple, command: str,
              request_id: str, *, session_id: str = "default",
              args: dict[str, Any] | None = None) -> dict[str, Any]:
        ok, message, result, error = outcome
        res_dict = result if isinstance(result, dict) else {}
        matched_ids = [int(x) for x in (res_dict.get("matched_ids") or [])
                       if str(x).lstrip("#＃").isdigit()]
        if not matched_ids and isinstance(res_dict.get("item"), dict) \
                and str(res_dict["item"].get("id") or "").isdigit():
            matched_ids = [int(res_dict["item"]["id"])]
        items = res_dict.get("items") if isinstance(res_dict.get("items"), list) else None
        result_count = int(res_dict.get("returned") or res_dict.get("total")
                           or (len(items) if items is not None else (1 if ok else 0)))
        tier = "L2_confirm" if action in WRITE_ACTIONS else "read_only"
        diff_summary = res_dict.get("diff_summary")
        if diff_summary is None and res_dict.get("diff"):
            diff_summary = {"diff": res_dict.get("diff")}
        traces = self._record_router_trace(
            raw=command, route="slash", tool=action, args=args or {},
            ok=ok, result_count=result_count, matched_ids=matched_ids,
            error="" if ok else message, write_tier=tier,
            diff_summary=diff_summary)
        response = self._response(ok, command, message, result, error,
                                  request_id=request_id, traces=traces)
        if action == "ddl_list" and ok and items:
            list_msg_id = (str(request_id or "").strip()
                           or ("msg-" + secrets.token_hex(6)))
            bound = assistant_state.save_list_index_map(
                self.workspace.root, session_id, message_id=list_msg_id,
                items=items, now=self.now_provider())
            response["index_map"] = bound["index_map"]
            response["list_message_id"] = bound["message_id"]
            response["index_expires_at"] = bound["expires_at"]
            response["items_preview"] = bound["items_preview"]
        return response

    def _slash_brick(self, rest: list[str], text: str,
                     request_id: str, *, session_id: str = "default"
                     ) -> dict[str, Any]:
        if not rest:
            return self._response(True, text,
                                  "用法：/brick <关键词或 brick_id>，"
                                  "或 /brick <brick_id> red|yellow|green",
                                  {"usage": True}, request_id=request_id)
        if rest[0].lower() in ("mark", "set", "rate"):
            if len(rest) < 4:
                return self._error("bad_argv",
                                   "用法：/brick mark <课程> <brick_id> <评级>",
                                   request_id)
            args = {"course": rest[1], "brick_id": rest[2], "rating": rest[3]}
            outcome = self._execute("brick_mark", args)
            return self._pack("brick_mark", outcome, text, request_id,
                              session_id=session_id, args=args)
        target = rest[0]
        found = self._find_brick_anywhere(target)
        if found is not None and len(rest) >= 2 \
                and normalize_rating(rest[1]) is not None:
            args = {"course": found[0].course_slug, "brick_id": target,
                    "rating": rest[1]}
            outcome = self._execute("brick_mark", args)
            return self._pack("brick_mark", outcome, text, request_id,
                              session_id=session_id, args=args)
        if found is not None:
            args = {"brick_id": target}
            outcome = self._execute("brick_detail", args)
        else:
            args = {"query": " ".join(rest)}
            outcome = self._execute("brick_search", args)
        return self._pack("brick", outcome, text, request_id,
                          session_id=session_id, args=args)

    def _slash_mock(self, rest: list[str], text: str,
                    request_id: str, *, session_id: str = "default"
                    ) -> dict[str, Any]:
        tokens = list(rest)
        if tokens and tokens[0].lower() == "hint":
            if len(tokens) < 3:
                return self._error(
                    "bad_argv",
                    "用法：/mock hint <课程> <题目ID> [1-3]", request_id)
            level = int(tokens[3]) if len(tokens) > 3 else 1
            args = {"course": tokens[1], "question_id": tokens[2],
                    "level": level}
            outcome = self._execute("mock_hint", args)
            return self._pack("mock_hint", outcome, text, request_id,
                              session_id=session_id, args=args)
        mode = "written"
        if tokens and tokens[0].lower() == "oj":
            mode = "oj"
            tokens = tokens[1:]
        course = tokens[0] if tokens else ""
        count = None
        if len(tokens) > 1:
            try:
                count = int(tokens[1])
            except ValueError:
                return self._error("bad_argv", "题量必须是整数。", request_id)
        args = {"course": course, "count": count, "mode": mode}
        outcome = self._execute("mock_paper", args)
        return self._pack("mock_paper", outcome, text, request_id,
                          session_id=session_id, args=args)

    def _slash_ddl(self, rest: list[str], text: str,
                   request_id: str, *, session_id: str = "default"
                   ) -> dict[str, Any]:
        if not rest or rest[0].lower() == "list":
            bucket = rest[1].lower() if len(rest) > 1 else "pending"
            args = {"bucket": bucket}
            return self._pack("ddl_list", self._execute(
                "ddl_list", args), text, request_id,
                session_id=session_id, args=args)
        sub = rest[0].lower()
        if sub == "add":
            if len(rest) < 4:
                return self._error(
                    "bad_argv",
                    "用法：/ddl add <课程> <截止时间> <标题…>", request_id)
            course, due = rest[1], rest[2]
            title = " ".join(rest[3:])
            args = {"course": course, "title": title, "due": due}
            return self._pack("ddl_add", self._execute("ddl_add", args), text,
                              request_id, session_id=session_id, args=args)
        if sub == "update":
            if len(rest) < 3:
                return self._error(
                    "bad_argv", "用法：/ddl update <id> 字段=值 …", request_id)
            fields: dict[str, Any] = {}
            for token in rest[2:]:
                if "=" not in token:
                    return self._error(
                        "bad_argv", f"字段写法应为 key=value：{token}",
                        request_id)
                key, value = token.split("=", 1)
                fields[key.strip()] = value.strip()
            args = {"id": rest[1], **fields}
            return self._pack("ddl_update", self._execute(
                "ddl_update", args), text, request_id,
                session_id=session_id, args=args)
        if sub in ("done", "complete", "finish"):
            if len(rest) < 2:
                return self._error("bad_argv", "用法：/ddl done <id>", request_id)
            args = {"id": rest[1]}
            return self._pack("ddl_complete", self._execute(
                "ddl_complete", args), text, request_id,
                session_id=session_id, args=args)
        if sub in ("delete", "del", "rm"):
            if len(rest) < 2:
                return self._error("bad_argv", "用法：/ddl delete <id>",
                                   request_id)
            args = {"id": rest[1]}
            return self._pack("ddl_delete", self._execute(
                "ddl_delete", args), text, request_id,
                session_id=session_id, args=args)
        return self._error("bad_argv", "用法：/ddl [list|add|update|done|delete]",
                           request_id)

    # ------------------------------------------------------------ 动作执行 ----
    def _execute(self, action: str, args: dict[str, Any]
                 ) -> tuple[bool, str, dict[str, Any], dict[str, str] | None]:
        try:
            if action == "status":
                return self._status()
            if action == "today":
                return self._today()
            if action == "timetable":
                return self._timetable(args)
            if action in STUDY_ACTIONS and not self.study_enabled:
                return False, PLUGIN_DISABLED_MESSAGE, {
                    "code": "plugin_disabled"}, {
                    "code": "plugin_disabled",
                    "message": PLUGIN_DISABLED_MESSAGE}
            if action == "brick_search":
                return self._brick_search(args)
            if action == "brick_detail":
                return self._brick_detail(args)
            if action == "ddl_get":
                return self._ddl_get(args)
            if action == "resolve_exam_room":
                return self._resolve_exam_room(args)
            if action == "memory_note_add":
                return self._memory_note_add(args)
            if action == "brick_mark":
                return self._brick_mark(args)
            if action == "mock_paper":
                return self._mock_paper(args)
            if action == "mock_hint":
                return self._mock_hint(args)
            if action == "ddl_list":
                return self._ddl_list(args)
            if action == "exam_list":
                return self._exam_list(args)
            if action == "ddl_add":
                return self._ddl_add(args)
            if action == "ddl_update":
                return self._ddl_update(args)
            if action == "ddl_complete":
                return self._ddl_complete(args)
            if action == "ddl_delete":
                return self._ddl_delete(args)
            if action == "queue_notify":
                return self._queue_notify(args)
            if action == "timetable_add":
                return self._timetable_add(args)
            if action == "timetable_update":
                return self._timetable_update(args)
            if action == "timetable_delete":
                return self._timetable_delete(args)
            if action == "course_archive":
                return self._course_set_archived(args, True)
            if action == "course_restore":
                return self._course_set_archived(args, False)
            if action == "memory_list":
                return self._memory_list()
            if action == "memory_add":
                return self._memory_add(args)
            if action == "memory_delete":
                return self._memory_delete(args)
            if action == "undo_last":
                return self._undo_last()
            if action == "plugin_command":
                return self._plugin_command_action(args)
            if action == "help":
                return True, self.help_text(), {"help": True}, None
        except (WorkspaceError, BricksError, PlannerError, ContractError,
                ExamError, NotifierError, ValueError, OSError) as exc:
            return False, f"操作失败：{exc}", {"code": "action_failed"}, {
                "code": "action_failed", "message": str(exc)}
        return False, f"不支持的动作：{action}", {"code": "unsupported_action"}, {
            "code": "unsupported_action", "message": action}

    def _status(self) -> tuple[bool, str, dict[str, Any], None]:
        if not self.study_enabled:
            return self._status_base()
        return self._status_study()

    def _semester_status(self) -> tuple[str, dict[str, Any]]:
        """活跃学期与教学周：返回 (消息行, 结构化字段)。"""
        active = (self.workspace.active_semester
                  or self.workspace.semester_id or "").strip()
        week = None
        if active:
            try:
                week = semester_registry.teaching_week(
                    self.workspace.semester_start_date(active),
                    self.now_provider())
            except (ValueError, TypeError):
                week = None
        if not active:
            return "学期：未配置", {"id": "", "active": "", "teaching_week": None}
        if week is None:
            line = f"学期：{active}"
        elif week <= 0:
            line = f"学期：{active} · 未开学"
        else:
            line = f"学期：{active} · 第 {week} 教学周"
        return line, {"id": self.workspace.semester_id, "active": active,
                      "teaching_week": week}

    def _health_status(self) -> tuple[str, dict[str, Any]]:
        """系统健康聚合：与 ``/api/v1/health`` 同一实现，列出异常探针。"""
        try:
            payload = collect_health(self.workspace, self.registry,
                                     now=self.now_provider())
        except Exception as exc:  # noqa: BLE001 - 健康探测失败不影响状态输出
            return "健康：未知（聚合失败）", {
                "status": "unknown", "healthy": 0, "total": 0,
                "issues": [], "error": f"{type(exc).__name__}: {exc}"[:200]}
        labels = {"degraded": "需关注", "error": "异常", "stale": "未上报"}
        issues = []
        for item in payload.get("items") or []:
            status = str(item.get("status") or "")
            if status in labels:
                issues.append({
                    "id": item.get("id") or "",
                    "label": str(item.get("label") or item.get("id") or ""),
                    "status": status,
                })
        healthy = int(payload.get("healthy") or 0)
        total = int(payload.get("total") or 0)
        line = f"健康：{healthy}/{total} 正常"
        if issues:
            names = "、".join(
                f"{item['label']}（{labels[item['status']]}）"
                for item in issues[:6])
            line += f"；待关注：{names}"
            if len(issues) > 6:
                line += f" 等 {len(issues)} 项"
        return line, {
            "status": payload.get("status") or "",
            "label": payload.get("label") or "",
            "healthy": healthy, "total": total,
            "issues": issues[:20],
        }

    def _status_base(self) -> tuple[bool, str, dict[str, Any], None]:
        now = self.now_provider()
        buckets = bucketize(self.workspace.root / "ddls.json", now)
        queue = load_queue(self.workspace.root)["items"]
        events_path = self.workspace.root / "watch_events.json"
        events_count = 0
        if events_path.is_file():
            try:
                events_count = len(load_watch_events(events_path))
            except ContractError:
                events_count = 0
        notify = {
            "queued": sum(1 for item in queue if item.get("status") == "queued"),
            "pending": sum(1 for item in queue if item.get("status") == "pending"),
            "sent": sum(1 for item in queue if item.get("status") == "sent"),
        }
        spaces = [{
            "slug": binding.course_slug,
            "name": binding.display_name or binding.course_slug,
            "category": binding.category or "",
        } for binding in self.workspace.courses]
        semester_line, semester_info = self._semester_status()
        health_line, health_info = self._health_status()
        result = {
            "spaces": spaces,
            "ddls": {
                "overdue": len(buckets["overdue"]),
                "within_24h": len(buckets["within_24h"]),
                "within_7d": len(buckets["within_7d"]),
            },
            "events": events_count,
            "notify": notify,
            "semester": semester_info,
            "health": health_info,
        }
        message = "\n".join([
            "FolioForge 状态",
            f"- 空间：{len(spaces)} 个",
            f"- DDL：逾期 {len(buckets['overdue'])} / 24h 内 "
            f"{len(buckets['within_24h'])} / 7 天内 {len(buckets['within_7d'])}",
            f"- 通知队列：待发 {notify['queued']} / 待确认 {notify['pending']}",
            f"- 监控事件：{events_count} 条",
            f"- {semester_line}",
            f"- {health_line}",
        ])
        return True, message, result, None

    def _status_study(self) -> tuple[bool, str, dict[str, Any], None]:
        now = self.now_provider()
        courses = []
        totals = {"bricks": 0, "red": 0, "yellow": 0, "green": 0,
                  "unrated": 0}
        for binding in self.workspace.courses:
            stats = mastery_stats(self.workspace.course_dir(binding.course_slug))
            counts = stats.get("counts") or {}
            courses.append({
                "slug": binding.course_slug,
                "name": binding.display_name or binding.course_slug,
                "bricks": int(stats.get("total") or 0),
                "counts": counts,
            })
            totals["bricks"] += int(stats.get("total") or 0)
            for key in ("red", "yellow", "green", "unrated"):
                totals[key] += int(counts.get(key) or 0)
        buckets = bucketize(self.workspace.root / "ddls.json", now)
        queue = load_queue(self.workspace.root)["items"]
        events_path = self.workspace.root / "watch_events.json"
        events_count = 0
        if events_path.is_file():
            try:
                events_count = len(load_watch_events(events_path))
            except ContractError:
                events_count = 0
        notify = {
            "queued": sum(1 for item in queue if item.get("status") == "queued"),
            "pending": sum(1 for item in queue if item.get("status") == "pending"),
            "sent": sum(1 for item in queue if item.get("status") == "sent"),
        }
        semester_line, semester_info = self._semester_status()
        health_line, health_info = self._health_status()
        result = {
            "courses": courses,
            "bricks": totals,
            "ddls": {
                "overdue": len(buckets["overdue"]),
                "within_24h": len(buckets["within_24h"]),
                "within_7d": len(buckets["within_7d"]),
            },
            "events": events_count,
            "notify": notify,
            "semester": semester_info,
            "health": health_info,
        }
        message = "\n".join([
            "FolioForge 状态",
            f"- 课程：{len(courses)} 门 / 砖块 {totals['bricks']} 块"
            f"（红 {totals['red']} / 黄 {totals['yellow']} / 绿 {totals['green']}"
            f" / 未评 {totals['unrated']}）",
            f"- DDL：逾期 {len(buckets['overdue'])} / 24h 内 "
            f"{len(buckets['within_24h'])} / 7 天内 {len(buckets['within_7d'])}",
            f"- 通知队列：待发 {notify['queued']} / 待确认 {notify['pending']}",
            f"- 监控事件：{events_count} 条",
            f"- {semester_line}",
            f"- {health_line}",
        ])
        return True, message, result, None

    def _today(self) -> tuple[bool, str, dict[str, Any], None]:
        if not self.study_enabled:
            return self._today_base()
        return self._today_study()

    def _today_base(self) -> tuple[bool, str, dict[str, Any], None]:
        now = self.now_provider()
        buckets = bucketize(self.workspace.root / "ddls.json", now)
        soon = buckets["overdue"] + buckets["within_24h"]
        spaces = [{
            "slug": binding.course_slug,
            "name": binding.display_name or binding.course_slug,
            "category": binding.category or "",
        } for binding in self.workspace.courses]
        lines = ["今日待办"]
        if soon:
            for item in soon[:8]:
                lines.append(f"- #{item.get('id')} {item.get('title')} · "
                             f"{item.get('due')}")
        else:
            lines.append("- 今天没有逾期或 24h 内到期的待办。")
        if spaces:
            lines.append("活跃空间：" + "、".join(
                space["name"] for space in spaces[:6]))
        return True, "\n".join(lines), {
            "spaces": spaces,
            "ddls": {"overdue": len(buckets["overdue"]),
                     "within_24h": len(buckets["within_24h"])},
        }, None

    def _today_study(self) -> tuple[bool, str, dict[str, Any], None]:
        now = self.now_provider()
        courses = []
        lines = ["今日冲刺"]
        for binding in self.workspace.courses:
            sprint = daily_sprint(
                self.workspace.course_dir(binding.course_slug), limit=3,
                now=now)
            items = sprint.get("items") or []
            courses.append({
                "slug": binding.course_slug,
                "name": binding.display_name or binding.course_slug,
                "counts": sprint.get("mastery_counts") or {},
                "items": items,
                "warning": sprint.get("warning", ""),
            })
            if items:
                lines.append(
                    f"- {binding.display_name or binding.course_slug}："
                    + "、".join(item.get("title") or item.get("brick_id")
                               for item in items))
            else:
                lines.append(
                    f"- {binding.display_name or binding.course_slug}："
                    + (sprint.get("warning") or "今天没有到期砖块"))
        buckets = bucketize(self.workspace.root / "ddls.json", now)
        soon = buckets["overdue"] + buckets["within_24h"]
        if soon:
            lines.append("临近 DDL：")
            for item in soon[:5]:
                lines.append(f"  #{item.get('id')} {item.get('title')} · "
                             f"{item.get('due')}")
        return True, "\n".join(lines), {
            "courses": courses,
            "ddls": {"overdue": len(buckets["overdue"]),
                     "within_24h": len(buckets["within_24h"])},
        }, None

    def _course_rows(self) -> list[tuple[Any, Path]]:
        return [(binding, self.workspace.course_dir(binding.course_slug))
                for binding in self.workspace.courses]

    def _resolve_course(self, ref: Any):
        rows = self.workspace.courses
        if not rows:
            raise ValueError("工作区没有注册课程。")
        text = str(ref or "").strip().casefold()
        if not text:
            if len(rows) == 1:
                return rows[0]
            raise ValueError("请指定课程：" + "、".join(
                binding.course_slug for binding in rows))
        for binding in rows:
            if text in (binding.course_slug.casefold(),
                        binding.display_name.casefold()):
                return binding
        raise ValueError(f"未找到课程：{ref}")

    def _find_brick_anywhere(self, brick_id: str):
        for binding, course_dir in self._course_rows():
            try:
                if find_brick(course_dir, brick_id) is not None:
                    return binding, course_dir
            except BricksError:
                continue
        return None

    def _brick_search(self, args: dict[str, Any]
                      ) -> tuple[bool, str, dict[str, Any], None]:
        query = str(args.get("query") or "").strip()
        if not query:
            return False, "请提供检索关键词。", {"code": "empty_query"}, None
        kind = str(args.get("kind") or "")
        hits: list[dict[str, Any]] = []
        for binding, course_dir in self._course_rows():
            try:
                for hit in search_bricks(course_dir, query, kind=kind, limit=5):
                    hit["course"] = binding.course_slug
                    hello = binding.display_name or binding.course_slug
                    hit["course_name"] = hello
                    hits.append(hit)
            except BricksError:
                continue
        if not hits:
            return True, f"没有找到与「{query}」相关的砖块。", {"hits": []}, None
        hits.sort(key=lambda item: (-float(item.get("score") or 0),
                                    item["course"], item["brick_id"]))
        hits = hits[:8]
        lines = [f"检索「{query}」：{len(hits)} 条"]
        for hit in hits:
            lines.append(f"- {hit['brick_id']} · {hit['title']}"
                         f"（{hit['course']}）")
        return True, "\n".join(lines), {"hits": hits}, None

    def _brick_detail(self, args: dict[str, Any]
                      ) -> tuple[bool, str, dict[str, Any], None]:
        brick_id = str(args.get("brick_id") or args.get("query") or "").strip()
        found = self._find_brick_anywhere(brick_id)
        if found is None:
            return False, f"未找到砖块：{brick_id}", {"code": "not_found"}, None
        binding, course_dir = found
        brick = find_brick(course_dir, brick_id)
        lines = [
            f"{brick.get('title')} · {brick.get('kind')}",
            f"来源：{binding.course_slug} / {brick.get('lecture_stem')}"
            f" / {brick.get('section')}",
            "",
            str(brick.get("body_md") or "")[:800],
        ]
        return True, "\n".join(lines), {
            "course": binding.course_slug, "brick": brick}, None

    def _brick_mark(self, args: dict[str, Any]
                    ) -> tuple[bool, str, dict[str, Any], None]:
        binding = self._resolve_course(args.get("course"))
        brick_id = str(args.get("brick_id") or "").strip()
        rating = normalize_rating(args.get("rating"))
        if not brick_id:
            return False, "brick_id 不能为空。", {"code": "bad_argv"}, None
        if rating is None:
            return False, "评级只支持 red/yellow/green 或 忘/模糊/会。", {
                "code": "bad_rating"}, None
        record = schedule_review(
            self.workspace.paths(binding.course_slug)["mastery"], brick_id,
            rating, course_id=binding.course_slug, now=self.now_provider())
        return True, (f"已标记 {brick_id} -> {record.get('status')}"
                      f"（下次复习 {record.get('next_review_at')}）"), {
            "record": record}, None

    def _mock_paper(self, args: dict[str, Any]
                    ) -> tuple[bool, str, dict[str, Any], None]:
        binding = self._resolve_course(args.get("course"))
        mode = str(args.get("mode") or "written").lower()
        if mode not in ("written", "oj"):
            return False, "模式只支持 written / oj。", {"code": "bad_mode"}, None
        count = args.get("count")
        try:
            limit = int(count) if count else None
        except (TypeError, ValueError):
            return False, "题量必须是整数。", {"code": "bad_count"}, None
        selected_items = args.get("selected_items")
        result = create_paper(
            self.workspace.course_dir(binding.course_slug),
            binding.course_slug, limit=limit, mode=mode,
            duration_min=args.get("duration"), seed=args.get("seed"),
            selected_items=list(selected_items)
            if isinstance(selected_items, list) else None,
            paper_title=str(args.get("paper_title") or ""),
            export_pdf=bool(args.get("export_pdf", True)))
        paper = result["paper"]
        lines = [f"已生成{('OJ 限时' if mode == 'oj' else '笔试')}练习："
                 f"{paper['exam_id']}",
                 f"限时 {paper['duration_min']} 分钟 · "
                 f"{paper['counts']['questions']} 题 / "
                 f"{paper['counts']['points_total']} 分"]
        for index, question in enumerate(paper["questions"], 1):
            lines.append(f"{index}. {question['title']}（{question['points']} 分）")
        return True, "\n".join(lines), {
            "course": binding.course_slug, "paper": paper,
            "paths": result["paths"],
            "artifacts": result.get("artifacts") or [],
            "pdf_backend": result.get("pdf_backend") or "none",
            "range_warnings": result.get("range_warnings") or []}, None

    def _mock_hint(self, args: dict[str, Any]
                   ) -> tuple[bool, str, dict[str, Any], None]:
        binding = self._resolve_course(args.get("course"))
        question_id = str(args.get("question_id") or "").strip()
        try:
            level = int(args.get("level") or 1)
        except (TypeError, ValueError):
            return False, "提示级别必须是 1-3。", {"code": "bad_level"}, None
        result = reveal_hint(
            self.workspace.course_dir(binding.course_slug), question_id, level)
        hint = result.get("hint") or "（该级提示为空）"
        return True, f"提示 {level}/3：{hint}", {
            "course": binding.course_slug, **result}, None

    @staticmethod
    def _ddl_view(item: dict[str, Any]) -> dict[str, Any]:
        out = dict(item or {})
        due = str(out.get("due") or "").strip()
        notes = str(out.get("note") or "")
        location = (str(out.get("location") or "").strip()
                    or str(out.get("place") or "").strip())
        excerpt = (notes or str(out.get("summary") or "")).strip()
        if len(excerpt) > 600:
            excerpt = excerpt[:600] + "…"
        out["due"] = due
        out["end_at"] = due
        out["notes"] = notes
        out["note"] = notes
        out["location"] = location
        out["source_excerpt"] = excerpt
        return out

    def _ddl_snapshot(self, ddl_id: Any) -> dict[str, Any] | None:
        try:
            target = int(str(ddl_id).strip().lstrip("#＃"))
        except (TypeError, ValueError):
            return None
        try:
            rows = list_ddls(self.workspace.root / "ddls.json", bucket="all",
                             now=self.now_provider())
        except Exception:  # noqa: BLE001 - 读失败按未命中处理
            return None
        return next((row for row in rows
                     if int(row.get("id") or 0) == target), None)

    @staticmethod
    def _ddl_diff_lines(before: dict[str, Any] | None,
                        fields: dict[str, Any],
                        after: dict[str, Any] | None = None
                        ) -> list[str]:
        if not isinstance(before, dict):
            return []
        after = after if isinstance(after, dict) else {}

        def fmt(value: Any) -> str:
            text = str(value if value is not None else "").strip()
            return text if text else "(空)"

        lines: list[str] = []
        ordered = (("title", "标题"), ("location", "地点"), ("place", "地点"),
                   ("start_at", "开始时间"), ("due", "结束时间"),
                   ("status", "状态"), ("course", "课程归属"), ("kind", "类型"),
                   ("time_precision", "时间精度"), ("note", "备注"))
        handled_loc = False
        for field, label in ordered:
            if field == "place" and ("location" in fields or handled_loc):
                continue
            if field == "place" and "place" not in fields:
                continue
            if field not in fields:
                continue
            new_raw = fields.get(field)
            if new_raw is None:
                continue
            if field in ("location", "place"):
                if handled_loc:
                    continue
                handled_loc = True
                old_raw = (before.get("location")
                           or before.get("place") or "")
            else:
                old_raw = before.get(field)
            if field == "note":
                old_raw = before.get("note") or ""
            if str(old_raw or "").strip() == str(new_raw or "").strip():
                continue
            lines.append("%s：%s → %s" % (label, fmt(old_raw), fmt(new_raw)))
        if "status" not in fields and after:
            old_status = str(before.get("status") or "").strip()
            new_status = str(after.get("status") or "").strip()
            if old_status and new_status and old_status != new_status:
                lines.append("状态：%s → %s" % (fmt(old_status), fmt(new_status)))
        return lines

    @staticmethod
    def _format_ddl_detail(item: dict[str, Any]) -> str:
        lines = ["DDL #%s" % item.get("id", "")]
        if item.get("title"):
            lines.append("标题：%s" % item.get("title"))
        if item.get("course"):
            lines.append("课程：%s" % item.get("course"))
        if item.get("kind"):
            lines.append("类型：%s" % item.get("kind"))
        if item.get("status"):
            lines.append("状态：%s" % item.get("status"))
        window = CommandRouter._ddl_window_phrase(item)
        if window:
            lines.append(window)
        if item.get("time_precision"):
            lines.append("时间精度：%s" % item.get("time_precision"))
        if item.get("location"):
            lines.append("地点：%s" % item.get("location"))
        excerpt = str(item.get("source_excerpt") or "").strip()
        if excerpt:
            lines.append("正文摘要：%s" % excerpt.replace("\n", " ")[:300])
        return "；".join(lines)

    def _ddl_get(self, args: dict[str, Any]
                 ) -> tuple[bool, str, dict[str, Any], dict[str, str] | None]:
        raw_id = args.get("id")
        if raw_id in (None, ""):
            raw_id = args.get("ddl_id")
        if raw_id in (None, ""):
            return False, "请提供要查询的 DDL 编号（id）。", {
                "code": "bad_argv"}, {
                "code": "bad_argv", "message": "missing id"}
        text = str(raw_id).strip().lstrip("#＃").strip()
        try:
            target = int(text)
        except (TypeError, ValueError):
            return False, "DDL 编号必须是整数：%r" % (raw_id,), {
                "code": "bad_argv"}, {
                "code": "bad_argv", "message": "bad id"}
        rows = list_ddls(self.workspace.root / "ddls.json", bucket="all",
                         now=self.now_provider())
        raw = next((row for row in rows
                    if int(row.get("id") or 0) == target), None)
        if raw is None:
            message = "未找到 DDL #%d。" % target
            error = {"code": "not_found", "message": message}
            return False, message, {
                "code": "not_found", "id": target, "matched_ids": []}, error
        view = self._ddl_view(raw)
        result = dict(view)
        result.update({"item": view, "matched_ids": [target], "count": 1})
        return True, self._format_ddl_detail(view), result, None

    def _exact_id_query(self, ddl_id: int, request_id: str,
                        raw: str) -> dict[str, Any]:
        started = time.monotonic()
        ok, message, result, error = self._execute("ddl_get", {"id": ddl_id})
        payload = dict(result or {})
        payload.update({"mode": "fast_path", "tool": "ddl_get",
                        "tool_ok": bool(ok), "tools": ["ddl_get"]})
        traces = self._record_router_trace(
            raw=raw, route="fast_path", tool="ddl_get",
            args={"id": ddl_id}, ok=ok,
            result_count=1 if ok else 0,
            matched_ids=payload.get("matched_ids") or [],
            error="" if ok else message,
            latency_ms=int((time.monotonic() - started) * 1000))
        response = self._response(ok, raw, message, payload, error,
                                  request_id=request_id, traces=traces)
        response["intent"] = "ddl_get"
        return response

    def _student_room_fast_path(self, ddl_id: int, request_id: str,
                                raw: str, session_id: str = "default"
                                ) -> dict[str, Any]:
        """确定性快路径：按学号填/查 #id 的考场（ddl_get → resolve_exam_room）。

        high 置信度且与当前 location 相同 → 幂等回执不写盘；不同/为空 → 按 L1/L2
        开关更新；未配置学号或规则歧义 → 如实返回解析状态，不猜。
        """
        turn_id = tool_trace.new_turn_id()
        started = time.monotonic()

        def trace(tool: str, args: dict[str, Any], *, result_count: int = 0,
                  status: str = "ok", error: str = "",
                  write_tier: str = "read_only", undo_id: str = "",
                  matched_ids: list[int] | None = None) -> None:
            tool_trace.append_trace(self.workspace.root, {
                "turn_id": turn_id, "entry": "web",
                "user_query_preview": raw, "route": "fast_path",
                "model": "none", "fallback_used": False,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "tool_name": tool, "sanitized_args": args,
                "result_count": result_count,
                "matched_ids": matched_ids if matched_ids is not None else [],
                "status": status, "error": error,
                "write_tier": write_tier, "undo_id": undo_id,
                "step_parse_error": "", "raw_mode": "fast_path"})

        ok_get, msg_get, res_get, err_get = self._execute(
            "ddl_get", {"id": ddl_id})
        view = (res_get or {}).get("item") if isinstance(res_get, dict) else {}
        view = view if isinstance(view, dict) else {}
        trace("ddl_get", {"id": ddl_id}, result_count=1 if ok_get else 0,
              status="ok" if ok_get else "error",
              error="" if ok_get else msg_get,
              matched_ids=[ddl_id] if ok_get else [])
        if not ok_get:
            payload = dict(res_get or {})
            payload.update({"mode": "fast_path", "tool": "ddl_get",
                            "tool_ok": False, "tools": ["ddl_get"],
                            "matched_ids": []})
            response = self._response(False, raw, msg_get, payload, err_get,
                                      request_id=request_id)
            response["intent"] = "ddl_get"
            return response
        current_location = str(view.get("location") or "").strip()

        ok_room, msg_room, res_room, err_room = self._execute(
            "resolve_exam_room", {"ddl_id": ddl_id})
        res_room = res_room if isinstance(res_room, dict) else {}
        trace("resolve_exam_room", {"ddl_id": ddl_id},
              result_count=1 if ok_room else 0,
              status="ok" if ok_room else "error",
              error="" if ok_room else msg_room, matched_ids=[ddl_id])
        if not ok_room:
            reply = "未修改 DDL #%d 地点：%s" % (
                ddl_id, msg_room or "按学号解析考场失败。")
            payload = dict(res_room)
            payload.update({
                "mode": "fast_path", "tool": "resolve_exam_room",
                "tool_ok": False, "tools": ["ddl_get", "resolve_exam_room"],
                "matched_ids": [ddl_id], "noop": True,
                "resolve_status": str(res_room.get("status") or ""),
                "location": ""})
            response = self._response(
                True, raw, reply, payload, err_room,
                request_id=request_id)
            response["intent"] = "resolve_exam_room"
            return response
        resolved = str(res_room.get("location") or "").strip()
        confidence = str(res_room.get("confidence") or "")
        if confidence != "high" or not resolved:
            reply = "未修改 DDL #%d 地点：按学号规则未能以高置信度确定考场。" % ddl_id
            payload = dict(res_room)
            payload.update({
                "mode": "fast_path", "tool": "resolve_exam_room",
                "tool_ok": False, "tools": ["ddl_get", "resolve_exam_room"],
                "matched_ids": [ddl_id], "noop": True,
                "resolve_status": str(res_room.get("status") or "")})
            response = self._response(True, raw, reply, payload, None,
                                      request_id=request_id)
            response["intent"] = "resolve_exam_room"
            return response
        if resolved == current_location:
            reply = ("DDL #%d 地点已为 %s（已按学号规则核对），无需修改"
                     % (ddl_id, resolved))
            payload = {
                "mode": "fast_path", "tool": "resolve_exam_room",
                "tool_ok": True,
                "tools": ["ddl_get", "resolve_exam_room"],
                "matched_ids": [ddl_id], "noop": True,
                "no_change": True, "ddl_id": ddl_id,
                "location": resolved, "confidence": confidence,
                "matched_rule": str(res_room.get("matched_rule") or "")}
            response = self._response(True, raw, reply, payload, None,
                                      request_id=request_id)
            response["intent"] = "resolve_exam_room"
            return response

        update_args = {"id": ddl_id, "location": resolved}
        verified = {int(ddl_id): resolved}
        tier = self.classify_write_tier(
            "ddl_update", update_args, user_text=raw,
            verified_locations=verified)
        if tier == "L1_auto":
            outcome = self.run_light_write(
                "ddl_update", update_args, user_text=raw,
                verified_locations=verified)
            if outcome is not None:
                ok_upd, msg_upd, res_upd, err_upd, undo_id = outcome
                res_upd = res_upd if isinstance(res_upd, dict) else {}
                trace("ddl_update", update_args,
                      result_count=1 if ok_upd else 0,
                      status="ok" if ok_upd else "error",
                      error="" if ok_upd else msg_upd,
                      write_tier="L1_auto", undo_id=undo_id or "",
                      matched_ids=[ddl_id])
                reply = msg_upd if ok_upd else ("执行失败：" + msg_upd)
                payload = {
                    "mode": "fast_path", "tool": "ddl_update",
                    "tool_ok": bool(ok_upd),
                    "tools": ["ddl_get", "resolve_exam_room", "ddl_update"],
                    "write_tier": "L1_auto",
                    "undo_id": undo_id or "",
                    "diff": res_upd.get("diff") or [],
                    "ddl_id": ddl_id, "location": resolved,
                    "confidence": confidence,
                    "matched_rule": str(res_room.get("matched_rule") or ""),
                    "matched_ids": [ddl_id]}
                response = self._response(
                    bool(ok_upd), raw, reply, payload, err_upd,
                    request_id=request_id)
                response["intent"] = "ddl_update"
                return response

        summary = self._confirm_detail("ddl_update", update_args)
        if not summary:
            summary = self._ensure_ddl_summary(
                "ddl_update", update_args,
                self._summarize("ddl_update", update_args))
        pending = self._create_pending(
            "ddl_update", update_args, summary, session_id)
        trace("ddl_update", update_args, result_count=0,
              status="pending_confirm", write_tier="L2_confirm",
              matched_ids=[ddl_id])
        reply = ("先跟你确认一下：%s\n回复「确认 / 发吧 / 行」在 %d 秒内执行，"
                 "回复「取消」放弃。"
                 % (summary, self.confirmation_ttl_sec))
        payload = {
            "handled": True, "mode": "confirm", "intent": "ddl_update",
            "tool": "ddl_update", "tool_ok": True,
            "write_tier": "L2_confirm", "pending": pending.get("id"),
            "tools": ["ddl_get", "resolve_exam_room", "ddl_update"],
            "ddl_id": ddl_id, "location": resolved,
            "confidence": confidence,
            "matched_rule": str(res_room.get("matched_rule") or ""),
            "matched_ids": [ddl_id]}
        response = self._response(
            True, raw, reply, payload, None,
            confirm={"id": pending.get("id"), "summary": summary,
                     "expires_at": pending.get("expires_at")},
            request_id=request_id)
        response["intent"] = "confirm"
        return response

    def _resolve_exam_room(self, args: dict[str, Any]
                           ) -> tuple[bool, str, dict[str, Any],
                                      dict[str, str] | None]:
        ddl_id = args.get("ddl_id")
        if ddl_id in (None, ""):
            ddl_id = args.get("id")
        result = exam_room.resolve_exam_room(self.workspace, ddl_id)
        ok = bool(result.get("ok"))
        message = str(result.get("message") or "")
        if ok and result.get("location"):
            message = ("按学号规则解析考场：%s（置信度 %s；规则：%s）" % (
                result["location"], result.get("confidence") or "",
                str(result.get("matched_rule") or "")[:120]))
        error = None if ok else {
            "code": str(result.get("status") or "unresolved"),
            "message": message}
        return ok, message, result, error

    def _memory_note_add(self, args: dict[str, Any]
                         ) -> tuple[bool, str, dict[str, Any],
                                    dict[str, str] | None]:
        added = assistant_state.append_assistant_memory_md(
            self.workspace.root, str(args.get("text") or ""))
        return True, "已记住：%s" % added["line"], {
            "item": {"line": added["line"]},
            "path": added["path"]}, None

    def _ddl_list(self, args: dict[str, Any]
                  ) -> tuple[bool, str, dict[str, Any], None]:
        explicit_id = args.get("id")
        if explicit_id in (None, ""):
            explicit_id = args.get("ddl_id")
        if explicit_id not in (None, ""):
            ok, message, result, error = self._ddl_get({"id": explicit_id})
            if not ok:
                return False, message, result, error
            view = result["item"]
            return True, message, {
                "bucket": "all", "status": "exact_id",
                "course": "", "kind": "", "keyword": "",
                "total": 1, "returned": 1, "shown": 1,
                "offset": 0, "limit": 1, "next_offset": None,
                "has_more": False, "truncated": False,
                "matched_ids": [view["id"]],
                "items": [view]}, None
        raw_bucket = str(args.get("bucket") or "").strip().lower()
        raw_status = str(args.get("status") or "").strip().lower()
        status_alias = {
            "": "", "all": "all",
            "pending": "pending", "open": "pending", "todo": "pending",
            "done": "completed", "completed": "completed",
            "complete": "completed", "finished": "completed",
            "dropped": "dropped", "drop": "dropped",
            "discarded": "dropped",
            "deleted": "deleted",
        }
        if raw_status not in status_alias:
            return False, (f"不支持的 status：{raw_status!r}"
                           "（可选 pending/done/dropped/deleted/all）"), {
                "code": "bad_argv"}, None
        status = status_alias[raw_status]
        bucket = raw_bucket or ("pending" if status in ("", "pending") else "all")
        if status in ("completed", "all", "dropped", "deleted"):
            bucket = "all"
        if bucket not in ("all", "pending", "overdue", "24h", "7d"):
            return False, (f"不支持的 bucket：{bucket!r}"
                           "（可选 all/pending/overdue/24h/7d）"), {
                "code": "bad_argv"}, None
        now = self.now_provider()
        items = list_ddls(self.workspace.root / "ddls.json", bucket=bucket,
                          now=now)
        if status == "pending":
            items = [item for item in items
                     if str(item.get("status") or "").lower() == "pending"]
        elif status == "completed":
            items = [item for item in items
                     if str(item.get("status") or "").lower() == "completed"]
        elif status == "dropped":
            items = [item for item in items
                     if str(item.get("status") or "").lower() == "dropped"]
        elif status == "deleted":
            items = [item for item in items
                     if str(item.get("status") or "").lower() == "deleted"]
        elif status != "all":
            # 默认列表不返回 dropped/cancelled/archived（仅 status=all/dropped
            # 或指定 #id 才可见）。
            items = [item for item in items
                     if str(item.get("status") or "").lower()
                     not in DDL_HIDDEN_BY_DEFAULT]

        course = str(args.get("course") or "").strip()
        if course:
            key = exam_catalog.normalize_course_key(course)
            needles = {key} if key else set()
            try:
                binding = self.workspace.binding_any(course)
            except Exception:  # noqa: BLE001 - 课程别名解析失败不影响过滤
                binding = None
            if binding is not None:
                for alias in (binding.course_slug, binding.display_name,
                              getattr(binding, "prefix", "")):
                    alias_key = exam_catalog.normalize_course_key(alias)
                    if alias_key:
                        needles.add(alias_key)

            def matches(item: dict[str, Any]) -> bool:
                value = exam_catalog.normalize_course_key(
                    item.get("course"))
                return bool(value) and any(
                    value == needle or needle in value or value in needle
                    for needle in needles)

            items = [item for item in items if matches(item)]

        kind_raw = str(args.get("kind") or "").strip()
        if kind_raw:
            kind_key = kind_raw.casefold()
            if kind_key in ("exam", "考试", "考试事件"):
                items = [item for item in items
                         if str(item.get("kind") or "").casefold()
                         in ("event", "exam")
                         and exam_catalog.is_exam_ddl(item)]
            elif kind_key == "活动":
                items = [item for item in items
                         if str(item.get("kind") or "").casefold() == "event"]
            elif kind_key in ("task", "任务"):
                items = [item for item in items
                         if str(item.get("kind") or "").casefold()
                         not in ("event", "exam", "活动")]
            else:
                items = [item for item in items
                         if str(item.get("kind") or "").casefold() == kind_key]

        keyword = str(args.get("keyword") or args.get("query") or "").strip()
        if keyword:
            needle = keyword.casefold()

            def haystack(item: dict[str, Any]) -> str:
                return " ".join(str(item.get(key) or "") for key in (
                    "course", "title", "note", "summary", "place",
                    "location", "source_label", "link")).casefold()

            items = [item for item in items if needle in haystack(item)]

        def anchor(item: dict[str, Any]) -> str:
            return (str(item.get("start_at") or "").strip()
                    or str(item.get("due") or "").strip() or "9999")

        if bucket == "all" and status != "pending":
            items.sort(key=lambda item: (
                0 if str(item.get("status") or "") == "pending" else 1,
                anchor(item), int(item.get("id") or 0)))
        else:
            items.sort(key=lambda item: (anchor(item), int(item.get("id") or 0)))

        try:
            limit = int(args.get("limit") or 20)
            offset = int(args.get("offset") or 0)
        except (TypeError, ValueError):
            return False, "limit/offset 必须是整数。", {
                "code": "bad_argv"}, None
        limit = max(1, min(limit, 100))
        offset = max(0, offset)
        total = len(items)
        page = [self._ddl_view(item) for item in items[offset:offset + limit]]
        returned = len(page)
        next_offset = offset + returned if offset + returned < total else None
        effective_status = status or ("all" if bucket == "all" else "pending")

        filters = []
        if bucket != "all":
            filters.append(f"bucket={bucket}")
        if status:
            filters.append(f"status={status}")
        if course:
            filters.append(f"课程={course}")
        if kind_raw:
            filters.append(f"kind={kind_raw}")
        if keyword:
            filters.append(f"keyword={keyword}")
        suffix = (" · " + " · ".join(filters)) if filters else ""
        lines = [f"DDL（共 {total} 条{suffix}；本页 {returned} 条，offset={offset}）"]
        index_map: dict[str, int] = {}
        items_preview: list[dict[str, Any]] = []
        for idx, item in enumerate(page, start=1):
            window = CommandRouter._ddl_window_phrase(item) or str(item.get("due") or "")
            extra = []
            if item.get("kind"):
                extra.append(f"kind={item.get('kind')}")
            if item.get("location"):
                extra.append(f"地点={item.get('location')}")
            tail = (" · " + " · ".join(extra)) if extra else ""
            lines.append(f"- [{idx}] #{item['id']} [{item['status']}] "
                         f"{item['title']} · {window}{tail}")
            if str(item.get("id") or "").isdigit():
                ddl_num = int(item["id"])
                index_map[str(idx)] = ddl_num
                items_preview.append({
                    "index": idx, "id": ddl_num,
                    "title": str(item.get("title") or "")[:80],
                    "status": str(item.get("status") or ""),
                    "due": str(item.get("due") or ""),
                    "kind": str(item.get("kind") or ""),
                })
        if next_offset is not None:
            lines.append(
                f"（还有 {total - offset - returned} 条未展示；下一页传 "
                f"offset={next_offset}&limit={limit}，或加 course/kind/keyword/status 过滤）")
        elif total == 0:
            lines.append("（没有匹配的待办；可放宽 status/kind/keyword/course 条件）")
        return True, "\n".join(lines), {
            "bucket": bucket, "status": effective_status, "course": course,
            "kind": kind_raw, "keyword": keyword,
            "total": total, "returned": returned, "shown": returned,
            "offset": offset, "limit": limit, "next_offset": next_offset,
            "has_more": next_offset is not None,
            "truncated": next_offset is not None,
            "matched_ids": [int(item.get("id") or 0) for item in page],
            "index_map": index_map,
            "items_preview": items_preview,
            "items": page}, None

    def _exam_list(self, args: dict[str, Any]
                  ) -> tuple[bool, str, dict[str, Any], None]:
        rows = exam_catalog.collect_exam_catalog(self.workspace,
                                                  now=self.now_provider())
        upcoming = args.get("upcoming")
        if upcoming is True or str(upcoming).strip().lower() in ("1", "true", "yes"):
            rows = [row for row in rows if int(row.get("days_left") or 0) >= 0]
        lines = [f"考试清单（共 {len(rows)} 场，按日期+时段升序）："]
        for row in rows:
            if row.get("in_todo"):
                ids = "、".join(f"#{item}" for item in row.get("todo_ids") or [])
                todo = f"已在待办 {ids}"
                if row.get("todo_status"):
                    todo += f"（{row['todo_status']}）"
            else:
                todo = "未在待办"
            time_text = row.get("time_text") or "时段待通知"
            meta = " · ".join(part for part in (
                row.get("location") or row.get("place"), row.get("form"))
                if part) or "地点/形式待通知"
            lines.append(
                f"- {row['name']}｜{row['date']} {time_text}｜{meta}｜{todo}"
                f"｜来源：{row.get('time_source_label') or '未知'}")
        missing = [row["slug"] for row in rows if not row.get("in_todo")]
        summary = (f"汇总：已在待办 {len(rows) - len(missing)} 场，"
                   f"未在待办 {len(missing)} 场")
        summary += ("（" + "、".join(missing) + "）") if missing else "。"
        lines.append(summary)
        matched_ids = sorted({int(row.get("id") or 0) for row in rows
                              if int(row.get("id") or 0) > 0})
        return True, "\n".join(lines), {
            "total": len(rows),
            "in_todo_count": len(rows) - len(missing),
            "missing_todo": missing,
            "matched_ids": matched_ids,
            "exams": rows}, None

    def _timetable(self, args: dict[str, Any]
                   ) -> tuple[bool, str, dict[str, Any], None]:
        workspace = self.workspace
        semester_id = workspace.semester_id
        raw_week = args.get("week")
        if raw_week in (None, ""):
            try:
                week = workspace.teaching_week(
                    semester_id, now=self.now_provider())
            except Exception:  # noqa: BLE001 - 无开学日期时返回全部
                week = None
        else:
            try:
                week = int(raw_week)
            except (TypeError, ValueError):
                return False, "week 必须是正整数教学周。", {
                    "code": "bad_argv"}, None
            if not 1 <= week <= timetable_mod.MAX_WEEK:
                return False, ("教学周需在 1-%d 之间。"
                               % timetable_mod.MAX_WEEK), {
                    "code": "bad_argv"}, None
        payload = timetable_mod.view_payload(
            workspace.root, semester_id,
            workspace.semester_start_date(semester_id),
            now=self.now_provider())
        entries = payload.get("entries") or []
        rows = [{
            "title": entry.get("title") or "",
            "weekday": entry.get("weekday"),
            "weekday_label": entry.get("weekday_label") or "",
            "start_time": entry.get("start_time") or "",
            "end_time": entry.get("end_time") or "",
            "location": entry.get("location") or "",
            "space_id": entry.get("space_id") or "",
            "weeks": list(entry.get("weeks") or []),
            "weeks_text": entry.get("weeks_text") or "",
        } for entry in entries]
        if week is None:
            current_rows = rows
            header = (f"课表（{semester_id or '当前学期'}）：共 {len(rows)} 门固定课程"
                      "（未配置开学日期，无法换算教学周）")
        else:
            current_rows = [row for row in rows
                            if int(week) in row["weeks"]]
            header = f"第 {week} 教学周课表：{len(current_rows)} 门固定课程"
        lines = [header]
        for row in current_rows[:30]:
            place = f" @{row['location']}" if row["location"] else ""
            lines.append(f"- {row['weekday_label']} {row['start_time']}-"
                         f"{row['end_time']} {row['title']}{place} "
                         f"（第 {row['weeks_text']} 周）")
        if week is not None and not current_rows:
            lines.append("- 本周无固定课程")
        all_entries = []
        for row in rows:
            place = f" @{row['location']}" if row["location"] else ""
            all_entries.append(
                f"{row['weekday_label']} {row['start_time']}-"
                f"{row['end_time']} {row['title']}{place}"
                f"（第 {row['weeks_text']} 周）")
        return True, "\n".join(lines), {
            "semester": semester_id, "week": week,
            "total": len(current_rows), "entries": current_rows,
            "all_entries": all_entries}, None

    @staticmethod
    def _ddl_window_phrase(item: dict[str, Any]) -> str:
        start = str(item.get("start_at") or "").strip()
        due = str(item.get("due") or "").strip()
        if start and due:
            return "开始 %s ~ 结束 %s" % (start, due)
        if due:
            return "截止 %s" % due
        return ""

    def _ensure_ddl_summary(self, action: str, args: dict[str, Any],
                            summary: str) -> str:
        """确认预览必须包含完整起止时间，模型摘要漏写时由本地补齐。"""
        text = str(summary or "").strip()
        start = str(args.get("start_at") or "").strip()
        due = str(args.get("due") or "").strip()
        if start and due:
            window = "开始 %s ~ 结束 %s" % (start, due)
            if start in text and due in text:
                return text[:160]
            payload = ("%s（%s）" % (text, window)) if text else window
            if len(payload) <= 160:
                return payload
            title = str(args.get("title") or "").strip()
            if action == "ddl_add":
                return ("新增待办「%s」%s" % (title, window))[:160]
            return ("更新待办 %s %s" % (args.get("id", ""), window)).strip()[:160]
        if due and due not in text:
            phrase = "截止 %s" % due
            payload = ("%s（%s）" % (text, phrase)) if text else phrase
            return payload[:160] if len(payload) <= 160 else phrase[:160]
        return text[:160]

    def _ddl_add(self, args: dict[str, Any]
                 ) -> tuple[bool, str, dict[str, Any], None]:
        title = str(args.get("title") or "").strip()
        due = str(args.get("due") or "").strip()
        if not title or not due:
            return False, "新增 DDL 需要 title 与 due。", {"code": "bad_argv"}, None
        course = str(args.get("course") or "").strip()
        kind = str(args.get("kind") or "").strip()
        source_label = str(args.get("source_label") or "gateway")
        location = str(args.get("location") or "").strip()
        note = str(args.get("note") if args.get("note") is not None
                   else (args.get("notes") or ""))
        candidate = {
            "course": course, "title": title, "kind": kind,
            "note": note,
            "summary": str(args.get("summary") or ""),
            "source_label": source_label,
            "category": str(args.get("category") or ""),
        }
        if exam_catalog.is_exam_ddl(candidate):
            key_course = exam_catalog.normalize_course_key(course)
            new_date = (exam_catalog.exam_event_date({"due": due})
                        or exam_catalog.exam_event_date({
                            "due": args.get("start_at")}))
            if key_course:
                for existing in list_ddls(self.workspace.root / "ddls.json",
                                          bucket="all", now=self.now_provider()):
                    if not exam_catalog.is_exam_ddl(existing):
                        continue
                    if str(existing.get("status") or "").lower() not in (
                            "pending", "completed"):
                        continue
                    if exam_catalog.normalize_course_key(
                            existing.get("course")) != key_course:
                        continue
                    old_date = exam_catalog.exam_event_date(existing)
                    if not new_date or old_date == new_date:
                        window = (self._ddl_window_phrase(existing)
                                  or str(existing.get("due") or ""))
                        return True, (
                            f"已存在考试待办 #{existing['id']}："
                            f"{existing['title']} · {window}（跳过重复写入）"), {
                            "item": existing, "skipped": True,
                            "duplicate": True}, None
        item = add_ddl(
            self.workspace.root / "ddls.json", course=course, title=title,
            due=due, start_at=str(args.get("start_at") or ""),
            kind=kind,
            place=str(args.get("place") or ""),
            location=location,
            link=str(args.get("link") or ""),
            note=note,
            repeat=str(args.get("repeat") or ""),
            time_precision=str(args.get("time_precision") or ""),
            semester=self.workspace.semester_id,
            source_label=source_label)
        self._notify("ddl.added", item)
        window = self._ddl_window_phrase(item) or item["due"]
        return True, f"已新增 DDL #{item['id']}：{item['title']} · {window}", {
            "item": self._ddl_view(item),
            "diff_summary": {
                "before": None,
                "after": {"id": item["id"], "title": item["title"], "due": item["due"]},
                "diff": [f"新增 #{item['id']} {item['title']}"],
            }}, None

    def _ddl_update(self, args: dict[str, Any]
                    ) -> tuple[bool, str, dict[str, Any], None]:
        items = args.get("items")
        ids = args.get("ids")
        if isinstance(items, list) and items:
            entries = [item for item in items if isinstance(item, dict)]
        elif isinstance(ids, list) and ids:
            shared = {key: value for key, value in args.items()
                      if key not in ("ids", "items", "updates", "batch")}
            entries = [dict(shared, id=item) for item in ids
                       if str(item).strip().lstrip("#＃").isdigit()]
        else:
            entries = []
        if entries:
            all_ok = True
            diff_lines: list[str] = []
            updated_items: list[dict[str, Any]] = []
            last_error = None
            for entry in entries:
                sub_args = {key: value for key, value in entry.items()
                            if key not in ("id", "ddl_id")}
                sub_id = entry.get("id", entry.get("ddl_id"))
                ok_i, msg_i, res_i, err_i = self._ddl_update(
                    dict(sub_args, id=sub_id))
                all_ok = all_ok and ok_i
                if err_i and last_error is None:
                    last_error = err_i
                diff_lines.extend(res_i.get("diff") or [])
                if res_i.get("item"):
                    updated_items.append(res_i["item"])
            diff_text = ("；" + "；".join(diff_lines)) if diff_lines else ""
            message = ("已批量更新 %d 条 DDL%s" % (len(updated_items), diff_text)
                       if all_ok else "批量更新部分失败。")
            return all_ok, message, {
                "items": updated_items, "diff": diff_lines,
                "batch": True}, last_error
        ddl_id = args.get("id")
        if ddl_id in (None, ""):
            ddl_id = args.get("ddl_id")
        fields = {key: args[key] for key in (
            "course", "title", "due", "start_at", "status", "kind", "place",
            "location", "link", "note", "source_label", "time_precision",
            "repeat", "due_confirmed", "confirmed_at",
            "raw_time_phrase", "source_ref")
            if key in args and args[key] is not None}
        if "note" not in fields and "notes" in args and args["notes"] is not None:
            fields["note"] = args["notes"]
        if not fields:
            return False, "没有可更新的字段。", {"code": "bad_argv"}, None
        before = self._ddl_snapshot(ddl_id)
        item = update_ddl(self.workspace.root / "ddls.json", ddl_id, **fields)
        self._notify("ddl.updated", item)
        diff = self._ddl_diff_lines(before, fields, item)
        window = self._ddl_window_phrase(item)
        suffix = (" · " + window) if window else ""
        diff_text = ("；" + "；".join(diff)) if diff else ""
        return True, f"已更新 DDL #{item['id']}{suffix}{diff_text}", {
            "item": self._ddl_view(item), "diff": diff,
            "before": before or {},
            "diff_summary": {
                "before": before or {},
                "after": {"id": item["id"], "title": item.get("title", ""),
                          "due": item.get("due", ""), "status": item.get("status", "")},
                "diff": diff,
            }}, None

    def _ddl_complete(self, args: dict[str, Any]
                      ) -> tuple[bool, str, dict[str, Any], None]:
        before = self._ddl_snapshot(args.get("id"))
        item = complete_ddl(
            self.workspace.root / "ddls.json", args.get("id"),
            by=str(args.get("by") or "gateway"), now=self.now_provider())
        self._notify("ddl.completed", item)
        diff = self._ddl_diff_lines(before, {}, item)
        diff_text = ("；" + "；".join(diff)) if diff else ""
        return True, (f"已完成 DDL #{item['id']}：{item['title']}"
                      f"（{item['completed_at']}）{diff_text}"), {
            "item": self._ddl_view(item), "diff": diff,
            "diff_summary": {
                "before": before or {},
                "after": {"id": item["id"], "status": item.get("status", "completed"),
                          "completed_at": item.get("completed_at", "")},
                "diff": diff,
            }}, None

    def _ddl_delete(self, args: dict[str, Any]
                    ) -> tuple[bool, str, dict[str, Any], None]:
        before = self._ddl_snapshot(args.get("id"))
        item = delete_ddl(self.workspace.root / "ddls.json", args.get("id"))
        self._notify("ddl.deleted", item)
        diff = []
        if isinstance(before, dict):
            diff = self._ddl_diff_lines(
                before, {"status": "已删除(deleted)"},
                {"status": "已删除(deleted)"})
        diff_text = ("；" + "；".join(diff)) if diff else ""
        return True, f"已删除 DDL #{item['id']}：{item['title']}{diff_text}", {
            "item": item, "diff": diff,
            "diff_summary": {
                "before": before or {},
                "after": {"id": item["id"], "status": "deleted"},
                "diff": diff,
            }}, None

    # ------------------------------------------------------ 课表写操作 ----
    def _semester_timetable_entries(self) -> list[dict[str, Any]]:
        return timetable_mod.entries_for(self.workspace.root,
                                         self.workspace.semester_id)

    @staticmethod
    def _timetable_weekday_label(value: Any) -> str:
        try:
            weekday = int(value)
        except (TypeError, ValueError):
            return ""
        if 1 <= weekday <= 7:
            return timetable_mod.WEEKDAY_CN[weekday - 1]
        return ""

    @staticmethod
    def _timetable_slot_text(entry: dict[str, Any]) -> str:
        weekday = CommandRouter._timetable_weekday_label(
            entry.get("weekday"))
        location = str(entry.get("location") or "").strip()
        return "%s %s–%s%s，第 %s 周" % (
            weekday, entry.get("start_time") or "",
            entry.get("end_time") or "",
            (" @" + location) if location else "",
            timetable_mod.weeks_to_text(entry.get("weeks") or []))

    def _timetable_locate(self, args: dict[str, Any], *,
                          for_update: bool = False) -> dict[str, Any]:
        entries = self._semester_timetable_entries()
        raw_id = str(args.get("id") or args.get("entry_id") or "").strip()
        if raw_id:
            for entry in entries:
                if str(entry.get("id") or "") == raw_id:
                    return entry
            raise PlannerError(f"未找到课表条目：{raw_id}")
        locator = str(args.get("match_title") or "").strip()
        if not locator:
            locator = str(args.get("title") or args.get("entry_title")
                          or "").strip()
        if not locator:
            raise PlannerError("请提供课表条目 id 或唯一标题（match_title）。")
        needle = locator.casefold()
        matches = [entry for entry in entries
                   if str(entry.get("title") or "").strip().casefold()
                   == needle]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise PlannerError(f"未找到标题为「{locator}」的课表条目。")
        raise PlannerError(
            f"标题「{locator}」匹配到多条课表，请改用 id 指定。")

    @staticmethod
    def _parse_stop_week(value: Any) -> int | None:
        if value in (None, ""):
            return None
        try:
            week = int(value)
        except (TypeError, ValueError):
            raise PlannerError("stop_from_week 必须是正整数教学周。") from None
        if not 1 <= week <= timetable_mod.MAX_WEEK:
            raise PlannerError(
                f"stop_from_week 需在 1-{timetable_mod.MAX_WEEK} 之间。")
        return week

    @staticmethod
    def _weeks_list(value: Any) -> list[int]:
        if isinstance(value, str):
            return timetable_mod.parse_weeks_text(value)
        weeks = []
        for item in value or []:
            try:
                week = int(item)
            except (TypeError, ValueError):
                continue
            weeks.append(week)
        return sorted(set(weeks))

    def _timetable_candidate_add(self, args: dict[str, Any]
                                 ) -> dict[str, Any]:
        raw = {key: args[key] for key in (
            "title", "weekday", "start_time", "end_time", "location",
            "weeks", "space_id", "note")
            if key in args and args[key] is not None}
        stop = self._parse_stop_week(args.get("stop_from_week"))
        if stop is not None:
            weeks = [week for week in self._weeks_list(raw.get("weeks"))
                     if week < stop]
            if not weeks:
                raise PlannerError(
                    "stop_from_week 截断后没有剩余教学周。")
            raw["weeks"] = weeks
        return timetable_mod.normalize_entry(raw)

    def _timetable_candidate_update(self, args: dict[str, Any]
                                    ) -> tuple[dict[str, Any], dict[str, Any],
                                               int | None]:
        entry = self._timetable_locate(args, for_update=True)
        before = dict(entry)
        candidate = dict(entry)
        raw_id = str(args.get("id") or args.get("entry_id") or "").strip()
        for key in ("title", "space_id", "weekday", "start_time",
                    "end_time", "location", "weeks", "note"):
            if key not in args or args[key] is None:
                continue
            if key == "title" and not raw_id and "match_title" not in args \
                    and "new_title" not in args:
                continue
            candidate[key] = args[key]
        if "new_title" in args and args["new_title"] is not None:
            candidate["title"] = args["new_title"]
        stop = self._parse_stop_week(args.get("stop_from_week"))
        if stop is not None:
            weeks = [week for week in self._weeks_list(
                args.get("weeks", before.get("weeks") or []))
                if week < stop]
            if not weeks:
                raise PlannerError(
                    "stop_from_week 截断后没有剩余教学周；"
                    "如需删除整条课表请改用 timetable_delete。")
            candidate["weeks"] = weeks
        after = timetable_mod.normalize_entry(candidate)
        return before, after, stop

    @staticmethod
    def _timetable_diff(before: dict[str, Any],
                        after: dict[str, Any]) -> str:
        parts = []
        if str(before.get("title") or "") != str(after.get("title") or ""):
            parts.append("标题 %s → %s" % (
                before.get("title") or "", after.get("title") or ""))
        if int(before.get("weekday") or 0) != int(after.get("weekday") or 0):
            parts.append("星期 %s → %s" % (
                CommandRouter._timetable_weekday_label(before.get("weekday")),
                CommandRouter._timetable_weekday_label(after.get("weekday"))))
        b_time = "%s–%s" % (before.get("start_time") or "",
                            before.get("end_time") or "")
        a_time = "%s–%s" % (after.get("start_time") or "",
                            after.get("end_time") or "")
        if b_time != a_time:
            parts.append("时间 %s → %s" % (b_time, a_time))
        if str(before.get("location") or "") != str(after.get("location") or ""):
            parts.append("地点 %s → %s" % (
                before.get("location") or "（空）",
                after.get("location") or "（空）"))
        if list(before.get("weeks") or []) != list(after.get("weeks") or []):
            parts.append("周次 %s → %s" % (
                timetable_mod.weeks_to_text(before.get("weeks") or []),
                timetable_mod.weeks_to_text(after.get("weeks") or [])))
        for key, label in (("space_id", "空间"), ("note", "备注")):
            if str(before.get(key) or "") != str(after.get(key) or ""):
                parts.append("%s %s → %s" % (
                    label, before.get(key) or "（空）",
                    after.get(key) or "（空）"))
        return "；".join(parts)

    def _timetable_confirm_summary(self, action: str,
                                   args: dict[str, Any]) -> str:
        if action == "timetable_add":
            entry = self._timetable_candidate_add(args)
            return "新增课表「%s」：%s" % (
                entry.get("title") or "", self._timetable_slot_text(entry))
        if action == "timetable_update":
            before, after, stop = self._timetable_candidate_update(args)
            diff = self._timetable_diff(before, after)
            suffix = ("（stop_from_week=%d 截断，保留历史周）" % stop
                      if stop is not None else "")
            if not diff:
                return "更新课表「%s」(%s)：无字段变化" % (
                    before.get("title") or "", before.get("id") or "")
            return "更新课表「%s」(%s)：%s%s" % (
                before.get("title") or "", before.get("id") or "",
                diff, suffix)
        if action == "timetable_delete":
            entry = self._timetable_locate(args)
            stop = self._parse_stop_week(args.get("stop_from_week"))
            if stop is not None:
                weeks = [week for week in
                         self._weeks_list(entry.get("weeks") or [])
                         if week < stop]
                if not weeks:
                    raise PlannerError(
                        "stop_from_week 截断后没有历史教学周；"
                        "如需删除整条课表请去掉 stop_from_week。")
                return ("停课（保留历史）「%s」(%s)：周次 %s → %s"
                        "（自第 %d 周起不再排课）" % (
                            entry.get("title") or "",
                            entry.get("id") or "",
                            timetable_mod.weeks_to_text(
                                entry.get("weeks") or []),
                            timetable_mod.weeks_to_text(weeks), stop))
            return "删除课表「%s」(%s)：%s" % (
                entry.get("title") or "", entry.get("id") or "",
                self._timetable_slot_text(entry))
        return ""

    def _timetable_add(self, args: dict[str, Any]
                       ) -> tuple[bool, str, dict[str, Any], None]:
        entry = self._timetable_candidate_add(args)
        backup = assistant_state.backup_snapshot(
            self.workspace.root, kind="timetable", filename="timetable.json",
            action="timetable_add")
        saved = timetable_mod.upsert_entry(
            self.workspace.root, self.workspace.semester_id, entry)
        assistant_state.record_undo(
            self.workspace.root, kind="timetable", action="timetable_add",
            backup_name=backup["name"], target="timetable.json",
            summary="新增课表 %s" % (saved.get("title") or ""))
        self._notify("timetable.updated", saved)
        return True, (
            "已新增课表「%s」(%s)：%s；已备份原课表（%s），已同步日历订阅"
            "（timetable.updated）。" % (
                saved.get("title") or "", saved.get("id") or "",
                self._timetable_slot_text(saved), backup["name"])
        ), {"entry": saved, "backup": backup["name"],
            "event": "timetable.updated"}, None

    def _timetable_update(self, args: dict[str, Any]
                          ) -> tuple[bool, str, dict[str, Any], None]:
        before, after, stop = self._timetable_candidate_update(args)
        diff = self._timetable_diff(before, after)
        if not diff:
            return False, "课表条目没有变化。", {"code": "no_change"}, None
        backup = assistant_state.backup_snapshot(
            self.workspace.root, kind="timetable", filename="timetable.json",
            action="timetable_update")
        saved = timetable_mod.upsert_entry(
            self.workspace.root, self.workspace.semester_id, after)
        assistant_state.record_undo(
            self.workspace.root, kind="timetable", action="timetable_update",
            backup_name=backup["name"], target="timetable.json",
            summary="更新课表 %s" % (saved.get("title") or ""))
        self._notify("timetable.updated", saved)
        suffix = ("（stop_from_week=%d 截断）" % stop
                  if stop is not None else "")
        return True, (
            "已更新课表「%s」(%s)：%s%s；已备份原课表（%s），已同步日历订阅"
            "（timetable.updated）。" % (
                before.get("title") or "", saved.get("id") or "",
                diff, suffix, backup["name"])
        ), {"entry": saved, "before": before, "diff": diff,
            "backup": backup["name"], "event": "timetable.updated"}, None

    def _timetable_delete(self, args: dict[str, Any]
                          ) -> tuple[bool, str, dict[str, Any], None]:
        entry = self._timetable_locate(args)
        stop = self._parse_stop_week(args.get("stop_from_week"))
        if stop is not None:
            before = dict(entry)
            weeks = [week for week in before.get("weeks") or []
                     if week < stop]
            if not weeks:
                return False, (
                    "stop_from_week 截断后没有历史教学周；"
                    "如需删除整条课表请去掉 stop_from_week。"), {
                    "code": "no_weeks_left"}, None
            if weeks == list(before.get("weeks") or []):
                return False, (
                    "第 %d 周起没有可截断的周次。" % stop), {
                    "code": "no_change"}, None
            after = timetable_mod.normalize_entry(
                {**before, "weeks": weeks})
            diff = self._timetable_diff(before, after)
            backup = assistant_state.backup_snapshot(
                self.workspace.root, kind="timetable",
                filename="timetable.json", action="timetable_stop")
            saved = timetable_mod.upsert_entry(
                self.workspace.root, self.workspace.semester_id, after)
            assistant_state.record_undo(
                self.workspace.root, kind="timetable",
                action="timetable_stop", backup_name=backup["name"],
                target="timetable.json",
                summary="停课截断 %s" % (saved.get("title") or ""))
            self._notify("timetable.updated", saved)
            return True, (
                "已停课并保留历史「%s」(%s)：%s（自第 %d 周起不再排课）；"
                "已备份原课表（%s），已同步日历订阅（timetable.updated）。"
                % (before.get("title") or "", saved.get("id") or "",
                   diff, stop, backup["name"])
            ), {"entry": saved, "before": before, "diff": diff,
                "backup": backup["name"], "event": "timetable.updated"}, None
        backup = assistant_state.backup_snapshot(
            self.workspace.root, kind="timetable", filename="timetable.json",
            action="timetable_delete")
        deleted = timetable_mod.delete_entry(
            self.workspace.root, self.workspace.semester_id,
            str(entry.get("id") or ""))
        if not deleted:
            return False, "未找到课表条目，删除失败。", {
                "code": "not_found"}, None
        assistant_state.record_undo(
            self.workspace.root, kind="timetable", action="timetable_delete",
            backup_name=backup["name"], target="timetable.json",
            summary="删除课表 %s" % (entry.get("title") or ""))
        self._notify("timetable.updated", entry)
        return True, (
            "已删除课表「%s」(%s)：%s；已备份原课表（%s），已同步日历订阅"
            "（timetable.updated）。" % (
                entry.get("title") or "", entry.get("id") or "",
                self._timetable_slot_text(entry), backup["name"])
        ), {"entry": entry, "backup": backup["name"],
            "event": "timetable.updated"}, None

    # ------------------------------------------------------ 课程软归档 ----
    def _find_course_any(self, args: dict[str, Any]):
        ref = str(args.get("course") or args.get("slug")
                  or args.get("title") or "").strip()
        if not ref:
            raise ValueError("请提供课程 slug 或名称。")
        workspace = Workspace.open(
            self.workspace.root,
            semester=self.workspace.semester_id,
            include_archived=True)
        needle = ref.casefold()
        matches = []
        for binding in workspace.all_courses:
            keys = {str(binding.course_slug or "").casefold(),
                    str(binding.display_name or "").casefold()}
            keys.discard("")
            if needle in keys:
                matches.append(binding)
        if len(matches) == 1:
            return workspace, matches[0]
        if not matches:
            raise ValueError(f"未找到课程空间：{ref}")
        raise ValueError(
            f"「{ref}」匹配到多门课程，请使用 course_slug 指定。")

    def _course_set_archived(self, args: dict[str, Any], archived: bool
                             ) -> tuple[bool, str, dict[str, Any], None]:
        workspace, binding = self._find_course_any(args)
        name = binding.display_name or binding.course_slug
        if bool(binding.archived) == archived:
            state = "已处于归档状态" if archived else "当前未归档"
            return False, f"课程空间「{name}」{state}。", {
                "code": "already_archived" if archived else "not_archived",
                "course": binding.course_slug}, None
        action = "course_archive" if archived else "course_restore"
        backup = assistant_state.backup_snapshot(
            self.workspace.root, kind="courses", filename="courses.json",
            action=action)
        binding.archived = archived
        workspace.save_binding(binding)
        assistant_state.record_undo(
            self.workspace.root, kind="courses", action=action,
            backup_name=backup["name"], target="courses.json",
            summary=("%s %s" % (
                "归档" if archived else "恢复", name)))
        self.workspace = Workspace.open(
            self.workspace.root, semester=self.workspace.semester_id,
            include_archived=self.workspace.include_archived)
        if archived:
            message = (
                "已归档课程空间「%s」(%s)：已从活跃列表与默认统计隐藏，"
                "磁盘笔记/视频与历史文件保留；已备份 courses.json（%s），"
                "可用 course_restore 恢复。" % (name, binding.course_slug,
                                               backup["name"]))
        else:
            message = (
                "已恢复课程空间「%s」(%s)：重新出现在活跃列表与统计中；"
                "已备份 courses.json（%s），可用 undo_last 撤销。"
                % (name, binding.course_slug, backup["name"]))
        return True, message, {
            "course": binding.course_slug, "archived": archived,
            "backup": backup["name"]}, None

    # ------------------------------------------------------ 长期记忆 ----
    def memory_entries(self) -> list[dict[str, Any]]:
        return assistant_state.load_memory(self.workspace.root)

    def _memory_list(self) -> tuple[bool, str, dict[str, Any], None]:
        entries = self.memory_entries()
        stats = assistant_state.memory_stats(entries)
        lines = ["长期记忆：%d/%d 条，共 %d/%d 字" % (
            stats["count"], assistant_state.MEMORY_MAX_ENTRIES,
            stats["chars"], assistant_state.MEMORY_MAX_CHARS)]
        for item in entries:
            lines.append("- %s: %s" % (item["id"], item["text"]))
        if not entries:
            lines.append("- 暂无长期记忆")
        return True, "\n".join(lines), {
            "entries": entries, **stats,
            "limits": {"max_entries": assistant_state.MEMORY_MAX_ENTRIES,
                       "max_chars": assistant_state.MEMORY_MAX_CHARS,
                       "max_entry_chars":
                           assistant_state.MEMORY_ENTRY_MAX_CHARS}}, None

    def _memory_add(self, args: dict[str, Any]
                    ) -> tuple[bool, str, dict[str, Any], None]:
        item = assistant_state.add_memory(
            self.workspace.root, str(args.get("text") or ""))
        return True, (
            "已新增长期记忆 %s：「%s」（已持久化到 state/assistant_memory.json）"
            % (item["id"], item["text"])), {"item": item}, None

    def _memory_delete(self, args: dict[str, Any]
                       ) -> tuple[bool, str, dict[str, Any], None]:
        ref = str(args.get("id") or args.get("text") or "").strip()
        item = assistant_state.delete_memory(self.workspace.root, ref)
        return True, "已删除长期记忆 %s：「%s」" % (
            item["id"], item["text"]), {"item": item}, None

    # ------------------------------------------------------ 写权限分级 ----
    def allow_light_write(self) -> bool:
        cfg = self.llm_config if isinstance(self.llm_config, dict) else {}
        if isinstance(cfg, dict) and "allow_light_write_without_confirm" in cfg:
            return bool(cfg.get("allow_light_write_without_confirm"))
        return True

    def classify_write_tier(self, action: str, args: dict[str, Any], *,
                            user_text: str = "",
                            verified_locations: dict[int, str] | None = None
                            ) -> str:
        """L1_auto：单条已精确命中的轻量可逆编辑；其余写操作一律 L2_confirm。"""
        if action == "memory_note_add":
            return "L1_auto" if self.allow_light_write() else "L2_confirm"
        if action != "ddl_update" or not self.allow_light_write():
            return "L2_confirm"
        if not isinstance(args, dict):
            return "L2_confirm"
        if any(key in args for key in ("ids", "items", "batch", "updates")):
            return "L2_confirm"
        raw_id = args.get("id")
        if raw_id in (None, ""):
            raw_id = args.get("ddl_id")
        if raw_id in (None, ""):
            return "L2_confirm"
        try:
            ddl_id = int(str(raw_id).strip().lstrip("#＃"))
        except (TypeError, ValueError):
            return "L2_confirm"
        fields = set(args.keys()) - {"id", "ddl_id"}
        if "notes" in fields:
            fields.add("note")
            fields.discard("notes")
        if not fields or not fields <= LIGHT_WRITE_FIELDS:
            return "L2_confirm"
        before = self._ddl_snapshot(ddl_id)
        if before is None:
            return "L2_confirm"
        if "location" in fields:
            location = str(args.get("location") or "").strip()
            if not location:
                return "L2_confirm"
            verified = str((verified_locations or {}).get(ddl_id) or "").strip()
            if not (verified and verified == location) \
                    and location not in str(user_text or ""):
                return "L2_confirm"
        return "L1_auto"

    def run_light_write(self, action: str, args: dict[str, Any], *,
                        user_text: str = "",
                        verified_locations: dict[int, str] | None = None
                        ) -> tuple[bool, str, dict[str, Any],
                                   dict[str, str] | None, str] | None:
        """执行 L1 轻量写并登记撤销快照；不满足 L1 准入时返回 None。"""
        tier = self.classify_write_tier(
            action, args, user_text=user_text,
            verified_locations=verified_locations)
        if tier != "L1_auto":
            return None
        if action == "memory_note_add":
            try:
                added = assistant_state.append_assistant_memory_md(
                    self.workspace.root, str(args.get("text") or ""))
            except ValueError as exc:
                error = {"code": "memory_rejected", "message": str(exc)}
                return False, "记忆未写入：%s" % exc, {
                    "code": "memory_rejected"}, error, ""
            record = assistant_state.push_l1_undo(
                self.workspace.root, kind="memory_md",
                action="memory_note_add",
                summary="记住：%s" % added["line"],
                before=added["before"], after=added["after"])
            message = ("已记住：%s（可回复「撤回」撤销；undo_id=%s）"
                       % (added["line"], record["undo_id"]))
            return True, message, {
                "item": {"line": added["line"]},
                "path": added["path"],
                "write_tier": "L1_auto",
                "undo_id": record["undo_id"]}, None, record["undo_id"]
        if action != "ddl_update":
            return None
        raw_id = args.get("id")
        if raw_id in (None, ""):
            raw_id = args.get("ddl_id")
        ddl_id = int(str(raw_id).strip().lstrip("#＃"))
        before = self._ddl_snapshot(ddl_id) or {}
        snapshot_before: dict[str, Any] = {}
        snapshot_after: dict[str, Any] = {}
        if "title" in args:
            snapshot_before["title"] = str(before.get("title") or "")
            snapshot_after["title"] = str(args.get("title") or "")
        if "location" in args:
            snapshot_before["location"] = (
                str(before.get("location") or "").strip()
                or str(before.get("place") or "").strip())
            snapshot_after["location"] = str(args.get("location") or "")
        note_value = (args.get("note") if args.get("note") is not None
                      else args.get("notes"))
        if note_value is not None:
            snapshot_before["note"] = str(before.get("note") or "")
            snapshot_after["note"] = str(note_value)
        ok, message, result, error = self._execute("ddl_update", args)
        if not ok:
            return ok, message, result, error, ""
        diff = result.get("diff") or []
        record = assistant_state.push_l1_undo(
            self.workspace.root, kind="ddl", action="ddl_update",
            summary=message[:200], ddl_id=ddl_id,
            before=snapshot_before, after=snapshot_after)
        undo_id = record["undo_id"]
        result["undo_id"] = undo_id
        result["write_tier"] = "L1_auto"
        receipt = "已执行：%s（可回复「撤回」回滚，undo_id=%s）" % (
            message, undo_id)
        result["diff"] = diff
        return True, receipt, result, None, undo_id

    def _revert_l1_record(self, record: dict[str, Any]
                          ) -> tuple[bool, str, dict[str, Any],
                                     dict[str, str] | None]:
        kind = str(record.get("kind") or "")
        undo_id = str(record.get("undo_id") or "")
        if kind == "ddl":
            ddl_id = int(record.get("ddl_id") or 0)
            before = record.get("before") \
                if isinstance(record.get("before"), dict) else {}
            fields = {key: before[key] for key in (
                "title", "location", "note") if key in before}
            if not fields:
                return False, "撤销快照为空，未执行撤回。", {
                    "code": "empty_undo"}, None
            ok, message, result, error = self._execute(
                "ddl_update", {"id": ddl_id, **fields})
            diff = result.get("diff") or []
            detail = "；".join(diff) if diff else message
            reply = "已撤回修改（undo_id=%s）：%s" % (undo_id, detail)
            return ok, reply, {
                "undo_id": undo_id, "item": result.get("item"),
                "diff": diff, "reverted": before,
                "write_tier": "L1_auto"}, error
        if kind == "memory_md":
            assistant_state.restore_assistant_memory_md(
                self.workspace.root, str(record.get("before") or ""))
            return True, "已撤回上次「记住」追加（undo_id=%s）。" % undo_id, {
                "undo_id": undo_id, "reverted": True,
                "write_tier": "L1_auto"}, None
        return False, "撤销记录类型不受支持。", {
            "code": "bad_undo_kind"}, None

    def _undo_light_or_last(self, request_id: str,
                            raw: str) -> dict[str, Any]:
        record = assistant_state.pop_l1_undo(self.workspace.root)
        if record is not None:
            ok, message, result, error = self._revert_l1_record(record)
            response = self._response(ok, raw, message, result, error,
                                      request_id=request_id)
            response["intent"] = "undo_l1"
            tool_trace.append_trace(self.workspace.root, {
                "entry": "web", "user_query_preview": raw,
                "route": "fast_path", "model": "none",
                "tool_name": "undo_l1",
                "sanitized_args": {"undo_id": record.get("undo_id") or "",
                                   "kind": record.get("kind") or ""},
                "result_count": 1 if ok else 0,
                "matched_ids": [record.get("ddl_id")]
                if record.get("ddl_id") else [],
                "status": "ok" if ok else "error",
                "error": "" if ok else message,
                "write_tier": "L1_auto",
                "undo_id": str(record.get("undo_id") or "")})
            return response
        ok, message, result, error = self._undo_last()
        tool_trace.append_trace(self.workspace.root, {
            "entry": "web", "user_query_preview": raw,
            "route": "fast_path", "model": "none",
            "tool_name": "undo_last", "sanitized_args": {},
            "result_count": 1 if ok else 0, "matched_ids": [],
            "status": "ok" if ok else "error",
            "error": "" if ok else message, "write_tier": "read_only"})
        return self._response(ok, raw, message, result, error,
                              request_id=request_id)

    # ------------------------------------------------------ 撤销保护 ----
    def _confirm_detail(self, action: str, args: dict[str, Any]) -> str:
        try:
            if action == "ddl_update":
                items = args.get("items")
                ids = args.get("ids")
                if isinstance(items, list) or isinstance(ids, list):
                    targets = []
                    if isinstance(items, list):
                        targets = [item for item in items
                                   if isinstance(item, dict)]
                    elif isinstance(ids, list):
                        shared = {key: value for key, value in args.items()
                                  if key not in ("ids", "items", "updates",
                                                 "batch")}
                        targets = [dict(shared, id=item) for item in ids]
                    lines = []
                    for entry in targets[:5]:
                        sub_id = entry.get("id", entry.get("ddl_id"))
                        before = self._ddl_snapshot(sub_id)
                        sub_fields = {key: value for key, value in entry.items()
                                      if key not in ("id", "ddl_id")}
                        lines.extend(self._ddl_diff_lines(before, sub_fields))
                    return ("批量更新 %d 条 DDL：%s" % (
                        len(targets), "；".join(lines) or "字段更新"))[:380]
                before = self._ddl_snapshot(
                    args.get("id") if args.get("id") not in (None, "")
                    else args.get("ddl_id"))
                fields = {key: args[key] for key in (
                    "course", "title", "due", "start_at", "status", "kind",
                    "place", "location", "note", "source_label",
                    "time_precision", "repeat")
                    if key in args and args[key] is not None}
                if "note" not in fields and "notes" in args \
                        and args["notes"] is not None:
                    fields["note"] = args["notes"]
                if isinstance(before, dict):
                    diff = self._ddl_diff_lines(before, fields)
                    if diff:
                        return ("更新待办 #%s：%s" % (
                            before.get("id", args.get("id", "")),
                            "；".join(diff)))[:380]
                return ""
            if action == "ddl_complete":
                before = self._ddl_snapshot(args.get("id"))
                if isinstance(before, dict):
                    diff = self._ddl_diff_lines(
                        before, {}, {"status": "completed"})
                    return ("完成待办 #%s：%s" % (
                        before.get("id", args.get("id", "")),
                        "；".join(diff) or "状态：%s → completed"
                        % (before.get("status") or "")))[:380]
                return ""
            if action == "ddl_delete":
                before = self._ddl_snapshot(args.get("id"))
                if isinstance(before, dict):
                    lines = ["删除待办 #%s「%s」" % (
                        before.get("id", args.get("id", "")),
                        before.get("title") or "")]
                    lines.extend(self._ddl_diff_lines(
                        before, {"status": "已删除(deleted)"},
                        {"status": "已删除(deleted)"}))
                    return "；".join(lines)[:380]
                return ""
            if action in TIMETABLE_ACTIONS:
                return self._timetable_confirm_summary(action, args)
            if action in ("course_archive", "course_restore"):
                workspace, binding = self._find_course_any(args)
                name = binding.display_name or binding.course_slug
                if action == "course_archive":
                    return ("归档课程空间「%s」(%s)：从活跃列表与统计隐藏"
                            "（不物理删除磁盘资料，可 course_restore 恢复）"
                            % (name, binding.course_slug))
                return ("恢复课程空间「%s」(%s)：恢复到活跃列表与统计"
                        % (name, binding.course_slug))
            if action == "memory_add":
                text = " ".join(str(args.get("text") or "").split()).strip()
                return ("新增长期记忆：「%s」" % text[:120]) if text else ""
            if action == "memory_delete":
                entries = self.memory_entries()
                ref = str(args.get("id") or args.get("text") or "").strip()
                for item in entries:
                    if item["id"] == ref or item["text"] == ref:
                        return "删除长期记忆 %s：「%s」" % (
                            item["id"], item["text"])
                return ""
            if action == "undo_last":
                l1 = assistant_state.peek_l1_undo(self.workspace.root)
                if l1:
                    return ("撤销最近一次助手修改：%s（undo_id=%s）"
                            % (l1.get("summary") or l1.get("action") or "",
                               l1.get("undo_id") or ""))
                last = assistant_state.load_last_undo(self.workspace.root)
                if not last:
                    return "撤销最近一次助手修改（当前没有可撤销的快照）"
                label = ("课表 timetable.json" if last.get("kind") == "timetable"
                         else "课程列表 courses.json")
                return ("撤销最近一次助手修改：恢复%s 快照（操作 %s，%s）"
                        % (label, last.get("action") or "",
                           last.get("at") or ""))
        except Exception:  # noqa: BLE001 - 预检失败不阻断确认流程
            return ""
        return ""

    def _undo_last(self) -> tuple[bool, str, dict[str, Any], None]:
        l1 = assistant_state.pop_l1_undo(self.workspace.root)
        if l1 is not None:
            ok, message, result, error = self._revert_l1_record(l1)
            return ok, message, result, error
        record = assistant_state.load_last_undo(self.workspace.root)
        if not record:
            return False, "没有可撤销的助手修改记录。", {
                "code": "no_undo"}, None
        kind = str(record.get("kind") or "")
        if kind not in ("timetable", "courses"):
            return False, "撤销记录类型不受支持。", {
                "code": "bad_undo_kind"}, None
        backup = assistant_state.resolve_backup_path(
            self.workspace.root, str(record.get("backup") or ""))
        try:
            payload = json.loads(backup.read_text(encoding="utf-8-sig"))
        except ValueError:
            return False, "备份快照不是合法 JSON，未执行撤销。", {
                "code": "bad_snapshot"}, None
        target_name = "timetable.json" if kind == "timetable" else "courses.json"
        target = self.workspace.root / target_name
        tmp = target.with_name(target.name + ".undo.tmp")
        tmp.write_bytes(backup.read_bytes())
        os.replace(tmp, target)
        assistant_state.clear_last_undo(self.workspace.root)
        self.workspace = Workspace.open(
            self.workspace.root, semester=self.workspace.semester_id,
            include_archived=self.workspace.include_archived)
        if kind == "timetable":
            self._notify("timetable.updated", {
                "id": "", "title": "undo", "action": "undo"})
            return True, (
                "已撤销最近一次助手修改：已恢复 timetable.json 快照（%s，%s）；"
                "已同步日历订阅（timetable.updated）。" % (
                    record.get("action") or "",
                    record.get("at") or "")
            ), {"undone": record, "target": target_name,
                "event": "timetable.updated"}, None
        return True, (
            "已撤销最近一次助手修改：已恢复 courses.json 快照（%s，%s）。"
            % (record.get("action") or "", record.get("at") or "")
        ), {"undone": record, "target": target_name}, None

    def _notify(self, event: str, item: dict[str, Any]) -> None:
        """向已启用插件广播 DDL 变更（日历同步等），失败不影响写入。"""
        try:
            self.registry.notify_event(event, {
                "id": item.get("id"), "title": item.get("title"),
                "due": item.get("due"), "start_at": item.get("start_at"),
                "course": item.get("course"),
            })
        except Exception:  # noqa: BLE001 - 广播失败不得回滚 DDL
            pass

    def _queue_notify(self, args: dict[str, Any]
                      ) -> tuple[bool, str, dict[str, Any], None]:
        content = str(args.get("content") or "").strip()
        if not content:
            return False, "通知内容不能为空。", {"code": "bad_argv"}, None
        result = enqueue_notification(
            self.workspace.root, content=content,
            priority=normalize_priority(args.get("priority") or "normal"),
            target=str(args.get("target") or ""),
            tag=str(args.get("tag") or ""), key=str(args.get("key") or ""),
            origin="gateway", title=str(args.get("title") or ""))
        return True, f"已入队通知：{result['item'].get('id')}", {
            "queue": result}, None

    def _plugin_command_action(self, args: dict[str, Any]
                               ) -> tuple[bool, str, dict[str, Any],
                                          dict[str, str] | None]:
        name = str(args.get("name") or "").strip().lower()
        entry = self.registry.gateway_command(name)
        if entry is None:
            return False, f"插件指令不存在或未启用：/{name}", {
                "code": "plugin_disabled"}, {
                "code": "plugin_disabled", "message": name}
        argv = [str(item) for item in args.get("argv") or []
                if str(item).strip()][:20]
        token = str(args.get("token") or "").strip()
        if token:
            argv += ["--confirm-token", token]
        try:
            outcome = entry["handler"](self.workspace, argv)
        except Exception as exc:  # noqa: BLE001 - 第三方插件异常不得拖垮网关
            return False, f"插件指令执行失败：{exc}", {
                "code": "plugin_command_failed"}, {
                "code": "plugin_command_failed",
                "message": f"{type(exc).__name__}: {exc}"}
        if not isinstance(outcome, dict):
            return False, "插件指令没有返回结果", {
                "code": "plugin_bad_response"}, {
                "code": "plugin_bad_response",
                "message": "handler 必须返回 dict"}
        ok = bool(outcome.get("ok", True))
        message = str(outcome.get("message") or "")
        result = outcome.get("result")
        result = result if isinstance(result, dict) else {}
        error = outcome.get("error")
        if not isinstance(error, dict):
            error = None if ok else {"code": "command_failed",
                                     "message": message}
        return ok, message, result, error

    # -------------------------------------------------------- 自然语言路由 ----
    def _natural_language(self, text: str, request_id: str) -> dict[str, Any]:
        context = {
            "today": self.now_provider().date().isoformat(),
            "courses": [{
                "slug": binding.course_slug,
                "name": binding.display_name or binding.course_slug,
            } for binding in self.workspace.courses],
        }
        prompt = (f"工作区上下文：{json.dumps(context, ensure_ascii=False)}\n"
                  f"用户输入：{text}")
        try:
            raw = self.llm.complete(prompt, system=NL_SYSTEM)
            data = self._parse_llm_json(raw)
        except Exception as exc:  # noqa: BLE001 - LLM 故障降级
            return self._response(
                True, text,
                "自然语言解析不可用，已回退到斜杠指令：\n" + self.help_text(),
                {"handled": False, "llm_error": type(exc).__name__},
                request_id=request_id)
        action = str(data.get("action") or "none").strip().lower()
        args = data.get("args") if isinstance(data.get("args"), dict) else {}
        reply = str(data.get("reply") or "").strip()
        if action in ("none", "") or action not in ALL_ACTIONS:
            return self._response(
                True, text,
                (reply + "\n\n" if reply else "") + self.help_text(),
                {"handled": False, "intent": action},
                request_id=request_id)
        if action in STUDY_ACTIONS and not self.study_enabled:
            return self._plugin_disabled(text, request_id)
        if action in READ_ACTIONS:
            outcome = self._execute(action, args)
            response = self._pack(action, outcome, text, request_id)
            response["intent"] = action
            return response
        pending = self._create_pending(action, args, reply)
        summary = pending.get("summary") or action
        return self._response(
            True, text,
            f"即将执行：{summary}\n回复「确认」在 {self.confirmation_ttl_sec} "
            "秒内执行，回复「取消」放弃。",
            {"intent": action, "pending": pending.get("id")},
            confirm={"id": pending.get("id"), "summary": summary,
                     "expires_at": pending.get("expires_at")},
            request_id=request_id)

    @staticmethod
    def _parse_llm_json(raw: str) -> dict[str, Any]:
        text = str(raw or "").strip()
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("LLM 输出不是 JSON 对象")
        data = json.loads(text[start:end + 1])
        if not isinstance(data, dict):
            raise ValueError("LLM 输出不是 JSON 对象")
        return data

    # ------------------------------------------------------------ 待确认 ----
    @staticmethod
    def _session_pending_key(session_id: str) -> str:
        session_id = sanitize_session_id(session_id)
        if session_id == "default":
            return ""
        return hashlib.sha256(
            session_id.encode("utf-8")).hexdigest()[:16]

    def _pending_path(self, session_id: str = "default") -> Path:
        key = self._session_pending_key(session_id)
        if not key:
            return self.workspace.root / "state" / "pending_actions.json"
        return (self.workspace.root / "state" / "pending_actions"
                / (key + ".json"))

    def _pending_lock(self) -> FileLock:
        return FileLock(str(self.workspace.root / "state" / ".gateway.lock"),
                        tag="gateway", timeout=10.0)

    def _load_pending(self, session_id: str = "default"
                      ) -> dict[str, Any] | None:
        payload = _read_json(self._pending_path(session_id), {})
        pending = payload.get("pending") if isinstance(payload, dict) else None
        if not isinstance(pending, dict) or not pending.get("action"):
            return None
        expires = pending.get("expires_at")
        try:
            expires_dt = datetime.fromisoformat(str(expires))
        except ValueError:
            return None
        if expires_dt <= self.now_provider():
            self._clear_pending(session_id)
            return None
        return pending

    def _save_pending(self, pending: dict[str, Any] | None,
                      session_id: str = "default") -> None:
        stamp = self.now_provider().isoformat(timespec="seconds")
        path = self._pending_path(session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, {
            "schema_version": "1.0",
            "updated_at": stamp,
            "pending": pending,
        })

    def _clear_pending(self, session_id: str = "default") -> None:
        try:
            self._save_pending(None, session_id)
        except OSError:
            pass

    def _create_pending(self, action: str, args: dict[str, Any],
                        reply: str, session_id: str = "default"
                        ) -> dict[str, Any]:
        now = self.now_provider()
        summary = reply or self._summarize(action, args)
        pending = {
            "id": "act-" + secrets.token_hex(4),
            "action": action,
            "args": args,
            "summary": summary[:400],
            "created_at": now.isoformat(timespec="seconds"),
            "expires_at": (now + timedelta(
                seconds=self.confirmation_ttl_sec)).isoformat(timespec="seconds"),
        }
        with self._pending_lock():
            self._save_pending(pending, session_id)
        return pending

    def _summarize(self, action: str, args: dict[str, Any]) -> str:
        """确认前摘要：课表/课程/记忆/撤销给出精确 diff 或目标说明。"""
        detail = self._confirm_detail(action, args)
        if detail:
            return detail[:160]
        return self._summarize_fallback(action, args)

    @staticmethod
    def _summarize_fallback(action: str, args: dict[str, Any]) -> str:
        if action == "ddl_add":
            window = CommandRouter._ddl_window_phrase(args)
            return ("新增 DDL「%s」%s" % (args.get("title", ""), window)).strip()
        if action == "ddl_update":
            window = CommandRouter._ddl_window_phrase(args)
            return ("更新 DDL #%s %s" % (args.get("id", ""), window)).strip()
        if action == "ddl_complete":
            return f"完成 DDL #{args.get('id', '')}"
        if action == "ddl_delete":
            return f"删除 DDL #{args.get('id', '')}"
        if action == "brick_mark":
            return f"标记砖块 {args.get('brick_id', '')} -> {args.get('rating', '')}"
        if action == "queue_notify":
            return f"发送通知：{str(args.get('content', ''))[:40]}"
        if action == "plugin_command":
            name = str(args.get("name") or "")
            argv = " ".join(str(item) for item in args.get("argv") or [])
            return f"执行插件指令 /{name} {argv}".strip()
        if action == "timetable_add":
            return "新增课表「%s」" % args.get("title", "")
        if action == "timetable_update":
            return "更新课表 %s" % (args.get("id") or args.get("match_title")
                                    or args.get("title") or "")
        if action == "timetable_delete":
            return "删除课表 %s" % (args.get("id") or args.get("title") or "")
        if action == "course_archive":
            return "归档课程空间 %s" % (args.get("course") or "")
        if action == "course_restore":
            return "恢复课程空间 %s" % (args.get("course") or "")
        if action == "memory_add":
            return "新增长期记忆：%s" % str(args.get("text", ""))[:40]
        if action == "memory_delete":
            return "删除长期记忆 %s" % (args.get("id") or "")
        if action == "undo_last":
            return "撤销最近一次助手修改"
        return action

    def _resolve_pending(self, approve: bool, request_id: str,
                         raw: str, session_id: str = "default"
                         ) -> dict[str, Any]:
        with self._pending_lock():
            pending = self._load_pending(session_id)
            if pending is None:
                return self._response(
                    True, raw, "当前没有待确认操作（可能已过期）。",
                    {"pending": None}, request_id=request_id)
            self._save_pending(None, session_id)
        if not approve:
            return self._response(True, raw,
                                  f"已取消：{pending.get('summary')}",
                                  {"cancelled": True}, request_id=request_id)
        action = str(pending.get("action") or "")
        args = pending.get("args") if isinstance(pending.get("args"), dict) else {}
        outcome = self._execute(action, args)
        ok, message, result, error = outcome
        res_dict = result if isinstance(result, dict) else {}
        matched_ids = [int(x) for x in (res_dict.get("matched_ids") or [])
                       if str(x).lstrip("#＃").isdigit()]
        if not matched_ids and isinstance(res_dict.get("item"), dict) \
                and str(res_dict["item"].get("id") or "").isdigit():
            matched_ids = [int(res_dict["item"]["id"])]
        traces = self._record_router_trace(
            raw=raw, route="confirm", tool=action, args=args, ok=ok,
            result_count=1 if ok else 0, matched_ids=matched_ids,
            error="" if ok else message, write_tier="L2_confirm",
            diff_summary=res_dict.get("diff_summary") or (
                {"diff": res_dict.get("diff")} if res_dict.get("diff") else None))
        response = self._response(
            ok, raw, ("已执行：" if ok else "执行失败：") + message,
            result, error, request_id=request_id, traces=traces)
        response["intent"] = action
        return response

    # ------------------------------------------------------ 序号快捷指代 ----
    @staticmethod
    def _parse_relative_due(op_text: str, base_due: str,
                            now: datetime) -> str | None:
        text = str(op_text or "").strip()
        time_match = re.search(r"(\d{1,2}):(\d{2})", text)
        if not time_match and re.search(r"\d{1,2}\s*点", text):
            hm = re.search(r"(\d{1,2})\s*点(?:\s*(\d{1,2})\s*分?)?", text)
            if hm:
                hh = int(hm.group(1))
                if ("下午" in text or "晚上" in text) and hh < 12:
                    hh += 12
                mm = int(hm.group(2) or 0)
                time_part = f"{hh:02d}:{mm:02d}"
            else:
                time_part = ""
        elif time_match:
            time_part = f"{int(time_match.group(1)):02d}:{int(time_match.group(2)):02d}"
        else:
            base_hm = re.search(r"\b(\d{2}:\d{2})\b", str(base_due or ""))
            time_part = base_hm.group(1) if base_hm else "23:59"

        iso_match = re.search(r"(\d{4}-\d{2}-\d{2})", text)
        if iso_match:
            return f"{iso_match.group(1)} {time_part}"
        cn_match = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]", text)
        if cn_match:
            month, day = int(cn_match.group(1)), int(cn_match.group(2))
            if 1 <= month <= 12 and 1 <= day <= 31:
                year = now.year
                if month < now.month:
                    year += 1
                return f"{year:04d}-{month:02d}-{day:02d} {time_part}"
        day_offset = None
        if "大后天" in text:
            day_offset = 3
        elif "后天" in text:
            day_offset = 2
        elif "明天" in text or "明日" in text:
            day_offset = 1
        elif "今天" in text or "今日" in text:
            day_offset = 0
        else:
            days_m = re.search(r"(?:\+|推迟|延后|延期)\s*(\d{1,2})\s*天", text)
            if days_m:
                day_offset = int(days_m.group(1))
        if day_offset is not None:
            anchor = now.date()
            if ("推迟" in text or "+" in text) and base_due and (
                    "+" in text or day_offset not in (0, 1, 2, 3)):
                try:
                    anchor = datetime.fromisoformat(base_due[:10]).date()
                except ValueError:
                    anchor = now.date()
            target_day = anchor + timedelta(days=day_offset)
            return f"{target_day.isoformat()} {time_part}"
        return None

    def _try_index_reference(self, raw: str, *, session_id: str,
                             request_id: str,
                             target_message_id: str = ""
                             ) -> dict[str, Any] | None:
        text = str(raw or "").strip()
        if not text or text.startswith(("#", "＃", "/")):
            return None
        if _MULTI_INDEX_AMBIGUOUS_RE.search(text):
            traces = self._record_router_trace(
                raw=text, route="index_ref", tool="index_ref_resolve",
                args={"ambiguous": True}, ok=False,
                error="ambiguous_index_ref")
            return self._response(
                False, text,
                "检测到多个序号指代，存在歧义；请一次只指定单个序号或明确写出 `#ID`。",
                {"code": "ambiguous_index_ref"},
                error={"code": "ambiguous_index_ref",
                       "message": "序号指代存在歧义"},
                request_id=request_id, traces=traces)
        match = _INDEX_CMD_RE.match(text)
        if not match:
            return None
        idx = int(match.group(1))
        op = str(match.group(2) or "").strip()
        now = self.now_provider()
        resolved = assistant_state.resolve_list_index_ref(
            self.workspace.root, session_id, idx,
            expected_message_id=target_message_id, now=now)
        if not resolved.get("ok"):
            reason = str(resolved.get("reason") or "missing")
            tips = {
                "missing": "当前会话还没有可用序号列表；请先发送 `/ddl list` 拉取列表后再用序号操作。",
                "expired": "当前列表序号映射已过期；为避免误操作，请重新拉取列表或直接指定 `#ID`。",
                "stale_message": "DDL 列表已刷新，该条旧消息的序号已失效；请使用最新列表序号或 `#ID`。",
                "out_of_range": f"当前列表共 {resolved.get('count', 0)} 条，未找到序号 {idx}；请重新拉取列表或指定 `#ID`。",
            }
            traces = self._record_router_trace(
                raw=text, route="index_ref", tool="index_ref_resolve",
                args={"index": idx, "reason": reason},
                ok=False, error="index_ref_" + reason)
            return self._response(
                False, text, tips.get(reason, "序号解析失败，请重新拉取列表。"),
                {"code": "index_ref_" + reason, "index": idx},
                error={"code": "index_ref_" + reason,
                       "message": tips.get(reason, "序号解析失败")},
                request_id=request_id, traces=traces)

        ddl_id = int(resolved["ddl_id"])
        ok_get, msg_get, res_get, _ = self._ddl_get({"id": ddl_id})
        if not ok_get:
            traces = self._record_router_trace(
                raw=text, route="index_ref", tool="index_ref_resolve",
                args={"index": idx, "ddl_id": ddl_id},
                ok=False, matched_ids=[ddl_id], error=msg_get)
            return self._response(
                False, text, f"序号 [{idx}] 对应的 DDL #{ddl_id} 已不存在，请刷新列表。",
                {"code": "index_target_missing", "ddl_id": ddl_id},
                error={"code": "index_target_missing", "message": msg_get},
                request_id=request_id, traces=traces)

        item = (res_get or {}).get("item") or {}
        title = str(item.get("title") or f"#{ddl_id}")
        low_op = op.lower()
        if low_op in ("完成", "标记完成", "已交", "做完", "done"):
            action, action_args = "ddl_complete", {"id": ddl_id}
            summary = f"完成序号 [{idx}] 对应的 DDL #{ddl_id}（{title}）"
        elif low_op in ("删掉", "删除", "移除", "del", "delete"):
            action, action_args = "ddl_delete", {"id": ddl_id}
            summary = f"删除序号 [{idx}] 对应的 DDL #{ddl_id}（{title}）"
        elif low_op in ("转通知", "转为通知", "设为通知", "改成通知"):
            action, action_args = "ddl_update", {"id": ddl_id, "kind": "notice"}
            summary = f"将序号 [{idx}] 对应的 DDL #{ddl_id}（{title}）转为通知"
        else:
            new_due = self._parse_relative_due(
                op, str(item.get("due") or ""), now)
            if not new_due:
                traces = self._record_router_trace(
                    raw=text, route="index_ref", tool="index_ref_resolve",
                    args={"index": idx, "ddl_id": ddl_id, "op": op},
                    ok=False, matched_ids=[ddl_id], error="unclear_target_due")
                return self._response(
                    False, text,
                    f"已定位序号 [{idx}] → DDL #{ddl_id}（{title}），但未识别到明确的新时间；"
                    "请说明具体日期，例如：`2 推迟到明天` 或 `2 改到 2026-12-30 23:59`。",
                    {"code": "unclear_target_due", "ddl_id": ddl_id},
                    error={"code": "unclear_target_due", "message": "缺少明确目标日期"},
                    request_id=request_id, traces=traces)
            action = "ddl_update"
            action_args = {"id": ddl_id, "due": new_due}
            summary = (f"将序号 [{idx}] 对应的 DDL #{ddl_id}（{title}）"
                       f"改期至 {new_due}")

        pending = self._create_pending(action, action_args, summary, session_id)
        traces = self._record_router_trace(
            raw=text, route="index_ref", tool=action,
            args={"index": idx, **action_args}, ok=True,
            result_count=1, matched_ids=[ddl_id],
            status="pending_confirm", write_tier="L2_confirm")
        reply = (f"先跟你确认一下：{summary}\n"
                 f"回复「确认 / 发吧 / 行」在 {self.confirmation_ttl_sec} 秒内执行，"
                 "回复「取消」放弃。")
        response = self._response(
            True, text, reply,
            {"handled": True, "mode": "confirm", "intent": action,
             "tool": action, "tool_ok": True, "write_tier": "L2_confirm",
             "pending": pending.get("id"), "ddl_id": ddl_id,
             "matched_ids": [ddl_id], "resolved_index": idx,
             "bound_message_id": resolved.get("message_id")},
            confirm={"id": pending.get("id"), "summary": summary,
                     "expires_at": pending.get("expires_at")},
            request_id=request_id, traces=traces)
        response["intent"] = "confirm"
        return response

    # ------------------------------------------------------- 旧版结构化 API ----
    def _legacy(self, command: str, args: dict[str, Any],
                request_id: str) -> dict[str, Any]:
        name = command.strip().lower()
        mapping = {
            "status": "status",
            "list_ddls": "ddl_list",
            "ddl_list": "ddl_list",
            "ddl_get": "ddl_get",
            "get_ddl": "ddl_get",
            "exam_list": "exam_list",
            "resolve_exam_room": "resolve_exam_room",
            "add_ddl": "ddl_add",
            "ddl_add": "ddl_add",
            "ddl_update": "ddl_update",
            "complete_ddl": "ddl_complete",
            "ddl_complete": "ddl_complete",
            "ddl_delete": "ddl_delete",
            "queue_notify": "queue_notify",
        }
        if name == "refresh_sessions":
            try:
                if args.get("course"):
                    binding = self._resolve_course(args.get("course"))
                    write_sessions_index(self.workspace, binding.course_slug)
                    slugs = [binding.course_slug]
                else:
                    slugs = []
                    for binding in self.workspace.courses:
                        write_sessions_index(self.workspace,
                                             binding.course_slug)
                        slugs.append(binding.course_slug)
            except (WorkspaceError, ValueError, OSError) as exc:
                return self._response(
                    False, command, f"刷新失败：{exc}",
                    {"code": "refresh_failed"},
                    error={"code": "refresh_failed", "message": str(exc)},
                    request_id=request_id)
            return self._response(
                True, command, "已刷新课程索引：" + "、".join(slugs),
                {"courses": slugs}, request_id=request_id)
        action = mapping.get(name)
        if action is None:
            return self._response(
                False, command, f"不支持的命令：{command}",
                {"code": "unsupported_command"},
                error={"code": "unsupported_command", "message": command},
                request_id=request_id)
        outcome = self._execute(action, args)
        response = self._pack(action, outcome, command, request_id)
        return response
