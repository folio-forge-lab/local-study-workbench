# -*- coding: utf-8 -*-
"""宿主 Web 数据层公共常量、学期上下文与通用辅助。"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from ...common import semesters as semester_registry
from ...common.workspace import Workspace

MATERIAL_STATUSES = {"todo": "未做", "doing": "在做", "done": "已完成"}
MATERIAL_STATUS_ORDER = ("todo", "doing", "done")
MATERIAL_ROOTS = ("materials", "cheatsheets", "imports", "compendiums",
                  "exams", "upstream")
MATERIAL_CATEGORIES = ("真题", "讲义", "复习资料", "导入笔记", "其他")
SPACE_CATEGORY_LABELS = {
    "": "通用", "life": "生活", "project": "项目",
    "work": "工作", "study": "学习",
}
VIDEO_SUFFIXES = {".mp4", ".webm", ".mkv", ".mov", ".m4v"}
AUDIO_SUFFIXES = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"}
MEDIA_SUFFIXES = VIDEO_SUFFIXES | AUDIO_SUFFIXES
PREVIEW_SUFFIXES = {".pdf", ".md", ".markdown", ".txt", ".png", ".jpg",
                    ".jpeg", ".webp", ".gif"} | MEDIA_SUFFIXES
INLINE_SUFFIXES = PREVIEW_SUFFIXES
TIME_RANGE_RE = re.compile(
    r"(?<!\d)(\d{1,2}):([0-5]\d)(?::([0-5]\d))?\s*[-–—~至]\s*"
    r"(\d{1,2}):([0-5]\d)(?::([0-5]\d))?(?!\d)")
TIME_TOKEN_RE = re.compile(r"(?<!\d)(\d{1,2}):([0-5]\d)(?::([0-5]\d))?(?!\d)")
HEADING_MD_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
MEDIA_NAME_RE = re.compile(
    r"[\w\u4e00-\u9fff.\-（）()\[\] ]+\.(?:mp4|webm|mkv|mov|m4v|mp3|wav|m4a|"
    r"ogg|flac|aac)\b", re.I)
YEAR_RE = re.compile(r"(20\d{2})")
MATERIAL_KEY_SEP = "::"
STUDY_ACTIONS = {"bricks.build", "bricks.review", "compendium.build",
                 "exam.paper", "exam.hint", "exam.grade",
                 "review.mode", "independent.checklist",
                 "independent.resource", "coding.mark", "coding.rootcause"}


class WebError(RuntimeError):
    pass


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def space_category_label(category: str) -> str:
    text = str(category or "").strip()
    return SPACE_CATEGORY_LABELS.get(text, text)


def semester_context(workspace: Workspace) -> dict[str, Any]:
    entry = workspace.semester_entry()
    return {
        "id": workspace.semester_id,
        "display_name": str(entry.get("display_name") or workspace.semester_id),
        "start_date": str(entry.get("start_date") or ""),
        "teaching_week": workspace.teaching_week(),
        "active": workspace.semester_id == workspace.active_semester,
        "active_id": workspace.active_semester,
        "layout": workspace.layout_mode,
    }


def _ddl_in_semester(workspace: Workspace):
    active = workspace.active_semester
    mapping = {
        binding.course_slug: (semester_registry.normalize_id_safe(
            binding.semester) or active)
        for binding in workspace.all_courses
    }
    current = workspace.semester_id

    def keep(row: dict[str, Any]) -> bool:
        explicit = semester_registry.normalize_id_safe(row.get("semester"))
        if explicit:
            return explicit == current
        course = str(row.get("course") or "").strip()
        if course and course in mapping:
            return mapping[course] == current
        return current == active

    return keep


def _filter_ddl_buckets(workspace: Workspace, buckets: dict[str, list]
                        ) -> dict[str, list]:
    keep = _ddl_in_semester(workspace)
    return {key: [row for row in rows if keep(row)]
            for key, rows in buckets.items()}


def resolve_facade_attr(name: str, default: Any) -> Any:
    """兼容通过 ``src.web.data.<name>`` 进行的测试 monkeypatch。"""
    data_mod = sys.modules.get("src.web.data")
    if data_mod is None:
        return default
    return getattr(data_mod, name, default)


def resolve_stamp(now: datetime | None = None) -> str:
    """兼容对 ``src.web.data._stamp`` 的测试 monkeypatch。"""
    fn = resolve_facade_attr("_stamp", _stamp)
    if callable(fn) and fn is not _stamp:
        return fn(now)
    return _stamp(now)


def _search_plugin_enabled(root: Path, plugin_id: str) -> bool:
    """可选插件搜索容错：状态文件缺失时按数据存在性尝试，明确停用则跳过。"""
    state_file = Path(root) / "state" / "plugins.json"
    if not state_file.is_file():
        return True
    payload = _read_json(state_file, None)
    if not isinstance(payload, dict):
        return True
    plugins = payload.get("plugins")
    table = plugins if isinstance(plugins, dict) else payload
    entry = table.get(plugin_id)
    if isinstance(entry, dict) and isinstance(entry.get("enabled"), bool):
        return bool(entry.get("enabled"))
    return False
