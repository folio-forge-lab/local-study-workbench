# -*- coding: utf-8 -*-
"""兼容转发层：实现位于 registry/bundles/study_pack/compendium/cli.py。"""
from __future__ import annotations

from registry.bundles.study_pack.compendium.cli import main  # noqa: F401

from registry.bundles.study_pack.compendium import cli as _impl


def __getattr__(name: str):
    return getattr(_impl, name)


def __dir__() -> list[str]:
    return dir(_impl)
