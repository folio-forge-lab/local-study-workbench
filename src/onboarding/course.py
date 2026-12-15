# -*- coding: utf-8 -*-
"""首门空间 / 课程创建：不要求用户手写 JSON，默认绑定一个本地收件箱目录。

通用空间只写 ``course_meta.json`` 与 ``sessions_index.json``，不生成任何
学习数据（砖块 / 题库 / 掌握度）；启用 Study Pack 后按需生成。
"""
from __future__ import annotations

import base64
import binascii
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..common.atomic import atomic_write_bytes, atomic_write_json
from ..common.workspace import Workspace, now_iso, write_sessions_index
from ..contracts.models import (
    ContractError,
    CourseBinding,
    UpstreamSource,
    validate_slug,
)
from .errors import OnboardingError

SPACE_CATEGORIES = {"", "life", "project", "work", "study"}
UPLOAD_VIDEO_SUFFIXES = {".mp4", ".webm", ".mkv", ".mov", ".m4v"}
UPLOAD_AUDIO_SUFFIXES = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"}
UPLOAD_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
IMPORT_SUFFIXES = ({".pdf", ".md", ".markdown", ".txt"}
                   | UPLOAD_VIDEO_SUFFIXES | UPLOAD_AUDIO_SUFFIXES
                   | UPLOAD_IMAGE_SUFFIXES)
MAX_UPLOAD_FILES = 24
MAX_UPLOAD_BYTES = 64 * 1024 * 1024
SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")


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


def _safe_upload_name(raw: Any) -> str:
    name = Path(str(raw or "").replace("\\", "/")).name.strip()
    name = re.sub(r"[\x00-\x1f<>:\"|?*]+", "_", name).strip(". ")
    return name[:180]


def _unique_target(directory: Path, name: str) -> Path:
    target = directory / name
    if not target.exists():
        return target
    stem = target.stem
    suffix = target.suffix
    index = 1
    while True:
        candidate = directory / f"{stem}-{index}{suffix}"
        if not candidate.exists():
            return candidate
        index += 1


def _upload_kind(suffix: str) -> str:
    if suffix in UPLOAD_VIDEO_SUFFIXES:
        return "video"
    if suffix in UPLOAD_AUDIO_SUFFIXES:
        return "audio"
    if suffix == ".pdf":
        return "pdf"
    if suffix in (".md", ".markdown", ".txt"):
        return "text"
    if suffix in UPLOAD_IMAGE_SUFFIXES:
        return "image"
    return "file"


def import_space_files(workspace: Workspace, payload: dict[str, Any]) -> dict[str, Any]:
    """把网页端上传的多格式文件归档到对应空间的 materials/导入上传/ 下。"""
    payload = payload if isinstance(payload, dict) else {}
    raw_slug = str(payload.get("slug") or payload.get("course") or "").strip()
    if not raw_slug:
        raise OnboardingError("请先选择目标空间。")
    try:
        binding = workspace.binding(raw_slug)
    except Exception as exc:
        raise OnboardingError(f"未找到目标空间：{raw_slug}") from exc
    raw_files = payload.get("files")
    if not isinstance(raw_files, list):
        if payload.get("filename") or payload.get("name"):
            raw_files = [{
                "name": payload.get("filename") or payload.get("name"),
                "content_base64": payload.get("content_base64")
                or payload.get("content") or ""}]
        else:
            raw_files = []
    if not raw_files:
        raise OnboardingError("请至少选择一个文件。")
    if len(raw_files) > MAX_UPLOAD_FILES:
        raise OnboardingError(f"单次最多上传 {MAX_UPLOAD_FILES} 个文件。")
    workspace.ensure_course_layout(binding.course_slug)
    materials_dir = (workspace.course_dir(binding.course_slug)
                     / "materials").resolve()
    year = str(payload.get("year") or datetime.now().year)
    target_dir = (materials_dir / "导入上传" / year).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    imported: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    total_bytes = 0
    for index, item in enumerate(raw_files):
        if not isinstance(item, dict):
            continue
        raw_name = str(item.get("name") or item.get("filename") or "").strip()
        name = _safe_upload_name(raw_name)
        suffix = Path(name).suffix.lower()
        if not name or suffix not in IMPORT_SUFFIXES:
            errors.append({"name": raw_name or f"file-{index + 1}",
                           "error": "不支持的文件类型"})
            continue
        encoded = str(item.get("content_base64") or item.get("content")
                      or "").strip()
        if encoded.startswith("data:") and "," in encoded:
            encoded = encoded.split(",", 1)[1]
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            errors.append({"name": name, "error": "内容不是合法 Base64"})
            continue
        if not raw:
            errors.append({"name": name, "error": "空文件"})
            continue
        if len(raw) > MAX_UPLOAD_BYTES or \
                total_bytes + len(raw) > MAX_UPLOAD_BYTES * 2:
            errors.append({"name": name, "error": "文件过大"})
            continue
        total_bytes += len(raw)
        target = _unique_target(target_dir, name)
        try:
            atomic_write_bytes(target, raw)
        except OSError as exc:
            errors.append({"name": name, "error": f"写入失败：{exc}"})
            continue
        rel = target.relative_to(materials_dir).as_posix()
        imported.append({
            "name": target.name,
            "path": rel,
            "size": len(raw),
            "kind": _upload_kind(suffix),
            "url": "/api/file?course=%s&root=materials&path=%s" % (
                quote(binding.course_slug, safe=""), quote(rel, safe="/")),
        })
    if not imported and errors:
        raise OnboardingError("上传失败：" + "；".join(
            f"{item['name']}：{item['error']}" for item in errors[:3]))
    return {
        "ok": True,
        "space": {"slug": binding.course_slug,
                  "name": binding.display_name or binding.course_slug},
        "imported": imported,
        "count": len(imported),
        "errors": errors,
        "total_bytes": total_bytes,
    }


