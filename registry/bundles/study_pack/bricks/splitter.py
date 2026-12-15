# -*- coding: utf-8 -*-
"""确定性切砖：零模型依赖的 Markdown 结构化切分。

规则（稳定可复现）：

1. 跳过 YAML front matter 与普通引用块；
2. 二级至四级标题开启新小节；五、六级标题并入正文；
3. GitHub 风格 callout（``> [!KIND] 标题``）按类型映射为砖块；
4. 以 ``**定义`` / ``**定理`` / ``易错`` / ``方法`` 等标记开头的段落
   单独成砖（definition / theorem / pitfall / method）；
5. 代码围栏生成 ``code`` 砖块（body_tex 用 lstlisting 包裹）；
6. 其余段落归入当前小节的基础砖块，kind 由标题推断，缺省 ``note``。
"""
from __future__ import annotations

import re

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_TIME_RANGE_RE = re.compile(
    r"(?<!\d)(\d{1,2}):([0-5]\d)(?::([0-5]\d))?\s*[-–—~至]\s*"
    r"(\d{1,2}):([0-5]\d)(?::([0-5]\d))?(?!\d)")
_TIME_TOKEN_RE = re.compile(
    r"(?<!\d)(\d{1,2}):([0-5]\d)(?::([0-5]\d))?(?!\d)")
_TIMELINE_BLOCK_RE = re.compile(
    r"<!--\s*folioforge:timeline:start\s*-->.*?<!--\s*folioforge:timeline:end\s*-->",
    re.S)
FENCE_RE = re.compile(r"^```([A-Za-z0-9_+#.\- ]*)\s*$")
CALLOUT_RE = re.compile(r"^>\s*\[!([A-Za-z0-9_-]+)\](?:[+-])?\s*(.*)$")
BOLD_TERM_RE = re.compile(r"\*\*([^*\n]+)\*\*")
MATH_SPAN_RE = re.compile(
    r"(\$\$.*?\$\$|\$[^$\n]+\$|\\\[.*?\\\]|\\\(.*?\\\))", re.S)
LIST_ITEM_RE = re.compile(r"^[-*]\s+(.*)$")
NUMBERED_ITEM_RE = re.compile(r"^\d+[.)、]\s+(.*)$")

CALLOUT_KIND_MAP = {
    "DEFINITION": "definition", "THEOREM": "theorem", "PROPOSITION": "theorem",
    "LEMMA": "theorem", "COROLLARY": "theorem",
    "METHOD": "method", "IDEA": "method", "OVERVIEW": "method",
    "STRATEGY": "method", "EXAMPLE": "example", "EXERCISE": "example",
    "WARNING": "pitfall", "CAUTION": "pitfall", "PITFALL": "pitfall",
    "STOP": "pitfall", "IMPORTANT": "pitfall", "NOTE": "note",
}

HEADING_KIND_RULES = (
    ("definition", ("定义", "definition")),
    ("theorem", ("定理", "命题", "引理", "推论", "theorem", "lemma",
                 "proposition", "corollary")),
    ("pitfall", ("易错", "误区", "陷阱", "红线", "pitfall", "warning", "caution")),
    ("method", ("方法", "步骤", "套路", "思路", "模板", "method", "strategy")),
    ("code", ("代码", "实现", "code")),
)

MARKER_RULES = (
    ("definition", ("定义", "definition")),
    ("theorem", ("定理", "命题", "引理", "推论", "theorem", "lemma",
                 "proposition", "corollary")),
    ("pitfall", ("易错", "注意", "误区", "陷阱", "红线", "warning", "caution",
                 "pitfall")),
    ("method", ("方法", "步骤", "套路", "思路", "模板", "method", "strategy")),
)

