# -*- coding: utf-8 -*-
"""微内核插件系统：清单发现、模块加载、分发安装与注册表。"""
from __future__ import annotations

from .loader import (
    DEFAULT_PLUGINS_DIR,
    HOST_API_VERSION,
    PluginError,
    PluginManifest,
    discover,
    load_module,
    plugins_root,
)
from .registry import (
    PluginRegistry,
    RegistryError,
    learning_data_hits,
)

__all__ = [
    "DEFAULT_PLUGINS_DIR",
    "HOST_API_VERSION",
    "PluginError",
    "PluginManifest",
    "PluginRegistry",
    "RegistryError",
    "discover",
    "learning_data_hits",
    "load_module",
    "plugins_root",
]
