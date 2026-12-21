# -*- coding: utf-8 -*-
"""模拟自测引擎：按章节/标签抽题、限时 OJ 模式、渐进提示与错题联动。"""
from __future__ import annotations

import hashlib
import json
import random
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..bricks.library import BricksError, load_library
from ..bricks.mastery import load_mastery, schedule_review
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
             questions: list[QuestionItem]) -> str:
    digest = hashlib.sha1(
        (stamp.isoformat() + "|" + ",".join(question.question_id
                                            for question in questions)
         ).encode("utf-8")).hexdigest()[:6]
    return f"{slug}-{mode}-{stamp.strftime('%Y%m%d-%H%M%S')}-{digest}"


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


def create_paper(course_dir: str | Path, slug: str, *,
                 chapters: list[str] | None = None,
                 tags: list[str] | None = None,
                 limit: int | None = None, mode: str = "written",
                 duration_min: int | None = None, seed: int | None = None,
                 now: datetime | None = None, weak: bool = False,
                 prefer_ids: list[str] | None = None,
                 include_prereq: bool = False) -> dict[str, Any]:
    course_dir = Path(course_dir)
    stamp = now or datetime.now()
    picked, warnings = select_questions(
        course_dir, chapters=chapters, tags=tags, limit=limit, mode=mode,
        seed=seed, weak=weak, prefer_ids=prefer_ids,
        include_prereq=include_prereq)
    duration = int(duration_min) if duration_min else (
        OJ_DEFAULT_DURATION if mode == "oj" else 120)
    exam_id = _exam_id(slug, mode, stamp, picked)
    points = _assign_points(len(picked))
    questions = []
    for index, question in enumerate(picked):
        row = {
            "question_id": question.question_id,
            "title": question.title,
            "chapter": question.chapter,
            "tags": list(question.tags),
            "difficulty": question.difficulty,
            "points": points[index],
            "stem_md": question.stem_md,
            "answer_md": question.answer_md,
            "exam_scope": question.exam_scope,
        }
        source = question.source if isinstance(question.source, dict) else {}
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
    paper = {
        "schema_version": SCHEMA_VERSION,
        "exam_id": exam_id,
        "course_slug": slug,
        "mode": mode,
        "generated_at": stamp.astimezone().isoformat(timespec="seconds"),
        "seed": seed,
        "filters": {"chapters": chapters or [], "tags": tags or [],
                    "limit": limit, "weak": bool(weak),
                    "include_prereq": bool(include_prereq)},
        "duration_min": duration,
        "counts": {"questions": len(questions), "points_total": sum(points)},
        "questions": questions,
        "warnings": warnings,
    }
    exams_dir = course_dir / "bank" / EXAM_DIR_NAME
    exams_dir.mkdir(parents=True, exist_ok=True)
    json_path = exams_dir / f"{exam_id}.json"
    md_path = exams_dir / f"{exam_id}.md"
    atomic_write_json(json_path, paper)
    atomic_write_text(md_path, paper_markdown(paper, _course_display(course_dir)))
    return {"ok": True, "task": "exam-paper", "paper": paper,
            "paths": {"json": str(json_path), "markdown": str(md_path)}}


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
