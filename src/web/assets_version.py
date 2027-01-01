# -*- coding: utf-8 -*-
"""前端与插件静态资源内容指纹（用于缓存刷新与 Service Worker 池版本隔离）。"""
from __future__ import annotations

import hashlib
import threading
import time
from pathlib import Path

from ..plugins.loader import OFFICIAL_BUNDLES_DIR, official_bundles_active

_CACHE_LOCK = threading.Lock()
_CACHE_ENTRY: tuple[Path | None, tuple[tuple[str, int, int], ...], str] | None = None
_ASSET_SUFFIXES = (".js", ".css", ".json")


def _iter_watched_files(plugins_dir: Path | None) -> list[Path]:
    web_dir = Path(__file__).resolve().parent
    files: list[Path] = []
    for rel in ("page.py", "bridge_router.js"):
        candidate = web_dir / rel
        if candidate.is_file():
            files.append(candidate)
    katex_dir = web_dir / "assets" / "katex"
    if katex_dir.is_dir():
        for name in ("katex.min.css", "katex.min.js"):
            candidate = katex_dir / name
            if candidate.is_file():
                files.append(candidate)
        auto_render = katex_dir / "contrib" / "auto-render.min.js"
        if auto_render.is_file():
            files.append(auto_render)
    for sub_name in ("styles", "app"):
        sub_dir = web_dir / "assets" / sub_name
        if sub_dir.is_dir():
            for item in sorted(sub_dir.rglob("*")):
                if item.is_file() and item.suffix.lower() in _ASSET_SUFFIXES:
                    files.append(item)
    plugin_roots: list[Path] = []
    if plugins_dir is not None and plugins_dir.is_dir():
        plugin_roots.append(plugins_dir)
    if official_bundles_active(plugins_dir) and OFFICIAL_BUNDLES_DIR.is_dir():
        plugin_roots.append(OFFICIAL_BUNDLES_DIR)
    for plugins_root_dir in plugin_roots:
        for plugin_root in sorted(plugins_root_dir.iterdir()):
            if not plugin_root.is_dir():
                continue
            web_sub = plugin_root / "web"
            if web_sub.is_dir():
                for item in sorted(web_sub.rglob("*")):
                    if item.is_file() and item.suffix.lower() in _ASSET_SUFFIXES:
                        files.append(item)
            plugin_py = plugin_root / "plugin.py"
            if plugin_root.name == "device_bridge" and plugin_py.is_file():
                files.append(plugin_py)
    return files


def compute_asset_version(plugins_dir: Path | None = None) -> str:
    """计算受管前端/插件静态资源的 10 位内容短指纹（stat 命中时复用缓存）。"""
    global _CACHE_ENTRY
    resolved = Path(plugins_dir).resolve() if plugins_dir is not None else None
    watched = _iter_watched_files(resolved)
    signature: list[tuple[str, int, int]] = []
    for path in watched:
        try:
            st = path.stat()
            signature.append((str(path), int(st.st_mtime_ns), int(st.st_size)))
        except OSError:
            continue
    sig_tuple = tuple(signature)
    now_ns = time.time_ns()
    # Windows 文件修改时间存在数毫秒延迟：刚写入的资源即使 content 已变，
    # mtime_ns 也可能与上一次相同，此时不走 stat 缓存以免返回陈旧指纹。
    recently_written = any(abs(now_ns - mtime) < 2_000_000_000
                           for _path, mtime, _size in sig_tuple)
    with _CACHE_LOCK:
        if _CACHE_ENTRY is not None and _CACHE_ENTRY[0] == resolved \
                and _CACHE_ENTRY[1] == sig_tuple and not recently_written:
            return _CACHE_ENTRY[2]
    digest = hashlib.sha256()
    for path_str, _mtime, _size in sig_tuple:
        p = Path(path_str)
        digest.update(p.name.encode("utf-8", "replace"))
        try:
            digest.update(p.read_bytes())
        except OSError:
            continue
    version = digest.hexdigest()[:10]
    with _CACHE_LOCK:
        _CACHE_ENTRY = (resolved, sig_tuple, version)
    return version
