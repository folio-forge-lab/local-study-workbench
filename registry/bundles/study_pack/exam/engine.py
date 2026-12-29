# -*- coding: utf-8 -*-
"""模拟自测引擎：按章节/标签抽题、限时 OJ 模式、渐进提示与错题联动。"""
from __future__ import annotations

import hashlib
import json
import random
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..bricks.library import BricksError, load_library
from ..bricks.mastery import load_mastery, schedule_review
from .paper_render import (
    DEFAULT_BLANK_LINES,
    clamp_blank_lines,
    export_basket_review_paper,
    export_dual_papers,
    normalize_answer_placement,
    split_stem_and_answer,
)
from src.common.atomic import atomic_write_json, atomic_write_text
from src.contracts.models import QuestionBank, QuestionItem, load_question_bank

SCHEMA_VERSION = "1.0"
WRITTEN_DEFAULT_COUNT = 8
OJ_DEFAULT_COUNT = 4
OJ_DEFAULT_DURATION = 90
OJ_TAGS = {"oj", "programming", "code", "coding", "编程", "机试"}
EXAM_DIR_NAME = "exams"


class ExamError(RuntimeError):
    pass


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _drill_question_fallback(course_dir: Path) -> dict[str, QuestionItem]:
    extra: dict[str, QuestionItem] = {}
    note_path = course_dir / "knowledge_map" / "note_problems.json"
    if note_path.is_file():
        payload = _read_json(note_path)
        for item in payload.get("problems") or []:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("id") or "").strip()
            stem = str(item.get("stem_md") or item.get("stem_latex") or "").strip()
            if not pid or not stem:
                continue
            anchor = item.get("note_anchor") if isinstance(item.get("note_anchor"), dict) else {}
            brick_id = str(anchor.get("brick_id") or "").strip()
            extra.setdefault(pid, QuestionItem(
                question_id=pid,
                title=str(item.get("title") or pid),
                chapter=str(item.get("bucket") or anchor.get("lecture_stem") or ""),
                difficulty=3,
                stem_md=stem,
                answer_md=str(item.get("answer_md") or ""),
                hints=[str(h) for h in item.get("hints") or [] if str(h).strip()],
                brick_ids=[brick_id] if brick_id else [],
                exam_scope="core",
                source={"kind": "note_problem", "lecture": str(anchor.get("lecture_stem") or "")},
            ))
    return extra


def _bank(course_dir: Path) -> QuestionBank:
    path = course_dir / "bank" / "question_bank.json"
    if not path.is_file():
        raise ExamError("这个空间还没有题目。请先在「空间与资料」导入题库，或加载演示数据。")
    return load_question_bank(path)


def _library_or_none(course_dir: Path) -> dict[str, Any] | None:
    try:
        return load_library(course_dir)
    except BricksError:
        return None


def _mastery(course_dir: Path):
    return load_mastery(course_dir / "mastery.json")


def _linked_brick_ids(question: QuestionItem,
                      library: dict[str, Any] | None) -> list[str]:
    if library is None:
        return []
    known = {brick.get("brick_id"): brick for brick in library["bricks"]}
    explicit = [brick_id for brick_id in question.brick_ids
                if brick_id in known]
    if explicit:
        return explicit[:3]
    tokens = {token.casefold() for token in
              [question.chapter, *question.tags, question.title]
              if len(str(token).strip()) >= 2}
    if not tokens:
        return []
    matched: list[str] = []
    for brick in library["bricks"]:
        haystack = (str(brick.get("title") or "") + " "
                    + " ".join(str(item) for item in brick.get("kp_hints") or [])
                    + " " + str(brick.get("body_md") or "")[:500]).casefold()
        if any(token in haystack for token in tokens):
            matched.append(str(brick.get("brick_id")))
        if len(matched) >= 3:
            break
    return matched


def _wrong_question_ids(course_dir: Path) -> set[str]:
    items = _read_json(course_dir / "bank" / "wrong_book.json").get("items") or []
    return {str(item.get("question_id")) for item in items
            if isinstance(item, dict) and item.get("question_id")}


def _weight(question: QuestionItem, mastery: Any,
            library: dict[str, Any] | None, wrong_ids: set[str]) -> float:
    weight = 1.0 + 0.1 * max(0, min(5, question.difficulty))
    if question.question_id in wrong_ids:
        weight += 1.5
    statuses = []
    for brick_id in _linked_brick_ids(question, library):
        record = mastery.bricks.get(brick_id)
        if record is not None:
            statuses.append(record.status)
    if "red" in statuses:
        weight += 3.0
    elif "yellow" in statuses:
        weight += 2.0
    return weight


