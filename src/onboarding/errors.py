# -*- coding: utf-8 -*-
"""新手引导错误与公共入口。"""
from __future__ import annotations


class OnboardingError(RuntimeError):
    """可安全展示给学习者的引导错误。"""
