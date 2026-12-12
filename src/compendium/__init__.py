# -*- coding: utf-8 -*-
"""兼容转发层：速查表编译已迁入 registry/bundles/study_pack/compendium。"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_ROOT = _Path(__file__).resolve().parents[2]
if str(_ROOT) not in _sys.path:
    _sys.path.insert(0, str(_ROOT))

from registry.bundles.study_pack.compendium import *  # noqa: E402,F401,F403
from registry.bundles.study_pack.compendium import __all__  # noqa: E402,F401
