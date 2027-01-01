# -*- coding: utf-8 -*-
"""工作台总览、考试摘要、学期视图与宿主动作分发。"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from ...common import course_archive
from ...common import exams as exam_catalog
from ...common import review_modes as review_mode_rules
from ...common import semesters as semester_registry
from ...common.workspace import Workspace, request_read_cache, write_sessions_index
from ...contracts.models import ContractError, load_watch_events
from ...notifier import channels as notifier_channels
from ...notifier.queue import load_queue, pending_confirms
from ...onboarding import demo_status
from ...planner import (
    PlannerError,
    add_ddl,
    bucketize,
    complete_ddl,
    confirm_pending_ddl,
    ignore_pending_ddl,
    list_ddls,
    build_brief,
    reopen_ddl,
    update_ddl,
)
from ...watchers import run_watch
from .common import (
    STUDY_ACTIONS,
    WebError,
    _filter_ddl_buckets,
    _read_json,
    resolve_stamp,
    semester_context,
)
from .spaces import set_material_status, spaces_view


# ------------------------------------------------------------------ 概览 ----
def _exam_review_summary(workspace: Workspace, slug: str, mode: str
                         ) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """返回 (轻量复习摘要, 快捷入口)。只读课程目录里的报表文件，不依赖插件内核。"""
    paths = workspace.paths(slug)
    index = _read_json(paths["bricks_index"], {})
    sprint = None
    for lecture in (index.get("lectures") if isinstance(index, dict) else []) or []:
        if not isinstance(lecture, dict):
            continue
        stem = str(lecture.get("lecture_stem") or "")
        title = str(lecture.get("title") or "")
        if lecture.get("source_id") == "sprint" or "冲刺极简卡" in stem \
                or "期末冲刺" in title:
            brick_ids = [str(item.get("brick_id") or "")
                         for item in (lecture.get("bricks") or [])
                         if isinstance(item, dict) and item.get("brick_id")]
            total = len(brick_ids) or int(lecture.get("brick_count") or 0)
            mastery = _read_json(paths["mastery"], {})
            records = mastery.get("bricks") if isinstance(mastery, dict) else {}
            records = records if isinstance(records, dict) else {}
            counts = {"red": 0, "yellow": 0, "green": 0, "unrated": 0}
            for brick_id in brick_ids:
                record = records.get(brick_id)
                status = str(record.get("status") or "").strip().lower() \
                    if isinstance(record, dict) else ""
                counts[status if status in ("red", "yellow", "green")
                       else "unrated"] += 1
            if total > len(brick_ids):
                counts["unrated"] += total - len(brick_ids)
            sprint = {"total": total,
                      "graded": counts["red"] + counts["yellow"] + counts["green"],
                      **counts}
            break

    core_questions = None
    bank = _read_json(paths["question_bank"], {})
    questions = bank.get("questions") if isinstance(bank, dict) else bank
    if isinstance(questions, list):
        rows = [item for item in questions if isinstance(item, dict)]
        if any(str(item.get("exam_scope") or "").strip() for item in rows):
            core_questions = {
                "core": sum(1 for item in rows
                            if str(item.get("exam_scope") or "").strip().lower() == "core"),
                "total": len(rows),
            }

    review: dict[str, Any] | None = None
    if sprint and sprint["total"] > 0:
        review = {"kind": "sprint", **sprint}
    elif core_questions and core_questions["core"] > 0:
        review = {"kind": "core_bank", **core_questions}
    elif mode == "coding":
        review = {"kind": "coding"}

    compendiums_dir = workspace.course_dir(slug) / "compendiums"
    has_sprint_pdf = False
    if compendiums_dir.is_dir():
        has_sprint_pdf = any(
            path.is_file() and path.suffix.lower() == ".pdf"
            and "sprint" in path.name.lower()
            for path in compendiums_dir.iterdir())

    links: list[dict[str, str]] = []
    if has_sprint_pdf:
        links.append({"type": "pdf", "label": "冲刺 PDF"})
    if sprint or core_questions is not None or mode in ("written", "memorization"):
        links.append({"type": "recall", "label": "Recall"})
    if core_questions is not None or mode == "coding":
        links.append({"type": "mock", "label": "模考"})
    return review, links


def exam_rows(workspace: Workspace, *, now: datetime | None = None,
              include_archived: bool = False) -> list[dict[str, Any]]:
    """当前学期考试清单：ddls 考试事件 > sprint_summary > course_meta，按日期+时段升序。"""
    rows = exam_catalog.collect_exam_catalog(
        workspace, now=now, include_archived=include_archived)
    for row in rows:
        review, links = _exam_review_summary(workspace, row["slug"],
                                             row["review_mode"])
        row["review"] = review
        row["links"] = links
    return rows


def overview(workspace: Workspace, registry=None, *,
             now: datetime | None = None,
             _spaces_payload: dict[str, Any] | None = None) -> dict[str, Any]:
    with request_read_cache():
        return _overview_impl(
            workspace, registry=registry, now=now,
            _spaces_payload=_spaces_payload)


def _overview_impl(workspace: Workspace, registry=None, *,
                   now: datetime | None = None,
                   _spaces_payload: dict[str, Any] | None = None
                   ) -> dict[str, Any]:
    now = now or datetime.now()
    rows = (_spaces_payload if _spaces_payload is not None
            else spaces_view(workspace, None))["spaces"]
    archive_states = course_archive.resolve_course_states(workspace, now=now)
    spaces = []
    material_total = 0
    for row in rows:
        material_total += len(row["items"])
        info = archive_states.get(str(row.get("slug") or "")) or {}
        entry = {
            "slug": row["slug"],
            "name": row["name"],
            "category": row["category"],
            "category_label": row["category_label"],
            "domain": row["domain"],
            "semester": row["semester"],
            "items": len(row["items"]),
            "notes": len(row["lectures"]),
            "archived": bool(info.get("archived")),
            "archive_state": str(info.get("state") or "active"),
            "archive_reason": str(info.get("archive_reason") or ""),
            "auto_archived": bool(info.get("auto_archived")),
            "review_active": bool(info.get("review_active")),
            "evergreen": bool(info.get("evergreen")),
            "parent_course": info.get("parent_course"),
            "inherited_from": str(info.get("inherited_from") or ""),
        }
        spaces.append(entry)
    buckets = _filter_ddl_buckets(
        workspace, bucketize(workspace.root / "ddls.json", now))
    events_path = workspace.root / "watch_events.json"
    events = 0
    if events_path.is_file():
        try:
            events = len(load_watch_events(events_path))
        except ContractError:
            events = 0
    queue = load_queue(workspace.root)["items"]
    pending_action = _read_json(
        workspace.root / "state" / "pending_actions.json", {}).get("pending")
    payload = {
        "ok": True,
        "workspace": {
            "name": str(workspace.workspace.get("workspace_name")
                        or workspace.root.name),
        },
        "semester": semester_context(workspace),
        "spaces": spaces,
        "courses": [{"slug": row["slug"], "name": row["name"]}
                    for row in spaces],
        "totals": {"spaces": len(spaces), "materials": material_total,
                   "bricks": 0, "red": 0, "yellow": 0, "green": 0,
                   "unrated": 0},
        "ddls": {
            "overdue": len(buckets["overdue"]),
            "within_24h": len(buckets["within_24h"]),
            "within_7d": len(buckets["within_7d"]),
        },
        "exams": exam_rows(workspace, now=now),
        "archived_exams_count": sum(
            1 for row in exam_rows(workspace, now=now, include_archived=True)
            if row.get("archived")),
        "events": events,
        "notify": {
            "queued": sum(1 for item in queue if item.get("status") == "queued"),
            "pending": sum(1 for item in queue if item.get("status") == "pending"),
            "sent": sum(1 for item in queue if item.get("status") == "sent"),
            "confirms": len(pending_confirms(workspace.root)),
        },
        "gateway_pending": bool(pending_action),
        "demo": demo_status(workspace),
        "plugins": registry.describe() if registry is not None
        else {"plugins": [], "nav_tabs": []},
        "widgets": registry.widgets(workspace) if registry is not None else [],
        "generated_at": resolve_stamp(now),
    }
    if registry is not None:
        extension = registry.overview_extension(workspace)
        if isinstance(extension.get("courses"), list):
            payload["courses"] = extension["courses"]
        if isinstance(extension.get("totals"), dict):
            payload["totals"].update(extension["totals"])
        if isinstance(extension.get("study"), dict):
            payload["study"] = extension["study"]
    return payload


# ------------------------------------------------------------------ 动作 ----
def run_action(workspace: Workspace, action: str,
               args: dict[str, Any] | None = None, registry=None
               ) -> dict[str, Any]:
    args = args if isinstance(args, dict) else {}
    action = str(action or "").strip()

    def require_course():
        slug = str(args.get("course") or "").strip()
        if not slug:
            raise WebError("缺少 course 参数。")
        return workspace.binding(slug)

    def notify(event: str, item: dict[str, Any]) -> None:
        if registry is None:
            return
        try:
            registry.notify_event(event, {
                "id": item.get("id"), "title": item.get("title"),
                "due": item.get("due"), "start_at": item.get("start_at"),
                "course": item.get("course"),
            })
        except Exception:  # noqa: BLE001 - 广播失败不得回滚写入
            pass

    if action == "material.status":
        binding = require_course()
        return set_material_status(
            workspace, binding.course_slug,
            str(args.get("root") or "materials"),
            str(args.get("path") or ""),
            str(args.get("status") or ""),
            str(args.get("source_id") or ""))
    if action == "ddl.add":
        note = (str(args.get("note")) if args.get("note") is not None
                else str(args.get("notes") or ""))
        source_ref = args.get("source_ref")
        item = add_ddl(
            workspace.root / "ddls.json",
            course=str(args.get("course") or ""),
            title=str(args.get("title") or ""),
            due=str(args.get("due") or ""),
            start_at=str(args.get("start_at") or ""),
            kind=str(args.get("kind") or ""),
            place=str(args.get("place") or ""),
            location=str(args.get("location") or ""),
            note=note,
            repeat=str(args.get("repeat") or ""),
            priority=str(args.get("priority") or ""),
            semester=str(args.get("semester")
                         or workspace.semester_id or ""),
            source_label=str(args.get("source_label") or "web"),
            due_confirmed=(bool(args["due_confirmed"])
                           if "due_confirmed" in args
                           and args["due_confirmed"] is not None else None),
            raw_time_phrase=str(args.get("raw_time_phrase") or ""),
            source_ref=source_ref if isinstance(source_ref, dict) else None)
        notify("ddl.added", item)
        return {"ok": True, "item": item}
    if action == "ddl.get":
        raw_id = args.get("id") if args.get("id") not in (None, "") \
            else args.get("ddl_id")
        try:
            target = int(str(raw_id).strip().lstrip("#＃"))
        except (TypeError, ValueError):
            raise WebError("ddl.get 需要整数 id。") from None
        from ...planner.ddl import load_items
        rows = [item.to_dict() for item in load_items(
            workspace.root / "ddls.json")]
        item = next((row for row in rows
                     if int(row.get("id") or 0) == target), None)
        if item is None:
            raise WebError(f"未找到 DDL #{target}。")
        view = dict(item)
        view["end_at"] = str(item.get("due") or "")
        view["notes"] = str(item.get("note") or "")
        view["location"] = (str(item.get("location") or "").strip()
                            or str(item.get("place") or "").strip())
        return {"ok": True, "item": view, **view}
    if action == "ddl.update":
        fields = {key: args[key] for key in (
            "course", "title", "due", "start_at", "status", "kind", "place",
            "location", "link", "note", "source_label", "time_precision",
            "repeat", "priority", "due_confirmed", "confirmed_at",
            "raw_time_phrase", "source_ref")
            if key in args and args[key] is not None}
        if "note" not in fields and "notes" in args \
                and args["notes"] is not None:
            fields["note"] = args["notes"]
        if not fields:
            raise WebError("没有可更新的字段。")
        item = update_ddl(workspace.root / "ddls.json", args.get("id"),
                          **fields)
        notify("ddl.updated", item)
        return {"ok": True, "item": item}
    if action == "ddl.complete":
        item = complete_ddl(workspace.root / "ddls.json", args.get("id"),
                            by="web")
        notify("ddl.completed", item)
        return {"ok": True, "item": item}
    if action in ("ddl.reopen", "ddl.uncomplete"):
        item = reopen_ddl(workspace.root / "ddls.json", args.get("id"),
                          remove_next_id=args.get("next_id"))
        notify("ddl.updated", item)
        return {"ok": True, "item": item}
    if action in ("ddl.confirm_pending", "ddl.ignore_pending"):
        # 收件箱一键确认/忽略：仅 pending_confirm 可操作；写前备份，可 undo_last。
        from ...gateway import assistant_state
        raw_id = args.get("id") if args.get("id") not in (None, "") \
            else args.get("ddl_id")
        try:
            target = int(str(raw_id).strip().lstrip("#＃"))
        except (TypeError, ValueError):
            raise WebError("该动作需要整数 id。") from None
        from ...planner.ddl import load_items
        rows = [item.to_dict() for item in load_items(
            workspace.root / "ddls.json")]
        before = next((row for row in rows
                       if int(row.get("id") or 0) == target), None)
        if before is None:
            raise WebError(f"未找到 DDL #{target}。")
        status = str(before.get("status") or "").lower()
        if status != "pending_confirm":
            raise WebError(
                f"DDL #{target} 当前状态为 {status or '(空)'}，"
                "不是 pending_confirm（待确认），无法执行该操作。")
        backup = assistant_state.backup_snapshot(
            workspace.root, kind="ddls", filename="ddls.json", action=action)
        if action == "ddl.confirm_pending":
            item = confirm_pending_ddl(
                workspace.root / "ddls.json", target,
                due=str(args.get("due") or ""),
                start_at=str(args.get("start_at") or ""),
                time_precision=str(args.get("time_precision") or ""))
            message = f"已确认待办：{item.get('title') or ''}"
        else:
            item = ignore_pending_ddl(workspace.root / "ddls.json", target)
            message = f"已忽略：{item.get('title') or ''}"
        assistant_state.record_undo(
            workspace.root, kind="ddls", action=action,
            backup_name=backup["name"], target="ddls.json", summary=message)
        notify("ddl.updated", item)
        return {"ok": True, "item": item, "message": message,
                "backup": backup["name"]}
    if action in ("course.complete", "course.archive",
                  "exam.archive", "exam.complete"):
        ref = args.get("course") or args.get("slug") or ""
        result = course_archive.set_course_archive(
            workspace, ref, "complete" if action.endswith(("complete",)) or
            action == "course.complete" else "archive",
            by="web")
        notify("course.archived", {"id": result.get("course"),
                                   "title": result.get("name"),
                                   "course": result.get("course")})
        return result
    if action in ("course.reactivate", "exam.reactivate",
                  "course.restore_review"):
        ref = args.get("course") or args.get("slug") or ""
        result = course_archive.set_course_archive(
            workspace, ref, "reactivate", by="web")
        notify("course.reactivated", {"id": result.get("course"),
                                      "title": result.get("name"),
                                      "course": result.get("course")})
        return result
    if action in ("course.evergreen", "exam.evergreen"):
        ref = args.get("course") or args.get("slug") or ""
        evergreen = args.get("evergreen")
        result = course_archive.set_course_archive(
            workspace, ref, "evergreen",
            evergreen=bool(evergreen) if isinstance(evergreen, bool) else None,
            by="web")
        notify("course.updated", {"id": result.get("course"),
                                  "title": result.get("name"),
                                  "course": result.get("course")})
        return result
    if action == "brief.build":
        return build_brief(workspace.root)
    if action == "watchers.run":
        return run_watch(
            workspace.root, targets=args.get("targets") or None,
            force=bool(args.get("force")),
            dry_run=bool(args.get("dry_run", True)))
    if action == "notifier.flush":
        return notifier_channels.flush(
            workspace.root, workspace, channel=args.get("channel") or None,
            limit=int(args.get("limit") or 10),
            dry_run=bool(args.get("dry_run", True)))
    if action == "sessions.refresh":
        binding = require_course()
        path, payload = write_sessions_index(workspace, binding.course_slug)
        return {"ok": True, "path": str(path),
                "counts": payload.get("counts", {})}

    if registry is not None:
        plugin_actions = registry.actions()
        handler = plugin_actions.get(action)
        if handler is not None:
            return handler(workspace, args)
    if action in STUDY_ACTIONS:
        raise WebError("该动作属于尚未启用的学习插件（Study Pack）；"
                       "请在右上角「插件中心」启用后重试。")
    raise WebError(f"不支持的控制台动作：{action}")


# ------------------------------------------------------------ 学期与检索 ----
def semesters_view(workspace: Workspace) -> dict[str, Any]:
    payload = workspace.semester_view()
    for entry in payload.get("semesters") or []:
        entry["course_count"] = len(workspace.courses_for(entry["id"]))
    payload["ok"] = True
    return payload
