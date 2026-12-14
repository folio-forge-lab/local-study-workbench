# -*- coding: utf-8 -*-
"""多端伴侣：局域网/组网地址发现、二维码配对、PWA 应用壳与 SSE 事件。

插件只在显式 ``--lan`` 的本机部署中启用；只读地址发现与 Token 轮换接口
由宿主以 ``local_only`` 保护。事件流只发送变更通知，不发送业务正文。
"""
from __future__ import annotations

import ctypes
import ipaddress
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from src.common.atomic import atomic_write_text

from . import tunnel as tunnel_mod

PLUGIN_ID = "device_bridge"
DEFAULT_PORT = 8765
MAX_SSE_CLIENTS = 8
EVENT_INTERVAL_SEC = 2.0
HEARTBEAT_SEC = 15.0
TOKEN_FILE = Path("state") / "web_token.txt"
PLUGIN_STATE = Path("state") / "plugins.json"
_TUNNEL_LOCK = threading.Lock()
_TUNNELS: dict[tuple[str, int], tunnel_mod.TunnelManager] = {}
_QR_CACHE: dict[str, str] = {}
_VIRTUAL_LABEL_RE = re.compile(
    r"(?:docker\d*|veth\S*|virbr\S*|br-[0-9a-f]+|hyper-?v|vethernet|"
    r"wsl|vmware|vmnet\d*|vboxnet\d*|virtualbox|npcap|"
    r"bluetooth|loopback|isatap|teredo|utun\d*|tun\d*|tap\d*|wg\d*|ppp\d*)",
    re.IGNORECASE,
)
_TAILSCALE = ipaddress.IPv4Network("100.64.0.0/10")
_APIPA = ipaddress.IPv4Network("169.254.0.0/16")
# Clash / Mihomo 等代理的 TUN 常使用 RFC 2544 基准测试网段，不是真实局域网。
_BENCHMARK = ipaddress.IPv4Network("198.18.0.0/15")
_SSE_LOCK = threading.Lock()
_SSE_ACTIVE = 0
_CACHE_VERSION = "folioforge-shell-v3"


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _plugin_enabled(root: Path) -> bool:
    payload = _read_json(root / PLUGIN_STATE, {})
    plugins = payload.get("plugins") if isinstance(payload, dict) else {}
    entry = plugins.get(PLUGIN_ID) if isinstance(plugins, dict) else None
    if not isinstance(entry, dict):
        return True  # 路由存在说明当前进程已加载插件；缺少状态时保持流
    return bool(entry.get("enabled"))


# ------------------------------------------------------------ 网卡发现 ----
class _SOCKADDR_IN(ctypes.Structure):
    _fields_ = [
        ("sin_family", ctypes.c_ushort),
        ("sin_port", ctypes.c_ushort),
        ("sin_addr", ctypes.c_ubyte * 4),
        ("sin_zero", ctypes.c_char * 8),
    ]


class _SOCKET_ADDRESS(ctypes.Structure):
    _fields_ = [
        ("lpSockaddr", ctypes.POINTER(_SOCKADDR_IN)),
        ("iSockaddrLength", ctypes.c_int),
    ]


class _IP_ADAPTER_UNICAST_ADDRESS(ctypes.Structure):
    pass


_IP_ADAPTER_UNICAST_ADDRESS._fields_ = [
    ("Length", ctypes.c_ulong),
    ("Flags", ctypes.c_ulong),
    ("Next", ctypes.POINTER(_IP_ADAPTER_UNICAST_ADDRESS)),
    ("Address", _SOCKET_ADDRESS),
]


class _IP_ADAPTER_ADDRESSES(ctypes.Structure):
    pass


_IP_ADAPTER_ADDRESSES._fields_ = [
    ("Length", ctypes.c_ulong),
    ("IfIndex", ctypes.c_ulong),
    ("Next", ctypes.POINTER(_IP_ADAPTER_ADDRESSES)),
    ("AdapterName", ctypes.c_char_p),
    ("FirstUnicastAddress", ctypes.POINTER(_IP_ADAPTER_UNICAST_ADDRESS)),
    ("FirstAnycastAddress", ctypes.c_void_p),
    ("FirstMulticastAddress", ctypes.c_void_p),
    ("FirstDnsServerAddress", ctypes.c_void_p),
    ("DnsSuffix", ctypes.c_wchar_p),
    ("Description", ctypes.c_wchar_p),
    ("FriendlyName", ctypes.c_wchar_p),
]


