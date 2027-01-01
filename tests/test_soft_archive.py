# -*- coding: utf-8 -*-
"""考完软归档（Soft Archive）：自动过期兜底、手动切换、重新激活与 MCP 接口契约。"""
from __future__ import annotations

import asyncio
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

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from plugins.study_pack import views as study_views  # noqa: E402
from src.common import course_archive  # noqa: E402
from src.common.exams import collect_exam_catalog  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.contracts.models import CourseBinding, DdlItem  # noqa: E402
from src.gateway import mcp_primitives  # noqa: E402
from src.gateway.router import CommandRouter  # noqa: E402
from src.planner import brief as planner_brief  # noqa: E402
from src.web import data as web_data  # noqa: E402
from src.web.views import overview as overview_view  # noqa: E402


class FakeLLM:
    def __init__(self):
        self.calls = []

    def complete(self, prompt, *, system=""):
        self.calls.append({"prompt": prompt, "system": system})
        return json.dumps({"action": "none", "args": {}, "reply": ""},
                          ensure_ascii=False)

    def complete_messages(self, messages, *, system=""):
        return self.complete("", system=system)


class SoftArchiveBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.ws = Workspace.open(self.wb)

    def _write_json(self, rel, payload):
        path = self.wb / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        save_json(path, payload)
        return path

    def _rows(self, path=None):
        return load_json(path or (self.wb / "ddls.json"))

    def _set_exam_date(self, slug, date_text):
        courses = load_json(self.wb / "courses.json")
        for row in courses["courses"]:
            if row["course_slug"] == slug:
                row["exam"] = {"date": date_text, "kind": "final"}
        save_json(self.wb / "courses.json", courses)
        meta_path = self.wb / "courses" / slug / "course_meta.json"
        meta = load_json(meta_path)
        meta["exam"] = {"date": date_text, "kind": "final"}
        save_json(meta_path, meta)

    def _add_exam_event(self, ddl_id, slug, course, due, start_at="",
                        status="pending", **extra):
        rows = self._rows()
        row = {"id": ddl_id, "course": course, "title": "期末考试",
               "due": due, "start_at": start_at, "status": status,
               "kind": "event", "time_precision": "exact",
               "source_label": "test", "semester": "2026-fall"}
        row.update(extra)
        rows.append(row)
        save_json(self.wb / "ddls.json", rows)
        return row

    def _router(self, now, study_enabled=True):
        router = CommandRouter(Workspace.open(self.wb), llm=FakeLLM(),
                               now_provider=lambda: now)
        if not router.study_enabled:
            # 演示工作区应自动启用 study_pack；若不满足则直接补状态，避免测试依赖环境。
            self._write_json("state/plugins.json", {
                "schema_version": "1.0", "updated_at": "",
                "auto_enabled": ["study_pack"],
                "plugins": {"study_pack": {"enabled": True, "source": "test"}},
                "meta": {}})
            router = CommandRouter(Workspace.open(self.wb), llm=FakeLLM(),
                                   now_provider=lambda: now)
        self.assertTrue(router.study_enabled)
        return router


class LegacyCompatibilityTests(SoftArchiveBase):
    def test_missing_new_fields_default_active(self):
        binding = CourseBinding.from_dict({
            "course_slug": "legacy-demo", "display_name": "Legacy Demo",
            "prefix": "LEG",
            "sources": [{"source_id": "s1", "kind": "lecture",
                         "layout": "flat_dir", "root": "upstream",
                         "enabled": True}],
            "exam": {"date": "2099-01-01"},
        })
        self.assertFalse(binding.archived)
        self.assertEqual(binding.archive_status, "")
        self.assertFalse(binding.review_active)
        self.assertFalse(binding.evergreen)
        self.assertEqual(binding.archived_at, "")
        payload = binding.to_dict()
        for key in ("archive_status", "review_active", "evergreen",
                    "archived_at", "archived_by"):
            self.assertIn(key, payload)

        item = DdlItem.from_dict({
            "id": 9, "course": "Legacy Demo", "title": "期末考试",
            "due": "2099-01-01 10:00", "status": "pending", "kind": "event",
        })
        item.validate()
        self.assertFalse(item.review_active)
        self.assertFalse(item.evergreen)
        self.assertEqual(item.archived_at, "")
        self.assertEqual(item.archive_mode, "")
        # 老数据缺 review_active/evergreen 仍正常解析为活跃。
        state = course_archive.ddl_archive_info(
            item.to_dict(), datetime(2027, 1, 1, 9, 0))
        self.assertFalse(state["archived"])
        self.assertEqual(state["state"], "active")


