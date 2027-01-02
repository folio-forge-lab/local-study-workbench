# -*- coding: utf-8 -*-
"""工作台数据契约：dataclass 模型、加载校验与默认值兼容。

设计原则：

* 加载上游文件时忽略未知字段、缺失字段回填默认值（向后兼容）；
* 写出时只输出本契约定义的规范字段；
* ``validate()`` 在入库与消费前强制执行，错误统一抛 ``ContractError``。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from ..common.paths import resolve_workspace_path

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
SOURCE_KINDS = ("lecture", "recitation")
SOURCE_LAYOUTS = ("core_output", "flat_dir")
MASTERY_STATUSES = ("", "red", "yellow", "green")
# pending_confirm：上游抽取的待核验条目（不进提醒/日历，收件箱确认后才转 pending）；
# ignored：收件箱忽略，与 dropped 同属终态语义。
DDL_STATUSES = ("pending", "completed", "dropped", "cancelled", "archived",
                "deleted", "pending_confirm", "ignored")
NOTIFY_STATUSES = ("pending", "queued", "sending", "sent", "dropped", "failed", "skipped")
WATCH_EVENT_STATUSES = ("new", "queued", "confirmed", "ignored", "dropped")
SRS_DEFAULT_EASE = 2.5
SRS_MIN_EASE = 1.3

STATUS_ALIASES = {
    "red": "red", "红": "red", "红灯": "red", "不会": "red", "未掌握": "red",
    "yellow": "yellow", "黄": "yellow", "黄灯": "yellow", "模糊": "yellow", "半懂": "yellow",
    "green": "green", "绿": "green", "绿灯": "green", "掌握": "green", "已掌握": "green",
}


class ContractError(RuntimeError):
    """契约校验失败。"""


def _text(value: Any, default: str = "") -> str:
    return default if value is None else str(value)


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _seconds(value: Any) -> float | None:
    """可选时间戳秒数：数字或 mm:ss / hh:mm:ss 文本，非法值回退 None。"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return max(0.0, float(value))
    text = str(value).strip()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    parts = text.split(":")
    if len(parts) not in (2, 3) or not all(part.strip().isdigit()
                                          for part in parts):
        return None
    nums = [int(part) for part in parts]
    if len(nums) == 2:
        return float(nums[0] * 60 + nums[1])
    return float(nums[0] * 3600 + nums[1] * 60 + nums[2])


def _bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "是")
    return bool(value)


def _bool_or_none(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        raw = value.strip().lower()
        if raw in ("", "unknown", "none"):
            return None
        return raw in ("1", "true", "yes", "on", "是")
    return bool(value)


def _list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _str_list(value: Any) -> list[str]:
    return [str(item) for item in _list(value) if str(item).strip()]


def _optional_text(value: Any) -> str | None:
    raw = _text(value).strip()
    return raw or None


def span_moment(value: Any, *, is_end: bool) -> datetime | None:
    """解析起止时间字符串；仅日期时起点取 00:00、终点按 23:59 处理。"""
    raw = _text(value).strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    try:
        day = datetime.strptime(raw, "%Y-%m-%d")
    except ValueError:
        pass
    else:
        return day.replace(hour=23, minute=59) if is_end else day
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _load_json(path: str | Path) -> Any:
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ContractError(f"无法读取 {path.name}：{exc}") from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ContractError(f"{path.name} 不是合法 JSON：{exc}") from exc


def normalize_status(raw: Any) -> str | None:
    """red/yellow/green 及中文别名 -> 规范状态；无法识别返回 None。"""
    value = _text(raw).strip().lower()
    if not value:
        return ""
    return STATUS_ALIASES.get(value)


def validate_slug(slug: str) -> str:
    value = _text(slug).strip()
    if not SLUG_RE.match(value):
        raise ContractError(
            f"非法 course_slug：{slug!r}（小写字母/数字开头，可含 . _ -，长度 1-64）")
    return value


# ---------------------------------------------------------------------------
# 课程绑定：courses.json / course_meta.json
# ---------------------------------------------------------------------------

@dataclass
class UpstreamSource:
    source_id: str = ""
    kind: str = "lecture"
    layout: str = "core_output"
    root: str = ""
    prefix: str = ""
    file_glob: str = "*.md"
    enabled: bool = True

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "UpstreamSource":
        src = _dict(data)
        return cls(
            source_id=_text(src.get("source_id")).strip(),
            kind=_text(src.get("kind"), "lecture").strip() or "lecture",
            layout=_text(src.get("layout"), "core_output").strip() or "core_output",
            root=_text(src.get("root")).strip(),
            prefix=_text(src.get("prefix")).strip(),
            file_glob=_text(src.get("file_glob"), "*.md").strip() or "*.md",
            enabled=_bool(src.get("enabled"), True),
        )

    def validate(self) -> None:
        if not self.source_id:
            raise ContractError("source_id 不能为空。")
        if self.kind not in SOURCE_KINDS:
            raise ContractError(
                f"源 {self.source_id} 的 kind 非法：{self.kind!r}（可选 {SOURCE_KINDS}）")
        if self.layout not in SOURCE_LAYOUTS:
            raise ContractError(
                f"源 {self.source_id} 的 layout 非法：{self.layout!r}（可选 {SOURCE_LAYOUTS}）")
        if not self.root:
            raise ContractError(f"源 {self.source_id} 缺少 root。")
        if self.layout == "core_output" and not self.prefix:
            raise ContractError(f"core_output 源 {self.source_id} 必须提供 prefix。")

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "kind": self.kind,
            "layout": self.layout,
            "root": self.root,
            "prefix": self.prefix,
            "file_glob": self.file_glob,
            "enabled": self.enabled,
        }


