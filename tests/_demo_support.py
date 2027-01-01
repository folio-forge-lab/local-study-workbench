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

# 官方插件单源直载：把 registry/bundles 注入 plugins 包搜索路径，
# 测试可直接 `from plugins.<id> import ...`，无需物理副本。
from src.plugins.loader import ensure_plugins_package_path  # noqa: E402

ensure_plugins_package_path()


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
