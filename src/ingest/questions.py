# -*- coding: utf-8 -*-
"""题集解析：Markdown / JSON -> ParsedQuestion。

Markdown 题集约定（详见 docs/data-contracts.md）：

    ## 题目 1：<title>
    tags: 极限, epsilon-delta
    difficulty: 2

    <题干 Markdown…>

    ### 答案
    <答案 Markdown…>

    ### 提示 1
    …
    ### 提示 2
    …
    ### 提示 3
    …
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path


class IngestError(RuntimeError):
    """入库管线错误。"""


TITLE_PREFIX_RE = re.compile(r"^(?:题目|question|q)\s*\d*\s*[:：.、]?\s*", re.I)
TAGS_RE = re.compile(r"^\s*(?:tags|标签)\s*[:：]\s*(.+?)\s*$", re.I)
CHAPTER_RE = re.compile(r"^\s*(?:chapter|章节|章)\s*[:：]\s*(.+?)\s*$", re.I)
BRICKS_RE = re.compile(r"^\s*(?:bricks|砖块|brick_ids)\s*[:：]\s*(.+?)\s*$", re.I)
DIFFICULTY_RE = re.compile(r"^\s*(?:difficulty|难度)\s*[:：]\s*(\d+)\s*$", re.I)
ANSWER_HEADING_RE = re.compile(
    r"^###\s*(?:答案|参考答案|解析|answer|solution)\s*[:：]?\s*$", re.I)
HINT_HEADING_RE = re.compile(
    r"^###\s*(?:提示|hint)\s*([1-3一二三])?\s*[:：]?\s*$", re.I)
TAG_SPLIT_RE = re.compile(r"[,，、;；\s]+")
HINT_LEVELS = {"1": 0, "一": 0, "2": 1, "二": 1, "3": 2, "三": 2}


@dataclass
class ParsedQuestion:
    title: str = ""
    chapter: str = ""
    stem_md: str = ""
    answer_md: str = ""
    hints: list[str] = field(default_factory=lambda: ["", "", ""])
    tags: list[str] = field(default_factory=list)
    brick_ids: list[str] = field(default_factory=list)
    difficulty: int = 1
    question_id: str = ""
    source_ref: str = ""


def _int(value, default: int = 1) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _tags(value) -> list[str]:
    if isinstance(value, (list, tuple)):
        raw = [str(item) for item in value]
    elif isinstance(value, str):
        raw = TAG_SPLIT_RE.split(value)
    else:
        raw = []
    tags: list[str] = []
    for item in raw:
        tag = item.strip()
        if tag and tag not in tags:
            tags.append(tag)
    return tags


def _hints3(value) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    hints: list[str] = []
    for item in value:
        if item is None:
            continue
        text = str(item).strip()
        if not text or text.casefold() == "none":
            continue
        hints.append(text)
        if len(hints) == 3:
            break
    return hints


def _split_blocks(text: str) -> list[tuple[str | None, list[str]]]:
    blocks: list[tuple[str | None, list[str]]] = []
    heading: str | None = None
    lines: list[str] = []
    started = False
    for line in text.splitlines():
        if line.startswith("## ") and not line.startswith("### "):
            if started:
                blocks.append((heading, lines))
            heading = line[3:].strip()
            lines = []
            started = True
        else:
            lines.append(line)
    if started:
        blocks.append((heading, lines))
    if not blocks:
        blocks = [(None, text.splitlines())]
    return blocks


def _clean_title(heading: str | None, fallback: str) -> str:
    raw = (heading or "").strip().strip("#").strip()
    title = TITLE_PREFIX_RE.sub("", raw).strip(" ：:.-—")
    return title or fallback


def _parse_block(heading: str | None, lines: list[str],
                 fallback: str) -> ParsedQuestion:
    title = _clean_title(heading, fallback)
    tags: list[str] = []
    chapter = ""
    brick_ids: list[str] = []
    difficulty = 1
    cursor = 0
    while cursor < len(lines):
        line = lines[cursor]
        if not line.strip():
            cursor += 1
            continue
        match = TAGS_RE.match(line)
        if match:
            tags = _tags(match.group(1))
            cursor += 1
            continue
        match = CHAPTER_RE.match(line)
        if match:
            chapter = match.group(1).strip()
            cursor += 1
            continue
        match = BRICKS_RE.match(line)
        if match:
            brick_ids = _tags(match.group(1))
            cursor += 1
            continue
        match = DIFFICULTY_RE.match(line)
        if match:
            difficulty = _int(match.group(1), 1)
            cursor += 1
            continue
        break

    stem: list[str] = []
    answer: list[str] = []
    hint_buffers: list[list[str]] = [[], [], []]
    mode = "stem"
    hint_cursor = 0
    unnumbered_hints = 0
    for line in lines[cursor:]:
        if ANSWER_HEADING_RE.match(line):
            mode = "answer"
            continue
        match = HINT_HEADING_RE.match(line)
        if match:
            level = match.group(1)
            if level in HINT_LEVELS:
                hint_cursor = HINT_LEVELS[level]
            else:
                hint_cursor = min(unnumbered_hints, 2)
                unnumbered_hints += 1
            mode = "hint"
            continue
        if mode == "stem":
            stem.append(line)
        elif mode == "answer":
            answer.append(line)
        else:
            hint_buffers[hint_cursor].append(line)

    return ParsedQuestion(
        title=title,
        chapter=chapter,
        stem_md="\n".join(stem).strip(),
        answer_md="\n".join(answer).strip(),
        hints=["\n".join(buffer).strip() for buffer in hint_buffers],
        tags=tags,
        brick_ids=brick_ids,
        difficulty=difficulty,
    )


def parse_markdown_questions(text: str, source_name: str = "") -> list[ParsedQuestion]:
    fallback = Path(source_name).stem if source_name else "question"
    questions: list[ParsedQuestion] = []
    for heading, lines in _split_blocks(text):
        parsed = _parse_block(heading, lines, fallback)
        if parsed.stem_md.strip():
            questions.append(parsed)
    return questions


def parse_json_questions(text: str, source_name: str = "") -> list[ParsedQuestion]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise IngestError(f"{source_name or 'JSON 输入'} 不是合法 JSON：{exc}") from exc
    if isinstance(data, dict):
        items = data.get("questions") if isinstance(data.get("questions"), list) else [data]
    elif isinstance(data, list):
        items = data
    else:
        raise IngestError(f"{source_name or 'JSON 输入'} 顶层必须是对象或数组。")
    questions: list[ParsedQuestion] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        stem = item.get("stem_md") or item.get("stem") or item.get("question") or ""
        answer = item.get("answer_md") or item.get("answer") or item.get("solution") or ""
        hints_raw = item.get("hints")
        if isinstance(hints_raw, list):
            raw_hints = hints_raw
        else:
            raw_hints = [item.get("hint1"), item.get("hint2"), item.get("hint3")]
        hints = _hints3(raw_hints)
        questions.append(ParsedQuestion(
            title=str(item.get("title") or "").strip(),
            chapter=str(item.get("chapter") or "").strip(),
            stem_md=str(stem),
            answer_md=str(answer),
            hints=hints,
            tags=_tags(item.get("tags")),
            brick_ids=_tags(item.get("brick_ids")),
            difficulty=_int(item.get("difficulty"), 1),
            question_id=str(item.get("question_id") or item.get("id") or "").strip(),
            source_ref=str(item.get("source_ref") or "").strip(),
        ))
    return questions
