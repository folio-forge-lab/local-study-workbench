# -*- coding: utf-8 -*-
"""双层指令路由：确定性斜杠命令 + 可选自然语言确认状态机。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shlex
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
from .agent import AgentEngine, sanitize_session_id

CONFIRM_WORDS = {"确认", "确定", "confirm", "yes", "y", "是", "好", "ok",
                 "发吧", "发", "行", "可以", "执行"}
MAIL_CONFIRM_WORDS = CONFIRM_WORDS | {"发送"}
STRICT_CONFIRM_WORDS = {"确认", "确定", "confirm"}
CANCEL_WORDS = {"取消", "放弃", "cancel", "no", "n", "不", "算了", "不用了"}
STRICT_CANCEL_WORDS = {"取消", "放弃", "cancel"}
WRITE_ACTIONS = {"ddl_add", "ddl_update", "ddl_complete", "ddl_delete",
                 "brick_mark", "queue_notify", "plugin_command",
                 "timetable_add", "timetable_update", "timetable_delete",
                 "course_archive", "course_restore", "memory_add",
                 "memory_delete", "undo_last"}
TIMETABLE_ACTIONS = {"timetable_add", "timetable_update", "timetable_delete"}
READ_ACTIONS = {"status", "today", "timetable", "brick_search",
                "brick_detail", "ddl_list", "exam_list", "memory_list",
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

        if self.llm is None or self.agent is None:
            return self._with_session(self._response(
                True, raw,
                "当前是零依赖纯指令模式（workspace.json 的 llm.enabled=false）。"
                "想直接聊天的话，到 Web 右上角「设置 → AI 助手」启用，"
                "或在上次初始化向导里接入 HTTP API / 本机 CLI。\n"
                "先可以直接用这些斜杠指令：\n" + self.help_text(),
                {"handled": False, "guidance": True}, request_id=request_id),
                session_id)

        response = self.agent.respond(
            raw, session_id=session_id, request_id=request_id,
            attachments=attachments, mail_draft=active_draft)
        if mail_updated is not None and not response.get("mail_draft"):
            response["mail_draft"] = mail_updated
            result = response.get("result")
            if isinstance(result, dict):
                result["mail_draft"] = mail_updated
        return self._with_session(response, session_id)

    @staticmethod
    def _with_session(response: dict[str, Any], session_id: str
                      ) -> dict[str, Any]:
        response.setdefault("session", session_id)
        return response

    # ------------------------------------------------------------ 响应构造 ----
    def _response(self, ok: bool, command: str, message: str,
                  result: dict[str, Any] | None = None,
                  error: dict[str, str] | None = None,
                  warnings: list[str] | None = None,
                  confirm: dict[str, Any] | None = None,
                  request_id: str = "") -> dict[str, Any]:
        return {
            "ok": bool(ok),
            "request_id": request_id,
            "command": command,
            "message": message,
            "result": result or {},
            "error": error,
            "warnings": warnings or [],
            "confirm": confirm,
        }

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
                return self._response(
                    True, text,
                    "已清空当前会话的多轮上下文（%d 条历史）。" % cleared
                    if cleared else "当前会话没有需要清空的上下文。",
                    {"reset": True, "cleared": cleared},
                    request_id=request_id)
            if name in ("help", "h", "?"):
                return self._response(True, text, self.help_text(),
                                      {"help": True},
                                      request_id=request_id)
            if name == "status":
                return self._pack("status", self._execute("status", {}),
                                  text, request_id)
            if name == "today":
                return self._pack("today", self._execute("today", {}),
                                  text, request_id)
            if name == "brick":
                if not self.study_enabled:
                    return self._plugin_disabled(text, request_id)
                return self._slash_brick(rest, text, request_id)
            if name == "mock":
                if not self.study_enabled:
                    return self._plugin_disabled(text, request_id)
                return self._slash_mock(rest, text, request_id)
            if name == "ddl":
                return self._slash_ddl(rest, text, request_id)
            plugin_command = self.registry.gateway_command(name)
            if plugin_command is not None:
                return self._run_plugin_command(plugin_command, rest, text,
                                                request_id, session_id)
            if self.registry.known_gateway_command(name):
                return self._plugin_disabled(text, request_id)
            return self._response(
                False, text, f"未知指令：/{name}\n" + self.help_text(),
                {"code": "unknown_command"},
                error={"code": "unknown_command", "message": name},
                request_id=request_id)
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
              request_id: str) -> dict[str, Any]:
        ok, message, result, error = outcome
        return self._response(ok, command, message, result, error,
                              request_id=request_id)

    def _slash_brick(self, rest: list[str], text: str,
                     request_id: str) -> dict[str, Any]:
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
            outcome = self._execute("brick_mark", {
                "course": rest[1], "brick_id": rest[2], "rating": rest[3]})
            return self._pack("brick_mark", outcome, text, request_id)
        target = rest[0]
        found = self._find_brick_anywhere(target)
        if found is not None and len(rest) >= 2 \
                and normalize_rating(rest[1]) is not None:
            outcome = self._execute("brick_mark", {
                "course": found[0].course_slug, "brick_id": target,
                "rating": rest[1]})
            return self._pack("brick_mark", outcome, text, request_id)
        if found is not None:
            outcome = self._execute("brick_detail", {"brick_id": target})
        else:
            outcome = self._execute("brick_search",
                                    {"query": " ".join(rest)})
        return self._pack("brick", outcome, text, request_id)

    def _slash_mock(self, rest: list[str], text: str,
                    request_id: str) -> dict[str, Any]:
        tokens = list(rest)
        if tokens and tokens[0].lower() == "hint":
            if len(tokens) < 3:
                return self._error(
                    "bad_argv",
                    "用法：/mock hint <课程> <题目ID> [1-3]", request_id)
            level = int(tokens[3]) if len(tokens) > 3 else 1
            outcome = self._execute("mock_hint", {
                "course": tokens[1], "question_id": tokens[2],
                "level": level})
            return self._pack("mock_hint", outcome, text, request_id)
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
        outcome = self._execute("mock_paper", {
            "course": course, "count": count, "mode": mode})
        return self._pack("mock_paper", outcome, text, request_id)

    def _slash_ddl(self, rest: list[str], text: str,
                   request_id: str) -> dict[str, Any]:
        if not rest or rest[0].lower() == "list":
            bucket = rest[1].lower() if len(rest) > 1 else "pending"
            return self._pack("ddl_list", self._execute(
                "ddl_list", {"bucket": bucket}), text, request_id)
        sub = rest[0].lower()
        if sub == "add":
            if len(rest) < 4:
                return self._error(
                    "bad_argv",
                    "用法：/ddl add <课程> <截止时间> <标题…>", request_id)
            course, due = rest[1], rest[2]
            title = " ".join(rest[3:])
            return self._pack("ddl_add", self._execute("ddl_add", {
                "course": course, "title": title, "due": due}), text,
                request_id)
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
            return self._pack("ddl_update", self._execute(
                "ddl_update", {"id": rest[1], **fields}), text, request_id)
        if sub in ("done", "complete", "finish"):
            if len(rest) < 2:
                return self._error("bad_argv", "用法：/ddl done <id>", request_id)
            return self._pack("ddl_complete", self._execute(
                "ddl_complete", {"id": rest[1]}), text, request_id)
        if sub in ("delete", "del", "rm"):
            if len(rest) < 2:
                return self._error("bad_argv", "用法：/ddl delete <id>",
                                   request_id)
            return self._pack("ddl_delete", self._execute(
                "ddl_delete", {"id": rest[1]}), text, request_id)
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
        result = create_paper(
            self.workspace.course_dir(binding.course_slug),
            binding.course_slug, limit=limit, mode=mode,
            duration_min=args.get("duration"), seed=args.get("seed"))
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
            "paths": result["paths"]}, None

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

    def _ddl_list(self, args: dict[str, Any]
                  ) -> tuple[bool, str, dict[str, Any], None]:
        raw_bucket = str(args.get("bucket") or "").strip().lower()
        raw_status = str(args.get("status") or "").strip().lower()
        status_alias = {
            "": "", "all": "all",
            "pending": "pending", "open": "pending", "todo": "pending",
            "done": "completed", "completed": "completed",
            "complete": "completed", "finished": "completed",
        }
        if raw_status not in status_alias:
            return False, (f"不支持的 status：{raw_status!r}"
                           "（可选 pending/done/all）"), {
                "code": "bad_argv"}, None
        status = status_alias[raw_status]
        bucket = raw_bucket or ("pending" if status in ("", "pending") else "all")
        if status in ("completed", "all"):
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

        course = str(args.get("course") or "").strip()
        if course:
            needles = {course.casefold()}
            try:
                binding = self.workspace.binding_any(course)
            except Exception:  # noqa: BLE001 - 课程别名解析失败不影响过滤
                binding = None
            if binding is not None:
                for alias in (binding.course_slug, binding.display_name):
                    text = str(alias or "").strip()
                    if text:
                        needles.add(text.casefold())

            def matches(item: dict[str, Any]) -> bool:
                value = str(item.get("course") or "").strip().casefold()
                return bool(value) and any(
                    value == needle or needle in value or value in needle
                    for needle in needles)

            items = [item for item in items if matches(item)]

        kind_raw = str(args.get("kind") or "").strip()
        if kind_raw:
            kind_key = kind_raw.casefold()
            if kind_key in ("exam", "考试", "考试事件"):
                items = [item for item in items
                         if str(item.get("kind") or "").casefold() == "event"
                         and exam_catalog.is_exam_ddl(item)]
            elif kind_key == "活动":
                items = [item for item in items
                         if str(item.get("kind") or "").casefold() == "event"]
            else:
                items = [item for item in items
                         if str(item.get("kind") or "").casefold() == kind_key]

        keyword = str(args.get("keyword") or args.get("query") or "").strip()
        if keyword:
            needle = keyword.casefold()

            def haystack(item: dict[str, Any]) -> str:
                return " ".join(str(item.get(key) or "") for key in (
                    "course", "title", "note", "summary", "place",
                    "source_label", "link")).casefold()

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
        page = items[offset:offset + limit]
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
        for item in page:
            window = CommandRouter._ddl_window_phrase(item) or str(item.get("due") or "")
            extra = []
            if item.get("kind"):
                extra.append(f"kind={item.get('kind')}")
            if item.get("place"):
                extra.append(f"地点={item.get('place')}")
            tail = (" · " + " · ".join(extra)) if extra else ""
            lines.append(f"- #{item['id']} [{item['status']}] "
                         f"{item['title']} · {window}{tail}")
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
                row.get("place"), row.get("form")) if part) or "地点/形式待通知"
            lines.append(
                f"- {row['name']}｜{row['date']} {time_text}｜{meta}｜{todo}"
                f"｜来源：{row.get('time_source_label') or '未知'}")
        missing = [row["slug"] for row in rows if not row.get("in_todo")]
        summary = (f"汇总：已在待办 {len(rows) - len(missing)} 场，"
                   f"未在待办 {len(missing)} 场")
        summary += ("（" + "、".join(missing) + "）") if missing else "。"
        lines.append(summary)
        return True, "\n".join(lines), {
            "total": len(rows),
            "in_todo_count": len(rows) - len(missing),
            "missing_todo": missing,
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
        candidate = {
            "course": course, "title": title, "kind": kind,
            "note": str(args.get("note") or ""),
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
            link=str(args.get("link") or ""),
            note=str(args.get("note") or ""),
            repeat=str(args.get("repeat") or ""),
            time_precision=str(args.get("time_precision") or ""),
            semester=self.workspace.semester_id,
            source_label=source_label)
        self._notify("ddl.added", item)
        window = self._ddl_window_phrase(item) or item["due"]
        return True, f"已新增 DDL #{item['id']}：{item['title']} · {window}", {
            "item": item}, None

    def _ddl_update(self, args: dict[str, Any]
                    ) -> tuple[bool, str, dict[str, Any], None]:
        ddl_id = args.get("id")
        fields = {key: args[key] for key in (
            "course", "title", "due", "start_at", "status", "kind", "place",
            "link", "note", "source_label", "time_precision", "repeat")
            if key in args and args[key] is not None}
        if not fields:
            return False, "没有可更新的字段。", {"code": "bad_argv"}, None
        item = update_ddl(self.workspace.root / "ddls.json", ddl_id, **fields)
        self._notify("ddl.updated", item)
        window = self._ddl_window_phrase(item)
        suffix = (" · " + window) if window else ""
        return True, f"已更新 DDL #{item['id']}{suffix}", {"item": item}, None

    def _ddl_complete(self, args: dict[str, Any]
                      ) -> tuple[bool, str, dict[str, Any], None]:
        item = complete_ddl(
            self.workspace.root / "ddls.json", args.get("id"),
            by=str(args.get("by") or "gateway"), now=self.now_provider())
        self._notify("ddl.completed", item)
        return True, (f"已完成 DDL #{item['id']}：{item['title']}"
                      f"（{item['completed_at']}）"), {"item": item}, None

    def _ddl_delete(self, args: dict[str, Any]
                    ) -> tuple[bool, str, dict[str, Any], None]:
        item = delete_ddl(self.workspace.root / "ddls.json", args.get("id"))
        self._notify("ddl.deleted", item)
        return True, f"已删除 DDL #{item['id']}：{item['title']}", {
            "item": item}, None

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

    # ------------------------------------------------------ 撤销保护 ----
    def _confirm_detail(self, action: str, args: dict[str, Any]) -> str:
        try:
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
        response = self._response(
            ok, raw, ("已执行：" if ok else "执行失败：") + message,
            result, error, request_id=request_id)
        response["intent"] = action
        return response

    # ------------------------------------------------------- 旧版结构化 API ----
    def _legacy(self, command: str, args: dict[str, Any],
                request_id: str) -> dict[str, Any]:
        name = command.strip().lower()
        mapping = {
            "status": "status",
            "list_ddls": "ddl_list",
            "add_ddl": "ddl_add",
            "complete_ddl": "ddl_complete",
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
