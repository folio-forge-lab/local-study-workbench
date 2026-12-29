# -*- coding: utf-8 -*-
"""Workbench 后台守护心跳看板：只读聚合接口、健康态计算与前端渲染。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, save_json  # noqa: E402
from src.web.daemon_heartbeats import (  # noqa: E402
    build_heartbeat_payload,
    resolve_heartbeat_file,
)
from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))
NODE = shutil.which("node")
NOW_TS = datetime(2026, 12, 16, 12, 0, tzinfo=timezone(timedelta(hours=8))).timestamp()
FIXTURE_DAEMONS = ("Fixture_Bot_Tray", "Fixture_Notes_Watcher",
                   "Fixture_Morning_Brief")


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def _record(ts: float, *, status: str = "ok", interval: int = 10,
            summary: str = "正常摘要", duration_ms: int = 25,
            node: str = "poll") -> dict:
    return {
        "last_run_at": _iso(ts),
        "duration_ms": duration_ms,
        "status": status,
        "summary": summary,
        "next_expected_interval_sec": interval,
        "last_node": node,
    }


class DaemonHeartbeatsUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.path = self.tmp / "state" / "daemon_heartbeats.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def test_missing_file_returns_empty_state(self) -> None:
        payload = build_heartbeat_payload(self.path, now=NOW_TS)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["available"])
        self.assertEqual(payload["source"], "missing")
        self.assertEqual(payload["daemons"], [])
        self.assertEqual(payload["expected"], [])
        self.assertEqual(payload["summary"],
                         {"total": 0, "healthy": 0, "stale": 0, "error": 0})

    def test_invalid_json_and_non_object_are_graceful(self) -> None:
        self.path.write_text("{broken", encoding="utf-8")
        payload = build_heartbeat_payload(self.path, now=NOW_TS)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["available"])
        self.assertEqual(payload["source"], "invalid")
        self.assertEqual(payload["daemons"], [])
        self.path.write_text("[]", encoding="utf-8")
        payload2 = build_heartbeat_payload(self.path, now=NOW_TS)
        self.assertTrue(payload2["ok"])
        self.assertFalse(payload2["available"])

    def test_fresh_stale_and_error_health_calculation(self) -> None:
        save_json(self.path, {
            "schema_version": "1.0",
            "updated_at": _iso(NOW_TS - 2),
            "expected_daemons": list(FIXTURE_DAEMONS),
            "daemons": {
                "Fixture_Bot_Tray": _record(NOW_TS - 5, interval=10,
                                        summary="全部正常 · 8765 ✓"),
                "Fixture_Notes_Watcher": _record(NOW_TS - 10, status="warn",
                                             interval=86400,
                                             summary="扫描 2 门课，排队 1 个"),
                "Fixture_Morning_Brief": _record(NOW_TS - 86400, interval=86400,
                                             summary="早报已送达"),
            },
        })
        payload = build_heartbeat_payload(self.path, now=NOW_TS)
        self.assertTrue(payload["available"])
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["summary"],
                         {"total": 3, "healthy": 3, "stale": 0, "error": 0})
        by_id = {row["id"]: row for row in payload["daemons"]}
        self.assertEqual(by_id["Fixture_Bot_Tray"]["status"], "healthy")
        self.assertEqual(by_id["Fixture_Bot_Tray"]["age_sec"], 5)
        self.assertEqual(by_id["Fixture_Bot_Tray"]["stale_after_sec"], 20)
        self.assertEqual(by_id["Fixture_Notes_Watcher"]["reported_status"], "warn")
        self.assertEqual(by_id["Fixture_Notes_Watcher"]["stale_after_sec"], 172800)
        self.assertEqual(by_id["Fixture_Morning_Brief"]["status"], "healthy")

        # 托盘心跳 21 秒前（阈值 20 秒）-> stale；早报 error -> error；备忘缺失字段 -> stale
        save_json(self.path, {
            "schema_version": "1.0",
            "expected_daemons": list(FIXTURE_DAEMONS),
            "daemons": {
                "Fixture_Bot_Tray": _record(NOW_TS - 21, interval=10),
                "Fixture_Notes_Watcher": _record(NOW_TS - 10, status="error",
                                             interval=86400, summary="异常"),
                "Fixture_Morning_Brief": {"last_run_at": _iso(NOW_TS - 10)},
            },
        })
        payload = build_heartbeat_payload(self.path, now=NOW_TS)
        by_id = {row["id"]: row for row in payload["daemons"]}
        self.assertEqual(by_id["Fixture_Bot_Tray"]["status"], "stale")
        self.assertEqual(by_id["Fixture_Notes_Watcher"]["status"], "error")
        self.assertEqual(by_id["Fixture_Morning_Brief"]["status"], "healthy")
        self.assertEqual(by_id["Fixture_Morning_Brief"]["next_expected_interval_sec"],
                         300)
        self.assertEqual(payload["summary"],
                         {"total": 3, "healthy": 1, "stale": 1, "error": 1})

    def test_missing_fields_and_extra_daemon_are_tolerated(self) -> None:
        save_json(self.path, {
            "expected_daemons": list(FIXTURE_DAEMONS),
            "daemons": {
                "Fixture_Bot_Tray": "bad-record",
                "Custom_Daemon": _record(NOW_TS - 1, interval=10,
                                         summary="额外守护"),
            },
        })
        payload = build_heartbeat_payload(self.path, now=NOW_TS)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["available"])
        by_id = {row["id"]: row for row in payload["daemons"]}
        self.assertEqual(set(by_id),
                         set(FIXTURE_DAEMONS) | {"Custom_Daemon"})
        self.assertEqual(by_id["Fixture_Bot_Tray"]["status"], "stale")
        self.assertTrue(by_id["Fixture_Bot_Tray"]["missing"])
        self.assertEqual(by_id["Fixture_Notes_Watcher"]["summary"], "尚未收到心跳")
        self.assertEqual(by_id["Custom_Daemon"]["status"], "healthy")
        self.assertEqual(payload["summary"]["healthy"], 1)
        self.assertEqual(payload["summary"]["stale"], 3)

    def test_resolve_heartbeat_file_env_and_relative(self) -> None:
        data_dir = self.tmp / "workbench_data"
        data_dir.mkdir()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WORKBENCH_DAEMON_HEARTBEATS_FILE", None)
            self.assertEqual(resolve_heartbeat_file(data_dir),
                             data_dir.resolve().parent / "state" /
                             "daemon_heartbeats.json")
            override = self.tmp / "custom.json"
            os.environ["WORKBENCH_DAEMON_HEARTBEATS_FILE"] = str(override)
            self.assertEqual(resolve_heartbeat_file(data_dir), override)


class DaemonHeartbeatsWebTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.heartbeat_file = self.tmp / "state" / "daemon_heartbeats.json"
        self.heartbeat_file.parent.mkdir(parents=True, exist_ok=True)
        self.server = create_web_server(
            self.wb, host="localhost", port=0, require_token=True)
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://%s:%d" % (
            LOOPBACK, self.server.server_address[1])
        self.token = self.server.token

    def _get(self, path: str, headers: dict | None = None):
        request = urllib.request.Request(self.base + path,
                                         headers=headers or {})
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read()
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                body = raw.decode("utf-8", errors="replace")
            return response.status, body

    def test_route_transitions_empty_fresh_stale_error_and_missing(self) -> None:
        status, payload = self._get("/api/daemons/heartbeats")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["available"])
        self.assertEqual(payload["daemons"], [])
        self.assertEqual(payload["summary"]["total"], 0)

        now_ts = datetime.now().timestamp()
        save_json(self.heartbeat_file, {
            "schema_version": "1.0",
            "updated_at": _iso(now_ts),
            "expected_daemons": list(FIXTURE_DAEMONS),
            "daemons": {
                "Fixture_Bot_Tray": _record(now_ts - 2, interval=10,
                                        summary="全部正常"),
                "Fixture_Notes_Watcher": _record(now_ts - 2, interval=86400,
                                             summary="扫描完成"),
                "Fixture_Morning_Brief": _record(now_ts - 2, interval=86400,
                                             summary="早报已送达"),
            },
        })
        status, payload = self._get("/api/daemons/heartbeats")
        self.assertEqual(status, 200)
        self.assertTrue(payload["available"])
        self.assertEqual(payload["summary"]["healthy"], 3)
        self.assertEqual([row["id"] for row in payload["daemons"]],
                         list(FIXTURE_DAEMONS))
        # 兼容别名也返回同一聚合结果
        status2, alias = self._get("/api/v1/health/daemons")
        self.assertEqual(status2, 200)
        self.assertEqual(alias["summary"]["healthy"], 3)

        save_json(self.heartbeat_file, {
            "daemons": {
                "Fixture_Bot_Tray": _record(now_ts - 600, interval=10,
                                        summary="巡检停滞"),
                "Fixture_Notes_Watcher": _record(now_ts - 2, interval=86400,
                                             status="error", summary="触发失败"),
                "Fixture_Morning_Brief": _record(now_ts - 2, interval=86400,
                                             summary="早报已送达"),
            },
        })
        status, payload = self._get("/api/daemons/heartbeats")
        self.assertEqual(status, 200)
        self.assertEqual(payload["summary"],
                         {"total": 3, "healthy": 1, "stale": 1, "error": 1})
        by_id = {row["id"]: row for row in payload["daemons"]}
        self.assertEqual(by_id["Fixture_Bot_Tray"]["status"], "stale")
        self.assertEqual(by_id["Fixture_Notes_Watcher"]["status"], "error")

        self.heartbeat_file.unlink()
        status, payload = self._get("/api/daemons/heartbeats")
        self.assertEqual(status, 200)
        self.assertFalse(payload["available"])
        self.assertEqual(payload["daemons"], [])

    def test_route_requires_token_for_forwarded_clients(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/daemons/heartbeats",
                      {"X-Forwarded-For": "203.0.113.9"})
        self.assertEqual(ctx.exception.code, 401)
        status, payload = self._get(
            "/api/daemons/heartbeats",
            {"X-Forwarded-For": "203.0.113.9",
             "Authorization": "Bearer " + self.token})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])

    def test_page_wiring_and_foreground_sync_refresh(self) -> None:
        for marker in ("后台守护心跳", "daemonHeartbeatsHtml",
                       "daemonHeartbeatBody", "loadDaemonHeartbeats",
                       "/api/daemons/heartbeats", "data-daemon-heartbeats",
                       "data-daemon-refresh", "window.addEventListener(\"online\"",
                       "createForegroundSync"):
            self.assertIn(marker, PAGE)
        start = PAGE.index("function runForegroundInstantSync(")
        end = PAGE.index("function installForegroundInstantSync(", start)
        self.assertIn("loadDaemonHeartbeats()", PAGE[start:end])
        settings = PAGE.index('$("#settings-toggle").onclick')
        self.assertIn("daemonHeartbeatsHtml(heartbeats)",
                      PAGE[settings:settings + 1800])
        health = PAGE.index("async function openHealthDrawer()")
        self.assertIn("daemonHeartbeatsHtml(heartbeats)",
                      PAGE[health:health + 1800])

    def test_frontend_daemon_heartbeat_renderer(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('const DAEMON_HEARTBEAT_LABEL_SUFFIXES =');
const end = src.indexOf('document.addEventListener("click"', start);
if (start < 0 || end < 0) throw new Error('heartbeat renderer block missing');
const esc = v => String(v == null ? '' : v).replace(/[&<>"']/g,
  c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtWhen = v => String(v || '').replace('T', ' ').slice(0, 16);
const badge = (cls, text) => `<span class="badge ${cls}">${esc(text)}</span>`;
eval(src.slice(start, end));
const data = {
  ok: true, available: true, updated_at: '2026-12-16T12:00:00+08:00',
  expected: ['Fixture_Bot_Tray', 'Fixture_Notes_Watcher', 'Fixture_Morning_Brief'],
  daemon_labels: {Fixture_Bot_Tray: '托盘守护', Fixture_Notes_Watcher: '笔记精编监听', Fixture_Morning_Brief: '每日早报'},
  summary: {total: 3, healthy: 1, stale: 1, error: 1},
  daemons: [
    {id: 'Fixture_Bot_Tray', label: '托盘守护', status: 'healthy',
     last_run_at: '2026-12-16T12:00:00+08:00', age_sec: 1, duration_ms: 12,
     summary: '全部正常 · 8765 ✓', next_expected_interval_sec: 10,
     missing: false},
    {id: 'Fixture_Notes_Watcher', label: '笔记精编监听', status: 'stale',
     last_run_at: '2026-12-14T12:00:00+08:00', age_sec: 172800,
     duration_ms: 20, summary: '扫描完成', next_expected_interval_sec: 86400,
     missing: false},
    {id: 'Fixture_Morning_Brief', label: '每日早报', status: 'error',
     last_run_at: '2026-12-16T11:00:00+08:00', age_sec: 3600,
     duration_ms: 50, summary: '投递失败', next_expected_interval_sec: 86400,
     missing: false}
  ]
};
const empty = {ok: true, available: false, daemons: [],
  expected: [], daemon_labels: {},
  summary: {total: 0, healthy: 0, stale: 0, error: 0},
  message: '后台守护心跳文件尚未生成'};
process.stdout.write(JSON.stringify({
  html: daemonHeartbeatBody(data),
  card: daemonHeartbeatsHtml(data),
  empty: daemonHeartbeatBody(empty)
}));
"""
        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / "page_source.js"
            js_path.write_text(PAGE, encoding="utf-8")
            harness_path = Path(tmp) / "render_heartbeats.js"
            harness_path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(harness_path), str(js_path)],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        result = json.loads(cp.stdout)
        html = result["html"]
        for marker in ("后台守护心跳", "托盘守护", "笔记精编监听", "每日早报",
                       "健康 1", "延迟 1", "异常 1", "全部正常 · 8765 ✓",
                       "扫描完成", "投递失败", "12ms", "周期 10s", "周期 24h",
                       "data-daemon-refresh", "badge green", "badge amber",
                       "badge red"):
            self.assertIn(marker, html)
        self.assertIn("data-daemon-heartbeats", result["card"])
        empty = result["empty"]
        for marker in ("后台守护心跳", "暂无守护心跳记录"):
            self.assertIn(marker, empty)
        self.assertNotIn("badge green", empty)


if __name__ == "__main__":
    unittest.main()
