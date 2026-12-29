# -*- coding: utf-8 -*-
"""自选组卷与双卷分离导出（学生原卷 + 教师解析卷），纯本地排版与降级链。

严格保证学生原卷物理剥离 ``answer_md``、``hints`` 与解析剧透；
PDF 导出降级链：``xelatex``（独立单栏试卷 ``.tex``，不触碰上游或速查表模板）
-> ``reportlab``（``STSong-Light`` CID 字体） -> ``none``（纯 Markdown 兜底）。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from src.common.atomic import atomic_write_bytes, atomic_write_text
from src.common.subprocess_utils import silent_subprocess_kwargs
from ..export_html import (
    build_document_html,
    compile_html_to_pdf,
    find_browser_pdf_binary,
    markdown_to_html,
    split_math_tokens,
)

MIN_BLANK_LINES = 0
MAX_BLANK_LINES = 8
DEFAULT_BLANK_LINES = 2

_ANSWER_SPLIT_RE = re.compile(
    r"^\s*(?:#{1,6}\s*|\*{1,2}|【|\[)?\s*"
    r"(?:标准答案|参考答案|参考解答|详细解析|解题思路|解答与解析|答案|解答|解析|思路|"
    r"Answer|Solution|Explanation)s?"
    r"\s*(?:\*{1,2}|】|\])?\s*(?:[:：]|$)",
    re.I,
)


def clamp_blank_lines(value: Any, *,
                      default: int = DEFAULT_BLANK_LINES) -> int:
    """把每题留白行数严格钳制在 0–8 行之间，防止恶意超大留白。"""
    if value is None or value == "" or isinstance(value, bool):
        num = int(default)
    else:
        try:
            num = int(value)
        except (TypeError, ValueError):
            num = int(default)
    return max(MIN_BLANK_LINES, min(MAX_BLANK_LINES, num))


def split_stem_and_answer(body_md: str) -> tuple[str, str]:
    """从知识砖正文中拆分题干与解答区，仅内存处理不回写源文件。"""
    raw = str(body_md or "").replace("\r\n", "\n")
    lines = raw.split("\n")
    for idx, line in enumerate(lines):
        if _ANSWER_SPLIT_RE.match(line.strip()):
            stem = "\n".join(lines[:idx]).strip()
            answer = "\n".join(lines[idx:]).strip()
            return (stem or raw.strip()), answer
    return raw.strip(), ""


def _paper_title_text(paper: dict[str, Any], display_name: str,
                      role_label: str) -> str:
    custom = str(paper.get("paper_title") or "").strip()
    if custom:
        return f"{custom}（{role_label}）"
    return f"{display_name} · {role_label}（{paper.get('mode') or 'written'}）"


ANSWER_PLACEMENTS = ("inline", "appendix", "none")


def _question_points(question: dict[str, Any]) -> int:
    """题目分值：points 优先，兼容只带 score 的试卷 dict；非法/缺失按 0 处理。"""
    raw = question.get("points")
    if raw is None or raw == "":
        raw = question.get("score")
    try:
        return int(raw or 0)
    except (TypeError, ValueError):
        return 0


def _question_heading(index: int, question: dict[str, Any]) -> str:
    qtitle = str(question.get("title") or "").strip()
    heading = f"第 {index} 题" + (f" · {qtitle}" if qtitle else "")
    points = _question_points(question)
    if points > 0:
        heading += f"（{points} 分）"
    return heading


def normalize_answer_placement(value: str | None, *,
                               default: str = "appendix") -> str:
    raw = str(value or "").strip().lower()
    if not raw:
        return default
    if raw not in ANSWER_PLACEMENTS:
        raise ValueError(
            f"不支持的答案放置方式：{value!r}（可选 {' / '.join(ANSWER_PLACEMENTS)}）")
    return raw


def render_student_markdown(paper: dict[str, Any], display_name: str) -> str:
    """生成学生原卷 Markdown：严格不含参考答案、分步提示与解析剧透。"""
    title = _paper_title_text(paper, display_name, "学生原卷")
    counts = paper.get("counts") or {}
    lines = [
        f"# {title}",
        "",
        f"- 试卷号：`{paper.get('exam_id') or ''}`",
    ]
    generated_at = str(paper.get("generated_at") or "").strip()
    if generated_at:
        lines.append(f"- 生成时间：{generated_at}")
    lines += [
        f"- 限时：{int(paper.get('duration_min') or 120)} 分钟",
        f"- 题量：{int(counts.get('questions') or len(paper.get('questions') or []))} 题 / "
        f"总分 {int(counts.get('points_total') or 100)}",
        "",
    ]
    for index, question in enumerate(paper.get("questions") or [], 1):
        lines.append(f"## {_question_heading(index, question)}")
        lines.append("")
        stem = str(question.get("stem_md") or "").strip()
        if stem:
            lines.append(stem)
            lines.append("")
        blank = clamp_blank_lines(question.get("blank_lines"))
        if blank > 0:
            lines.append(f"［作答区 · 预留 {blank} 行］")
            for _ in range(blank):
                lines.append("")
                lines.append("________________________________________")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _question_meta_parts(question: dict[str, Any]) -> list[str]:
    meta_parts: list[str] = []
    if question.get("source_course"):
        meta_parts.append(f"课程：{question['source_course']}")
    qid = str(question.get("question_id") or "").strip()
    if qid:
        meta_parts.append(f"ID: {qid}")
    if question.get("chapter"):
        meta_parts.append(f"章节/来源：{question['chapter']}")
    if question.get("source_label"):
        meta_parts.append(f"讲次/出处：{question['source_label']}")
    if question.get("exam_scope"):
        meta_parts.append(f"范围：{question['exam_scope']}")
    if question.get("brick_ids"):
        meta_parts.append("考点砖：" + "、".join(
            str(b) for b in question["brick_ids"] if str(b).strip()))
    return meta_parts


def render_teacher_markdown(paper: dict[str, Any], display_name: str, *,
                            answer_placement: str = "inline",
                            role_label: str = "教师解析卷") -> str:
    """生成教师解析卷或复习卷 Markdown（支持 inline / appendix / none 三种答案位置）。"""
    placement = normalize_answer_placement(answer_placement, default="inline")
    if placement == "none" and role_label == "教师解析卷":
        return render_student_markdown(paper, display_name)
    title = _paper_title_text(paper, display_name, role_label)
    counts = paper.get("counts") or {}
    lines = [
        f"# {title}",
        "",
        f"- 试卷号：`{paper.get('exam_id') or ''}`",
    ]
    generated_at = str(paper.get("generated_at") or "").strip()
    if generated_at:
        lines.append(f"- 生成时间：{generated_at}")
    lines += [
        f"- 限时：{int(paper.get('duration_min') or 120)} 分钟",
        f"- 题量：{int(counts.get('questions') or len(paper.get('questions') or []))} 题 / "
        f"总分 {int(counts.get('points_total') or 100)}",
    ]
    warnings = [str(w).strip() for w in (paper.get("range_warnings") or [])
                if str(w).strip()]
    if warnings:
        lines.append("")
        lines.append("> **范围提醒**：" + "；".join(warnings))
    lines.append("")

    appendix_lines: list[str] = []
    for index, question in enumerate(paper.get("questions") or [], 1):
        qtitle = str(question.get("title") or "").strip()
        heading = _question_heading(index, question)
        lines.append(f"## {heading}")
        lines.append("")
        meta_parts = _question_meta_parts(question)
        if placement == "inline" and meta_parts:
            lines.append("- " + " · ".join(meta_parts))
            lines.append("")

        stem = str(question.get("stem_md") or "").strip()
        if stem:
            lines.append(stem)
            lines.append("")

        if placement in ("appendix", "none"):
            blank = clamp_blank_lines(question.get("blank_lines"))
            if blank > 0:
                lines.append(f"［作答区 · 预留 {blank} 行］")
                for _ in range(blank):
                    lines.append("")
                    lines.append("________________________________________")
                lines.append("")

        if placement == "inline":
            hints = [str(h).strip() for h in (question.get("hints") or [])
                     if str(h).strip()]
            if hints:
                lines.append("### 分步提示")
                lines.append("")
                for h_idx, hint in enumerate(hints, 1):
                    lines.append(f"{h_idx}. {hint}")
                lines.append("")

            answer = str(question.get("answer_md") or "").strip()
            lines.append("### 参考答案与解析")
            lines.append("")
            lines.append(answer if answer else "> （暂无参考答案）")
            lines.append("")
        elif placement == "appendix":
            sub_head = f"### 第 {index} 题" + (f" · {qtitle}" if qtitle else "")
            appendix_lines.extend([sub_head, ""])
            if meta_parts:
                appendix_lines.append("- " + " · ".join(meta_parts))
                appendix_lines.append("")
            hints = [str(h).strip() for h in (question.get("hints") or [])
                     if str(h).strip()]
            if hints:
                appendix_lines.append("**分步提示**")
                appendix_lines.append("")
                for h_idx, hint in enumerate(hints, 1):
                    appendix_lines.append(f"{h_idx}. {hint}")
                appendix_lines.append("")
            answer = str(question.get("answer_md") or "").strip()
            appendix_lines.append(answer if answer else "> （暂无参考答案）")
            appendix_lines.append("")

    if placement == "appendix" and appendix_lines:
        lines.extend(["---", "", "## 参考答案与解析附录", ""])
        lines.extend(appendix_lines)
    return "\n".join(lines).rstrip() + "\n"


# ------------------------------------------------------ XeLaTeX 独立单栏 ----
_TEX_ESCAPE_MAP = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
_TEX_ESCAPE_RE = re.compile(r"([\\&%$#_{}~^])")
_MATH_SPAN_RE = re.compile(
    r"(\$\$[\s\S]+?\$\$|"
    r"(?<!\\)\$(?!\s)(?!\d+(?:[.,]\d+)?(?:\s*(?:[^\s+\-*/=<>^_\\(){}\[\]$a-zA-Z0-9]|$)))"
    r"(?:[^$\n]|(?<=\\)\$)+?(?<!\s)(?<!\\)\$(?!\d)|"
    r"\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\))")
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")


def _escape_plain_tex(text: str) -> str:
    return _TEX_ESCAPE_RE.sub(lambda m: _TEX_ESCAPE_MAP[m.group(1)], str(text or ""))


def _escape_text_with_inline_code(text: str) -> str:
    parts = _INLINE_CODE_RE.split(str(text or ""))
    out: list[str] = []
    for idx, seg in enumerate(parts):
        if idx % 2 == 1:
            out.append("\\texttt{" + _escape_plain_tex(seg) + "}")
        else:
            out.append(_escape_plain_tex(seg.replace("`", "")))
    return "".join(out)


def _md_text_to_tex(text: str) -> str:
    """将题干/答案 Markdown 安全转为单栏 XeLaTeX 文本，保留公式与行内代码。"""
    raw = str(text or "").replace("\r\n", "\n").strip()
    if not raw:
        return ""
    blocks = re.split(r"(```[\s\S]*?```)", raw)
    out: list[str] = []
    for block in blocks:
        if not block:
            continue
        if block.startswith("```") and block.endswith("```"):
            inner = re.sub(r"^```[^\n]*\n?", "", block[:-3]).strip("\n")
            out.append("\\begin{verbatim}\n" + inner + "\n\\end{verbatim}")
            continue
        parts = split_math_tokens(block)
        rendered: list[str] = []
        for kind, part in parts:
            if kind == "math":
                rendered.append(part)
            else:
                line_text = re.sub(r"^\s{0,3}#{1,6}\s+", "", part, flags=re.M)
                line_text = line_text.replace("**", "")
                escaped = _escape_text_with_inline_code(line_text)
                escaped = re.sub(r"\n{2,}", "\n\n", escaped)
                rendered.append(escaped)
        out.append("".join(rendered))
    return "\n".join(out)


def render_paper_tex(paper: dict[str, Any], display_name: str,
                     *, role: str,
                     answer_placement: str = "inline") -> str:
    placement = "none" if role == "student" else normalize_answer_placement(
        answer_placement, default="inline")
    role_label = ("学生原卷" if role == "student"
                  else "考前自选复习卷" if role == "review"
                  else "教师解析卷")
    title = _paper_title_text(paper, display_name, role_label)
    counts = paper.get("counts") or {}
    meta = (f"试卷号：{paper.get('exam_id') or ''} · "
            f"限时 {int(paper.get('duration_min') or 120)} 分钟 · "
            f"{int(counts.get('questions') or 0)} 题 / "
            f"总分 {int(counts.get('points_total') or 100)}")
    sections: list[str] = []
    appendix_sections: list[str] = []
    for index, question in enumerate(paper.get("questions") or [], 1):
        head = _question_heading(index, question)
        sections.append(f"\\subsection*{{{_escape_plain_tex(head)}}}")
        stem_tex = _md_text_to_tex(str(question.get("stem_md") or ""))
        if stem_tex:
            sections.append(stem_tex)
        if placement in ("none", "appendix"):
            blank = clamp_blank_lines(question.get("blank_lines"))
            if blank > 0:
                sections.append(f"\\vspace*{{{blank * 0.65:.2f}cm}}")
        if placement == "inline":
            hints = [str(h).strip() for h in (question.get("hints") or [])
                     if str(h).strip()]
            if hints:
                sections.append("\\paragraph*{分步提示}")
                for h_idx, hint in enumerate(hints, 1):
                    sections.append(
                        f"\\noindent {h_idx}. {_md_text_to_tex(hint)}\\par")
            ans = str(question.get("answer_md") or "").strip()
            sections.append("\\paragraph*{参考答案与解析}")
            sections.append(_md_text_to_tex(ans) if ans else
                            _escape_plain_tex("（暂无参考答案）"))
        elif placement == "appendix":
            appendix_sections.append(f"\\subsection*{{{_escape_plain_tex(head)}}}")
            hints = [str(h).strip() for h in (question.get("hints") or [])
                     if str(h).strip()]
            if hints:
                appendix_sections.append("\\paragraph*{分步提示}")
                for h_idx, hint in enumerate(hints, 1):
                    appendix_sections.append(
                        f"\\noindent {h_idx}. {_md_text_to_tex(hint)}\\par")
            ans = str(question.get("answer_md") or "").strip()
            appendix_sections.append("\\paragraph*{参考答案与解析}")
            appendix_sections.append(_md_text_to_tex(ans) if ans else
                                     _escape_plain_tex("（暂无参考答案）"))
            appendix_sections.append("\\medskip")
        sections.append("\\medskip")

    if placement == "appendix" and appendix_sections:
        sections.append("\\newpage\n\\section*{参考答案与解析附录}")
        sections.extend(appendix_sections)

    body = "\n\n".join(sections)
    return (
        "\\documentclass[10pt,a4paper]{ctexart}\n"
        "\\usepackage[a4paper,left=1.8cm,right=1.8cm,top=1.8cm,bottom=1.8cm]{geometry}\n"
        "\\usepackage{amsmath,amssymb}\n"
        "\\setlength{\\parindent}{0pt}\n"
        "\\setlength{\\parskip}{4pt}\n"
        "\\begin{document}\n"
        f"\\section*{{{_escape_plain_tex(title)}}}\n"
        f"\\noindent\\small {_escape_plain_tex(meta)}\\par\n"
        "\\normalsize\\medskip\n"
        f"{body}\n"
        "\\end{document}\n"
    )


def _find_xelatex(xelatex: Any = None) -> str | None:
    if xelatex is False or xelatex == "":
        return None
    if isinstance(xelatex, (str, Path)):
        text = str(xelatex).strip()
        return text if text else None
    return shutil.which("xelatex")


def _compile_xelatex_pdf(tex_text: str, pdf_target: Path,
                         engine: str) -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="exam-tex-") as tmpdir:
        work = Path(tmpdir)
        tex_path = work / "paper.tex"
        tex_path.write_text(tex_text, encoding="utf-8")
        try:
            proc = subprocess.run(
                [engine, "-interaction=nonstopmode", "-halt-on-error",
                 str(tex_path.name)],
                cwd=str(work), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=90,
                **silent_subprocess_kwargs())
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        out_pdf = work / "paper.pdf"
        if proc.returncode != 0 or not out_pdf.is_file():
            return False, (proc.stderr or proc.stdout or "")[-300:]
        atomic_write_bytes(pdf_target, out_pdf.read_bytes())
        return True, ""


# ---------------------------------------------------- ReportLab 降级 PDF ----
def _build_reportlab_pdf(markdown_text: str, pdf_target: Path,
                         title: str) -> tuple[bool, str]:
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.platypus import (
            BaseDocTemplate,
            Frame,
            PageTemplate,
            Paragraph,
            Spacer,
        )
    except ImportError as exc:
        return False, str(exc)

    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    title_style = ParagraphStyle(
        "exam-title", fontName="STSong-Light", fontSize=16, leading=24,
        spaceAfter=8, wordWrap="CJK")
    h2_style = ParagraphStyle(
        "exam-h2", fontName="STSong-Light", fontSize=12, leading=18,
        spaceBefore=8, spaceAfter=4, wordWrap="CJK")
    body_style = ParagraphStyle(
        "exam-body", fontName="STSong-Light", fontSize=10, leading=16,
        spaceAfter=3, wordWrap="CJK")

    def esc_xml(text: str) -> str:
        return (str(text or "").replace("&", "&amp;")
                .replace("<", "&lt;").replace(">", "&gt;"))

    story: list[Any] = []
    for raw_line in str(markdown_text or "").replace("\r\n", "\n").split("\n"):
        line = raw_line.rstrip()
        if not line:
            story.append(Spacer(1, 4))
        elif line.startswith("# "):
            story.append(Paragraph(esc_xml(line[2:].strip()), title_style))
        elif line.startswith("## ") or line.startswith("### "):
            heading = re.sub(r"^#{2,3}\s*", "", line).strip()
            story.append(Paragraph(esc_xml(heading), h2_style))
        else:
            cleaned = line.replace("**", "").replace("`", "")
            story.append(Paragraph(esc_xml(cleaned), body_style))

    def footer(canvas, doc):
        canvas.setFont("STSong-Light", 8)
        canvas.setFillColorRGB(0.45, 0.45, 0.5)
        canvas.drawRightString(A4[0] - 15 * mm, 9 * mm, f"第 {doc.page} 页")

    pdf_target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
            prefix="exam-rl-", suffix=".pdf", dir=str(pdf_target.parent),
            delete=False) as handle:
        temp_path = Path(handle.name)
    try:
        doc = BaseDocTemplate(
            str(temp_path), pagesize=A4,
            leftMargin=16 * mm, rightMargin=16 * mm,
            topMargin=16 * mm, bottomMargin=16 * mm,
            title=title, author="FolioForge Study Pack")
        frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height,
                      id="body-frame")
        doc.addPageTemplates([PageTemplate(
            id="body", frames=[frame], onPage=footer)])
        doc.build(story)
        atomic_write_bytes(pdf_target, temp_path.read_bytes())
        return True, ""
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    finally:
        temp_path.unlink(missing_ok=True)


def render_paper_html(paper: dict[str, Any], display_name: str, *,
                      role: str = "student",
                      answer_placement: str = "inline",
                      local_file_uris: bool = False,
                      print_mode: bool = False) -> str:
    """生成学生原卷、教师解析卷或复习卷离线 KaTeX HTML（支持 inline / appendix / none）。"""
    import html as _html

    is_student = role == "student"
    placement = "none" if is_student else normalize_answer_placement(
        answer_placement, default="inline")
    role_label = ("学生原卷" if is_student
                  else "考前自选复习卷" if role == "review"
                  else "教师解析卷")
    title = _paper_title_text(paper, display_name, role_label)
    counts = paper.get("counts") or {}
    q_count = int(counts.get("questions") or len(paper.get("questions") or []))
    points_total = int(counts.get("points_total") or 100)
    meta = [f"试卷号：{paper.get('exam_id') or ''}"]
    generated_at = str(paper.get("generated_at") or "").strip()
    if generated_at:
        meta.append(f"生成时间：{generated_at}")
    meta.extend([
        f"限时：{int(paper.get('duration_min') or 120)} 分钟",
        f"题量：{q_count} 题 / 总分 {points_total}",
    ])
    if placement != "none" or role == "review":
        placement_labels = {
            "inline": "答案随题",
            "appendix": "卷末附录",
            "none": "无答案刷题",
        }
        meta.append(f"排版：{placement_labels.get(placement, placement)}")
    notice = ""
    if not is_student:
        warnings = [str(w).strip() for w in (paper.get("range_warnings") or [])
                    if str(w).strip()]
        if warnings:
            notice = "范围提醒：" + "；".join(warnings)

    def _answer_blocks(question: dict[str, Any]) -> list[str]:
        blocks: list[str] = []
        hints = [str(h).strip() for h in (question.get("hints") or [])
                 if str(h).strip()]
        if hints:
            hints_md = "\n".join(f"{i}. {h}" for i, h in enumerate(hints, 1))
            blocks.append(
                '<div class="item-subblock hint">'
                '<div class="subblock-label">分步提示</div>'
                + markdown_to_html(hints_md) + "</div>"
            )
        ans_md = str(question.get("answer_md") or "").strip()
        ans_html = (
            markdown_to_html(ans_md) if ans_md
            else "<p>（暂无参考答案）</p>"
        )
        blocks.append(
            '<div class="item-subblock answer">'
            '<div class="subblock-label">参考答案与解析</div>'
            + ans_html + "</div>"
        )
        return blocks

    cards: list[str] = []
    appendix_cards: list[str] = []
    for index, question in enumerate(paper.get("questions") or [], 1):
        heading = _question_heading(index, question)
        sub_meta = ""
        if not is_student:
            parts = _question_meta_parts(question)
            if parts:
                sub_meta = (
                    '<div class="item-meta">'
                    + _html.escape(" · ".join(parts)) + "</div>"
                )
        stem_html = markdown_to_html(str(question.get("stem_md") or "").strip())
        extra_blocks: list[str] = []
        if placement in ("none", "appendix"):
            blank = clamp_blank_lines(question.get("blank_lines"))
            if blank > 0:
                rules = "".join("<i></i>" for _ in range(blank))
                extra_blocks.append(
                    '<div class="blank-box">'
                    f'<div>［作答区 · 预留 {blank} 行］</div>'
                    f'<div class="blank-lines">{rules}</div>'
                    "</div>"
                )
        if placement == "inline":
            extra_blocks.extend(_answer_blocks(question))
        elif placement == "appendix":
            appendix_cards.append(
                '<section class="item-card">'
                f'<div class="item-title">{_html.escape(heading)}</div>'
                f"{sub_meta}"
                + "".join(_answer_blocks(question))
                + "</section>"
            )
        cards.append(
            '<section class="item-card">'
            f'<div class="item-title">{_html.escape(heading)}</div>'
            f"{sub_meta if placement == 'inline' else ''}"
            f'<div class="item-stem">{stem_html}</div>'
            + "".join(extra_blocks)
            + "</section>"
        )
    if placement == "appendix" and appendix_cards:
        cards.append(
            '<div class="appendix-break"></div>'
            '<section class="appendix-section">'
            '<h2 style="font-size:17px;margin:0 0 10px;padding-bottom:6px;'
            'border-bottom:2px solid #cbd5e1">参考答案与解析附录</h2>'
            + "\n".join(appendix_cards)
            + "</section>"
        )
    return build_document_html(
        title=title,
        meta_lines=meta,
        notice=notice,
        body_html="\n".join(cards),
        local_file_uris=local_file_uris,
        print_mode=print_mode,
    )


def export_dual_papers(exams_dir: Path, paper: dict[str, Any],
                       display_name: str, *, export_pdf: bool = True,
                       xelatex: Any = None,
                       force_backend: str | None = None,
                       browser_bin: str | None = None
                       ) -> dict[str, Any]:
    """落盘学生原卷与教师解析卷（Markdown + 离线 HTML 必出；PDF 按 xelatex -> browser_katex -> reportlab -> none 降级）。"""
    exams_dir.mkdir(parents=True, exist_ok=True)
    exam_id = str(paper.get("exam_id") or "exam")
    student_md_path = exams_dir / f"{exam_id}_student.md"
    teacher_md_path = exams_dir / f"{exam_id}_teacher.md"
    student_html_path = exams_dir / f"{exam_id}_student.html"
    teacher_html_path = exams_dir / f"{exam_id}_teacher.html"
    student_md = render_student_markdown(paper, display_name)
    teacher_md = render_teacher_markdown(paper, display_name)
    student_html = render_paper_html(paper, display_name, role="student")
    teacher_html = render_paper_html(paper, display_name, role="teacher")
    atomic_write_text(student_md_path, student_md)
    atomic_write_text(teacher_md_path, teacher_md)
    atomic_write_text(student_html_path, student_html)
    atomic_write_text(teacher_html_path, teacher_html)

    student_pdf_path = exams_dir / f"{exam_id}_student.pdf"
    teacher_pdf_path = exams_dir / f"{exam_id}_teacher.pdf"
    warnings: list[str] = []
    backend = "none"

    if export_pdf and force_backend != "none":
        engine = (_find_xelatex(xelatex)
                  if force_backend in (None, "xelatex") else None)
        if engine:
            ok_s, err_s = _compile_xelatex_pdf(
                render_paper_tex(paper, display_name, role="student"),
                student_pdf_path, engine)
            ok_t, err_t = (
                _compile_xelatex_pdf(
                    render_paper_tex(paper, display_name, role="teacher"),
                    teacher_pdf_path, engine)
                if ok_s else (False, err_s))
            if ok_s and ok_t:
                backend = "xelatex"
            else:
                student_pdf_path.unlink(missing_ok=True)
                teacher_pdf_path.unlink(missing_ok=True)
                warnings.append(
                    f"XeLaTeX 试卷编译未完成，已尝试离线 KaTeX/reportlab 降级"
                    f"（{str(err_t or err_s)[:80]}）。")
        if backend == "none" and force_backend in (None, "browser_katex", "xelatex"):
            browser_exe = browser_bin or find_browser_pdf_binary()
            if browser_exe:
                ok_s = compile_html_to_pdf(
                    render_paper_html(paper, display_name, role="student",
                                      local_file_uris=True, print_mode=True),
                    student_pdf_path, browser_bin=browser_exe)
                ok_t = (
                    compile_html_to_pdf(
                        render_paper_html(paper, display_name, role="teacher",
                                          local_file_uris=True, print_mode=True),
                        teacher_pdf_path, browser_bin=browser_exe)
                    if ok_s else False)
                if ok_s and ok_t:
                    backend = "browser_katex"
                else:
                    student_pdf_path.unlink(missing_ok=True)
                    teacher_pdf_path.unlink(missing_ok=True)
                    warnings.append(
                        "无头浏览器 KaTeX PDF 导出未完成，已自动降级为 reportlab。")
        if backend == "none":
            ok_s, err_s = _build_reportlab_pdf(
                student_md, student_pdf_path,
                _paper_title_text(paper, display_name, "学生原卷"))
            ok_t, err_t = (
                _build_reportlab_pdf(
                    teacher_md, teacher_pdf_path,
                    _paper_title_text(paper, display_name, "教师解析卷"))
                if ok_s else (False, err_s))
            if ok_s and ok_t:
                backend = "reportlab"
            else:
                student_pdf_path.unlink(missing_ok=True)
                teacher_pdf_path.unlink(missing_ok=True)
                warnings.append(
                    "PDF 后端（xelatex / browser_katex / reportlab）不可用，已导出双卷 Markdown 与离线打印 HTML。")

    return {
        "pdf_backend": backend,
        "paths": {
            "student_md": str(student_md_path),
            "teacher_md": str(teacher_md_path),
            "student_html": str(student_html_path),
            "teacher_html": str(teacher_html_path),
            "student_pdf": str(student_pdf_path) if backend != "none" else "",
            "teacher_pdf": str(teacher_pdf_path) if backend != "none" else "",
        },
        "warnings": warnings,
    }


def export_basket_review_paper(exams_dir: Path, paper: dict[str, Any],
                               display_name: str, *,
                               answer_placement: str = "appendix",
                               export_pdf: bool = True,
                               xelatex: Any = None,
                               force_backend: str | None = None,
                               browser_bin: str | None = None,
                               ) -> dict[str, Any]:
    """从组卷篮直接导出单份离线复习卷（.md / .html / .pdf，支持答案随题/附录/无答案）。"""
    placement = normalize_answer_placement(answer_placement, default="appendix")
    exams_dir.mkdir(parents=True, exist_ok=True)
    exam_id = str(paper.get("exam_id") or "basket-review")
    md_path = exams_dir / f"{exam_id}_review.md"
    html_path = exams_dir / f"{exam_id}_review.html"
    pdf_path = exams_dir / f"{exam_id}_review.pdf"
    review_md = render_teacher_markdown(
        paper, display_name, answer_placement=placement,
        role_label="考前自选复习卷")
    review_html = render_paper_html(
        paper, display_name, role="review", answer_placement=placement)
    atomic_write_text(md_path, review_md)
    atomic_write_text(html_path, review_html)

    warnings: list[str] = []
    backend = "none"
    if export_pdf and force_backend != "none":
        engine = (_find_xelatex(xelatex)
                  if force_backend in (None, "xelatex") else None)
        if engine:
            ok, err = _compile_xelatex_pdf(
                render_paper_tex(
                    paper, display_name, role="review",
                    answer_placement=placement),
                pdf_path, engine)
            if ok:
                backend = "xelatex"
            else:
                pdf_path.unlink(missing_ok=True)
                warnings.append(
                    f"XeLaTeX 复习卷编译未完成，已尝试离线 KaTeX/reportlab 降级"
                    f"（{str(err)[:80]}）。")
        if backend == "none" and force_backend in (None, "browser_katex", "xelatex"):
            browser_exe = browser_bin or find_browser_pdf_binary()
            if browser_exe:
                ok = compile_html_to_pdf(
                    render_paper_html(
                        paper, display_name, role="review",
                        answer_placement=placement,
                        local_file_uris=True, print_mode=True),
                    pdf_path, browser_bin=browser_exe)
                if ok:
                    backend = "browser_katex"
                else:
                    pdf_path.unlink(missing_ok=True)
                    warnings.append(
                        "无头浏览器 KaTeX PDF 导出未完成，已自动降级为 reportlab。")
        if backend == "none":
            ok, _err = _build_reportlab_pdf(
                review_md, pdf_path,
                _paper_title_text(paper, display_name, "考前自选复习卷"))
            if ok:
                backend = "reportlab"
            else:
                pdf_path.unlink(missing_ok=True)
                warnings.append(
                    "PDF 后端不可用，已导出复习卷 Markdown 与离线打印 HTML。")

    return {
        "pdf_backend": backend,
        "answer_placement": placement,
        "paths": {
            "review_md": str(md_path),
            "review_html": str(html_path),
            "review_pdf": str(pdf_path) if backend != "none" else "",
        },
        "warnings": warnings,
    }
