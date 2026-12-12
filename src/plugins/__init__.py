# -*- coding: utf-8 -*-
"""微内核插件系统：清单发现、模块加载与注册表。"""
from __future__ import annotations

from .loader import (
    DEFAULT_PLUGINS_DIR,
    PluginError,
    PluginManifest,
    discover,
    load_module,
)
from .registry import (
    PluginRegistry,
    RegistryError,
    learning_data_hits,
)

__all__ = [
    "DEFAULT_PLUGINS_DIR",
    "PluginError",
    "PluginManifest",
    "PluginRegistry",
    "RegistryError",
    "discover",
    "learning_data_hits",
    "load_module",
]
