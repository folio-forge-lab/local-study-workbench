# -*- coding: utf-8 -*-
"""工作区解析与上游只读扫描。

* ``--data-dir`` / ``STUDY_WORKBENCH_DATA_DIR`` 解析工作区根；
* 标准布局：``<data_dir>/courses/<course_slug>/``；
* 上游 ``core_output`` 与 ``flat_dir`` 均以**只读**方式扫描，
  绝不写入、移动或删除上游目录中的任何文件。
"""
from __future__ import annotations

import contextvars
from contextlib import contextmanager
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

_REQUEST_CACHE: contextvars.ContextVar[dict[tuple[Any, ...], Any] | None] = \
    contextvars.ContextVar("folio_request_read_cache", default=None)
_CACHE_MISSING = object()


@contextmanager
def request_read_cache():
    """在单次只读聚合请求内共享只读反序列化结果，退出作用域即销毁。"""
    current = _REQUEST_CACHE.get()
    if current is not None:
        yield current
        return
    bucket: dict[tuple[Any, ...], Any] = {}
    token = _REQUEST_CACHE.set(bucket)
    try:
        yield bucket
    finally:
        _REQUEST_CACHE.reset(token)


def cache_get(key: tuple[Any, ...], default: Any = _CACHE_MISSING) -> Any:
    bucket = _REQUEST_CACHE.get()
    if bucket is None:
        return default
    return bucket.get(key, default)


def cache_set(key: tuple[Any, ...], value: Any) -> Any:
    bucket = _REQUEST_CACHE.get()
    if bucket is not None:
        bucket[key] = value
    return value

from .atomic import atomic_write_json
from .paths import expand_workspace_config_paths, resolve_workspace_path
from . import semesters as semester_registry
from ..contracts.models import (
    ContractError,
    CourseBinding,
    SessionIndexEntry,
    UpstreamSource,
    load_course_bindings,
    validate_slug,
)

DATA_DIR_ENV = "STUDY_WORKBENCH_DATA_DIR"
DEFAULT_DATA_DIR = "data"
COURSES_DIRNAME = "courses"
COMPENDIUM_DIR = "_compendium"
FLAT_EXCLUDE = {"tasks.md", "lecture_tasks.md", "context_bundle.md", "README.md"}
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
SCHEMA_VERSION = "1.0"


class WorkspaceError(RuntimeError):
    pass


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def resolve_data_dir(cli_value: str | Path | None = None) -> Path:
    raw = str(cli_value) if cli_value else (
        os.environ.get(DATA_DIR_ENV) or DEFAULT_DATA_DIR)
    return Path(raw).expanduser().resolve()


def standard_course_paths(course_dir: Path) -> dict[str, Path]:
    return {
        "course_meta": course_dir / "course_meta.json",
        "sessions_index": course_dir / "sessions_index.json",
        "bricks_dir": course_dir / "bricks",
        "bricks_index": course_dir / "bricks" / "bricks_index.json",
        "mastery": course_dir / "mastery.json",
        "cheatsheets_dir": course_dir / "cheatsheets",
        "knowledge_map_dir": course_dir / "knowledge_map",
        "kp_sources": course_dir / "knowledge_map" / "kp_sources.json",
        "bank_dir": course_dir / "bank",
        "question_bank": course_dir / "bank" / "question_bank.json",
        "wrong_book": course_dir / "bank" / "wrong_book.json",
        "fts_db": course_dir / "bank" / "kb_fts.sqlite",
        "materials_dir": course_dir / "materials",
        "imports_dir": course_dir / "imports",
    }


