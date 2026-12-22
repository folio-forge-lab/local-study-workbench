# -*- coding: utf-8 -*-
"""AI 助手写操作辅助：滚动备份、最近一次撤销记录与受限长期记忆。"""
from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

from ..common.atomic import atomic_write_json
from ..common.locking import FileLock

BACKUP_DIR_REL = Path("state") / "backups"
UNDO_FILE_REL = Path("state") / "assistant_undo.json"
L1_UNDO_FILE_REL = Path("state") / "assistant_l1_undo.json"
MEMORY_FILE_REL = Path("state") / "assistant_memory.json"
ASSISTANT_MEMORY_MD_REL = Path("state") / "assistant_memory.md"
BACKUP_RETENTION = 10
L1_UNDO_RETENTION = 20
MEMORY_MAX_ENTRIES = 20
MEMORY_MAX_CHARS = 2000
MEMORY_ENTRY_MAX_CHARS = 300
ASSISTANT_MEMORY_MD_MAX_CHARS = 4000

_DEFAULT_SNAPSHOTS = {
    "timetable": {"schema_version": "1.0", "semesters": {}},
    "courses": {"schema_version": "1.0", "courses": []},
}
_BACKUP_NAME_RE = re.compile(r"^assistant_(timetable|courses)_[A-Za-z0-9_.-]+\.json$")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _backup_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")


def _safe_tag(tag: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_-]+", "_", str(tag or "write")).strip("_")
    return value[:32] or "write"


def backup_snapshot(root: str | Path, *, kind: str, filename: str,
                    action: str) -> dict[str, Any]:
    """写入前备份 timetable.json / courses.json 到 state/backups/ 并滚动保留最近 N 份。"""
    root = Path(root)
    kind = str(kind or "").strip()
    if kind not in _DEFAULT_SNAPSHOTS:
        raise ValueError(f"未知备份类型：{kind}")
    source = root / filename
    backups = root / BACKUP_DIR_REL
    backups.mkdir(parents=True, exist_ok=True)
    name = "assistant_%s_%s_%s.json" % (
        kind, _backup_stamp(), _safe_tag(action))
    dest = backups / name
    if source.is_file():
        payload = source.read_bytes()
    else:
        payload = (json.dumps(_DEFAULT_SNAPSHOTS[kind], ensure_ascii=False,
                              indent=2) + "\n").encode("utf-8")
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_bytes(payload)
    os.replace(tmp, dest)
    snapshots = sorted(backups.glob(f"assistant_{kind}_*.json"),
                       key=lambda path: path.name, reverse=True)
    for old in snapshots[BACKUP_RETENTION:]:
        try:
            old.unlink()
        except OSError:
            pass
    return {"name": name, "path": str(dest), "dir": str(backups),
            "created_at": _now_iso(), "action": action}


def record_undo(root: str | Path, *, kind: str, action: str,
                backup_name: str, target: str, summary: str = "") -> None:
    path = Path(root) / UNDO_FILE_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "1.0",
        "updated_at": _now_iso(),
        "last": {
            "kind": kind,
            "action": action,
            "backup": backup_name,
            "target": target,
            "summary": str(summary or "")[:240],
            "at": _now_iso(),
        },
    }
    with FileLock(str(path) + ".lock", tag="assistant-undo", timeout=10.0):
        atomic_write_json(path, payload)


def load_last_undo(root: str | Path) -> dict[str, Any] | None:
    path = Path(root) / UNDO_FILE_REL
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    last = payload.get("last") if isinstance(payload, dict) else None
    return last if isinstance(last, dict) and last.get("backup") else None


def clear_last_undo(root: str | Path) -> None:
    path = Path(root) / UNDO_FILE_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="assistant-undo", timeout=10.0):
        atomic_write_json(path, {
            "schema_version": "1.0",
            "updated_at": _now_iso(),
            "last": None,
        })


