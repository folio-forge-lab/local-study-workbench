# -*- coding: utf-8 -*-
"""工作区状态总览、知识砖、模拟考与课程归档动作 Mixin。"""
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


class StatusStudyMixin:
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
        archive_states = course_archive.resolve_course_states(
            self.workspace, now=now)
        courses = []
        totals = {"bricks": 0, "red": 0, "yellow": 0, "green": 0,
                  "unrated": 0}
        for binding in self.workspace.courses:
            info = archive_states.get(binding.course_slug) or {}
            if info.get("archived"):
                continue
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
        archive_states = course_archive.resolve_course_states(
            self.workspace, now=now)
        courses = []
        lines = ["今日冲刺"]
        for binding in self.workspace.courses:
            info = archive_states.get(binding.course_slug) or {}
            if info.get("archived"):
                continue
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
        rows = list(self.workspace.courses)
        seen = {binding.course_slug for binding in rows}
        try:
            for binding in self.workspace.courses_for(
                    self.workspace.semester_id, include_archived=True):
                if binding.course_slug not in seen:
                    rows.append(binding)
                    seen.add(binding.course_slug)
        except Exception:  # noqa: BLE001 - 课程归档列表容错
            pass
        return [(binding, self.workspace.course_dir(binding.course_slug))
                for binding in rows]

    def _resolve_course(self, ref: Any):
        rows = self._course_rows()
        if not rows:
            raise ValueError("工作区没有注册课程。")
        text = str(ref or "").strip().casefold()
        if not text:
            active = [binding for binding, _dir in rows
                      if not bool(getattr(binding, "archived", False))]
            visible = active or [binding for binding, _dir in rows]
            if len(visible) == 1:
                return visible[0]
            raise ValueError("请指定课程：" + "、".join(
                binding.course_slug for binding in visible))
        norm = exam_catalog.normalize_course_key(ref)
        for binding, _course_dir in rows:
            if text in (binding.course_slug.casefold(),
                        binding.display_name.casefold()):
                return binding
            aliases = {
                exam_catalog.normalize_course_key(binding.course_slug),
                exam_catalog.normalize_course_key(binding.display_name),
                exam_catalog.normalize_course_key(
                    getattr(binding, "prefix", "")),
            }
            aliases.discard("")
            if norm and norm in aliases:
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


    def _exam_list(self, args: dict[str, Any]
                  ) -> tuple[bool, str, dict[str, Any], None]:
        include_archived = args.get("include_archived", False)
        if isinstance(include_archived, str):
            include_archived = include_archived.strip().lower() in (
                "1", "true", "yes", "on", "是")
        rows = exam_catalog.collect_exam_catalog(
            self.workspace, now=self.now_provider(),
            include_archived=bool(include_archived))
        upcoming = args.get("upcoming")
        if upcoming is True or str(upcoming).strip().lower() in ("1", "true", "yes"):
            rows = [row for row in rows if int(row.get("days_left") or 0) >= 0]
        lines = [f"考试清单（共 {len(rows)} 场，按日期+时段升序）："]
        if include_archived:
            lines.append("（含已归档/已过期/已考完科目）")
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
            tags = []
            if row.get("archived"):
                tags.append("已归档")
            if row.get("review_active"):
                tags.append("已重新激活复习")
            if row.get("evergreen"):
                tags.append("常青参考")
            tag_text = (" · " + "/".join(tags)) if tags else ""
            lines.append(
                f"- {row['name']}｜{row['date']} {time_text}｜{meta}｜{todo}"
                f"｜来源：{row.get('time_source_label') or '未知'}{tag_text}")
        if not rows:
            lines.append("（当前没有活跃的备考科目；已考完科目可在归档视图查看）")
        missing = [row["slug"] for row in rows if not row.get("in_todo")]
        summary = (f"汇总：已在待办 {len(rows) - len(missing)} 场，"
                   f"未在待办 {len(missing)} 场")
        summary += ("（" + "、".join(missing) + "）") if missing else "。"
        lines.append(summary)
        matched_ids = sorted({int(row.get("id") or 0) for row in rows
                              if int(row.get("id") or 0) > 0})
        return True, "\n".join(lines), {
            "total": len(rows),
            "include_archived": bool(include_archived),
            "in_todo_count": len(rows) - len(missing),
            "missing_todo": missing,
            "matched_ids": matched_ids,
            "exams": rows}, None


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
        norm = exam_catalog.normalize_course_key(ref)
        matches = []
        for binding in workspace.all_courses:
            keys = {str(binding.course_slug or "").casefold(),
                    str(binding.display_name or "").casefold(),
                    str(getattr(binding, "prefix", "") or "").casefold()}
            keys.discard("")
            key_norms = {exam_catalog.normalize_course_key(key)
                         for key in keys}
            key_norms.discard("")
            if needle in keys or (norm and norm in key_norms):
                matches.append(binding)
        if len(matches) == 1:
            return workspace, matches[0]
        if not matches:
            raise ValueError(f"未找到课程空间：{ref}")
        raise ValueError(
            f"「{ref}」匹配到多门课程，请使用 course_slug 指定。")

    def _course_soft_archive(self, args: dict[str, Any], action: str
                             ) -> tuple[bool, str, dict[str, Any], None]:
        ref = str(args.get("course") or args.get("slug")
                  or args.get("title") or "").strip()
        if not ref:
            return False, "请提供课程 slug 或名称。", {
                "code": "bad_argv"}, None
        _workspace, binding = self._find_course_any({"course": ref})
        action_tag = "course_" + str(action or "")
        courses_backup = assistant_state.backup_snapshot(
            self.workspace.root, kind="courses", filename="courses.json",
            action=action_tag)
        ddls_backup = assistant_state.backup_snapshot(
            self.workspace.root, kind="ddls", filename="ddls.json",
            action=action_tag)
        result = course_archive.set_course_archive(
            self.workspace, binding.course_slug, action,
            evergreen=args.get("evergreen")
            if isinstance(args.get("evergreen"), bool) else None,
            now=self.now_provider(), by="gateway")
        self.workspace = Workspace.open(
            self.workspace.root, semester=self.workspace.semester_id,
            include_archived=self.workspace.include_archived)
        name = result.get("name") or result.get("course")
        if action in ("complete", "archive"):
            message = ("已标记「%s」为已考完/归档：退出主动推送与默认活跃队列，"
                       "历史笔记/知识砖/错题完整保留；可用 course_reactivate 重新激活复习，"
                       "回复「撤销」可回滚本次修改。" % name)
        elif action in ("reactivate", "restore"):
            message = ("已重新激活「%s」的复习：已写入 review_active 显式标记，"
                       "不会被考试结束时间自动兜底再次隐藏；回复「撤销」可回滚本次修改。"
                       % name)
        else:
            message = ("已%s常青参考标签：%s；回复「撤销」可回滚本次修改。"
                       % ("设置" if result.get("evergreen") else "取消", name))
        assistant_state.record_undo(
            self.workspace.root, kind="courses", action=action_tag,
            backup_name=courses_backup["name"], target="courses.json",
            summary=message,
            extra=[{"kind": "ddls", "backup": ddls_backup["name"],
                    "target": "ddls.json"}])
        result["undo_backup"] = {
            "courses": courses_backup["name"],
            "ddls": ddls_backup["name"]}
        return True, message, result, None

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