def _read_json_tolerant(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _relative_posix(path: Path, base: Path) -> str:
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return ""


def _has_semester_buckets(root: Path) -> bool:
    base = Path(root) / COURSES_DIRNAME
    if not base.is_dir():
        return False
    for child in base.iterdir():
        if not child.is_dir() or child.name.startswith((".", "_")):
            continue
        if (child / "course_meta.json").is_file() or \
                (child / "sessions_index.json").is_file():
            continue
        if any((grand / "course_meta.json").is_file() or
               (grand / "sessions_index.json").is_file() or
               (grand / "bricks").is_dir()
               for grand in child.iterdir() if grand.is_dir()):
            return True
    return False


@dataclass
class Workspace:
    root: Path
    workspace: dict[str, Any] = field(default_factory=dict)
    # ``courses`` 是当前学期视图；``all_courses`` 保留跨学期全量绑定。
    courses: list[CourseBinding] = field(default_factory=list)
    all_courses: list[CourseBinding] = field(default_factory=list)
    semesters: dict[str, Any] = field(default_factory=dict)
    semester_id: str = ""
    active_semester: str = ""
    layout_mode: str = "legacy"
    include_archived: bool = False

    @classmethod
    def open(cls, data_dir: str | Path | None = None,
             semester: str | None = None,
             include_archived: bool = False) -> "Workspace":
        root = resolve_data_dir(data_dir)
        workspace = _read_json_tolerant(root / "workspace.json") if \
            (root / "workspace.json").is_file() else {}
        workspace = expand_workspace_config_paths(workspace, root)
        courses_path = root / "courses.json"
        all_courses: list[CourseBinding] = []
        if courses_path.is_file():
            all_courses = load_course_bindings(courses_path,
                                               workspace_root=root)
        registry = semester_registry.load_registry(root, all_courses)
        active = str(registry.get("active") or "")
        requested = semester_registry.resolve_id(registry, semester) \
            if str(semester or "").strip() else active
        view = [binding for binding in all_courses
                if (semester_registry.normalize_id_safe(binding.semester) or
                    active) == requested
                and (include_archived or not binding.archived)]
        layout_mode = "legacy"
        semesters_file = semester_registry.registry_path(root).is_file()
        if semesters_file or _has_semester_buckets(root):
            layout_mode = "semester"
        return cls(root=root, workspace=workspace,
                   courses=view, all_courses=list(all_courses),
                   semesters=registry, semester_id=requested,
                   active_semester=active, layout_mode=layout_mode,
                   include_archived=bool(include_archived))

    # ------------------------------------------------------------ 学期 ----
    def semester_entry(self, semester_id: str | None = None
                       ) -> dict[str, Any]:
        entry = semester_registry.find_entry(
            self.semesters, semester_id or self.semester_id)
        return entry or {}

    def semester_start_date(self, semester_id: str | None = None) -> str:
        return str(self.semester_entry(semester_id).get("start_date") or "")

    def teaching_week(self, semester_id: str | None = None,
                      now: Any = None) -> int | None:
        return semester_registry.teaching_week(
            self.semester_start_date(semester_id), now)

    def semester_view(self) -> dict[str, Any]:
        view = semester_registry.semester_view(self.semesters)
        view["current"] = self.semester_id
        view["layout"] = self.layout_mode
        return view

    def semester_of(self, binding_or_slug: Any) -> str:
        binding = binding_or_slug
        if isinstance(binding_or_slug, str):
            binding = self.binding_any(binding_or_slug)
        semester = semester_registry.normalize_id_safe(
            getattr(binding, "semester", "") if binding else "")
        return semester or self.active_semester

    def courses_for(self, semester_id: str | None = None,
                    include_archived: bool | None = None
                    ) -> list[CourseBinding]:
        wanted = semester_registry.resolve_id(
            self.semesters, semester_id or self.semester_id)
        show_archived = self.include_archived if include_archived is None \
            else bool(include_archived)
        return [binding for binding in self.all_courses
                if self.semester_of(binding) == wanted
                and (show_archived or not binding.archived)]

    def set_active_semester(self, semester_id: str) -> dict[str, Any]:
        registry = dict(self.semesters)
        registry["semesters"] = [dict(entry)
                                 for entry in self.semesters.get("semesters")
                                 or []]
        semester_registry.set_active(registry, semester_id)
        self.semesters = semester_registry.save_registry(self.root, registry)
        self.active_semester = str(self.semesters.get("active") or "")
        return self.semesters

    def register_semester(self, semester_id: str, *, display_name: str = "",
                          start_date: str = "",
                          aliases: list[str] | None = None,
                          ) -> dict[str, Any]:
        registry = dict(self.semesters)
        registry["semesters"] = [dict(entry)
                                 for entry in self.semesters.get("semesters")
                                 or []]
        entry, created = semester_registry.ensure_semester(
            registry, semester_id, display_name=display_name,
            start_date=start_date, aliases=aliases or [])
        if not created and (display_name or start_date):
            semester_registry.update_semester(
                registry, entry["id"],
                display_name=display_name or None,
                start_date=start_date or None,
                aliases=aliases if aliases is not None else None)
        self.semesters = semester_registry.save_registry(self.root, registry)
        return self.semesters

    def ensure_workspace_files(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / COURSES_DIRNAME).mkdir(parents=True, exist_ok=True)
        workspace_path = self.root / "workspace.json"
        if not workspace_path.is_file():
            stamp = now_iso()
            atomic_write_json(workspace_path, {
                "schema_version": SCHEMA_VERSION,
                "workspace_name": self.root.name or "study-workspace",
                "timezone": "UTC",
                "layout": "courses/<semester>/<course_slug>",
                "upstream_policy": "read_only",
                "created_at": stamp,
                "updated_at": stamp,
            })
        courses_path = self.root / "courses.json"
        if not courses_path.is_file():
            atomic_write_json(courses_path, {
                "schema_version": SCHEMA_VERSION,
                "updated_at": now_iso(),
                "courses": [],
            })
        self.semesters = semester_registry.load_registry(
            self.root, self.all_courses or self.courses, create=True)

    def course_dir(self, slug: str, semester: str | None = None) -> Path:
        wanted = validate_slug(slug)
        binding = self._find_binding(wanted, semester)
        semester_id = ""
        if binding is not None:
            semester_id = self.semester_of(binding)
        elif semester:
            semester_id = semester_registry.normalize_id_safe(semester)
        elif self.layout_mode == "semester":
            semester_id = self.semester_id
        base = self.root / COURSES_DIRNAME
        if semester_id and semester_registry.normalize_id_safe(semester_id):
            bucket = base / semester_id / wanted
            legacy = base / wanted
            if bucket.is_dir():
                return bucket
            if legacy.is_dir():
                return legacy
            # 显式指定历史/新学期的导入必须落进该学期分桶；旧工作区的
            # 活跃学期继续写原路径，直到执行迁移工具。
            explicit_new = (
                bool(semester) and semester_registry.resolve_id(
                    self.semesters, semester) != self.active_semester) or (
                binding is not None and semester_id != self.active_semester)
            return bucket if (self.layout_mode == "semester" or explicit_new) \
                else legacy
        return base / wanted


    def paths(self, slug: str, semester: str | None = None) -> dict[str, Path]:
        return standard_course_paths(self.course_dir(slug, semester))

    def ensure_course_layout(self, slug: str,
                             semester: str | None = None) -> dict[str, Path]:
        paths = self.paths(slug, semester)
        for key in ("bricks_dir", "cheatsheets_dir", "knowledge_map_dir",
                    "bank_dir", "materials_dir", "imports_dir"):
            paths[key].mkdir(parents=True, exist_ok=True)
        return paths

    def _find_binding(self, slug: str,
                      semester: str | None = None) -> CourseBinding | None:
        if semester:
            wanted_semester = semester_registry.resolve_id(
                self.semesters, semester)
            for binding in self.all_courses:
                if binding.course_slug == slug and \
                        self.semester_of(binding) == wanted_semester:
                    return binding
            return None
        for binding in self.courses:
            if binding.course_slug == slug:
                return binding
        for binding in self.all_courses:
            if binding.course_slug == slug:
                return binding
        return None

    def binding_any(self, slug: str) -> CourseBinding | None:
        try:
            return self._find_binding(validate_slug(slug))
        except ContractError:
            return None

    def binding(self, slug: str, semester: str | None = None) -> CourseBinding:
        wanted = validate_slug(slug)
        binding = self._find_binding(wanted, semester)
        if binding is not None:
            return binding
        raise WorkspaceError(
            f"空间 {wanted} 尚未注册；请先在「空间与资料」新建空间。")

    def save_binding(self, binding: CourseBinding) -> None:
        binding.validate()
        if not binding.semester:
            binding.semester = self.active_semester or self.semester_id
        courses_path = self.root / "courses.json"
        raw = _read_json_tolerant(courses_path) if courses_path.is_file() else {}
        raw.setdefault("schema_version", SCHEMA_VERSION)
        raw.setdefault("courses", [])
        entries: list[dict[str, Any]] = [
            item for item in raw.get("courses") or [] if isinstance(item, dict)]
        replaced = False
        wanted_semester = semester_registry.normalize_id_safe(
            binding.semester)
        for index, item in enumerate(entries):
            existing_semester = semester_registry.normalize_id_safe(
                item.get("semester"))
            if (str(item.get("course_slug") or "").strip() ==
                    binding.course_slug and
                    existing_semester == wanted_semester):
                merged = dict(item)
                merged.update(binding.to_dict())
                entries[index] = merged
                replaced = True
                break
        if not replaced:
            entries.append(binding.to_dict())
        raw["courses"] = entries
        raw["updated_at"] = now_iso()
        atomic_write_json(courses_path, raw)
        for index, existing in enumerate(self.all_courses):
            if existing.course_slug == binding.course_slug and \
                    semester_registry.normalize_id_safe(
                        existing.semester) == wanted_semester:
                self.all_courses[index] = binding
                break
        else:
            self.all_courses.append(binding)
        same_semester = self.semester_of(binding) == self.semester_id
        visible = same_semester and (self.include_archived or
                                     not binding.archived)
        found = None
        for index, existing in enumerate(self.courses):
            if existing.course_slug == binding.course_slug and \
                    semester_registry.normalize_id_safe(
                        existing.semester) == wanted_semester:
                found = index
                break
        if visible:
            if found is None:
                self.courses.append(binding)
            else:
                self.courses[found] = binding
        elif found is not None:
            self.courses.pop(found)


def resolve_source_root(source: UpstreamSource, workspace_root: Path) -> Path:
    root = Path(str(resolve_workspace_path(source.root, workspace_root))
                ).expanduser()
    if not root.is_absolute():
        root = (workspace_root / root).resolve()
    else:
        root = root.resolve()
    return root


def scan_compendium(source: UpstreamSource, workspace_root: Path) -> dict[str, Any] | None:
    root = resolve_source_root(source, workspace_root)
    comp_dir = root / source.prefix / COMPENDIUM_DIR
    manifest_path = comp_dir / "compendium_manifest.json"
    if not manifest_path.is_file():
        return None
    data = _read_json_tolerant(manifest_path)
    if not data:
        return None
    outputs = data.get("outputs") if isinstance(data.get("outputs"), dict) else {}
    rel_dir = Path(source.prefix) / COMPENDIUM_DIR

    def _out(name: str) -> str:
        value = str(outputs.get(name) or "").strip()
        return (rel_dir / value).as_posix() if value else ""

    return {
        "manifest_path": (rel_dir / "compendium_manifest.json").as_posix(),
        "generated_at": str(data.get("generated_at") or ""),
        "prefix": str(data.get("prefix") or source.prefix),
        "lecture_count": len(data.get("lectures") or []),
        "markdown": _out("markdown"),
        "pdf": _out("pdf"),
        "manifest_sha256": _sha256_file(manifest_path),
    }


def scan_core_output_source(source: UpstreamSource, workspace_root: Path,
                            ) -> tuple[list[SessionIndexEntry], dict[str, Any] | None, list[str]]:
    """只读扫描 output/<prefix>/<session_id>/session_manifest.json。"""
    root = resolve_source_root(source, workspace_root)
    warnings: list[str] = []
    entries: list[SessionIndexEntry] = []
    prefix_root = root / source.prefix
    if not prefix_root.is_dir():
        warnings.append(
            f"core_output 源 {source.source_id} 缺少目录：{prefix_root}")
        return entries, None, warnings
    for session_dir in sorted(prefix_root.iterdir()):
        if not session_dir.is_dir():
            continue
        name = session_dir.name
        if name == COMPENDIUM_DIR or name.startswith(".") or name.startswith("_"):
            continue
        manifest_path = session_dir / "session_manifest.json"
        if not manifest_path.is_file():
            warnings.append(f"{source.source_id}/{name}：缺少 session_manifest.json，已跳过。")
            continue
        data = _read_json_tolerant(manifest_path)
        session = data.get("session") if isinstance(data.get("session"), dict) else {}
        if data.get("skipped") is True or data.get("empty") is True or \
                str(session.get("status") or "") in ("skipped", "empty"):
            warnings.append(f"{source.source_id}/{name}：清单标记 skipped/empty，已跳过。")
            continue
        artifacts = data.get("artifacts") if isinstance(data.get("artifacts"), dict) else {}
        compile_info = data.get("compile") if isinstance(data.get("compile"), dict) else {}
        rel_base = Path(source.prefix) / name

        def _artifact(item_name: str) -> str:
            item = artifacts.get(item_name)
            if isinstance(item, dict):
                raw_path = str(item.get("path") or "").strip()
                if raw_path:
                    return (rel_base / raw_path).as_posix()
            return ""

        entry = SessionIndexEntry(
            session_id=str(session.get("session_id") or name),
            source_id=source.source_id,
            source_kind=source.kind,
            layout="core_output",
            title=str(session.get("title") or name),
            lecture_date=str(session.get("lecture_date") or ""),
            section=str(session.get("section") or ""),
            domain=str(session.get("domain") or ""),
            media_kind=str(session.get("media_kind") or ""),
            notes_prefix=str(session.get("notes_prefix") or source.prefix),
            manifest_path=(rel_base / "session_manifest.json").as_posix(),
            notes_markdown=_artifact("notes_markdown"),
            notes_tex=_artifact("notes_tex"),
            notes_pdf=_artifact("notes_pdf"),
            bricks_file="",
            manifest_sha256=_sha256_file(manifest_path),
            generated_at=str(data.get("generated_at") or ""),
            pipeline_version=str(data.get("pipeline_version") or ""),
            status=str(compile_info.get("status") or "ok"),
            warnings=[str(item) for item in compile_info.get("warnings") or []],
        )
        entry.validate()
        entries.append(entry)
    return entries, scan_compendium(source, workspace_root), warnings


def parse_flat_stem(stem: str) -> tuple[str, str, str]:
    """从扁平讲义文件名推导 (lecture_date, section, title)。"""
    parts = stem.split("_")
    if len(parts) >= 2 and DATE_RE.fullmatch(parts[1] or ""):
        lecture_date = parts[1]
        section = parts[2] if len(parts) >= 3 else ""
        title = "_".join(parts[3:]) if len(parts) > 3 else ""
        return lecture_date, section, title or stem
    match = DATE_RE.search(stem)
    return (match.group(0) if match else ""), "", stem


def scan_flat_dir_source(source: UpstreamSource, workspace_root: Path,
                         ) -> tuple[list[SessionIndexEntry], list[str]]:
    """只读扫描扁平讲义目录（*.md + 同名 .tex / .bricks.json 伴生文件）。"""
    root = resolve_source_root(source, workspace_root)
    warnings: list[str] = []
    entries: list[SessionIndexEntry] = []
    if not root.is_dir():
        warnings.append(f"flat_dir 源 {source.source_id} 缺少目录：{root}")
        return entries, warnings
    pattern = source.file_glob or "*.md"
    for path in sorted(root.glob(pattern)):
        if not path.is_file() or path.name in FLAT_EXCLUDE:
            continue
        stem = path.stem
        lecture_date, section, title = parse_flat_stem(stem)
        sidecar = path.with_name(stem + ".bricks.json")
        tex = path.with_name(stem + ".tex")
        pdf = root / "PDF" / (stem + ".pdf")
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        entry = SessionIndexEntry(
            session_id=stem,
            source_id=source.source_id,
            source_kind=source.kind,
            layout="flat_dir",
            title=title,
            lecture_date=lecture_date,
            section=section,
            domain="",
            media_kind="",
            notes_prefix="",
            manifest_path=_relative_posix(path, root),
            notes_markdown=_relative_posix(path, root),
            notes_tex=_relative_posix(tex, root) if tex.is_file() else "",
            notes_pdf=_relative_posix(pdf, root) if pdf.is_file() else "",
            bricks_file=_relative_posix(sidecar, root) if sidecar.is_file() else "",
            manifest_sha256="",
            generated_at=datetime.fromtimestamp(mtime).astimezone().isoformat(
                timespec="seconds") if mtime else "",
            pipeline_version="",
            status="ok",
            warnings=[],
        )
        entry.validate()
        entries.append(entry)
    return entries, warnings


def build_sessions_index(workspace: Workspace, slug: str) -> dict[str, Any]:
    """扫描课程绑定的全部启用源，返回 sessions_index 载荷（不落盘）。"""
    binding = workspace.binding(slug)
    all_entries: list[SessionIndexEntry] = []
    source_reports: list[dict[str, Any]] = []
    warnings: list[str] = []
    for source in binding.enabled_sources():
        compendium: dict[str, Any] | None = None
        source_warnings: list[str] = []
        if source.layout == "core_output":
            entries, compendium, source_warnings = scan_core_output_source(
                source, workspace.root)
        elif source.layout == "flat_dir":
            entries, source_warnings = scan_flat_dir_source(source, workspace.root)
        else:  # 契约校验已拦截，此处仅兜底
            raise WorkspaceError(
                f"源 {source.source_id} 的 layout 不受支持：{source.layout}")
        all_entries.extend(entries)
        warnings.extend(source_warnings)
        source_reports.append({
            "source_id": source.source_id,
            "kind": source.kind,
            "layout": source.layout,
            "root": source.root,
            "prefix": source.prefix,
            "file_glob": source.file_glob if source.layout == "flat_dir" else "",
            "session_count": len(entries),
            "compendium": compendium,
        })
    all_entries.sort(key=lambda item: (
        item.lecture_date or "9999-99-99", item.session_id, item.source_id))
    return {
        "schema_version": SCHEMA_VERSION,
        "course_slug": binding.course_slug,
        "generated_at": now_iso(),
        "sources": source_reports,
        "counts": {
            "total": len(all_entries),
            "by_source": {report["source_id"]: report["session_count"]
                          for report in source_reports},
        },
        "sessions": [entry.to_dict() for entry in all_entries],
        "warnings": warnings,
    }


def write_sessions_index(workspace: Workspace, slug: str,
                         payload: dict[str, Any] | None = None,
                         ) -> tuple[Path, dict[str, Any]]:
    if payload is None:
        payload = build_sessions_index(workspace, slug)
    target = workspace.paths(slug)["sessions_index"]
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(target, payload)
    return target, payload