def _match_question(question: QuestionItem, chapters: list[str],
                    tags: list[str]) -> bool:
    if chapters:
        chapter = question.chapter.casefold()
        if not any(value.casefold() in chapter or chapter in value.casefold()
                   for value in chapters if value.strip()):
            return False
    if tags:
        question_tags = {tag.casefold() for tag in question.tags}
        if not any(tag.casefold() in question_tags for tag in tags if tag.strip()):
            return False
    return True


def _is_oj_question(question: QuestionItem) -> bool:
    return bool({tag.casefold() for tag in question.tags} & OJ_TAGS)


def scope_allowed(question: QuestionItem, include_prereq: bool = False) -> bool:
    """三档考试范围闸门：默认仅 core（未标 scope 的旧题按 core 兼容），
    excluded 永远过滤，prereq 仅在 include_prereq=True 时放行。"""
    scope = str(getattr(question, "exam_scope", "") or "").strip().lower()
    if scope == "excluded":
        return False
    if scope == "prereq":
        return bool(include_prereq)
    return True


def _assign_points(count: int) -> list[int]:
    if count <= 0:
        return []
    base = 100 // count
    remainder = 100 - base * count
    return [base + (1 if index < remainder else 0) for index in range(count)]


def _course_display(course_dir: Path) -> str:
    meta = _read_json(course_dir / "course_meta.json")
    return str(meta.get("display_name") or course_dir.name)


def _oj_question_items(course_dir: Path) -> list[QuestionItem]:
    try:
        from .. import coding as coding_mod
        return coding_mod.oj_question_items(course_dir)
    except Exception:  # noqa: BLE001 - OJ 旁挂缺失时回退题库
        return []


def _prefer_set(prefer_ids: list[str] | None) -> set[str]:
    result: set[str] = set()
    for raw in prefer_ids or []:
        text = str(raw or "").strip()
        if not text:
            continue
        result.add(text)
        if not text.startswith("oj-"):
            result.add(f"oj-{text}")
    return result


def _preferred_question(question: QuestionItem, preferred: set[str]) -> bool:
    if not preferred:
        return False
    if question.question_id in preferred:
        return True
    source = question.source if isinstance(question.source, dict) else {}
    problem_id = str(source.get("problem_id") or "")
    return bool(problem_id and (problem_id in preferred
                                or f"oj-{problem_id}" in preferred))


def _select_oj_questions(course_dir: Path, candidates: list[QuestionItem],
                         count: int, seed: int | None,
                         weak: bool, prefer_ids: list[str] | None,
                         ) -> list[QuestionItem]:
    rng = random.Random(seed if seed is not None else 20260101)
    preferred = _prefer_set(prefer_ids)
    wrong_ids = _wrong_question_ids(course_dir)

    def weight(question: QuestionItem) -> float:
        value = 1.1 + 0.1 * max(0, min(5, question.difficulty))
        if question.question_id in wrong_ids:
            value += 2.5
        if _preferred_question(question, preferred):
            value += 6.0 if weak else 4.0
        return max(0.1, value)

    def pick(pool: list[QuestionItem]) -> QuestionItem:
        chosen = rng.choices(pool, weights=[weight(item) for item in pool],
                             k=1)[0]
        pool.remove(chosen)
        return chosen

    pool = list(candidates)
    picked: list[QuestionItem] = []
    for tier in (1, 2, 3, 4):
        if len(picked) >= count:
            break
        tier_pool = [item for item in pool
                     if int((item.source or {}).get("tier") or 0) == tier]
        if tier_pool:
            preferred_pool = [item for item in tier_pool
                              if _preferred_question(item, preferred)]
            picked.append(pick(preferred_pool or tier_pool))
            pool = [item for item in pool if item not in picked]
    while pool and len(picked) < count:
        preferred_pool = [item for item in pool
                          if _preferred_question(item, preferred)]
        chosen = pick(preferred_pool or pool)
        if chosen in pool:
            pool.remove(chosen)
        picked.append(chosen)
    return picked


