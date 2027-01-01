# -*- coding: utf-8 -*-
"""实时薄弱点聚合：直接从活跃课程目录读取 mastery / wrong_book 与复习状态。

* 只读：不写盘、不联网，不依赖任何外部离线快照或私有脚本；
* 归档课程通过 ``src.common.course_archive`` 软归档口径排除；
* pending_confirm 条目不参与统计；
* 输出字段与 ``src.web.weakness_summary`` 的静态快照契约保持兼容
  （subjects / weak_points / summary），前端无需改动。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from src.common import course_archive
from src.common.workspace import Workspace
from . import review_state

STATUS_ALIASES = {
    "red": "red", "红": "red", "again": "red", "不会": "red", "忘": "red",
    "yellow": "yellow", "黄": "yellow", "hard": "yellow", "模糊": "yellow",
    "green": "green", "绿": "green", "good": "green", "掌握": "green",
    "": "",
}
STATUS_LABELS = {"red": "红", "yellow": "黄", "green": "绿", "": "未评"}
TERMINAL_STATUSES = {
    "mastered", "cleared", "resolved", "ignored", "dropped", "deleted",
    "cancelled", "canceled", "pending_confirm",
}
CODING_WEAK_STATES = {"redo": "待重敲", "hint_ac": "看提示 AC"}
MAX_POINTS_PER_SUBJECT = 12
UPCOMING_REVIEW_DAYS = 7


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def _text(value: Any, limit: int = 240) -> str:
    text = " ".join(str(value or "").replace("\x00", " ").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return max(0, int(round(float(value))))
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalize_status(value: Any) -> str:
    raw = str(value or "").strip()
    if raw in STATUS_ALIASES:
        return STATUS_ALIASES[raw]
    return STATUS_ALIASES.get(raw.casefold(), "")


def _parse_moment(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    try:
        moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone().replace(tzinfo=None)
    return moment


def _now_moment(now: datetime | None = None) -> datetime:
    moment = now or datetime.now()
    if moment.tzinfo is not None:
        moment = moment.astimezone().replace(tzinfo=None)
    return moment


def _stamp(now: datetime) -> str:
    return now.astimezone().isoformat(timespec="seconds")


def _coerce_workspace(workspace: Any) -> Any:
    if isinstance(workspace, Workspace):
        return workspace
    if workspace is not None and hasattr(workspace, "root") \
            and hasattr(workspace, "courses"):
        return workspace
    return Workspace.open(workspace)


def _all_bindings(workspace: Any) -> list[Any]:
    try:
        return list(workspace.courses_for(workspace.semester_id,
                                          include_archived=True))
    except Exception:  # noqa: BLE001 - 简化对象回退到现有绑定
        return list(getattr(workspace, "all_courses", None)
                    or getattr(workspace, "courses", []))


def _latest_stamp(*values: Any) -> str:
    stamps = [str(value or "").strip() for value in values]
    stamps = [value for value in stamps if value]
    return max(stamps) if stamps else ""


def _brick_titles(course_dir: Path) -> dict[str, str]:
    titles: dict[str, str] = {}

    def collect(payload: Any) -> None:
        if isinstance(payload, dict):
            if payload.get("brick_id"):
                title = str(payload.get("title") or "").strip()
                if title:
                    titles.setdefault(str(payload.get("brick_id")).strip(),
                                      title)
            bricks = payload.get("bricks")
            if isinstance(bricks, dict):
                for brick_id, entry in bricks.items():
                    if isinstance(entry, dict) and entry.get("title"):
                        titles.setdefault(str(brick_id).strip(),
                                          str(entry.get("title")).strip())
            elif isinstance(bricks, list):
                for entry in bricks:
                    collect(entry)
            lectures = payload.get("lectures")
            if isinstance(lectures, list):
                for lecture in lectures:
                    collect(lecture)
        elif isinstance(payload, list):
            for entry in payload:
                collect(entry)

    bricks_dir = course_dir / "bricks"
    index_payload = _read_json(bricks_dir / "bricks_index.json", {})
    collect(index_payload)
    if bricks_dir.is_dir():
        try:
            files = sorted(bricks_dir.glob("*.bricks.json"))[:80]
        except OSError:
            files = []
        for path in files:
            collect(_read_json(path, []))
    return titles


def _root_cause_text(entry: Any) -> str:
    if not isinstance(entry, dict):
        return ""
    parts: list[str] = []
    verdict = str(entry.get("verdict") or "").strip()
    if verdict:
        parts.append(verdict)
    tags = entry.get("tags")
    if isinstance(tags, list):
        cleaned = [str(tag).strip() for tag in tags if str(tag or "").strip()]
        if cleaned:
            parts.append("、".join(cleaned))
    return ("根因 " + " · ".join(parts)) if parts else ""


def _make_point(*, kp: Any, wrong: Any, attempts: Any,
                accuracy: Any, summary: Any, last_at: Any,
                sources: list[str],
                extra: dict[str, Any] | None = None) -> dict[str, Any]:
    label = _text(kp, 120)
    wrong_count = _safe_int(wrong, 0)
    attempt_count = max(wrong_count, _safe_int(attempts, 0))
    acc = _safe_float(accuracy)
    if acc is not None:
        if 1.0 < acc <= 100.0:
            acc = acc / 100.0
        acc = round(max(0.0, min(1.0, acc)), 4)
    elif attempt_count > 0:
        acc = round(max(0.0, min(1.0,
                                   (attempt_count - wrong_count) / attempt_count)), 4)
    percent = round(acc * 100.0, 1) if acc is not None else None
    summary_text = _text(summary, 240)
    point: dict[str, Any] = {
        "kp": label,
        "label": label,
        "wrong_count": wrong_count,
        "attempts": attempt_count,
        "accuracy": acc,
        "accuracy_percent": percent,
        "mistake_summary": summary_text,
        "summary": summary_text,
        "quick_note": summary_text,
        "last_practiced_at": _text(last_at, 60),
        "sources": [item for item in sources
                    if str(item or "").strip()],
    }
    if extra:
        point.update(extra)
    return point


def _merge_summary(left: str, right: str) -> str:
    left = str(left or "").strip()
    right = str(right or "").strip()
    if not right or right in left:
        return left
    if not left:
        return right
    return _text(f"{left}；{right}", 240)


def _merge_points(current: dict[str, Any],
                  incoming: dict[str, Any]) -> dict[str, Any]:
    wrong = int(current.get("wrong_count") or 0) + int(
        incoming.get("wrong_count") or 0)
    attempts = max(wrong, int(current.get("attempts") or 0)
                   + int(incoming.get("attempts") or 0))
    accuracy = None
    if attempts > 0:
        accuracy = round(max(0.0, min(1.0,
                                       (attempts - wrong) / attempts)), 4)
    else:
        accuracy = current.get("accuracy")
        if accuracy is None:
            accuracy = incoming.get("accuracy")
    merged = dict(current)
    statuses = [str(current.get("status") or ""),
                str(incoming.get("status") or "")]
    if "red" in statuses:
        merged["status"] = "red"
    elif "yellow" in statuses:
        merged["status"] = "yellow"
    merged.update({
        "wrong_count": wrong,
        "attempts": attempts,
        "accuracy": accuracy,
        "accuracy_percent": (round(accuracy * 100.0, 1)
                             if accuracy is not None else None),
        "mistake_summary": _merge_summary(
            str(current.get("mistake_summary") or ""),
            str(incoming.get("mistake_summary") or "")),
        "last_practiced_at": _latest_stamp(
            current.get("last_practiced_at"),
            incoming.get("last_practiced_at")),
        "sources": list(dict.fromkeys(
            list(current.get("sources") or [])
            + list(incoming.get("sources") or []))),
    })
    merged["summary"] = merged["mistake_summary"]
    merged["quick_note"] = merged["mistake_summary"]
    for key, value in incoming.items():
        if key in merged:
            continue
        merged[key] = value
    return merged


def _merge_into(points: dict[str, dict[str, Any]],
                point: dict[str, Any]) -> None:
    key = str(point.get("kp") or "").strip().casefold()
    if not key:
        return
    current = points.get(key)
    if current is None:
        points[key] = point
        return
    points[key] = _merge_points(current, point)


def _mastery_contributions(course_dir: Path, now: datetime,
                           root_causes: dict[str, Any]
                           ) -> tuple[dict[str, dict[str, Any]],
                                      dict[str, int], str, set[str]]:
    payload = _read_json(course_dir / "mastery.json", {})
    bricks = payload.get("bricks") if isinstance(payload, dict) else None
    stats = {"due_review": 0, "overdue_review": 0,
             "upcoming_review": 0, "records": 0}
    points: dict[str, dict[str, Any]] = {}
    known_ids: set[str] = set()
    if not isinstance(bricks, dict):
        updated = str(payload.get("updated_at") or "") \
            if isinstance(payload, dict) else ""
        return points, stats, updated, known_ids
    titles = _brick_titles(course_dir)
    upcoming_deadline = now + timedelta(days=UPCOMING_REVIEW_DAYS)
    for brick_id, record in bricks.items():
        if not isinstance(record, dict):
            continue
        bid = str(brick_id).strip()
        if bid:
            known_ids.add(bid)
        status = _normalize_status(record.get("status"))
        wrong = _safe_int(record.get("wrong_count"), 0)
        lookup = _safe_int(record.get("lookup_count",
                                      record.get("attempts")), 0)
        attempts = max(wrong, lookup)
        due_raw = str(record.get("due_at") or record.get("due") or "").strip()
        due_moment = _parse_moment(due_raw)
        stats["records"] += 1
        if due_moment is not None:
            if due_moment <= now:
                stats["due_review"] += 1
                if due_moment < now:
                    stats["overdue_review"] += 1
            elif due_moment <= upcoming_deadline:
                stats["upcoming_review"] += 1
        if status == "green" and wrong <= 0:
            continue
        if status not in ("red", "yellow") and wrong <= 0:
            continue
        kp = (titles.get(bid)
              or str(record.get("title") or record.get("kp")
                     or record.get("label") or "").strip()
              or bid)
        if not kp:
            continue
        parts: list[str] = []
        if status:
            parts.append(f"掌握度：{STATUS_LABELS.get(status, status)}")
        if wrong:
            parts.append(f"累计错误 {wrong} 次")
        if due_raw:
            parts.append(f"复习到期 {due_raw}")
        root_text = _root_cause_text(root_causes.get(f"brick:{bid}"))
        if root_text:
            parts.append(root_text)
        note = str(record.get("mistake_summary") or record.get("quick_note")
                   or record.get("note") or "").strip()
        if note:
            parts.append(note)
        point = _make_point(
            kp=kp, wrong=wrong, attempts=attempts,
            accuracy=record.get("accuracy"),
            summary=" · ".join(parts) or "低掌握度知识点",
            last_at=record.get("last_reviewed_at")
            or record.get("updated_at") or "",
            sources=["mastery"],
            extra={
                "brick_id": bid,
                "status": status,
                "due_at": due_raw,
                "source_type": "mastery",
            })
        _merge_into(points, point)
    updated = str(payload.get("updated_at") or "") \
        if isinstance(payload, dict) else ""
    return points, stats, updated, known_ids


def _wrong_book_contributions(course_dir: Path,
                              root_causes: dict[str, Any],
                              now: datetime | None = None
                              ) -> tuple[dict[str, dict[str, Any]],
                                         dict[str, int], str, set[str]]:
    payload = _read_json(course_dir / "bank" / "wrong_book.json", {})
    if isinstance(payload, dict):
        items = payload.get("items") or []
        updated = str(payload.get("updated_at") or "")
    elif isinstance(payload, list):
        items = payload
        updated = ""
    else:
        items = []
        updated = ""
    points: dict[str, dict[str, Any]] = {}
    known_ids: set[str] = set()
    due_stats = {"due_review": 0, "overdue_review": 0,
                 "upcoming_review": 0}
    moment = _now_moment(now)
    upcoming_deadline = moment + timedelta(days=UPCOMING_REVIEW_DAYS)
    counted = 0
    if not isinstance(items, list):
        items = []
    for row in items:
        if not isinstance(row, dict):
            continue
        raw_status = str(row.get("status") or "").strip().lower()
        if raw_status in TERMINAL_STATUSES:
            continue
        status = _normalize_status(row.get("status"))
        question_id = str(row.get("question_id") or row.get("id") or "").strip()
        if question_id:
            known_ids.add(question_id)
        title = str(row.get("kp") or row.get("label") or row.get("title")
                    or row.get("name") or "").strip()
        chapter = str(row.get("chapter") or row.get("topic") or "").strip()
        kp = title or chapter or question_id
        if not kp:
            continue
        wrong = _safe_int(row.get("wrong_count"), 0)
        attempts = _safe_int(row.get("attempts",
                                     row.get("lookup_count",
                                             row.get("total_count"))), 0)
        attempts = max(attempts, wrong)
        due_raw = str(row.get("due_at") or row.get("due") or "").strip()
        due_moment = _parse_moment(due_raw)
        if due_moment is not None:
            if due_moment <= moment:
                due_stats["due_review"] += 1
                if due_moment < moment:
                    due_stats["overdue_review"] += 1
            elif due_moment <= upcoming_deadline:
                due_stats["upcoming_review"] += 1
        root = None
        for key in (f"wrong:{question_id}", f"wrong:oj-{question_id}",
                    question_id):
            if key and isinstance(root_causes.get(key), dict):
                root = root_causes.get(key)
                break
        parts: list[str] = []
        if status:
            parts.append(f"掌握度：{STATUS_LABELS.get(status, status)}")
        if wrong:
            parts.append(f"累计错误 {wrong} 次")
        if chapter and chapter != kp:
            parts.append(f"章节：{chapter}")
        root_text = _root_cause_text(root)
        if root_text:
            parts.append(root_text)
        note = str(row.get("mistake_summary") or row.get("quick_note")
                   or row.get("note") or row.get("summary") or "").strip()
        if note:
            parts.append(note)
        point = _make_point(
            kp=kp, wrong=wrong, attempts=attempts,
            accuracy=row.get("accuracy"),
            summary=" · ".join(parts) or "高频错题主题",
            last_at=row.get("last_wrong_at")
            or row.get("last_practiced_at") or row.get("updated_at") or "",
            sources=["wrong_book"],
            extra={
                "question_id": question_id,
                "chapter": chapter,
                "status": status,
                "due_at": due_raw,
                "source_type": "wrong_book",
            })
        _merge_into(points, point)
        counted += 1
    stats = {"wrong_items": counted, **due_stats}
    return points, stats, updated, known_ids


def _extract_coding(course_state: Any) -> tuple[dict[str, Any],
                                                dict[str, Any]]:
    if not isinstance(course_state, dict):
        return {}, {}
    coding = course_state.get("coding") \
        if isinstance(course_state.get("coding"), dict) else {}
    problems = coding.get("problems") \
        if isinstance(coding.get("problems"), dict) else {}
    root_causes = coding.get("root_causes") \
        if isinstance(coding.get("root_causes"), dict) else {}
    if not problems and isinstance(course_state.get("problems"), dict):
        problems = course_state["problems"]
    if not root_causes and isinstance(course_state.get("root_causes"), dict):
        root_causes = course_state["root_causes"]
    return dict(problems), dict(root_causes)


def _extract_checklist(course_state: Any) -> list[Any]:
    if not isinstance(course_state, dict):
        return []
    independent = course_state.get("independent") \
        if isinstance(course_state.get("independent"), dict) else {}
    checklist = independent.get("checklist")
    if not isinstance(checklist, list):
        checklist = course_state.get("checklist")
    return checklist if isinstance(checklist, list) else []


def _course_states(workspace: Any, slug: str, course_dir: Path,
                   global_state: dict[str, Any]
                   ) -> tuple[list[dict[str, Any]], str]:
    states: list[dict[str, Any]] = []
    courses = global_state.get("courses") \
        if isinstance(global_state.get("courses"), dict) else {}
    shared = courses.get(slug)
    if isinstance(shared, dict):
        states.append(shared)
    local_payload = _read_json(course_dir / "review_state.json", {})
    local_updated = ""
    if isinstance(local_payload, dict):
        local_updated = str(local_payload.get("updated_at") or "")
        local_courses = local_payload.get("courses")
        if isinstance(local_courses, dict):
            local_course = local_courses.get(slug)
            if isinstance(local_course, dict):
                states.append(local_course)
        else:
            states.append(local_payload)
    updated = _latest_stamp(global_state.get("updated_at"), local_updated)
    return states, updated


def _review_state_contributions(course_states: list[dict[str, Any]],
                                known_ids: set[str]
                                ) -> tuple[dict[str, dict[str, Any]],
                                           dict[str, int], str, set[str]]:
    points: dict[str, dict[str, Any]] = {}
    problems: dict[str, Any] = {}
    root_causes: dict[str, Any] = {}
    checklist: list[Any] = []
    for state in course_states:
        state_problems, state_roots = _extract_coding(state)
        problems.update(state_problems)
        root_causes.update(state_roots)
        checklist.extend(_extract_checklist(state))
    matched_keys: set[str] = set()
    for problem_id, raw_state in problems.items():
        pid = str(problem_id or "").strip()
        state_name = str(raw_state or "").strip().lower()
        if not pid or state_name not in CODING_WEAK_STATES:
            continue
        candidates = (f"wrong:oj-{pid}", f"wrong:{pid}", f"brick:{pid}")
        root = None
        for key in candidates:
            if isinstance(root_causes.get(key), dict):
                root = root_causes.get(key)
                matched_keys.add(key)
                break
        parts = [f"机试状态：{CODING_WEAK_STATES[state_name]}"]
        root_text = _root_cause_text(root)
        if root_text:
            parts.append(root_text)
        point = _make_point(
            kp=pid, wrong=1, attempts=1,
            accuracy=0.0 if state_name == "redo" else None,
            summary=" · ".join(parts),
            last_at=(root or {}).get("updated_at") or "",
            sources=["review_state"],
            extra={
                "problem_id": pid,
                "coding_state": state_name,
                "status": "red" if state_name == "redo" else "yellow",
                "source_type": "review_state",
            })
        _merge_into(points, point)
    for key, root in root_causes.items():
        if key in matched_keys or not isinstance(root, dict):
            continue
        if not (str(root.get("verdict") or "").strip()
                or root.get("tags")):
            continue
        raw_key = str(key or "").strip()
        target = raw_key.split(":", 1)[1] if ":" in raw_key else raw_key
        if not target or target in known_ids:
            continue
        root_text = _root_cause_text(root)
        point = _make_point(
            kp=target, wrong=1, attempts=1, accuracy=None,
            summary=root_text or "错题根因标签",
            last_at=root.get("updated_at") or "",
            sources=["review_state"],
            extra={
                "root_cause_key": raw_key,
                "status": "yellow",
                "source_type": "review_state",
            })
        _merge_into(points, point)
    open_count = sum(1 for item in checklist
                     if isinstance(item, dict) and not item.get("done"))
    done_count = sum(1 for item in checklist
                     if isinstance(item, dict) and item.get("done"))
    stats = {"independent_open": open_count, "independent_done": done_count}
    return points, stats, "", set()


def build_live_weakness_payload(workspace: Any, *,
                                now: datetime | None = None
                                ) -> dict[str, Any]:
    """聚合活跃课程的实时薄弱点摘要（只读、无副作用）。"""
    ws = _coerce_workspace(workspace)
    moment = _now_moment(now)
    generated_at = _stamp(moment)
    try:
        global_state = review_state.load_state(ws)
    except Exception:  # noqa: BLE001 - 复习状态损坏按空表处理
        global_state = {}
    states = course_archive.resolve_course_states(ws, now=moment)
    subjects: list[dict[str, Any]] = []
    for binding in _all_bindings(ws):
        slug = str(getattr(binding, "course_slug", "") or "").strip()
        if not slug:
            continue
        info = states.get(slug) or {}
        if info.get("archived"):
            continue
        try:
            course_dir = Path(ws.course_dir(slug))
        except Exception:  # noqa: BLE001 - 目录解析失败跳过该课程
            continue
        course_states, review_updated = _course_states(
            ws, slug, course_dir, global_state)
        root_causes: dict[str, Any] = {}
        for state in course_states:
            _problems, state_roots = _extract_coding(state)
            root_causes.update(state_roots)
        mastery_points, mastery_stats, mastery_updated, mastery_ids = \
            _mastery_contributions(course_dir, moment, root_causes)
        wrong_points, wrong_stats, wrong_updated, wrong_ids = \
            _wrong_book_contributions(course_dir, root_causes, moment)
        known_ids = mastery_ids | wrong_ids
        review_points, review_stats, review_updated_extra, _ = \
            _review_state_contributions(course_states, known_ids)
        merged: dict[str, dict[str, Any]] = {}
        for source_points in (mastery_points, wrong_points, review_points):
            for point in source_points.values():
                _merge_into(merged, point)
        if not merged:
            continue
        ordered = sorted(
            merged.values(),
            key=lambda item: (
                -int(item.get("wrong_count") or 0),
                -(item["accuracy"] if item.get("accuracy") is not None
                  else 2.0),
                str(item.get("kp") or ""),
            ))[:MAX_POINTS_PER_SUBJECT]
        course_id = ""
        mastery_payload = _read_json(course_dir / "mastery.json", {})
        if isinstance(mastery_payload, dict):
            bricks = mastery_payload.get("bricks")
            if isinstance(bricks, dict):
                for record in bricks.values():
                    if isinstance(record, dict) and record.get("course_id"):
                        course_id = str(record.get("course_id")).strip()
                        if course_id:
                            break
        due_review = int(mastery_stats.get("due_review") or 0) \
            + int(wrong_stats.get("due_review") or 0)
        overdue_review = int(mastery_stats.get("overdue_review") or 0) \
            + int(wrong_stats.get("overdue_review") or 0)
        upcoming_review = int(mastery_stats.get("upcoming_review") or 0) \
            + int(wrong_stats.get("upcoming_review") or 0)
        stats = {
            "mastery": len(mastery_points),
            "wrong_book": int(wrong_stats.get("wrong_items") or 0),
            "review_state": len(review_points),
            "due_review": due_review,
            "overdue_review": overdue_review,
            "upcoming_review": upcoming_review,
            "independent_open": int(review_stats.get("independent_open") or 0),
            "independent_done": int(review_stats.get("independent_done") or 0),
        }
        display_name = str(getattr(binding, "display_name", "") or slug)
        subject = {
            "id": slug,
            "slug": slug,
            "course_id": course_id,
            "course_slug": slug,
            "course_name": display_name,
            "name": display_name,
            "weak_count": len(ordered),
            "weak_points": ordered,
            "updated_at": _latest_stamp(
                mastery_updated, wrong_updated, review_updated,
                review_updated_extra),
            "stats": stats,
            "due_review_count": stats["due_review"],
            "overdue_review_count": stats["overdue_review"],
            "upcoming_review_count": stats["upcoming_review"],
            "review_pressure": stats["due_review"] + stats["upcoming_review"],
            "wrong_items_count": stats["wrong_book"],
        }
        subjects.append(subject)
    if not subjects:
        return {
            "ok": True,
            "available": False,
            "source": "live",
            "generated_at": generated_at,
            "updated_at": "",
            "summary": {"subjects": 0, "weak_points": 0},
            "subjects": [],
            "message": "暂无模考或错题薄弱点数据",
        }
    subjects.sort(key=lambda item: (
        -sum(int(point.get("wrong_count") or 0)
             for point in item.get("weak_points") or []),
        -int(item.get("weak_count") or 0),
        str(item.get("course_name") or "")))
    total_points = sum(len(item.get("weak_points") or [])
                       for item in subjects)
    return {
        "ok": True,
        "available": True,
        "source": "live",
        "generated_at": generated_at,
        "updated_at": _latest_stamp(
            *[item.get("updated_at") for item in subjects]) or generated_at,
        "summary": {"subjects": len(subjects),
                    "weak_points": total_points},
        "subjects": subjects,
        "message": "",
    }


def build_weakness_summary(workspace: Any, *,
                           now: datetime | None = None) -> dict[str, Any]:
    """``build_live_weakness_payload`` 的别名（保持调用语义清晰）。"""
    return build_live_weakness_payload(workspace, now=now)


__all__ = [
    "build_live_weakness_payload",
    "build_weakness_summary",
]
