# -*- coding: utf-8 -*-
"""组卷、会话状态机、跨轮薄弱错题本与知识点/覆盖度视图。

写入仅两处：mastery.json（经 bricks.mastery.schedule_review 文件锁+原子写）
与 plugin_data/study_pack/drill_state.json（store.update_state 原子写）。
"""
from __future__ import annotations

import random
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from ..bricks import schedule_review
from . import matcher, sources, store
from .sources import (
    BOOK_LABELS,
    EXTERNAL_SOURCES,
    MODES,
    NOTE_SOURCES,
    RATING_MAP,
    RATING_RESULT,
    SOURCE_FILTERS,
    TIER_LABELS,
    _difficulty_tier,
    _external_problem_lists,
    _kp_lecture_date,
    _apply_kp_override,
    _tier,
    bucket_catalog,
    filter_pool,
    load_kp_overrides,
    load_sources,
)
from .store import (
    AI_PROBLEM_LIMIT,
    AI_REFORMAT_LIMIT,
    AI_SOLUTION_LIMIT,
    HISTORY_LIMIT,
    SCHEMA_VERSION,
    STATE_REL,
    WEAK_BOOK_LIMIT,
    load_state as _load_state,
    read_json as _read_json,
    stamp as _stamp,
    state_path,
    update_state as _update,
)

AI_SOLUTION_LIMIT = AI_SOLUTION_LIMIT
AI_VERIFICATION_NOTICE = (
    "AI 参考 · 需核验：AI 生成题（ai_generated），需核验条件与解答严密性，"
    "不得当作真题。")
AI_SOLUTION_NOTICE = "AI 参考 · 需核验：AI 生成参考解答，需自行核验。"


def _attach_candidates(queue: list[dict], by_date: dict[str, list[dict]],
                       all_bricks: list[dict],
                       overrides: dict[str, list[str]] | None = None) -> None:
    for problem in queue:
        info = matcher.match_problem(problem, by_date, all_bricks, overrides)
        problem["candidates"] = info["candidates"]
        problem["match_confidence"] = info["confidence"]
        problem["kp_matches"] = info["kp_matches"]


def _compute_match_info(workspace: Any, slug: str, problem: dict,
                        by_date: dict[str, list[dict]] | None = None,
                        all_bricks: list[dict] | None = None,
                        overrides: dict[str, list[str]] | None = None
                        ) -> dict[str, Any]:
    paths = workspace.paths(slug)
    if by_date is None:
        by_date = matcher.load_brick_index(paths["bricks_dir"],
                                           paths["bricks_index"])
    if all_bricks is None:
        all_bricks = [b for rows in by_date.values() for b in rows]
    if overrides is None:
        overrides = matcher.load_problem_overrides(paths["knowledge_map_dir"])
    return matcher.match_problem(problem, by_date, all_bricks, overrides)


def _compute_candidates(workspace: Any, slug: str, problem: dict,
                        by_date: dict[str, list[dict]] | None = None,
                        all_bricks: list[dict] | None = None,
                        overrides: dict[str, list[str]] | None = None
                        ) -> list[dict]:
    return _compute_match_info(workspace, slug, problem, by_date, all_bricks,
                               overrides)["candidates"]


def _repair_session_candidates(workspace: Any, slug: str, session: dict
                               ) -> dict:
    """旧算法留下的候选砖/置信度与当前算法不一致时刷新（修复前备份状态）。"""
    queue = session.get("queue") or []
    if not queue:
        return session
    paths = workspace.paths(slug)
    by_date = matcher.load_brick_index(paths["bricks_dir"], paths["bricks_index"])
    all_bricks = [b for rows in by_date.values() for b in rows]
    overrides = matcher.load_problem_overrides(paths["knowledge_map_dir"])
    updates: dict[str, dict] = {}
    for problem in queue:
        info = matcher.match_problem(problem, by_date, all_bricks, overrides)
        stored_ids = [str(b.get("brick_id") or "")
                      for b in problem.get("candidates") or []
                      if isinstance(b, dict)]
        fresh_ids = [str(b.get("brick_id") or "")
                     for b in info["candidates"]]
        if (stored_ids != fresh_ids
                or problem.get("match_confidence") != info["confidence"]
                or problem.get("kp_matches") != info["kp_matches"]):
            updates[str(problem.get("problem_id") or "")] = {
                "candidates": info["candidates"],
                "match_confidence": info["confidence"],
                "kp_matches": info["kp_matches"],
            }
    if not updates:
        return session
    store.backup_state(workspace, slug, "repair")
    captured: dict[str, Any] = {}

    def mutator(course_state: dict) -> None:
        sess = course_state.get("session")
        if not sess:
            return
        for row in sess.get("queue") or []:
            pid = str(row.get("problem_id") or "")
            if pid in updates:
                row.update(updates[pid])
        captured["session"] = sess

    _update(workspace, slug, mutator)
    return captured.get("session") or session


