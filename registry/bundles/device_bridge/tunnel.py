# -*- coding: utf-8 -*-
"""Cloudflare Quick Tunnel 生命周期托管（单端口 8765）。

* 优先使用 PATH 中的 `cloudflared`，否则下载官方 Release 到工作区
  `state/device_bridge/`（运行期目录，已被 .gitignore 排除）；
* 仅本机设置面板可启动/停止；隧道公开的只是 8765 页面与配对 Token；
* 进程退出、插件停用、空闲 30 分钟均会回收子进程。
"""
from __future__ import annotations

import atexit
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

from src.common.subprocess_utils import silent_subprocess_kwargs

URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
PROXY_CREDENTIAL_RE = re.compile(r"(https?://)[^/@\s]+@")
IDLE_TIMEOUT_SEC = 30 * 60
START_TIMEOUT_SEC = 90.0
VERSION_TIMEOUT_SEC = 10.0
BINARY_MIN_BYTES = 1024 * 1024
RECENT_LOG_LINES = 5
DOWNLOAD_URL = ("https://github.com/cloudflare/cloudflared/releases/latest/"
                "download/%s")
WINDOWS_PROXY_KEY = (r"Software\Microsoft\Windows\CurrentVersion"
                     r"\Internet Settings")


def _stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _asset_name() -> str:
    machine = (os.uname().machine if hasattr(os, "uname") else
               os.environ.get("PROCESSOR_ARCHITECTURE", "")).lower()
    if os.name == "nt":
        return ("cloudflared-windows-386.exe"
                if "32" in machine or "x86" in machine
                else "cloudflared-windows-amd64.exe")
    if sys.platform == "darwin":
        return ("cloudflared-darwin-arm64.tgz"
                if "arm" in machine else "cloudflared-darwin-amd64.tgz")
    return ("cloudflared-linux-arm64" if "arm" in machine
            or "aarch64" in machine else "cloudflared-linux-amd64")


def _normalize_proxy(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "http://" + text
    return text


def _parse_proxy_server(raw: Any) -> dict[str, str]:
    """解析注册表 ProxyServer：host:port 或 http=...;https=...。"""
    result: dict[str, str] = {}
    for part in str(raw or "").split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            scheme, _, server = part.partition("=")
            scheme = scheme.strip().lower()
            if scheme not in ("http", "https"):
                continue
            proxy = _normalize_proxy(server)
            if proxy:
                result[scheme] = proxy
        else:
            proxy = _normalize_proxy(part)
            if proxy:
                result.setdefault("http", proxy)
                result.setdefault("https", proxy)
    if result.get("http") and not result.get("https"):
        result["https"] = result["http"]
    if result.get("https") and not result.get("http"):
        result["http"] = result["https"]
    return result


def _windows_registry_proxies() -> dict[str, str]:
    if os.name != "nt":
        return {}
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            WINDOWS_PROXY_KEY) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if not int(enabled or 0):
                return {}
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
    except (OSError, ValueError, ImportError, TypeError):
        return {}
    return _parse_proxy_server(server)


def _system_proxies() -> dict[str, str]:
    """环境变量优先，其次 Windows 当前用户 Internet Settings。"""
    proxies = dict(_windows_registry_proxies())
    try:
        raw = urllib.request.getproxies()
    except Exception:  # noqa: BLE001 - 代理探测失败不阻断直连
        raw = {}
    for scheme in ("http", "https"):
        value = raw.get(scheme) if isinstance(raw, dict) else ""
        proxy = _normalize_proxy(value)
        if proxy:
            proxies[scheme] = proxy
    if proxies.get("http") and not proxies.get("https"):
        proxies["https"] = proxies["http"]
    if proxies.get("https") and not proxies.get("http"):
        proxies["http"] = proxies["https"]
    return proxies


def _env_has(env: dict[str, str], name: str) -> bool:
    wanted = name.casefold()
    return any(key.casefold() == wanted and str(value or "").strip()
               for key, value in env.items())


def _clean_log_line(line: Any) -> str:
    text = ANSI_RE.sub("", str(line or "")).replace("\r", "").strip()
    if not text:
        return ""
    return PROXY_CREDENTIAL_RE.sub(r"\1***@", text)[:300]


