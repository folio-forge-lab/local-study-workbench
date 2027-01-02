# -*- coding: utf-8 -*-
"""事务与日历 UX：完成项默认隐藏、已完成排序、忽略操作、资讯转 DDL 去重与归档提示。"""
from __future__ import annotations

import importlib.util
import json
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
from src.common import course_archive  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.planner.ddl import add_ddl, complete_ddl, list_ddls, load_items  # noqa: E402
from src.planner.ics import build_calendar  # noqa: E402
from src.web.server import create_web_server  # noqa: E402
from src.web.views.affairs import affairs_view, calendar_text  # noqa: E402
from plugins.info_feed import routes as feed_routes  # noqa: E402
from plugins.info_feed import store as feed_store  # noqa: E402

CAL_BUNDLE = ROOT / "registry" / "bundles" / "calendar_sync"
FEED_BUNDLE = ROOT / "registry" / "bundles" / "info_feed"
LOOPBACK = ".".join(("127", "0", "0", "1"))
NODE = shutil.which("node")

_cal_spec = importlib.util.spec_from_file_location(
    "calendar_sync_ux_plugin_under_test", CAL_BUNDLE / "plugin.py")
calendar_plugin = importlib.util.module_from_spec(_cal_spec)
_cal_spec.loader.exec_module(calendar_plugin)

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


class CalendarCompletedUxTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        save_json(self.wb / "semesters.json", SEMESTER)
        self.workspace = Workspace.open(self.wb)

    def test_grid_and_ics_default_hide_completed(self) -> None:
        month = calendar_plugin.build_grid(
            self.workspace, now=CLOCK, view="month", month="2026-09")
        days = {day["date"]: day for day in month["month"]["days"]}
        self.assertEqual(days["2026-09-14"]["ddl_count"], 0)
        self.assertFalse(month["include_completed"])
        done = calendar_plugin.build_grid(
            self.workspace, now=CLOCK, view="month", month="2026-09",
            include_completed=True)
        done_days = {day["date"]: day for day in done["month"]["days"]}
        self.assertEqual(done_days["2026-09-14"]["ddl_count"], 1)
        self.assertTrue(done_days["2026-09-14"]["ddls"][0]["done"])
        ics = calendar_text(self.workspace, now=CLOCK)
        self.assertNotIn("Problem Set 1（演示）", ics)
        self.assertNotIn("UID:ddl-1@", ics)
        self.assertIn("Problem Set 2（演示）", ics)
        self.assertIn("UID:ddl-2@", ics)

        built = build_calendar(self.workspace, now=CLOCK, sync=False)
        content = Path(built["ics_path"]).read_text(encoding="utf-8")
        self.assertNotIn("Problem Set 1（演示）", content)
        self.assertIn("Problem Set 2（演示）", content)
        plugin_built = calendar_plugin.build_ics(
            self.workspace, calendar_plugin.ensure_config(self.wb),
            now=CLOCK)
        self.assertNotIn("Problem Set 1（演示）", plugin_built["content"])
        self.assertIn("Problem Set 2（演示）", plugin_built["content"])

    def test_frontend_completed_toggle_and_query_param(self) -> None:
        cal_js = (CAL_BUNDLE / "web" / "calendar.js").read_text(
            encoding="utf-8")
        for marker in ("cal-show-completed", "显示已完成",
                       "include_completed=1", "SHOW_COMPLETED"):
            self.assertIn(marker, cal_js, marker)
        css = (CAL_BUNDLE / "web" / "calendar.css").read_text(
            encoding="utf-8")
        self.assertIn(".cal-completed-toggle", css)
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const closeAt = src.lastIndexOf('})();');
const patched = src.slice(0, closeAt) + `
  window.__CAL_UX__ = {
    setGrid: g => { GRID = g; },
    setMode: v => { MODE = v; },
    setWeek: v => { WEEK = v; },
    setMonth: v => { MONTH = v; },
    setShowCompleted: v => { SHOW_COMPLETED = v; },
    showCompleted: () => SHOW_COMPLETED,
    toolbar: () => toolbarHtml(),
    apiGrid: apiGrid,
  };
` + src.slice(closeAt);
const apiCalls = [];
const windowStub = {
  FolioForge: {
    esc: s => String(s == null ? "" : s),
    registerCalendarView: function(){},
    async api(path){ apiCalls.push(path); return {ok: true}; },
  },
  addEventListener: function(){},
  matchMedia: function(){ return {matches: false}; },
};
global.window = windowStub;
global.document = {addEventListener: function(){}};
eval(patched);
const T = windowStub.__CAL_UX__;
T.setGrid({month: {year: 2026, month: 9, label: "2026年9月",
  is_current: false, days: []}, unscheduled_summary: {total: 0}});