# ------------------------------------------------------------ 组卷 ----
def build_gradient_queue(problems: dict[str, dict], bucket: str,
                         screen: int, per_tier: int, seed: int,
                         done_ids: set[str]) -> tuple[list[dict], list[str]]:
    rng = random.Random(seed)
    pool = [p for p in problems.values() if bucket in p["buckets"]]
    warnings: list[str] = []
    if not pool:
        raise ValueError(f"专题桶「{bucket}」没有范围内题目。")
    fresh = [p for p in pool if p["problem_id"] not in done_ids]
    if len(fresh) >= screen + per_tier * 3:
        pool = fresh
    elif fresh:
        warnings.append(f"新题不足（{len(fresh)}），允许复用已刷过的题。")
    by_tier = {tier: [p for p in pool if p["tier"] == tier]
               for tier in ("easy", "mid", "hard")}
    for tier in by_tier:
        rng.shuffle(by_tier[tier])
    used: set[str] = set()

    def take(tier: str, count: int, fallback: tuple[str, ...]) -> list[dict]:
        picked: list[dict] = []
        for source_tier in (tier,) + fallback:
            for problem in by_tier[source_tier]:
                if len(picked) >= count:
                    break
                if problem["problem_id"] in used:
                    continue
                used.add(problem["problem_id"])
                row = dict(problem)
                row["tier"] = tier
                picked.append(row)
            if len(picked) >= count:
                break
        if len(picked) < count:
            warnings.append(f"「{TIER_LABELS[tier]}」档题量不足，取到 {len(picked)} 道。")
        return picked

    queue: list[dict] = []
    screen_need = max(0, screen)
    screened: list[dict] = []
    if screen_need:
        # 快筛优先：有 answer_md 的 P1 真题 / P2 笔记·习题课原题（避免首题塞无解答外部题）
        preferred = [p for p in pool
                     if str(p.get("answer_md") or "").strip()
                     and p.get("source") in ("bank", "note", "exercise", "selftest")]
        bank_pref = [p for p in preferred if p.get("source") == "bank"]
        other_pref = [p for p in preferred if p.get("source") != "bank"]
        rng.shuffle(bank_pref)
        rng.shuffle(other_pref)
        for problem in bank_pref + other_pref:
            if len(screened) >= screen_need:
                break
            if problem["problem_id"] in used:
                continue
            used.add(problem["problem_id"])
            row = dict(problem)
            row["tier"] = "screen"
            screened.append(row)
    if len(screened) < screen_need:
        screened.extend(take("easy", screen_need - len(screened), ("mid", "hard")))
    for row in screened:
        row["tier"] = "screen"
    queue.extend(screened)
    queue.extend(take("easy", per_tier, ("mid", "hard")))
    queue.extend(take("mid", per_tier, ("easy", "hard")))
    hard = take("hard", per_tier, ("mid", "easy"))
    calculus_pool = any(p.get("book_id") in ("advanced-math-b1", "math-analysis-1")
                        for p in pool)
    if calculus_pool and hard and not any(
            p["book_id"] == "math-analysis-1" for p in hard):
        warnings.append("本专题无数分难题，难档由 b1 少提示题递补。")
    queue.extend(hard)
    return queue, warnings


def build_mixed_queue(problems: dict[str, dict], bank: list[dict],
                      count: int, seed: int,
                      done_ids: set[str]) -> tuple[list[dict], list[str]]:
    rng = random.Random(seed)
    cross = [p for p in problems.values() if p["cross"]]
    rng.shuffle(cross)
    bank = list(bank)
    rng.shuffle(bank)
    queue: list[dict] = []
    used: set[str] = set()
    warnings: list[str] = []
    for pool in (cross, bank):
        for problem in pool:
            if len(queue) >= count:
                break
            pid = problem["problem_id"]
            if pid in used or pid in done_ids:
                continue
            used.add(pid)
            queue.append(dict(problem))
    if len(queue) < count:
        warnings.append(f"综合题池不足，取到 {len(queue)} 道。")
    if not any(p.get("source") in EXTERNAL_SOURCES
               or p.get("book_id") in ("advanced-math-b1", "math-analysis-1")
               for p in queue):
        warnings.append("没有可用跨专题缓存题，全部来自历年真题。")
    return queue, warnings


def build_mixed_queue_v2(pools: dict[str, Any], count: int, seed: int,
                         done_ids: set[str], sources: str = "all"
                         ) -> tuple[list[dict], list[str]]:
    """跨章综合 v2：P3 跨专题 → P1 真题 → P2 笔记/习题课 → 其余外部题。"""
    rng = random.Random(seed)
    merged = filter_pool(pools["merged"], sources)
    cross = [p for p in merged.values()
             if p.get("cross") and p.get("source") in EXTERNAL_SOURCES]
    bank = [p for p in merged.values() if p.get("source") == "bank"]
    note = [p for p in merged.values() if p.get("source") in NOTE_SOURCES]
    rest = [p for p in merged.values()
            if p.get("source") in EXTERNAL_SOURCES and not p.get("cross")]
    for pool in (cross, bank, note, rest):
        rng.shuffle(pool)
    queue: list[dict] = []
    used: set[str] = set()
    warnings: list[str] = []
    for pool in (cross, bank, note, rest):
        for problem in pool:
            if len(queue) >= count:
                break
            pid = problem["problem_id"]
            if pid in used or pid in done_ids:
                continue
            used.add(pid)
            queue.append(dict(problem))
    if len(queue) < count:
        fresh = [p for p in merged.values() if p["problem_id"] not in used]
        rng.shuffle(fresh)
        for problem in fresh:
            if len(queue) >= count:
                break
            used.add(problem["problem_id"])
            queue.append(dict(problem))
    if len(queue) < count:
        warnings.append(f"综合题池不足，取到 {len(queue)} 道。")
    if not any(p["source"] in EXTERNAL_SOURCES for p in queue):
        warnings.append("没有可用外部梯度题，综合卷由真题与笔记/习题课题目构成。")
    return queue, warnings


