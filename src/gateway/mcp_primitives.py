# -*- coding: utf-8 -*-
"""通用 MCP 原语：原生工具循环（qodercn Agent SDK）复用的干净工具集。

只依赖标准库与工作台现有存储层（CommandRouter / planner / assistant_state /
exam_catalog / search_all），不依赖任何 SDK，也不含针对特定公告格式的正则。
每个 handler 都是 ``async def (args) -> {"content":[{"type":"text","text":...}]}``，
可直接套上 SDK 的 ``@tool`` + ``create_sdk_mcp_server``。

写操作（ddl_create / ddl_update / ddl_delete / memory_append）每次都会把
「旧值 → 新值」快照压入 ``state/assistant_undo_stack.json`` 并返回 undo_id，
``undo_last`` 可按 undo_id 或最近一次操作回滚；``ddl_delete`` 是软删除
（``status=deleted``），绝不物理删行。
"""
from __future__ import annotations

import json
import secrets
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ..common import exams as exam_catalog
from ..common.atomic import atomic_write_json
from ..common.locking import FileLock
from ..planner import list_ddls, update_ddl
from . import assistant as assistant_ops
from . import assistant_state
from . import tool_trace

UNDO_STACK_REL = Path("state") / "assistant_undo_stack.json"
UNDO_RETENTION = 50
HIDDEN_STATUSES = {"dropped", "cancelled", "archived", "deleted"}
MUTABLE_DDL_FIELDS = (
    "course", "title", "due", "start_at", "status", "kind", "place",
    "location", "link", "note", "source_label", "time_precision", "repeat",
    "completed_at", "completed_by", "priority", "semester",
)
FIELD_LABELS = {
    "course": "课程", "title": "标题", "due": "结束时间", "start_at": "开始时间",
    "status": "状态", "kind": "类型", "place": "地点", "location": "地点",
    "link": "链接", "note": "备注", "source_label": "来源", "time_precision": "时间精度",
    "repeat": "重复", "completed_at": "完成时间", "completed_by": "完成人",
    "priority": "优先级", "semester": "学期",
}


def _json_content(payload: Any, *, ok: bool | None = None) -> dict[str, Any]:
    is_error = False
    if ok is False:
        is_error = True
    elif ok is None and isinstance(payload, dict) and payload.get("ok") is False:
        is_error = True
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "is_error": is_error,
    }


def _int_id(value: Any) -> int | None:
    if value in (None, ""):
        return None
    text = str(value).strip().lstrip("#＃").strip()
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def _fmt(value: Any) -> str:
    text = str(value if value is not None else "").strip()
    return text if text else "(空)"


