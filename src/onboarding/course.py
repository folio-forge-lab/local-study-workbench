# -*- coding: utf-8 -*-
"""首门课程创建：不要求用户手写 JSON，默认绑定一个本地收件箱目录。"""
from __future__ import annotations

from typing import Any

from ..common.workspace import Workspace
from ..contracts.models import ContractError, UpstreamSource, validate_slug
from ..ingest import IngestError, init_course
from .errors import OnboardingError


def _next_slug(workspace: Workspace) -> str:
    existing = {binding.course_slug for binding in workspace.courses}
    index = 1
    while f"course-{index}" in existing:
        index += 1
    return f"course-{index}"


def create_course(workspace: Workspace, payload: dict[str, Any]) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise OnboardingError("请填写课程名称。")
    raw_slug = str(payload.get("slug") or "").strip()
    slug = raw_slug or _next_slug(workspace)
    try:
        slug = validate_slug(slug)
    except ContractError as exc:
        raise OnboardingError(
            "课程标识只能包含小写字母、数字、点、下划线和短横线，"
            "且必须以字母或数字开头。") from exc
    if any(binding.course_slug == slug for binding in workspace.courses):
        raise OnboardingError("这个课程标识已经存在，请换一个。")
    inbox = workspace.root / "inbox" / slug
    inbox.mkdir(parents=True, exist_ok=True)
    source = UpstreamSource(
        source_id="inbox", kind="lecture", layout="flat_dir",
        root=f"inbox/{slug}", prefix="", file_glob="*.md", enabled=True)
    try:
        result = init_course(
            data_dir=workspace.root, slug=slug, name=name,
            domain=str(payload.get("domain") or "").strip(),
            prefix=str(payload.get("prefix") or "").strip(),
            semester=str(payload.get("semester") or "").strip(),
            sources=[source])
    except (IngestError, ContractError, OSError, ValueError) as exc:
        try:
            if inbox.is_dir() and not any(inbox.iterdir()):
                inbox.rmdir()
        except OSError:
            pass
        raise OnboardingError(f"创建课程失败：{exc}") from exc
    return {
        "ok": True,
        "course": {
            "slug": slug,
            "name": name,
            "domain": str(payload.get("domain") or "").strip(),
            "sessions_total": int(result.get("sessions_total") or 0),
        },
        "warnings": result.get("warnings") or [],
    }
