# -*- coding: utf-8 -*-
"""device_bridge：网卡过滤、Token 轮换、local-only、SSE、PWA 与会话隔离。"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, save_json, load_json  # noqa: E402

import plugins.device_bridge.plugin as bridge  # noqa: E402
from plugins.device_bridge import tunnel as tunnel_mod  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.gateway import preflight as preflight_mod  # noqa: E402
from src.gateway.router import CommandRouter  # noqa: E402
from src.web.page import PAGE  # noqa: E402
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))
TEST_LAN = ".".join(("192", "0", "2", "10"))
SUBNET_A = ".".join(("192", "0", "2", "0")) + "/24"
SUBNET_B = ".".join(("198", "51", "100", "0")) + "/24"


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
            ("Meta", "198.18.0.1"),
            ("Ethernet", "10.0.0.5"),
        ]
        found = bridge.discover_addresses(rows, primary="10.0.0.5")
        self.assertEqual(found["lan"], ["10.0.0.5", TEST_LAN])
        self.assertEqual(found["tailscale"], ["100.64.0.2"])
        self.assertNotIn("127.0.0.1", found["lan"])
        self.assertNotIn("198.18.0.1", found["lan"])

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

    def test_network_selected_address_for_remote_tab(self):
        tail = ".".join(("100", "100", "1", "2"))
        old = bridge.discover_addresses
        bridge.discover_addresses = lambda: {"lan": [TEST_LAN],
                                             "tailscale": [tail]}
        self.addCleanup(setattr, bridge, "discover_addresses", old)
        payload = bridge.network_payload(
            Workspace.open(self.root), {"port": ["8765"], "address": [tail]})
        self.assertEqual(payload["selected_url"],
                         "http://" + tail + ":8765")
        self.assertIn(tail, payload["pairing_url"])
        self.assertIn("<svg", payload["qr_svg"])


class _FakeTunnelProc:
    def __init__(self, lines):
        self.pid = 424242
        self._returncode = None
        self.terminated = False
        self.stdout = self._stream(lines)

    def _stream(self, lines):
        for line in lines:
            yield line
        while not self.terminated:
            time.sleep(0.01)
        return

    def poll(self):
        return self._returncode

    def terminate(self):
        self.terminated = True
        self._returncode = 0

    def wait(self, timeout=None):
        return self._returncode

    def kill(self):
        self.terminated = True
        self._returncode = -9


class TunnelManagerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _manager(self, **kwargs):
        return tunnel_mod.TunnelManager(self.root, port=8765, **kwargs)

    def _wait(self, predicate, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return True
            time.sleep(0.02)
        return False

    def test_start_stop_state_machine(self):
        fake = _FakeTunnelProc([
            "INF Requesting new quick Tunnel\n",
            "INF |  https://demo-device.trycloudflare.com  |\n",
        ])
        manager = self._manager()
        with patch.object(tunnel_mod.TunnelManager, "_ensure_binary",
                          return_value="cloudflared"), \
                patch.object(tunnel_mod.subprocess, "Popen", return_value=fake):
            first = manager.start()
            self.assertTrue(first["started"])
            self.assertTrue(self._wait(lambda: manager.status == "running"))
            again = manager.start()
            self.assertFalse(again["started"])
            payload = manager.status_payload(token="pair-token")
            self.assertEqual(payload["status"], "running")
            self.assertIn("https://demo-device.trycloudflare.com",
                          payload["pairing_url"])
            self.assertIn("token=pair-token", payload["pairing_url"])
            stopped = manager.stop()
        self.assertEqual(stopped["status"], "stopped")
        self.assertTrue(fake.terminated)
        self.assertEqual(manager.status_payload()["status"], "stopped")
        state = json.loads(
            (self.root / "state" / "device_bridge" / "tunnel.json")
            .read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "stopped")

    def test_stop_while_binary_prepares_never_spawns(self):
        release = threading.Event()

        def slow_binary():
            release.wait(2)
            return "cloudflared"

        manager = self._manager()
        with patch.object(tunnel_mod.TunnelManager, "_ensure_binary",
                          side_effect=slow_binary), \
                patch.object(tunnel_mod.subprocess, "Popen") as popen:
            manager.start()
            manager.stop()
            release.set()
            self.assertTrue(self._wait(lambda: manager._thread
                                       and not manager._thread.is_alive()))
            popen.assert_not_called()
        self.assertEqual(manager.status, "stopped")

    def test_recover_removes_stale_state(self):
        state_dir = self.root / "state" / "device_bridge"
        state_dir.mkdir(parents=True)
        (state_dir / "tunnel.json").write_text(json.dumps({
            "status": "running", "pid": 999999, "url": "https://old"}),
            encoding="utf-8")
        manager = self._manager()
        self.assertFalse((state_dir / "tunnel.json").exists())
        self.assertEqual(manager.status_payload()["status"], "stopped")


class PreflightTests(unittest.TestCase):
    def test_remote_scope_matching(self):
        covers = preflight_mod._remote_covers
        self.assertTrue(covers(["LocalSubnet"], "Private", "", False))
        self.assertFalse(covers(["LocalSubnet"], "Private", "", True))
        self.assertTrue(covers(["100.64.0.0/10"], "Public", "", True))
        self.assertTrue(covers(["100.64.0.0/255.192.0.0"], "Public", "",
                               True))
        self.assertTrue(covers(["100.64.0.0-100.127.255.255"], "Public", "",
                               True))
        self.assertTrue(covers([SUBNET_A], "Private", SUBNET_A, False))
        self.assertFalse(covers([SUBNET_B], "Private", SUBNET_A, False))

    def test_any_port_rule_covers_bridge_ports(self):
        rule = {"Profile": "Any", "LocalPort": ["Any"],
                "Remote": ["Any"]}
        with patch.object(preflight_mod, "_ps_json", return_value=[rule]), \
                patch.object(preflight_mod, "os", SimpleNamespace(name="nt")):
            state = preflight_mod._firewall_state("Public", SUBNET_A)
        self.assertTrue(state["covered"]["8765"])
        self.assertTrue(state["covered"]["8766"])

    def test_collect_preflight_flags_firewall(self):
        with patch.object(preflight_mod, "_web_bind",
                          return_value={"state": "running",
                                        "lan_binding": True, "port": 8765}), \
                patch.object(preflight_mod, "_active_network",
                             return_value={"supported": True,
                                           "category": "Public",
                                           "subnet": SUBNET_A}), \
                patch.object(preflight_mod, "_firewall_state",
                             return_value={"supported": True,
                                           "covered": {"8765": False,
                                                       "8766": False}}), \
                patch.object(preflight_mod, "os", SimpleNamespace(name="nt")):
            payload = preflight_mod.collect_preflight("/tmp/wb", "localhost")
        self.assertTrue(payload["needs_fix"])
        self.assertTrue(payload["needs_firewall"])
        self.assertFalse(payload["needs_lan_start"])
        self.assertTrue(payload["can_fix"])
        self.assertNotIn(SUBNET_A, json.dumps(payload, ensure_ascii=False))

    def test_fix_firewall_rule_generation(self):
        completed = SimpleNamespace(returncode=0, stdout="", stderr="")
        with patch.object(preflight_mod, "os", SimpleNamespace(name="nt")), \
                patch.object(preflight_mod.subprocess, "run",
                             return_value=completed) as run:
            result = preflight_mod.fix_firewall()
        self.assertTrue(result["ok"])
        command = run.call_args.args[0]
        launcher = base64.b64decode(command[-1]).decode("utf-16-le")
        match = re.search(r"'-EncodedCommand','([^']+)'", launcher)
        self.assertIsNotNone(match)
        inner = base64.b64decode(match.group(1)).decode("utf-16-le")
        self.assertIn("New-NetFirewallRule", inner)
        self.assertIn("-LocalPort 8765,8766", inner)
        self.assertIn("LocalSubnet", inner)
        self.assertIn("100.64.0.0/10", inner)
        self.assertNotIn(TEST_LAN, inner)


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
        self.assertIn("db-switch", html)
        self.assertIn("deviceHeartbeatAllowed", html)

    def test_tunnel_status_route_is_local_only(self):
        status, _headers, body = self._get(
            "/api/device-bridge/tunnel/status?port=8765")
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "stopped")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/device-bridge/tunnel/status?port=8765",
                      {"X-Forwarded-For": "203.0.113.9"})
        self.assertEqual(ctx.exception.code, 403)

    def test_tunnel_heartbeat_route(self):
        status, payload = self._post(
            "/api/device-bridge/tunnel/heartbeat", {})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["running"])

    def test_preflight_proxy_rejects_forwarded_clients(self):
        with patch.dict(os.environ, {"STUDY_GATEWAY_URL":
                                     "http://localhost:9"}, clear=False):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._get("/api/device-bridge/preflight",
                          {"CF-Connecting-IP": "203.0.113.9"})
            self.assertEqual(ctx.exception.code, 403)

    def test_settings_two_tab_copy(self):
        source = (ROOT / "registry" / "bundles" / "device_bridge" / "web"
                  / "settings.js").read_text(encoding="utf-8")
        self.assertIn("同一 Wi-Fi 直连", source)
        self.assertIn("外出 5G / 跨网访问", source)
        self.assertIn("手机与电脑连同一个 Wi-Fi，用系统相机扫码即用"
                      "（支持手机开启代理）", source)
        self.assertIn("开启临时公网链接（免配置）", source)
        self.assertIn("若手机开启了代理软件导致页面转圈，请临时关闭代理或"
                      "使用上方临时公网链接", source)
        self.assertIn("/api/device-bridge/preflight", source)
        self.assertIn("/api/device-bridge/fix-firewall", source)
        self.assertIn("/api/device-bridge/tunnel/start", source)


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
