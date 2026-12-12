# -*- coding: utf-8 -*-
"""命令行入口：python -m src.gateway [--cmd "/today"] [--serve] …"""
from __future__ import annotations

import argparse
import json
import sys

from ..common.workspace import Workspace, WorkspaceError
from ..plugins import PluginRegistry
from .router import CommandRouter
from .server import ensure_token, resolve_token, serve, token_path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.gateway",
        description="FolioForge 双层指令路由与本地 HTTP 网关")
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--cmd", default="", help="直接执行一条指令后退出")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--serve", action="store_true", help="启动 HTTP 网关")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--token", default=None)
    parser.add_argument("--plugins-dir", default=None,
                        help="插件安装目录（默认 <仓库>/plugins，可用 "
                             "FOLIOFORGE_PLUGINS_DIR 覆盖）")
    parser.add_argument("--print-token", action="store_true",
                        help="生成/查看网关 Bearer Token 后退出")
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
        if args.print_token:
            token = ensure_token(workspace.root)
            print(token)
            print(f"（已写入 {token_path(workspace.root)}）", file=sys.stderr)
            return 0
        if args.cmd:
            registry = (PluginRegistry(workspace.root,
                                       plugins_dir=args.plugins_dir)
                        if args.plugins_dir else None)
            router = CommandRouter(workspace, registry=registry)
            response = router.handle({"text": args.cmd})
            if args.json:
                print(json.dumps(response, ensure_ascii=False, indent=2))
            else:
                print(response["message"])
            return 0 if response.get("ok") else 1
        if args.serve:
            return serve(workspace.root, host=args.host, port=args.port,
                         token=resolve_token(workspace, args.token) or None,
                         plugins_dir=args.plugins_dir)
    except (WorkspaceError, OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    print("请指定 --cmd 或 --serve；示例：python -m src.gateway "
          "--data-dir <dir> --cmd \"/today\"", file=sys.stderr)
    return 2
