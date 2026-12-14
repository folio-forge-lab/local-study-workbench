# -*- coding: utf-8 -*-
"""device_bridge：网卡过滤、Token 轮换、local-only、SSE、PWA 与会话隔离。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

import plugins.device_bridge.plugin as bridge  # noqa: E402
from _demo_support import copy_demo, save_json, load_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.gateway.router import CommandRouter  # noqa: E402
from src.web.page import PAGE  # noqa: E402
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))
TEST_LAN = ".".join(("192", "0", "2", "10"))


class DeviceBridgeUnitTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "state").mkdir(parents=True)

    def test_address_filtering_prioritizes_primary(self):
        rows = [
            ("Wi-Fi", TEST_LAN),
            ("vEthernet (WSL)", "172.20.0.1"),
            ("Tailscale", "100.64.0.2"),
            ("Loopback", "127.0.0.1"),
            ("Docker", "172.17.0.1"),
            ("Ethernet", "10.0.0.5"),
        ]
        found = bridge.discover_addresses(rows, primary="10.0.0.5")
        self.assertEqual(found["lan"], ["10.0.0.5", TEST_LAN])
        self.assertEqual(found["tailscale"], ["100.64.0.2"])
        self.assertNotIn("127.0.0.1", found["lan"])

    def test_service_port_defaults_and_validation(self):
        self.assertEqual(bridge._service_port({}), 8765)
        self.assertEqual(bridge._service_port({"port": [""]}), 8765)
        self.assertEqual(bridge._service_port({"port": ["99999"]}), 8765)
        self.assertEqual(bridge._service_port({"port": ["9000"]}), 9000)

    def test_network_payload_and_token_rotation(self):
        old = bridge.discover_addresses
        bridge.discover_addresses = lambda: {"lan": [TEST_LAN],
                                             "tailscale": []}
        self.addCleanup(setattr, bridge, "discover_addresses", old)
        first = bridge.network_payload(
            Workspace.open(self.root), {"port": ["8765"]})
        self.assertEqual(first["primary_url"], ("http://" + TEST_LAN + ":8765"))
        self.assertEqual(len(first["token"]), 32)
        self.assertIn("token=", first["pairing_url"])
        self.assertIn("<svg", first["qr_svg"])
        second = bridge.network_payload(
            Workspace.open(self.root), {"port": ["8765"]}, rotate=True)
        self.assertNotEqual(first["token"], second["token"])
        self.assertEqual((self.root / "state" / "web_token.txt")
                         .read_text(encoding="utf-8").strip(),
                         second["token"])

    def test_sse_generator_emits_changes_and_stops_when_disabled(self):
        bridge._SSE_ACTIVE = 0
        save_json(self.root / "state" / "plugins.json",
                  {"plugins": {"device_bridge": {"enabled": True}}})
        (self.root / "ddls.json").write_text("[]", encoding="utf-8")
        gen = bridge._event_stream(self.root, interval=0.2)
        first = next(gen)
        self.assertIn("event: ready", first)
        (self.root / "ddls.json").write_text("[{\"id\": 1}]", encoding="utf-8")
        second = next(gen)
        self.assertIn("event: ddl_changed", second)
        save_json(self.root / "state" / "plugins.json",
                  {"plugins": {"device_bridge": {"enabled": False}}})
        third = next(gen)
        self.assertIn("event: disabled", third)
        gen.close()
        self.assertEqual(bridge._SSE_ACTIVE, 0)

    def test_sse_connection_cap(self):
        bridge._SSE_ACTIVE = bridge.MAX_SSE_CLIENTS
        self.addCleanup(setattr, bridge, "_SSE_ACTIVE", 0)
        gen = bridge._event_stream(self.root, interval=0.2)
        self.assertIn("event: busy", next(gen))


class DeviceBridgeWebTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        (self.wb / "state").mkdir(exist_ok=True)
        save_json(self.wb / "state" / "plugins.json",
                  {"plugins": {"device_bridge": {"enabled": True}}})
        self._old_discover = bridge.discover_addresses
        bridge.discover_addresses = lambda: {"lan": [TEST_LAN],
                                             "tailscale": []}
        self.addCleanup(setattr, bridge, "discover_addresses",
                        self._old_discover)
        self.server = create_web_server(
            self.wb, host="localhost", port=0, require_token=True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://%s:%d" % (LOOPBACK, self.server.server_address[1])
        self.token = self.server.token

    def _get(self, path, headers=None):
        request = urllib.request.Request(
            self.base + path, headers={"Authorization": "Bearer " + self.token,
                                       **(headers or {})})
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.headers, response.read()

    def _post(self, path, payload, headers=None):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + self.token,
                     **(headers or {})},
            method="POST")
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_network_is_local_only(self):
        status, _headers, body = self._get("/api/device_bridge/network")
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertTrue(payload["urls"])
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/device_bridge/network",
                      {"X-Forwarded-For": "203.0.113.9"})
        self.assertEqual(ctx.exception.code, 403)

    def test_token_rotation_invalidates_old_token(self):
        old = self.token
        _status, payload = self._post(
            "/api/device_bridge/rotate-token?port=8765", {})
        new = payload["token"]
        self.assertNotEqual(old, new)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            request = urllib.request.Request(
                self.base + "/api/overview",
                headers={"Authorization": "Bearer " + old,
                         "X-Forwarded-For": "203.0.113.9"})
            urllib.request.urlopen(request, timeout=20)
        self.assertEqual(ctx.exception.code, 401)
        request = urllib.request.Request(
            self.base + "/api/overview",
            headers={"Authorization": "Bearer " + new,
                     "X-Forwarded-For": "203.0.113.9"})
        with urllib.request.urlopen(request, timeout=20) as response:
            self.assertEqual(response.status, 200)

    def test_pwa_manifest_and_sw(self):
        status, headers, body = self._get("/manifest.webmanifest")
        self.assertEqual(status, 200)
        self.assertIn("application/manifest+json", headers.get("Content-Type", ""))
        manifest = json.loads(body)
        self.assertEqual(manifest["start_url"], "/")
        self.assertTrue(manifest["icons"])
        status, headers, body = self._get("/sw.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers.get("Content-Type", ""))
        source = body.decode("utf-8")
        self.assertIn("skipWaiting", source)
        self.assertIn("/api/", source)

    def test_sse_route_streams_ready(self):
        request = urllib.request.Request(
            self.base + "/api/device_bridge/events",
            headers={"Authorization": "Bearer " + self.token})
        response = urllib.request.urlopen(request, timeout=20)
        try:
            line = response.readline().decode("utf-8")
            self.assertIn("event: ready", line)
        finally:
            response.close()

    def test_security_headers(self):
        status, headers, _body = self._get("/")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Referrer-Policy"), "no-referrer")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")

    def test_plugin_disabled_removes_routes(self):
        save_json(self.wb / "state" / "plugins.json",
                  {"plugins": {"device_bridge": {"enabled": False}}})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/device_bridge/events")
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/manifest.webmanifest")
        self.assertEqual(ctx.exception.code, 404)

    def test_mobile_and_tablet_page_markup(self):
        status, _headers, body = self._get("/")
        html = body.decode("utf-8")
        self.assertIn('id="mobile-nav"', html)
        self.assertIn('id="tablet-workspace"', html)
        self.assertIn("layout-", html)
        self.assertIn("folioforge_client_id", html)
        self.assertIn("history.replaceState", html)


class SessionIsolationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))

    def test_pending_actions_are_scoped_by_session(self):
        class Stub:
            def complete(self, prompt, *, system=""):
                return json.dumps({
                    "mode": "confirm", "tool": "ddl_add",
                    "args": {"course": "calculus-1", "title": "隔离测试",
                             "due": "2026-12-25 23:59"},
                    "summary": "新增待办", })
            def complete_messages(self, messages, *, system=""):
                return self.complete("", system=system)
        router = CommandRouter(Workspace.open(self.wb), llm=Stub())
        first = router.handle({"text": "加一条", "session": "web:alpha"})
        self.assertIsNotNone(first["confirm"])
        other = router.handle({"text": "确认", "session": "web:beta"})
        self.assertIn("没有待确认", other["message"])
        done = router.handle({"text": "确认", "session": "web:alpha"})
        self.assertIn("已执行", done["message"])

    def test_web_chat_history_is_scoped_by_client_id(self):
        env = patch.dict(os.environ, {"STUDY_GATEWAY_URL":
                                      "http://localhost:9"}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        server = create_web_server(self.wb, host="localhost", port=0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = "http://%s:%d" % (LOOPBACK, server.server_address[1])

        def post(payload):
            request = urllib.request.Request(
                base + "/api/chat",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST")
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))

        def get(query):
            with urllib.request.urlopen(base + "/api/chat" + query,
                                        timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))

        post({"message": "/status", "client_id": "alpha"})
        self.assertEqual(len(get("?client_id=alpha")["messages"]), 2)
        self.assertEqual(len(get("?client_id=beta")["messages"]), 0)


if __name__ == "__main__":
    unittest.main()
