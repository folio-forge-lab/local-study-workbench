# -*- coding: utf-8 -*-
"""Web 控制台 HTTP 服务（默认 localhost，局域网模式强制 Token）。

宿主只注册通用路由（概览 / 空间与资料 / 事务与监控 / 插件中心）；
学习与考试相关接口由已启用的插件通过注册表动态挂载。
"""
from __future__ import annotations

import gzip

import copy
import ipaddress
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from ..common.atomic import atomic_write_json, atomic_write_text
from ..common.llm import (
    load_llm_config,
    mask_llm_config,
    save_llm_config,
    test_llm,
    with_kept_api_key,
)
from ..common.net import is_local_host
from ..common.studio import open_studio, probe_studio, studio_url
from ..common.timetable import (
    TimetableError,
    delete_entry,
    import_entries,
    import_json,
    parse_ics,
    upsert_entry,
    view_payload,
)
from ..common.workspace import Workspace, WorkspaceError
from ..contracts.models import ContractError
from ..onboarding import (bind_local_folder, clear_demo, create_course,
                          import_space_files, load_demo)
from ..gateway import assistant as assistant_ops
from ..plugins import PluginRegistry, RegistryError
from ..plugins import api as plugin_api
from ..plugins.health import (
    collect_health,
    record_core_status,
    register_external_probes,
)
from ..plugins.loader import (
    OFFICIAL_BUNDLES_DIR,
    official_bundles_active,
    plugins_root,
)
from . import channel_bind
from . import data
from .assets_version import compute_asset_version
from .auth_guard import (
    AuthRateLimiter,
    is_previous_token_valid,
    load_rotation_state,
    resolve_auth_source,
)
from .daemon_heartbeats import (
    build_heartbeat_payload,
    resolve_heartbeat_file,
)
from .page import PAGE
from .weakness_summary import (
    build_weakness_payload,
    resolve_weakness_summary_file,
)

MAX_BODY_BYTES = 2 * 1024 * 1024
GZIP_MIN_BYTES = 1024
GZIP_CONTENT_TYPES = (
    "application/javascript", "text/javascript", "text/css",
    "application/json", "application/xml",
    "application/xhtml+xml", "application/rss+xml", "image/svg+xml",
)
# 声明 binary: true 的插件路由（如本地 PDF 上传）使用独立上限。
MAX_BINARY_BYTES = 64 * 1024 * 1024
MAX_UPLOAD_BODY_BYTES = 96 * 1024 * 1024
PREFLIGHT_PATH = "/api/device-bridge/preflight"
FIX_FIREWALL_PATH = "/api/device-bridge/fix-firewall"
BRIDGE_PING_PATH = "/api/bridge/ping"
BIND_CODE_PATH = "/api/bridge/bind-code"
LOCAL_BOOTSTRAP_PATH = "/api/auth/local_bootstrap"
WEB_PUSH_KEY_PATH = "/api/bridge/web-push/key"
WEB_PUSH_SUBSCRIBE_PATH = "/api/bridge/web-push/subscribe"
WEB_PUSH_VAPID_FILE = Path("state") / "web_push_vapid.json"
WEB_PUSH_SUBSCRIPTIONS_FILE = Path("state") / "web_push_subscriptions.json"
WEB_PUSH_MAX_SUBSCRIPTIONS = 20
DAEMON_HEARTBEATS_PATHS = {
    "/api/daemons/heartbeats",
    "/api/v1/health/daemons",
}
STUDY_WEAKNESS_PATHS = {
    "/api/study/weakness_summary",
}
CORS_PING_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, OPTIONS",
    "Access-Control-Allow-Headers":
        "Authorization, Content-Type, X-Web-Token, Idempotency-Key",
}
IDEMPOTENCY_TTL_SEC = 600
IDEMPOTENCY_MAX_ENTRIES = 256
CHAT_RESULT_TTL_SEC = 900
CHAT_RESULT_MAX_ENTRIES = 256
CHAT_MESSAGE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
BRIDGE_ROUTER_ASSET = Path(__file__).resolve().parent / "bridge_router.js"
COOKIE_NAME = "folioforge_token"
LOCAL_HOSTS = {"localhost", "::1"}
WEB_ASSETS_ROOT = Path(__file__).resolve().parent / "assets"
ASSET_ROOT = WEB_ASSETS_ROOT / "katex"
PLUGIN_ASSET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
PLUGIN_ASSET_SUFFIXES = {".js", ".mjs", ".css", ".json", ".svg", ".png",
                         ".jpg", ".jpeg", ".webp", ".gif"}
WEB_STATIC_SUFFIXES = {".js", ".mjs", ".css"}
CONTENT_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".svg": "image/svg+xml",
    ".map": "application/json; charset=utf-8",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".md": "text/plain; charset=utf-8",
    ".markdown": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".ics": "text/calendar; charset=utf-8",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".mov": "video/quicktime",
    ".m4v": "video/x-m4v",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
}


def accepts_gzip(value: object) -> bool:
    for segment in str(value or "").split(","):
        parts = segment.strip().split(";")
        if not parts or parts[0].strip().lower() != "gzip":
            continue
        quality = 1.0
        for param in parts[1:]:
            text = param.strip().lower()
            if text.startswith("q="):
                try:
                    quality = float(text[2:])
                except ValueError:
                    quality = 0.0
        if quality > 0:
            return True
    return False


def is_compressible_type(content_type: str) -> bool:
    base = str(content_type or "").split(";", 1)[0].strip().lower()
    return base.startswith("text/") or base in GZIP_CONTENT_TYPES


def token_path(root: Path) -> Path:
    return root / "state" / "web_token.txt"


def ensure_token(root: Path) -> str:
    path = token_path(root)
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        token = ""
    if token:
        return token
    token = secrets.token_urlsafe(24)
    atomic_write_text(path, token + "\n")
    return token


def studio_status(probe: bool = True) -> dict[str, Any]:
    """Note Studio 连接状态：外部插件，仅探测本机服务，不读取其数据。"""
    payload = probe_studio() if probe else None
    return {
        "name": "Note Studio",
        "service": "note-studio",
        "ready": bool(payload) if probe else None,
        "status": ("connected" if payload else "offline") if probe else "unknown",
        "url": studio_url() if payload else "",
    }


