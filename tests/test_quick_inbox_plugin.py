# -*- coding: utf-8 -*-
"""Quick Inbox 灵感剪藏：存储、抓取降级、转存、Web 与网关指令。"""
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
from unittest.mock import patch
from urllib.parse import quote

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.common.workspace import Workspace  # noqa: E402
from src.gateway import create_server as create_gateway  # noqa: E402
from src.onboarding.course import create_course  # noqa: E402
from src.plugins import PluginRegistry  # noqa: E402
from src.web.server import create_web_server  # noqa: E402
import _demo_support  # noqa: F401,E402 - 官方单源包路径
from plugins.quick_inbox import commands, store  # noqa: E402

PLUGIN_ID = "quick_inbox"
LOOPBACK = ".".join(("127", "0", "0", "1"))
NOW = datetime(2026, 12, 12, 9, 0)


def _space(workspace, slug, name, category):
    return create_course(workspace, {
        "name": name, "slug": slug, "category": category})


class QuickInboxStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.workspace = Workspace.open(self.root)

    def test_create_filter_archive_and_summary(self) -> None:
        first = store.create(self.workspace, "周六去露营，带上相机。",
                             tags="生活, 灵感", now=NOW, fetch_title=False)
        second = store.create(self.workspace, "读完《人类简史》第三章",
                              tags=["阅读", "灵感"], now=NOW,
                              fetch_title=False)
        self.assertEqual(first["id"], "c-0001")
        self.assertEqual(second["id"], "c-0002")
        self.assertEqual(first["tags"], ["生活", "灵感"])
        self.assertEqual(first["kind"], "text")
        self.assertTrue((self.root / "clips" / "clips.json").is_file())

        hits = store.list_clips(self.workspace, "露营")
        self.assertEqual([clip["id"] for clip in hits], ["c-0001"])
        by_tag = store.list_clips(self.workspace, "#阅读")
        self.assertEqual([clip["id"] for clip in by_tag], ["c-0002"])

        archived = store.archive(self.workspace, first["id"], True, now=NOW)
        self.assertTrue(archived["archived"])
        self.assertEqual([clip["id"] for clip in
                          store.list_clips(self.workspace)], ["c-0002"])
        self.assertEqual(len(store.list_clips(self.workspace,
                                              include_archived=True)), 2)
        data = store.summary(self.workspace, now=NOW)
        self.assertEqual(data["stats"],
                         {"total": 1, "today": 1, "archived": 1})
        self.assertEqual([clip["id"] for clip in data["clips"]], ["c-0002"])

        restored = store.archive(self.workspace, first["id"], False, now=NOW)
        self.assertFalse(restored["archived"])
        with self.assertRaises(store.ClipError):
            store.create(self.workspace, "   ", fetch_title=False)

    def test_url_title_fetch_is_optional_and_degradable(self) -> None:
        clip = store.create(self.workspace, "https://example.com/post?x=1",
                            now=NOW, fetch_title=False)
        self.assertEqual(clip["kind"], "link")
        self.assertEqual(clip["url"], "https://example.com/post?x=1")
        self.assertEqual(clip["title"], clip["url"])

        self.assertTrue(store.enrich_title(
            self.workspace, clip["id"],
            fetcher=lambda url: "Example Post"))
        listed = store.list_clips(self.workspace)[0]
        self.assertEqual(listed["title"], "Example Post")
        self.assertFalse(store.enrich_title(
            self.workspace, clip["id"], fetcher=lambda url: "Again"))

        thought = store.create(
            self.workspace, "看看这个 https://example.com/x 很有意思",
            now=NOW, fetch_title=False)
        self.assertEqual(thought["kind"], "link")
        self.assertTrue(thought["title"].startswith("看看这个"))

        with patch.object(store, "_schedule_enrichment") as schedule:
            store.create(self.workspace, "https://example.com/background",
                         now=NOW)
            schedule.assert_called_once()

        markup = "<html><head><title> Hello &amp; World </title></head></html>"
        self.assertEqual(store.extract_title(markup), "Hello & World")
        self.assertEqual(store.fetch_url_title("file:///tmp/x"), "")

    def test_save_to_life_and_project_spaces(self) -> None:
        _space(self.workspace, "life-book", "生活手账", "life")
        _space(self.workspace, "project-lab", "项目实验室", "project")
        _space(self.workspace, "study-notes", "学习空间", "study")
        clip = store.create(self.workspace, "露营清单：帐篷、相机、咖啡。",
                            tags="露营 清单", now=NOW, fetch_title=False)
        result = store.to_space(self.workspace, clip["id"], "life-book",
                                now=NOW)
        self.assertTrue(result["ok"])
        self.assertEqual(result["space"]["category"], "life")
        self.assertTrue(result["path"].startswith("剪藏/2026/"))
        self.assertTrue(result["url"].startswith("/api/file?"))
        target = (self.root / "courses" / "life-book" / "materials"
                  / result["path"])
        self.assertTrue(target.is_file())
        markdown = target.read_text(encoding="utf-8")
        self.assertIn("# 露营清单", markdown)
        self.assertIn("#露营", markdown)
        self.assertIn("帐篷、相机、咖啡", markdown)
        saved = result["clip"]["saved_to"]
        self.assertEqual(saved[-1]["space"], "life-book")
        self.assertEqual(saved[-1]["path"], result["path"])

        again = store.to_space(self.workspace, clip["id"], "life-book",
                               now=NOW)
        self.assertEqual(len(again["clip"]["saved_to"]), 1)
        project = store.to_space(self.workspace, clip["id"], "project-lab",
                                 now=NOW)
        self.assertEqual(len(project["clip"]["saved_to"]), 2)
        with self.assertRaises(store.ClipError):
            store.to_space(self.workspace, clip["id"], "study-notes", now=NOW)

    def test_gateway_helpers(self) -> None:
        result = commands.gateway_clip(self.workspace, ["记录", "一个灵感"])
        self.assertTrue(result["ok"])
        self.assertIn("记录 一个灵感", result["message"])
        listed = commands.gateway_clips(self.workspace, [])
        self.assertIn("记录 一个灵感", listed["message"])
        empty = commands.gateway_clip(self.workspace, [])
        self.assertFalse(empty["ok"])
        self.assertIn("/clip", empty["message"])


class QuickInboxManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.registry = PluginRegistry(self.root,
                                       plugins_dir=ROOT / "plugins")

    def test_manifest_surfaces_and_hot_toggle(self) -> None:
        manifest = self.registry.manifest(PLUGIN_ID)
        self.assertIsNotNone(manifest)
        self.assertFalse(manifest.default_enabled)
        self.assertFalse(self.registry.enabled(PLUGIN_ID))
        self.registry.toggle(PLUGIN_ID)
        self.assertEqual([tab["id"] for tab in self.registry.nav_tabs()],
                         ["clips"])
        self.assertTrue(self.registry.widgets(Workspace.open(self.root)))
        names = [entry["name"] for entry in
                 self.registry.manifests[PLUGIN_ID].gateway_commands]
        self.assertEqual(names, ["clip", "clips"])
        clip_entry = self.registry.gateway_command("clip")
        clips_entry = self.registry.gateway_command("clips")
        self.assertEqual(clip_entry["handler"].__name__, "gateway_clip")
        self.assertEqual(clips_entry["handler"].__name__, "gateway_clips")
        self.assertIsNotNone(self.registry.find_route("GET", "/api/clips"))
        self.assertIsNotNone(self.registry.find_route("POST", "/api/clips"))


class QuickInboxWebAndGatewayTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.wb = self.root / "wb"
        self.wb.mkdir()
        workspace = Workspace.open(self.wb)
        _space(workspace, "life-book", "生活手账", "life")
        _space(workspace, "project-lab", "项目实验室", "project")
        PluginRegistry(self.wb).toggle(PLUGIN_ID)
        self.web = create_web_server(self.wb, host="localhost", port=0)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)
        self.web_base = f"http://{LOOPBACK}:{self.web.server_address[1]}"
        self.gateway = create_gateway(self.wb, host="localhost", port=0,
                                      token="clip-token")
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

    def test_web_clip_flow_widget_and_asset(self) -> None:
        health = self._json(self.web_base, "/api/health")
        self.assertEqual(health["tabs"], 4)
        self.assertEqual(health["plugins"]["enabled"], [PLUGIN_ID])
        plugins = self._json(self.web_base, "/api/plugins?probe=0")
        self.assertEqual([tab["id"] for tab in plugins["nav_tabs"]],
                         ["clips"])
        overview = self._json(self.web_base, "/api/overview")
        self.assertEqual([widget["id"] for widget in overview["widgets"]],
                         ["recent_clips"])

        created = self._json(self.web_base, "/api/clips", payload={
            "content": "周末露营清单：帐篷、相机。", "tags": "生活, 露营"})
        self.assertTrue(created["ok"])
        clip_id = created["clip"]["id"]
        listed = self._json(
            self.web_base, "/api/clips?q=" + quote("露营"))
        self.assertEqual([clip["id"] for clip in listed["clips"]], [clip_id])

        archived = self._json(self.web_base, "/api/clips/archive", payload={
            "id": clip_id, "archived": True})
        self.assertTrue(archived["clip"]["archived"])
        self.assertEqual(self._json(self.web_base, "/api/clips")["clips"], [])
        restored = self._json(self.web_base, "/api/clips/archive", payload={
            "id": clip_id, "archived": False})
        self.assertFalse(restored["clip"]["archived"])

        moved = self._json(self.web_base, "/api/clips/save-to-space",
                           payload={"id": clip_id, "space": "life-book"})
        self.assertTrue(moved["ok"])
        self.assertTrue((self.wb / "courses" / "life-book" / "materials"
                         / moved["path"]).is_file())
        with urllib.request.urlopen(self.web_base + moved["url"],
                                    timeout=20) as response:
            body = response.read().decode("utf-8")
        self.assertIn("周末露营清单", body)
        self.assertIn("#露营", body)

        overview = self._json(self.web_base, "/api/overview")
        widget = overview["widgets"][0]
        self.assertEqual(widget["stats"][0], {"label": "剪藏", "value": 1})
        self.assertIn("周末露营", widget["items"][0]["title"])

        with urllib.request.urlopen(
                self.web_base + "/plugin-assets/quick_inbox/web/clips.js",
                timeout=20) as response:
            script = response.read().decode("utf-8")
        self.assertIn('registerTab("clips"', script)

        workspace = Workspace.open(self.wb)
        _space(workspace, "study-notes", "学习空间", "study")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._json(self.web_base, "/api/clips/save-to-space",
                       payload={"id": clip_id, "space": "study-notes"})
        self.assertEqual(ctx.exception.code, 400)

    def test_gateway_discovery_help_and_commands(self) -> None:
        auth = {"Authorization": "Bearer clip-token"}
        meta = self._json(self.gateway_base, "/api/bot/commands",
                          headers=auth)
        quick = next(item for item in meta["plugins"]
                     if item["id"] == PLUGIN_ID)
        self.assertTrue(quick["enabled"])
        self.assertEqual([item["name"] for item in quick["gateway_commands"]],
                         ["clip", "clips"])
        self.assertEqual([item["name"] for item in meta["commands"]],
                         ["clip", "clips"])
        self.assertNotIn("handler", meta["commands"][0])

        help_text = self._json(self.gateway_base, "/api/bot/command",
                               payload={"text": "/help"}, headers=auth)
        self.assertIn("/clip <内容或链接>", help_text["message"])
        self.assertIn("/clips", help_text["message"])

        saved = self._json(self.gateway_base, "/api/bot/command",
                           payload={"text": "/clip 微信里闪现的灵感"},
                           headers=auth)
        self.assertTrue(saved["ok"])
        self.assertIn("已剪藏", saved["message"])
        recent = self._json(self.gateway_base, "/api/bot/command",
                            payload={"text": "/clips"}, headers=auth)
        self.assertTrue(recent["ok"])
        self.assertIn("微信里闪现的灵感", recent["message"])
        empty = self._json(self.gateway_base, "/api/bot/command",
                           payload={"text": "/clip"}, headers=auth)
        self.assertFalse(empty["ok"])
        self.assertIn("/clip", empty["message"])

    def test_disabled_plugin_command_is_rejected(self) -> None:
        empty = self.root / "empty-gw"
        empty.mkdir()
        gateway = create_gateway(empty, host="localhost", port=0)
        threading.Thread(target=gateway.serve_forever, daemon=True).start()
        self.addCleanup(gateway.server_close)
        self.addCleanup(gateway.shutdown)
        base = f"http://{LOOPBACK}:{gateway.server_address[1]}"
        result = self._json(base, "/api/bot/command",
                            payload={"text": "/clips"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "plugin_disabled")


if __name__ == "__main__":
    unittest.main()
