# -*- coding: utf-8 -*-
"""多端伴侣：局域网/组网地址发现、二维码配对、PWA 应用壳与 SSE 事件。

插件只在显式 ``--lan`` 的本机部署中启用；只读地址发现与 Token 轮换接口
由宿主以 ``local_only`` 保护。事件流只发送变更通知，不发送业务正文。
"""
from __future__ import annotations

import base64
import ctypes
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from src.common.subprocess_utils import silent_subprocess_kwargs
from src.web import auth_guard
from src.web.assets_version import compute_asset_version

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
_CACHE_VERSION = "folioforge-shell-v22"
ENDPOINT_KINDS = ("lan", "mesh", "tunnel_named", "tunnel_quick")
ENDPOINT_LABELS = {
    "lan": "局域网直连",
    "mesh": "Tailscale 组网",
    "tunnel_named": "固定域名隧道",
    "tunnel_quick": "临时公网隧道",
}
ENDPOINT_BASE_PRIORITY = {
    "lan": 1,
    "mesh": 2,
    "tunnel_named": 3,
    "tunnel_quick": 4,
}
NAMED_TUNNEL_ENV = "WORKBENCH_TUNNEL_NAMED"
LEGACY_NAMED_TUNNEL_ENVS = ("STUDY_TUNNEL_NAMED_URL",)
NAMED_TUNNEL_PRIORITY = ENDPOINT_BASE_PRIORITY["tunnel_named"]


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
                                 errors="replace",
                                 **silent_subprocess_kwargs())
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    parts = line.split()
                    if len(parts) >= 4 and parts[2] == "inet":
                        out.append((parts[1].rstrip(":"),
                                    parts[3].split("/", 1)[0]))
                return out
        res = subprocess.run(["ifconfig"], capture_output=True, text=True,
                             timeout=2.0, encoding="utf-8",
                             errors="replace",
                             **silent_subprocess_kwargs())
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


