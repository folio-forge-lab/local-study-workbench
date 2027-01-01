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
from urllib.parse import parse_qs, urlsplit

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
        # 测试隔离：本机仓库根目录可能有未入库的 .env（固定隧道配置），
        # 单元测试只应读取本用例临时工作区内的 .env，避免环境串扰。
        def isolated_dotenv(root, key):
            try:
                if Path(root).resolve() != self.root.resolve():
                    return ""
                candidate = self.root / ".env"
                if not candidate.is_file():
                    return ""
                for line in candidate.read_text(
                        encoding="utf-8-sig", errors="replace").splitlines():
                    stripped = line.strip()
                    if not stripped or stripped.startswith("#") or \
                            "=" not in stripped:
                        continue
                    name, value = stripped.split("=", 1)
                    if name.strip() == key:
                        return value.strip().strip('"').strip("'")
            except OSError:
                pass
            return ""
        dotenv_patch = patch.object(bridge, "_dotenv_value",
                                    side_effect=isolated_dotenv)
        dotenv_patch.start()
        self.addCleanup(dotenv_patch.stop)
        # 进程环境同样隔离：本机 .env / shell 可能注入固定隧道变量，
        # 不能让它们越过用例自己的临时配置。
        env_patch = patch.dict(os.environ, {}, clear=False)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        for key in ("WORKBENCH_TUNNEL_NAMED", "STUDY_TUNNEL_NAMED_URL"):
            os.environ.pop(key, None)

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

    def _fake_tunnel(self, url="https://first.trycloudflare.example",
                     status="running"):
        class FakeTunnel:
            port = 8765

            def __init__(self):
                self.url = url
                self.status = status
                self.started = 0
                self.stopped = 0

            def start(self):
                self.started += 1
                self.status = "starting"
                return {"ok": True, "started": True}

            def stop(self):
                self.stopped += 1
                self.status = "stopped"
                self.url = ""
                return {"ok": True, "status": "stopped"}

            def status_payload(self, token=""):
                pairing = self.url + "/" if self.url else ""
                if pairing and token:
                    pairing += "?token=" + urllib.parse.quote(token)
                return {"ok": True, "status": self.status, "url": self.url,
                        "pairing_url": pairing, "qr_svg": ""}
        return FakeTunnel()

    def test_bridge_endpoints_priority_and_quick_tunnel_refresh(self):
        old = bridge.discover_addresses
        bridge.discover_addresses = lambda: {
            "lan": [TEST_LAN], "tailscale": ["100.64.0.2"]}
        self.addCleanup(setattr, bridge, "discover_addresses", old)
        save_json(self.root / "workspace.json",
                  {"device_bridge": {"named_tunnel_url": "named.example"}})
        fake = self._fake_tunnel()
        endpoints = bridge.build_endpoints(self.root, 8765,
                                           tunnel_manager=fake)
        self.assertEqual([item["kind"] for item in endpoints],
                         ["lan", "mesh", "tunnel_named", "tunnel_quick"])
        self.assertEqual(endpoints[2]["url"], "https://named.example")
        priorities = [item["priority"] for item in endpoints]
        self.assertEqual(priorities, sorted(priorities))
        named_ep = [item for item in endpoints
                    if item["kind"] == "tunnel_named"][0]
        quick_ep = [item for item in endpoints
                    if item["kind"] == "tunnel_quick"][0]
        self.assertEqual(named_ep["priority"], 3)
        self.assertGreater(quick_ep["priority"], named_ep["priority"])
        self.assertEqual(endpoints[-1]["url"],
                         "https://first.trycloudflare.example")
        fake.url = "https://second.trycloudflare.example"
        refreshed = bridge.build_endpoints(self.root, 8765,
                                           tunnel_manager=fake)
        self.assertEqual(refreshed[-1]["url"],
                         "https://second.trycloudflare.example")
        fake.status = "stopped"
        stopped = bridge.build_endpoints(self.root, 8765,
                                         tunnel_manager=fake)
        self.assertNotIn("tunnel_quick", [item["kind"] for item in stopped])
        decoded = bridge.decode_bridge_param(
            bridge.encode_bridge_param(endpoints))
        self.assertEqual([item["url"] for item in decoded],
                         [item["url"] for item in endpoints])

    def test_network_payload_endpoints_and_bridge_param(self):
        old = bridge.discover_addresses
        bridge.discover_addresses = lambda: {
            "lan": [TEST_LAN], "tailscale": ["100.64.0.2"]}
        self.addCleanup(setattr, bridge, "discover_addresses", old)
        payload = bridge.network_payload(
            Workspace.open(self.root), {"port": ["8765"]})
        self.assertEqual([item["kind"] for item in payload["endpoints"]],
                         ["lan", "mesh"])
        query = parse_qs(urlsplit(payload["pairing_url"]).query)
        self.assertEqual(query["token"][0], payload["token"])
        decoded = bridge.decode_bridge_param(query["bridge"][0])
        self.assertEqual(decoded[0]["url"],
                         "http://" + TEST_LAN + ":8765")
        self.assertEqual(decoded[1]["url"], "http://100.64.0.2:8765")

    def test_tunnel_payload_embeds_dynamic_quick_endpoint(self):
        old_discover = bridge.discover_addresses
        bridge.discover_addresses = lambda: {"lan": [TEST_LAN],
                                             "tailscale": []}
        self.addCleanup(setattr, bridge, "discover_addresses", old_discover)
        fake = self._fake_tunnel()
        old_tunnel = bridge._tunnel_for
        bridge._tunnel_for = lambda workspace, query=None: fake
        self.addCleanup(setattr, bridge, "_tunnel_for", old_tunnel)
        (self.root / "state" / "web_token.txt").write_text(
            "tok123\n", encoding="utf-8")
        payload = bridge._tunnel_payload(Workspace.open(self.root))
        self.assertEqual(payload["endpoints"][-1]["kind"], "tunnel_quick")
        self.assertEqual(payload["endpoints"][-1]["url"],
                         "https://first.trycloudflare.example")
        self.assertIn("bridge=", payload["pairing_url"])
        fake.url = "https://second.trycloudflare.example"
        payload2 = bridge._tunnel_payload(Workspace.open(self.root))
        self.assertEqual(payload2["endpoints"][-1]["url"],
                         "https://second.trycloudflare.example")
        self.assertIn("second.trycloudflare.example",
                      payload2["pairing_url"])

    def test_sse_generator_emits_heartbeat_frame(self):
        bridge._SSE_ACTIVE = 0
        save_json(self.root / "state" / "plugins.json",
                  {"plugins": {"device_bridge": {"enabled": True}}})
        old = bridge.HEARTBEAT_SEC
        bridge.HEARTBEAT_SEC = 0.0
        self.addCleanup(setattr, bridge, "HEARTBEAT_SEC", old)
        gen = bridge._event_stream(self.root, interval=0.2)
        self.assertIn("event: ready", next(gen))
        frame = next(gen)
        self.assertIn("event: heartbeat", frame)
        self.assertIn("heartbeat_sec", frame)
        gen.close()

    def _clean_named_env(self):
        # setUp 已统一隔离进程环境并在 teardown 还原；这里只清掉当前用例显式设置的值。
        for key in ("WORKBENCH_TUNNEL_NAMED", "STUDY_TUNNEL_NAMED_URL"):
            os.environ.pop(key, None)

    def test_named_tunnel_reads_env_dotenv_and_state_config(self):
        self._clean_named_env()
        old_discover = bridge.discover_addresses
        bridge.discover_addresses = lambda: {"lan": [TEST_LAN],
                                             "tailscale": []}
        self.addCleanup(setattr, bridge, "discover_addresses", old_discover)
        self.assertEqual(bridge._named_tunnel_url(self.root), "")
        # 1) 本地 state 配置文件
        (self.root / "state" / "device_bridge").mkdir(parents=True,
                                                      exist_ok=True)
        save_json(self.root / "state" / "device_bridge" / "config.json",
                  {"named_tunnel_url": "https://state-config.example"})
        self.assertEqual(bridge._named_tunnel_url(self.root),
                         "https://state-config.example")
        self.assertTrue(bridge.quick_tunnel_suppressed(self.root))
        # 2) 本地 .env（未入库）优先于 state 配置
        (self.root / ".env").write_text(
            "# local only\nWORKBENCH_TUNNEL_NAMED=\"https://dotenv-named.example/\"\n",
            encoding="utf-8")
        self.assertEqual(bridge._named_tunnel_url(self.root),
                         "https://dotenv-named.example")
        self.assertTrue(bridge.quick_tunnel_suppressed(self.root))
        # 3) 进程环境变量优先于 .env
        os.environ["WORKBENCH_TUNNEL_NAMED"] = "https://process-env.example"
        self.assertEqual(bridge._named_tunnel_url(self.root),
                         "https://process-env.example")
        # 4) state/device_bridge/named_tunnel.json 也可配置
        os.environ.pop("WORKBENCH_TUNNEL_NAMED", None)
        (self.root / ".env").unlink()
        (self.root / "state" / "device_bridge" / "config.json").unlink()
        save_json(self.root / "state" / "device_bridge" / "named_tunnel.json",
                  {"url": "https://state-file.example"})
        self.assertEqual(bridge._named_tunnel_url(self.root),
                         "https://state-file.example")
        # 非 https / 非法字符串不触发临时隧道抑制
        os.environ["WORKBENCH_TUNNEL_NAMED"] = "http://plain-http.example"
        self.assertFalse(bridge.quick_tunnel_suppressed(self.root))
        os.environ["WORKBENCH_TUNNEL_NAMED"] = "https://bad url"
        self.assertEqual(bridge._named_tunnel_url(self.root),
                         "https://state-file.example")
        os.environ.pop("WORKBENCH_TUNNEL_NAMED", None)
        endpoints = bridge.build_endpoints(self.root, 8765,
                                           tunnel_manager=self._fake_tunnel())
        named = [item for item in endpoints
                 if item["kind"] == "tunnel_named"][0]
        quick = [item for item in endpoints
                 if item["kind"] == "tunnel_quick"][0]
        self.assertEqual(named["priority"], 3)
        self.assertGreater(quick["priority"], 3)
        self.assertEqual(named["url"], "https://state-file.example")

    def test_post_tunnel_start_skips_quick_tunnel_when_named_configured(self):
        self._clean_named_env()
        old_discover = bridge.discover_addresses
        bridge.discover_addresses = lambda: {"lan": [TEST_LAN],
                                             "tailscale": []}
        self.addCleanup(setattr, bridge, "discover_addresses", old_discover)
        os.environ["WORKBENCH_TUNNEL_NAMED"] = "https://fixed-tunnel.example"
        (self.root / "state").mkdir(parents=True, exist_ok=True)
        (self.root / "state" / "web_token.txt").write_text(
            "tok-tray\n", encoding="utf-8")
        fake = self._fake_tunnel(status="stopped")
        old_tunnel = bridge._tunnel_for
        bridge._tunnel_for = lambda workspace, query=None: fake
        self.addCleanup(setattr, bridge, "_tunnel_for", old_tunnel)
        payload = bridge.post_tunnel_start(Workspace.open(self.root), {})
        self.assertEqual(fake.started, 0, "固定域名隧道已配置时不得拉起 quick tunnel")
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["skipped"])
        self.assertEqual(payload["reason"], "named_tunnel_configured")
        self.assertTrue(payload["quick_suppressed"])
        self.assertEqual(payload["named_tunnel_url"],
                         "https://fixed-tunnel.example")
        self.assertIn("fixed-tunnel.example", payload["named_pairing_url"])
        self.assertIn("token=tok-tray", payload["named_pairing_url"])
        self.assertIn("bridge=", payload["named_pairing_url"])
        kinds = [item["kind"] for item in payload["endpoints"]]
        self.assertIn("tunnel_named", kinds)
        named = [item for item in payload["endpoints"]
                 if item["kind"] == "tunnel_named"][0]
        self.assertEqual(named["priority"], 3)
        # 未配置固定域名（或只配了非 https）时才允许手动拉起 quick tunnel
        os.environ["WORKBENCH_TUNNEL_NAMED"] = "http://not-https.example"
        fake2 = self._fake_tunnel(status="stopped")
        bridge._tunnel_for = lambda workspace, query=None: fake2
        bridge.post_tunnel_start(Workspace.open(self.root), {})
        self.assertEqual(fake2.started, 1)
        os.environ.pop("WORKBENCH_TUNNEL_NAMED", None)
        fake3 = self._fake_tunnel(status="stopped")
        bridge._tunnel_for = lambda workspace, query=None: fake3
        bridge.post_tunnel_start(Workspace.open(self.root), {})
        self.assertEqual(fake3.started, 1)
        # 若此前有运行中的 quick tunnel，配置固定域名后 start 会将其停掉
        os.environ["WORKBENCH_TUNNEL_NAMED"] = "https://fixed-tunnel.example"
        fake4 = self._fake_tunnel(url="https://old-quick.trycloudflare.example",
                                  status="running")
        bridge._tunnel_for = lambda workspace, query=None: fake4
        result = bridge._tunnel_payload(Workspace.open(self.root))
        self.assertTrue(result["quick_suppressed"])
        self.assertIn("named_pairing_url", result)
        self.assertIn("named_qr_svg", result)
        bridge.post_tunnel_start(Workspace.open(self.root), {})
        self.assertEqual(fake4.stopped, 1)

    def test_network_payload_and_ping_expose_named_tunnel_priority(self):
        self._clean_named_env()
        old_discover = bridge.discover_addresses
        bridge.discover_addresses = lambda: {"lan": [TEST_LAN],
                                             "tailscale": []}
        self.addCleanup(setattr, bridge, "discover_addresses", old_discover)
        os.environ["WORKBENCH_TUNNEL_NAMED"] = "https://fixed-tunnel.example"
        fake = self._fake_tunnel(status="stopped")
        old_tunnel = bridge._tunnel_for
        bridge._tunnel_for = lambda workspace, query=None: fake
        self.addCleanup(setattr, bridge, "_tunnel_for", old_tunnel)
        payload = bridge.network_payload(Workspace.open(self.root),
                                         {"port": ["8765"]})
        self.assertEqual(payload["named_tunnel_url"],
                         "https://fixed-tunnel.example")
        self.assertTrue(payload["quick_tunnel_suppressed"])
        kinds = [item["kind"] for item in payload["endpoints"]]
        self.assertEqual(kinds, ["lan", "tunnel_named"])
        named = payload["endpoints"][1]
        self.assertEqual(named["priority"], 3)
        query = parse_qs(urlsplit(payload["pairing_url"]).query)
        decoded = bridge.decode_bridge_param(query["bridge"][0])
        self.assertEqual([row["kind"] for row in decoded],
                         ["lan", "tunnel_named"])
        ping = bridge.get_bridge_ping(Workspace.open(self.root), None,
                                      {"port": ["8765"]})
        self.assertTrue(ping["quick_tunnel_suppressed"])
        self.assertEqual(ping["endpoints"][1]["kind"], "tunnel_named")
        self.assertEqual(ping["endpoints"][1]["priority"], 3)