class WorkbenchPrimitives:
    """挂在一个 ``CommandRouter`` 上的工具实现（无 SDK 依赖）。"""

    def __init__(self, router: Any) -> None:
        self.router = router
        self.root = Path(router.workspace.root)
        self.trace_ctx: dict[str, Any] = {}
        # 原生运行时（worker）可在每轮开始前注入 trace_sink 收集记录，
        # 等拿到真实 model 后统一写盘；未注入时 _trace 直接落盘。
        self.trace_sink: Any = None
        self.trace_history: list[dict[str, Any]] = []
        self.last_trace: dict[str, Any] = {}
        self.session_id = "default"
        self.last_mail_draft: dict[str, Any] | None = None

    # ------------------------------------------------------------ undo 快照 ----
    def _undo_path(self) -> Path:
        return self.root / UNDO_STACK_REL

    def _load_undo(self) -> list[dict[str, Any]]:
        try:
            payload = json.loads(
                self._undo_path().read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return []
        stack = payload.get("stack") if isinstance(payload, dict) else None
        return [dict(item) for item in stack or [] if isinstance(item, dict)]

    def _save_undo(self, stack: list[dict[str, Any]]) -> None:
        path = self._undo_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, {
            "schema_version": "1.0",
            "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "stack": stack[-UNDO_RETENTION:],
        })

    def _push_undo(self, *, action: str, summary: str = "", ddl_id: int = 0,
                   before: Any = None, after: Any = None,
                   changed: list[str] | None = None) -> dict[str, Any]:
        path = self._undo_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "undo_id": "undo-" + secrets.token_hex(6),
            "action": action,
            "summary": str(summary or "")[:240],
            "ddl_id": int(ddl_id or 0),
            "changed": list(changed or []),
            "before": before,
            "after": after,
            "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        with FileLock(str(path) + ".lock", tag="assistant-undo", timeout=10.0):
            stack = self._load_undo()
            stack.append(record)
            self._save_undo(stack)
        return record

    # ---------------------------------------------------------------- trace ----
    def _trace(self, tool: str, args: dict[str, Any], *, status: str = "ok",
               error: str = "", result_count: int = 0,
               matched_ids: list[int] | None = None,
               write_tier: str = "read_only", undo_id: str = "") -> None:
        ctx = self.trace_ctx if isinstance(self.trace_ctx, dict) else {}
        started = ctx.get("started")
        latency = int((time.monotonic() - started) * 1000) \
            if isinstance(started, (int, float)) else 0
        record = {
            "turn_id": str(ctx.get("turn_id") or tool_trace.new_turn_id()),
            "entry": str(ctx.get("entry") or "web"),
            "user_query_preview": str(ctx.get("user_query_preview") or ""),
            "route": str(ctx.get("route") or "sdk"),
            "stage": str(ctx.get("stage") or "sdk"),
            "model": str(ctx.get("model") or ""),
            "fallback_used": bool(ctx.get("fallback_used")),
            "latency_ms": latency,
            "tool_name": tool,
            "sanitized_args": args,
            "result_count": int(result_count or 0),
            "matched_ids": list(matched_ids or []),
            "status": status,
            "error": error,
            "write_tier": write_tier,
            "undo_id": undo_id,
            "step_parse_error": "",
            "raw_mode": "sdk_mcp",
        }
        self.last_trace = record
        self.trace_history.append(record)
        sink = self.trace_sink
        if callable(sink):
            try:
                sink(record)
            except Exception:  # noqa: BLE001 - trace 失败不影响工具结果
                pass
        else:
            tool_trace.append_trace(self.root, record)

    # ------------------------------------------------------------ DDL 查询 ----
    def _all_ddls(self) -> list[dict[str, Any]]:
        try:
            return list_ddls(self.root / "ddls.json", bucket="all",
                             now=self.router.now_provider())
        except Exception:  # noqa: BLE001 - 读失败按空列表
            return []

    def _find_ddl(self, ddl_id: Any) -> dict[str, Any] | None:
        target = _int_id(ddl_id)
        if target is None:
            return None
        return next((row for row in self._all_ddls()
                     if int(row.get("id") or 0) == target), None)

    @staticmethod
    def _full_view(row: dict[str, Any]) -> dict[str, Any]:
        """完整视图：所有元数据 + 不截断的原文 source_excerpt。"""
        out = dict(row or {})
        note = str(out.get("note") or "")
        summary = str(out.get("summary") or "")
        quote = str(out.get("quote") or "")
        out["location"] = (str(out.get("location") or "").strip()
                           or str(out.get("place") or "").strip())
        out["end_at"] = str(out.get("due") or "")
        out["notes"] = note
        out["source_excerpt"] = note or summary or quote
        return out

    async def ddl_list(self, args: dict[str, Any]) -> dict[str, Any]:
        args = args if isinstance(args, dict) else {}
        status_raw = str(args.get("status") or "").strip().lower()
        include_dropped = bool(args.get("include_dropped"))
        items = self._all_ddls()
        if status_raw:
            alias = {
                "pending": "pending", "open": "pending", "todo": "pending",
                "completed": "completed", "done": "completed",
                "dropped": "dropped", "deleted": "deleted",
                "cancelled": "cancelled", "archived": "archived", "all": "all",
            }
            status = alias.get(status_raw)
            if status is None:
                self._trace("ddl_list", {"status": status_raw[:20]},
                            status="error", error="bad status")
                return _json_content({
                    "ok": False,
                    "error": "不支持的 status：%r（可选 pending/completed/dropped/deleted/all）"
                             % status_raw})
            if status != "all":
                items = [row for row in items
                         if str(row.get("status") or "").lower() == status]
        elif not include_dropped:
            items = [row for row in items
                     if str(row.get("status") or "").lower() not in HIDDEN_STATUSES]
        course = str(args.get("course") or "").strip()
        if course:
            key = exam_catalog.normalize_course_key(course)
            if key:
                items = [row for row in items
                         if key in exam_catalog.normalize_course_key(row.get("course"))
                         or exam_catalog.normalize_course_key(row.get("course")) in key]
            else:
                items = [row for row in items if course in str(row.get("course") or "")]
        kind = str(args.get("kind") or "").strip().lower()
        if kind:
            if kind in ("exam", "考试"):
                items = [row for row in items if exam_catalog.is_exam_ddl(row)]
            elif kind in ("event", "活动"):
                items = [row for row in items
                         if str(row.get("kind") or "").casefold() == "event"]
            else:
                items = [row for row in items
                         if str(row.get("kind") or "").casefold() == kind]
        query = str(args.get("query") or "").strip().casefold()
        if query:
            items = [row for row in items
                     if query in " ".join(str(row.get(k) or "") for k in (
                         "title", "course", "note", "summary", "location",
                         "place", "source_label", "link", "quote")).casefold()]
        items.sort(key=lambda row: (
            0 if str(row.get("status") or "") == "pending" else 1,
            str(row.get("start_at") or row.get("due") or "9999"),
            int(row.get("id") or 0)))
        try:
            limit = max(1, min(int(args.get("limit") or 100), 200))
        except (TypeError, ValueError):
            limit = 100
        total = len(items)
        rows: list[dict[str, Any]] = []
        for row in items[:limit]:
            view = self._full_view(row)
            item = {key: view.get(key) for key in (
                "id", "course", "kind", "status", "title", "start_at", "due",
                "time_precision", "location", "place", "source_label")}
            preview = str(view.get("source_excerpt") or "").strip()
            if preview:
                item["source_preview"] = preview[:160] + ("…" if len(preview) > 160 else "")
            rows.append(item)
        self._trace("ddl_list", {
            "status": status_raw, "kind": kind, "course": course[:40],
            "query": query[:60], "include_dropped": include_dropped},
            result_count=len(rows),
            matched_ids=[int(r.get("id") or 0) for r in rows[:50]])
        return _json_content({
            "ok": True, "total": total, "returned": len(rows),
            "has_more": total > len(rows), "items": rows})

    async def ddl_get(self, args: dict[str, Any]) -> dict[str, Any]:
        target = _int_id((args or {}).get("id"))
        if target is None:
            self._trace("ddl_get", {"id": str((args or {}).get("id"))[:20]},
                        status="error", error="bad id")
            return _json_content({
                "ok": False, "error": "id 必须是整数编号（如 70 或 #70）"})
        row = self._find_ddl(target)
        if row is None:
            self._trace("ddl_get", {"id": target}, status="error",
                        error="not_found")
            return _json_content({"ok": False, "error": "未找到 DDL #%d" % target})
        view = self._full_view(row)
        self._trace("ddl_get", {"id": target}, result_count=1,
                    matched_ids=[target])
        return _json_content({"ok": True, **view})

    # ------------------------------------------------------------ DDL 写入 ----
    async def ddl_create(self, args: dict[str, Any]) -> dict[str, Any]:
        args = args if isinstance(args, dict) else {}
        title = str(args.get("title") or "").strip()
        due = str(args.get("due") or "").strip()
        if not title or not due:
            self._trace("ddl_create", {"title": title[:40]}, status="error",
                        error="missing title/due", write_tier="write")
            return _json_content({
                "ok": False, "error": "ddl_create 需要 title 与 due"})
        payload_args = {key: args.get(key) for key in (
            "course", "title", "due", "start_at", "kind", "place", "location",
            "link", "note", "time_precision", "repeat", "summary", "category")
            if args.get(key) not in (None, "")}
        payload_args.setdefault("source_label", "assistant")
        ok, message, result, _error = self.router._execute(
            "ddl_add", payload_args)
        if not ok:
            self._trace("ddl_create", {"title": title[:40],
                                       "course": str(args.get("course") or "")[:40]},
                        status="error", error=message[:160], write_tier="write")
            return _json_content({"ok": False, "error": message})
        result = result if isinstance(result, dict) else {}
        skipped = bool(result.get("skipped"))
        item = result.get("item") or {}
        new_id = _int_id(item.get("id"))
        after = self._find_ddl(new_id) if new_id is not None else None
        after = after or item
        changes: list[dict[str, Any]] = []
        diff_lines: list[str] = []
        record = None
        if not skipped and after:
            for key in ("course", "kind", "title", "start_at", "due",
                        "time_precision", "location", "place", "note", "link",
                        "repeat", "status"):
                value = after.get(key)
                if value in (None, ""):
                    continue
                changes.append({"field": key, "before": None, "after": value})
                diff_lines.append("%s：%s → %s" % (
                    FIELD_LABELS.get(key, key), "(空)", _fmt(value)))
            record = self._push_undo(
                action="ddl_create",
                summary="新增 DDL #%s %s" % (after.get("id"), after.get("title") or ""),
                ddl_id=int(after.get("id") or 0),
                before=None, after=self._full_view(after),
                changed=[c["field"] for c in changes])
        undo_id = str((record or {}).get("undo_id") or "")
        self._trace("ddl_create", {
            "course": str(args.get("course") or "")[:40],
            "kind": str(args.get("kind") or "")[:20],
            "title": title[:40]}, result_count=0 if skipped else 1,
            matched_ids=[int(after.get("id") or 0)] if after.get("id") else [],
            write_tier="write", undo_id=undo_id)
        return _json_content({
            "ok": True, "skipped": skipped, "message": message,
            "id": after.get("id"), "undo_id": undo_id, "changes": changes,
            "diff": diff_lines,
            "item": self._full_view(after) if after else {}})

    async def ddl_update(self, args: dict[str, Any]) -> dict[str, Any]:
        args = args if isinstance(args, dict) else {}
        target = _int_id(args.get("id"))
        fields = args.get("fields") if isinstance(args.get("fields"), dict) else None
        if fields is None:
            fields = {key: value for key, value in args.items()
                      if key not in ("id", "ddl_id") and value is not None}
        fields = {key: value for key, value in fields.items()
                  if key in MUTABLE_DDL_FIELDS and value is not None}
        if target is None:
            self._trace("ddl_update", {"id": str(args.get("id"))[:20]},
                        status="error", error="bad id", write_tier="write")
            return _json_content({"ok": False, "error": "id 必须是整数编号"})
        if not fields:
            self._trace("ddl_update", {"id": target}, status="error",
                        error="empty fields", write_tier="write")
            return _json_content({
                "ok": False,
                "error": "没有可更新的字段（可用：%s）" % ", ".join(MUTABLE_DDL_FIELDS)})
        before = self._find_ddl(target)
        if before is None:
            self._trace("ddl_update", {"id": target}, status="error",
                        error="not_found", write_tier="write")
            return _json_content({"ok": False, "error": "未找到 DDL #%d" % target})
        ok, message, result, _error = self.router._execute(
            "ddl_update", {"id": target, **fields})
        if not ok:
            self._trace("ddl_update", {"id": target, "fields": sorted(fields)},
                        status="error", error=message[:160], write_tier="write")
            return _json_content({"ok": False, "error": message})
        after = self._find_ddl(target) or (
            result.get("item") if isinstance(result, dict) else {}) or {}
        changes: list[dict[str, Any]] = []
        diff_lines: list[str] = []
        for key in MUTABLE_DDL_FIELDS:
            old_val = before.get(key)
            new_val = after.get(key)
            if str(old_val if old_val is not None else "").strip() == \
                    str(new_val if new_val is not None else "").strip():
                continue
            changes.append({"field": key, "before": old_val, "after": new_val})
            diff_lines.append("%s：%s → %s" % (
                FIELD_LABELS.get(key, key), _fmt(old_val), _fmt(new_val)))
        record = self._push_undo(
            action="ddl_update",
            summary="修改 DDL #%d：%s" % (
                target, "；".join(diff_lines)[:160] or "字段更新"),
            ddl_id=target, before=self._full_view(before),
            after=self._full_view(after),
            changed=[c["field"] for c in changes])
        undo_id = str(record.get("undo_id") or "")
        self._trace("ddl_update", {"id": target, "fields": sorted(fields)},
                    result_count=1, matched_ids=[target],
                    write_tier="write", undo_id=undo_id)
        return _json_content({
            "ok": True, "message": message, "id": target, "undo_id": undo_id,
            "changes": changes, "diff": diff_lines,
            "item": self._full_view(after)})

    async def ddl_delete(self, args: dict[str, Any]) -> dict[str, Any]:
        target = _int_id((args or {}).get("id"))
        if target is None:
            self._trace("ddl_delete", {"id": str((args or {}).get("id"))[:20]},
                        status="error", error="bad id", write_tier="write")
            return _json_content({"ok": False, "error": "id 必须是整数编号"})
        before = self._find_ddl(target)
        if before is None:
            self._trace("ddl_delete", {"id": target}, status="error",
                        error="not_found", write_tier="write")
            return _json_content({"ok": False, "error": "未找到 DDL #%d" % target})
        if str(before.get("status") or "").lower() == "deleted":
            self._trace("ddl_delete", {"id": target}, result_count=1,
                        matched_ids=[target], write_tier="write")
            return _json_content({
                "ok": True, "noop": True,
                "message": "DDL #%d 已是 deleted（软删除）" % target,
                "id": target, "undo_id": "", "changes": [], "diff": [],
                "item": self._full_view(before)})
        try:
            item = update_ddl(self.root / "ddls.json", target, status="deleted")
            updated = self._find_ddl(target) or item
            self.router._notify("ddl.deleted", updated)
        except Exception as exc:  # noqa: BLE001
            self._trace("ddl_delete", {"id": target}, status="error",
                        error=str(exc)[:160], write_tier="write")
            return _json_content({"ok": False, "error": "软删除失败：%s" % exc})
        after = self._find_ddl(target) or updated
        changes = [{"field": "status", "before": before.get("status"),
                    "after": "deleted"}]
        diff_lines = ["状态：%s → deleted" % _fmt(before.get("status"))]
        record = self._push_undo(
            action="ddl_delete",
            summary="软删除 DDL #%d %s" % (target, before.get("title") or ""),
            ddl_id=target, before=self._full_view(before),
            after=self._full_view(after), changed=["status"])
        undo_id = str(record.get("undo_id") or "")
        self._trace("ddl_delete", {"id": target}, result_count=1,
                    matched_ids=[target], write_tier="write", undo_id=undo_id)
        return _json_content({
            "ok": True,
            "message": "已软删除 DDL #%d（status=deleted，可 undo_last 恢复）" % target,
            "id": target, "undo_id": undo_id, "changes": changes,
            "diff": diff_lines, "item": self._full_view(after)})

    async def undo_last(self, args: dict[str, Any]) -> dict[str, Any]:
        undo_id = str((args or {}).get("undo_id") or "").strip()
        path = self._undo_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        record: dict[str, Any] | None = None
        with FileLock(str(path) + ".lock", tag="assistant-undo", timeout=10.0):
            stack = self._load_undo()
            if undo_id:
                for index in range(len(stack) - 1, -1, -1):
                    if str(stack[index].get("undo_id") or "") == undo_id:
                        record = stack.pop(index)
                        break
            elif stack:
                record = stack.pop()
            if record is not None:
                self._save_undo(stack)
        if record is None:
            self._trace("undo_last", {"undo_id": undo_id[:40]}, status="error",
                        error="no snapshot", write_tier="undo")
            return _json_content({
                "ok": False,
                "error": ("未找到 undo_id=%s 的快照" % undo_id) if undo_id
                         else "没有可回滚的写操作快照"})
        action = str(record.get("action") or "")
        before = record.get("before") if isinstance(record.get("before"), dict) else {}
        after = record.get("after") if isinstance(record.get("after"), dict) else {}
        ddl_id = int(record.get("ddl_id") or 0)
        undo_key = str(record.get("undo_id") or "")
        diff_lines: list[str] = []
        try:
            if action == "ddl_create":
                if ddl_id <= 0:
                    raise ValueError("快照缺少 DDL 编号")
                item = update_ddl(self.root / "ddls.json", ddl_id, status="deleted")
                updated = self._find_ddl(ddl_id) or item
                self.router._notify("ddl.deleted", updated)
                diff_lines = ["状态：%s → deleted（回滚新增）"
                              % _fmt((after or {}).get("status") or "pending")]
                reply = "已撤销新增 DDL #%d（软删除）" % ddl_id
            elif action == "ddl_delete":
                restore = {key: before[key] for key in MUTABLE_DDL_FIELDS
                           if key in before
                           and not (key == "due" and not str(before.get(key) or "").strip())}
                if not restore:
                    raise ValueError("快照为空，无法恢复")
                item = update_ddl(self.root / "ddls.json", ddl_id, **restore)
                updated = self._find_ddl(ddl_id) or item
                self.router._notify("ddl.updated", updated)
                restored_status = str(before.get("status") or "pending")
                diff_lines = ["状态：deleted → %s（恢复）" % restored_status]
                reply = "已撤销删除 DDL #%d，恢复为 %s" % (ddl_id, restored_status)
            elif action == "ddl_update":
                restore: dict[str, Any] = {}
                changed = record.get("changed") if isinstance(record.get("changed"), list) else []
                for key in changed or [k for k in MUTABLE_DDL_FIELDS
                                       if before.get(k) != after.get(k)]:
                    if key in MUTABLE_DDL_FIELDS and key in before:
                        if key == "due" and not str(before.get(key) or "").strip():
                            continue
                        restore[key] = before.get(key)
                if not restore:
                    raise ValueError("快照为空，无法回滚")
                item = update_ddl(self.root / "ddls.json", ddl_id, **restore)
                updated = self._find_ddl(ddl_id) or item
                self.router._notify("ddl.updated", updated)
                diff_lines = ["%s：%s → %s" % (
                    FIELD_LABELS.get(key, key), _fmt(after.get(key)),
                    _fmt(before.get(key))) for key in restore]
                reply = "已撤销对 DDL #%d 的修改" % ddl_id
            elif action == "memory_append":
                assistant_state.restore_assistant_memory_md(
                    self.root, str(before.get("text") or ""))
                diff_lines = ["assistant_memory.md：已恢复追加前内容"]
                reply = "已撤销记忆追加（undo_id=%s）" % undo_key
            else:
                raise ValueError("不支持的回滚类型：%s" % action)
        except Exception as exc:  # noqa: BLE001
            # 回滚失败：把快照放回栈里，避免记录丢失
            with FileLock(str(path) + ".lock", tag="assistant-undo", timeout=10.0):
                stack = self._load_undo()
                stack.append(record)
                self._save_undo(stack)
            self._trace("undo_last", {"undo_id": undo_key[:40]}, status="error",
                        error=str(exc)[:160], write_tier="undo")
            return _json_content({"ok": False, "error": "回滚失败：%s" % exc})
        self._trace("undo_last", {"undo_id": undo_key[:40], "action": action},
                    result_count=1, matched_ids=[ddl_id] if ddl_id else [],
                    write_tier="undo", undo_id=undo_key)
        return _json_content({
            "ok": True, "message": reply, "undo_id": undo_key,
            "action": action, "ddl_id": ddl_id or None,
            "diff": diff_lines, "changes": [
                {"field": "undo", "before": action, "after": "reverted"}]})

    # ------------------------------------------------------------ 只读扩展 ----
    async def exam_list(self, args: dict[str, Any]) -> dict[str, Any]:
        args = args if isinstance(args, dict) else {}
        call_args = {}
        if args.get("upcoming") is not None:
            call_args["upcoming"] = args.get("upcoming")
        ok, message, result, _error = self.router._execute("exam_list", call_args)
        if not ok:
            self._trace("exam_list", {}, status="error", error=message[:160])
            return _json_content({"ok": False, "error": message})
        result = result if isinstance(result, dict) else {}
        exams = result.get("exams") or []
        self._trace("exam_list", {"upcoming": args.get("upcoming")},
                    result_count=len(exams),
                    matched_ids=result.get("matched_ids") or [])
        return _json_content({
            "ok": True, "total": result.get("total", len(exams)),
            "in_todo_count": result.get("in_todo_count"),
            "missing_todo": result.get("missing_todo") or [],
            "exams": exams})

    async def search_knowledge(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str((args or {}).get("query") or "").strip()
        if not query:
            self._trace("search_knowledge", {}, status="error", error="empty query")
            return _json_content({"ok": False, "error": "query 不能为空"})
        try:
            limit = max(1, min(int((args or {}).get("limit") or 20), 60))
        except (TypeError, ValueError):
            limit = 20
        try:
            from ..web import data as web_data
            result = web_data.search_all(self.router.workspace, query,
                                         limit=limit)
        except Exception as exc:  # noqa: BLE001
            self._trace("search_knowledge", {"query": query[:60]},
                        status="error", error=str(exc)[:160])
            return _json_content({"ok": False, "error": "知识检索失败：%s" % exc})
        sections: list[dict[str, Any]] = []
        for section in result.get("sections") or []:
            items: list[dict[str, Any]] = []
            for item in section.get("items") or []:
                if not isinstance(item, dict):
                    continue
                row = dict(item)
                snippet = row.get("snippet")
                if isinstance(snippet, str) and len(snippet) > 400:
                    row["snippet"] = snippet[:400] + "…"
                items.append(row)
            sections.append({
                "source_type": section.get("source_type"),
                "label": section.get("label"),
                "count": len(items), "items": items})
        self._trace("search_knowledge", {"query": query[:60], "limit": limit},
                    result_count=int(result.get("total") or 0))
        return _json_content({
            "ok": True, "query": query,
            "total": int(result.get("total") or 0),
            "counts": result.get("counts") or {},
            "sections": sections})

    # -------------------------------------------------------------- 记忆 ----
    async def memory_read(self, args: dict[str, Any]) -> dict[str, Any]:
        text = assistant_state.load_assistant_memory_md(self.root)
        self._trace("memory_read", {}, result_count=1 if text else 0)
        return _json_content({
            "ok": True, "text": text, "path": "state/assistant_memory.md"})

    async def memory_append(self, args: dict[str, Any]) -> dict[str, Any]:
        note = str((args or {}).get("note") or (args or {}).get("text") or "").strip()
        if not note:
            self._trace("memory_append", {}, status="error", error="empty note",
                        write_tier="write")
            return _json_content({"ok": False, "error": "note 不能为空"})
        try:
            added = assistant_state.append_assistant_memory_md(self.root, note)
        except ValueError as exc:
            self._trace("memory_append", {"chars": len(note)}, status="error",
                        error=str(exc)[:160], write_tier="write")
            return _json_content({"ok": False, "error": str(exc)})
        record = self._push_undo(
            action="memory_append", summary="记住：%s" % added["line"],
            before={"text": added["before"]}, after={"text": added["after"]},
            changed=["assistant_memory.md"])
        undo_id = str(record.get("undo_id") or "")
        self._trace("memory_append", {"chars": len(note)}, result_count=1,
                    write_tier="write", undo_id=undo_id)
        return _json_content({
            "ok": True, "line": added["line"], "path": added["path"],
            "undo_id": undo_id})

    # ------------------------------------------------------------ 邮件草稿 ----
    async def mail_draft(self, args: dict[str, Any]) -> dict[str, Any]:
        args = args if isinstance(args, dict) else {}
        root = self.root
        hook = getattr(self.router, "mail_hook", None)
        if hook is None:
            hook = assistant_ops.resolve_mail_hook(root)
            self.router.mail_hook = hook
        attachment_ids = args.get("attachment_ids") or []
        attachments = []
        if isinstance(attachment_ids, list) and attachment_ids:
            attachments = assistant_ops.resolve_attachment_ids(root, attachment_ids)
        result = assistant_ops.create_mail_draft(
            root, hook, session_id=self.session_id or "default",
            to=args.get("to") or "", subject=args.get("subject") or "",
            body=args.get("body") or "", attachments=attachments)
        ok = bool(result.get("ok"))
        draft = result.get("mail_draft") or result.get("draft")
        if ok and isinstance(draft, dict):
            self.last_mail_draft = draft
        self._trace("mail_draft", {
            "to": str(args.get("to") or "")[:40],
            "has_subject": bool(args.get("subject")),
            "attachments": len(attachments)},
            status="ok" if ok else "error",
            error="" if ok else str(result.get("message") or "")[:160],
            result_count=1 if draft else 0, write_tier="confirm")
        return _json_content({
            "ok": ok, "message": result.get("message") or "",
            "mail_draft": draft or None}, ok=ok)

    # ------------------------------------------------------------ 工具清单 ----
    def tool_specs(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "ddl_list",
                "description": (
                    "列出/检索工作台 DDL（待办、考试事件等）。默认过滤 "
                    "dropped/cancelled/archived/deleted；status 可选 "
                    "pending/completed/dropped/deleted/all；支持 kind/course/query 过滤。"
                    "需要看某条完整原文时请调用 ddl_get。"),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "status": {"type": "string",
                                   "description": "pending|completed|dropped|deleted|all；留空=全部未隐藏条目"},
                        "kind": {"type": "string",
                                 "description": "类型过滤：exam（考试）/event/task 等"},
                        "course": {"type": "string", "description": "课程名或 slug"},
                        "query": {"type": "string", "description": "关键词（标题/正文/地点等）"},
                        "include_dropped": {"type": "boolean",
                                            "description": "是否包含 dropped/cancelled/archived/deleted，默认 false"},
                        "limit": {"type": "integer", "description": "最多返回条数（默认 100，最大 200）"},
                    },
                },
                "handler": self.ddl_list,
                "write_tier": "read_only",
            },
            {
                "name": "ddl_get",
                "description": (
                    "按编号读取单条 DDL 的完整记录：包含不截断的完整原文"
                    "（note/summary/quote 写入 source_excerpt）、location、"
                    "time_precision 及全部元数据字段。"),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer", "description": "DDL 编号（如 70；也接受 \"#70\" 字符串）"},
                    },
                    "required": ["id"],
                },
                "handler": self.ddl_get,
                "write_tier": "read_only",
            },
            {
                "name": "ddl_create",
                "description": (
                    "新增一条 DDL。需要 title 与 due；可选 course/kind/start_at/"
                    "location/place/note/link/time_precision/repeat 等。"
                    "自动记录撤销快照并返回 undo_id 与 旧值→新值 diff。"),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "标题"},
                        "due": {"type": "string",
                                "description": "截止/结束时间，如 2027-01-06 10:30"},
                        "course": {"type": "string", "description": "课程名或 slug"},
                        "kind": {"type": "string", "description": "类型：event/exam/task 等"},
                        "start_at": {"type": "string", "description": "开始时间（可选）"},
                        "location": {"type": "string", "description": "地点/考场"},
                        "place": {"type": "string", "description": "地点（兼容字段）"},
                        "note": {"type": "string", "description": "完整正文/备注（不截断）"},
                        "link": {"type": "string"},
                        "time_precision": {"type": "string",
                                           "description": "exact/date_only 等"},
                        "repeat": {"type": "string", "description": "daily/weekly/monthly"},
                        "summary": {"type": "string"},
                    },
                    "required": ["title", "due"],
                },
                "handler": self.ddl_create,
                "write_tier": "write",
            },
            {
                "name": "ddl_update",
                "description": (
                    "按编号修改 DDL 字段。fields 可含 title/due/start_at/status/"
                    "kind/course/location/place/note/link/time_precision/repeat 等。"
                    "自动记录快照并返回 undo_id 与真实 旧值→新值 diff。"),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer", "description": "DDL 编号（如 70）"},
                        "fields": {
                            "type": "object",
                            "description": "要修改的字段字典，如 {\"title\":\"期末考试\",\"location\":\"二教405\"}",
                            "properties": {
                                "title": {"type": "string"},
                                "due": {"type": "string"},
                                "start_at": {"type": "string"},
                                "status": {"type": "string",
                                           "description": "pending/completed/dropped/cancelled/archived/deleted"},
                                "kind": {"type": "string"},
                                "course": {"type": "string"},
                                "location": {"type": "string"},
                                "place": {"type": "string"},
                                "note": {"type": "string"},
                                "link": {"type": "string"},
                                "time_precision": {"type": "string"},
                                "repeat": {"type": "string"},
                            },
                        },
                    },
                    "required": ["id", "fields"],
                },
                "handler": self.ddl_update,
                "write_tier": "write",
            },
            {
                "name": "ddl_delete",
                "description": (
                    "软删除一条 DDL（status 置为 deleted，不物理删除）。"
                    "自动记录快照并返回 undo_id 与 diff；可用 undo_last 恢复。"),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer", "description": "DDL 编号（如 70）"},
                    },
                    "required": ["id"],
                },
                "handler": self.ddl_delete,
                "write_tier": "write",
            },
            {
                "name": "undo_last",
                "description": (
                    "按 undo_id 或最近一次操作回滚快照（支持 ddl_create/"
                    "ddl_update/ddl_delete/memory_append）。不传 undo_id 时回滚最近一次。"),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "undo_id": {"type": "string",
                                    "description": "可选；省略则回滚最近一次写操作"},
                    },
                },
                "handler": self.undo_last,
                "write_tier": "undo",
            },
            {
                "name": "exam_list",
                "description": (
                    "只读考试清单：合并 course_meta 与 ddls 考试事件，返回每场考试的"
                    "日期/时段/地点/来源/in_todo 等元数据（含完整 source_excerpt）。"),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "upcoming": {"type": "boolean",
                                     "description": "仅返回今天及以后的考试"},
                    },
                },
                "handler": self.exam_list,
                "write_tier": "read_only",
            },
            {
                "name": "search_knowledge",
                "description": (
                    "检索工作台知识库：讲次笔记、知识砖、资料、DDL、题库、资讯等，"
                    "按来源分组返回标题与摘要。"),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "检索关键词"},
                        "limit": {"type": "integer", "description": "返回上限（默认 20）"},
                    },
                    "required": ["query"],
                },
                "handler": self.search_knowledge,
                "write_tier": "read_only",
            },
            {
                "name": "memory_read",
                "description": "读取本地 assistant_memory.md（用户偏好/课程别名等长期记忆）。",
                "input_schema": {"type": "object", "properties": {}},
                "handler": self.memory_read,
                "write_tier": "read_only",
            },
            {
                "name": "memory_append",
                "description": (
                    "向本地 assistant_memory.md 追加一条非敏感记忆（≤300 字）。"
                    "自动记录快照并返回 undo_id，可 undo_last 撤回。"),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "note": {"type": "string", "description": "要记住的内容"},
                    },
                    "required": ["note"],
                },
                "handler": self.memory_append,
                "write_tier": "write",
            },
            {
                "name": "mail_draft",
                "description": (
                    "生成/更新一封待确认的邮件草稿卡片（不会直接发送；"
                    "发送仍需用户在卡片上确认）。可附本次上传附件的 attachment_ids。"),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "to": {"type": "string"},
                        "subject": {"type": "string"},
                        "body": {"type": "string"},
                        "attachment_ids": {
                            "type": "array", "items": {"type": "string"},
                            "description": "本次上传附件的 ID 列表"},
                    },
                },
                "handler": self.mail_draft,
                "write_tier": "confirm",
            },
        ]


def workbench_tool_specs(primitives: WorkbenchPrimitives) -> list[dict[str, Any]]:
    """便捷入口：返回 primitives 的工具规格列表。"""
    return primitives.tool_specs()