ESCAPE_MAP = {
    "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "#": r"\#",
    "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


def _strip_heading_time(text: str) -> str:
    """去掉标题里的 ``[MM:SS-MM:SS]`` 时间戳，避免污染砖块标题与关键词。"""
    raw = str(text or "").strip()
    body = _TIME_RANGE_RE.sub("", raw)
    body = _TIME_TOKEN_RE.sub("", body)
    body = re.sub(r"\s*[\[【(（]\s*[-–—~至]?\s*[\]】)）]", "", body)
    body = re.sub(r"\s{2,}", " ", body).strip(" -–—|·:：")
    return body or raw


def _iter_blocks(text: str) -> list[tuple]:
    text = _TIMELINE_BLOCK_RE.sub("", str(text or ""))
    lines = text.splitlines()
    blocks: list[tuple] = []
    i = 0
    if lines and lines[0].strip() == "---":
        j = 1
        while j < len(lines) and lines[j].strip() != "---":
            j += 1
        i = j + 1
    paragraphs: list[str] = []

    def flush() -> None:
        nonlocal paragraphs
        if any(line.strip() for line in paragraphs):
            blocks.append(("para", "\n".join(paragraphs).strip("\n")))
        paragraphs = []

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        fence = FENCE_RE.match(stripped)
        if fence:
            flush()
            lang = fence.group(1).strip()
            body: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                body.append(lines[i])
                i += 1
            i += 1
            blocks.append(("code", lang, "\n".join(body).rstrip()))
            continue
        heading = HEADING_RE.match(line)
        if heading:
            flush()
            blocks.append(("heading", len(heading.group(1)),
                           _strip_heading_time(heading.group(2))))
            i += 1
            continue
        callout = CALLOUT_RE.match(stripped)
        if callout:
            flush()
            raw_kind = callout.group(1)
            title = callout.group(2).strip()
            body_lines: list[str] = []
            i += 1
            while i < len(lines) and re.match(r"^>\s?", lines[i]):
                body_lines.append(re.sub(r"^>\s?", "", lines[i]))
                i += 1
            blocks.append(("callout", raw_kind, title,
                           "\n".join(body_lines).strip()))
            continue
        if stripped.startswith(">"):
            flush()
            i += 1
            while i < len(lines) and lines[i].strip().startswith(">"):
                i += 1
            continue
        if not stripped:
            flush()
            i += 1
            continue
        if stripped.startswith("#####"):
            flush()
            blocks.append(("para", "**" + stripped.lstrip("#").strip() + "**"))
            i += 1
            continue
        paragraphs.append(line)
        i += 1
    flush()
    return blocks


def _kind_from_heading(heading: str) -> str:
    low = heading.casefold()
    for kind, words in HEADING_KIND_RULES:
        if any(word.casefold() in low for word in words):
            return kind
    return ""


def _marker_kind(paragraph: str) -> str:
    first = paragraph.strip().splitlines()[0] if paragraph.strip() else ""
    bold = BOLD_TERM_RE.match(first.strip())
    prefix = bold.group(1) if bold else first
    prefix = re.sub(r"^[#>*\-\s]+", "", prefix).strip()
    low = prefix.casefold()
    for kind, words in MARKER_RULES:
        if any(low.startswith(word.casefold()) for word in words):
            return kind
    return ""


def _title_from_paragraph(paragraph: str, fallback: str) -> str:
    first = paragraph.strip().splitlines()[0] if paragraph.strip() else ""
    bold = BOLD_TERM_RE.match(first.strip())
    raw = bold.group(1) if bold else re.sub(r"^[#>*\-\s]+", "", first)
    raw = re.sub(r"^\d+[.)、]\s*", "", raw).strip()
    for sep in ("：", ":", "。", "；", ";", "，", ",", " "):
        if sep in raw:
            raw = raw.split(sep, 1)[0]
            break
    title = raw.strip()
    return title[:40] or fallback


def _escape_plain(text: str) -> str:
    return "".join(ESCAPE_MAP.get(char, char) for char in text)


def _convert_inline(text: str) -> str:
    stash: list[str] = []

    def hide(snippet: str) -> str:
        stash.append(snippet)
        return f"\x00{len(stash) - 1}\x00"

    text = re.sub(
        r"`([^`]+)`",
        lambda match: hide(r"\texttt{" + _escape_plain(match.group(1)) + "}"),
        text)
    text = re.sub(
        r"\*\*([^*]+)\*\*",
        lambda match: hide(r"\textbf{" + _escape_plain(match.group(1)) + "}"),
        text)
    text = _escape_plain(text)

    def unhide(match: re.Match[str]) -> str:
        index = int(match.group(1))
        return stash[index] if 0 <= index < len(stash) else ""

    return re.sub(r"\x00(\d+)\x00", unhide, text)


def md_to_tex(body_md: str, *, is_code: bool = False) -> str:
    """轻量 Markdown -> LaTeX（保留 $...$ / $$...$$ 数学片段）。"""
    if is_code:
        code = str(body_md).replace("\\end{lstlisting}", "\\end {lstlisting}")
        return "\\begin{lstlisting}\n" + code + "\n\\end{lstlisting}"
    out: list[str] = []
    in_items = False

    def close_items() -> None:
        nonlocal in_items
        if in_items:
            out.append("\\end{itemize}")
            in_items = False

    for line in body_md.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            continue
        if not stripped:
            close_items()
            out.append("")
            continue
        item = LIST_ITEM_RE.match(stripped) or NUMBERED_ITEM_RE.match(stripped)
        if item:
            if not in_items:
                out.append("\\begin{itemize}")
                in_items = True
            parts = MATH_SPAN_RE.split(item.group(1).strip())
            converted = "".join(
                part if MATH_SPAN_RE.fullmatch(part) else _convert_inline(part)
                for part in parts)
            out.append("  \\item " + converted)
            continue
        close_items()
        parts = MATH_SPAN_RE.split(line)
        converted = "".join(
            part if MATH_SPAN_RE.fullmatch(part) else _convert_inline(part)
            for part in parts)
        out.append(converted)
    close_items()
    return "\n".join(out).strip()


def _kp_hints(section: str, title: str, body_md: str) -> list[str]:
    hints: list[str] = []

    def add(value: str) -> None:
        value = str(value or "").strip()
        if value and value not in hints:
            hints.append(value)

    for part in re.split(r"\s*/\s*", section):
        if part.strip():
            add(part.strip())
    add(title)
    for term in BOLD_TERM_RE.findall(body_md):
        add(term.strip())
    return hints[:6]


def split_markdown(text: str, *, lecture_stem: str, date: str,
                   source_file: str = "") -> list[dict]:
    """把单讲 Markdown 切分为契约兼容的砖块列表（确定性）。"""
    blocks = _iter_blocks(text)
    stack: dict[int, str] = {}
    section = ""
    current_kind = ""
    current_title = ""
    current_section = ""
    text_parts: list[str] = []
    items: list[dict] = []

    def flush_text() -> None:
        nonlocal text_parts
        if not any(part.strip() for part in text_parts):
            text_parts = []
            return
        body = "\n\n".join(part.rstrip() for part in text_parts if part.strip())
        kind = current_kind or "note"
        title = current_title or _title_from_paragraph(body, "要点")
        items.append({"kind": kind, "title": title, "body_md": body,
                      "section": current_section or "导言"})
        text_parts = []

    def enter_section(level: int, heading: str) -> None:
        nonlocal section, current_kind, current_title, current_section
        flush_text()
        stack[level] = heading
        for key in [key for key in stack if key > level]:
            del stack[key]
        parts = [stack[key] for key in sorted(stack) if key >= 2]
        section = " / ".join(parts) if parts else heading
        current_section = section
        current_kind = _kind_from_heading(heading)
        current_title = heading

    for block in blocks:
        tag = block[0]
        if tag == "heading":
            level, heading = block[1], block[2]
            if level == 1:
                flush_text()
                stack = {1: heading}
                continue
            enter_section(level, heading)
            continue
        if tag == "para":
            paragraph = block[1]
            marker = _marker_kind(paragraph)
            if marker:
                flush_text()
                items.append({
                    "kind": marker,
                    "title": _title_from_paragraph(
                        paragraph, current_title or section or "要点"),
                    "body_md": paragraph,
                    "section": current_section or "导言",
                })
            else:
                text_parts.append(paragraph)
            continue
        if tag == "code":
            flush_text()
            lang, code = block[1], block[2]
            if not code.strip():
                continue
            fence = f"```{lang}\n{code}\n```" if lang else f"```\n{code}\n```"
            title = f"{lang} 代码实现".strip() if lang else "代码实现"
            items.append({"kind": "code", "title": title, "body_md": fence,
                          "section": current_section or "导言"})
            continue
        if tag == "callout":
            flush_text()
            raw_kind, title, body = block[1], block[2], block[3]
            kind = CALLOUT_KIND_MAP.get(raw_kind.upper(), "")
            if not kind and any(word in title for word in
                                ("红线", "易错", "误区", "Pitfall")):
                kind = "pitfall"
            if not kind:
                continue
            items.append({"kind": kind, "title": title or raw_kind.title(),
                          "body_md": body, "section": current_section or "导言"})
            continue
    flush_text()

    bricks: list[dict] = []
    for item in items:
        body_md = item["body_md"].strip()
        if not body_md:
            continue
        is_code = item["kind"] == "code"
        bricks.append({
            "brick_id": f"{lecture_stem}#b{len(bricks) + 1:03d}",
            "lecture_stem": lecture_stem,
            "date": date,
            "section": item["section"],
            "kind": item["kind"],
            "title": item["title"],
            "body_md": body_md,
            "body_tex": md_to_tex(body_md, is_code=is_code),
            "kp_hints": _kp_hints(item["section"], item["title"], body_md),
            "video_ref": {
                "original_name": "", "original_sha256": "",
                "course": "", "course_id": "",
            },
            "related_bricks": [],
            "corner_cases": [],
        })
    return bricks


def build_lecture_payload(text: str, *, lecture_stem: str, date: str,
                          source_file: str = "") -> dict:
    bricks = split_markdown(
        text, lecture_stem=lecture_stem, date=date, source_file=source_file)
    return {
        "schema_version": "1.0",
        "source_file": source_file,
        "lecture_stem": lecture_stem,
        "date": date,
        "brick_count": len(bricks),
        "bricks": bricks,
    }
