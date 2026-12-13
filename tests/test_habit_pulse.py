# -*- coding: utf-8 -*-
"""Habit Pulse：存储、插件挂载、双模式与网关指令。"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS_DIR))

from _demo_support import copy_demo, load_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.gateway import create_server as create_gateway  # noqa: E402
from src.plugins import PluginRegistry  # noqa: E402
from src.web.server import create_web_server  # noqa: E402
from plugins.habit_pulse import commands, store  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))
NOW = datetime(2026, 12, 12, 9, 0)


class HabitStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.workspace = Workspace.open(self.root)

    def test_create_and_duplicate(self) -> None:
        habit = store.create(self.workspace, "晨跑", "每天", now=NOW)
        self.assertEqual(habit["id"], "h-0001")
        self.assertEqual(habit["period"], "daily")
        store.create(self.workspace, "阅读", "weekly", now=NOW)
        with self.assertRaises(store.HabitError):
            store.create(self.workspace, "晨跑", "daily", now=NOW)
        with self.assertRaises(store.HabitError):
            store.create(self.workspace, "早睡", "monthly", now=NOW)
        self.assertTrue((self.root / "habits" / "habits.json").is_file())

    def test_daily_streak_and_duplicate_checkin(self) -> None:
        store.create(self.workspace, "晨跑", "daily", now=NOW)
        for day in ("2026-12-10", "2026-12-11", "2026-12-12"):
            result = store.checkin(self.workspace, "晨跑", day=day, now=NOW)
            self.assertFalse(result["already"])
        again = store.checkin(self.workspace, "晨跑", day="2026-12-12", now=NOW)
        self.assertTrue(again["already"])
        self.assertEqual(again["streak"], 3)
        data = store.summary(self.workspace, now=NOW)
        self.assertEqual(data["stats"], {"done": 1, "total": 1, "rate": 100})
        self.assertEqual(len(data["heatmap"]), 56)
        with self.assertRaises(store.HabitError):
            store.checkin(self.workspace, "晨跑", day="2099-01-01", now=NOW)

    def test_weekly_streak(self) -> None:
        store.create(self.workspace, "大扫除", "weekly", now=NOW)
        for day in ("2026-11-28", "2026-12-05", "2026-12-12"):
            store.checkin(self.workspace, "大扫除", day=day, now=NOW)
        data = store.summary(self.workspace, now=NOW)
        habit = data["habits"][0]
        self.assertEqual(habit["period"], "weekly")
        self.assertEqual(habit["streak"], 3)
        self.assertEqual(habit["week_done"], 1)
        self.assertEqual(habit["week_expected"], 1)

    def test_gateway_commands(self) -> None:
        result = commands.gateway_command(self.workspace, ["new", "喝水", "daily"])
        self.assertTrue(result["ok"])
        self.assertIn("喝水", result["message"])
        listed = commands.gateway_command(self.workspace, [])
        self.assertIn("喝水", listed["message"])
        done = commands.gateway_command(self.workspace, ["done", "喝水"])
        self.assertTrue(done["ok"])
        again = commands.gateway_command(self.workspace, ["done", "喝水"])
        self.assertIn("已经打过卡", again["message"])
        stats = commands.gateway_command(self.workspace, ["stats"])
        self.assertTrue(stats["ok"])
        self.assertIn("本周达成率", stats["message"])


class HabitWebAndGatewayTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.wb = self.root / "wb"
        self.wb.mkdir()
        registry = PluginRegistry(self.wb)
        self.assertTrue(registry.toggle("habit_pulse")["plugin"]["enabled"])
        self.web = create_web_server(self.wb, host="localhost", port=0)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)
        self.web_base = f"http://{LOOPBACK}:{self.web.server_address[1]}"
        self.gateway = create_gateway(self.wb, host="localhost", port=0,
                                      token="habit-token")
        threading.Thread(target=self.gateway.serve_forever,
                         daemon=True).start()
        self.addCleanup(self.gateway.server_close)
        self.addCleanup(self.gateway.shutdown)
        self.gateway_base = (f"http://{LOOPBACK}:"
                             f"{self.gateway.server_address[1]}")

    def _json(self, base, path, *, payload=None, headers=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            base + path, data=data,
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST" if data is not None else "GET")
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_life_only_mode(self) -> None:
        health = self._json(self.web_base, "/api/health")
        self.assertEqual(health["tabs"], 4)
        self.assertEqual(health["plugins"]["enabled"], ["habit_pulse"])
        plugins = self._json(self.web_base, "/api/plugins?probe=0")
        self.assertEqual([tab["id"] for tab in plugins["nav_tabs"]],
                         ["habits"])
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(self.web_base + "/api/sprint", timeout=10)
        self.assertEqual(ctx.exception.code, 404)

        created = self._json(self.web_base, "/api/habits", payload={
            "name": "早睡", "period": "daily"})
        self.assertTrue(created["ok"])
        habit_id = created["habit"]["id"]
        first = self._json(self.web_base, "/api/habits/checkin", payload={
            "habit_id": habit_id})
        second = self._json(self.web_base, "/api/habits/checkin", payload={
            "habit_id": habit_id})
        self.assertFalse(first["already"])
        self.assertTrue(second["already"])
        summary = self._json(self.web_base, "/api/habits")
        self.assertEqual(summary["stats"], {"done": 1, "total": 1, "rate": 100})
        overview = self._json(self.web_base, "/api/overview")
        widget_ids = [widget["id"] for widget in overview["widgets"]]
        self.assertEqual(widget_ids, ["today_habits"])
        action = self._json(self.web_base, "/api/action", payload={
            "action": "habit.checkin", "args": {"habit_id": habit_id}})
        self.assertTrue(action["already"])

        auth = {"Authorization": "Bearer habit-token"}
        help_text = self._json(self.gateway_base, "/api/bot/command",
                               payload={"text": "/help"}, headers=auth)
        self.assertIn("/habit", help_text["message"])
        new = self._json(self.gateway_base, "/api/bot/command",
                         payload={"text": "/habit new 阅读 daily"},
                         headers=auth)
        self.assertTrue(new["ok"])
        done = self._json(self.gateway_base, "/api/bot/command",
                          payload={"text": "/habit done 阅读"}, headers=auth)
        self.assertTrue(done["ok"])
        self.assertIn("已打卡", done["message"])

    def test_habit_disabled_command_is_rejected(self) -> None:
        empty = self.root / "empty-gw"
        empty.mkdir()
        gateway = create_gateway(empty, host="localhost", port=0)
        threading.Thread(target=gateway.serve_forever, daemon=True).start()
        self.addCleanup(gateway.server_close)
        self.addCleanup(gateway.shutdown)
        base = f"http://{LOOPBACK}:{gateway.server_address[1]}"
        result = self._json(base, "/api/bot/command",
                            payload={"text": "/habit"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "plugin_disabled")


class DoublePluginModeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        registry = PluginRegistry(self.wb)
        self.assertTrue(registry.enabled("study_pack"))
        registry.toggle("habit_pulse")
        self.server = create_web_server(self.wb, host="localhost", port=0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_both_plugins_coexist(self) -> None:
        health = self._get("/api/health")
        self.assertEqual(health["tabs"], 8)
        self.assertEqual(health["plugins"]["enabled"],
                         ["habit_pulse", "study_pack"])
        plugins = self._get("/api/plugins?probe=0")
        self.assertEqual([tab["id"] for tab in plugins["nav_tabs"]],
                         ["habits", "board", "notes", "recall", "exam"])
        for path in ("/api/sprint", "/api/board", "/api/habits"):
            self.assertTrue(self._get(path)["ok"], path)
        overview = self._get("/api/overview")
        widget_ids = {widget["id"] for widget in overview["widgets"]}
        self.assertEqual(widget_ids, {"today_habits", "due_recall",
                                      "exam_countdown"})
        self.assertEqual(overview["totals"]["bricks"], 13)
        state = load_json(self.wb / "state" / "plugins.json")
        self.assertTrue(state["plugins"]["habit_pulse"]["enabled"])
        self.assertTrue(state["plugins"]["study_pack"]["enabled"])


if __name__ == "__main__":
    unittest.main()
