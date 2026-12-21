# -*- coding: utf-8 -*-
"""事务与监控：监控事件 NEW 高亮、标记已读（非破坏）与 48 小时自动过期。"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import datetime
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.web import data  # noqa: E402
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))


class AffairsEventReadTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.workspace = Workspace.open(self.wb)

    def _events(self, now: datetime) -> dict:
        view = data.affairs_view(self.workspace, now=now)
        return {row["event_id"]: row for row in view["events"]}, view

    def test_new_flag_and_48h_expiry(self) -> None:
        events, view = self._events(datetime(2026, 9, 20, 10, 0))
        # evt-demo-0002：status=new，detected_at=2026-09-18 18:30（39.5h）
        self.assertTrue(events["evt-demo-0002"]["is_new"])
        # evt-demo-0001：status=confirmed，永远不算 NEW
        self.assertFalse(events["evt-demo-0001"]["is_new"])
        self.assertEqual(view["events_new"], 1)
        events, view = self._events(datetime(2026, 9, 21, 10, 0))
        self.assertFalse(events["evt-demo-0002"]["is_new"])
        self.assertEqual(view["events_new"], 0)

    def test_mark_all_read_is_non_destructive(self) -> None:
        events_path = self.wb / "watch_events.json"
        before = events_path.read_bytes()
        result = data.mark_events_read(self.workspace, all_events=True,
                                       now=datetime(2026, 9, 20, 10, 0))
        self.assertTrue(result["ok"])
        self.assertEqual(result["read"], 2)
        self.assertEqual(result["new_count"], 0)
        self.assertEqual(before, events_path.read_bytes())
        store = data.load_events_read(self.wb)
        self.assertIn("evt-demo-0002", store)
        events, view = self._events(datetime(2026, 9, 20, 10, 0))
        self.assertFalse(events["evt-demo-0002"]["is_new"])
        self.assertEqual(view["events_new"], 0)

    def test_mark_specific_and_unknown_ids(self) -> None:
        result = data.mark_events_read(self.workspace,
                                       ids=["evt-demo-0002", "evt-unknown"],
                                       now=datetime(2026, 9, 20, 10, 0))
        self.assertEqual(result["read"], 1)
        store = data.load_events_read(self.wb)
        self.assertIn("evt-demo-0002", store)
        self.assertNotIn("evt-unknown", store)
        events, _ = self._events(datetime(2026, 9, 20, 10, 0))
        self.assertFalse(events["evt-demo-0002"]["is_new"])

    def test_http_events_read_endpoint(self) -> None:
        server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://{LOOPBACK}:{server.server_address[1]}"
        request = urllib.request.Request(
            base + "/api/v1/affairs/events/read",
            data=json.dumps({"all": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertIn("read", payload)
        self.assertIn("new_count", payload)


class AffairsMaterialSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.workspace = Workspace.open(self.wb)
        materials = self.wb / "courses" / "calculus-1" / "materials"
        materials.mkdir(parents=True, exist_ok=True)
        for name in ("lecture_2026_09_08.pdf", "lecture_2026_12_01.pdf",
                     "总复习_2026秋.pdf", "CheatSheet_高数.pdf",
                     "期末真题_2024.pdf", "习题课_第8章.pdf",
                     "旧讲义_额外.pdf"):
            (materials / name).write_bytes(b"%PDF-1.4 demo\n")
        ddls_path = self.wb / "ddls.json"
        rows = json.loads(ddls_path.read_text(encoding="utf-8"))
        rows.append({
            "id": 99, "course": "calculus-1", "title": "期末考试信息通知",
            "start_at": "2026-12-31 08:30", "due": "2026-12-31 10:30",
            "status": "pending", "kind": "event", "time_precision": "exact",
            "note": "考场按学号分配；命题范围见课堂通知。",
            "source_label": "info_feed",
        })
        ddls_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2),
                             encoding="utf-8")

    def test_exam_entry_attachments_prioritized_and_limited(self) -> None:
        view = data.affairs_view(self.workspace,
                                 now=datetime(2026, 12, 21, 10, 0))
        row = next(item for item in view["pending_ddls"]
                   if int(item.get("id") or 0) == 99)
        names = [item["name"] for item in row["attachments"]]
        self.assertEqual(len(names), 4)
        self.assertEqual(names[0], "总复习_2026秋.pdf")
        self.assertIn("CheatSheet_高数.pdf", names)
        self.assertIn("期末真题_2024.pdf", names)
        self.assertIn("习题课_第8章.pdf", names)
        self.assertNotIn("lecture_2026_09_08.pdf", names)
        self.assertEqual(row["attachments_total"], 7)
        self.assertTrue(row["attachments_collapsed"])


if __name__ == "__main__":
    unittest.main()
