# -*- coding: utf-8 -*-
"""DDL 查询、精准直查、考场快径与增删改动作 Mixin。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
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
from ...common import course_archive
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
    confirm_pending_ddl,
    delete_ddl,
    ignore_pending_ddl,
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
    WRITE_ACTIONS,
    _INDEX_CMD_RE,
    _MULTI_INDEX_AMBIGUOUS_RE,
    _norm_word,
    _read_json,
    _split_args,
)


def ddl_window_phrase(item: dict[str, Any]) -> str:
    start = str(item.get("start_at") or "").strip()
    due = str(item.get("due") or "").strip()
    if start and due:
        return f"{start} - {due}"
    return due or start


class DdlActionsMixin:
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
                   ("status", "状态"), ("review_active", "重新激活复习"),
                   ("evergreen", "常青参考"), ("course", "课程归属"), ("kind", "类型"),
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
        window = ddl_window_phrase(item)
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
            "pending_confirm": "pending_confirm",
            "ignored": "ignored", "ignore": "ignored",
        }
        if raw_status not in status_alias:
            return False, (f"不支持的 status：{raw_status!r}"
                           "（可选 pending/done/dropped/deleted/"
                           "pending_confirm/ignored/all）"), {
                "code": "bad_argv"}, None
        status = status_alias[raw_status]
        include_archived = args.get("include_archived", False)
        if isinstance(include_archived, str):
            include_archived = include_archived.strip().lower() in (
                "1", "true", "yes", "on", "是")
        include_archived = bool(include_archived)
        # 默认列表隐藏 dropped/cancelled/archived/deleted/ignored；include_archived
        # 时放行 archived，但仍保持 dropped/cancelled/deleted/ignored 的隐藏语义。
        # pending_confirm 不隐藏：前端收件箱需要渲染待核验条目。
        hidden_by_default = set(DDL_HIDDEN_BY_DEFAULT)
        if include_archived:
            hidden_by_default.discard("archived")
        bucket = raw_bucket or ("pending" if status in ("", "pending") else "all")
        if status in ("completed", "all", "dropped", "deleted",
                      "pending_confirm", "ignored"):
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
        elif status in ("dropped", "deleted", "pending_confirm", "ignored"):
            items = [item for item in items
                     if str(item.get("status") or "").lower() == status]
        elif status != "all":
            # 默认列表不返回 dropped/cancelled/archived（仅 status=all/dropped
            # 或指定 #id 才可见）；include_archived 可显式放行 archived。
            items = [item for item in items
                     if str(item.get("status") or "").lower()
                     not in hidden_by_default]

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

        if not include_archived and status in ("", "pending"):
            states = course_archive.resolve_course_states(self.workspace, now=now)
            items = [item for item in items
                     if not course_archive.item_hidden_by_archive(
                         item, now, states, self.workspace)]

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
            window = ddl_window_phrase(item) or str(item.get("due") or "")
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
            "raw_time_phrase", "source_ref",
            "review_active", "force_active", "evergreen",
            "archived_at", "archived_by", "archive_mode")
            if key in args and args[key] is not None}
        if "note" not in fields and "notes" in args and args["notes"] is not None:
            fields["note"] = args["notes"]
        if "force_active" in fields and "review_active" not in fields:
            fields["review_active"] = fields.pop("force_active")
        else:
            fields.pop("force_active", None)
        if not fields:
            return False, "没有可更新的字段。", {"code": "bad_argv"}, None
        before = self._ddl_snapshot(ddl_id)
        before_status = str((before or {}).get("status") or "").lower()
        review_flag = fields.get("review_active")
        if isinstance(review_flag, str):
            review_flag = review_flag.strip().lower() in ("1", "true", "yes", "on", "是")
        fields["review_active"] = bool(review_flag) if "review_active" in fields else None
        if fields.get("review_active") is None and "review_active" in fields:
            fields.pop("review_active")
        explicit_status = fields.get("status")
        if fields.get("review_active") is True and explicit_status is None:
            # 重新激活复习：归档/完成/过期条目回到 pending，并写入显式 review_active 标记。
            if before_status in ("archived", "completed", "overdue"):
                fields["status"] = "pending"
        if str(explicit_status or "").strip().lower() == "pending" and \
                before_status in ("archived", "completed") and \
                "review_active" not in fields:
            fields["review_active"] = True
        for key in ("review_active", "evergreen", "due_confirmed"):
            if key in fields and fields[key] is not None:
                value = fields[key]
                if isinstance(value, str):
                    fields[key] = value.strip().lower() in (
                        "1", "true", "yes", "on", "是")
                else:
                    fields[key] = bool(value)
        item = update_ddl(self.workspace.root / "ddls.json", ddl_id, **fields)
        course_info = None
        try:
            course_info = course_archive.sync_course_after_ddl_update(
                self.workspace, item, now=self.now_provider())
        except Exception:  # noqa: BLE001 - 课程镜像失败不得回滚 DDL 写入
            course_info = None
        self._notify("ddl.updated", item)
        diff = self._ddl_diff_lines(before, fields, item)
        window = self._ddl_window_phrase(item)
        suffix = (" · " + window) if window else ""
        diff_text = ("；" + "；".join(diff)) if diff else ""
        payload = {
            "item": self._ddl_view(item), "diff": diff,
            "before": before or {},
            "diff_summary": {
                "before": before or {},
                "after": {"id": item["id"], "title": item.get("title", ""),
                          "due": item.get("due", ""), "status": item.get("status", "")},
                "diff": diff,
            }}
        if course_info:
            payload["course_archive"] = {
                "course": course_info.get("slug"),
                "state": course_info.get("state"),
                "archived": bool(course_info.get("archived")),
                "review_active": bool(course_info.get("review_active")),
                "evergreen": bool(course_info.get("evergreen")),
            }
        return True, f"已更新 DDL #{item['id']}{suffix}{diff_text}", payload, None

    def _ddl_complete(self, args: dict[str, Any]
                      ) -> tuple[bool, str, dict[str, Any], None]:
        before = self._ddl_snapshot(args.get("id"))
        item = complete_ddl(
            self.workspace.root / "ddls.json", args.get("id"),
            by=str(args.get("by") or "gateway"), now=self.now_provider())
        try:
            course_archive.sync_course_after_ddl_update(
                self.workspace, item, now=self.now_provider())
        except Exception:  # noqa: BLE001 - 课程镜像失败不影响 DDL 完成回执
            pass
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

    # -------------------------------------------- 待确认收件箱一键操作 ----
    def _pending_confirm_target(self, args: dict[str, Any]):
        """解析并预检收件箱动作目标；失败时返回可直接回传的四元组。"""
        raw_id = args.get("id")
        if raw_id in (None, ""):
            raw_id = args.get("ddl_id")
        try:
            target = int(str(raw_id).strip().lstrip("#＃"))
        except (TypeError, ValueError):
            return None, None, (False, "DDL 编号必须是整数：%r" % (raw_id,), {
                "code": "bad_argv"}, {
                "code": "bad_argv", "message": "bad id"})
        before = self._ddl_snapshot(target)
        if before is None:
            message = "未找到 DDL #%d。" % target
            return None, None, (False, message, {
                "code": "not_found", "id": target}, {
                "code": "not_found", "message": message})
        status = str(before.get("status") or "").lower()
        if status != "pending_confirm":
            message = ("DDL #%d 当前状态为 %s，不是 pending_confirm（待确认），"
                       "无法执行该操作。" % (target, status or "(空)"))
            return None, None, (False, message, {
                "code": "not_pending_confirm", "id": target,
                "status": status}, {
                "code": "not_pending_confirm", "message": message})
        return target, before, None

    def _ddl_confirm_pending(self, args: dict[str, Any]
                             ) -> tuple[bool, str, dict[str, Any],
                                        dict[str, str] | None]:
        """pending_confirm → pending；可选 due/start_at 改时间，写前备份可撤销。"""
        target, before, failure = self._pending_confirm_target(args)
        if failure is not None:
            return failure
        fields = {key: str(args.get(key) or "").strip() for key in (
            "due", "start_at", "time_precision") if args.get(key) not in (None, "")}
        backup = assistant_state.backup_snapshot(
            self.workspace.root, kind="ddls", filename="ddls.json",
            action="ddl_confirm_pending")
        item = confirm_pending_ddl(
            self.workspace.root / "ddls.json", target,
            due=fields.get("due", ""), start_at=fields.get("start_at", ""),
            time_precision=fields.get("time_precision", ""),
            now=self.now_provider())
        try:
            course_archive.sync_course_after_ddl_update(
                self.workspace, item, now=self.now_provider())
        except Exception:  # noqa: BLE001 - 课程镜像失败不得回滚 DDL 写入
            pass
        self._notify("ddl.updated", item)
        diff = self._ddl_diff_lines(before, dict(fields, status="pending"), item)
        window = self._ddl_window_phrase(item)
        suffix = (" · " + window) if window else ""
        diff_text = ("；" + "；".join(diff)) if diff else ""
        message = (f"已确认 DDL #{item['id']}：{item['title']}"
                   f"（pending_confirm → pending）{suffix}{diff_text}")
        assistant_state.record_undo(
            self.workspace.root, kind="ddls", action="ddl_confirm_pending",
            backup_name=backup["name"], target="ddls.json", summary=message)
        return True, message, {
            "item": self._ddl_view(item), "diff": diff,
            "backup": backup["name"],
            "diff_summary": {
                "before": before or {},
                "after": {"id": item["id"], "title": item.get("title", ""),
                          "due": item.get("due", ""),
                          "status": item.get("status", "")},
                "diff": diff,
            }}, None

    def _ddl_ignore_pending(self, args: dict[str, Any]
                            ) -> tuple[bool, str, dict[str, Any],
                                       dict[str, str] | None]:
        """pending_confirm → ignored（与 dropped 同属终态），写前备份可撤销。"""
        target, before, failure = self._pending_confirm_target(args)
        if failure is not None:
            return failure
        backup = assistant_state.backup_snapshot(
            self.workspace.root, kind="ddls", filename="ddls.json",
            action="ddl_ignore_pending")
        item = ignore_pending_ddl(self.workspace.root / "ddls.json", target)
        self._notify("ddl.updated", item)
        diff = self._ddl_diff_lines(before, {"status": "ignored"}, item)
        diff_text = ("；" + "；".join(diff)) if diff else ""
        message = (f"已忽略 DDL #{item['id']}：{item['title']}"
                   f"（pending_confirm → ignored，不再提醒）{diff_text}")
        assistant_state.record_undo(
            self.workspace.root, kind="ddls", action="ddl_ignore_pending",
            backup_name=backup["name"], target="ddls.json", summary=message)
        return True, message, {
            "item": self._ddl_view(item), "diff": diff,
            "backup": backup["name"],
            "diff_summary": {
                "before": before or {},
                "after": {"id": item["id"], "status": "ignored"},
                "diff": diff,
            }}, None
