# -*- coding: utf-8 -*-
"""笔记栏目：统一讲次视图、置顶、FTS5 检索与两级热力图数据。"""
from __future__ import annotations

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

from _demo_support import copy_demo  # noqa: E402
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))


class NotesApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def _post(self, path: str, payload: dict):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_notes_view_pin_and_search(self) -> None:
        payload = self._get("/api/notes")
        self.assertTrue(payload["ok"])
        course = next(row for row in payload["courses"]
                      if row["slug"] == "calculus-1")
        self.assertEqual(len(course["lectures"]), 3)
        self.assertTrue(course["lectures"][0]["has_markdown"])
        pinned = self._post("/api/notes/pin", {
            "kind": "course", "course": "calculus-1"})
        self.assertTrue(pinned["pins"]["course"]["starred"])
        stem = course["lectures"][0]["stem"]
        pinned = self._post("/api/notes/pin", {
            "kind": "lecture", "course": "calculus-1", "stem": stem})
        self.assertIn(stem, pinned["pins"]["course"]["pinned_lectures"])
        payload = self._get("/api/notes")
        course = next(row for row in payload["courses"]
                      if row["slug"] == "calculus-1")
        self.assertTrue(course["starred"])
        self.assertEqual(course["pinned"][0]["stem"], stem)

        search = self._get("/api/notes/search?q=%E6%9E%81%E9%99%90")
        self.assertTrue(search["ok"])
        self.assertGreaterEqual(len(search["hits"]), 1)
        self.assertEqual(search["hits"][0]["course"], "calculus-1")
        fts = (self.wb / "courses" / "calculus-1" / "bank" /
               "notes_fts.sqlite")
        self.assertTrue(fts.is_file())

    def test_board_heatmap_has_course_names(self) -> None:
        board = self._get("/api/board")
        self.assertTrue(board["heatmap"])
        self.assertTrue(all(row.get("course_name")
                            for row in board["heatmap"]))

    def test_notes_asset_served(self) -> None:
        with urllib.request.urlopen(
                self.base + "/plugin-assets/study_pack/web/notes.js",
                timeout=30) as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"registerTab", response.read())


class LectureTranscriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def _get_json(self, path: str) -> tuple[int, dict]:
        request = urllib.request.Request(self.base + path)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(
                    response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_lecture_probes_transcript_and_bricks_without_inlining(self) -> None:
        status, before = self._get_json(
            "/api/lecture?course=calculus-1&stem=2026-09-07_limits")
        self.assertEqual(status, 200)
        self.assertFalse(before["has_transcript"])
        self.assertEqual(before["transcript_bytes"], 0)
        self.assertTrue(isinstance(before.get("bricks"), list)
                        and len(before["bricks"]) > 0)

        transcript_file = (self.wb.parent / "demo_upstream" / "core_output"
                           / "CALC" / "2026-09-07_limits" / "transcript.md")
        marker = "00:05 极限定理演示原文\n"
        transcript_file.write_bytes(marker.encode("utf-8"))

        status, main_payload = self._get_json(
            "/api/lecture?course=calculus-1&stem=2026-09-07_limits")
        self.assertEqual(status, 200)
        self.assertTrue(main_payload["has_transcript"])
        self.assertEqual(main_payload["transcript_bytes"],
                         len(marker.encode("utf-8")))
        self.assertNotIn(marker.strip(), json.dumps(main_payload,
                                                    ensure_ascii=False))

        t_status, t_payload = self._get_json(
            "/api/lecture/transcript?course=calculus-1&stem=2026-09-07_limits")
        self.assertEqual(t_status, 200)
        self.assertTrue(t_payload["ok"])
        self.assertTrue(t_payload["has_transcript"])
        self.assertEqual(t_payload["markdown"], marker)

    def test_lecture_transcript_missing_params_returns_400(self) -> None:
        for path in (
            "/api/lecture/transcript",
            "/api/lecture/transcript?course=calculus-1",
            "/api/lecture/transcript?stem=2026-09-07_limits",
        ):
            status, payload = self._get_json(path)
            self.assertEqual(status, 400, path)
            self.assertFalse(payload["ok"])

    def test_lecture_transcript_missing_returns_404(self) -> None:
        status, payload = self._get_json(
            "/api/lecture/transcript?course=calculus-1&stem=2026-09-14_derivatives")
        self.assertEqual(status, 404)
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["has_transcript"])

    def test_lecture_transcript_blocks_path_traversal_and_escape(self) -> None:
        outside = self.wb.parent / "outside_secret.md"
        outside.write_text("TOP SECRET SHOULD NOT LEAK", encoding="utf-8")
        (self.wb.parent / "transcript.md").write_text(
            "ESCAPE ROOT TRANSCRIPT", encoding="utf-8")

        for bad_stem in ("../outside_secret", "../../transcript",
                         "CALC/../../outside_secret", "/etc/passwd"):
            q = urllib.parse.quote(bad_stem, safe="")
            status, payload = self._get_json(
                f"/api/lecture/transcript?course=calculus-1&stem={q}")
            self.assertEqual(status, 403, bad_stem)
            self.assertFalse(payload["ok"])
            self.assertNotIn("SECRET", json.dumps(payload))

        index_path = (self.wb / "courses" / "calculus-1"
                      / "sessions_index.json")
        index_data = json.loads(index_path.read_text(encoding="utf-8"))
        index_data["sessions"][0]["transcript_markdown"] = (
            "../../outside_secret.md")
        index_path.write_text(
            json.dumps(index_data, ensure_ascii=False, indent=2),
            encoding="utf-8")
        status, payload = self._get_json(
            "/api/lecture/transcript?course=calculus-1&stem=2026-09-07_limits")
        self.assertEqual(status, 403)
        self.assertFalse(payload["ok"])
        self.assertNotIn("SECRET", json.dumps(payload))


if __name__ == "__main__":
    unittest.main()