class AutoExpiryTests(SoftArchiveBase):
    def test_two_hour_grace_boundary_and_views(self):
        self._set_exam_date("calculus-1", "2027-02-10")
        self._set_exam_date("intro-cs", "2027-01-10")
        self._add_exam_event(90, "intro-cs", "Introduction to Computer Science (Demo)",
                             "2027-01-10 10:30", "2027-01-10 08:30")
        ws = Workspace.open(self.wb)
        before = datetime(2027, 1, 10, 12, 29)
        after = datetime(2027, 1, 10, 12, 31)

        states_before = course_archive.resolve_course_states(ws, now=before)
        self.assertEqual(states_before["intro-cs"]["state"], "active")
        states_after = course_archive.resolve_course_states(ws, now=after)
        self.assertEqual(states_after["intro-cs"]["state"], "expired")
        self.assertTrue(states_after["intro-cs"]["archived"])
        self.assertTrue(states_after["intro-cs"]["auto_archived"])
        self.assertEqual(states_after["intro-cs"]["archive_reason"], "exam_passed")

        active_rows = collect_exam_catalog(ws, now=after)
        self.assertEqual([row["slug"] for row in active_rows], ["calculus-1"])
        all_rows = {row["slug"]: row for row in collect_exam_catalog(
            ws, now=after, include_archived=True)}
        self.assertIn("intro-cs", all_rows)
        self.assertTrue(all_rows["intro-cs"]["archived"])
        self.assertEqual(all_rows["intro-cs"]["archive_state"], "expired")

        self.assertEqual(
            [row["slug"] for row in study_views.sprint_view(ws, now=after)["courses"]],
            ["calculus-1"])
        self.assertEqual(
            [row["slug"] for row in study_views.sprint_view(
                ws, now=after, include_archived=True)["courses"]],
            ["calculus-1", "intro-cs"])
        # 显式指定已过期/已归档课程时不受归档拦截。
        explicit = study_views.sprint_view(ws, course="intro-cs", now=after)
        self.assertEqual([row["slug"] for row in explicit["courses"]], ["intro-cs"])
        self.assertTrue(explicit["courses"][0]["archived"])
        board = study_views.board_view(ws, now=after)
        self.assertEqual([row["slug"] for row in board["courses"]], ["calculus-1"])
        self.assertFalse(any(row["course"] == "intro-cs" for row in board["bricks"]))
        board_all = study_views.board_view(ws, now=after, include_archived=True)
        self.assertEqual({row["slug"] for row in board_all["courses"]},
                         {"calculus-1", "intro-cs"})
        self.assertTrue(any(row["course"] == "intro-cs" for row in board_all["bricks"]))
        recall = study_views.recall_view(ws, now=after)
        self.assertFalse(any(row["course"] == "intro-cs" for row in recall["due"]))
        recall_all = study_views.recall_view(ws, now=after, include_archived=True)
        self.assertTrue(all(row["course_archived"] for row in recall_all["due"]
                            if row["course"] == "intro-cs"))
        widget = study_views.widget_exam_countdown(ws, now=after)
        self.assertEqual([row["title"] for row in widget["items"]],
                         ["Calculus I (Demo)"])
        self.assertEqual(widget["archived_count"], 1)

    def test_manual_flags_and_event_status_resolution(self):
        self._set_exam_date("calculus-1", "2027-02-10")
        self._set_exam_date("intro-cs", "2027-02-10")
        rows = load_json(self.wb / "courses.json")
        for row in rows["courses"]:
            if row["course_slug"] == "intro-cs":
                row["archive_status"] = "archived"
                row["archived"] = True
                row["archived_at"] = "2027-01-01 09:00"
                row["archived_by"] = "test"
        save_json(self.wb / "courses.json", rows)
        # 事件级 completed：全部考试事件均归档/完成 → 课程归档。
        self._add_exam_event(91, "calculus-1", "Calculus I (Demo)",
                             "2027-02-10 10:30", "2027-02-10 08:30",
                             status="completed", completed_at="2027-01-01 10:00",
                             completed_by="test")
        states = course_archive.resolve_course_states(
            Workspace.open(self.wb), now=datetime(2027, 1, 1, 12, 0))
        self.assertTrue(states["intro-cs"]["archived"])
        self.assertEqual(states["intro-cs"]["archive_reason"], "manual")
        self.assertTrue(states["calculus-1"]["archived"])
        # review_active 显式标记优先级最高，覆盖手动归档与自动过期。
        rows = load_json(self.wb / "courses.json")
        for row in rows["courses"]:
            if row["course_slug"] == "intro-cs":
                row["review_active"] = True
        save_json(self.wb / "courses.json", rows)
        states = course_archive.resolve_course_states(
            Workspace.open(self.wb), now=datetime(2030, 1, 1, 0, 0))
        self.assertFalse(states["intro-cs"]["archived"])
        self.assertEqual(states["intro-cs"]["state"], "active")
        self.assertEqual(states["intro-cs"]["archive_reason"], "reactivated")


