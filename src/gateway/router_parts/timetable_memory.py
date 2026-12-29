# -*- coding: utf-8 -*-
"""课表查询/增删改、长期记忆与通知广播动作 Mixin。"""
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
    WRITE_ACTIONS,
    _INDEX_CMD_RE,
    _MULTI_INDEX_AMBIGUOUS_RE,
    _norm_word,
    _read_json,
    _split_args,
)


def timetable_weekday_label(value: Any) -> str:
    labels = {1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五", 6: "周六", 7: "周日"}
    try:
        day = int(value)
    except (TypeError, ValueError):
        return f"周{value}"
    return labels.get(day, f"周{day}")


class TimetableMemoryMixin:
    def _memory_note_add(self, args: dict[str, Any]
                         ) -> tuple[bool, str, dict[str, Any],
                                    dict[str, str] | None]:
        added = assistant_state.append_assistant_memory_md(
            self.workspace.root, str(args.get("text") or ""))
        return True, "已记住：%s" % added["line"], {
            "item": {"line": added["line"]},
            "path": added["path"]}, None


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
        weekday = timetable_weekday_label(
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
                timetable_weekday_label(before.get("weekday")),
                timetable_weekday_label(after.get("weekday"))))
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
