#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""插件分发 CLI：list / install / install-url / uninstall。

示例：

    python tools/plugin_manager.py list
    python tools/plugin_manager.py install study_pack quick_inbox --data-dir ./my-workbench
    python tools/plugin_manager.py install-url https://github.com/<owner>/<repo> --ref main --subdir plugins/demo
    python tools/plugin_manager.py uninstall habit_pulse --data-dir ./my-workbench

安装只会写入 ``plugins/<id>/`` 与工作区 ``state/plugins.json``；
卸载只删除插件代码，绝不触碰 ``plugin_data/``、``clips/``、``habits/`` 等数据。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.plugins.catalog import CatalogError, load_catalog  # noqa: E402
from src.plugins.loader import discover, plugins_root  # noqa: E402
from src.plugins.manager import (  # noqa: E402
    PluginInstallError,
    install_from_catalog,
    install_from_local_dir,
    install_from_url,
    uninstall,
)
from src.plugins.setup import installed_plugin_ids  # noqa: E402

CATEGORY_LABELS = {"study": "学习", "life": "生活", "capture": "灵感收集"}
SOURCE_LABELS = {"official": "官方", "github": "社区", "zip": "社区"}


def _data_dir(value: str | None) -> Path | None:
    if value:
        return Path(value).expanduser().resolve()
    env = (os.environ.get("STUDY_WORKBENCH_DATA_DIR") or "").strip()
    if env:
        return Path(env).expanduser().resolve()
    default = Path("data").resolve()
    return default if default.is_dir() else None


def _source_label(entry: dict) -> str:
    if entry["source_type"] == "official":
        return "[官方]"
    return "[社区]"


def _read_enabled_map(data_dir: Path | None) -> dict[str, bool]:
    if data_dir is None:
        return {}
    path = data_dir / "state" / "plugins.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    plugins = payload.get("plugins") if isinstance(payload, dict) else {}
    if not isinstance(plugins, dict):
        return {}
    return {str(key): bool((value or {}).get("enabled"))
            for key, value in plugins.items() if isinstance(value, dict)}


def _print_catalog(args) -> int:
    try:
        catalog = load_catalog()
    except CatalogError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    plugins_dir = Path(args.plugins_dir).expanduser().resolve()
    errors: dict[str, str] = {}
    manifests = discover(plugins_dir, errors)
    enabled_map = _read_enabled_map(_data_dir(args.data_dir))
    rows = []
    for entry in catalog["plugins"]:
        manifest = manifests.get(entry["id"])
        rows.append({
            **entry,
            "installed": manifest is not None,
            "enabled": enabled_map.get(entry["id"], False),
        })
    if args.json:
        print(json.dumps({"ok": True, "plugins": rows,
                          "installed_dirs": installed_plugin_ids(plugins_dir),
                          "errors": errors},
                         ensure_ascii=False, indent=2))
        return 0
    print("插件目录（registry/catalog.json）：")
    for entry in rows:
        status = ("已安装·已启用" if entry["enabled"]
                  else "已安装·已停用" if entry["installed"] else "未安装")
        category = CATEGORY_LABELS.get(entry["category"], entry["category"])
        print(f"  {entry['id']:<16} {entry['name']} v{entry['version']} "
              f"{_source_label(entry)} {category} · {status}")
        if entry["description"]:
            print(f"      {entry['description']}")
    extra = [plugin_id for plugin_id in installed_plugin_ids(plugins_dir)
             if plugin_id not in {entry["id"] for entry in rows}]
    if extra:
        print("未收录的本地插件：" + "、".join(extra))
    for name, message in sorted(errors.items()):
        print(f"加载异常 {name}：{message}", file=sys.stderr)
    print(f"\n插件安装目录：{plugins_dir}")
    return 0


