# -*- coding: utf-8 -*-
"""统一题驱动刷题引擎：P1 真题 / P2 笔记与习题课 / P3 外部梯度 / P4 AI 补题。

数据源（只读，按 workspace.paths 动态发现，缺失优雅降级）：
  * P1 ``bank/question_bank.json``（core 真题优先，excluded 一律排除）；
  * P2 ``knowledge_map/note_problems.json`` 旁挂（extract_note_problems.py 产出）；
  * P3 ``knowledge_map/kp_sources.json`` 的 ``*_problems`` 外部题库挂载缓存
    （高数 b1/ma1、线代按章归桶）与 OJ 题池（仅机试型课程，复用 coding.load_oj_problems）；
  * P4 会话内 AI 同构变式（``ai_generated`` 显式标记，仅用户主动触发）。

写入（仅两处）：
  * ``mastery.json`` —— 经 ``bricks.mastery.schedule_review``（文件锁+原子写）；
  * ``plugin_data/study_pack/drill_state.json`` —— 会话、练习历史与跨轮薄弱
    错题本（原子写+文件锁）。

难度代理：b1 多提示=易、b1 少提示/数分多提示=中、数分少提示=难；线代按提示量
5+/3–4/≤2 分档；OJ 按 T1–T4；笔记题按抽取 difficulty；真题 tier=exam。
"""
from __future__ import annotations

import json
import random
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock
from .bricks import schedule_review

SCHEMA_VERSION = "2.0"
STATE_REL = Path("plugin_data") / "study_pack" / "drill_state.json"
KP_OVERRIDES_NAME = "kp_lecture_overrides.json"
HISTORY_LIMIT = 500
WEAK_BOOK_LIMIT = 300
AI_PROBLEM_LIMIT = 120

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
MODES = ("gradient", "mixed", "note", "exam", "wrong")

SOURCE_TYPE_BY_NOTE = {
    "note_example": "note", "exercise_class": "exercise",
    "note_selftest": "selftest",
}
CHAPTER_NUM_RE = re.compile(r"第([一二三四五六七八九十百\d]+)章")
CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7,
          "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12}

AI_VERIFICATION_NOTICE = "AI 生成题（ai_generated）：需核验条件与解答严密性，不得当作真题。"
AI_SOLUTION_NOTICE = "AI 生成参考解答，需自行核验。"
AI_SOLUTION_LIMIT = 80
BRICK_NUMBERING_RE = re.compile(
    r"(定理|例题|反例|习题|例|定义|命题|推论|引理|公式|性质|注|Q)\s*"
    r"[0-9一二三四五六七八九十]+(?:[.．\-]\d+)*\s*[：:、.]?\s*")
PROBLEM_LIKE_RE = re.compile(
    r"^\s*(?:Q\s*\d+|例题\s*\d+|例\s*\d+|反例\s*\d+|习题\s*\d+)")
MATH_SEGMENT_RE = re.compile(
    r"\$\$(.+?)\$\$|\$(.+?)\$|\\\((.+?)\\\)|\\\[(.+?)\\\]", re.DOTALL)
MULTIVAR_RE = re.compile(
    r"二元|多元|二重|三重|偏导|偏微分|\\partial|∂|全微分|方向导数|梯度|Hessian|"
    r"雅可比|隐函数|拉格朗日乘|曲面积分|曲线积分|向量函数|空间曲线|空间曲面|切平面")
GENERIC_BRICK_RE = re.compile(
    r"^(解题思路|考前暗示|课堂直觉|本节知识点|板书|易错点|课程说明|"
    r"本讲对应|本讲核心|课程导览|知识地图|本章小结|\d*[.．、]?\s*作业讲评)")
STOP_TEXT_TOKENS = frozenset({
    "期末", "期中", "秋季", "春季", "季期", "秋期", "春期",
    "证明", "计算", "讨论", "求解", "已知", "下列", "满足",
    "题目", "问题", "答案", "解析", "方法", "步骤", "说明", "理由",
    "教材", "印刷", "刷页",
})
UNARY_BUCKETS = frozenset({
    "极限与连续", "导数与微分", "中值定理与导数应用", "不定积分",
    "定积分", "定积分应用", "微分方程", "级数",
})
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


def _strip_brick_numbering(text: str) -> str:
    return BRICK_NUMBERING_RE.sub(" ", str(text or ""))


def _plain_match_text(text: str) -> str:
    cleaned = MATH_SEGMENT_RE.sub(" ", str(text or ""))
    cleaned = re.sub(r"\\[A-Za-z]+", " ", cleaned).replace("$", " ")
    cleaned = re.sub(r"[^\u4e00-\u9fffA-Za-z]+", " ", cleaned)
    return cleaned.casefold()


def _text_grams(text: str) -> set[str]:
    """去公式/标点/数字后的中文与字母 2-gram（过滤年份、标点、通用词假重合）。"""
    tokens: set[str] = set()
    for chunk in _plain_match_text(text).split():
        if len(chunk) >= 2:
            tokens.update(chunk[i:i + 2] for i in range(len(chunk) - 1))
    return tokens - STOP_TEXT_TOKENS