def chat_message_id(value: Any) -> str:
    """规范化客户端消息 ID；不合法返回空串（按旧无缓存请求处理）。"""
    text = str(value or "").strip()
    return text if CHAT_MESSAGE_ID_RE.match(text) else ""


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, data_dir: Path, token: str = "",
                 require_token: bool = False,
                 plugins_dir: Path | None = None,
                 token_source: str = "explicit",
                 mail_hook: Any = None) -> None:
        super().__init__(address, WebHandler)
        self.data_dir = Path(data_dir)
        self.plugins_dir = (Path(plugins_dir) if plugins_dir
                            else plugins_root())
        self.token = token
        self.require_token = require_token
        self.token_source = token_source
        self.mail_hook = mail_hook
        self.token_file = self.data_dir / "state" / "web_token.txt"
        try:
            self.token_mtime = self.token_file.stat().st_mtime_ns
        except OSError:
            self.token_mtime = 0
        self.token_rotation = load_rotation_state(self.data_dir)
        self.auth_limiter = AuthRateLimiter()
        self.daemon_heartbeats_file = resolve_heartbeat_file(self.data_dir)
        self.weakness_summary_file = resolve_weakness_summary_file(self.data_dir)
        self._idem_lock = threading.Lock()
        self._idem_cache: dict[tuple[str, str], tuple[float, int, dict]] = {}
        # /api/chat 短期结果缓存：按 (session, message_id) 索引，支持断线后拉回。
        self._chat_lock = threading.Lock()
        self._chat_results: dict[tuple[str, str], dict[str, Any]] = {}

    def _prune_chat_results_locked(self) -> None:
        cutoff = time.time() - CHAT_RESULT_TTL_SEC
        stale = [key for key, value in self._chat_results.items()
                 if float(value.get("updated_at") or 0) < cutoff]
        for key in stale:
            self._chat_results.pop(key, None)

    def chat_result_get(self, session: str, message_id: str
                        ) -> dict[str, Any] | None:
        with self._chat_lock:
            self._prune_chat_results_locked()
            entry = self._chat_results.get((str(session), str(message_id)))
            return copy.deepcopy(entry) if entry is not None else None

    def chat_result_begin(self, session: str, message_id: str
                          ) -> tuple[bool, dict[str, Any] | None]:
        """登记 pending；已有同 ID 记录时返回 (False, 已有快照)。"""
        key = (str(session), str(message_id))
        now = time.time()
        with self._chat_lock:
            self._prune_chat_results_locked()
            existing = self._chat_results.get(key)
            if existing is not None:
                return False, copy.deepcopy(existing)
            self._chat_results[key] = {
                "state": "pending", "created_at": now, "updated_at": now,
                "payload": None, "error": None,
            }
            return True, None

    def chat_result_finish(self, session: str, message_id: str, *,
                           payload: dict[str, Any] | None = None,
                           error: dict[str, Any] | str | None = None) -> None:
        key = (str(session), str(message_id))
        now = time.time()
        with self._chat_lock:
            self._prune_chat_results_locked()
            if key not in self._chat_results and len(self._chat_results) >= CHAT_RESULT_MAX_ENTRIES:
                # 超限时优先淘汰最旧的终态记录，尽量保留正在运行的 pending。
                candidates = [k for k, v in self._chat_results.items()
                              if v.get("state") != "pending"]
                if not candidates:
                    candidates = list(self._chat_results)
                oldest = min(candidates, key=lambda item: float(
                    self._chat_results[item].get("updated_at") or 0))
                self._chat_results.pop(oldest, None)
            state = "error" if error is not None else "done"
            entry = self._chat_results.get(key)
            if entry is None:
                entry = {"created_at": now}
                self._chat_results[key] = entry
            entry.update({
                "state": state,
                "updated_at": now,
                "payload": copy.deepcopy(payload) if payload is not None else None,
                "error": copy.deepcopy(error) if error is not None else None,
            })

    def _prune_idempotency_locked(self) -> None:
        cutoff = time.time() - IDEMPOTENCY_TTL_SEC
        stale = [key for key, value in self._idem_cache.items()
                 if value[0] < cutoff]
        for key in stale:
            self._idem_cache.pop(key, None)

    def idempotency_lookup(self, path: str, key: str):
        with self._idem_lock:
            self._prune_idempotency_locked()
            hit = self._idem_cache.get((path, key))
            if hit is None:
                return None
            return hit[1], hit[2]

    def idempotency_store(self, path: str, key: str, status: int,
                          payload: dict[str, Any]) -> None:
        with self._idem_lock:
            self._prune_idempotency_locked()
            if len(self._idem_cache) >= IDEMPOTENCY_MAX_ENTRIES:
                oldest = min(self._idem_cache,
                             key=lambda item: self._idem_cache[item][0])
                self._idem_cache.pop(oldest, None)
            self._idem_cache[(path, key)] = (
                time.time(), int(status), copy.deepcopy(payload))

    def registry(self) -> PluginRegistry:
        return PluginRegistry(self.data_dir, plugins_dir=self.plugins_dir)

    def asset_version(self) -> str:
        return compute_asset_version(self.plugins_dir)

    def refresh_token(self) -> None:
        """Token / 轮换宽限文件被插件改写后热更新（显式 --token 不受影响）。"""
        if self.token_source != "file":
            return
        try:
            token = self.token_file.read_text(encoding="utf-8").strip()
        except OSError:
            token = ""
        if token:
            self.token = token
            try:
                self.token_mtime = self.token_file.stat().st_mtime_ns
            except OSError:
                pass
        self.token_rotation = load_rotation_state(self.data_dir)


