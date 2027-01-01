# -*- coding: utf-8 -*-
"""pending_confirm / ignored 全链路离线回归（全部用临时工作区与虚构演示数据）。

覆盖：契约状态校验、提醒分桶排除、内置/插件日历排除、考试倒计时排除、
课程归档判定排除、网关 confirm/ignore 动作（含改时间/错误态/备份/undo）、
MCP 原语注册与 undo、Web affairs 收件箱与计数、前端收件箱条栏契约。
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common import course_archive, exams  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.contracts.models import (  # noqa: E402
    DDL_STATUSES, ContractError, DdlItem, load_ddls,
)
from src.gateway import assistant_state  # noqa: E402
from src.gateway.mcp_primitives import WorkbenchPrimitives  # noqa: E402
from src.gateway.router import CommandRouter  # noqa: E402
from src.planner import (  # noqa: E402
    PlannerError, bucketize, build_calendar, confirm_pending_ddl,
    ignore_pending_ddl, list_ddls,
)
from src.web.views import affairs as affairs_view  # noqa: E402
from src.web.views import overview as overview_view  # noqa: E402
from src.web.views.common import WebError  # noqa: E402

NODE = shutil.which("node")
NOW = datetime(2027, 1, 10, 9, 0)
BUNDLE = ROOT / "registry" / "bundles" / "calendar_sync"

_spec = importlib.util.spec_from_file_location(
    "calendar_sync_pending_confirm_test", BUNDLE / "plugin.py")
cal_plugin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cal_plugin)


class FakeLLM:
    def complete(self, prompt, *, system=""):
        return json.dumps({"action": "none", "args": {}, "reply": ""},
                          ensure_ascii=False)

    def complete_messages(self, messages, *, system=""):
        return self.complete("", system=system)


def _pc_row(ddl_id, *, course="intro-cs", title="待核验作业（演示）",
            due="2027-01-09 23:59", status="pending_confirm", **extra):
    row = {"id": ddl_id, "course": course, "title": title, "due": due,
           "start_at": "", "status": status, "kind": "",
           "time_precision": "exact", "source_label": "demo_extract",
           "published_at": "2027-01-08 20:00", "semester": "2026-fall"}
    row.update(extra)
    return row


class _DemoCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.ws = Workspace.open(self.wb)

    def _rows(self):
        return load_json(self.wb / "ddls.json")

    def _save_rows(self, rows):
        save_json(self.wb / "ddls.json", rows)

    def _append(self, *rows):
        self._save_rows(self._rows() + list(rows))

    def _row_by_id(self, ddl_id):
        return next(row for row in self._rows()
                    if int(row.get("id") or 0) == ddl_id)

    def _router(self):
        return CommandRouter(Workspace.open(self.wb), llm=FakeLLM(),
                             now_provider=lambda: NOW)


class ContractStatusTests(unittest.TestCase):
    def test_statuses_extended_and_validated(self):
        self.assertIn("pending_confirm", DDL_STATUSES)
        self.assertIn("ignored", DDL_STATUSES)
        for status in ("pending_confirm", "ignored"):
            item = DdlItem(id=1, title="演示", due="2027-01-12",
                           status=status)
            item.validate()
            self.assertEqual(item.to_dict()["status"], status)

    def test_invalid_status_still_rejected(self):
        item = DdlItem(id=1, title="演示", due="2027-01-12",
                       status="bogus_state")
        with self.assertRaises(ContractError):
            item.validate()

    def test_load_ddls_roundtrip_keeps_new_statuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ddls.json"
            save_json(path, [_pc_row(901), _pc_row(902, status="ignored")])
            rows = load_ddls(path)
            self.assertEqual([row.status for row in rows],
                             ["pending_confirm", "ignored"])


class PlannerBucketTests(_DemoCase):
    def setUp(self):
        super().setUp()
        # intro-cs 考试在 2027-01-12（NOW 之后），课程活跃，适合做分桶对照。
        self._append(
            _pc_row(901, due="2027-01-09 23:59"),          # 若 pending 会逾期
            _pc_row(902, due="2027-01-10 20:00"),          # 若 pending 会进 24h
            _pc_row(903, status="ignored", due="2027-01-09 23:59"),
            _pc_row(904, status="pending", due="2027-01-11 12:00",
                    title="对照待办（演示）"))

    def test_bucketize_and_pending_list_exclude_unverified_and_ignored(self):
        buckets = bucketize(self.wb / "ddls.json", NOW)
        all_ids = [int(row["id"]) for rows in buckets.values() for row in rows]
        for excluded in (901, 902, 903):
            self.assertNotIn(excluded, all_ids)
        self.assertIn(904, [int(row["id"]) for row in buckets["within_7d"]])
        pending_ids = [int(row["id"]) for row in
                       list_ddls(self.wb / "ddls.json", bucket="pending",
                                 now=NOW)]
        self.assertNotIn(901, pending_ids)
        self.assertNotIn(903, pending_ids)
        self.assertIn(904, pending_ids)

    def test_confirm_transitions_to_pending_and_enters_buckets(self):
        item = confirm_pending_ddl(self.wb / "ddls.json", 902,
                                   due="2027-01-10 21:30", now=NOW)
        self.assertEqual(item["status"], "pending")
        self.assertEqual(item["due"], "2027-01-10 21:30")
        self.assertEqual(item["time_precision"], "exact")
        self.assertTrue(item["due_confirmed"])
        self.assertTrue(item["confirmed_at"])
        buckets = bucketize(self.wb / "ddls.json", NOW)
        self.assertIn(902, [int(row["id"]) for row in buckets["within_24h"]])

    def test_confirm_without_due_change_keeps_original_time(self):
        item = confirm_pending_ddl(self.wb / "ddls.json", 901, now=NOW)
        self.assertEqual(item["status"], "pending")
        self.assertEqual(item["due"], "2027-01-09 23:59")
        self.assertEqual(item["time_precision"], "exact")
        buckets = bucketize(self.wb / "ddls.json", NOW)
        self.assertIn(901, [int(row["id"]) for row in buckets["overdue"]])

    def test_confirm_date_only_due_sets_date_precision(self):
        item = confirm_pending_ddl(self.wb / "ddls.json", 901,
                                   due="2027-01-15", now=NOW)
        self.assertEqual(item["time_precision"], "date_only")

    def test_confirm_rejects_non_pending_confirm_statuses(self):
        for ddl_id, status in ((904, "pending"), (903, "ignored"),
                               (1, "completed")):
            with self.assertRaises(PlannerError) as ctx:
                confirm_pending_ddl(self.wb / "ddls.json", ddl_id, now=NOW)
            self.assertIn("pending_confirm", str(ctx.exception))
            self.assertEqual(self._row_by_id(ddl_id)["status"], status)

    def test_confirm_requires_due_when_missing(self):
        self._append(_pc_row(905, due="", time_precision=""))
        with self.assertRaises(PlannerError):
            confirm_pending_ddl(self.wb / "ddls.json", 905, now=NOW)
        item = confirm_pending_ddl(self.wb / "ddls.json", 905,
                                   due="2027-01-16 18:00", now=NOW)
        self.assertEqual(item["status"], "pending")
        self.assertEqual(item["due"], "2027-01-16 18:00")

    def test_ignore_transition_and_error_states(self):
        item = ignore_pending_ddl(self.wb / "ddls.json", 901)
        self.assertEqual(item["status"], "ignored")
        with self.assertRaises(PlannerError):
            ignore_pending_ddl(self.wb / "ddls.json", 901)
        with self.assertRaises(PlannerError):
            ignore_pending_ddl(self.wb / "ddls.json", 904)
        with self.assertRaises(PlannerError):
            confirm_pending_ddl(self.wb / "ddls.json", 99999, now=NOW)
        with self.assertRaises(PlannerError):
            ignore_pending_ddl(self.wb / "ddls.json", 99999)


class CalendarExclusionTests(_DemoCase):
    def setUp(self):
        super().setUp()
        self._append(
            _pc_row(901, due="2027-01-11 10:00"),
            _pc_row(902, status="ignored", due="2027-01-11 10:00"),
            _pc_row(903, status="dropped", due="2027-01-11 10:00"),
            _pc_row(904, status="pending", due="2027-01-11 10:00",
                    title="对照待办（演示）"))

    def test_builtin_ics_excludes_pending_confirm_and_ignored(self):
        result = build_calendar(Workspace.open(self.wb), now=NOW, sync=False)
        content = Path(result["ics_path"]).read_text(encoding="utf-8")
        for excluded in (901, 902, 903):
            self.assertNotIn(f"ddl-{excluded}@", content)
        self.assertIn("ddl-904@", content)

    def test_calendar_sync_plugin_ics_and_grid_exclude_unverified(self):
        workspace = Workspace.open(self.wb)
        config = cal_plugin.ensure_config(self.wb)
        result = cal_plugin.build_ics(workspace, config,
                                      now=NOW.astimezone(), sources="ddl")
        content = result["content"]
        for excluded in (901, 902, 903):
            self.assertNotIn(f"ddl-{excluded}@", content)
        self.assertIn("ddl-904@", content)
        grid_ids = [int(row["id"]) for row in
                    cal_plugin._calendar_ddl_rows(workspace)]
        for excluded in (901, 902, 903):
            self.assertNotIn(excluded, grid_ids)
        self.assertIn(904, grid_ids)
        summary = cal_plugin._unscheduled_ddl_summary(workspace)
        self.assertIsInstance(summary["total"], int)


class ExamCatalogExclusionTests(_DemoCase):
    def setUp(self):
        super().setUp()
        self._append(_pc_row(
            901, title="期末考试（演示）", kind="event",
            due="2027-01-12 10:00", start_at="2027-01-12 08:00"))

    def test_pending_confirm_exam_not_in_countdown_sources(self):
        workspace = Workspace.open(self.wb)
        loaded_ids = [int(row["id"]) for row in
                      exams.load_exam_ddls(workspace)]
        self.assertNotIn(901, loaded_ids)
        rows = exams.collect_exam_catalog(workspace, now=NOW)
        row = next(item for item in rows if item["slug"] == "intro-cs")
        self.assertNotIn(901, row["todo_ids"])
        self.assertNotEqual(row["id"], 901)

    def test_confirmed_exam_joins_countdown(self):
        confirm_pending_ddl(self.wb / "ddls.json", 901, now=NOW)
        workspace = Workspace.open(self.wb)
        rows = exams.collect_exam_catalog(workspace, now=NOW)
        row = next(item for item in rows if item["slug"] == "intro-cs")
        self.assertIn(901, row["todo_ids"])
        self.assertEqual(row["id"], 901)


class CourseArchiveExclusionTests(_DemoCase):
    def setUp(self):
        super().setUp()
        # 清空 intro-cs 的考试日期信号，只留一条 pending_confirm 考试 DDL。
        courses = load_json(self.wb / "courses.json")
        for row in courses["courses"]:
            if row["course_slug"] == "intro-cs":
                row["exam"] = {}
        save_json(self.wb / "courses.json", courses)
        meta_path = self.wb / "courses" / "intro-cs" / "course_meta.json"
        meta = load_json(meta_path)
        meta["exam"] = {}
        save_json(meta_path, meta)
        self._save_rows([_pc_row(
            901, title="期末考试（演示）", kind="event",
            due="2027-01-05 10:00")])

    def test_pending_confirm_exam_does_not_drive_auto_archive(self):
        states = course_archive.resolve_course_states(
            Workspace.open(self.wb), now=NOW)
        self.assertFalse(states["intro-cs"]["archived"])
        self.assertEqual(states["intro-cs"]["state"], "active")

    def test_confirmed_exam_then_auto_expires(self):
        confirm_pending_ddl(self.wb / "ddls.json", 901, now=NOW)
        states = course_archive.resolve_course_states(
            Workspace.open(self.wb), now=NOW)
        self.assertTrue(states["intro-cs"]["archived"])
        self.assertEqual(states["intro-cs"]["archive_reason"], "exam_passed")

    def test_item_hidden_by_archive_keeps_pending_confirm_visible(self):
        item = self._row_by_id(901)
        states = {"intro-cs": {"archived": True, "review_active": False,
                               "state": "archived", "name": "intro-cs"}}
        self.assertFalse(course_archive.item_hidden_by_archive(
            item, NOW, states, Workspace.open(self.wb)))

    def test_readonly_interfaces_stable_export(self):
        for name in ("resolve_course_states", "states_for_ddls_path",
                     "course_state_map_with_aliases", "state_for_course_ref"):
            self.assertIn(name, course_archive.__all__)
            self.assertTrue(callable(getattr(course_archive, name)))


class GatewayActionTests(_DemoCase):
    def setUp(self):
        super().setUp()
        self._append(
            _pc_row(901, due="2027-01-09 23:59"),
            _pc_row(902, due="2027-01-10 20:00"),
            _pc_row(904, status="pending", due="2027-01-11 12:00",
                    title="对照待办（演示）"))
        self.router = self._router()

    def test_confirm_action_updates_time_and_backs_up(self):
        ok, message, result, error = self.router._execute(
            "ddl_confirm_pending", {"id": 901, "due": "2027-01-14 18:00"})
        self.assertTrue(ok, message)
        self.assertIsNone(error)
        self.assertEqual(result["item"]["status"], "pending")
        self.assertEqual(result["item"]["due"], "2027-01-14 18:00")
        self.assertTrue(result["backup"])
        backup_path = assistant_state.resolve_backup_path(
            self.wb, result["backup"])
        self.assertTrue(backup_path.is_file())
        record = assistant_state.load_last_undo(self.wb)
        self.assertEqual(record["action"], "ddl_confirm_pending")
        self.assertEqual(record["target"], "ddls.json")
        self.assertIn("pending_confirm → pending", message)
        self.assertTrue(any("状态" in line for line in result["diff"]))

    def test_confirm_action_wrong_status_and_bad_id(self):
        ok, message, result, error = self.router._execute(
            "ddl_confirm_pending", {"id": 904})
        self.assertFalse(ok)
        self.assertEqual(result["code"], "not_pending_confirm")
        self.assertEqual(error["code"], "not_pending_confirm")
        self.assertIn("pending", message)
        ok2, _msg2, result2, _err2 = self.router._execute(
            "ddl_confirm_pending", {"id": "abc"})
        self.assertFalse(ok2)
        self.assertEqual(result2["code"], "bad_argv")
        ok3, _msg3, result3, _err3 = self.router._execute(
            "ddl_confirm_pending", {"id": 99999})
        self.assertFalse(ok3)
        self.assertEqual(result3["code"], "not_found")
        # 错误态不产生备份/撤销记录。
        self.assertIsNone(assistant_state.load_last_undo(self.wb))

    def test_ignore_action_and_router_undo_restores(self):
        ok, message, result, _error = self.router._execute(
            "ddl_ignore_pending", {"id": 902})
        self.assertTrue(ok, message)
        self.assertEqual(result["item"]["status"], "ignored")
        ok2, message2, _result2, _error2 = self.router._execute(
            "undo_last", {})
        self.assertTrue(ok2, message2)
        self.assertEqual(self._row_by_id(902)["status"], "pending_confirm")

    def test_confirm_action_undo_restores_original_time(self):
        ok, message, _result, _error = self.router._execute(
            "ddl_confirm_pending", {"id": 901, "due": "2027-01-20 09:00"})
        self.assertTrue(ok, message)
        ok2, message2, _result2, _error2 = self.router._execute(
            "undo_last", {})
        self.assertTrue(ok2, message2)
        row = self._row_by_id(901)
        self.assertEqual(row["status"], "pending_confirm")
        self.assertEqual(row["due"], "2027-01-09 23:59")

    def test_ignore_action_wrong_status(self):
        ok, _message, result, error = self.router._execute(
            "ddl_ignore_pending", {"id": 904})
        self.assertFalse(ok)
        self.assertEqual(result["code"], "not_pending_confirm")
        self.assertEqual(error["code"], "not_pending_confirm")

    def test_legacy_structured_command_confirm_and_ignore(self):
        response = self.router.handle(
            {"command": "ddl_confirm_pending", "args": {"id": 901}})
        self.assertTrue(response["ok"], response.get("message"))
        self.assertEqual(self._row_by_id(901)["status"], "pending")
        response2 = self.router.handle(
            {"command": "ddl_ignore_pending", "args": {"id": 902}})
        self.assertTrue(response2["ok"], response2.get("message"))
        self.assertEqual(self._row_by_id(902)["status"], "ignored")
        response3 = self.router.handle(
            {"command": "ddl_confirm_pending", "args": {"id": 902}})
        self.assertFalse(response3["ok"])

    def test_ddl_list_status_filters_for_new_statuses(self):
        ok, _message, result, _error = self.router._execute(
            "ddl_list", {"status": "pending_confirm"})
        self.assertTrue(ok)
        self.assertEqual(sorted(result["matched_ids"]), [901, 902])
        self.router._execute("ddl_ignore_pending", {"id": 902})
        ok2, _message2, result2, _error2 = self.router._execute(
            "ddl_list", {"status": "ignored"})
        self.assertTrue(ok2)
        self.assertEqual(result2["matched_ids"], [902])
        ok3, _message3, result3, _error3 = self.router._execute(
            "ddl_list", {"status": "all"})
        self.assertTrue(ok3)
        self.assertIn(901, result3["matched_ids"])
        self.assertIn(902, result3["matched_ids"])  # status=all 显式查全量
        ok4, _message4, result4, _error4 = self.router._execute("ddl_list", {})
        self.assertTrue(ok4)
        self.assertNotIn(902, result4["matched_ids"])  # ignored 默认隐藏
        self.assertIn(904, result4["matched_ids"])


class McpPrimitivesTests(_DemoCase):
    def setUp(self):
        super().setUp()
        self._append(
            _pc_row(901, due="2027-01-09 23:59"),
            _pc_row(902, due="2027-01-10 20:00"),
            _pc_row(903, status="ignored", due="2027-01-09 23:59"),
            _pc_row(904, status="pending", due="2027-01-11 12:00",
                    title="对照待办（演示）"))
        self.router = self._router()
        self.prim = WorkbenchPrimitives(self.router)

    def _call(self, name, args):
        handler = getattr(self.prim, name)
        payload = asyncio.run(handler(args))
        return json.loads(payload["content"][0]["text"])

    def test_tool_specs_register_pending_actions(self):
        specs = {spec["name"]: spec for spec in self.prim.tool_specs()}
        for name in ("ddl_confirm_pending", "ddl_ignore_pending"):
            self.assertIn(name, specs)
            self.assertEqual(specs[name]["write_tier"], "write")
            self.assertEqual(specs[name]["input_schema"]["required"], ["id"])
        self.assertIn("due", specs["ddl_confirm_pending"]
                      ["input_schema"]["properties"])

    def test_mcp_confirm_with_time_change_and_undo(self):
        data = self._call("ddl_confirm_pending",
                          {"id": 901, "due": "2027-01-15 12:00"})
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["item"]["status"], "pending")
        self.assertEqual(data["item"]["due"], "2027-01-15 12:00")
        self.assertTrue(data["undo_id"])
        fields = {change["field"] for change in data["changes"]}
        self.assertIn("status", fields)
        self.assertIn("due", fields)
        undone = self._call("undo_last", {"undo_id": data["undo_id"]})
        self.assertTrue(undone["ok"], undone)
        row = self._row_by_id(901)
        self.assertEqual(row["status"], "pending_confirm")
        self.assertEqual(row["due"], "2027-01-09 23:59")

    def test_mcp_ignore_and_undo(self):
        data = self._call("ddl_ignore_pending", {"id": 902})
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["item"]["status"], "ignored")
        undone = self._call("undo_last", {})
        self.assertTrue(undone["ok"], undone)
        self.assertEqual(self._row_by_id(902)["status"], "pending_confirm")

    def test_mcp_error_states(self):
        bad_id = self._call("ddl_confirm_pending", {"id": "x"})
        self.assertFalse(bad_id["ok"])
        missing = self._call("ddl_ignore_pending", {"id": 99999})
        self.assertFalse(missing["ok"])
        wrong = self._call("ddl_confirm_pending", {"id": 904})
        self.assertFalse(wrong["ok"])
        self.assertIn("pending_confirm", wrong["error"])
        wrong2 = self._call("ddl_ignore_pending", {"id": 903})
        self.assertFalse(wrong2["ok"])

    def test_mcp_ddl_list_default_keeps_pending_confirm_hides_ignored(self):
        data = self._call("ddl_list", {})
        ids = [int(item["id"]) for item in data["items"]]
        self.assertIn(901, ids)
        self.assertIn(902, ids)
        self.assertNotIn(903, ids)
        filtered = self._call("ddl_list", {"status": "pending_confirm"})
        self.assertEqual(sorted(int(item["id"]) for item in filtered["items"]),
                         [901, 902])
        ignored = self._call("ddl_list", {"status": "ignored"})
        self.assertEqual([int(item["id"]) for item in ignored["items"]], [903])


class WebApiTests(_DemoCase):
    def setUp(self):
        super().setUp()
        self._append(
            _pc_row(901, due="2027-01-09 23:59"),
            _pc_row(902, due="2027-01-10 20:00",
                    title="另一条待核验（演示）"))

    def test_affairs_view_returns_inbox_and_count(self):
        payload = affairs_view.affairs_view(Workspace.open(self.wb), now=NOW)
        inbox_ids = [int(row["id"]) for row in payload["pending_confirm_ddls"]]
        self.assertEqual(sorted(inbox_ids), [901, 902])
        self.assertEqual(payload["pending_confirm_count"], 2)
        bucket_ids = [int(row["id"]) for rows in payload["ddls"].values()
                      for row in rows]
        self.assertNotIn(901, bucket_ids)
        self.assertNotIn(902, bucket_ids)
        pending_ids = [int(row["id"]) for row in payload["pending_ddls"]]
        self.assertNotIn(901, pending_ids)
        row = payload["pending_confirm_ddls"][0]
        self.assertIn("attachments", row)
        self.assertIn("is_exam", row)

    def test_affairs_view_empty_inbox(self):
        self._save_rows([row for row in self._rows()
                         if int(row.get("id") or 0) not in (901, 902)])
        payload = affairs_view.affairs_view(Workspace.open(self.wb), now=NOW)
        self.assertEqual(payload["pending_confirm_ddls"], [])
        self.assertEqual(payload["pending_confirm_count"], 0)

    def test_run_action_confirm_and_ignore(self):
        result = overview_view.run_action(
            Workspace.open(self.wb), "ddl.confirm_pending",
            {"id": 901, "due": "2027-01-18 09:00"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["item"]["status"], "pending")
        self.assertEqual(result["item"]["due"], "2027-01-18 09:00")
        self.assertTrue(result["backup"])
        result2 = overview_view.run_action(
            Workspace.open(self.wb), "ddl.ignore_pending", {"id": 902})
        self.assertTrue(result2["ok"])
        self.assertEqual(result2["item"]["status"], "ignored")
        payload = affairs_view.affairs_view(Workspace.open(self.wb), now=NOW)
        self.assertEqual(payload["pending_confirm_count"], 0)

    def test_run_action_wrong_status_and_bad_id(self):
        with self.assertRaises(WebError) as ctx:
            overview_view.run_action(
                Workspace.open(self.wb), "ddl.confirm_pending", {"id": 2})
        self.assertIn("pending_confirm", str(ctx.exception))
        with self.assertRaises(WebError):
            overview_view.run_action(
                Workspace.open(self.wb), "ddl.ignore_pending", {"id": "x"})
        with self.assertRaises(WebError):
            overview_view.run_action(
                Workspace.open(self.wb), "ddl.confirm_pending", {"id": 99999})


class FrontendInboxContractTests(unittest.TestCase):
    """按现有 node  harness 模式抽取 affairs.js 纯函数做渲染契约断言。"""

    @classmethod
    def setUpClass(cls):
        cls.affairs_js = (ROOT / "src" / "web" / "assets" / "app"
                          / "affairs.js").read_text(encoding="utf-8")
        cls.layout_css = (ROOT / "src" / "web" / "assets" / "styles"
                          / "layout.css").read_text(encoding="utf-8")

    def _render(self, items):
        start = self.affairs_js.index("function renderPendingConfirmInbox(")
        end = self.affairs_js.index("function renderAffairsList(", start)
        block = self.affairs_js[start:end]
        harness = r"""
