# -*- coding: utf-8 -*-
"""命令行入口：python -m src.watchers <run|list>"""
from __future__ import annotations

import argparse
import json
import sys

from ..common.workspace import Workspace, WorkspaceError
from ..contracts.models import normalize_watch_rules
from .base import WatcherError
from .engine import run_watch


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.watchers",
        description="通用公开网页监控器")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="抓取规则并合并事件/DDL")
    run.add_argument("--data-dir", default=None)
    run.add_argument("--target", action="append", default=[],
                     help="只运行指定名称的目标（可重复）")
    run.add_argument("--force", action="store_true", help="忽略最小轮询间隔")
    run.add_argument("--dry-run", action="store_true", help="只预览不写盘")
    run.add_argument("--json", action="store_true")
    show = sub.add_parser("list", help="列出监控规则（不联网）")
    show.add_argument("--data-dir", default=None)
    show.add_argument("--json", action="store_true")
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
        if args.command == "run":
            result = run_watch(
                workspace.root, targets=args.target, force=args.force,
                dry_run=args.dry_run)
        else:
            rules_path = workspace.root / "watch_rules.json"
            if not rules_path.is_file():
                raise WatcherError(f"监控规则不存在：{rules_path}")
            rules = normalize_watch_rules(
                json.loads(rules_path.read_text(encoding="utf-8-sig")))
            result = {
                "ok": True,
                "task": "watchers-list",
                "enabled": rules["enabled"],
                "targets": rules["targets"],
            }
    except (WorkspaceError, WatcherError, OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "list":
        print(f"监控规则：{'启用' if result['enabled'] else '停用'}"
              f"（{len(result['targets'])} 个目标）")
        for target in result["targets"]:
            print(f"  [{target.get('type') or 'auto'}] {target.get('name')}"
                  f" -> {target.get('url') or target.get('repo') or ''}")
    else:
        counts = result["counts"]
        print(f"✔ 监控完成：{counts['executed']}/{counts['targets']} 个目标执行")
        print(f"  新增事件 {counts['events']} 条 / 新增 DDL {counts['ddls']} 条 / "
              f"重复 {counts['duplicates']} 条")
        for report in result["targets"]:
            flag = {"ok": "✓", "error": "✗", "skipped_interval": "-"}.get(
                report["status"], "?")
            print(f"  {flag} {report['name']}：{report['status']}"
                  f"（抓取 {report['fetched']}，新增 {report['new_events']}）")
        for warning in result["warnings"]:
            print(f"  ! {warning}")
    return 0
