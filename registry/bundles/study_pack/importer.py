# -*- coding: utf-8 -*-
"""Study Pack 导入钩子：知识砖归档与题库写入。

宿主 ``POST /api/v1/import/bundle`` 在写完通用笔记 / PDF 后，把
``bricks`` 与 ``questions`` 载荷交给已启用插件的同名 import_hook：

* ``bricks``：只存档到 ``courses/<slug>/imports/<import_id>/bricks/``，
  绝不自动合并进复习状态（避免污染掌握度）；
* ``questions``：除原样存档外，按契约合并进 ``bank/question_bank.json``
  并重建 FTS 索引（``overwrite=true`` 时覆盖同 ID 题目）。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Mapping

from src.common.atomic import atomic_write_json
from src.contracts.models import (
    ContractError,
    QuestionBank,
    QuestionItem,
    load_question_bank,
)
from src.ingest.fts import build_index

SCHEMA_VERSION = "1.0"
MAX_BRICKS = 5000
MAX_QUESTIONS = 5000


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def _safe_filename(value: Any, *, fallback: str = "file") -> str:
    from pathlib import Path
    name = Path(str(value or "").replace("\\", "/")).name
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" ._")
    return name or fallback


def _normalize_bricks(raw: Any, session_id: str
                      ) -> tuple[dict[str, Any], str]:
    if isinstance(raw, list):
        document: dict[str, Any] = {"bricks": raw}
    elif isinstance(raw, Mapping):
        document = dict(raw)
    else:
        raise ValueError("bricks 必须是数组或对象。")
    bricks = document.get("bricks")
    if bricks is None:
        bricks = []
    if not isinstance(bricks, list):
        raise ValueError("bricks.bricks 必须是数组。")
    if len(bricks) > MAX_BRICKS:
        raise ValueError(f"知识砖数量超过上限（{MAX_BRICKS}）。")
    cleaned: list[dict[str, Any]] = []
    for index, item in enumerate(bricks, start=1):
        if not isinstance(item, Mapping):
            raise ValueError(f"第 {index} 块知识砖不是对象。")
        brick = dict(item)
        brick_id = str(brick.get("brick_id") or "").strip()
        title = str(brick.get("title") or "").strip()
        if not brick_id or not title:
            raise ValueError(f"第 {index} 块知识砖缺少 brick_id 或 title。")
        cleaned.append(brick)
    lecture_stem = str(document.get("lecture_stem") or session_id
                      or "imported").strip()
    document.update({
        "schema_version": str(document.get("schema_version") or SCHEMA_VERSION),
        "lecture_stem": lecture_stem,
        "brick_count": len(cleaned),
        "bricks": cleaned,
    })
    return document, lecture_stem


def hook_import_bricks(ctx) -> dict[str, Any]:
    raw = ctx.payload.get("bricks")
    if raw is None:
        return {}
    document, lecture_stem = _normalize_bricks(raw, ctx.session_id)
    name = _safe_filename(f"{lecture_stem}.bricks.json",
                          fallback="imported.bricks.json")
    if not name.endswith(".bricks.json"):
        name += ".bricks.json"
    data = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8") \
        + b"\n"
    ctx.write_file(f"bricks/{name}", data)
    return {
        "summary": {"count": len(document["bricks"]),
                    "lecture_stem": lecture_stem},
        "warnings": [],
    }


def _text(value: Any) -> str:
    return str(value or "").strip()


def _str_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        raw = [str(item) for item in value]
    elif isinstance(value, str):
        raw = re.split(r"[,，、;；\s]+", value)
    else:
        raw = []
    out: list[str] = []
    for item in raw:
        item = item.strip()
        if item and item not in out:
            out.append(item)
    return out


def _clean_hints(values: Any) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return []
    out: list[str] = []
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if not text or text.casefold() == "none":
            continue
        out.append(text)
        if len(out) == 3:
            break
    return out


def _coerce_question(item: Mapping[str, Any], stamp: str) -> QuestionItem:
    hints_raw = item.get("hints")
    if isinstance(hints_raw, (list, tuple)):
        raw_hints = hints_raw
    else:
        raw_hints = [item.get(f"hint{index}") for index in (1, 2, 3)]
    cleaned = _clean_hints(raw_hints)
    hints = (cleaned + ["", "", ""])[:3] if cleaned else []
    try:
        difficulty = int(item.get("difficulty") or 1)
    except (TypeError, ValueError):
        difficulty = 1
    difficulty = min(5, max(1, difficulty))
    question = QuestionItem(
        question_id=_text(item.get("question_id") or item.get("id")),
        title=_text(item.get("title")),
        chapter=_text(item.get("chapter")),
        stem_md=_text(item.get("stem_md") or item.get("stem")
                      or item.get("question")),
        answer_md=_text(item.get("answer_md") or item.get("answer")
                        or item.get("solution")),
        hints=hints,
        tags=_str_list(item.get("tags")),
        brick_ids=_str_list(item.get("brick_ids") or item.get("bricks")),
        difficulty=difficulty,
        source={
            "kind": "import_bundle",
            "file": _text(item.get("source_ref") or ""),
            "ref": "",
        },
        created_at=stamp,
        updated_at=stamp,
    )
    if question.stem_md and not question.title:
        first = next((line.strip() for line in question.stem_md.splitlines()
                      if line.strip()), "")
        question.title = first[:60]
    return question


def hook_import_questions(ctx) -> dict[str, Any]:
    raw = ctx.payload.get("questions")
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        items = raw.get("questions") or []
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError("questions 必须是数组或含 questions 的对象。")
    if not isinstance(items, list):
        raise ValueError("questions.questions 必须是数组。")
    if len(items) > MAX_QUESTIONS:
        raise ValueError(f"题目数量超过上限（{MAX_QUESTIONS}）。")

    ctx.write_file("questions/questions.json", (json.dumps(
        {"schema_version": SCHEMA_VERSION, "questions": items},
        ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

    workspace = ctx.workspace
    slug = ctx.slug
    paths = workspace.ensure_course_layout(slug)
    bank_path = paths["question_bank"]
    if bank_path.is_file():
        bank = load_question_bank(bank_path)
    else:
        bank = QuestionBank(course_slug=slug)
    bank.course_slug = bank.course_slug or slug
    existing = {question.question_id: question for question in bank.questions}
    next_number = max([bank.next_id or 1] + [
        int(question.question_id.rsplit("-", 1)[-1]) + 1
        for question in bank.questions
        if question.question_id.rsplit("-", 1)[-1].isdigit()] + [1])
    stamp = _stamp(ctx.now)
    imported = 0
    skipped: list[str] = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, Mapping):
            skipped.append(f"第 {index} 条题目不是对象。")
            continue
        try:
            question = _coerce_question(item, stamp)
            if not question.question_id:
                while True:
                    question.question_id = f"q-{next_number:04d}"
                    next_number += 1
                    if question.question_id not in existing:
                        break
            question.validate()
        except (ContractError, ValueError) as exc:
            skipped.append(f"第 {index} 条题目被跳过：{exc}")
            continue
        if question.question_id in existing:
            if not ctx.overwrite:
                skipped.append(
                    f"question_id {question.question_id} 已存在，已跳过。")
                continue
            for position, old in enumerate(bank.questions):
                if old.question_id == question.question_id:
                    question.created_at = old.created_at or stamp
                    bank.questions[position] = question
                    break
            existing[question.question_id] = question
            imported += 1
            continue
        bank.questions.append(question)
        existing[question.question_id] = question
        imported += 1
    bank.updated_at = stamp
    bank.next_id = max(next_number, max(
        [1] + [int(question.question_id.rsplit("-", 1)[-1]) + 1
               for question in bank.questions
               if question.question_id.rsplit("-", 1)[-1].isdigit()]))
    bank.validate()
    atomic_write_json(bank_path, bank.to_dict())
    build_index(paths["fts_db"], bank.questions)
    return {
        "summary": {"imported": imported, "skipped": len(skipped)},
        "warnings": skipped[:10],
    }
