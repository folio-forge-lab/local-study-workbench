# -*- coding: utf-8 -*-
"""命令行入口：python -m src.bricks <build|search|sprint|review|feynman|stats>"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.common.workspace import Workspace, WorkspaceError
from src.contracts.models import ContractError
from .library import BricksError, build_library, find_brick, load_library, \
    search_bricks
from .llm import feynman_check, resolve_llm, semantic_complete
from .mastery import daily_sprint, mastery_stats, schedule_review


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.bricks",
        description="确定性知识砖块引擎")
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", help="从 sessions_index 只读切分讲义并重建砖块")
    build.add_argument("--data-dir", default=None)
    build.add_argument("--course", required=True, help="course_slug")
    build.add_argument("--dry-run", action="store_true", help="只预览不写盘")
    build.add_argument("--json", action="store_true")

    search = sub.add_parser("search", help="按关键词/章节/类型检索砖块")
    search.add_argument("--data-dir", default=None)
    search.add_argument("--course", required=True)
    search.add_argument("--query", default="")
    search.add_argument("--kind", default="", help="如 theorem,pitfall")
    search.add_argument("--section", default="")
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--semantic", action="store_true",
                        help="启用语义补全钩子（无 LLM 时用本地规则）")
    search.add_argument("--json", action="store_true")

    sprint = sub.add_parser("sprint", help="每日冲刺拆包（到期红黄 + 新砖）")
    sprint.add_argument("--data-dir", default=None)
    sprint.add_argument("--course", required=True)
    sprint.add_argument("--limit", type=int, default=12)
    sprint.add_argument("--json", action="store_true")

    review = sub.add_parser("review", help="按 again/hard/good 调度一次复习")
    review.add_argument("--data-dir", default=None)
    review.add_argument("--course", required=True)
    review.add_argument("--brick-id", required=True)
    review.add_argument("--rating", required=True,
                        help="again / hard / good 或 忘 / 模糊 / 会")
    review.add_argument("--json", action="store_true")

    feynman = sub.add_parser("feynman", help="费曼自测批改（可选 LLM 增强）")
    feynman.add_argument("--data-dir", default=None)
    feynman.add_argument("--course", required=True)
    feynman.add_argument("--brick-id", required=True)
    feynman.add_argument("--answer", default="", help="费曼解释文本")
    feynman.add_argument("--answer-file", default="", help="从文件读取解释")
    feynman.add_argument("--no-llm", action="store_true",
                         help="强制本地规则自检")
    feynman.add_argument("--json", action="store_true")

    stats = sub.add_parser("stats", help="掌握度统计")
    stats.add_argument("--data-dir", default=None)
    stats.add_argument("--course", required=True)
    stats.add_argument("--json", action="store_true")
    return parser


def _workspace(args: argparse.Namespace) -> Workspace:
    return Workspace.open(args.data_dir)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
    args = _build_parser().parse_args(argv)
    try:
        workspace = _workspace(args)
        course_dir = workspace.course_dir(args.course)
        workspace.binding(args.course)
        if args.command == "build":
            result = build_library(workspace, args.course, dry_run=args.dry_run)
        elif args.command == "search":
            if args.semantic:
                library = load_library(course_dir)
                llm = resolve_llm(workspace)
                hits = semantic_complete(args.query, library["bricks"], llm=llm,
                                         limit=args.limit)
            else:
                hits = search_bricks(course_dir, args.query, kind=args.kind,
                                     section=args.section, limit=args.limit)
            result = {"ok": True, "task": "bricks-search",
                      "query": args.query, "hits": hits}
        elif args.command == "sprint":
            result = daily_sprint(course_dir, limit=args.limit)
        elif args.command == "review":
            result = {"ok": True, "task": "bricks-review", "record":
                      schedule_review(
                          workspace.paths(args.course)["mastery"],
                          args.brick_id, args.rating,
                          course_id=args.course)}
        elif args.command == "feynman":
            brick = find_brick(course_dir, args.brick_id)
            if brick is None:
                raise BricksError(f"未找到砖块：{args.brick_id}")
            answer = args.answer
            if args.answer_file:
                answer = Path(args.answer_file).expanduser().read_text(
                    encoding="utf-8-sig")
            llm = None if args.no_llm else resolve_llm(workspace)
            result = feynman_check(brick, answer, llm=llm)
        else:
            result = mastery_stats(course_dir)
    except (WorkspaceError, ContractError, BricksError, ValueError,
            OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "build":
        print(f"✔ 砖块库已重建：{args.course}"
              f"（{'预览' if result['dry_run'] else '已写入'}）")
        for item in result["built"]:
            print(f"  {item['lecture_stem']}：{item['brick_count']} 块")
        for warning in result["warnings"]:
            print(f"  ! {warning}")
    elif args.command == "search":
        print(f"检索「{result['query']}」：{len(result['hits'])} 条")
        for hit in result["hits"]:
            print(f"  [{hit['score']}] {hit['brick_id']} · {hit['title']}"
                  f"（{hit['kind']}）")
    elif args.command == "sprint":
        print(f"✔ 今日冲刺：{args.course} · 选中 {result['counts']['selected']} 块")
        for item in result["items"]:
            print(f"  [{item['status_label']}] {item['brick_id']} · "
                  f"{item['title']}（{item['reason']}）")
    elif args.command == "review":
        record = result["record"]
        print(f"✔ 已调度：{record['brick_id']} · {record['rating']} -> "
              f"{record['status']}，下次 {record['next_review_at']}")
    elif args.command == "feynman":
        print(f"评级：{result['rating']}（来源：{result['source']}）")
        print(result["feedback"])
    else:
        counts = result["counts"]
        print(f"掌握度：红 {counts['red']} / 黄 {counts['yellow']} / "
              f"绿 {counts['green']} / 未评 {counts['unrated']}")
    return 0