class ManualToggleTests(SoftArchiveBase):
    def _archive_both(self, now):
        self._set_exam_date("calculus-1", "2027-02-10")
        self._set_exam_date("intro-cs", "2027-02-10")
        self._add_exam_event(90, "calculus-1", "Calculus I (Demo)",
                             "2027-02-10 10:30", "2027-02-10 08:30")
        self._add_exam_event(91, "intro-cs", "Introduction to Computer Science (Demo)",
                             "2027-02-10 10:30", "2027-02-10 08:30")
        ws = Workspace.open(self.wb)
        r1 = course_archive.set_course_archive(
            ws, "calculus-1", "complete", now=now, by="test")
        r2 = course_archive.set_course_archive(
            ws, "intro-cs", "archive", now=now, by="test")
        return r1, r2

    def test_manual_complete_backup_and_all_archived_graceful(self):
        now = datetime(2027, 1, 5, 9, 0)
        keep_file = self.wb / "courses" / "calculus-1" / "materials" / "keep.md"
        keep_file.parent.mkdir(parents=True, exist_ok=True)
        keep_file.write_text("keep", encoding="utf-8")
        r1, r2 = self._archive_both(now)
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["state"], "archived")
        self.assertTrue(r1["courses_backup"])
        self.assertTrue(r1["ddls_backup"])
        self.assertTrue(r2["ddls_backup"])
        backups = list((self.wb / "state" / "backups").glob("assistant_courses_*.json"))
        self.assertTrue(backups)
        ddl_backups = list((self.wb / "state" / "backups").glob("assistant_ddls_*.json"))
        self.assertTrue(ddl_backups)

        binding = Workspace.open(self.wb, include_archived=True).binding_any("calculus-1")
        self.assertTrue(binding.archived)
        self.assertEqual(binding.archive_status, "completed")
        self.assertFalse(binding.review_active)
        self.assertTrue(keep_file.is_file(), "归档不得删除任何历史资料")
        rows = {row["id"]: row for row in self._rows()}
        self.assertEqual(rows[90]["status"], "completed")
        self.assertEqual(rows[90]["archive_mode"], "manual")
        self.assertEqual(rows[91]["status"], "archived")
        self.assertNotEqual(rows[91]["status"], "deleted")

        ws = Workspace.open(self.wb)
        self.assertEqual(collect_exam_catalog(ws, now=now), [])
        archived_rows = collect_exam_catalog(ws, now=now, include_archived=True)
        self.assertEqual({row["slug"] for row in archived_rows},
                         {"calculus-1", "intro-cs"})
        self.assertTrue(all(row["archived"] for row in archived_rows))
        self.assertEqual(study_views.sprint_view(ws, now=now)["courses"], [])
        self.assertEqual(study_views.recall_view(ws, now=now)["due"], [])
        board = study_views.board_view(ws, now=now)
        self.assertEqual(board["courses"], [])
        self.assertEqual(board["bricks"], [])
        overview = overview_view.overview(ws, now=now)
        self.assertEqual(overview["exams"], [])
        self.assertEqual(overview["archived_exams_count"], 2)
        ext = study_views.overview_extension(ws, now=now)
        self.assertEqual(ext["totals"]["bricks"], 0)
        self.assertEqual(len(ext["archived_courses"]), 2)
        widget = study_views.widget_exam_countdown(ws, now=now)
        self.assertTrue(widget["hidden"])
        self.assertIn("没有活跃的备考科目", widget["empty"])
        brief = planner_brief.build_brief(self.wb, now=now)
        text = Path(brief["paths"]["text"]).read_text(encoding="utf-8")
        self.assertIn("当前没有活跃的备考科目", text)
        self.assertEqual(brief["counts"]["courses"], 0)

    def test_evergreen_pin_and_reactivate_survives_expiry(self):
        now = datetime(2027, 1, 5, 9, 0)
        self._archive_both(now)
        ws = Workspace.open(self.wb)
        course_archive.set_course_archive(ws, "calculus-1", "evergreen",
                                          evergreen=True, now=now, by="test")
        board_all = study_views.board_view(
            Workspace.open(self.wb), now=now, include_archived=True)
        self.assertEqual(board_all["courses"][0]["slug"], "calculus-1")
        self.assertTrue(board_all["courses"][0]["evergreen"])
        self.assertTrue(board_all["courses"][0]["archived"])

        result = course_archive.set_course_archive(
            Workspace.open(self.wb), "calculus-1", "reactivate", now=now,
            by="test")
        self.assertEqual(result["state"], "active")
        self.assertTrue(result["review_active"])
        binding = Workspace.open(self.wb, include_archived=True).binding_any("calculus-1")
        self.assertFalse(binding.archived)
        self.assertEqual(binding.archive_status, "active")
        self.assertTrue(binding.review_active)
        rows = {row["id"]: row for row in self._rows()}
        self.assertEqual(rows[90]["status"], "pending")
        self.assertTrue(rows[90]["review_active"])

        far_future = datetime(2030, 6, 1, 9, 0)
        ws_future = Workspace.open(self.wb)
        states = course_archive.resolve_course_states(ws_future, now=far_future)
        self.assertFalse(states["calculus-1"]["archived"])
        self.assertEqual(states["calculus-1"]["archive_reason"], "reactivated")
        rows_future = collect_exam_catalog(ws_future, now=far_future)
        self.assertEqual([row["slug"] for row in rows_future], ["calculus-1"])
        self.assertTrue(rows_future[0]["review_active"])
        self.assertEqual(
            [row["slug"] for row in study_views.sprint_view(
                ws_future, now=far_future)["courses"]],
            ["calculus-1"])
        # 另一门仍归档，默认视图与考试清单均不再出现。
        self.assertEqual(
            {row["slug"] for row in collect_exam_catalog(
                ws_future, now=far_future, include_archived=True)},
            {"calculus-1", "intro-cs"})

    def test_web_action_and_gateway_actions(self):
        now = datetime(2027, 1, 5, 9, 0)
        self._set_exam_date("calculus-1", "2027-02-10")
        self._set_exam_date("intro-cs", "2027-02-10")
        self._add_exam_event(90, "calculus-1", "Calculus I (Demo)",
                             "2027-02-10 10:30", "2027-02-10 08:30")
        ws = Workspace.open(self.wb)
        res = web_data.run_action(ws, "course.complete",
                                  {"course": "calculus-1"})
        self.assertTrue(res["ok"])
        self.assertTrue(res["archived"])
        ws = Workspace.open(self.wb)
        res = web_data.run_action(ws, "course.reactivate",
                                  {"course": "calculus-1"})
        self.assertTrue(res["ok"])
        self.assertTrue(res["review_active"])
        res = web_data.run_action(ws, "course.evergreen",
                                  {"course": "calculus-1", "evergreen": True})
        self.assertTrue(res["evergreen"])
        # 网关动作（微信/助手 confirm 路径）同样生效。
        router = self._router(now)
        ok, message, result, _err = router._execute(
            "course_complete", {"course": "CALC"})
        self.assertTrue(ok, message)
        self.assertTrue(result["archived"])
        ws = Workspace.open(self.wb)
        ok, message, result, _err = router._execute(
            "course_reactivate", {"course": "calculus-1"})
        self.assertTrue(ok, message)
        self.assertTrue(result["review_active"])


