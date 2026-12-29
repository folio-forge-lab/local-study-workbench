# -*- coding: utf-8 -*-
"""模拟考引擎。"""
from .engine import (  # noqa: F401
    ExamError,
    create_paper,
    exam_stats,
    grade_answer,
    reveal_hint,
    scope_allowed,
    select_custom_questions,
    select_questions,
)
from .paper_render import (  # noqa: F401
    DEFAULT_BLANK_LINES,
    MAX_BLANK_LINES,
    MIN_BLANK_LINES,
    clamp_blank_lines,
    export_dual_papers,
    render_paper_tex,
    render_student_markdown,
    render_teacher_markdown,
    split_stem_and_answer,
)

__all__ = [
    "DEFAULT_BLANK_LINES",
    "ExamError",
    "MAX_BLANK_LINES",
    "MIN_BLANK_LINES",
    "clamp_blank_lines",
    "create_paper",
    "exam_stats",
    "export_dual_papers",
    "grade_answer",
    "render_paper_tex",
    "render_student_markdown",
    "render_teacher_markdown",
    "reveal_hint",
    "scope_allowed",
    "select_custom_questions",
    "select_questions",
    "split_stem_and_answer",
]
