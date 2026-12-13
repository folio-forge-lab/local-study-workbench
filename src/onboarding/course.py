# -*- coding: utf-8 -*-
"""首门空间 / 课程创建：不要求用户手写 JSON，默认绑定一个本地收件箱目录。

通用空间只写 ``course_meta.json`` 与 ``sessions_index.json``，不生成任何
学习数据（砖块 / 题库 / 掌握度）；启用 Study Pack 后按需生成。
"""
from __future__ import annotations

from typing import Any

from ..common.atomic import atomic_write_json
from ..common.workspace import Workspace, now_iso, write_sessions_index
from ..contracts.models import (
    ContractError,
    CourseBinding,
    UpstreamSource,
    validate_slug,
)
from .errors import OnboardingError

SPACE_CATEGORIES = {"", "life", "project", "work", "study"}


def _next_slug(workspace: Workspace) -> str:
    existing = {binding.course_slug for binding in workspace.all_courses
                or workspace.courses}
    index = 1
    while f"space-{index}" in existing:
        index += 1
    return f"space-{index}"


def create_course(workspace: Workspace, payload: dict[str, Any]) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise OnboardingError("请填写空间名称。")
    raw_slug = str(payload.get("slug") or "").strip()
    slug = raw_slug or _next_slug(workspace)
    category = str(payload.get("category") or "").strip().lower()
    if category not in SPACE_CATEGORIES:
        raise OnboardingError(
            "空间分类只支持 life / project / work / study（或留空为通用）。")
    try:
        slug = validate_slug(slug)
    except ContractError as exc:
        raise OnboardingError(
            "空间标识只能包含小写字母、数字、点、下划线和短横线，"
            "且必须以字母或数字开头。") from exc
    if any(binding.course_slug == slug for binding in
           (workspace.all_courses or workspace.courses)):
        raise OnboardingError("这个空间标识已经存在，请换一个。")
    semester = str(payload.get("semester")
                   or workspace.active_semester or "").strip()
    inbox = workspace.root / "inbox" / slug
    inbox.mkdir(parents=True, exist_ok=True)
    source = UpstreamSource(
        source_id="inbox", kind="lecture", layout="flat_dir",
        root=f"inbox/{slug}", prefix="", file_glob="*.md", enabled=True)
    binding = CourseBinding(
        course_slug=slug,
        display_name=name,
        domain=str(payload.get("domain") or "").strip(),
        prefix=str(payload.get("prefix") or "").strip(),
        semester=semester,
        category=category,
        sources=[source],
    )
    try:
        binding.validate()
        paths = workspace.ensure_course_layout(slug, semester or None)
        stamp = now_iso()
        meta = binding.to_dict()
        meta["created_at"] = stamp
        meta["updated_at"] = stamp
        atomic_write_json(paths["course_meta"], meta)
        workspace.save_binding(binding)
        _path, sessions = write_sessions_index(workspace, slug)
    except (ContractError, OSError, ValueError) as exc:
        try:
            if inbox.is_dir() and not any(inbox.iterdir()):
                inbox.rmdir()
        except OSError:
            pass
        raise OnboardingError(f"创建空间失败：{exc}") from exc
    return {
        "ok": True,
        "course": {
            "slug": slug,
            "name": name,
            "category": category,
            "domain": str(payload.get("domain") or "").strip(),
            "sessions_total": int(sessions.get("counts", {}).get("total") or 0),
        },
        "warnings": sessions.get("warnings") or [],
    }