class McpPrimitiveTests(SoftArchiveBase):
    def _build_primitives(self):
        self._set_exam_date("calculus-1", "2026-12-20")
        self._set_exam_date("intro-cs", "2027-01-15")
        # id 90: 未来考试（活跃）；id 91: 已过期（结束超 2h）；id 92: 已完成考试。
        self._add_exam_event(90, "intro-cs", "Introduction to Computer Science (Demo)",
                             "2027-01-15 10:30", "2027-01-15 08:30")
        self._add_exam_event(91, "calculus-1", "Calculus I (Demo)",
                             "2026-12-20 10:30", "2026-12-20 08:30")
        self._add_exam_event(92, "calculus-1", "Calculus I (Demo)",
                             "2026-12-19 10:30", "2026-12-19 08:30",
                             status="completed", completed_at="2026-12-19 11:00",
                             completed_by="test")
        now = datetime(2027, 1, 11, 12, 31)
        router = self._router(now)
        prim = mcp_primitives.WorkbenchPrimitives(router)
        prim.trace_ctx = {"turn_id": "turn-soft-archive", "entry": "test",
                          "user_query_preview": "测试", "route": "sdk",
                          "stage": "sdk", "started": __import__("time").monotonic()}
        prim.trace_sink = lambda record: None
        return router, prim

    @staticmethod
    def _parse(result):
        return json.loads(result["content"][0]["text"])

    def test_ddl_list_and_exam_list_include_archived(self):
        _router, prim = self._build_primitives()
        default = self._parse(asyncio.run(prim.ddl_list({})))
        ids = {row["id"] for row in default["items"]}
        self.assertIn(90, ids)
        self.assertIn(3, ids)   # 活跃课程的非考试历史 completed 待办仍可见
        self.assertNotIn(1, ids)    # 已自动过期归档科目的普通 DDL 默认也隐藏
        self.assertNotIn(91, ids)   # 自动过期考试默认隐藏
        self.assertNotIn(92, ids)   # 已完成考试默认隐藏
        self.assertFalse(default["include_archived"])

        full = self._parse(asyncio.run(prim.ddl_list({"include_archived": True})))
        full_ids = {row["id"] for row in full["items"]}
        self.assertTrue({90, 91, 92}.issubset(full_ids))
        self.assertTrue(full["include_archived"])

        exams = self._parse(asyncio.run(prim.exam_list({})))
        self.assertEqual([row["slug"] for row in exams["exams"]], ["intro-cs"])
        exams_all = self._parse(asyncio.run(prim.exam_list(
            {"include_archived": True})))
        self.assertEqual({row["slug"] for row in exams_all["exams"]},
                         {"intro-cs", "calculus-1"})
        self.assertEqual(exams_all["total"], 2)

    def test_ddl_update_archive_reactivate_and_undo(self):
        router, prim = self._build_primitives()
        # 1) 软归档（与 deleted 严格区分）
        res = self._parse(asyncio.run(prim.ddl_update({
            "id": 90, "fields": {"status": "archived"}})))
        self.assertTrue(res["ok"])
        self.assertEqual(res["item"]["status"], "archived")
        self.assertEqual(res["item"]["archive_mode"], "manual")
        rows = {row["id"]: row for row in self._rows()}
        self.assertEqual(rows[90]["status"], "archived")
        self.assertNotEqual(rows[90]["status"], "deleted")
        # 课程绑定镜像归档
        binding = Workspace.open(self.wb, include_archived=True).binding_any("intro-cs")
        self.assertTrue(binding.archived)
        self.assertEqual(binding.archive_status, "archived")
        # 默认列表不再返回，include_archived 可查
        listed = self._parse(asyncio.run(prim.ddl_list({})))
        self.assertNotIn(90, {row["id"] for row in listed["items"]})
        listed_all = self._parse(asyncio.run(prim.ddl_list({"include_archived": True})))
        self.assertIn(90, {row["id"] for row in listed_all["items"]})
        # 2) undo_last 恢复原状态（含课程镜像）
        undo = self._parse(asyncio.run(prim.undo_last({"undo_id": res["undo_id"]})))
        self.assertTrue(undo["ok"])
        rows = {row["id"]: row for row in self._rows()}
        self.assertEqual(rows[90]["status"], "pending")
        self.assertEqual(rows[90]["archive_mode"], "")
        binding = Workspace.open(self.wb, include_archived=True).binding_any("intro-cs")
        self.assertFalse(binding.archived)

        # 3) 已过期考试重新激活（review_active / force_active 别名）
        react = self._parse(asyncio.run(prim.ddl_update({
            "id": 91, "fields": {"force_active": True}})))
        self.assertTrue(react["ok"])
        self.assertTrue(react["item"]["review_active"])
        self.assertEqual(react["item"]["status"], "pending")
        listed = self._parse(asyncio.run(prim.ddl_list({})))
        self.assertIn(91, {row["id"] for row in listed["items"]})
        exams = self._parse(asyncio.run(prim.exam_list({})))
        self.assertIn("calculus-1", {row["slug"] for row in exams["exams"]})
        # 4) 撤销重新激活后恢复自动过期隐藏
        undo2 = self._parse(asyncio.run(prim.undo_last({"undo_id": react["undo_id"]})))
        self.assertTrue(undo2["ok"])
        listed = self._parse(asyncio.run(prim.ddl_list({})))
        self.assertNotIn(91, {row["id"] for row in listed["items"]})
        exams = self._parse(asyncio.run(prim.exam_list({})))
        self.assertNotIn("calculus-1", {row["slug"] for row in exams["exams"]})

        # 5) ddl_delete 仍使用 deleted 语义，不与 archived 混淆
        deleted = self._parse(asyncio.run(prim.ddl_delete({"id": 2})))
        self.assertTrue(deleted["ok"])
        rows = {row["id"]: row for row in self._rows()}
        self.assertEqual(rows[2]["status"], "deleted")
        self._parse(asyncio.run(prim.undo_last({"undo_id": deleted["undo_id"]})))
        self.assertEqual({row["id"]: row for row in self._rows()}[2]["status"],
                         "pending")

    def test_search_knowledge_keeps_archived_and_filters(self):
        _router, prim = self._build_primitives()
        ws = Workspace.open(self.wb)
        course_archive.set_course_archive(ws, "calculus-1", "complete",
                                          now=datetime(2027, 1, 11, 12, 31))
        ws = Workspace.open(self.wb)
        self.assertNotIn("calculus-1", [b.course_slug for b in ws.courses])
        res = self._parse(asyncio.run(prim.search_knowledge({
            "query": "夹逼定理"})))
        self.assertTrue(res["ok"])
        flat = [item for section in res["sections"] for item in section["items"]]
        self.assertTrue(any(item.get("course") == "calculus-1" for item in flat))
        self.assertTrue(any(item.get("course_archived") for item in flat))
        active = self._parse(asyncio.run(prim.search_knowledge({
            "query": "夹逼定理", "archive_status": "active"})))
        flat_active = [item for section in active["sections"]
                       for item in section["items"]]
        self.assertFalse(any(item.get("course") == "calculus-1"
                             for item in flat_active))
        archived = self._parse(asyncio.run(prim.search_knowledge({
            "query": "夹逼定理", "archive_status": "archived",
            "course": "calculus-1"})))
        flat_arch = [item for section in archived["sections"]
                     for item in section["items"]]
        self.assertTrue(flat_arch)
        self.assertTrue(all(item.get("course") == "calculus-1"
                            for item in flat_arch))

    def test_mcp_course_archive_tools(self):
        _router, prim = self._build_primitives()
        done = self._parse(asyncio.run(prim.course_complete({"course": "intro-cs"})))
        self.assertTrue(done["ok"], done.get("error"))
        self.assertIn("已标记", done["message"])
        listed = self._parse(asyncio.run(prim.ddl_list({})))
        self.assertNotIn(90, {row["id"] for row in listed["items"]})
        react = self._parse(asyncio.run(prim.course_reactivate({"course": "intro-cs"})))
        self.assertTrue(react["ok"], react.get("error"))
        self.assertTrue(react["result"]["review_active"])
        listed = self._parse(asyncio.run(prim.ddl_list({})))
        self.assertIn(90, {row["id"] for row in listed["items"]})
        ever = self._parse(asyncio.run(prim.course_evergreen({
            "course": "intro-cs", "evergreen": True})))
        self.assertTrue(ever["ok"], ever.get("error"))
        self.assertTrue(ever["result"]["evergreen"])

    def test_explicit_named_archived_course_mock_and_sprint(self):
        router, _prim = self._build_primitives()
        now = datetime(2027, 1, 11, 12, 31)
        ws = Workspace.open(self.wb)
        course_archive.set_course_archive(ws, "calculus-1", "complete", now=now)
        ws = Workspace.open(self.wb)
        self.assertNotIn("calculus-1", [b.course_slug for b in ws.courses])
        # 显式点名已归档课程：/mock 与 /sprint 不受归档拦截。
        ok, message, result, error = router._execute(
            "mock_paper", {"course": "calculus-1", "mode": "written",
                           "count": 1, "seed": 7})
        self.assertTrue(ok, message or error)
        self.assertEqual(result["course"], "calculus-1")
        handled = router.handle({"text": "/mock CALC 1", "session": "s-soft"})
        self.assertTrue(handled["ok"], handled.get("message"))
        sprint = study_views.sprint_view(ws, course="calculus-1", now=now,
                                         offset=0, limit=2)
        self.assertEqual([row["slug"] for row in sprint["courses"]],
                         ["calculus-1"])
        self.assertTrue(sprint["courses"][0]["archived"])


