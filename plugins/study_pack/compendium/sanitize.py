# -*- coding: utf-8 -*-
"""LaTeX 净化器与平衡性检查。

迁移自上游 ``tex_sanitizer`` / ``notes_theme`` 的核心思想：
危险命令整行移除、控制字符清理、环境 / 分组 / 花括号深度平衡校验。
任何不平衡的片段都会被上层丢弃并降级为纯文本提示，避免跨栏断组导致
XeLaTeX 编译失败。
"""
from __future__ import annotations

import re

UNSAFE_RE = re.compile(
    r"\\(?:immediate\s*)?(?:write18|input|include|openin|openout|read|"
    r"catcode|def|gdef|edef|xdef|directlua|special|lstinputlisting|"
    r"verbatiminput)\b")
TOKEN_RE = re.compile(
    r"\\(begin|end)\s*\{([^{}\r\n]+)\}"
    r"|\\(begingroup|endgroup|bgroup|egroup)(?![A-Za-z])"
    r"|(?<!\\)([{}])")
COMMENT_RE = re.compile(r"(?<!\\)%.*$")
ESCAPE_MAP = {
    "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "#": r"\#",
    "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


class UnsafeTeX(ValueError):
    pass


def strip_comment(line: str) -> str:
    return COMMENT_RE.sub("", line)


def escape_text(text: str) -> str:
    return "".join(ESCAPE_MAP.get(char, char) for char in str(text or ""))


def balance_error(text: str) -> str | None:
    """返回 None 表示深度平衡；否则返回人类可读的错误位置。"""
    env_stack: list[str] = []
    brace_depth = 0
    group_depth = 0
    for lineno, line in enumerate(str(text or "").splitlines(), 1):
        for match in TOKEN_RE.finditer(strip_comment(line)):
            if match.group(1) == "begin":
                env_stack.append(match.group(2))
            elif match.group(1) == "end":
                name = match.group(2)
                if env_stack and env_stack[-1] == name:
                    env_stack.pop()
                elif name in env_stack:
                    while env_stack and env_stack[-1] != name:
                        env_stack.pop()
                    if env_stack:
                        env_stack.pop()
                else:
                    return f"第 {lineno} 行：多余的 \\end{{{name}}}"
            elif match.group(3) == "begingroup":
                group_depth += 1
            elif match.group(3) == "endgroup":
                if group_depth == 0:
                    return f"第 {lineno} 行：多余的 \\endgroup"
                group_depth -= 1
            elif match.group(3) == "bgroup":
                brace_depth += 1
            elif match.group(3) == "egroup":
                if brace_depth == 0:
                    return f"第 {lineno} 行：多余的 \\egroup"
                brace_depth -= 1
            elif match.group(4) == "{":
                brace_depth += 1
            elif match.group(4) == "}":
                if brace_depth == 0:
                    return f"第 {lineno} 行：多余的 '}}'"
                brace_depth -= 1
    if env_stack:
        return "环境未闭合：" + "、".join(env_stack)
    if brace_depth:
        return f"花括号未闭合（剩余深度 {brace_depth}）"
    if group_depth:
        return f"分组未闭合（剩余深度 {group_depth}）"
    return None


def sanitize_body(text: str) -> tuple[str, list[str], str | None]:
    """移除危险命令并校验平衡；返回 (净化文本, 警告列表, 错误或 None)。"""
    warnings: list[str] = []
    kept: list[str] = []
    for lineno, line in enumerate(str(text or "").splitlines(), 1):
        if UNSAFE_RE.search(line):
            warnings.append(f"第 {lineno} 行包含不安全命令，已移除。")
            continue
        kept.append(line)
    clean = "\n".join(kept)
    clean = "".join(char for char in clean
                    if char in "\n\t" or ord(char) >= 32)
    error = balance_error(clean)
    return clean.strip(), warnings, error


def require_balanced(text: str) -> str:
    error = balance_error(text)
    if error:
        raise UnsafeTeX(error)
    return text