@dataclass
class CourseBinding:
    schema_version: str = "1.0"
    course_slug: str = ""
    display_name: str = ""
    domain: str = ""
    prefix: str = ""
    semester: str = ""
    # 通用“空间/项目”分类标签：life / project / work / study；空串表示通用。
    category: str = ""
    # 软归档：默认 False；归档后从活跃课程/统计隐藏，磁盘资料与历史完整保留。
    archived: bool = False
    # 考完软归档状态：active / completed / archived（缺省空串按 active 兼容）。
    archive_status: str = ""
    # 手动重新激活复习：显式覆盖“考试结束时间已过”的自动兜底，不会被再次隐藏。
    review_active: bool = False
    # 常青参考标签（高数/线代等高频回看基础课）：归档视图优先置顶。
    evergreen: bool = False
    archived_at: str = ""
    archived_by: str = ""
    # 附属课绑定主课（指向主课 slug / 显示名 / 课程 ID；缺省 None 表示独立课程）。
    parent_course: str | None = None
    # 复习视图模式：written / memorization / coding / independent / none；
    # 空串表示按数据兜底（有考试 -> written，无考试 -> none）。
    review_mode: str = ""
    sources: list[UpstreamSource] = field(default_factory=list)
    textbook: dict[str, Any] = field(default_factory=dict)
    exam: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "CourseBinding":
        src = _dict(data)
        return cls(
            schema_version=_text(src.get("schema_version"), "1.0") or "1.0",
            course_slug=_text(src.get("course_slug") or src.get("slug")).strip(),
            display_name=_text(src.get("display_name")).strip(),
            domain=_text(src.get("domain")).strip(),
            prefix=_text(src.get("prefix")).strip(),
            semester=_text(src.get("semester")).strip(),
            category=_text(src.get("category") or src.get("space_type")).strip(),
            archived=_bool(src.get("archived"), False),
            archive_status=_text(src.get("archive_status")).strip().lower(),
            review_active=_bool(src.get("review_active") or src.get("force_active"), False),
            evergreen=_bool(src.get("evergreen"), False),
            archived_at=_text(src.get("archived_at")),
            archived_by=_text(src.get("archived_by")),
            parent_course=_optional_text(src.get("parent_course")),
            review_mode=_text(src.get("review_mode")).strip().lower(),
            sources=[UpstreamSource.from_dict(item) for item in _list(src.get("sources"))
                     if isinstance(item, Mapping)],
            textbook=_dict(src.get("textbook")),
            exam=_dict(src.get("exam")),
        )

    def enabled_sources(self) -> list[UpstreamSource]:
        return [source for source in self.sources if source.enabled]

    def validate(self) -> None:
        validate_slug(self.course_slug)
        if not self.sources:
            raise ContractError(f"课程 {self.course_slug} 至少需要绑定一个上游讲义源。")
        seen: set[str] = set()
        for source in self.sources:
            source.validate()
            if source.source_id in seen:
                raise ContractError(
                    f"课程 {self.course_slug} 的 source_id 重复：{source.source_id}")
            seen.add(source.source_id)
        if not self.enabled_sources():
            raise ContractError(f"课程 {self.course_slug} 没有启用中的上游讲义源。")
        offset = self.textbook.get("page_offset")
        if offset is not None and not isinstance(offset, int):
            raise ContractError(f"课程 {self.course_slug} 的 textbook.page_offset 必须是整数。")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "course_slug": self.course_slug,
            "display_name": self.display_name,
            "domain": self.domain,
            "prefix": self.prefix,
            "semester": self.semester,
            "category": self.category,
            "archived": self.archived,
            "archive_status": self.archive_status,
            "review_active": self.review_active,
            "evergreen": self.evergreen,
            "archived_at": self.archived_at,
            "archived_by": self.archived_by,
            "parent_course": self.parent_course,
            "review_mode": self.review_mode,
            "sources": [source.to_dict() for source in self.sources],
            "textbook": dict(self.textbook),
            "exam": dict(self.exam),
        }


# ---------------------------------------------------------------------------
# sessions_index.json
# ---------------------------------------------------------------------------