def build_note_queue(pools: dict[str, Any], bucket: str, count: int,
                     seed: int, done_ids: set[str]) -> tuple[list[dict], list[str]]:
    rng = random.Random(seed)
    pool = [p for p in pools["note"].values()
            if not bucket or bucket in (p.get("buckets") or [])]
    if not pool:
        raise ValueError("本课没有可用的笔记/习题课题目（P2 旁挂缺失或为空）。")
    warnings: list[str] = []
    fresh = [p for p in pool if p["problem_id"] not in done_ids]
    if len(fresh) >= count:
        pool = fresh
    elif fresh:
        warnings.append(f"新题不足（{len(fresh)}），允许复用已做过的题。")
    by_tier = {tier: [p for p in pool if p["tier"] == tier]
               for tier in ("easy", "mid", "hard")}
    for tier in by_tier:
        rng.shuffle(by_tier[tier])
    queue: list[dict] = []
    used: set[str] = set()
    for tier in ("easy", "mid", "hard"):
        for problem in by_tier[tier]:
            if len(queue) >= count:
                break
            if problem["problem_id"] in used:
                continue
            used.add(problem["problem_id"])
            queue.append(dict(problem))
    if len(queue) < count:
        warnings.append(f"笔记/习题课题池不足，取到 {len(queue)} 道。")
    return queue, warnings


def build_exam_queue(pools: dict[str, Any], count: int, seed: int,
                     done_ids: set[str]) -> tuple[list[dict], list[str]]:
    rng = random.Random(seed)
    bank = list(pools["bank"])
    if not bank:
        raise ValueError("本课没有可用真题/题库题（P1 为空）。")
    fresh = [p for p in bank if p["problem_id"] not in done_ids]
    warnings: list[str] = []
    if len(fresh) >= count:
        bank = fresh
    elif fresh:
        warnings.append(f"新真题不足（{len(fresh)}），允许复用已做过的题。")
    core = [p for p in bank if p.get("exam_scope") == "core"]
    other = [p for p in bank if p.get("exam_scope") != "core"]
    rng.shuffle(core)
    rng.shuffle(other)
    queue = [dict(p) for p in (core + other)[:count]]
    if len(queue) < count:
        warnings.append(f"真题池不足，取到 {len(queue)} 道。")
    if other and not core:
        warnings.append("本题库无 core 标记（如机试自测卷），按题库题口径练习。")
    return queue, warnings


def build_wrong_queue(course: dict, pools: dict[str, Any], count: int,
                      seed: int, include_variants: bool = True
                      ) -> tuple[list[dict], list[str]]:
    rng = random.Random(seed)
    weak = course.get("weak_book") or {}
    merged = pools["merged"]
    queue: list[dict] = []
    warnings: list[str] = []
    entries = [entry for entry in weak.values()
               if isinstance(entry, dict) and not entry.get("resolved")]
    entries.sort(key=lambda e: (-int(e.get("wrong_count") or 0),
                                str(e.get("last_at") or "")))
    used: set[str] = set()
    for entry in entries:
        if len(queue) >= count:
            break
        pid = str(entry.get("problem_id") or "")
        if not pid or pid in used:
            continue
        row = merged.get(pid) or entry.get("problem")
        if not isinstance(row, dict):
            continue
        used.add(pid)
        queue.append(dict(row))
        if include_variants:
            for variant_id in entry.get("variants") or []:
                if len(queue) >= count:
                    break
                variant = pools["ai"].get(str(variant_id))
                if variant and str(variant_id) not in used:
                    used.add(str(variant_id))
                    queue.append(dict(variant))
    if not queue:
        raise ValueError("薄弱错题本为空；先做一轮题并自评红/黄。")
    if len(queue) < count:
        warnings.append(f"活跃错题不足，取到 {len(queue)} 道（含变式）。")
    rng.shuffle(queue)
    return queue, warnings


# ------------------------------------------------------------ 会话存储 ----
def _trim_weak_book(course: dict) -> None:
    store._trim_weak_book(course)


def _trim_ai_solutions(course: dict) -> None:
    store._trim_ai_solutions(course)


def _done_ids(course: dict) -> set[str]:
    return {str(entry.get("problem_id") or "")
            for entry in course.get("history") or []
            if isinstance(entry, dict)
            and entry.get("result") in ("correct", "partial", "wrong")}


def _summary(session: dict) -> dict[str, int]:
    counts = {"correct": 0, "partial": 0, "wrong": 0, "skipped": 0}
    for state in (session.get("results") or {}).values():
        result = state.get("result") or "skipped"
        counts[result] = counts.get(result, 0) + 1
    return counts


def session_view(session: dict | None) -> dict[str, Any]:
    if not session:
        return {"ok": True, "session": None}
    return {"ok": True, "session": session, "summary": _summary(session),
            "finished": session["pos"] >= len(session["queue"])}


def get_session(workspace: Any, slug: str) -> dict[str, Any]:
    state = _load_state(workspace)
    course = state["courses"].get(str(slug or "")) or {}
    session = course.get("session")
    if session and session.get("pos", 0) < len(session.get("queue") or []):
        session = _repair_session_candidates(workspace, slug, session)
    return session_view(session)