def _windows_adapters() -> list[tuple[str, str]]:
    if os.name != "nt":
        return []
    try:
        size = ctypes.c_ulong(16384)
        buf = ctypes.create_string_buffer(size.value)
        iphlpapi = ctypes.WinDLL("iphlpapi")
        ret = iphlpapi.GetAdaptersAddresses(
            socket.AF_INET, 0, None, buf, ctypes.byref(size))
        if ret == 111:
            buf = ctypes.create_string_buffer(size.value)
            ret = iphlpapi.GetAdaptersAddresses(
                socket.AF_INET, 0, None, buf, ctypes.byref(size))
        if ret != 0:
            return []
        out: list[tuple[str, str]] = []
        ptr = ctypes.cast(buf, ctypes.POINTER(_IP_ADAPTER_ADDRESSES))
        while ptr:
            adapter = ptr.contents
            label = "%s %s" % (adapter.FriendlyName or "",
                               adapter.Description or "")
            unicast = adapter.FirstUnicastAddress
            while unicast:
                sockaddr = unicast.contents.Address.lpSockaddr.contents
                if sockaddr.sin_family == socket.AF_INET:
                    out.append((label.strip(),
                                socket.inet_ntoa(bytes(sockaddr.sin_addr))))
                unicast = unicast.contents.Next
            ptr = adapter.Next
        return out
    except Exception:  # noqa: BLE001 - 地址发现失败只返回空
        return []


def _posix_adapters() -> list[tuple[str, str]]:
    if os.name == "nt":
        return []
    out: list[tuple[str, str]] = []
    try:
        if sys.platform.startswith("linux"):
            res = subprocess.run(["ip", "-o", "-4", "addr", "show"],
                                 capture_output=True, text=True,
                                 timeout=2.0, encoding="utf-8",
                                 errors="replace")
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    parts = line.split()
                    if len(parts) >= 4 and parts[2] == "inet":
                        out.append((parts[1].rstrip(":"),
                                    parts[3].split("/", 1)[0]))
                return out
        res = subprocess.run(["ifconfig"], capture_output=True, text=True,
                             timeout=2.0, encoding="utf-8",
                             errors="replace")
        if res.returncode == 0:
            current = ""
            for line in res.stdout.splitlines():
                if line and not line[0].isspace():
                    current = line.split(":", 1)[0].split()[0]
                else:
                    match = re.search(
                        r"\binet\s+(\d{1,3}(?:\.\d{1,3}){3})\b", line)
                    if match and current:
                        out.append((current, match.group(1)))
    except Exception:  # noqa: BLE001
        pass
    return out


def _adapter_rows() -> list[tuple[str, str]]:
    return _windows_adapters() if os.name == "nt" else _posix_adapters()


def _primary_ipv4() -> str | None:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
        finally:
            sock.close()
    except Exception:  # noqa: BLE001
        return None


def _usable(ip_text: str) -> ipaddress.IPv4Address | None:
    try:
        ip_obj = ipaddress.IPv4Address(ip_text)
    except ValueError:
        return None
    if ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast \
            or ip_obj.is_unspecified or ip_obj in _APIPA \
            or ip_obj in _BENCHMARK:
        return None
    return ip_obj


