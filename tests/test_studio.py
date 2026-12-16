# -*- coding: utf-8 -*-
"""Note Studio 探测与静默唤醒的离线单元测试。"""
from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(ROOT))

from src.common import studio  # noqa: E402


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("localhost", 0))
        return int(sock.getsockname()[1])


class HealthHandler(BaseHTTPRequestHandler):
    service = "note-studio"

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        if self.path.split("?")[0] != "/api/health":
            self.send_response(404)
            self.end_headers()
            return
        body = json.dumps({"ok": True,
                           "service": self.service}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class StudioTests(unittest.TestCase):
    def _serve(self, service: str = "note-studio"):
        handler = type("Handler", (HealthHandler,), {"service": service})
        server = ThreadingHTTPServer(("localhost", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def test_probe_and_already_running(self) -> None:
        port = self._serve()
        self.assertIsNotNone(studio.probe_studio(port, timeout=2))
        result = studio.open_studio(port)
        self.assertTrue(result["ok"])
        self.assertTrue(result["ready"])
        self.assertEqual(result["status"], "already_running")
        self.assertIn(str(port), result["url"])

    def test_not_installed_returns_guidance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get(studio.STUDIO_HOME_ENV)
            os.environ[studio.STUDIO_HOME_ENV] = tmp
            try:
                result = studio.open_studio(_free_port())
            finally:
                if old is None:
                    os.environ.pop(studio.STUDIO_HOME_ENV, None)
                else:
                    os.environ[studio.STUDIO_HOME_ENV] = old
        self.assertTrue(result["ok"])
        self.assertFalse(result["ready"])
        self.assertEqual(result["status"], "studio_not_installed")
        self.assertIn("local-study-core", result["help"])

    def test_port_busy(self) -> None:
        port = self._serve(service="other-service")
        result = studio.open_studio(port, timeout=1)
        self.assertFalse(result["ready"])
        self.assertEqual(result["status"], "port_busy")

    def test_launch_uses_pythonw_and_no_browser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            launcher = home / "app_launcher.py"
            launcher.write_text("# fake launcher\n", encoding="utf-8")
            old = os.environ.get(studio.STUDIO_HOME_ENV)
            os.environ[studio.STUDIO_HOME_ENV] = tmp
            calls = {"count": 0}

            def fake_probe(port, timeout=0.8):
                calls["count"] += 1
                return {"ok": True, "service": "note-studio"} \
                    if calls["count"] >= 2 else None

            fake_process = SimpleNamespace(pid=123, poll=lambda: None)
            try:
                with patch.object(studio.subprocess, "Popen",
                                  return_value=fake_process) as popen, \
                        patch.object(studio, "probe_studio",
                                     side_effect=fake_probe):
                    result = studio.open_studio(_free_port(), timeout=2)
            finally:
                if old is None:
                    os.environ.pop(studio.STUDIO_HOME_ENV, None)
                else:
                    os.environ[studio.STUDIO_HOME_ENV] = old
        self.assertTrue(result["ready"])
        self.assertEqual(result["status"], "started")
        self.assertEqual(result["pid"], 123)
        command = popen.call_args.args[0]
        self.assertEqual(command[1], str(launcher))
        self.assertIn("--no-browser", command)
        self.assertIn("--port", command)
        self.assertEqual(popen.call_args.kwargs["cwd"], str(home))


if __name__ == "__main__":
    unittest.main()