class _FakeTunnelProc:
    def __init__(self, lines, block=True):
        self.pid = 424242
        self._returncode = None
        self.terminated = False
        self._block = block
        self.stdout = self._stream(lines)

    def _stream(self, lines):
        for line in lines:
            yield line
        while self._block and not self.terminated:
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

    def test_command_forces_http2_and_ipv4(self):
        manager = self._manager()
        command = manager._command("cloudflared")
        self.assertIn("--protocol", command)
        self.assertEqual(command[command.index("--protocol") + 1], "http2")
        self.assertIn("--edge-ip-version", command)
        self.assertEqual(command[command.index("--edge-ip-version") + 1], "4")

    def test_binary_probe_rejects_nonzero_exit(self):
        manager = self._manager()
        completed = SimpleNamespace(returncode=7, stdout="",
                                    stderr="not a cloudflared binary")
        with patch.object(tunnel_mod.subprocess, "run",
                          return_value=completed):
            ok, detail = manager._probe_binary("cloudflared")
        self.assertFalse(ok)
        self.assertIn("not a cloudflared binary", detail)

    def test_invalid_cache_is_deleted_before_redownload(self):
        manager = self._manager()
        asset = "cloudflared-windows-amd64.exe"
        cache = manager.state_dir / asset
        manager.state_dir.mkdir(parents=True)
        cache.write_bytes(b"0" * (tunnel_mod.BINARY_MIN_BYTES + 32))
        with patch.object(tunnel_mod, "_asset_name", return_value=asset), \
                patch.object(tunnel_mod.TunnelManager, "_probe_binary",
                             return_value=(False, "损坏")) as probe, \
                patch.object(tunnel_mod.TunnelManager, "_urlopen",
                             side_effect=RuntimeError("offline")):
            with self.assertRaises(tunnel_mod.TunnelError):
                manager._ensure_binary()
        self.assertFalse(cache.exists())
        probe.assert_called()

    def test_download_rejects_invalid_binary(self):
        manager = self._manager()

        class Response:
            headers = {"Content-Length": "64"}

            def __init__(self):
                self._sent = False

            def read(self, _size=0):
                if self._sent:
                    return b""
                self._sent = True
                return b"x" * 64

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        asset = "cloudflared-windows-amd64.exe"
        with patch.object(tunnel_mod, "_asset_name", return_value=asset), \
                patch.object(tunnel_mod, "BINARY_MIN_BYTES", 16), \
                patch.object(tunnel_mod.TunnelManager, "_urlopen",
                             return_value=Response()), \
                patch.object(tunnel_mod.TunnelManager, "_probe_binary",
                             return_value=(False, "bad download")):
            with self.assertRaises(tunnel_mod.TunnelError):
                manager._ensure_binary()
        self.assertFalse((manager.state_dir / asset).exists())

    def test_download_uses_system_proxy(self):
        manager = self._manager()
        proxies = {"http": "http://proxy.example:8080",
                   "https": "http://proxy.example:8080"}
        with patch.object(tunnel_mod, "_system_proxies",
                          return_value=proxies), \
                patch.object(tunnel_mod.urllib.request, "ProxyHandler") as handler, \
                patch.object(tunnel_mod.urllib.request, "build_opener") as build:
            build.return_value.open.return_value = "response"
            result = manager._urlopen(object())
        self.assertEqual(result, "response")
        handler.assert_called_once_with(proxies)
        build.assert_called_once_with(handler.return_value)
        build.return_value.open.assert_called_once()

    def test_child_env_injects_proxy_and_local_bypass(self):
        manager = self._manager()
        proxies = {"http": "http://proxy.example:8080",
                   "https": "http://proxy.example:8080"}
        clean = {key: value for key, value in os.environ.items()
                 if key.casefold() not in
                 {"https_proxy", "http_proxy", "no_proxy"}}
        with patch.dict(os.environ, clean, clear=True), \
                patch.object(tunnel_mod, "_system_proxies",
                             return_value=proxies):
            env = manager._child_env()
        self.assertEqual(env["HTTPS_PROXY"], proxies["https"])
        self.assertEqual(env["HTTP_PROXY"], proxies["http"])
        self.assertIn("127.0.0.1", env["NO_PROXY"])
        self.assertIn("localhost", env["NO_PROXY"])

    def test_child_env_keeps_existing_proxy(self):
        manager = self._manager()
        env = {"HTTPS_PROXY": "http://existing.example:9000",
               "HTTP_PROXY": "http://existing.example:9000",
               "NO_PROXY": "example.test"}
        with patch.dict(os.environ, env, clear=True), \
                patch.object(tunnel_mod, "_system_proxies",
                             return_value={"https": "http://other.example"}):
            result = manager._child_env()
        self.assertEqual(result["HTTPS_PROXY"], env["HTTPS_PROXY"])
        self.assertEqual(result["HTTP_PROXY"], env["HTTP_PROXY"])
        self.assertEqual(result["NO_PROXY"], env["NO_PROXY"])

    def test_exit_before_url_reports_last_logs(self):
        fake = _FakeTunnelProc([
            "INF old line 1",
            "INF old line 2",
            "ERR failed to request quick Tunnel",
            "ERR quick tunnel provisioning failed with status 429",
            "ERR proxyconnect tcp: connection refused",
            "ERR quic handshake timeout",
            "ERR retrying with http2",
            "ERR giving up",
        ], block=False)
        manager = self._manager()
        with patch.object(tunnel_mod.TunnelManager, "_ensure_binary",
                          return_value="cloudflared"), \
                patch.object(tunnel_mod.subprocess, "Popen",
                             return_value=fake):
            manager.start()
            self.assertTrue(self._wait(lambda: manager.status == "error"))
        payload = manager.status_payload()
        self.assertIn("已退出", payload["error"])
        self.assertIn("429", payload["error"])
        lines = payload["error_detail"].splitlines()
        self.assertGreaterEqual(len(lines), 3)
        self.assertLessEqual(len(lines), 5)
        self.assertIn("giving up", lines[-1])