class UiContractTests(unittest.TestCase):
    def test_frontend_assets_and_versions(self):
        recall = (ROOT / "registry" / "bundles" / "study_pack" / "web"
                  / "recall.js").read_text(encoding="utf-8")
        board = (ROOT / "registry" / "bundles" / "study_pack" / "web"
                 / "board.js").read_text(encoding="utf-8")
        exam = (ROOT / "registry" / "bundles" / "study_pack" / "web"
                / "exam.js").read_text(encoding="utf-8")
        for token in ("sp-archive-toggle", "include_archived", "course.complete",
                      "course.reactivate", "course.evergreen", "重新激活复习",
                      "标记已考完", "常青参考", "沿用主课归档", "inherited_from"):
            self.assertIn(token, recall, token)
        for token in ("sp-board-archive-toggle", "include_archived",
                      "course.complete", "course.reactivate", "沿用主课归档",
                      "inherited_from"):
            self.assertIn(token, board, token)
        self.assertIn("include_archived", exam)
        self.assertIn("沿用主课归档", exam)
        device = (ROOT / "registry" / "bundles" / "device_bridge"
                  / "plugin.py").read_text(encoding="utf-8")
        self.assertIn('folioforge-shell-v23', device)
        manifest = json.loads(
            (ROOT / "registry" / "bundles" / "study_pack" / "plugin.json")
            .read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], "2.3.0")


