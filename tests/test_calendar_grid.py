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
from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()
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
        self.assertEqual(monday["ddls"], [])
        completed = self.grid(view="week", week=2,
                              include_completed=True)["week"]
        done_rows = completed["days"][0]["ddls"]
        self.assertEqual([row["title"] for row in done_rows],
                         ["Problem Set 1（演示）"])
        self.assertTrue(done_rows[0]["done"])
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
        self.assertEqual(completed["ddl_count"], 0)
        all_month = self.grid(view="month", month="2026-09",
                              include_completed=True)["month"]
        all_days = {day["date"]: day for day in all_month["days"]}
        completed = all_days["2026-09-14"]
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
        self.assertEqual(days["2026-09-14"]["ddl_count"], 0)
        self.assertEqual(days["2026-09-30"]["exam_count"], 1)

    def test_ddl_place_passed_and_normalized(self) -> None:
        add_ddl(self.wb / "ddls.json", course="intro-cs", title="样例待办",
                start_at="2026-09-23 16:00", due="2026-09-23 17:00",
                place="示例楼 101", source_label="gateway",
                semester="2026-fall")
        items = load_json(self.wb / "ddls.json")
        items.extend([
            {"id": 901, "course": "intro-cs", "title": "空白地点",
             "due": "2026-09-23 19:00", "status": "pending",
             "place": "   ", "semester": "2026-fall"},
            {"id": 902, "course": "intro-cs", "title": "空地点",
             "due": "2026-09-23 20:00", "status": "pending",
             "place": None, "semester": "2026-fall"},
        ])
        save_json(self.wb / "ddls.json", items)
        wednesday = self.grid(view="week", week=3)["week"]["days"][2]
        rows = {row["title"]: row for row in wednesday["ddls"]}
        self.assertEqual(rows["样例待办"]["place"], "示例楼 101")
        self.assertEqual(rows["样例待办"]["location"], "示例楼 101")
        self.assertEqual(rows["样例待办"]["day_start"], "16:00")
        self.assertEqual(rows["样例待办"]["day_end"], "17:00")
        self.assertEqual(rows["空白地点"]["place"], "")
        self.assertEqual(rows["空白地点"]["location"], "")
        self.assertEqual(rows["空地点"]["place"], "")
        self.assertEqual(rows["空地点"]["location"], "")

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
        done_week = plugin.get_grid(
            workspace, None,
            {"view": ["week"], "week": ["2"], "include_completed": ["1"]})
        monday = done_week["week"]["days"][0]
        self.assertEqual([row["title"] for row in monday["ddls"]],
                         ["Problem Set 1（演示）"])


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
        default_days = {day["date"]: day for day in month["days"]}
        self.assertEqual(default_days["2026-09-14"]["ddl_count"], 0)
        status, body = self._get(
            "/api/plugins/calendar_sync/grid?view=month&month=2026-09"
            "&include_completed=1")
        done_month = json.loads(body.decode("utf-8"))["month"]
        done_days = {day["date"]: day for day in done_month["days"]}
        self.assertEqual(done_days["2026-09-14"]["ddl_count"], 1)
        self.assertTrue(done_days["2026-09-14"]["ddls"][0]["done"])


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
        self.assertNotIn("聚合健康", PAGE)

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
        for token in ("显示非本周课程", "显示已完成", "cal-show-completed",
                      "include_completed=1", "SHOW_COMPLETED",
                      "第 ${week.number} 教学周",
                      "registerCalendarView", "data-ddl-complete",
                      "data-quick-add", "/api/plugins/calendar_sync/grid?",
                      "cal-now-line", "ddlPlace", "ddlMetaText",
                      "ddlSubtitle(ddl)", "cal-week-scroll", "alldayItems",
                      "weekHourScale", "applyWeekLayout"):
            self.assertIn(token, calendar, token)
        css = (BUNDLE / "web" / "calendar.css").read_text(encoding="utf-8")
        block_meta = re.search(r"\.cal-ddl-block-meta\s*\{([^}]*)\}", css)
        self.assertIsNotNone(block_meta)
        for decl in ("white-space:nowrap", "overflow:hidden",
                     "text-overflow:ellipsis"):
            self.assertIn(decl, block_meta.group(1))
        scroll_rule = re.search(r"\.cal-week-scroll\s*\{([^}]*)\}", css)
        self.assertIsNotNone(scroll_rule)
        for decl in ("flex:1 1 auto", "min-height:0", "overflow-y:auto"):
            self.assertIn(decl, scroll_rule.group(1))
        head_rule = re.search(r"\.cal-week-head\s*\{([^}]*)\}", css)
        self.assertIsNotNone(head_rule)
        self.assertIn("position:sticky", head_rule.group(1))