@dataclass
class SessionIndexEntry:
    session_id: str = ""
    source_id: str = ""
    source_kind: str = ""
    layout: str = ""
    title: str = ""
    lecture_date: str = ""
    section: str = ""
    domain: str = ""
    media_kind: str = ""
    media_path: str = ""
    duration_sec: float | None = None
    notes_prefix: str = ""
    manifest_path: str = ""
    notes_markdown: str = ""
    notes_tex: str = ""
    notes_pdf: str = ""
    bricks_file: str = ""
    manifest_sha256: str = ""
    generated_at: str = ""
    pipeline_version: str = ""
    status: str = "ok"
    warnings: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "SessionIndexEntry":
        src = _dict(data)
        return cls(
            session_id=_text(src.get("session_id")).strip(),
            source_id=_text(src.get("source_id")).strip(),
            source_kind=_text(src.get("source_kind")).strip(),
            layout=_text(src.get("layout")).strip(),
            title=_text(src.get("title")),
            lecture_date=_text(src.get("lecture_date")).strip(),
            section=_text(src.get("section")).strip(),
            domain=_text(src.get("domain")).strip(),
            media_kind=_text(src.get("media_kind")).strip(),
            media_path=_text(src.get("media_path")).strip(),
            duration_sec=_seconds(src.get("duration_sec")),
            notes_prefix=_text(src.get("notes_prefix")).strip(),
            manifest_path=_text(src.get("manifest_path")).strip(),
            notes_markdown=_text(src.get("notes_markdown")).strip(),
            notes_tex=_text(src.get("notes_tex")).strip(),
            notes_pdf=_text(src.get("notes_pdf")).strip(),
            bricks_file=_text(src.get("bricks_file")).strip(),
            manifest_sha256=_text(src.get("manifest_sha256")).strip(),
            generated_at=_text(src.get("generated_at")).strip(),
            pipeline_version=_text(src.get("pipeline_version")).strip(),
            status=_text(src.get("status"), "ok") or "ok",
            warnings=_str_list(src.get("warnings")),
        )

    def validate(self) -> None:
        if not self.session_id:
            raise ContractError("session_id 不能为空。")
        if not self.source_id:
            raise ContractError(f"{self.session_id} 缺少 source_id。")
        if self.layout not in SOURCE_LAYOUTS:
            raise ContractError(
                f"{self.session_id} 的 layout 非法：{self.layout!r}（可选 {SOURCE_LAYOUTS}）")

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "source_id": self.source_id,
            "source_kind": self.source_kind,
            "layout": self.layout,
            "title": self.title,
            "lecture_date": self.lecture_date,
            "section": self.section,
            "domain": self.domain,
            "media_kind": self.media_kind,
            "media_path": self.media_path,
            "duration_sec": self.duration_sec,
            "notes_prefix": self.notes_prefix,
            "manifest_path": self.manifest_path,
            "notes_markdown": self.notes_markdown,
            "notes_tex": self.notes_tex,
            "notes_pdf": self.notes_pdf,
            "bricks_file": self.bricks_file,
            "manifest_sha256": self.manifest_sha256,
            "generated_at": self.generated_at,
            "pipeline_version": self.pipeline_version,
            "status": self.status,
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# bricks：<stem>.bricks.json 与 bricks_index.json
# ---------------------------------------------------------------------------

