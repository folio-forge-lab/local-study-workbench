# -*- coding: utf-8 -*-
"""初始化向导状态：``<工作区>/state/setup.json``。

首次启动时宿主询问用户要安装哪些模块；无论“安装所选”还是“仅纯底座”，
都会落盘一个 setup.json，之后不再弹出向导。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from ..common.atomic import atomic_write_json
from .loader import PLUGIN_ID_RE, plugins_root

SETUP_RELPATH = Path("state") / "setup.json"
SCHEMA_VERSION = "1.0"


def _stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def setup_path(root: str | Path) -> Path:
    return Path(root).expanduser().resolve() / SETUP_RELPATH


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None


def load_setup(root: str | Path) -> dict[str, Any] | None:
    payload = _read_json(setup_path(root))
    return payload if isinstance(payload, dict) else None


def workspace_fresh(root: str | Path) -> bool:
    """全新工作区：还没有空间与待办。"""
    base = Path(root).expanduser().resolve()
    courses = _read_json(base / "courses.json")
    if isinstance(courses, dict) and isinstance(courses.get("courses"), list):
        if courses["courses"]:
            return False
    elif isinstance(courses, list) and courses:
        return False
    ddls = _read_json(base / "ddls.json")
    if isinstance(ddls, list) and ddls:
        return False
    return True


def installed_plugin_ids(plugins_dir: str | Path | None = None) -> list[str]:
    """安装目录中带有 plugin.json 的插件（含加载异常但代码已安装的）。"""
    root = (Path(plugins_dir).expanduser().resolve()
            if plugins_dir else plugins_root())
    if not root.is_dir():
        return []
    ids: list[str] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith((".", "_")):
            continue
        if (child / "plugin.json").is_file():
            ids.append(child.name)
    return ids


def status(root: str | Path, plugins_dir: str | Path | None = None
           ) -> dict[str, Any]:
    payload = load_setup(root)
    installed = installed_plugin_ids(plugins_dir)
    completed = payload is not None
    skipped = bool(payload.get("skipped")) if payload else False
    fresh = workspace_fresh(root)
    wizard_required = bool(fresh and not completed and not skipped
                           and not installed)
    return {
        "completed": completed,
        "skipped": skipped,
        "completed_at": str(payload.get("completed_at") or "") if payload else "",
        "installed": installed,
        "installed_at_setup": [str(item) for item in
                               (payload.get("installed") or [])
                               if isinstance(item, str)] if payload else [],
        "fresh": fresh,
        "wizard_required": wizard_required,
    }


def complete(root: str | Path, *, skipped: bool, installed: list[str],
             mode: str = "api") -> dict[str, Any]:
    """写入初始化结果；已存在时保持首次结果不变（幂等）。"""
    existing = load_setup(root)
    if existing is not None:
        return {"completed": True, "already": True,
                **status(root)}
    clean_ids: list[str] = []
    for item in installed:
        plugin_id = str(item or "").strip()
        if PLUGIN_ID_RE.match(plugin_id) and plugin_id not in clean_ids:
            clean_ids.append(plugin_id)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "completed_at": _stamp(),
        "skipped": bool(skipped),
        "installed": clean_ids,
        "mode": str(mode or "api")[:32],
    }
    atomic_write_json(setup_path(root), payload)
    return {"completed": True, "already": False, **status(root)}
