# -*- coding: utf-8 -*-
"""复习模式扩展持久化：独立备考清单/入口 + 机试题型状态与错题根因标签。

存储位置：``<工作区>/plugin_data/study_pack/review_state.json``（原子写 + 文件锁）。
不修改既有 bricks / mastery / wrong_book 数据。
"""
from __future__ import annotations

import copy
import json
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock

SCHEMA_VERSION = "1.0"
STATE_REL = Path("plugin_data") / "study_pack" / "review_state.json"

CODING_STATES = ("independent_ac", "hint_ac", "redo")
CODING_STATE_LABELS = {
    "independent_ac": "独立 AC",
    "hint_ac": "看提示 AC",
    "redo": "待重敲",
}
ROOT_CAUSE_VERDICTS = ("WA", "TLE", "RE")
ROOT_CAUSE_VERDICT_LABELS = {
    "WA": "WA 答案错误",
    "TLE": "TLE 超时",
    "RE": "RE 运行错误",
}
ROOT_CAUSE_TAGS = (
    "边界特判",
    "多测未清零",
    "数组越界",
    "复杂度超时",
    "题意漏读",
)
MAX_CHECKLIST = 200
MAX_RESOURCES = 200


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def state_path(workspace: Any) -> Path:
    return Path(workspace.root) / STATE_REL


def load_state(workspace: Any) -> dict[str, Any]:
    payload = _read_json(state_path(workspace), {})
    if not isinstance(payload, dict):
        payload = {}
    courses = payload.get("courses")
    return {
        "schema_version": str(payload.get("schema_version") or SCHEMA_VERSION),
        "updated_at": str(payload.get("updated_at") or ""),
        "courses": courses if isinstance(courses, dict) else {},
    }


def _course_state(state: dict[str, Any], slug: str) -> dict[str, Any]:
    courses = state.setdefault("courses", {})
    course = courses.get(slug)
    if not isinstance(course, dict):
        course = {}
        courses[slug] = course
    if not isinstance(course.get("independent"), dict):
        course["independent"] = {}
    independent = course["independent"]
    if not isinstance(independent.get("checklist"), list):
        independent["checklist"] = []
    if not isinstance(independent.get("resources"), list):
        independent["resources"] = []
    if not isinstance(course.get("coding"), dict):
        course["coding"] = {}
    coding = course["coding"]
    if not isinstance(coding.get("problems"), dict):
        coding["problems"] = {}
    if not isinstance(coding.get("hint_levels"), dict):
        coding["hint_levels"] = {}
    if not isinstance(coding.get("root_causes"), dict):
        coding["root_causes"] = {}
    return course


def _update(workspace: Any, slug: str, mutator) -> dict[str, Any]:
    key = str(slug or "").strip()
    if not key:
        raise ValueError("缺少 course 参数。")
    path = state_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="review-state", timeout=10.0):
        state = load_state(workspace)
        course = _course_state(state, key)
        mutator(course)
        state["schema_version"] = SCHEMA_VERSION
        state["updated_at"] = _stamp()
        atomic_write_json(path, state)
    return course


def get_course_state(workspace: Any, slug: str) -> dict[str, Any]:
    state = load_state(workspace)
    course = state.get("courses", {}).get(str(slug or ""))
    if not isinstance(course, dict):
        return {"independent": {"checklist": [], "resources": []},
                "coding": {"problems": {}, "hint_levels": {},
                           "root_causes": {}}}
    normalized = copy.deepcopy(course)
    independent = normalized.get("independent")
    if not isinstance(independent, dict):
        independent = {}
    if not isinstance(independent.get("checklist"), list):
        independent["checklist"] = []
    if not isinstance(independent.get("resources"), list):
        independent["resources"] = []
    normalized["independent"] = independent
    coding = normalized.get("coding")
    if not isinstance(coding, dict):
        coding = {}
    for field in ("problems", "hint_levels", "root_causes"):
        if not isinstance(coding.get(field), dict):
            coding[field] = {}
    normalized["coding"] = coding
    return normalized


# ---------------------------------------------------------- 独立备考卡片 ----
def independent_view(workspace: Any, slug: str) -> dict[str, list[dict[str, Any]]]:
    course = get_course_state(workspace, slug)
    independent = course["independent"]
    return {
        "checklist": [dict(item) for item in independent.get("checklist") or []
                      if isinstance(item, dict)],
        "resources": [dict(item) for item in independent.get("resources") or []
                      if isinstance(item, dict)],
    }