def _install_many(args, ids: list[str]) -> int:
    data_dir = _data_dir(args.data_dir)
    plugins_dir = Path(args.plugins_dir).expanduser().resolve()
    failures = 0
    for plugin_id in ids:
        try:
            result = install_from_catalog(
                plugin_id, plugins_dir=plugins_dir, data_dir=data_dir,
                enable=not args.no_enable)
            print(f"已安装 {result['id']} v{result.get('version', '')} "
                  f"→ {result['path']}")
        except (CatalogError, PluginInstallError) as exc:
            failures += 1
            print(f"安装失败 {plugin_id}：{exc}", file=sys.stderr)
    if data_dir is None:
        print("提示：未指定 --data-dir，仅安装代码、未写入启停状态。")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
    parser = argparse.ArgumentParser(
        prog="tools/plugin_manager.py",
        description="FolioForge 插件分发管理（官方包源 / GitHub / ZIP）")
    parser.add_argument("--plugins-dir", default=str(plugins_root()),
                        help="插件安装目录（默认 <仓库>/plugins）")
    sub = parser.add_subparsers(dest="command", required=True)

    list_parser = sub.add_parser("list", help="列出目录清单与本地安装状态")
    list_parser.add_argument("--data-dir", default=None)
    list_parser.add_argument("--json", action="store_true")

    install_parser = sub.add_parser("install", help="从目录清单安装插件")
    install_parser.add_argument("ids", nargs="+")
    install_parser.add_argument("--data-dir", default=None,
                                help="工作区目录（用于写入启停状态）")
    install_parser.add_argument("--no-enable", action="store_true",
                                help="安装后保持停用")

    url_parser = sub.add_parser("install-url",
                                help="从 GitHub 仓库、私有仓库或 ZIP 地址安装")
    url_parser.add_argument("url")
    url_parser.add_argument("--ref", default="")
    url_parser.add_argument("--subdir", default="")
    url_parser.add_argument("--data-dir", default=None)
    url_parser.add_argument("--no-enable", action="store_true")

    dir_parser = sub.add_parser("install-dir",
                                help="从本地目录安装（开发挂载 / 私有插件）")
    dir_parser.add_argument("path")
    dir_parser.add_argument("--data-dir", default=None)
    dir_parser.add_argument("--no-enable", action="store_true")

    uninstall_parser = sub.add_parser("uninstall", help="卸载插件（保留用户数据）")
    uninstall_parser.add_argument("id")
    uninstall_parser.add_argument("--data-dir", default=None)

    args = parser.parse_args(argv)
    if args.command == "list":
        return _print_catalog(args)
    if args.command == "install":
        return _install_many(args, args.ids)
    plugins_dir = Path(args.plugins_dir).expanduser().resolve()
    if args.command == "install-url":
        data_dir = _data_dir(args.data_dir)
        try:
            result = install_from_url(
                args.url, plugins_dir=plugins_dir, data_dir=data_dir,
                ref=args.ref or None, subdir=args.subdir or None,
                enable=not args.no_enable)
        except (CatalogError, PluginInstallError) as exc:
            print(f"安装失败：{exc}", file=sys.stderr)
            return 1
        print(f"已安装 {result['id']} v{result.get('version', '')} "
              f"→ {result['path']}")
        return 0
    if args.command == "install-dir":
        data_dir = _data_dir(args.data_dir)
        try:
            result = install_from_local_dir(
                args.path, plugins_dir=plugins_dir, data_dir=data_dir,
                enable=not args.no_enable)
        except (CatalogError, PluginInstallError) as exc:
            print(f"安装失败：{exc}", file=sys.stderr)
            return 1
        print(f"已安装 {result['id']} v{result.get('version', '')} "
              f"→ {result['path']}")
        return 0
    data_dir = _data_dir(args.data_dir)
    try:
        result = uninstall(args.id, plugins_dir=plugins_dir,
                           data_dir=data_dir)
    except (CatalogError, PluginInstallError) as exc:
        print(f"卸载失败：{exc}", file=sys.stderr)
        return 1
    print(f"已卸载 {result['id']}（代码目录已删除，用户数据保持不变）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