def discover_addresses(rows: list[tuple[str, str]] | None = None,
                       primary: str | None = None) -> dict[str, Any]:
    """过滤虚拟网卡，返回 LAN 与 Tailscale 地址（按可用性排序）。"""
    rows = _adapter_rows() if rows is None else rows
    primary = _primary_ipv4() if primary is None else primary
    lan: list[str] = []
    tailscale: list[str] = []
    virtual: set[str] = set()
    for label, ip_text in rows:
        ip_obj = _usable(ip_text)
        if ip_obj is None:
            continue
        if ip_obj in _TAILSCALE:
            if ip_text not in tailscale:
                tailscale.append(ip_text)
            continue
        if label and _VIRTUAL_LABEL_RE.search(label):
            virtual.add(ip_text)
            continue
        if ip_text not in lan:
            lan.append(ip_text)
    primary_obj = _usable(primary or "")
    if primary_obj is not None and primary not in virtual:
        if primary_obj in _TAILSCALE:
            if primary not in tailscale:
                tailscale.insert(0, primary)
        else:
            if primary in lan:
                lan.remove(primary)
            lan.insert(0, primary)
    return {"lan": lan, "tailscale": tailscale}


def _token_path(root: Path) -> Path:
    return Path(root) / TOKEN_FILE


def _read_token(root: Path) -> str:
    try:
        return _token_path(root).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _rotate_token(root: Path) -> str:
    token = secrets.token_urlsafe(24)
    path = _token_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, token + "\n")
    return token


def _qr_svg(data: str, size: int = 168) -> str:
    try:
        from reportlab.graphics import renderSVG
        from reportlab.graphics.barcode.qr import QrCodeWidget
        from reportlab.graphics.shapes import Drawing
    except Exception:  # noqa: BLE001 - 缺少可选依赖时降级为纯链接
        return ""
    widget = QrCodeWidget(data, barLevel="M")
    bounds = widget.getBounds()
    width = max(1.0, bounds[2] - bounds[0])
    height = max(1.0, bounds[3] - bounds[1])
    drawing = Drawing(size, size, transform=[
        size / width, 0, 0, size / height, 0, 0])
    drawing.add(widget)
    svg = renderSVG.drawToString(drawing)
    return re.sub(r"^\s*<\?xml[^>]*\?>\s*", "", svg, flags=re.M)


def _service_port(query: dict[str, Any] | None) -> int:
    values = (query or {}).get("port")
    if isinstance(values, list):
        text = str(values[0]).strip() if values else ""
    else:
        text = str(values or "").strip()
    try:
        port = int(text or DEFAULT_PORT)
    except ValueError:
        port = DEFAULT_PORT
    return port if 1 <= port <= 65535 else DEFAULT_PORT


def _web_port(root: Path, query: dict[str, Any] | None = None) -> int:
    if query and (query.get("port") or []):
        return _service_port(query)
    state = _read_json(root / "state" / "web_server.json", {})
    try:
        port = int(state.get("port") or DEFAULT_PORT) \
            if isinstance(state, dict) else DEFAULT_PORT
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    return port if 1 <= port <= 65535 else DEFAULT_PORT


def _tunnel_for(workspace, query: dict[str, Any] | None = None
                ) -> tunnel_mod.TunnelManager:
    root = Path(workspace.root).resolve()
    port = _web_port(root, query)
    key = (str(root), port)
    with _TUNNEL_LOCK:
        manager = _TUNNELS.get(key)
        if manager is None:
            manager = tunnel_mod.TunnelManager(root, port=port)
            _TUNNELS[key] = manager
        return manager


def _tunnel_payload(workspace, query: dict[str, Any] | None = None
                    ) -> dict[str, Any]:
    manager = _tunnel_for(workspace, query)
    token = _read_token(Path(workspace.root))
    payload = manager.status_payload(token=token)
    if payload.get("pairing_url"):
        qr_key = payload["pairing_url"]
        if qr_key not in _QR_CACHE:
            _QR_CACHE[qr_key] = _qr_svg(qr_key)
            while len(_QR_CACHE) > 8:
                _QR_CACHE.pop(next(iter(_QR_CACHE)))
        payload["qr_svg"] = _QR_CACHE[qr_key]
    return payload


def get_tunnel_status(workspace, payload=None, query=None) -> dict[str, Any]:
    return _tunnel_payload(workspace, query)


def post_tunnel_start(workspace, payload=None, query=None) -> dict[str, Any]:
    manager = _tunnel_for(workspace, query)
    manager.start()
    return _tunnel_payload(workspace, query)


