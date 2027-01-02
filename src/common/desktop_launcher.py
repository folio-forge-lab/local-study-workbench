# -*- coding: utf-8 -*-
"""FolioForge 桌面应用宿主与快捷方式启动入口。

* ``app_launcher.py`` → :func:`run_app`：傻瓜式一体化桌面宿主（单实例、
  默认 ``./data`` 自动初始化、端口避让、Web + Gateway 子进程监管与退避
  重启、Edge/Chrome ``--app`` 无地址栏窗口、可选系统托盘、退出时优雅
  关闭全部托管子服务）。
* ``python -m src.common.desktop_launcher`` → :func:`main`：保留原有一次性
  探活 / 按需拉起语义，供旧桌面快捷方式与脚本调用。

诊断日志写入 ``<data-dir>/state/desktop_launcher.log``，不进入仓库。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import studio as studio_module
from .atomic import atomic_write_json
from .locking import FileLock
from .subprocess_utils import silent_subprocess_kwargs

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WEB_PORT = 8765
DEFAULT_GATEWAY_PORT = 8766
WAIT_SECONDS = 8.0
PROBE_TIMEOUT = 6.0  # /api/v1/health 会聚合全部探针，慢机器上约 3s
POLL_INTERVAL = 0.35
LOG_MAX_BYTES = 512 * 1024

LOOPBACK = ".".join(("127", "0", "0", "1"))
INSTANCE_RELPATH = Path("state") / "app_instance.json"
LOCK_RELPATH = Path("state") / "app.lock"
HOST_WAIT_SECONDS = 30.0
HOST_POLL_INTERVAL = 0.5
RESTART_BACKOFF = (2.0, 5.0, 15.0, 60.0)
HEALTHY_RESET_SECONDS = 60.0
MAX_RESTARTS = 10
TRAY_MENU_LABELS = (
    "打开主窗口",
    "打开 Note Studio（转笔记）",
    "打开数据目录",
    "重启后台服务",
    "退出",
)


class LaunchError(RuntimeError):
    """桌面宿主启动失败（消息可直接展示给用户）。"""


class PortAllocationError(LaunchError):
    """端口被占用且未启用自动避让，或避让范围内无可用端口。"""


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
def find_app_browser(platform: str | None = None,
                     environ: dict[str, str] | None = None,
                     which: Callable[[str], str | None] | None = None,
                     is_file: Callable[[Path], bool] | None = None
                     ) -> str | None:
    """查找支持 ``--app=`` 的浏览器：优先 Edge（msedge.exe），其次 Chrome。"""
    plat = (platform or sys.platform).lower()
    env = environ if environ is not None else os.environ
    which_fn = which or shutil.which
    exists = is_file or (lambda path: Path(path).is_file())
    if plat.startswith("win"):
        roots = [env.get("PROGRAMFILES(X86)") or "",
                 env.get("PROGRAMFILES") or "",
                 env.get("LOCALAPPDATA") or ""]
        relative = (
            ("Microsoft", "Edge", "Application", "msedge.exe"),
            ("Google", "Chrome", "Application", "chrome.exe"),
        )
        for parts in relative:
            for root in roots:
                if not root:
                    continue
                candidate = Path(root).joinpath(*parts)
                if exists(candidate):
                    return str(candidate)
        for name in ("msedge.exe", "chrome.exe"):
            found = which_fn(name)
            if found:
                return found
        return None
    if plat == "darwin":
        apps = (
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        )
        return next((path for path in apps if exists(Path(path))), None)
    for name in ("microsoft-edge", "google-chrome", "chromium",
                 "chromium-browser", "chrome"):
        found = which_fn(name)
        if found:
            return found
    return None


def app_window_url(web_port: int) -> str:
    """Edge/Chrome ``--app`` 使用的本机回环地址。"""
    return f"http://{LOOPBACK}:{int(web_port)}/"


def build_app_window_command(browser: str | Path, web_port: int) -> list[str]:
    """拼装无地址栏独立桌面窗口命令（``--app=``）。"""
    return [str(browser), f"--app={app_window_url(web_port)}", "--new-window"]


def _launch_url_window(url: str, *,
                       browser_finder: Callable[[], str | None] | None = None,
                       spawn: Callable[..., Any] | None = None,
                       opener: Callable[[str], Any] | None = None
                       ) -> tuple[str, Any]:
    browser = (browser_finder or find_app_browser)()
    if browser:
        try:
            process = (spawn or subprocess.Popen)(
                [str(browser), f"--app={url}", "--new-window"],
                **_spawn_kwargs())
            return "app", process
        except OSError:
            pass
    try:
        (opener or webbrowser.open)(url)
        return "browser", None
    except Exception:  # noqa: BLE001 - 无浏览器的服务器环境
        return "none", None


def open_app_window(web_port: int, *,
                    browser_finder: Callable[[], str | None] | None = None,
                    spawn: Callable[..., Any] | None = None,
                    opener: Callable[[str], Any] | None = None
                    ) -> tuple[str, Any]:
    """返回 ``(mode, process)``；mode 为 ``app`` / ``browser`` / ``none``。"""
    return _launch_url_window(
        app_window_url(web_port), browser_finder=browser_finder,
        spawn=spawn, opener=opener)


def launch_app_window(web_port: int, *,
                      browser_finder: Callable[[], str | None] | None = None,
                      spawn: Callable[..., Any] | None = None,
                      opener: Callable[[str], Any] | None = None) -> str:
    """打开主窗口；返回 ``app`` / ``browser`` / ``none``。"""
    mode, _process = open_app_window(
        web_port, browser_finder=browser_finder, spawn=spawn, opener=opener)
    return mode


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


# ------------------------------------------------------------ 傻瓜式宿主 ----
def default_data_dir(repo_root: str | Path | None = None) -> Path:
    """未指定 ``--data-dir`` 时的默认工作区：程序根目录 ``./data``。"""
    root = Path(repo_root).resolve() if repo_root else REPO_ROOT
    return (root / "data").resolve()


def bootstrap_workspace(data_dir: str | Path) -> dict[str, Any]:
    """零配置初始化纯净工作区：空间与事务底座 + 内置向导默认完成。

    幂等：已有数据 / 已有初始化结果的工作区绝不覆盖；官方插件源码由
    ``registry/bundles/`` 单源直载，不在工作区复制副本，用户可在插件中心
    按需一键开关。
    """
    root = Path(data_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    from .workspace import Workspace
    from ..plugins import setup as plugin_setup
    workspace = Workspace.open(root)
    workspace.ensure_workspace_files()
    fresh = plugin_setup.workspace_fresh(root)
    initialized = False
    if plugin_setup.load_setup(root) is None and fresh:
        plugin_setup.complete(root, skipped=True, installed=[],
                              mode="portable")
        initialized = True
    status = plugin_setup.status(root)
    return {
        "data_dir": str(root),
        "initialized": initialized,
        "fresh": fresh,
        "wizard_required": bool(status.get("wizard_required")),
        "setup_skipped": bool(status.get("skipped")),
    }


def instance_lock_path(data_dir: str | Path) -> Path:
    return Path(data_dir).expanduser().resolve() / LOCK_RELPATH


def instance_info_path(data_dir: str | Path) -> Path:
    return Path(data_dir).expanduser().resolve() / INSTANCE_RELPATH


def read_instance_info(data_dir: str | Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(
            instance_info_path(data_dir).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def write_instance_info(data_dir: str | Path, payload: dict[str, Any]) -> None:
    path = instance_info_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, payload)


def clear_instance_info(data_dir: str | Path) -> None:
    try:
        instance_info_path(data_dir).unlink()
    except OSError:
        pass


def select_ports(web_port: int, gateway_port: int, *,
                 auto_port: bool = False,
                 port_check: Callable[[int], bool] | None = None,
                 reserved: tuple[int, ...] | list[int] = (),
                 max_tries: int = 100) -> tuple[int, int]:
    """选择 Web / Gateway 端口；``auto_port`` 时向上避让到相邻空闲端口。"""
    busy = port_check or port_open
    web_port = int(web_port)
    gateway_port = int(gateway_port)
    reserved_set = {int(port) for port in reserved if port}

    def pick(label: str, requested: int, avoid: set[int]) -> int:
        if requested not in avoid and not busy(requested):
            return requested
        if not auto_port:
            raise PortAllocationError(
                f"{label}端口 {requested} 已被占用。请关闭占用该端口的程序后重试，"
                "或使用自动端口避让（--auto-port）。")
        for offset in range(1, max(1, int(max_tries)) + 1):
            candidate = requested + offset
            if candidate > 65535:
                break
            if candidate in avoid or candidate in reserved_set:
                continue
            if not busy(candidate):
                return candidate
        raise PortAllocationError(
            f"未能为{label}找到可用端口（从 {requested} 起相邻 "
            f"{max_tries} 个端口均被占用）。")

    web = pick("Web 服务", web_port, {gateway_port})
    gateway = pick("网关服务", gateway_port, {web})
    return web, gateway


def terminate_process_tree(pid: int) -> bool:
    """终止进程树：Windows 用 ``taskkill /T /F``，POSIX 发 SIGTERM。"""
    pid = int(pid)
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            completed = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True, timeout=15,
                **silent_subprocess_kwargs())
            return completed.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except OSError:
        return False


class AppHost:
    """一体化桌面宿主：托管 Web + Gateway 子进程并处理优雅退出。"""

    SERVICES = ("web", "gateway")

    def __init__(self, data_dir: str | Path, *,
                 web_port: int = DEFAULT_WEB_PORT,
                 gateway_port: int = DEFAULT_GATEWAY_PORT,
                 auto_port: bool = False,
                 python_exe: str | Path | None = None,
                 wait_seconds: float = HOST_WAIT_SECONDS,
                 spawn: Callable[[str, str | Path, int], Any] | None = None,
                 web_probe: Callable[[int], bool] | None = None,
                 gateway_probe: Callable[[int], bool] | None = None,
                 port_check: Callable[[int], bool] | None = None,
                 kill_tree: Callable[[int], bool] | None = None,
                 backoff: tuple[float, ...] = RESTART_BACKOFF,
                 healthy_reset: float = HEALTHY_RESET_SECONDS,
                 max_restarts: int = MAX_RESTARTS,
                 reserved_ports: tuple[int, ...] | list[int] | None = None
                 ) -> None:
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.requested_web_port = int(web_port)
        self.requested_gateway_port = int(gateway_port)
        self.auto_port = bool(auto_port)
        self.python_exe = python_exe
        self.wait_seconds = float(wait_seconds)
        self._spawn_fn = spawn
        self._probes: dict[str, Callable[[int], bool]] = {
            "web": web_probe or web_online,
            "gateway": gateway_probe or gateway_online,
        }
        self._port_check = port_check
        self._kill = kill_tree or terminate_process_tree
        self.backoff = tuple(float(item) for item in backoff) or (1.0,)
        self.healthy_reset = float(healthy_reset)
        self.max_restarts = int(max_restarts)
        self.reserved_ports = reserved_ports
        self.ports: dict[str, int] = {}
        self._procs: dict[str, Any] = {}
        self._backoff_index = {name: 0 for name in self.SERVICES}
        self._next_restart_at = {name: 0.0 for name in self.SERVICES}
        self._healthy_since: dict[str, float | None] = {
            name: None for name in self.SERVICES}
        self._restarts = {name: 0 for name in self.SERVICES}
        self._supervising = False
        self._stopped = False
        self._prepared = False
        self.lock: FileLock | None = None
        self.bootstrap: dict[str, Any] = {}
        self.studio_running_at_start = False
        self.stop_event = threading.Event()

    # -------------------------------------------------------- 属性/状态 ----
    @property
    def web_port(self) -> int:
        return self.ports.get("web", self.requested_web_port)

    @property
    def gateway_port(self) -> int:
        return self.ports.get("gateway", self.requested_gateway_port)

    @property
    def url(self) -> str:
        return f"http://localhost:{self.web_port}/"

    def port_for(self, name: str) -> int:
        return int(self.ports.get(name, 0))

    def status(self) -> dict[str, Any]:
        services: dict[str, Any] = {}
        for name in self.SERVICES:
            proc = self._procs.get(name)
            alive = proc is not None and proc.poll() is None
            if alive:
                state = "running"
            elif self._supervising and not self._stopped:
                state = ("failed" if self._restarts[name] >= self.max_restarts
                         else "restarting")
            else:
                state = "stopped"
            services[name] = {
                "state": state,
                "pid": getattr(proc, "pid", None) if alive else None,
                "port": self.port_for(name),
                "restarts": self._restarts[name],
            }
        return {
            "data_dir": str(self.data_dir),
            "url": self.url,
            "supervising": self._supervising and not self._stopped,
            "services": services,
        }

    # ------------------------------------------------------------ 流程 ----
    def request_stop(self) -> None:
        self.stop_event.set()

    def prepare(self) -> bool:
        """获取单实例锁、初始化工作区并分配端口；已有实例运行返回 False。"""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        state_dir = instance_lock_path(self.data_dir).parent
        state_dir.mkdir(parents=True, exist_ok=True)
        lock = FileLock(instance_lock_path(self.data_dir),
                        tag="folioforge-app", timeout=0.0)
        if not lock.acquire():
            self.lock = None
            return False
        self.lock = lock
        try:
            self.bootstrap = bootstrap_workspace(self.data_dir)
            reserved = (studio_module.DEFAULT_PORT,) \
                if self.reserved_ports is None else self.reserved_ports
            web, gateway = select_ports(
                self.requested_web_port, self.requested_gateway_port,
                auto_port=self.auto_port, port_check=self._port_check,
                reserved=reserved)
        except Exception:
            self.lock = None
            lock.release()
            raise
        self.ports = {"web": int(web), "gateway": int(gateway)}
        self.studio_running_at_start = bool(
            studio_module.probe_studio(studio_module.DEFAULT_PORT))
        write_instance_info(self.data_dir, {
            "schema_version": "1.0",
            "pid": os.getpid(),
            "web_port": self.web_port,
            "gateway_port": self.gateway_port,
            "url": self.url,
            "started_at": _now(),
        })
        self._prepared = True
        return True

    def _spawn(self, name: str) -> Any:
        port = self.port_for(name)
        if self._spawn_fn is not None:
            return self._spawn_fn(name, self.data_dir, port)
        return spawn_service(name, self.data_dir, port,
                             python_exe=self.python_exe)

    def _try_spawn(self, name: str) -> Any:
        try:
            proc = self._spawn(name)
        except Exception as exc:  # noqa: BLE001 - 拉起失败只记录
            log_line(self.data_dir,
                     f"{name} 子服务拉起失败：{type(exc).__name__}: {exc}")
            return None
        if proc is None:
            log_line(self.data_dir, f"{name} 子服务拉起失败（无进程句柄）。")
            return None
        self._procs[name] = proc
        return proc

    def wait_ready(self, timeout: float | None = None) -> bool:
        deadline = time.monotonic() + max(
            0.0, float(self.wait_seconds if timeout is None else timeout))
        while True:
            if self._probes["web"](self.web_port) and \
                    self._probes["gateway"](self.gateway_port):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(POLL_INTERVAL)

    def start_services(self) -> dict[str, Any]:
        self._stopped = False
        self._supervising = True
        report: dict[str, Any] = {
            "spawned": [], "errors": [],
            "web": False, "gateway": False, "ready": False,
        }
        for name in self.SERVICES:
            proc = self._try_spawn(name)
            if proc is not None:
                report["spawned"].append(name)
            else:
                report["errors"].append(f"{name} 子服务未成功拉起。")
        ready = self.wait_ready()
        report["web"] = bool(self._probes["web"](self.web_port))
        report["gateway"] = bool(self._probes["gateway"](self.gateway_port))
        report["ready"] = bool(ready)
        return report

    def _schedule_restart(self, name: str, now: float) -> None:
        index = min(self._backoff_index[name], len(self.backoff) - 1)
        delay = self.backoff[index]
        self._backoff_index[name] = min(self._backoff_index[name] + 1,
                                        len(self.backoff))
        self._next_restart_at[name] = now + delay

    def monitor_once(self, now: float | None = None) -> dict[str, Any]:
        """检查子进程与健康状态；崩溃后按退避序列（2/5/15/60s）重启。"""
        now = time.monotonic() if now is None else float(now)
        for name in self.SERVICES:
            label = "Web" if name == "web" else "Gateway"
            proc = self._procs.get(name)
            if proc is not None and proc.poll() is not None:
                code = proc.poll()
                log_line(self.data_dir,
                         f"{label} 子服务异常退出（退出码 {code}），将退避重启。")
                self._procs[name] = None
                self._healthy_since[name] = None
                self._schedule_restart(name, now)
            online = False
            if self.ports:
                try:
                    online = bool(self._probes[name](self.ports[name]))
                except Exception:  # noqa: BLE001 - 探测异常视为离线
                    online = False
            if online:
                if self._healthy_since.get(name) is None:
                    self._healthy_since[name] = now
                elif now - self._healthy_since[name] >= self.healthy_reset:
                    if self._backoff_index[name] > 0:
                        self._backoff_index[name] = 0
                        self._healthy_since[name] = now
            else:
                self._healthy_since[name] = None
            if self._supervising and self._procs.get(name) is None:
                if self._restarts[name] < self.max_restarts and \
                        now >= self._next_restart_at.get(name, 0.0):
                    new_proc = self._try_spawn(name)
                    if new_proc is not None:
                        self._restarts[name] += 1
                        self._next_restart_at[name] = 0.0
                        log_line(
                            self.data_dir,
                            f"已自动重启 {label} 子服务（第 {self._restarts[name]} 次）。")
                    else:
                        self._schedule_restart(name, now)
        return self.status()

    def _terminate_proc(self, proc: Any) -> None:
        pid = getattr(proc, "pid", None)
        if pid:
            try:
                self._kill(int(pid))
            except Exception:  # noqa: BLE001
                pass
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=1)
            except Exception:
                pass

    def _shutdown_studio(self) -> bool:
        """关闭本次会话期间由工作台按需拉起的 Note Studio（8768）。"""
        try:
            if not self._prepared or self.studio_running_at_start:
                return False
            port = int(studio_module.DEFAULT_PORT)
            if not studio_module.probe_studio(port):
                return False
            pid = studio_module.read_launcher_pid()
            if not pid:
                return False
            self._kill(int(pid))
            log_line(self.data_dir, f"已关闭 Note Studio（PID {pid}）。")
            return True
        except Exception:  # noqa: BLE001 - 清理失败不阻断退出
            return False

    def restart_services(self) -> dict[str, Any]:
        for name in self.SERVICES:
            proc = self._procs.pop(name, None)
            if proc is not None:
                self._terminate_proc(proc)
            self._backoff_index[name] = 0
            self._next_restart_at[name] = 0.0
            self._healthy_since[name] = None
            self._restarts[name] = 0
        log_line(self.data_dir, "正在重启后台服务…")
        return self.start_services()

    def stop(self) -> dict[str, Any]:
        self._supervising = False
        self._stopped = True
        stopped: list[str] = []
        for name in self.SERVICES:
            proc = self._procs.pop(name, None)
            if proc is None:
                continue
            self._terminate_proc(proc)
            stopped.append(name)
        studio_stopped = self._shutdown_studio()
        self._prepared = False
        if self.lock is not None:
            clear_instance_info(self.data_dir)
            self.lock.release()
            self.lock = None
        return {"stopped": stopped, "studio_stopped": studio_stopped}


def bring_existing_instance_to_front(data_dir: str | Path, *,
                                     browser_finder: Callable[[], str | None] | None = None,
                                     spawn: Callable[..., Any] | None = None,
                                     opener: Callable[[str], Any] | None = None,
                                     wait_tries: int = 20
                                     ) -> dict[str, Any]:
    """单实例二次启动：读取已有实例端口并唤起其主窗口。"""
    for attempt in range(max(1, int(wait_tries))):
        info = read_instance_info(data_dir)
        if info is not None and int(info.get("web_port") or 0) > 0:
            port = int(info["web_port"])
            mode, _process = open_app_window(
                port, browser_finder=browser_finder, spawn=spawn, opener=opener)
            return {"ok": True, "port": port, "mode": mode}
        if attempt + 1 < wait_tries:
            time.sleep(0.15)
    return {"ok": False, "port": 0, "mode": "none"}


# ------------------------------------------------------------ 系统托盘 ----
def tray_menu_labels() -> list[str]:
    return list(TRAY_MENU_LABELS)


def tray_available() -> bool:
    try:
        import pystray  # noqa: F401
        from PIL import Image  # noqa: F401
    except Exception:  # noqa: BLE001 - 缺少可选依赖时优雅降级
        return False
    return True


def open_data_directory(data_dir: str | Path, *,
                        opener: Callable[[str], Any] | None = None) -> bool:
    target = Path(data_dir).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    if opener is not None:
        try:
            opener(str(target))
            return True
        except Exception:  # noqa: BLE001
            return False
    try:
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)], **_spawn_kwargs())
        else:
            subprocess.Popen(["xdg-open", str(target)], **_spawn_kwargs())
        return True
    except Exception:  # noqa: BLE001
        return False


def open_studio_panel(port: int | None = None, *,
                      open_studio_fn: Callable[[int], dict[str, Any]] | None = None,
                      browser_finder: Callable[[], str | None] | None = None,
                      spawn: Callable[..., Any] | None = None,
                      opener: Callable[[str], Any] | None = None
                      ) -> dict[str, Any]:
    """托盘「打开 Note Studio（转笔记）」：探测/静默拉起并打开其窗口。"""
    target_port = int(port or studio_module.DEFAULT_PORT)
    fn = open_studio_fn or studio_module.open_studio
    result = fn(target_port)
    if not isinstance(result, dict):
        return {"ok": False, "ready": False, "message": "Note Studio 响应异常。"}
    if not result.get("ready"):
        return result
    url = str(result.get("url") or studio_module.studio_url(target_port))
    mode, _process = _launch_url_window(
        url, browser_finder=browser_finder, spawn=spawn, opener=opener)
    payload = dict(result)
    payload["window_mode"] = mode
    return payload


class TrayController:
    """轻量系统托盘（pystray + Pillow 可选依赖；未安装时返回 False）。"""

    def __init__(self, host: AppHost, *,
                 browser_finder: Callable[[], str | None] | None = None,
                 spawn: Callable[..., Any] | None = None,
                 opener: Callable[[str], Any] | None = None,
                 data_opener: Callable[[str], Any] | None = None,
                 open_studio_fn: Callable[[int], dict[str, Any]] | None = None
                 ) -> None:
        self.host = host
        self._icon: Any = None
        self._browser_finder = browser_finder
        self._spawn = spawn
        self._opener = opener
        self._data_opener = data_opener
        self._open_studio_fn = open_studio_fn

    def labels(self) -> list[str]:
        return tray_menu_labels()

    def _image(self) -> Any:
        from PIL import Image
        from .desktop_shortcut import render_icon_rgba
        size = 64
        return Image.frombytes("RGBA", (size, size),
                               render_icon_rgba(size, scale=2))

    def start(self) -> bool:
        if not tray_available():
            return False
        try:
            import pystray
            menu = pystray.Menu(
                pystray.MenuItem(TRAY_MENU_LABELS[0], self._menu_open_main),
                pystray.MenuItem(TRAY_MENU_LABELS[1], self._menu_open_studio),
                pystray.MenuItem(TRAY_MENU_LABELS[2], self._menu_open_data),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(TRAY_MENU_LABELS[3], self._menu_restart),
                pystray.MenuItem(TRAY_MENU_LABELS[4], self._menu_quit),
            )
            icon = pystray.Icon("folioforge", self._image(), "FolioForge",
                                menu)
            icon.run_detached()
            self._icon = icon
            return True
        except Exception:  # noqa: BLE001 - 托盘失败不影响主功能
            self._icon = None
            return False

    def stop(self) -> None:
        icon, self._icon = self._icon, None
        if icon is not None:
            try:
                icon.stop()
            except Exception:  # noqa: BLE001
                pass

    def _menu_open_main(self, icon: Any = None, item: Any = None) -> None:
        try:
            launch_app_window(
                self.host.web_port, browser_finder=self._browser_finder,
                spawn=self._spawn, opener=self._opener)
        except Exception:  # noqa: BLE001
            pass

    def _menu_open_studio(self, icon: Any = None, item: Any = None) -> None:
        try:
            result = open_studio_panel(
                open_studio_fn=self._open_studio_fn,
                browser_finder=self._browser_finder, spawn=self._spawn,
                opener=self._opener)
            if result.get("ready"):
                log_line(self.host.data_dir, "已打开 Note Studio。")
            else:
                log_line(self.host.data_dir,
                         "Note Studio 暂不可用：" + str(result.get("message") or ""))
        except Exception:  # noqa: BLE001
            pass

    def _menu_open_data(self, icon: Any = None, item: Any = None) -> None:
        open_data_directory(self.host.data_dir, opener=self._data_opener)

    def _menu_restart(self, icon: Any = None, item: Any = None) -> None:
        try:
            self.host.restart_services()
        except Exception:  # noqa: BLE001
            pass

    def _menu_quit(self, icon: Any = None, item: Any = None) -> None:
        self.host.request_stop()
        self.stop()


# ------------------------------------------------------------ 宿主入口 ----
def _reconfigure_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass


def _install_signal_handlers(callback: Callable[..., Any]) -> dict[int, Any]:
    previous: dict[int, Any] = {}
    names = ["SIGINT", "SIGTERM"]
    if hasattr(signal, "SIGBREAK"):
        names.append("SIGBREAK")
    for name in names:
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            previous[sig] = signal.getsignal(sig)
            signal.signal(sig, callback)
        except (ValueError, OSError):
            continue
    return previous


def _restore_signal_handlers(previous: dict[int, Any]) -> None:
    for sig, handler in previous.items():
        try:
            signal.signal(sig, handler)
        except (ValueError, OSError):
            continue


def _build_app_parser(auto_port_default: bool) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="app_launcher.py",
        description="FolioForge 桌面应用启动器：零配置初始化工作区、"
                    "托管 Web / Gateway 并打开独立应用窗口")
    parser.add_argument("--data-dir", default="",
                        help="工作区目录（默认程序根目录下的 data 文件夹）")
    parser.add_argument("--web-port", type=int, default=DEFAULT_WEB_PORT)
    parser.add_argument("--gateway-port", type=int, default=DEFAULT_GATEWAY_PORT)
    port_group = parser.add_mutually_exclusive_group()
    port_group.add_argument("--auto-port", dest="auto_port", action="store_true",
                            help="端口被占用时自动选择相邻空闲端口")
    port_group.add_argument("--no-auto-port", dest="auto_port",
                            action="store_false",
                            help="端口被占用时直接报错（默认在便携双击模式下开启避让）")
    parser.set_defaults(auto_port=bool(auto_port_default))
    parser.add_argument("--app-window", action="store_true",
                        help="使用 Edge / Chrome 的无地址栏应用窗口（默认即启用，兼容旧参数）")
    parser.add_argument("--no-browser", action="store_true",
                        help="无头模式：不打开窗口与托盘（测试与排障用）")
    parser.add_argument("--no-open", action="store_true",
                        help="兼容别名：等同 --no-browser")
    parser.add_argument("--no-tray", action="store_true",
                        help="不启用系统托盘")
    parser.add_argument("--wait-seconds", type=float, default=HOST_WAIT_SECONDS)
    parser.add_argument("--run-seconds", type=float, default=0.0,
                        help="运行指定秒数后自动优雅退出（0 表示常驻）")
    return parser


def run_app(argv: list[str] | None = None, *,
            repo_root: str | Path | None = None,
            auto_port_default: bool = False) -> int:
    """傻瓜式 APP 主入口：单实例、自动初始化、托管双服务与窗口/托盘。"""
    _reconfigure_streams()
    args = _build_app_parser(auto_port_default).parse_args(argv)
    data_dir = (Path(args.data_dir).expanduser().resolve()
                if str(args.data_dir or "").strip()
                else default_data_dir(repo_root))
    no_browser = bool(args.no_browser or args.no_open)
    host = AppHost(data_dir, web_port=args.web_port,
                   gateway_port=args.gateway_port, auto_port=args.auto_port,
                   wait_seconds=args.wait_seconds)
    previous_handlers = _install_signal_handlers(
        lambda *_: host.request_stop())
    tray: TrayController | None = None
    try:
        try:
            prepared = host.prepare()
        except PortAllocationError as exc:
            log_line(data_dir, f"启动失败：{exc}")
            return 1
        if not prepared:
            log_line(data_dir, "检测到已有实例正在运行。")
            if not no_browser:
                result = bring_existing_instance_to_front(data_dir)
                if result.get("ok"):
                    log_line(data_dir,
                             "已唤起已有实例主窗口（%s，端口 %s）。"
                             % (result.get("mode"), result.get("port")))
                else:
                    log_line(data_dir, "未能读取已有实例信息，请从托盘唤出窗口。")
            return 0
        if host.bootstrap.get("initialized"):
            log_line(data_dir, f"首次启动：已自动初始化纯净工作区 {data_dir}")
        log_line(data_dir, "端口分配：Web %d / Gateway %d"
                 % (host.web_port, host.gateway_port))
        report = host.start_services()
        if report["spawned"]:
            log_line(data_dir, "已拉起后台服务：" + "、".join(report["spawned"]))
        for error in report["errors"]:
            log_line(data_dir, "提示：" + error)
        log_line(data_dir, "服务状态：Web %s / Gateway %s"
                 % ("在线" if report["web"] else "离线",
                    "在线" if report["gateway"] else "离线"))
        if not report["ready"]:
            log_line(data_dir, "服务未在等待时间内就绪，已停止。")
            return 1
        window_proc: Any = None
        if no_browser:
            log_line(data_dir, "无头模式：不打开窗口与托盘。")
        else:
            mode, window_proc = open_app_window(host.web_port)
            if mode == "app":
                log_line(data_dir,
                         "已打开主窗口（应用模式）：" + app_window_url(host.web_port))
            elif mode == "browser":
                log_line(data_dir, "已用默认浏览器打开工作台：" + host.url)
            else:
                log_line(data_dir, "未找到可用浏览器，请手动访问：" + host.url)
            if not args.no_tray:
                tray = TrayController(host)
                if not tray.start():
                    tray = None
                    log_line(data_dir,
                             "系统托盘不可用（未安装 pystray / Pillow），"
                             "继续以窗口模式运行。")
        started = time.monotonic()
        window_started = started
        while not host.stop_event.is_set():
            host.monitor_once()
            if args.run_seconds and args.run_seconds > 0 and \
                    (time.monotonic() - started) >= args.run_seconds:
                log_line(data_dir, "已达到指定运行时长，开始优雅退出。")
                break
            if window_proc is not None and tray is None and \
                    window_proc.poll() is not None:
                if time.monotonic() - window_started >= 3.0:
                    log_line(data_dir, "主窗口已关闭，开始优雅退出。")
                    break
                # 浏览器已在前台运行时会立即转发并退出子进程，窗口仍由主进程持有；
                # 此时不再以子进程退出作为关闭信号，保持常驻直到再次双击唤起或手动退出。
                window_proc = None
                log_line(data_dir, "浏览器已接管应用窗口，后台服务继续常驻。")
            host.stop_event.wait(HOST_POLL_INTERVAL)
        return 0
    finally:
        if tray is not None:
            try:
                tray.stop()
            except Exception:  # noqa: BLE001
                pass
        _restore_signal_handlers(previous_handlers)
        summary = host.stop()
        if summary.get("stopped") or summary.get("studio_stopped"):
            log_line(data_dir, "已优雅退出，托管服务已全部关闭。")


if __name__ == "__main__":
    raise SystemExit(main())
