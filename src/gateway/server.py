# -*- coding: utf-8 -*-
"""本地 HTTP 网关：命令接口 + 标准插件导入接口（默认 localhost，Token 可选）。"""
from __future__ import annotations

import json
import os
import secrets
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from ..common.atomic import atomic_write_json, atomic_write_text
from ..common.llm import (
    load_llm_config,
    mask_llm_config,
    save_llm_config,
    test_llm,
    with_kept_api_key,
)
from ..common.net import is_local_host
from ..common.studio import open_studio
from ..common.workspace import Workspace
from ..contracts.models import ContractError
from ..plugins import PluginRegistry
from ..plugins import api as plugin_api
from ..plugins.health import collect_health, register_external_probes
from ..plugins.loader import plugins_root
from . import assistant as assistant_ops
from .imports import (
    MAX_IMPORT_BYTES,
    BundleConflict,
    BundleError,
    import_bundle,
    import_schema,
)
from .preflight import collect_preflight, fix_firewall
from .router import CommandRouter

MAX_BODY_BYTES = 64 * 1024
COMMAND_PATH = "/api/bot/command"
COMMANDS_PATH = "/api/bot/commands"
IMPORT_PATH = "/api/v1/import/bundle"
STUDIO_PATH = "/api/v1/studio/open"
CATALOG_PATH = "/api/v1/plugins/catalog"
PREFLIGHT_PATH = "/api/device-bridge/preflight"
FIX_FIREWALL_PATH = "/api/device-bridge/fix-firewall"
INSTALL_PATH = "/api/v1/plugins/install"
UNINSTALL_PATH = "/api/v1/plugins/uninstall"
SETUP_STATUS_PATH = "/api/v1/setup/status"
SETUP_COMPLETE_PATH = "/api/v1/setup/complete"
HEALTH_REPORT_PATH = "/api/v1/health/report"
LLM_TEST_PATH = "/api/llm/test"
LLM_CONFIG_PATH = "/api/llm/config"
LOCAL_HOSTS = {"localhost", "::1"}
TOKEN_ENV = "STUDY_GATEWAY_TOKEN"


def token_path(root: Path) -> Path:
    return root / "state" / "gateway_token.txt"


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


def resolve_token(workspace: Workspace, explicit: str | None = None) -> str:
    if explicit:
        return str(explicit).strip()
    env = os.environ.get(TOKEN_ENV, "").strip()
    if env:
        return env
    config = workspace.workspace.get("gateway")
    if isinstance(config, dict):
        configured = str(config.get("token") or "").strip()
        if configured:
            return configured
    path = token_path(workspace.root)
    if path.is_file():
        try:
            return path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
    return ""


class GatewayServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, router_factory: Callable[[], CommandRouter],
                 token: str = "", data_dir: str | Path | None = None,
                 plugins_dir: str | Path | None = None,
                 mail_hook: Any = None) -> None:
        super().__init__(address, GatewayHandler)
        self.router_factory = router_factory
        self.token = token
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self.plugins_dir = (Path(plugins_dir).expanduser().resolve()
                            if plugins_dir else plugins_root())
        self.mail_hook = mail_hook


