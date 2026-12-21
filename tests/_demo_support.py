# -*- coding: utf-8 -*-
"""测试共享辅助：复制完全虚构的 demo 工作区与上游样例。"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "demo_workspace"
DEMO_UPSTREAM = ROOT / "examples" / "demo_upstream"
REGISTRY_BUNDLES = ROOT / "registry" / "bundles"
OFFICIAL_PLUGINS = ("study_pack", "quick_inbox", "habit_pulse",
                    "calendar_sync", "info_feed", "device_bridge",
                    "snooker_rankings")


def ensure_official_plugins() -> None:
    """测试环境安装官方插件（等价于用户执行了一次官方安装）。"""
    target = ROOT / "plugins"
    for plugin_id in OFFICIAL_PLUGINS:
        source = REGISTRY_BUNDLES / plugin_id
        destination = target / plugin_id
        if source.is_dir():
            shutil.copytree(source, destination, dirs_exist_ok=True)
            shutil.rmtree(destination / "__pycache__", ignore_errors=True)


ensure_official_plugins()


def copy_demo(base: Path) -> Path:
    """把 demo 工作区与 ../demo_upstream 复制到临时目录，返回工作区根。"""
    workspace = base / "wb"
    shutil.copytree(DEMO, workspace)
    shutil.copytree(DEMO_UPSTREAM, base / "demo_upstream")
    return workspace


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


def snapshot(root: Path) -> dict[str, tuple[int, str]]:
    import hashlib
    result: dict[str, tuple[int, str]] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            result[rel] = (path.stat().st_mtime_ns,
                           hashlib.sha256(path.read_bytes()).hexdigest())
    return result