@dataclass
class VideoRef:
    original_name: str = ""
    original_sha256: str = ""
    course: str = ""
    course_id: str = ""
    start_sec: float | None = None
    end_sec: float | None = None
    media_path: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "VideoRef":
        src = _dict(data)
        start = _seconds(src.get("start_sec"))
        end = _seconds(src.get("end_sec"))
        if start is not None and end is not None and end < start:
            end = None
        return cls(
            original_name=_text(src.get("original_name")),
            original_sha256=_text(src.get("original_sha256")),
            course=_text(src.get("course")),
            course_id=_text(src.get("course_id")),
            start_sec=start,
            end_sec=end,
            media_path=_text(src.get("media_path")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "original_name": self.original_name,
            "original_sha256": self.original_sha256,
            "course": self.course,
            "course_id": self.course_id,
            "start_sec": self.start_sec,
            "end_sec": self.end_sec,
            "media_path": self.media_path,
        }


@dataclass
class RelatedBrick:
    brick_id: str = ""
    title: str = ""
    kind: str = ""
    relation: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "RelatedBrick":
        src = _dict(data)
        return cls(
            brick_id=_text(src.get("brick_id")),
            title=_text(src.get("title")),
            kind=_text(src.get("kind")),
            relation=_text(src.get("relation")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "brick_id": self.brick_id,
            "title": self.title,
            "kind": self.kind,
            "relation": self.relation,
        }


@dataclass
class CornerCase:
    label: str = ""
    sample_note: str = ""
    guard_tip: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "CornerCase":
        src = _dict(data)
        return cls(
            label=_text(src.get("label")),
            sample_note=_text(src.get("sample_note")),
            guard_tip=_text(src.get("guard_tip")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "sample_note": self.sample_note,
            "guard_tip": self.guard_tip,
        }


@dataclass
class Brick:
    brick_id: str = ""
    lecture_stem: str = ""
    date: str = ""
    section: str = ""
    kind: str = ""
    title: str = ""
    body_md: str = ""
    body_tex: str = ""
    kp_hints: list[str] = field(default_factory=list)
    video_ref: VideoRef = field(default_factory=VideoRef)
    related_bricks: list[RelatedBrick] = field(default_factory=list)
    corner_cases: list[CornerCase] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "Brick":
        src = _dict(data)
        return cls(
            brick_id=_text(src.get("brick_id")).strip(),
            lecture_stem=_text(src.get("lecture_stem")).strip(),
            date=_text(src.get("date")).strip(),
            section=_text(src.get("section")),
            kind=_text(src.get("kind")),
            title=_text(src.get("title")),
            body_md=_text(src.get("body_md")),
            body_tex=_text(src.get("body_tex")),
            kp_hints=_str_list(src.get("kp_hints")),
            video_ref=VideoRef.from_dict(src.get("video_ref")),
            related_bricks=[RelatedBrick.from_dict(item)
                            for item in _list(src.get("related_bricks"))
                            if isinstance(item, Mapping)],
            corner_cases=[CornerCase.from_dict(item)
                          for item in _list(src.get("corner_cases"))
                          if isinstance(item, Mapping)],
        )

    def validate(self) -> None:
        if not self.brick_id:
            raise ContractError("brick_id 不能为空。")

    def to_dict(self) -> dict[str, Any]:
        return {
            "brick_id": self.brick_id,
            "lecture_stem": self.lecture_stem,
            "date": self.date,
            "section": self.section,
            "kind": self.kind,
            "title": self.title,
            "body_md": self.body_md,
            "body_tex": self.body_tex,
            "kp_hints": list(self.kp_hints),
            "video_ref": self.video_ref.to_dict(),
            "related_bricks": [item.to_dict() for item in self.related_bricks],
            "corner_cases": [item.to_dict() for item in self.corner_cases],
        }


@dataclass
class BricksFile:
    schema_version: str = "1.0"
    source_file: str = ""
    lecture_stem: str = ""
    date: str = ""
    brick_count: int = 0
    bricks: list[Brick] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "BricksFile":
        src = _dict(data)
        bricks = [Brick.from_dict(item) for item in _list(src.get("bricks"))
                  if isinstance(item, Mapping)]
        return cls(
            schema_version=_text(src.get("schema_version"), "1.0") or "1.0",
            source_file=_text(src.get("source_file")),
            lecture_stem=_text(src.get("lecture_stem")).strip(),
            date=_text(src.get("date")).strip(),
            brick_count=_int(src.get("brick_count"), len(bricks)),
            bricks=bricks,
        )

    def validate(self) -> None:
        if self.brick_count != len(self.bricks):
            raise ContractError(
                f"brick_count={self.brick_count} 与 bricks 数量 {len(self.bricks)} 不一致。")
        seen: set[str] = set()
        for brick in self.bricks:
            brick.validate()
            if brick.brick_id in seen:
                raise ContractError(f"brick_id 重复：{brick.brick_id}")
            seen.add(brick.brick_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "source_file": self.source_file,
            "lecture_stem": self.lecture_stem,
            "date": self.date,
            "brick_count": self.brick_count,
            "bricks": [brick.to_dict() for brick in self.bricks],
        }


# ---------------------------------------------------------------------------
# mastery.json（对齐上游 brick_mastery.json）
# ---------------------------------------------------------------------------

@dataclass
class MasteryRecord:
    status: str = ""
    lookup_count: int = 0
    wrong_count: int = 0
    updated_at: str = ""
    course_id: str = ""
    interval_days: float = 0.0
    ease_factor: float = SRS_DEFAULT_EASE
    reps: int = 0
    due_at: str | None = None
    last_reviewed_at: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "MasteryRecord":
        src = _dict(data)
        normalized = normalize_status(src.get("status"))
        if normalized is None:
            raise ContractError(
                f"无法识别的掌握度状态：{src.get('status')!r}（可选 red/yellow/green 或 红/黄/绿）")
        return cls(
            status=normalized,
            lookup_count=max(0, _int(src.get("lookup_count"), 0)),
            wrong_count=max(0, _int(src.get("wrong_count"), 0)),
            updated_at=_text(src.get("updated_at")),
            course_id=_text(src.get("course_id")),
            interval_days=round(max(0.0, _float(src.get("interval_days"), 0.0)), 3),
            ease_factor=round(max(SRS_MIN_EASE,
                                  _float(src.get("ease_factor"), SRS_DEFAULT_EASE)), 3),
            reps=max(0, _int(src.get("reps"), 0)),
            due_at=_optional_text(src.get("due_at")),
            last_reviewed_at=_optional_text(src.get("last_reviewed_at")),
        )

    def validate(self) -> None:
        if self.status not in MASTERY_STATUSES:
            raise ContractError(f"掌握度状态非法：{self.status!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "lookup_count": self.lookup_count,
            "wrong_count": self.wrong_count,
            "updated_at": self.updated_at,
            "course_id": self.course_id,
            "interval_days": self.interval_days,
            "ease_factor": self.ease_factor,
            "reps": self.reps,
            "due_at": self.due_at,
            "last_reviewed_at": self.last_reviewed_at,
        }


@dataclass
class BrickMastery:
    schema_version: str = "1.0"
    updated_at: str = ""
    bricks: dict[str, MasteryRecord] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "BrickMastery":
        src = _dict(data)
        raw_bricks = _dict(src.get("bricks"))
        bricks: dict[str, MasteryRecord] = {}
        for key, value in raw_bricks.items():
            if not isinstance(value, Mapping):
                continue
            bricks[str(key)] = MasteryRecord.from_dict(value)
        return cls(
            schema_version=_text(src.get("schema_version"), "1.0") or "1.0",
            updated_at=_text(src.get("updated_at")),
            bricks=bricks,
        )

    def validate(self) -> None:
        for brick_id, record in self.bricks.items():
            if not brick_id.strip():
                raise ContractError("掌握度表中存在空 brick_id。")
            record.validate()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "updated_at": self.updated_at,
            "bricks": {key: record.to_dict() for key, record in self.bricks.items()},
        }


# ---------------------------------------------------------------------------
# ddls.json（对齐上游 DDL 列表）
# ---------------------------------------------------------------------------

@dataclass
class DdlItem:
    id: int = 0
    course: str = ""
    title: str = ""
    due: str = ""
    # 可选起始时间（与 due 组成起止区间）；空串表示仅设截止时间。
    start_at: str = ""
    status: str = "pending"
    # 考完软归档辅助字段：completed/archived 为归档语义，deleted 仅用于 ddl_delete。
    review_active: bool = False
    evergreen: bool = False
    archived_at: str = ""
    archived_by: str = ""
    archive_mode: str = ""
    completed_at: str = ""
    completed_by: str = ""
    time_precision: str = ""
    source_label: str = ""
    source: str = ""
    # 上游去重键（如 iaaa_assign:<sha1>）：原样保留，供采集端与工作台双向对齐。
    item_key: str = ""
    kind: str = ""
    place: str = ""
    # 独立地点/考场字段（空串 = 未填；兼容旧数据只填 place 的条目）。
    location: str = ""
    link: str = ""
    published_at: str = ""
    due_confirmed: bool | None = None
    confirmed_at: str = ""
    last_action_at: str = ""
    summary: str = ""
    note: str = ""
    lecture_date: str = ""
    timestamp: str = ""
    quote: str = ""
    category: str = ""
    # 学期路由：空串表示按课程绑定的学期自动映射。
    semester: str = ""
    # 周期性琐事：daily / weekly / monthly；空串表示一次性待办。
    repeat: str = ""
    # 可选优先级：low / normal / high；空串表示未指定（兼容旧数据）。
    priority: str = ""
    inferred_due: bool | None = None
    early_lecture: bool | None = None
    source_notes: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    raw_time_phrase: str = ""
    source_ref: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "DdlItem":
        src = _dict(data)
        status = _text(src.get("status"), "pending") or "pending"
        # 兼容历史/上游写入的派生态 overdue：工作台以 pending + due 派生逾期，
        # 读时归一化，避免旧数据或外部写入方把列表接口整份打挂。
        if status.strip().lower() == "overdue":
            status = "pending"
        return cls(
            id=_int(src.get("id"), 0),
            course=_text(src.get("course")),
            title=_text(src.get("title")),
            due=_text(src.get("due")),
            start_at=_text(src.get("start_at")).strip(),
            status=status,
            review_active=_bool(src.get("review_active") or src.get("force_active"), False),
            evergreen=_bool(src.get("evergreen"), False),
            archived_at=_text(src.get("archived_at")),
            archived_by=_text(src.get("archived_by")),
            archive_mode=_text(src.get("archive_mode")).strip().lower(),
            completed_at=_text(src.get("completed_at")),
            completed_by=_text(src.get("completed_by")),
            time_precision=_text(src.get("time_precision")),
            source_label=_text(src.get("source_label")),
            source=_text(src.get("source")),
            item_key=_text(src.get("item_key")),
            kind=_text(src.get("kind")),
            place=_text(src.get("place")),
            location=_text(src.get("location")),
            link=_text(src.get("link")),
            published_at=_text(src.get("published_at")),
            due_confirmed=_bool_or_none(src.get("due_confirmed")),
            confirmed_at=_text(src.get("confirmed_at")),
            last_action_at=_text(src.get("last_action_at")),
            summary=_text(src.get("summary")),
            note=_text(src.get("note")),
            lecture_date=_text(src.get("lecture_date")),
            timestamp=_text(src.get("timestamp")),
            quote=_text(src.get("quote")),
            category=_text(src.get("category")),
            semester=_text(src.get("semester")).strip(),
            repeat=_text(src.get("repeat")),
            priority=_text(src.get("priority")).strip().lower(),
            inferred_due=_bool_or_none(src.get("inferred_due")),
            early_lecture=_bool_or_none(src.get("early_lecture")),
            source_notes=_str_list(src.get("source_notes")),
            sources=_str_list(src.get("sources")),
            raw_time_phrase=_text(src.get("raw_time_phrase")).strip(),
            source_ref=(dict(src.get("source_ref"))
                        if isinstance(src.get("source_ref"), Mapping) else None),
        )

    def validate(self) -> None:
        if self.id <= 0:
            raise ContractError("DDL id 必须是正整数。")
        if not self.title.strip():
            raise ContractError(f"DDL #{self.id} 缺少标题。")
        if self.status not in DDL_STATUSES:
            raise ContractError(
                f"DDL #{self.id} 的状态非法：{self.status!r}（可选 {DDL_STATUSES}）")
        if self.semester and not SLUG_RE.match(self.semester):
            raise ContractError(
                f"DDL #{self.id} 的 semester 非法：{self.semester!r}")
        if self.start_at:
            start = span_moment(self.start_at, is_end=False)
            if start is None:
                raise ContractError(
                    f"DDL #{self.id} 的开始时间无法解析：{self.start_at!r}"
                    "（示例：2026-09-28 18:00）")
            if self.due:
                end = span_moment(self.due, is_end=True)
                if end is None:
                    raise ContractError(
                        f"DDL #{self.id} 的结束时间无法解析：{self.due!r}"
                        "（示例：2026-09-28 23:59）")
                if start > end:
                    raise ContractError(
                        f"DDL #{self.id} 的开始时间（{self.start_at}）"
                        f"不能晚于结束时间（{self.due}）。")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "course": self.course,
            "title": self.title,
            "due": self.due,
            "start_at": self.start_at,
            "status": self.status,
            "review_active": self.review_active,
            "evergreen": self.evergreen,
            "archived_at": self.archived_at,
            "archived_by": self.archived_by,
            "archive_mode": self.archive_mode,
            "completed_at": self.completed_at,
            "completed_by": self.completed_by,
            "time_precision": self.time_precision,
            "source_label": self.source_label,
            "source": self.source,
            "item_key": self.item_key,
            "kind": self.kind,
            "place": self.place,
            "location": self.location,
            "link": self.link,
            "published_at": self.published_at,
            "due_confirmed": self.due_confirmed,
            "confirmed_at": self.confirmed_at,
            "last_action_at": self.last_action_at,
            "summary": self.summary,
            "note": self.note,
            "lecture_date": self.lecture_date,
            "timestamp": self.timestamp,
            "quote": self.quote,
            "category": self.category,
            "semester": self.semester,
            "repeat": self.repeat,
            "priority": self.priority,
            "inferred_due": self.inferred_due,
            "early_lecture": self.early_lecture,
            "source_notes": list(self.source_notes),
            "sources": list(self.sources),
            "raw_time_phrase": self.raw_time_phrase,
            "source_ref": (dict(self.source_ref)
                           if isinstance(self.source_ref, Mapping) else None),
        }


# ---------------------------------------------------------------------------
# watch_events.json 与 watch_rules.json
# ---------------------------------------------------------------------------

@dataclass
class WatchEvent:
    event_id: str = ""
    target: str = ""
    course: str = ""
    title: str = ""
    url: str = ""
    summary: str = ""
    published_at: str = ""
    detected_at: str = ""
    status: str = "new"
    matched_keywords: list[str] = field(default_factory=list)
    ddl_id: int | None = None
    due: str = ""
    source_type: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "WatchEvent":
        src = _dict(data)
        ddl_id = src.get("ddl_id")
        return cls(
            event_id=_text(src.get("event_id") or src.get("id")).strip(),
            target=_text(src.get("target")),
            course=_text(src.get("course")),
            title=_text(src.get("title")),
            url=_text(src.get("url")),
            summary=_text(src.get("summary")),
            published_at=_text(src.get("published_at")),
            detected_at=_text(src.get("detected_at")),
            status=_text(src.get("status"), "new") or "new",
            matched_keywords=_str_list(src.get("matched_keywords")),
            ddl_id=int(ddl_id) if isinstance(ddl_id, int) else None,
            due=_text(src.get("due")).strip(),
            source_type=_text(src.get("source_type")).strip(),
        )

    def validate(self) -> None:
        if not self.event_id:
            raise ContractError("watch event 缺少 event_id。")
        if not self.title.strip():
            raise ContractError(f"watch event {self.event_id} 缺少标题。")
        if self.status not in WATCH_EVENT_STATUSES:
            raise ContractError(
                f"watch event {self.event_id} 状态非法：{self.status!r}"
                f"（可选 {WATCH_EVENT_STATUSES}）")

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "target": self.target,
            "course": self.course,
            "title": self.title,
            "url": self.url,
            "summary": self.summary,
            "published_at": self.published_at,
            "detected_at": self.detected_at,
            "status": self.status,
            "matched_keywords": list(self.matched_keywords),
            "ddl_id": self.ddl_id,
            "due": self.due,
            "source_type": self.source_type,
        }