class NaturalArchiveGatewayTests(SoftArchiveBase):
    """对话网关自然语言/快捷操作归档、常青与撤销闭环（虚拟演示课程）。"""

    def setUp(self):
        super().setUp()
        self.now = datetime(2027, 1, 5, 9, 0)
        self._set_exam_date("calculus-1", "2027-02-10")
        self._set_exam_date("intro-cs", "2027-02-10")
        self._add_exam_event(90, "calculus-1", "Calculus I (Demo)",
                             "2027-02-10 10:30", "2027-02-10 08:30")

    def _binding(self, slug):
        return Workspace.open(self.wb, include_archived=True).binding_any(slug)

    def test_natural_archive_reactivate_evergreen_and_undo(self):
        router = self._router(self.now)
        proposed = router.handle({"text": "把 calculus-1 标记已考完"})
        self.assertTrue(proposed["ok"])
        self.assertIsNotNone(proposed["confirm"])
        self.assertFalse(self._binding("calculus-1").archived)
        confirmed = router.handle({"text": "确认"})
        self.assertTrue(confirmed["ok"])
        self.assertIn("已执行", confirmed["message"])
        self.assertIn("撤销", confirmed["message"])
        binding = self._binding("calculus-1")
        self.assertTrue(binding.archived)
        self.assertEqual(binding.archive_status, "completed")
        rows = {row["id"]: row for row in self._rows()}
        self.assertEqual(rows[90]["status"], "completed")
        # 撤销同时恢复 courses.json 与 ddls.json 快照。
        undone = router.handle({"text": "撤销刚才的操作"})
        self.assertTrue(undone["ok"])
        self.assertIn("已撤销", undone["message"])
        self.assertFalse(self._binding("calculus-1").archived)
        rows = {row["id"]: row for row in self._rows()}
        self.assertEqual(rows[90]["status"], "pending")

        # 重新激活：需要先归档，再走自然语言确认。
        self.assertTrue(router.handle({"text": "/archive intro-cs"})["ok"])
        self.assertTrue(self._binding("intro-cs").archived)
        proposed = router.handle({"text": "重新激活 intro-cs 复习"})
        self.assertIsNotNone(proposed["confirm"])
        self.assertTrue(router.handle({"text": "确认"})["ok"])
        binding = self._binding("intro-cs")
        self.assertFalse(binding.archived)
        self.assertTrue(binding.review_active)

        # 常青：自然语言设置，再取消。
        proposed = router.handle({"text": "把 calculus-1 设为常青"})
        self.assertIsNotNone(proposed["confirm"])
        self.assertTrue(router.handle({"text": "确认"})["ok"])
        self.assertTrue(self._binding("calculus-1").evergreen)
        proposed = router.handle({"text": "取消 calculus-1 常青"})
        self.assertIsNotNone(proposed["confirm"])
        self.assertTrue(router.handle({"text": "确认"})["ok"])
        self.assertFalse(self._binding("calculus-1").evergreen)

    def test_slash_shortcuts_and_prompt_contract(self):
        from src.gateway.router_parts.constants import NL_SYSTEM
        for token in ("course_complete", "course_reactivate",
                      "course_evergreen", "undo_last"):
            self.assertIn(token, NL_SYSTEM)
        router = self._router(self.now)
        self.assertEqual(router._archive_nl_intent("归档 calculus-1")["action"], "complete")
        self.assertEqual(router._archive_nl_intent("把 calculus-1 归档")["action"], "complete")
        archived = router.handle({"text": "/archive calculus-1"})
        self.assertTrue(archived["ok"], archived.get("message"))
        self.assertTrue(self._binding("calculus-1").archived)
        reactivated = router.handle({"text": "/reactivate calculus-1"})
        self.assertTrue(reactivated["ok"], reactivated.get("message"))
        binding = self._binding("calculus-1")
        self.assertFalse(binding.archived)
        self.assertTrue(binding.review_active)
        evergreen = router.handle({"text": "/evergreen calculus-1 on"})
        self.assertTrue(evergreen["ok"], evergreen.get("message"))
        self.assertTrue(self._binding("calculus-1").evergreen)
        off = router.handle({"text": "/evergreen calculus-1 off"})
        self.assertTrue(off["ok"], off.get("message"))
        self.assertFalse(self._binding("calculus-1").evergreen)
        # 未识别课程时不拦截、不进入归档确认、不写盘。
        unknown = router.handle({"text": "把不存在的课程标记已考完"})
        self.assertIsNone(unknown.get("confirm"))
        self.assertIsNone(router._archive_nl_intent("把不存在的课程标记已考完"))


