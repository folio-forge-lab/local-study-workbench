# -*- coding: utf-8 -*-
"""插件安装管理器：官方包源 / GitHub 仓库 / ZIP 安装、卸载与状态维护。

安全边界：

* 下载仅允许 http(s)，体积与条目数有上限；
* 解压严格拦截绝对路径、``..`` 穿越与符号链接条目；
* 第三方插件安装前在暂存目录完成 ``plugin.json`` 与 ``host_api`` 校验，
  再原子移入 ``plugins/<id>/``；
* 官方插件单源直载 ``registry/bundles/<id>``：安装只校验包源并登记状态，
  卸载只清残留副本与状态，绝不删除包源；
* 卸载只删除插件代码目录，绝不触碰 ``<工作区>/plugin_data/``、
  ``clips/``、``habits/`` 等用户数据。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat as stat_mod
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..common.atomic import atomic_write_json
from .catalog import (
    REPO_ROOT,
    CatalogError,
    SHA256_RE,
    find_entry,
    load_catalog,
    official_entry,
)
from .loader import PLUGIN_ID_RE, PluginError, load_manifest, plugins_root

STATE_RELPATH = Path("state") / "plugins.json"
SCHEMA_VERSION = "1.0"
MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024
MAX_EXTRACT_BYTES = 200 * 1024 * 1024
MAX_ZIP_ENTRIES = 5000
DOWNLOAD_TIMEOUT_SEC = 30
GITHUB_PARSE_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/"
    r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?"
    r"(?:/tree/([^/\s]+)(?:/([^\s]+))?)?/?$")


class PluginInstallError(RuntimeError):
    """安装 / 卸载插件失败（消息可直接展示给用户）。"""


def _stamp() -> str:
    from datetime import datetime
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _resolve_plugins_dir(plugins_dir: str | Path | None) -> Path:
    return (Path(plugins_dir).expanduser().resolve()
            if plugins_dir else plugins_root())


# ------------------------------------------------------------------ 状态 ----
def state_path(data_dir: str | Path) -> Path:
    return Path(data_dir).expanduser().resolve() / STATE_RELPATH


def _read_state(data_dir: str | Path) -> dict[str, Any]:
    path = state_path(data_dir)
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        payload = None
    if not isinstance(payload, dict):
        return {"schema_version": SCHEMA_VERSION, "updated_at": "",
                "auto_enabled": [], "plugins": {}, "meta": {}}
    plugins = payload.get("plugins")
    payload["plugins"] = dict(plugins) if isinstance(plugins, dict) else {}
    auto = payload.get("auto_enabled")
    payload["auto_enabled"] = [str(item) for item in auto or []
                               if isinstance(item, str)]
    meta = payload.get("meta")
    payload["meta"] = dict(meta) if isinstance(meta, dict) else {}
    payload.setdefault("schema_version", SCHEMA_VERSION)
    return payload


def _write_state(data_dir: str | Path, payload: dict[str, Any]) -> None:
    payload["updated_at"] = _stamp()
    atomic_write_json(state_path(data_dir), payload)


def ensure_state_entry(data_dir: str | Path, plugin_id: str,
                       enabled: bool) -> bool:
    """安装后为新插件写入启停状态；已有条目保持不变。"""
    payload = _read_state(data_dir)
    plugins = payload["plugins"]
    if plugin_id in plugins:
        return False
    plugins[plugin_id] = {
        "enabled": bool(enabled),
        "source": "install",
        "updated_at": _stamp(),
    }
    _write_state(data_dir, payload)
    return True


def remove_state_entry(data_dir: str | Path, plugin_id: str) -> bool:
    payload = _read_state(data_dir)
    plugins = payload["plugins"]
    changed = False
    if plugin_id in plugins:
        plugins.pop(plugin_id, None)
        changed = True
    auto = payload.get("auto_enabled") or []
    if plugin_id in auto:
        payload["auto_enabled"] = [item for item in auto if item != plugin_id]
        changed = True
    if changed:
        _write_state(data_dir, payload)
    return changed


# ------------------------------------------------------------ 下载与解压 ----
def resolve_source(url: str, *, ref: str | None = None,
                   subdir: str | None = None) -> dict[str, str]:
    """把 GitHub 仓库地址翻译为归档地址；普通 ZIP 地址原样返回。"""
    cleaned = str(url or "").strip()
    if not cleaned:
        raise PluginInstallError("请提供 GitHub 仓库或 ZIP 下载地址。")
    match = GITHUB_PARSE_RE.match(cleaned)
    if match:
        owner, repo, tree_ref, tree_sub = match.groups()
        use_ref = (str(ref or "").strip() or (tree_ref or "") or "main")
        use_sub = str(subdir or "").strip() or (tree_sub or "")
        archive = (f"https://codeload.github.com/{owner}/{repo}"
                   f"/zip/{use_ref}")
        return {"archive_url": archive, "ref": use_ref,
                "subdir": _clean_subdir(use_sub)}
    scheme = urlsplit(cleaned).scheme.lower()
    if scheme not in ("http", "https"):
        raise PluginInstallError("只支持 http(s) 的 ZIP 或 GitHub 仓库地址。")
    use_sub = str(subdir or "").strip()
    return {"archive_url": cleaned, "ref": "", "subdir": _clean_subdir(use_sub)}


def _clean_subdir(value: str) -> str:
    text = str(value or "").replace("\\", "/").strip("/")
    if not text:
        return ""
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise PluginInstallError("子目录参数不能包含路径穿越。")
    return "/".join(parts)


def _download(url: str, dest: Path) -> None:
    headers = {"User-Agent": "FolioForge-PluginManager/1.0",
               "Accept": "application/zip, application/octet-stream"}
    token = os.environ.get("FOLIOFORGE_PLUGIN_TOKEN", "").strip()
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request,
                                    timeout=DOWNLOAD_TIMEOUT_SEC) as response:
            declared = response.headers.get("Content-Length") or "0"
            try:
                if int(declared) > MAX_DOWNLOAD_BYTES:
                    raise PluginInstallError("下载体积超过上限，已取消安装。")
            except ValueError:
                pass
            written = 0
            with dest.open("wb") as stream:
                while True:
                    chunk = response.read(262144)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_DOWNLOAD_BYTES:
                        raise PluginInstallError("下载体积超过上限，已取消安装。")
                    stream.write(chunk)
    except PluginInstallError:
        raise
    except Exception as exc:  # noqa: BLE001 - 网络层错误统一提示
        raise PluginInstallError(f"下载插件包失败：{exc}") from exc


def _safe_extract(zip_path: Path, dest: Path) -> None:
    dest_root = dest.resolve()
    try:
        archive = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise PluginInstallError(f"下载内容不是有效的 ZIP 归档：{exc}") from exc
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise PluginInstallError("ZIP 条目数量超过上限，已拒绝安装。")
        total = 0
        for info in infos:
            raw = info.filename.replace("\\", "/")
            if not raw or raw.endswith("/"):
                continue
            if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
                raise PluginInstallError("ZIP 包含绝对路径条目，已拒绝安装。")
            parts = [part for part in raw.split("/")
                     if part not in ("", ".")]
            if any(part == ".." for part in parts):
                raise PluginInstallError("ZIP 包含路径穿越条目，已拒绝安装。")
            mode = info.external_attr >> 16
            if mode and stat_mod.S_ISLNK(mode):
                raise PluginInstallError("ZIP 包含符号链接条目，已拒绝安装。")
            total += info.file_size
            if total > MAX_EXTRACT_BYTES:
                raise PluginInstallError("ZIP 解压体积超过上限，已拒绝安装。")
            target = (dest_root / Path(*parts)).resolve()
            try:
                target.relative_to(dest_root)
            except ValueError:
                raise PluginInstallError(
                    "ZIP 条目路径越界，已拒绝安装。") from None
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output, 1 << 20)


def _find_manifest_dir(root: Path, subdir: str = "") -> Path:
    root = root.resolve()
    if subdir:
        candidate = (root / subdir).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            raise PluginInstallError("子目录参数越界，已拒绝安装。") from None
        if (candidate / "plugin.json").is_file():
            return candidate
        raise PluginInstallError(f"子目录 {subdir} 中没有找到 plugin.json。")
    candidates: list[Path] = []
    if (root / "plugin.json").is_file():
        candidates.append(root)
    for pattern in ("*/plugin.json", "*/*/plugin.json", "*/*/*/plugin.json"):
        for path in sorted(root.glob(pattern)):
            parent = path.parent
            if parent not in candidates:
                candidates.append(parent)
    if not candidates:
        raise PluginInstallError("压缩包中没有找到 plugin.json。")
    if len(candidates) > 1:
        names = ", ".join(str(path.relative_to(root))
                          for path in candidates[:5])
        raise PluginInstallError(
            f"压缩包中发现多个插件目录（{names}），请用 --subdir 指定。")
    return candidates[0]


# ---------------------------------------------------------------- 安装 ----
def _stage_and_install(candidate: Path, plugins_dir: Path,
                       expected_id: str | None = None) -> dict[str, Any]:
    plugins_dir = plugins_dir.resolve()
    plugins_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = candidate / "plugin.json"
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PluginInstallError(f"无法读取插件清单：{exc}") from exc
    plugin_id = str(raw.get("id") or "").strip() if isinstance(
        raw, dict) else ""
    if not PLUGIN_ID_RE.match(plugin_id):
        raise PluginInstallError(f"插件清单 id 非法：{plugin_id!r}")
    if expected_id and plugin_id != expected_id:
        raise PluginInstallError(
            f"清单 id 与目录清单不一致：{plugin_id!r} != {expected_id!r}")
    target = plugins_dir / plugin_id
    if target.exists():
        raise PluginInstallError(f"插件 {plugin_id} 已安装；如需重装请先卸载。")
    staging = plugins_dir / (
        f".install-{plugin_id}-{os.getpid()}-{int(time.time() * 1000)}")
    try:
        shutil.copytree(candidate, staging)
        load_manifest(staging / "plugin.json", check_dir=False)
        os.replace(staging, target)
    except PluginError as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise PluginInstallError(str(exc)) from exc
    except PluginInstallError:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return {"id": plugin_id, "name": str((raw or {}).get("name") or plugin_id),
            "version": str((raw or {}).get("version") or "0.0.0"),
            "path": str(target)}


def install_official(plugin_id: str, *, plugins_dir: str | Path | None = None,
                     data_dir: str | Path | None = None,
                     enable: bool = True,
                     catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    """官方插件单源直载：校验包源并登记启停状态，不再复制代码到安装区。"""
    entry = official_entry(plugin_id, catalog)
    bundle = (REPO_ROOT / entry["bundle_path"]).resolve()
    if not (bundle / "plugin.json").is_file():
        raise PluginInstallError(f"官方包源缺失：{entry['bundle_path']}")
    try:
        manifest = load_manifest(bundle / "plugin.json")
    except PluginError as exc:
        raise PluginInstallError(str(exc)) from exc
    root = _resolve_plugins_dir(plugins_dir)
    if (root / plugin_id).exists():
        raise PluginInstallError(f"插件 {plugin_id} 已安装；如需重装请先卸载。")
    if data_dir is not None:
        payload = _read_state(data_dir)
        existing = payload["plugins"].get(plugin_id)
        if isinstance(existing, dict) and existing.get("source") == "install":
            raise PluginInstallError(
                f"插件 {plugin_id} 已安装；如需重装请先卸载。")
        if isinstance(existing, dict) and existing.get("source") in (
                "default", "uninstalled", ""):
            # 默认占位 / 已卸载条目：安装是显式动作，按请求落启停。
            payload["plugins"][plugin_id] = {
                "enabled": bool(enable),
                "source": "install",
                "updated_at": _stamp(),
            }
            _write_state(data_dir, payload)
        else:
            ensure_state_entry(data_dir, plugin_id, enable)
    return {"id": plugin_id, "name": manifest.name,
            "version": manifest.version, "path": str(bundle)}


def install_from_zip_bytes(zip_bytes: bytes, *,
                           plugins_dir: str | Path | None = None,
                           data_dir: str | Path | None = None,
                           subdir: str = "",
                           enable: bool = True) -> dict[str, Any]:
    """直接从内存中的 ZIP 安装（测试与离线场景复用同一套安全逻辑）。"""
    with tempfile.TemporaryDirectory(prefix="folioforge-plugin-") as tmp:
        tmp_path = Path(tmp)
        archive = tmp_path / "archive.zip"
        archive.write_bytes(zip_bytes)
        extract = tmp_path / "extract"
        extract.mkdir()
        _safe_extract(archive, extract)
        candidate = _find_manifest_dir(extract, _clean_subdir(subdir))
        result = _stage_and_install(candidate, _resolve_plugins_dir(plugins_dir))
        if data_dir is not None:
            ensure_state_entry(data_dir, result["id"], enable)
        return result


def install_from_url(url: str, *, plugins_dir: str | Path | None = None,
                     data_dir: str | Path | None = None,
                     ref: str | None = None, subdir: str | None = None,
                     enable: bool = True) -> dict[str, Any]:
    resolved = resolve_source(url, ref=ref, subdir=subdir)
    with tempfile.TemporaryDirectory(prefix="folioforge-plugin-") as tmp:
        tmp_path = Path(tmp)
        archive = tmp_path / "archive.zip"
        extract = tmp_path / "extract"
        extract.mkdir()
        _download(resolved["archive_url"], archive)
        _safe_extract(archive, extract)
        candidate = _find_manifest_dir(extract, resolved["subdir"])
        result = _stage_and_install(candidate,
                                    _resolve_plugins_dir(plugins_dir))
        if data_dir is not None:
            ensure_state_entry(data_dir, result["id"], enable)
        return result


def install_from_local_dir(source_dir: str | Path, *,
                           plugins_dir: str | Path | None = None,
                           data_dir: str | Path | None = None,
                           enable: bool = True) -> dict[str, Any]:
    """从本地目录安装（开发挂载 / 私有插件）；仍执行同一套 host_api 校验。"""
    source = Path(source_dir).expanduser().resolve()
    if not source.is_dir():
        raise PluginInstallError(f"本地插件目录不存在：{source}")
    if not (source / "plugin.json").is_file():
        raise PluginInstallError("本地目录缺少 plugin.json。")
    target_root = _resolve_plugins_dir(plugins_dir)
    try:
        source.relative_to(target_root)
    except ValueError:
        pass
    else:
        raise PluginInstallError("源目录已位于插件安装区；如需重装请先卸载。")
    result = _stage_and_install(source, target_root)
    if data_dir is not None:
        ensure_state_entry(data_dir, result["id"], enable)
    return result


def install_from_catalog(plugin_id: str, *,
                         plugins_dir: str | Path | None = None,
                         data_dir: str | Path | None = None,
                         enable: bool = True,
                         catalog: dict[str, Any] | None = None
                         ) -> dict[str, Any]:
    data = catalog or load_catalog()
    entry = find_entry(plugin_id, data)
    source_type = entry["source_type"]
    if source_type == "official":
        return install_official(plugin_id, plugins_dir=plugins_dir,
                                data_dir=data_dir, enable=enable,
                                catalog=data)
    if source_type == "github":
        return install_from_url(entry["repo_url"], plugins_dir=plugins_dir,
                                data_dir=data_dir, ref=entry.get("ref"),
                                subdir=entry.get("subdir"), enable=enable)
    url = entry["url"]
    sha256 = entry.get("sha256") or ""
    resolved = resolve_source(url, subdir=entry.get("subdir"))
    with tempfile.TemporaryDirectory(prefix="folioforge-plugin-") as tmp:
        tmp_path = Path(tmp)
        archive = tmp_path / "archive.zip"
        extract = tmp_path / "extract"
        extract.mkdir()
        _download(resolved["archive_url"], archive)
        if sha256:
            if not SHA256_RE.match(sha256):
                raise PluginInstallError("目录清单中的 sha256 格式不正确。")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            if digest.lower() != sha256.lower():
                raise PluginInstallError("ZIP 校验和不匹配，已拒绝安装。")
        _safe_extract(archive, extract)
        candidate = _find_manifest_dir(extract, resolved["subdir"])
        result = _stage_and_install(candidate,
                                    _resolve_plugins_dir(plugins_dir),
                                    expected_id=plugin_id)
        if data_dir is not None:
            ensure_state_entry(data_dir, plugin_id, enable)
        return result


def _mark_official_uninstalled(data_dir: str | Path, plugin_id: str) -> bool:
    """官方插件卸载只落状态（disabled/uninstalled），包源永远保留。"""
    payload = _read_state(data_dir)
    plugins = payload["plugins"]
    changed = False
    entry = plugins.get(plugin_id)
    if not isinstance(entry, dict) or entry.get("source") != "uninstalled" \
            or entry.get("enabled") is not False:
        plugins[plugin_id] = {
            "enabled": False,
            "source": "uninstalled",
            "updated_at": _stamp(),
        }
        changed = True
    auto = payload.get("auto_enabled") or []
    if plugin_id in auto:
        payload["auto_enabled"] = [item for item in auto if item != plugin_id]
        changed = True
    if changed:
        _write_state(data_dir, payload)
    return changed


def uninstall(plugin_id: str, *, plugins_dir: str | Path | None = None,
              data_dir: str | Path | None = None) -> dict[str, Any]:
    plugin_id = str(plugin_id or "").strip()
    if not PLUGIN_ID_RE.match(plugin_id):
        raise PluginInstallError(f"插件 id 非法：{plugin_id!r}")
    root = _resolve_plugins_dir(plugins_dir)
    target = (root / plugin_id)
    try:
        official_entry(plugin_id)
        is_official = True
    except CatalogError:
        is_official = False
    registry_root = (REPO_ROOT / "registry").resolve()
    removed = False
    if target.exists():
        resolved = target.resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            raise PluginInstallError("插件目录越界，已拒绝删除。") from None
        try:
            resolved.relative_to(registry_root)
        except ValueError:
            pass
        else:
            raise PluginInstallError("官方包源为单源真值，拒绝删除。")
        if not target.is_dir():
            raise PluginInstallError("插件路径不是目录，已拒绝删除。")
        shutil.rmtree(target)
        removed = True
    if data_dir is not None:
        state_changed = (_mark_official_uninstalled(data_dir, plugin_id)
                         if is_official
                         else remove_state_entry(data_dir, plugin_id))
    else:
        state_changed = False
    if not removed and not state_changed:
        raise PluginInstallError(f"插件 {plugin_id} 未安装。")
    return {"ok": True, "id": plugin_id, "removed": removed,
            "state_updated": state_changed}


# ------------------------------------------------------------ 升级补齐 ----
def restore_official_bundle(plugin_id: str,
                            plugins_dir: str | Path | None = None,
                            catalog: dict[str, Any] | None = None) -> bool:
    """官方插件单源直载：仅校验包源存在且清单合法，不再复制代码。

    返回官方包源是否可用；默认安装区下官方源自动参与发现，调用方重新
    discover 即可。``plugins_dir`` 仅为兼容旧调用签名保留。
    """
    try:
        entry = official_entry(plugin_id, catalog)
    except CatalogError:
        return False
    bundle = (REPO_ROOT / entry["bundle_path"]).resolve()
    if not (bundle / "plugin.json").is_file():
        return False
    try:
        load_manifest(bundle / "plugin.json")
    except PluginError:
        return False
    return True
