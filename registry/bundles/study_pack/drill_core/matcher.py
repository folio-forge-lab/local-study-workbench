# -*- coding: utf-8 -*-
"""题↔知识砖 / 题↔知识点匹配与置信度分级引擎。

三层评分（优先级从高到低）：
  1. 显式锚点：题目自带 ``brick_ids``（笔记锚点）与可选手动覆盖文件
     ``knowledge_map/problem_brick_overrides.json``，命中即 ``exact``；
  2. 方法签名：从题干/标题抽取数学方法词（泰勒/Peano、洛必达、中值定理、
     分部积分、变上限、隐函数、雅可比、Hessian、拉格朗日乘数、方向导数/梯度、
     曲线路径、正交对角化等），与砖标题/考点提示做签名匹配；题干未点名方法时
     适度从 ``answer_md`` 抽取；
  3. 题干特征：去掉编号与泛词后的加权词面重合 + 核心分式表达式整式重合
     （``\\frac{A}{B}`` 高权重，分子/分母分量低权重）。

置信度分级 ``exact | method | weak | none`` 随候选一起输出：``weak`` / ``none``
时前端回写下拉默认选中「仅记练习 / 不写砖」，避免低置信候选污染掌握度。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .store import read_json as _read_json

PROBLEM_BRICK_OVERRIDES_NAME = "problem_brick_overrides.json"
CONFIDENCE_LEVELS = ("exact", "method", "weak", "none")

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
    r"本讲对应|本讲核心|课程导览|知识地图|本章小结|Proof Strategy|证明思路|"
    r"本段目标|高频红线|边界条件|\d*[.．、]?\s*作业讲评)")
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

# 泛词：命中这些短语的 2-gram 只保留 0.25 低权重，不再压过方法签名与核心分式。
GENERIC_PHRASES = (
    "复合函数", "初等函数", "连续函数", "函数", "极限", "连续", "导数",
    "定义", "定理", "命题", "例题", "反例", "微分", "积分", "性质",
    "方法", "证明", "计算", "讨论", "已知", "满足", "下列", "求",
)
_GENERIC_RE = re.compile("|".join(sorted(GENERIC_PHRASES, key=len, reverse=True)))

METHOD_SIGNATURES = (
    ("taylor_peano", r"泰勒|Taylor|Peano|皮亚诺|麦克劳林|Maclaurin|余项"),
    ("lhopital", r"洛必达|L'?H[oô]pital|L'?Hospital|0/0|∞/∞"),
    ("mean_value",
     r"拉格朗日中值|柯西中值|罗尔中值|中值定理|微分中值|拉格朗日余项"),
    ("integration_by_parts", r"分部积分"),
    ("variable_upper_limit", r"变上限|变限积分|积分上限函数"),
    ("implicit_function", r"隐函数"),
    ("jacobian", r"雅可比|Jacobian"),
    ("hessian", r"Hessian|海塞|黑塞"),
    ("lagrange_multiplier", r"拉格朗日乘[数子]?"),
    ("directional_gradient", r"方向导数|梯度"),
    ("path_limit",
     r"曲线路径|路径判别|沿直线|沿曲线|不同路径|路径.{0,4}极限|"
     r"二元极限|二重极限"),
    ("orthogonal",
     r"正交对角化|正交变换|正交矩阵|实对称矩阵|相似对角化"),
    ("epsilon_delta", r"ε-δ|epsilon.?delta|量词顺序|极限的严格定义"),
    ("squeeze", r"夹逼"),
    ("continuity_composite",
     r"复合函数.{0,4}连续|初等函数.{0,4}连续|连续函数的复合|"
     r"初等函数.{0,8}连续性|连续性.{0,4}极限"),
    ("conjugate", r"共轭|有理化"),
    ("equiv_infinitesimal", r"等价无穷小"),
)
_METHOD_RES = tuple((name, re.compile(pattern, re.I))
                    for name, pattern in METHOD_SIGNATURES)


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


def _grams(text: str, n: int = 2) -> set[str]:
    text = "".join(str(text or "").split()).casefold()
    return {text[i:i + n] for i in range(max(0, len(text) - n + 1))}


def _generic_spans(text: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in _GENERIC_RE.finditer(text)]


def _weighted_terms(text: str) -> dict[str, float]:
    """去标点后的 2-gram 权重表：泛词区间 0.25，其余 1.0；停用词忽略。"""
    plain = _plain_match_text(text)
    spans = _generic_spans(plain)

    def in_generic(start: int, end: int) -> bool:
        return any(s < end and start < e for s, e in spans)

    out: dict[str, float] = {}
    for chunk in plain.split():
        for i in range(len(chunk) - 1):
            gram = chunk[i:i + 2]
            if gram in STOP_TEXT_TOKENS:
                continue
            weight = 0.25 if in_generic(i, i + 2) else 1.0
            out[gram] = max(out.get(gram, 0.0), weight)
    return out


def extract_methods(text: str) -> dict[str, bool]:
    source = str(text or "")
    return {name: True for name, regex in _METHOD_RES
            if regex.search(source)}


def _problem_text(problem: dict) -> str:
    return " ".join([str(problem.get("title") or ""),
                     str(problem.get("stem_md") or problem.get("latex") or "")])


def match_kps(problem: dict) -> dict[str, Any]:
    """题→知识点（KP）匹配：按加权词面 + 方法签名打分，最多保留 3 个高置信项。

    外部题库的反向索引常把 14+ 个弱相关 KP 挂到同一题上：这里按题干相关性
    排序并截断为 Top-3，其余全部放进 ``rest`` 供前端折叠；一元题排除/重罚
    多元 KP，避免「二元初等函数」挤占一元题顶部。
    """
    kps = [kp for kp in problem.get("kps") or []
           if isinstance(kp, dict) and str(kp.get("name") or "").strip()]
    if not kps:
        return {"chosen": [], "rest": [], "total": 0, "confidence": "none",
                "scores": []}
    hay = _problem_text(problem)
    answer = str(problem.get("answer_md") or "")
    pterms = _weighted_terms(hay)
    pterms_answer = _weighted_terms(answer)
    methods_hay = extract_methods(hay)
    methods_answer = extract_methods(answer)
    unary_only = not _is_multivar_text(hay)
    rows: list[tuple[float, str]] = []
    for kp in kps:
        name = str(kp.get("name") or "").strip()
        kterms = _weighted_terms(name)
        overlap = sum(min(w, pterms.get(gram, 0.0))
                      for gram, w in kterms.items())
        if overlap == 0:
            overlap = 0.5 * sum(min(w, pterms_answer.get(gram, 0.0))
                                for gram, w in kterms.items())
        kp_methods = extract_methods(name)
        method_bonus = sum(2.5 for m in kp_methods if m in methods_hay)
        if not methods_hay:
            method_bonus += sum(1.2 for m in kp_methods if m in methods_answer)
        penalty = -9.0 if (unary_only and _is_multivar_text(name)) else 0.0
        rows.append((overlap + method_bonus + penalty, name))
    rows.sort(key=lambda pair: -pair[0])
    top = [row for row in rows if row[0] >= 0.7][:3]
    chosen = [name for _score, name in top]
    chosen_set = set(chosen)
    rest = [name for _score, name in rows if name not in chosen_set]
    best = rows[0][0] if rows else 0.0
    confidence = "none" if not rows else (
        "method" if chosen and best >= 1.5 else "weak")
    return {"chosen": chosen, "rest": rest, "total": len(rows),
            "confidence": confidence,
            "scores": [(round(score, 2), name) for score, name in rows[:6]]}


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


def load_problem_overrides(knowledge_map_dir: Path) -> dict[str, list[str]]:
    """读取可选 ``problem_brick_overrides.json``（损坏/缺失返回空表）。

    兼容格式::

        {"overrides": {"<problem_id>": {"brick_ids": ["..."], "reason": "..."}}}
        {"overrides": {"<problem_id>": ["..."]}}
        {"<problem_id>": ["..."]}
    """
    payload = _read_json(
        Path(knowledge_map_dir) / PROBLEM_BRICK_OVERRIDES_NAME, {})
    if not isinstance(payload, dict):
        return {}
    raw = payload.get("overrides")
    if not isinstance(raw, dict):
        raw = payload
    out: dict[str, list[str]] = {}
    for pid, row in raw.items():
        if str(pid) in ("schema_version", "updated_at", "description"):
            continue
        ids_raw = row.get("brick_ids") if isinstance(row, dict) else row
        if not isinstance(ids_raw, list):
            continue
        ids = [str(item).strip() for item in ids_raw if str(item).strip()]
        if ids:
            out[str(pid)] = ids
    return out


def _match_problem_core(problem: dict, by_date: dict[str, list[dict]],
                        all_bricks: list[dict],
                        overrides: dict[str, list[str]] | None = None
                        ) -> dict[str, Any]:
    kp_names = [str(kp.get("name") or "")
                for kp in problem.get("kps") or [] if kp.get("name")]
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
    answer = str(problem.get("answer_md") or "")
    unary_only = (any(b in UNARY_BUCKETS for b in problem.get("buckets") or [])
                  and not _is_multivar_text(hay))
    problem_methods = extract_methods(hay)
    answer_methods = extract_methods(answer)
    if not problem_methods:
        methods = {name: 0.85 for name in answer_methods}
    else:
        methods = {name: 1.0 for name in problem_methods}
        for name in answer_methods:
            methods.setdefault(name, 0.65)
    cleaned = [_strip_brick_numbering(name).strip() for name in kp_names]
    cleaned = [name for name in cleaned if name]
    pterms = _weighted_terms(title)
    pterms.update(_weighted_terms(stem[:500]))
    title_key = _title_key(title)
    title_key_stripped = _title_key(_strip_brick_numbering(title))
    problem_ex_nums = set(re.findall(r"(?:例题|例|反例)\s*(\d+)", title))
    problem_exprs = _core_math_exprs(hay)

    known = {str(b.get("brick_id") or ""): b for b in all_bricks}
    explicit_ids: list[str] = []
    for bid in (overrides or {}).get(str(problem.get("problem_id") or ""), []):
        if bid not in explicit_ids:
            explicit_ids.append(bid)
    for bid in problem.get("brick_ids") or []:
        bid = str(bid)
        if bid and bid not in explicit_ids:
            explicit_ids.append(bid)
    explicit_bricks = [known[bid] for bid in explicit_ids if bid in known]

    scored: list[dict[str, Any]] = []
    for brick in pool:
        if unary_only and _is_multivar_brick(brick):
            continue
        raw_title = str(brick.get("title") or "").strip()
        if GENERIC_BRICK_RE.match(raw_title):
            continue
        btitle = _strip_brick_numbering(raw_title)
        score = 0.0
        reasons: set[str] = set()
        btitle_key = _title_key(raw_title)
        if title_key and btitle_key and (
                title_key == btitle_key or
                (len(title_key_stripped) >= 4
                 and title_key_stripped == _title_key(btitle))):
            score += 20.0
            reasons.add("exact_title")
        if problem_ex_nums:
            brick_ex_nums = set(re.findall(
                r"(?:例题|例|反例)\s*(\d+)", raw_title))
            if problem_ex_nums & brick_ex_nums:
                score += 4.0
                reasons.add("example_no")
        brick_hints = " ".join(str(k) for k in brick.get("kp_hints") or [])
        brick_methods = extract_methods(btitle + " " + brick_hints)
        for name, weight in methods.items():
            if name in brick_methods:
                score += 9.0 * weight
                reasons.add("method:" + name)
        if cleaned:
            kp_bonus = 0.0
            brick_grams = _grams(btitle)
            for name in cleaned:
                if len(name) >= 2 and name in btitle:
                    kp_bonus = max(kp_bonus, 5.0)
                else:
                    overlap = sum(1 for gram in _grams(name)
                                  if gram in brick_grams and gram not in STOP_TEXT_TOKENS)
                    if overlap >= 2:
                        kp_bonus = max(kp_bonus, min(3.0, 0.6 * overlap))
            if kp_bonus > 0:
                score += kp_bonus
                reasons.add("kp")
        bterms = _weighted_terms(btitle)
        feature_overlap = sum(min(w, bterms.get(gram, 0.0))
                              for gram, w in pterms.items())
        if feature_overlap >= 1.0:
            score += min(feature_overlap * 1.2, 7.0)
            reasons.add("feature")
        expr_bonus = 0.0
        if problem_exprs:
            hits = problem_exprs & _core_math_exprs(raw_title)
            frac_hits = [e for e in hits if "\\frac" in e]
            other_hits = [e for e in hits if "\\frac" not in e]
            if frac_hits:
                expr_bonus = min(
                    18 * min(len(frac_hits), 2)
                    + sum(5 if len(e) >= 5 else 3 for e in other_hits), 26)
                reasons.add("expr_frac")
            elif other_hits:
                # 仅分子/分母分量重合时给低权重，避免不同分式共用子式挤掉整式命中
                expr_bonus = min(sum(5 if len(e) >= 5 else 3
                                     for e in other_hits), 3)
                reasons.add("expr_part")
        score += expr_bonus
        if score > 0:
            if PROBLEM_LIKE_RE.match(raw_title):
                score += 1.0
            elif str(brick.get("kind") or "") in ("theorem", "definition"):
                score += 1.5
            elif str(brick.get("kind") or "") == "example":
                score += 0.8
        if score > 0 or brick in explicit_bricks:
            scored.append({"score": score, "brick": brick,
                           "reasons": sorted(reasons)})
    scored.sort(key=lambda row: -row["score"])

    seen: set[str] = set()
    seen_titles: set[str] = set()
    ranked: list[dict[str, Any]] = []
    for brick in explicit_bricks:
        bid = str(brick.get("brick_id") or "")
        if not bid or bid in seen:
            continue
        key = _title_key(brick.get("title") or "")
        if key and key in seen_titles and bid not in {
                str(b.get("brick_id") or "") for b in explicit_bricks}:
            continue
        seen.add(bid)
        if key:
            seen_titles.add(key)
        ranked.append({"score": 100.0, "brick": brick,
                       "reasons": ["explicit_anchor"]})
    for row in scored:
        brick = row["brick"]
        bid = str(brick.get("brick_id") or "")
        if bid in seen or row["score"] <= 0:
            continue
        key = _title_key(brick.get("title") or "")
        if key and key in seen_titles:
            continue
        seen.add(bid)
        if key:
            seen_titles.add(key)
        ranked.append(row)
        if len(ranked) >= 3:
            break
    ranked = ranked[:3]
    if not ranked:
        confidence = "none"
    elif explicit_bricks:
        confidence = "exact"
    else:
        top_reasons = set(ranked[0]["reasons"])
        top_score = ranked[0]["score"]
        if "exact_title" in top_reasons:
            confidence = "exact"
        else:
            strong = any(reason.startswith("method:") or
                         reason in ("exact_title", "expr_frac")
                         for reason in top_reasons)
            medium = "kp" in top_reasons or "feature" in top_reasons
            if strong or (medium and top_score >= 9) or top_score >= 16:
                confidence = "method"
            else:
                confidence = "weak"
    return {
        "candidates": [row["brick"] for row in ranked],
        "confidence": confidence,
        "scores": [
            {"brick_id": str(row["brick"].get("brick_id") or ""),
             "score": round(float(row["score"]), 2),
             "reasons": list(row["reasons"])}
            for row in ranked
        ],
    }


def match_problem(problem: dict, by_date: dict[str, list[dict]],
                  all_bricks: list[dict],
                  overrides: dict[str, list[str]] | None = None
                  ) -> dict[str, Any]:
    info = _match_problem_core(problem, by_date, all_bricks, overrides)
    info["kp_matches"] = match_kps(problem)
    return info


def brick_candidates(problem: dict, by_date: dict[str, list[dict]],
                     all_bricks: list[dict],
                     overrides: dict[str, list[str]] | None = None
                     ) -> list[dict]:
    """KP 名 / 方法签名 / 核心表达式 → 关联讲次砖块 Top-3（兼容历史签名）。"""
    return match_problem(problem, by_date, all_bricks, overrides)["candidates"]