def select_questions(course_dir: Path, *, chapters: list[str] | None = None,
                     tags: list[str] | None = None, limit: int | None = None,
                     mode: str = "written", seed: int | None = None,
                     weak: bool = False,
                     prefer_ids: list[str] | None = None,
                     include_prereq: bool = False,
                     ) -> tuple[list[QuestionItem], list[str]]:
    if mode not in ("written", "oj"):
        raise ExamError(f"不支持的考试模式：{mode!r}（可选 written / oj）")
    chapters = [item for item in (chapters or []) if str(item).strip()]
    tags = [item for item in (tags or []) if str(item).strip()]
    warnings: list[str] = []
    count = int(limit) if limit else (
        OJ_DEFAULT_COUNT if mode == "oj" else WRITTEN_DEFAULT_COUNT)

    if mode == "oj":
        oj_items = _oj_question_items(course_dir)
        if oj_items:
            candidates = [question for question in oj_items
                          if scope_allowed(question, include_prereq)
                          and _match_question(question, chapters, tags)]
            if not candidates:
                raise ExamError(
                    "筛选条件下没有可用题目（检查 --chapter / --tags；默认仅 core，可加 include_prereq）。")
            count = max(1, min(count, len(candidates)))
            picked = _select_oj_questions(
                course_dir, candidates, count, seed, weak, prefer_ids)
            return picked, warnings

    bank = _bank(course_dir)
    candidates = [question for question in bank.questions
                  if scope_allowed(question, include_prereq)
                  and _match_question(question, chapters, tags)]
    if mode == "oj":
        oj_pool = [question for question in candidates if _is_oj_question(question)]
        if oj_pool:
            candidates = oj_pool
        elif candidates:
            warnings.append("没有带编程/OJ 标签的题目，已回退为全部匹配题目。")
    if not candidates:
        raise ExamError(
            "筛选条件下没有可用题目（检查 --chapter / --tags；默认仅 core，可加 include_prereq）。")

    count = max(1, min(count, len(candidates)))
    mastery = _mastery(course_dir)
    library = _library_or_none(course_dir)
    wrong_ids = _wrong_question_ids(course_dir)
    rng = random.Random(seed if seed is not None else 20260101)
    pool = list(candidates)
    picked: list[QuestionItem] = []
    while pool and len(picked) < count:
        weights = [max(0.1, _weight(question, mastery, library, wrong_ids))
                   for question in pool]
        chosen = rng.choices(pool, weights=weights, k=1)[0]
        pool.remove(chosen)
        picked.append(chosen)
    return picked, warnings


def _exam_id(slug: str, mode: str, stamp: datetime,
             questions: list[Any]) -> str:
    digest = hashlib.sha1(
        (stamp.isoformat() + "|" + ",".join(
            str(getattr(question, "question_id", None)
                or (question.get("question_id") if isinstance(question, dict) else ""))
            for question in questions)
         ).encode("utf-8")).hexdigest()[:6]
    return f"{slug}-{mode}-{stamp.strftime('%Y%m%d-%H%M%S')}-{digest}"


def _exam_file_url(slug: str, filename: str) -> str:
    return "/api/file?course=%s&root=exams&source=&path=%s" % (
        quote(str(slug or ""), safe=""), quote(str(filename or ""), safe=""))


def _brick_to_custom_entry(brick: dict[str, Any], *,
                           blank_lines: int) -> dict[str, Any]:
    brick_id = str(brick.get("brick_id") or "").strip()
    body = str(brick.get("body_md") or "").strip()
    stem, answer = split_stem_and_answer(body)
    hints: list[str] = []
    for case in brick.get("corner_cases") or []:
        if isinstance(case, dict):
            tip = "：".join(str(case.get(k) or "").strip()
                           for k in ("label", "guard_tip", "sample_note")
                           if str(case.get(k) or "").strip())
            if tip:
                hints.append(tip)
    while len(hints) < 3:
        hints.append("")
    source_label = " · ".join(str(x).strip() for x in (
        brick.get("lecture_title") or brick.get("lecture_stem") or "",
        brick.get("section") or "",
    ) if str(x).strip())
    return {
        "question_id": f"brick:{brick_id}",
        "brick_id": brick_id,
        "source_type": "brick",
        "title": str(brick.get("title") or brick_id),
        "chapter": str(brick.get("lecture_title") or brick.get("section")
                       or brick.get("lecture_stem") or ""),
        "source_label": source_label,
        "tags": [str(brick.get("kind") or "brick")],
        "difficulty": 3,
        "stem_md": stem or str(brick.get("title") or ""),
        "answer_md": answer,
        "hints": hints[:3],
        "exam_scope": "core",
        "brick_ids": [brick_id] if brick_id else [],
        "blank_lines": clamp_blank_lines(blank_lines),
        "range_warning": "",
    }