def _title_key(text: str) -> str:
    value = re.sub(r"\s+", "", str(text or "")).casefold()
    return re.sub(r"[，。、；：（）()【】\[\]·—\-:;,.!?！？'\"]+", "", value)


def _normalize_math_expr(text: str) -> str:
    value = str(text or "")
    value = re.sub(r"\\(?:left|right|displaystyle|textstyle|limits|nolimits|quad|qquad|[,;!: ])",
                   "", value)
    value = value.replace("\\dfrac", "\\frac").replace("\\tfrac", "\\frac")
    value = value.replace("\\cfrac", "\\frac")
    value = re.sub(r"\s+", "", value)
    previous = None
    while previous != value:
        previous = value
        value = re.sub(r"\{([A-Za-z0-9])\}", r"\1", value)
    return value.strip(".,;，。；").casefold()


def _meaningful_expr(expr: str) -> bool:
    if len(expr) < 3 or not re.search(r"[a-z0-9\u4e00-\u9fff]", expr):
        return False
    if re.fullmatch(r"\([a-z],[a-z]\)", expr):
        return False
    if re.fullmatch(r"\(?[0-9,]+\)?", expr):
        return False
    if re.search(r"[<>]|\\(?:ne|leq?|geq?|in|equiv|to)\b", expr):
        return False
    structural = re.search(
        r"\\frac|\^|\\sqrt|\\int|\\sum|\\lim|\\partial|\\sin|\\cos|\\tan|"
        r"\\ln|\\log|\\exp|\\alpha|\\beta|\\gamma|\\lambda|\\theta|\\pi", expr)
    if structural:
        return True
    if len(expr) < 6:
        return False
    if re.fullmatch(r"[a-z]\([a-z0-9,]+\)", expr):
        return False
    return bool(re.search(r"[+\-*/=]", expr))


def _read_brace_group(text: str, pos: int) -> tuple[str, int]:
    if pos >= len(text) or text[pos] != "{":
        return "", pos
    depth = 0
    idx = pos
    while idx < len(text):
        if text[idx] == "{":
            depth += 1
        elif text[idx] == "}":
            depth -= 1
            if depth == 0:
                return text[pos + 1:idx], idx + 1
        idx += 1
    return "", pos


def _iter_fraction_parts(expr: str):
    idx = 0
    while True:
        match = re.search(r"\\frac\s*\{", expr[idx:])
        if not match:
            break
        open_pos = idx + match.end() - 1
        num, after_num = _read_brace_group(expr, open_pos)
        den_pos = after_num
        while den_pos < len(expr) and expr[den_pos].isspace():
            den_pos += 1
        den, after_den = _read_brace_group(expr, den_pos)
        if num and den:
            yield num, den
            idx = after_den
        else:
            idx = idx + match.start() + 1


def _core_math_exprs(text: str) -> set[str]:
    """抽取题干/砖标题中的核心数学表达式并规范化（去空格、dfrac→frac、单字符花括号）。

    同时收集 \\frac{A}{B} 整体与分子/分母分量（如 x^2y、x^4+y^2），供精确重合加权。
    """
    source = str(text or "")
    segments = [next((g for g in m.groups() if g is not None), "")
                for m in MATH_SEGMENT_RE.finditer(source)]
    segments = [seg for seg in segments if seg]
    if not segments:
        segments = [source]
    out: set[str] = set()

    def add(expr: str) -> None:
        normalized = _normalize_math_expr(expr)
        if _meaningful_expr(normalized):
            out.add(normalized)
        for num, den in _iter_fraction_parts(normalized):
            frac = _normalize_math_expr("\\frac{" + num + "}{" + den + "}")
            if _meaningful_expr(frac):
                out.add(frac)
            for part in (num, den):
                piece = _normalize_math_expr(part)
                if _meaningful_expr(piece):
                    out.add(piece)

    for segment in segments:
        add(segment)
        for side in re.split(r"(?<![<>!\\])=(?!=)", segment):
            if side != segment:
                add(side)
    return out


def _is_multivar_text(text: str) -> bool:
    return bool(MULTIVAR_RE.search(str(text or "")))


def _is_multivar_brick(brick: dict) -> bool:
    hay = " ".join([str(brick.get("title") or ""),
                    str(brick.get("lecture_title") or ""),
                    " ".join(str(k) for k in brick.get("kp_hints") or [])])
    return _is_multivar_text(hay)


def _calculus_topic_bucket(text: str) -> str:
    for name, pattern in CALCULUS_BUCKET_RULES:
        if re.search(pattern, str(text or "")):
            return name
    return ""


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def _read_json(path: Path, default: Any) -> Any:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


def _grams(text: str, n: int = 2) -> set[str]:
    text = "".join(str(text or "").split()).casefold()
    return {text[i:i + n] for i in range(max(0, len(text) - n + 1))}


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


