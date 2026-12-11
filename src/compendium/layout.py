# -*- coding: utf-8 -*-
"""深度安全双栏排版。

核心沿用上游 ``notes_theme`` 的深度追踪思路：
逐行累计 ``\\begin/\\end``、``\\begingroup/\\endgroup``、``\\bgroup/\\egroup``
与花括号深度，只在**所有深度归零**时切分顶层块；再按字符权重把
平衡的顶层块贪心分配到左右两栏，并用 ``\\columnbreak`` 显式断栏，
从结构上杜绝跨栏断组。
"""
from __future__ import annotations

from .sanitize import TOKEN_RE, strip_comment


def split_top_level_blocks(content: str) -> list[str]:
    """按顶层边界切分文本，保证每个块自身分组平衡。"""
    blocks: list[str] = []
    buffer: list[str] = []
    env_stack: list[str] = []
    brace_depth = 0
    group_depth = 0
    for line in str(content or "").splitlines(keepends=True):
        buffer.append(line)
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
            elif match.group(3) == "begingroup":
                group_depth += 1
            elif match.group(3) == "endgroup":
                group_depth = max(0, group_depth - 1)
            elif match.group(3) == "bgroup":
                brace_depth += 1
            elif match.group(3) == "egroup":
                brace_depth = max(0, brace_depth - 1)
            elif match.group(4) == "{":
                brace_depth += 1
            elif match.group(4) == "}":
                brace_depth = max(0, brace_depth - 1)
        if not env_stack and brace_depth == 0 and group_depth == 0:
            blocks.append("".join(buffer))
            buffer = []
    if buffer:
        blocks.append("".join(buffer))
    return blocks


def split_two_columns(blocks: list[str]) -> tuple[list[str], list[str]]:
    """按字符权重把平衡块贪心分配到左右栏（确定性）。"""
    if not blocks:
        return [], []
    weights = [max(1, len(block)) for block in blocks]
    total = sum(weights)
    target = total / 2.0
    left: list[str] = []
    right: list[str] = []
    accumulated = 0
    for block, weight in zip(blocks, weights):
        if not right and (not left or accumulated < target):
            left.append(block)
            accumulated += weight
        else:
            right.append(block)
    if not right and len(left) > 1:
        right.insert(0, left.pop())
    if not left and right:
        left, right = right, left
    return left, right


def render_two_columns(blocks: list[str]) -> str:
    """用 multicols + 显式 columnbreak 输出双栏内容。"""
    if not blocks:
        return ""
    left, right = split_two_columns(blocks)
    parts = ["\\begin{multicols}{2}\n", "\\raggedcolumns\n"]
    parts.extend(left)
    if right:
        parts.append("\n\\columnbreak\n")
        parts.extend(right)
    parts.append("\n\\end{multicols}\n")
    return "".join(parts)
