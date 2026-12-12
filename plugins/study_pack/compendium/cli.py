# -*- coding: utf-8 -*-
"""命令行入口：python -m src.compendium build ..."""
from __future__ import annotations

import argparse
import json
import sys

from ..bricks.library import BricksError
from src.common.workspace import WorkspaceError
from src.contracts.models import ContractError
from .compiler import CompendiumError, build_cheatsheet


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.compendium",
        description="浓缩速查表与薄弱点汇编编译器")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build", help="编译固定文件名速查表（原子覆盖）")
    build.add_argument("--data-dir", default=None)
    build.add_argument("--course", required=True, help="course_slug")
    build.add_argument("--only-kinds", default="",
                       help="只收录指定类型，如 theorem,pitfall")
    build.add_argument("--weak-only", action="store_true",
                       help="主输出仅收录薄弱砖块")
    build.add_argument("--no-pdf", action="store_true", help="跳过 PDF 编译")
    build.add_argument("--timeout", type=int, default=600,
                       help="单次 XeLaTeX 超时秒数")
    build.add_argument("--json", action="store_true")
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
        only_kinds = [part.strip() for part in args.only_kinds.split(",")
                      if part.strip()]
        result = build_cheatsheet(
            data_dir=args.data_dir, course=args.course,
            only_kinds=only_kinds, weak_only=args.weak_only,
            build_pdf=not args.no_pdf, timeout=args.timeout)
    except (WorkspaceError, ContractError, BricksError, CompendiumError,
            OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"✔ 速查表已编译：{result['course_slug']}"
              f"（{result['counts']['bricks']} 块 / 薄弱 "
              f"{result['counts']['weak_bricks']} 块）")
        for key in ("markdown", "tex", "pdf", "weak_markdown", "weak_tex",
                    "weak_pdf"):
            path = result["outputs"].get(key)
            if path:
                print(f"  {key}: {path}")
        print(f"  PDF 状态：{result['pdf']['status']}"
              f"（保留旧 PDF：{result['pdf']['preserved_previous_pdf']}）")
        for entry in result["sync"]:
            print(f"  同步 -> {entry['target']}")
        for warning in result["warnings"]:
            print(f"  ! {warning}")
    return 0
