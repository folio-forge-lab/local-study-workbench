# -*- coding: utf-8 -*-
"""Stage 6: HTTP gzip、/api/today 聚合接口与 Service Worker Cache-First 导航。"""
from __future__ import annotations

import gzip
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, save_json  # noqa: E402
from src.web.server import (  # noqa: E402
    accepts_gzip, create_web_server, is_compressible_type)

LOOPBACK = ".".join(("127", "0", "0", "1"))
FROZEN_GENERATED_AT = "2026-01-01T00:00:00+00:00"


def _frozen_stamp(*_args, **_kwargs) -> str:
    return FROZEN_GENERATED_AT


class Stage6TransportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        state = self.wb / "state"
        state.mkdir(exist_ok=True)
        save_json(state / "plugins.json",
                  {"plugins": {"device_bridge": {"enabled": True}}})
        self.server = create_web_server(self.wb, host="localhost", port=0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _get(self, path: str, headers: dict | None = None,
             method: str = "GET"):
        request = urllib.request.Request(
            self.base + path, headers=headers or {}, method=method)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, dict(response.headers), response.read()

    def test_gzip_helper_edge_cases(self) -> None:
        self.assertTrue(accepts_gzip("gzip, deflate"))
        self.assertTrue(accepts_gzip("br;q=1, gzip;q=0.5"))
        self.assertFalse(accepts_gzip("gzip;q=0"))
        self.assertFalse(accepts_gzip("identity"))
        self.assertTrue(is_compressible_type("text/html; charset=utf-8"))
        self.assertTrue(is_compressible_type("application/json; charset=utf-8"))
        self.assertTrue(is_compressible_type("application/javascript; charset=utf-8"))
        self.assertFalse(is_compressible_type("application/pdf"))

    # 冻结秒级 generated_at，避免两次请求跨秒导致 gzip/明文 JSON 对比偶发失败
    @patch("src.common.timetable._stamp", new=_frozen_stamp)
    @patch("src.web.data._stamp", new=_frozen_stamp)
    def test_gzip_text_html_json_javascript_and_small_skip(self) -> None:
        status, headers, raw_html = self._get("/")
        self.assertEqual(status, 200)
        self.assertNotIn("Content-Encoding", headers)
        self.assertGreater(len(raw_html), 1024)

        status, headers, gz_html = self._get(
            "/", {"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Encoding"), "gzip")
        self.assertIn("Accept-Encoding", headers.get("Vary", ""))
        self.assertEqual(gzip.decompress(gz_html), raw_html)
        self.assertLess(len(gz_html), len(raw_html))

        # gzip;q=0 不压缩
        _s, headers, plain = self._get(
            "/", {"Accept-Encoding": "gzip;q=0"})
        self.assertNotIn("Content-Encoding", headers)
        self.assertEqual(plain, raw_html)

        status, headers, raw_json = self._get("/api/today")
        self.assertEqual(status, 200)
        self.assertNotIn("Content-Encoding", headers)
        payload = json.loads(raw_json.decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertGreater(len(raw_json), 1024)
        status, headers, gz_json = self._get(
            "/api/today", {"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Encoding"), "gzip")
        self.assertIn("Accept-Encoding", headers.get("Vary", ""))
        self.assertEqual(json.loads(gzip.decompress(gz_json).decode("utf-8")),
                         payload)

        status, headers, raw_js = self._get("/assets/bridge-router.js")
        self.assertEqual(status, 200)
        self.assertGreater(len(raw_js), 1024)
        status, headers, gz_js = self._get(
            "/assets/bridge-router.js", {"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Encoding"), "gzip")
        self.assertEqual(gzip.decompress(gz_js), raw_js)

        # 小响应（<=1KB）即使客户端接受 gzip 也不压缩
        status, headers, small = self._get("/api/llm/config")
        self.assertEqual(status, 200)
        self.assertLessEqual(len(small), 1024)
        status, headers, small_gz = self._get(
            "/api/llm/config", {"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertNotIn("Content-Encoding", headers)
        self.assertEqual(small_gz, small)

    # 冻结秒级 generated_at，避免两次请求跨秒导致 gzip/明文 JSON 对比偶发失败
    @patch("src.common.timetable._stamp", new=_frozen_stamp)
    @patch("src.web.data._stamp", new=_frozen_stamp)
    def test_api_today_aggregates_overview_affairs_and_timetable(self) -> None:
        status, headers, raw = self._get("/api/today")
        self.assertEqual(status, 200)
        payload = json.loads(raw.decode("utf-8"))
        self.assertTrue(payload["ok"])
        for key in ("overview", "affairs", "timetable"):
            self.assertIn(key, payload)
            self.assertIsInstance(payload[key], dict)
        self.assertIn("pending_ddls", payload["affairs"])
        self.assertIn("entries", payload["timetable"])
        self.assertIn("semester", payload["overview"])
        # 支持 gzip 且内容一致
        status, headers, gz = self._get(
            "/api/today", {"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Encoding"), "gzip")
        self.assertEqual(json.loads(gzip.decompress(gz).decode("utf-8")), payload)

    def test_service_worker_cache_first_navigation_v8(self) -> None:
        status, headers, body = self._get("/sw.js")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        sw = body.decode("utf-8")
        self.assertIn("folioforge-shell-v19", sw)
        self.assertIn('caches.match("/")', sw)
        self.assertIn('request.mode === "navigate"', sw)
        self.assertIn("event.waitUntil(network", sw)
        self.assertIn('url.pathname.startsWith("/plugin-assets/")', sw)
        self.assertIn("caches.keys()", sw)
        self.assertNotIn("event.respondWith(fetch(request).then", sw)

        _st_h, _hdr_h, health_raw = self._get("/api/health")
        health = json.loads(health_raw.decode("utf-8"))
        asset_v = health.get("asset_version") or ""
        self.assertTrue(asset_v)
        self.assertIn(asset_v, sw)
        _st_i, _hdr_i, idx_raw = self._get("/")
        idx_html = idx_raw.decode("utf-8")
        self.assertIn(f"?v={asset_v}", idx_html)
        self.assertNotIn("__FOLIO_ASSET_V__", idx_html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
