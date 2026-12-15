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
PLUGIN_STATE_RELPATH = Path("state") / "plugins.json"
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


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def workspace_plugin_state(root: str | Path) -> dict[str, Any]:
    """读取当前工作区自己的 ``state/plugins.json``（不扫描共享插件源码目录）。"""
    base = Path(root).expanduser().resolve()
    payload = _read_json(base / PLUGIN_STATE_RELPATH)
    return payload if isinstance(payload, dict) else {}


def enabled_plugin_ids(root: str | Path) -> list[str]:
    """当前工作区 ``state/plugins.json`` 中已显式启用的插件 id。"""
    payload = workspace_plugin_state(root)
    plugins = payload.get("plugins") if isinstance(payload.get("plugins"), dict) else {}
    ids: list[str] = []
    for plugin_id, entry in plugins.items():
        if not isinstance(plugin_id, str) or plugin_id.startswith("_"):
            continue
        if isinstance(entry, dict) and entry.get("enabled") is True:
            ids.append(plugin_id)
    return sorted(ids)


def wizard_completed_in_state(root: str | Path) -> bool:
    """工作区 ``state/plugins.json`` 是否带有显式初始化完成标记。"""
    payload = workspace_plugin_state(root)
    if _truthy(payload.get("wizard_completed")):
        return True
    meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    return _truthy(meta.get("wizard_completed"))


def _mark_wizard_completed(root: str | Path) -> None:
    base = Path(root).expanduser().resolve()
    path = base / PLUGIN_STATE_RELPATH
    payload = _read_json(path)
    if not isinstance(payload, dict):
        payload = {"schema_version": SCHEMA_VERSION, "auto_enabled": [],
                   "plugins": {}}
    meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    if meta.get("wizard_completed") is True:
        return
    meta["wizard_completed"] = True
    payload["meta"] = meta
    payload["wizard_completed"] = True
    payload.setdefault("schema_version", SCHEMA_VERSION)
    payload.setdefault("auto_enabled", [])
    payload.setdefault("plugins", {})
    payload["updated_at"] = _stamp()
    try:
        atomic_write_json(path, payload)
    except OSError:
        pass


def status(root: str | Path, plugins_dir: str | Path | None = None
           ) -> dict[str, Any]:
    payload = load_setup(root)
    installed = installed_plugin_ids(plugins_dir)
    completed = payload is not None
    skipped = bool(payload.get("skipped")) if payload else False
    fresh = workspace_fresh(root)
    enabled = enabled_plugin_ids(root)
    wizard_completed = wizard_completed_in_state(root)
    workspace_configured = bool(wizard_completed or enabled)
    wizard_required = bool(fresh and not completed and not skipped
                           and not workspace_configured)
    return {
        "completed": completed,
        "skipped": skipped,
        "completed_at": str(payload.get("completed_at") or "") if payload else "",
        "installed": installed,
        "installed_at_setup": [str(item) for item in
                               (payload.get("installed") or [])
                               if isinstance(item, str)] if payload else [],
        "fresh": fresh,
        "enabled_plugins": enabled,
        "wizard_completed": wizard_completed,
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
    _mark_wizard_completed(root)
    return {"completed": True, "already": False, **status(root)}
