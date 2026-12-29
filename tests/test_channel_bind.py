# -*- coding: utf-8 -*-
"""通道绑定码（工作台侧）与 Web Push 订阅/PWA 推送契约测试。"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, save_json  # noqa: E402
from src.web import channel_bind  # noqa: E402
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))


class ChannelBindUnitTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_generate_verify_consume_roundtrip(self):
        now = 1_700_000_000.0
        result = channel_bind.generate_bind_code(self.root, now=now)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["code"]), 6)
        self.assertTrue(result["code"].isdigit())
        self.assertEqual(result["ttl_sec"], 300)
        self.assertEqual(result["expires_at"], int(now) + 300)
        path = self.root / "state" / "channel_bind.json"
        raw = path.read_text(encoding="utf-8")
        self.assertNotIn(result["code"], raw, "明文绑定码不落盘")
        state = json.loads(raw)
        self.assertEqual(len(state["secret"]), 48)
        self.assertTrue(channel_bind.verify_bind_code(
            self.root, result["code"], now=now + 100))
        self.assertFalse(channel_bind.verify_bind_code(
            self.root, result["code"], now=now + 301))
        consumed = channel_bind.consume_bind_code(
            self.root, result["code"], "telegram", "chat-1", now=now + 120)
        self.assertTrue(consumed["ok"])
        state = json.loads(path.read_text(encoding="utf-8"))
        self.assertIn("chat-1", state["whitelist"]["telegram"])
        again = channel_bind.consume_bind_code(
            self.root, result["code"], "telegram", "chat-2", now=now + 121)
        self.assertFalse(again["ok"])

    def test_hash_algorithm_matches_shared_contract(self):
        import hashlib
        secret = "fixture-secret"
        code = "123456"
        expected = hashlib.sha256(
            ("%s:%s" % (secret, code)).encode("utf-8")).hexdigest()
        self.assertEqual(channel_bind.hash_bind_code(secret, code), expected)

    def test_expired_and_invalid_codes(self):
        now = 1_700_100_000.0
        result = channel_bind.generate_bind_code(self.root, now=now, ttl=300)
        self.assertFalse(channel_bind.verify_bind_code(
            self.root, result["code"], now=now + 300))
        self.assertFalse(channel_bind.verify_bind_code(
            self.root, "abcdef", now=now))
        self.assertEqual(channel_bind.active_codes(self.root, now=now + 10),
                         channel_bind.active_codes(self.root, now=now + 10))
        self.assertEqual(len(channel_bind.active_codes(
            self.root, now=now + 10)), 1)
        self.assertEqual(channel_bind.active_codes(
            self.root, now=now + 400), [])


class ChannelBridgeWebTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        (self.wb / "state").mkdir(exist_ok=True)
        save_json(self.wb / "state" / "plugins.json",
                  {"plugins": {"device_bridge": {"enabled": True}}})
        self.server = create_web_server(
            self.wb, host="localhost", port=0, require_token=True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://%s:%d" % (LOOPBACK, self.server.server_address[1])
        self.token = self.server.token

    def _get(self, path, headers=None):
        request = urllib.request.Request(
            self.base + path,
            headers={"Authorization": "Bearer " + self.token,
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

    def test_bind_code_endpoint_is_local_only(self):
        status, payload = self._post("/api/bridge/bind-code", {})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["code"]), 6)
        self.assertTrue(payload["code"].isdigit())
        self.assertEqual(payload["ttl_sec"], 300)
        self.assertTrue((self.wb / "state" / "channel_bind.json").is_file())
        self.assertTrue(channel_bind.verify_bind_code(
            self.wb, payload["code"]))
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post("/api/bridge/bind-code", {},
                       {"X-Forwarded-For": "203.0.113.9"})
        self.assertEqual(ctx.exception.code, 403)

    def test_web_push_key_and_subscribe(self):
        status, _headers, body = self._get("/api/bridge/web-push/key")
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertFalse(payload["configured"])
        save_json(self.wb / "state" / "web_push_vapid.json",
                  {"schema_version": "1.0", "public_key": "BFixtureKey"})
        status, _headers, body = self._get("/api/bridge/web-push/key")
        payload = json.loads(body)
        self.assertTrue(payload["configured"])
        self.assertEqual(payload["key"], "BFixtureKey")
        subscription = {
            "endpoint": "https://push.example/sub/device-1",
            "expirationTime": None,
            "keys": {"p256dh": "p256dh-key", "auth": "auth-key"},
        }
        status, result = self._post(
            "/api/bridge/web-push/subscribe", {"subscription": subscription})
        self.assertEqual(status, 200)
        self.assertTrue(result["ok"])
        self.assertEqual(result["count"], 1)
        stored = json.loads(
            (self.wb / "state" / "web_push_subscriptions.json")
            .read_text(encoding="utf-8"))
        self.assertEqual(stored["subscriptions"][0]["endpoint"],
                         subscription["endpoint"])
        self.assertEqual(stored["subscriptions"][0]["keys"]["auth"],
                         "auth-key")
        # duplicate endpoint updates in place
        status, result = self._post(
            "/api/bridge/web-push/subscribe", {"subscription": subscription})
        stored = json.loads(
            (self.wb / "state" / "web_push_subscriptions.json")
            .read_text(encoding="utf-8"))
        self.assertEqual(len(stored["subscriptions"]), 1)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post("/api/bridge/web-push/subscribe",
                       {"subscription": {"endpoint": "ftp://bad"}})
        self.assertEqual(ctx.exception.code, 400)

    def test_service_worker_push_and_click_handlers(self):
        _status, _headers, body = self._get("/sw.js")
        sw = body.decode("utf-8")
        for marker in ('addEventListener("push"', "showNotification",
                       'addEventListener("notificationclick"', "deep_link",
                       "client.navigate", "clients.openWindow",
                       "folioforge-shell-v21"):
            self.assertIn(marker, sw)
        _status, _headers, body = self._get("/")
        html = body.decode("utf-8")
        self.assertIn("/assets/app/main.js", html)
        _st_c, _hdr_c, core_body = self._get("/assets/app/core.js")
        self.assertEqual(_st_c, 200)
        core_js = core_body.decode("utf-8")
        for marker in ("settings-bind-code", "settings-push-enable",
                       "/api/bridge/bind-code", "/api/bridge/web-push/key",
                       "/api/bridge/web-push/subscribe"):
            self.assertIn(marker, html + "\n" + core_js)


if __name__ == "__main__":
    unittest.main()
