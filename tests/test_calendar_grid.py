# -*- coding: utf-8 -*-
"""Calendar Sync 可视化日历：教学周推算、周 / 月聚合过滤、路由与页面接线。"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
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

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common import timetable as timetable_mod  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.planner.ddl import add_ddl  # noqa: E402
from src.web.page import PAGE  # noqa: E402
from src.web.server import create_web_server  # noqa: E402

BUNDLE = ROOT / "registry" / "bundles" / "calendar_sync"
LOOPBACK = ".".join(("127", "0", "0", "1"))
NODE = shutil.which("node")

_spec = importlib.util.spec_from_file_location(
    "calendar_sync_grid_plugin_under_test", BUNDLE / "plugin.py")
plugin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(plugin)

# 2026-09-07 是周一，作为第 1 教学周起点；此刻为第 3 教学周周三。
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


def seed_workspace(base: Path) -> Path:
    wb = copy_demo(base)
    save_json(wb / "semesters.json", SEMESTER)
    timetable_mod.upsert_entry(wb, "2026-fall", {
        "title": "Demo Course A", "space_id": "calculus-1", "weekday": 1,
        "start_time": "08:00", "end_time": "09:50", "location": "Room 101",
        "weeks": list(range(1, 17)),
    })
    timetable_mod.upsert_entry(wb, "2026-fall", {
        "title": "Demo Course B", "space_id": "", "weekday": 3,
        "start_time": "14:00", "end_time": "15:50", "location": "",
        "weeks": [2],
    })
    timetable_mod.upsert_entry(wb, "2026-fall", {
        "title": "Demo Course C", "space_id": "intro-cs", "weekday": 5,
        "start_time": "10:00", "end_time": "11:50", "location": "Lab 2",
        "weeks": [3],
    })
    add_ddl(wb / "ddls.json", course="intro-cs",
            title="Another Semester Task", due="2026-09-22 12:00",
            semester="2099-spring")
    meta_path = wb / "courses" / "intro-cs" / "course_meta.json"
    meta = load_json(meta_path)
    meta["exam"] = {"date": "2026-09-30", "kind": "midterm"}
    save_json(meta_path, meta)
    return wb


class CalendarGridTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = seed_workspace(Path(self._tmp.name))

    def grid(self, **kwargs):
        workspace = Workspace.open(self.wb)
        return plugin.build_grid(workspace, now=CLOCK, **kwargs)

    def test_week_defaults_to_current_teaching_week(self) -> None:
        grid = self.grid(view="week")
        self.assertTrue(grid["ok"])
        self.assertEqual(grid["now_week"], 3)
        week = grid["week"]
        self.assertEqual(week["number"], 3)
        self.assertEqual(week["monday"], "2026-09-21")
        self.assertEqual(week["sunday"], "2026-09-27")
        self.assertTrue(week["is_current"])
        days = week["days"]
        self.assertEqual(len(days), 7)
        self.assertEqual([day["weekday"] for day in days], list(range(1, 8)))
        self.assertTrue(days[2]["is_today"])
        monday = days[0]
        course_a = next(item for item in monday["courses"]
                        if item["title"] == "Demo Course A")
        self.assertTrue(course_a["in_week"])
        self.assertEqual(course_a["space_id"], "calculus-1")
        self.assertEqual(course_a["weeks_text"], "1-16")
        # 第 2 周才生效的课程在本周以 in_week=False 返回，供置灰预览。
        wednesday = days[2]
        course_b = next(item for item in wednesday["courses"]
                        if item["title"] == "Demo Course B")
        self.assertFalse(course_b["in_week"])

    def test_week_filters_ddl_status_and_ghost_courses(self) -> None:
        week = self.grid(view="week", week=2)["week"]
        self.assertEqual(week["monday"], "2026-09-14")
        self.assertFalse(week["is_current"])
        monday = week["days"][0]
        self.assertEqual([row["title"] for row in monday["ddls"]],
                         ["Problem Set 1（演示）"])
        self.assertTrue(monday["ddls"][0]["done"])
        wednesday = week["days"][2]
        course_b = next(item for item in wednesday["courses"]
                        if item["title"] == "Demo Course B")
        self.assertTrue(course_b["in_week"])
        friday = week["days"][4]
        course_c = next(item for item in friday["courses"]
                        if item["title"] == "Demo Course C")
        self.assertFalse(course_c["in_week"])
        self.assertEqual(self.grid(view="week", week=99)["week"]["number"], 30)
        self.assertEqual(self.grid(view="week", week=-4)["week"]["number"], 1)

    def test_month_aggregation_and_semester_filter(self) -> None:
        month = self.grid(view="month", month="2026-09")["month"]
        self.assertEqual((month["year"], month["month"]), (2026, 9))
        self.assertEqual(len(month["days"]), 30)
        self.assertEqual(month["first_weekday"], 2)
        days = {day["date"]: day for day in month["days"]}
        monday = days["2026-09-21"]
        self.assertGreaterEqual(monday["course_count"], 1)
        self.assertTrue(all(item["in_week"] for item in monday["courses"]))
        completed = days["2026-09-14"]
        self.assertEqual(completed["ddl_count"], 1)
        self.assertTrue(completed["ddls"][0]["done"])
        pending = days["2026-09-28"]
        self.assertEqual(pending["ddl_count"], 1)
        self.assertFalse(pending["ddls"][0]["done"])
        exam_day = days["2026-09-30"]
        self.assertEqual(exam_day["exam_count"], 1)
        self.assertEqual(exam_day["exams"][0]["slug"], "intro-cs")
        # 其它学期的待办不进入当前学期日历。
        self.assertEqual(days["2026-09-22"]["ddl_count"], 0)
        saturday = days["2026-09-26"]
        self.assertEqual(saturday["course_count"], 0)

    def test_month_fallback_and_missing_start_date(self) -> None:
        fallback = self.grid(view="month", month="not-a-month")["month"]
        self.assertEqual((fallback["year"], fallback["month"]), (2026, 9))
        payload = load_json(self.wb / "semesters.json")
        payload["semesters"][0]["start_date"] = ""
        save_json(self.wb / "semesters.json", payload)
        grid = self.grid(view="week")
        self.assertIsNone(grid["week"]["number"])
        self.assertTrue(grid["warnings"])
        self.assertEqual(grid["week"]["days"][0]["courses"], [])
        month = self.grid(view="month", month="2026-09")["month"]
        days = {day["date"]: day for day in month["days"]}
        self.assertEqual(days["2026-09-14"]["ddl_count"], 1)
        self.assertEqual(days["2026-09-30"]["exam_count"], 1)

    def test_get_grid_query_shapes(self) -> None:
        workspace = Workspace.open(self.wb)
        week = plugin.get_grid(workspace, None,
                               {"view": ["week"], "week": ["2"]})
        self.assertEqual(week["week"]["number"], 2)
        month = plugin.get_grid(workspace, None,
                                {"view": ["month"], "month": ["2026-10"]})
        self.assertEqual(month["month"]["month"], 10)
        default = plugin.get_grid(workspace, None, {})
        self.assertEqual(default["view"], "week")


class CalendarGridWebTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = seed_workspace(Path(self._tmp.name))
        state_dir = self.wb / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        save_json(state_dir / "plugins.json", {
            "schema_version": "1.0",
            "plugins": {"calendar_sync": {"enabled": True, "source": "user"}},
        })
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _get(self, path: str):
        request = urllib.request.Request(self.base + path)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read()

    def test_grid_route_week_and_month(self) -> None:
        status, body = self._get(
            "/api/plugins/calendar_sync/grid?view=week&week=2")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertEqual(data["week"]["number"], 2)
        self.assertEqual(data["week"]["monday"], "2026-09-14")
        status, body = self._get(
            "/api/plugins/calendar_sync/grid?view=month&month=2026-09")
        month = json.loads(body.decode("utf-8"))["month"]
        self.assertEqual(month["month"], 9)
        self.assertEqual(len(month["days"]), 30)


class CalendarPageWiringTests(unittest.TestCase):
    def test_host_page_surfaces(self) -> None:
        probes = (
            'id="affairs-view-switch"', "📋 列表视图", "📅 日历视图",
            'id="calendar-mount"', "registerCalendarView", "openDdlQuickAdd",
            'id="open-week-calendar"', "查看完整周课表 →", "dash-grid",
            "kpi-pill", 'id="tt-acc-summary"', "开始今日冲刺",
            "外部采集 / 同步摘要", "renderFallbackCalendar",
            "一键启用 calendar_sync",
        )
        for probe in probes:
            self.assertIn(probe, PAGE, probe)
        self.assertNotIn('id="smart-parse-card"', PAGE)
        self.assertIn("智能解析待办", PAGE)
        self.assertIn("quick-ddl-smart-fold", PAGE)
        self.assertIn("聚合健康", PAGE)

    def test_manifest_and_assets_are_plain(self) -> None:
        manifest = load_json(BUNDLE / "plugin.json")
        self.assertEqual(manifest["calendar_view"]["render"],
                         "web/calendar.js")
        self.assertEqual(manifest["calendar_view"]["label"], "可视化日历")
        paths = [entry["path"] for entry in manifest["api_handlers"]]
        self.assertIn("/api/plugins/calendar_sync/grid", paths)
        for name in ("calendar.js", "calendar.css"):
            payload = (BUNDLE / "web" / name).read_bytes()
            self.assertNotIn(b"\r\n", payload, name)
            self.assertGreater(len(payload.decode("utf-8")), 1000, name)
        calendar = (BUNDLE / "web" / "calendar.js").read_text(encoding="utf-8")
        for token in ("显示非本周课程", "第 ${week.number} 教学周",
                      "registerCalendarView", "data-ddl-complete",
                      "data-quick-add", "/api/plugins/calendar_sync/grid?",
                      "cal-now-line"):
            self.assertIn(token, calendar, token)


@unittest.skipUnless(NODE, "node 未安装，跳过真实 JS 语法用例")
class CalendarJsSyntaxTests(unittest.TestCase):
    def test_node_check_calendar_and_inline_page_script(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        match = re.search(r"<script>\n(.*?)\n</script>", PAGE, re.S)
        self.assertIsNotNone(match)
        page_js = tmp / "page_inline.js"
        page_js.write_text(match.group(1), encoding="utf-8", newline="\n")
        for target in (BUNDLE / "web" / "calendar.js", page_js):
            result = subprocess.run([NODE, "--check", str(target)],
                                    capture_output=True, text=True,
                                    timeout=60, encoding="utf-8")
            self.assertEqual(result.returncode, 0,
                             f"{target.name}: {result.stderr}")


if __name__ == "__main__":
    unittest.main()