def normalize_watch_rules(data: Mapping[str, Any] | None) -> dict[str, Any]:
    """兼容上游 web_watch_rules.example.json（无 schema_version 也能加载）。

    保留 target 的扩展字段（type / selector / repo / allow_past /
    min_interval_sec 等），供通用监控器使用。
    """
    src = _dict(data)
    targets: list[dict[str, Any]] = []
    for item in _list(src.get("targets")):
        if not isinstance(item, Mapping):
            continue
        entry = {str(key): value for key, value in item.items()}
        entry["name"] = _text(item.get("name"))
        entry["course"] = _text(item.get("course"))
        entry["url"] = _text(item.get("url"))
        entry["keywords"] = _str_list(item.get("keywords"))
        targets.append(entry)
    result = {str(key): value for key, value in src.items()}
    result.update({
        "schema_version": _text(src.get("schema_version"), "1.0") or "1.0",
        "enabled": _bool(src.get("enabled"), False),
        "notify": _bool(src.get("notify"), True),
        "timeout_sec": _int(src.get("timeout_sec"), 10),
        "keywords": _str_list(src.get("keywords")),
        "targets": targets,
    })
    return result


# ---------------------------------------------------------------------------
# notify_queue.json（对齐上游队列）
# ---------------------------------------------------------------------------

