# -*- coding: utf-8 -*-
"""Batch 2：跨插件统一检索 search_all 与离线助手面板回归用例。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.plugins import PluginRegistry  # noqa: E402
from src.web import data as web_data  # noqa: E402
from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()


KEY = "星云检索关键词"


class UnifiedSearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.workspace = Workspace.open(self.wb)
        # 演示工作区含历史学习数据，注册表会自动启用 study_pack。
        registry = PluginRegistry(self.wb)
        for plugin_id in ("info_feed", "quick_inbox", "habit_pulse"):
            if not registry.enabled(plugin_id):
                registry.toggle(plugin_id)
        self._seed_sources()
        self.result = web_data.search_all(Workspace.open(self.wb), KEY,
                                          limit=80)

    def _seed_sources(self) -> None:
        # DDL
        ddls = load_json(self.wb / "ddls.json")
        ddls.append({
            "id": 99, "course": "calculus-1", "title": f"{KEY} 作业",
            "due": "2026-12-31 23:59", "status": "pending",
            "note": f"备注 {KEY}", "source_label": "demo"})
        save_json(self.wb / "ddls.json", ddls)
        # Info Feed 数据表
        state = self.wb / "state"
        state.mkdir(parents=True, exist_ok=True)
        save_json(state / "feed_items.json", {
            "schema_version": "1.0", "updated_at": "2026-12-15T00:00:00+08:00",
            "items": [{
                "id": "feed-nebula", "source_id": "org_notice",
                "category": "通知", "title": f"{KEY} 公告",
                "summary": f"公告摘要包含 {KEY}",
                "published_at": "2026-12-14 10:00", "url": ""}]})
        save_json(state / "feed_catalog.json", {
            "schema_version": "1.0", "groups": [{
                "id": "org_main", "name": "机构总览",
                "sources": [{"id": "org_notice", "name": "综合信息网",
                             "type": "web", "default_subscribed": True}]}],
            "quick_links": []})
        # Quick Inbox 剪藏
        (self.wb / "clips").mkdir(parents=True, exist_ok=True)
        save_json(self.wb / "clips" / "clips.json", {
            "schema_version": "1.0", "clips": [{
                "id": "c-0001", "kind": "text",
                "title": f"{KEY} 剪藏", "content": f"内容 {KEY}",
                "tags": ["灵感"], "url": "", "archived": False,
                "created_at": "2026-12-14T10:00:00+08:00"}]})
        # Habit Pulse 习惯
        (self.wb / "habits").mkdir(parents=True, exist_ok=True)
        save_json(self.wb / "habits" / "habits.json", {
            "schema_version": "1.0",
            "habits": [{"id": "h-0001", "name": f"{KEY}习惯",
                        "period": "daily", "archived": False}],
            "checkins": {"h-0001": ["2026-12-14"]}})
        # 题库
        bank_path = (self.wb / "courses" / "intro-cs" / "bank"
                     / "question_bank.json")
        if bank_path.is_file():
            bank = load_json(bank_path)
            bank.setdefault("questions", []).append({
                "question_id": "q-nebula", "title": f"{KEY} 题目",
                "chapter": "nebula", "stem_md": f"题干 {KEY}",
                "answer_md": f"答案 {KEY}", "tags": ["nebula"],
                "difficulty": 1})
            save_json(bank_path, bank)

    def test_cross_source_results_are_structured(self) -> None:
        by_type = {section["source_type"]: section
                   for section in self.result["sections"]}
        for source_type in ("ddl", "info_feed", "clip", "habit", "question"):
            self.assertIn(source_type, by_type, source_type)
            item = by_type[source_type]["items"][0]
            self.assertEqual(item["source_type"], source_type)
            self.assertEqual(item["type"], source_type)
            self.assertTrue(item["title"])
            self.assertIn("snippet", item)
            self.assertIsInstance(item.get("tags"), list)
            self.assertTrue(item.get("anchor"))
            self.assertIn("tab", item["anchor"])
            self.assertTrue(item.get("semester_id"))
        self.assertTrue(self.result["total"] > 0)
        counts = {cat["id"]: cat["count"] for cat in self.result["categories"]}
        for key in ("all", "notes", "ddl", "info_feed", "clips",
                    "questions", "habits"):
            self.assertIn(key, counts)
        self.assertGreaterEqual(counts["ddl"], 1)
        self.assertGreaterEqual(counts["questions"], 1)
        self.assertTrue(any(group["items"] for group in self.result["groups"]))
        # anchor 契约
        ddl = by_type["ddl"]["items"][0]
        self.assertEqual(ddl["anchor"]["tab"], "affairs")
        question = by_type["question"]["items"][0]
        self.assertEqual(question["anchor"]["tab"], "exam")

    def test_legacy_sources_still_work(self) -> None:
        result = web_data.search_all(Workspace.open(self.wb), "极限")
        self.assertGreaterEqual(result["total"], 1)
        types = {item["source_type"] for section in result["sections"]
                 for item in section["items"]}
        self.assertTrue(types & {"lecture", "brick", "material"})

    def test_missing_tables_and_disabled_plugins_degrade(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "empty"
            root.mkdir()
            result = web_data.search_all(Workspace.open(root), KEY)
            self.assertTrue(result["ok"])
            self.assertEqual(result["total"], 0)
            self.assertEqual(result["sections"], [])
        # 明确停用插件时跳过其数据
        state = self.wb / "state" / "plugins.json"
        payload = load_json(state)
        payload.setdefault("plugins", {})["info_feed"] = {
            "enabled": False, "source": "test", "updated_at": ""}
        save_json(state, payload)
        result = web_data.search_all(Workspace.open(self.wb), KEY, limit=80)
        types = {item["source_type"] for section in result["sections"]
                 for item in section["items"]}
        self.assertNotIn("info_feed", types)
        self.assertIn("clip", types)

    def test_assistant_tools_catalog(self) -> None:
        tools = web_data.assistant_tools(Workspace.open(self.wb),
                                         PluginRegistry(self.wb))
        ids = {tool["id"] for tool in tools}
        self.assertIn("ddl", ids)
        self.assertIn("brick", ids)
        self.assertIn("mock", ids)
        self.assertTrue(all(tool.get("label") for tool in tools))


class SearchAssistantUiWiringTests(unittest.TestCase):
    def test_search_modal_and_shortcut_wiring(self) -> None:
        for token in (
            "GSEARCH_FILTERS", "讲义砖块", "信息流", "剪藏", "题库",
            "highlightQuery", "gs-mark", "gsearch-filters",
            "gsearch-kbd", "collectSearchSections", "navigateSearchResult",
            "waitForSearchTarget", "search-hit-flash",
            "ArrowDown", "ArrowUp", "ctrlKey", "metaKey", ".toLowerCase() === \"k\"",
            'data-ddl-id="${esc(d.id)}"',
        ):
            self.assertIn(token, PAGE, token)

    def test_assistant_catalog_and_offline_chips(self) -> None:
        for token in (
            'id="chat-tools"', 'id="chat-quick-actions"',
            "renderAssistantMeta", "assistant_tools", "llm_enabled",
            "查看本周到期 DDL", "汇总未读信息流", "开启 10 题抽认卡速刷",
            "前往模拟考试", "data-chat-quick", "summarizeUnreadFeed",
            "startFlashcardDrill", "本地工具能力目录",
        ):
            self.assertIn(token, PAGE, token)


if __name__ == "__main__":
    unittest.main()