# ------------------------------------------------------------ 数据装载 ----
def _external_problem_lists(kp: dict):
    """KP 旁挂中所有 ``*_problems`` 外部题库列表（与 coding 模块同口径）。"""
    for key, value in kp.items():
        if isinstance(value, list) and str(key).endswith("_problems"):
            yield value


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
    from . import coding as coding_mod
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


def load_brick_index(bricks_dir: Path, index_path: Path) -> dict[str, list[dict]]:
    """lecture_date -> 该讲砖块列表（brick_id/title/kind/kp_hints）。"""
    index = _read_json(Path(index_path), {})
    by_date: dict[str, list[dict]] = {}
    for lecture in index.get("lectures") or []:
        date = str(lecture.get("date") or "")
        bricks_file = Path(bricks_dir) / str(lecture.get("bricks_file") or "")
        payload = _read_json(bricks_file, {})
        rows = [{
            "brick_id": str(brick.get("brick_id") or ""),
            "title": str(brick.get("title") or ""),
            "kind": str(brick.get("kind") or ""),
            "kp_hints": [str(k) for k in brick.get("kp_hints") or []],
            "lecture_title": str(lecture.get("title") or ""),
            "date": date,
        } for brick in payload.get("bricks") or []
            if isinstance(brick, dict)]
        if date and rows:
            by_date.setdefault(date, []).extend(rows)
    return by_date


def brick_candidates(problem: dict, by_date: dict[str, list[dict]],
                     all_bricks: list[dict]) -> list[dict]:
    """KP 名 → 关联讲次砖块 Top-3。

    防跨章撞号：① 剥离「定理 N/例题 N/反例 N/习题 N/Q N」编号后再匹配，
    题目/例题类砖（Q4、例 3、反例 2、习题 6…）一律按例题处理，不吃 theorem 加分；
    ② 一元题（章节桶属一元且题干无二元/多元/偏导/∂ 等词）排除多元讲次砖；
    ③ 名称无强命中时用去编号/去 LaTeX 题干 grams 对砖标题做文本回退；通用模板砖不入选；
    ④ 题干核心数学表达式（规范化后的 \\frac 整体与分子/分母如 x^2y、x^4+y^2）
    完全重合时额外加权；P2 无 KP 时用 note_anchor.lecture_date 限定本讲砖池。
    """
    kp_names = [kp["name"] for kp in problem.get("kps") or [] if kp.get("name")]
    dates = {kp.get("lecture_date") for kp in problem.get("kps") or []
             if kp.get("lecture_date")}
    if not dates:
        anchor_date = str((problem.get("note_anchor") or {})
                          .get("lecture_date") or "")
        if anchor_date:
            dates.add(anchor_date)
    pool: list[dict] = []
    for date in dates:
        pool.extend(by_date.get(date) or [])
    if not pool:
        pool = all_bricks
    title = str(problem.get("title") or "")
    stem = str(problem.get("stem_md") or problem.get("latex") or "")
    hay = title + " " + stem
    unary_only = (any(b in UNARY_BUCKETS for b in problem.get("buckets") or [])
                  and not _is_multivar_text(hay))
    cleaned = [_strip_brick_numbering(n) for n in kp_names]
    cleaned = [c for c in cleaned if c.strip()]
    title_tokens = _text_grams(title) | _text_grams(stem[:300])
    title_key = _title_key(title)
    title_key_stripped = _title_key(_strip_brick_numbering(title))
    problem_ex_nums = set(re.findall(r"(?:例题|例|反例)\s*(\d+)", title))
    problem_exprs = _core_math_exprs(hay)
    scored = []
    for brick in pool:
        if unary_only and _is_multivar_brick(brick):
            continue
        raw_title = str(brick.get("title") or "").strip()
        if GENERIC_BRICK_RE.match(raw_title):
            continue
        btitle = _strip_brick_numbering(raw_title)
        score = 0
        btitle_key = _title_key(raw_title)
        if title_key and btitle_key and (
                title_key == btitle_key or
                (len(title_key_stripped) >= 4
                 and title_key_stripped == _title_key(btitle))):
            score += 12
        if problem_ex_nums:
            brick_ex_nums = set(re.findall(
                r"(?:例题|例|反例)\s*(\d+)", raw_title))
            if problem_ex_nums & brick_ex_nums:
                score += 6
        if cleaned:
            for name in cleaned:
                if name in btitle:
                    score += 4
                elif len(_grams(name) & _grams(btitle)) >= 2:
                    score += 1
        if score == 0:
            overlap = len(title_tokens & _text_grams(btitle))
            if overlap >= 2:
                score = overlap
        expr_bonus = 0
        if problem_exprs:
            expr_hits = problem_exprs & _core_math_exprs(raw_title)
            frac_hits = [e for e in expr_hits if "\\frac" in e]
            other_hits = [e for e in expr_hits if "\\frac" not in e]
            if frac_hits:
                expr_bonus = 10 * min(len(frac_hits), 2) + sum(
                    5 if len(e) >= 5 else 3 for e in other_hits)
                expr_bonus = min(expr_bonus, 16)
            elif other_hits:
                # 仅分子/分母分量重合时给低权重，避免不同分式共用子式挤掉整式命中
                expr_bonus = min(sum(5 if len(e) >= 5 else 3
                                     for e in other_hits), 3)
        score += expr_bonus
        if score > 0:
            kind = str(brick.get("kind") or "")
            if PROBLEM_LIKE_RE.match(raw_title):
                score += 1
            elif kind in ("theorem", "definition"):
                score += 2
            elif kind == "example":
                score += 1
        scored.append((score, brick))
    scored.sort(key=lambda pair: -pair[0])
    seen, seen_titles, out = set(), set(), []
    for score, brick in scored:
        if score <= 0 or brick["brick_id"] in seen:
            continue
        brick_key = _title_key(brick.get("title") or "")
        if brick_key and brick_key in seen_titles:
            continue
        seen.add(brick["brick_id"])
        if brick_key:
            seen_titles.add(brick_key)
        out.append(brick)
        if len(out) >= 3:
            break
    return out


