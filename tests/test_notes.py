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


if __name__ == "__main__":
    unittest.main()
