# -*- coding: utf-8 -*-
"""命令行入口：python -m src.web --data-dir <dir> --port 8765"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..common.workspace import Workspace, WorkspaceError
from .server import ensure_token, serve, token_path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.web",
        description="FolioForge 个人事务与空间工作台 Web 控制台")
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--plugins-dir", default=None,
                        help="插件安装目录（默认 <仓库>/plugins，可用 "
                             "FOLIOFORGE_PLUGINS_DIR 覆盖）")
    parser.add_argument("--lan", action="store_true",
                        help="监听 0.0.0.0 并强制校验 Web Token")
    parser.add_argument("--print-token", action="store_true",
                        help="生成/查看 state/web_token.txt 后退出")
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
        return serve(workspace.root, host=args.host, port=args.port,
                     lan=args.lan, plugins_dir=args.plugins_dir)
    except (WorkspaceError, OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