T.setMode("month");
T.setMonth("2026-09");
const toolbar = T.toolbar();
const initial = T.showCompleted();
(async () => {
  const defaultUrl = await T.apiGrid();
  T.setShowCompleted(true);
  const doneUrl = await T.apiGrid();
  process.stdout.write(JSON.stringify({
    toolbar, initial, defaultUrl, doneUrl, apiCalls,
  }));
})();
"""
        with tempfile.TemporaryDirectory() as tmp:
            harness_path = Path(tmp) / "cal_ux.js"
            harness_path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(harness_path),
                 str(CAL_BUNDLE / "web" / "calendar.js")],
                capture_output=True, text=True, encoding="utf-8",
                timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        self.assertFalse(data["initial"])
        self.assertIn('id="cal-show-completed"', data["toolbar"])
        self.assertIn("显示已完成", data["toolbar"])
        self.assertNotIn('id="cal-show-completed"' + " checked",
                         data["toolbar"])
        self.assertEqual(len(data["apiCalls"]), 2)
        self.assertNotIn("include_completed=1", data["apiCalls"][0])
        self.assertIn("include_completed=1", data["apiCalls"][1])


class CompletedSortTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        save_json(self.wb / "semesters.json", SEMESTER)

    def test_completed_ddls_sort_by_normalized_due_then_id_desc(self) -> None:
        rows = [
            {"id": 1, "course": "calculus-1", "title": "较早时刻",
             "due": "2026-12-10 09:00", "status": "completed",
             "completed_at": "2027-01-01 10:00", "semester": "2026-fall"},
            {"id": 2, "course": "calculus-1", "title": "纯日期截止",
             "due": "2026-12-10", "status": "completed",
             "completed_at": "2026-12-01 10:00", "semester": "2026-fall"},
            {"id": 3, "course": "calculus-1", "title": "最晚截止",
             "due": "2026-12-12 08:00", "status": "completed",
             "completed_at": "2026-01-01 10:00", "semester": "2026-fall"},
            {"id": 4, "course": "calculus-1", "title": "仅开始时间",
             "due": "", "start_at": "2026-12-11 10:00", "status": "completed",
             "completed_at": "2026-02-01 10:00", "semester": "2026-fall"},
            {"id": 5, "course": "calculus-1", "title": "无截止时间",
             "due": "", "start_at": "", "status": "completed",
             "completed_at": "2027-01-02 10:00", "semester": "2026-fall"},
            {"id": 6, "course": "calculus-1", "title": "同刻较旧",
             "due": "2026-12-10 23:59", "status": "completed",
             "completed_at": "2027-01-02 11:00", "semester": "2026-fall"},
            {"id": 7, "course": "calculus-1", "title": "同刻较新",
             "due": "2026-12-10 23:59", "status": "completed",
             "completed_at": "2027-01-02 12:00", "semester": "2026-fall"},
        ]
        save_json(self.wb / "ddls.json", rows)
        payload = affairs_view(Workspace.open(self.wb),
                               now=datetime(2026, 12, 16, 10, 0))
        ids = [row["id"] for row in payload["completed_ddls"]]
        self.assertEqual(ids, [3, 4, 7, 6, 2, 1, 5])


class DdlIgnoreUxTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        save_json(self.wb / "semesters.json", SEMESTER)
        self.pending = add_ddl(
            self.wb / "ddls.json", course="", title="待忽略待办（示例）",
            due="2027-01-15 12:00", semester="2026-fall")
        done = add_ddl(
            self.wb / "ddls.json", course="", title="待忽略已完成（示例）",
            due="2027-01-10 12:00", semester="2026-fall")
        self.completed = complete_ddl(
            self.wb / "ddls.json", done["id"], by="test",
            now=datetime(2027, 1, 2, 10, 0))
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

    def _get(self, path: str) -> str:
        with urllib.request.urlopen(self.base + path, timeout=30) as resp:
            return resp.read().decode("utf-8", "replace")

    def _post(self, path: str, payload: dict) -> dict:
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_render_and_wiring_for_pending_and_completed(self) -> None:
        affairs_js = (ROOT / "src" / "web" / "assets" / "app"
                      / "affairs.js").read_text(encoding="utf-8")
        self.assertIn("data-ddl-ignore", affairs_js)
        self.assertIn('action("ddl.update", {id: ddlId, status: "ignored"})',
                      affairs_js)
        self.assertIn('toast("已忽略，不再显示")', affairs_js)
        self.assertIn('notifyDdlChanged("host")', affairs_js)
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const renderStart = src.indexOf('function renderDdl(d, tone){');
const renderEnd = src.indexOf('function renderPendingConfirmInbox(', renderStart);
if (renderStart < 0 || renderEnd < 0) throw new Error('missing renderDdl');
const helpers = [
  'const DDL_KIND_LABELS = {assignment:"作业",exam:"考试",event:"日程",notice:"通知"};',
  'const REPEAT_LABELS = {daily:"每天",weekly:"每周"};',
  'const CAT_BADGE = {};',
  'const state = {DDL_SUBMIT_ENABLED: false};',
  'const DDL_SUBMIT_ENABLED = false;',
  'const READ_ONLY = ()=>false;',
  'const esc = v => String(v ?? "");',
  'const badge = (t, l) => `<span class="badge ${t}">${l}</span>`;',
  'const fmtWhen = v => String(v || "");',
  'const fmtDdlWindow = d => String(d.due || "");',
  'const mdToHtml = s => String(s || "");',
  'const ddlKindLabel = k => DDL_KIND_LABELS[k] || k || "待办";',
  'const ddlPrecisionLabel = p => String(p || "exact");',
  'const ddlPrecisionHint = () => "";',
].join('\n');
const fn = new Function(helpers + '\n' + src.slice(renderStart, renderEnd)
  + '; return renderDdl;');
const renderDdl = fn();
const pendingHtml = renderDdl({id: 91, title: '待忽略', due: '2027-01-15 12:00',
  status: 'pending'}, 'amber');
const doneHtml = renderDdl({id: 92, title: '已完成待忽略',
  due: '2027-01-10 12:00', status: 'completed'}, 'slate');
process.stdout.write(JSON.stringify({pendingHtml, doneHtml}));
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "render_ignore.js"
            path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(path),
                 str(ROOT / "src" / "web" / "assets" / "app" / "affairs.js")],
                capture_output=True, text=True, encoding="utf-8",
                timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        rendered = json.loads(cp.stdout)
        for key, ddl_id in (("pendingHtml", 91), ("doneHtml", 92)):
            self.assertIn(f'data-ddl-ignore="{ddl_id}"', rendered[key])
            self.assertIn("忽略", rendered[key])

    def test_ignore_action_removes_from_todo_and_calendar(self) -> None:
        for item in (self.pending, self.completed):
            result = self._post("/api/action", {
                "action": "ddl.update",
                "args": {"id": item["id"], "status": "ignored"},
            })
            self.assertTrue(result["ok"])
            self.assertEqual(result["item"]["status"], "ignored")
        affairs = json.loads(self._get("/api/affairs"))
        known = set()
        pending_ids = {row["id"] for row in affairs["pending_ddls"]}
        completed_ids = {row["id"] for row in affairs["completed_ddls"]}
        bucket_ids = {row["id"] for rows in affairs["ddls"].values()
                      for row in rows}
        known.update(pending_ids, completed_ids, bucket_ids)
        self.assertNotIn(self.pending["id"], known)
        self.assertNotIn(self.completed["id"], known)
        for query in ("", "&include_completed=1"):
            grid = json.loads(self._get(
                "/api/plugins/calendar_sync/grid?view=month&month=2027-01"
                + query))
            rows = [row for day in grid["month"]["days"]
                    for row in day["ddls"]]
            ids = {row["id"] for row in rows}
            self.assertNotIn(self.pending["id"], ids)
            self.assertNotIn(self.completed["id"], ids)
        ics = self._get("/api/calendar.ics")
        self.assertNotIn(f"UID:ddl-{self.pending['id']}@", ics)
        self.assertNotIn(f"UID:ddl-{self.completed['id']}@", ics)


class InfoFeedUxTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        save_json(self.wb / "semesters.json", SEMESTER)
        self.workspace = Workspace.open(self.wb)
        feed_store.ensure_state(self.workspace)
        items_path = self.wb / "state" / "feed_items.json"
        payload = load_json(items_path)
        payload["items"].extend([
            {
                "id": "same-day-1", "source_id": "org_notice",
                "title": "同日截止作业（示例）", "published_at": "2026-12-10 09:00",
                "deadline": "2026-12-20 23:59", "course": "calculus-1",
                "summary": "示例：同一天截止的条目。",
                "url": "https://example.com/notices/same-day",
            },
            {
                "id": "archived-1", "source_id": "org_notice",
                "title": "归档课程事项（示例）", "published_at": "2026-12-10 09:00",
                "deadline": "2026-12-25 23:59", "course": "intro-cs",
                "summary": "示例：归档课程内的条目。",
                "url": "https://example.com/notices/archived",
            },
        ])
        save_json(items_path, payload)

    def test_same_day_date_only_and_2359_dedupe(self) -> None:
        existing = add_ddl(
            self.wb / "ddls.json", course="calculus-1",
            title="同日截止作业（示例）", due="2026-12-20",
            semester="2026-fall")
        result = feed_routes.post_add_ddl(
            self.workspace, {"item_id": "same-day-1"})
        self.assertTrue(result["ok"])
        self.assertTrue(result["already"])
        self.assertTrue(result.get("linked"))
        self.assertEqual(result["ddl_id"], existing["id"])
        self.assertFalse(result["course_archived"])
        rows = [row for row in load_items(self.wb / "ddls.json")
                if row.title == "同日截止作业（示例）"]
        self.assertEqual(len(rows), 1)

    def test_archived_course_marker_and_pending_hidden(self) -> None:
        course_archive.set_course_archive(
            self.workspace, "intro-cs", "archive",
            now=datetime(2026, 12, 15, 10, 0), by="test")
        result = feed_routes.post_add_ddl(
            self.workspace, {"item_id": "archived-1"})
        self.assertTrue(result["ok"])
        self.assertTrue(result["course_archived"])
        self.assertFalse(result["already"])
        again = feed_routes.post_add_ddl(
            self.workspace, {"item_id": "archived-1"})
        self.assertTrue(again["already"])
        self.assertTrue(again["course_archived"])
        pending = list_ddls(self.wb / "ddls.json", bucket="pending",
                            now=datetime(2026, 12, 15, 10, 0))
        self.assertNotIn("归档课程事项（示例）",
                         [row["title"] for row in pending])

    def test_feed_js_archived_course_toast(self) -> None:
        feed_js = (FEED_BUNDLE / "web" / "feed.js").read_text(
            encoding="utf-8")
        self.assertIn("已转 DDL（所属课程已归档，默认在待办中隐藏）", feed_js)
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('async function addTodo(btn){');
const end = src.indexOf('\n  async function toggleRead(', start);
if (start < 0 || end < 0) throw new Error('missing addTodo');
let response = {ok: true, ddl_id: 9, already: false, course_archived: true};
const calls = [];
const toasts = [];
const F = {
  async api(path, opts){
    calls.push({path, method: opts.method, body: JSON.parse(opts.body)});
    return response;
  },
  toast(msg){ toasts.push(msg); },
};
const DATA = {items: [{id: 'arch-1'}, {id: 'normal-1'}]};
eval(src.slice(start, end));
(async () => {
  const btn1 = {dataset: {add: 'arch-1'}, disabled: false,
    textContent: '一键转为 DDL'};
  await addTodo(btn1);
  response = {ok: true, ddl_id: 10, already: false, course_archived: false};
  const btn2 = {dataset: {add: 'normal-1'}, disabled: false,
    textContent: '一键转为 DDL'};
  await addTodo(btn2);
  process.stdout.write(JSON.stringify({
    calls, toasts,
    text1: btn1.textContent, text2: btn2.textContent,
    added1: DATA.items[0].added, added2: DATA.items[1].added,
  }));
})();
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "feed_add_todo.js"
            path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(path), str(FEED_BUNDLE / "web" / "feed.js")],
                capture_output=True, text=True, encoding="utf-8",
                timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        self.assertEqual(data["toasts"][0],
                         "已转 DDL（所属课程已归档，默认在待办中隐藏）")
        self.assertEqual(data["toasts"][1], "已转为 DDL 并写入近期紧急 DDL")
        self.assertEqual(data["text1"], "已转 DDL")
        self.assertEqual(data["text2"], "已转 DDL")
        self.assertTrue(data["added1"])
        self.assertTrue(data["added2"])
        self.assertEqual(data["calls"][0]["path"], "/api/info_feed/add-ddl")
        self.assertEqual(data["calls"][0]["body"], {"item_id": "arch-1"})


if __name__ == "__main__":
    unittest.main()