class WebHandler(BaseHTTPRequestHandler):
    server_version = "FolioForge-Web/1.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    # ------------------------------------------------------------ 基础响应 ----
    def _send(self, body: bytes, *, status: int = 200,
              content_type: str = "application/json; charset=utf-8",
              extra_headers: dict[str, str] | None = None) -> None:
        headers = dict(extra_headers or {})
        for key, value in (getattr(self, "_auth_headers", None) or {}).items():
            headers.setdefault(str(key), str(value))
        existing_encoding = any(
            str(key).lower() == "content-encoding" and str(value).strip()
            for key, value in headers.items())
        payload = body
        if (not existing_encoding and status not in (204, 304)
                and self.command != "HEAD"
                and len(body) > GZIP_MIN_BYTES
                and is_compressible_type(content_type)
                and accepts_gzip(self.headers.get("Accept-Encoding", ""))):
            payload = gzip.compress(body, compresslevel=6)
            headers["Content-Encoding"] = "gzip"
            vary_key = next((key for key in headers
                             if str(key).lower() == "vary"), "Vary")
            vary_value = str(headers.get(vary_key) or "")
            if "accept-encoding" not in vary_value.lower():
                headers[vary_key] = (vary_value + ", Accept-Encoding").lstrip(", ") \
                    if vary_value else "Accept-Encoding"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in headers.items():
            if str(key).lower() == "content-length":
                continue
            self.send_header(str(key), str(value))
        self.end_headers()
        self.wfile.write(payload)

    def _cors_headers(self) -> dict[str, str]:
        origin = (self.headers.get("Origin") or "").strip()
        path = urlsplit(getattr(self, "path", "") or "").path
        if not origin or not path.startswith("/api/"):
            return {}
        return {
            "Access-Control-Allow-Origin": origin,
            "Vary": "Origin",
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers":
                "Authorization, Content-Type, X-Web-Token, Idempotency-Key",
            "Access-Control-Expose-Headers":
                "Idempotency-Replayed, Retry-After, "
                "X-Token-Grace-Active, X-Token-Grace-Until",
        }

    def _json(self, payload: dict[str, Any], status: int = 200,
              extra_headers: dict[str, str] | None = None) -> None:
        if getattr(self, "_idem_active", None):
            idem_path, idem_key = self._idem_active
            self._idem_active = None
            if idem_key and status < 500 and status != 429:
                try:
                    self.server.idempotency_store(
                        idem_path, idem_key, status, payload)
                except Exception:  # noqa: BLE001 - 幂等缓存失败不影响响应
                    pass
        headers = self._cors_headers()
        headers.update(extra_headers or {})
        try:
            if urlsplit(self.path or "").path == BRIDGE_PING_PATH:
                for key, value in CORS_PING_HEADERS.items():
                    headers.setdefault(key, value)
        except Exception:  # noqa: BLE001
            pass
        self._send(json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   status=status, extra_headers=headers)

    def _workspace(self, semester: str = "") -> Workspace:
        return Workspace.open(self.server.data_dir,
                              semester=semester or None)

    def _registry(self) -> PluginRegistry:
        return self.server.registry()

    def _live_weakness_provider(self):
        """已启用 study_pack 的实时薄弱点路由处理器；未启用返回 None。"""
        try:
            route = self._registry().find_route_entry(
                "GET", "/api/study/weakness_summary")
        except Exception:  # noqa: BLE001 - 插件注册表异常回退静态快照
            return None
        if not route:
            return None
        handler = route.get("handler")
        if not callable(handler):
            return None

        def provider(workspace, now=None):
            return handler(workspace, None, {})

        return provider

    @staticmethod
    def _chat_session(client_id: Any) -> str:
        value = str(client_id or "").strip()
        if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
            return "web:" + value
        return "web"

    def _is_local_request(self) -> bool:
        """回环客户端且未经过反向代理；用于 local_only 插件路由。"""
        host = self.client_address[0] if self.client_address else ""
        if host.lower().startswith("::ffff:"):
            host = host[7:]
        if not is_local_host(host):
            return False
        for name in ("Forwarded", "X-Forwarded-For", "X-Real-IP",
                     "X-Forwarded-Host", "X-Forwarded-Proto",
                     "CF-Connecting-IP", "CF-Ray", "CF-Visitor",
                     "True-Client-IP", "X-Original-Forwarded-For"):
            if (self.headers.get(name) or "").strip():
                return False
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            try:
                origin_host = urlsplit(origin).netloc.lower()
            except ValueError:
                return False
            host = (self.headers.get("Host") or "").strip().lower()
            if origin_host != host:
                return False
        return True

    def _plugins_payload(self, probe: bool = True) -> dict[str, Any]:
        payload = self._registry().describe()
        payload["ok"] = True
        payload["studio"] = studio_status(probe)
        payload["local"] = self._is_local_request()
        return payload

    @staticmethod
    def _gateway_base() -> str:
        return (os.environ.get("STUDY_GATEWAY_URL")
                or "http://localhost:8766").rstrip("/")

    def _gateway_token(self) -> str:
        path = self.server.data_dir / "state" / "gateway_token.txt"
        try:
            token = path.read_text(encoding="utf-8").strip()
        except OSError:
            token = ""
        if token:
            return token
        try:
            payload = json.loads(
                (self.server.data_dir / "workspace.json").read_text(
                    encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            return ""
        gateway = payload.get("gateway") if isinstance(payload, dict) else None
        return str((gateway or {}).get("token") or "").strip() \
            if isinstance(gateway, dict) else ""

    def _proxy_gateway(self, parsed, payload: dict[str, Any] | None,
                       *, local_only: bool = True) -> None:
        """8765 内部转发到 8766：管理接口仅限本机，gateway_only 插件接口可服务已鉴权多端。"""
        if local_only and not self._is_local_request():
            self._json({"ok": False,
                        "error": {"code": "local_only",
                                  "message": "该接口仅限本机访问"}},
                       status=403)
            return
        url = self._gateway_base() + parsed.path
        if parsed.query:
            url += "?" + parsed.query
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        token = self._gateway_token()
        if token:
            headers["Authorization"] = "Bearer " + token
            headers["X-Gateway-Token"] = token
        request = urllib.request.Request(
            url, data=data, headers=headers,
            method="POST" if payload is not None else "GET")
        try:
            with urllib.request.urlopen(request, timeout=150.0) as response:
                body = response.read()
                self._send(
                    body, status=response.status,
                    content_type=response.headers.get(
                        "Content-Type", "application/json; charset=utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read()
            self._send(
                body, status=exc.code,
                content_type=exc.headers.get(
                    "Content-Type", "application/json; charset=utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            self._json({"ok": False,
                        "error": {"code": "gateway_unreachable",
                                  "message": f"网关不可用：{exc}"}},
                       status=503)

    # ---------------------------------------------------------------- 鉴权 ----
    def _supplied_token(self, parsed) -> tuple[str, bool]:
        header = self.headers.get("Authorization") or ""
        if header.lower().startswith("bearer "):
            return header[7:].strip(), False
        header = (self.headers.get("X-Web-Token") or "").strip()
        if header:
            return header, False
        query = parse_qs(parsed.query or "")
        token = (query.get("token") or [""])[0].strip()
        if token:
            return token, True
        cookie = self.headers.get("Cookie") or ""
        for part in cookie.split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE_NAME:
                return value.strip(), False
        return "", False

    def _auth_source(self) -> tuple[str, bool]:
        peer = self.client_address[0] if self.client_address else ""
        return resolve_auth_source(peer, self.headers)

    def _authorize(self, parsed) -> dict[str, Any]:
        """返回鉴权结果：allowed / via_query / limited / retry_after 等。"""
        self._auth_headers = {}
        if not self.server.require_token:
            return {"allowed": True, "via_query": False}
        self.server.refresh_token()
        if self._is_local_request():
            supplied, via_query = self._supplied_token(parsed)
            if via_query and self.server.token and supplied and \
                    secrets.compare_digest(supplied, self.server.token):
                return {"allowed": True, "via_query": True}
            return {"allowed": True, "via_query": False}
        source, exempt = self._auth_source()
        limiter = self.server.auth_limiter
        if not exempt:
            remaining = limiter.retry_after(source)
            if remaining > 0:
                return {"allowed": False, "via_query": False,
                        "limited": True, "retry_after": remaining,
                        "source": source, "exempt": False}
        supplied, via_query = self._supplied_token(parsed)
        token = self.server.token
        if supplied and token and secrets.compare_digest(supplied, token):
            if not exempt:
                limiter.record_success(source)
            return {"allowed": True, "via_query": via_query,
                    "source": source, "exempt": exempt}
        rotation = getattr(self.server, "token_rotation", None) or {}
        if supplied and self.server.token_source == "file" and \
                is_previous_token_valid(rotation, supplied):
            if not exempt:
                limiter.record_success(source)
            until = str(rotation.get("grace_until_at") or "")
            self._auth_headers = {"X-Token-Grace-Active": "1"}
            if until:
                self._auth_headers["X-Token-Grace-Until"] = until
            return {"allowed": True, "via_query": via_query, "grace": True,
                    "grace_until": until, "source": source, "exempt": exempt}
        if supplied and not exempt:
            # 公共 GET 路由（如日历订阅源）自带独立 Token 校验，其 ?token=
            # 不应当作宿主访问密钥失败计数，避免误锁正常订阅刷新。
            public_get_query = False
            if via_query:
                try:
                    entry = self._registry().find_route_entry(
                        "GET", parsed.path)
                    public_get_query = bool(entry and entry.get("public"))
                except Exception:  # noqa: BLE001 - 注册表异常不阻断限流
                    public_get_query = False
            if not public_get_query:
                retry_after = limiter.record_failure(source)
                if retry_after > 0:
                    return {"allowed": False, "via_query": False,
                            "limited": True, "retry_after": retry_after,
                            "source": source, "exempt": False,
                            "lock_triggered": True}
        return {"allowed": False, "via_query": False,
                "source": source, "exempt": exempt}

    def _authorized(self, parsed) -> tuple[bool, bool]:
        result = self._authorize(parsed)
        return bool(result.get("allowed")), bool(result.get("via_query"))

    def _reject_auth(self, result: dict[str, Any]) -> None:
        if result.get("limited"):
            retry_after = max(1, int(result.get("retry_after") or 1))
            self._json({
                "ok": False,
                "error": {
                    "code": "rate_limited",
                    "message": "访问密钥校验失败次数过多，已临时锁定，请稍后重试",
                    "retry_after": retry_after,
                },
            }, status=429,
                extra_headers={"Retry-After": str(retry_after)})
            return
        self._json({"ok": False,
                    "error": {"code": "unauthorized",
                              "message": "需要 Web Token（?token= 或 "
                                         "Authorization: Bearer）"}},
                   status=401)

    def _cookie_header(self) -> dict[str, str]:
        if not self.server.require_token or not self.server.token:
            return {}
        return {"Set-Cookie": f"{COOKIE_NAME}={self.server.token}; "
                              "Path=/; Max-Age=2592000; HttpOnly; "
                              "SameSite=Strict"}

    def _host_header_is_local(self) -> bool:
        host = (self.headers.get("Host") or "").strip()
        if not host:
            return False
        hostname = (urlsplit("//" + host).hostname or "").strip().lower()
        if hostname == "localhost":
            return True
        try:
            return ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            return False

    def _handle_local_bootstrap(self) -> None:
        """仅本机回环同源：下发当前有效 Web Token 供桌面端自动登录。"""
        if not self._is_local_request() or not self._host_header_is_local():
            self._json({"ok": False,
                        "error": {"code": "local_only",
                                  "message": "仅限本机回环访问"}}, status=403)
            return
        self.server.refresh_token()
        token = str(self.server.token or "")
        headers = self._cookie_header() if (self.server.require_token and token) else {}
        self._json({
            "ok": True,
            "local": True,
            "require_token": bool(self.server.require_token),
            "token": token,
            "token_source": str(self.server.token_source or ""),
        }, extra_headers=headers)

    # ------------------------------------------------------------ GET 路由 ----
    def do_GET(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == LOCAL_BOOTSTRAP_PATH:
            self._handle_local_bootstrap()
            return
        if path == "/favicon.ico":
            self._send(b"", status=204, content_type="image/x-icon")
            return
        auth = self._authorize(parsed)
        allowed = bool(auth.get("allowed"))
        via_query = bool(auth.get("via_query"))
        public_route = None
        if not allowed:
            if auth.get("limited"):
                self._reject_auth(auth)
                return
            # 插件可声明 public 路由（由插件自行校验访问令牌），如日历订阅源。
            public_route = self._registry().find_route_entry("GET", path)
            if public_route is None or not public_route.get("public"):
                self._reject_auth(auth)
                return
        headers = self._cookie_header() if via_query else None
        if path in ("/mock", "/mock/"):
            mock_boot = ("<script>try{if(!location.hash)"
                         "location.hash='#exam';}catch(e){}</script>")
            html = PAGE.replace("<head>", "<head>" + mock_boot, 1).replace(
                "__FOLIO_ASSET_V__", self.server.asset_version())
            self._send(html.encode("utf-8"),
                       content_type="text/html; charset=utf-8",
                       extra_headers=headers)
            return
        if path in ("/", "/index.html"):
            html = PAGE.replace("__FOLIO_ASSET_V__", self.server.asset_version())
            self._send(html.encode("utf-8"),
                       content_type="text/html; charset=utf-8",
                       extra_headers=headers)
            return
        if path == "/assets/bridge-router.js":
            if not BRIDGE_ROUTER_ASSET.is_file():
                self._json({"ok": False, "error": "Not Found"}, status=404)
                return
            self._send(BRIDGE_ROUTER_ASSET.read_bytes(),
                       content_type="application/javascript; charset=utf-8")
            return
        if path.startswith("/assets/katex/"):
            self._serve_asset(path[len("/assets/katex/"):], ASSET_ROOT)
            return
        if path.startswith("/assets/styles/"):
            self._serve_asset(path[len("/assets/styles/"):],
                              WEB_ASSETS_ROOT / "styles",
                              allowed_suffixes=WEB_STATIC_SUFFIXES)
            return
        if path.startswith("/assets/app/"):
            self._serve_asset(path[len("/assets/app/"):],
                              WEB_ASSETS_ROOT / "app",
                              allowed_suffixes=WEB_STATIC_SUFFIXES)
            return
        if path.startswith("/plugin-assets/"):
            self._serve_plugin_asset(path[len("/plugin-assets/"):])
            return
        if path == PREFLIGHT_PATH:
            self._proxy_gateway(parsed, None)
            return
        gateway_route = None
        if path.startswith("/api/"):
            gateway_route = self._registry().find_route_entry("GET", path)
        if gateway_route is not None and gateway_route.get("gateway_only"):
            # 上游抓取/缓存只在 8766 网关进程执行；8765 只做已鉴权转发，
            # 手机 / Tailscale 只需访问 8765。
            self._proxy_gateway(parsed, None, local_only=False)
            return
        if path == "/api/health":
            registry = self._registry()
            workspace = Workspace.open(self.server.data_dir)
            llm = load_llm_config(workspace)
            self._json({"ok": True, "service": "folioforge-web",
                        "require_token": self.server.require_token,
                        "asset_version": self.server.asset_version(),
                        "tabs": 3 + len(registry.nav_tabs()),
                        "llm_enabled": bool(llm.get("enabled")),
                        "llm_mode": llm.get("mode") or "",
                        "assistant_tools": data.assistant_tools(
                            workspace, registry),
                        "local": self._is_local_request(),
                        "ddl_submit": data.submit_webhook_configured(
                            workspace.root),
                        "semester": {
                            "id": workspace.semester_id,
                            "active": workspace.active_semester,
                            "teaching_week": workspace.teaching_week(),
                        },
                        "plugins": {
                            "enabled": [manifest.plugin_id
                                        for manifest in
                                        registry.enabled_manifests()],
                        }})
            return
        if path in DAEMON_HEARTBEATS_PATHS:
            try:
                payload = build_heartbeat_payload(
                    self.server.daemon_heartbeats_file)
            except Exception as exc:  # noqa: BLE001 - 看板只读降级，不拖垮宿主
                payload = {
                    "ok": True, "available": False, "source": "invalid",
                    "generated_at": "", "updated_at": "",
                    "expected": [], "summary": {
                        "total": 0, "healthy": 0, "stale": 0, "error": 0},
                    "daemons": [],
                    "message": "后台守护心跳暂不可读：%s" % type(exc).__name__,
                }
            self._json(payload)
            return
        if path in STUDY_WEAKNESS_PATHS:
            try:
                live_provider = self._live_weakness_provider()
                workspace = self._workspace() \
                    if live_provider is not None else None
                payload = build_weakness_payload(
                    self.server.weakness_summary_file,
                    workspace=workspace,
                    live_provider=live_provider)
            except Exception as exc:  # noqa: BLE001 - 只读降级，不拖垮宿主
                payload = {
                    "ok": True, "available": False, "source": "invalid",
                    "generated_at": "", "updated_at": "",
                    "summary": {"subjects": 0, "weak_points": 0},
                    "subjects": [],
                    "message": "考前薄弱点快照暂不可读：%s" % type(exc).__name__,
                }
            self._json(payload)
            return
        if path == "/api/llm/config":
            workspace = Workspace.open(self.server.data_dir)
            config = load_llm_config(workspace)
            self._json({"ok": True, "llm": mask_llm_config(config),
                        "enabled": bool(config.get("enabled"))})
            return
        if path == "/api/ui_prefs":
            workspace = Workspace.open(self.server.data_dir)
            self._json({"ok": True, "prefs": data.get_ui_prefs(workspace)})
            return
        query = parse_qs(parsed.query or "")
        if path == "/api/semesters":
            workspace = Workspace.open(self.server.data_dir)
            self._json(data.semesters_view(workspace))
            return
        if path == "/api/search":
            workspace = Workspace.open(self.server.data_dir)
            q = (query.get("q") or [""])[0]
            limit_text = (query.get("limit") or [""])[0]
            try:
                limit = int(limit_text) if limit_text else 40
            except ValueError:
                limit = 40
            self._json(data.search_all(workspace, q, limit=limit))
            return
        if path == "/api/triage":
            workspace = self._workspace(
                (query.get("semester") or [""])[0].strip())
            self._json(data.triage_view(workspace))
            return
        if path == "/api/v1/health":
            workspace = self._workspace()
            registry = self._registry()
            self._json(collect_health(workspace, registry))
            return
        if path == WEB_PUSH_KEY_PATH:
            target = self.server.data_dir / WEB_PUSH_VAPID_FILE
            public_key = ""
            try:
                payload = json.loads(target.read_text(encoding="utf-8-sig"))
                if isinstance(payload, dict):
                    public_key = str(payload.get("public_key") or "").strip()
            except (OSError, json.JSONDecodeError):
                public_key = ""
            self._json({"ok": True, "key": public_key,
                        "configured": bool(public_key)})
            return
        if path == "/api/plugins":
            probe = (query.get("probe") or ["1"])[0] != "0"
            self._json(self._plugins_payload(probe=probe))
            return
        if path == "/api/v1/plugins/catalog":
            try:
                self._json(plugin_api.catalog_payload(
                    self.server.data_dir, self.server.plugins_dir))
            except Exception as exc:  # noqa: BLE001 - 目录清单不可用时友好报错
                self._json({"ok": False,
                            "error": {"code": "catalog_failed",
                                      "message": str(exc)}}, status=400)
            return
        if path == "/api/v1/setup/status":
            self._json(plugin_api.setup_status_payload(
                self.server.data_dir, self.server.plugins_dir))
            return
        try:
            semester = (query.get("semester") or [""])[0].strip()
            workspace = self._workspace(semester)
            if path == "/api/spaces":
                slug = (query.get("space") or query.get("course") or [""])[0]
                include_archived = str(
                    (query.get("include_archived") or [""])[0]
                ).strip().lower() in ("1", "true", "yes")
                read_ws = Workspace.open(
                    self.server.data_dir, semester=semester,
                    include_archived=True) if include_archived else workspace
                self._json(data.spaces_view(read_ws, self._registry(), slug))
            elif path == "/api/materials":
                course = (query.get("course") or [""])[0]
                self._json(data.materials_view(workspace, course))
            elif path == "/api/file":
                resolved = data.resolve_material(
                    workspace,
                    (query.get("course") or [""])[0],
                    (query.get("root") or ["materials"])[0],
                    (query.get("path") or [""])[0],
                    (query.get("source") or [""])[0])
                self._serve_file(resolved["path"], resolved["suffix"])
            elif path == "/api/overview":
                include_archived = str(
                    (query.get("include_archived") or [""])[0]
                ).strip().lower() in ("1", "true", "yes")
                read_ws = Workspace.open(
                    self.server.data_dir, semester=semester,
                    include_archived=True) if include_archived else workspace
                self._json(data.overview(read_ws, self._registry()))
            elif path == "/api/today":
                spaces_payload = data.spaces_view(workspace, None)
                self._json({
                    "ok": True,
                    "overview": data.overview(
                        workspace, self._registry(),
                        _spaces_payload=spaces_payload),
                    "affairs": data.affairs_view(
                        workspace, _spaces_payload=spaces_payload),
                    "timetable": view_payload(
                        workspace.root, workspace.semester_id,
                        workspace.semester_start_date(workspace.semester_id)),
                })
            elif path == "/api/affairs":
                self._json(data.affairs_view(workspace))
            elif path == "/api/timetable":
                self._json(view_payload(
                    workspace.root, workspace.semester_id,
                    workspace.semester_start_date(workspace.semester_id)))
            elif path == "/api/lecture":
                course = (query.get("course") or [""])[0]
                stem = (query.get("stem") or [""])[0]
                self._json(data.lecture_view(workspace, course, stem))
            elif path == "/api/lecture/transcript":
                course = (query.get("course") or [""])[0]
                stem = (query.get("stem") or [""])[0]
                status_code, payload = data.lecture_transcript_view(
                    workspace, course, stem)
                self._json(payload, status=status_code)
            elif path == "/api/calendar.ics":
                self._send(data.calendar_text(workspace).encode("utf-8"),
                           content_type="text/calendar; charset=utf-8",
                           extra_headers={
                               "Content-Disposition":
                                   "inline; filename*=UTF-8''calendar.ics"})
            elif path.startswith(assistant_ops.ASSISTANT_ATTACHMENT_PREFIX) \
                    and path.endswith("/preview"):
                ident = path[len(assistant_ops.ASSISTANT_ATTACHMENT_PREFIX):
                             -len("/preview")].strip("/")
                target = assistant_ops.attachment_file(
                    self.server.data_dir, ident)
                if target is None:
                    self._json({"ok": False,
                                "error": {"code": "attachment_missing",
                                          "message": "附件不存在"}},
                               status=404)
                    return
                meta = assistant_ops.get_attachment(
                    self.server.data_dir, ident) or {}
                self._send(target.read_bytes(),
                           content_type=meta.get("mime")
                           or "application/octet-stream",
                           extra_headers={
                               "Content-Disposition":
                                   "inline; filename*=UTF-8''"
                                   + assistant_ops.quote(
                                       meta.get("name") or ident)})
            elif path == "/api/chat/status":
                message_id = chat_message_id(
                    (query.get("message_id") or [""])[0])
                if not message_id:
                    self._json({"ok": False, "error": {
                        "code": "bad_request",
                        "message": "缺少合法的 message_id"}}, status=400)
                    return
                session = self._chat_session(
                    (query.get("client_id") or [""])[0])
                snapshot = self.server.chat_result_get(session, message_id)
                if snapshot is None:
                    self._json({"ok": True, "status": "missing",
                                "message_id": message_id, "session": session})
                    return
                state = str(snapshot.get("state") or "pending")
                if state == "done":
                    result = copy.deepcopy(snapshot.get("payload") or {})
                    result["message_id"] = message_id
                    result["replayed"] = True
                    self._json({"ok": True, "status": "done",
                                "message_id": message_id, "session": session,
                                "result": result})
                elif state == "error":
                    self._json({"ok": True, "status": "error",
                                "message_id": message_id, "session": session,
                                "error": snapshot.get("error") or {
                                    "code": "chat_failed",
                                    "message": "对话处理失败"}})
                else:
                    self._json({"ok": True, "status": "pending",
                                "pending": True, "message_id": message_id,
                                "session": session})
            elif path == "/api/chat":
                client_id = (query.get("client_id") or [""])[0]
                session = self._chat_session(client_id)
                active_draft = assistant_ops.get_active_draft(
                    workspace.root, self.server.mail_hook, session)
                self._json({"ok": True,
                            "messages": data.load_chat(
                                workspace.root, session),
                            "session": session,
                            "mail_draft": active_draft})
            else:
                route = public_route or self._registry().find_route_entry(
                    "GET", path)
                if route is None:
                    self._json({"ok": False, "error": "Not Found"}, status=404)
                else:
                    media_query = dict(query)
                    for key, value in (route.get("params") or {}).items():
                        media_query[key] = [value]
                    if path == "/sw.js":
                        media_query["_asset_version"] = [
                            self.server.asset_version()]
                    if route.get("local_only") and not self._is_local_request():
                        self._json({"ok": False,
                                    "error": {"code": "local_only",
                                              "message":
                                                  "该接口仅限本机访问"}},
                                   status=403)
                        return
                    if route.get("stream") == "sse":
                        self._stream_sse(route, workspace, media_query)
                        return
                    result = route["handler"](workspace, None, media_query)
                    if route.get("raw"):
                        self._send_raw(result)
                    else:
                        self._json(result)
        except (WorkspaceError, ContractError, data.WebError, RegistryError,
                RuntimeError, ValueError, OSError) as exc:
            self._json({"ok": False,
                        "error": {"code": "request_failed",
                                  "message": str(exc)}}, status=400)
        except Exception as exc:  # noqa: BLE001 - 页面/API 不崩溃
            self._json({"ok": False,
                        "error": {"code": "internal_error",
                                  "message": f"{type(exc).__name__}: {exc}"}},
                       status=500)

    def _save_web_push_subscription(self, payload: dict[str, Any]) -> dict[str, Any]:
        subscription = payload.get("subscription") if isinstance(
            payload, dict) else None
        if not isinstance(subscription, dict):
            raise data.WebError("缺少 subscription 对象")
        endpoint = str(subscription.get("endpoint") or "").strip()
        if not re.match(r"^https?://", endpoint, re.I):
            raise data.WebError("subscription.endpoint 必须是 http(s) URL")
        keys = subscription.get("keys") if isinstance(
            subscription.get("keys"), dict) else {}
        p256dh = str(keys.get("p256dh") or "").strip()
        auth = str(keys.get("auth") or "").strip()
        if not p256dh or not auth:
            raise data.WebError("subscription.keys 缺少 p256dh / auth")
        target = self.server.data_dir / WEB_PUSH_SUBSCRIPTIONS_FILE
        rows: list[dict[str, Any]] = []
        try:
            existing = json.loads(target.read_text(encoding="utf-8-sig"))
            raw_rows = existing.get("subscriptions") if isinstance(
                existing, dict) else existing
            if isinstance(raw_rows, list):
                rows = [row for row in raw_rows
                        if isinstance(row, dict) and row.get("endpoint")]
        except (OSError, json.JSONDecodeError):
            rows = []
        rows = [row for row in rows if str(row.get("endpoint")) != endpoint]
        import hashlib
        device_id = str(payload.get("device_id") or hashlib.sha256(
            endpoint.encode("utf-8")).hexdigest()[:12])
        rows.append({
            "endpoint": endpoint,
            "keys": {"p256dh": p256dh, "auth": auth},
            "expirationTime": subscription.get("expirationTime"),
            "device_id": device_id[:64],
            "user_agent": str(self.headers.get("User-Agent") or "")[:200],
            "added_at": datetime.now().astimezone().isoformat(
                timespec="seconds"),
        })
        rows = rows[-WEB_PUSH_MAX_SUBSCRIPTIONS:]
        try:
            atomic_write_json(target, {
                "schema_version": "1.0", "subscriptions": rows})
        except OSError as exc:
            raise data.WebError(f"订阅保存失败：{exc}") from exc
        return {"ok": True, "count": len(rows), "device_id": device_id[:64]}

    def _stream_sse(self, route: dict[str, Any], workspace: Workspace,
                    query: dict[str, Any]) -> None:
        """插件声明 ``stream: "sse"`` 时，处理器返回 SSE 文本迭代器。"""
        try:
            chunks = route["handler"](workspace, None, query)
        except (ValueError, OSError, RuntimeError) as exc:
            self._json({"ok": False,
                        "error": {"code": "stream_failed",
                                  "message": str(exc)}}, status=400)
            return
        if not hasattr(chunks, "__iter__"):
            self._json({"ok": False,
                        "error": {"code": "plugin_bad_response",
                                  "message": "SSE 处理器必须返回可迭代对象"}},
                       status=500)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        cors = self._cors_headers()
        if not cors.get("Access-Control-Allow-Origin"):
            cors["Access-Control-Allow-Origin"] = "*"
        for key, value in cors.items():
            self.send_header(key, value)
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            for chunk in chunks:
                if isinstance(chunk, bytes):
                    data = chunk
                else:
                    data = str(chunk).encode("utf-8")
                self.wfile.write(data)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.close_connection = True

    def _send_raw(self, spec: dict[str, Any]) -> None:
        """插件 raw 响应：``{body, content_type, status?, headers?}``。"""
        if not isinstance(spec, dict) or "body" not in spec:
            self._json({"ok": False,
                        "error": {"code": "plugin_bad_response",
                                  "message": "raw 处理器必须返回 body"}},
                       status=500)
            return
        raw_body = spec.get("body")
        if isinstance(raw_body, (bytes, bytearray)):
            body = bytes(raw_body)
        else:
            body = str(raw_body or "").encode("utf-8")
        headers = spec.get("headers")
        self._send(body, status=int(spec.get("status") or 200),
                   content_type=str(spec.get("content_type")
                                    or "text/plain; charset=utf-8"),
                   extra_headers=dict(headers)
                   if isinstance(headers, dict) else None)

    def _serve_asset(self, relative: str, base_root: Path,
                     *, allowed_suffixes: set[str] | None = None) -> None:
        base = base_root.resolve()
        try:
            target = (base / relative).resolve()
            target.relative_to(base)
        except (ValueError, OSError):
            self._json({"ok": False, "error": "Not Found"}, status=404)
            return
        if not target.is_file():
            self._json({"ok": False, "error": "Not Found"}, status=404)
            return
        if allowed_suffixes is not None and \
                target.suffix.lower() not in allowed_suffixes:
            self._json({"ok": False, "error": "Not Found"}, status=404)
            return
        content_type = CONTENT_TYPES.get(target.suffix.lower(),
                                         "application/octet-stream")
        self._send(target.read_bytes(), content_type=content_type)

    def _serve_plugin_asset(self, relative: str) -> None:
        plugin_id, _, rest = relative.partition("/")
        if not PLUGIN_ASSET_ID_RE.match(plugin_id) or not rest:
            self._json({"ok": False, "error": "Not Found"}, status=404)
            return
        base = (self.server.plugins_dir / plugin_id).resolve()
        if not base.is_dir() and \
                official_bundles_active(self.server.plugins_dir):
            base = (OFFICIAL_BUNDLES_DIR / plugin_id).resolve()
        if not base.is_dir():
            self._json({"ok": False, "error": "Not Found"}, status=404)
            return
        try:
            target = (base / rest).resolve()
            target.relative_to(base)
        except (ValueError, OSError):
            self._json({"ok": False, "error": "Not Found"}, status=404)
            return
        if not target.is_file() or \
                target.suffix.lower() not in PLUGIN_ASSET_SUFFIXES:
            self._json({"ok": False, "error": "Not Found"}, status=404)
            return
        self._serve_asset(rest, base)

    def _serve_file(self, target: Path, suffix: str) -> None:
        """内嵌预览：PDF/图片/文本 inline，并支持单段 Range 以便阅读器跳页。"""
        if suffix in (".html", ".htm"):
            raw_html = target.read_text(encoding="utf-8-sig", errors="replace")
            # 响应期把任何残留的本地 file:///.../web/assets/katex/ 重写为同源 /assets/katex/
            rewritten = re.sub(
                r"file://[^\s\"'<>]*?/web/assets/katex/",
                "/assets/katex/",
                raw_html,
            )
            payload_bytes = rewritten.encode("utf-8")
            headers = {
                "Cache-Control": "no-store",
                "Content-Disposition": "inline; filename*=UTF-8''%s"
                                       % quote(target.name, safe=""),
                "Content-Security-Policy": (
                    "default-src 'self' 'unsafe-inline' data:; "
                    "object-src 'none'; form-action 'none'; "
                    "base-uri 'none'; frame-ancestors 'self'"
                ),
                "X-Content-Type-Options": "nosniff",
            }
            self._send(payload_bytes,
                       content_type=CONTENT_TYPES.get(
                           suffix, "text/html; charset=utf-8"),
                       extra_headers=headers)
            return
        size = target.stat().st_size
        headers = {
            "Content-Type": CONTENT_TYPES.get(suffix,
                                              "application/octet-stream"),
            "Cache-Control": "no-store",
            "Accept-Ranges": "bytes",
            "Content-Disposition": "inline; filename*=UTF-8''%s"
                                   % quote(target.name, safe=""),
        }
        start = None
        end = None
        header = (self.headers.get("Range") or "").strip()
        if header.lower().startswith("bytes="):
            spec = header[6:].split(",", 1)[0].strip()
            left, _, right = spec.partition("-")
            try:
                if not left and right:
                    length = int(right)
                    if length > 0:
                        start = max(0, size - length)
                        end = size - 1
                elif left:
                    start = int(left)
                    end = int(right) if right else size - 1
            except ValueError:
                start = None
                end = None
        if start is not None and 0 <= start < size:
            end = size - 1 if end is None else min(end, size - 1)
            if end >= start:
                length = end - start + 1
                self.send_response(206)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Range",
                                 f"bytes {start}-{end}/{size}")
                self.send_header("Content-Length", str(length))
                self.end_headers()
                with target.open("rb") as stream:
                    stream.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = stream.read(min(262144, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
                return
        self.send_response(200)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(size))
        self.end_headers()
        with target.open("rb") as stream:
            while True:
                chunk = stream.read(262144)
                if not chunk:
                    break
                self.wfile.write(chunk)

    # ------------------------------------------------------------ POST 路由 ----
    def do_OPTIONS(self):
        path = urlsplit(self.path).path
        origin = (self.headers.get("Origin") or "").strip()
        if path.startswith("/api/"):
            self.send_response(204)
            if origin:
                for key, value in self._cors_headers().items():
                    self.send_header(key, value)
            if (self.headers.get("Access-Control-Request-Private-Network")
                    or "").strip().lower() == "true":
                self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._json({"ok": False, "error": "Not Found"}, status=404)

    def do_POST(self):
        parsed = urlsplit(self.path)
        if parsed.path == LOCAL_BOOTSTRAP_PATH:
            self._handle_local_bootstrap()
            return
        auth = self._authorize(parsed)
        if not auth.get("allowed"):
            self._reject_auth(auth)
            return
        idem_key = (self.headers.get("Idempotency-Key") or "").strip()[:128]
        if idem_key:
            cached = self.server.idempotency_lookup(parsed.path, idem_key)
            if cached is not None:
                cached_status, cached_payload = cached
                self._json(cached_payload, status=cached_status,
                           extra_headers={"Idempotency-Replayed": "1"})
                return
        length = self.headers.get("Content-Length") or "0"
        try:
            size = int(length)
        except ValueError:
            self._json({"ok": False, "error": "Content-Length 无效"},
                       status=400)
            return
        content_type = (self.headers.get("Content-Type")
                        or "").split(";", 1)[0].strip().lower()
        binary_route = None
        if content_type == "application/pdf":
            route = self._registry().find_route_entry("POST", parsed.path)
            if route is not None and route.get("binary"):
                binary_route = route
        limit = MAX_BINARY_BYTES if binary_route is not None else MAX_BODY_BYTES
        if parsed.path == "/api/v1/onboarding/upload":
            limit = MAX_UPLOAD_BODY_BYTES
        if parsed.path == "/api/ddl/submit":
            limit = 36 * 1024 * 1024
        if parsed.path == assistant_ops.ASSISTANT_ATTACHMENTS_PATH:
            limit = assistant_ops.MAX_UPLOAD_TOTAL_BYTES + 1024 * 1024
        if size <= 0 or size > limit:
            self._json({"ok": False, "error": "请求体为空或过大"}, status=400)
            return
        raw = self.rfile.read(size)
        if parsed.path == assistant_ops.ASSISTANT_ATTACHMENTS_PATH:
            try:
                result = assistant_ops.save_upload_payload(
                    self.server.data_dir,
                    self.headers.get("Content-Type") or "", raw)
            except assistant_ops.AssistantError as exc:
                self._json({"ok": False,
                            "error": {"code": "upload_invalid",
                                      "message": str(exc)}}, status=400)
                return
            except Exception as exc:  # noqa: BLE001 - 上传失败不拖垮服务
                self._json({"ok": False,
                            "error": {
                                "code": "upload_failed",
                                "message": f"{type(exc).__name__}: {exc}"}},
                           status=500)
                return
            self._json(result)
            return
        if binary_route is not None:
            try:
                query = parse_qs(parsed.query or "")
                semester = (query.get("semester") or [""])[0].strip()
                workspace = self._workspace(semester)
                self._json(binary_route["handler"](
                    workspace, {"body": raw, "content_type": content_type},
                    query))
            except (WorkspaceError, ContractError, data.WebError,
                    RegistryError, RuntimeError, ValueError, OSError) as exc:
                self._json({"ok": False,
                            "error": {"code": "request_failed",
                                      "message": str(exc)}}, status=400)
            except Exception as exc:  # noqa: BLE001 - 上传失败不拖垮服务
                self._json({"ok": False,
                            "error": {"code": "internal_error",
                                      "message": f"{type(exc).__name__}: {exc}"}},
                           status=500)
            return
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._json({"ok": False, "error": "请求体不是合法 JSON"},
                       status=400)
            return
        if not isinstance(payload, dict):
            self._json({"ok": False, "error": "请求体必须是 JSON 对象"},
                       status=400)
            return
        path = parsed.path
        self._idem_active = (path, idem_key) if idem_key else None
        gateway_route = None
        if path.startswith("/api/"):
            gateway_route = self._registry().find_route_entry("POST", path)
        if gateway_route is not None and gateway_route.get("gateway_only"):
            self._proxy_gateway(parsed, payload, local_only=False)
            return
        try:
            if path == BIND_CODE_PATH:
                if not self._is_local_request():
                    self._json({"ok": False,
                                "error": {"code": "local_only",
                                          "message": "通道绑定码只允许在运行"
                                                     "工作台的电脑本机生成"}},
                               status=403)
                    return
                self._json(channel_bind.generate_bind_code(
                    self.server.data_dir))
                return
            if path == WEB_PUSH_SUBSCRIBE_PATH:
                self._json(self._save_web_push_subscription(payload))
                return
            if path == FIX_FIREWALL_PATH:
                self._proxy_gateway(parsed, payload)
                return
            if path == "/api/v1/studio/open":
                result = open_studio()
                try:
                    record_core_status(self.server.data_dir, result)
                except OSError:
                    pass
                self._json(result)
                return
            if path == "/api/v1/health/report":
                probes = payload.get("probes")
                probes = probes if isinstance(probes, list) else [payload]
                registered = register_external_probes(
                    self.server.data_dir, probes)
                self._json({"ok": True, "registered": registered})
                return
            base_workspace = Workspace.open(self.server.data_dir)
            if path == "/api/ui_prefs":
                self._json({
                    "ok": True,
                    "prefs": data.update_ui_prefs(base_workspace, payload),
                })
                return
            if path == "/api/semesters/active":
                semester_id = str(payload.get("id")
                                  or payload.get("semester") or "").strip()
                if not semester_id:
                    raise data.WebError("缺少学期 id。")
                base_workspace.set_active_semester(semester_id)
                self._json(data.semesters_view(
                    Workspace.open(self.server.data_dir)))
                return
            if path in ("/api/semesters/register", "/api/semesters/update"):
                semester_id = str(payload.get("id")
                                  or payload.get("semester") or "").strip()
                if not semester_id:
                    raise data.WebError("缺少学期 id。")
                base_workspace.register_semester(
                    semester_id,
                    display_name=str(payload.get("display_name") or ""),
                    start_date=str(payload.get("start_date") or ""),
                    aliases=payload.get("aliases")
                    if isinstance(payload.get("aliases"), list) else None)
                self._json(data.semesters_view(
                    Workspace.open(self.server.data_dir)))
                return
            query = parse_qs(parsed.query or "")
            semester = str(payload.get("semester")
                           or (query.get("semester") or [""])[0] or "").strip()
            workspace = self._workspace(semester)
            registry = self._registry()
            if path == "/api/v1/affairs/parse":
                self._json(data.affairs_tools.parse_notice(
                    workspace, str(payload.get("text") or "")))
                return
            if path == "/api/v1/affairs/confirm":
                overrides = payload.get("fields")
                result = data.affairs_tools.confirm_notice(
                    workspace, str(payload.get("token") or ""),
                    overrides=overrides if isinstance(overrides, dict)
                    else None)
                try:
                    item = result.get("item") or {}
                    registry.notify_event("ddl.added", {
                        "id": item.get("id"), "title": item.get("title"),
                        "due": item.get("due"),
                        "start_at": item.get("start_at"),
                        "source": "smart-parse"})
                except Exception:  # noqa: BLE001 - 通知失败不影响写入
                    pass
                self._json(result)
                return
            if path == "/api/v1/affairs/events/read":
                self._json(data.mark_events_read(
                    workspace,
                    ids=payload.get("ids")
                    if isinstance(payload.get("ids"), list) else None,
                    all_events=payload.get("all") is True))
                return
            if path == "/api/timetable/save":
                entry_raw = payload.get("entry")
                if not isinstance(entry_raw, dict):
                    raise TimetableError("缺少 entry 对象。")
                entry = upsert_entry(workspace.root, workspace.semester_id,
                                     entry_raw)
                view = view_payload(
                    workspace.root, workspace.semester_id,
                    workspace.semester_start_date(workspace.semester_id))
                view["entry"] = entry
                try:
                    registry.notify_event("timetable.updated", {
                        "action": "save", "id": entry.get("id"),
                        "title": entry.get("title")})
                except Exception:  # noqa: BLE001 - 通知失败不影响课表写入
                    pass
                self._json(view)
                return
            if path == "/api/timetable/delete":
                deleted = delete_entry(workspace.root, workspace.semester_id,
                                       str(payload.get("id") or ""))
                view = view_payload(
                    workspace.root, workspace.semester_id,
                    workspace.semester_start_date(workspace.semester_id))
                view["deleted"] = deleted
                if deleted:
                    try:
                        registry.notify_event("timetable.updated", {
                            "action": "delete",
                            "id": str(payload.get("id") or "")})
                    except Exception:  # noqa: BLE001 - 通知失败不影响课表写入
                        pass
                self._json(view)
                return
            if path == "/api/timetable/import":
                fmt = str(payload.get("format") or "json").strip().lower()
                text = str(payload.get("content") or "")
                if not text.strip():
                    raise TimetableError("导入内容不能为空。")
                if fmt == "ics":
                    rows = parse_ics(
                        text,
                        semester_start=workspace.semester_start_date(
                            workspace.semester_id))
                elif fmt == "json":
                    rows = import_json(text)
                else:
                    raise TimetableError("导入格式只支持 json / ics。")
                result = import_entries(workspace.root, workspace.semester_id,
                                        rows,
                                        replace=payload.get("replace") is True)
                view = view_payload(
                    workspace.root, workspace.semester_id,
                    workspace.semester_start_date(workspace.semester_id))
                view["import"] = result
                self._json(view)
                return
            if path == "/api/v1/plugins/install":
                self._json(plugin_api.install_payload(
                    payload, self.server.data_dir, self.server.plugins_dir))
            elif path == "/api/v1/plugins/uninstall":
                self._json(plugin_api.uninstall_payload(
                    payload, self.server.data_dir, self.server.plugins_dir))
            elif path == "/api/v1/setup/complete":
                self._json(plugin_api.setup_complete_payload(
                    payload, self.server.data_dir, self.server.plugins_dir))
            elif path == "/api/llm/test":
                override = payload.get("llm")
                existing = load_llm_config(workspace)
                config = with_kept_api_key(override, existing) \
                    if isinstance(override, dict) else existing
                self._json(test_llm(config, workspace_root=workspace.root))
            elif path == "/api/llm/config":
                raw = payload.get("llm") if isinstance(payload.get("llm"),
                                                       dict) else payload
                saved = save_llm_config(workspace.root, raw)
                self._json({"ok": True, "llm": mask_llm_config(saved),
                            "enabled": bool(saved.get("enabled"))})
            elif path == "/api/ddl/submit":
                self._json(data.submit_ddl_attachment(workspace, payload))
            elif path.startswith(assistant_ops.ASSISTANT_MAIL_DRAFT_PREFIX):
                action = path[len(assistant_ops.ASSISTANT_MAIL_DRAFT_PREFIX):
                               ].strip("/")
                self._json(assistant_ops.handle_mail_draft(
                    workspace.root, self.server.mail_hook, action, payload,
                    query=parse_qs(parsed.query or "")))
            elif path == "/api/chat":
                raw_ids = payload.get("attachment_ids")
                session = self._chat_session(payload.get("client_id"))
                message_id = chat_message_id(
                    payload.get("message_id")
                    or payload.get("client_message_id")
                    or payload.get("request_id"))
                if message_id:
                    fresh, existing = self.server.chat_result_begin(
                        session, message_id)
                    if not fresh and existing is not None:
                        state = str(existing.get("state") or "pending")
                        if state == "done":
                            cached = copy.deepcopy(
                                existing.get("payload") or {})
                            cached["message_id"] = message_id
                            cached["replayed"] = True
                            self._json(cached)
                            return
                        if state == "error":
                            self._json({
                                "ok": False, "status": "error",
                                "message_id": message_id,
                                "error": existing.get("error") or {
                                    "code": "chat_failed",
                                    "message": "对话处理失败"}}, status=400)
                            return
                        self._json({"ok": True, "pending": True,
                                    "status": "pending",
                                    "message_id": message_id,
                                    "session": session, "reply": ""},
                                   status=202)
                        return
                try:
                    result = data.chat(
                        workspace, str(payload.get("message") or ""),
                        session=session,
                        attachment_ids=raw_ids if isinstance(raw_ids, list)
                        else [],
                        mail_hook=self.server.mail_hook,
                        ui_context=payload.get("ui_context")
                        if isinstance(payload.get("ui_context"), dict) else None,
                        debug_trace=bool(payload.get("debug_trace")),
                        request_id=message_id)
                except Exception as exc:
                    if message_id:
                        self.server.chat_result_finish(
                            session, message_id,
                            error={"code": "chat_failed",
                                   "message": str(exc)[:300]})
                    raise
                if message_id and isinstance(result, dict):
                    result = dict(result)
                    result["message_id"] = message_id
                    self.server.chat_result_finish(
                        session, message_id, payload=result)
                self._json(result)
            elif path == "/api/v1/onboarding/demo/load":
                self._json(load_demo(workspace, kind=payload.get("kind")))
            elif path == "/api/v1/onboarding/demo/clear":
                self._json(clear_demo(workspace))
            elif path == "/api/v1/onboarding/course":
                self._json(create_course(workspace, payload))
            elif path == "/api/v1/onboarding/upload":
                self._json(import_space_files(workspace, payload))
            elif path == "/api/v1/onboarding/bind-folder":
                self._json(bind_local_folder(workspace, payload))
            elif path == "/api/triage/action":
                self._json(data.triage_act(workspace, payload))
            elif path.startswith("/api/plugins/") and \
                    path.endswith("/toggle"):
                plugin_id = path[len("/api/plugins/"):-len("/toggle")].strip("/")
                result = registry.toggle(plugin_id)
                result["plugins"] = registry.describe()
                self._json(result)
            elif path == "/api/action":
                self._json(data.run_action(
                    workspace, str(payload.get("action") or ""),
                    payload.get("args") if isinstance(payload.get("args"),
                                                      dict) else {},
                    registry))
            else:
                route = registry.find_route_entry("POST", path)
                if route is None:
                    self._json({"ok": False, "error": "Not Found"}, status=404)
                else:
                    if route.get("local_only") and not self._is_local_request():
                        self._json({"ok": False,
                                    "error": {"code": "local_only",
                                              "message":
                                                  "该接口仅限本机访问"}},
                                   status=403)
                        return
                    route_query = dict(query)
                    for key, value in (route.get("params") or {}).items():
                        route_query[key] = [value]
                    self._json(route["handler"](workspace, payload,
                                                route_query))
        except (WorkspaceError, ContractError, data.WebError, RegistryError,
                RuntimeError, ValueError, OSError) as exc:
            self._json({"ok": False,
                        "error": {"code": "request_failed",
                                  "message": str(exc)}}, status=400)
        except Exception as exc:  # noqa: BLE001
            self._json({"ok": False,
                        "error": {"code": "internal_error",
                                  "message": f"{type(exc).__name__}: {exc}"}},
                       status=500)


def create_web_server(data_dir: str | Path, *, host: str = "localhost",
                      port: int = 8765, require_token: bool = False,
                      token: str | None = None,
                      plugins_dir: str | Path | None = None,
                      mail_hook: Any = None) -> WebServer:
    root = Path(data_dir).expanduser().resolve()
    plugin_root = (Path(plugins_dir).expanduser().resolve()
                   if plugins_dir else plugins_root())
    ensure_token_needed = require_token
    effective_token = ""
    token_source = "explicit" if token else "file"
    if ensure_token_needed:
        effective_token = token or ensure_token(root)
    resolved_hook = assistant_ops.resolve_mail_hook(root, mail_hook)
    PluginRegistry(root, plugins_dir=plugin_root).bootstrap()
    return WebServer((host, int(port)), root,
                     token=effective_token, require_token=require_token,
                     plugins_dir=plugin_root, token_source=token_source,
                     mail_hook=resolved_hook)


def serve(data_dir: str | Path, *, host: str = "localhost", port: int = 8765,
          lan: bool = False, plugins_dir: str | Path | None = None,
          mail_hook: Any = None) -> int:
    if lan:
        host = "0.0.0.0"
    os.environ["STUDY_WEB_LAN"] = "1" if lan else "0"
    require_token = lan or not is_local_host(host)
    server = create_web_server(data_dir, host=host, port=port,
                               require_token=require_token,
                               plugins_dir=plugins_dir,
                               mail_hook=mail_hook)
    actual = server.server_address
    try:
        state_dir = Path(data_dir) / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(state_dir / "web_server.json", {
            "schema_version": "1.0",
            "service": "folioforge-web",
            "host": str(actual[0]),
            "port": int(actual[1]),
            "lan": bool(lan),
            "require_token": bool(server.require_token),
            "pid": os.getpid(),
            "started_at": datetime.now().astimezone().isoformat(
                timespec="seconds"),
        })
    except OSError:
        pass
    print(f"FolioForge Web 控制台：http://{host}:{actual[1]}/")
    if server.require_token:
        print(f"局域网模式已启用 Token；查看：python -m src.web --data-dir "
              f"{Path(data_dir)} --print-token")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止 Web 控制台。")
    finally:
        server.shutdown()
        server.server_close()
    return 0