def _attach_candidates(queue: list[dict], by_date: dict[str, list[dict]],
                       all_bricks: list[dict]) -> None:
    known = {b["brick_id"]: b for b in all_bricks}
    for problem in queue:
        candidates = brick_candidates(problem, by_date, all_bricks)
        explicit = [known[b] for b in problem.get("brick_ids") or [] if b in known]
        merged = explicit[:3]
        for brick in candidates:
            if len(merged) >= 3:
                break
            if brick["brick_id"] not in {b["brick_id"] for b in merged}:
                merged.append(brick)
        problem["candidates"] = merged


def _compute_candidates(workspace: Any, slug: str, problem: dict,
                        by_date: dict[str, list[dict]] | None = None,
                        all_bricks: list[dict] | None = None) -> list[dict]:
    """显式锚点优先，其余用当前 brick_candidates 算法补足 Top-3。"""
    if by_date is None:
        paths = workspace.paths(slug)
        by_date = load_brick_index(paths["bricks_dir"], paths["bricks_index"])
    if all_bricks is None:
        all_bricks = [b for rows in by_date.values() for b in rows]
    known = {b["brick_id"]: b for b in all_bricks}
    merged = [known[b] for b in problem.get("brick_ids") or [] if b in known][:3]
    for brick in brick_candidates(problem, by_date, all_bricks):
        if len(merged) >= 3:
            break
        if brick["brick_id"] not in {b["brick_id"] for b in merged}:
            merged.append(brick)
    return merged


def _repair_session_candidates(workspace: Any, slug: str, session: dict
                               ) -> dict:
    """旧算法留下的候选砖与当前算法不一致时，仅刷新候选字段（保留进度/结果）。"""
    queue = session.get("queue") or []
    if not queue:
        return session
    paths = workspace.paths(slug)
    by_date = load_brick_index(paths["bricks_dir"], paths["bricks_index"])
    all_bricks = [b for rows in by_date.values() for b in rows]
    updates: dict[str, list[dict]] = {}
    for problem in queue:
        fresh = _compute_candidates(workspace, slug, problem, by_date, all_bricks)
        stored_ids = [str(b.get("brick_id") or "")
                      for b in problem.get("candidates") or []
                      if isinstance(b, dict)]
        if stored_ids != [str(b.get("brick_id") or "") for b in fresh]:
            updates[str(problem.get("problem_id") or "")] = fresh
    if not updates:
        return session
    captured: dict[str, Any] = {}

    def mutator(course_state: dict) -> None:
        sess = course_state.get("session")
        if not sess:
            return
        for row in sess.get("queue") or []:
            pid = str(row.get("problem_id") or "")
            if pid in updates:
                row["candidates"] = updates[pid]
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
def state_path(workspace: Any) -> Path:
    return Path(workspace.root) / STATE_REL


def _load_state(workspace: Any) -> dict[str, Any]:
    payload = _read_json(state_path(workspace), {})
    courses = payload.get("courses")
    return {
        "schema_version": str(payload.get("schema_version") or SCHEMA_VERSION),
        "updated_at": str(payload.get("updated_at") or ""),
        "courses": courses if isinstance(courses, dict) else {},
    }


def _update(workspace: Any, slug: str, mutator) -> dict[str, Any]:
    key = str(slug or "").strip()
    if not key:
        raise ValueError("缺少 course 参数。")
    path = state_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="drill-state", timeout=10.0):
        state = _load_state(workspace)
        course = state["courses"].setdefault(key, {})
        if not isinstance(course.get("history"), list):
            course["history"] = []
        if not isinstance(course.get("weak_book"), dict):
            course["weak_book"] = {}
        if not isinstance(course.get("ai_problems"), dict):
            course["ai_problems"] = {}
        if not isinstance(course.get("ai_solutions"), dict):
            course["ai_solutions"] = {}
        mutator(course)
        course["history"] = course["history"][-HISTORY_LIMIT:]
        _trim_weak_book(course)
        _trim_ai_solutions(course)
        state["schema_version"] = SCHEMA_VERSION
        state["updated_at"] = _stamp()
        atomic_write_json(path, state)
    return course


