# -*- coding: utf-8 -*-
"""掌握度 SRS 调度与每日冲刺拆包（daily sprint）。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock
from src.common.workspace import cache_get, cache_set
from src.contracts.models import BrickMastery, MasteryRecord
from .library import BricksError, is_archived_brick, load_library

SRS_DEFAULT_EASE = 2.5
SRS_MIN_EASE = 1.3
RATING_ALIASES = {
    "again": "again", "red": "again", "忘": "again", "不会": "again", "忘了": "again",
    "hard": "hard", "yellow": "hard", "模糊": "hard", "半懂": "hard",
    "good": "good", "green": "good", "会": "good", "掌握": "good",
}
RATING_STATUS = {"again": "red", "hard": "yellow", "good": "green"}
STATUS_LABELS = {"red": "红", "yellow": "黄", "green": "绿", "": "未评"}


def _now(now: datetime | None = None) -> datetime:
    return now or datetime.now()


def normalize_rating(raw: Any) -> str | None:
    return RATING_ALIASES.get(str(raw or "").strip().lower())


def load_mastery(path: str | Path) -> BrickMastery:
    target = Path(path)
    cache_key = ("study_pack.mastery", str(target.resolve()))
    cached = cache_get(cache_key, None)
    if isinstance(cached, BrickMastery):
        return cached
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return cache_set(cache_key, BrickMastery())
    try:
        mastery = BrickMastery.from_dict(data)
        mastery.validate()
    except Exception:  # noqa: BLE001 - 损坏文件按空表重建，主流程不中断
        return cache_set(cache_key, BrickMastery())
    return cache_set(cache_key, mastery)


def save_mastery(path: str | Path, mastery: BrickMastery) -> None:
    atomic_write_json(path, mastery.to_dict())


def parse_due(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def schedule_review(mastery_path: str | Path, brick_id: str, rating: str, *,
                    course_id: str = "", now: datetime | None = None,
                    increment_wrong: bool = False) -> dict[str, Any]:
    """按 again/hard/good 更新间隔、ease、reps 与三色状态（原子写 + 文件锁）。"""
    key = str(brick_id or "").strip()
    if not key:
        raise ValueError("brick_id 不能为空。")
    canonical = normalize_rating(rating)
    if not canonical:
        raise ValueError(
            f"不支持的评分：{rating!r}（可选 again/hard/good 或 忘/模糊/会）")
    path = Path(mastery_path)
    with FileLock(str(path) + ".lock", tag="mastery", timeout=10.0):
        mastery = load_mastery(path)
        record = mastery.bricks.get(key) or MasteryRecord()
        base = _now(now)
        ease = max(SRS_MIN_EASE, float(record.ease_factor or SRS_DEFAULT_EASE))
        interval = max(0.0, float(record.interval_days or 0.0))
        reps = max(0, int(record.reps or 0))
        if canonical == "again":
            reps = 0
            interval = 0.5
            ease = max(SRS_MIN_EASE, ease - 0.2)
        elif canonical == "hard":
            interval = max(1.0, round(interval * 1.2, 1))
            ease = max(SRS_MIN_EASE, ease - 0.15)
        else:
            reps += 1
            if reps == 1:
                interval = 1.0
            elif reps == 2:
                interval = 3.0
            else:
                interval = round(interval * ease, 1)
        due = base + timedelta(days=interval)
        stamp = base.isoformat(timespec="seconds")
        record.status = RATING_STATUS[canonical]
        record.interval_days = round(interval, 3)
        record.ease_factor = round(ease, 3)
        record.reps = reps
        record.due_at = due.isoformat(timespec="seconds")
        record.last_reviewed_at = stamp
        record.updated_at = stamp
        record.lookup_count += 1
        if increment_wrong:
            record.wrong_count += 1
        if course_id:
            record.course_id = str(course_id).strip()
        mastery.bricks[key] = record
        mastery.updated_at = stamp
        save_mastery(path, mastery)
    result = record.to_dict()
    result["brick_id"] = key
    result["rating"] = canonical
    result["next_review_at"] = result["due_at"]
    return result


def _brick_rows(course_dir: Path, mastery: BrickMastery) -> list[dict[str, Any]]:
    library = load_library(course_dir)
    rows: list[dict[str, Any]] = []
    for position, brick in enumerate(library["bricks"]):
        brick_id = str(brick.get("brick_id") or "").strip()
        if not brick_id or is_archived_brick(brick):
            continue
        record = mastery.bricks.get(brick_id) or MasteryRecord()
        status = record.status
        rows.append({
            "position": position,
            "brick": brick,
            "brick_id": brick_id,
            "status": status,
            "due": parse_due(record.due_at),
            "due_at": record.due_at or "",
            "reps": record.reps,
            "ease_factor": record.ease_factor,
            "interval_days": record.interval_days,
            "wrong_count": record.wrong_count,
            "last_reviewed_at": record.last_reviewed_at or "",
        })
    return rows


def due_queue(rows: list[dict[str, Any]], now: datetime | None = None, *,
              with_body: bool = False) -> list[dict[str, Any]]:
    """按 到期红 > 到期黄 > 未复习 pitfall/theorem > 其余未复习 的全量队列。"""
    base = _now(now)
    buckets: dict[int, list[tuple]] = {0: [], 1: [], 2: [], 3: []}
    for row in rows:
        status = row["status"]
        due = row["due"]
        kind = str(row["brick"].get("kind") or "").casefold()
        if status in ("red", "yellow") and (due is None or due <= base):
            priority = 0 if status == "red" else 1
            due_ts = due.timestamp() if due else 0.0
            buckets[priority].append((due_ts, row["position"], row))
        elif not row["last_reviewed_at"] and not row["due_at"]:
            priority = 2 if kind in ("pitfall", "theorem") else 3
            buckets[priority].append((0.0, row["position"], row))
    picked: list[dict[str, Any]] = []
    seen: set[str] = set()
    reasons = {0: "red_due", 1: "yellow_due", 2: "new_key_brick", 3: "new_brick"}
    for priority in range(4):
        for _due_ts, _position, row in sorted(
                buckets[priority], key=lambda item: (item[0], item[1],
                                                     item[2]["brick_id"])):
            if row["brick_id"] in seen:
                continue
            seen.add(row["brick_id"])
            brick = row["brick"]
            item = {
                "brick_id": row["brick_id"],
                "title": str(brick.get("title") or ""),
                "kind": str(brick.get("kind") or ""),
                "section": str(brick.get("section") or ""),
                "lecture_stem": str(brick.get("lecture_stem") or ""),
                "date": str(brick.get("date") or ""),
                "status": row["status"],
                "status_label": STATUS_LABELS.get(row["status"], "未评"),
                "due_at": row["due_at"],
                "ease_factor": row["ease_factor"],
                "interval_days": row["interval_days"],
                "wrong_count": row["wrong_count"],
                "reason": reasons[priority],
            }
            if with_body:
                item["body_md"] = str(brick.get("body_md") or "")[:1500]
            picked.append(item)
    return picked


def pick_due(rows: list[dict[str, Any]], limit: int = 12,
             now: datetime | None = None, *,
             with_body: bool = False) -> list[dict[str, Any]]:
    """抽取队列前 ``limit`` 块砖（默认不带正文，避免桥接响应膨胀）。"""
    queue = due_queue(rows, now, with_body=with_body)
    return queue[:max(1, int(limit))]


def _course_exam(course_dir: Path) -> dict[str, Any]:
    try:
        meta = json.loads((course_dir / "course_meta.json")
                          .read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        meta = {}
    exam = meta.get("exam") if isinstance(meta.get("exam"), dict) else {}
    exam_date = str(exam.get("date") or "").strip()
    days_left = None
    parsed = parse_due(exam_date)
    if parsed:
        days_left = max(0, (parsed.date() - _now().date()).days)
    return {"exam_date": exam_date, "days_left": days_left}


def daily_sprint(course_dir: str | Path, *, limit: int = 12,
                 now: datetime | None = None,
                 with_body: bool = False) -> dict[str, Any]:
    course_dir = Path(course_dir)
    mastery = load_mastery(course_dir / "mastery.json")
    exam = _course_exam(course_dir)
    try:
        rows = _brick_rows(course_dir, mastery)
    except BricksError:
        return {
            "ok": True,
            "task": "bricks-sprint",
            "course_slug": course_dir.name,
            "generated_at": _now(now).astimezone().isoformat(timespec="seconds"),
            "limit": max(1, int(limit)),
            "exam_date": exam["exam_date"],
            "days_left": exam["days_left"],
            "total_bricks": 0,
            "mastery_counts": {"red": 0, "yellow": 0, "green": 0, "unrated": 0},
            "items": [],
            "counts": {"selected": 0, "due": 0},
            "queue_total": 0,
            "warning": "还没有知识砖。先在「空间与资料」导入或生成笔记，再刷新知识砖。",
        }
    queue = due_queue(rows, now, with_body=with_body)
    items = queue[:max(1, int(limit))]
    counts = {"red": 0, "yellow": 0, "green": 0, "unrated": 0}
    for row in rows:
        counts[row["status"] if row["status"] in counts else "unrated"] += 1
    payload = {
        "ok": True,
        "task": "bricks-sprint",
        "course_slug": course_dir.name,
        "generated_at": _now(now).astimezone().isoformat(timespec="seconds"),
        "limit": max(1, int(limit)),
        "exam_date": exam["exam_date"],
        "days_left": exam["days_left"],
        "total_bricks": len(rows),
        "mastery_counts": counts,
        "items": items,
        "counts": {"selected": len(items),
                   "due": sum(1 for row in rows
                              if row["status"] in ("red", "yellow"))},
        "queue_total": len(queue),
    }
    return payload


def mastery_stats(course_dir: str | Path) -> dict[str, Any]:
    course_dir = Path(course_dir)
    mastery = load_mastery(course_dir / "mastery.json")
    try:
        rows = _brick_rows(course_dir, mastery)
    except BricksError:
        return {"ok": False, "error": "还没有知识砖",
                "counts": {"red": 0, "yellow": 0, "green": 0, "unrated": 0}}
    counts = {"red": 0, "yellow": 0, "green": 0, "unrated": 0}
    for row in rows:
        counts[row["status"] if row["status"] in counts else "unrated"] += 1
    return {"ok": True, "course_slug": course_dir.name,
            "total": len(rows), "counts": counts}