def buckets_view(workspace: Any, slug: str) -> dict[str, Any]:
    course = (_load_state(workspace)["courses"].get(str(slug or "")) or {})
    pools = load_sources(workspace, slug, course)
    problems = pools["ext"]
    bank = pools["bank"]
    catalog = bucket_catalog(pools)
    merged = pools["merged"]
    buckets = []
    for name in catalog:
        pool = [p for p in merged.values() if name in (p.get("buckets") or [])]
        tiers = {t: sum(1 for p in pool if p["tier"] == t)
                 for t in ("easy", "mid", "hard")}
        buckets.append({
            "name": name, "total": len(pool),
            "easy": tiers["easy"], "mid": tiers["mid"], "hard": tiers["hard"],
            "cross": sum(1 for p in pool if p.get("cross")),
            "p1": sum(1 for p in pool if p["source"] == "bank"),
            "p2": sum(1 for p in pool if p["source"] in NOTE_SOURCES),
            "p3": sum(1 for p in pool if p["source"] in EXTERNAL_SOURCES),
            "thin": len(pool) <= 2,
        })
    note_buckets: dict[str, int] = {}
    for row in pools["note"].values():
        for name in row.get("buckets") or []:
            note_buckets[name] = note_buckets.get(name, 0) + 1
    return {
        "ok": True, "buckets": buckets,
        "note_buckets": [{"name": name, "total": count}
                         for name, count in sorted(
                             note_buckets.items(), key=lambda kv: (-kv[1], kv[0]))],
        "totals": {
            "problems": len(problems),
            "b1": sum(1 for p in problems.values()
                      if p["book_id"] == "advanced-math-b1"),
            "ma1": sum(1 for p in problems.values()
                       if p["book_id"] == "math-analysis-1"),
            "bank_core": sum(1 for p in bank if p.get("exam_scope") == "core"),
            "p1": len(bank),
            "p2": len(pools["note"]),
            "p3_ext": len(problems),
            "p3_oj": len(pools["oj"]),
            "p4_ai": len(pools["ai"]),
            "weak_active": sum(1 for e in (course.get("weak_book") or {}).values()
                               if isinstance(e, dict) and not e.get("resolved")),
        },
        "tier_labels": dict(TIER_LABELS), "book_labels": dict(BOOK_LABELS),
        "source_filters": list(SOURCE_FILTERS),
        "modes": list(MODES),
    }


def _new_session(workspace: Any, slug: str, queue: list[dict], mode: str,
                 bucket: str, seed: int, warnings: list[str],
                 sources: str = "all") -> dict:
    paths = workspace.paths(slug)
    by_date = matcher.load_brick_index(paths["bricks_dir"], paths["bricks_index"])
    all_bricks = [b for rows in by_date.values() for b in rows]
    overrides = matcher.load_problem_overrides(paths["knowledge_map_dir"])
    _attach_candidates(queue, by_date, all_bricks, overrides)
    return {
        "schema_version": SCHEMA_VERSION, "course_slug": slug,
        "mode": mode, "bucket": bucket, "seed": seed, "sources": sources,
        "created_at": _stamp(), "updated_at": _stamp(),
        "pos": 0, "queue": queue, "results": {},
        "warnings": warnings, "mastery_backed_up": False,
    }


def start_session(workspace: Any, slug: str, *, mode: str = "gradient",
                  bucket: str = "", screen: int = 2, per_tier: int = 2,
                  count: int = 6, seed: int | None = None,
                  force: bool = False, sources: str = "all",
                  include_variants: bool = True) -> dict[str, Any]:
    mode = str(mode or "gradient").strip()
    if mode not in MODES:
        raise ValueError(f"mode 只支持 {' / '.join(MODES)}。")
    sources = str(sources or "all").strip().casefold()
    if sources not in SOURCE_FILTERS:
        raise ValueError(f"sources 只支持 {' / '.join(SOURCE_FILTERS)}。")
    if mode == "wrong":
        sources = "all"
    screen = max(0, min(int(screen), 3))
    per_tier = max(1, min(int(per_tier), 4))
    count = max(1, min(int(count), 12))
    seed = int(seed) if seed is not None else random.randrange(1 << 30)
    captured: dict[str, Any] = {}

    def mutator(course: dict) -> None:
        existing = course.get("session")
        if existing and existing.get("pos", 0) < len(existing.get("queue") or []) \
                and not force:
            raise ValueError("已有未完成会话，请先继续或选择开始新一轮。")
        pools = load_sources(workspace, slug, course)
        done = _done_ids(course)
        bucket_name = str(bucket or "").strip()
        if mode == "mixed":
            queue, warnings = build_mixed_queue_v2(
                pools, count, seed, done, sources)
            bucket_name = ""
        elif mode == "note":
            queue, warnings = build_note_queue(
                pools, bucket_name, count, seed, done)
        elif mode == "exam":
            queue, warnings = build_exam_queue(pools, count, seed, done)
            bucket_name = ""
        elif mode == "wrong":
            queue, warnings = build_wrong_queue(
                course, pools, count, seed, include_variants)
            bucket_name = ""
        else:
            catalog = bucket_catalog(pools)
            if bucket_name.isdigit() and 1 <= int(bucket_name) <= len(catalog):
                bucket_name = catalog[int(bucket_name) - 1]
            if bucket_name not in catalog:
                raise ValueError(f"未知专题桶：{bucket_name!r}。")
            pool = filter_pool(pools["merged"], sources)
            queue, warnings = build_gradient_queue(
                pool, bucket_name, screen, per_tier, seed, done)
        if not queue:
            raise ValueError("没有可用题目。")
        course["session"] = _new_session(
            workspace, slug, queue, mode, bucket_name, seed, warnings, sources)
        captured["session"] = course["session"]

    _update(workspace, slug, mutator)
    return session_view(captured["session"])


