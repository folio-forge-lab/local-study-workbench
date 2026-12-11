# -*- coding: utf-8 -*-
"""命令行入口：python -m src.notifier <queue|confirm|reject|flush|channels>"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..common.workspace import Workspace, WorkspaceError
from .channels import (CHANNEL_NAMES, NotifierError, describe_channels, flush)
from .queue import (enqueue, fold_digest, list_queue, pending_confirms,
                    resolve_confirm)


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--json", action="store_true")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.notifier",
        description="多通道分级通知队列")
    sub = parser.add_subparsers(dest="command", required=True)

    queue = sub.add_parser("queue", help="通知队列操作")
    queue_sub = queue.add_subparsers(dest="queue_command", required=True)

    add = queue_sub.add_parser("add", help="入队一条通知")
    _add_common(add)
    add.add_argument("--content", default="")
    add.add_argument("--content-file", default="")
    add.add_argument("--priority", default="normal",
                     choices=("urgent", "normal", "digest"))
    add.add_argument("--target", default="")
    add.add_argument("--tag", default="")
    add.add_argument("--key", default="", help="去重键（同键防抖）")
    add.add_argument("--title", default="")
    add.add_argument("--confirm", action="store_true",
                     help="入队为待确认状态并登记确认记录")
    add.add_argument("--ttl", type=int, default=300)
    add.add_argument("--force", action="store_true", help="绕过去重/折叠")

    listing = queue_sub.add_parser("list", help="列出队列")
    _add_common(listing)
    listing.add_argument("--status", default="")
    listing.add_argument("--priority", default="")

    fold = queue_sub.add_parser("fold", help="折叠合并 digest 条目")
    _add_common(fold)

    confirm = sub.add_parser("confirm", help="批准待确认通知")
    _add_common(confirm)
    confirm.add_argument("--id", required=True)

    reject = sub.add_parser("reject", help="拒绝待确认通知")
    _add_common(reject)
    reject.add_argument("--id", required=True)

    send = sub.add_parser("flush", help="发送队列中的通知")
    _add_common(send)
    send.add_argument("--channel", default="", choices=("", *CHANNEL_NAMES))
    send.add_argument("--limit", type=int, default=10)
    send.add_argument("--dry-run", action="store_true")

    channels = sub.add_parser("channels", help="查看通道配置（脱敏）")
    _add_common(channels)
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
        data_dir = workspace.root
        if args.command == "queue":
            if args.queue_command == "add":
                content = args.content
                if args.content_file:
                    content = Path(args.content_file).expanduser().read_text(
                        encoding="utf-8-sig")
                result = enqueue(
                    data_dir, content=content, priority=args.priority,
                    target=args.target, tag=args.tag, key=args.key,
                    origin="cli", confirm=args.confirm, ttl_sec=args.ttl,
                    title=args.title, force=args.force)
            elif args.queue_command == "list":
                result = {"ok": True, "task": "notifier-list",
                          "items": list_queue(data_dir, status=args.status,
                                              priority=args.priority)}
            else:
                result = fold_digest(data_dir)
        elif args.command in ("confirm", "reject"):
            result = resolve_confirm(data_dir, args.id,
                                     approve=args.command == "confirm")
        elif args.command == "flush":
            result = flush(data_dir, workspace, channel=args.channel or None,
                           limit=args.limit, dry_run=args.dry_run)
        else:
            result = {"ok": True, "task": "notifier-channels",
                      "channels": describe_channels(workspace)}
    except (WorkspaceError, NotifierError, ValueError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "queue":
        if args.queue_command == "list":
            items = result["items"]
            print(f"通知队列：{len(items)} 条")
            for item in items:
                print(f"  [{item.get('priority')}/{item.get('status')}] "
                      f"{item.get('id')} · {str(item.get('content'))[:40]}")
        elif args.queue_command == "add":
            if result.get("deduped"):
                print(f"- 命中去重键，已跳过：{result['item'].get('id')}")
            elif result.get("folded"):
                print(f"✔ 已折叠进 digest：{result['item'].get('id')}")
            else:
                print(f"✔ 已入队：{result['item'].get('id')}"
                      f"（{result['item'].get('status')}）")
                if result.get("confirm_id"):
                    print(f"  待确认 ID：{result['confirm_id']}")
        else:
            print(f"✔ 已折叠 {result['folded']} 条 digest 通知")
    elif args.command in ("confirm", "reject"):
        print(f"✔ 已{'批准' if result['approved'] else '拒绝'}："
              f"{result['item'].get('id')}（{result['item'].get('status')}）")
    elif args.command == "flush":
        counts = result["counts"]
        print(f"✔ 发送完成：{counts['selected']} 条"
              f"（成功 {counts['sent']} / 失败 {counts['failed']}）")
        for item in result["items"]:
            if not item.get("ok"):
                print(f"  ! {item.get('item_id')}："
                      f"{item.get('error') or item.get('cause') or '失败'}")
    else:
        print("通道配置：")
        for row in result["channels"]:
            state = "启用" if row["enabled"] else "未配置"
            missing = f"（缺少 {', '.join(row['missing'])}）" \
                if row["missing"] else ""
            print(f"  {row['name']}：{state}{missing} · {row['endpoint']}")
    return 0
