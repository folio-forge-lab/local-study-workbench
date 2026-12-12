# -*- coding: utf-8 -*-
"""图片 / 文本错题入库（Study Pack 专属接口实现）。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from src.common.atomic import atomic_write_json
from src.common.workspace import Workspace
from src.contracts.models import QuestionBank, QuestionItem, load_question_bank
from src.ingest.fts import build_index
from src.web.ocr import OcrUnavailable, ocr_image
from .bricks import schedule_review
from .exam import grade_answer


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def _next_question_id(bank: QuestionBank) -> tuple[str, int]:
    next_number = max(1, int(bank.next_id or 1))
    for question in bank.questions:
        suffix = question.question_id.rsplit("-", 1)[-1]
        if suffix.isdigit():
            next_number = max(next_number, int(suffix) + 1)
    return f"q-{next_number:04d}", next_number + 1


def ingest_wrong_image(workspace: Workspace, slug: str, *,
                       image_bytes: bytes | None = None, text: str = "",
                       question_id: str = "",
                       brick_ids: list[str] | None = None,
                       vision_hook=None,
                       now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    binding = workspace.binding(slug)
    course_dir = workspace.course_dir(binding.course_slug)
    paths = workspace.paths(binding.course_slug)
    extracted = str(text or "").strip()
    used = "manual"
    if not extracted and image_bytes:
        if vision_hook is not None:
            try:
                extracted = str(vision_hook(image_bytes) or "").strip()
                used = "vision_hook"
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "status": "vision_error",
                        "error": f"视觉转写失败：{exc}"}
        if not extracted:
            try:
                extracted = ocr_image(image_bytes)
                used = "ocr"
            except OcrUnavailable as exc:
                return {"ok": False, "status": "needs_text", "error": str(exc)}
    if not extracted:
        return {"ok": False, "status": "needs_text",
                "error": "未获得题目文本；请手动输入题干，或配置本地 OCR / 视觉钩子。"}

    ids = [str(item).strip() for item in brick_ids or [] if str(item).strip()]
    bank_path = paths["question_bank"]
    bank = load_question_bank(bank_path) if bank_path.is_file() \
        else QuestionBank(course_slug=binding.course_slug)
    question = next((item for item in bank.questions
                     if item.question_id == str(question_id).strip()), None)
    created = False
    if question is None:
        qid = str(question_id).strip()
        if qid:
            qid_number = 0
        else:
            qid, qid_number = _next_question_id(bank)
        title = next((line.strip() for line in extracted.splitlines()
                      if line.strip()), qid)[:60]
        question = QuestionItem(
            question_id=qid, title=title, stem_md=extracted,
            hints=["", "", ""], tags=[], brick_ids=ids,
            difficulty=1, source={"kind": f"web_{used}", "file": "", "ref": ""},
            created_at=_stamp(now), updated_at=_stamp(now))
        question.validate()
        bank.questions.append(question)
        bank.next_id = max(int(bank.next_id or 1),
                           (qid_number or int(bank.next_id or 1)))
        created = True
    elif ids:
        question.brick_ids = ids
        question.updated_at = _stamp(now)
    bank.updated_at = _stamp(now)
    bank.validate()
    atomic_write_json(bank_path, bank.to_dict())
    build_index(paths["fts_db"], bank.questions)

    grade = grade_answer(course_dir, binding.course_slug, question.question_id,
                         result="wrong", note="图片错题入库", now=now)
    linked = set(grade.get("linked_bricks") or [])
    extra_updates = []
    for brick_id in ids:
        if brick_id in linked:
            continue
        try:
            extra_updates.append(schedule_review(
                paths["mastery"], brick_id, "again",
                course_id=binding.course_slug, now=now, increment_wrong=True))
        except (ValueError, OSError):
            continue
    return {
        "ok": True,
        "course": binding.course_slug,
        "question_id": question.question_id,
        "created_question": created,
        "used": used,
        "extracted_text": extracted,
        "wrong_book": grade.get("wrong_book"),
        "linked_bricks": sorted(linked),
        "extra_mastery_updates": extra_updates,
    }
