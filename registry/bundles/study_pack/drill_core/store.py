# -*- coding: utf-8 -*-
"""drill_state.json 持久化：FileLock + 原子写、裁剪与修复前备份。"""
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock

SCHEMA_VERSION = "2.0"
STATE_REL = Path("plugin_data") / "study_pack" / "drill_state.json"
HISTORY_LIMIT = 500
WEAK_BOOK_LIMIT = 300
AI_PROBLEM_LIMIT = 120
AI_SOLUTION_LIMIT = 80
AI_REFORMAT_LIMIT = 80


def stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def read_json(path: Path, default: Any) -> Any:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


_read_json = read_json
_stamp = stamp


def state_path(workspace: Any) -> Path:
    return Path(workspace.root) / STATE_REL


def load_state(workspace: Any) -> dict[str, Any]:
    payload = read_json(state_path(workspace), {})
    courses = payload.get("courses")
    return {
        "schema_version": str(payload.get("schema_version") or SCHEMA_VERSION),
        "updated_at": str(payload.get("updated_at") or ""),
        "courses": courses if isinstance(courses, dict) else {},
    }


def _ensure_course(course: dict) -> dict:
    if not isinstance(course.get("history"), list):
        course["history"] = []
    if not isinstance(course.get("weak_book"), dict):
        course["weak_book"] = {}
    if not isinstance(course.get("ai_problems"), dict):
        course["ai_problems"] = {}
    if not isinstance(course.get("ai_solutions"), dict):
        course["ai_solutions"] = {}
    if not isinstance(course.get("ai_reformats"), dict):
        course["ai_reformats"] = {}
    return course


def _trim_weak_book(course: dict) -> None:
    weak = course.get("weak_book") or {}
    if len(weak) <= WEAK_BOOK_LIMIT:
        return
    resolved = sorted(
        (pid for pid, e in weak.items() if e.get("resolved")),
        key=lambda pid: str(weak[pid].get("last_at") or ""))
    for pid in resolved[:len(weak) - WEAK_BOOK_LIMIT]:
        weak.pop(pid, None)
    ai = course.get("ai_problems") or {}
    if len(ai) > AI_PROBLEM_LIMIT:
        linked = {v for e in weak.values() for v in e.get("variants") or []}
        droppable = sorted(
            (pid for pid in ai if pid not in linked),
            key=lambda pid: str((ai[pid].get("ai_meta") or {})
                                .get("generated_at") or ""))
        for pid in droppable[:len(ai) - AI_PROBLEM_LIMIT]:
            ai.pop(pid, None)


def _trim_ai_solutions(course: dict) -> None:
    sols = course.get("ai_solutions") or {}
    if len(sols) > AI_SOLUTION_LIMIT:
        ordered = sorted(
            sols, key=lambda pid: str((sols[pid] or {}).get("generated_at") or ""))
        for pid in ordered[:len(sols) - AI_SOLUTION_LIMIT]:
            sols.pop(pid, None)
    refs = course.get("ai_reformats") or {}
    if len(refs) > AI_REFORMAT_LIMIT:
        ordered = sorted(
            refs, key=lambda pid: str((refs[pid] or {}).get("generated_at") or ""))
        for pid in ordered[:len(refs) - AI_REFORMAT_LIMIT]:
            refs.pop(pid, None)


def update_state(workspace: Any, slug: str, mutator) -> dict[str, Any]:
    key = str(slug or "").strip()
    if not key:
        raise ValueError("缺少 course 参数。")
    path = state_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="drill-state", timeout=10.0):
        state = load_state(workspace)
        course = _ensure_course(state["courses"].setdefault(key, {}))
        mutator(course)
        course["history"] = course["history"][-HISTORY_LIMIT:]
        _trim_weak_book(course)
        _trim_ai_solutions(course)
        state["schema_version"] = SCHEMA_VERSION
        state["updated_at"] = stamp()
        atomic_write_json(path, state)
    return course


def backup_state(workspace: Any, slug: str, reason: str = "repair") -> str:
    """修复旧会话/旧状态前先备份 drill_state.json（只增不改）。"""
    path = state_path(workspace)
    if not path.is_file():
        return ""
    safe_slug = "".join(ch if ch.isalnum() or ch in "_-" else "_"
                        for ch in str(slug or "course"))
    safe_reason = "".join(ch if ch.isalnum() or ch in "_-" else "_"
                          for ch in str(reason or "repair"))
    backup = path.parent / "backups" / (
        f"drill_state_{safe_slug}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
        f"_pre_{safe_reason}.json")
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, backup)
    return str(backup)
