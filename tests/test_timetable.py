# -*- coding: utf-8 -*-
"""周期课表：学期分桶存储、日期/RRULE 计算、JSON/ICS 导入与 HTTP API。"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import date, datetime
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo  # noqa: E402
from src.common import timetable as tt  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))

ENTRY = {"title": "高等数学（示例）", "weekday": 2, "start_time": "08:00",
         "end_time": "09:50", "location": "教一 101", "weeks": [11, 12, 13, 14, 15, 16]}


class TimetableCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.workspace = Workspace.open(self.wb)

    def test_store_roundtrip_and_validation(self) -> None:
        entry = tt.upsert_entry(self.wb, "2026-fall", ENTRY)
        self.assertTrue(entry["id"].startswith("tt-"))
        entries = tt.entries_for(self.wb, "2026-fall")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["title"], ENTRY["title"])
        updated = tt.upsert_entry(self.wb, "2026-fall",
                                  dict(ENTRY, id=entry["id"], location="教二 202"))
        self.assertEqual(updated["location"], "教二 202")
        self.assertEqual(len(tt.entries_for(self.wb, "2026-fall")), 1)
        self.assertTrue(tt.delete_entry(self.wb, "2026-fall", entry["id"]))
        self.assertFalse(tt.entries_for(self.wb, "2026-fall"))
        with self.assertRaises(tt.TimetableError):
            tt.upsert_entry(self.wb, "2026-fall", {"title": "", "weekday": 1,
                                                   "start_time": "08:00",
                                                   "end_time": "09:00",
                                                   "weeks": [1]})
        with self.assertRaises(tt.TimetableError):
            tt.upsert_entry(self.wb, "2026-fall", {"title": "x", "weekday": 8,
                                                   "start_time": "08:00",
                                                   "end_time": "09:00",
                                                   "weeks": [1]})

    def test_weeks_text_and_dates(self) -> None:
        self.assertEqual(tt.weeks_to_text([11, 12, 13, 14, 15, 16]), "11-16")
        self.assertEqual(tt.weeks_to_text([11, 13, 15, 16]), "11,13,15-16")
        self.assertEqual(tt.parse_weeks_text("11-13,15，16"),
                         [11, 12, 13, 15, 16])
        entry = tt.normalize_entry(ENTRY)
        start = date(2026, 9, 7)  # 第 1 教学周周一
        dates = tt.entry_dates(entry, start)
        self.assertEqual(dates[0], {"date": "2026-11-17", "week": 11})
        self.assertEqual(dates[-1], {"date": "2026-12-22", "week": 16})
        self.assertEqual(tt.rrule_lines(entry, start),
                         ["FREQ=WEEKLY;BYDAY=TU;COUNT=6"])
        split = tt.normalize_entry(dict(ENTRY, weeks=[11, 12, 14]))
        self.assertEqual(tt.rrule_lines(split, start),
                         ["FREQ=WEEKLY;BYDAY=TU;COUNT=2"])

    def test_today_view_marks_ongoing_and_next(self) -> None:
        entries = [tt.normalize_entry(ENTRY)]
        start = date(2026, 9, 7)
        view = tt.today_view(entries, start,
                             now=datetime(2026, 12, 15, 8, 30))
        self.assertEqual(view["items"][0]["status"], "ongoing")
        self.assertEqual(view["next"]["date"], "2026-12-15")
        view2 = tt.today_view(entries, start,
                              now=datetime(2026, 12, 15, 7, 30))
        self.assertEqual(view2["items"][0]["status"], "next")
        view3 = tt.today_view(entries, start,
                              now=datetime(2026, 12, 16, 12, 0))
        self.assertEqual(view3["items"], [])
        self.assertEqual(view3["next"]["date"], "2026-12-22")

    def test_json_and_ics_import(self) -> None:
        payload = json.dumps([dict(ENTRY, title="程序设计（示例）")])
        rows = tt.import_json(payload)
        self.assertEqual(len(rows), 1)
        result = tt.import_entries(self.wb, "2026-fall", rows)
        self.assertEqual(result["total"], 1)
        ics = "\r\n".join([
            "BEGIN:VCALENDAR", "VERSION:2.0",
            "BEGIN:VEVENT",
            "UID:x@example",
            "SUMMARY:大学物理（示例）",
            "LOCATION:教三 303",
            "DTSTART;TZID=Asia/Shanghai:20261118T101000",
            "DTEND;TZID=Asia/Shanghai:20261118T120000",
            "RRULE:FREQ=WEEKLY;BYDAY=WE;COUNT=4",
            "END:VEVENT", "END:VCALENDAR", ""])
        entries = tt.parse_ics(ics, semester_start="2026-09-07")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["weekday"], 3)
        self.assertEqual(entries[0]["start_time"], "10:10")
        self.assertEqual(entries[0]["weeks"], [11, 12, 13, 14])
        result = tt.import_entries(self.wb, "2026-fall", entries)
        self.assertEqual(result["total"], 2)

    def test_view_payload_with_semester_start(self) -> None:
        self.workspace.register_semester("2026-fall", display_name="2026 秋季学期",
                                         start_date="2026-09-07")
        self.workspace.set_active_semester("2026-fall")
        tt.upsert_entry(self.wb, "2026-fall", ENTRY)
        view = tt.view_payload(self.wb, "2026-fall", "2026-09-07",
                               now=datetime(2026, 12, 15, 9, 0))
        self.assertEqual(view["start_date"], "2026-09-07")
        self.assertEqual(view["entries"][0]["weeks_text"], "11-16")
        self.assertEqual(view["today"]["items"][0]["status"], "ongoing")
        self.assertEqual(view["entries"][0]["rrule"],
                         ["FREQ=WEEKLY;BYDAY=TU;COUNT=6"])


class TimetableApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        workspace = Workspace.open(self.wb)
        workspace.register_semester("2026-fall", display_name="2026 秋季学期",
                                    start_date="2026-09-07")
        workspace.set_active_semester("2026-fall")
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))

    def _post(self, path: str, payload: dict):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_crud_import_and_view(self) -> None:
        data = self._post("/api/timetable/save", {"entry": ENTRY})
        self.assertTrue(data["ok"])
        entry_id = data["entry"]["id"]
        self.assertEqual(len(data["entries"]), 1)
        self.assertEqual(data["entries"][0]["dates"][0]["date"], "2026-11-17")
        fetched = self._get("/api/timetable")
        self.assertEqual(fetched["entries"][0]["id"], entry_id)
        imported = self._post("/api/timetable/import", {
            "format": "json",
            "content": json.dumps([dict(ENTRY, title="程序设计（示例）")]),
        })
        self.assertEqual(imported["import"]["added"], 1)
        deleted = self._post("/api/timetable/delete", {"id": entry_id})
        self.assertTrue(deleted["deleted"])
        self.assertEqual(len(deleted["entries"]), 1)


if __name__ == "__main__":
    unittest.main()
