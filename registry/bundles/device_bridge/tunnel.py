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
from datetime import datetime
from pathlib import Path
from typing import Any

URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
IDLE_TIMEOUT_SEC = 30 * 60
START_TIMEOUT_SEC = 90.0
DOWNLOAD_URL = ("https://github.com/cloudflare/cloudflared/releases/latest/"
                "download/%s")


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
            "error": self.error[:300],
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
                            encoding="utf-8")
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

    def _ensure_binary(self) -> str:
        if self.binary and Path(self.binary).is_file():
            return str(self.binary)
        found = shutil.which("cloudflared") or shutil.which("cloudflared.exe")
        if found:
            return found
        self.state_dir.mkdir(parents=True, exist_ok=True)
        asset = _asset_name()
        target = self.state_dir / asset
        if asset.endswith(".tgz"):
            extracted_cache = self.state_dir / "cloudflared"
            if extracted_cache.is_file() \
                    and extracted_cache.stat().st_size > 1024 * 1024:
                return str(extracted_cache)
        if target.is_file() and target.stat().st_size > 1024 * 1024:
            return str(target)
        self.status = "downloading"
        self.download_bytes = 0
        self.download_total = 0
        self._write_state()
        url = DOWNLOAD_URL % asset
        temp = target.with_suffix(target.suffix + ".part")
        request = urllib.request.Request(
            url, headers={"User-Agent": "FolioForge-DeviceBridge/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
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
            self.status = "error"
            self.error = f"cloudflared 下载失败：{exc}"
            self._write_state()
            raise TunnelError(self.error) from exc
        if temp.stat().st_size < 1024 * 1024:
            self.status = "error"
            self.error = "cloudflared 下载文件异常（体积过小）"
            self._write_state()
            raise TunnelError(self.error)
        if asset.endswith(".tgz"):
            extracted = self.state_dir / "cloudflared"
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
        return str(target)

    def _command(self, binary: str) -> list[str]:
        return [binary, "tunnel", "--url",
                f"http://127.0.0.1:{self.port}", "--no-autoupdate"]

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
            flags = 0
            if os.name == "nt":
                flags = 0x08000000  # CREATE_NO_WINDOW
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
                creationflags=flags,
                start_new_session=(os.name != "nt"))
            deadline_timer = threading.Timer(START_TIMEOUT_SEC,
                                             self._start_timeout)
            deadline_timer.daemon = True
            deadline_timer.start()
            deadline = time.time() + START_TIMEOUT_SEC
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                log.write(line)
                log.flush()
                match = URL_RE.search(line or "")
                if match and not self.url:
                    self.url = match.group(0)
                    self.status = "running"
                    self.last_seen = time.time()
                    deadline_timer.cancel()
                    self._write_state()
                    self._start_watch()
                if time.time() > deadline and self.status != "running":
                    self.error = "cloudflared 启动超时，未取得临时域名"
                    self.status = "error"
                    self._stop_process()
                    self._write_state()
                    return
            deadline_timer.cancel()
            if self._stop_event.is_set():
                return
            if self.status == "running":
                self.status = "stopped"
                self.url = ""
                self.proc = None
            else:
                self.status = "error"
                self.error = self.error or "cloudflared 已退出，未取得临时域名"
            self._write_state()
        except Exception as exc:  # noqa: BLE001
            self.status = "error"
            self.error = str(exc)[:300]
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
        self.error = "cloudflared 启动超时，未取得临时域名"
        self.status = "error"
        self._stop_process()
        self._write_state()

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
            self._write_state()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3)
        return {"ok": True, "status": "stopped"}
