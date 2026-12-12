# -*- coding: utf-8 -*-
"""零数据新手引导：内置演示课程、首门课程与 Studio 唤醒。"""
from __future__ import annotations

from .course import create_course
from .demo import clear_demo, demo_status, load_demo
from .errors import OnboardingError

__all__ = [
    "OnboardingError",
    "create_course",
    "load_demo",
    "clear_demo",
    "demo_status",
]
