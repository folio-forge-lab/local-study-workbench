# -*- coding: utf-8 -*-
"""桌面快捷方式启动入口：探活 → 按需无窗口拉起服务 → 打开工作台。

双击桌面快捷方式时执行（Windows 由 ``pythonw.exe`` 启动，无控制台窗口）：

1. 探测 ``http://localhost:<web>/api/v1/health`` 与网关 ``/health``；
2. 未在线时在后台无窗口拉起缺失的 Web / Gateway 进程（复用当前
   ``--data-dir`` 与端口），最多等待 8 秒；
3. 打开工作台页面：``--app-window`` 优先使用 Edge / Chrome 的
   ``--app=`` 独立窗口，找不到浏览器时回退 ``webbrowser.open``。

诊断日志写入 ``<data-dir>/state/desktop_launcher.log``，不进入仓库。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .subprocess_utils import silent_subprocess_kwargs

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WEB_PORT = 8765
DEFAULT_GATEWAY_PORT = 8766
WAIT_SECONDS = 8.0
PROBE_TIMEOUT = 6.0  # /api/v1/health 会聚合全部探针，慢机器上约 3s
POLL_INTERVAL = 0.35
LOG_MAX_BYTES = 512 * 1024


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log_line(data_dir: str | Path, message: str) -> None:
    """追加一行启动日志；文件过大时轮转一份 .1，绝不因日志失败阻断启动。"""
    try:
        state = Path(data_dir).expanduser().resolve() / "state"
        state.mkdir(parents=True, exist_ok=True)
        path = state / "desktop_launcher.log"
        if path.is_file() and path.stat().st_size > LOG_MAX_BYTES:
            backup = path.with_suffix(".log.1")
            try:
                if backup.exists():
                    backup.unlink()
                path.replace(backup)
            except OSError:
                pass
        with path.open("a", encoding="utf-8") as stream:
            stream.write(f"[{_now()}] {message}\n")
    except OSError:
        pass
    try:
        print(message)
    except Exception:  # noqa: BLE001 - pythonw 下 stdout 不可用
        pass


def _get_json(url: str, timeout: float = PROBE_TIMEOUT) -> dict[str, Any] | None:
    try:
        request = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read(200_000).decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 - 未启动 / 超时 / 非 JSON 都视为未就绪
        return None
    return payload if isinstance(payload, dict) else None


def web_online(port: int) -> bool:
    payload = _get_json(f"http://localhost:{int(port)}/api/v1/health")
    return bool(payload and payload.get("ok") is True
                and (payload.get("service") == "folioforge-web"
                     or "status" in payload or "items" in payload))


def gateway_online(port: int) -> bool:
    payload = _get_json(f"http://localhost:{int(port)}/health")
    return bool(payload and payload.get("service") == "folioforge-gateway")


def port_open(port: int, host: str = "localhost", timeout: float = 0.4) -> bool:
    import socket
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


# ------------------------------------------------------------ 后台拉起 ----
def _spawn_kwargs() -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "cwd": str(REPO_ROOT),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        flags = 0
        for name in ("DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP"):
            flags |= getattr(subprocess, name, 0)
        kwargs.update(silent_subprocess_kwargs(flags))
    else:
        kwargs["start_new_session"] = True
    return kwargs


def spawn_service(name: str, data_dir: str | Path, port: int,
                  python_exe: str | Path | None = None
                  ) -> subprocess.Popen | None:
    """在后台无窗口拉起 Web 或 Gateway；状态文件与 Token 由工作区自行复用。"""
    exe = Path(python_exe) if python_exe else Path(sys.executable)
    if os.name == "nt":
        candidate = exe.with_name("pythonw.exe")
        if candidate.is_file():
            exe = candidate
    if name == "web":
        args = [str(exe), "-m", "src.web",
                "--data-dir", str(Path(data_dir).expanduser().resolve()),
                "--port", str(int(port))]
    elif name == "gateway":
        args = [str(exe), "-m", "src.gateway",
                "--data-dir", str(Path(data_dir).expanduser().resolve()),
                "--serve", "--port", str(int(port))]
    else:
        raise ValueError(f"未知服务：{name}")
    try:
        return subprocess.Popen(args, **_spawn_kwargs())
    except OSError:
        return None


def ensure_services(data_dir: str | Path, web_port: int, gateway_port: int, *,
                    wait_seconds: float = WAIT_SECONDS,
                    web_probe: Callable[[int], bool] | None = None,
                    gateway_probe: Callable[[int], bool] | None = None,
                    spawn: Callable[[str, str | Path, int], Any] | None = None,
                    port_check: Callable[[int], bool] | None = None,
                    sleep: Callable[[float], None] = time.sleep,
                    ) -> dict[str, Any]:
    """确保 Web / Gateway 在线；已在线不重复拉起，端口被占则不硬拉。"""
    probe_web = web_probe or web_online
    probe_gateway = gateway_probe or gateway_online
    spawn_fn = spawn or spawn_service
    port_busy = port_check or port_open
    report: dict[str, Any] = {
        "web": bool(probe_web(web_port)),
        "gateway": bool(probe_gateway(gateway_port)),
        "port_open": {"web": False, "gateway": False},
        "spawned": [], "busy": [], "errors": [],
    }
    for name, port, online in (("web", web_port, report["web"]),
                               ("gateway", gateway_port, report["gateway"])):
        if online:
            continue
        if port_busy(port):
            # 端口已开但健康检查未通过：可能仍在启动；先不拉起，交给下面的轮询。
            report["busy"].append(name)
            continue
        try:
            spawn_fn(name, data_dir, port)
            report["spawned"].append(name)
        except Exception as exc:  # noqa: BLE001 - 拉起失败只记录
            report["errors"].append(f"{name} 拉起失败：{type(exc).__name__}: {exc}")
    deadline = time.monotonic() + max(0.0, float(wait_seconds))
    while True:
        report["web"] = bool(probe_web(web_port))
        report["gateway"] = bool(probe_gateway(gateway_port))
        report["port_open"]["web"] = bool(port_busy(web_port))
        report["port_open"]["gateway"] = bool(port_busy(gateway_port))
        if report["web"] and report["gateway"]:
            break
        if time.monotonic() >= deadline:
            break
        sleep(POLL_INTERVAL)
    for name in report["busy"]:
        if not report.get(name):
            report["errors"].append(
                f"{name} 端口被占用但未通过健康检查，已跳过拉起。")
    report["ready"] = bool(report["web"] and report["gateway"])
    return report


# ------------------------------------------------------------ 打开页面 ----
def find_app_browser() -> str | None:
    """查找支持 ``--app=`` 的 Edge / Chrome；找不到返回 None。"""
    if os.name == "nt":
        roots = [os.environ.get("PROGRAMFILES(X86)") or "",
                 os.environ.get("PROGRAMFILES") or "",
                 os.environ.get("LOCALAPPDATA") or ""]
        relative = (
            r"Microsoft\Edge\Application\msedge.exe",
            r"Google\Chrome\Application\chrome.exe",
        )
        for root in roots:
            if not root:
                continue
            for tail in relative:
                candidate = Path(root) / tail
                if candidate.is_file():
                    return str(candidate)
        for name in ("msedge.exe", "chrome.exe"):
            found = shutil.which(name)
            if found:
                return found
        return None
    if sys.platform == "darwin":
        apps = (
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        )
        return next((path for path in apps if Path(path).is_file()), None)
    for name in ("microsoft-edge", "google-chrome", "chromium",
                 "chromium-browser", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def open_workbench(web_port: int, *, app_window: bool = False,
                   opener: Callable[[str], Any] | None = None,
                   browser_finder: Callable[[], str | None] | None = None,
                   spawn: Callable[..., Any] | None = None) -> str:
    """打开工作台页面；返回 ``app`` / ``browser`` / ``none``。"""
    url = f"http://localhost:{int(web_port)}/"
    browser = (browser_finder or find_app_browser)() if app_window else None
    if app_window and browser:
        try:
            (spawn or subprocess.Popen)(
                [browser, f"--app={url}", "--new-window"],
                **_spawn_kwargs())
            return "app"
        except OSError:
            pass
    try:
        (opener or webbrowser.open)(url)
        return "browser"
    except Exception:  # noqa: BLE001 - 无浏览器的服务器环境
        return "none"


# ------------------------------------------------------------ 主入口 ----
def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
    parser = argparse.ArgumentParser(
        prog="python -m src.common.desktop_launcher",
        description="桌面快捷方式启动器：自动探活、按需拉起工作台并打开页面")
    parser.add_argument("--data-dir", default="",
                        help="工作区目录（默认 $STUDY_WORKBENCH_DATA_DIR 或 ./my-workbench）")
    parser.add_argument("--web-port", type=int, default=DEFAULT_WEB_PORT)
    parser.add_argument("--gateway-port", type=int, default=DEFAULT_GATEWAY_PORT)
    parser.add_argument("--app-window", action="store_true",
                        help="优先用 Edge / Chrome 的独立应用窗口打开")
    parser.add_argument("--no-open", action="store_true",
                        help="只探活 / 拉起服务，不打开浏览器（排障用）")
    parser.add_argument("--wait-seconds", type=float, default=WAIT_SECONDS)
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir or
                    (os.environ.get("STUDY_WORKBENCH_DATA_DIR") or "")
                    or "my-workbench").expanduser().resolve()
    log_line(data_dir, "启动器检查工作台服务…")
    report = ensure_services(data_dir, args.web_port, args.gateway_port,
                             wait_seconds=args.wait_seconds)
    if report["spawned"]:
        log_line(data_dir, "已后台拉起：" + "、".join(report["spawned"])
                 + "（复用现有数据目录与令牌）")
    if report["errors"]:
        for error in report["errors"]:
            log_line(data_dir, "提示：" + error)
    log_line(data_dir, "服务状态：Web %s / Gateway %s"
             % ("在线" if report["web"] else "离线",
                "在线" if report["gateway"] else "离线"))
    web_ready = bool(report["web"]
                     or (report.get("port_open") or {}).get("web"))
    if args.no_open:
        return 0 if web_ready else 1
    if not web_ready:
        log_line(data_dir, "Web 未在等待时间内就绪，未打开页面。")
        return 1
    opened = open_workbench(args.web_port, app_window=args.app_window)
    log_line(data_dir, "已打开工作台（%s）：http://localhost:%d/"
             % (opened, args.web_port))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
