# -*- coding: utf-8 -*-
"""课程空间复习模式（review_mode）枚举、解析与覆盖配置。

解析优先级（高 -> 低）：

1. 工作区 ``state/review_mode_overrides.json``（前端手工覆盖 / 临时切换）；
2. ``courses.json`` 的 ``CourseBinding.review_mode``（配置显式指定）；
3. ``course_meta.json`` 的 ``review_mode``；
4. 仓库本地 ``state/review_mode_overrides.json``（部署级初始映射，gitignore）；
5. 数据兜底：有考试日期/类型 -> ``written``，否则 ``none``。
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock

REVIEW_MODES = ("written", "memorization", "coding", "independent", "none")
REVIEW_MODE_LABELS = {
    "written": "笔试主线",
    "memorization": "抽背翻卡",
    "coding": "机试靶向",
    "independent": "独立备考",
    "none": "免考空间",
}
DEFAULT_REVIEW_MODE = "written"
NO_EXAM_REVIEW_MODE = "none"
# 参与砖块复习队列 / 看板 / 模拟考与总进度分母的模式。
TRACKED_REVIEW_MODES = frozenset({"written", "memorization", "coding"})
# 考试倒计时展示：none 免考空间不展示，其余（含 independent）展示。
COUNTDOWN_HIDDEN_MODES = frozenset({"none"})

WORKSPACE_OVERRIDES_REL = Path("state") / "review_mode_overrides.json"
LOCAL_OVERRIDES_REL = Path("state") / "review_mode_overrides.json"
LOCAL_OVERRIDES_ENV = "STUDY_WORKBENCH_REVIEW_OVERRIDES"
_REPO_ROOT = Path(__file__).resolve().parents[2]


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def normalize_review_mode(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text if text in REVIEW_MODES else ""


def review_mode_label(mode: str) -> str:
    return REVIEW_MODE_LABELS.get(str(mode or ""), "")


def is_tracked_mode(mode: str) -> bool:
    return str(mode or "") in TRACKED_REVIEW_MODES


def is_countdown_visible(mode: str) -> bool:
    return str(mode or "") not in COUNTDOWN_HIDDEN_MODES


def local_override_path() -> Path:
    override = str(os.environ.get(LOCAL_OVERRIDES_ENV) or "").strip()
    if override:
        return Path(override)
    return _REPO_ROOT / LOCAL_OVERRIDES_REL


def workspace_override_path(workspace: Any) -> Path:
    return Path(workspace.root) / WORKSPACE_OVERRIDES_REL


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}


def _normalize_override_map(payload: Any) -> dict[str, str]:
    if not isinstance(payload, dict):
        return {}
    raw = payload.get("courses") if isinstance(payload.get("courses"), dict) \
        else payload
    result: dict[str, str] = {}
    for key, value in (raw or {}).items():
        if key in ("schema_version", "updated_at", "overrides"):
            continue
        if isinstance(value, dict):
            value = value.get("review_mode") or value.get("mode")
        mode = normalize_review_mode(value)
        name = str(key or "").strip().casefold()
        if name and mode:
            result[name] = mode
    return result


def load_workspace_overrides(workspace: Any) -> dict[str, str]:
    return _normalize_override_map(
        _read_json(workspace_override_path(workspace)))


def load_local_overrides() -> dict[str, str]:
    return _normalize_override_map(_read_json(local_override_path()))


def save_workspace_override(workspace: Any, slug: str,
                            mode: str) -> dict[str, Any]:
    """写入 / 清除工作区级手工覆盖；空串表示清除并回退到配置兜底。"""
    course = str(slug or "").strip()
    if not course:
        raise ValueError("缺少课程标识。")
    normalized = normalize_review_mode(mode)
    if str(mode or "").strip() and not normalized:
        raise ValueError(
            f"不支持的复习模式：{mode!r}（可选 {' / '.join(REVIEW_MODES)}）")
    path = workspace_override_path(workspace)
    raw = _read_json(path)
    courses = raw.get("courses") if isinstance(raw, dict) and \
        isinstance(raw.get("courses"), dict) else {}
    courses = {str(key): value for key, value in (courses or {}).items()}
    if normalized:
        courses[course] = normalized
    else:
        courses.pop(course, None)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="review-mode", timeout=10.0):
        atomic_write_json(path, {
            "schema_version": "1.0",
            "updated_at": _stamp(),
            "courses": courses,
        })
    return {"course": course, "review_mode": normalized}


def _read_course_meta(workspace: Any, binding: Any) -> dict[str, Any]:
    try:
        path = Path(workspace.paths(binding.course_slug)["course_meta"])
    except Exception:  # noqa: BLE001 - 缺少元数据时按空表处理
        return {}
    data = _read_json(path)
    return data if isinstance(data, dict) else {}


def _binding_aliases(binding: Any, meta: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for value in (binding.course_slug, binding.display_name, binding.prefix,
                  meta.get("display_name"), meta.get("prefix"),
                  meta.get("alias")):
        text = str(value or "").strip()
        if text:
            names.add(text.casefold())
    aliases = meta.get("aliases")
    if isinstance(aliases, (list, tuple)):
        for item in aliases:
            text = str(item or "").strip()
            if text:
                names.add(text.casefold())
    for source in binding.sources or []:
        root = str(getattr(source, "root", "") or "").replace("\\", "/").strip()
        if not root:
            continue
        basename = Path(root).name
        if basename:
            names.add(basename.casefold())
    return names


def _exam_present(binding: Any, meta: dict[str, Any]) -> bool:
    for container in (getattr(binding, "exam", None), meta.get("exam")):
        if not isinstance(container, dict):
            continue
        if str(container.get("date") or "").strip() or \
                str(container.get("kind") or "").strip():
            return True
    return False


def fallback_review_mode(binding: Any,
                         meta: dict[str, Any] | None = None) -> str:
    meta = meta if isinstance(meta, dict) else {}
    return DEFAULT_REVIEW_MODE if _exam_present(binding, meta) \
        else NO_EXAM_REVIEW_MODE


def resolve_binding_mode(
    workspace: Any, binding: Any, *,
    workspace_overrides: dict[str, str] | None = None,
    local_overrides: dict[str, str] | None = None,
    meta: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """返回 ``(mode, source)``；source 说明命中的配置来源。"""
    meta = meta if isinstance(meta, dict) else _read_course_meta(
        workspace, binding)
    ws_overrides = workspace_overrides if workspace_overrides is not None \
        else load_workspace_overrides(workspace)
    local = local_overrides if local_overrides is not None \
        else load_local_overrides()
    aliases = _binding_aliases(binding, meta)
    slug_key = str(binding.course_slug or "").strip().casefold()
    for key in (slug_key,):
        if key and key in ws_overrides:
            return ws_overrides[key], "workspace_override"
    if aliases:
        for key in aliases:
            if key in ws_overrides:
                return ws_overrides[key], "workspace_override"
    explicit = normalize_review_mode(getattr(binding, "review_mode", ""))
    if explicit:
        return explicit, "binding"
    meta_mode = normalize_review_mode(meta.get("review_mode"))
    if meta_mode:
        return meta_mode, "course_meta"
    if slug_key and slug_key in local:
        return local[slug_key], "local_override"
    if aliases:
        for key in aliases:
            if key in local:
                return local[key], "local_override"
    return fallback_review_mode(binding, meta), "fallback"


def resolve_all(workspace: Any) -> dict[str, dict[str, str]]:
    """当前工作区全部可见空间的模式解析结果：slug -> {review_mode, source}。"""
    from src.common.workspace import cache_get, cache_set
    cache_key = ("review_modes.resolve_all", str(getattr(workspace, "root", "")),
                 tuple(b.course_slug for b in workspace.courses))
    cached = cache_get(cache_key, None)
    if cached is not None:
        return cached
    ws_overrides = load_workspace_overrides(workspace)
    local = load_local_overrides()
    result: dict[str, dict[str, str]] = {}
    for binding in workspace.courses:
        mode, source = resolve_binding_mode(
            workspace, binding, workspace_overrides=ws_overrides,
            local_overrides=local)
        result[binding.course_slug] = {"review_mode": mode, "source": source}
    return cache_set(cache_key, result)


def resolve_mode(workspace: Any, slug: str) -> tuple[str, str]:
    binding = workspace.binding(slug)
    return resolve_binding_mode(workspace, binding)
