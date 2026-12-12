# -*- coding: utf-8 -*-
"""兼容转发层：实现位于 registry/bundles/study_pack/bricks/splitter.py。"""
from __future__ import annotations

from registry.bundles.study_pack.bricks import splitter as _impl


def __getattr__(name: str):
    return getattr(_impl, name)


def __dir__() -> list[str]:
    return dir(_impl)