def _trim_weak_book(course: dict) -> None:
    weak = course.get("weak_book") or {}
    if len(weak) <= WEAK_BOOK_LIMIT:
        return
    resolved = sorted(
        (pid for pid, e in weak.items() if e.get("resolved")),
        key=lambda pid: str(weak[pid].get("last_at") or ""))
    for pid in resolved[:len(weak) - WEAK_BOOK_LIMIT]:
        weak.pop(pid, None)
    ai = course.get("ai_problems") or {}
    if len(ai) > AI_PROBLEM_LIMIT:
        linked = {v for e in weak.values() for v in e.get("variants") or []}
        droppable = sorted(
            (pid for pid in ai if pid not in linked),
            key=lambda pid: str((ai[pid].get("ai_meta") or {})
                                .get("generated_at") or ""))
        for pid in droppable[:len(ai) - AI_PROBLEM_LIMIT]:
            ai.pop(pid, None)


def _trim_ai_solutions(course: dict) -> None:
    sols = course.get("ai_solutions") or {}
    if len(sols) <= AI_SOLUTION_LIMIT:
        return
    ordered = sorted(
        sols, key=lambda pid: str((sols[pid] or {}).get("generated_at") or ""))
    for pid in ordered[:len(sols) - AI_SOLUTION_LIMIT]:
        sols.pop(pid, None)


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
    by_date = load_brick_index(paths["bricks_dir"], paths["bricks_index"])
    all_bricks = [b for rows in by_date.values() for b in rows]
    _attach_candidates(queue, by_date, all_bricks)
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
    from .bricks.library import BricksError, load_library
    course = _load_state(workspace)["courses"].get(str(slug or "")) or {}
    problem = _problem_by_id(workspace, slug, course, str(problem_id or ""))
    if not problem:
        raise ValueError("没有可回查的题目（先开始会话或指定 problem_id）。")
    paths = workspace.paths(slug)
    course_dir = workspace.course_dir(slug)
    candidates = _compute_candidates(workspace, slug, problem)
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
    return {
        "ok": True, "course": slug,
        "problem_id": str(problem.get("problem_id") or ""),
        "problem_title": str(problem.get("title") or ""),
        "source": str(problem.get("source") or ""),
        "bricks": bricks,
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


# ------------------------------------------------------------ AI 同构变式 ----
def _variant_prompt(problem: dict) -> str:
    kp_names = "、".join(str(kp.get("name") or "")
                         for kp in problem.get("kps") or [] if kp.get("name"))
    stem = str(problem.get("stem_md") or problem.get("latex") or "")
    answer = str(problem.get("answer_md") or "")
    hints = "\n".join(f"- {h}" for h in problem.get("hints") or [])
    return (
        "你是数学/编程题命题助手。请基于下面的原题，生成 1 道**同构变式题**用于错题复测：\n"
        "要求：考点与解法结构一致，但更换参数/函数/情境/数据规模；难度相当或略降；\n"
        "题干条件必须完整自洽，解答必须逐步严密可验证；不得照抄原题数字。\n"
        f"关联考点：{kp_names or '（见题干）'}\n"
        f"原题题干：\n{stem[:2400]}\n"
        f"原题提示：\n{hints[:800] or '（无）'}\n"
        f"原题解答：\n{answer[:2400] or '（无官方解答，请独立给出严密解答）'}\n\n"
        "只输出一个 JSON 对象（不要代码围栏、不要多余文字），字段：\n"
        '{"title":"变式题标题","stem_md":"题干（Markdown，数学用 $...$ 或 $$...$$）",'
        '"hints":["提示1","提示2","提示3"],"answer_md":"完整逐步解答",'
        '"difficulty":1或2或3,"kp_names":["考点名"],"change_summary":"改了哪些参数/情境"}'
    )


_LATEX_COMMANDS = frozenset("""
frac dfrac tfrac cfrac int iint iiint oint sum prod lim limsup liminf limits
alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi
pi rho sigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega
infty partial nabla sqrt vec hat bar tilde dot ddot overline underline widehat widetilde overrightarrow
mathbb mathrm mathbf mathit mathsf mathtt mathcal mathscr mathfrak text textrm textbf textit textsf
begin end left right middle big Big bigg Bigg bigl bigr biggl biggr langle rangle
cdot cdots ldots dots vdots ddots times div pm mp ast star circ bullet
le leq ge geq ne neq equiv approx cong sim simeq propto ll gg
subset supset subseteq supseteq in ni notin cup cap setminus emptyset varnothing
forall exists nexists neg land lor wedge vee
to rightarrow leftarrow Rightarrow Leftarrow leftrightarrow mapsto longrightarrow longleftarrow uparrow downarrow
sin cos tan cot sec csc arcsin arccos arctan sinh cosh tanh log ln lg exp min max sup inf det dim ker deg gcd
binom pmod bmod mod operatorname
pmatrix bmatrix Bmatrix vmatrix Vmatrix matrix smallmatrix cases aligned align split gather multline equation array
quad qquad hspace vspace phantom hphantom vphantom smash raisebox
color textcolor colorbox fbox boxed framebox label ref eqref cite footnote
not nmid nparallel prime degree angle triangle square blacksquare top bot perp parallel mid
overbrace underbrace colon mathbin mathrel mathord
""".split())


def _repair_json_escapes(text: str) -> str:
    """把 JSON 字符串里单反斜杠的 LaTeX 命令双写，使其可被 json.loads 解析。

    仅对已知 LaTeX 命令（\\frac/\\int/\\alpha/\\nabla/\\text 等）与非法 JSON 转义双写；
    保留合法 JSON 控制转义（\\n/\\t/\\uXXXX/\\\"/\\\\）原样，避免破坏换行与 Unicode。
    """
    out = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        j = i + 1
        if j < n and text[j] == "\\":
            out.append("\\\\")
            i = j + 1
            continue
        k = j
        while k < n and text[k].isalpha():
            k += 1
        word = text[j:k]
        if word:
            matched = any(word[:length] in _LATEX_COMMANDS
                          for length in range(len(word), 0, -1))
            if matched:
                out.append("\\\\" + word)
                i = k
                continue
            if text[j] in '"\\/bfnrtu':
                out.append("\\" + text[j])
                i = j + 1
                continue
            out.append("\\\\" + word)
            i = k
            continue
        if j < n and text[j] in '"\\/bfnrtu':
            out.append("\\" + text[j])
            i = j + 1
            continue
        if j < n:
            out.append("\\\\" + text[j])
            i = j + 1
            continue
        out.append("\\\\")
        i = j
    return "".join(out)


def _remove_trailing_commas(text: str) -> str:
    return re.sub(r",\s*([}\]])", r"\1", text)


def _parse_variant_json(reply: str) -> dict:
    text = str(reply or "").strip()
    text = re.sub(r"```(?:json|JSON)?", "", text)
    first, last = text.find("{"), text.rfind("}")
    candidates = []
    if first != -1 and last > first:
        candidates.append(text[first:last + 1])
    for cand in candidates:
        repaired = _repair_json_escapes(cand)
        for attempt in (repaired, _remove_trailing_commas(repaired), cand):
            try:
                obj = json.loads(attempt)
            except ValueError:
                continue
            if isinstance(obj, dict) and str(obj.get("stem_md") or "").strip():
                return obj
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char != "{":
            continue
        sub = text[index:]
        for attempt in (sub, _repair_json_escapes(sub)):
            try:
                obj, _end = decoder.raw_decode(attempt)
            except ValueError:
                continue
            if isinstance(obj, dict) and str(obj.get("stem_md") or "").strip():
                return obj
    raise ValueError("AI 回复中没有可解析的题目 JSON。")


def _variant_row(origin: dict, data: dict, *, backend: str,
                 imported: bool = False) -> dict:
    stem = str(data.get("stem_md") or data.get("stem_latex") or "").strip()
    if not stem:
        raise ValueError("变式题题干为空。")
    hints = [str(h).strip() for h in data.get("hints") or [] if str(h).strip()][:5]
    answer = str(data.get("answer_md") or "").strip()
    try:
        difficulty = max(1, min(int(data.get("difficulty") or 2), 3))
    except (TypeError, ValueError):
        difficulty = 2
    stamp = _stamp()
    pid = "ai-" + re.sub(r"[^A-Za-z0-9_-]", "", str(origin.get("problem_id") or "x"))[:24] \
        + "-" + datetime.now().strftime("%H%M%S")
    kp_names = [str(n) for n in data.get("kp_names") or [] if str(n).strip()]
    kps = list(origin.get("kps") or [])
    if kp_names:
        kps = [{"kp_id": "", "name": name, "scope": "",
                "lecture_date": (kps[0].get("lecture_date") if kps else "")}
               for name in kp_names[:3]]
    return {
        "problem_id": pid,
        "source": "ai_generated",
        "source_type": "ai_generated",
        "book_id": "",
        "buckets": list(origin.get("buckets") or []),
        "title": str(data.get("title") or "同构变式复测"),
        "stem_md": stem,
        "latex": "",
        "answer_md": answer,
        "hints": hints,
        "hint_count": len(hints),
        "brick_ids": list(origin.get("brick_ids") or []),
        "kps": kps,
        "tier": _difficulty_tier(difficulty),
        "difficulty": difficulty,
        "cross": False,
        "ai_meta": {
            "origin_problem_id": str(origin.get("problem_id") or ""),
            "generated_at": stamp,
            "backend": backend,
            "imported": bool(imported),
            "change_summary": str(data.get("change_summary") or "")[:300],
            "notice": AI_VERIFICATION_NOTICE,
        },
    }


def _link_variant(course: dict, session: dict | None, origin: dict,
                  row: dict) -> str:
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


def generate_variant(workspace: Any, slug: str, *, problem_id: str = "",
                     mode: str = "auto") -> dict[str, Any]:
    """用户主动触发的 AI 同构变式；绝不随页面加载自动调用。

    mode=auto：LLM 已启用则直调后端生成；未启用/失败降级为 prompt 复制。
    mode=prompt：只返回可复制的 Prompt 与导入槽位说明，不调用 LLM。
    """
    from src.common.llm import LLMError, client_for
    course = _load_state(workspace)["courses"].get(str(slug or "")) or {}
    origin = _problem_by_id(workspace, slug, course, str(problem_id or ""))
    if not origin:
        raise ValueError("没有可生成变式的原题（先开始会话或指定 problem_id）。")
    if str(origin.get("source") or "") == "ai_generated":
        raise ValueError("AI 变式题不能再生成变式（防止无限套娃）。")
    prompt = _variant_prompt(origin)
    mode = str(mode or "auto").strip().casefold()
    if mode == "prompt":
        return {"ok": True, "mode": "prompt", "prompt": prompt,
                "origin_problem_id": str(origin.get("problem_id") or ""),
                "notice": AI_VERIFICATION_NOTICE}
    client = client_for(workspace)
    if client is None:
        return {"ok": True, "mode": "prompt", "prompt": prompt,
                "origin_problem_id": str(origin.get("problem_id") or ""),
                "reason": "工作台 LLM 未启用，已降级为 Prompt 复制 + JSON 导入。",
                "notice": AI_VERIFICATION_NOTICE}
    system_base = "你只输出一个严格 JSON 对象，不输出任何解释或代码围栏。"
    system_strict = (system_base +
                     " JSON 字符串内的 LaTeX 反斜杠必须双写（例如 \\\\frac、\\\\int），"
                     "确保标准 json.loads 可直接解析；不要尾逗号。")
    data = None
    last_err: Exception | None = None
    for attempt, system in enumerate((system_base, system_strict)):
        try:
            reply = client.complete(prompt, system=system)
            data = _parse_variant_json(reply)
            break
        except (LLMError, OSError) as exc:
            last_err = exc
            break
        except ValueError as exc:
            last_err = exc
            if attempt == 0:
                continue
            break
    if data is None:
        return {"ok": True, "mode": "prompt", "prompt": prompt,
                "origin_problem_id": str(origin.get("problem_id") or ""),
                "reason": f"AI 生成失败（{last_err}），可复制 Prompt 手动生成后导入。",
                "notice": AI_VERIFICATION_NOTICE}
    backend = str(getattr(client, "mode", "") or "llm")
    row = _variant_row(origin, data, backend=backend)
    captured: dict[str, Any] = {}

    def mutator(course_state: dict) -> None:
        session = course_state.get("session")
        placement = _link_variant(course_state, session, origin, row)
        if session is not None:
            session["updated_at"] = _stamp()
        captured["placement"] = placement
        captured["session"] = session

    _update(workspace, slug, mutator)
    result = {"ok": True, "mode": "generated", "problem": row,
              "placement": captured.get("placement"),
              "notice": AI_VERIFICATION_NOTICE}
    if captured.get("session") is not None:
        result.update(session_view(captured["session"]))
    return result


def import_variant(workspace: Any, slug: str, *, origin_problem_id: str,
                   problem: dict) -> dict[str, Any]:
    """结构化 JSON 导入槽位：把外部生成的变式挂到原错题下复测。"""
    if not isinstance(problem, dict):
        raise ValueError("problem 必须是 JSON 对象。")
    course = _load_state(workspace)["courses"].get(str(slug or "")) or {}
    origin = _problem_by_id(workspace, slug, course,
                            str(origin_problem_id or ""))
    if not origin:
        raise ValueError("找不到原题（origin_problem_id 无效）。")
    row = _variant_row(origin, problem, backend="import", imported=True)
    captured: dict[str, Any] = {}

    def mutator(course_state: dict) -> None:
        session = course_state.get("session")
        placement = _link_variant(course_state, session, origin, row)
        if session is not None:
            session["updated_at"] = _stamp()
        captured["placement"] = placement
        captured["session"] = session

    _update(workspace, slug, mutator)
    result = {"ok": True, "mode": "imported", "problem": row,
              "placement": captured.get("placement"),
              "notice": AI_VERIFICATION_NOTICE}
    if captured.get("session") is not None:
        result.update(session_view(captured["session"]))
    return result

# ------------------------------------------------------------ AI 参考解答 ----
def _solution_prompt(problem: dict) -> str:
    kp_names = "、".join(str(kp.get("name") or "")
                         for kp in problem.get("kps") or [] if kp.get("name"))
    stem = str(problem.get("stem_md") or problem.get("latex") or "")
    hints = "\n".join(f"- {h}" for h in problem.get("hints") or [])
    return (
        "请为下面这道课程题目写出完整、逐步、严密的参考解答，供学生自检核对：\n"
        "要求：给出关键思路、完整推导步骤与最终答案；数学公式用 LaTeX（$...$ 或 $$...$$）；\n"
        "不要修改或编造题目条件；若题目本身缺条件，请明确指出。\n"
        f"题目标题：{problem.get('title') or '（无）'}\n"
        f"关联考点：{kp_names or '（见题干）'}\n"
        f"题干：\n{stem[:3000]}\n"
        f"已有渐进提示（可作线索，请补全为完整解答）：\n{hints[:1200] or '（无）'}\n\n"
        "只输出一个 JSON 对象（不要代码围栏、不要多余文字），字段：\n"
        '{"solution_md":"完整参考解答（Markdown + LaTeX）","answer_summary":"最终答案一句话"}'
    )


def _parse_solution_json(reply: str) -> str:
    text = str(reply or "").strip()
    text = re.sub(r"```(?:json|JSON)?", "", text)
    first, last = text.find("{"), text.rfind("}")
    candidates = []
    if first != -1 and last > first:
        candidates.append(text[first:last + 1])
    for cand in candidates:
        repaired = _repair_json_escapes(cand)
        for attempt in (repaired, _remove_trailing_commas(repaired), cand):
            try:
                obj = json.loads(attempt)
            except ValueError:
                continue
            if isinstance(obj, dict):
                sol = str(obj.get("solution_md") or obj.get("answer_md")
                          or obj.get("solution") or "").strip()
                if sol:
                    return sol
    stripped = text.strip()
    if len(stripped) >= 40 and not stripped.startswith("{"):
        return stripped
    raise ValueError("AI 回复中没有可解析的参考解答。")


def solution_view(workspace: Any, slug: str, problem_id: str = "") -> dict[str, Any]:
    course = _load_state(workspace)["courses"].get(str(slug or "")) or {}
    pid = str(problem_id or "").strip()
    entry = (course.get("ai_solutions") or {}).get(pid)
    return {"ok": True, "course": slug, "problem_id": pid,
            "solution": entry if isinstance(entry, dict) else None}


def generate_solution(workspace: Any, slug: str, *, problem_id: str = "",
                      mode: str = "auto") -> dict[str, Any]:
    """用户主动触发的 AI 完整解答（仅限无 answer_md 的题），缓存于 drill_state.ai_solutions。"""
    from src.common.llm import LLMError, client_for
    course = _load_state(workspace)["courses"].get(str(slug or "")) or {}
    problem = _problem_by_id(workspace, slug, course, str(problem_id or ""))
    if not problem:
        raise ValueError("没有可生成解答的题目（先开始会话或指定 problem_id）。")
    pid = str(problem.get("problem_id") or "")
    if str(problem.get("answer_md") or "").strip():
        raise ValueError("本题已有参考解答，无需 AI 补解。")
    prompt = _solution_prompt(problem)
    mode = str(mode or "auto").strip().casefold()
    if mode == "prompt":
        return {"ok": True, "mode": "prompt", "prompt": prompt,
                "problem_id": pid, "notice": AI_SOLUTION_NOTICE}
    client = client_for(workspace)
    if client is None:
        return {"ok": True, "mode": "prompt", "prompt": prompt,
                "problem_id": pid,
                "reason": "工作台 LLM 未启用，已降级为复制解题 Prompt。",
                "notice": AI_SOLUTION_NOTICE}
    system_base = "你只输出一个严格 JSON 对象，不输出任何解释或代码围栏。"
    system_strict = (system_base +
                     " JSON 字符串内的 LaTeX 反斜杠必须双写（例如 \\\\frac、\\\\int），"
                     "确保标准 json.loads 可直接解析；不要尾逗号。")
    solution = None
    last_err: Exception | None = None
    for attempt, system in enumerate((system_base, system_strict)):
        try:
            reply = client.complete(prompt, system=system)
            solution = _parse_solution_json(reply)
            break
        except (LLMError, OSError) as exc:
            last_err = exc
            break
        except ValueError as exc:
            last_err = exc
            if attempt == 0:
                continue
            break
    if solution is None:
        return {"ok": True, "mode": "prompt", "prompt": prompt,
                "problem_id": pid,
                "reason": f"AI 解答生成失败（{last_err}），可复制解题 Prompt 手动生成。",
                "notice": AI_SOLUTION_NOTICE}
    row = {
        "problem_id": pid,
        "title": str(problem.get("title") or "")[:80],
        "solution_md": solution,
        "generated_at": _stamp(),
        "backend": str(getattr(client, "mode", "") or "llm"),
        "notice": AI_SOLUTION_NOTICE,
    }

    def mutator(course_state: dict) -> None:
        course_state.setdefault("ai_solutions", {})[pid] = row

    _update(workspace, slug, mutator)
    return {"ok": True, "mode": "generated", "solution": row,
            "problem_id": pid, "notice": AI_SOLUTION_NOTICE}