@dataclass
class NotifyItem:
    id: str = ""
    target: str = ""
    content: str = ""
    file_path: str = ""
    image_path: str = ""
    fallback_text: str = ""
    priority: str = "normal"
    webhook_sent_at: str = ""
    webhook_type: str = ""
    webhook_error: str = ""
    timestamp: str = ""
    status: str = "pending"
    attempts: int = 0
    sent_at: str | None = None
    last_error: str = ""
    last_cause: str = ""
    origin: str = ""
    tag: str = ""
    key: str = ""
    sender_opts: dict[str, Any] = field(default_factory=dict)
    updated: str = ""
    reused: bool = False
    archived: bool = False
    archived_at: str = ""
    archive_reason: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "NotifyItem":
        src = _dict(data)
        return cls(
            id=_text(src.get("id")).strip(),
            target=_text(src.get("target")),
            content=_text(src.get("content")),
            file_path=_text(src.get("file_path")),
            image_path=_text(src.get("image_path")),
            fallback_text=_text(src.get("fallback_text")),
            priority=_text(src.get("priority"), "normal") or "normal",
            webhook_sent_at=_text(src.get("webhook_sent_at")),
            webhook_type=_text(src.get("webhook_type")),
            webhook_error=_text(src.get("webhook_error")),
            timestamp=_text(src.get("timestamp")),
            status=_text(src.get("status"), "pending") or "pending",
            attempts=max(0, _int(src.get("attempts"), 0)),
            sent_at=_optional_text(src.get("sent_at")),
            last_error=_text(src.get("last_error")),
            last_cause=_text(src.get("last_cause")),
            origin=_text(src.get("origin")),
            tag=_text(src.get("tag")),
            key=_text(src.get("key")),
            sender_opts=_dict(src.get("sender_opts")),
            updated=_text(src.get("updated")),
            reused=_bool(src.get("reused"), False),
            archived=_bool(src.get("archived"), False),
            archived_at=_text(src.get("archived_at")),
            archive_reason=_text(src.get("archive_reason")),
        )

    def validate(self) -> None:
        if not self.id:
            raise ContractError("notify item 缺少 id。")
        if self.status not in NOTIFY_STATUSES:
            raise ContractError(
                f"notify item {self.id} 状态非法：{self.status!r}"
                f"（可选 {NOTIFY_STATUSES}）")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "target": self.target,
            "content": self.content,
            "file_path": self.file_path,
            "image_path": self.image_path,
            "fallback_text": self.fallback_text,
            "priority": self.priority,
            "webhook_sent_at": self.webhook_sent_at,
            "webhook_type": self.webhook_type,
            "webhook_error": self.webhook_error,
            "timestamp": self.timestamp,
            "status": self.status,
            "attempts": self.attempts,
            "sent_at": self.sent_at,
            "last_error": self.last_error,
            "last_cause": self.last_cause,
            "origin": self.origin,
            "tag": self.tag,
            "key": self.key,
            "sender_opts": dict(self.sender_opts),
            "updated": self.updated,
            "reused": self.reused,
            "archived": self.archived,
            "archived_at": self.archived_at,
            "archive_reason": self.archive_reason,
        }