def _current(session: dict) -> dict:
    if session["pos"] >= len(session["queue"]):
        raise ValueError("本轮已结束。")
    return session["queue"][session["pos"]]


def _mutate_session(workspace: Any, slug: str, mutator) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def wrapper(course: dict) -> None:
        session = course.get("session")
        if not session:
            raise ValueError("没有刷题会话，请先开始。")
        mutator(session, course)
        session["updated_at"] = _stamp()
        captured["session"] = session

    _update(workspace, slug, wrapper)
    return session_view(captured["session"])


def reveal_hint(workspace: Any, slug: str) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def mutator(session: dict, course: dict) -> None:
        problem = _current(session)
        state = session["results"].setdefault(problem["problem_id"], {})
        used = int(state.get("hints_used") or 0)
        hints = problem.get("hints") or []
        if used >= len(hints):
            captured.update({"hint": "", "used": used, "total": len(hints),
                             "exhausted": True})
            return
        state["hints_used"] = used + 1
        captured.update({"hint": hints[used], "used": used + 1,
                         "total": len(hints), "exhausted": False})

    result = _mutate_session(workspace, slug, mutator)
    result.update(captured)
    return result


def reveal_all(workspace: Any, slug: str) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def mutator(session: dict, course: dict) -> None:
        problem = _current(session)
        state = session["results"].setdefault(problem["problem_id"], {})
        hints = problem.get("hints") or []
        state["hints_used"] = len(hints)
        state["revealed"] = True
        captured.update({"hints": hints,
                         "answer_md": problem.get("answer_md") or "",
                         "pitfall_md": problem.get("pitfall_md") or ""})

    result = _mutate_session(workspace, slug, mutator)
    result.update(captured)
    return result


def collapse_answer(workspace: Any, slug: str) -> dict[str, Any]:
    """收起当前题答案（不记入历史、不推进题号）。"""
    def mutator(session: dict, course: dict) -> None:
        problem = _current(session)
        state = session["results"].setdefault(problem["problem_id"], {})
        state["revealed"] = False
        state["reformatted"] = False

    return _mutate_session(workspace, slug, mutator)


def _backup_mastery(workspace: Any, slug: str, session: dict) -> None:
    if session.get("mastery_backed_up"):
        return
    mastery = Path(workspace.paths(slug)["mastery"])
    if mastery.is_file():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = state_path(workspace).parent / "backups" / \
            f"mastery_{slug}_{stamp}_pre_drill.json"
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(mastery, backup)
    session["mastery_backed_up"] = True


def _weak_upsert(course: dict, problem: dict, result: str, rating: str) -> None:
    weak = course.setdefault("weak_book", {})
    pid = str(problem.get("problem_id") or "")
    if not pid:
        return
    entry = weak.get(pid)
    if result in ("wrong", "partial"):
        snapshot = {k: v for k, v in problem.items() if k != "candidates"}
        if entry is None:
            entry = {"problem_id": pid, "problem": snapshot,
                     "wrong_count": 0, "first_at": _stamp(), "variants": []}
            weak[pid] = entry
        entry["problem"] = snapshot
        entry["wrong_count"] = int(entry.get("wrong_count") or 0) + 1
        entry["last_result"] = result
        entry["last_rating"] = rating
        entry["last_at"] = _stamp()
        entry["resolved"] = False
        entry.pop("resolved_at", None)
    elif result == "correct" and entry is not None:
        entry["last_result"] = result
        entry["last_rating"] = rating
        entry["last_at"] = _stamp()
        entry["resolved"] = True
        entry["resolved_at"] = _stamp()


def grade(workspace: Any, slug: str, *, rating: str,
          brick_id: str = "", write: bool = True) -> dict[str, Any]:
    rating = str(rating or "").strip().casefold()
    if rating not in RATING_MAP:
        raise ValueError("rating 只支持 red / yellow / green。")
    canonical = RATING_MAP[rating]
    captured: dict[str, Any] = {}

    def mutator(session: dict, course: dict) -> None:
        problem = _current(session)
        brick_id_clean = str(brick_id or "").strip()
        record = None
        if write and brick_id_clean:
            allowed = {b["brick_id"] for b in problem.get("candidates") or []}
            if brick_id_clean not in allowed:
                raise ValueError("brick_id 不在本题候选内。")
            _backup_mastery(workspace, slug, session)
            record = schedule_review(
                workspace.paths(slug)["mastery"], brick_id_clean,
                canonical, course_id=slug)
        result = RATING_RESULT[canonical]
        state = session["results"].setdefault(problem["problem_id"], {})
        state.update({"result": result, "rating": rating,
                      "brick_id": brick_id_clean if write else "",
                      "at": _stamp()})
        course["history"].append({
            "problem_id": problem["problem_id"],
            "source": problem.get("source") or "",
            "source_type": problem.get("source_type") or "",
            "bucket": " / ".join(problem.get("buckets") or []),
            "tier": problem.get("tier") or "", "result": result,
            "rating": rating,
            "brick_id": brick_id_clean if write else "",
            "hints_used": int(state.get("hints_used") or 0),
            "at": _stamp(),
        })
        _weak_upsert(course, problem, result, rating)
        session["pos"] += 1
        captured["mastery_record"] = record

    result = _mutate_session(workspace, slug, mutator)
    result.update(captured)
    return result


def skip(workspace: Any, slug: str) -> dict[str, Any]:
    def mutator(session: dict, course: dict) -> None:
        problem = _current(session)
        state = session["results"].setdefault(problem["problem_id"], {})
        state.setdefault("result", "skipped")
        session["pos"] += 1

    return _mutate_session(workspace, slug, mutator)


