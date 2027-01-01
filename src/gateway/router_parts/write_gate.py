# -*- coding: utf-8 -*-
"""写权限分级（L0/L1/L2）、确认挂起与撤销动作 Mixin。"""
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
from ..agent import sanitize_session_id
from .constants import (
    ALL_ACTIONS,
    DDL_HIDDEN_BY_DEFAULT,
    LIGHT_WRITE_FIELDS,
    NL_SYSTEM,
    PLUGIN_DISABLED_MESSAGE,
    READ_ACTIONS,
    STUDY_ACTIONS,
    TIMETABLE_ACTIONS,
    WRITE_ACTIONS,
    _INDEX_CMD_RE,
    _MULTI_INDEX_AMBIGUOUS_RE,
    _norm_word,
    _read_json,
    _split_args,
)
from .ddl_actions import ddl_window_phrase


class WriteGateMixin:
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
            if action in ("course_complete", "exam_archive"):
                _workspace, binding = self._find_course_any(args)
                name = binding.display_name or binding.course_slug
                return ("标记「%s」(%s) 已考完/归档：退出主动推送与默认活跃队列"
                        "（保留全部历史数据，可 course_reactivate 重新激活复习）"
                        % (name, binding.course_slug))
            if action in ("course_reactivate", "exam_reactivate"):
                _workspace, binding = self._find_course_any(args)
                name = binding.display_name or binding.course_slug
                return ("重新激活「%s」(%s) 的复习（写入 review_active 标记，"
                        "不会被自动过期兜底再次隐藏）"
                        % (name, binding.course_slug))
            if action == "course_evergreen":
                _workspace, binding = self._find_course_any(args)
                name = binding.display_name or binding.course_slug
                flag = args.get("evergreen")
                verb = "设置" if flag is True else ("取消" if flag is False else "切换")
                return "%s「%s」(%s) 的常青参考标签" % (
                    verb, name, binding.course_slug)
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
        if kind not in ("timetable", "courses", "ddls"):
            return False, "撤销记录类型不受支持。", {
                "code": "bad_undo_kind"}, None
        backup = assistant_state.resolve_backup_path(
            self.workspace.root, str(record.get("backup") or ""))
        try:
            payload = json.loads(backup.read_text(encoding="utf-8-sig"))
        except ValueError:
            return False, "备份快照不是合法 JSON，未执行撤销。", {
                "code": "bad_snapshot"}, None
        target_name = {"timetable": "timetable.json",
                       "courses": "courses.json",
                       "ddls": "ddls.json"}[kind]
        restored = []

        def restore_file(name: str, backup_name: str) -> None:
            target = self.workspace.root / name
            tmp = target.with_name(target.name + ".undo.tmp")
            tmp.write_bytes(assistant_state.resolve_backup_path(
                self.workspace.root, backup_name).read_bytes())
            os.replace(tmp, target)
            restored.append(name)

        restore_file(target_name, str(record.get("backup") or ""))
        for extra in record.get("extra") or []:
            if not isinstance(extra, dict):
                continue
            extra_target = str(extra.get("target") or "")
            if extra_target not in ("courses.json", "ddls.json", "timetable.json"):
                continue
            extra_backup = str(extra.get("backup") or "")
            if extra_backup:
                restore_file(extra_target, extra_backup)
        assistant_state.clear_last_undo(self.workspace.root)
        self.workspace = Workspace.open(
            self.workspace.root, semester=self.workspace.semester_id,
            include_archived=self.workspace.include_archived)
        extra_note = ("（同时恢复：%s）" % "、".join(restored[1:])
                      if len(restored) > 1 else "")
        if kind == "timetable":
            self._notify("timetable.updated", {
                "id": "", "title": "undo", "action": "undo"})
            return True, (
                "已撤销最近一次助手修改：已恢复 timetable.json 快照（%s，%s）；"
                "已同步日历订阅（timetable.updated）。" % (
                    record.get("action") or "",
                    record.get("at") or "")
            ), {"undone": record, "target": target_name,
                "restored": restored, "event": "timetable.updated"}, None
        return True, (
            "已撤销最近一次助手修改：已恢复 %s 快照（%s，%s）%s。"
            % (target_name, record.get("action") or "",
               record.get("at") or "", extra_note)
        ), {"undone": record, "target": target_name,
            "restored": restored}, None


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
            window = ddl_window_phrase(args)
            return ("新增 DDL「%s」%s" % (args.get("title", ""), window)).strip()
        if action == "ddl_update":
            window = ddl_window_phrase(args)
            return ("更新 DDL #%s %s" % (args.get("id", ""), window)).strip()
        if action == "ddl_complete":
            return f"完成 DDL #{args.get('id', '')}"
        if action == "ddl_delete":
            return f"删除 DDL #{args.get('id', '')}"
        if action == "ddl_confirm_pending":
            return f"确认待核验 DDL #{args.get('id', '')}"
        if action == "ddl_ignore_pending":
            return f"忽略待核验 DDL #{args.get('id', '')}"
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
        if action in ("course_complete", "exam_archive"):
            return "标记已考完 %s" % (args.get("course") or "")
        if action in ("course_reactivate", "exam_reactivate"):
            return "重新激活复习 %s" % (args.get("course") or "")
        if action == "course_evergreen":
            return "设置常青参考 %s" % (args.get("course") or "")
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
