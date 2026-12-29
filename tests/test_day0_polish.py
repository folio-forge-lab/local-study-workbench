# -*- coding: utf-8 -*-
"""Day-0 冷启动体验打磨回归：向导触发、离线解析、订阅默认启用与聊天隔离。"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.onboarding import demo as onboarding_demo  # noqa: E402
from src.plugins import setup as plugin_setup  # noqa: E402
from src.web import affairs_tools, data as web_data  # noqa: E402
from plugins.info_feed import routes as feed_routes  # noqa: E402
from plugins.info_feed import store as feed_store  # noqa: E402


class WizardRequiredTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = self.tmp / "wb"
        self.wb.mkdir()
        self.plugins = self.tmp / "plugins"
        for pid in ("study_pack", "quick_inbox"):
            (self.plugins / pid).mkdir(parents=True)
            (self.plugins / pid / "plugin.json").write_text(
                "{}", encoding="utf-8")

    def test_shared_plugin_sources_do_not_suppress_wizard(self):
        status = plugin_setup.status(self.wb, self.plugins)
        self.assertTrue(status["fresh"])
        self.assertTrue(status["wizard_required"])
        self.assertFalse(status["wizard_completed"])
        self.assertEqual(status["enabled_plugins"], [])

    def test_enabled_workspace_plugin_suppresses_wizard(self):
        state = self.wb / "state"
        state.mkdir()
        save_json(state / "plugins.json", {
            "schema_version": "1.0",
            "plugins": {"quick_inbox": {"enabled": True, "source": "user"}},
        })
        status = plugin_setup.status(self.wb, self.plugins)
        self.assertFalse(status["wizard_required"])
        self.assertEqual(status["enabled_plugins"], ["quick_inbox"])

    def test_wizard_completed_marker_suppresses_wizard(self):
        state = self.wb / "state"
        state.mkdir()
        save_json(state / "plugins.json", {
            "schema_version": "1.0", "plugins": {},
            "meta": {"wizard_completed": True},
        })
        self.assertFalse(
            plugin_setup.status(self.wb, self.plugins)["wizard_required"])
        save_json(state / "plugins.json", {
            "schema_version": "1.0", "wizard_completed": True,
            "plugins": {},
        })
        self.assertFalse(
            plugin_setup.status(self.wb, self.plugins)["wizard_required"])

    def test_setup_complete_writes_explicit_marker(self):
        result = plugin_setup.complete(
            self.wb, skipped=False, installed=[], mode="api")
        self.assertTrue(result["completed"])
        state = load_json(self.wb / "state" / "plugins.json")
        self.assertTrue(state["meta"]["wizard_completed"])
        self.assertTrue(state["wizard_completed"])
        self.assertFalse(result["wizard_required"])


class OfflineParseTests(unittest.TestCase):
    def test_tomorrow_evening_time_and_clean_title(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Workspace.open(Path(td))
            result = affairs_tools.parse_fields(
                ws, "明天晚上8点 提交读书报告",
                now=datetime(2026, 12, 15, 10, 0))
            fields = result["fields"]
            self.assertEqual(fields["due"], "2026-12-16 20:00")
            self.assertEqual(fields["title"], "提交读书报告")
            self.assertEqual(fields["time_precision"], "exact")


class CustomFeedSourceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        rules_path = self.wb / "watch_rules.json"
        rules = load_json(rules_path) if rules_path.is_file() else {"targets": []}
        rules["enabled"] = False
        save_json(rules_path, rules)

    def test_custom_source_enables_watch_rule_and_can_be_deleted(self):
        result = feed_routes.post_custom_source(
            Workspace.open(self.wb),
            {"name": "测试源", "url": "https://example.com/feed.xml",
             "category": "教务", "fetch_interval_min": 30})
        self.assertTrue(result["ok"])
        source_id = result["source_id"]
        rules = load_json(self.wb / "watch_rules.json")
        self.assertTrue(rules["enabled"])
        target = next(item for item in rules["targets"]
                      if item.get("source_id") == source_id)
        self.assertTrue(target["enabled"])
        self.assertTrue(target["custom"])
        self.assertEqual(target["min_interval_sec"], 1800)

        deleted = feed_routes.post_delete_custom_source(
            Workspace.open(self.wb), {"source_id": source_id})
        self.assertTrue(deleted["ok"])
        catalog = feed_store.load_catalog(Workspace.open(self.wb))
        ids = {source["id"] for group in catalog["groups"]
               for source in group["sources"]}
        self.assertNotIn(source_id, ids)
        rules = load_json(self.wb / "watch_rules.json")
        self.assertFalse(any(item.get("source_id") == source_id
                             for item in rules["targets"]))


class ChatIsolationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = Path(self._tmp.name) / "wb"
        self.wb.mkdir()
        self.workspace = Workspace.open(self.wb)

    def test_unconfigured_chat_never_calls_gateway(self):
        env = {key: value for key, value in os.environ.items()
               if key != "STUDY_GATEWAY_URL"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(web_data, "_post_json",
                                  side_effect=AssertionError("must not call gateway")):
            self.assertEqual(web_data._gateway_base(self.wb), "")
            result = web_data.chat(self.workspace, "/status")
        self.assertTrue(result["ok"])
        self.assertEqual(result["response"].get("remote"), None)

    def test_workspace_gateway_url_enables_forwarding(self):
        save_json(self.wb / "workspace.json", {
            "gateway": {"base_url": "http://localhost:1", "token": "demo"}})
        workspace = Workspace.open(self.wb)
        with mock.patch.dict(os.environ, {"STUDY_GATEWAY_URL": ""}, clear=False), \
                mock.patch.object(web_data, "_post_json",
                                  return_value={"message": "远端回复",
                                                "session": "web"}) as post:
            result = web_data.chat(workspace, "你好")
        post.assert_called_once()
        args, _kwargs = post.call_args
        self.assertTrue(args[0].endswith("/api/bot/command"))
        self.assertEqual(result["reply"], "远端回复")


class DemoPolishTests(unittest.TestCase):
    def test_study_demo_builds_fts_and_has_timestamps(self):
        with tempfile.TemporaryDirectory() as td:
            wb = Path(td) / "empty"
            wb.mkdir()
            result = onboarding_demo.load_demo(Workspace.open(wb), "study")
            self.assertTrue(result["ok"])
            for slug in ("calculus-1", "intro-cs"):
                db = wb / "courses" / slug / "bank" / "kb_fts.sqlite"
                self.assertTrue(db.is_file(), db)
                conn = sqlite3.connect(str(db))
                try:
                    row = conn.execute(
                        "SELECT count(*) FROM questions_fts").fetchone()
                finally:
                    conn.close()
                self.assertGreater(int(row[0]), 0)
            view = web_data.lecture_view(
                Workspace.open(wb), "calculus-1", "2026-09-07_limits")
            self.assertTrue(any(sec.get("start_sec") == 0.0
                                for sec in view["sections"]))
            comp_dir = (wb / "_demo_upstream" / "core_output" / "CALC"
                        / "_compendium")
            markdown = (comp_dir / "CALC_compendium.md").read_text(
                encoding="utf-8")
            self.assertIn("直观极限", markdown)
            self.assertIn("[00:00-04:30]", markdown)
            self.assertTrue((comp_dir / "CALC_compendium.pdf").read_bytes()
                            .startswith(b"%PDF-"))
            from src.plugins import PluginRegistry
            from src.plugins.health import collect_health
            registry = PluginRegistry(wb)
            registry.bootstrap()
            health = collect_health(Workspace.open(wb), registry)
            self.assertEqual(health["status"], "healthy", health["items"])
            self.assertEqual(health["healthy"], health["total"])


class Day0UiWiringTests(unittest.TestCase):
    def test_page_and_feed_wiring(self):
        from src.web.page import combined_page_source
        PAGE = combined_page_source()
        for token in (
                "quick-ddl-date", "quick-ddl-time", "quick-ddl-priority",
                "quick-ddl-smart-fold", "quick-ddl-smart-fill",
                "syncWorkspaceAfterDemoChange", "PLUGIN_ROUTE_INFO",
                "showPluginGuide", "一键启用并打开", "data-market-enable",
                'information:"资讯"', "closePluginOverlays", "aria-hidden",
                'id="tab-plugin-guide"'):
            self.assertIn(token, PAGE, token)
        self.assertNotIn("300 秒", PAGE)
        self.assertNotIn("exam.date", PAGE)
        feed = (ROOT / "registry" / "bundles" / "info_feed" / "web"
                / "feed.js").read_text(encoding="utf-8")
        for token in ("立即抓取预览", "删除自定义源", "data-custom-preview",
                      "data-custom-delete",
                      "/api/info_feed/custom-source/preview",
                      "/api/info_feed/custom-source/delete",
                      "folioforge:tab-change"):
            self.assertIn(token, feed, token)


if __name__ == "__main__":
    unittest.main()