def resolve_backup_path(root: str | Path, name: str) -> Path:
    value = str(name or "").strip()
    if not _BACKUP_NAME_RE.match(value):
        raise ValueError("备份文件名不合法。")
    backups = (Path(root) / BACKUP_DIR_REL).resolve()
    path = (backups / value).resolve()
    try:
        path.relative_to(backups)
    except ValueError:
        raise ValueError("备份路径越界。") from None
    if not path.is_file():
        raise ValueError("备份快照不存在。")
    return path


# ------------------------------------------------------ L1 轻量写撤销栈 ----
def _l1_undo_path(root: str | Path) -> Path:
    return Path(root) / L1_UNDO_FILE_REL


def _load_l1_undo(root: str | Path) -> list[dict[str, Any]]:
    try:
        payload = json.loads(_l1_undo_path(root).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    stack = payload.get("stack") if isinstance(payload, dict) else None
    return [dict(item) for item in stack or [] if isinstance(item, dict)]


def _save_l1_undo(root: str | Path, stack: list[dict[str, Any]]) -> None:
    path = _l1_undo_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, {
        "schema_version": "1.0",
        "updated_at": _now_iso(),
        "stack": stack[-L1_UNDO_RETENTION:],
    })


def push_l1_undo(root: str | Path, *, kind: str, action: str = "",
                 summary: str = "", **payload: Any) -> dict[str, Any]:
    """记录一次 L1 轻量可逆修改（后进先出，最多保留 20 条）。"""
    path = _l1_undo_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "undo_id": "undo-" + secrets.token_hex(6),
        "kind": str(kind or "ddl"),
        "action": str(action or ""),
        "summary": str(summary or "")[:240],
        "at": _now_iso(),
        **payload,
    }
    with FileLock(str(path) + ".lock", tag="assistant-l1-undo", timeout=10.0):
        stack = _load_l1_undo(root)
        stack.append(record)
        _save_l1_undo(root, stack)
    return record


def peek_l1_undo(root: str | Path) -> dict[str, Any] | None:
    stack = _load_l1_undo(root)
    return stack[-1] if stack else None


def pop_l1_undo(root: str | Path) -> dict[str, Any] | None:
    path = _l1_undo_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="assistant-l1-undo", timeout=10.0):
        stack = _load_l1_undo(root)
        if not stack:
            return None
        record = stack.pop()
        _save_l1_undo(root, stack)
    return record


# ------------------------------------------------ assistant_memory.md ----
def assistant_memory_md_path(root: str | Path) -> Path:
    return Path(root) / ASSISTANT_MEMORY_MD_REL


def load_assistant_memory_md(root: str | Path) -> str:
    """只读读取可选 assistant_memory.md（缺失/损坏一律返回空串）。"""
    try:
        text = assistant_memory_md_path(root).read_text(encoding="utf-8-sig")
    except OSError:
        return ""
    return str(text or "").strip()[:ASSISTANT_MEMORY_MD_MAX_CHARS]


def _reject_sensitive_memory(text: str) -> None:
    value = str(text or "")
    if re.search(r"(?i)(password|passwd|pwd|cookie|token|secret|api[ _-]?key)"
                 r"\s*[:=：]", value):
        raise ValueError("记忆内容疑似包含凭据/密钥，已拒绝写入。")
    if re.search(r"(?i)(密码|口令|令牌|学号\s*[:=：]?\s*\d{6,}|\b\d{10,}\b)", value):
        raise ValueError("记忆内容疑似包含学号/密码等敏感信息，已拒绝写入。")
    import os
    sid = str(os.environ.get("STUDY_STUDENT_ID") or "").strip()
    if sid and sid in value:
        raise ValueError("记忆内容包含学号，已拒绝写入。")