class TunnelProxyTests(unittest.TestCase):
    def test_parse_proxy_server_forms(self):
        parsed = tunnel_mod._parse_proxy_server("proxy.example:8080")
        self.assertEqual(parsed["http"], "http://proxy.example:8080")
        self.assertEqual(parsed["https"], "http://proxy.example:8080")
        parsed = tunnel_mod._parse_proxy_server(
            "http=proxy.example:8080;https=secure.example:8443")
        self.assertEqual(parsed["http"], "http://proxy.example:8080")
        self.assertEqual(parsed["https"], "http://secure.example:8443")

    def test_system_proxy_reads_environment_shape(self):
        with patch.object(tunnel_mod, "_windows_registry_proxies",
                          return_value={}), \
                patch.object(tunnel_mod.urllib.request, "getproxies",
                             return_value={"https": "proxy.example:8443"}):
            proxies = tunnel_mod._system_proxies()
        self.assertEqual(proxies["https"], "http://proxy.example:8443")
        self.assertEqual(proxies["http"], "http://proxy.example:8443")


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
        self.assertEqual(manifest["theme_color"], "#f5f7fb")
        self.assertEqual(manifest["background_color"], "#f5f7fb")
        self.assertIn("standalone", manifest["display_override"])
        self.assertTrue(manifest["shortcuts"])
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
        parts = [body.decode("utf-8")]
        for mod in ("/assets/styles/layout.css", "/assets/styles/mobile.css",
                    "/assets/app/core.js", "/assets/app/main.js"):
            m_status, _m_headers, m_body = self._get(mod)
            self.assertEqual(m_status, 200)
            parts.append(m_body.decode("utf-8"))
        html = "\n".join(parts)
        self.assertIn('id="mobile-nav"', html)
        self.assertIn('id="tablet-workspace"', html)
        self.assertIn("layout-", html)
        self.assertIn("folioforge_client_id", html)
        self.assertIn("history.replaceState", html)
        self.assertIn("db-switch", html)
        self.assertIn("db-log", html)
        self.assertIn("deviceHeartbeatAllowed", html)
        self.assertIn("startDevicePolling", html)
        self.assertIn("devicePollTimer", html)
        self.assertIn("deviceEventReadyTimer", html)
        self.assertIn("viewport-fit=cover", html)
        self.assertIn("apple-mobile-web-app-status-bar-style", html)
        self.assertIn("mobile-web-app-capable", html)
        self.assertIn('name="theme-color"', html)
        self.assertIn("max-width:767px", html)
        self.assertIn("env(safe-area-inset-top)", html)
        self.assertIn("env(safe-area-inset-bottom)", html)
        self.assertIn('id="mobile-more-toggle"', html)
        self.assertIn('id="mobile-sheet"', html)
        self.assertIn('id="affairs-aside-toggle"', html)
        self.assertIn("openMobileMenu", html)
        self.assertIn("pdf-mobile-full", html)
        self.assertIn("pdf-mobile-more", html)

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
        self.assertIn("TUNNEL.error_detail", source)
        self.assertIn("db-log", source)

    def test_bridge_ping_endpoint_and_cors_preflight(self):
        status, headers, body = self._get("/api/bridge/ping")
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["service"], "folioforge-web")
        kinds = [item["kind"] for item in payload["endpoints"]]
        self.assertIn("lan", kinds)
        self.assertEqual(kinds, sorted(
            kinds, key=lambda kind: bridge.ENDPOINT_KINDS.index(kind)))
        request = urllib.request.Request(
            self.base + "/api/bridge/ping", method="OPTIONS",
            headers={"Origin": "http://phone.example",
                     "Access-Control-Request-Method": "GET",
                     "Access-Control-Request-Headers": "authorization"})
        with urllib.request.urlopen(request, timeout=10) as response:
            self.assertEqual(response.status, 204)
            self.assertEqual(
                response.headers.get("Access-Control-Allow-Origin"),
                "http://phone.example")
            self.assertIn("Authorization",
                          response.headers.get("Access-Control-Allow-Headers") or "")
        status, headers, _body = self._get(
            "/api/bridge/ping", {"Origin": "http://phone.example"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"),
                         "http://phone.example")

    def test_idempotency_key_replays_post_response(self):
        save_json(self.wb / "state" / "plugins.json", {
            "plugins": {"device_bridge": {"enabled": True},
                        "quick_inbox": {"enabled": True}}})
        payload = {"content": "幂等剪藏测试", "tags": ""}
        first = self._post("/api/clips", payload,
                           {"Idempotency-Key": "idem-test-1"})
        second = self._post("/api/clips", payload,
                            {"Idempotency-Key": "idem-test-1"})
        self.assertEqual(first, second)
        _status, _headers, body = self._get(
            "/api/clips?include_archived=1")
        rows = [clip for clip in json.loads(body).get("clips", [])
                if clip.get("content") == "幂等剪藏测试"]
        self.assertEqual(len(rows), 1)

    def test_bridge_router_asset_and_offline_diag_sw(self):
        status, headers, body = self._get("/assets/bridge-router.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers.get("Content-Type", ""))
        self.assertIn("BridgeRouter", body.decode("utf-8"))
        status, _headers, body = self._get("/sw.js")
        sw = body.decode("utf-8")
        for marker in ("/offline-diag", "429 限流", "100.64.0.0/10",
                       "PC 服务未启动/已休眠", "局域网/Tailscale 未通",
                       "OFFLINE_DIAG", "indexedDB"):
            self.assertIn(marker, sw)
        status, _headers, body = self._get("/")
        parts = [body.decode("utf-8")]
        for mod in ("/assets/app/core.js", "/assets/app/main.js"):
            m_status, _m_headers, m_body = self._get(mod)
            self.assertEqual(m_status, 200)
            parts.append(m_body.decode("utf-8"))
        html = "\n".join(parts)
        for marker in ("/assets/bridge-router.js", "bridgeFetch",
                       "BridgeRouterCore", "enqueueOutbox", "heartbeat",
                       "22000", "visibilitychange", "outboxEligible",
                       "deviceEventWatchdog", "scheduleDevicePoll",
                       "createForegroundSync", "FOREGROUND_SYNC_DEBOUNCE_MS",
                       "runForegroundInstantSync", "refreshInfoFeedUnread",
                       "/api/info_feed?summary=1", "Promise.all",
                       "autoListeners: false",
                       'window.addEventListener("online"'):
            self.assertIn(marker, html)

    def test_pairing_entry_button_and_modal_markup(self):
        status, _headers, body = self._get("/")
        parts = [body.decode("utf-8")]
        for mod in ("/assets/styles/layout.css", "/assets/styles/mobile.css",
                    "/assets/app/core.js", "/assets/app/main.js"):
            m_status, _m_headers, m_body = self._get(mod)
            self.assertEqual(m_status, 200)
            parts.append(m_body.decode("utf-8"))
        html = "\n".join(parts)
        self.assertIn('id="pairing-toggle"', html)
        self.assertIn("手机访问 / 配对码", html)
        self.assertIn('id="service-status"', html)
        self.assertLess(html.index('id="service-status"'),
                        html.index('id="pairing-toggle"'),
                        "配对码按钮应紧邻系统健康状态指示器")
        # 顶部入口在窄屏（layout-mobile）下不被折叠隐藏
        self.assertIn(".layout-mobile .top-actions>#pairing-toggle{display:inline-flex",
                      html)
        self.assertIn(".pairing-short", html)
        # 独立配对模态框（与「系统健康监控」抽屉区分）
        for marker in ("openPairingModal", 'showModal("手机访问 / 配对码"',
                       "data-pairing-copy-main", "一键复制链接",
                       "各链路状态", "data-pairing-copy-endpoint",
                       "data-pairing-status", "/api/bridge/ping",
                       "固定域名隧道优先", "data-pairing-bind-code",
                       "轮换访问密钥", "data-pairing-rotate",
                       "data-pairing-grace", "token_grace_active",
                       'showModal("手机访问 / 配对码"'):
            self.assertIn(marker, html)
        self.assertNotIn('openDrawer("手机访问', html)
        # 设置面板内也完整渲染二维码与生成通道绑定码按钮
        for marker in ("settingsPairingHtml", "多端伴侣 · 手机访问 / 配对码",
                       "多链路配对二维码", "settings-copy-pairing",
                       "settings-open-pairing", "settings-bind-code",
                       "生成通道绑定码", "settings-push-enable",
                       "settings-rotate-token", "settings-grace",
                       "token_grace_active"):
            self.assertIn(marker, html)

    def test_device_bridge_settings_panel_renders_qr_and_bind_code(self):
        plugin_source = (ROOT / "plugins" / "device_bridge" / "web"
                         / "settings.js").read_text(encoding="utf-8")
        bundle_source = (ROOT / "registry" / "bundles" / "device_bridge"
                         / "web" / "settings.js").read_text(encoding="utf-8")
        self.assertEqual(plugin_source, bundle_source)
        for marker in ("qrBox(", "data-db-bind-code", "生成通道绑定码",
                       "/api/bridge/bind-code", "data-db-bind-result",
                       "固定域名隧道已配置", "WORKBENCH_TUNNEL_NAMED",
                       "named_pairing_url", "quick_suppressed",
                       "data-db-named-copy", "轮换访问密钥",
                       "data-db-grace", "grace_seconds", "token_policy",
                       "grace_until_at", "旧访问密钥"):
            self.assertIn(marker, plugin_source)

    def test_ping_and_tunnel_start_with_named_tunnel_env(self):
        fake = SimpleNamespace(port=8765, status="stopped", url="",
                               started=0)
        fake.status_payload = lambda token="": {
            "ok": True, "status": fake.status, "url": fake.url,
            "pairing_url": "", "qr_svg": "", "error": "",
            "error_detail": "", "pid": 0, "idle_timeout_sec": 1800,
        }
        fake.start = lambda: (setattr(fake, "started", fake.started + 1),
                              setattr(fake, "status", "starting"),
                              {"ok": True})[-1]
        fake.stop = lambda: {"ok": True, "status": "stopped"}
        env = patch.dict(os.environ, {
            "WORKBENCH_TUNNEL_NAMED": "https://fixed-tunnel.example"})
        env.start()
        self.addCleanup(env.stop)
        with patch.object(bridge, "_tunnel_for",
                          lambda workspace, query=None: fake):
            status, _headers, body = self._get("/api/bridge/ping?port=8765")
            ping = json.loads(body)
            self.assertEqual(status, 200)
            self.assertTrue(ping["quick_tunnel_suppressed"])
            named = [row for row in ping["endpoints"]
                     if row["kind"] == "tunnel_named"]
            self.assertEqual(len(named), 1)
            self.assertEqual(named[0]["priority"], 3)
            self.assertEqual(named[0]["url"], "https://fixed-tunnel.example")
            status, payload = self._post(
                "/api/device-bridge/tunnel/start?port=8765", {})
            self.assertTrue(payload["skipped"])
            self.assertEqual(payload["reason"], "named_tunnel_configured")
            self.assertEqual(fake.started, 0)
            self.assertEqual(payload["named_tunnel_url"],
                             "https://fixed-tunnel.example")
            self.assertIn("fixed-tunnel.example", payload["named_pairing_url"])
            kinds = [row["kind"] for row in payload["endpoints"]]
            self.assertIn("tunnel_named", kinds)
            status, _headers, body = self._get(
                "/api/device_bridge/network?port=8765")
            network = json.loads(body)
            self.assertTrue(network["quick_tunnel_suppressed"])
            self.assertEqual(network["named_tunnel_url"],
                             "https://fixed-tunnel.example")
            self.assertTrue(any(row["kind"] == "tunnel_named"
                                for row in network["endpoints"]))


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
