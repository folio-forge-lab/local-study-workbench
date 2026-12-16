# -*- coding: utf-8 -*-
"""公网鉴权加固：失败限流锁定、回环豁免与访问 Token 轮换宽限。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, save_json  # noqa: E402
from src.web import auth_guard  # noqa: E402
from src.web.server import create_web_server  # noqa: E402
import plugins.device_bridge.plugin as bridge  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))
TEST_LAN = ".".join(("192", "0", "2", "10"))
REMOTE_A = "203.0.113.21"
REMOTE_B = "203.0.113.22"
REMOTE_C = "203.0.113.23"
REMOTE_D = "203.0.113.24"
REMOTE_E = "203.0.113.25"
REMOTE_F = "203.0.113.26"


class AuthRateLimiterUnitTests(unittest.TestCase):
    def test_five_failures_lock_for_fifteen_minutes_then_recover(self) -> None:
        clock = [1_000_000.0]
        limiter = auth_guard.AuthRateLimiter(now=lambda: clock[0])
        key = "source-a"
        for _ in range(4):
            self.assertEqual(limiter.record_failure(key), 0)
        self.assertEqual(limiter.retry_after(key), 0)
        # 连续第 5 次失败触发 15 分钟锁定（900 秒）
        self.assertEqual(limiter.record_failure(key), 900)
        self.assertEqual(limiter.retry_after(key), 900)
        # 锁定期间继续失败不延长，仍返回剩余时间
        clock[0] += 10
        self.assertEqual(limiter.record_failure(key), 890)
        self.assertEqual(limiter.retry_after(key), 890)
        # 窗口未过期仍锁定
        clock[0] += 889
        self.assertEqual(limiter.retry_after(key), 1)
        # 满 900 秒后自动解锁，连续失败计数已清零
        clock[0] += 1
        self.assertEqual(limiter.retry_after(key), 0)
        self.assertEqual(limiter.record_failure(key), 0)
        # 成功校验清零连续失败计数
        limiter.record_success(key)
        for _ in range(4):
            self.assertEqual(limiter.record_failure(key), 0)
        self.assertEqual(limiter.retry_after(key), 0)

    def test_failures_outside_window_do_not_accumulate(self) -> None:
        clock = [2_000_000.0]
        limiter = auth_guard.AuthRateLimiter(now=lambda: clock[0])
        key = "source-b"
        for _ in range(4):
            self.assertEqual(limiter.record_failure(key), 0)
        clock[0] += auth_guard.AUTH_FAIL_WINDOW_SEC + 1
        self.assertEqual(limiter.record_failure(key), 0)
        self.assertEqual(limiter.retry_after(key), 0)
        # 再失败 3 次（共 4 次窗口内）仍未锁定
        for _ in range(3):
            self.assertEqual(limiter.record_failure(key), 0)


class AuthSourceResolutionTests(unittest.TestCase):
    def test_direct_loopback_is_exempt(self) -> None:
        source, exempt = auth_guard.resolve_auth_source(LOOPBACK, {})
        self.assertEqual(source, LOOPBACK)
        self.assertTrue(exempt)
        source6, exempt6 = auth_guard.resolve_auth_source("::1", {})
        self.assertEqual(source6, "::1")
        self.assertTrue(exempt6)

    def test_forwarded_requests_from_loopback_use_real_source(self) -> None:
        source, exempt = auth_guard.resolve_auth_source(
            LOOPBACK, {"CF-Connecting-IP": REMOTE_A,
                       "X-Forwarded-For": REMOTE_B})
        self.assertEqual(source, REMOTE_A)
        self.assertFalse(exempt)
        source, exempt = auth_guard.resolve_auth_source(
            LOOPBACK, {"X-Forwarded-For": REMOTE_B + ", 10.0.0.2"})
        self.assertEqual(source, REMOTE_B)
        self.assertFalse(exempt)
        source, exempt = auth_guard.resolve_auth_source(
            LOOPBACK, {"x-forwarded-for": "not-an-ip"})
        self.assertTrue(source.startswith("proxy:"))
        self.assertFalse(exempt)
        source, exempt = auth_guard.resolve_auth_source(
            LOOPBACK, {"X-Forwarded-Host": "public.example"})
        self.assertTrue(source.startswith("proxy:"))
        self.assertFalse(exempt)

    def test_remote_peer_ignores_spoofed_forward_headers(self) -> None:
        remote = "192.0.2.50"
        source, exempt = auth_guard.resolve_auth_source(
            remote, {"CF-Connecting-IP": REMOTE_C,
                     "X-Forwarded-For": REMOTE_C})
        self.assertEqual(source, remote)
        self.assertFalse(exempt)


class TokenRotationUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "state").mkdir(parents=True)
        (self.root / "state" / "web_token.txt").write_text(
            "old-token-value\n", encoding="utf-8")

    def test_grace_configuration_and_hash_only_storage(self) -> None:
        self.assertEqual(auth_guard.normalize_grace_seconds("300"), 300)
        self.assertEqual(auth_guard.normalize_grace_seconds(None, default=60),
                         60)
        with self.assertRaises(ValueError):
            auth_guard.normalize_grace_seconds(-1)
        with self.assertRaises(ValueError):
            auth_guard.normalize_grace_seconds(3601)
        base_ts = 1_700_000_000.0
        with patch.dict(os.environ,
                        {auth_guard.TOKEN_GRACE_ENV: "120"}, clear=False):
            self.assertEqual(auth_guard.default_token_grace_seconds(), 120)
            result = auth_guard.rotate_access_token(
                self.root, now=base_ts)
        self.assertEqual(result["grace_seconds"], 120)
        self.assertTrue(result["grace_active"])
        self.assertEqual(result["grace_until_ts"], base_ts + 120)
        raw = (self.root / "state" / "web_token_rotation.json").read_text(
            encoding="utf-8")
        self.assertNotIn("old-token-value", raw)
        self.assertNotIn(result["token"], raw)
        state = auth_guard.load_rotation_state(self.root)
        self.assertEqual(len(state["previous_token_sha256"]), 64)
        self.assertTrue(auth_guard.is_previous_token_valid(
            state, "old-token-value", now=base_ts + 119))
        self.assertFalse(auth_guard.is_previous_token_valid(
            state, "old-token-value", now=base_ts + 120))
        self.assertFalse(auth_guard.is_previous_token_valid(
            state, "some-other-token", now=base_ts + 100))
        # 宽限为 0 时立即失效，不保留旧 Token 哈希
        immediate = auth_guard.rotate_access_token(
            self.root, grace_seconds=0, now=base_ts + 1000)
        self.assertFalse(immediate["grace_active"])
        state2 = auth_guard.load_rotation_state(self.root)
        self.assertEqual(state2["previous_token_sha256"], "")
        self.assertFalse(auth_guard.is_previous_token_valid(
            state2, result["token"], now=base_ts + 1001))
        # 环境变量非法时自动回退到立即失效
        with patch.dict(os.environ,
                        {auth_guard.TOKEN_GRACE_ENV: "not-a-number"},
                        clear=False):
            self.assertEqual(auth_guard.default_token_grace_seconds(), 0)
            fallback = auth_guard.rotate_access_token(
                self.root, now=base_ts + 2000)
        self.assertEqual(fallback["grace_seconds"], 0)
        self.assertFalse(fallback["grace_active"])


class AuthHardeningWebTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        (self.wb / "state").mkdir(exist_ok=True)
        save_json(self.wb / "state" / "plugins.json",
                  {"plugins": {"device_bridge": {"enabled": True}}})
        self._old_discover = bridge.discover_addresses
        bridge.discover_addresses = lambda: {"lan": [TEST_LAN],
                                             "tailscale": []}
        self.addCleanup(setattr, bridge, "discover_addresses",
                        self._old_discover)
        self.clock = [1_700_000_000.0]
        self.server = create_web_server(
            self.wb, host="localhost", port=0, require_token=True)
        self.server.auth_limiter = auth_guard.AuthRateLimiter(
            now=lambda: self.clock[0])
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://%s:%d" % (
            LOOPBACK, self.server.server_address[1])
        self.token = self.server.token

    def _call(self, path: str, *, token: str | None = None,
              forwarded: str | None = REMOTE_A, method: str = "GET",
              payload: dict | None = None,
              headers: dict | None = None):
        req_headers = dict(headers or {})
        if forwarded is not None:
            req_headers["X-Forwarded-For"] = forwarded
        if token is not None:
            req_headers["Authorization"] = "Bearer " + token
        data = None
        if method == "POST":
            data = json.dumps(payload if payload is not None else {}).encode(
                "utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        request = urllib.request.Request(
            self.base + path, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                raw = response.read()
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else None
                except (UnicodeDecodeError, json.JSONDecodeError):
                    body = raw.decode("utf-8", errors="replace")
                return response.status, response.headers, body
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                body = json.loads(raw.decode("utf-8")) if raw else None
            except (UnicodeDecodeError, json.JSONDecodeError):
                body = raw.decode("utf-8", errors="replace")
            return exc.code, exc.headers, body

    def test_five_failed_auth_attempts_trigger_429_lock(self) -> None:
        statuses = []
        headers = None
        body = None
        for _ in range(5):
            status, headers, body = self._call(
                "/api/overview", token="wrong-token", forwarded=REMOTE_A)
            statuses.append(status)
        self.assertEqual(statuses, [401, 401, 401, 401, 429])
        self.assertEqual(headers.get("Retry-After"), "900")
        self.assertEqual(body["error"]["code"], "rate_limited")
        # 锁定期间即使携带正确密钥也返回 429
        status, headers, _body = self._call(
            "/api/overview", token=self.token, forwarded=REMOTE_A)
        self.assertEqual(status, 429)
        self.assertEqual(headers.get("Retry-After"), "900")
        # 其他来源不受影响
        status, _headers, _body = self._call(
            "/api/overview", token=self.token, forwarded=REMOTE_B)
        self.assertEqual(status, 200)

    def test_lock_window_expiry_restores_access(self) -> None:
        for _ in range(5):
            status, headers, _body = self._call(
                "/api/overview", token="bad", forwarded=REMOTE_A)
        self.assertEqual(status, 429)
        self.clock[0] += auth_guard.AUTH_LOCK_SEC - 1
        status, headers, _body = self._call(
            "/api/overview", token=self.token, forwarded=REMOTE_A)
        self.assertEqual(status, 429)
        self.assertEqual(headers.get("Retry-After"), "1")
        self.clock[0] += 1
        status, _headers, _body = self._call(
            "/api/overview", token=self.token, forwarded=REMOTE_A)
        self.assertEqual(status, 200)
        # 恢复后重新计数：再连续失败 4 次仍为 401，第 5 次才再次锁定
        for _ in range(4):
            status, _headers, _body = self._call(
                "/api/overview", token="bad", forwarded=REMOTE_A)
            self.assertEqual(status, 401)
        status, headers, _body = self._call(
            "/api/overview", token="bad", forwarded=REMOTE_A)
        self.assertEqual(status, 429)
        self.assertEqual(headers.get("Retry-After"), "900")

    def test_pairing_query_validation_is_rate_limited(self) -> None:
        for _ in range(4):
            status, _headers, _body = self._call(
                "/?token=bad-pairing", forwarded=REMOTE_C)
            self.assertEqual(status, 401)
        status, headers, _body = self._call(
            "/?token=bad-pairing", forwarded=REMOTE_C)
        self.assertEqual(status, 429)
        self.assertEqual(headers.get("Retry-After"), "900")
        # 同一来源的后续配对链接（含正确 Token）仍被锁定
        status, _headers, body = self._call(
            "/?token=" + self.token, forwarded=REMOTE_C)
        self.assertEqual(status, 429)
        self.assertEqual(body["error"]["code"], "rate_limited")
        # 其他来源可正常配对并收到 Cookie
        status, headers, _body = self._call(
            "/?token=" + self.token, forwarded=REMOTE_D, headers=None)
        self.assertEqual(status, 200)
        self.assertIn("folioforge_token=",
                      headers.get("Set-Cookie", ""))

    def test_direct_loopback_is_exempt_but_proxy_requests_are_counted(self) -> None:
        for _ in range(8):
            status, _headers, _body = self._call(
                "/api/device_bridge/network?port=8765",
                token="wrong-local-token", forwarded=None)
            self.assertEqual(status, 200)
            status, _headers, _body = self._call(
                "/?token=wrong-local-token", forwarded=None)
            self.assertEqual(status, 200)
        self.assertEqual(self.server.auth_limiter.retry_after(LOOPBACK), 0)
        # 经本机反向代理 / 隧道转发的流量按真实来源 IP 计数，不享受回环豁免
        for _ in range(4):
            status, _headers, _body = self._call(
                "/api/overview", token="bad", forwarded=REMOTE_E)
            self.assertEqual(status, 401)
        self.assertEqual(self.server.auth_limiter.retry_after(REMOTE_E), 0)
        status, headers, _body = self._call(
            "/api/overview", token="bad", forwarded=REMOTE_E)
        self.assertEqual(status, 429)
        self.assertEqual(headers.get("Retry-After"), "900")

    def test_token_rotation_immediate_invalidation(self) -> None:
        old = self.token
        status, _headers, payload = self._call(
            "/api/device_bridge/rotate-token?port=8765",
            forwarded=None, method="POST", payload={})
        self.assertEqual(status, 200)
        new = payload["token"]
        self.assertNotEqual(old, new)
        self.assertTrue(payload["rotated"])
        self.assertEqual(payload["token_grace_seconds"], 0)
        self.assertFalse(payload["token_grace_active"])
        self.assertFalse(payload["previous_token_hash_stored"])
        raw = (self.wb / "state" / "web_token_rotation.json").read_text(
            encoding="utf-8")
        self.assertNotIn(old, raw)
        self.assertNotIn(new, raw)
        meta = json.loads(raw)
        self.assertEqual(meta["previous_token_sha256"], "")
        status, _headers, _body = self._call(
            "/api/overview", token=old, forwarded=REMOTE_D)
        self.assertEqual(status, 401)
        status, _headers, _body = self._call(
            "/api/overview", token=new, forwarded=REMOTE_D)
        self.assertEqual(status, 200)
        self.assertEqual(self.server.token, new)

    def test_token_rotation_grace_window_and_expiry(self) -> None:
        old = self.token
        status, _headers, payload = self._call(
            "/api/device_bridge/rotate-token?port=8765",
            forwarded=None, method="POST", payload={"grace_seconds": 300})
        self.assertEqual(status, 200)
        new = payload["token"]
        self.assertNotEqual(old, new)
        self.assertTrue(payload["rotated"])
        self.assertTrue(payload["token_grace_active"])
        self.assertEqual(payload["token_grace_seconds"], 300)
        self.assertTrue(payload["grace_until_at"])
        self.assertTrue(payload["previous_token_hash_stored"])
        raw = (self.wb / "state" / "web_token_rotation.json").read_text(
            encoding="utf-8")
        self.assertNotIn(old, raw)
        self.assertNotIn(new, raw)
        # 本机设置面板状态展示宽限中与脱敏提示
        status, _headers, network = self._call(
            "/api/device_bridge/network?port=8765", forwarded=None)
        self.assertEqual(status, 200)
        self.assertTrue(network["token_grace_active"])
        self.assertTrue(network["token_policy"]["rotation_grace_active"])
        self.assertEqual(network["token_policy"]["fail_limit"], 5)
        self.assertEqual(network["token_policy"]["lock_sec"], 900)
        self.assertIn("宽限期", network["paired_devices_notice"])
        self.assertNotIn(old, json.dumps(network, ensure_ascii=False))
        # 宽限期内旧 Token 仍可通过鉴权，并带出明确宽限响应头
        status, headers, _body = self._call(
            "/api/overview", token=old, forwarded=REMOTE_E)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Token-Grace-Active"), "1")
        self.assertTrue(headers.get("X-Token-Grace-Until"))
        # 新 Token 正常可用且不标记宽限
        status, headers, _body = self._call(
            "/api/overview", token=new, forwarded=REMOTE_F)
        self.assertEqual(status, 200)
        self.assertIsNone(headers.get("X-Token-Grace-Active"))
        # 将宽限截止时间改到过去 -> 旧 Token 立即失效
        rotation_path = self.wb / "state" / "web_token_rotation.json"
        meta = json.loads(rotation_path.read_text(encoding="utf-8"))
        meta["grace_until_ts"] = time.time() - 1
        meta["grace_until"] = "2020-01-01T00:00:00+00:00"
        rotation_path.write_text(json.dumps(meta, ensure_ascii=False),
                                 encoding="utf-8")
        status, _headers, _body = self._call(
            "/api/overview", token=old, forwarded=REMOTE_A)
        self.assertEqual(status, 401)
        status, _headers, _body = self._call(
            "/api/overview", token=new, forwarded=REMOTE_A)
        self.assertEqual(status, 200)
        # 非法宽限参数拒绝且不改变现有状态
        status, _headers, body = self._call(
            "/api/device_bridge/rotate-token?port=8765",
            forwarded=None, method="POST",
            payload={"grace_seconds": 99999})
        self.assertEqual(status, 400)
        self.assertIn("grace_seconds", body["error"]["message"])
        self.assertEqual((self.wb / "state" / "web_token.txt").read_text(
            encoding="utf-8").strip(), new)


if __name__ == "__main__":
    unittest.main()