def navigate(workspace: Any, slug: str, direction: str) -> dict[str, Any]:
    direction = str(direction or "").strip().casefold()
    if direction not in ("prev", "next"):
        raise ValueError("direction 只支持 prev / next。")

    def mutator(session: dict, course: dict) -> None:
        delta = -1 if direction == "prev" else 1
        session["pos"] = max(0, min(len(session["queue"]),
                                    session["pos"] + delta))

    return _mutate_session(workspace, slug, mutator)


def jump_to_problem(workspace: Any, slug: str, problem_id: str
                    ) -> dict[str, Any]:
    """跳转到会话队列内指定题目（AI 变式「立即查看」使用）。"""
    pid = str(problem_id or "").strip()
    if not pid:
        raise ValueError("缺少 problem_id。")

    def mutator(session: dict, course: dict) -> None:
        for index, row in enumerate(session.get("queue") or []):
            if str(row.get("problem_id") or "") == pid:
                session["pos"] = index
                return
        raise ValueError("该题不在当前会话队列内。")

    return _mutate_session(workspace, slug, mutator)


def redo_weak(workspace: Any, slug: str) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def mutator(course: dict) -> None:
        session = course.get("session")
        if not session:
            raise ValueError("没有刷题会话，请先开始。")
        weak = [dict(problem) for problem in session["queue"]
                if (session["results"].get(problem["problem_id"]) or {})
                .get("result") in ("wrong", "partial")]
        if not weak:
            raise ValueError("本轮没有红/黄题，无需重练。")
        for problem in weak:
            problem.pop("candidates", None)
            problem.pop("match_confidence", None)
            problem.pop("kp_matches", None)
        seed = random.randrange(1 << 30)
        course["session"] = _new_session(
            workspace, slug, weak, "redo", session.get("bucket") or "",
            seed, [], session.get("sources") or "all")
        captured["session"] = course["session"]

    _update(workspace, slug, mutator)
    return session_view(captured["session"])


# ------------------------------------------------------------ 薄弱错题本 ----
def weak_view(workspace: Any, slug: str) -> dict[str, Any]:
    course = _load_state(workspace)["courses"].get(str(slug or "")) or {}
    weak = course.get("weak_book") or {}
    pools = load_sources(workspace, slug, course)
    entries = []
    for pid, entry in weak.items():
        if not isinstance(entry, dict):
            continue
        row = pools["merged"].get(pid) or entry.get("problem") or {}
        variants = []
        for variant_id in entry.get("variants") or []:
            variant = pools["ai"].get(str(variant_id))
            if variant:
                variants.append({
                    "problem_id": variant["problem_id"],
                    "title": variant.get("title") or "",
                    "generated_at": str((variant.get("ai_meta") or {})
                                        .get("generated_at") or ""),
                })
        entries.append({
            "problem_id": pid,
            "title": str(row.get("title") or "")[:120],
            "source": str(row.get("source") or ""),
            "bucket": " / ".join(row.get("buckets") or []),
            "wrong_count": int(entry.get("wrong_count") or 0),
            "last_result": str(entry.get("last_result") or ""),
            "last_at": str(entry.get("last_at") or ""),
            "resolved": bool(entry.get("resolved")),
            "resolved_at": str(entry.get("resolved_at") or ""),
            "variants": variants,
        })
    entries.sort(key=lambda e: (e["resolved"], -e["wrong_count"], e["last_at"]))
    return {"ok": True, "course": slug, "entries": entries,
            "active": sum(1 for e in entries if not e["resolved"]),
            "resolved": sum(1 for e in entries if e["resolved"])}


# ------------------------------------------------------------ 知识点回查 ----
def _problem_by_id(workspace: Any, slug: str, course: dict,
                   problem_id: str) -> dict | None:
    session = course.get("session") or {}
    if not problem_id:
        if session.get("pos", 0) < len(session.get("queue") or []):
            return session["queue"][session["pos"]]
        return None
    for row in session.get("queue") or []:
        if row.get("problem_id") == problem_id:
            return row
    pools = load_sources(workspace, slug, course)
    if problem_id in pools["merged"]:
        return pools["merged"][problem_id]
    weak = (course.get("weak_book") or {}).get(problem_id) or {}
    return weak.get("problem")


