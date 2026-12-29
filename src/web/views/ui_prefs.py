# -*- coding: utf-8 -*-
"""跨设备 UI 偏好配置读写与白名单校验。"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from ...common.atomic import atomic_write_json
from ...common.locking import FileLock
from ...common.workspace import Workspace
from .common import WebError, _read_json


UI_PREFS_FILE = Path("state") / "ui_prefs.json"
_UI_PREFS_LOCK = threading.Lock()
_UI_PREF_AFFAIRS_VIEWS = {"list", "calendar"}
_UI_PREF_TRACE_LEVELS = {"concise", "detailed", "compact", "detail", "full"}
MAX_EXAM_BASKET_ITEMS = 100
DEFAULT_UI_PREFS = {
    "affairs_view": "list",
    "cal_compact_hours": False,
    "chat_trace_level": "concise",
    "exam_basket": [],
}


def _normalize_exam_basket(items: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in items:
        if not isinstance(raw, dict):
            continue
        item_id = str(
            raw.get("item_id") or raw.get("id")
            or raw.get("question_id") or raw.get("brick_id") or ""
        ).strip()[:120]
        if not item_id:
            continue
        kind = (str(raw.get("kind") or raw.get("source_type")
                    or "question").strip().lower()[:40] or "question")
        course = str(raw.get("course") or "").strip()[:80]
        dedupe_kind = "question" if kind == "question" else "brick"
        dedupe_key = (course, dedupe_kind, item_id)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        title = str(raw.get("title") or item_id).strip()[:200]
        source_stem = str(
            raw.get("source_stem") or raw.get("lecture_stem")
            or raw.get("stem") or ""
        ).strip()[:120]
        raw_blank = raw.get("blank_lines", 2)
        if isinstance(raw_blank, bool):
            blank_lines = 2
        else:
            try:
                blank_lines = max(0, min(8, int(round(float(raw_blank)))))
            except (ValueError, TypeError):
                blank_lines = 2
        normalized.append({
            "item_id": item_id,
            "kind": kind,
            "course": course,
            "title": title,
            "source_stem": source_stem,
            "blank_lines": blank_lines,
        })
        if len(normalized) >= MAX_EXAM_BASKET_ITEMS:
            break
    return normalized


def _default_ui_prefs() -> dict[str, Any]:
    return {
        "affairs_view": DEFAULT_UI_PREFS["affairs_view"],
        "cal_compact_hours": DEFAULT_UI_PREFS["cal_compact_hours"],
        "chat_trace_level": DEFAULT_UI_PREFS["chat_trace_level"],
        "exam_basket": [],
    }


def _validate_ui_pref_entry(key: str, value: Any, *, strict: bool) -> Any:
    if key == "affairs_view":
        text = str(value or "").strip().lower() if isinstance(value, str) else ""
        if text in _UI_PREF_AFFAIRS_VIEWS:
            return text
        if strict:
            raise WebError("affairs_view 仅支持 list 或 calendar。")
        return DEFAULT_UI_PREFS["affairs_view"]
    if key == "cal_compact_hours":
        if isinstance(value, bool):
            return value
        if strict:
            raise WebError("cal_compact_hours 必须是布尔值。")
        return DEFAULT_UI_PREFS["cal_compact_hours"]
    if key == "chat_trace_level":
        text = str(value or "").strip().lower() if isinstance(value, str) else ""
        if text in _UI_PREF_TRACE_LEVELS:
            return text
        if strict:
            raise WebError("chat_trace_level 仅支持 concise / detailed / full。")
        return DEFAULT_UI_PREFS["chat_trace_level"]
    if key == "exam_basket":
        if isinstance(value, list) and all(isinstance(row, dict) for row in value):
            return _normalize_exam_basket(value)
        if strict:
            raise WebError("exam_basket 必须是对象数组。")
        return []
    return None


def _read_ui_prefs_locked(root: Path) -> dict[str, Any]:
    path = root / UI_PREFS_FILE
    base = _default_ui_prefs()
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return base
    source = raw.get("prefs") if isinstance(raw, dict) and isinstance(
        raw.get("prefs"), dict) else raw
    if not isinstance(source, dict):
        return base
    for key in DEFAULT_UI_PREFS:
        if key in source:
            base[key] = _validate_ui_pref_entry(key, source[key], strict=False)
    return base


def get_ui_prefs(workspace: Workspace) -> dict[str, Any]:
    """读取跨设备 UI 偏好（state/ui_prefs.json），缺省或损坏时返回安全默认值。"""
    with _UI_PREFS_LOCK:
        return _read_ui_prefs_locked(Path(workspace.root))


def update_ui_prefs(workspace: Workspace,
                    payload: dict[str, Any]) -> dict[str, Any]:
    """局部更新跨设备 UI 偏好：仅接收白名单键，未知键按前向兼容规则静默忽略。"""
    if not isinstance(payload, dict):
        raise WebError("请求体必须是 JSON 对象。")
    incoming = payload.get("prefs") if isinstance(
        payload.get("prefs"), dict) else payload
    root = Path(workspace.root)
    with _UI_PREFS_LOCK:
        prefs = _read_ui_prefs_locked(root)
        changed = False
        for key in DEFAULT_UI_PREFS:
            if key in incoming:
                prefs[key] = _validate_ui_pref_entry(
                    key, incoming[key], strict=True)
                changed = True
        if changed or not (root / UI_PREFS_FILE).is_file():
            atomic_write_json(
                root / UI_PREFS_FILE,
                {"schema_version": "1.0", "prefs": prefs},
            )
        return prefs