def _index_course_sources(course_dir: Path
                          ) -> tuple[dict[str, QuestionItem], dict[str, dict[str, Any]]]:
    try:
        bank_questions = list(_bank(course_dir).questions)
    except ExamError:
        bank_questions = []
    oj_questions = _oj_question_items(course_dir)
    q_by_id: dict[str, QuestionItem] = {}
    for question in bank_questions + oj_questions:
        q_by_id.setdefault(str(question.question_id), question)
        src = question.source if isinstance(question.source, dict) else {}
        src_pid = str(src.get("problem_id") or "").strip()
        if src_pid:
            q_by_id.setdefault(src_pid, question)
    for pid, qitem in _drill_question_fallback(course_dir).items():
        q_by_id.setdefault(pid, qitem)

    library = _library_or_none(course_dir)
    b_by_id: dict[str, dict[str, Any]] = {}
    for brick in (library or {}).get("bricks") or []:
        if isinstance(brick, dict) and brick.get("brick_id"):
            b_by_id[str(brick["brick_id"])] = brick
    return q_by_id, b_by_id


_BRICK_SUBTYPES = {
    "brick", "definition", "theorem", "method", "pitfall",
    "example", "exercise", "code", "note",
}


def select_custom_questions(course_dir: Path,
                            selected_items: list[Any], *,
                            extra_course_dirs: dict[str, Path] | None = None,
                            ) -> tuple[list[dict[str, Any]], list[str]]:
    """按显式勾选清单自选组卷：去重、严格保序、钳制留白并记录 excluded 告警（可选跨课）。"""
    if not isinstance(selected_items, (list, tuple)) or not selected_items:
        raise ExamError("请至少勾选 1 道题目或知识砖后再组卷。")
    index_cache: dict[Path, tuple[dict[str, QuestionItem], dict[str, dict[str, Any]]]] = {
        course_dir: _index_course_sources(course_dir),
    }

    def _sources_for(target_dir: Path):
        if target_dir not in index_cache:
            index_cache[target_dir] = _index_course_sources(target_dir)
        return index_cache[target_dir]

    extra_map = {str(k).strip(): Path(v)
                 for k, v in (extra_course_dirs or {}).items()
                 if str(k).strip() and v is not None}

    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    range_warnings: list[str] = []

    for raw in selected_items:
        if isinstance(raw, str):
            spec: dict[str, Any] = {"id": raw}
        elif isinstance(raw, dict):
            spec = raw
        else:
            continue
        raw_type = str(spec.get("source_type") or spec.get("type")
                       or spec.get("kind") or "auto").strip().lower()
        if raw_type in _BRICK_SUBTYPES:
            raw_type = "brick"
        elif raw_type not in ("question", "auto"):
            raw_type = "auto"
        raw_id = str(spec.get("id") or spec.get("item_id")
                     or spec.get("question_id") or spec.get("brick_id") or "").strip()
        if not raw_id:
            continue
        item_course = str(spec.get("course") or "").strip()
        target_dir = extra_map.get(item_course, course_dir) if item_course else course_dir
        q_by_id, b_by_id = _sources_for(target_dir)
        blank_lines = clamp_blank_lines(
            spec.get("blank_lines"), default=DEFAULT_BLANK_LINES)
        explicit_points = spec.get("points")

        kind = raw_type
        resolved_id = raw_id
        if raw_id.startswith("brick:") and kind in ("auto", "brick"):
            kind = "brick"
            resolved_id = raw_id[len("brick:"):].strip()
        elif kind == "auto":
            if raw_id in q_by_id:
                kind = "question"
            elif raw_id in b_by_id:
                kind = "brick"
            else:
                kind = "question"

        dedupe_key = (item_course or target_dir.name, kind, resolved_id)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)

        if kind == "brick":
            brick = b_by_id.get(resolved_id)
            if brick is not None:
                row = _brick_to_custom_entry(brick, blank_lines=blank_lines)
            elif resolved_id in q_by_id:
                kind = "question"
            else:
                raise ExamError(f"未找到自选知识砖：{raw_id}")
        if kind != "brick":
            question = q_by_id.get(resolved_id)
            if question is None and resolved_id in b_by_id:
                kind = "brick"
                row = _brick_to_custom_entry(
                    b_by_id[resolved_id], blank_lines=blank_lines)
            elif question is None:
                raise ExamError(f"未找到自选题目：{raw_id}")
            else:
                scope = str(getattr(question, "exam_scope", "") or "core").strip().lower()
                warn_msg = ""
                if scope == "excluded":
                    warn_msg = (f"题目 {question.question_id}（{question.title}）"
                                "标记为超纲/排除范围（excluded），已按自选保留入卷。")
                    range_warnings.append(warn_msg)
                source = question.source if isinstance(question.source, dict) else {}
                row = {
                    "question_id": question.question_id,
                    "source_type": "question",
                    "title": question.title,
                    "chapter": question.chapter,
                    "source_label": str(source.get("lecture") or question.chapter or ""),
                    "tags": list(question.tags),
                    "difficulty": question.difficulty,
                    "stem_md": question.stem_md,
                    "answer_md": question.answer_md,
                    "hints": list(question.hints),
                    "exam_scope": scope or "core",
                    "brick_ids": list(question.brick_ids),
                    "blank_lines": blank_lines,
                    "range_warning": warn_msg,
                }
                if question.question_id.startswith("oj-") or source.get("kind") == "oj":
                    row.update({
                        "source": "oj",
                        "problem_id": str(source.get("problem_id")
                                          or question.question_id[3:]),
                        "bucket": str(source.get("bucket") or question.chapter),
                        "tier": int(source.get("tier") or 0),
                        "tier_label": str(source.get("tier_label") or ""),
                        "url": str(source.get("url") or ""),
                        "hint_count": len([h for h in question.hints
                                           if str(h).strip()]),
                    })
        if item_course:
            row["source_course"] = item_course
        if explicit_points not in (None, ""):
            try:
                pts = max(1, min(100, int(explicit_points)))
                row["points"] = pts
            except (TypeError, ValueError):
                pass
        entries.append(row)

    if not entries:
        raise ExamError("没有可解析的自选题条目，请重新选择。")
    return entries, range_warnings


