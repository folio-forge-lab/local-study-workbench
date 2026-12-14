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
import getpass
import json
import os
import shlex
import sys
import urllib.error
import urllib.request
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
from src.common.llm import (  # noqa: E402
    load_llm_config,
    normalize_llm_config,
    save_llm_config,
    test_llm,
)

CATEGORY_LABELS = {"study": "学习", "life": "生活", "capture": "灵感收集"}


def _gateway_base() -> str:
    return (os.environ.get("STUDY_GATEWAY_URL") or "http://localhost:8766").rstrip("/")


def _gateway_token(data_dir: Path) -> str:
    path = data_dir / "state" / "gateway_token.txt"
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        token = ""
    if token:
        return token
    try:
        payload = json.loads((data_dir / "workspace.json").read_text(
            encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return ""
    gateway = payload.get("gateway") if isinstance(payload, dict) else None
    return str((gateway or {}).get("token") or "").strip() \
        if isinstance(gateway, dict) else ""


def _test_llm_with_fallback(config: dict, data_dir: Path) -> dict:
    """优先走运行中的网关 POST /api/llm/test，网关离线时本地直测。"""
    token = _gateway_token(data_dir)
    body = json.dumps({"llm": config}, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
        headers["X-Gateway-Token"] = token
    request = urllib.request.Request(
        _gateway_base() + "/api/llm/test", data=body, headers=headers,
        method="POST")
    try:
        with urllib.request.urlopen(request, timeout=75.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict) and "ok" in data:
            return data
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
            OSError, json.JSONDecodeError):
        pass
    return test_llm(config)


def _prompt_llm_config(data_dir: Path) -> dict | None:
    """交互式三选一；返回要保存的配置，None 表示不改动。"""
    print("自然语言 AI 助手（8766 网关多轮对话）：")
    print("  1. 暂不启用（零依赖纯指令 / 极简笔记管理模式，默认）")
    print("  2. 接入 HTTP API（云端兼容接口或本地 Ollama）")
    print("  3. 接入本机 CLI 命令")
    try:
        choice = input("请选择 [1/2/3，默认 1]：").strip() or "1"
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    existing = load_llm_config(data_dir)
    if choice == "1":
        if not existing.get("enabled"):
            print("AI 助手保持关闭。")
            return None
        existing["enabled"] = False
        print("已关闭 AI 助手（保留原连接参数，随时可在 Web「设置」里再启用）。")
        return existing
    if choice not in ("2", "3"):
        print("未识别的选项，跳过 AI 助手配置。")
        return None
    config = normalize_llm_config(existing)
    if choice == "2":
        base_url = input("Base URL（如 https://api.example.com/v1 或 "
                         "http://localhost:11434/v1）：").strip()
        api_key = getpass.getpass("API Key（本地 Ollama 可留空）：").strip()
        model = input("模型名（如 gpt-4o-mini / qwen2.5）：").strip()
        if not base_url:
            print("Base URL 为空，跳过 AI 助手配置。")
            return None
        config["mode"] = "http"
        config["http"].update({"base_url": base_url, "model": model})
        if api_key:
            config["http"]["api_key"] = api_key
        config["enabled"] = True
    else:
        command = input("命令模板（如 my-llm-cli --model demo；"
                        "可用 {prompt} 占位符）：").strip()
        if not command:
            print("命令为空，跳过 AI 助手配置。")
            return None
        timeout_raw = input("超时秒数 [60]：").strip() or "60"
        try:
            timeout = float(timeout_raw)
        except ValueError:
            timeout = 60.0
        config["mode"] = "cli"
        config["cli"] = {"command": shlex.split(command, posix=True),
                         "timeout": timeout}
        config["enabled"] = True
    persona = input("助手说话风格（可选，直接回车使用默认）：").strip()
    if persona:
        config["persona"] = persona
    confirm_raw = input("高危写入需要二次确认？[Y/n] ").strip().lower()
    config["confirm_writes"] = confirm_raw not in ("n", "no", "否")
    try:
        answer = input("是否先测试连通性？[Y/n] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = "n"
        print()
    if answer in ("", "y", "yes", "是"):
        result = _test_llm_with_fallback(config, data_dir)
        if result.get("ok"):
            print(f"连接成功（{result.get('mode')} · "
                  f"{result.get('elapsed_ms')}ms）：{result.get('reply', '')}")
        else:
            print(f"连接失败：{result.get('error') or '未知错误'}")
            try:
                keep = input("仍要保存这份配置吗？[y/N] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                keep = "n"
                print()
            if keep not in ("y", "yes", "是"):
                print("已放弃保存 AI 助手配置。")
                return None
    return config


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
    parser.add_argument("--llm-mode", choices=("off", "http", "cli"), default="",
                        help="非交互：AI 助手模式；留空则不改动 llm 配置")
    parser.add_argument("--llm-base-url", default="",
                        help="非交互：HTTP 模式 Base URL（OpenAI 兼容 /v1）")
    parser.add_argument("--llm-api-key", default="",
                        help="非交互：HTTP 模式 API Key（本地 Ollama 可空）")
    parser.add_argument("--llm-model", default="",
                        help="非交互：HTTP 模式模型名")
    parser.add_argument("--llm-command", default="",
                        help="非交互：CLI 模式命令模板（可含 {prompt}）")
    parser.add_argument("--llm-timeout", type=float, default=60.0,
                        help="非交互：LLM 超时秒数（默认 60）")
    parser.add_argument("--llm-persona", default="",
                        help="非交互：助手说话风格")
    parser.add_argument("--llm-no-confirm", action="store_true",
                        help="非交互：关闭高危写入二次确认（不推荐）")
    parser.add_argument("--llm-test", action="store_true",
                        help="非交互：保存前调用 POST /api/llm/test 测试连通性")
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

    llm_config: dict | None = None
    if args.llm_mode:
        existing = load_llm_config(data_dir)
        if args.llm_mode == "off":
            existing["enabled"] = False
            llm_config = existing
        elif args.llm_mode == "http":
            if not args.llm_base_url:
                print("错误：--llm-mode http 需要 --llm-base-url", file=sys.stderr)
                return 2
            llm_config = normalize_llm_config(existing)
            llm_config["enabled"] = True
            llm_config["mode"] = "http"
            llm_config["http"].update({
                "base_url": args.llm_base_url,
                "model": args.llm_model,
                "timeout": args.llm_timeout,
            })
            if args.llm_api_key:
                llm_config["http"]["api_key"] = args.llm_api_key
            else:
                llm_config["http"]["keep_api_key"] = True
        else:
            if not args.llm_command:
                print("错误：--llm-mode cli 需要 --llm-command", file=sys.stderr)
                return 2
            llm_config = normalize_llm_config(existing)
            llm_config["enabled"] = True
            llm_config["mode"] = "cli"
            llm_config["cli"] = {
                "command": shlex.split(args.llm_command, posix=True),
                "timeout": args.llm_timeout,
            }
        if args.llm_persona:
            llm_config["persona"] = args.llm_persona
        if args.llm_no_confirm:
            llm_config["confirm_writes"] = False
    elif interactive:
        llm_config = _prompt_llm_config(data_dir)
    if llm_config is not None:
        if args.llm_test and not interactive:
            result = _test_llm_with_fallback(llm_config, data_dir)
            if result.get("ok"):
                print(f"AI 助手连通性正常（{result.get('elapsed_ms')}ms）")
            else:
                print(f"AI 助手连通性测试失败：{result.get('error') or '未知错误'}",
                      file=sys.stderr)
        saved = save_llm_config(data_dir, llm_config)
        if saved.get("enabled"):
            target = saved["http"]["base_url"] if saved["mode"] == "http" \
                else " ".join(saved["cli"]["command"][:3])
            print(f"AI 助手已启用：{saved['mode']} · {target}")
        else:
            print("AI 助手保持关闭（零依赖纯指令模式）。")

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