# ------------------------------------------------------------ 多链路清单 ----
def _normalize_tunnel_url(value: Any) -> str:
    text = str(value or "").strip()
    if not text or re.search(r"\s", text):
        return ""
    if "://" not in text:
        text = "https://" + text
    parsed = urllib.parse.urlsplit(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc \
            or not parsed.hostname:
        return ""
    return ("%s://%s%s" % (parsed.scheme, parsed.netloc,
                           parsed.path.rstrip("/"))).rstrip("/")


def _dotenv_value(root: Path, key: str) -> str:
    """从本地未入库的 .env 文件读取单个键（不打印、不缓存敏感值）。"""
    root = Path(root)
    candidates = [
        root / ".env",
        root.parent / ".env",
        Path(__file__).resolve().parents[2] / ".env",
        Path.cwd() / ".env",
    ]
    seen: set[str] = set()
    for candidate in candidates:
        try:
            resolved = str(candidate.resolve())
        except OSError:
            resolved = str(candidate)
        if resolved in seen or not candidate.is_file():
            continue
        seen.add(resolved)
        try:
            lines = candidate.read_text(
                encoding="utf-8-sig", errors="replace").splitlines()
        except OSError:
            continue
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.lower().startswith("export "):
                line = line[7:].lstrip()
            name, sep, value = line.partition("=")
            if not sep or name.strip() != key:
                continue
            text = value.strip()
            if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
                text = text[1:-1]
            else:
                text = re.split(r"\s+#", text, maxsplit=1)[0].strip()
            if text:
                return text
    return ""


def _state_named_url(root: Path) -> str:
    for rel in ("state/device_bridge/config.json",
                "state/device_bridge/named_tunnel.json"):
        state = _read_json(Path(root) / rel, {})
        if not isinstance(state, dict):
            continue
        nested = state.get("device_bridge")
        named_obj = state.get("named_tunnel")
        sources: list[dict[str, Any]] = [state]
        if isinstance(nested, dict):
            sources.append(nested)
        if isinstance(named_obj, dict):
            sources.append(named_obj)
        elif named_obj:
            value = _normalize_tunnel_url(named_obj)
            if value:
                return value
        for source in sources:
            for key in ("named_tunnel_url", "tunnel_url", "url",
                        NAMED_TUNNEL_ENV):
                value = _normalize_tunnel_url(source.get(key))
                if value:
                    return value
    return ""


def _is_https_url(url: str) -> bool:
    if not url or re.search(r"\s", url):
        return False
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return parsed.scheme == "https" and bool(parsed.netloc) and bool(parsed.hostname)


def _named_tunnel_url(root: Path) -> str:
    """固定域名隧道：进程环境 > 本地 .env > state 配置 > workspace.json。"""
    root = Path(root)
    for env_name in (NAMED_TUNNEL_ENV,) + LEGACY_NAMED_TUNNEL_ENVS:
        value = _normalize_tunnel_url(os.environ.get(env_name))
        if value:
            return value
    for env_name in (NAMED_TUNNEL_ENV,) + LEGACY_NAMED_TUNNEL_ENVS:
        value = _normalize_tunnel_url(_dotenv_value(root, env_name))
        if value:
            return value
    value = _state_named_url(root)
    if value:
        return value
    workspace = _read_json(root / "workspace.json", {})
    if isinstance(workspace, dict):
        bridge = workspace.get("device_bridge")
        if isinstance(bridge, dict):
            value = _normalize_tunnel_url(bridge.get("named_tunnel_url"))
            if value:
                return value
        value = _normalize_tunnel_url(workspace.get("named_tunnel_url"))
        if value:
            return value
    return ""


def named_tunnel_https(root: str | Path) -> str:
    """仅在配置了有效 HTTPS 固定域名隧道时返回该 URL。"""
    value = _named_tunnel_url(Path(root))
    return value if _is_https_url(value) else ""


def quick_tunnel_suppressed(root: str | Path) -> bool:
    """固定域名隧道（有效 HTTPS）已配置时，默认跳过 trycloudflare 临时隧道。"""
    return bool(named_tunnel_https(root))


def build_endpoints(root: str | Path, port: int = DEFAULT_PORT, *,
                    discovered: dict[str, Any] | None = None,
                    tunnel_manager: Any = None,
                    named_url: str | None = None
                    ) -> list[dict[str, Any]]:
    """按优先级返回多链路端点：lan → mesh → tunnel_named → tunnel_quick。"""
    base = Path(root)
    discovered = discover_addresses() if discovered is None else discovered
    candidates: list[tuple[str, str]] = []
    for ip in discovered.get("lan") or []:
        candidates.append(("lan", "http://%s:%d" % (ip, int(port))))
    for ip in discovered.get("tailscale") or []:
        candidates.append(("mesh", "http://%s:%d" % (ip, int(port))))
    named = _named_tunnel_url(base) if named_url is None else \
        _normalize_tunnel_url(named_url)
    if named:
        candidates.append(("tunnel_named", named))
    if tunnel_manager is not None:
        try:
            running = getattr(tunnel_manager, "status", "") == "running"
            url = _normalize_tunnel_url(getattr(tunnel_manager, "url", ""))
        except Exception:  # noqa: BLE001 - 状态读取失败只跳过该链路
            running, url = False, ""
        if running and url:
            candidates.append(("tunnel_quick", url))
    endpoints: list[dict[str, Any]] = []
    seen: set[str] = set()
    for kind, url in candidates:
        if not url or url in seen:
            continue
        seen.add(url)
        endpoints.append({
            "kind": kind,
            "label": ENDPOINT_LABELS.get(kind, kind),
            "url": url,
            "priority": int(ENDPOINT_BASE_PRIORITY.get(kind, 90)),
        })
    endpoints.sort(key=lambda item: item["priority"])
    return endpoints


def encode_bridge_param(endpoints: list[dict[str, Any]]) -> str:
    compact = [[item.get("kind") or "lan", item.get("url") or ""]
               for item in endpoints if item.get("url")]
    if not compact:
        return ""
    raw = json.dumps(compact, ensure_ascii=False,
                     separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_bridge_param(value: str) -> list[dict[str, Any]]:
    text = str(value or "").strip()
    if not text:
        return []
    try:
        padded = text + "=" * (-len(text) % 4)
        rows = json.loads(base64.urlsafe_b64decode(padded.encode("ascii"))
                          .decode("utf-8"))
    except (ValueError, OSError):
        return []
    endpoints: list[dict[str, Any]] = []
    if not isinstance(rows, list):
        return endpoints
    seen: set[str] = set()
    for index, row in enumerate(rows):
        if isinstance(row, (list, tuple)) and len(row) >= 2:
            kind, url = str(row[0]), str(row[1])
        elif isinstance(row, dict):
            kind = str(row.get("kind") or "lan")
            url = str(row.get("url") or "")
        else:
            continue
        url = _normalize_tunnel_url(url)
        if not url or url in seen:
            continue
        seen.add(url)
        endpoints.append({
            "kind": kind,
            "label": ENDPOINT_LABELS.get(kind, kind),
            "url": url,
            "priority": int(row.get("priority", index))
            if isinstance(row, dict) and isinstance(row.get("priority"), int)
            else index,
        })
    endpoints.sort(key=lambda item: item["priority"])
    return endpoints


def _pairing_url(base_url: str, token: str,
                 endpoints: list[dict[str, Any]]) -> str:
    if not base_url:
        return ""
    url = base_url.rstrip("/") + "/"
    params: list[tuple[str, str]] = []
    if token:
        params.append(("token", token))
    encoded = encode_bridge_param(endpoints)
    if encoded:
        params.append(("bridge", encoded))
    if params:
        url += "?" + urllib.parse.urlencode(params)
    return url


def _token_path(root: Path) -> Path:
    return Path(root) / TOKEN_FILE


def _read_token(root: Path) -> str:
    try:
        return _token_path(root).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _rotate_token(root: Path, grace_seconds: Any = None) -> str:
    result = auth_guard.rotate_access_token(
        root, grace_seconds=grace_seconds)
    return str(result["token"])


def _rotation_grace_input(payload: Any = None, query: Any = None) -> Any:
    if isinstance(payload, dict) and "grace_seconds" in payload:
        return payload.get("grace_seconds")
    if isinstance(query, dict) and "grace_seconds" in query:
        values = query.get("grace_seconds")
        if isinstance(values, list):
            return values[0] if values else None
        return values
    return None


def _token_policy_payload(root: Path) -> dict[str, Any]:
    status = auth_guard.public_rotation_status(root)
    return {
        "fail_limit": auth_guard.AUTH_FAIL_LIMIT,
        "fail_window_sec": auth_guard.AUTH_FAIL_WINDOW_SEC,
        "lock_sec": auth_guard.AUTH_LOCK_SEC,
        "loopback_exempt": True,
        "grace_default_sec": auth_guard.default_token_grace_seconds(),
        "grace_max_sec": auth_guard.TOKEN_GRACE_MAX_SEC,
        "rotation_grace_active": bool(status["active"]),
        "grace_remaining_sec": int(status["remaining_sec"]),
        "rotated_at": status["rotated_at"],
        "grace_until_at": status["grace_until_at"],
        "previous_token_expires_at": status["previous_token_expires_at"],
    }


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


def _cached_qr_svg(text: str) -> str:
    if not text:
        return ""
    if text not in _QR_CACHE:
        _QR_CACHE[text] = _qr_svg(text)
        while len(_QR_CACHE) > 8:
            _QR_CACHE.pop(next(iter(_QR_CACHE)))
    return _QR_CACHE[text]


def _tunnel_payload(workspace, query: dict[str, Any] | None = None
                    ) -> dict[str, Any]:
    manager = _tunnel_for(workspace, query)
    root = Path(workspace.root)
    token = _read_token(root)
    payload = manager.status_payload(token=token)
    endpoints = build_endpoints(root, getattr(manager, "port", DEFAULT_PORT),
                                tunnel_manager=manager)
    named = _named_tunnel_url(root)
    named_https = _is_https_url(named)
    payload["endpoints"] = endpoints
    payload["named_tunnel_url"] = named
    payload["quick_suppressed"] = bool(named_https)
    if payload.get("url"):
        payload["pairing_url"] = _pairing_url(payload["url"], token, endpoints)
    if payload.get("pairing_url"):
        payload["qr_svg"] = _cached_qr_svg(payload["pairing_url"])
    if named_https:
        named_pairing = _pairing_url(named, token, endpoints)
        payload["named_pairing_url"] = named_pairing
        payload["named_qr_svg"] = _cached_qr_svg(named_pairing)
    return payload


def get_tunnel_status(workspace, payload=None, query=None) -> dict[str, Any]:
    return _tunnel_payload(workspace, query)


def post_tunnel_start(workspace, payload=None, query=None) -> dict[str, Any]:
    root = Path(workspace.root)
    named = named_tunnel_https(root)
    if named:
        # 已配置固定域名隧道：跳过 trycloudflare 临时隧道自动拉起，避免 429 与后台进程占用
        manager = _tunnel_for(workspace, query)
        if getattr(manager, "status", "") == "running":
            stop = getattr(manager, "stop", None)
            if callable(stop):
                stop()
        result = _tunnel_payload(workspace, query)
        result["ok"] = True
        result["skipped"] = True
        result["reason"] = "named_tunnel_configured"
        result["detail"] = ("已配置固定域名隧道（%s），跳过临时隧道自动拉起"
                            % NAMED_TUNNEL_ENV)
        result["quick_suppressed"] = True
        return result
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
                    rotate: bool = False, *,
                    grace_seconds: Any = None) -> dict[str, Any]:
    root = Path(workspace.root)
    port = _web_port(root, query)
    rotated: dict[str, Any] | None = None
    if rotate:
        rotated = auth_guard.rotate_access_token(
            root, grace_seconds=grace_seconds)
        token = str(rotated["token"])
    else:
        token = _read_token(root)
        if not token:
            # 首次生成访问密钥，不存在旧密钥，不产生宽限期。
            token = _rotate_token(root, grace_seconds=0)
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
    endpoints = build_endpoints(root, port, discovered=discovered,
                                tunnel_manager=_tunnel_for(workspace, query))
    all_ips = discovered["lan"] + discovered["tailscale"]
    chosen = requested if requested in all_ips else (
        discovered["lan"][0] if discovered["lan"] else (
            discovered["tailscale"][0] if discovered["tailscale"] else ""))
    if chosen:
        selected_url = "http://%s:%d" % (chosen, port)
    else:
        # 无局域网/组网地址时退回固定域名隧道或已运行的临时隧道作为二维码主地址
        selected_url = named_tunnel_https(root)
        if not selected_url:
            fallback = [row["url"] for row in endpoints
                        if row.get("kind") == "tunnel_quick"]
            selected_url = fallback[0] if fallback else ""
    pairing_url = _pairing_url(selected_url, token, endpoints)
    named = _named_tunnel_url(root)
    policy = _token_policy_payload(root)
    if policy["rotation_grace_active"]:
        notice = (
            "当前旧访问密钥处于宽限期，至 %s 自动失效；到期后已配对设备需"
            "重新扫码或输入新配对码。" % policy["grace_until_at"])
    else:
        notice = ("旧访问密钥已失效；已配对设备需使用新二维码或新访问密钥"
                  "重新配对。")
    payload = {
        "ok": True,
        "lan_enabled": os.environ.get("STUDY_WEB_LAN") == "1",
        "service_port": port,
        "lan_ips": discovered["lan"],
        "tailscale_ips": discovered["tailscale"],
        "urls": urls,
        "primary_url": primary_url,
        "selected_url": selected_url,
        "endpoints": endpoints,
        "named_tunnel_url": named,
        "quick_tunnel_suppressed": bool(_is_https_url(named)),
        "token": token,
        "pairing_url": pairing_url,
        "qr_svg": _cached_qr_svg(pairing_url) if pairing_url else "",
        "token_policy": policy,
        "token_grace_active": bool(policy["rotation_grace_active"]),
        "token_grace_seconds": int(policy["grace_default_sec"]),
        "grace_until_at": policy["grace_until_at"],
        "previous_token_expires_at": policy["previous_token_expires_at"],
        "paired_devices_notice": notice,
        "generated_at": datetime.now().astimezone().isoformat(
            timespec="seconds"),
    }
    if rotated is not None:
        payload.update({
            "rotated": True,
            "token_grace_seconds": int(rotated["grace_seconds"]),
            "token_grace_active": bool(rotated["grace_active"]),
            "grace_until_at": rotated["grace_until_at"],
            "previous_token_expires_at":
                rotated["previous_token_expires_at"],
            "previous_token_hash_stored":
                bool(rotated["previous_token_hash_stored"]),
        })
        payload["token_policy"].update({
            "rotation_grace_active": bool(rotated["grace_active"]),
            "grace_remaining_sec": int(rotated["grace_seconds"])
            if rotated["grace_active"] else 0,
            "rotated_at": rotated["rotated_at"],
            "grace_until_at": rotated["grace_until_at"],
            "previous_token_expires_at":
                rotated["previous_token_expires_at"],
        })
    return payload


# ------------------------------------------------------------ HTTP 端点 ----
def get_network(workspace, payload=None, query=None) -> dict[str, Any]:
    return network_payload(workspace, query)


def get_bridge_ping(workspace, payload=None, query=None) -> dict[str, Any]:
    """多链路健康探测入口：返回按优先级排序的 endpoints 清单。"""
    root = Path(workspace.root)
    port = _web_port(root, query)
    endpoints = build_endpoints(root, port,
                                tunnel_manager=_tunnel_for(workspace, query))
    return {
        "ok": True,
        "service": "folioforge-web",
        "version": _CACHE_VERSION,
        "port": port,
        "server_time": datetime.now().astimezone().isoformat(
            timespec="seconds"),
        "heartbeat_sec": int(HEARTBEAT_SEC),
        "quick_tunnel_suppressed": quick_tunnel_suppressed(root),
        "endpoints": endpoints,
    }


def post_rotate_token(workspace, payload=None, query=None) -> dict[str, Any]:
    grace = _rotation_grace_input(payload, query)
    return network_payload(workspace, query, rotate=True,
                           grace_seconds=grace)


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


_OFFLINE_DIAG_HTML = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>多端链路自诊断 · FolioForge</title>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;padding:22px 14px;font:14px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",system-ui,sans-serif;
  background:linear-gradient(160deg,#eef2ff 0%,#f8fafc 45%,#f0fdfa 100%);color:#1e293b}
.wrap{max-width:560px;margin:0 auto}
.hero{display:flex;align-items:center;gap:10px;margin-bottom:14px}
.logo{width:38px;height:38px;border-radius:12px;background:linear-gradient(135deg,#2563eb,#7c3aed);
  color:#fff;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:18px;
  box-shadow:0 6px 18px rgba(37,99,235,.28)}
.hero b{font-size:16px;display:block}
.hero small{color:#64748b;font-size:12px}
.card{background:#fff;border:1px solid #e2e8f0;border-radius:18px;padding:18px 18px 16px;
  box-shadow:0 10px 34px -16px rgba(15,23,42,.22);margin-bottom:14px;border-top:5px solid #94a3b8}
.card.ok{border-top-color:#16a34a}.card.warn{border-top-color:#d97706}.card.bad{border-top-color:#dc2626}
.card h1{font-size:19px;margin:8px 0 6px;letter-spacing:-.01em;line-height:1.4}
.card p{margin:0;color:#475569;font-size:13.5px}
.card p.extra{margin-top:8px;padding:9px 11px;border-radius:10px;background:#fffbeb;border:1px solid #fde68a;color:#92400e;font-size:12.5px}
.card p.pending{margin-top:8px;color:#1d4ed8;font-size:12.5px}
.pill{display:inline-flex;align-items:center;padding:2px 10px;border-radius:999px;font-size:11.5px;
  font-weight:650;background:#f1f5f9;color:#475569;border:1px solid #e2e8f0}
.pill.ok{background:#f0fdf4;color:#166534;border-color:#bbf7d0}
.pill.warn{background:#fffbeb;color:#a16207;border-color:#f3dc9b}
.pill.bad{background:#fef2f2;color:#b91c1c;border-color:#fecaca}
.list{background:#fff;border:1px solid #e2e8f0;border-radius:18px;overflow:hidden;
  box-shadow:0 10px 34px -18px rgba(15,23,42,.18)}
.row{display:flex;align-items:center;gap:8px;padding:11px 14px;border-bottom:1px solid #f1f5f9;flex-wrap:wrap}
.row:last-child{border-bottom:0}
.row .k{font-size:12px;font-weight:650;color:#334155;flex:none}
.row code{flex:1;min-width:150px;font-size:11.5px;color:#64748b;word-break:break-all}
.state{font-size:11px;font-weight:650;padding:2px 8px;border-radius:999px;flex:none;background:#f1f5f9;color:#64748b}
.state.ok{background:#f0fdf4;color:#166534}.state.auth{background:#eff6ff;color:#1d4ed8}
.state.ratelimited{background:#fffbeb;color:#a16207}.state.down{background:#fef2f2;color:#b91c1c}
.empty{padding:16px;color:#94a3b8;font-size:12.5px;text-align:center}
.actions{display:flex;gap:10px;margin-top:14px}
.btn{flex:1;display:inline-flex;align-items:center;justify-content:center;min-height:42px;border-radius:12px;
  border:1px solid #e2e8f0;background:#fff;color:#1e293b;font:600 13.5px/1 inherit;cursor:pointer;text-decoration:none}
.btn.primary{background:#2563eb;border-color:#2563eb;color:#fff;box-shadow:0 6px 16px -6px rgba(37,99,235,.55)}
.hint{margin-top:10px;color:#94a3b8;font-size:11.5px;text-align:center}
</style></head>
<body><div class="wrap">
  <div class="hero"><div class="logo">F</div><div><b>FolioForge · 离线自诊断</b>
    <small>页面暂时无法连接工作台，正在逐条探测已保存的链路</small></div></div>
  <div id="card" class="card checking"><div class="pill">正在诊断</div><h1>正在探测多条链路…</h1>
    <p>稍候片刻，将自动区分局域网 / Tailscale、公网隧道与电脑端服务状态。</p></div>
  <div id="list" class="list"></div>
  <div class="actions"><button id="retry" class="btn primary" type="button">重新检测</button>
    <a class="btn" href="/">打开工作台</a></div>
  <div class="hint">局域网 / Tailscale 探测直接访问 8765；公网隧道 429 表示临时隧道被限流。</div>
</div>
<script>
(function(){
  var KIND_LABELS = {lan:"局域网直连", mesh:"Tailscale 组网", tunnel_named:"固定域名隧道", tunnel_quick:"临时公网隧道", current:"当前地址"};
  var STATE_LABELS = {ok:"可用", auth:"可达·需重新配对", ratelimited:"429 限流", down:"不可达", checking:"检测中…"};
  function trimSlash(u){ u = String(u || "").trim(); while(u.charAt(u.length - 1) === "/"){ u = u.slice(0, -1); } return u; }
  function openDb(){
    return new Promise(function(resolve){
      try{
        var req = indexedDB.open("folioforge_bridge", 1);
        req.onupgradeneeded = function(){
          var db = req.result;
          if(!db.objectStoreNames.contains("outbox")) db.createObjectStore("outbox", {keyPath:"seq", autoIncrement:true});
          if(!db.objectStoreNames.contains("meta")) db.createObjectStore("meta", {keyPath:"key"});
        };
        req.onsuccess = function(){ resolve(req.result); };
        req.onerror = function(){ resolve(null); };
      }catch(err){ resolve(null); }
    });
  }
  function readBridge(db){
    return new Promise(function(resolve){
      if(!db || !db.objectStoreNames.contains("meta")){ resolve({endpoints:[], token:""}); return; }
      try{
        var tx = db.transaction("meta", "readonly");
        var req = tx.objectStore("meta").get("bridge");
        req.onsuccess = function(){ resolve((req.result && req.result.value) || {endpoints:[], token:""}); };
        req.onerror = function(){ resolve({endpoints:[], token:""}); };
      }catch(err){ resolve({endpoints:[], token:""}); }
    });
  }
  function countOutbox(db){
    return new Promise(function(resolve){
      if(!db || !db.objectStoreNames.contains("outbox")){ resolve(0); return; }
      try{
        var tx = db.transaction("outbox", "readonly");
        var req = tx.objectStore("outbox").count();
        req.onsuccess = function(){ resolve(Number(req.result || 0)); };
        req.onerror = function(){ resolve(0); };
      }catch(err){ resolve(0); }
    });
  }
  function probe(ep, token){
    return new Promise(function(resolve){
      var done = false;
      var ctrl = window.AbortController ? new AbortController() : null;
      var timer = setTimeout(function(){
        if(done) return; done = true;
        if(ctrl){ try{ ctrl.abort(); }catch(err){} }
        resolve({kind:ep.kind, url:ep.url, state:"down", status:0});
      }, 3500);
      var headers = {};
      if(token) headers["Authorization"] = "Bearer " + token;
      fetch(trimSlash(ep.url) + "/api/bridge/ping", {method:"GET", mode:"cors", cache:"no-store", headers:headers, signal: ctrl ? ctrl.signal : undefined})
        .then(function(res){
          if(done) return; done = true; clearTimeout(timer);
          if(res.status === 429){ resolve({kind:ep.kind, url:ep.url, state:"ratelimited", status:429}); return; }
          if(res.status === 401 || res.status === 403){ resolve({kind:ep.kind, url:ep.url, state:"auth", status:res.status}); return; }
          if(res.ok){ resolve({kind:ep.kind, url:ep.url, state:"ok", status:res.status}); return; }
          resolve({kind:ep.kind, url:ep.url, state:"down", status:res.status});
        })
        .catch(function(){ if(done) return; done = true; clearTimeout(timer); resolve({kind:ep.kind, url:ep.url, state:"down", status:0}); });
    });
  }
  function pickPrimary(results){
    var lan = results.filter(function(r){ return r.kind === "lan" || r.kind === "mesh"; });
    var tunnel = results.filter(function(r){ return r.kind === "tunnel_named" || r.kind === "tunnel_quick"; });
    var anyUp = results.some(function(r){ return r.state === "ok" || r.state === "auth"; });
    var any429 = results.some(function(r){ return r.state === "ratelimited"; });
    var lanDown = lan.length > 0 && lan.every(function(r){ return r.state === "down"; });
    if(anyUp && !any429){
      return {tone:"ok", title:"链路已恢复", detail:"已检测到可用链路，点击下方按钮重新打开工作台。", extra:""};
    }
    if(any429){
      var extra = lanDown ? "局域网/Tailscale 未通（检查手机代理是否将 100.64.0.0/10 设为直连）" : "";
      return {tone:"warn", title:"公网隧道触发 429 限流", detail:"Cloudflare 临时隧道当前被限流，请稍后重试，或改用局域网 / Tailscale 直连。", extra:extra};
    }
    if(results.length === 0){
      return {tone:"bad", title:"PC 服务未启动/已休眠", detail:"没有缓存的链路清单；请确认电脑端工作台已启动，并在已配对页面重新打开一次。", extra:""};
    }
    if(lanDown && tunnel.length > 0){
      return {tone:"bad", title:"PC 服务未启动/已休眠", detail:"局域网与公网隧道均无响应。", extra:"若电脑端工作台仍在运行，可能是局域网/Tailscale 未通（检查手机代理是否将 100.64.0.0/10 设为直连）。"};
    }
    if(lanDown && tunnel.length === 0){
      return {tone:"warn", title:"局域网/Tailscale 未通（检查手机代理是否将 100.64.0.0/10 设为直连）", detail:"当前清单只有局域网 / Tailscale 地址，且全部不可达。", extra:""};
    }
    return {tone:"bad", title:"PC 服务未启动/已休眠", detail:"所有链路均无响应；请确认电脑未休眠且工作台服务正在运行。", extra:""};
  }
  function render(results, pending){
    var box = document.getElementById("card");
    var list = document.getElementById("list");
    var info = pickPrimary(results);
    box.className = "card " + info.tone;
    box.innerHTML = '<div class="pill ' + info.tone + '">诊断结果</div><h1>' + info.title + '</h1><p>' + info.detail + '</p>'
      + (info.extra ? '<p class="extra">' + info.extra + '</p>' : '')
      + (pending ? '<p class="pending">离线暂存队列：' + pending + ' 条写操作，联网恢复后自动回放。</p>' : '');
    list.innerHTML = results.map(function(r){
      return '<div class="row"><span class="k">' + (KIND_LABELS[r.kind] || r.kind) + '</span><code>' + r.url + '</code><span class="state ' + r.state + '">' + (STATE_LABELS[r.state] || r.state) + '</span></div>';
    }).join("") || '<div class="empty">未找到已保存的链路地址</div>';
  }
  function run(){
    var card = document.getElementById("card");
    card.className = "card checking";
    card.innerHTML = '<div class="pill">正在诊断</div><h1>正在探测多条链路…</h1><p>稍候片刻，将自动区分局域网 / Tailscale、公网隧道与电脑端服务状态。</p>';
    document.getElementById("list").innerHTML = "";
    openDb().then(function(db){
      return Promise.all([readBridge(db), countOutbox(db)]).then(function(out){
        var meta = out[0] || {endpoints:[], token:""};
        var pending = out[1] || 0;
        var endpoints = Array.isArray(meta.endpoints) ? meta.endpoints : [];
        if(!endpoints.length){ render([], pending); return; }
        Promise.all(endpoints.map(function(ep){ return probe(ep, meta.token || ""); })).then(function(results){
          render(results, pending);
        });
      });
    }).catch(function(){ render([], 0); });
  }
  document.getElementById("retry").onclick = run;
  run();
})();
</script></body></html>"""


def _service_worker_source(asset_version: str = "") -> str:
    source = r"""/* generated by device_bridge: cache app shell only, never /api data */
const CACHE = __CACHE_VERSION__;
const SHELL = [
  "/",
  "/assets/katex/katex.min.css",
  "/assets/katex/katex.min.js",
  "/assets/katex/contrib/auto-render.min.js",
  "/assets/bridge-router.js",
  "/assets/styles/base.css",
  "/assets/styles/layout.css",
  "/assets/styles/reader.css",
  "/assets/styles/mobile.css",
  "/assets/app/rich_text.js",
  "/assets/app/core.js",
  "/assets/app/modal.js",
  "/assets/app/semesters_nav.js",
  "/assets/app/home_snapshot.js",
  "/assets/app/search_ui.js",
  "/assets/app/today.js",
  "/assets/app/spaces.js",
  "/assets/app/affairs.js",
  "/assets/app/chat.js",
  "/assets/app/main.js",
  "/plugin-assets/device_bridge/web/icons/icon-192.png",
  "/plugin-assets/device_bridge/web/icons/icon-512.png"
];
const OFFLINE_DIAG = __OFFLINE_DIAG__;
self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE).then(cache => Promise.all([
    cache.addAll(SHELL),
    cache.put("/offline-diag", new Response(OFFLINE_DIAG, {
      headers: {"Content-Type": "text/html; charset=utf-8"}
    }))
  ])).then(() => self.skipWaiting()));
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
    // Cache-First / Stale-While-Revalidate：本地已有应用壳时 0ms 直接返回缓存页面，
    // 同时在后台静默拉取新版 HTML 覆盖缓存，避免公网隧道下载期间出现白屏。
    event.respondWith(caches.match("/").then(cached => {
      const network = fetch(request).then(response => {
        if (response && response.ok) {
          const copy = response.clone();
          const target = url.pathname === "/" || url.pathname === ""
            ? new URL("/", url.origin).href : request;
          caches.open(CACHE).then(cache => cache.put(target, copy)).catch(() => {});
        }
        return response;
      });
      if (cached) {
        event.waitUntil(network.catch(() => {}).then(() => {}));
        return cached;
      }
      return network.catch(() => caches.match("/offline-diag").then(hit => {
        return hit || new Response(OFFLINE_DIAG, {
          headers: {"Content-Type": "text/html; charset=utf-8"}
        });
      }));
    }));
    return;
  }
  if (url.pathname.startsWith("/assets/") || url.pathname.startsWith("/plugin-assets/")) {
    // Stale-While-Revalidate：离线/缓存立即命中不白屏，在线后台拉新替换旧静态资产。
    event.respondWith(caches.match(request).then(hit => {
      const network = fetch(request).then(response => {
        if (response && response.ok) {
          const copy = response.clone();
          caches.open(CACHE).then(cache => cache.put(request, copy)).catch(() => {});
        }
        return response;
      });
      if (hit) {
        event.waitUntil(network.catch(() => {}).then(() => {}));
        return hit;
      }
      return network;
    }));
  }
});
self.addEventListener("push", event => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch (err) {
    payload = {body: event.data ? event.data.text() : ""};
  }
  const rawActions = Array.isArray(payload.actions) ? payload.actions : [];
  const actions = rawActions.slice(0, 2).map(item => ({
    action: String(item.action || item.title || "open"),
    title: String(item.title || "查看")
  }));
  const title = payload.title || "FolioForge";
  const options = {
    body: payload.body || "",
    icon: "/plugin-assets/device_bridge/web/icons/icon-192.png",
    badge: "/plugin-assets/device_bridge/web/icons/icon-192.png",
    tag: payload.tag || payload.dedup_key || undefined,
    renotify: false,
    data: {
      deep_link: payload.deep_link || "/",
      actions: rawActions
    },
    actions: actions
  };
  event.waitUntil(self.registration.showNotification(title, options));
});
self.addEventListener("notificationclick", event => {
  event.notification.close();
  const data = event.notification.data || {};
  let link = data.deep_link || "/";
  if (event.action && Array.isArray(data.actions)) {
    const hit = data.actions.find(item => String(item.action || item.title || "") === String(event.action));
    if (hit && hit.url) link = hit.url;
  }
  try {
    link = new URL(link, self.location.origin).href;
  } catch (err) {
    link = self.location.origin + "/";
  }
  event.waitUntil((async () => {
    const all = await clients.matchAll({type: "window", includeUncontrolled: true});
    for (const client of all) {
      if ("focus" in client) {
        try { await client.focus(); } catch (err) {}
        if (client.navigate) {
          try { await client.navigate(link); } catch (err) {}
        }
        return;
      }
    }
    if (clients.openWindow) return clients.openWindow(link);
  })());
});
"""
    cache_name = f"{_CACHE_VERSION}-{asset_version}" if asset_version else _CACHE_VERSION
    return (source.replace("__CACHE_VERSION__", json.dumps(cache_name))
            .replace("__OFFLINE_DIAG__", json.dumps(_OFFLINE_DIAG_HTML,
                                                    ensure_ascii=False)))


def get_service_worker(workspace, payload=None, query=None) -> dict[str, Any]:
    raw_ver = ((query or {}).get("_asset_version") or [""])[0]
    asset_ver = str(raw_ver or "").strip() or compute_asset_version(
        Path(__file__).resolve().parents[1])
    return {
        "body": _service_worker_source(asset_ver),
        "content_type": "application/javascript; charset=utf-8",
        "headers": {"Cache-Control": "no-store"},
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
                             "heartbeat_sec": HEARTBEAT_SEC,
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
                yield ": ping\n\n" + _sse(
                    "heartbeat",
                    {"at": datetime.now().astimezone().isoformat(
                        timespec="seconds"),
                     "heartbeat_sec": HEARTBEAT_SEC})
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