def paper_markdown(paper: dict[str, Any], display_name: str) -> str:
    lines = [
        f"# {display_name} · 模拟试卷（{paper['mode']}）",
        "",
        f"- 试卷号：`{paper['exam_id']}`",
        f"- 生成时间：{paper['generated_at']}",
        f"- 限时：{paper['duration_min']} 分钟",
        f"- 题量：{paper['counts']['questions']} 题 / "
        f"总分 {paper['counts']['points_total']}",
        "",
    ]
    for index, question in enumerate(paper["questions"], 1):
        lines += [
            f"## 第 {index} 题（{question['points']} 分）",
            "",
            str(question.get("stem_md") or "").strip(),
            "",
        ]
    return "\n".join(lines).rstrip() + "\n"


def _build_artifacts_list(slug: str, dual_paths: dict[str, str]
                          ) -> list[dict[str, str]]:
    specs = (
        ("student", "pdf", "下载学生原卷 (.pdf)", dual_paths.get("student_pdf")),
        ("student", "html", "打印版 HTML (学生)", dual_paths.get("student_html")),
        ("student", "md", "下载学生原卷 (.md)", dual_paths.get("student_md")),
        ("teacher", "pdf", "下载教师解析卷 (.pdf)", dual_paths.get("teacher_pdf")),
        ("teacher", "html", "打印版 HTML (教师)", dual_paths.get("teacher_html")),
        ("teacher", "md", "下载教师解析卷 (.md)", dual_paths.get("teacher_md")),
    )
    out: list[dict[str, str]] = []
    for role, fmt, label, raw_path in specs:
        text = str(raw_path or "").strip()
        if not text:
            continue
        p = Path(text)
        if not p.is_file():
            continue
        out.append({
            "role": role,
            "format": fmt,
            "label": label,
            "filename": p.name,
            "url": _exam_file_url(slug, p.name),
            "path": str(p),
        })
    return out


