# -*- coding: utf-8 -*-
"""速查表渲染：Markdown 降级版 + 安全双栏 LaTeX 版。"""
from __future__ import annotations

from typing import Any

from .layout import render_two_columns, split_top_level_blocks
from .sanitize import escape_text, sanitize_body

KIND_LABELS = {
    "definition": "定义", "theorem": "定理", "method": "方法",
    "example": "例题", "pitfall": "易错", "code": "代码",
    "note": "笔记", "analysis": "分析",
}
STATUS_LABELS = {"red": "红", "yellow": "黄", "green": "绿", "": "未评"}

PREAMBLE = r"""\documentclass[9pt,a4paper]{ctexart}
\usepackage[margin=1.15cm]{geometry}
\usepackage{amsmath,amssymb}
\usepackage{multicol}
\usepackage{enumitem}
\usepackage{listings}
\pagestyle{empty}
\setlength{\parindent}{0pt}
\setlength{\parskip}{1pt plus 0.5pt}
\setlength{\columnsep}{0.5cm}
\setlength{\columnseprule}{0.25pt}
\setlength{\abovedisplayskip}{2pt plus 1pt}
\setlength{\belowdisplayskip}{2pt plus 1pt}
\lstset{basicstyle=\ttfamily\scriptsize,breaklines=true,columns=fullflexible,frame=none}
\begin{document}
"""


def group_by_lecture(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for item in items:
        brick = item["brick"]
        stem = str(brick.get("lecture_stem") or "")
        if current is None or current["stem"] != stem:
            current = {
                "stem": stem,
                "title": str(item.get("lecture_title") or brick.get("lecture_title")
                             or stem),
                "date": str(item.get("lecture_date") or brick.get("date") or ""),
                "items": [],
            }
            groups.append(current)
        current["items"].append(item)
    return groups


def render_markdown(display_name: str, course_slug: str,
                    items: list[dict[str, Any]], *, suffix: str,
                    filters_text: str, generated_at: str) -> str:
    lines = [
        f"# {display_name} · {suffix}",
        "",
        "> 由 FolioForge 自动生成；固定文件名，重复构建会原子覆盖更新。",
        "",
        f"- 课程：`{course_slug}`",
        f"- 生成时间：{generated_at}",
        f"- 筛选：{filters_text or '全部砖块'}",
        f"- 覆盖砖块：{len(items)}",
        "",
    ]
    for group in group_by_lecture(items):
        label = " · ".join(part for part in (group["date"], group["title"]) if part)
        lines += [f"## {label}", ""]
        for item in group["items"]:
            brick = item["brick"]
            kind_label = KIND_LABELS.get(str(brick.get("kind") or ""), "砖块")
            status_label = STATUS_LABELS.get(item.get("status") or "", "未评")
            title = str(brick.get("title") or brick.get("brick_id") or "")
            body = str(brick.get("body_md") or "").strip()
            lines += [f"### {title} `[{kind_label}]`（{status_label}）", "", body, ""]
    return "\n".join(lines).rstrip() + "\n"


def _brick_tex(item: dict[str, Any], warnings: list[str]) -> str:
    brick = item["brick"]
    title = escape_text(str(brick.get("title") or brick.get("brick_id") or ""))
    kind_label = KIND_LABELS.get(str(brick.get("kind") or ""), "砖块")
    status_label = STATUS_LABELS.get(item.get("status") or "", "未评")
    body_tex, body_warnings, error = sanitize_body(
        str(brick.get("body_tex") or ""))
    warnings.extend(
        f"{brick.get('brick_id')}：{message}" for message in body_warnings)
    if error or not body_tex:
        if error:
            warnings.append(f"{brick.get('brick_id')}：正文不平衡（{error}），已省略。")
        body_tex = r"\textit{（正文含不平衡的 TeX 分组或为空，已省略。）}"
    header = (f"\\textbf{{{title}}}\\hfill"
              f"{{\\scriptsize {kind_label} · {status_label}}}\\par\n")
    return header + body_tex + "\n\\smallskip\n"


def render_tex(display_name: str, items: list[dict[str, Any]], *, suffix: str,
               subtitle: str, warnings: list[str]) -> str:
    """砖块为原子单元的深度安全双栏 LaTeX。

    每个砖块（标题 + 正文）先经净化与平衡校验，再作为不可拆分的顶层块
    参与分栏；小节标题与首块合并为同一原子，避免标题落在栏底。
    """
    atoms: list[str] = []
    pending_header: str | None = None
    current_stem = None
    for item in items:
        brick = item["brick"]
        stem = str(brick.get("lecture_stem") or "")
        if stem != current_stem:
            current_stem = stem
            label = " · ".join(
                part for part in (str(item.get("lecture_date") or ""),
                                  str(item.get("lecture_title") or stem)) if part)
            pending_header = (
                f"{{\\small\\bfseries {escape_text(label)}}}\\par\\medskip\n")
        brick_atom = _brick_tex(item, warnings)
        if pending_header is not None:
            atoms.append(pending_header + brick_atom)
            pending_header = None
        else:
            atoms.append(brick_atom)
    if pending_header is not None:
        atoms.append(pending_header)

    safe_atoms: list[str] = []
    for atom in atoms:
        if not atom.strip():
            continue
        pieces = split_top_level_blocks(atom)
        safe_atoms.append("".join(pieces))
    columns = render_two_columns(safe_atoms)
    title = (f"\\begin{{center}}\n{{\\Large\\bfseries {escape_text(display_name)}"
             f" · {escape_text(suffix)}}}\\\\[2pt]\n"
             f"{{\\scriptsize {escape_text(subtitle)}}}\n\\end{{center}}\n"
             "\\smallskip\n")
    return PREAMBLE + title + columns + "\\end{document}\n"
