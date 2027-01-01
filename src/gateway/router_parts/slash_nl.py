# -*- coding: utf-8 -*-
"""斜杠命令解析、自然语言路由、序号指代与旧版分发 Mixin。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ...bricks import (
    daily_sprint,
    find_brick,
    mastery_stats,
    schedule_review,
    search_bricks,
)
from ...bricks.library import BricksError
from ...bricks.mastery import normalize_rating
from ...common import exams as exam_catalog
from ...common import semesters as semester_registry
from ...common import timetable as timetable_mod
from ...common.atomic import atomic_write_json
from ...common.llm import load_llm_config
from ...common.locking import FileLock
from ...common.workspace import Workspace, WorkspaceError, write_sessions_index
from ...contracts.models import ContractError, load_watch_events
from ...exam import ExamError, create_paper, reveal_hint
from ...notifier.queue import NotifierError
from ...notifier.queue import enqueue as enqueue_notification
from ...notifier.queue import load_queue, normalize_priority
from ...planner import (
    PlannerError,
    add_ddl,
    bucketize,
    complete_ddl,
    delete_ddl,
    list_ddls,
    update_ddl,
)
from ...plugins.health import collect_health
from .. import assistant as assistant_ops
from .. import assistant_state
from .. import exam_room
from .. import tool_trace
from .constants import (
    ALL_ACTIONS,
    DDL_HIDDEN_BY_DEFAULT,
    LIGHT_WRITE_FIELDS,
    NL_SYSTEM,
    PLUGIN_DISABLED_MESSAGE,
    READ_ACTIONS,
    STUDY_ACTIONS,
    TIMETABLE_ACTIONS,
    UNDO_WORDS,
    WRITE_ACTIONS,
    _INDEX_CMD_RE,
    _MULTI_INDEX_AMBIGUOUS_RE,
    _norm_word,
    _read_json,
    _split_args,
)


_ARCHIVE_NL_RULES = (
    ("evergreen", False, re.compile(
        r"^(?:请|帮我|帮忙|麻烦你?)?\s*(?:把|将)?\s*(?P<course>.+?)\s*"
        r"(?:取消|移除|去掉|关闭)\s*(?:常青)(?:参考)?(?:标签)?(?:吧|一下)?$", re.I)),
    ("evergreen", False, re.compile(
        r"^(?:请|帮我|帮忙|麻烦你?)?\s*(?:取消|移除|去掉|关闭)\s*(?P<course>.+?)\s*"
        r"(?:的)?\s*常青(?:参考)?(?:标签)?(?:吧|一下)?$", re.I)),
    ("complete", None, re.compile(
        r"^(?:请|帮我|帮忙|麻烦你?)?\s*(?:把|将)\s*(?P<course>.+?)\s*"
        r"(?:标记|标|设为|设置为)?(?:为)?\s*(?:已考完|考完了|考完|已结束|结课|已归档|归档)"
        r"(?:吧|一下|了)?$", re.I)),
    ("complete", None, re.compile(
        r"^(?:请|帮我|帮忙|麻烦你?)?\s*(?:归档|标记已考完|标记为已考完|标为已考完|"
        r"标记已归档|设为已考完|设为已归档)\s*(?P<course>.+?)(?:吧|一下)?$", re.I)),
    ("reactivate", None, re.compile(
        r"^(?:请|帮我|帮忙|麻烦你?)?\s*(?:把|将)\s*(?P<course>.+?)\s*"
        r"(?:重新激活|重新开启|恢复)\s*(?:复习|备考|学习)?(?:状态)?(?:吧|一下|了)?$", re.I)),
    ("reactivate", None, re.compile(
        r"^(?:请|帮我|帮忙|麻烦你?)?\s*(?:重新激活|重新开启|恢复)\s*(?P<course>.+?)\s*"
        r"(?:的)?\s*(?:复习|备考|学习)?(?:状态)?(?:吧|一下)?$", re.I)),
    ("evergreen", True, re.compile(
        r"^(?:请|帮我|帮忙|麻烦你?)?\s*(?:把|将)\s*(?P<course>.+?)\s*"
        r"(?:设为|设置为|标记为|标为|加入|列入)\s*(?:常青参考|常青)(?:科目|课程)?(?:吧|一下)?$",
        re.I)),
    ("evergreen", True, re.compile(
        r"^(?:请|帮我|帮忙|麻烦你?)?\s*(?:设置|设为|标记)?\s*(?P<course>.+?)\s*"
        r"(?:为)?常青(?:参考)?(?:科目|课程)?(?:吧|一下)?$", re.I)),
)


class SlashNlMixin:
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
            if name in ("archive", "course-complete", "complete-course"):
                return self._slash_archive("complete", rest, text,
                                           request_id, session_id=session_id)
            if name in ("reactivate", "course-reactivate", "restore-review"):
                return self._slash_archive("reactivate", rest, text,
                                           request_id, session_id=session_id)
            if name in ("evergreen", "course-evergreen"):
                return self._slash_archive("evergreen", rest, text,
                                           request_id, session_id=session_id)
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
            if action == "ddl_confirm_pending":
                return self._ddl_confirm_pending(args)
            if action == "ddl_ignore_pending":
                return self._ddl_ignore_pending(args)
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
            if action in ("course_complete", "exam_archive"):
                return self._course_soft_archive(args, "complete")
            if action in ("course_reactivate", "exam_reactivate"):
                return self._course_soft_archive(args, "reactivate")
            if action == "course_evergreen":
                return self._course_soft_archive(args, "evergreen")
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


    # ------------------------------------------------------ 课程归档快捷操作 ----
    def _slash_archive(self, action: str, rest: list[str], text: str,
                       request_id: str, *, session_id: str = "default"
                       ) -> dict[str, Any]:
        tokens = [str(item).strip() for item in rest if str(item).strip()]
        evergreen: bool | None = None
        if action == "evergreen":
            evergreen = True
            if tokens and tokens[-1].casefold() in (
                    "off", "false", "0", "关", "取消", "取消常青"):
                evergreen = False
                tokens = tokens[:-1]
            elif tokens and tokens[-1].casefold() in (
                    "on", "true", "1", "开", "设置", "常青"):
                tokens = tokens[:-1]
        course = " ".join(tokens).strip()
        if not course:
            raise ValueError("请提供课程 slug 或名称，例如：/archive calculus-1。")
        action_name = {"complete": "course_complete",
                       "reactivate": "course_reactivate",
                       "evergreen": "course_evergreen"}[action]
        args: dict[str, Any] = {"course": course}
        if evergreen is not None:
            args["evergreen"] = evergreen
        outcome = self._execute(action_name, args)
        return self._pack(action_name, outcome, text, request_id,
                          session_id=session_id, args=args)

    @staticmethod
    def _is_undo_request(raw: str) -> bool:
        normalized = _norm_word(raw)
        if normalized in UNDO_WORDS:
            return True
        return bool(re.fullmatch(
            r"(?:撤销|撤回|回滚|undo)(?:刚才|上次|上一次|这一次)?(?:的)?"
            r"(?:操作|修改|改动|归档|常青)?", normalized))

    def _archive_nl_intent(self, raw: str) -> dict[str, Any] | None:
        text = re.sub(r"\s+", " ", str(raw or "").strip()).strip("。.!！？? ")
        if not text or text.startswith("/"):
            return None
        action = ""
        evergreen: bool | None = None
        course = ""
        for rule_action, rule_flag, pattern in _ARCHIVE_NL_RULES:
            match = pattern.fullmatch(text)
            if not match:
                continue
            candidate = str(match.group("course") or "").strip(" \"'“”‘’")
            candidate = re.sub(r"^(?:我的|我)\s*", "", candidate).strip()
            candidate = re.sub(r"(?:这门|那门)?(?:课程?|空间)$", "", candidate).strip()
            candidate = re.sub(r"的?\s*(?:复习|备考|学习)$", "", candidate).strip()
            if not candidate or candidate in ("它", "这门课", "那门课", "全部", "所有"):
                continue
            try:
                _ws, binding = self._find_course_any({"course": candidate})
            except ValueError:
                continue
            action, evergreen, course = rule_action, rule_flag, binding.course_slug
            break
        if not action or not course:
            return None
        args: dict[str, Any] = {"course": course}
        if action == "evergreen" and evergreen is not None:
            args["evergreen"] = bool(evergreen)
        return {"action": action, "args": args}

    def _propose_archive_nl(self, intent: dict[str, Any], request_id: str,
                            raw: str, session_id: str = "default"
                            ) -> dict[str, Any]:
        action = str(intent["action"])
        args = dict(intent.get("args") or {})
        _ws, binding = self._find_course_any({"course": args.get("course")})
        name = binding.display_name or binding.course_slug
        if action == "complete":
            action_name = "course_complete"
            summary = ("标记「%s」(%s) 已考完/归档：退出主动推送与默认活跃队列"
                       "（保留全部历史数据，可撤销）" % (name, binding.course_slug))
        elif action == "reactivate":
            action_name = "course_reactivate"
            summary = ("重新激活「%s」(%s) 的复习（写入 review_active，不会被自动过期兜底）"
                       % (name, binding.course_slug))
        else:
            action_name = "course_evergreen"
            target_flag = args.get("evergreen")
            verb = "设置" if target_flag is True else ("取消" if target_flag is False else "切换")
            summary = "%s「%s」(%s) 的常青参考标签" % (
                verb, name, binding.course_slug)
        pending = self._create_pending(action_name, args, summary, session_id)
        traces = self._record_router_trace(
            raw=raw, route="natural", tool=action_name, args=args, ok=True,
            result_count=1, status="pending_confirm", write_tier="L2_confirm")
        reply = (f"先跟你确认一下：{summary}\n"
                 f"回复「确认 / 发吧 / 行」在 {self.confirmation_ttl_sec} 秒内执行，"
                 "回复「取消」放弃。")
        response = self._response(
            True, raw, reply,
            {"handled": True, "mode": "confirm", "intent": action_name,
             "tool": action_name, "tool_ok": True, "write_tier": "L2_confirm",
             "pending": pending.get("id")},
            confirm={"id": pending.get("id"), "summary": summary,
                     "expires_at": pending.get("expires_at")},
            request_id=request_id, traces=traces)
        response["intent"] = "confirm"
        return response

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
            "ddl_confirm_pending": "ddl_confirm_pending",
            "confirm_pending_ddl": "ddl_confirm_pending",
            "ddl_ignore_pending": "ddl_ignore_pending",
            "ignore_pending_ddl": "ddl_ignore_pending",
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
