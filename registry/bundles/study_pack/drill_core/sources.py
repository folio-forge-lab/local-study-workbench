# -*- coding: utf-8 -*-
"""题源装载层：P1 真题 / P2 笔记与习题课 / P3 外部题库与 OJ / P4 AI 变式。

统一负责：
  * 只读数据源装载与优雅降级（缺失/损坏返回空表）；
  * 专题桶归一化（高数固定 10 桶、线代按章、笔记讲次桶）；
  * 讲次旁挂覆盖 ``kp_lecture_overrides.json`` 的合并（绝不改写 kp_sources.json）。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .store import read_json as _read_json

SCHEMA_VERSION = "2.0"
KP_OVERRIDES_NAME = "kp_lecture_overrides.json"
TEXTBOOK_TREE_NAME = "textbook_tree.json"

BUCKET_ORDER = [
    "极限与连续", "导数与微分", "中值定理与导数应用", "不定积分", "定积分",
    "定积分应用", "向量代数与空间解析几何", "多元函数微分学", "微分方程", "级数",
]
TIER_LABELS = {"screen": "快筛", "easy": "易", "mid": "中", "hard": "难",
               "exam": "真题"}
BOOK_LABELS = {"advanced-math-b1": "高数B·基础", "math-analysis-1": "数分·提高"}
RATING_MAP = {"red": "again", "yellow": "hard", "green": "good"}
RATING_RESULT = {"again": "wrong", "hard": "partial", "good": "correct"}

SOURCE_FILTERS = ("all", "exam", "note", "external", "wrong", "ai")
NOTE_SOURCES = ("note", "exercise", "selftest")
EXTERNAL_SOURCES = ("ext", "oj")
MODES = ("gradient", "mixed", "note", "exam", "wrong",
         "textbook_pass", "exam_sprint")

SOURCE_TYPE_BY_NOTE = {
    "note_example": "note", "exercise_class": "exercise",
    "note_selftest": "selftest",
}
CHAPTER_NUM_RE = re.compile(r"第([一二三四五六七八九十百\d]+)章")
CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7,
          "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12}
CALCULUS_BUCKET_RULES = (
    ("微分方程", r"微分方程|常微分|一阶线性微分|二阶常系数"),
    ("级数", r"级数|幂级数|傅里叶|收敛半径|收敛域|数项级数|泰勒级数"),
    ("向量代数与空间解析几何",
     r"向量代数|空间解析几何|空间平面|空间直线|平面方程|直线方程|二次曲面|旋转曲面|"
     r"柱面|空间曲线|向量积|数量积|混合积|空间直角坐标|三维空间|平行六面体|四面体|"
     r"平面的方程"),
    ("多元函数微分学",
     r"多元函数|二元函数|偏导|全微分|方向导数|梯度|隐函数|雅可比|拉格朗日乘|条件极值|"
     r"极值|Hessian|二重极限|累次极限|多元复合|二重积分|三重积分|曲线积分|曲面积分"),
    ("不定积分", r"不定积分|原函数|换元积分|分部积分|有理函数积分|凑微分"),
    ("定积分应用", r"定积分应用|弧长|旋转体|侧面积|变力做功|水压力|平均值"),
    ("定积分", r"定积分|微积分基本定理|牛顿.?莱布尼茨|变上限积分|达布|可积"),
    ("中值定理与导数应用", r"中值定理|洛必达|泰勒|Taylor|极值|凹凸|单调性|函数作图|渐近线"),
    ("极限与连续",
     r"极限|连续|无穷小|无穷大|epsilon|ε-δ|数列|收敛|闭区间|介值|零点定理|确界|"
     r"实数系|上确界|下确界|柯西准则|夹逼"),
    ("导数与微分", r"导数|微分|求导|高阶导|对数求导|隐函数求导|参数方程求导|曲率"),
)


def _chapter_sort_key(name: str) -> tuple:
    m = CHAPTER_NUM_RE.search(str(name or ""))
    if m:
        token = m.group(1)
        num = CN_NUM.get(token)
        if num is None and token.isdigit():
            num = int(token)
        if num is not None:
            return (0, num, str(name))
    return (1, 0, str(name))


def _tier(problem: dict) -> str:
    book = problem.get("book_id") or ""
    hints = int(problem.get("hint_count") or 0)
    if book == "advanced-math-b1":
        return "easy" if hints >= 4 else "mid"
    if book == "math-analysis-1":
        return "mid" if hints >= 4 else "hard"
    if problem.get("source") == "oj":
        try:
            oj_tier = int(problem.get("oj_tier") or 1)
        except (TypeError, ValueError):
            oj_tier = 1
        return {1: "easy", 2: "mid"}.get(oj_tier, "hard")
    if hints >= 5:
        return "easy"
    if hints >= 3:
        return "mid"
    return "hard"


def _difficulty_tier(difficulty: Any) -> str:
    try:
        level = int(difficulty)
    except (TypeError, ValueError):
        level = 2
    return {1: "easy", 2: "mid"}.get(level, "hard")


def _external_problem_lists(kp: dict):
    """KP 旁挂中所有 ``*_problems`` 外部题库列表（与 coding 模块同口径）。"""
    for key, value in kp.items():
        if isinstance(value, list) and str(key).endswith("_problems"):
            yield value


def load_kp_overrides(knowledge_map_dir: Path) -> dict[str, dict]:
    """轻量讲次旁挂覆盖：kp_id -> {lecture_date, lecture_dates, ...}。

    缺失/损坏/字段非法时静默降级为空表；绝不改写 kp_sources.json。
    """
    payload = _read_json(Path(knowledge_map_dir) / KP_OVERRIDES_NAME, {})
    raw = payload.get("overrides") if isinstance(payload, dict) else None
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict] = {}
    for kp_id, row in raw.items():
        if not isinstance(row, dict):
            continue
        dates: list[str] = []
        primary = str(row.get("lecture_date") or "").strip()
        if primary:
            dates.append(primary)
        for item in row.get("lecture_dates") or []:
            date = str(item or "").strip()
            if date and date not in dates:
                dates.append(date)
        dates = [d for d in dates if re.match(r"^\d{4}-\d{2}-\d{2}$", d)]
        if not dates:
            continue
        clean: dict[str, Any] = {"lecture_date": dates[0],
                                 "lecture_dates": dates}
        for key in ("lecture_title", "lecture_file", "reason"):
            value = str(row.get(key) or "").strip()
            if value:
                clean[key] = value
        for key in ("lecture_index", "physical_page_start",
                    "physical_page_end"):
            value = row.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                clean[key] = value
        out[str(kp_id)] = clean
    return out


def _apply_kp_override(kp: dict, override: dict | None) -> dict:
    if not override:
        return kp
    comp: dict[str, Any] = {
        "lecture_date": override["lecture_date"],
        "lecture_dates": list(override.get("lecture_dates") or
                              [override["lecture_date"]]),
        "match_method": "manual_override",
        "override_source": KP_OVERRIDES_NAME,
    }
    for key in ("lecture_index", "lecture_title", "lecture_file",
                "physical_page_start", "physical_page_end"):
        if override.get(key) not in (None, ""):
            comp[key] = override[key]
    if override.get("reason"):
        comp["override_reason"] = override["reason"]
    merged = dict(kp)
    merged["compendium"] = comp
    return merged


def _kp_lecture_date(kp: dict, overrides: dict[str, dict]) -> str:
    kp_id = str(kp.get("kp_id") or "")
    ov = overrides.get(kp_id)
    if ov:
        return str(ov["lecture_date"])
    return str((kp.get("compendium") or {}).get("lecture_date") or "")


def _calculus_topic_bucket(text: str) -> str:
    for name, pattern in CALCULUS_BUCKET_RULES:
        if re.search(pattern, str(text or "")):
            return name
    return ""


def load_problems(kp_sources_path: Path) -> dict[str, dict]:
    """按 problem_id 去重聚合外部题库缓存题；排除 exam_scope=excluded 的 KP。

    桶名回退：``bucket`` → ``chapter_title``（线代按章）→ ``algorithm_bucket``。
    """
    km = _read_json(Path(kp_sources_path), {})
    overrides = load_kp_overrides(Path(kp_sources_path).parent)
    by_kp = km.get("by_kp_id") or {}
    problems: dict[str, dict] = {}
    for kp in by_kp.values():
        if not isinstance(kp, dict) or kp.get("exam_scope") == "excluded":
            continue
        lecture_date = _kp_lecture_date(kp, overrides)
        rows = [row for lst in _external_problem_lists(kp)
                for row in lst if isinstance(row, dict)]
        for problem in rows:
            pid = str(problem.get("problem_id") or "")
            if not pid:
                continue
            if str(problem.get("source") or "").lower() == "oj":
                continue
            row = problems.setdefault(pid, {
                "problem_id": pid,
                "source": "ext",
                "book_id": str(problem.get("book_id") or ""),
                "buckets": [],
                "latex": str(problem.get("latex") or ""),
                "hints": [str(h.get("hint") or "")
                          for h in sorted(problem.get("hints") or [],
                                          key=lambda h: h.get("step") or 0)],
                "kps": [],
            })
            bucket = str(problem.get("bucket") or problem.get("chapter_title")
                         or problem.get("algorithm_bucket") or "")
            if bucket and bucket not in row["buckets"]:
                row["buckets"].append(bucket)
            row["kps"].append({
                "kp_id": str(kp.get("kp_id") or ""),
                "name": str(kp.get("name") or ""),
                "scope": str(kp.get("exam_scope") or ""),
                "lecture_date": lecture_date,
            })
    for row in problems.values():
        row["hints"] = [h for h in row["hints"] if h]
        row["hint_count"] = len(row["hints"])
        row["tier"] = _tier(row)
        row["cross"] = len(row["buckets"]) >= 2
    return problems


def load_note_problems(knowledge_map_dir: Path) -> dict[str, dict]:
    """P2 旁挂 note_problems.json → 统一题目行；缺失/损坏返回空表。"""
    payload = _read_json(Path(knowledge_map_dir) / "note_problems.json", {})
    problems: dict[str, dict] = {}
    for item in payload.get("problems") or []:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or "")
        stem = str(item.get("stem_md") or item.get("stem_latex") or "")
        if not pid or not stem.strip():
            continue
        anchor = item.get("note_anchor") or {}
        source = SOURCE_TYPE_BY_NOTE.get(
            str(item.get("source_type") or ""), "note")
        kps = [{"kp_id": str(kp_id), "name": str(name), "scope": "",
                "lecture_date": str(anchor.get("lecture_date") or "")}
               for kp_id, name in zip(item.get("kp_ids") or [],
                                      item.get("kp_names") or [])]
        brick_id = str(anchor.get("brick_id") or "")
        row = {
            "problem_id": pid,
            "source": source,
            "source_type": str(item.get("source_type") or ""),
            "book_id": "",
            "buckets": [str(item.get("bucket") or "")] if item.get("bucket") else [],
            "title": str(item.get("title") or ""),
            "stem_md": stem,
            "latex": "",
            "answer_md": str(item.get("answer_md") or ""),
            "pitfall_md": str(item.get("pitfall_md") or ""),
            "hints": [str(h) for h in item.get("hints") or [] if str(h).strip()],
            "brick_ids": [brick_id] if brick_id else [],
            "kps": kps,
            "note_anchor": dict(anchor),
            "ai_meta": None,
            "difficulty": item.get("difficulty"),
        }
        row["hint_count"] = len(row["hints"])
        row["tier"] = _difficulty_tier(item.get("difficulty"))
        row["cross"] = False
        problems[pid] = row
    return problems


def load_oj_problems(workspace: Any, slug: str) -> dict[str, dict]:
    """P3 OJ 题池：仅机试型课程（oj_pool 旁挂或 sources.oj_hints 存在）启用。"""
    paths = workspace.paths(slug)
    km_dir = paths["knowledge_map_dir"]
    km = _read_json(paths["kp_sources"], {})
    sources = km.get("sources")
    has_oj = (km_dir / "oj_pool.json").is_file() or (
        isinstance(sources, dict) and isinstance(sources.get("oj_hints"), dict))
    if not has_oj:
        return {}
    from .. import coding as coding_mod
    try:
        rows, _meta = coding_mod.load_oj_problems(workspace.course_dir(slug))
    except Exception:  # noqa: BLE001 - OJ 旁挂损坏时优雅降级
        return {}
    by_kp = km.get("by_kp_id") or {}
    overrides = load_kp_overrides(km_dir)
    oj_links = _read_json(km_dir / "oj_kp_links.json", {})
    link_kps: dict[str, list] = {}
    for link in oj_links.get("links") or []:
        if not isinstance(link, dict) or not link.get("in_pool"):
            continue
        pid_link = str(link.get("problem_id") or "")
        for kp_id, kp_name in zip(link.get("kp_ids") or [], link.get("kp_names") or []):
            link_kps.setdefault(pid_link, []).append((str(kp_id), str(kp_name)))
    problems: dict[str, dict] = {}
    for item in rows:
        pid = str(item.get("problem_id") or "")
        if not pid:
            continue
        kps = []
        seen_kp = set()
        for kp_id in item.get("kp_ids") or []:
            kp = by_kp.get(str(kp_id)) or {}
            if kp.get("exam_scope") == "excluded" or str(kp_id) in seen_kp:
                continue
            seen_kp.add(str(kp_id))
            kps.append({
                "kp_id": str(kp_id), "name": str(kp.get("name") or ""),
                "scope": str(kp.get("exam_scope") or ""),
                "lecture_date": _kp_lecture_date(kp, overrides),
            })
        for kp_id, kp_name in link_kps.get(pid, []):
            kp = by_kp.get(kp_id) or {}
            if kp.get("exam_scope") == "excluded" or kp_id in seen_kp:
                continue
            seen_kp.add(kp_id)
            kps.append({
                "kp_id": kp_id, "name": kp_name or str(kp.get("name") or ""),
                "scope": str(kp.get("exam_scope") or ""),
                "lecture_date": _kp_lecture_date(kp, overrides),
            })
        hints = [str(h) for h in item.get("hints") or [] if str(h).strip()]
        row = {
            "problem_id": pid,
            "source": "oj",
            "book_id": "oj",
            "oj_tier": item.get("tier"),
            "buckets": [str(item.get("bucket") or "")] if item.get("bucket") else [],
            "title": str(item.get("title") or ""),
            "latex": str(item.get("latex") or ""),
            "stem_md": str(item.get("statement_truncated") or ""),
            "url": str(item.get("url") or ""),
            "answer_md": "",
            "hints": hints,
            "kps": kps,
            "ai_meta": None,
        }
        row["hint_count"] = len(hints)
        row["tier"] = _tier(row)
        row["cross"] = False
        problems[pid] = row
    return problems


def _bank_row(question: dict) -> dict:
    chapter = str(question.get("chapter") or "")
    return {
        "problem_id": str(question.get("question_id") or ""),
        "source": "bank",
        "exam_scope": str(question.get("exam_scope") or ""),
        "title": str(question.get("title") or ""),
        "stem_md": str(question.get("stem_md") or ""),
        "answer_md": str(question.get("answer_md") or ""),
        "hints": [str(h) for h in question.get("hints") or [] if str(h).strip()],
        "brick_ids": [str(b) for b in question.get("brick_ids") or []],
        "chapter": chapter,
        "tier": "exam",
        "buckets": [chapter] if chapter else [],
        "kps": [],
        "cross": False,
        "ai_meta": None,
    }


def load_bank_core(question_bank_path: Path) -> list[dict]:
    bank = _read_json(Path(question_bank_path), {})
    rows = []
    for question in bank.get("questions") or []:
        if not isinstance(question, dict):
            continue
        if str(question.get("exam_scope") or "") != "core":
            continue
        rows.append(_bank_row(question))
    return rows


def load_bank_rows(question_bank_path: Path) -> list[dict]:
    """P1 全量可用真题/题库题：排除 excluded 与 prereq；无 scope 标记的按可用。"""
    bank = _read_json(Path(question_bank_path), {})
    rows = []
    for question in bank.get("questions") or []:
        if not isinstance(question, dict):
            continue
        scope = str(question.get("exam_scope") or "")
        if scope in ("excluded", "prereq"):
            continue
        if not str(question.get("stem_md") or "").strip():
            continue
        rows.append(_bank_row(question))
    rows.sort(key=lambda r: (0 if r["exam_scope"] == "core" else 1,
                             r["problem_id"]))
    return rows


def load_ai_problems(course: dict) -> dict[str, dict]:
    raw = course.get("ai_problems")
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict] = {}
    for pid, row in raw.items():
        if isinstance(row, dict) and str(row.get("stem_md") or "").strip():
            item = dict(row)
            item["problem_id"] = str(pid)
            item["source"] = "ai_generated"
            item.setdefault("buckets", [])
            item.setdefault("kps", [])
            item.setdefault("hints", [])
            item["hint_count"] = len(item["hints"])
            item.setdefault("tier", _difficulty_tier(item.get("difficulty")))
            item.setdefault("cross", False)
            out[str(pid)] = item
    return out


def load_sources(workspace: Any, slug: str, course: dict | None = None
                 ) -> dict[str, Any]:
    """统一装载 P1/P2/P3/P4；任何一层缺失都优雅降级为空表。"""
    paths = workspace.paths(slug)
    ext_bank = load_problems(paths["kp_sources"])
    note = load_note_problems(paths["knowledge_map_dir"])
    oj = load_oj_problems(workspace, slug)
    bank = load_bank_rows(paths["question_bank"])
    ai = load_ai_problems(course or {})
    merged: dict[str, dict] = {}
    for pool in (ext_bank, note, oj, ai):
        for pid, row in pool.items():
            merged.setdefault(pid, row)
    for row in bank:
        merged.setdefault(row["problem_id"], row)
    calculus_catalog = any(
        row.get("book_id") in ("advanced-math-b1", "math-analysis-1")
        for row in ext_bank.values())
    if calculus_catalog:
        for row in bank:
            hay = " ".join([str(row.get("title") or ""),
                            str(row.get("stem_md") or "")[:400],
                            str(row.get("answer_md") or "")[:400]])
            topic = _calculus_topic_bucket(hay)
            if topic:
                buckets = row.setdefault("buckets", [])
                if topic not in buckets:
                    buckets.append(topic)
        for row in note.values():
            anchor = row.get("note_anchor") or {}
            hay = " ".join([str(row.get("title") or ""),
                            str(anchor.get("lecture_stem") or ""),
                            " ".join(str(b) for b in row.get("buckets") or [])])
            topic = _calculus_topic_bucket(hay)
            if topic:
                buckets = row.setdefault("buckets", [])
                if topic not in buckets:
                    buckets.append(topic)
    return {"ext": ext_bank, "note": note, "oj": oj, "bank": bank,
            "ai": ai, "merged": merged}


def filter_pool(merged: dict[str, dict], sources: str) -> dict[str, dict]:
    key = str(sources or "all").strip().casefold()
    if key not in SOURCE_FILTERS:
        raise ValueError(f"sources 只支持 {' / '.join(SOURCE_FILTERS)}。")
    if key == "all":
        return {pid: row for pid, row in merged.items()
                if row.get("source") != "ai_generated"}
    if key == "ai":
        return dict(merged)
    if key == "exam":
        return {pid: row for pid, row in merged.items()
                if row.get("source") == "bank"}
    if key == "note":
        return {pid: row for pid, row in merged.items()
                if row.get("source") in NOTE_SOURCES}
    if key == "external":
        return {pid: row for pid, row in merged.items()
                if row.get("source") in EXTERNAL_SOURCES}
    return dict(merged)


def bucket_catalog(pools: dict[str, Any]) -> list[str]:
    """专题桶目录：高数固定 10 桶；有 P3 的课程以外部主桶（章/算法桶）为准；
    无 P3 的课程（文科）回退到笔记讲次/小节桶。笔记专练另有 note_buckets。"""
    ext_pool = pools.get("ext") or {}
    if any(row.get("book_id") in ("advanced-math-b1", "math-analysis-1")
           for row in ext_pool.values()):
        present = {b for row in ext_pool.values() for b in row.get("buckets") or []}
        ordered = [name for name in BUCKET_ORDER if name in present]
        extra = sorted(present - set(BUCKET_ORDER))
        return ordered + extra
    primary: set[str] = set()
    for key in ("ext", "oj"):
        for row in (pools.get(key) or {}).values():
            primary.update(row.get("buckets") or [])
    if primary:
        return sorted(primary, key=_chapter_sort_key)
    names: set[str] = set()
    for row in (pools.get("note") or {}).values():
        names.update(row.get("buckets") or [])
    return sorted(names, key=_chapter_sort_key)


def textbook_tree_path(workspace: Any, slug: str) -> Path:
    return Path(workspace.paths(slug)["knowledge_map_dir"]) / TEXTBOOK_TREE_NAME


def load_textbook_tree(workspace: Any, slug: str) -> dict[str, Any] | None:
    """只读装载 knowledge_map/textbook_tree.json；缺失/损坏返回 None。"""
    payload = _read_json(textbook_tree_path(workspace, slug), {})
    if not isinstance(payload, dict) or not isinstance(payload.get("chapters"), list):
        return None
    if not payload.get("chapters"):
        return None
    return payload
