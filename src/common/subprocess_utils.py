# -*- coding: utf-8 -*-
"""跨平台静默 Windows 子进程启动参数。

Windows 下从无控制台宿主（pythonw / 计划任务 / GUI）启动 ``python.exe``、
``cmd`` / ``.bat`` / PowerShell 等控制台程序时，默认会闪现黑色命令框。
统一在这里构造 ``CREATE_NO_WINDOW`` 与隐藏窗口 ``STARTUPINFO``，所有子进程
调用点通过 ``**silent_subprocess_kwargs()`` 接入；非 Windows 平台返回空字典。
"""
from __future__ import annotations

import os
import subprocess
from typing import Any

_CREATE_NO_WINDOW = 0x08000000
_CREATE_NEW_CONSOLE = 0x00000010
_STARTF_USESHOWWINDOW = 0x00000001
_SW_HIDE = 0


def silent_subprocess_kwargs(creationflags: int = 0,
                             startupinfo: Any = None) -> dict[str, Any]:
    """返回隐藏 Windows 控制台窗口的 subprocess 关键字参数。

    仅在 ``os.name == "nt"`` 时生效；``creationflags`` 会按位或合并进
    ``CREATE_NO_WINDOW``，并清除冲突的 ``CREATE_NEW_CONSOLE`` 位；同时设置
    ``STARTUPINFO.dwFlags |= STARTF_USESHOWWINDOW`` 与 ``wShowWindow = SW_HIDE``。
    """
    if os.name != "nt":
        return {}
    no_window = int(getattr(subprocess, "CREATE_NO_WINDOW",
                            _CREATE_NO_WINDOW) or _CREATE_NO_WINDOW)
    new_console = int(getattr(subprocess, "CREATE_NEW_CONSOLE",
                              _CREATE_NEW_CONSOLE) or _CREATE_NEW_CONSOLE)
    flags = int(creationflags or 0)
    flags &= ~new_console
    flags |= no_window
    info = startupinfo
    if info is None:
        startupinfo_cls = getattr(subprocess, "STARTUPINFO", None)
        info = startupinfo_cls() if startupinfo_cls is not None else type(
            "STARTUPINFO", (), {})()
    try:
        current_flags = int(getattr(info, "dwFlags", 0) or 0)
    except (TypeError, ValueError):
        current_flags = 0
    info.dwFlags = current_flags | int(getattr(
        subprocess, "STARTF_USESHOWWINDOW", _STARTF_USESHOWWINDOW)
        or _STARTF_USESHOWWINDOW)
    info.wShowWindow = int(getattr(subprocess, "SW_HIDE", _SW_HIDE) or 0)
    return {"creationflags": flags, "startupinfo": info}


windows_subprocess_kwargs = silent_subprocess_kwargs