DDL_RENDER_CASES = [
    {"ddl": {"id": 55, "title": "样例活动", "course": "示例空间",
             "start_at": "2026-12-18 16:00", "due": "2026-12-18 17:00",
             "day_start": "16:00", "day_end": "17:00",
             "place": "示例楼 101", "done": False}},
    {"ddl": {"id": 56, "title": "无地点待办", "course": "示例空间",
             "start_at": "2026-12-18 16:00", "due": "2026-12-18 17:00",
             "day_start": "16:00", "day_end": "17:00", "done": False}},
    {"ddl": {"id": 57, "title": "空白地点", "course": "示例空间",
             "start_at": "2026-12-18 16:00", "due": "2026-12-18 17:00",
             "day_start": "16:00", "day_end": "17:00",
             "place": "   ", "done": False}},
    {"ddl": {"id": 58, "title": "兼容 location", "course": "示例空间",
             "start_at": "2026-12-18 16:00", "due": "2026-12-18 17:00",
             "day_start": "16:00", "day_end": "17:00",
             "location": "示例楼 101", "done": False}},
]

CALENDAR_JS_HARNESS = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,
  c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}
function grab(sig){
  const start = src.indexOf(sig);
  if(start < 0) throw new Error('missing ' + sig);
  const end = src.indexOf('\n  }', start);
  if(end < 0) throw new Error('unterminated ' + sig);
  return src.slice(start, end + 4);
}
const DAY_START = 8, DAY_END = 22, HOUR_PX = 42;
eval(grab('function pad2(value){'));
eval(grab('function minutesOf(value){'));
eval(grab('function fmtClock(value){'));
eval(grab('function fmtMoment(value){'));
eval(grab('function ddlRangeLabel(ddl){'));
eval(grab('function ddlWhenText(ddl){'));
eval(grab('function ddlPlace(ddl){'));
eval(grab('function ddlMetaText(ddl){'));
eval(grab('function ddlSubtitle(ddl, fallback){'));
eval(grab('function ddlBlockBounds(ddl){'));
eval(grab('function ddlBlockHtml(ddl){'));
const cases = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const meta = html => {
  const m = String(html).match(/cal-ddl-block-meta">([^<]*)</);
  return m ? m[1] : '';
};
process.stdout.write(JSON.stringify(cases.map(c => {
  const html = ddlBlockHtml(c.ddl);
  return {html: html, meta: meta(html), subtitle: ddlSubtitle(c.ddl)};
})));
"""


@unittest.skipUnless(NODE, "node 未安装，跳过真实 JS 渲染用例")
class CalendarDdlRenderingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = Path(tempfile.mkdtemp())
        cls.addClassCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        cases = tmp / "cases.json"
        cases.write_text(json.dumps(DDL_RENDER_CASES, ensure_ascii=False),
                         encoding="utf-8")
        harness = tmp / "harness.js"
        harness.write_text(CALENDAR_JS_HARNESS, encoding="utf-8")
        result = subprocess.run(
            [NODE, str(harness),
             str(BUNDLE / "web" / "calendar.js"), str(cases)],
            capture_output=True, text=True, timeout=60, encoding="utf-8")
        if result.returncode != 0:
            raise RuntimeError(result.stderr)
        cls.rendered = json.loads(result.stdout)

    def test_block_meta_and_popover_subtitle(self) -> None:
        ticket = self.rendered[0]
        self.assertEqual(ticket["meta"], "16:00–17:00 · 示例楼 101")
        self.assertIn(
            'title="样例活动 · 16:00–17:00 · 示例楼 101 · 示例空间"',
            ticket["html"])
        self.assertEqual(
            ticket["subtitle"],
            "示例空间 · 示例楼 101 · 开始 2026-12-18 16:00 ~ 截止 2026-12-18 17:00")

    def test_no_place_has_no_dangling_separator(self) -> None:
        plain = self.rendered[1]
        self.assertEqual(plain["meta"], "16:00–17:00")
        self.assertNotIn("·", plain["meta"])
        self.assertEqual(
            plain["subtitle"],
            "示例空间 · 开始 2026-12-18 16:00 ~ 截止 2026-12-18 17:00")
        blank = self.rendered[2]
        self.assertEqual(blank["meta"], "16:00–17:00")
        self.assertEqual(blank["subtitle"], plain["subtitle"])

    def test_location_alias_is_honored(self) -> None:
        alias = self.rendered[3]
        self.assertEqual(alias["meta"], "16:00–17:00 · 示例楼 101")
        self.assertEqual(
            alias["subtitle"],
            "示例空间 · 示例楼 101 · 开始 2026-12-18 16:00 ~ 截止 2026-12-18 17:00")


WEEK_LAYOUT_HARNESS = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const closeAt = src.lastIndexOf('})();');
const patched = src.slice(0, closeAt) + `
  window.__CAL_TEST__ = {
    setGrid: function(g){ GRID = g; },
    weekHtml: weekHtml,
    alldayItems: alldayItems,
    weekHourScale: weekHourScale,
    applyHourScale: applyHourScale,
    hourPx: function(){ return HOUR_PX; },
    totalPx: function(){ return TOTAL_PX; }
  };
` + src.slice(closeAt);
const windowStub = {
  FolioForge: {
    esc: s => String(s == null ? "" : s).replace(/[&<>"']/g,
      c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c])),
    registerCalendarView: function(){}
  },
  addEventListener: function(){},
  matchMedia: function(){ return {matches: false}; },
  scrollY: 0,
  innerHeight: 800
};
global.window = windowStub;
global.document = {addEventListener: function(){}};
eval(patched);
const T = windowStub.__CAL_TEST__;

function makeDay(date, label){
  return {date: date, weekday_label: label, teaching_week: 1,
    is_today: false, courses: [], ddls: [], exams: []};
}
function ddl(id, title, opts){
  const base = {id: id, title: title, course: "示例空间",
    due: "2026-01-05 10:00", start_at: "", date: "2026-01-05",
    time: "10:00", start_date: "", start_time: "", day_start: "",
    day_end: "", status: "pending", done: false, repeat: "", note: "",
    place: ""};
  return Object.assign(base, opts || {});
}
function makeWeek(days){
  return {ok: true, week: {number: 1, days: days}};
}
function inspect(days){
  T.setGrid(makeWeek(days));
  const html = T.weekHtml();
  const allStart = html.indexOf('<div class="cal-allday">');
  const gridStart = html.indexOf('<div class="cal-week-grid">');
  const agendaStart = html.indexOf('<div class="cal-mobile-agenda">');
  const allday = allStart >= 0 && gridStart > allStart
    ? html.slice(allStart, gridStart) : "";
  const agenda = agendaStart >= 0 ? html.slice(agendaStart) : "";
  const gridHtml = gridStart >= 0
    ? html.slice(gridStart, agendaStart >= 0 ? agendaStart : html.length) : "";
  return {
    hasAllday: allStart >= 0,
    allday: allday,
    alldayCells: (allday.match(/cal-allday-cell/g) || []).length,
    alldayEmpty: (allday.match(/cal-allday-empty/g) || []).length,
    alldayPending: (allday.match(/class="cal-ddl /g) || []).length,
    agendaDone: (agenda.match(/已完成/g) || []).length,
    gridDoneBlocks: (gridHtml.match(/cal-ddl-block is-done/g) || []).length,
    gridDoneTitle: gridHtml.indexOf("Done Block") >= 0
  };
}

const days = ["一","二","三","四","五","六","日"].map((label, idx) =>
  makeDay("2026-01-0" + (5 + idx), label));
const doneOnlyDays = days.map(d => Object.assign({}, d, {
  ddls: [], exams: [], courses: []
}));
doneOnlyDays[0].ddls = [ddl(101, "Done AllDay",
  {done: true, status: "completed"})];
doneOnlyDays[2].ddls = [ddl(102, "Done Block",
  {done: true, status: "completed", day_start: "15:00",
   day_end: "15:40", start_at: "2026-01-07 15:00",
   due: "2026-01-07 15:40"})];

const onePendingDays = days.map(d => Object.assign({}, d, {
  ddls: [], exams: [], courses: []
}));
onePendingDays[0].ddls = [
  ddl(201, "Pending One", {}),
  ddl(202, "Done One", {done: true, status: "completed"})
];

const manyPendingDays = days.map(d => Object.assign({}, d, {
  ddls: [], exams: [], courses: []
}));
manyPendingDays[0].ddls = [
  ddl(301, "Pending A", {}), ddl(302, "Pending B", {}),
  ddl(303, "Pending C", {})
];
manyPendingDays[1].ddls = [
  ddl(304, "Pending D", {}), ddl(305, "Pending E", {}),
  ddl(306, "Done Hidden", {done: true, status: "completed"})
];

const scaleCases = [
  {name: "zero", scroll: 740, fixed: 40},
  {name: "one", scroll: 740, fixed: 70},
  {name: "many", scroll: 740, fixed: 260},
  {name: "tiny", scroll: 200, fixed: 60}
];
const scales = scaleCases.map(c => {
  const px = T.weekHourScale(c.scroll, c.fixed);
  return {name: c.name, px: px, total: Math.round(px * 14 * 100) / 100,
    space: c.scroll - c.fixed};
});
T.applyHourScale(55);
const expanded = {px: T.hourPx(), total: T.totalPx()};
T.applyHourScale(5);
const clamped = {px: T.hourPx(), total: T.totalPx()};

const filterProbe = T.alldayItems({ddls: [
  ddl(1, "A", {done: true, status: "completed"}),
  ddl(2, "B", {}),
  ddl(3, "C", {day_start: "09:00", day_end: "10:00"})
], exams: []});
const emptyProbe = T.alldayItems({ddls: [
  ddl(4, "D", {done: true, status: "completed"})
], exams: []});

process.stdout.write(JSON.stringify({
  doneOnly: inspect(doneOnlyDays),
  onePending: inspect(onePendingDays),
  manyPending: inspect(manyPendingDays),
  scales: scales,
  expanded: expanded,
  clamped: clamped,
  filterTitles: filterProbe.ddls.map(d => d.title),
  filterEmpty: filterProbe.empty,
  emptyProbe: emptyProbe.empty
}));
"""


@unittest.skipUnless(NODE, "node 未安装，跳过真实 JS 渲染用例")
class CalendarWeekAlldayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = Path(tempfile.mkdtemp())
        cls.addClassCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        harness = tmp / "week_harness.js"
        harness.write_text(WEEK_LAYOUT_HARNESS, encoding="utf-8")
        result = subprocess.run(
            [NODE, str(harness), str(BUNDLE / "web" / "calendar.js")],
            capture_output=True, text=True, timeout=60, encoding="utf-8")
        if result.returncode != 0:
            raise RuntimeError(result.stderr)
        cls.out = json.loads(result.stdout)

    def test_completed_allday_hidden_and_mobile_grid_intact(self) -> None:
        done = self.out["doneOnly"]
        self.assertFalse(done["hasAllday"])
        self.assertEqual(done["allday"], "")
        self.assertGreaterEqual(done["agendaDone"], 1)
        self.assertEqual(done["gridDoneBlocks"], 1)
        self.assertTrue(done["gridDoneTitle"])

    def test_pending_allday_one_and_many_keep_row(self) -> None:
        one = self.out["onePending"]
        self.assertTrue(one["hasAllday"])
        self.assertEqual(one["alldayCells"], 7)
        self.assertEqual(one["alldayPending"], 1)
        self.assertEqual(one["alldayEmpty"], 6)
        self.assertIn("Pending One", one["allday"])
        self.assertNotIn("Done One", one["allday"])
        many = self.out["manyPending"]
        self.assertTrue(many["hasAllday"])
        self.assertEqual(many["alldayPending"], 5)
        self.assertEqual(many["alldayEmpty"], 5)
        self.assertNotIn("Done Hidden", many["allday"])

    def test_filter_only_hides_completed_all_day_ddls(self) -> None:
        self.assertEqual(self.out["filterTitles"], ["B"])
        self.assertFalse(self.out["filterEmpty"])
        self.assertTrue(self.out["emptyProbe"])

    def test_hour_scale_adapts_to_remaining_space(self) -> None:
        scales = {row["name"]: row for row in self.out["scales"]}
        self.assertEqual(scales["zero"]["px"], 50)
        self.assertLess(scales["one"]["px"], scales["zero"]["px"])
        self.assertGreater(scales["one"]["px"], 42)
        self.assertEqual(scales["many"]["px"], 42)
        self.assertEqual(scales["tiny"]["px"], 42)
        self.assertLessEqual(scales["zero"]["total"], scales["zero"]["space"])
        self.assertLessEqual(scales["one"]["total"], scales["one"]["space"])
        self.assertGreater(scales["many"]["total"], scales["many"]["space"])
        self.assertEqual(self.out["expanded"], {"px": 55, "total": 770})
        self.assertEqual(self.out["clamped"], {"px": 42, "total": 588})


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


class CalendarCompactAndUnscheduledTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.workspace = Workspace.open(self.wb)

    def test_unscheduled_summary_excludes_notice_and_keeps_unconfirmed(self) -> None:
        from src.planner.ddl import add_ddl
        from src.planner.ics import build_calendar
        ddls = self.wb / "ddls.json"
        before_ics = Path(build_calendar(
            self.workspace, now=datetime(2026, 9, 14, 9, 0), sync=False
        )["ics_path"]).read_text(encoding="utf-8")
        before = plugin.build_grid(self.workspace, view="week", week=2)
        base_total = before["unscheduled_summary"]["total"]

        # notice 且无明确确认日期 -> 不计入未排期/待确认，且不进 ICS
        notice = add_ddl(ddls, course="calculus-1", title="纯通知不计数",
                         due="2026-09-20 12:00", kind="notice",
                         due_confirmed=False)
        task = add_ddl(ddls, course="calculus-1", title="待确认时间任务",
                       due="2026-09-21 23:59", kind="assignment",
                       due_confirmed=False)
        after = plugin.build_grid(self.workspace, view="week", week=2)
        self.assertEqual(after["unscheduled_summary"]["total"], base_total + 1)
        self.assertGreaterEqual(after["unscheduled_summary"]["unconfirmed"], 1)

        after_ics = Path(build_calendar(
            self.workspace, now=datetime(2026, 9, 14, 9, 0), sync=False
        )["ics_path"]).read_text(encoding="utf-8")
        self.assertNotIn(f"UID:ddl-{notice['id']}", after_ics)
        self.assertIn(f"UID:ddl-{task['id']}", after_ics)
        self.assertEqual(after_ics.count("BEGIN:VEVENT"),
                         before_ics.count("BEGIN:VEVENT") + 1)

    @unittest.skipUnless(NODE, "node 未安装，跳过真实 JS 渲染用例")
    def test_compact_gap_scale_monotonic_and_reversible_with_node(self) -> None:
        cal_js = (BUNDLE / "web" / "calendar.js").read_text(encoding="utf-8")
        for marker in ("cal-compact-hours", "cal-gap-row", "cal-unsched-jump",
                       "detectGapBands", "buildTimeScale", "timeToY", "yToTime"):
            self.assertIn(marker, cal_js, marker)
        cal_css = (BUNDLE / "web" / "calendar.css").read_text(encoding="utf-8")
        self.assertIn(".cal-gap-row", cal_css)
        self.assertIn(".cal-unsched-btn", cal_css)

        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const closeAt = src.lastIndexOf('})();');
const patched = src.slice(0, closeAt) + `
  window.__CAL_P03B__ = {
    detectGapBands, buildTimeScale, timeToY, yToTime, unscheduledCount,
  };
` + src.slice(closeAt);
const windowStub = {
  FolioForge: { esc: s => String(s), registerCalendarView: function(){} },
  addEventListener: function(){},
  matchMedia: function(){ return {matches: false}; },
};
global.window = windowStub;
global.document = {addEventListener: function(){}};
eval(patched);
const T = windowStub.__CAL_P03B__;
const days = [{
  date: '2026-09-14', is_today: false,
  courses: [
    {in_week: true, start_time: '08:00', end_time: '10:00'},
    {in_week: true, start_time: '15:00', end_time: '17:00'},
  ],
  ddls: [
    {day_start: '18:00', day_end: '19:30'},
  ],
}];
const gapsOff = T.detectGapBands(days, false, false);
const gapsOn = T.detectGapBands(days, false, true);
const scaleOff = T.buildTimeScale(gapsOff, 42);
const scaleOn = T.buildTimeScale(gapsOn, 42);
const sampleMins = [480, 540, 600, 660, 720, 840, 900, 960, 1080, 1200];
const roundOff = sampleMins.map(m => ({
  m, y: T.timeToY(m, scaleOff), inv: Math.round(T.yToTime(T.timeToY(m, scaleOff), scaleOff))
}));
const roundOn = sampleMins.map(m => ({
  m, y: T.timeToY(m, scaleOn), inv: Math.round(T.yToTime(T.timeToY(m, scaleOn), scaleOn))
}));
const countZero = T.unscheduledCount({unscheduled_summary: {total: 0}});
const countTwo = T.unscheduledCount({unscheduled_summary: {total: 2}});
process.stdout.write(JSON.stringify({gapsOff, gapsOn, scaleOff, scaleOn, roundOff, roundOn, countZero, countTwo}));
"""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        (tmp / "p03b.js").write_text(harness, encoding="utf-8")
        cp = subprocess.run(
            [NODE, str(tmp / "p03b.js"), str(BUNDLE / "web" / "calendar.js")],
            capture_output=True, text=True, timeout=60, encoding="utf-8")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        self.assertEqual(data["gapsOff"], [])
        self.assertTrue(any(g["label"] == "10:00–15:00 无日程"
                            for g in data["gapsOn"]))
        # 两种状态坐标严格单调且边界可逆
        for key in ("roundOff", "roundOn"):
            ys = [row["y"] for row in data[key]]
            self.assertEqual(ys, sorted(ys))
            self.assertTrue(all(ys[i] < ys[i + 1] for i in range(len(ys) - 1)))
            for row in data[key]:
                if key == "roundOff" or row["m"] not in (660, 720):
                    self.assertEqual(row["inv"], row["m"])
        self.assertEqual(data["countZero"], 0)
        self.assertEqual(data["countTwo"], 2)

    def test_build_grid_resolves_target_date_to_week(self) -> None:
        # 1) 未配置开学日期时按目标日期所在自然周展开
        natural = plugin.build_grid(self.workspace, view="week", date="2026-09-23")
        self.assertTrue(any(d["date"] == "2026-09-23" for d in natural["week"]["days"]))
        # 2) 配置开学日期 2026-09-07（第 1 周）后，2026-09-23 应精确落在第 3 教学周
        self.workspace.register_semester(
            self.workspace.semester_id, start_date="2026-09-07",
        )
        grid = plugin.build_grid(self.workspace, view="week", date="2026-09-23")
        self.assertEqual(grid["week"]["number"], 3)
        self.assertTrue(any(d["date"] == "2026-09-23" for d in grid["week"]["days"]))


if __name__ == "__main__":
    unittest.main()
