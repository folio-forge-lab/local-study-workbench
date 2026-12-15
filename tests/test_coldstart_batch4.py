# -*- coding: utf-8 -*-
"""Batch 4：冷启动导入、双沙盒切换、自定义订阅、收件箱分流与路由修复。"""
from __future__ import annotations

import base64
import http.client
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

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.onboarding import bind_local_folder, import_space_files  # noqa: E402
from src.onboarding.course import create_course  # noqa: E402
from src.plugins import PluginRegistry  # noqa: E402
from src.web import data as web_data  # noqa: E402
from src.web.page import PAGE  # noqa: E402
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))
BUNDLES = ROOT / "registry" / "bundles"


class UploadAndBindFolderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "wb"
        self.root.mkdir()
        self.workspace = Workspace.open(self.root)
        create_course(self.workspace, {
            "name": "学习空间", "slug": "study-one", "category": "study"})
        self.workspace = Workspace.open(self.root)

    def test_multi_format_upload_archives_to_space(self) -> None:
        files = [
            {"name": "notes.md", "content_base64": base64.b64encode(
                "# 讲义\n内容".encode("utf-8")).decode("ascii")},
            {"name": "slides.pdf", "content_base64": base64.b64encode(
                b"%PDF-1.4 demo").decode("ascii")},
            {"name": "lecture.mp4", "content_base64": base64.b64encode(
                b"\x00\x00\x00\x18ftypmp42data").decode("ascii")},
            {"name": "audio.mp3", "content_base64": base64.b64encode(
                b"ID3demo").decode("ascii")},
            {"name": "extra.txt", "content_base64": base64.b64encode(
                b"plain").decode("ascii")},
            {"name": "bad.exe", "content_base64": base64.b64encode(
                b"MZ").decode("ascii")},
        ]
        result = import_space_files(self.workspace, {
            "slug": "study-one", "files": files})
        self.assertTrue(result["ok"])
        self.assertEqual(result["count"], 5)
        self.assertEqual(len(result["errors"]), 1)
        kinds = {item["name"]: item["kind"] for item in result["imported"]}
        self.assertEqual(kinds["notes.md"], "text")
        self.assertEqual(kinds["slides.pdf"], "pdf")
        self.assertEqual(kinds["lecture.mp4"], "video")
        self.assertEqual(kinds["audio.mp3"], "audio")
        self.assertEqual(kinds["extra.txt"], "text")
        base = self.root / "courses" / "study-one" / "materials" / "导入上传"
        stored = sorted(path.name for path in base.rglob("*") if path.is_file())
        for name in ("notes.md", "slides.pdf", "lecture.mp4", "audio.mp3",
                     "extra.txt"):
            self.assertIn(name, stored)
        self.assertNotIn("bad.exe", stored)
        view = web_data.spaces_view(Workspace.open(self.root), slug="study-one")
        items = {item["name"]: item for item in view["spaces"][0]["items"]}
        self.assertEqual(items["lecture.mp4"]["kind"], "video")
        self.assertEqual(items["audio.mp3"]["kind"], "audio")
        self.assertEqual(items["slides.pdf"]["kind"], "pdf")
        # 路径穿越文件名被安全化，不越出资料目录
        evil = import_space_files(self.workspace, {
            "slug": "study-one",
            "files": [{"name": "../../evil.md", "content_base64": base64.b64encode(
                b"x").decode("ascii")}]})
        self.assertEqual(evil["imported"][0]["name"], "evil.md")
        self.assertTrue(any(path.name == "evil.md"
                            for path in base.rglob("evil.md")))
        with self.assertRaises(Exception):
            import_space_files(self.workspace, {"slug": "missing",
                                                "files": files[:1]})
        with self.assertRaises(Exception):
            import_space_files(self.workspace, {"slug": "study-one", "files": []})

    def test_bind_local_folder_read_only_and_auto_space(self) -> None:
        folder = Path(self._tmp.name) / "local_notes"
        folder.mkdir()
        (folder / "2026-09-01_intro.md").write_text(
            "# 导入讲义\n\n正文", encoding="utf-8")
        (folder / "2026-09-02_more.md").write_text(
            "# 第二讲\n\n正文", encoding="utf-8")
        before = sorted(path.name for path in folder.iterdir())
        result = bind_local_folder(self.workspace, {
            "slug": "study-one", "path": str(folder), "file_glob": "*.md"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["sessions_total"], 2)
        self.assertEqual(result["source"]["root"], str(folder.resolve()))
        # 只读：原目录文件未被改动或增删
        self.assertEqual(sorted(path.name for path in folder.iterdir()), before)
        binding = Workspace.open(self.root).binding("study-one")
        source = next(item for item in binding.sources
                      if item.source_id == "local-folder")
        self.assertEqual(source.layout, "flat_dir")
        self.assertEqual(source.root, str(folder.resolve()))
        sessions = load_json(self.root / "courses" / "study-one"
                             / "sessions_index.json")
        self.assertEqual(sessions["counts"]["total"], 2)
        # 自动新建空间并绑定
        auto = bind_local_folder(self.workspace, {
            "path": str(folder), "name": "自动绑定空间", "category": "study"})
        self.assertTrue(auto["ok"])
        self.assertTrue(auto["course"]["slug"].startswith("space-"))
        # 非法路径
        with self.assertRaises(Exception):
            bind_local_folder(self.workspace, {
                "slug": "study-one", "path": str(folder / "missing")})
        with self.assertRaises(Exception):
            bind_local_folder(self.workspace, {
                "slug": "study-one", "path": str(folder),
                "file_glob": "../*.md"})


class Batch4WebTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        registry = PluginRegistry(self.wb)
        for plugin_id in ("info_feed", "quick_inbox", "habit_pulse"):
            if not registry.enabled(plugin_id):
                registry.toggle(plugin_id)
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]
        self.base = f"http://{LOOPBACK}:{self.port}"

    def _get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post(self, path: str, payload: dict):
        req = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_custom_feed_source_persists_and_subscribes(self) -> None:
        payload = self._post("/api/info_feed/custom-source", {
            "name": "学院通知 RSS", "url": "https://example.edu/feed.xml",
            "category": "教务", "fetch_interval_min": 30})
        self.assertTrue(payload["ok"])
        source = payload["source"]
        self.assertEqual(source["name"], "学院通知 RSS")
        self.assertEqual(source["type"], "rss")
        self.assertEqual(source["category"], "教务")
        self.assertEqual(source["fetch_interval_min"], 30)
        self.assertTrue(source["custom"])
        catalog = load_json(self.wb / "state" / "feed_catalog.json")
        found = [src for grp in catalog["groups"] for src in grp["sources"]
                 if src["id"] == payload["source_id"]]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["url"], "https://example.edu/feed.xml")
        subs = load_json(self.wb / "state" / "feed_subscriptions.json")
        self.assertIn(payload["source_id"], subs["source_ids"])
        rules = load_json(self.wb / "watch_rules.json")
        target = next(item for item in rules["targets"]
                      if item.get("custom") and item.get("url")
                      == "https://example.edu/feed.xml")
        self.assertEqual(target["type"], "rss")
        self.assertEqual(target["min_interval_sec"], 1800)
        feed = self._get("/api/info_feed?filter=all")
        self.assertTrue(any(group["name"] == "教务" for group in feed["groups"]))
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post("/api/info_feed/custom-source", {
                "name": "坏地址", "url": "javascript:alert(1)"})
        self.assertEqual(ctx.exception.code, 400)

    def test_triage_keep_convert_and_ignore(self) -> None:
        state = self.wb / "state"
        items = {
            "schema_version": "1.0",
            "items": [
                {"id": "act-001", "source_id": "org_notice",
                 "source_name": "综合信息网", "category": "通知",
                 "title": "待确认作业通知", "summary": "摘要",
                 "published_at": "2026-12-15 09:00", "tier": "action",
                 "deadline": "2026-12-20 23:59", "url": ""},
                {"id": "act-002", "source_id": "org_notice",
                 "source_name": "综合信息网", "category": "通知",
                 "title": "待忽略提醒", "summary": "", "tier": "action",
                 "published_at": "2026-12-15 09:00", "url": ""},
            ]}
        save_json(state / "feed_items.json", items)
        save_json(state / "feed_read.json", {
            "schema_version": "1.0", "items": {}})
        save_json(state / "feed_added.json", {
            "schema_version": "1.0", "items": {}})
        save_json(self.wb / "watch_events.json", {
            "schema_version": "1.0",
            "events": [{
                "event_id": "evt-fresh-001", "target": "Demo Course Notices",
                "course": "calculus-1", "title": "待确认监控事件",
                "url": "https://example.edu/notices/x",
                "summary": "新公告待确认", "detected_at": "2099-01-01 09:00:00",
                "status": "new", "due": "2099-01-05 23:59"}],
        })
        view = self._get("/api/triage")
        self.assertTrue(view["ok"])
        kinds = {item["kind"] for item in view["items"]}
        self.assertIn("info_feed", kinds)
        self.assertIn("watch_event", kinds)
        # 转为 DDL
        converted = self._post("/api/triage/action", {
            "id": "act-001", "kind": "info_feed", "action": "convert"})
        self.assertTrue(converted["ok"])
        self.assertIn("ddl", converted)
        ddls = load_json(self.wb / "ddls.json")
        self.assertTrue(any(item["title"] == "待确认作业通知" for item in ddls))
        # 保留：从待确认队列移除，但不标记已读
        kept = self._post("/api/triage/action", {
            "id": "act-002", "kind": "info_feed", "action": "keep"})
        self.assertTrue(kept["ok"])
        view2 = self._get("/api/triage")
        self.assertFalse(any(item["id"] == "act-002" for item in view2["items"]))
        stats = load_json(state / "triage.json")
        self.assertEqual(stats["decided"]["info_feed:act-002"]["action"], "keep")
        # 忽略监控事件 -> 标记已读并归档
        event_item = next(item for item in view2["items"]
                          if item["kind"] == "watch_event")
        ignored = self._post("/api/triage/action", {
            "id": event_item["id"], "kind": "watch_event",
            "action": "ignore"})
        self.assertTrue(ignored["ok"])
        view3 = self._get("/api/triage")
        self.assertFalse(any(item["id"] == event_item["id"]
                             for item in view3["items"]))

    def test_clips_to_ddl_and_course_note(self) -> None:
        clip = self._post("/api/clips", {
            "content": "复习线代第三章：特征值与特征向量",
            "tags": "线代,复习"})["clip"]
        converted = self._post("/api/clips/to-ddl", {"id": clip["id"]})
        self.assertTrue(converted["ok"])
        self.assertEqual(converted["ddl"]["status"], "pending")
        ddls = load_json(self.wb / "ddls.json")
        self.assertTrue(any(item["id"] == converted["ddl_id"] for item in ddls))
        note = self._post("/api/clips/to-note", {
            "id": clip["id"], "space": "calculus-1"})
        self.assertTrue(note["ok"])
        self.assertIn("导入笔记", note["path"])
        target = (self.wb / "courses" / "calculus-1" / "materials"
                  / note["path"])
        self.assertTrue(target.is_file())
        self.assertIn("特征值", target.read_text(encoding="utf-8"))
        kinds = {row.get("kind") for row in note["clip"]["saved_to"]}
        self.assertTrue({"ddl", "note"} <= kinds)

    def test_mock_route_redirects_to_exam_hash(self) -> None:
        conn = http.client.HTTPConnection(LOOPBACK, self.port, timeout=10)
        try:
            conn.request("GET", "/mock")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 302)
            self.assertEqual(resp.getheader("Location"), "/#exam")
            resp.read()
        finally:
            conn.close()
        # 跟随重定向后是正常的控制台页面
        with urllib.request.urlopen(self.base + "/mock", timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
        self.assertIn('id="tab-today"', html)
        self.assertIn('id="exam-list"', html)


class DemoSwitchTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = Path(self._tmp.name) / "empty"
        self.wb.mkdir()
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post(self, path: str, payload: dict):
        req = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_switch_between_life_and_study_sandboxes(self) -> None:
        life = self._post("/api/v1/onboarding/demo/load", {"kind": "life"})
        self.assertEqual(life["kind"], "life")
        overview = self._get("/api/overview")
        self.assertEqual(overview["demo"]["kind"], "life")
        self.assertEqual(len(overview["spaces"]), 2)
        study = self._post("/api/v1/onboarding/demo/load", {"kind": "study"})
        self.assertTrue(study["ok"])
        self.assertEqual(study["status"], "loaded")
        self.assertGreater(study["bricks"], 0)
        overview = self._get("/api/overview")
        self.assertEqual(overview["demo"]["kind"], "study")
        plugins = self._get("/api/plugins?probe=0")
        self.assertTrue(next(item for item in plugins["plugins"]
                             if item["id"] == "study_pack")["enabled"])
        self.assertTrue(any(tab["id"] == "board" for tab in plugins["nav_tabs"]))
        self._get("/api/board")
        # 切回生活场景：自动清理学习演示并恢复插件状态
        back = self._post("/api/v1/onboarding/demo/load", {"kind": "life"})
        self.assertEqual(back["kind"], "life")
        overview = self._get("/api/overview")
        self.assertEqual(overview["demo"]["kind"], "life")
        self.assertEqual(len(overview["spaces"]), 2)
        self.assertFalse(next(item for item in overview["plugins"]["plugins"]
                              if item["id"] == "study_pack")["enabled"])
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/board")
        self.assertEqual(ctx.exception.code, 404)


class Batch4UiWiringTests(unittest.TestCase):
    def test_page_has_onboarding_upload_triage_and_demo_switches(self) -> None:
        for token in (
            'id="import-hub"', 'id="import-drop"', 'id="import-file-input"',
            'id="bind-folder-open"', 'id="upload-files-open"',
            "/api/v1/onboarding/upload", "/api/v1/onboarding/bind-folder",
            "openBindFolderModal", "uploadFilesToSpace", "readFileAsBase64",
            "bindImportHub", "data-upload-space", "data-bind-space",
            "加载学习场景示例", "加载生活场景示例", "switch-demo-",
            'id="triage-bar"', 'id="triage-items"', "loadTriage",
            "/api/triage/action", "忽略归档", "转任务", "保留",
            "学习场景", "生活场景",
        ):
            self.assertIn(token, PAGE, token)

    def test_plugin_assets_wiring(self) -> None:
        feed = (BUNDLES / "info_feed" / "web" / "feed.js").read_text(
            encoding="utf-8")
        for token in (
            "if-custom-source", "if-cs-name", "if-cs-url", "if-cs-category",
            "if-cs-interval", "if-cs-add", "saveCustomSource",
            "/api/info_feed/custom-source", "自定义 RSS / 网页源 URL",
        ):
            self.assertIn(token, feed, token)
        clips = (BUNDLES / "quick_inbox" / "web" / "clips.js").read_text(
            encoding="utf-8")
        for token in ("data-to-ddl", "data-to-note", "转为 DDL",
                      "转为课程笔记", "/api/clips/to-ddl",
                      "/api/clips/to-note"):
            self.assertIn(token, clips, token)
        habits = (BUNDLES / "habit_pulse" / "web" / "habits.js").read_text(
            encoding="utf-8")
        for token in ("hp-heat-guide", "#e2e8f0", "#cbd5e1", "未打卡",
                      "还没有习惯记录", "热力图等待点亮"):
            self.assertIn(token, habits, token)


if __name__ == "__main__":
    unittest.main()
