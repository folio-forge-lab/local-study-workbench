# -*- coding: utf-8 -*-
"""DDL item_key 往返保留 + 日历视图默认过滤软归档课程 DDL。"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, save_json  # noqa: E402
from src.common import course_archive  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.contracts.models import DdlItem, load_ddls  # noqa: E402
from src.planner.ddl import (  # noqa: E402
    add_ddl,
    list_ddls,
    load_items,
    save_items,
    update_ddl,
)
from src.planner.ics import build_calendar  # noqa: E402
from src.web.views.affairs import calendar_text  # noqa: E402

BUNDLE = ROOT / "registry" / "bundles" / "calendar_sync"
_spec = importlib.util.spec_from_file_location(
    "calendar_sync_item_key_under_test", BUNDLE / "plugin.py")
calendar_plugin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(calendar_plugin)

CLOCK = datetime(2026, 9, 23, 10, 0)
SEMESTER = {
    "schema_version": "1.0",
    "active": "2026-fall",
    "semesters": [{
        "id": "2026-fall",
        "display_name": "Demo Fall",
        "start_date": "2026-09-07",
        "aliases": [],
        "status": "active",
    }],
}


class DdlItemKeyRoundtripTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "ddls.json"

    def test_item_key_preserved_through_load_save_update(self) -> None:
        raw_key = "iaaa_assign:77e5bde6f839886ded9971a5367566b9d35eeaaf"
        spaced_key = "  upstream:保留-Key/+= \u00a0 "
        payload = [
            {
                "id": 45,
                "course": "calculus-1",
                "title": "Final Speaking Assignment",
                "due": "2027-01-11 23:59",
                "status": "pending",
                "source": "iaaa_assign",
                "item_key": raw_key,
            },
            {
                "id": 46,
                "course": "calculus-1",
                "title": "Spaced Key Assignment",
                "due": "2027-01-12 23:59",
                "status": "pending",
                "source": "iaaa_assign",
                "item_key": spaced_key,
            },
        ]
        self.path.write_text(json.dumps(payload, ensure_ascii=False),
                             encoding="utf-8")

        items = load_items(self.path)
        self.assertEqual(items[0].item_key, raw_key)
        self.assertEqual(items[1].item_key, spaced_key)
        self.assertEqual(items[0].to_dict()["item_key"], raw_key)
        self.assertEqual(items[1].to_dict()["item_key"], spaced_key)

        save_items(self.path, items)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved[0]["item_key"].encode("utf-8"),
                         raw_key.encode("utf-8"))
        self.assertEqual(saved[1]["item_key"].encode("utf-8"),
                         spaced_key.encode("utf-8"))

        updated = update_ddl(self.path, 45, title="Renamed Assignment")
        self.assertEqual(updated["title"], "Renamed Assignment")
        self.assertEqual(updated["item_key"], raw_key)
        reloaded = load_ddls(self.path)
        self.assertEqual(reloaded[0].item_key, raw_key)
        self.assertEqual(reloaded[1].item_key, spaced_key)

    def test_missing_item_key_defaults_to_empty_string(self) -> None:
        item = DdlItem.from_dict({"id": 1, "title": "旧条目",
                                  "due": "2027-01-11 23:59"})
        self.assertEqual(item.item_key, "")
        self.assertEqual(item.to_dict()["item_key"], "")


class CalendarArchiveFilterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        save_json(self.wb / "semesters.json", SEMESTER)
        add_ddl(self.wb / "ddls.json", course="calculus-1",
                title="Active Demo Task", due="2026-09-29 23:59",
                semester="2026-fall")
        add_ddl(self.wb / "ddls.json", course="intro-cs",
                title="Archived Demo Task", due="2026-09-29 23:59",
                semester="2026-fall")
        workspace = Workspace.open(self.wb)
        result = course_archive.set_course_archive(
            workspace, "intro-cs", "archive", now=CLOCK, by="test")
        self.assertTrue(result["ok"])
        self.workspace = Workspace.open(self.wb)

    def _month_ddl_titles(self, **kwargs) -> list[str]:
        grid = calendar_plugin.build_grid(
            self.workspace, now=CLOCK, view="month", month="2026-09",
            **kwargs)
        titles: list[str] = []
        for day in grid["month"]["days"]:
            titles.extend(row["title"] for row in day["ddls"])
        return titles

    def test_pending_list_and_calendar_grid_hide_archived_ddls(self) -> None:
        pending = list_ddls(self.wb / "ddls.json", bucket="pending",
                            now=CLOCK)
        pending_titles = [row["title"] for row in pending]
        self.assertIn("Active Demo Task", pending_titles)
        self.assertNotIn("Archived Demo Task", pending_titles)

        titles = self._month_ddl_titles()
        self.assertIn("Active Demo Task", titles)
        self.assertNotIn("Archived Demo Task", titles)

        all_titles = self._month_ddl_titles(include_archived=True)
        self.assertIn("Active Demo Task", all_titles)
        self.assertIn("Archived Demo Task", all_titles)

    def test_calendar_exports_hide_archived_ddls(self) -> None:
        built = build_calendar(self.workspace, now=CLOCK, sync=False)
        content = Path(built["ics_path"]).read_text(encoding="utf-8")
        self.assertIn("Active Demo Task", content)
        self.assertNotIn("Archived Demo Task", content)
        self.assertNotIn("Archived Demo Task", calendar_text(
            self.workspace, now=CLOCK))

        plugin_built = calendar_plugin.build_ics(
            self.workspace, calendar_plugin.ensure_config(self.wb),
            now=CLOCK)
        self.assertIn("Active Demo Task", plugin_built["content"])
        self.assertNotIn("Archived Demo Task", plugin_built["content"])


if __name__ == "__main__":
    unittest.main()
