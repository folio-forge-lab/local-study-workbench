# -*- coding: utf-8 -*-
"""机试靶向看板：复用 kp_sources 中的 OJ 旁挂提示、模板合订本与坑位砖。

数据来源（只读复用，不搬移原始资料）：

* ``knowledge_map/kp_sources.json`` 的 ``by_kp_id[*]`` 下 OJ 旁挂题目列表
  （条目 ``source == "oj"``，含三级 hints / algorithm_bucket / url 等），
  以及其可选的顶层 ``oj_pool``；
* ``knowledge_map/oj_pool.json``（可选工作区导出，完整 OJ 题池；缺失时
  平滑回退到仅读 ``kp_sources.json`` 旁挂逻辑，按 problem_id 去重合并）；
* ``plugin_data/study_pack/compendiums.json`` 中的速查/合订本条目；
* 现有 bricks 库与 mastery / wrong_book 数据。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from src.contracts.models import QuestionItem
from . import compendiums, review_state
from .bricks.library import BricksError, load_library
from .bricks.mastery import load_mastery

TIER_LABELS = {
    1: "T1 签到模拟",
    2: "T2 枚举与字符串",
    3: "T3 搜索与递归",
    4: "T4 贪心与基础 DP",
}
BUCKET_TO_TIER = {
    "模拟": 1, "数组/矩阵操作": 1, "通用": 1,
    "字符串处理": 2, "枚举/暴力": 2, "排序": 2, "位运算/进制": 2,
    "高精度/大整数": 2, "栈/队列": 2, "数论/数学": 2,
    "递归": 3, "图搜索/遍历": 3, "链表/结构体": 3,
    "贪心": 4, "动态规划": 4,
}
OJ_POOL_EXPORT_NAME = "oj_pool.json"
CATEGORY_DEFS = (
    ("grid", "模拟/网格", ("模拟", "数组/矩阵操作")),
    ("search", "BFS/DFS", ("图搜索/遍历",)),
    ("recursion", "递归回溯", ("递归",)),
    ("dp", "DP", ("动态规划",)),
    ("stack_str", "栈/字符串", ("栈/队列", "字符串处理")),
    ("tree", "树/链表", ("树", "链表/结构体")),
    ("sort_greedy", "排序贪心", ("排序", "贪心")),
    ("enum", "枚举/暴力", ("枚举/暴力",)),
    ("bits", "位运算/进制", ("位运算/进制",)),
    ("math", "高精度/数学", ("高精度/大整数", "数论/数学")),
    ("other", "通用/其他", ("通用",)),
)
CATEGORY_LABELS = {key: label for key, label, _buckets in CATEGORY_DEFS}
CATEGORY_ORDER = tuple(key for key, _label, _buckets in CATEGORY_DEFS)
BUCKET_TO_CATEGORY = {
    bucket: key
    for key, _label, buckets in CATEGORY_DEFS
    for bucket in buckets
}


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def tier_for_bucket(bucket: str) -> int:
    return int(BUCKET_TO_TIER.get(str(bucket or "").strip(), 1))


def category_for_bucket(bucket: str) -> str:
    return BUCKET_TO_CATEGORY.get(str(bucket or "").strip(), "other")


def _hints_from_row(row: dict[str, Any]) -> list[str]:
    raw = row.get("hints")
    pairs: list[tuple[int, str]] = []
    if isinstance(raw, list):
        for index, item in enumerate(raw, 1):
            if isinstance(item, dict):
                try:
                    step = int(item.get("step") or index)
                except (TypeError, ValueError):
                    step = index
                text = str(item.get("hint") or item.get("text") or "").strip()
            else:
                step = index
                text = str(item or "").strip()
            if text:
                pairs.append((step, text))
    pairs.sort(key=lambda pair: pair[0])
    texts: list[str] = []
    for _step, text in pairs:
        if text not in texts:
            texts.append(text)
    if not texts:
        fallback = str(row.get("reference_hint") or "").strip()
        if fallback:
            texts.append(fallback)
    hints = texts[:3] + [""] * max(0, 3 - len(texts[:3]))
    return hints


def _normalize_problem(row: dict[str, Any], *, bucket_hint: str = "",
                       kp_ids: list[str] | None = None
                       ) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    source = str(row.get("source") or "").strip().lower()
    if source and source != "oj":
        return None
    problem_id = str(row.get("problem_id") or row.get("id") or "").strip()
    if not problem_id:
        return None
    hints = _hints_from_row(row)
    bucket = str(row.get("algorithm_bucket") or row.get("bucket")
                 or bucket_hint or "通用").strip() or "通用"
    title = str(row.get("title") or "").strip() or \
        f"OJ {row.get('problem_no') or problem_id}"
    try:
        problem_no = int(row.get("problem_no") or 0)
    except (TypeError, ValueError):
        problem_no = 0
    latex = str(row.get("latex") or "").strip()
    statement = str(row.get("statement_truncated")
                    or row.get("statement") or "").strip()
    return {
        "problem_id": problem_id,
        "question_id": f"oj-{problem_id}",
        "title": title,
        "bucket": bucket,
        "tier": tier_for_bucket(bucket),
        "tier_label": TIER_LABELS[tier_for_bucket(bucket)],
        "category": category_for_bucket(bucket),
        "category_label": CATEGORY_LABELS[category_for_bucket(bucket)],
        "unit": str(row.get("unit") or "").strip(),
        "problem_no": problem_no,
        "url": str(row.get("url") or "").strip(),
        "latex": latex,
        "statement_truncated": statement,
        "reference_hint": str(row.get("reference_hint") or "").strip(),
        "hints": hints,
        "hint_count": len([item for item in hints if item]),
        "kp_ids": sorted({str(item) for item in (kp_ids or [])
                          if str(item).strip()}),
        "local_solved": bool(row.get("local_solved")),
    }


def _oj_problem_lists(info: dict[str, Any]):
    seen: set[int] = set()
    for key, value in info.items():
        if not isinstance(value, list) or not str(key).endswith("_problems"):
            continue
        if id(value) in seen:
            continue
        seen.add(id(value))
        yield value
    for key in ("oj_problems", "problems"):
        value = info.get(key)
        if isinstance(value, list) and id(value) not in seen:
            seen.add(id(value))
            yield value


def _iter_raw_oj_rows(payload: dict[str, Any]):
    by_kp = payload.get("by_kp_id")
    if isinstance(by_kp, dict):
        for kp_id, info in by_kp.items():
            if not isinstance(info, dict):
                continue
            for problems in _oj_problem_lists(info):
                for row in problems:
                    if isinstance(row, dict):
                        yield row, [str(kp_id)]
    pool = payload.get("oj_pool")
    pool_rows: list[Any] = []
    if isinstance(pool, list):
        pool_rows = pool
    elif isinstance(pool, dict):
        pool_rows = pool.get("problems") or []
    for entry in pool_rows:
        if not isinstance(entry, dict):
            continue
        problem = entry.get("problem") if isinstance(
            entry.get("problem"), dict) else entry
        if not isinstance(problem, dict):
            continue
        merged = dict(problem)
        if "source" not in merged:
            merged["source"] = "oj"
        if not merged.get("algorithm_bucket"):
            buckets = entry.get("buckets")
            if isinstance(buckets, dict) and buckets:
                merged["algorithm_bucket"] = sorted(
                    buckets, key=lambda key: (-int(buckets.get(key) or 0),
                                              str(key)))[0]
            elif entry.get("bucket"):
                merged["algorithm_bucket"] = entry.get("bucket")
        kp_ids = entry.get("kp_ids") if isinstance(
            entry.get("kp_ids"), list) else []
        yield merged, [str(item) for item in kp_ids if str(item).strip()]


def _merge_problem(merged: dict[str, dict[str, Any]],
                   row: dict[str, Any],
                   kp_ids: list[str] | None) -> None:
    normalized = _normalize_problem(row, kp_ids=kp_ids)
    if normalized is None:
        return
    pid = normalized["problem_id"]
    existing = merged.get(pid)
    if existing is None:
        merged[pid] = normalized
        return
    existing["kp_ids"] = sorted(set(existing.get("kp_ids") or [])
                                | set(normalized.get("kp_ids") or []))
    existing["local_solved"] = bool(existing.get("local_solved")
                                    or normalized.get("local_solved"))
    if existing.get("bucket") in ("", "通用") and \
            normalized.get("bucket") not in ("", "通用"):
        existing.update({
            "bucket": normalized["bucket"],
            "tier": normalized["tier"],
            "tier_label": normalized["tier_label"],
            "category": normalized["category"],
            "category_label": normalized["category_label"],
        })
    if normalized["hint_count"] > existing["hint_count"]:
        existing["hints"] = normalized["hints"]
        existing["hint_count"] = normalized["hint_count"]
    for field in ("title", "url", "latex", "statement_truncated",
                  "unit", "problem_no"):
        if not existing.get(field) and normalized.get(field):
            existing[field] = normalized[field]


def _load_oj_pool_export(course_dir: Path) -> dict[str, Any]:
    """可选的工作区完整 OJ 题池导出；缺失或损坏时静默回退。"""
    path = course_dir / "knowledge_map" / OJ_POOL_EXPORT_NAME
    if not path.is_file():
        return {}
    payload = _read_json(path, {})
    return payload if isinstance(payload, dict) else {}


def load_oj_problems(course_dir: str | Path
                     ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    course_dir = Path(course_dir)
    path = course_dir / "knowledge_map" / "kp_sources.json"
    payload = _read_json(path, {})
    if not isinstance(payload, dict):
        payload = {}
    meta: dict[str, Any] = {}
    sources = payload.get("sources")
    if isinstance(sources, dict) and isinstance(sources.get("oj_hints"), dict):
        meta.update(sources["oj_hints"])
    merged: dict[str, dict[str, Any]] = {}
    for row, kp_ids in _iter_raw_oj_rows(payload):
        _merge_problem(merged, row, kp_ids)
    export = _load_oj_pool_export(course_dir)
    if export:
        for row, kp_ids in _iter_raw_oj_rows(export):
            _merge_problem(merged, row, kp_ids)
        meta["pool_export"] = {
            "source": str(export.get("source") or ""),
            "problem_count": int(export.get("problem_count") or 0),
            "hint_count": int(export.get("hint_count") or 0),
        }
    problems = sorted(
        merged.values(),
        key=lambda row: (int(row["tier"]), CATEGORY_ORDER.index(row["category"]),
                         int(row.get("problem_no") or 0),
                         row["problem_id"]))
    meta["problems_linked"] = len(problems)
    meta["hint_count"] = sum(int(row["hint_count"]) for row in problems)
    return problems, meta


def oj_summary(course_dir: str | Path) -> dict[str, Any]:
    problems, meta = load_oj_problems(course_dir)
    buckets: dict[str, int] = {}
    for row in problems:
        bucket = str(row.get("bucket") or "通用")
        buckets[bucket] = buckets.get(bucket, 0) + 1
    return {
        "problem_count": len(problems),
        "unique_hint_count": sum(int(row.get("hint_count") or 0)
                                 for row in problems),
        "meta": meta,
        "buckets": buckets,
        "tiers": {
            str(tier): sum(1 for row in problems if row["tier"] == tier)
            for tier in (1, 2, 3, 4)
        },
    }


def oj_question_items(course_dir: str | Path) -> list[QuestionItem]:
    problems, _meta = load_oj_problems(course_dir)
    items: list[QuestionItem] = []
    for row in problems:
        stem = row.get("latex") or row.get("statement_truncated") or \
            row.get("title") or row["problem_id"]
        item = QuestionItem(
            question_id=row["question_id"],
            title=row["title"],
            chapter=row["bucket"],
            stem_md=str(stem),
            answer_md="",
            hints=list(row.get("hints") or [""] * 3)[:3] +
            [""] * max(0, 3 - len(row.get("hints") or [])),
            tags=["oj", "coding", f"t{row['tier']}", row["bucket"],
                  row["category_label"]],
            brick_ids=[],
            difficulty=max(1, min(5, int(row.get("tier") or 1) + 1)),
            source={
                "kind": "oj",
                "problem_id": row["problem_id"],
                "bucket": row["bucket"],
                "tier": row["tier"],
                "tier_label": row["tier_label"],
                "url": row.get("url") or "",
                "problem_no": row.get("problem_no") or 0,
                "unit": row.get("unit") or "",
            },
        )
        try:
            item.validate()
        except Exception:  # noqa: BLE001 - 单题异常不拖垮整池
            continue
        items.append(item)
    return items


def _compatible_basic_entry(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(entry.get("id") or ""),
        "title": str(entry.get("title") or ""),
        "kind": str(entry.get("kind") or ""),
        "kind_label": str(entry.get("kind_label") or ""),
        "pdf_url": str(entry.get("pdf_url") or ""),
        "page_count": int(entry.get("page_count") or 0),
        "source_label": str(entry.get("source_label") or ""),
    }


def _materials(workspace: Any, slug: str, course_dir: Path,
               state: dict[str, Any]) -> dict[str, Any]:
    try:
        entries = compendiums.list_entries(workspace, slug)
    except Exception:  # noqa: BLE001 - 索引损坏时退化为空资料栏
        entries = []
    template_tokens = ("模板", "速查", "机试", "cheatsheet")
    templates = []
    for entry in entries:
        haystack = " ".join(str(entry.get(key) or "") for key in (
            "title", "kind_label", "file_name")).casefold()
        if str(entry.get("kind") or "") == "cheatsheet" or \
                any(token in haystack for token in template_tokens):
            templates.append(_compatible_basic_entry(entry))
    all_entries = [_compatible_basic_entry(entry) for entry in entries[:30]]
    try:
        library = load_library(course_dir)
    except BricksError:
        library = {"bricks": []}
    mastery = load_mastery(workspace.paths(slug)["mastery"])
    pitfalls: list[dict[str, Any]] = []
    special_tokens = ("机试", "模板", "避坑", "速查")
    for brick in library.get("bricks") or []:
        if str(brick.get("kind") or "") not in ("pitfall", "易错"):
            continue
        brick_id = str(brick.get("brick_id") or "")
        if not brick_id:
            continue
        record = mastery.bricks.get(brick_id)
        status = record.status if record else ""
        haystack = " ".join(str(brick.get(key) or "") for key in (
            "lecture_stem", "lecture_title", "title"))
        special = any(token in haystack for token in special_tokens)
        root = state.get("root_causes", {}).get(f"brick:{brick_id}")
        pitfalls.append({
            "brick_id": brick_id,
            "title": str(brick.get("title") or brick_id),
            "kind": str(brick.get("kind") or "pitfall"),
            "kind_label": "易错" if str(brick.get("kind") or "") == "pitfall"
            else "坑位",
            "lecture_stem": str(brick.get("lecture_stem") or ""),
            "section": str(brick.get("section") or ""),
            "status": status,
            "wrong_count": int(record.wrong_count or 0) if record else 0,
            "body_md": str(brick.get("body_md") or "")[:400],
            "special": special,
            "root_cause": root,
        })
    pitfalls.sort(key=lambda row: (
        0 if row["special"] else 1,
        0 if row["status"] == "red" else 1,
        row["brick_id"]))
    return {
        "templates": templates[:8],
        "all_compendiums": all_entries,
        "pitfall_bricks": pitfalls[:12],
        "pitfall_total": len(pitfalls),
    }


def _exam_info(binding: Any, now: datetime) -> dict[str, Any]:
    exam = binding.exam if isinstance(binding.exam, dict) else {}
    date_text = str(exam.get("date") or "").strip()
    days_left = None
    if date_text:
        try:
            exam_date = datetime.fromisoformat(date_text[:10]).date()
            days_left = (exam_date - now.date()).days
        except ValueError:
            days_left = None
    return {
        "date": date_text[:10],
        "kind": str(exam.get("kind") or ""),
        "days_left": days_left,
    }


def coding_board(workspace: Any, binding: Any, *,
                 now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    slug = binding.course_slug
    course_dir = workspace.course_dir(slug)
    problems, meta = load_oj_problems(course_dir)
    state = review_state.coding_view(workspace, slug)
    problem_states = state.get("problems") or {}
    hint_levels = state.get("hint_levels") or {}
    root_causes = state.get("root_causes") or {}
    rows: list[dict[str, Any]] = []
    for problem in problems:
        pid = problem["problem_id"]
        pstate = str(problem_states.get(pid) or "redo")
        if pstate not in review_state.CODING_STATES:
            pstate = "redo"
        qid = problem["question_id"]
        rows.append({
            **problem,
            "state": pstate,
            "state_label": review_state.CODING_STATE_LABELS[pstate],
            "hint_level": int(hint_levels.get(qid) or 0),
            "root_cause": root_causes.get(f"wrong:{qid}"),
        })
    by_category: dict[str, list[dict[str, Any]]] = {
        key: [] for key in CATEGORY_ORDER}
    for row in rows:
        by_category.setdefault(row["category"], []).append(row)
    matrix = []
    for key in CATEGORY_ORDER:
        items = by_category.get(key) or []
        if not items:
            continue
        counts = {name: 0 for name in review_state.CODING_STATES}
        for item in items:
            counts[item["state"]] = counts.get(item["state"], 0) + 1
        matrix.append({
            "id": key,
            "label": CATEGORY_LABELS[key],
            "total": len(items),
            "counts": counts,
            "problems": [{
                "problem_id": item["problem_id"],
                "question_id": item["question_id"],
                "title": item["title"],
                "bucket": item["bucket"],
                "tier": item["tier"],
                "state": item["state"],
                "state_label": item["state_label"],
                "url": item["url"],
            } for item in items],
        })
    by_tier: dict[int, list[dict[str, Any]]] = {1: [], 2: [], 3: [], 4: []}
    for row in rows:
        by_tier.setdefault(int(row["tier"]), []).append(row)
    tiers = [{
        "tier": tier,
        "label": TIER_LABELS[tier],
        "count": len(by_tier.get(tier) or []),
        "problem_ids": [row["problem_id"] for row in by_tier.get(tier) or []],
    } for tier in (1, 2, 3, 4)]

    bank_path = workspace.paths(slug)["question_bank"]
    bank_questions = _read_json(bank_path, {}).get("questions") or []
    titles: dict[str, str] = {}
    if isinstance(bank_questions, list):
        for question in bank_questions:
            if isinstance(question, dict) and question.get("question_id"):
                titles[str(question["question_id"])] = str(
                    question.get("title") or "")
    for row in rows:
        titles[row["question_id"]] = row["title"]
    wrong_book = _read_json(course_dir / "bank" / "wrong_book.json", {})
    wrong_items: list[dict[str, Any]] = []
    for item in (wrong_book.get("items") if isinstance(wrong_book, dict)
                 else []) or []:
        if not isinstance(item, dict) or not item.get("question_id"):
            continue
        qid = str(item["question_id"])
        wrong_items.append({
            "question_id": qid,
            "title": titles.get(qid) or qid,
            "wrong_count": int(item.get("wrong_count") or 0),
            "last_wrong_at": str(item.get("last_wrong_at") or ""),
            "due_at": str(item.get("due_at") or ""),
            "status": str(item.get("status") or ""),
            "note": str(item.get("note") or ""),
            "root_cause": root_causes.get(f"wrong:{qid}"),
        })

    try:
        library = load_library(course_dir)
    except BricksError:
        library = {"bricks": []}
    mastery = load_mastery(workspace.paths(slug)["mastery"])
    red_bricks: list[dict[str, Any]] = []
    for brick in library.get("bricks") or []:
        brick_id = str(brick.get("brick_id") or "")
        if not brick_id:
            continue
        record = mastery.bricks.get(brick_id)
        status = record.status if record else ""
        wrong_count = int(record.wrong_count or 0) if record else 0
        if status != "red" and wrong_count <= 0:
            continue
        red_bricks.append({
            "brick_id": brick_id,
            "title": str(brick.get("title") or brick_id),
            "kind": str(brick.get("kind") or ""),
            "lecture_stem": str(brick.get("lecture_stem") or ""),
            "section": str(brick.get("section") or ""),
            "status": status,
            "wrong_count": wrong_count,
            "body_md": str(brick.get("body_md") or "")[:300],
            "root_cause": root_causes.get(f"brick:{brick_id}"),
        })
    red_bricks.sort(key=lambda row: (-row["wrong_count"],
                                     0 if row["status"] == "red" else 1,
                                     row["brick_id"]))

    return {
        "ok": True,
        "course": slug,
        "name": binding.display_name or slug,
        "review_mode": "coding",
        "exam": _exam_info(binding, now),
        "oj": {
            "source": meta,
            "problems": rows,
            "problem_count": len(rows),
            "unique_hint_count": sum(int(row["hint_count"]) for row in rows),
            "buckets": {
                bucket: sum(1 for row in rows if row["bucket"] == bucket)
                for bucket in sorted({row["bucket"] for row in rows})
            },
        },
        "matrix": matrix,
        "tiers": tiers,
        "wrong_items": wrong_items,
        "red_bricks": red_bricks,
        "root_cause": {
            "verdicts": list(review_state.ROOT_CAUSE_VERDICTS),
            "verdict_labels": dict(
                review_state.ROOT_CAUSE_VERDICT_LABELS),
            "tags": list(review_state.ROOT_CAUSE_TAGS),
            "states": dict(review_state.CODING_STATE_LABELS),
            "root_causes": root_causes,
        },
        "materials": _materials(workspace, slug, course_dir, state),
        "weak_problem_ids": review_state.weak_problem_ids(
            {"coding": state}, wrong_items),
        "state": state,
        "generated_at": now.astimezone().isoformat(timespec="seconds"),
    }