def bind_local_folder(workspace: Workspace, payload: dict[str, Any]) -> dict[str, Any]:
    """把本机已有文件夹以只读方式绑定为空间的上游来源（flat_dir）。"""
    payload = payload if isinstance(payload, dict) else {}
    slug = str(payload.get("slug") or payload.get("course") or "").strip()
    raw_path = str(payload.get("path") or "").strip().strip('"')
    if not raw_path:
        raise OnboardingError("请填写本机文件夹路径。")
    folder = Path(raw_path).expanduser()
    try:
        folder = folder.resolve()
    except OSError:
        folder = Path(raw_path)
    if not folder.is_dir():
        raise OnboardingError(f"文件夹不存在或不是目录：{raw_path}")
    file_glob = str(payload.get("file_glob") or "*.md").strip() or "*.md"
    if any(token in file_glob for token in ("/", "\\", "..")):
        raise OnboardingError("文件匹配模式只能写文件名通配符（如 *.md）。")
    source_id = str(payload.get("source_id") or "").strip().lower() \
        or "local-folder"
    if not SOURCE_ID_RE.match(source_id):
        raise OnboardingError("来源标识只能包含小写字母、数字、点、下划线和短横线。")
    if not slug:
        name = str(payload.get("name") or folder.name or "本地文件夹").strip()
        created = create_course(workspace, {
            "name": name,
            "category": str(payload.get("category") or "study"),
            "domain": str(payload.get("domain") or "")})
        slug = created["course"]["slug"]
        workspace = Workspace.open(workspace.root)
    try:
        binding = workspace.binding(slug)
    except Exception as exc:
        raise OnboardingError(f"未找到空间：{slug}") from exc
    sources = list(binding.sources or [])
    existing = next((item for item in sources
                     if item.source_id == source_id), None)
    if existing is not None:
        existing.layout = "flat_dir"
        existing.root = str(folder)
        existing.file_glob = file_glob
        existing.enabled = True
    else:
        sources.append(UpstreamSource(
            source_id=source_id, kind="lecture", layout="flat_dir",
            root=str(folder), prefix="", file_glob=file_glob, enabled=True))
    binding.sources = sources
    try:
        binding.validate()
        workspace.ensure_course_layout(binding.course_slug)
        workspace.save_binding(binding)
        _path, sessions = write_sessions_index(workspace, binding.course_slug)
    except (ContractError, OSError, ValueError) as exc:
        raise OnboardingError(f"绑定本地文件夹失败：{exc}") from exc
    return {
        "ok": True,
        "course": {"slug": binding.course_slug,
                   "name": binding.display_name or binding.course_slug},
        "source": {"source_id": source_id, "root": str(folder),
                   "file_glob": file_glob},
        "sessions_total": int((sessions.get("counts") or {}).get("total") or 0),
        "warnings": sessions.get("warnings") or [],
    }