class ParentInheritanceTests(unittest.TestCase):
    """附属课 parent_course 跟随主课联动归档（通用虚拟课名，不含真实数据）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.now = datetime(2027, 1, 20, 9, 0)
        courses = load_json(self.wb / "courses.json")
        base_source = {
            "source_id": "lecture", "kind": "lecture", "layout": "flat_dir",
            "root": "../demo_upstream/core_output", "prefix": "",
            "file_glob": "*.md", "enabled": True,
        }

        def binding(slug, name, exam_date="", parent=None, **extra):
            row = {
                "schema_version": "1.0", "course_slug": slug,
                "display_name": name, "domain": "math", "prefix": "",
                "semester": "2026-fall", "category": "study",
                "sources": [dict(base_source)], "textbook": {},
                "exam": {"date": exam_date, "kind": "final"} if exam_date else {},
            }
            if parent is not None:
                row["parent_course"] = parent
            row.update(extra)
            return row

        courses["courses"].extend([
            binding("math-101", "Math 101 Demo", exam_date="2027-01-10"),
            binding("math-101-recitation", "Math 101 Recitation Demo",
                    parent="math-101"),
            binding("math-101-lab", "Math 101 Lab Demo", parent="math-101"),
            binding("math-102", "Math 102 Demo", exam_date="2027-02-20"),
            binding("math-102-recitation", "Math 102 Recitation Demo",
                    parent="math-102"),
            binding("math-102-lab", "Math 102 Lab Demo", parent="math-102",
                    archived=True, archive_status="archived"),
            binding("cycle-a", "Cycle A Demo", parent="cycle-b"),
            binding("cycle-b", "Cycle B Demo", parent="cycle-a"),
            binding("orphan-1", "Orphan One Demo", parent="missing-parent"),
        ])
        save_json(self.wb / "courses.json", courses)

    def _states(self, now=None):
        return course_archive.resolve_course_states(
            Workspace.open(self.wb), now=now or self.now)

    def test_parent_expired_linkage_and_overview_spaces(self):
        states = self._states()
        child = states["math-101-recitation"]
        self.assertTrue(child["archived"])
        self.assertEqual(child["state"], "archived")
        self.assertEqual(child["archive_reason"], "inherited")
        self.assertEqual(child["inherited_from"], "math-101")
        self.assertTrue(child["auto_archived"])
        # 主课恢复活跃（日期改到未来）→ 未单独手动归档的附属课随之恢复。
        courses = load_json(self.wb / "courses.json")
        for row in courses["courses"]:
            if row["course_slug"] == "math-101":
                row["exam"]["date"] = "2099-01-01"
        save_json(self.wb / "courses.json", courses)
        states = self._states()
        self.assertEqual(states["math-101"]["state"], "active")
        self.assertFalse(states["math-101-recitation"]["archived"])
        self.assertEqual(states["math-101-recitation"]["inherited_from"], "")
        # 活动课程自身的附属课保持活跃
        self.assertFalse(states["math-102-recitation"]["archived"])
        self.assertEqual(states["math-102-recitation"]["state"], "active")

    def test_manual_parent_archive_follow_and_manual_child_persists(self):
        # 把主课日期改到未来，只验证手动归档/重新激活链路
        courses = load_json(self.wb / "courses.json")
        for row in courses["courses"]:
            if row["course_slug"] in ("math-101", "math-102"):
                row["exam"]["date"] = "2099-01-01"
        save_json(self.wb / "courses.json", courses)
        course_archive.set_course_archive(
            Workspace.open(self.wb), "math-102", "archive", now=self.now)
        states = self._states()
        self.assertTrue(states["math-102"]["archived"])
        self.assertTrue(states["math-102-recitation"]["archived"])
        self.assertEqual(states["math-102-recitation"]["inherited_from"], "math-102")
        # 附属课自身手动归档优先：主课活跃时仍保持归档且不算继承。
        self.assertEqual(states["math-102-lab"]["archive_reason"], "manual")
        self.assertEqual(states["math-102-lab"]["inherited_from"], "")
        self.assertTrue(states["math-102-lab"]["archived"])
        # 主课重新激活 → 未手动归档的附属课跟随恢复。
        course_archive.set_course_archive(
            Workspace.open(self.wb), "math-102", "reactivate", now=self.now)
        states = self._states()
        self.assertFalse(states["math-102"]["archived"])
        self.assertFalse(states["math-102-recitation"]["archived"])
        self.assertTrue(states["math-102-lab"]["archived"])
        self.assertEqual(states["math-102-lab"]["archive_reason"], "manual")

    def test_child_review_active_overrides_archived_parent(self):
        courses = load_json(self.wb / "courses.json")
        for row in courses["courses"]:
            if row["course_slug"] == "math-101-recitation":
                row["review_active"] = True
        save_json(self.wb / "courses.json", courses)
        states = self._states()
        self.assertTrue(states["math-101"]["archived"])
        child = states["math-101-recitation"]
        self.assertFalse(child["archived"])
        self.assertEqual(child["state"], "active")
        self.assertEqual(child["archive_reason"], "reactivated")
        self.assertEqual(child["inherited_from"], "")

    def test_cycle_and_missing_parent_degrade_safely(self):
        states = self._states()
        for slug in ("cycle-a", "cycle-b", "orphan-1"):
            self.assertIn(slug, states)
            self.assertFalse(states[slug]["archived"])
            self.assertEqual(states[slug]["state"], "active")
            self.assertEqual(states[slug]["inherited_from"], "")

    def test_overview_spaces_expose_inherited_state(self):
        ws = Workspace.open(self.wb)
        payload = web_data.overview(ws, None, now=self.now)
        rows = {row["slug"]: row for row in payload["spaces"]}
        child = rows["math-101-recitation"]
        self.assertTrue(child["archived"])
        self.assertEqual(child["archive_state"], "archived")
        self.assertEqual(child["inherited_from"], "math-101")
        active_child = rows["math-102-recitation"]
        self.assertFalse(active_child["archived"])
        self.assertEqual(active_child["archive_state"], "active")
        self.assertEqual(active_child["parent_course"], "math-102")

    def test_binding_parent_course_roundtrip_and_legacy_default(self):
        legacy = CourseBinding.from_dict({
            "course_slug": "legacy-child", "display_name": "Legacy Child",
            "sources": [{"source_id": "s1", "kind": "lecture",
                         "layout": "flat_dir", "root": "up", "enabled": True}],
        })
        self.assertIsNone(legacy.parent_course)
        self.assertIsNone(legacy.to_dict()["parent_course"])
        linked = CourseBinding.from_dict({
            "course_slug": "child-demo", "display_name": "Child Demo",
            "parent_course": " math-101 ",
            "sources": [{"source_id": "s1", "kind": "lecture",
                         "layout": "flat_dir", "root": "up", "enabled": True}],
        })
        self.assertEqual(linked.parent_course, "math-101")
        self.assertEqual(linked.to_dict()["parent_course"], "math-101")
        again = CourseBinding.from_dict(linked.to_dict())
        self.assertEqual(again.parent_course, "math-101")


if __name__ == "__main__":
    unittest.main(verbosity=2)
