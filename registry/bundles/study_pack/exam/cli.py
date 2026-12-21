# -*- coding: utf-8 -*-
"""命令行入口：python -m src.exam <paper|hint|grade|stats>"""
from __future__ import annotations

import argparse
import json
import sys

from src.common.workspace import Workspace, WorkspaceError
from src.contracts.models import ContractError
from .engine import ExamError, create_paper, exam_stats, grade_answer, reveal_hint


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.exam",
        description="模拟自测引擎")
    sub = parser.add_subparsers(dest="command", required=True)

    paper = sub.add_parser("paper", help="抽题生成模拟试卷")
    paper.add_argument("--data-dir", default=None)
    paper.add_argument("--course", required=True)
    paper.add_argument("--chapter", action="append", default=[],
                       help="章节过滤（可重复）")
    paper.add_argument("--tags", default="", help="标签过滤，逗号分隔")
    paper.add_argument("--limit", type=int, default=0, help="题量（0=默认）")
    paper.add_argument("--mode", default="written", choices=("written", "oj"))
    paper.add_argument("--duration", type=int, default=0,
                       help="限时分钟（0=默认）")
    paper.add_argument("--seed", type=int, default=None, help="抽题随机种子")
    paper.add_argument("--include-prereq", action="store_true",
                       help="显式拉入 prereq 先导工具区题目；默认仅 core，excluded 永远过滤")
    paper.add_argument("--json", action="store_true")

    hint = sub.add_parser("hint", help="展开第 N 级渐进提示")
    hint.add_argument("--data-dir", default=None)
    hint.add_argument("--course", required=True)
    hint.add_argument("--question", required=True)
    hint.add_argument("--level", type=int, required=True, choices=(1, 2, 3))
    hint.add_argument("--json", action="store_true")

    grade = sub.add_parser("grade", help="记录答题结果并联动错题本/掌握度")
    grade.add_argument("--data-dir", default=None)
    grade.add_argument("--course", required=True)
    grade.add_argument("--question", required=True)
    grade.add_argument("--result", required=True, choices=("wrong", "correct"))
    grade.add_argument("--note", default="")
    grade.add_argument("--json", action="store_true")

    stats = sub.add_parser("stats", help="题库 / 错题 / 掌握度统计")
    stats.add_argument("--data-dir", default=None)
    stats.add_argument("--course", required=True)
    stats.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
    args = _parser().parse_args(argv)
    try:
        workspace = Workspace.open(args.data_dir)
        workspace.binding(args.course)
        course_dir = workspace.course_dir(args.course)
        if args.command == "paper":
            tags = [part.strip() for part in args.tags.split(",") if part.strip()]
            result = create_paper(
                course_dir, args.course, chapters=args.chapter, tags=tags,
                limit=args.limit or None, mode=args.mode,
                duration_min=args.duration or None, seed=args.seed,
                include_prereq=bool(args.include_prereq))
        elif args.command == "hint":
            result = reveal_hint(course_dir, args.question, args.level)
        elif args.command == "grade":
            result = grade_answer(course_dir, args.course, args.question,
                                  result=args.result, note=args.note)
        else:
            result = exam_stats(course_dir)
    except (WorkspaceError, ContractError, ExamError, ValueError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "paper":
        paper = result["paper"]
        print(f"✔ 试卷已生成：{paper['exam_id']}")
        print(f"  模式 {paper['mode']} · 限时 {paper['duration_min']} 分钟 · "
              f"{paper['counts']['questions']} 题 / {paper['counts']['points_total']} 分")
        print(f"  文件：{result['paths']['markdown']}")
        for warning in paper["warnings"]:
            print(f"  ! {warning}")
    elif args.command == "hint":
        print(f"提示 {result['level']}/{result['total_levels']}："
              f"{result['hint'] or '（该级提示为空）'}")
    elif args.command == "grade":
        print(f"✔ 已记录：{result['question_id']} -> {result['result']}")
        if result["wrong_book"]:
            print(f"  错题本计数：{result['wrong_book']['wrong_count']}")
        if result["linked_bricks"]:
            print("  联动砖块：" + "、".join(result["linked_bricks"]))
        for warning in result["warnings"]:
            print(f"  ! {warning}")
    else:
        counts = result["mastery_counts"]
        print(f"题库 {result['questions']} 题 / 错题 {result['wrong_questions']} 条 / "
              f"砖块 {result['bricks']} 块")
        print(f"掌握度：红 {counts['red']} / 黄 {counts['yellow']} / "
              f"绿 {counts['green']} / 未评 {counts['unrated']}")
    return 0