def create_paper(course_dir: str | Path, slug: str, *,
                 chapters: list[str] | None = None,
                 tags: list[str] | None = None,
                 limit: int | None = None, mode: str = "written",
                 duration_min: int | None = None, seed: int | None = None,
                 now: datetime | None = None, weak: bool = False,
                 prefer_ids: list[str] | None = None,
                 include_prereq: bool = False,
                 selected_items: list[Any] | None = None,
                 paper_title: str = "",
                 export_pdf: bool = True,
                 xelatex: Any = None,
                 pdf_backend: str | None = None) -> dict[str, Any]:
    course_dir = Path(course_dir)
    stamp = now or datetime.now()
    warnings: list[str] = []
    range_warnings: list[str] = []
    is_custom = selected_items is not None
    if is_custom:
        if mode not in ("written", "oj"):
            raise ExamError(f"不支持的考试模式：{mode!r}（可选 written / oj）")
        picked_entries, range_warnings = select_custom_questions(
            course_dir, list(selected_items or []))
        warnings.extend(range_warnings)
        default_points = _assign_points(len(picked_entries))
        questions = []
        for idx, entry in enumerate(picked_entries):
            row = dict(entry)
            row.setdefault("points", default_points[idx])
            row["blank_lines"] = clamp_blank_lines(row.get("blank_lines"))
            questions.append(row)
        exam_id = _exam_id(slug, mode, stamp, questions)
    else:
        picked, sel_warnings = select_questions(
            course_dir, chapters=chapters, tags=tags, limit=limit, mode=mode,
            seed=seed, weak=weak, prefer_ids=prefer_ids,
            include_prereq=include_prereq)
        warnings.extend(sel_warnings)
        exam_id = _exam_id(slug, mode, stamp, picked)
        points = _assign_points(len(picked))
        questions = []
        for index, question in enumerate(picked):
            source = question.source if isinstance(question.source, dict) else {}
            row = {
                "question_id": question.question_id,
                "source_type": "question",
                "title": question.title,
                "chapter": question.chapter,
                "source_label": str(source.get("lecture") or question.chapter or ""),
                "tags": list(question.tags),
                "difficulty": question.difficulty,
                "points": points[index],
                "stem_md": question.stem_md,
                "answer_md": question.answer_md,
                "hints": list(question.hints),
                "exam_scope": question.exam_scope,
                "brick_ids": list(question.brick_ids),
                "blank_lines": DEFAULT_BLANK_LINES,
                "range_warning": "",
            }
            if question.question_id.startswith("oj-") or source.get("kind") == "oj":
                row.update({
                    "source": "oj",
                    "problem_id": str(source.get("problem_id")
                                      or question.question_id[3:]),
                    "bucket": str(source.get("bucket") or question.chapter),
                    "tier": int(source.get("tier") or 0),
                    "tier_label": str(source.get("tier_label") or ""),
                    "url": str(source.get("url") or ""),
                    "hint_count": len([hint for hint in question.hints
                                       if str(hint).strip()]),
                })
            questions.append(row)

    duration = int(duration_min) if duration_min else (
        OJ_DEFAULT_DURATION if mode == "oj" else 120)
    points_total = sum(int(q.get("points") or 0) for q in questions)
    paper = {
        "schema_version": SCHEMA_VERSION,
        "exam_id": exam_id,
        "course_slug": slug,
        "mode": mode,
        "selection_mode": "custom" if is_custom else "random",
        "paper_title": str(paper_title or "").strip()[:120],
        "generated_at": stamp.astimezone().isoformat(timespec="seconds"),
        "seed": seed,
        "filters": {"chapters": chapters or [], "tags": tags or [],
                    "limit": limit, "weak": bool(weak),
                    "include_prereq": bool(include_prereq)},
        "duration_min": duration,
        "counts": {"questions": len(questions), "points_total": points_total},
        "questions": questions,
        "range_warnings": range_warnings,
        "warnings": warnings,
    }
    exams_dir = course_dir / "bank" / EXAM_DIR_NAME
    exams_dir.mkdir(parents=True, exist_ok=True)
    display_name = _course_display(course_dir)
    json_path = exams_dir / f"{exam_id}.json"
    md_path = exams_dir / f"{exam_id}.md"
    dual = export_dual_papers(
        exams_dir, paper, display_name,
        export_pdf=bool(export_pdf), xelatex=xelatex,
        force_backend=pdf_backend)
    if dual["warnings"]:
        paper["warnings"] = list(paper["warnings"]) + list(dual["warnings"])
    paper["pdf_backend"] = dual["pdf_backend"]
    artifacts = _build_artifacts_list(slug, dual["paths"])
    paper["artifacts"] = artifacts
    atomic_write_json(json_path, paper)
    atomic_write_text(md_path, paper_markdown(paper, display_name))
    paths = {
        "json": str(json_path),
        "markdown": str(md_path),
        **dual["paths"],
    }
    return {
        "ok": True,
        "task": "exam-paper",
        "paper": paper,
        "paths": paths,
        "artifacts": artifacts,
        "pdf_backend": dual["pdf_backend"],
        "range_warnings": range_warnings,
    }