def update_checklist(workspace: Any, slug: str,
                     payload: dict[str, Any] | None = None
                     ) -> dict[str, Any]:
    payload = payload if isinstance(payload, dict) else {}
    op = str(payload.get("op") or "add").strip().lower()

    def mutate(course: dict[str, Any]) -> None:
        items = course["independent"]["checklist"]

        def public(item: dict[str, Any]) -> dict[str, Any]:
            return {
                "id": str(item.get("id") or ""),
                "text": str(item.get("text") or ""),
                "done": bool(item.get("done")),
                "created_at": str(item.get("created_at") or ""),
                "done_at": str(item.get("done_at") or ""),
            }

        if op == "add":
            text = str(payload.get("text") or "").strip()[:200]
            if not text:
                raise ValueError("清单内容不能为空。")
            if len(items) >= MAX_CHECKLIST:
                raise ValueError("自主备考清单已达上限。")
            item = {
                "id": "c-" + secrets.token_hex(4),
                "text": text,
                "done": bool(payload.get("done")),
                "created_at": _stamp(),
                "done_at": _stamp() if payload.get("done") else "",
            }
            items.append(item)
            return
        item_id = str(payload.get("id") or "").strip()
        target = next((item for item in items if isinstance(item, dict)
                       and str(item.get("id") or "") == item_id), None)
        if op == "toggle":
            if target is None:
                raise ValueError("清单项不存在。")
            done = bool(payload["done"]) if "done" in payload \
                else not bool(target.get("done"))
            target["done"] = done
            target["done_at"] = _stamp() if done else ""
            return
        if op == "update":
            if target is None:
                raise ValueError("清单项不存在。")
            text = str(payload.get("text") or "").strip()[:200]
            if not text:
                raise ValueError("清单内容不能为空。")
            target["text"] = text
            if "done" in payload:
                done = bool(payload.get("done"))
                target["done"] = done
                target["done_at"] = _stamp() if done else ""
            return
        if op == "remove":
            if target is None:
                raise ValueError("清单项不存在。")
            items[:] = [item for item in items
                        if not (isinstance(item, dict)
                                and str(item.get("id") or "") == item_id)]
            return
        if op == "clear_done":
            items[:] = [item for item in items
                        if not (isinstance(item, dict) and item.get("done"))]
            return
        raise ValueError("不支持的清单操作。")

    _update(workspace, slug, mutate)
    return {"ok": True, **independent_view(workspace, slug)}


def update_resources(workspace: Any, slug: str,
                     payload: dict[str, Any] | None = None
                     ) -> dict[str, Any]:
    payload = payload if isinstance(payload, dict) else {}
    op = str(payload.get("op") or "add").strip().lower()

    def mutate(course: dict[str, Any]) -> None:
        items = course["independent"]["resources"]
        if op == "add":
            label = str(payload.get("label") or "").strip()[:100]
            url = str(payload.get("url") or "").strip()[:500]
            if not label and not url:
                raise ValueError("资料名称与链接至少填写一项。")
            if len(items) >= MAX_RESOURCES:
                raise ValueError("备考资料入口已达上限。")
            items.append({
                "id": "r-" + secrets.token_hex(4),
                "label": label or url,
                "url": url,
                "created_at": _stamp(),
            })
            return
        if op == "remove":
            item_id = str(payload.get("id") or "").strip()
            if not any(isinstance(item, dict)
                       and str(item.get("id") or "") == item_id
                       for item in items):
                raise ValueError("资料入口不存在。")
            items[:] = [item for item in items
                        if not (isinstance(item, dict)
                                and str(item.get("id") or "") == item_id)]
            return
        raise ValueError("不支持的资料入口操作。")

    _update(workspace, slug, mutate)
    return {"ok": True, **independent_view(workspace, slug)}


# ------------------------------------------------------------ 机试看板 ----
def coding_view(workspace: Any, slug: str) -> dict[str, Any]:
    course = get_course_state(workspace, slug)
    coding = course["coding"]
    return {
        "problems": dict(coding.get("problems") or {}),
        "hint_levels": dict(coding.get("hint_levels") or {}),
        "root_causes": dict(coding.get("root_causes") or {}),
    }


def mark_problem(workspace: Any, slug: str, problem_id: str,
                 state: str) -> dict[str, Any]:
    key = str(problem_id or "").strip()
    value = str(state or "").strip()
    if not key:
        raise ValueError("缺少 problem_id 参数。")
    if value not in CODING_STATES:
        raise ValueError(
            f"不支持的题型状态：{state!r}（可选 {' / '.join(CODING_STATES)}）")

    def mutate(course: dict[str, Any]) -> None:
        course["coding"]["problems"][key] = value

    _update(workspace, slug, mutate)
    return {"ok": True, "problem_id": key, "state": value,
            "state_label": CODING_STATE_LABELS[value]}