class TunnelError(RuntimeError):
    pass


class TunnelManager:
    def __init__(self, root: str | Path, *, port: int = 8765,
                 idle_timeout: float = IDLE_TIMEOUT_SEC,
                 binary: str | None = None) -> None:
        self.root = Path(root).expanduser().resolve()
        self.port = int(port)
        self.idle_timeout = float(idle_timeout)
        self.state_dir = self.root / "state" / "device_bridge"
        self.state_file = self.state_dir / "tunnel.json"
        self.log_path = self.state_dir / "tunnel.log"
        self.binary = binary
        self.proc: subprocess.Popen | None = None
        self.url = ""
        self.status = "stopped"
        self.error = ""
        self.error_detail = ""
        self._recent_lines: deque[str] = deque(maxlen=RECENT_LOG_LINES)
        self.download_bytes = 0
        self.download_total = 0
        self.started_at = ""
        self.last_seen = time.time()
        self._thread: threading.Thread | None = None
        self._watch: threading.Thread | None = None
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._recover()
        atexit.register(self.stop)

    # ------------------------------------------------------------ 状态 ----
    def _read_state(self) -> dict[str, Any]:
        try:
            import json
            payload = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def _write_state(self) -> None:
        import json
        payload = {
            "schema_version": "1.0",
            "status": self.status,
            "port": self.port,
            "url": self.url,
            "pid": self.proc.pid if self.proc else 0,
            "error": self.error[:600],
            "error_detail": self.error_detail[-1500:],
            "download_bytes": self.download_bytes,
            "download_total": self.download_total,
            "started_at": self.started_at,
            "last_seen": self.last_seen,
            "updated_at": _stamp(),
        }
        with self._state_lock:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            temp = self.state_file.with_suffix(".json.tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                            encoding="utf-8", newline="\n")
            os.replace(temp, self.state_file)

    def _recover(self) -> None:
        state = self._read_state()
        pid = state.get("pid")
        try:
            pid = int(pid or 0)
        except (TypeError, ValueError):
            pid = 0
        if pid > 0:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        try:
            self.state_file.unlink(missing_ok=True)
        except OSError:
            pass

    def status_payload(self, token: str = "", qr: str = "") -> dict[str, Any]:
        with self._lock:
            if self.proc is not None and self.proc.poll() is not None:
                self.proc = None
                if self.status == "running":
                    self.status = "stopped"
                    self.url = ""
            pairing_url = ""
            if self.url:
                pairing_url = self.url + "/"
                if token:
                    pairing_url += "?token=" + urllib.parse.quote(token)
            return {
                "ok": True,
                "status": self.status,
                "url": self.url,
                "pairing_url": pairing_url,
                "qr_svg": qr if pairing_url else "",
                "error": self.error,
                "error_detail": self.error_detail,
                "download_bytes": self.download_bytes,
                "download_total": self.download_total,
                "idle_timeout_sec": int(self.idle_timeout),
                "started_at": self.started_at,
                "last_seen": self.last_seen,
                "pid": self.proc.pid if self.proc else 0,
            }

    def touch(self) -> None:
        self.last_seen = time.time()
        if self.status == "running":
            self._write_state()

    # ------------------------------------------------------------ 启动 ----
    def start(self) -> dict[str, Any]:
        with self._lock:
            if self.proc is not None and self.proc.poll() is None:
                return {"ok": True, "status": self.status, "started": False}
            if self._thread is not None and self._thread.is_alive():
                return {"ok": True, "status": self.status, "started": False}
            self.error = ""
            self.error_detail = ""
            self._recent_lines.clear()
            self.url = ""
            self._stop_event.clear()
            self.status = "starting"
            self.started_at = _stamp()
            self.last_seen = time.time()
            self._write_state()
            self._thread = threading.Thread(
                target=self._run, name="device-bridge-tunnel",
                daemon=True)
            self._thread.start()
        return {"ok": True, "status": self.status, "started": True}

    @staticmethod
    def _creation_flags() -> int:
        return 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW

    def _remember(self, line: Any) -> None:
        text = _clean_log_line(line)
        if text:
            self._recent_lines.append(text)

    def _failure_hint(self) -> str:
        text = "\n".join(self._recent_lines).casefold()
        if "429" in text or "tunnelstore request failed" in text:
            return ("（Cloudflare 临时隧道当前触发限流 429，"
                    "请稍后重试或改用 Tailscale 直连）")
        if "proxyconnect" in text or "proxy connect" in text:
            return "（代理连接失败，请检查系统代理或 HTTPS_PROXY 设置）"
        if "timeout" in text or "timed out" in text:
            return "（连接 Cloudflare 边缘超时，请检查校园网或代理）"
        return ""

    def _fail(self, message: str) -> None:
        self.status = "error"
        self.error = (message + self._failure_hint())[:600]
        self.error_detail = "\n".join(self._recent_lines)
        self._write_state()

    def _child_env(self) -> dict[str, str]:
        env = dict(os.environ)
        proxies = _system_proxies()
        https_proxy = proxies.get("https") or proxies.get("http") or ""
        http_proxy = proxies.get("http") or proxies.get("https") or ""
        for name, value in (("HTTPS_PROXY", https_proxy),
                            ("HTTP_PROXY", http_proxy)):
            if value and not _env_has(env, name):
                env[name] = value
        if (https_proxy or http_proxy) and not _env_has(env, "NO_PROXY"):
            env["NO_PROXY"] = "127.0.0.1,localhost,::1"
        return env

    def _urlopen(self, request: urllib.request.Request):
        proxies = _system_proxies()
        if proxies:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler(proxies))
            return opener.open(request, timeout=60)
        return urllib.request.urlopen(request, timeout=60)

    def _probe_binary(self, binary: str | Path) -> tuple[bool, str]:
        try:
            completed = subprocess.run(
                [str(binary), "--version"], capture_output=True, text=True,
                timeout=VERSION_TIMEOUT_SEC, encoding="utf-8",
                errors="replace", **silent_subprocess_kwargs(self._creation_flags()))
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)[:240]
        output = (completed.stdout or completed.stderr or "").strip()
        first_line = output.splitlines()[0][:240] if output else ""
        if completed.returncode == 0 and first_line:
            return True, first_line
        return False, first_line or f"退出码 {completed.returncode}"

    def _ensure_binary(self) -> str:
        if self.binary and Path(self.binary).is_file():
            ok, detail = self._probe_binary(self.binary)
            if ok:
                return str(self.binary)
            raise TunnelError(f"cloudflared 校验失败：{detail}")
        found = shutil.which("cloudflared") or shutil.which("cloudflared.exe")
        if found:
            ok, _detail = self._probe_binary(found)
            if ok:
                return found
        self.state_dir.mkdir(parents=True, exist_ok=True)
        asset = _asset_name()
        target = self.state_dir / asset
        extracted = self.state_dir / "cloudflared"
        candidates = [extracted] if asset.endswith(".tgz") else [target]
        for candidate in candidates:
            if candidate.is_file() \
                    and candidate.stat().st_size > BINARY_MIN_BYTES:
                ok, _detail = self._probe_binary(candidate)
                if ok:
                    return str(candidate)
                try:
                    candidate.unlink()
                except OSError:
                    pass
        self.status = "downloading"
        self.download_bytes = 0
        self.download_total = 0
        self._write_state()
        url = DOWNLOAD_URL % asset
        temp = target.with_suffix(target.suffix + ".part")
        request = urllib.request.Request(
            url, headers={"User-Agent": "FolioForge-DeviceBridge/1.1"})
        try:
            with self._urlopen(request) as response:
                total = int(response.headers.get("Content-Length") or 0)
                self.download_total = total
                with temp.open("wb") as handle:
                    while True:
                        chunk = response.read(256 * 1024)
                        if not chunk:
                            break
                        handle.write(chunk)
                        self.download_bytes += len(chunk)
                        self._write_state()
        except Exception as exc:  # noqa: BLE001
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            self.status = "error"
            self.error = f"cloudflared 下载失败：{exc}"[:600]
            self._write_state()
            raise TunnelError(self.error) from exc
        if temp.stat().st_size <= BINARY_MIN_BYTES:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            self.status = "error"
            self.error = "cloudflared 下载文件异常（体积过小）"
            self._write_state()
            raise TunnelError(self.error)
        if asset.endswith(".tgz"):
            with tarfile.open(temp, "r:gz") as archive:
                member = next((item for item in archive.getmembers()
                               if item.isfile()
                               and item.name.rsplit("/", 1)[-1] == "cloudflared"),
                              None)
                if member is None:
                    raise TunnelError("cloudflared 压缩包中没有可执行文件")
                source = archive.extractfile(member)
                if source is None:
                    raise TunnelError("无法读取 cloudflared 可执行文件")
                with extracted.open("wb") as handle:
                    shutil.copyfileobj(source, handle)
            extracted.chmod(0o755)
            target = extracted
            temp.unlink(missing_ok=True)
        else:
            os.replace(temp, target)
            if os.name != "nt":
                target.chmod(0o755)
        ok, detail = self._probe_binary(target)
        if not ok:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            self.status = "error"
            self.error = f"cloudflared 校验失败：{detail}"[:600]
            self._write_state()
            raise TunnelError(self.error)
        return str(target)

    def _command(self, binary: str) -> list[str]:
        return [binary, "tunnel", "--url",
                f"http://127.0.0.1:{self.port}", "--no-autoupdate",
                "--protocol", "http2", "--edge-ip-version", "4"]

    def _run(self) -> None:
        log = None
        try:
            binary = self._ensure_binary()
            if self._stop_event.is_set():
                self.status = "stopped"
                self.url = ""
                self._write_state()
                return
            command = self._command(binary)
            self.status = "starting"
            self._write_state()
            self.state_dir.mkdir(parents=True, exist_ok=True)
            log = self.log_path.open("a", encoding="utf-8", errors="replace")
            if self._stop_event.is_set():
                self.status = "stopped"
                self.url = ""
                self._write_state()
                return
            self.proc = subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                env=self._child_env(),
                start_new_session=(os.name != "nt"),
                **silent_subprocess_kwargs(self._creation_flags()))
            deadline_timer = threading.Timer(START_TIMEOUT_SEC,
                                             self._start_timeout)
            deadline_timer.daemon = True
            deadline_timer.start()
            deadline = time.time() + START_TIMEOUT_SEC
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                log.write(line)
                log.flush()
                self._remember(line)
                match = URL_RE.search(line or "")
                if match and not self.url:
                    self.url = match.group(0)
                    self.status = "running"
                    self.last_seen = time.time()
                    deadline_timer.cancel()
                    self._write_state()
                    self._start_watch()
                if time.time() > deadline and self.status != "running":
                    self._stop_process()
                    self._fail("cloudflared 启动超时，未取得临时域名")
                    return
            deadline_timer.cancel()
            if self._stop_event.is_set():
                return
            if self.status == "running":
                self.status = "stopped"
                self.url = ""
                self.proc = None
                self._write_state()
            elif not self.error:
                self._fail("cloudflared 已退出，未取得临时域名")
        except Exception as exc:  # noqa: BLE001
            self.status = "error"
            self.error = str(exc)[:600]
            self.error_detail = "\n".join(self._recent_lines)
            self._write_state()
        finally:
            try:
                if log is not None:
                    log.close()
            except Exception:  # noqa: BLE001
                pass

    def _start_watch(self) -> None:
        if self._watch is not None and self._watch.is_alive():
            return
        self._watch = threading.Thread(
            target=self._watch_idle, name="device-bridge-tunnel-idle",
            daemon=True)
        self._watch.start()

    def _start_timeout(self) -> None:
        if self.status == "running":
            return
        self._stop_process()
        self._fail("cloudflared 启动超时，未取得临时域名")

    def _watch_idle(self) -> None:
        while True:
            time.sleep(15)
            expired = False
            with self._lock:
                if self.proc is None or self.proc.poll() is not None:
                    return
                expired = time.time() - self.last_seen > self.idle_timeout
            if expired:
                self.stop()
                return

    def _stop_process(self) -> None:
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
            except OSError:
                pass

    def stop(self) -> dict[str, Any]:
        self._stop_event.set()
        with self._lock:
            self._stop_process()
            self.status = "stopped"
            self.url = ""
            self.error = ""
            self.error_detail = ""
            self._write_state()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3)
        return {"ok": True, "status": "stopped"}
