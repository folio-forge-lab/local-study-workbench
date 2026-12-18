# -*- coding: utf-8 -*-
"""标准课程资料入库管线。

两个入口：

* ``init-course``：初始化 ``<data_dir>/courses/<course_slug>/`` 标准子目录、
  ``course_meta.json`` 与多源页码映射骨架 ``knowledge_map/kp_sources.json``；
* ``import-questions``：把 Markdown / JSON 题集规范化写入
  ``bank/question_bank.json`` 并重建 ``bank/kb_fts.sqlite``。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..common.atomic import atomic_write_json
from ..common.workspace import Workspace, now_iso, write_sessions_index
from ..contracts.models import (
    ContractError,
    CourseBinding,
    KpSourceMap,
    QuestionBank,
    QuestionItem,
    UpstreamSource,
    load_kp_sources,
    load_question_bank,
    validate_slug,
)
from .fts import build_index
from .questions import (
    IngestError,
    ParsedQuestion,
    parse_json_questions,
    parse_markdown_questions,
)

__all__ = [
    "IngestError",
    "init_course",
    "import_questions",
    "build_kp_skeleton",
]


def _read_json_optional(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _ensure_json_file(path: Path, payload: Mapping[str, Any]) -> None:
    if not path.is_file():
        atomic_write_json(path, dict(payload))


def _kp_coverage(by_kp_id: Mapping[str, Any]) -> dict[str, Any]:
    total = 0
    with_textbook = with_lecture = with_recitation = 0
    for entry in by_kp_id.values():
        if not isinstance(entry, Mapping):
            continue
        total += 1
        kinds = {str(source.get("kind") or "")
                 for source in entry.get("sources") or []
                 if isinstance(source, Mapping)}
        if "textbook" in kinds:
            with_textbook += 1
        if "lecture" in kinds:
            with_lecture += 1
        if "recitation" in kinds:
            with_recitation += 1
    return {
        "total_kps": total,
        "with_textbook": with_textbook,
        "with_lecture": with_lecture,
        "with_recitation": with_recitation,
    }


def build_kp_skeleton(binding: CourseBinding,
                      by_kp_id: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """生成 knowledge_map/kp_sources.json 骨架（含 textbook_page_offset）。"""
    offset = int(binding.textbook.get("page_offset") or 0)
    entries = dict(by_kp_id or {})
    kp_map = KpSourceMap(
        course_slug=binding.course_slug,
        generated_at=now_iso(),
        textbook_page_offset=offset,
        offset_formula="",
        sources={
            "textbook": {
                "kind": "textbook",
                "path": "",
                "title": str(binding.textbook.get("title") or ""),
                "page_offset": offset,
            },
            "bindings": [
                {
                    "source_id": source.source_id,
                    "kind": source.kind,
                    "layout": source.layout,
                    "prefix": source.prefix,
                    "file_glob": source.file_glob,
                }
                for source in binding.sources
            ],
        },
        by_kp_id={key: dict(value) if isinstance(value, Mapping) else value
                  for key, value in entries.items()},
        coverage_summary=_kp_coverage(entries),
    )
    return kp_map.to_dict()


def init_course(*, data_dir: str | Path | None = None, slug: str, name: str,
                domain: str = "", prefix: str = "", semester: str = "",
                sources: Iterable[UpstreamSource | Mapping[str, Any]] | None = None,
                textbook_title: str = "", textbook_page_offset: int = 0,
                exam_date: str = "", force: bool = False) -> dict[str, Any]:
    workspace = Workspace.open(data_dir)
    workspace.ensure_workspace_files()
    slug = validate_slug(slug)
    if not str(name or "").strip():
        raise IngestError("课程显示名 --name 不能为空。")
    source_objs = [
        raw if isinstance(raw, UpstreamSource) else UpstreamSource.from_dict(raw)
        for raw in sources or []
    ]
    offset = int(textbook_page_offset or 0)
    binding = CourseBinding(
        course_slug=slug,
        display_name=str(name).strip(),
        domain=str(domain or "").strip(),
        prefix=str(prefix or "").strip() or slug.upper(),
        semester=str(semester or "").strip(),
        sources=source_objs,
        textbook={"title": str(textbook_title or "").strip(), "page_offset": offset},
        exam={"date": str(exam_date or "").strip(), "kind": "final"}
        if str(exam_date or "").strip() else {},
    )
    binding.validate()

    course_dir = workspace.course_dir(slug)
    existed = (course_dir / "course_meta.json").is_file()
    paths = workspace.ensure_course_layout(slug)
    stamp = now_iso()

    if force or not paths["course_meta"].is_file():
        meta = binding.to_dict()
        meta["created_at"] = stamp
        meta["updated_at"] = stamp
        if paths["course_meta"].is_file():
            old_meta = _read_json_optional(paths["course_meta"])
            meta["created_at"] = str(old_meta.get("created_at") or stamp)
        atomic_write_json(paths["course_meta"], meta)

    if force or not paths["kp_sources"].is_file():
        by_kp: dict[str, Any] = {}
        if paths["kp_sources"].is_file():
            try:
                by_kp = load_kp_sources(paths["kp_sources"]).by_kp_id
            except ContractError:
                by_kp = {}
        atomic_write_json(paths["kp_sources"], build_kp_skeleton(binding, by_kp))

    _ensure_json_file(paths["mastery"], {
        "schema_version": "1.0", "updated_at": stamp, "bricks": {}})
    _ensure_json_file(paths["bricks_index"], {
        "schema_version": "1.0", "course_slug": slug, "generated_at": stamp,
        "counts": {"lectures": 0, "bricks": 0}, "lectures": []})
    _ensure_json_file(paths["question_bank"], {
        "schema_version": "1.0", "course_slug": slug, "updated_at": stamp,
        "next_id": 1, "questions": []})
    _ensure_json_file(paths["wrong_book"], {
        "schema_version": "1.0", "course_slug": slug, "updated_at": stamp,
        "items": []})

    workspace.save_binding(binding)
    sessions_path, sessions_payload = write_sessions_index(workspace, slug)

    return {
        "ok": True,
        "course_slug": slug,
        "data_dir": str(workspace.root),
        "course_dir": str(course_dir),
        "created": not existed,
        "sources": [
            {"source_id": source.source_id, "kind": source.kind,
             "layout": source.layout}
            for source in binding.sources
        ],
        "sessions_index": str(sessions_path),
        "sessions_total": sessions_payload["counts"]["total"],
        "warnings": sessions_payload.get("warnings", []),
    }


def _max_question_number(ids: Iterable[str]) -> int:
    best = 0
    for raw in ids:
        suffix = str(raw).rsplit("-", 1)[-1]
        if suffix.isdigit():
            best = max(best, int(suffix))
    return best


def _next_question_number(bank: QuestionBank) -> int:
    return max(bank.next_id or 1, _max_question_number(
        question.question_id for question in bank.questions) + 1)


def import_questions(*, data_dir: str | Path | None = None, course: str,
                     inputs: Iterable[str | Path], replace: bool = False,
                     ) -> dict[str, Any]:
    workspace = Workspace.open(data_dir)
    slug = validate_slug(course)
    workspace.binding(slug)
    paths = workspace.paths(slug)
    if not paths["bank_dir"].is_dir():
        raise IngestError(
            f"空间 {slug} 还没有初始化题库；请先在「空间与资料」新建空间。")

    if isinstance(inputs, (str, Path)):
        inputs = [inputs]
    input_paths = [Path(raw).expanduser() for raw in inputs]
    if not input_paths:
        raise IngestError("至少需要一个 --input 题集文件。")

    parsed: list[tuple[ParsedQuestion, str]] = []
    for path in input_paths:
        if not path.is_file():
            raise IngestError(f"输入文件不存在：{path}")
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            text = path.read_text(encoding="gb18030")
        suffix = path.suffix.lower()
        if suffix == ".json":
            parsed.extend((item, path.name)
                          for item in parse_json_questions(text, path.name))
        elif suffix in (".md", ".markdown", ".txt"):
            parsed.extend((item, path.name)
                          for item in parse_markdown_questions(text, path.name))
        else:
            raise IngestError(
                f"不支持的输入格式：{path.name}（仅 .md/.markdown/.txt/.json）")

    if paths["question_bank"].is_file():
        bank = load_question_bank(paths["question_bank"])
    else:
        bank = QuestionBank(course_slug=slug)
    bank.course_slug = bank.course_slug or slug
    existing = {question.question_id: question for question in bank.questions}
    next_number = _next_question_number(bank)
    stamp = now_iso()
    imported = 0
    skipped: list[str] = []

    for parsed_item, file_name in parsed:
        raw_hints = list(parsed_item.hints)[:3]
        hints = (raw_hints + ["", "", ""])[:3] if raw_hints else []
        title = parsed_item.title.strip()
        if not title:
            first_line = parsed_item.stem_md.strip().splitlines()
            title = first_line[0][:60].strip() if first_line else ""
        candidate = QuestionItem(
            question_id=parsed_item.question_id,
            title=title,
            chapter=parsed_item.chapter,
            stem_md=parsed_item.stem_md,
            answer_md=parsed_item.answer_md,
            hints=hints,
            tags=list(parsed_item.tags),
            brick_ids=list(parsed_item.brick_ids),
            difficulty=parsed_item.difficulty,
            source={"kind": "import", "file": file_name, "ref": parsed_item.source_ref},
            created_at=stamp,
            updated_at=stamp,
        )
        if not candidate.question_id:
            while True:
                candidate.question_id = f"q-{next_number:04d}"
                next_number += 1
                if candidate.question_id not in existing:
                    break
        try:
            candidate.validate()
        except ContractError as exc:
            skipped.append(f"{file_name}：{exc}")
            continue
        if candidate.question_id in existing:
            if not replace:
                skipped.append(
                    f"{file_name}：question_id {candidate.question_id} 已存在，"
                    "已跳过（使用 --replace 覆盖）")
                continue
            for index, old in enumerate(bank.questions):
                if old.question_id == candidate.question_id:
                    candidate.created_at = old.created_at or stamp
                    bank.questions[index] = candidate
                    break
            existing[candidate.question_id] = candidate
            imported += 1
            continue
        bank.questions.append(candidate)
        existing[candidate.question_id] = candidate
        imported += 1

    bank.updated_at = stamp
    bank.next_id = max(next_number, _max_question_number(existing) + 1)
    bank.validate()
    atomic_write_json(paths["question_bank"], bank.to_dict())
    fts_stats = build_index(paths["fts_db"], bank.questions)
    _ensure_json_file(paths["wrong_book"], {
        "schema_version": "1.0", "course_slug": slug, "updated_at": stamp,
        "items": []})

    return {
        "ok": True,
        "course_slug": slug,
        "input_files": [path.name for path in input_paths],
        "imported": imported,
        "skipped": len(skipped),
        "warnings": skipped,
        "bank_count": len(bank.questions),
        "question_bank": str(paths["question_bank"]),
        "fts": fts_stats,
    }
