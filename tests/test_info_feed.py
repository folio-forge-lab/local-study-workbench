# -*- coding: utf-8 -*-
"""Info Feed：状态初始化、订阅/筛选、加待办去重、同步路由与页面接线。"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.planner.ddl import load_items  # noqa: E402
from src.plugins.health import HostApi  # noqa: E402
from src.web.server import create_web_server  # noqa: E402
from plugins.info_feed import routes, store  # noqa: E402

BUNDLE = ROOT / "registry" / "bundles" / "info_feed"
LOOPBACK = ".".join(("127", "0", "0", "1"))
NODE = shutil.which("node")


class FakeRegistry:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def notify_event(self, event: str, payload: dict | None = None) -> None:
        self.events.append((event, payload or {}))


class FeedStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.workspace = Workspace.open(self.wb)

    def test_state_initializes_from_examples(self) -> None:
        store.ensure_state(self.workspace)
        for name in ("feed_catalog.json", "feed_items.json",
                     "feed_subscriptions.json", "feed_added.json"):
            self.assertTrue((self.wb / "state" / name).is_file(), name)
        catalog = store.load_catalog(self.workspace)
        self.assertEqual([group["id"] for group in catalog["groups"]],
                         ["org_main", "dept_cs"])
        self.assertEqual(catalog["quick_links"][0]["type"], "calendar_widget")
        types = {source["type"] for group in catalog["groups"]
                 for source in group["sources"]}
        self.assertEqual(types, {"web", "rss", "local_push"})
        items = store.load_items(self.workspace)
        self.assertEqual(len(items), 8)
        self.assertEqual(store.load_subscriptions(self.workspace),
                         ["cs_news", "org_calendar", "org_notice"])

    def test_view_filter_and_keyword_search(self) -> None:
        subscribed = store.view(self.workspace, filter_mode="subscribed")
        self.assertEqual(len(subscribed["items"]), 7)
        self.assertNotIn("demo-007",
                         [row["id"] for row in subscribed["items"]])
        everything = store.view(self.workspace, filter_mode="all")
        self.assertEqual(len(everything["items"]), 8)
        self.assertIn("demo-007",
                      [row["id"] for row in everything["items"]])
        hit = store.view(self.workspace, filter_mode="all", query="体育馆")
        self.assertEqual([row["id"] for row in hit["items"]], ["demo-004"])
        by_source = store.view(self.workspace, filter_mode="all",
                               query="院系公告")
        self.assertTrue(by_source["items"])
        self.assertTrue(all(row["source_name"] == "院系公告"
                            for row in by_source["items"]))
        self.assertEqual(hit["counts"]["total"], 8)

    def test_subscription_persists(self) -> None:
        saved = store.save_subscriptions(self.workspace,
                                         ["cs_push", "org_notice"])
        self.assertEqual(saved, ["cs_push", "org_notice"])
        view = store.view(self.workspace, filter_mode="subscribed")
        self.assertEqual({row["source_id"] for row in view["items"]},
                         {"cs_push", "org_notice"})
        result = routes.post_subscriptions(
            self.workspace, {"toggles": {"cs_news": True}})
        self.assertEqual(result["source_ids"],
                         ["cs_news", "cs_push", "org_notice"])

    def test_sync_local_push_items(self) -> None:
        result = routes.post_sync(self.workspace, {"items": [{
            "id": "push-1", "source_id": "cs_push",
            "title": "本地推送条目", "category": "未知分类",
            "published_at": "2026-12-13 09:00",
            "summary": "来自本地推送的示例",
        }, {
            "id": "bad-1", "source_id": "missing_source",
            "title": "无信源",
        }]})
        self.assertTrue(result["ok"])
        self.assertEqual(result["added"], 1)
        self.assertTrue(result["warnings"])
        row = next(item for item in store.load_items(self.workspace)
                   if item["id"] == "push-1")
        self.assertEqual(row["category"], "其他")
        self.assertEqual(row["date"], "2026-12-13")

    def test_catalog_sync_and_gateway_ingest(self) -> None:
        payload = load_json(BUNDLE / "feed_catalog.example.json")
        payload["groups"][1]["sources"].append({
            "id": "dept_push2", "name": "本地推送备用",
            "type": "local_push", "default_subscribed": True})
        payload["quick_links"].append({
            "id": "portal", "label": "信息门户",
            "type": "link", "url": "https://example.com/portal"})
        result = routes.post_catalog(self.workspace, payload)
        self.assertIn("dept_push2",
                      [source["id"] for group in result["groups"]
                       for source in group["sources"]])
        self.assertIn("portal",
                      [link["id"] for link in result["quick_links"]])
        first = routes.gateway_feed(
            self.workspace,
            ["单篇转发标题", "|", "https://example.com/article"])
        self.assertTrue(first["ok"])
        item = first["result"]["item"]
        self.assertEqual(item["url"], "https://example.com/article")
        source = next(source for group in store.load_catalog(
            self.workspace)["groups"] for source in group["sources"]
            if source["id"] == item["source_id"])
        self.assertEqual(source["type"], "local_push")
        second = routes.gateway_feed(
            self.workspace,
            ["单篇转发标题", "|", "https://example.com/article"])
        self.assertEqual(second["result"]["item"]["id"], item["id"])
        self.assertEqual(
            len([row for row in store.load_items(self.workspace)
                 if row["id"] == item["id"]]), 1)

    def test_catalog_replacement_seeds_default_subscriptions(self) -> None:
        replacement = {
            "groups": [{
                "id": "fresh", "name": "新分组",
                "sources": [
                    {"id": "fresh_main", "name": "主信源",
                     "type": "web", "default_subscribed": True},
                    {"id": "fresh_push", "name": "本地推送",
                     "type": "local_push", "default_subscribed": False},
                ],
            }],
            "quick_links": [{"id": "calendar", "label": "校历",
                             "type": "calendar_widget", "url": ""}],
        }
        result = routes.post_catalog(self.workspace, replacement)
        status = {source["id"]: source["subscribed"]
                  for group in result["groups"] for source in group["sources"]}
        self.assertEqual(status, {"fresh_main": True, "fresh_push": False})
        self.assertEqual(result["counts"]["subscribed_sources"], 1)

    def test_host_api_add_ddl_and_dedupe(self) -> None:
        registry = FakeRegistry()
        store.bind_host_api(self.wb, HostApi(self.wb, "info_feed",
                                             registry=registry))
        first = routes.post_add_ddl(self.workspace, {"item_id": "demo-001"})
        self.assertFalse(first["already"])
        self.assertEqual(first["due"], "2026-12-15 17:00")
        second = routes.post_add_ddl(self.workspace, {"item_id": "demo-001"})
        self.assertTrue(second["already"])
        self.assertEqual(first["ddl_id"], second["ddl_id"])
        items = load_items(self.wb / "ddls.json")
        added = [item for item in items if item.title == "春季学期选课安排（示例）"]
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0].link,
                         "https://example.com/notices/course-selection")
        self.assertIn("综合信息网", added[0].note)
        self.assertEqual(registry.events[0][0], "ddl.added")
        added_state = store.load_added(self.workspace)
        self.assertEqual(added_state["demo-001"]["ddl_id"], first["ddl_id"])


class FeedWebTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        state_dir = self.wb / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        save_json(state_dir / "plugins.json", {
            "schema_version": "1.0",
            "plugins": {"info_feed": {"enabled": True, "source": "user"}},
        })
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=30) as response:
            return response.status, json.loads(response.read())

    def _post(self, path: str, payload: dict):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read())

    def test_nav_and_feed_routes(self) -> None:
        plugins = self._get("/api/plugins?probe=0")[1]
        self.assertIn("info_feed",
                      [tab["id"] for tab in plugins["nav_tabs"]])
        feed = self._get("/api/info_feed?filter=all")[1]
        self.assertTrue(feed["ok"])
        self.assertEqual(len(feed["items"]), 8)
        self.assertEqual(feed["semester"]["id"], "2026-fall")
        filtered = self._post("/api/info_feed/subscriptions",
                              {"source_ids": ["org_notice"]})
        self.assertEqual(filtered["source_ids"], ["org_notice"])
        subscribed = self._get("/api/info_feed?filter=subscribed")[1]
        self.assertTrue(all(row["source_id"] == "org_notice"
                            for row in subscribed["items"]))
        added = self._post("/api/info_feed/add-ddl", {"item_id": "demo-001"})
        self.assertTrue(added["ok"])
        again = self._post("/api/info_feed/add-ddl", {"item_id": "demo-001"})
        self.assertTrue(again["already"])
        synced = self._post("/api/info_feed/sync", {"items": [{
            "id": "push-web", "source_id": "cs_push",
            "title": "网页同步条目", "published_at": "2026-12-14",
        }]})
        self.assertEqual(synced["added"], 1)
        catalog = load_json(BUNDLE / "feed_catalog.example.json")
        catalog["quick_links"].append({
            "id": "portal", "label": "信息门户",
            "type": "link", "url": "https://example.com/portal"})
        updated = self._post("/api/info_feed/catalog", catalog)
        self.assertTrue(updated["ok"])
        self.assertIn("portal",
                      [link["id"] for link in updated["quick_links"]])


class FeedWiringTests(unittest.TestCase):
    def test_examples_and_manifest_are_neutral(self) -> None:
        catalog = load_json(BUNDLE / "feed_catalog.example.json")
        items = load_json(BUNDLE / "feed_items.example.json")["items"]
        self.assertEqual([group["id"] for group in catalog["groups"]],
                         ["org_main", "dept_cs"])
        self.assertEqual(catalog["quick_links"][0]["type"],
                         "calendar_widget")
        self.assertTrue(items and all("source_id" in row for row in items))
        manifest = load_json(BUNDLE / "plugin.json")
        self.assertEqual(manifest["id"], "info_feed")
        self.assertFalse(manifest["default_enabled"])
        self.assertEqual(manifest["nav_tabs"][0]["render"], "web/feed.js")
        paths = [entry["path"] for entry in manifest["api_handlers"]]
        for path in ("/api/info_feed", "/api/info_feed/subscriptions",
                     "/api/info_feed/add-ddl", "/api/info_feed/sync",
                     "/api/info_feed/catalog"):
            self.assertIn(path, paths)
        self.assertEqual(manifest["gateway_commands"][0]["name"], "feed")
        js = (BUNDLE / "web" / "feed.js").read_text(encoding="utf-8")
        for token in ("quick_links", "calendar_widget", "+ 添加订阅",
                      "已订阅", "加进待办", "已加待办", "今天", "明天",
                      "feedDateLabel", "state/feed_subscriptions.json",
                      "要报名", "报名截止",
                      'value="${esc(source.id)}"',
                      ".map(el=>el.dataset.source)"):
            self.assertIn(token, js, token)
        self.assertNotIn(b"\r\n", js.encode("utf-8"))


@unittest.skipUnless(NODE, "node 未安装，跳过 JS 用例")
class FeedJsTests(unittest.TestCase):
    def test_node_check_and_date_labels(self) -> None:
        js_path = BUNDLE / "web" / "feed.js"
        result = subprocess.run([NODE, "--check", str(js_path)],
                                capture_output=True, text=True, timeout=60,
                                encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
function grab(sig){
  const start = src.indexOf(sig);
  if(start < 0) throw new Error('missing ' + sig);
  const end = src.indexOf('\n  }\n', start);
  return src.slice(start, end + 4);
}
const weekLine = src.slice(src.indexOf('const WEEKDAYS ='),
  src.indexOf('\n', src.indexOf('const WEEKDAYS =')) + 1);
eval(weekLine.replace('const WEEKDAYS', 'var WEEKDAYS'));
eval(grab('function parseFeedDate('));
eval(grab('function feedDateLabel('));
const today = new Date(2026, 11, 13);
process.stdout.write(JSON.stringify([
  feedDateLabel('2026-12-13', today),
  feedDateLabel('2026-12-14', today),
  feedDateLabel('2026-12-18', today),
  feedDateLabel('', today),
]));
"""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        (tmp / "date.js").write_text(harness, encoding="utf-8")
        result = subprocess.run([NODE, str(tmp / "date.js"), str(js_path)],
                                capture_output=True, text=True, timeout=60,
                                encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout),
                         ["今天", "明天", "12月18日 周五", "日期待定"])


if __name__ == "__main__":
    unittest.main()
