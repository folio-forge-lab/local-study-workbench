# -*- coding: utf-8 -*-
"""五标签页 Web 控制台 HTTP 服务（默认 127.0.0.1，局域网模式强制 Token）。"""
from __future__ import annotations

import base64
import binascii
import json
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from ..bricks.library import BricksError
from ..common.atomic import atomic_write_text
from ..common.workspace import Workspace, WorkspaceError
from ..contracts.models import ContractError
from . import data
from .ocr import resolve_vision_hook
from .page import PAGE

MAX_BODY_BYTES = 2 * 1024 * 1024
COOKIE_NAME = "folioforge_token"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
ASSET_ROOT = Path(__file__).resolve().parent / "assets" / "katex"
CONTENT_TYPES = {
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".svg": "image/svg+xml",
    ".map": "application/json; charset=utf-8",
}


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


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, data_dir: Path, token: str = "",
                 require_token: bool = False) -> None:
        super().__init__(address, WebHandler)
        self.data_dir = Path(data_dir)
        self.token = token
        self.require_token = require_token


class WebHandler(BaseHTTPRequestHandler):
    server_version = "FolioForge-Web/1.0"

    def log_message(self, fmt, *args):
        pass

    # ------------------------------------------------------------ 基础响应 ----
    def _send(self, body: bytes, *, status: int = 200,
              content_type: str = "application/json; charset=utf-8",
              extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: dict[str, Any], status: int = 200,
              extra_headers: dict[str, str] | None = None) -> None:
        self._send(json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   status=status, extra_headers=extra_headers)

    def _workspace(self) -> Workspace:
        return Workspace.open(self.server.data_dir)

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

    def _authorized(self, parsed) -> tuple[bool, bool]:
        if not self.server.require_token:
            return True, False
        supplied, via_query = self._supplied_token(parsed)
        token = self.server.token
        if supplied and token and secrets.compare_digest(supplied, token):
            return True, via_query
        return False, False

    def _cookie_header(self) -> dict[str, str]:
        if not self.server.require_token or not self.server.token:
            return {}
        return {"Set-Cookie": f"{COOKIE_NAME}={self.server.token}; "
                              "Path=/; HttpOnly; SameSite=Strict"}

    # ------------------------------------------------------------ GET 路由 ----
    def do_GET(self):
        parsed = urlsplit(self.path)
        allowed, via_query = self._authorized(parsed)
        if not allowed:
            self._json({"ok": False,
                        "error": {"code": "unauthorized",
                                  "message": "需要 Web Token（?token= 或 "
                                             "Authorization: Bearer）"}},
                       status=401)
            return
        path = parsed.path
        headers = self._cookie_header() if via_query else None
        if path in ("/", "/index.html"):
            self._send(PAGE.encode("utf-8"), content_type="text/html; charset=utf-8",
                       extra_headers=headers)
            return
        if path.startswith("/assets/katex/"):
            self._serve_asset(path[len("/assets/katex/"):])
            return
        if path == "/api/health":
            self._json({"ok": True, "service": "folioforge-web",
                        "require_token": self.server.require_token,
                        "tabs": 5})
            return
        try:
            workspace = self._workspace()
            if path == "/api/overview":
                self._json(data.overview(workspace))
            elif path == "/api/sprint":
                self._json(data.sprint_view(workspace))
            elif path == "/api/recall":
                self._json(data.recall_view(workspace))
            elif path == "/api/board":
                self._json(data.board_view(workspace))
            elif path == "/api/workshop":
                self._json(data.workshop_view(workspace))
            elif path == "/api/exam":
                self._json(data.exam_view(workspace))
            elif path == "/api/affairs":
                self._json(data.affairs_view(workspace))
            elif path == "/api/lecture":
                query = parse_qs(parsed.query or "")
                course = (query.get("course") or [""])[0]
                stem = (query.get("stem") or [""])[0]
                self._json(data.lecture_view(workspace, course, stem))
            elif path == "/api/cheatsheet":
                query = parse_qs(parsed.query or "")
                course = (query.get("course") or [""])[0]
                self._json(data.cheatsheet_text(workspace, course))
            elif path == "/api/chat":
                self._json({"ok": True,
                            "messages": data.load_chat(workspace.root)})
            else:
                self._json({"ok": False, "error": "Not Found"}, status=404)
        except (WorkspaceError, ContractError, BricksError, data.WebError,
                RuntimeError, ValueError, OSError) as exc:
            self._json({"ok": False,
                        "error": {"code": "request_failed",
                                  "message": str(exc)}}, status=400)
        except Exception as exc:  # noqa: BLE001 - 页面/API 不崩溃
            self._json({"ok": False,
                        "error": {"code": "internal_error",
                                  "message": f"{type(exc).__name__}: {exc}"}},
                       status=500)

    def _serve_asset(self, relative: str) -> None:
        base = ASSET_ROOT.resolve()
        try:
            target = (base / relative).resolve()
            target.relative_to(base)
        except (ValueError, OSError):
            self._json({"ok": False, "error": "Not Found"}, status=404)
            return
        if not target.is_file():
            self._json({"ok": False, "error": "Not Found"}, status=404)
            return
        content_type = CONTENT_TYPES.get(target.suffix.lower(),
                                         "application/octet-stream")
        self._send(target.read_bytes(), content_type=content_type)

    # ------------------------------------------------------------ POST 路由 ----
    def do_POST(self):
        parsed = urlsplit(self.path)
        allowed, _ = self._authorized(parsed)
        if not allowed:
            self._json({"ok": False,
                        "error": {"code": "unauthorized",
                                  "message": "需要 Web Token"}}, status=401)
            return
        length = self.headers.get("Content-Length") or "0"
        try:
            size = int(length)
        except ValueError:
            self._json({"ok": False, "error": "Content-Length 无效"},
                       status=400)
            return
        if size <= 0 or size > MAX_BODY_BYTES:
            self._json({"ok": False, "error": "请求体为空或过大"}, status=400)
            return
        raw = self.rfile.read(size)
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
        try:
            workspace = self._workspace()
            if parsed.path == "/api/chat":
                self._json(data.chat(workspace,
                                     str(payload.get("message") or "")))
            elif parsed.path == "/api/action":
                self._json(data.run_action(
                    workspace, str(payload.get("action") or ""),
                    payload.get("args") if isinstance(payload.get("args"), dict)
                    else {}))
            elif parsed.path == "/api/ingest/wrong-image":
                image_bytes = None
                encoded = str(payload.get("image_base64") or "").strip()
                if encoded:
                    try:
                        image_bytes = base64.b64decode(encoded, validate=True)
                    except (binascii.Error, ValueError):
                        self._json({"ok": False,
                                    "error": "image_base64 不是合法 Base64"},
                                   status=400)
                        return
                self._json(data.ingest_wrong_image(
                    workspace, str(payload.get("course") or ""),
                    image_bytes=image_bytes,
                    text=str(payload.get("text") or ""),
                    question_id=str(payload.get("question_id") or ""),
                    brick_ids=[str(item) for item in
                               payload.get("brick_ids") or []],
                    vision_hook=resolve_vision_hook(workspace)))
            else:
                self._json({"ok": False, "error": "Not Found"}, status=404)
        except (WorkspaceError, ContractError, BricksError, data.WebError,
                RuntimeError, ValueError, OSError) as exc:
            self._json({"ok": False,
                        "error": {"code": "request_failed",
                                  "message": str(exc)}}, status=400)
        except Exception as exc:  # noqa: BLE001
            self._json({"ok": False,
                        "error": {"code": "internal_error",
                                  "message": f"{type(exc).__name__}: {exc}"}},
                       status=500)


def create_web_server(data_dir: str | Path, *, host: str = "127.0.0.1",
                      port: int = 8765, require_token: bool = False,
                      token: str | None = None) -> WebServer:
    root = Path(data_dir).expanduser().resolve()
    effective_token = ""
    if require_token:
        effective_token = token or ensure_token(root)
    return WebServer((host, int(port)), root,
                     token=effective_token, require_token=require_token)


def serve(data_dir: str | Path, *, host: str = "127.0.0.1", port: int = 8765,
          lan: bool = False) -> int:
    if lan:
        host = "0.0.0.0"
    require_token = lan or host not in LOCAL_HOSTS
    server = create_web_server(data_dir, host=host, port=port,
                               require_token=require_token)
    actual = server.server_address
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