const code = process.argv[1];
const items = JSON.parse(process.argv[2]);
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmtWhen = s => String(s || "");
const READ_ONLY = () => false;
const fn = new Function("esc", "fmtWhen", "READ_ONLY",
  code + "; return renderPendingConfirmInbox;")(esc, fmtWhen, READ_ONLY);
process.stdout.write(fn(items));
"""
        cp = subprocess.run(
            [NODE, "-e", harness, block, json.dumps(items, ensure_ascii=False)],
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return cp.stdout

    def test_inbox_hidden_when_no_pending_confirm(self):
        if not NODE:
            self.skipTest("node 不可用")
        self.assertEqual(self._render([]), "")
        self.assertEqual(self._render(
            [{"id": 1, "status": "pending", "title": "x"}]), "")

    def test_inbox_renders_rows_with_actions_and_source_time(self):
        if not NODE:
            self.skipTest("node 不可用")
        html = self._render([
            {"id": 901, "status": "pending_confirm", "title": "待核验作业（演示）",
             "course": "intro-cs", "published_at": "2027-01-08 20:00"},
            {"id": 902, "status": "pending_confirm", "title": "另一条（演示）",
             "course": "", "due": "2027-01-10 20:00"},
            {"id": 903, "status": "ignored", "title": "不应出现"},
        ])
        self.assertIn("待确认（2 条）", html)
        self.assertIn('class="ddl-inbox"', html)
        self.assertIn('data-ddl-pconfirm="901"', html)
        self.assertIn('data-ddl-pignore="901"', html)
        self.assertIn('data-ddl-pconfirm="902"', html)
        self.assertIn("待核验作业（演示）", html)
        self.assertIn("intro-cs", html)
        self.assertIn("2027-01-08 20:00", html)
        self.assertIn("未归属", html)
        self.assertNotIn("不应出现", html)
        self.assertNotIn('data-ddl-pconfirm="903"', html)

    def test_inbox_wiring_and_styles_present(self):
        self.assertIn('action("ddl.confirm_pending", {id: ddlId})',
                      self.affairs_js)
        self.assertIn('action("ddl.ignore_pending", {id: ddlId})',
                      self.affairs_js)
        self.assertIn("renderPendingConfirmInbox(inbox)", self.affairs_js)
        self.assertIn("data.pending_confirm_ddls", self.affairs_js)
        self.assertIn("renderPendingConfirmInbox", self.affairs_js.split(
            "export {")[1])
        self.assertIn(".ddl-inbox", self.layout_css)
        inbox_css = self.layout_css.split(".ddl-inbox{", 1)[1].split(
            "/* ---------- 抽屉")[0]
        for var in ("--amber", "--amber-bg", "--amber-line", "--ink",
                    "--muted", "--card"):
            self.assertIn("var(%s)" % var, inbox_css)


if __name__ == "__main__":
    unittest.main(verbosity=2)