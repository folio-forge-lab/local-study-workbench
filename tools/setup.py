#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""命令行初始化向导：选择要安装的工作台模块（默认全不勾选）。

交互模式：

    python tools/setup.py --data-dir ./my-workbench

非交互模式：

    python tools/setup.py --data-dir ./my-workbench --ids study_pack,quick_inbox
    python tools/setup.py --data-dir ./my-workbench --skip   # 仅纯净底座

交互模式最后会询问「是否在桌面创建工作台快捷方式？[Y/n]」；
非交互模式用 ``--desktop-shortcut`` / ``--no-desktop-shortcut`` 控制，
``--shortcut-name`` / ``--web-port`` / ``--gateway-port`` 可自定义快捷方式。

完成后写入 ``<工作区>/state/setup.json``；社区插件不保证适配性与安全性。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.plugins import setup as setup_state  # noqa: E402
from src.plugins.catalog import CatalogError, load_catalog  # noqa: E402
from src.plugins.loader import plugins_root  # noqa: E402
from src.plugins.manager import (  # noqa: E402
    PluginInstallError,
    install_from_catalog,
)
from src.common.desktop_shortcut import (  # noqa: E402
    DEFAULT_GATEWAY_PORT,
    DEFAULT_NAME as DEFAULT_SHORTCUT_NAME,
    DEFAULT_WEB_PORT,
    DesktopShortcutError,
    create_desktop_shortcut,
)

CATEGORY_LABELS = {"study": "学习", "life": "生活", "capture": "灵感收集"}


def _source_label(entry: dict) -> str:
    return "[官方]" if entry["source_type"] == "official" else "[社区]"


def _render(entries: list[dict]) -> None:
    print("FolioForge 初始化向导")
    print("可选模块（默认全不勾选；社区插件不保证适配性与安全性）：")
    for index, entry in enumerate(entries, start=1):
        category = CATEGORY_LABELS.get(entry["category"], entry["category"])
        print(f"  {index}. {_source_label(entry)} {entry['name']} "
              f"v{entry['version']} · {category}")
        if entry["description"]:
            print(f"       {entry['description']}")
    print("  0. 仅安装纯净底座（不安装任何模块）")


def _parse_selection(text: str, count: int) -> list[int] | None:
    picked: list[int] = []
    for token in text.replace("，", ",").replace(" ", ",").split(","):
        token = token.strip()
        if not token:
            continue
        if not token.isdigit():
            raise ValueError(f"无法识别的编号：{token!r}")
        value = int(token)
        if value == 0:
            return []
        if not 1 <= value <= count:
            raise ValueError(f"编号超出范围：{value}")
        if value not in picked:
            picked.append(value)
    return picked


def _resolve_data_dir(value: str) -> Path:
    if value:
        return Path(value).expanduser().resolve()
    env = (os.environ.get("STUDY_WORKBENCH_DATA_DIR") or "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return Path("my-workbench").expanduser().resolve()


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
    parser = argparse.ArgumentParser(
        prog="tools/setup.py",
        description="FolioForge 命令行初始化向导（默认全不勾选）")
    parser.add_argument("--data-dir", default="",
                        help="工作区目录（默认 $STUDY_WORKBENCH_DATA_DIR 或 ./my-workbench）")
    parser.add_argument("--plugins-dir", default=str(plugins_root()),
                        help="插件安装目录（默认 <仓库>/plugins）")
    parser.add_argument("--ids", default="",
                        help="非交互：逗号分隔的插件 id；留空配合 --skip")
    parser.add_argument("--skip", action="store_true",
                        help="非交互：仅纯净底座，不安装任何模块")
    parser.add_argument("--desktop-shortcut", action="store_true",
                        help="初始化完成后在桌面创建工作台快捷方式（非交互模式）")
    parser.add_argument("--no-desktop-shortcut", action="store_true",
                        help="不创建桌面快捷方式（交互模式下跳过询问）")
    parser.add_argument("--shortcut-name", default=DEFAULT_SHORTCUT_NAME,
                        help="桌面快捷方式名称")
    parser.add_argument("--web-port", type=int, default=DEFAULT_WEB_PORT)
    parser.add_argument("--gateway-port", type=int, default=DEFAULT_GATEWAY_PORT)
    parser.add_argument("--desktop", default="",
                        help="覆盖桌面目录（默认自动获取当前用户桌面）")
    args = parser.parse_args(argv)

    data_dir = _resolve_data_dir(args.data_dir)
    plugins_dir = Path(args.plugins_dir).expanduser().resolve()
    try:
        catalog = load_catalog()
    except CatalogError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    entries = catalog["plugins"]
    selection: list[int] = []
    interactive = False

    if args.ids:
        wanted = [item.strip() for item in args.ids.split(",") if item.strip()]
        by_id = {entry["id"]: index
                 for index, entry in enumerate(entries, start=1)}
        for plugin_id in wanted:
            if plugin_id not in by_id:
                print(f"错误：目录中没有插件 {plugin_id!r}", file=sys.stderr)
                return 2
            selection.append(by_id[plugin_id])
    elif args.skip:
        selection = []
    else:
        if not sys.stdin or not sys.stdin.isatty():
            print("非交互环境请使用 --ids 或 --skip。", file=sys.stderr)
            return 2
        interactive = True
        _render(entries)
        try:
            raw = input("请输入要安装的编号（如 1,3；直接回车 = 纯净底座）：")
        except (EOFError, KeyboardInterrupt):
            print("\n已取消。", file=sys.stderr)
            return 1
        try:
            parsed = _parse_selection(raw, len(entries))
        except ValueError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 2
        selection = parsed or []

    chosen = [entries[index - 1] for index in selection]
    installed_ids: list[str] = []
    for entry in chosen:
        try:
            result = install_from_catalog(
                entry["id"], plugins_dir=plugins_dir, data_dir=data_dir,
                enable=True)
        except (CatalogError, PluginInstallError) as exc:
            print(f"安装失败 {entry['id']}：{exc}", file=sys.stderr)
            return 1
        installed_ids.append(result["id"])
        print(f"已安装并启用 {result['id']} v{result.get('version', '')}")

    skipped = not installed_ids
    result = setup_state.complete(data_dir, skipped=skipped,
                                  installed=installed_ids, mode="cli")
    if skipped:
        print("已选择纯净底座：不安装任何模块，之后可在「插件中心」按需安装。")
    print(f"初始化完成：{setup_state.setup_path(data_dir)}")
    if result.get("already"):
        print("提示：该工作区此前已完成初始化，本次设置未覆盖。")

    create_shortcut = bool(args.desktop_shortcut)
    if not create_shortcut and not args.no_desktop_shortcut and interactive:
        try:
            answer = input("是否在桌面创建工作台快捷方式？[Y/n] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = "n"
            print()
        create_shortcut = answer in ("", "y", "yes", "是")
    if create_shortcut:
        try:
            shortcut = create_desktop_shortcut(
                data_dir, name=args.shortcut_name,
                web_port=args.web_port, gateway_port=args.gateway_port,
                desktop_dir=args.desktop or None)
        except DesktopShortcutError as exc:
            print(f"快捷方式创建失败：{exc}", file=sys.stderr)
            return 1 if args.desktop_shortcut else 0
        if shortcut.get("skipped"):
            print(f"已跳过桌面快捷方式：{shortcut.get('reason', '')}")
        else:
            print(f"桌面快捷方式已创建：{shortcut['path']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
