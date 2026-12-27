# -*- coding: utf-8 -*-
"""AI 异步任务队列 + Markdown 分段协议 + 缓存与取消。

协议（``drill.solution`` / ``drill.variant`` / ``drill.reformat``）：
只允许极短元信息用 JSON，正文全部为 Markdown 分段标记，避免把整段 LaTeX
塞进单行 JSON 导致转义损坏：

    <<<STEM>>> ... <<<HINTS>>> ... <<<SOLUTION>>> ...
    <<<SELF_CHECK>>> ... <<<META_JSON>>> {"answer_summary": "..."}

异步任务：POST 触发立即返回 job_id（同题同 kind in-flight 去重），前端轮询
``GET /api/drill/job?id=``，支持取消（``POST /api/drill/job/cancel``）。
传输错误/超时/解析校验失败均不重试（maxAttempts=1），解析失败降级为复制 Prompt。
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from . import matcher, session as session_mod, store

AI_REFERENCE_LABEL = "AI 参考 · 需核验"
AI_VERIFICATION_NOTICE = (
    "AI 参考 · 需核验：AI 生成题（ai_generated），需核验条件与解答严密性，"
    "不得当作真题。")
AI_SOLUTION_NOTICE = "AI 参考 · 需核验：AI 生成参考解答，需自行核验。"
AI_SOLUTION_LIMIT = store.AI_SOLUTION_LIMIT
PROTOCOL_VERSION = "markdown-sections-v2"
SECTION_NAMES = ("STEM", "HINTS", "SOLUTION", "SELF_CHECK", "META_JSON")
REQUIRED_VARIANT_SECTIONS = ("STEM", "SOLUTION", "SELF_CHECK", "META_JSON")
REQUIRED_SOLUTION_SECTIONS = ("SOLUTION", "SELF_CHECK", "META_JSON")
MARKER_RE = re.compile(r"^[ \t]*<<<[ \t]*([A-Z_]+)[ \t]*>>>[ \t]*$", re.M)
SYSTEM_PROMPT = (
    "你只输出严格按 <<<...>>> 分段标记组织的 Markdown 协议内容；不要代码围栏，"
    "不要在分段标记之外输出解释文字。<<<META_JSON>>> 段内只输出一个很短的单行 "
    "JSON 对象，不要在其中放正文或 LaTeX。")

_VARIANT_PROTOCOL_SPEC = """输出格式（必须严格按以下 Markdown 分段标记输出，标记必须独占一行；
不要代码围栏，不要输出整段 JSON）：
<<<STEM>>>
变式题题干（Markdown；数学公式用 $...$ 或 $$...$$）
<<<HINTS>>>
- 提示 1
- 提示 2
- 提示 3
<<<SOLUTION>>>
完整逐步解答（Markdown）
<<<SELF_CHECK>>>
显式验算：代特殊值、核边界与符号，确认结论与解答一致
<<<META_JSON>>>
{"title":"变式题标题","difficulty":2,"kp_names":["考点名"],"change_summary":"改了哪些参数/情境","answer_summary":"最终答案一句话"}

排版与严密性硬性要求：
1. 多行推导与独立公式一律使用 $$...$$ 块级公式；多行对齐用 \\begin{aligned}...\\end{aligned}。
2. 严禁满屏内联斜杠（例如 a/[2(n-1)!]）；分式一律写成 \\frac{...}{...} 或 \\dfrac{...}{...}。
3. 必须显式写出前提条件（例如 $n\\ge 1$、分母非零、等价替换/余项条件、可导/连续条件）。
4. <<<SELF_CHECK>>> 段必须做显式验算（代特殊值、核边界与符号），不得写"略"或"显然成立"。
5. 若最终结论要用 \\boxed{...}，必须单独放在独立 $$...$$ 公式块中，不要紧贴中文文字。
"""

_SOLUTION_PROTOCOL_SPEC = """输出格式（必须严格按以下 Markdown 分段标记输出，标记必须独占一行；
不要代码围栏，不要输出整段 JSON）：
<<<SOLUTION>>>
完整逐步参考解答（Markdown）
<<<SELF_CHECK>>>
显式验算：代特殊值、核边界与符号，确认结论与解答一致
<<<META_JSON>>>
{"answer_summary":"最终答案一句话","preconditions":["显式前提条件"]}