@dataclass
class NotifyQueue:
    version: int = 1
    items: list[NotifyItem] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "NotifyQueue":
        src = _dict(data)
        return cls(
            version=_int(src.get("version"), 1),
            items=[NotifyItem.from_dict(item) for item in _list(src.get("items"))
                   if isinstance(item, Mapping)],
        )

    def validate(self) -> None:
        seen: set[str] = set()
        for item in self.items:
            item.validate()
            if item.id in seen:
                raise ContractError(f"notify_queue 中 id 重复：{item.id}")
            seen.add(item.id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "items": [item.to_dict() for item in self.items],
        }


# ---------------------------------------------------------------------------
# knowledge_map/kp_sources.json
# ---------------------------------------------------------------------------

@dataclass
class KpSourceMap:
    schema_version: str = "1.0"
    course_slug: str = ""
    generated_at: str = ""
    textbook_page_offset: int = 0
    offset_formula: str = ""
    sources: dict[str, Any] = field(default_factory=dict)
    by_kp_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    coverage_summary: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "KpSourceMap":
        src = _dict(data)
        offset = _int(src.get("textbook_page_offset"), 0)
        by_kp_raw = _dict(src.get("by_kp_id"))
        by_kp: dict[str, dict[str, Any]] = {}
        for key, value in by_kp_raw.items():
            if not isinstance(value, Mapping):
                continue
            entry = dict(value)
            entry["kp_id"] = _text(entry.get("kp_id") or key).strip() or str(key)
            entry["name"] = _text(entry.get("name"))
            entry["sources"] = [dict(item) for item in _list(entry.get("sources"))
                                if isinstance(item, Mapping)]
            by_kp[str(key)] = entry
        formula = _text(src.get("offset_formula")).strip() or _formula(offset)
        return cls(
            schema_version=_text(src.get("schema_version"), "1.0") or "1.0",
            course_slug=_text(src.get("course_slug")).strip(),
            generated_at=_text(src.get("generated_at")),
            textbook_page_offset=offset,
            offset_formula=formula,
            sources=_dict(src.get("sources")),
            by_kp_id=by_kp,
            coverage_summary=_dict(src.get("coverage_summary")),
        )

    def validate(self) -> None:
        if self.course_slug:
            validate_slug(self.course_slug)
        if not isinstance(self.textbook_page_offset, int):
            raise ContractError("textbook_page_offset 必须是整数。")
        for key, entry in self.by_kp_id.items():
            if not str(key).strip():
                raise ContractError("kp_sources 中存在空 kp key。")
            if not _text(entry.get("kp_id")).strip():
                raise ContractError(f"知识点 {key} 缺少 kp_id。")
            if not isinstance(entry.get("sources"), list):
                raise ContractError(f"知识点 {key} 的 sources 必须是列表。")

    def printed_page(self, physical_page: int) -> int:
        """按 textbook_page_offset 把 PDF 物理页码换算为印刷页码。"""
        return int(physical_page) + self.textbook_page_offset

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "course_slug": self.course_slug,
            "generated_at": self.generated_at,
            "textbook_page_offset": self.textbook_page_offset,
            "offset_formula": self.offset_formula or _formula(self.textbook_page_offset),
            "sources": dict(self.sources),
            "by_kp_id": {key: dict(value) for key, value in self.by_kp_id.items()},
            "coverage_summary": dict(self.coverage_summary),
        }


def _formula(offset: int) -> str:
    sign = "+" if offset >= 0 else "-"
    return f"printed_page = physical_page {sign} {abs(offset)}"


# ---------------------------------------------------------------------------
# 题库：bank/question_bank.json
# ---------------------------------------------------------------------------

