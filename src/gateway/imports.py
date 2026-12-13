# -*- coding: utf-8 -*-
"""标准插件导入接口：接收外部笔记包（PDF / Markdown / 知识砖 JSON / 课程元数据）。

设计原则：

* 只写工作区自身的 ``courses/<slug>/imports/<import_id>/`` 落地目录，
  不触碰任何只读上游源；
* 课程不存在时自动注册，并挂载一个指向 imports 目录的只读源，
  使后续扫描/展示有统一入口；
* 写入采用原子替换，重复导入默认拒绝，显式 ``overwrite`` 才覆盖。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote

from ..common.atomic import atomic_write_text
from ..common.workspace import Workspace
from ..contracts.models import (
    ContractError,
    CourseBinding,
    UpstreamSource,
    validate_slug,
)
from ..plugins import PluginRegistry

SCHEMA_VERSION = "1.0"
MAX_PDF_BYTES = 80 * 1024 * 1024
# Base64 膨胀 4/3，再留 16MB 给 Markdown / 砖块 / JSON 结构。
MAX_IMPORT_BYTES = int(MAX_PDF_BYTES * 4 / 3) + 16 * 1024 * 1024
MAX_TEXT_CHARS = 5 * 1024 * 1024
MAX_BRICKS = 5000
IMPORT_SOURCE_ID = "imported-bundles"
IMPORT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class BundleError(RuntimeError):
    """导入包不合法（HTTP 400）。"""

    status = 400


class BundleConflict(BundleError):
    """同名导入已存在且未显式覆盖（HTTP 409）。"""

    status = 409


@dataclass
class ImportContext:
    """交给插件 import_hooks 的上下文（统一落盘与文件清单登记）。"""

    workspace: Workspace
    payload: Mapping[str, Any]
    import_id: str
    import_dir: Path
    slug: str
    session_id: str
    overwrite: bool
    now: datetime | None
    lecture_stem: str = ""
    files: list[dict[str, Any]] = field(default_factory=list)

    def write_file(self, relative: str, data: bytes) -> None:
        target = self.import_dir / relative
        _atomic_write_bytes(target, data)
        self.files.append({
            "path": relative.replace("\\", "/"),
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        })


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def _slugify(value: Any, max_len: int = 48) -> str:
    text = re.sub(r"[^a-z0-9._-]+", "-", str(value or "").casefold()).strip("-._")
    text = re.sub(r"-{2,}", "-", text)
    if not text:
        text = "bundle"
    if not re.match(r"^[a-z0-9]", text):
        text = "b-" + text
    return text[:max_len].strip("-._") or "bundle"


def _safe_filename(value: Any, *, fallback: str = "file") -> str:
    name = Path(str(value or "").replace("\\", "/")).name
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" ._")
    return name or fallback


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-%d" % os.getpid())
    with tmp.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)


def _decode_pdf(encoded: Any) -> bytes | None:
    text = str(encoded or "").strip()
    if not text:
        return None
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise BundleError("notes.pdf_base64 不是合法 Base64。") from None
    if not data:
        return None
    if len(data) > MAX_PDF_BYTES:
        raise BundleError("PDF 超过导入大小上限（80 MB）。")
    if not data.startswith(b"%PDF-"):
        raise BundleError("notes.pdf_base64 解出的内容不是 PDF（缺少 %PDF- 头）。")
    return data


def _text_field(value: Any, name: str, *, max_chars: int = MAX_TEXT_CHARS) -> str:
    text = str(value or "")
    if len(text) > max_chars:
        raise BundleError(f"{name} 超过长度上限（{max_chars} 字符）。")
    return text


def import_schema() -> dict[str, Any]:
    """返回导入契约的人类可读摘要（供插件自检与文档同步）。"""
    return {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "endpoint": "/api/v1/import/bundle",
        "method": "POST",
        "content_type": "application/json",
        "max_bytes": MAX_IMPORT_BYTES,
        "fields": {
            "schema_version": "固定为 1.0",
            "import_id": "可选；同名重复导入返回 409，overwrite=true 可覆盖",
            "overwrite": "可选布尔值",
            "course": {
                "slug": "必填；小写字母/数字开头，可含 . _ -",
                "display_name": "可选；课程不在工作区时用于自动注册",
                "semester": "可选；优先于 metadata.session_manifest.session.semester，"
                            "缺失时落入当前活跃学期",
                "domain / prefix": "可选元数据",
                "category": "可选；life/project/work/study。生活/项目/工作仅做轻量归档，"
                            "study（或未分类）触发学习钩子",
            },
            "session": {
                "session_id": "建议填写；用于默认 import_id 与砖块文件名",
                "title / lecture_date / section": "可选元数据",
            },
            "notes": {
                "markdown": "可选文本",
                "tex": "可选文本",
                "pdf_base64": "可选；必须为 %PDF- 开头的合法 PDF",
                "pdf_name": "可选；默认 notes.pdf",
            },
            "bricks": "可选；知识砖数组，或含 bricks 数组的对象",
            "questions": "可选；题库数组（启用 Study Pack 插件后写入 "
                         "bank/question_bank.json 并重建索引）",
            "metadata": "可选；原样写入 metadata.json 的附加元数据",
        },
        "response": {
            "ok": "布尔",
            "import_id": "落地目录名",
            "course_slug": "课程 slug",
            "course_created": "是否新建课程",
            "files": "写入的文件（相对路径 / 字节数 / SHA-256）",
            "preview": "工作台 Web 的相对预览路径（/api/file?...）",
        },
        "example": {
            "schema_version": SCHEMA_VERSION,
            "course": {"slug": "linear-algebra", "display_name": "线性代数"},
            "session": {"session_id": "2026-03-05_lecture-3",
                        "title": "第 3 讲", "lecture_date": "2026-03-05"},
            "notes": {"markdown": "# 第 3 讲\n...", "pdf_base64": "<BASE64>"},
            "bricks": [{"brick_id": "2026-03-05_lecture-3#b001",
                        "title": "示例知识砖", "kind": "theorem",
                        "body_md": "..."}],
        },
    }


def _normalize_bricks(raw: Any, session_id: str) -> tuple[dict[str, Any] | None, str]:
    if raw is None:
        return None, ""
    if isinstance(raw, list):
        document: dict[str, Any] = {"bricks": raw}
    elif isinstance(raw, Mapping):
        document = dict(raw)
    else:
        raise BundleError("bricks 必须是数组或对象。")
    bricks = document.get("bricks")
    if bricks is None:
        bricks = []
    if not isinstance(bricks, list):
        raise BundleError("bricks.bricks 必须是数组。")
    if len(bricks) > MAX_BRICKS:
        raise BundleError(f"知识砖数量超过上限（{MAX_BRICKS}）。")
    cleaned: list[dict[str, Any]] = []
    for index, item in enumerate(bricks, start=1):
        if not isinstance(item, Mapping):
            raise BundleError(f"第 {index} 块知识砖不是对象。")
        brick = dict(item)
        brick_id = str(brick.get("brick_id") or "").strip()
        title = str(brick.get("title") or "").strip()
        if not brick_id or not title:
            raise BundleError(f"第 {index} 块知识砖缺少 brick_id 或 title。")
        cleaned.append(brick)
    lecture_stem = str(document.get("lecture_stem") or session_id or "imported").strip()
    document.update({
        "schema_version": str(document.get("schema_version") or SCHEMA_VERSION),
        "lecture_stem": lecture_stem,
        "brick_count": len(cleaned),
        "bricks": cleaned,
    })
    return document, lecture_stem


def _ensure_course(workspace: Workspace, *, slug: str, display_name: str,
                   domain: str, prefix: str, semester: str,
                   category: str = "") -> bool:
    workspace.ensure_course_layout(slug, semester or None)
    if workspace._find_binding(slug, semester or None) is not None:
        return False
    course_dir = workspace.course_dir(slug, semester or None)
    try:
        root_rel = course_dir.resolve().relative_to(
            workspace.root.resolve()).as_posix()
    except ValueError:
        root_rel = f"courses/{slug}"
    binding = CourseBinding(
        course_slug=slug,
        display_name=display_name or slug,
        domain=domain,
        prefix=prefix,
        semester=semester,
        category=str(category or "").strip().lower(),
        sources=[UpstreamSource(
            source_id=IMPORT_SOURCE_ID,
            kind="lecture",
            layout="flat_dir",
            root=f"{root_rel}/imports",
            prefix="",
            file_glob="*.md",
            enabled=True,
        )],
    )
    binding.validate()
    workspace.save_binding(binding)
    return True


def import_bundle(workspace: Workspace, payload: Mapping[str, Any], *,
                  now: datetime | None = None,
                  registry: PluginRegistry | None = None) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise BundleError("请求体必须是 JSON 对象。")
    schema_version = str(payload.get("schema_version") or SCHEMA_VERSION)
    if schema_version != SCHEMA_VERSION:
        raise BundleError(f"不支持的 schema_version：{schema_version}")

    course_raw = payload.get("course")
    if isinstance(course_raw, Mapping):
        course_info = dict(course_raw)
    elif isinstance(course_raw, str):
        course_info = {"slug": course_raw}
    else:
        course_info = {}
    slug = str(course_info.get("slug")
               or course_info.get("course_slug")
               or payload.get("course_slug") or "").strip()
    if not slug:
        raise BundleError("缺少 course.slug。")
    try:
        slug = validate_slug(slug)
    except ContractError as exc:
        raise BundleError(str(exc)) from None

    session = payload.get("session")
    session = dict(session) if isinstance(session, Mapping) else {}
    session_id = str(session.get("session_id") or payload.get("session_id")
                     or "").strip() or "session"
    display_name = str(course_info.get("display_name") or "").strip()
    title = str(session.get("title") or "").strip()
    domain = str(course_info.get("domain") or "").strip()
    prefix = str(course_info.get("prefix") or "").strip()
    metadata = payload.get("metadata")
    metadata = dict(metadata) if isinstance(metadata, Mapping) else {}
    manifest_hint = metadata.get("session_manifest")
    manifest_hint = (dict(manifest_hint)
                     if isinstance(manifest_hint, Mapping) else {})
    manifest_session = manifest_hint.get("session")
    manifest_session = (dict(manifest_session)
                        if isinstance(manifest_session, Mapping) else {})
    semester = str(course_info.get("semester")
                   or manifest_session.get("semester")
                   or session.get("semester") or "").strip()
    semester_warnings: list[str] = []
    if not semester:
        semester = str(workspace.active_semester or "").strip()
    if semester and semester not in {
            entry.get("id") for entry in
            workspace.semesters.get("semesters") or []}:
        workspace.register_semester(semester)
        semester_warnings.append(
            f"已登记新的学期路由：{semester}；如非预期请调整导入包。")
    if not display_name:
        display_name = title or slug

    raw_id = payload.get("import_id") or payload.get("bundle_id") or ""
    if str(raw_id).strip():
        import_id = _slugify(raw_id, 64)
    else:
        date = str(session.get("lecture_date") or "").strip()[:10] or \
            (now or datetime.now()).strftime("%Y-%m-%d")
        digest = hashlib.sha256(
            f"{slug}/{session_id}".encode("utf-8")).hexdigest()[:8]
        import_id = _slugify(f"{date}-{session_id}-{digest}", 64)
    if not IMPORT_ID_RE.match(import_id):
        raise BundleError(f"import_id 非法：{import_id!r}")

    overwrite = bool(payload.get("overwrite"))
    import_dir = workspace.paths(slug, semester or None)["imports_dir"] / \
        import_id
    existing = import_dir.is_dir()
    if existing and not overwrite:
        raise BundleConflict(
            f"导入 {import_id} 已存在；如需覆盖请设置 overwrite=true。")
    import_dir.mkdir(parents=True, exist_ok=True)

    ctx = ImportContext(
        workspace=workspace, payload=payload, import_id=import_id,
        import_dir=import_dir, slug=slug, session_id=session_id,
        overwrite=overwrite, now=now)
    write_file = ctx.write_file

    notes = payload.get("notes")
    notes = dict(notes) if isinstance(notes, Mapping) else {}
    markdown = _text_field(notes.get("markdown"), "notes.markdown")
    tex = _text_field(notes.get("tex"), "notes.tex")
    if markdown:
        write_file("notes/notes.md", markdown.encode("utf-8"))
    if tex:
        write_file("notes/notes.tex", tex.encode("utf-8"))
    pdf_bytes = _decode_pdf(notes.get("pdf_base64")
                            or payload.get("pdf_base64"))
    pdf_name = ""
    if pdf_bytes:
        pdf_name = _safe_filename(notes.get("pdf_name") or "notes.pdf",
                                  fallback="notes.pdf")
        if not pdf_name.lower().endswith(".pdf"):
            pdf_name += ".pdf"
        write_file(f"notes/{pdf_name}", pdf_bytes)

    registry = registry or PluginRegistry(workspace.root)
    existing_binding = workspace._find_binding(slug, semester or None)
    if existing_binding is not None:
        category = str(existing_binding.category or "").strip().lower()
    else:
        category = str(course_info.get("category") or "").strip().lower()
    if category not in ("", "life", "project", "work", "study"):
        category = ""
    # 未分类（""）沿用历史契约（按学习内容处理）；生活 / 项目 / 工作只做轻量归档。
    study_like = category in ("", "study")
    hook_summaries: dict[str, dict[str, Any]] = {}
    hook_warnings: list[str] = []
    archived_payloads: list[str] = []
    hook_table = registry.import_hooks()
    learning_keys = ("bricks", "questions")
    if not study_like:
        # 生活 / 项目 / 工作空间：学习载荷只做原始归档，其它插件的通用钩子照常。
        for hook_id in learning_keys:
            if hook_id not in payload:
                continue
            blob = (json.dumps(payload.get(hook_id), ensure_ascii=False,
                               indent=2) + "\n").encode("utf-8")
            write_file(f"payload/{hook_id}.json", blob)
            archived_payloads.append(hook_id)
            hook_warnings.append(
                "空间分类为 %s：%s 仅做原始载荷归档，未触发学习结构化处理。"
                % (category, hook_id))
        hook_order = [hook_id for hook_id in hook_table
                      if hook_id not in learning_keys and hook_id in payload]
        legacy_fallback = False
    else:
        hook_order = [hook_id for hook_id in learning_keys
                      if hook_id in payload or hook_id in hook_table]
        hook_order += [hook_id for hook_id in hook_table
                       if hook_id not in hook_order and hook_id in payload]
        legacy_fallback = True
    for hook_id in hook_order:
        if hook_id not in payload:
            continue
        hook = hook_table.get(hook_id)
        if hook is None:
            if not legacy_fallback:
                continue
            if hook_id == "bricks":
                # 插件未启用时的契约兜底：知识砖仍只存档，不并入复习状态。
                bricks_doc, fallback_stem = _normalize_bricks(
                    payload.get("bricks"), session_id)
                if bricks_doc is not None:
                    brick_name = _safe_filename(
                        f"{fallback_stem}.bricks.json",
                        fallback="imported.bricks.json")
                    if not brick_name.endswith(".bricks.json"):
                        brick_name += ".bricks.json"
                    write_file(f"bricks/{brick_name}", json.dumps(
                        bricks_doc, ensure_ascii=False, indent=2
                    ).encode("utf-8") + b"\n")
                    hook_summaries["bricks"] = {
                        "count": len(bricks_doc.get("bricks") or []),
                        "lecture_stem": fallback_stem,
                    }
            else:
                hook_warnings.append(
                    "questions 未写入：启用 Study Pack 插件后由题库导入钩子处理。")
            continue
        try:
            result = hook(ctx) or {}
        except BundleError:
            raise
        except (ValueError, ContractError) as exc:
            raise BundleError(str(exc)) from None
        summary = result.get("summary") if isinstance(result, dict) else None
        hook_summaries[hook_id] = summary if isinstance(summary, dict) else {}
        if isinstance(result, dict):
            hook_warnings.extend(str(item) for item in
                                 result.get("warnings") or [])

    metadata = payload.get("metadata")
    metadata = dict(metadata) if isinstance(metadata, Mapping) else {}
    bricks_summary = hook_summaries.get("bricks") or {}
    record = {
        "schema_version": SCHEMA_VERSION,
        "import_id": import_id,
        "received_at": _stamp(now),
        "source": str(payload.get("source") or "plugin"),
        "course": {
            "slug": slug,
            "display_name": display_name,
            "domain": domain,
            "prefix": prefix,
            "semester": semester,
            "category": category,
        },
        "session": session,
        "metadata": metadata,
        "notes": {"markdown": bool(markdown), "tex": bool(tex),
                  "pdf": pdf_name},
        "bricks": {"count": int(bricks_summary.get("count") or 0),
                   "lecture_stem": str(bricks_summary.get("lecture_stem")
                                       or "")},
        "study_import": study_like,
        "archived_payloads": archived_payloads,
        "files": ctx.files,
    }
    if "questions" in hook_summaries:
        record["questions"] = dict(hook_summaries["questions"])
    atomic_write_text(import_dir / "metadata.json",
                      json.dumps(record, ensure_ascii=False, indent=2) + "\n")

    course_created = _ensure_course(
        workspace, slug=slug, display_name=display_name, domain=domain,
        prefix=prefix, semester=semester, category=category)
    warnings = list(semester_warnings) + list(hook_warnings)
    if not markdown and not pdf_bytes and "bricks" not in hook_summaries \
            and "questions" not in hook_summaries and not archived_payloads:
        warnings.append(
            "导入包未包含 Markdown / PDF / 知识砖 / 题库，仅写入元数据。")

    preview: dict[str, str] = {}
    if pdf_name:
        preview["pdf"] = "/api/file?course=%s&root=imports&path=%s" % (
            quote(slug, safe=""),
            quote(f"{import_id}/notes/{pdf_name}", safe="/"))
    if markdown:
        preview["markdown"] = "/api/file?course=%s&root=imports&path=%s" % (
            quote(slug, safe=""),
            quote(f"{import_id}/notes/notes.md", safe="/"))
    return {
        "ok": True,
        "import_id": import_id,
        "course_slug": slug,
        "course_created": course_created,
        "overwritten": existing,
        "files": ctx.files,
        "preview": preview,
        "warnings": warnings,
    }