def post_tunnel_stop(workspace, payload=None, query=None) -> dict[str, Any]:
    manager = _tunnel_for(workspace, query)
    manager.stop()
    return _tunnel_payload(workspace, query)


def post_tunnel_heartbeat(workspace, payload=None, query=None) -> dict[str, Any]:
    manager = _tunnel_for(workspace, query)
    manager.touch()
    return {"ok": True, "running": manager.status == "running"}


def on_load(context: dict) -> None:
    root = str(context.get("workspace_root") or "").strip()
    if root:
        _tunnel_for(type("_W", (), {"root": root})())


def on_disable(context: dict) -> None:
    with _TUNNEL_LOCK:
        managers = list(_TUNNELS.values())
        _TUNNELS.clear()
    for manager in managers:
        manager.stop()


def network_payload(workspace, query: dict[str, Any] | None = None,
                    rotate: bool = False) -> dict[str, Any]:
    root = Path(workspace.root)
    port = _web_port(root, query)
    token = _rotate_token(root) if rotate else _read_token(root)
    if not token:
        token = _rotate_token(root)
    discovered = discover_addresses()
    urls = (["http://%s:%d" % (ip, port) for ip in discovered["lan"]]
            + ["http://%s:%d" % (ip, port)
               for ip in discovered["tailscale"]])
    primary_url = urls[0] if urls else ""
    requested = ""
    if isinstance(query, dict):
        values = query.get("address")
        if isinstance(values, list):
            requested = str(values[0] if values else "").strip()
        elif values:
            requested = str(values).strip()
    all_ips = discovered["lan"] + discovered["tailscale"]
    chosen = requested if requested in all_ips else (
        discovered["lan"][0] if discovered["lan"] else (
            discovered["tailscale"][0] if discovered["tailscale"] else ""))
    selected_url = "http://%s:%d" % (chosen, port) if chosen else ""
    pairing_url = ("%s/?token=%s" % (selected_url,
                                      urllib.parse.quote(token))
                   if selected_url else "")
    return {
        "ok": True,
        "lan_enabled": os.environ.get("STUDY_WEB_LAN") == "1",
        "service_port": port,
        "lan_ips": discovered["lan"],
        "tailscale_ips": discovered["tailscale"],
        "urls": urls,
        "primary_url": primary_url,
        "selected_url": selected_url,
        "token": token,
        "pairing_url": pairing_url,
        "qr_svg": _qr_svg(pairing_url) if pairing_url else "",
        "generated_at": datetime.now().astimezone().isoformat(
            timespec="seconds"),
    }


# ------------------------------------------------------------ HTTP 端点 ----
def get_network(workspace, payload=None, query=None) -> dict[str, Any]:
    return network_payload(workspace, query)


def post_rotate_token(workspace, payload=None, query=None) -> dict[str, Any]:
    return network_payload(workspace, query, rotate=True)


def get_manifest(workspace, payload=None, query=None) -> dict[str, Any]:
    manifest = {
        "name": "FolioForge 工作台",
        "short_name": "FolioForge",
        "description": "本地优先的个人事务、资料与复习工作台",
        "id": "/",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "display_override": ["standalone", "minimal-ui"],
        "background_color": "#f5f7fb",
        "theme_color": "#f5f7fb",
        "lang": "zh-CN",
        "shortcuts": [
            {
                "name": "待办 DDL",
                "short_name": "DDL",
                "url": "/#affairs",
            },
            {
                "name": "笔记与复习",
                "short_name": "笔记",
                "url": "/#notes",
            },
        ],
        "icons": [
            {
                "src": "/plugin-assets/device_bridge/web/icons/icon-192.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": "/plugin-assets/device_bridge/web/icons/icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any maskable",
            },
        ],
    }
    return {
        "body": json.dumps(manifest, ensure_ascii=False, indent=2),
        "content_type": "application/manifest+json; charset=utf-8",
        "headers": {"Cache-Control": "no-cache"},
    }