@dataclass
class QuestionItem:
    question_id: str = ""
    title: str = ""
    chapter: str = ""
    stem_md: str = ""
    answer_md: str = ""
    hints: list[str] = field(default_factory=lambda: ["", "", ""])
    tags: list[str] = field(default_factory=list)
    brick_ids: list[str] = field(default_factory=list)
    difficulty: int = 1
    source: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""
    exam_scope: str = ""
    scope_verify: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "QuestionItem":
        src = _dict(data)
        raw_hints = [str(item) for item in _list(src.get("hints"))][:3]
        hints = raw_hints + [""] * (3 - len(raw_hints))
        return cls(
            question_id=_text(src.get("question_id") or src.get("id")).strip(),
            title=_text(src.get("title")).strip(),
            chapter=_text(src.get("chapter")).strip(),
            stem_md=_text(src.get("stem_md") or src.get("stem")),
            answer_md=_text(src.get("answer_md") or src.get("answer")),
            hints=hints,
            tags=_str_list(src.get("tags")),
            brick_ids=_str_list(src.get("brick_ids")),
            difficulty=_int(src.get("difficulty"), 1),
            source=_dict(src.get("source")),
            created_at=_text(src.get("created_at")),
            updated_at=_text(src.get("updated_at")),
            exam_scope=_text(src.get("exam_scope")).strip(),
            scope_verify=_bool(src.get("scope_verify"), False),
        )

    def validate(self) -> None:
        if not self.question_id:
            raise ContractError("question_id 不能为空。")
        if not self.stem_md.strip():
            raise ContractError(f"题目 {self.question_id} 的题干为空。")
        if self.hints and len(self.hints) != 3:
            raise ContractError(f"题目 {self.question_id} 必须恰好包含 3 级渐进 hints。")
        if not 1 <= self.difficulty <= 5:
            raise ContractError(
                f"题目 {self.question_id} 的 difficulty 必须在 1-5 之间。")

    def to_dict(self) -> dict[str, Any]:
        data = {
            "question_id": self.question_id,
            "title": self.title,
            "chapter": self.chapter,
            "stem_md": self.stem_md,
            "answer_md": self.answer_md,
            "hints": list(self.hints),
            "tags": list(self.tags),
            "brick_ids": list(self.brick_ids),
            "difficulty": self.difficulty,
            "source": dict(self.source),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
        if self.exam_scope:
            data["exam_scope"] = self.exam_scope
        if self.scope_verify:
            data["scope_verify"] = True
        return data


@dataclass
class QuestionBank:
    schema_version: str = "1.0"
    course_slug: str = ""
    updated_at: str = ""
    next_id: int = 1
    questions: list[QuestionItem] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "QuestionBank":
        src = _dict(data)
        return cls(
            schema_version=_text(src.get("schema_version"), "1.0") or "1.0",
            course_slug=_text(src.get("course_slug")).strip(),
            updated_at=_text(src.get("updated_at")),
            next_id=_int(src.get("next_id"), 1),
            questions=[QuestionItem.from_dict(item) for item in _list(src.get("questions"))
                       if isinstance(item, Mapping)],
        )

    def validate(self) -> None:
        if self.course_slug:
            validate_slug(self.course_slug)
        seen: set[str] = set()
        for question in self.questions:
            question.validate()
            if question.question_id in seen:
                raise ContractError(f"question_id 重复：{question.question_id}")
            seen.add(question.question_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "course_slug": self.course_slug,
            "updated_at": self.updated_at,
            "next_id": self.next_id,
            "questions": [question.to_dict() for question in self.questions],
        }


# ---------------------------------------------------------------------------
# 文件加载入口
# ---------------------------------------------------------------------------

def load_course_bindings(path: str | Path,
                         workspace_root: str | Path | None = None
                         ) -> list[CourseBinding]:
    data = _load_json(path)
    if isinstance(data, Mapping):
        raw_courses = data.get("courses")
    elif isinstance(data, list):
        raw_courses = data
    else:
        raise ContractError(f"{Path(path).name} 顶层必须是对象或数组。")
    bindings = [CourseBinding.from_dict(item) for item in _list(raw_courses)
                if isinstance(item, Mapping)]
    base = workspace_root
    if base is None:
        base = Path(path).expanduser().resolve().parent
    for binding in bindings:
        for source in binding.sources:
            expanded = resolve_workspace_path(source.root, base)
            if isinstance(expanded, str):
                source.root = expanded
    for binding in bindings:
        binding.validate()
    return bindings


def load_bricks_file(path: str | Path) -> BricksFile:
    bricks = BricksFile.from_dict(_load_json(path))
    bricks.validate()
    return bricks


def load_mastery(path: str | Path) -> BrickMastery:
    mastery = BrickMastery.from_dict(_load_json(path))
    mastery.validate()
    return mastery


def load_ddls(path: str | Path) -> list[DdlItem]:
    data = _load_json(path)
    raw_items = data.get("items") if isinstance(data, Mapping) else data
    items = [DdlItem.from_dict(item) for item in _list(raw_items)
             if isinstance(item, Mapping)]
    for item in items:
        item.validate()
    return items


def load_watch_events(path: str | Path) -> list[WatchEvent]:
    data = _load_json(path)
    raw_items = data.get("events") if isinstance(data, Mapping) else data
    events = [WatchEvent.from_dict(item) for item in _list(raw_items)
              if isinstance(item, Mapping)]
    for event in events:
        event.validate()
    return events


def load_watch_rules(path: str | Path) -> dict[str, Any]:
    return normalize_watch_rules(_load_json(path))


def load_notify_queue(path: str | Path) -> NotifyQueue:
    queue = NotifyQueue.from_dict(_load_json(path))
    queue.validate()
    return queue


def load_kp_sources(path: str | Path) -> KpSourceMap:
    kp_map = KpSourceMap.from_dict(_load_json(path))
    kp_map.validate()
    return kp_map


def load_question_bank(path: str | Path) -> QuestionBank:
    bank = QuestionBank.from_dict(_load_json(path))
    bank.validate()
    return bank
