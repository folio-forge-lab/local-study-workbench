# -*- coding: utf-8 -*-
"""待办起止双时间：数据契约、校验、智能解析、接口透出与日历跨度。"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.contracts.models import ContractError, DdlItem, load_ddls  # noqa: E402
from src.planner.ddl import (  # noqa: E402
    PlannerError,
    add_ddl,
    complete_ddl,
    list_ddls,
    update_ddl,
)
from src.planner.ics import build_calendar  # noqa: E402
from src.web import affairs_tools  # noqa: E402
from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))
NODE = shutil.which("node")
BUNDLE = ROOT / "registry" / "bundles" / "calendar_sync"
QUICK_INBOX = ROOT / "registry" / "bundles" / "quick_inbox"

_spec = importlib.util.spec_from_file_location(
    "calendar_sync_window_plugin_under_test", BUNDLE / "plugin.py")
calendar_plugin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(calendar_plugin)

_qspec = importlib.util.spec_from_file_location(
    "quick_inbox_window_store_under_test", QUICK_INBOX / "store.py")
quick_store = importlib.util.module_from_spec(_qspec)
_qspec.loader.exec_module(quick_store)


class DdlStartAtModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "ddls.json"

    def test_add_with_start_at_and_due_validates_order(self) -> None:
        added = add_ddl(self.path, course="calculus-1", title="区间任务",
                        start_at="2026-12-16 10:10",
                        due="2026-12-16 12:00")
        self.assertEqual(added["start_at"], "2026-12-16 10:10")
        self.assertEqual(added["due"], "2026-12-16 12:00")
        self.assertEqual(load_ddls(self.path)[0].start_at,
                         "2026-12-16 10:10")
        with self.assertRaises(PlannerError) as ctx:
            add_ddl(self.path, course="calculus-1", title="倒挂区间",
                    start_at="2026-12-16 12:00",
                    due="2026-12-16 10:10")
        self.assertIn("不能晚于", str(ctx.exception))
        self.assertEqual(len(load_ddls(self.path)), 1)

    def test_only_due_keeps_start_at_empty(self) -> None:
        added = add_ddl(self.path, course="intro-cs", title="只设截止",
                        due="2026-12-18 23:59")
        self.assertEqual(added["start_at"], "")
        self.assertEqual(added["due"], "2026-12-18 23:59")
        legacy = load_ddls(self.path)[0].to_dict()
        self.assertIn("start_at", legacy)
        item = DdlItem.from_dict({"id": 1, "title": "旧数据",
                                  "due": "2026-12-18"})
        item.validate()
        self.assertEqual(item.start_at, "")

    def test_contract_rejects_reversed_span(self) -> None:
        item = DdlItem.from_dict({
            "id": 3, "title": "非法区间", "due": "2026-12-16 09:00",
            "start_at": "2026-12-16 10:00"})
        with self.assertRaises(ContractError) as ctx:
            item.validate()
        self.assertIn("不能晚于", str(ctx.exception))
        # 日期形态的 start_at 按当日 00:00 比较，同日合法、跨日倒挂非法
        DdlItem.from_dict({"id": 4, "title": "同日", "due": "2026-12-16",
                           "start_at": "2026-12-16"}).validate()
        with self.assertRaises(ContractError):
            DdlItem.from_dict({"id": 5, "title": "倒挂", "due": "2026-12-16",
                               "start_at": "2026-12-17"}).validate()

    def test_update_sets_clears_and_validates_start_at(self) -> None:
        added = add_ddl(self.path, course="calculus-1", title="改写区间",
                        due="2026-12-20 23:59")
        updated = update_ddl(self.path, added["id"],
                             start_at="2026-12-20 09:00")
        self.assertEqual(updated["start_at"], "2026-12-20 09:00")
        with self.assertRaises(PlannerError) as ctx:
            update_ddl(self.path, added["id"],
                       start_at="2026-12-21 09:00")
        self.assertIn("不能晚于", str(ctx.exception))
        cleared = update_ddl(self.path, added["id"], start_at="")
        self.assertEqual(cleared["start_at"], "")
        with self.assertRaises(PlannerError):
            update_ddl(self.path, added["id"], start_at="not-a-time")

    def test_recurring_completion_shifts_start_at(self) -> None:
        added = add_ddl(self.path, course="calculus-1", title="每日值班",
                        start_at="2026-12-16 09:00",
                        due="2026-12-16 11:00", repeat="daily")
        done = complete_ddl(self.path, added["id"],
                            now=datetime(2026, 12, 16, 12, 0))
        nxt = done["next"]
        self.assertEqual(nxt["due"], "2026-12-17 11:00")
        self.assertEqual(nxt["start_at"], "2026-12-17 09:00")


class SmartParseRangeTests(unittest.TestCase):
    NOW = datetime(2026, 12, 16, 9, 0)

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = Path(self._tmp.name) / "wb"
        self.wb.mkdir()
        self.workspace = Workspace.open(self.wb)

    def _fields(self, text: str) -> dict:
        return affairs_tools.parse_fields(
            self.workspace, text, now=self.NOW)["fields"]

    def test_clock_ranges_fill_start_and_end(self) -> None:
        cases = (
            ("12月16日 10:10-12:00 提交读书报告",
             "2026-12-16 10:10", "2026-12-16 12:00", "提交读书报告"),
            ("2026-12-16 14:00~16:30 小组汇报",
             "2026-12-16 14:00", "2026-12-16 16:30", "小组汇报"),
            ("上午9点至11点 开会",
             "2026-12-16 09:00", "2026-12-16 11:00", "开会"),
            ("下午2点-4点 实验",
             "2026-12-16 14:00", "2026-12-16 16:00", "实验"),
            ("今晚 23:00 至 明天 01:00 值班",
             "2026-12-16 23:00", "2026-12-17 01:00", "值班"),
        )
        for text, start_at, due, title in cases:
            fields = self._fields(text)
            self.assertEqual(fields["start_at"], start_at, text)
            self.assertEqual(fields["due"], due, text)
            self.assertEqual(fields["title"], title, text)
            self.assertEqual(fields["time_precision"], "exact", text)

    def test_single_deadline_keeps_start_empty(self) -> None:
        fields = self._fields("12月16日 23:59前提交作业")
        self.assertEqual(fields["start_at"], "")
        self.assertEqual(fields["due"], "2026-12-16 23:59")
        self.assertEqual(fields["title"], "提交作业")

    def test_confirm_notice_persists_start_at(self) -> None:
        payload = affairs_tools.parse_notice(
            self.workspace, "12月16日 10:10-12:00 提交读书报告", now=self.NOW)
        self.assertEqual(payload["fields"]["start_at"], "2026-12-16 10:10")
        result = affairs_tools.confirm_notice(
            self.workspace, payload["token"],
            overrides={"title": "提交读书报告"}, now=self.NOW)
        self.assertEqual(result["item"]["start_at"], "2026-12-16 10:10")
        self.assertEqual(result["item"]["due"], "2026-12-16 12:00")
        stored = list_ddls(self.wb / "ddls.json", bucket="all")
        self.assertTrue(any(row["start_at"] == "2026-12-16 10:10"
                            for row in stored))
        reversed_token = affairs_tools.parse_notice(
            self.workspace, "12月16日 23:59前提交作业", now=self.NOW)["token"]
        with self.assertRaises(PlannerError):
            affairs_tools.confirm_notice(
                self.workspace, reversed_token,
                overrides={"start_at": "2026-12-17 10:00"}, now=self.NOW)


class ApiExposureTests(unittest.TestCase):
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
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _get(self, path: str):
        request = urllib.request.Request(self.base + path)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read().decode("utf-8")

    def _post(self, path: str, payload: dict):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(
                response.read().decode("utf-8"))

    def test_action_validates_and_today_exposes_start_at(self) -> None:
        _status, added = self._post("/api/action", {
            "action": "ddl.add",
            "args": {"course": "calculus-1", "title": "区间待办",
                     "start_at": "2026-12-20 10:00",
                     "due": "2026-12-20 12:00"}})
        self.assertTrue(added["ok"])
        ddl_id = added["item"]["id"]
        self.assertEqual(added["item"]["start_at"], "2026-12-20 10:00")
        _status, plain = self._post("/api/action", {
            "action": "ddl.add",
            "args": {"course": "calculus-1", "title": "仅截止待办",
                     "due": "2026-12-21"}})
        self.assertEqual(plain["item"]["start_at"], "")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post("/api/action", {
                "action": "ddl.add",
                "args": {"course": "calculus-1", "title": "倒挂",
                         "start_at": "2026-12-20 13:00",
                         "due": "2026-12-20 12:00"}})
        self.assertEqual(ctx.exception.code, 400)
        body = json.loads(ctx.exception.read().decode("utf-8"))
        self.assertIn("不能晚于", body["error"]["message"])
        status, raw_today = self._get("/api/today")
        self.assertEqual(status, 200)
        today = json.loads(raw_today)
        rows = {row["id"]: row for row in today["affairs"]["pending_ddls"]}
        self.assertEqual(rows[ddl_id]["start_at"], "2026-12-20 10:00")
        _status, raw_affairs = self._get("/api/affairs")
        affairs_rows = {row["id"]: row
                        for row in json.loads(raw_affairs)["pending_ddls"]}
        self.assertEqual(affairs_rows[ddl_id]["start_at"],
                         "2026-12-20 10:00")
        _status, raw_ics = self._get("/api/calendar.ics")
        self.assertIn("DTSTART:20261220T100000", raw_ics)
        self.assertIn("DTEND:20261220T120000", raw_ics)
        _status, updated = self._post("/api/action", {
            "action": "ddl.update",
            "args": {"id": ddl_id, "start_at": ""}})
        self.assertEqual(updated["item"]["start_at"], "")


class CalendarWindowTests(unittest.TestCase):
    CLOCK = datetime(2026, 12, 16, 10, 0)

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        save_json(self.wb / "semesters.json", {
            "schema_version": "1.0",
            "active": "2026-fall",
            "semesters": [{
                "id": "2026-fall", "display_name": "Demo Fall",
                "start_date": "2026-09-07", "aliases": [],
                "status": "active",
            }],
        })
        self.workspace = Workspace.open(self.wb)

    def test_planner_ics_uses_real_span(self) -> None:
        add_ddl(self.wb / "ddls.json", course="calculus-1", title="阶段汇报",
                start_at="2026-12-16 10:10", due="2026-12-16 12:00",
                semester="2026-fall")
        result = build_calendar(self.workspace, now=self.CLOCK, sync=False)
        content = Path(result["ics_path"]).read_text(encoding="utf-8")
        self.assertIn("DTSTART:20261216T101000", content)
        self.assertIn("DTEND:20261216T120000", content)

    def test_calendar_sync_ics_span_and_grid_blocks(self) -> None:
        add_ddl(self.wb / "ddls.json", course="calculus-1", title="阶段汇报",
                start_at="2026-12-16 10:10", due="2026-12-16 12:00",
                semester="2026-fall")
        add_ddl(self.wb / "ddls.json", course="intro-cs", title="跨日值守",
                start_at="2026-12-16 22:00", due="2026-12-17 02:00",
                semester="2026-fall")
        config = calendar_plugin.ensure_config(self.wb)
        built = calendar_plugin.build_ics(self.workspace, config,
                                          now=self.CLOCK)
        content = built["content"]
        self.assertIn("DTSTART;TZID=Asia/Shanghai:20261216T101000", content)
        self.assertIn("DTEND;TZID=Asia/Shanghai:20261216T120000", content)
        self.assertIn("DTSTART;TZID=Asia/Shanghai:20261216T220000", content)
        self.assertIn("DTEND;TZID=Asia/Shanghai:20261217T020000", content)
        grid = calendar_plugin.build_grid(self.workspace, now=self.CLOCK,
                                          view="week")
        days = {day["date"]: day
                for day in grid["week"]["days"]}
        wednesday = days["2026-12-16"]["ddls"]
        thursday = days["2026-12-17"]["ddls"]
        report = next(row for row in wednesday if row["title"] == "阶段汇报")
        self.assertEqual(report["start_at"], "2026-12-16 10:10")
        self.assertEqual(report["day_start"], "10:10")
        self.assertEqual(report["day_end"], "12:00")
        span_wed = next(row for row in wednesday if row["title"] == "跨日值守")
        span_thu = next(row for row in thursday if row["title"] == "跨日值守")
        self.assertEqual(span_wed["start_at"], "2026-12-16 22:00")
        self.assertEqual((span_wed["day_start"], span_wed["day_end"]),
                         ("22:00", "24:00"))
        self.assertEqual((span_thu["day_start"], span_thu["day_end"]),
                         ("00:00", "02:00"))
        self.assertEqual(span_thu["due"], "2026-12-17 02:00")

    def test_quick_inbox_to_ddl_preserves_start_at(self) -> None:
        clip = quick_store.create(self.workspace, "复习线性代数",
                                  title="复习线性代数")
        result = quick_store.to_ddl(
            self.workspace, clip["id"],
            {"start_at": "2026-12-16 14:00", "due": "2026-12-16 16:30"},
            now=self.CLOCK)
        self.assertEqual(result["ddl"]["start_at"], "2026-12-16 14:00")
        self.assertEqual(result["ddl"]["due"], "2026-12-16 16:30")
        saved = result["clip"]["saved_to"][-1]
        self.assertEqual(saved["start_at"], "2026-12-16 14:00")
        reloaded = quick_store.list_clips(self.workspace)
        row = next(item for item in reloaded if item["id"] == clip["id"])
        self.assertEqual(row["saved_to"][-1]["start_at"],
                         "2026-12-16 14:00")


class FrontendWindowTests(unittest.TestCase):
    def test_page_wiring_and_calendar_assets(self) -> None:
        for marker in ("quick-ddl-start-date", "quick-ddl-start-time",
                       "quick-ddl-date", "quick-ddl-time",
                       "ddlTimeFieldsHtml", "bindDdlTimeFields",
                       "readDdlTimeFields", "openDdlEdit", "data-ddl-edit",
                       "fmtDdlWindow", "ddlKindLabel", "ddlPrecisionLabel",
                       "ddl-attach-group", "开始时间（可选）", "结束 / 截止时间",
                       "结束 / 截止", "fallback（兜底时间，非精确）",
                       "${start.shortDate} ${startTime}–${end.shortDate}",
                       "parse-start"):
            self.assertIn(marker, PAGE, marker)
        calendar_js = (BUNDLE / "web" / "calendar.js").read_text(
            encoding="utf-8")
        for marker in ("cal-ddl-block", "ddlBlockHtml", "ddlBlockBounds",
                       "data-ddl-start", "开始时间（可选）",
                       "结束 / 截止时间", "v=1.2.3"):
            self.assertIn(marker, calendar_js, marker)
        calendar_css = (BUNDLE / "web" / "calendar.css").read_text(
            encoding="utf-8")
        self.assertIn(".cal-ddl-block", calendar_css)

    def test_fmt_ddl_window_helper(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('function fmtWhen(value){');
const end = src.indexOf('function whenHtml(value, cls){', start);
if (start < 0 || end < 0) throw new Error('fmt block missing');
eval(src.slice(start, end));
const out = {
  same: fmtDdlWindow({start_at: '2026-12-16 10:10', due: '2026-12-16 12:00'}),
  exam: fmtDdlWindow({start_at: '2026-12-31 08:30', due: '2026-12-31 10:30'}),
  cross: fmtDdlWindow({start_at: '2026-12-16 22:00', due: '2026-12-17 02:00'}),
  plain: fmtDdlWindow({due: '2026-12-16 23:59'}),
  dateOnly: fmtDdlWindow({start_at: '2026-12-16', due: '2026-12-17'}),
  joinTime: joinDdlMoment('2026-12-16', '10:10'),
  joinDate: joinDdlMoment('2026-12-16', ''),
};
process.stdout.write(JSON.stringify(out));
"""
        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / "page_source.js"
            js_path.write_text(PAGE, encoding="utf-8")
            harness_path = Path(tmp) / "window.js"
            harness_path.write_text(harness, encoding="utf-8")
            cp = subprocess.run([NODE, str(harness_path), str(js_path)],
                                capture_output=True, text=True,
                                encoding="utf-8", errors="replace",
                                timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        result = json.loads(cp.stdout)
        self.assertEqual(result["same"], "12-16 10:10–12:00")
        self.assertEqual(result["exam"], "12-31 08:30–10:30")
        self.assertEqual(result["cross"], "12-16 22:00–12-17 02:00")
        self.assertEqual(result["plain"], "12-16 23:59")
        self.assertEqual(result["dateOnly"], "12-16–12-17")
        self.assertEqual(result["joinTime"], "2026-12-16 10:10")
        self.assertEqual(result["joinDate"], "2026-12-16")


class EventReminderAnchorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = Path(self._tmp.name) / "wb"
        self.wb.mkdir()
        self.workspace = Workspace.open(self.wb)
        self.ddls = self.wb / "ddls.json"

    def test_event_bucket_sort_and_brief_use_start_at(self) -> None:
        from src.planner.ddl import (
            add_ddl, bucketize, list_ddls, reminder_moment)
        from src.planner import brief as brief_mod
        now = datetime(2026, 12, 31, 8, 0)
        event = add_ddl(
            self.ddls, course="demo", title="期末考试信息通知",
            start_at="2026-12-31 08:30", due="2026-12-31 10:30",
            kind="event", time_precision="exact")
        other = add_ddl(
            self.ddls, course="demo", title="上午作业",
            due="2026-12-31 09:00", time_precision="exact")
        self.assertEqual(reminder_moment(event), datetime(2026, 12, 31, 8, 30))
        buckets = bucketize(self.ddls, now)
        self.assertEqual([row["title"] for row in buckets["within_24h"]],
                         ["期末考试信息通知", "上午作业"])
        self.assertEqual(
            [row["title"] for row in list_ddls(self.ddls, bucket="pending",
                                               now=now)],
            ["期末考试信息通知", "上午作业"])
        later = bucketize(self.ddls, datetime(2026, 12, 31, 8, 35))
        self.assertEqual([row["title"] for row in later["overdue"]],
                         ["期末考试信息通知"])
        self.assertEqual([row["title"] for row in later["within_24h"]],
                         ["上午作业"])
        result = brief_mod.build_brief(self.wb, now=now)
        markdown = Path(result["paths"]["markdown"]).read_text(
            encoding="utf-8")
        self.assertIn("时间 2026-12-31 08:30 ~ 2026-12-31 10:30", markdown)
        self.assertIn("截止 2026-12-31 09:00", markdown)

    def test_ddl_tone_uses_start_at_for_event(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('function ddlTone(item){');
const end = src.indexOf('function renderDdlRow(item){', start);
if (start < 0 || end < 0) throw new Error('ddlTone missing');
const fn = new Function('Date', src.slice(start, end) +
  '; return ddlTone;');
const fixed = new Date(2026, 11, 31, 10, 0, 0).getTime();
const RealDate = Date;
function FakeDate(...args){ return args.length ? new RealDate(...args) : new RealDate(fixed); }
FakeDate.now = ()=>fixed;
FakeDate.parse = RealDate.parse;
const ddlTone = fn(FakeDate);
process.stdout.write(JSON.stringify({
  event: ddlTone({kind: "event", start_at: "2026-12-31 08:30", due: "2026-12-31 10:30"}),
  plain: ddlTone({due: "2026-12-31 10:30"}),
  eventFuture: ddlTone({kind: "event", start_at: "2026-12-31 11:00", due: "2026-12-31 12:00"}),
}));
"""
        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / "page_source.js"
            js_path.write_text(PAGE, encoding="utf-8")
            harness_path = Path(tmp) / "tone.js"
            harness_path.write_text(harness, encoding="utf-8")
            cp = subprocess.run([NODE, str(harness_path), str(js_path)],
                                capture_output=True, text=True,
                                encoding="utf-8", errors="replace",
                                timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        result = json.loads(cp.stdout)
        self.assertEqual(result["event"], "red")
        self.assertEqual(result["plain"], "amber")
        self.assertEqual(result["eventFuture"], "amber")


class DdlProvenanceAndNoticeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.ddls = self.wb / "ddls.json"

    def test_legacy_ddls_json_compatible_and_preserves_provenance(self) -> None:
        legacy = {
            "schema_version": "1.0",
            "next_id": 2,
            "items": [{
                "id": 1,
                "course": "demo",
                "title": "旧格式待办",
                "due": "2026-12-20 23:59",
                "kind": "assignment",
                "status": "pending",
                "due_confirmed": True,
            }],
        }
        self.ddls.write_text(
            json.dumps(legacy, ensure_ascii=False, indent=2),
            encoding="utf-8")
        rows = list_ddls(self.ddls, bucket="all")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["raw_time_phrase"], "")
        self.assertIsNone(rows[0]["source_ref"])

        added = add_ddl(
            self.ddls, course="calculus-1", title="待核对时间作业",
            due="2026-12-25 23:59", due_confirmed=False,
            raw_time_phrase="下周五课前提交",
            source_ref={"lecture_stem": "2026-09-07_limits",
                        "timestamp_sec": 125})
        self.assertFalse(added["due_confirmed"])
        self.assertEqual(added["raw_time_phrase"], "下周五课前提交")
        self.assertEqual(added["source_ref"]["lecture_stem"],
                         "2026-09-07_limits")

        confirmed = update_ddl(self.ddls, added["id"], due_confirmed=True)
        self.assertTrue(confirmed["due_confirmed"])
        self.assertTrue(confirmed["confirmed_at"])
        self.assertEqual(confirmed["raw_time_phrase"], "下周五课前提交")
        self.assertEqual(confirmed["source_ref"]["timestamp_sec"], 125)

    def test_notice_excluded_from_urgent_buckets_and_api_updates(self) -> None:
        from src.planner.ddl import bucketize
        now = datetime(2026, 12, 16, 9, 0)
        notice = add_ddl(self.ddls, course="demo", title="仅课程通知",
                         due="2026-12-01 09:00", kind="notice")
        urgent = add_ddl(self.ddls, course="demo", title="真逾期作业",
                         due="2026-12-10 23:59", kind="assignment")
        buckets = bucketize(self.ddls, now=now)
        all_bucket_ids = {
            row["id"]
            for key in ("overdue", "within_24h", "within_7d", "later")
            for row in buckets[key]
        }
        self.assertIn(urgent["id"], all_bucket_ids)
        self.assertNotIn(notice["id"], all_bucket_ids)

        server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://{LOOPBACK}:{server.server_address[1]}"

        req = urllib.request.Request(
            base + "/api/action",
            data=json.dumps({
                "action": "ddl.add",
                "args": {
                    "course": "calculus-1",
                    "title": "待确认截稿",
                    "due": "2026-12-26 23:59",
                    "due_confirmed": False,
                    "raw_time_phrase": "下周六晚截止",
                    "source_ref": {"lecture_stem": "2026-09-07_limits",
                                   "timestamp_sec": 60},
                },
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            created = json.loads(resp.read().decode("utf-8"))
        ddl_id = created["item"]["id"]
        self.assertFalse(created["item"]["due_confirmed"])
        self.assertEqual(created["item"]["raw_time_phrase"], "下周六晚截止")

        req2 = urllib.request.Request(
            base + "/api/action",
            data=json.dumps({
                "action": "ddl.update",
                "args": {"id": ddl_id, "due_confirmed": True,
                         "kind": "notice"},
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req2, timeout=30) as resp:
            updated = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(updated["item"]["due_confirmed"])
        self.assertEqual(updated["item"]["kind"], "notice")

    def test_page_render_ddl_confirmation_notice_and_provenance(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const toneStart = src.indexOf('function ddlTone(item){');
const toneEnd = src.indexOf('function renderDdlRow(item){', toneStart);
const renderStart = src.indexOf('function renderDdl(d, tone){');
const renderEnd = src.indexOf('function renderAffairsList(data){', renderStart);
if (toneStart < 0 || toneEnd < 0 || renderStart < 0 || renderEnd < 0) {
  throw new Error('missing ddlTone or renderDdl');
}
const helpers = [
  'const DDL_KIND_LABELS = {assignment:"作业",exam:"考试",event:"日程",notice:"通知",other:"其他"};',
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
const fn = new Function(
  'Date',
  helpers + '\n' + src.slice(toneStart, toneEnd) + '\n' +
  src.slice(renderStart, renderEnd) +
  '; return {ddlTone, renderDdl};'
);
const api = fn(Date);
const noticeTone = api.ddlTone({kind: 'notice', due: '2020-01-01 00:00'});
const html = api.renderDdl({
  id: 99, course: 'calculus-1', title: '证明题练习',
  due: '2026-12-26 23:59', status: 'pending',
  due_confirmed: false, raw_time_phrase: '下周五课前交',
  source_ref: {lecture_stem: '2026-09-07_limits', timestamp_sec: 90},
}, 'amber');
const noticeHtml = api.renderDdl({
  id: 100, course: 'calculus-1', title: '教室通知',
  due: '2026-12-27 10:00', status: 'pending', kind: 'notice',
}, 'slate');
process.stdout.write(JSON.stringify({noticeTone, html, noticeHtml}));
"""
        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / "page_source.js"
            js_path.write_text(PAGE, encoding="utf-8")
            harness_path = Path(tmp) / "render_ddl.js"
            harness_path.write_text(harness, encoding="utf-8")
            cp = subprocess.run([NODE, str(harness_path), str(js_path)],
                                capture_output=True, text=True,
                                encoding="utf-8", errors="replace",
                                timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        self.assertEqual(data["noticeTone"], "slate")
        html = data["html"]
        for expected in ("待确认", "确认日期", "转为通知", "原文说法",
                         "下周五课前交", "定位到讲义", "2026-09-07_limits"):
            self.assertIn(expected, html)
        self.assertIn("恢复为待办", data["noticeHtml"])
        self.assertIn('data-ddl-unnotice="100"', data["noticeHtml"])
        self.assertIn('id="ddl-edit-kind"', PAGE)
        self.assertIn('data-ddl-select="99"', html)
        self.assertIn('data-ddl-resched="99"', html)
        self.assertNotIn('data-ddl-resched="100"', data["noticeHtml"])

    def test_affairs_quick_reschedule_date_math_boundaries(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        affairs_js = (ROOT / "src" / "web" / "assets" / "app"
                      / "affairs.js").read_text(encoding="utf-8")
        start = affairs_js.index("function computeQuickReschedule(")
        end = affairs_js.index("function renderDdl(", start)
        block = affairs_js[start:end]
        harness = r"""
const fs = require('fs');
const code = process.argv[1];
const computeQuickReschedule = new Function(code + '; return computeQuickReschedule;')();
const out = {
  monthEnd: computeQuickReschedule({due: '2026-01-31 18:00'}, '1d'),
  febEnd: computeQuickReschedule({due: '2026-02-28'}, '1d'),
  yearEnd: computeQuickReschedule({due: '2026-12-30 23:59'}, '7d'),
  friToMon: computeQuickReschedule({due: '2026-12-18 14:30'}, 'next_mon'),
  monToNextMon: computeQuickReschedule({due: '2026-12-21 09:00'}, 'next_mon'),
  withStart: computeQuickReschedule({start_at: '2026-12-18 08:00', due: '2026-12-18 10:00'}, '1d'),
  noDue: computeQuickReschedule({due: ''}, '1d', new Date(2026, 11, 31)),
};
process.stdout.write(JSON.stringify(out));
"""
        cp = subprocess.run([NODE, "-e", harness, block],
                            capture_output=True, text=True,
                            encoding="utf-8", timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        res = json.loads(cp.stdout)
        self.assertEqual(res["monthEnd"]["due"], "2026-02-01 18:00")
        self.assertEqual(res["febEnd"]["due"], "2026-03-01")
        self.assertEqual(res["yearEnd"]["due"], "2027-01-06 23:59")
        self.assertEqual(res["friToMon"]["due"], "2026-12-21 14:30")
        self.assertEqual(res["monToNextMon"]["due"], "2026-12-28 09:00")
        self.assertEqual(res["withStart"]["start_at"], "2026-12-19 08:00")
        self.assertEqual(res["withStart"]["due"], "2026-12-19 10:00")
        self.assertEqual(res["noDue"]["due"], "2027-01-01")


if __name__ == "__main__":
    unittest.main(verbosity=2)