def append_assistant_memory_md(root: str | Path, text: str) -> dict[str, Any]:
    """L1 级「记住：……」追加写入；返回可撤回的前后内容快照。"""
    value = " ".join(str(text or "").split()).strip()
    if not value:
        raise ValueError("记忆内容不能为空。")
    if len(value) > 300:
        raise ValueError("单条记忆最多 300 字。")
    _reject_sensitive_memory(value)
    path = assistant_memory_md_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="assistant-memory-md", timeout=10.0):
        before = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
        if len(before) + len(value) + 4 > ASSISTANT_MEMORY_MD_MAX_CHARS:
            raise ValueError("assistant_memory.md 已达长度上限（%d 字），请先手动精简。"
                             % ASSISTANT_MEMORY_MD_MAX_CHARS)
        line = "- " + value
        after = (before.rstrip("\n") + "\n" + line + "\n") if before.strip() else line + "\n"
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(after, encoding="utf-8", newline="\n")
        os.replace(tmp, path)
    return {"path": "state/assistant_memory.md", "line": line,
            "before": before, "after": after}


def restore_assistant_memory_md(root: str | Path, content: str) -> None:
    path = assistant_memory_md_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(str(content or ""), encoding="utf-8", newline="\n")
    os.replace(tmp, path)


# ------------------------------------------------------------ 长期记忆 ----
def _memory_path(root: str | Path) -> Path:
    return Path(root) / MEMORY_FILE_REL


def load_memory(root: str | Path) -> list[dict[str, Any]]:
    path = _memory_path(root)
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    raw = payload.get("entries") if isinstance(payload, dict) else []
    entries: list[dict[str, Any]] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        entries.append({
            "id": str(item.get("id") or ("mem-" + secrets.token_hex(4))),
            "text": text[:MEMORY_ENTRY_MAX_CHARS],
            "created_at": str(item.get("created_at") or ""),
        })
    return entries


def memory_stats(entries: list[dict[str, Any]]) -> dict[str, int]:
    return {"count": len(entries),
            "chars": sum(len(str(item.get("text") or "")) for item in entries)}


def save_memory(root: str | Path, entries: list[dict[str, Any]]) -> None:
    path = _memory_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, {
        "schema_version": "1.0",
        "updated_at": _now_iso(),
        "limits": {"max_entries": MEMORY_MAX_ENTRIES,
                   "max_chars": MEMORY_MAX_CHARS,
                   "max_entry_chars": MEMORY_ENTRY_MAX_CHARS},
        "entries": entries,
    })


def add_memory(root: str | Path, text: str) -> dict[str, Any]:
    value = " ".join(str(text or "").split()).strip()
    if not value:
        raise ValueError("记忆内容不能为空。")
    if len(value) > MEMORY_ENTRY_MAX_CHARS:
        raise ValueError("单条记忆最多 %d 字。" % MEMORY_ENTRY_MAX_CHARS)
    path = _memory_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="assistant-memory", timeout=10.0):
        entries = load_memory(root)
        if any(item["text"] == value for item in entries):
            raise ValueError("相同记忆已存在。")
        if len(entries) >= MEMORY_MAX_ENTRIES:
            raise ValueError("记忆条数已达上限（%d 条），请先删除旧记忆。"
                             % MEMORY_MAX_ENTRIES)
        total = memory_stats(entries)["chars"]
        if total + len(value) > MEMORY_MAX_CHARS:
            raise ValueError("记忆总字符已达上限（%d 字），请先删除旧记忆。"
                             % MEMORY_MAX_CHARS)
        item = {"id": "mem-" + secrets.token_hex(4), "text": value,
                "created_at": _now_iso()}
        entries.append(item)
        save_memory(root, entries)
    return item


def delete_memory(root: str | Path, ref: str) -> dict[str, Any]:
    value = str(ref or "").strip()
    if not value:
        raise ValueError("请提供记忆 id。")
    path = _memory_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="assistant-memory", timeout=10.0):
        entries = load_memory(root)
        removed = None
        for index, item in enumerate(entries):
            if item["id"] == value:
                removed = entries.pop(index)
                break
        if removed is None:
            matches = [item for item in entries if item["text"] == value]
            if len(matches) == 1:
                removed = matches[0]
                entries = [item for item in entries if item is not removed]
        if removed is None:
            raise ValueError(f"未找到记忆：{value}")
        save_memory(root, entries)
    return removed
