# -*- coding: utf-8 -*-
"""Note Studio 探测与静默唤醒。

工作台只负责“发现并拉起”同级的 ``local-study-core``，不复制其代码、不读取其配置。
默认按优先级探测：便携包内置 ``<本仓库>/studio/app_launcher.py``，其次
双仓开发态 ``<本仓库>/../local-study-core/app_launcher.py``；可用
``FOLIOFORGE_STUDIO_HOME`` 覆盖（测试或非标准安装时使用）。

返回结构统一为 ``{"ok": True, "ready": bool, "status": str, ...}``：
``ready=False`` 表示请求本身成功处理，但 Note Studio 暂不可用，前端据此展示友好引导。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from .subprocess_utils import silent_subprocess_kwargs

DEFAULT_PORT = 8768
STUDIO_HOME_ENV = "FOLIOFORGE_STUDIO_HOME"
LAUNCH_TIMEOUT_SEC = 12.0
PROBE_TIMEOUT_SEC = 0.8
REPO_ROOT = Path(__file__).resolve().parents[2]
BUNDLED_DIRNAME = "studio"
SIBLING_DIRNAME = "local-study-core"

_LAUNCH_LOCK = threading.Lock()


def studio_url(port: int = DEFAULT_PORT) -> str:
    return "http://localhost:%d/" % int(port)


def studio_candidates(repo_root: str | Path | None = None) -> list[Path]:
    """Note Studio 候选目录（按优先级）：环境变量 > 便携包内置 > 同级开发仓。"""
    override = (os.environ.get(STUDIO_HOME_ENV) or "").strip()
    if override:
        return [Path(override).expanduser().resolve()]
    repo = Path(repo_root).resolve() if repo_root else REPO_ROOT
    return [
        (repo / BUNDLED_DIRNAME).resolve(),
        (repo.parent / SIBLING_DIRNAME).resolve(),
    ]


def studio_home(repo_root: str | Path | None = None) -> Path:
    """返回实际命中的 Note Studio 目录；都不存在时返回首选候选。"""
    candidates = studio_candidates(repo_root)
    for candidate in candidates:
        if (candidate / "app_launcher.py").is_file():
            return candidate
    return candidates[0]


def _home() -> Path:
    return studio_home()


def find_launcher(repo_root: str | Path | None = None) -> Path | None:
    for candidate in studio_candidates(repo_root):
        launcher = candidate / "app_launcher.py"
        if launcher.is_file():
            return launcher
    return None


def read_launcher_pid(repo_root: str | Path | None = None) -> int | None:
    """读取当前 Note Studio 启动器写入的 ``state/studio/launcher.pid``。"""
    launcher = find_launcher(repo_root)
    if launcher is None:
        return None
    pid_file = launcher.parent / "state" / "studio" / "launcher.pid"
    try:
        text = pid_file.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    try:
        pid = int(text)
    except ValueError:
        return None
    return pid if pid > 0 else None


def probe_studio(port: int = DEFAULT_PORT,
                 timeout: float = PROBE_TIMEOUT_SEC) -> dict[str, Any] | None:
    """探测 8768；只有明确返回 service=note-studio 才算存活。"""
    # 直连 IPv4 回环地址，规避 Windows 下 localhost 先探 IPv6 ::1 造成的 ~600ms 阻塞。
    loopback = ".".join(("127", "0", "0", "1"))
    probe_url = f"http://{loopback}:{int(port)}/api/health"
    try:
        with urllib.request.urlopen(probe_url, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 - 未启动/超时/非 JSON 都视为未就绪
        return None
    if isinstance(payload, dict) and payload.get("service") == "note-studio":
        return payload
    return None


def _port_open(port: int) -> bool:
    for host in ("localhost", "::1"):
        try:
            with socket.create_connection((host, int(port)), timeout=0.4):
                return True
        except OSError:
            continue
    return False


def _pythonw() -> str:
    executable = Path(sys.executable)
    if os.name == "nt":
        candidate = executable.with_name("pythonw.exe")
        if candidate.is_file():
            return str(candidate)
    return str(executable)


def _not_installed() -> dict[str, Any]:
    return {
        "ok": True,
        "ready": False,
        "status": "studio_not_installed",
        "url": "",
        "message": "还没有找到 Note Studio。",
        "help": (
            "请确认已安装 local-study-core，并把它放在本工作台的同级目录"
            "（默认路径为 ../local-study-core）。也可以暂不安装，直接在"
            "「空间与资料」中导入或管理 Markdown / PDF 文档。"
        ),
    }


def open_studio(port: int = DEFAULT_PORT,
               timeout: float = LAUNCH_TIMEOUT_SEC) -> dict[str, Any]:
    """探测并（必要时）静默启动 Note Studio，返回可跳转的 URL。

    这是阻塞调用：最多等待 ``timeout`` 秒。前端应先打开占位窗口，拿到结果后跳转。
    """
    port = int(port or DEFAULT_PORT)
    with _LAUNCH_LOCK:
        if probe_studio(port):
            return {
                "ok": True, "ready": True, "status": "already_running",
                "url": studio_url(port),
                "message": "Note Studio 已经在运行。",
            }
        if _port_open(port):
            return {
                "ok": True, "ready": False, "status": "port_busy",
                "url": "",
                "message": "端口 %d 已被其他程序占用，Note Studio 无法启动。" % port,
                "help": "请先关闭占用该端口的程序，或重启电脑后重试。",
            }
        launcher = find_launcher()
        if launcher is None:
            return _not_installed()
        command = [
            _pythonw(), str(launcher),
            "--port", str(port),
            "--no-browser",
        ]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) \
            if os.name == "nt" else 0
        try:
            process = subprocess.Popen(
                command, cwd=str(launcher.parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                **silent_subprocess_kwargs(creationflags),
            )
        except OSError as exc:
            return {
                "ok": True, "ready": False, "status": "launch_failed",
                "url": "",
                "message": "Note Studio 启动失败：%s" % exc,
                "help": "请检查 local-study-core 的 Python 环境后重试。",
            }
        deadline = time.monotonic() + max(1.0, float(timeout))
        while time.monotonic() < deadline:
            if probe_studio(port, timeout=0.4):
                return {
                    "ok": True, "ready": True, "status": "started",
                    "url": studio_url(port),
                    "message": "Note Studio 已启动。",
                    "pid": process.pid,
                }
            if process.poll() is not None:
                return {
                    "ok": True, "ready": False, "status": "launch_failed",
                    "url": "",
                    "message": "Note Studio 启动进程提前退出了。",
                    "help": "请检查 local-study-core 的 Python 环境，或直接在"
                            "「空间与资料」导入 PDF / Markdown 资料。",
                }
            time.sleep(0.2)
        return {
            "ok": True, "ready": False, "status": "timeout",
            "url": "",
            "message": "Note Studio 启动超时，尚未通过健康检查。",
            "help": "可以稍等片刻重试；也可以直接在「空间与资料」导入 PDF / "
                    "Markdown 讲义。",
        }
