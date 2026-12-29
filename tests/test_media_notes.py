# -*- coding: utf-8 -*-
"""Batch 3：音视频流媒体、时间戳契约与三栏联动阅读器回归用例。"""
from __future__ import annotations

import json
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
from src.contracts.models import SessionIndexEntry, VideoRef  # noqa: E402
from src.web import data as web_data  # noqa: E402
from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()
from src.web.server import CONTENT_TYPES, create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))
NOTES_JS = (ROOT / "registry" / "bundles" / "study_pack" / "web"
            / "notes.js")


class TimestampContractTests(unittest.TestCase):
    def test_video_ref_extension_is_backward_compatible(self) -> None:
        legacy = VideoRef.from_dict({
            "original_name": "demo.mp4", "original_sha256": "abc",
            "course": "Demo", "course_id": "D1"})
        self.assertIsNone(legacy.start_sec)
        self.assertIsNone(legacy.end_sec)
        self.assertEqual(legacy.media_path, "")
        extended = VideoRef.from_dict({
            "original_name": "demo.mp4", "start_sec": "01:05",
            "end_sec": 125.5, "media_path": "media/demo.mp4"})
        self.assertEqual(extended.start_sec, 65.0)
        self.assertEqual(extended.end_sec, 125.5)
        self.assertEqual(extended.media_path, "media/demo.mp4")
        restored = VideoRef.from_dict(extended.to_dict())
        self.assertEqual(restored.to_dict(), extended.to_dict())
        # 非法 end < start 回退为 None，不抛错
        broken = VideoRef.from_dict({"start_sec": 100, "end_sec": 10})
        self.assertEqual(broken.start_sec, 100.0)
        self.assertIsNone(broken.end_sec)

    def test_session_index_entry_media_fields(self) -> None:
        entry = SessionIndexEntry.from_dict({
            "session_id": "s1", "source_id": "src", "layout": "flat_dir",
            "media_path": "media/s1.mp4", "duration_sec": "05:26"})
        entry.validate()
        self.assertEqual(entry.media_path, "media/s1.mp4")
        self.assertEqual(entry.duration_sec, 326.0)
        out = entry.to_dict()
        self.assertEqual(out["media_path"], "media/s1.mp4")
        self.assertEqual(out["duration_sec"], 326.0)

    def test_parse_timestamp_and_sections(self) -> None:
        self.assertEqual(web_data.parse_timestamp(30), 30.0)
        self.assertEqual(web_data.parse_timestamp("12:38"), 758.0)
        self.assertEqual(web_data.parse_timestamp("1:02:03"), 3723.0)
        self.assertIsNone(web_data.parse_timestamp("abc"))
        start, end = web_data.parse_timestamp_range("00:00 - 05:26")
        self.assertEqual((start, end), (0.0, 326.0))
        self.assertEqual(web_data.parse_timestamp_range("## 标题 [12:38]"),
                         (758.0, None))
        markdown = "\n".join([
            "# 总标题", "",
            "## 1. 直观极限 [00:00]",
            "正文",
            "## 2. ε-δ 定义 [05:26-12:38]",
            "正文",
            "## 3. 夹逼定理",
            "正文",
            "## 4. 本讲小结 [15:00]",
        ])
        sections = web_data.extract_markdown_sections(markdown)
        self.assertEqual(len(sections), 4)
        self.assertEqual(sections[0]["title"], "1. 直观极限")
        self.assertEqual(sections[0]["start_sec"], 0.0)
        self.assertEqual(sections[0]["end_sec"], 326.0)
        self.assertEqual(sections[1]["start_sec"], 326.0)
        self.assertEqual(sections[1]["end_sec"], 758.0)
        self.assertIsNone(sections[2]["start_sec"])
        self.assertEqual(sections[3]["title"], "4. 本讲小结")
        # 无时间戳 Markdown 向后兼容
        plain = web_data.extract_markdown_sections(
            "## 直接开始\n\n正文\n## 第二节\n更多")
        self.assertEqual([row["start_sec"] for row in plain], [None, None])
        self.assertEqual([row["title"] for row in plain],
                         ["直接开始", "第二节"])


class MediaKindAndMimeTests(unittest.TestCase):
    def test_content_types_allow_media(self) -> None:
        expected = {
            ".mp4": "video/mp4", ".webm": "video/webm",
            ".m4a": "audio/mp4", ".mp3": "audio/mpeg",
            ".wav": "audio/wav",
        }
        for suffix, mime in expected.items():
            self.assertEqual(CONTENT_TYPES.get(suffix), mime)

    def test_media_kind_detection(self) -> None:
        self.assertEqual(web_data._media_kind(".mp4"), "video")
        self.assertEqual(web_data._media_kind(".webm"), "video")
        self.assertEqual(web_data._media_kind(".m4a"), "audio")
        self.assertEqual(web_data._media_kind(".mp3"), "audio")
        self.assertEqual(web_data._media_kind(".wav"), "audio")
        self.assertEqual(web_data._media_kind(".bin"), "file")
        self.assertIn(".mp4", web_data.PREVIEW_SUFFIXES)
        self.assertIn(".mp3", web_data.PREVIEW_SUFFIXES)


class MediaStreamingAndLectureTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        # 在课程资料目录放入一个极小的伪 mp4 文件（仅做 Range 流测试）
        media_dir = self.wb / "courses" / "calculus-1" / "materials" / "media"
        media_dir.mkdir(parents=True, exist_ok=True)
        (media_dir / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"x" * 200)
        # 在只读上游讲义旁放入媒体文件，并在讲义标题写入时间戳
        upstream = Path(self._tmp.name) / "demo_upstream"
        limits_dir = (upstream / "core_output" / "CALC" / "2026-09-07_limits")
        (limits_dir / "demo_lecture_limits.mp4").write_bytes(
            b"\x00\x00\x00\x18ftypmp42" + b"y" * 512)
        md_path = limits_dir / "limits.md"
        md_path.write_text(
            "# 极限与连续（演示讲义）\n\n"
            "## 1. 直观极限 [00:00-00:10]\n\n正文一。\n\n"
            "## 2. ε-δ 定义 [00:10]\n\n正文二。\n\n"
            "## 3. 夹逼定理 [00:20]\n\n正文三。\n",
            encoding="utf-8")
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _request(self, path: str, headers: dict | None = None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read(), dict(resp.headers)

    def _post(self, path: str, payload: dict):
        req = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_media_file_range_streaming(self) -> None:
        path = ("/api/file?course=calculus-1&root=materials"
                "&path=media/clip.mp4")
        status, body, headers = self._request(path)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "video/mp4")
        self.assertEqual(headers.get("Accept-Ranges"), "bytes")
        status, chunk, headers = self._request(
            path, {"Range": "bytes=0-13"})
        self.assertEqual(status, 206)
        self.assertEqual(len(chunk), 14)
        self.assertEqual(chunk[:4], b"\x00\x00\x00\x18")
        self.assertTrue(headers.get("Content-Range", "").startswith("bytes 0-13/"))

    def test_spaces_material_lists_media_kind(self) -> None:
        view = web_data.spaces_view(Workspace.open(self.wb), slug="calculus-1")
        items = view["spaces"][0]["items"]
        media = [item for item in items if item["name"] == "clip.mp4"]
        self.assertEqual(len(media), 1)
        self.assertEqual(media[0]["kind"], "video")

    def test_lecture_view_resolves_media_and_sections(self) -> None:
        view = web_data.lecture_view(Workspace.open(self.wb),
                                     "calculus-1", "2026-09-07_limits")
        self.assertEqual(view["media"]["kind"], "video")
        self.assertTrue(view["media"]["available"])
        self.assertIn("root=upstream", view["media"]["url"])
        self.assertIn("demo_lecture_limits.mp4", view["media"]["name"])
        self.assertEqual(len(view["sections"]), 3)
        self.assertEqual(view["sections"][0]["start_sec"], 0.0)
        self.assertEqual(view["sections"][0]["end_sec"], 10.0)
        self.assertEqual(view["sections"][1]["start_sec"], 10.0)
        status, body, _headers = self._request(
            "/api/lecture?course=calculus-1&stem=2026-09-07_limits")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["media"]["kind"], "video")
        self.assertTrue(payload["sections"])
        # 媒体 URL 可直接流式访问
        status, media_bytes, headers = self._request(payload["media"]["url"])
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "video/mp4")
        self.assertGreater(len(media_bytes), 100)

    def test_lecture_without_media_still_works(self) -> None:
        view = web_data.lecture_view(Workspace.open(self.wb),
                                     "calculus-1", "2026-09-14_derivatives")
        self.assertFalse(view["media"]["available"])
        self.assertTrue(view["media"]["name"])
        self.assertTrue(view["sections"])
        self.assertTrue(all(row["start_sec"] is None
                            for row in view["sections"]))
        self.assertIn("markdown", view)

    def test_quick_brick_from_selection_queues_review(self) -> None:
        payload = self._post("/api/notes/make-brick", {
            "course": "calculus-1", "stem": "2026-09-07_limits",
            "text": "选中段落：夹逼定理用于振荡但有界的因子。",
            "title": "划词笔记", "section": "3. 夹逼定理",
            "start_sec": 20, "end_sec": 35,
            "media_path": "CALC/2026-09-07_limits/demo_lecture_limits.mp4",
            "queue": True})
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["queued"])
        brick_id = payload["brick_id"]
        self.assertTrue(brick_id.startswith("2026-09-07_limits#q"))
        self.assertEqual(payload["brick"]["video_ref"]["start_sec"], 20.0)
        self.assertEqual(payload["brick"]["video_ref"]["end_sec"], 35.0)
        self.assertIn("demo_lecture_limits.mp4",
                      payload["brick"]["video_ref"]["media_path"])
        bricks_file = (self.wb / "courses" / "calculus-1" / "bricks"
                       / "2026-09-07_limits.bricks.json")
        stored = load_json(bricks_file)
        self.assertTrue(any(item["brick_id"] == brick_id
                            for item in stored["bricks"]))
        index = load_json(self.wb / "courses" / "calculus-1" / "bricks"
                          / "bricks_index.json")
        self.assertGreaterEqual(index["counts"]["bricks"],
                                stored["brick_count"])
        board = json.loads(self._request("/api/board")[1])
        self.assertTrue(any(row["brick_id"] == brick_id
                            for row in board["bricks"]))
        recall = json.loads(self._request("/api/recall")[1])
        self.assertTrue(any(row["brick_id"] == brick_id
                            for row in recall["due"]))

    def test_make_brick_requires_text(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post("/api/notes/make-brick", {
                "course": "calculus-1", "stem": "2026-09-07_limits",
                "text": "  "})
        self.assertEqual(ctx.exception.code, 400)


class MediaRootMappingTests(unittest.TestCase):
    """workspace.json.media_roots 允许读取工作区外的只读音视频目录。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.wb = copy_demo(base)
        self.external = base / "external_replays"
        self.external.mkdir()
        (self.external / "lecture.mp4").write_bytes(
            b"\x00\x00\x00\x18ftypmp42" + b"z" * 256)
        (self.external / "secret.txt").write_text("nope", encoding="utf-8")
        workspace_json = self.wb / "workspace.json"
        payload = load_json(workspace_json)
        payload["media_roots"] = {"calculus-1": str(self.external)}
        save_json(workspace_json, payload)
        sessions_path = (self.wb / "courses" / "calculus-1"
                         / "sessions_index.json")
        sessions = load_json(sessions_path)
        for entry in sessions["sessions"]:
            if entry["session_id"] == "2026-09-07_limits":
                entry["media_path"] = "lecture.mp4"
                entry["duration_sec"] = 90
        save_json(sessions_path, sessions)
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _request(self, path: str, headers: dict | None = None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read(), dict(resp.headers)

    def test_lecture_media_uses_safe_media_root(self) -> None:
        view = web_data.lecture_view(Workspace.open(self.wb),
                                     "calculus-1", "2026-09-07_limits")
        self.assertTrue(view["media"]["available"])
        self.assertIn("root=media", view["media"]["url"])
        self.assertEqual(view["duration_sec"], 90.0)
        status, body, headers = self._request(view["media"]["url"])
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "video/mp4")
        self.assertGreater(len(body), 100)
        status, chunk, headers = self._request(
            view["media"]["url"], {"Range": "bytes=0-13"})
        self.assertEqual(status, 206)
        self.assertEqual(len(chunk), 14)

    def test_media_root_rejects_traversal_and_non_media(self) -> None:
        with self.assertRaises(web_data.WebError):
            web_data.resolve_material(Workspace.open(self.wb), "calculus-1",
                                      "media", "../secret.txt")
        with self.assertRaises(web_data.WebError):
            web_data.resolve_material(Workspace.open(self.wb), "calculus-1",
                                      "media", "secret.txt")
        with self.assertRaises(web_data.WebError):
            web_data.resolve_material(Workspace.open(self.wb), "calculus-1",
                                      "media", "missing.mp4")


class NotesReaderUiWiringTests(unittest.TestCase):
    def test_splitter_ignores_managed_timeline_block(self) -> None:
        from registry.bundles.study_pack.bricks import splitter
        base = "# 标题\n\n## 一、小节\n\n正文内容。\n"
        block = ("\n<!-- folioforge:timeline:start -->\n"
                 "## 回放时间轴（自动生成）\n\n"
                 "### [00:00–00:10] 小节\n"
                 "<!-- folioforge:timeline:end -->\n")
        plain = splitter.build_lecture_payload(
            base, lecture_stem="demo", date="2026-09-07")
        with_block = splitter.build_lecture_payload(
            base + block, lecture_stem="demo", date="2026-09-07")
        self.assertEqual(plain["brick_count"], with_block["brick_count"])

    def test_notes_js_has_media_toc_and_selection_tools(self) -> None:
        js = NOTES_JS.read_text(encoding="utf-8")
        for token in (
            "loadLecturePayload", "parseClockSeconds", "parseTimeRange",
            "stripTimeMarkers", "extractMediaRef", "buildSectionsFromMarkdown",
            "normalizeSections", "mediaInfoFor", "nt-toc", "nt-toc-item",
            "nt-media-player", "nt-media-panel", "nt-ts",
            "decorateLectureBody", "bindMediaAndToc",
            "带上下文追问", "一键制卡", "加入复习队列", "nt-sel-toolbar",
            "createBrickFromSelection", "askSelection",
            "/api/notes/make-brick", "timeupdate", "seeked",
            "F.askAssistant", "currentTime",
        ):
            self.assertIn(token, js, token)

    def test_host_page_has_media_and_assistant_bridge(self) -> None:
        for token in (
            "askAssistant", "media-preview", "nt-reader-grid",
            "nt-sel-toolbar", "nt-media-player", "nt-ts",
            "openMaterial", 'm.kind === "video"',
        ):
            self.assertIn(token, PAGE, token)


if __name__ == "__main__":
    unittest.main()