def _service_worker_source() -> str:
    return """/* generated by device_bridge: cache app shell only, never /api data */
const CACHE = %r;
const SHELL = [
  "/",
  "/assets/katex/katex.min.css",
  "/assets/katex/katex.min.js",
  "/assets/katex/contrib/auto-render.min.js",
  "/plugin-assets/device_bridge/web/icons/icon-192.png",
  "/plugin-assets/device_bridge/web/icons/icon-512.png"
];
self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(SHELL))
    .then(() => self.skipWaiting()));
});
self.addEventListener("activate", event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(
    keys.filter(key => key !== CACHE).map(key => caches.delete(key))
  )).then(() => self.clients.claim()));
});
self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/ws/")) return;
  if (request.mode === "navigate") {
    event.respondWith(fetch(request).then(response => {
      if (response.ok) {
        const copy = response.clone();
        caches.open(CACHE).then(cache => cache.put("/", copy)).catch(() => {});
      }
      return response;
    }).catch(() => caches.match("/")));
    return;
  }
  if (url.pathname.startsWith("/assets/") || url.pathname.startsWith("/plugin-assets/")) {
    event.respondWith(caches.match(request).then(hit => hit || fetch(request)
      .then(response => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(CACHE).then(cache => cache.put(request, copy)).catch(() => {});
        }
        return response;
      })));
  }
});
""" % _CACHE_VERSION


def get_service_worker(workspace, payload=None, query=None) -> dict[str, Any]:
    return {
        "body": _service_worker_source(),
        "content_type": "application/javascript; charset=utf-8",
        "headers": {"Cache-Control": "no-cache"},
    }


def health_state(workspace) -> dict[str, Any]:
    discovered = discover_addresses()
    total = len(discovered["lan"]) + len(discovered["tailscale"])
    return {"status": "healthy",
            "summary": "发现 %d 个可用局域网/组网地址" % total,
            "metrics": {"lan": len(discovered["lan"]),
                        "tailscale": len(discovered["tailscale"])}}


# ------------------------------------------------------------ SSE 事件 ----
def _sse(event: str, data: dict[str, Any]) -> str:
    return "event: %s\ndata: %s\n\n" % (
        event, json.dumps(data, ensure_ascii=False))


def _signature(path: Path) -> tuple[int, int]:
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size
    except OSError:
        return 0, 0


def _event_stream(root: Path, interval: float = EVENT_INTERVAL_SEC
                  ) -> Iterator[str]:
    global _SSE_ACTIVE
    with _SSE_LOCK:
        if _SSE_ACTIVE >= MAX_SSE_CLIENTS:
            yield _sse("busy", {"message": "事件连接数已满，请稍后重试"})
            return
        _SSE_ACTIVE += 1
    try:
        paths = {
            "ddl_changed": root / "ddls.json",
            "chat_changed": root / "state" / "web_chat_history.json",
            "delivery_changed": root / "state" / "delivery_queue.json",
            "notify_changed": root / "notify_queue.json",
        }
        signatures = {key: _signature(path) for key, path in paths.items()}
        yield _sse("ready", {"interval_sec": interval,
                             "max_clients": MAX_SSE_CLIENTS})
        last_beat = time.monotonic()
        while True:
            if not _plugin_enabled(root):
                yield _sse("disabled", {"message": "device_bridge 已停用"})
                return
            time.sleep(max(0.2, interval))
            for event, path in paths.items():
                signature = _signature(path)
                if signature != signatures[event]:
                    signatures[event] = signature
                    yield _sse(event, {"at": datetime.now().astimezone()
                                       .isoformat(timespec="seconds")})
            if time.monotonic() - last_beat >= HEARTBEAT_SEC:
                last_beat = time.monotonic()
                yield ": ping\n\n"
    finally:
        with _SSE_LOCK:
            _SSE_ACTIVE = max(0, _SSE_ACTIVE - 1)


def get_events(workspace, payload=None, query=None) -> Iterator[str]:
    interval = EVENT_INTERVAL_SEC
    if isinstance(query, dict):
        raw = (query.get("interval") or [""])[0]
        try:
            interval = max(0.5, min(10.0, float(raw)))
        except (TypeError, ValueError):
            interval = EVENT_INTERVAL_SEC
    return _event_stream(Path(workspace.root), interval)
