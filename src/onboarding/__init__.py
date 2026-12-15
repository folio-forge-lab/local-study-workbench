# -*- coding: utf-8 -*-
"""零数据新手引导：内置演示课程、首门课程与 Studio 唤醒。"""
from __future__ import annotations

from .course import bind_local_folder, create_course, import_space_files
from .demo import clear_demo, demo_status, load_demo
from .errors import OnboardingError

__all__ = [
    "OnboardingError",
    "bind_local_folder",
    "create_course",
    "import_space_files",
    "load_demo",
    "clear_demo",
    "demo_status",
]