def kp_view(workspace: Any, slug: str, problem_id: str = "") -> dict[str, Any]:
    """不会做 → 原地回查：Top-3 知识砖完整正文 + 讲次/回放 + 速查/检索定位。"""
    from ..bricks.library import BricksError, load_library
    course = _load_state(workspace)["courses"].get(str(slug or "")) or {}
    problem = _problem_by_id(workspace, slug, course, str(problem_id or ""))
    if not problem:
        raise ValueError("没有可回查的题目（先开始会话或指定 problem_id）。")
    paths = workspace.paths(slug)
    course_dir = workspace.course_dir(slug)
    match_info = _compute_match_info(workspace, slug, problem)
    candidates = match_info["candidates"]
    try:
        library = load_library(course_dir)
    except BricksError:
        library = {"bricks": [], "index": {}}
    full = {str(b.get("brick_id") or ""): b for b in library["bricks"]}
    lectures = {str(l.get("lecture_stem") or ""): l
                for l in library["index"].get("lectures") or []}
    bricks = []
    for cand in candidates[:3]:
        brick = full.get(str(cand.get("brick_id") or "")) or {}
        stem = str(brick.get("lecture_stem") or cand.get("lecture_stem") or "")
        lecture = lectures.get(stem) or {}
        video = brick.get("video_ref") or {}
        bricks.append({
            "brick_id": str(cand.get("brick_id") or ""),
            "title": str(brick.get("title") or cand.get("title") or ""),
            "kind": str(brick.get("kind") or cand.get("kind") or ""),
            "body_md": str(brick.get("body_md") or ""),
            "section": str(brick.get("section") or ""),
            "lecture_stem": stem,
            "lecture_title": str(lecture.get("title") or stem),
            "date": str(brick.get("date") or lecture.get("date") or ""),
            "source_kind": str(lecture.get("source_kind") or ""),
            "kp_hints": [str(k) for k in brick.get("kp_hints") or []],
            "corner_cases": str(brick.get("corner_cases") or ""),
            "video": {
                "start_sec": video.get("start_sec"),
                "end_sec": video.get("end_sec"),
                "timestamp_label": str(brick.get("timestamp_label") or ""),
                "original_name": str(video.get("original_name") or ""),
            },
        })
    km = _read_json(paths["kp_sources"], {})
    by_kp = km.get("by_kp_id") or {}
    overrides = load_kp_overrides(paths["knowledge_map_dir"])
    video_refs: list[dict] = []
    compendium: dict[str, Any] = {}
    seen_videos: set[str] = set()
    for kp_ref in problem.get("kps") or []:
        kp_id = str(kp_ref.get("kp_id") or "")
        kp = by_kp.get(kp_id) or {}
        override = overrides.get(kp_id)
        if override:
            kp = _apply_kp_override(kp, override)
        for ref in kp.get("video_refs") or []:
            key = f"{ref.get('video_file')}@{ref.get('start_sec')}"
            if key in seen_videos:
                continue
            seen_videos.add(key)
            video_refs.append({
                "lecture": str(ref.get("lecture") or ""),
                "video_file": str(ref.get("video_file") or ""),
                "start_sec": ref.get("start_sec"),
                "timestamp": str(ref.get("timestamp") or ""),
                "snippet": str(ref.get("snippet") or "")[:200],
            })
        if not compendium and isinstance(kp.get("compendium"), dict):
            comp = kp["compendium"]
            compendium = {
                "lecture_index": comp.get("lecture_index"),
                "lecture_title": str(comp.get("lecture_title") or ""),
                "lecture_date": str(comp.get("lecture_date") or ""),
                "lecture_dates": [str(d) for d in comp.get("lecture_dates") or []
                                  if d],
                "lecture_file": str(comp.get("lecture_file") or ""),
                "physical_page_start": comp.get("physical_page_start"),
                "physical_page_end": comp.get("physical_page_end"),
                "matched_physical_pages": comp.get("matched_physical_pages") or [],
                "match_method": str(comp.get("match_method") or ""),
                "override_source": str(comp.get("override_source") or ""),
                "override_reason": str(comp.get("override_reason") or ""),
            }
    anchor = problem.get("note_anchor") or {}
    sheet = paths["cheatsheets_dir"] / f"{slug}_cheatsheet.md"
    kp_names = [str(kp.get("name") or "") for kp in problem.get("kps") or []
                if kp.get("name")]
    kp_matches = problem.get("kp_matches") or match_info.get("kp_matches") or {}
    return {
        "ok": True, "course": slug,
        "problem_id": str(problem.get("problem_id") or ""),
        "problem_title": str(problem.get("title") or ""),
        "source": str(problem.get("source") or ""),
        "bricks": bricks,
        "match_confidence": match_info["confidence"],
        "candidates": candidates[:3],
        "kp_matches": kp_matches,
        "lecture": {
            "date": str(anchor.get("lecture_date") or ""),
            "stem": str(anchor.get("lecture_stem") or ""),
            "section": str(anchor.get("section") or ""),
            "video_ts": str(anchor.get("video_ts") or ""),
            "source_file": str(anchor.get("source_file") or ""),
        },
        "video_refs": video_refs[:6],
        "compendium": compendium,
        "pitfall_md": str(problem.get("pitfall_md") or ""),
        "cheatsheet": {"exists": sheet.is_file(),
                       "course": slug if sheet.is_file() else ""},
        "search": {"course": slug,
                   "query": " ".join(kp_names[:2]) or str(problem.get("title") or "")[:40]},
        "ai_meta": problem.get("ai_meta"),
    }


# ------------------------------------------------------------ 覆盖度 ----
def _kp_lecture_meta(kp_id: str, by_kp: dict,
                     overrides: dict[str, dict]) -> dict:
    override = overrides.get(kp_id)
    if override:
        return {"lecture_date": override["lecture_date"],
                "lecture_dates": list(override.get("lecture_dates") or
                                      [override["lecture_date"]])}
    kp = by_kp.get(kp_id) or {}
    comp = kp.get("compendium") or {}
    date = str(comp.get("lecture_date") or "")
    dates = [str(d) for d in comp.get("lecture_dates") or [] if d]
    if not dates and date:
        dates = [date]
    return {"lecture_date": date, "lecture_dates": dates}


def _enrich_coverage_kps(rows: Any, by_kp: dict,
                         overrides: dict[str, dict]) -> list[dict]:
    out: list[dict] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        item = dict(row)
        meta = _kp_lecture_meta(str(row.get("kp_id") or ""), by_kp, overrides)
        if not item.get("lecture_date") and meta["lecture_date"]:
            item["lecture_date"] = meta["lecture_date"]
        if not item.get("lecture_dates") and meta["lecture_dates"]:
            item["lecture_dates"] = meta["lecture_dates"]
        out.append(item)
    return out


