# -*- coding: utf-8 -*-
"""插件目录清单：``registry/catalog.json`` 的加载与校验。

清单同时描述三类来源：

* ``official``：官方安装包，代码随仓库放在 ``registry/bundles/<id>``；
* ``github``：第三方 GitHub 仓库（``repo_url`` + 可选 ``ref`` / ``subdir``）；
* ``zip``：第三方 ZIP 地址（``url`` + 可选 ``sha256``）。

收录不等于官方背书：``verified`` 仅表示官方测试过适配性，第三方条目一律
``verified: false``。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .loader import HOST_API_RE, PLUGIN_ID_RE

REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOG_RELPATH = Path("registry") / "catalog.json"
SCHEMA_VERSION = "1.0"
SOURCE_TYPES = {"official", "github", "zip"}
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
GITHUB_URL_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/"
    r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?(?:\.git)?"
    r"(?:/tree/[^/\s]+(?:/[^\s]*)?)?/?$")


class CatalogError(RuntimeError):
    """插件目录清单缺失或不合法。"""


def catalog_path(root: str | Path | None = None) -> Path:
    base = Path(root) if root else REPO_ROOT
    return base / CATALOG_RELPATH


def _clean_str(value: Any, *, limit: int = 0) -> str:
    text = str(value or "").strip()
    return text[:limit] if limit > 0 else text


def _validate_subdir(value: Any, where: str) -> str:
    text = _clean_str(value).replace("\\", "/").strip("/")
    if not text:
        return ""
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise CatalogError(f"{where} 的 subdir 不能包含路径穿越：{value!r}")
    return "/".join(parts)


def validate_entry(raw: Any, index: int) -> dict[str, Any]:
    where = f"catalog.plugins[{index}]"
    if not isinstance(raw, dict):
        raise CatalogError(f"{where} 必须是对象。")
    plugin_id = _clean_str(raw.get("id"))
    if not PLUGIN_ID_RE.match(plugin_id):
        raise CatalogError(f"{where} 的 id 非法：{plugin_id!r}")
    name = _clean_str(raw.get("name"), limit=80)
    if not name:
        raise CatalogError(f"{where}（{plugin_id}）缺少 name。")
    version = _clean_str(raw.get("version"), limit=32) or "0.0.0"
    host_api = _clean_str(raw.get("host_api"), limit=8)
    if not HOST_API_RE.match(host_api):
        raise CatalogError(
            f"{where}（{plugin_id}）的 host_api 非法：{host_api!r}")
    category = _clean_str(raw.get("category"), limit=32) or "other"
    description = _clean_str(raw.get("description"), limit=500)
    source_type = _clean_str(raw.get("source_type")).lower()
    if source_type not in SOURCE_TYPES:
        raise CatalogError(
            f"{where}（{plugin_id}）的 source_type 不支持：{source_type!r}")
    entry: dict[str, Any] = {
        "id": plugin_id,
        "name": name,
        "version": version,
        "host_api": host_api,
        "category": category,
        "description": description,
        "source_type": source_type,
        "verified": bool(raw.get("verified")),
    }
    if source_type == "official":
        bundle_path = _clean_str(raw.get("bundle_path")).replace("\\", "/")
        if not bundle_path:
            raise CatalogError(f"{where}（{plugin_id}）缺少 bundle_path。")
        target = (REPO_ROOT / bundle_path).resolve()
        try:
            target.relative_to(REPO_ROOT)
        except ValueError:
            raise CatalogError(
                f"{where}（{plugin_id}）的 bundle_path 越界。") from None
        if not (target / "plugin.json").is_file():
            raise CatalogError(
                f"{where}（{plugin_id}）的官方包源不存在：{bundle_path}")
        entry["bundle_path"] = bundle_path
        entry["verified"] = True
    elif source_type == "github":
        repo_url = _clean_str(raw.get("repo_url"), limit=300)
        if not GITHUB_URL_RE.match(repo_url):
            raise CatalogError(
                f"{where}（{plugin_id}）的 repo_url 不是合法的 GitHub 地址。")
        entry["repo_url"] = repo_url
        entry["ref"] = _clean_str(raw.get("ref"), limit=120)
        entry["subdir"] = _validate_subdir(raw.get("subdir"), where)
    else:  # zip
        url = _clean_str(raw.get("url"), limit=500)
        scheme = urlsplit(url).scheme.lower()
        if scheme not in ("http", "https"):
            raise CatalogError(
                f"{where}（{plugin_id}）的 url 必须是 http(s) 地址。")
        entry["url"] = url
        sha256 = _clean_str(raw.get("sha256"))
        if sha256 and not SHA256_RE.match(sha256):
            raise CatalogError(
                f"{where}（{plugin_id}）的 sha256 格式不正确。")
        entry["sha256"] = sha256.lower()
        entry["subdir"] = _validate_subdir(raw.get("subdir"), where)
    return entry


def validate_catalog(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise CatalogError("catalog.json 必须是 JSON 对象。")
    schema_version = _clean_str(payload.get("schema_version")) or SCHEMA_VERSION
    raw_entries = payload.get("plugins")
    if not isinstance(raw_entries, list):
        raise CatalogError("catalog.json 缺少 plugins 数组。")
    entries = [validate_entry(item, index)
               for index, item in enumerate(raw_entries, start=1)]
    ids = [item["id"] for item in entries]
    if len(ids) != len(set(ids)):
        raise CatalogError("catalog.json 中存在重复的插件 id。")
    return {
        "schema_version": schema_version,
        "updated_at": _clean_str(payload.get("updated_at")),
        "plugins": entries,
    }


def load_catalog(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path else catalog_path()
    try:
        payload = json.loads(target.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise CatalogError(f"无法读取插件目录清单 {target}：{exc}") from exc
    except json.JSONDecodeError as exc:
        raise CatalogError(f"插件目录清单不是合法 JSON：{exc}") from exc
    return validate_catalog(payload)


def find_entry(plugin_id: str, catalog: dict[str, Any] | None = None,
               ) -> dict[str, Any]:
    data = catalog or load_catalog()
    for item in data["plugins"]:
        if item["id"] == plugin_id:
            return item
    raise CatalogError(f"插件目录清单中没有 {plugin_id!r}。")


def official_entry(plugin_id: str, catalog: dict[str, Any] | None = None,
                   ) -> dict[str, Any]:
    entry = find_entry(plugin_id, catalog)
    if entry["source_type"] != "official":
        raise CatalogError(f"插件 {plugin_id!r} 不是官方安装包。")
    return entry