def create_basket_review_paper(course_dir: Path, slug: str, *,
                               selected_items: list[Any],
                               paper_title: str = "",
                               answer_placement: str = "appendix",
                               duration_min: int | None = None,
                               mode: str = "written",
                               export_pdf: bool = True,
                               xelatex: Any = None,
                               pdf_backend: str | None = None,
                               now: datetime | None = None,
                               extra_course_dirs: dict[str, Path] | None = None,
                               ) -> dict[str, Any]:
    """组卷篮直接导出离线复习卷（支持 inline / appendix / none 三种答案位与跨课混合条目）。"""
    course_dir = Path(course_dir)
    if mode not in ("written", "oj"):
        raise ExamError(f"不支持的考试模式：{mode!r}（可选 written / oj）")
    try:
        placement = normalize_answer_placement(answer_placement, default="appendix")
    except ValueError as exc:
        raise ExamError(str(exc)) from None
    picked_entries, range_warnings = select_custom_questions(
        course_dir, list(selected_items or []),
        extra_course_dirs=extra_course_dirs)
    default_points = _assign_points(len(picked_entries))
    questions: list[dict[str, Any]] = []
    for idx, entry in enumerate(picked_entries):
        row = dict(entry)
        row.setdefault("points", default_points[idx])
        row["blank_lines"] = clamp_blank_lines(row.get("blank_lines"))
        questions.append(row)

    stamp = now or datetime.now()
    exam_id = _exam_id(slug, "basket", stamp, questions)
    duration = int(duration_min) if duration_min else (
        OJ_DEFAULT_DURATION if mode == "oj" else 90)
    points_total = sum(int(q.get("points") or 0) for q in questions)
    paper = {
        "schema_version": SCHEMA_VERSION,
        "exam_id": exam_id,
        "course_slug": slug,
        "mode": mode,
        "selection_mode": "basket_review",
        "answer_placement": placement,
        "paper_title": str(paper_title or "").strip()[:120] or "考前组卷篮精选复习卷",
        "generated_at": stamp.astimezone().isoformat(timespec="seconds"),
        "duration_min": duration,
        "counts": {"questions": len(questions), "points_total": points_total},
        "questions": questions,
        "range_warnings": range_warnings,
        "warnings": list(range_warnings),
    }
    exams_dir = course_dir / "bank" / EXAM_DIR_NAME
    exams_dir.mkdir(parents=True, exist_ok=True)
    display_name = _course_display(course_dir)
    json_path = exams_dir / f"{exam_id}_review.json"
    exported = export_basket_review_paper(
        exams_dir, paper, display_name,
        answer_placement=placement,
        export_pdf=bool(export_pdf),
        xelatex=xelatex,
        force_backend=pdf_backend)
    if exported["warnings"]:
        paper["warnings"] = list(paper["warnings"]) + list(exported["warnings"])
    paper["pdf_backend"] = exported["pdf_backend"]
    paths = exported["paths"]
    specs = (
        ("review", "pdf", "下载复习卷 (.pdf)", paths.get("review_pdf")),
        ("review", "html", "打开打印版 HTML", paths.get("review_html")),
        ("review", "md", "下载复习卷 (.md)", paths.get("review_md")),
    )
    artifacts: list[dict[str, str]] = []
    for role, fmt, label, raw_path in specs:
        text = str(raw_path or "").strip()
        if not text:
            continue
        p = Path(text)
        if not p.is_file():
            continue
        artifacts.append({
            "role": role,
            "format": fmt,
            "label": label,
            "filename": p.name,
            "url": _exam_file_url(slug, p.name),
            "path": str(p),
        })
    paper["artifacts"] = artifacts
    atomic_write_json(json_path, paper)
    return {
        "ok": True,
        "paper": paper,
        "artifacts": artifacts,
        "pdf_backend": exported["pdf_backend"],
        "answer_placement": placement,
        "range_warnings": range_warnings,
        "warnings": paper["warnings"],
        "json_path": str(json_path),
        "paths": paths,
    }


def _find_question(course_dir: Path,
                   question_id: str) -> QuestionItem | None:
    wanted = str(question_id).strip()
    try:
        bank = _bank(course_dir)
    except ExamError:
        bank = None
    if bank is not None:
        found = next((item for item in bank.questions
                      if item.question_id == wanted), None)
        if found is not None:
            return found
    if wanted.startswith("oj-"):
        found = next((item for item in _oj_question_items(course_dir)
                      if item.question_id == wanted), None)
        if found is not None:
            return found
    if wanted.startswith("brick:"):
        brick_id = wanted[len("brick:"):].strip()
        library = _library_or_none(course_dir)
        brick = next((b for b in (library or {}).get("bricks") or []
                      if isinstance(b, dict)
                      and str(b.get("brick_id") or "") == brick_id), None)
        if brick is not None:
            entry = _brick_to_custom_entry(brick, blank_lines=DEFAULT_BLANK_LINES)
            return QuestionItem(
                question_id=entry["question_id"],
                title=entry["title"],
                chapter=entry["chapter"],
                tags=entry["tags"],
                difficulty=entry["difficulty"],
                stem_md=entry["stem_md"],
                answer_md=entry["answer_md"],
                hints=entry["hints"],
                brick_ids=entry["brick_ids"],
                exam_scope="core",
            )
    return None


