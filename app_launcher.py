# -*- coding: utf-8 -*-
"""FolioForge 便携版单入口启动器（双击 / ``pythonw app_launcher.py``）。

无控制台窗口直接启动一体化桌面宿主：自动初始化 ``./data`` 纯净工作区、
托管 Web + Gateway 子服务、打开 Edge/Chrome ``--app`` 无地址栏窗口并按需
常驻系统托盘；完整能力由 :func:`src.common.desktop_launcher.run_app` 提供。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001 - pythonw 下流可能不可用
                pass
    if str(ROOT_DIR) not in sys.path:
        sys.path.insert(0, str(ROOT_DIR))
    from src.common.desktop_launcher import run_app
    return run_app(argv, repo_root=ROOT_DIR, auto_port_default=True)


if __name__ == "__main__":
    raise SystemExit(main())
