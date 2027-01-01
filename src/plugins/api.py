# -*- coding: utf-8 -*-
"""插件市场与初始化向导的共享 API 处理（Web 控制台与网关复用）。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from . import manager, setup
from .catalog import CatalogError, load_catalog
from .loader import PluginError, plugins_root
from .manager import PluginInstallError
from .registry import PluginRegistry

MAX_BATCH_INSTALL = 20


def _registry(data_dir: str | Path, plugins_dir: str | Path | None
              ) -> PluginRegistry:
    return PluginRegistry(data_dir, plugins_dir=plugins_dir)


def _installed_view(registry: PluginRegistry) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in registry.describe()["plugins"]:
        rows.append({
            "id": item.get("id"),
            "name": item.get("name") or item.get("id"),
            "version": item.get("version") or "",
            "host_api": item.get("host_api") or "",
            "enabled": bool(item.get("enabled")),
            "loaded": bool(item.get("loaded")),
            "broken": bool(item.get("broken")),
            "error": item.get("error") or "",
        })
    return rows


def catalog_payload(data_dir: str | Path,
                    plugins_dir: str | Path | None = None
                    ) -> dict[str, Any]:
    """插件市场清单 + 本地安装 / 加载健康状态。"""
    catalog = load_catalog()
    registry = _registry(data_dir, plugins_dir)
    installed = _installed_view(registry)
    by_id = {row["id"]: row for row in installed}
    entries: list[dict[str, Any]] = []
    for entry in catalog["plugins"]:
        item = dict(entry)
        local = by_id.get(entry["id"])
        if entry["source_type"] == "official":
            # 官方包源随仓库常驻；“已安装”指用户已登记（安装/启用/自动迁移），
            # 默认未登记与已卸载不算安装。
            source = str(local.get("state_source") or "") if local else ""
            item["installed"] = bool(local) and source not in (
                "", "default", "uninstalled")
        else:
            item["installed"] = local is not None
        item["enabled"] = bool(local and local["enabled"])
        item["loaded"] = bool(local and local["loaded"])
        item["error"] = str(local["error"]) if local else ""
        entries.append(item)
    return {
        "ok": True,
        "catalog": {
            "schema_version": catalog["schema_version"],
            "updated_at": catalog["updated_at"],
            "plugins": entries,
        },
        "installed": installed,
        "setup": setup.status(data_dir, plugins_dir),
    }


def install_payload(payload: dict[str, Any], data_dir: str | Path,
                    plugins_dir: str | Path | None = None
                    ) -> dict[str, Any]:
    target_plugins = (Path(plugins_dir).expanduser().resolve()
                      if plugins_dir else plugins_root())
    enable = payload.get("enable", True) is not False
    results: list[dict[str, Any]] = []
    ids = payload.get("ids")
    repo_url = str(payload.get("repo_url") or "").strip()
    if isinstance(ids, list) and ids:
        for raw_id in ids[:MAX_BATCH_INSTALL]:
            plugin_id = str(raw_id or "").strip()
            try:
                result = manager.install_from_catalog(
                    plugin_id, plugins_dir=target_plugins,
                    data_dir=data_dir, enable=enable)
                results.append({"id": plugin_id, "ok": True, **result})
            except (CatalogError, PluginInstallError, PluginError,
                    ValueError, OSError) as exc:
                results.append({"id": plugin_id, "ok": False,
                                "error": str(exc)})
    elif repo_url:
        try:
            result = manager.install_from_url(
                repo_url, plugins_dir=target_plugins, data_dir=data_dir,
                ref=str(payload.get("ref") or "").strip() or None,
                subdir=str(payload.get("subdir") or "").strip() or None,
                enable=enable)
            results.append({"ok": True, **result})
        except (CatalogError, PluginInstallError, PluginError,
                ValueError, OSError) as exc:
            results.append({"ok": False, "error": str(exc)})
    else:
        raise ValueError("请提供 ids（批量安装）或 repo_url（仓库安装）。")
    registry = _registry(data_dir, target_plugins)
    return {
        "ok": all(item["ok"] for item in results),
        "results": results,
        "installed": _installed_view(registry),
        "setup": setup.status(data_dir, target_plugins),
    }


def uninstall_payload(payload: dict[str, Any], data_dir: str | Path,
                      plugins_dir: str | Path | None = None
                      ) -> dict[str, Any]:
    plugin_id = str(payload.get("id") or "").strip()
    target_plugins = (Path(plugins_dir).expanduser().resolve()
                      if plugins_dir else plugins_root())
    result = manager.uninstall(plugin_id, plugins_dir=target_plugins,
                               data_dir=data_dir)
    registry = _registry(data_dir, target_plugins)
    result["installed"] = _installed_view(registry)
    result["setup"] = setup.status(data_dir, target_plugins)
    return result


def setup_status_payload(data_dir: str | Path,
                         plugins_dir: str | Path | None = None
                         ) -> dict[str, Any]:
    return {"ok": True, "setup": setup.status(data_dir, plugins_dir)}


def setup_complete_payload(payload: dict[str, Any], data_dir: str | Path,
                           plugins_dir: str | Path | None = None
                           ) -> dict[str, Any]:
    skipped = bool(payload.get("skipped"))
    raw_installed = payload.get("installed")
    installed = ([str(item) for item in raw_installed
                  if isinstance(item, str)]
                 if isinstance(raw_installed, list) else [])
    result = setup.complete(data_dir, skipped=skipped, installed=installed,
                            mode=str(payload.get("mode") or "api"))
    result["ok"] = True
    return result