排版与严密性硬性要求：
1. 多行推导与独立公式一律使用 $$...$$ 块级公式；多行对齐用 \\begin{aligned}...\\end{aligned}。
2. 严禁满屏内联斜杠（例如 a/[2(n-1)!]）；分式一律写成 \\frac{...}{...} 或 \\dfrac{...}{...}。
3. 必须显式写出前提条件（例如 $n\\ge 1$、分母非零、等价替换/余项条件、可导/连续条件）。
4. <<<SELF_CHECK>>> 段必须做显式验算（代特殊值、核边界与符号），不得写"略"或"显然成立"。
5. 若最终结论要用 \\boxed{...}，必须单独放在独立 $$...$$ 公式块中，不要紧贴中文文字。
"""


class ProtocolError(ValueError):
    """AI 输出不符合 Markdown 分段协议或校验失败。"""


# ------------------------------------------------------------ 旧 JSON 兼容 ----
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
    """把 JSON 字符串里单反斜杠的 LaTeX 命令双写，使其可被 json.loads 解析。"""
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


def _parse_json_object(text: str, *, error: str) -> dict:
    raw = str(text or "").strip()
    raw = re.sub(r"^```(?:json|JSON)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
    first, last = raw.find("{"), raw.rfind("}")
    if first != -1 and last > first:
        raw = raw[first:last + 1]
    for attempt in (raw, _repair_json_escapes(raw),
                    _remove_trailing_commas(_repair_json_escapes(raw))):
        try:
            obj = json.loads(attempt)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    raise ProtocolError(error)


def _parse_variant_json(reply: str) -> dict:
    """历史单行 JSON 变式解析（仅用于旧缓存/手动 JSON 导入兼容）。"""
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
            if isinstance(obj, dict) and (
                    str(obj.get("stem_md") or "").strip()
                    or str(obj.get("stem_latex") or "").strip()):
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
            if isinstance(obj, dict) and (
                    str(obj.get("stem_md") or "").strip()
                    or str(obj.get("stem_latex") or "").strip()):
                return obj
    raise ValueError("AI 回复中没有可解析的题目 JSON。")


def _parse_solution_json(reply: str) -> str:
    """历史单行 JSON 参考解答解析（兼容旧缓存/旧测试）。"""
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


# ------------------------------------------------------------ Markdown 协议 ----
def parse_sections(reply: str) -> dict[str, str]:
    """按独占一行的 ``<<<NAME>>>`` 分段标记切分回复。"""
    text = str(reply or "").replace("\r\n", "\n").replace("\r", "\n")
    matches = list(MARKER_RE.finditer(text))
    if not matches:
        raise ProtocolError("未找到 <<<...>>> 分段标记（要求 Markdown 分段协议输出）")
    sections: dict[str, str] = {}
    for index, match in enumerate(matches):
        name = match.group(1).strip().upper()
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections[name] = text[start:end].strip()
    return sections


def _dollar_balance_issues(text: str) -> str:
    """检查 $/$$ 与 \\( \\) / \\[ \\] 定界符是否成对；返回问题描述或空串。"""
    cleaned = re.sub(r"```.*?```", "", str(text or ""), flags=re.S)
    tokens: list[str] = []
    i, n = 0, len(cleaned)
    while i < n:
        ch = cleaned[i]
        if ch == "\\":
            nxt = cleaned[i + 1] if i + 1 < n else ""
            if nxt in "()[]":
                tokens.append("\\" + nxt)
            i += 2
            continue
        if ch == "$":
            if i + 1 < n and cleaned[i + 1] == "$":
                tokens.append("$$")
                i += 2
            else:
                tokens.append("$")
                i += 1
            continue
        i += 1
    if tokens.count("$$") % 2:
        return "块级公式定界符 $$ 不成对"
    if tokens.count("$") % 2:
        return "行内公式定界符 $ 不成对"
    if tokens.count("\\(") != tokens.count("\\)"):
        return "行内公式定界符 \\( \\) 不成对"
    if tokens.count("\\[") != tokens.count("\\]"):
        return "块级公式定界符 \\[ \\] 不成对"
    return ""


def _parse_hints(raw: str) -> list[str]:
    text = str(raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            data = json.loads(_repair_json_escapes(text))
        except ValueError:
            data = None
        if isinstance(data, list):
            return [str(item).strip() for item in data if str(item).strip()][:5]
    hints: list[str] = []
    for line in text.splitlines():
        item = re.sub(r"^\s*(?:[-*•]|\d+[.、)])\s*", "", line).strip()
        if not item or item in ("（无）", "(无)", "无"):
            continue
        hints.append(item)
    if not hints and len(text) <= 300 and not text.startswith("{"):
        hints.append(text)
    return hints[:5]


def _require_sections(sections: dict[str, str], required: tuple[str, ...],
                      labels: dict[str, str]) -> None:
    for key in required:
        if not str(sections.get(key) or "").strip():
            raise ProtocolError(f"缺少关键段 <<<{key}>>>（{labels.get(key, key)}）")


def _validate_protocol_text(sections: dict[str, str],
                            required: tuple[str, ...],
                            labels: dict[str, str]) -> None:
    _require_sections(sections, required, labels)
    for key in ("STEM", "HINTS", "SOLUTION", "SELF_CHECK"):
        body = sections.get(key)
        if not body:
            continue
        issue = _dollar_balance_issues(body)
        if issue:
            raise ProtocolError(f"<<<{key}>>> 中{issue}")


def _normalize_meta(meta: dict, *, variant: bool) -> dict[str, Any]:
    if not isinstance(meta, dict):
        raise ProtocolError("META_JSON 不是 JSON 对象")
    title = str(meta.get("title") or "").strip()
    answer_summary = str(meta.get("answer_summary") or "").strip()
    if variant and not title:
        raise ProtocolError("META_JSON.title 为空")
    if not answer_summary:
        raise ProtocolError("结论为空（META_JSON.answer_summary 缺失）")
    try:
        difficulty = max(1, min(int(meta.get("difficulty") or 2), 3))
    except (TypeError, ValueError):
        difficulty = 2
    kp_names_raw = meta.get("kp_names")
    kp_names = [str(item).strip() for item in kp_names_raw or []
                if str(item).strip()] if isinstance(kp_names_raw, list) else []
    return {
        "title": title,
        "difficulty": difficulty,
        "kp_names": kp_names[:5],
        "change_summary": str(meta.get("change_summary") or "").strip()[:300],
        "answer_summary": answer_summary[:400],
        "preconditions": [str(x) for x in meta.get("preconditions") or []
                          if str(x).strip()][:6]
        if isinstance(meta.get("preconditions"), list) else [],
    }


def parse_variant_protocol(reply: str) -> dict[str, Any]:
    sections = parse_sections(reply)
    labels = {"STEM": "题干", "HINTS": "提示", "SOLUTION": "解答",
              "SELF_CHECK": "自检验算", "META_JSON": "元信息"}
    _validate_protocol_text(sections, REQUIRED_VARIANT_SECTIONS, labels)
    if not sections.get("META_JSON"):
        raise ProtocolError("缺少关键段 <<<META_JSON>>>（元信息）")
    meta = _normalize_meta(
        _parse_json_object(sections["META_JSON"],
                           error="META_JSON 不是合法短 JSON 对象"),
        variant=True)
    return {
        "stem_md": sections["STEM"],
        "hints": _parse_hints(sections.get("HINTS", "")),
        "answer_md": sections["SOLUTION"],
        "self_check": sections["SELF_CHECK"],
        "meta": meta,
        "title": meta["title"],
        "difficulty": meta["difficulty"],
        "kp_names": meta["kp_names"],
        "change_summary": meta["change_summary"],
        "answer_summary": meta["answer_summary"],
        "protocol_version": PROTOCOL_VERSION,
        "sections": {
            "stem": sections["STEM"],
            "hints": sections.get("HINTS", ""),
            "solution": sections["SOLUTION"],
            "self_check": sections["SELF_CHECK"],
        },
    }


def parse_solution_protocol(reply: str) -> dict[str, Any]:
    sections = parse_sections(reply)
    labels = {"SOLUTION": "参考解答", "SELF_CHECK": "自检验算",
              "META_JSON": "元信息"}
    _validate_protocol_text(sections, REQUIRED_SOLUTION_SECTIONS, labels)
    if not sections.get("META_JSON"):
        raise ProtocolError("缺少关键段 <<<META_JSON>>>（元信息）")
    meta = _normalize_meta(
        _parse_json_object(sections["META_JSON"],
                           error="META_JSON 不是合法短 JSON 对象"),
        variant=False)
    return {
        "solution_md": sections["SOLUTION"],
        "self_check": sections["SELF_CHECK"],
        "answer_summary": meta["answer_summary"],
        "meta": meta,
        "protocol_version": PROTOCOL_VERSION,
        "sections": {
            "solution": sections["SOLUTION"],
            "self_check": sections["SELF_CHECK"],
        },
    }


# ------------------------------------------------------------ Prompt ----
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
        + _VARIANT_PROTOCOL_SPEC
    )


def _solution_prompt(problem: dict) -> str:
    kp_names = "、".join(str(kp.get("name") or "")
                         for kp in problem.get("kps") or [] if kp.get("name"))
    stem = str(problem.get("stem_md") or problem.get("latex") or "")
    hints = "\n".join(f"- {h}" for h in problem.get("hints") or [])
    return (
        "请为下面这道课程题目写出完整、逐步、严密的参考解答，供学生自检核对：\n"
        "要求：给出关键思路、完整推导步骤与最终答案；不要修改或编造题目条件；"
        "若题目本身缺条件，请明确指出。\n"
        f"题目标题：{problem.get('title') or '（无）'}\n"
        f"关联考点：{kp_names or '（见题干）'}\n"
        f"题干：\n{stem[:3000]}\n"
        f"已有渐进提示（可作线索，请补全为完整解答）：\n{hints[:1200] or '（无）'}\n\n"
        + _SOLUTION_PROTOCOL_SPEC
    )


def _reformat_prompt(problem: dict) -> str:
    kp_names = "、".join(str(kp.get("name") or "")
                         for kp in problem.get("kps") or [] if kp.get("name"))
    stem = str(problem.get("stem_md") or problem.get("latex") or "")
    answer = str(problem.get("answer_md") or "")
    return (
        "下面是一道课程题目的原始解析（可能是二手重排推导，排版粗糙或跳步）。\n"
        "请在不改变题目条件、不编造结论的前提下，把它重排并补全为严密、清晰、"
        "分步的参考解答；补全跳步、显式写出前提条件与等价/余项条件；若原解析有笔误，"
        "请明确指出并给出修正。\n"
        f"题目标题：{problem.get('title') or '（无）'}\n"
        f"关联考点：{kp_names or '（见题干）'}\n"
        f"题干：\n{stem[:3000]}\n"
        f"原始解析：\n{answer[:3200]}\n\n"
        + _SOLUTION_PROTOCOL_SPEC
    )


# ------------------------------------------------------------ 行构造与持久化 ----
def _variant_row(origin: dict, data: dict, *, backend: str,
                 imported: bool = False) -> dict:
    stem = str(data.get("stem_md") or data.get("stem_latex") or "").strip()
    if not stem:
        raise ValueError("变式题题干为空。")
    hints_raw = data.get("hints")
    if isinstance(hints_raw, str):
        hints = _parse_hints(hints_raw)
    else:
        hints = [str(h).strip() for h in hints_raw or [] if str(h).strip()][:5]
    answer = str(data.get("answer_md") or data.get("solution_md") or "").strip()
    self_check = str(data.get("self_check") or "").strip()
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    try:
        difficulty = max(1, min(int(data.get("difficulty")
                                    or meta.get("difficulty") or 2), 3))
    except (TypeError, ValueError):
        difficulty = 2
    stamp = store.stamp()
    origin_id = str(origin.get("problem_id") or "x")
    clean_origin = re.sub(r"[^A-Za-z0-9_-]", "", origin_id)[:24] or "x"
    pid = (f"ai-{clean_origin}-{datetime.now().strftime('%H%M%S')}"
           f"-{uuid.uuid4().hex[:4]}")
    kp_names_raw = data.get("kp_names") or meta.get("kp_names") or []
    kp_names = [str(n).strip() for n in kp_names_raw if str(n).strip()] \
        if isinstance(kp_names_raw, list) else []
    kps = list(origin.get("kps") or [])
    if kp_names:
        kps = [{"kp_id": "", "name": name, "scope": "",
                "lecture_date": (kps[0].get("lecture_date") if kps else "")}
               for name in kp_names[:3]]
    protocol_version = str(data.get("protocol_version") or PROTOCOL_VERSION)
    answer_summary = str(data.get("answer_summary")
                         or meta.get("answer_summary") or "").strip()
    change_summary = str(data.get("change_summary")
                         or meta.get("change_summary") or "").strip()[:300]
    sections = data.get("sections") if isinstance(data.get("sections"), dict) else {}
    if not sections:
        sections = {"stem": stem, "solution": answer,
                    "self_check": self_check}
    return {
        "problem_id": pid,
        "source": "ai_generated",
        "source_type": "ai_generated",
        "book_id": "",
        "buckets": list(origin.get("buckets") or []),
        "title": str(data.get("title") or meta.get("title") or "同构变式复测"),
        "stem_md": stem,
        "latex": "",
        "answer_md": answer,
        "self_check": self_check,
        "answer_summary": answer_summary,
        "sections": sections,
        "protocol_version": protocol_version,
        "hints": hints,
        "hint_count": len(hints),
        "brick_ids": list(origin.get("brick_ids") or []),
        "kps": kps,
        "tier": sources_tier(difficulty),
        "difficulty": difficulty,
        "cross": False,
        "ai_meta": {
            "origin_problem_id": origin_id,
            "generated_at": stamp,
            "backend": backend,
            "imported": bool(imported),
            "change_summary": change_summary,
            "answer_summary": answer_summary,
            "protocol": protocol_version,
            "notice": AI_VERIFICATION_NOTICE,
        },
        "match_confidence": "none",
        "candidates": [],
        "kp_matches": {"chosen": [], "rest": [], "total": 0,
                       "confidence": "none", "scores": []},
    }


def sources_tier(difficulty: Any) -> str:
    try:
        level = int(difficulty)
    except (TypeError, ValueError):
        level = 2
    return {1: "easy", 2: "mid"}.get(level, "hard")


def _solution_row(problem: dict, data: dict, *, backend: str) -> dict:
    pid = str(problem.get("problem_id") or "")
    return {
        "problem_id": pid,
        "title": str(problem.get("title") or "")[:80],
        "solution_md": str(data.get("solution_md") or "").strip(),
        "self_check": str(data.get("self_check") or "").strip(),
        "answer_summary": str(data.get("answer_summary") or "").strip(),
        "sections": data.get("sections") or {},
        "protocol_version": str(data.get("protocol_version") or PROTOCOL_VERSION),
        "generated_at": store.stamp(),
        "backend": backend,
        "notice": AI_SOLUTION_NOTICE,
    }


def _reformat_row(problem: dict, data: dict, *, backend: str) -> dict:
    pid = str(problem.get("problem_id") or "")
    return {
        "problem_id": pid,
        "title": str(problem.get("title") or "")[:80],
        "solution_md": str(data.get("solution_md") or "").strip(),
        "self_check": str(data.get("self_check") or "").strip(),
        "answer_summary": str(data.get("answer_summary") or "").strip(),
        "sections": data.get("sections") or {},
        "protocol_version": str(data.get("protocol_version") or PROTOCOL_VERSION),
        "generated_at": store.stamp(),
        "backend": backend,
        "notice": AI_SOLUTION_NOTICE,
    }


def _persist_variant(workspace: Any, slug: str, origin: dict, row: dict,
                     *, mode: str = "generated") -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def mutator(course_state: dict) -> None:
        session = course_state.get("session")
        placement = session_mod.link_variant(course_state, session, origin, row)
        if session is not None:
            session["updated_at"] = store.stamp()
        captured["placement"] = placement
        captured["session"] = session

    store.update_state(workspace, slug, mutator)
    result = {"ok": True, "mode": mode, "problem": row,
              "placement": captured.get("placement"),
              "notice": AI_VERIFICATION_NOTICE}
    session = captured.get("session")
    if session is not None:
        result.update(session_mod.session_view(session))
        ids = [str(q.get("problem_id") or "")
               for q in session.get("queue") or []]
        result["variant_index"] = (ids.index(str(row["problem_id"]))
                                   if str(row["problem_id"]) in ids else None)
    return result


def _persist_solution(workspace: Any, slug: str, problem: dict,
                      row: dict) -> dict[str, Any]:
    pid = str(problem.get("problem_id") or "")

    def mutator(course_state: dict) -> None:
        course_state.setdefault("ai_solutions", {})[pid] = row

    store.update_state(workspace, slug, mutator)
    return {"ok": True, "mode": "generated", "solution": row,
            "problem_id": pid, "notice": AI_SOLUTION_NOTICE}


def _persist_reformat(workspace: Any, slug: str, problem: dict,
                      row: dict) -> dict[str, Any]:
    pid = str(problem.get("problem_id") or "")

    def mutator(course_state: dict) -> None:
        course_state.setdefault("ai_reformats", {})[pid] = row

    store.update_state(workspace, slug, mutator)
    return {"ok": True, "mode": "generated", "reformat": row,
            "solution": row, "problem_id": pid, "notice": AI_SOLUTION_NOTICE}


def solution_view(workspace: Any, slug: str, problem_id: str = ""
                  ) -> dict[str, Any]:
    course = store.load_state(workspace)["courses"].get(str(slug or "")) or {}
    pid = str(problem_id or "").strip()
    entry = (course.get("ai_solutions") or {}).get(pid)
    reformat = (course.get("ai_reformats") or {}).get(pid)
    return {"ok": True, "course": slug, "problem_id": pid,
            "solution": entry if isinstance(entry, dict) else None,
            "reformat": reformat if isinstance(reformat, dict) else None}


# ------------------------------------------------------------ 同步兼容入口 ----
def _resolve_problem(workspace: Any, slug: str, problem_id: str,
                     *, kind: str) -> tuple[dict, dict]:
    course = store.load_state(workspace)["courses"].get(str(slug or "")) or {}
    problem = session_mod._problem_by_id(workspace, slug, course,
                                         str(problem_id or ""))
    if not problem:
        if kind == "variant":
            raise ValueError("没有可生成变式的原题（先开始会话或指定 problem_id）。")
        if kind == "solution":
            raise ValueError("没有可生成解答的题目（先开始会话或指定 problem_id）。")
        raise ValueError("没有可重排解析的题目（先开始会话或指定 problem_id）。")
    if kind == "variant" and str(problem.get("source") or "") == "ai_generated":
        raise ValueError("AI 变式题不能再生成变式（防止无限套娃）。")
    if kind == "solution" and str(problem.get("answer_md") or "").strip():
        raise ValueError("本题已有参考解答，无需 AI 补解。")
    if kind == "reformat" and not str(problem.get("answer_md") or "").strip():
        raise ValueError("本题没有原始解析，无需 AI 重排。")
    return course, problem


def _prompt_for(kind: str, problem: dict) -> tuple[str, str, str]:
    if kind == "variant":
        return _variant_prompt(problem), SYSTEM_PROMPT, AI_VERIFICATION_NOTICE
    if kind == "solution":
        return _solution_prompt(problem), SYSTEM_PROMPT, AI_SOLUTION_NOTICE
    return _reformat_prompt(problem), SYSTEM_PROMPT, AI_SOLUTION_NOTICE


def _complete_once(workspace: Any, prompt: str, system: str
                   ) -> tuple[str | None, str, str]:
    """单次 LLM 调用（maxAttempts=1，传输错误/超时绝不静默重试）。"""
    from src.common.llm import LLMError, client_for
    client = client_for(workspace)
    if client is None:
        return None, "", "工作台 LLM 未启用，已降级为复制 Prompt。"
    try:
        reply = client.complete(prompt, system=system)
    except (LLMError, OSError) as exc:
        return None, "", f"AI 生成失败（{exc}），可复制 Prompt 手动生成。"
    except Exception as exc:  # noqa: BLE001 - 外部回调异常一律降级为 Prompt
        return None, "", f"AI 生成失败（{exc}），可复制 Prompt 手动生成。"
    return str(reply or ""), str(getattr(client, "mode", "") or "llm"), ""


def _prompt_only(reason: str, prompt: str, **extra: Any) -> dict[str, Any]:
    payload = {"ok": True, "mode": "prompt", "prompt": prompt,
               "reason": reason, "notice": AI_VERIFICATION_NOTICE}
    payload.update(extra)
    return payload


def generate_variant(workspace: Any, slug: str, *, problem_id: str = "",
                     mode: str = "auto") -> dict[str, Any]:
    """同步生成（保留给 CLI/单元测试；前端走 submit_job 异步队列）。"""
    _course, origin = _resolve_problem(workspace, slug, problem_id,
                                       kind="variant")
    prompt, system, _notice = _prompt_for("variant", origin)
    origin_id = str(origin.get("problem_id") or "")
    mode = str(mode or "auto").strip().casefold()
    if mode == "prompt":
        return {"ok": True, "mode": "prompt", "prompt": prompt,
                "origin_problem_id": origin_id,
                "notice": AI_VERIFICATION_NOTICE}
    reply, backend, reason = _complete_once(workspace, prompt, system)
    if reply is None:
        return _prompt_only(reason, prompt, origin_problem_id=origin_id)
    try:
        data = parse_variant_protocol(reply)
        row = _variant_row(origin, data, backend=backend)
    except (ProtocolError, ValueError) as exc:
        return _prompt_only(f"AI 输出校验失败（{exc}），已降级为复制 Prompt。",
                            prompt, origin_problem_id=origin_id)
    return _persist_variant(workspace, slug, origin, row)


def generate_solution(workspace: Any, slug: str, *, problem_id: str = "",
                      mode: str = "auto") -> dict[str, Any]:
    _course, problem = _resolve_problem(workspace, slug, problem_id,
                                        kind="solution")
    prompt, system, notice = _prompt_for("solution", problem)
    pid = str(problem.get("problem_id") or "")
    mode = str(mode or "auto").strip().casefold()
    if mode == "prompt":
        return {"ok": True, "mode": "prompt", "prompt": prompt,
                "problem_id": pid, "notice": notice}
    reply, backend, reason = _complete_once(workspace, prompt, system)
    if reply is None:
        return {"ok": True, "mode": "prompt", "prompt": prompt,
                "problem_id": pid, "reason": reason, "notice": notice}
    try:
        data = parse_solution_protocol(reply)
        row = _solution_row(problem, data, backend=backend)
    except (ProtocolError, ValueError) as exc:
        return {"ok": True, "mode": "prompt", "prompt": prompt,
                "problem_id": pid,
                "reason": f"AI 输出校验失败（{exc}），已降级为复制 Prompt。",
                "notice": notice}
    return _persist_solution(workspace, slug, problem, row)


def generate_reformat(workspace: Any, slug: str, *, problem_id: str = "",
                      mode: str = "auto") -> dict[str, Any]:
    _course, problem = _resolve_problem(workspace, slug, problem_id,
                                        kind="reformat")
    prompt, system, notice = _prompt_for("reformat", problem)
    pid = str(problem.get("problem_id") or "")
    mode = str(mode or "auto").strip().casefold()
    if mode == "prompt":
        return {"ok": True, "mode": "prompt", "prompt": prompt,
                "problem_id": pid, "notice": notice}
    reply, backend, reason = _complete_once(workspace, prompt, system)
    if reply is None:
        return {"ok": True, "mode": "prompt", "prompt": prompt,
                "problem_id": pid, "reason": reason, "notice": notice}
    try:
        data = parse_solution_protocol(reply)
        row = _reformat_row(problem, data, backend=backend)
    except (ProtocolError, ValueError) as exc:
        return {"ok": True, "mode": "prompt", "prompt": prompt,
                "problem_id": pid,
                "reason": f"AI 输出校验失败（{exc}），已降级为复制 Prompt。",
                "notice": notice}
    return _persist_reformat(workspace, slug, problem, row)


def import_variant(workspace: Any, slug: str, *, origin_problem_id: str,
                   problem: Any) -> dict[str, Any]:
    """结构化导入槽位：支持 Markdown 分段协议文本、历史 JSON 文本或 dict。"""
    if isinstance(problem, str):
        text = problem.strip()
        if not text:
            raise ValueError("导入内容为空。")
        if "<<<" in text:
            try:
                data = parse_variant_protocol(text)
            except ProtocolError as exc:
                raise ValueError(f"变式协议解析失败：{exc}") from None
        else:
            try:
                data = _parse_variant_json(text)
            except ValueError:
                try:
                    data = json.loads(text)
                except ValueError:
                    raise ValueError("导入内容既不是合法 JSON 也不是分段协议。") from None
    elif isinstance(problem, dict):
        data = problem
    else:
        raise ValueError("problem 必须是分段协议文本或 JSON 对象。")
    if not isinstance(data, dict):
        raise ValueError("problem 必须是 JSON 对象或分段协议。")
    course = store.load_state(workspace)["courses"].get(str(slug or "")) or {}
    origin = session_mod._problem_by_id(workspace, slug, course,
                                        str(origin_problem_id or ""))
    if not origin:
        raise ValueError("找不到原题（origin_problem_id 无效）。")
    row = _variant_row(origin, data, backend="import", imported=True)
    return _persist_variant(workspace, slug, origin, row, mode="imported")


# ------------------------------------------------------------ 异步任务队列 ----
JOB_TIMEOUT_SEC = 120.0
JOB_TTL_SEC = 3600.0
MAX_JOBS = 200
TERMINAL_STATUSES = frozenset({
    "succeeded", "failed", "cancelled", "timeout", "invalid", "needs_prompt"})

_JOBS: dict[str, dict[str, Any]] = {}
_INFLIGHT: dict[tuple[str, str, str], str] = {}
_CANCEL: dict[str, threading.Event] = {}
_JOBS_LOCK = threading.RLock()


def _elapsed_ms(job: dict) -> int:
    start = job.get("_started_mono") or job.get("_created_mono")
    if not start:
        return 0
    end = job.get("_finished_mono") or time.monotonic()
    return max(0, int((end - start) * 1000))


def _public_job(job: dict) -> dict[str, Any]:
    public = {key: value for key, value in job.items()
              if not str(key).startswith("_") and key != "cancel_event"}
    public["elapsed_ms"] = _elapsed_ms(job)
    public["timeout_sec"] = round(float(job.get("_timeout_sec") or JOB_TIMEOUT_SEC), 1)
    return public


def _prune_locked() -> None:
    now = time.monotonic()
    finished = [(job.get("_finished_mono") or 0, jid)
                for jid, job in _JOBS.items()
                if job.get("status") in TERMINAL_STATUSES]
    for finished_at, jid in sorted(finished):
        if now - finished_at > JOB_TTL_SEC:
            _JOBS.pop(jid, None)
            _CANCEL.pop(jid, None)
    if len(_JOBS) > MAX_JOBS:
        active = [jid for jid, job in _JOBS.items()
                  if job.get("status") not in TERMINAL_STATUSES]
        terminal = sorted(
            (jid for jid in _JOBS if jid not in active),
            key=lambda jid: _JOBS[jid].get("_created_mono") or 0)
        for jid in terminal[:max(0, len(_JOBS) - MAX_JOBS)]:
            _JOBS.pop(jid, None)
            _CANCEL.pop(jid, None)


def _finalize_locked(job: dict, status: str, **fields: Any) -> dict:
    if job.get("status") in TERMINAL_STATUSES:
        return job
    now = time.monotonic()
    job["status"] = status
    job["finished_at"] = store.stamp()
    job["_finished_mono"] = now
    for key, value in fields.items():
        job[key] = value
    key_tuple = (job["course"], job["kind"], job["problem_id"])
    if _INFLIGHT.get(key_tuple) == job["id"]:
        _INFLIGHT.pop(key_tuple, None)
    return job


def _job_terminal_or_cancelled(jid: str) -> tuple[bool, bool, bool]:
    """返回 (terminal, cancelled, timed_out)。"""
    with _JOBS_LOCK:
        job = _JOBS.get(jid)
        if job is None:
            return True, True, False
        if job.get("status") in TERMINAL_STATUSES:
            return True, job.get("status") == "cancelled", job.get("status") == "timeout"
        event = _CANCEL.get(jid)
        if event is not None and event.is_set():
            _finalize_locked(job, "cancelled", reason="已取消生成。",
                             fallback="prompt")
            return True, True, False
        deadline = job.get("_deadline_mono")
        if deadline and time.monotonic() > deadline:
            if event is not None:
                event.set()
            _finalize_locked(
                job, "timeout",
                reason=f"生成超时（超过 {int(job.get('_timeout_sec') or JOB_TIMEOUT_SEC)} 秒），"
                       "请稍后重试或改用复制 Prompt。",
                fallback="prompt")
            return True, False, True
        return False, False, False


def _run_job(workspace: Any, slug: str, jid: str, kind: str, origin: dict,
             prompt: str, system: str) -> None:
    with _JOBS_LOCK:
        job = _JOBS.get(jid)
        if job is None:
            return
        if job.get("status") in TERMINAL_STATUSES:
            return
        job["status"] = "running"
        job["started_at"] = store.stamp()
        job["_started_mono"] = time.monotonic()
        timeout = float(job.get("_timeout_sec") or JOB_TIMEOUT_SEC)
        job["_deadline_mono"] = job["_started_mono"] + timeout
    terminal, cancelled, timed_out = _job_terminal_or_cancelled(jid)
    if terminal:
        return
    from src.common.llm import LLMError, client_for
    client = client_for(workspace)
    if client is None:
        with _JOBS_LOCK:
            _finalize_locked(
                _JOBS[jid], "needs_prompt",
                reason="工作台 LLM 未启用，已降级为复制 Prompt。",
                fallback="prompt")
        return
    backend = str(getattr(client, "mode", "") or "llm")
    try:
        reply = client.complete(prompt, system=system)
    except (LLMError, OSError) as exc:
        with _JOBS_LOCK:
            job = _JOBS.get(jid)
            if job is None:
                return
            if job.get("status") in TERMINAL_STATUSES:
                return
            event = _CANCEL.get(jid)
            if event is not None and event.is_set():
                _finalize_locked(job, "cancelled", reason="已取消生成。",
                                 fallback="prompt")
            else:
                _finalize_locked(
                    job, "failed",
                    reason=f"AI 生成失败（{exc}），可复制 Prompt 手动生成。",
                    error=str(exc), fallback="prompt", backend=backend)
        return
    except Exception as exc:  # noqa: BLE001 - 外部回调异常降级为 Prompt
        with _JOBS_LOCK:
            job = _JOBS.get(jid)
            if job is not None and job.get("status") not in TERMINAL_STATUSES:
                _finalize_locked(
                    job, "failed",
                    reason=f"AI 生成失败（{exc}），可复制 Prompt 手动生成。",
                    error=str(exc), fallback="prompt", backend=backend)
        return
    terminal, cancelled, timed_out = _job_terminal_or_cancelled(jid)
    if terminal:
        return
    try:
        if kind == "variant":
            data = parse_variant_protocol(reply)
            row = _variant_row(origin, data, backend=backend)
        elif kind == "solution":
            data = parse_solution_protocol(reply)
            row = _solution_row(origin, data, backend=backend)
        elif kind == "reformat":
            data = parse_solution_protocol(reply)
            row = _reformat_row(origin, data, backend=backend)
        else:
            raise ProtocolError(f"未知任务类型：{kind}")
    except (ProtocolError, ValueError) as exc:
        with _JOBS_LOCK:
            job = _JOBS.get(jid)
            if job is not None and job.get("status") not in TERMINAL_STATUSES:
                _finalize_locked(
                    job, "invalid",
                    reason=f"AI 输出校验失败（{exc}），已降级为复制 Prompt。",
                    error=str(exc), fallback="prompt", backend=backend)
        return
    terminal, cancelled, timed_out = _job_terminal_or_cancelled(jid)
    if terminal:
        return
    try:
        if kind == "variant":
            result = _persist_variant(workspace, slug, origin, row)
        elif kind == "solution":
            result = _persist_solution(workspace, slug, origin, row)
        else:
            result = _persist_reformat(workspace, slug, origin, row)
    except Exception as exc:  # noqa: BLE001 - 落盘失败不拖垮线程
        with _JOBS_LOCK:
            job = _JOBS.get(jid)
            if job is not None and job.get("status") not in TERMINAL_STATUSES:
                _finalize_locked(
                    job, "failed",
                    reason=f"生成结果保存失败（{exc}），请重试或改用复制 Prompt。",
                    error=str(exc), fallback="prompt", backend=backend)
        return
    with _JOBS_LOCK:
        job = _JOBS.get(jid)
        if job is None or job.get("status") in TERMINAL_STATUSES:
            return
        _finalize_locked(job, "succeeded", result=result, backend=backend,
                         reason="")


def submit_job(workspace: Any, slug: str, kind: str, problem_id: str = "",
               *, timeout: float | None = None) -> dict[str, Any]:
    """提交后台 LLM 任务；同题同 kind in-flight 去重，立即返回 job_id。"""
    slug = str(slug or "").strip()
    if not slug:
        raise ValueError("缺少 course 参数。")
    kind = str(kind or "").strip().casefold()
    if kind not in ("variant", "solution", "reformat"):
        raise ValueError("kind 只支持 variant / solution / reformat。")
    _course, problem = _resolve_problem(workspace, slug, problem_id, kind=kind)
    problem_id_clean = str(problem.get("problem_id") or "")
    prompt, system, notice = _prompt_for(kind, problem)
    timeout_sec = float(timeout) if timeout is not None else JOB_TIMEOUT_SEC
    timeout_sec = max(0.05, timeout_sec)
    key = (slug, kind, problem_id_clean)
    with _JOBS_LOCK:
        _prune_locked()
        existing_id = _INFLIGHT.get(key)
        if existing_id:
            existing = _JOBS.get(existing_id)
            if existing is not None and existing.get("status") not in TERMINAL_STATUSES:
                deadline = existing.get("_deadline_mono")
                if not deadline or time.monotonic() <= deadline:
                    return {
                        "ok": True, "mode": "job", "job_id": existing_id,
                        "job": _public_job(existing), "deduped": True,
                        "prompt": existing.get("prompt") or prompt,
                        "notice": notice, "kind": kind,
                        "problem_id": problem_id_clean,
                    }
                event = _CANCEL.get(existing_id)
                if event is not None:
                    event.set()
                _finalize_locked(existing, "timeout",
                                 reason="生成超时，请重试或改用复制 Prompt。",
                                 fallback="prompt")
        jid = "job-" + uuid.uuid4().hex[:12]
        now = time.monotonic()
        job = {
            "id": jid, "kind": kind, "course": slug,
            "problem_id": problem_id_clean,
            "status": "queued", "created_at": store.stamp(),
            "started_at": "", "finished_at": "",
            "prompt": prompt, "notice": notice, "reason": "",
            "error": "", "fallback": "", "backend": "",
            "result": None,
            "_created_mono": now, "_started_mono": None,
            "_deadline_mono": None, "_finished_mono": None,
            "_timeout_sec": timeout_sec,
        }
        _JOBS[jid] = job
        _INFLIGHT[key] = jid
        _CANCEL[jid] = threading.Event()
        origin_snapshot = dict(problem)
        public = _public_job(job)
        thread = threading.Thread(
            target=_run_job,
            args=(workspace, slug, jid, kind, origin_snapshot, prompt, system),
            name=f"drill-job-{jid}", daemon=True)
        thread.start()
    return {"ok": True, "mode": "job", "job_id": jid, "job": public,
            "deduped": False, "prompt": prompt, "notice": notice,
            "kind": kind, "problem_id": problem_id_clean}


def submit_variant_job(workspace: Any, slug: str, *, problem_id: str = "",
                       mode: str = "auto", timeout: float | None = None
                       ) -> dict[str, Any]:
    mode = str(mode or "auto").strip().casefold()
    if mode == "prompt":
        return generate_variant(workspace, slug, problem_id=problem_id,
                                mode="prompt")
    return submit_job(workspace, slug, "variant", problem_id, timeout=timeout)


def submit_solution_job(workspace: Any, slug: str, *, problem_id: str = "",
                        mode: str = "auto", timeout: float | None = None
                        ) -> dict[str, Any]:
    mode = str(mode or "auto").strip().casefold()
    if mode == "prompt":
        return generate_solution(workspace, slug, problem_id=problem_id,
                                 mode="prompt")
    return submit_job(workspace, slug, "solution", problem_id, timeout=timeout)


def submit_reformat_job(workspace: Any, slug: str, *, problem_id: str = "",
                        mode: str = "auto", timeout: float | None = None
                        ) -> dict[str, Any]:
    mode = str(mode or "auto").strip().casefold()
    if mode == "prompt":
        return generate_reformat(workspace, slug, problem_id=problem_id,
                                 mode="prompt")
    return submit_job(workspace, slug, "reformat", problem_id, timeout=timeout)


def get_job(workspace: Any, slug: str, job_id: str) -> dict[str, Any]:
    jid = str(job_id or "").strip()
    if not jid:
        raise ValueError("缺少 job id。")
    with _JOBS_LOCK:
        _prune_locked()
        job = _JOBS.get(jid)
        if job is None:
            raise ValueError("任务不存在或已过期。")
        if slug and job.get("course") != str(slug):
            raise ValueError("任务不属于该课程。")
        if job.get("status") not in TERMINAL_STATUSES:
            event = _CANCEL.get(jid)
            if event is not None and event.is_set():
                _finalize_locked(job, "cancelled", reason="已取消生成。",
                                 fallback="prompt")
            else:
                deadline = job.get("_deadline_mono")
                if deadline and time.monotonic() > deadline:
                    if event is not None:
                        event.set()
                    _finalize_locked(
                        job, "timeout",
                        reason=f"生成超时（超过 {int(job.get('_timeout_sec') or JOB_TIMEOUT_SEC)} 秒），"
                               "请稍后重试或改用复制 Prompt。",
                        fallback="prompt")
        return {"ok": True, "job": _public_job(job)}


def cancel_job(workspace: Any, slug: str, job_id: str) -> dict[str, Any]:
    jid = str(job_id or "").strip()
    if not jid:
        raise ValueError("缺少 job id。")
    with _JOBS_LOCK:
        job = _JOBS.get(jid)
        if job is None:
            raise ValueError("任务不存在或已过期。")
        if slug and job.get("course") != str(slug):
            raise ValueError("任务不属于该课程。")
        event = _CANCEL.get(jid)
        if event is not None:
            event.set()
        if job.get("status") not in TERMINAL_STATUSES:
            _finalize_locked(job, "cancelled", reason="已取消生成。",
                             fallback="prompt")
        return {"ok": True, "cancelled": job.get("status") == "cancelled",
                "job": _public_job(job)}


def wait_job(workspace: Any, slug: str, job_id: str, *,
             timeout: float = 10.0, interval: float = 0.01) -> dict[str, Any]:
    deadline = time.monotonic() + float(timeout)
    while True:
        job = get_job(workspace, slug, job_id)["job"]
        if job.get("status") in TERMINAL_STATUSES:
            return job
        if time.monotonic() > deadline:
            raise TimeoutError("等待异步任务超时。")
        time.sleep(interval)


def reset_job_manager() -> None:
    """测试辅助：清空内存中的任务表（不触碰磁盘缓存）。"""
    with _JOBS_LOCK:
        for event in _CANCEL.values():
            event.set()
        _JOBS.clear()
        _INFLIGHT.clear()
        _CANCEL.clear()