def reveal_hint(course_dir: str | Path, question_id: str,
                level: int) -> dict[str, Any]:
    if level not in (1, 2, 3):
        raise ExamError("提示级别必须是 1 / 2 / 3。")
    question = _find_question(Path(course_dir), str(question_id))
    if question is None:
        raise ExamError(f"未找到题目：{question_id}")
    hint = question.hints[level - 1]
    return {
        "ok": True, "task": "exam-hint",
        "question_id": question.question_id,
        "level": level,
        "total_levels": 3,
        "hint": hint,
        "is_empty": not bool(hint.strip()),
    }


def _record_wrong(course_dir: Path, question_id: str, note: str,
                  now: datetime) -> dict[str, Any]:
    path = course_dir / "bank" / "wrong_book.json"
    book = _read_json(path)
    book.setdefault("schema_version", "1.0")
    book["course_slug"] = book.get("course_slug") or course_dir.name
    items = [item for item in book.get("items") or [] if isinstance(item, dict)]
    item = next((entry for entry in items
                 if entry.get("question_id") == question_id), None)
    stamp = now.strftime("%Y-%m-%d %H:%M")
    due = (now.date() + timedelta(days=1)).isoformat()
    if item is None:
        item = {"question_id": question_id}
        items.append(item)
    item["wrong_count"] = int(item.get("wrong_count") or 0) + 1
    item["last_wrong_at"] = stamp
    item["due_at"] = due
    item["status"] = "red"
    if note:
        item["note"] = note
    else:
        item.setdefault("note", "")
    book["items"] = items
    book["updated_at"] = now.astimezone().isoformat(timespec="seconds")
    atomic_write_json(path, book)
    return item


def grade_answer(course_dir: str | Path, slug: str, question_id: str, *,
                 result: str, note: str = "",
                 now: datetime | None = None) -> dict[str, Any]:
    if result not in ("wrong", "correct"):
        raise ExamError("result 只支持 wrong / correct。")
    course_dir = Path(course_dir)
    stamp = now or datetime.now()
    question = _find_question(course_dir, str(question_id))
    if question is None:
        raise ExamError(f"未找到题目：{question_id}")
    library = _library_or_none(course_dir)
    warnings: list[str] = []
    if library is None:
        warnings.append("还没有知识砖，暂时跳过掌握度联动。")
    linked = _linked_brick_ids(question, library)
    mastery_updates: list[dict[str, Any]] = []
    wrong_item: dict[str, Any] | None = None
    if result == "wrong":
        wrong_item = _record_wrong(Path(course_dir), question.question_id,
                                   note, stamp)
        mastery_path = course_dir / "mastery.json"
        for brick_id in linked:
            mastery_updates.append(schedule_review(
                mastery_path, brick_id, "again", course_id=slug,
                now=stamp, increment_wrong=True))
    return {
        "ok": True,
        "task": "exam-grade",
        "question_id": question.question_id,
        "result": result,
        "wrong_book": wrong_item,
        "linked_bricks": linked,
        "mastery_updates": mastery_updates,
        "warnings": warnings,
    }


def exam_stats(course_dir: str | Path) -> dict[str, Any]:
    course_dir = Path(course_dir)
    bank = _bank(course_dir)
    wrong_items = _read_json(course_dir / "bank" / "wrong_book.json").get("items") or []
    mastery = _mastery(course_dir)
    counts = {"red": 0, "yellow": 0, "green": 0, "unrated": 0}
    library = _library_or_none(course_dir)
    brick_ids = {brick.get("brick_id") for brick in (library or {}).get("bricks", [])}
    for brick_id in brick_ids:
        record = mastery.bricks.get(brick_id)
        status = record.status if record else ""
        counts[status if status in counts else "unrated"] += 1
    allowed_count = sum(1 for question in bank.questions
                        if scope_allowed(question))
    return {
        "ok": True,
        "task": "exam-stats",
        "course_slug": course_dir.name,
        "questions": allowed_count,
        "wrong_questions": len([item for item in wrong_items
                                if isinstance(item, dict)]),
        "bricks": len(brick_ids),
        "mastery_counts": counts,
    }