class GatewayHandler(BaseHTTPRequestHandler):
    server_version = "FolioForge-Gateway/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_raw(self, spec: dict[str, Any]) -> None:
        """插件 raw 响应：``{body, content_type, status?, headers?}``。"""
        if not isinstance(spec, dict) or "body" not in spec:
            self._send_json({"ok": False,
                             "error": {"code": "plugin_bad_response",
                                       "message": "raw 处理器必须返回 body"}},
                            status=500)
            return
        raw_body = spec.get("body")
        body = raw_body if isinstance(raw_body, (bytes, bytearray)) \
            else str(raw_body or "").encode("utf-8")
        self.send_response(int(spec.get("status") or 200))
        self.send_header("Content-Type",
                         str(spec.get("content_type")
                             or "text/plain; charset=utf-8"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        headers = spec.get("headers")
        for key, value in (headers.items() if isinstance(headers, dict)
                           else []):
            self.send_header(str(key), str(value))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        token = getattr(self.server, "token", "")
        if not token:
            return True
        header = self.headers.get("Authorization") or ""
        supplied = ""
        if header.lower().startswith("bearer "):
            supplied = header[7:].strip()
        if not supplied:
            supplied = (self.headers.get("X-Gateway-Token") or "").strip()
        return bool(supplied) and secrets.compare_digest(supplied, token)

    def _is_local_request(self) -> bool:
        host = self.client_address[0] if self.client_address else ""
        if host.lower().startswith("::ffff:"):
            host = host[7:]
        if not is_local_host(host):
            return False
        for name in ("Forwarded", "X-Forwarded-For", "X-Real-IP",
                     "X-Forwarded-Host", "X-Forwarded-Proto",
                     "CF-Connecting-IP", "CF-Ray", "CF-Visitor",
                     "True-Client-IP"):
            if (self.headers.get(name) or "").strip():
                return False
        return True

    def do_GET(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == "/health":
            data_dir = getattr(self.server, "data_dir", None)
            plugins: list[str] = []
            if data_dir is not None:
                plugins = [manifest.plugin_id for manifest in
                           PluginRegistry(
                               data_dir,
                               plugins_dir=self.server.plugins_dir
                           ).enabled_manifests()]
            self._send_json({
                "ok": True,
                "service": "folioforge-gateway",
                "auth": bool(getattr(self.server, "token", "")),
                "command": COMMAND_PATH,
                "commands": COMMANDS_PATH,
                "import": IMPORT_PATH,
                "studio": STUDIO_PATH,
                "catalog": CATALOG_PATH,
                "llm_test": LLM_TEST_PATH,
                "llm_config": LLM_CONFIG_PATH,
                "preflight": PREFLIGHT_PATH,
                "plugins": plugins,
            })
            return
        if path == PREFLIGHT_PATH:
            if not self._is_local_request():
                self._send_json({"ok": False,
                                 "error": {"code": "local_only",
                                           "message": "该接口仅限本机访问"}},
                                status=403)
                return
            data_dir = getattr(self.server, "data_dir", None)
            if data_dir is None:
                self._send_json({"ok": False,
                                 "error": {"code": "preflight_unavailable",
                                           "message": "网关未绑定工作区目录"}},
                                status=503)
                return
            host, port = self.server.server_address[:2]
            self._send_json(collect_preflight(data_dir, str(host),
                                              int(port)))
            return
        if path == "/api/v1/health":
            if not self._authorized():
                self._send_json({"ok": False,
                                 "error": {"code": "unauthorized",
                                           "message": "Bearer Token 校验失败"}},
                                status=401)
                return
            data_dir = getattr(self.server, "data_dir", None)
            if data_dir is None:
                self._send_json({"ok": False, "items": []}, status=503)
                return
            registry = PluginRegistry(
                data_dir, plugins_dir=self.server.plugins_dir)
            workspace = Workspace.open(data_dir)
            self._send_json(collect_health(workspace, registry))
            return
        if path == "/api/semesters":
            if not self._authorized():
                self._send_json({"ok": False,
                                 "error": {"code": "unauthorized",
                                           "message": "Bearer Token 校验失败"}},
                                status=401)
                return
            data_dir = getattr(self.server, "data_dir", None)
            if data_dir is None:
                self._send_json({"ok": False, "semesters": []}, status=503)
                return
            workspace = Workspace.open(data_dir)
            payload = workspace.semester_view()
            for entry in payload.get("semesters") or []:
                entry["course_count"] = len(
                    workspace.courses_for(entry["id"]))
            payload["ok"] = True
            self._send_json(payload)
            return
        if path == "/api/v1/import/schema":
            if not self._authorized():
                self._send_json({"ok": False,
                                 "error": {"code": "unauthorized",
                                           "message": "Bearer Token 校验失败"}},
                                status=401)
                return
            self._send_json(import_schema())
            return
        if path == "/api/plugins":
            if not self._authorized():
                self._send_json({"ok": False,
                                 "error": {"code": "unauthorized",
                                           "message": "Bearer Token 校验失败"}},
                                status=401)
                return
            data_dir = getattr(self.server, "data_dir", None)
            if data_dir is None:
                self._send_json({"ok": False, "plugins": []}, status=503)
                return
            payload = PluginRegistry(
                data_dir, plugins_dir=self.server.plugins_dir).describe()
            payload["ok"] = True
            self._send_json(payload)
            return
        if path == LLM_CONFIG_PATH:
            if not self._authorized():
                self._send_json({"ok": False,
                                 "error": {"code": "unauthorized",
                                           "message": "Bearer Token 校验失败"}},
                                status=401)
                return
            data_dir = getattr(self.server, "data_dir", None)
            if data_dir is None:
                self._send_json({"ok": False,
                                 "error": {"code": "config_unavailable",
                                           "message": "网关未绑定工作区目录"}},
                                status=503)
                return
            config = load_llm_config(data_dir)
            self._send_json({"ok": True, "llm": mask_llm_config(config),
                             "enabled": bool(config.get("enabled"))})
            return
        if path in (CATALOG_PATH, SETUP_STATUS_PATH):
            if not self._authorized():
                self._send_json({"ok": False,
                                 "error": {"code": "unauthorized",
                                           "message": "Bearer Token 校验失败"}},
                                status=401)
                return
            data_dir = getattr(self.server, "data_dir", None)
            if data_dir is None:
                self._send_json({"ok": False,
                                 "error": {"code": "setup_unavailable",
                                           "message": "网关未绑定工作区目录"}},
                                status=503)
                return
            try:
                if path == CATALOG_PATH:
                    self._send_json(plugin_api.catalog_payload(
                        data_dir, self.server.plugins_dir))
                else:
                    self._send_json(plugin_api.setup_status_payload(
                        data_dir, self.server.plugins_dir))
            except Exception as exc:  # noqa: BLE001 - 网关不崩溃
                self._send_json({"ok": False,
                                 "error": {"code": "request_failed",
                                           "message": str(exc)}},
                                status=400)
            return
        if path == COMMANDS_PATH:
            if not self._authorized():
                self._send_json({"ok": False,
                                 "error": {"code": "unauthorized",
                                           "message": "Bearer Token 校验失败"}},
                                status=401)
                return
            data_dir = getattr(self.server, "data_dir", None)
            if data_dir is None:
                self._send_json({"ok": False, "plugins": [],
                                 "commands": []}, status=503)
                return
            registry = PluginRegistry(
                data_dir, plugins_dir=self.server.plugins_dir)
            plugins = []
            commands = []
            for plugin_id, manifest in sorted(registry.manifests.items()):
                enabled = registry.enabled(plugin_id)
                declared = []
                for entry in manifest.gateway_commands:
                    item = {
                        "name": entry["name"],
                        "usage": entry.get("usage") or ("/" + entry["name"]),
                        "summary": entry.get("summary") or "",
                    }
                    declared.append(item)
                    if enabled:
                        commands.append({
                            "plugin_id": plugin_id,
                            "plugin_name": manifest.name,
                            **item,
                        })
                plugins.append({
                    "id": plugin_id,
                    "name": manifest.name,
                    "enabled": enabled,
                    "gateway_commands": declared,
                })
            self._send_json({
                "ok": True,
                "schema_version": "1.0",
                "plugins": plugins,
                "commands": commands,
            })
            return
        if path.startswith(assistant_ops.ASSISTANT_ATTACHMENT_PREFIX) \
                and path.endswith("/preview"):
            if not self._authorized():
                self._send_json({"ok": False,
                                 "error": {"code": "unauthorized",
                                           "message": "Bearer Token 校验失败"}},
                                status=401)
                return
            data_dir = getattr(self.server, "data_dir", None)
            ident = path[len(assistant_ops.ASSISTANT_ATTACHMENT_PREFIX):
                         -len("/preview")].strip("/")
            target = (assistant_ops.attachment_file(data_dir, ident)
                      if data_dir is not None else None)
            if target is None:
                self._send_json({"ok": False,
                                 "error": {"code": "attachment_missing",
                                           "message": "附件不存在"}},
                                status=404)
                return
            meta = assistant_ops.get_attachment(data_dir, ident) or {}
            self._send_raw({
                "status": 200,
                "content_type": meta.get("mime")
                or "application/octet-stream",
                "headers": {
                    "Content-Disposition":
                        "inline; filename*=UTF-8''"
                        + assistant_ops.quote(meta.get("name") or ident)},
                "body": target.read_bytes(),
            })
            return
        data_dir = getattr(self.server, "data_dir", None)
        if data_dir is not None:
            registry = PluginRegistry(
                data_dir, plugins_dir=self.server.plugins_dir)
            route = registry.find_route_entry("GET", path)
            if route is not None:
                if not self._authorized() and not route.get("public"):
                    self._send_json({"ok": False,
                                     "error": {"code": "unauthorized",
                                               "message":
                                                   "Bearer Token 校验失败"}},
                                    status=401)
                    return
                try:
                    workspace = Workspace.open(data_dir)
                    query = parse_qs(parsed.query or "")
                    for key, value in (route.get("params") or {}).items():
                        query[key] = [value]
                    result = route["handler"](workspace, None, query)
                    if route.get("raw"):
                        self._send_raw(result)
                    else:
                        self._send_json(result)
                except (ContractError, ValueError, OSError, RuntimeError) as exc:
                    self._send_json({"ok": False,
                                     "error": {"code": "request_failed",
                                               "message": str(exc)}},
                                    status=400)
                return
        self._send_json({"ok": False, "error": "Not Found"}, status=404)

    def do_POST(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        assistant_upload = path == assistant_ops.ASSISTANT_ATTACHMENTS_PATH
        assistant_mail = path.startswith(
            assistant_ops.ASSISTANT_MAIL_DRAFT_PREFIX)
        fixed = (COMMAND_PATH, IMPORT_PATH, STUDIO_PATH, INSTALL_PATH,
                 UNINSTALL_PATH, SETUP_COMPLETE_PATH, HEALTH_REPORT_PATH,
                 LLM_TEST_PATH, LLM_CONFIG_PATH, FIX_FIREWALL_PATH)
        data_dir = getattr(self.server, "data_dir", None)
        plugin_route = None
        if path not in fixed and not assistant_upload and not assistant_mail:
            if data_dir is not None:
                registry = PluginRegistry(
                    data_dir, plugins_dir=self.server.plugins_dir)
                plugin_route = registry.find_route_entry("POST", path)
            if plugin_route is None:
                self._send_json({"ok": False, "error": "Not Found"}, status=404)
                return
        if not self._authorized():
            self._send_json({"ok": False,
                             "error": {"code": "unauthorized",
                                       "message": "Bearer Token 校验失败"}},
                            status=401)
            return
        length = self.headers.get("Content-Length") or "0"
        try:
            size = int(length)
        except ValueError:
            self._send_json({"ok": False, "error": "Content-Length 无效"},
                            status=400)
            return
        if assistant_upload:
            limit = assistant_ops.MAX_UPLOAD_TOTAL_BYTES + 1024 * 1024
        elif path == IMPORT_PATH or plugin_route is not None:
            limit = MAX_IMPORT_BYTES
        else:
            limit = MAX_BODY_BYTES
        if size <= 0 or size > limit:
            self._send_json({"ok": False, "error": "请求体为空或过大"},
                            status=400)
            return
        raw = self.rfile.read(size)
        if assistant_upload:
            if data_dir is None:
                self._send_json({"ok": False,
                                 "error": {"code": "upload_unavailable",
                                           "message": "网关未绑定工作区目录"}},
                                status=503)
                return
            try:
                result = assistant_ops.save_upload_payload(
                    data_dir, self.headers.get("Content-Type") or "", raw)
            except assistant_ops.AssistantError as exc:
                self._send_json({"ok": False,
                                 "error": {"code": "upload_invalid",
                                           "message": str(exc)}},
                                status=400)
                return
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False,
                                 "error": {"code": "upload_failed",
                                           "message":
                                               f"{type(exc).__name__}: {exc}"}},
                                status=500)
                return
            self._send_json(result)
            return
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json({"ok": False, "error": "请求体不是合法 JSON"},
                            status=400)
            return
        if not isinstance(payload, dict):
            self._send_json({"ok": False, "error": "请求体必须是 JSON 对象"},
                            status=400)
            return
        if assistant_mail:
            if data_dir is None:
                self._send_json({"ok": False,
                                 "error": {"code": "mail_unavailable",
                                           "message": "网关未绑定工作区目录"}},
                                status=503)
                return
            action = path[len(assistant_ops.ASSISTANT_MAIL_DRAFT_PREFIX):] \
                .strip("/")
            try:
                result = assistant_ops.handle_mail_draft(
                    data_dir, getattr(self.server, "mail_hook", None),
                    action, payload, query=parse_qs(parsed.query or ""))
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False,
                          "error": {"code": "mail_failed",
                                    "message":
                                        f"{type(exc).__name__}: {exc}"},
                          "message": str(exc)[:200]}
            self._send_json(result)
            return
        if plugin_route is not None:
            try:
                workspace = Workspace.open(data_dir)
                query = parse_qs(parsed.query or "")
                for key, value in (plugin_route.get("params") or {}).items():
                    query[key] = [value]
                self._send_json(plugin_route["handler"](workspace, payload,
                                                        query))
            except (ContractError, ValueError, OSError, RuntimeError) as exc:
                self._send_json({"ok": False,
                                 "error": {"code": "request_failed",
                                           "message": str(exc)}},
                                status=400)
            except Exception as exc:  # noqa: BLE001 - 插件异常不拖垮网关
                self._send_json({"ok": False,
                                 "error": {"code": "internal_error",
                                           "message":
                                               f"{type(exc).__name__}: {exc}"}},
                                status=500)
            return
        if path == FIX_FIREWALL_PATH:
            if not self._is_local_request():
                self._send_json({"ok": False,
                                 "error": {"code": "local_only",
                                           "message": "该接口仅限本机访问"}},
                                status=403)
                return
            self._send_json(fix_firewall())
            return
        if path == LLM_TEST_PATH:
            data_dir = getattr(self.server, "data_dir", None)
            override = payload.get("llm")
            if data_dir is None:
                config = override if isinstance(override, dict) else {}
            else:
                existing = load_llm_config(data_dir)
                config = with_kept_api_key(override, existing) \
                    if isinstance(override, dict) else existing
            result = test_llm(config, workspace_root=data_dir)
            self._send_json(result)
            return
        if path == LLM_CONFIG_PATH:
            data_dir = getattr(self.server, "data_dir", None)
            if data_dir is None:
                self._send_json({"ok": False,
                                 "error": {"code": "config_unavailable",
                                           "message": "网关未绑定工作区目录"}},
                                status=503)
                return
            raw = payload.get("llm") if isinstance(payload.get("llm"), dict) \
                else payload
            saved = save_llm_config(data_dir, raw)
            self._send_json({"ok": True, "llm": mask_llm_config(saved),
                             "enabled": bool(saved.get("enabled"))})
            return
        if path == STUDIO_PATH:
            result = open_studio()
            data_dir = getattr(self.server, "data_dir", None)
            if data_dir is not None:
                try:
                    from ..plugins.health import record_core_status
                    record_core_status(data_dir, result)
                except OSError:
                    pass
            self._send_json(result)
            return
        if path == HEALTH_REPORT_PATH:
            data_dir = getattr(self.server, "data_dir", None)
            if data_dir is None:
                self._send_json({"ok": False,
                                 "error": {"code": "health_unavailable",
                                           "message": "网关未绑定工作区目录"}},
                                status=503)
                return
            probes = payload.get("probes")
            probes = probes if isinstance(probes, list) else [payload]
            try:
                registered = register_external_probes(data_dir, probes)
            except (ValueError, OSError) as exc:
                self._send_json({"ok": False,
                                 "error": {"code": "health_invalid",
                                           "message": str(exc)}},
                                status=400)
                return
            self._send_json({"ok": True, "registered": registered})
            return
        if path in (INSTALL_PATH, UNINSTALL_PATH, SETUP_COMPLETE_PATH):
            data_dir = getattr(self.server, "data_dir", None)
            if data_dir is None:
                self._send_json({"ok": False,
                                 "error": {"code": "setup_unavailable",
                                           "message": "网关未绑定工作区目录"}},
                                status=503)
                return
            try:
                if path == INSTALL_PATH:
                    self._send_json(plugin_api.install_payload(
                        payload, data_dir, self.server.plugins_dir))
                elif path == UNINSTALL_PATH:
                    self._send_json(plugin_api.uninstall_payload(
                        payload, data_dir, self.server.plugins_dir))
                else:
                    self._send_json(plugin_api.setup_complete_payload(
                        payload, data_dir, self.server.plugins_dir))
            except (ValueError, OSError) as exc:
                self._send_json({"ok": False,
                                 "error": {"code": "request_failed",
                                           "message": str(exc)}},
                                status=400)
            except Exception as exc:  # noqa: BLE001 - 网关不崩溃
                self._send_json({"ok": False,
                                 "error": {"code": "internal_error",
                                           "message":
                                               f"{type(exc).__name__}: {exc}"}},
                                status=500)
            return
        if path == IMPORT_PATH:
            data_dir = getattr(self.server, "data_dir", None)
            if data_dir is None:
                self._send_json({"ok": False,
                                 "error": {"code": "import_unavailable",
                                           "message": "网关未绑定工作区目录"}},
                                status=503)
                return
            try:
                workspace = Workspace.open(data_dir)
                result = import_bundle(workspace, payload)
            except BundleConflict as exc:
                self._send_json({"ok": False,
                                 "error": {"code": "import_conflict",
                                           "message": str(exc)}}, status=409)
                return
            except (BundleError, ContractError, ValueError) as exc:
                self._send_json({"ok": False,
                                 "error": {"code": "import_invalid",
                                           "message": str(exc)}}, status=400)
                return
            except OSError as exc:
                self._send_json({"ok": False,
                                 "error": {"code": "import_failed",
                                           "message": str(exc)}}, status=500)
                return
            except Exception as exc:  # noqa: BLE001 - 网关不崩溃
                self._send_json({"ok": False,
                                 "error": {"code": "internal_error",
                                           "message": f"{type(exc).__name__}: {exc}"}},
                                status=500)
                return
            self._send_json(result)
            return
        try:
            router = self.server.router_factory()
            response = router.handle(payload)
        except Exception as exc:  # noqa: BLE001 - 网关不崩溃
            self._send_json({"ok": False,
                             "error": {"code": "internal_error",
                                       "message": f"{type(exc).__name__}: {exc}"}},
                            status=500)
            return
        self._send_json(response)


def create_server(data_dir: str | Path, *, host: str = "localhost",
                  port: int = 8766, token: str | None = None,
                  now_provider=None, llm=None,
                  router: CommandRouter | None = None,
                  plugins_dir: str | Path | None = None,
                  mail_hook: Any = None) -> GatewayServer:
    workspace = Workspace.open(data_dir)
    effective_token = resolve_token(workspace, token)
    plugin_root = (Path(plugins_dir).expanduser().resolve()
                   if plugins_dir else plugins_root())
    resolved_hook = assistant_ops.resolve_mail_hook(workspace.root, mail_hook)
    PluginRegistry(workspace.root, plugins_dir=plugin_root).bootstrap()
    if router is not None:
        if getattr(router, "mail_hook", None) is None:
            router.mail_hook = resolved_hook
        factory = lambda: router  # noqa: E731
    else:
        factory = lambda: CommandRouter(  # noqa: E731
            Workspace.open(data_dir), llm=llm, now_provider=now_provider,
            mail_hook=resolved_hook)
    return GatewayServer((host, int(port)), factory, token=effective_token,
                         data_dir=data_dir, plugins_dir=plugin_root,
                         mail_hook=resolved_hook)


def serve(data_dir: str | Path, *, host: str = "localhost", port: int = 8766,
          token: str | None = None,
          plugins_dir: str | Path | None = None,
          mail_hook: Any = None) -> int:
    workspace = Workspace.open(data_dir)
    effective_token = resolve_token(workspace, token)
    if not effective_token and not is_local_host(host):
        print("拒绝启动：非本机监听必须配置 Bearer Token"
              f"（--token 或环境变量 {TOKEN_ENV}）。", file=sys.stderr)
        return 2
    server = create_server(data_dir, host=host, port=port,
                           token=effective_token or None,
                           plugins_dir=plugins_dir, mail_hook=mail_hook)
    atomic_write_json(Path(data_dir) / "state" / "gateway_heartbeat.json", {
        "schema_version": "1.0",
        "service": "folioforge-gateway",
        "pid": os.getpid(),
        "started_at": datetime.now().astimezone().isoformat(
            timespec="seconds"),
    })
    actual = server.server_address
    print(f"FolioForge Gateway 已启动：http://{host}:{actual[1]}/api/bot/command")
    print("Bearer Token：" + ("已启用" if effective_token else "未启用（仅本机）"))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止网关。")
    finally:
        server.shutdown()
        server.server_close()
    return 0