def record_hint(workspace: Any, slug: str, question_id: str,
                level: int) -> dict[str, Any]:
    qid = str(question_id or "").strip()
    try:
        lvl = max(1, min(3, int(level)))
    except (TypeError, ValueError):
        lvl = 1
    if not qid:
        return {"question_id": "", "hint_level": 0}

    def mutate(course: dict[str, Any]) -> None:
        levels = course["coding"]["hint_levels"]
        levels[qid] = max(int(levels.get(qid) or 0), lvl)

    _update(workspace, slug, mutate)
    return {"question_id": qid, "hint_level": lvl}


def _problem_id_from_qid(question_id: str) -> str:
    qid = str(question_id or "").strip()
    if qid.startswith("oj-"):
        return qid[3:]
    return ""


def record_exam_grade(workspace: Any, slug: str, question_id: str,
                      result: str) -> dict[str, Any]:
    qid = str(question_id or "").strip()
    problem_id = _problem_id_from_qid(qid)
    if not problem_id:
        return {"question_id": qid, "problem_id": "", "state": ""}
    outcome = str(result or "").strip().lower()

    def mutate(course: dict[str, Any]) -> None:
        coding = course["coding"]
        if outcome == "wrong":
            coding["problems"][problem_id] = "redo"
            return
        if outcome == "correct":
            hint_used = int(coding["hint_levels"].get(qid) or 0) > 0
            coding["problems"][problem_id] = "hint_ac" if hint_used \
                else "independent_ac"

    _update(workspace, slug, mutate)
    value = coding_view(workspace, slug)["problems"].get(problem_id, "")
    return {"question_id": qid, "problem_id": problem_id, "state": value,
            "state_label": CODING_STATE_LABELS.get(value, "")}


def _root_cause_key(target_type: Any, target_id: Any) -> str:
    kind = str(target_type or "").strip().lower()
    if kind in ("wrong", "question", "wrong_question", "question_bank"):
        prefix = "wrong"
    elif kind in ("brick", "red_brick"):
        prefix = "brick"
    else:
        raise ValueError("target_type 只支持 wrong / brick。")
    ident = str(target_id or "").strip()
    if not ident:
        raise ValueError("缺少 target_id 参数。")
    return f"{prefix}:{ident}"


def set_root_cause(workspace: Any, slug: str, target_type: str,
                   target_id: str, *, verdict: str = "",
                   tags: list[str] | None = None) -> dict[str, Any]:
    key = _root_cause_key(target_type, target_id)
    raw_verdict = str(verdict or "").strip().upper()
    if raw_verdict and raw_verdict not in ROOT_CAUSE_VERDICTS:
        raise ValueError(
            f"不支持的根因判定：{verdict!r}（可选 {' / '.join(ROOT_CAUSE_VERDICTS)}）")
    allowed = set(ROOT_CAUSE_TAGS)
    cleaned: list[str] = []
    for tag in tags or []:
        text = str(tag or "").strip()
        if text in allowed and text not in cleaned:
            cleaned.append(text)
    entry = {"verdict": raw_verdict, "tags": cleaned, "updated_at": _stamp()}

    def mutate(course: dict[str, Any]) -> None:
        table = course["coding"]["root_causes"]
        if raw_verdict or cleaned:
            table[key] = entry
        else:
            table.pop(key, None)

    _update(workspace, slug, mutate)
    return {"ok": True, "key": key,
            "root_cause": entry if (raw_verdict or cleaned) else None}


def weak_problem_ids(course_state: dict[str, Any],
                     wrong_items: list[dict[str, Any]] | None = None
                     ) -> list[str]:
    """薄弱靶向抽题偏好：先错题本，再待重敲 / 看提示 AC。"""
    coding = (course_state or {}).get("coding") or {}
    problems = coding.get("problems") if isinstance(
        coding.get("problems"), dict) else {}
    ordered: list[str] = []
    for item in wrong_items or []:
        if not isinstance(item, dict):
            continue
        pid = _problem_id_from_qid(item.get("question_id"))
        if pid and pid not in ordered:
            ordered.append(pid)
    for pid, state in sorted(problems.items()):
        if state in ("redo", "hint_ac") and pid not in ordered:
            ordered.append(pid)
    return ordered