def coverage_view(workspace: Any, slug: str) -> dict[str, Any]:
    paths = workspace.paths(slug)
    km = _read_json(paths["kp_sources"], {})
    by_kp = km.get("by_kp_id") or {}
    overrides = load_kp_overrides(paths["knowledge_map_dir"])
    report = _read_json(paths["knowledge_map_dir"] / "coverage_report.json", {})
    if report:
        return {
            "ok": True, "course": slug, "sidecar": True,
            "generated_at": str(report.get("generated_at") or ""),
            "kp_index_empty": bool(report.get("kp_index_empty")),
            "totals": report.get("totals") or {},
            "bank_questions": int(report.get("bank_questions") or 0),
            "bank_scopes": report.get("bank_scopes") or {},
            "note_problems": int(report.get("note_problems") or 0),
            "note_pending": int(report.get("note_pending") or 0),
            "zero_kps": _enrich_coverage_kps(
                report.get("zero_kps"), by_kp, overrides)[:80],
            "thin_kps": _enrich_coverage_kps(
                report.get("thin_kps"), by_kp, overrides)[:80],
            "thin_buckets": report.get("thin_buckets") or [],
            "lecture_coverage": report.get("lecture_coverage") or [],
            "kp_overrides": len(overrides),
        }
    note = _read_json(paths["knowledge_map_dir"] / "note_problems.json", {})
    bank = _read_json(paths["question_bank"], {})
    oj_links = _read_json(paths["knowledge_map_dir"] / "oj_kp_links.json", {})
    oj_by_kp: dict[str, set] = {}
    for link in oj_links.get("links") or []:
        if not isinstance(link, dict) or not link.get("in_pool"):
            continue
        for kp_id in link.get("kp_ids") or []:
            oj_by_kp.setdefault(str(kp_id), set()).add(str(link.get("problem_id")))
    p2_by_kp: dict[str, int] = {}
    for row in note.get("problems") or []:
        for kp_id in row.get("kp_ids") or []:
            p2_by_kp[str(kp_id)] = p2_by_kp.get(str(kp_id), 0) + 1
    zero, thin = [], []
    totals = {"core_kp": 0, "p1": 0, "p2": 0, "p3": 0, "zero": 0, "thin": 0}
    for kp_id, kp in by_kp.items():
        if not isinstance(kp, dict) or kp.get("exam_scope") in ("excluded", "prereq"):
            continue
        if kp.get("exam_scope") and kp.get("exam_scope") != "core":
            continue
        meta = _kp_lecture_meta(str(kp_id), by_kp, overrides)
        p1 = sum(1 for r in (kp.get("past_exams") or {}).get("refs") or []
                 if r.get("source_nature") == "past_exam")
        p3 = sum(len(lst) for lst in _external_problem_lists(kp)) \
            + len(oj_by_kp.get(str(kp_id), set()))
        p2 = p2_by_kp.get(str(kp_id), 0)
        totals["core_kp"] += 1
        totals["p1"] += p1
        totals["p2"] += p2
        totals["p3"] += p3
        total = p1 + p2 + p3
        if total == 0:
            zero.append({"kp_id": str(kp_id), "name": str(kp.get("name") or ""),
                         **meta})
            totals["zero"] += 1
        elif total <= 2:
            thin.append({"kp_id": str(kp_id), "name": str(kp.get("name") or ""),
                         "total": total, **meta})
            totals["thin"] += 1
    return {"ok": True, "course": slug, "sidecar": False,
            "generated_at": _stamp(), "kp_index_empty": not by_kp,
            "totals": totals, "bank_questions": len(bank.get("questions") or []),
            "bank_scopes": {}, "note_problems": len(note.get("problems") or []),
            "note_pending": len(note.get("pending_review") or []),
            "zero_kps": zero[:80], "thin_kps": thin[:80],
            "thin_buckets": [], "lecture_coverage": [],
            "kp_overrides": len(overrides)}


def link_variant(course: dict, session: dict | None, origin: dict,
                 row: dict) -> str:
    """把 AI 变式挂到原题错题本下；若原题在当前会话中则插入其后（不跳转）。"""
    pid = row["problem_id"]
    ai = course.setdefault("ai_problems", {})
    ai[pid] = {k: v for k, v in row.items() if k != "candidates"}
    origin_id = str(origin.get("problem_id") or "")
    weak = course.setdefault("weak_book", {})
    entry = weak.get(origin_id)
    if entry is None:
        snapshot = {k: v for k, v in origin.items() if k != "candidates"}
        entry = {"problem_id": origin_id, "problem": snapshot,
                 "wrong_count": 0, "first_at": _stamp(), "variants": [],
                 "resolved": False, "last_result": "variant_pending",
                 "last_at": _stamp()}
        weak[origin_id] = entry
    variants = entry.setdefault("variants", [])
    if pid not in variants:
        variants.append(pid)
    placement = "weak_book"
    if session and session.get("pos", 0) < len(session.get("queue") or []):
        queue = session["queue"]
        index = next((i for i, q in enumerate(queue)
                      if q.get("problem_id") == origin_id), None)
        if index is not None:
            insert_at = max(index + 1, session["pos"] + 1) \
                if index >= session["pos"] else index + 1
            queue.insert(insert_at, dict(row))
            placement = "session"
    return placement
