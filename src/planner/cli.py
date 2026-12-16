# -*- coding: utf-8 -*-
"""命令行入口：python -m src.planner <ddl|ics|brief>"""
from __future__ import annotations

import argparse
import json
import sys

from ..common.workspace import Workspace, WorkspaceError
from ..contracts.models import ContractError
from .brief import build_brief
from .ddl import (PlannerError, add_ddl, complete_ddl, delete_ddl, list_ddls,
                  update_ddl)
from .ics import build_calendar


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--json", action="store_true")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.planner",
        description="日程与晨间简报规划器")
    sub = parser.add_subparsers(dest="command", required=True)

    ddl = sub.add_parser("ddl", help="DDL 增删改查 / 完成 / 分级筛选")
    ddl_sub = ddl.add_subparsers(dest="ddl_command", required=True)

    listing = ddl_sub.add_parser("list", help="列出 DDL")
    _add_common(listing)
    listing.add_argument("--bucket", default="all",
                         choices=("all", "pending", "overdue", "24h", "7d"))

    add = ddl_sub.add_parser("add", help="新增 DDL")
    _add_common(add)
    add.add_argument("--course", default="")
    add.add_argument("--title", required=True)
    add.add_argument("--due", required=True)
    add.add_argument("--start-at", dest="start_at", default="")
    add.add_argument("--kind", default="")
    add.add_argument("--place", default="")
    add.add_argument("--link", default="")
    add.add_argument("--note", default="")
    add.add_argument("--source-label", default="")
    add.add_argument("--time-precision", default="")

    update = ddl_sub.add_parser("update", help="更新 DDL 字段")
    _add_common(update)
    update.add_argument("--id", type=int, required=True)
    update.add_argument("--course")
    update.add_argument("--title")
    update.add_argument("--due")
    update.add_argument("--start-at", dest="start_at")
    update.add_argument("--status")
    update.add_argument("--kind")
    update.add_argument("--place")
    update.add_argument("--link")
    update.add_argument("--note")
    update.add_argument("--source-label", dest="source_label")
    update.add_argument("--time-precision", dest="time_precision")

    complete = ddl_sub.add_parser("complete", help="标记完成")
    _add_common(complete)
    complete.add_argument("--id", type=int, required=True)
    complete.add_argument("--by", default="manual")

    delete = ddl_sub.add_parser("delete", help="删除 DDL（需 --yes）")
    _add_common(delete)
    delete.add_argument("--id", type=int, required=True)
    delete.add_argument("--yes", action="store_true")

    ics = sub.add_parser("ics", help="导出 RFC 5545 日历并同步")
    _add_common(ics)
    ics.add_argument("--out", default="")
    ics.add_argument("--no-sync", action="store_true")
    ics.add_argument("--force-sync", action="store_true")

    brief = sub.add_parser("brief", help="生成晨间复习简报")
    _add_common(brief)
    brief.add_argument("--date", default="")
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
        ddls_path = workspace.root / "ddls.json"
        if args.command == "ddl":
            if args.ddl_command == "list":
                result = {"ok": True, "task": "planner-ddl-list",
                          "items": list_ddls(ddls_path, bucket=args.bucket)}
            elif args.ddl_command == "add":
                result = {"ok": True, "task": "planner-ddl-add",
                          "item": add_ddl(
                              ddls_path, course=args.course, title=args.title,
                              due=args.due, start_at=args.start_at,
                              kind=args.kind, place=args.place,
                              link=args.link, note=args.note,
                              source_label=args.source_label,
                              time_precision=args.time_precision)}
            elif args.ddl_command == "update":
                fields = {key: getattr(args, key) for key in (
                    "course", "title", "due", "start_at", "status", "kind",
                    "place", "link", "note", "source_label",
                    "time_precision")
                    if getattr(args, key) is not None}
                result = {"ok": True, "task": "planner-ddl-update",
                          "item": update_ddl(ddls_path, args.id, **fields)}
            elif args.ddl_command == "complete":
                result = {"ok": True, "task": "planner-ddl-complete",
                          "item": complete_ddl(ddls_path, args.id, by=args.by)}
            else:
                if not args.yes:
                    raise PlannerError("删除操作需要显式 --yes 确认。")
                result = {"ok": True, "task": "planner-ddl-delete",
                          "item": delete_ddl(ddls_path, args.id)}
        elif args.command == "ics":
            result = build_calendar(
                workspace, out_path=args.out or None,
                sync=not args.no_sync, force_sync=args.force_sync)
        else:
            result = build_brief(workspace.root, date=args.date or None)
    except (WorkspaceError, ContractError, PlannerError, ValueError,
            OSError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "ddl":
        if args.ddl_command == "list":
            items = result["items"]
            print(f"DDL（{args.bucket}）：{len(items)} 条")
            for item in items:
                print(f"  #{item['id']} [{item['status']}] {item['title']} · "
                      f"{item['due']}（{item.get('course') or '未分课程'}）")
        elif args.ddl_command == "delete":
            print(f"✔ 已删除 DDL #{result['item']['id']}")
        else:
            item = result["item"]
            print(f"✔ DDL #{item['id']}：{item['title']} · {item['due']}"
                  f"（{item['status']}）")
    elif args.command == "ics":
        counts = result["counts"]
        print(f"✔ 日历已生成：{result['ics_path']}")
        print(f"  DDL {counts['ddl_events']} 个 / 考试 {counts['exam_events']} 个")
        if result["sync"].get("external"):
            print(f"  外部同步 -> {result['sync']['external']}")
        print(f"  Gist：{result['sync']['gist']['status']}")
        for warning in result["warnings"]:
            print(f"  ! {warning}")
    else:
        counts = result["counts"]
        print(f"✔ 晨间简报：{result['date']} {result['weekday']}"
              f"（逾期 {counts['overdue']} / 24h {counts['within_24h']} / "
              f"7d {counts['within_7d']}）")
        for key, path in result["paths"].items():
            print(f"  {key}: {path}")
        if result["html_degraded"]:
            print("  ! 未安装可选 markdown 依赖，HTML 以纯文本预览降级。")
    return 0
