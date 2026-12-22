# -*- coding: utf-8 -*-
"""结构化助手 tool trace：脱敏 JSONL 落盘，不污染正常回复。

落盘位置：``<工作区>/state/assistant_tool_trace.jsonl``。
严禁写入 ``student_id`` / Cookie / Token / 密码等敏感值；所有字段在写入前统一
经过 ``sanitize_text`` / ``sanitize_args``。
"""
from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

from ..common.locking import FileLock

TRACE_FILE_REL = Path("state") / "assistant_tool_trace.jsonl"
TRACE_MAX_BYTES = 2_000_000
_SENSITIVE_KEY_RE = re.compile(
    r"(student[_-]?id|cookie|token|password|passwd|pwd|secret|api[_-]?key|"
    r"authorization|auth|session[_-]?id)", re.I)
_LONG_DIGITS_RE = re.compile(r"(?<!\d)\d{10,}(?!\d)")
_SECRET_SHAPE_RE = re.compile(
    r"(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"sk-(?:proj-|ant-)?[A-Za-z0-9_\-]{20,}|"
    r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}|"
    r"(?i:(?:cookie|set-cookie|authorization)\s*[:=]\s*[^\s,;]+)|"
    r"(?i:(?:token|password|passwd|pwd|secret|api[ _-]?key)\s*[:=]\s*\S+))")


def new_turn_id() -> str:
    return "turn-" + secrets.token_hex(6)


_PERSON_NAME_ENV_SUFFIXES = ("_USER_NAME", "_REAL_NAME")


def sanitize_text(value: Any, limit: int = 200) -> str:
    text = str(value if value is not None else "")
    for key, secret in os.environ.items():
        secret = str(secret or "").strip()
        if len(secret) >= 4 and _SENSITIVE_KEY_RE.search(str(key)):
            text = text.replace(secret, "[redacted]")
    # 运行时注入的机主姓名（*_USER_NAME / *_REAL_NAME 环境变量）同步遮盖，
    # 避免模型把姓名写进 sanitized_args.query 等字段。
    for key, name in os.environ.items():
        if str(key).upper().endswith(_PERSON_NAME_ENV_SUFFIXES):
            name = str(name or "").strip()
            if len(name) >= 2:
                text = text.replace(name, "[redacted-name]")
    text = _SECRET_SHAPE_RE.sub("[redacted]", text)
    text = _LONG_DIGITS_RE.sub("[redacted-id]", text)
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    limit = max(1, int(limit or 200))
    return text[:limit] + ("…" if len(text) > limit else "")


def sanitize_args(args: Any, *, depth: int = 0) -> Any:
    if depth > 4:
        return "[truncated]"
    if isinstance(args, dict):
        out: dict[str, Any] = {}
        for key, value in args.items():
            name = str(key)
            if _SENSITIVE_KEY_RE.search(name):
                out[name] = "[redacted]"
                continue
            out[name] = sanitize_args(value, depth=depth + 1)
        return out
    if isinstance(args, (list, tuple)):
        return [sanitize_args(item, depth=depth + 1) for item in args[:20]]
    if isinstance(args, bool) or isinstance(args, (int, float)):
        return args
    if args is None:
        return None
    return sanitize_text(args, 160)


def trace_path(root: str | Path) -> Path:
    return Path(root) / TRACE_FILE_REL


def append_trace(root: str | Path, record: dict[str, Any]) -> dict[str, Any]:
    """追加一行脱敏 trace；任何 I/O 异常都被吞掉，绝不影响主流程。"""
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    entry = {
        "schema_version": "1.0",
        "at": now,
        "turn_id": str(record.get("turn_id") or new_turn_id()),
        "entry": str(record.get("entry") or "web"),
        "user_query_preview": sanitize_text(
            record.get("user_query_preview"), 80),
        "route": str(record.get("route") or ""),
        "stage": str(record.get("stage") or "")[:40],
        "model": str(record.get("model") or ""),
        "fallback_used": bool(record.get("fallback_used")),
        "latency_ms": int(record.get("latency_ms") or 0),
        "tokens": record.get("tokens"),
        "tool_name": str(record.get("tool_name") or ""),
        "sanitized_args": sanitize_args(record.get("sanitized_args") or {}),
        "result_count": int(record.get("result_count") or 0),
        "matched_ids": [int(item) for item in record.get("matched_ids") or []
                        if str(item).lstrip("#＃").isdigit()][:50],
        "status": str(record.get("status") or ""),
        "error": sanitize_text(record.get("error"), 200),
        "write_tier": str(record.get("write_tier") or "read_only"),
        "undo_id": str(record.get("undo_id") or ""),
        "step_parse_error": sanitize_text(record.get("step_parse_error"), 200),
        "raw_mode": str(record.get("raw_mode") or "")[:40],
    }
    path = trace_path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(path) + ".lock", tag="assistant-tool-trace",
                      timeout=5.0):
            try:
                if path.stat().st_size > TRACE_MAX_BYTES:
                    backup = path.with_name(path.name + ".1")
                    os.replace(path, backup)
            except OSError:
                pass
            with path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 - trace 写入失败不得影响回复
        pass
    return entry


def load_recent_traces(root: str | Path, limit: int = 50) -> list[dict[str, Any]]:
    path = trace_path(root)
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for line in lines[-max(1, int(limit)):]:
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict):
            out.append(data)
    return out
