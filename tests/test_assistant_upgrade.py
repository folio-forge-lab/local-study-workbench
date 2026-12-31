# -*- coding: utf-8 -*-
"""Phase 1/2 助手升级回归：按 #id 直查、考场解析、L1/L2 分级、记忆与 tool trace。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.gateway import assistant_state, exam_room, tool_trace  # noqa: E402
from src.gateway.router import CommandRouter  # noqa: E402
from src.planner.ddl import add_ddl  # noqa: E402
from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()

EXAM_NOTE = (
    "各位同学，期末考试将于12月31日(周四)上午8:30-10:30进行，请按时参加考试。\n"
    "考场按学号分配如下：\n"
    "学号小于等于9001575的同学在二教306教室考试。\n"
    "学号大于9001575的同学在二教301教室考试。\n"
    "来源：教学网"
)
SID_LOW = "9001574"
SID_EDGE = "9001575"
SID_HIGH = "9001576"


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, prompt: str, *, system: str = "") -> str:
        return self.complete_messages([{"role": "user", "content": prompt}],
                                      system=system)

    def complete_messages(self, messages, *, system: str = "") -> str:
        self.calls.append({"messages": list(messages), "system": system})
        if not self.replies:
            return json.dumps({"mode": "chat", "reply": "默认回复"},
                              ensure_ascii=False)
        reply = self.replies.pop(0)
        if isinstance(reply, dict):
            return json.dumps(reply, ensure_ascii=False)
        return str(reply)


class BaseFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.exam_id = add_ddl(
            self.wb / "ddls.json", course="示例数学A（一）",
            title="期末考试信息通知", start_at="2026-12-31 08:30",
            due="2026-12-31 10:30", kind="event", time_precision="exact",
            source_label="info_feed", note=EXAM_NOTE, semester="2026-fall")["id"]
        items = load_json(self.wb / "ddls.json")
        noise = dict(items[0])
        noise.update({
            "id": self.exam_id + 1, "course": "示例数学 A（一）",
            "title": "旧噪音（已丢弃）", "due": "2026-12-22",
            "start_at": "", "status": "dropped", "kind": "",
            "time_precision": "date_only", "note": "噪音", "summary": "噪音",
            "location": "", "place": "", "semester": "2026-fall"})
        items.append(noise)
        self.dropped_id = noise["id"]
        save_json(self.wb / "ddls.json", items)

    def _router(self, replies, now=None, **llm_extra):
        config = {"enabled": True, "mode": "cli",
                  "cli": {"command": [sys.executable, "-c", "print('x')"]}}
        config.update(llm_extra)
        payload = load_json(self.wb / "workspace.json")
        payload["llm"] = config
        save_json(self.wb / "workspace.json", payload)
        llm = FakeLLM(replies)
        router = CommandRouter(Workspace.open(self.wb), llm=llm,
                               now_provider=(lambda: now) if now else None)
        return router, llm

    def _item(self, ddl_id):
        rows = load_json(self.wb / "ddls.json")
        return next(row for row in rows if int(row.get("id") or 0) == ddl_id)


class DdlLookupTests(BaseFixture):
    def test_exact_id_lookup_and_course_normalization(self):
        # 固定在考试结束前，验证未过期考试在默认列表中可见。
        router, _llm = self._router([], now=datetime(2026, 12, 31, 9, 0))
        ok, _msg, result, _err = router._execute("ddl_get",
                                                 {"id": self.exam_id})
        self.assertTrue(ok)
        self.assertEqual(result["id"], self.exam_id)
        self.assertEqual(result["location"], "")
        self.assertIn("学号小于等于", result["source_excerpt"])
        self.assertEqual(result["end_at"], "2026-12-31 10:30")
        # 课程名去空白/全角半角括号/大小写归一：#65 与带空格变体同属一门课
        for course in ("示例数学 A（一）", "示例数学A(一)", "示例数学 A(一)"):
            ok, _msg, listed, _err = router._execute(
                "ddl_list", {"bucket": "all", "course": course})
            self.assertTrue(ok)
            ids = [row["id"] for row in listed["items"]]
            self.assertIn(self.exam_id, ids, course)
            self.assertNotIn(self.dropped_id, ids, course)
        # 默认列表不返回 dropped；显式 status=all / dropped 才可见
        ok, _msg, default_all, _err = router._execute(
            "ddl_list", {"bucket": "all"})
        self.assertTrue(ok)
        self.assertNotIn(self.dropped_id,
                         [row["id"] for row in default_all["items"]])
        ok, _msg, with_dropped, _err = router._execute(
            "ddl_list", {"status": "all"})
        self.assertTrue(ok)
        self.assertIn(self.dropped_id,
                      [row["id"] for row in with_dropped["items"]])
        ok, _msg, only_dropped, _err = router._execute(
            "ddl_list", {"status": "dropped"})
        self.assertTrue(ok)
        self.assertEqual([row["id"] for row in only_dropped["items"]],
                         [self.dropped_id])
        # 纯 #id 查询走确定性快路径，不调用模型
        resp = router.handle({"text": "#%d" % self.exam_id, "session": "f"})
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["result"]["mode"], "fast_path")
        self.assertEqual(resp["result"]["id"], self.exam_id)
        self.assertEqual(len(router.llm.calls), 0)

    def test_exam_list_returns_location_and_excerpt_fields(self):
        router, _llm = self._router([], now=datetime(2026, 12, 31, 9, 0))
        ok, _msg, result, _err = router._execute(
            "ddl_list", {"kind": "exam", "status": "pending"})
        self.assertTrue(ok)
        ids = [row["id"] for row in result["items"]]
        self.assertIn(self.exam_id, ids)
        self.assertNotIn(self.dropped_id, ids)


class ExamRoomTests(BaseFixture):
    def test_threshold_boundaries_and_no_guess(self):
        result = exam_room.resolve_exam_room(self.wb, self.exam_id,
                                             student_id=SID_LOW)
        self.assertEqual((result["status"], result["location"]),
                         ("resolved", "二教306"))
        self.assertEqual(result["confidence"], "high")
        result = exam_room.resolve_exam_room(self.wb, self.exam_id,
                                             student_id=SID_EDGE)
        self.assertEqual(result["location"], "二教306")
        result = exam_room.resolve_exam_room(self.wb, self.exam_id,
                                             student_id=SID_HIGH)
        self.assertEqual(result["location"], "二教301")
        self.assertNotIn(SID_HIGH, json.dumps(result, ensure_ascii=False))
        # 未配置 student_id：明确返回状态、不猜
        env = {k: v for k, v in os.environ.items()
        if k not in ("STUDY_STUDENT_ID",)}
        with patch.dict(os.environ, env, clear=True):
            missing = exam_room.resolve_exam_room(self.wb, self.exam_id)
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["status"], "no_student_id")
        self.assertEqual(missing["location"], "")
        # 规则歧义：多个规则命中不同考场
        ambiguous = exam_room.resolve_exam_room_from_text(
            "学号小于等于9001575的同学在二教306。"
            "学号大于等于9001570的同学在二教302。",
            student_id=SID_LOW)
        self.assertEqual(ambiguous["status"], "ambiguous")
        self.assertEqual(ambiguous["location"], "")
        # 工具层返回
        router, _llm = self._router([])
        with patch.dict(os.environ, {"STUDY_STUDENT_ID": SID_HIGH}):
            ok, _msg, tool_result, _err = router._execute(
                "resolve_exam_room", {"ddl_id": self.exam_id})
        self.assertTrue(ok)
        self.assertEqual(tool_result["location"], "二教301")

    def test_range_and_default_rule(self):
        text = ("学号9001001-9002000在A101教室，"
                "学号9002001~9003000在B202教室，其余同学在C303教室。")
        cases = {
            "9000000": "C303",
            "9001001": "A101",
            "9002000": "A101",
            "9002001": "B202",
            "9003000": "B202",
            "9003001": "C303",
        }
        for sid, room in cases.items():
            self.assertEqual(
                exam_room.resolve_exam_room_from_text(
                    text, student_id=sid)["location"], room, sid)


class WriteTierTests(BaseFixture):
    def test_l1_title_and_location_auto_write_with_undo(self):
        router, _llm = self._router([
            {"mode": "tool", "tool": "ddl_get", "args": {"id": self.exam_id}},
            {"mode": "tool", "tool": "ddl_update",
             "args": {"id": self.exam_id, "title": "期末考试"}},
        ])
        resp = router.handle({"text": "把 #%d 标题精简一下" % self.exam_id,
                              "session": "l1"})
        self.assertIsNone(resp.get("confirm"))
        self.assertEqual(resp["result"]["write_tier"], "L1_auto")
        self.assertIn("已执行：", resp["message"])
        self.assertIn("标题：期末考试信息通知 → 期末考试", resp["message"])
        self.assertIn("撤回", resp["message"])
        self.assertTrue(resp["result"]["undo_id"])
        self.assertEqual(self._item(self.exam_id)["title"], "期末考试")
        undone = router.handle({"text": "撤回", "session": "l1"})
        self.assertTrue(undone["ok"])
        self.assertIn("已撤回", undone["message"])
        self.assertEqual(self._item(self.exam_id)["title"],
                         "期末考试信息通知")
        # 地点：由 resolve_exam_room high 置信度驱动 L1 回填
        router2, _llm2 = self._router([
            {"mode": "tool", "tool": "resolve_exam_room",
             "args": {"ddl_id": self.exam_id}},
            {"mode": "tool", "tool": "ddl_update",
             "args": {"id": self.exam_id, "location": "二教301"}},
        ])
        with patch.dict(os.environ, {"STUDY_STUDENT_ID": SID_HIGH}):
            resp2 = router2.handle({"text": "按学号把地点填上", "session": "l1"})
        self.assertIsNone(resp2.get("confirm"))
        self.assertEqual(resp2["result"]["write_tier"], "L1_auto")
        self.assertIn("地点：(空) → 二教301", resp2["message"])
        self.assertEqual(self._item(self.exam_id)["location"], "二教301")
        router3, _llm3 = self._router([])
        undone2 = router3.handle({"text": "undo", "session": "l1"})
        self.assertIn("已撤回", undone2["message"])
        self.assertEqual(self._item(self.exam_id)["location"], "")

    def test_l2_confirm_diff_cancel_and_expiry(self):
        router, _llm = self._router([
            {"mode": "confirm", "tool": "ddl_update",
             "args": {"id": self.exam_id, "status": "dropped"},
             "summary": "标记丢弃"},
        ])
        proposed = router.handle({"text": "把这条标记为丢弃", "session": "l2"})
        self.assertIsNotNone(proposed["confirm"])
        self.assertIn("状态：pending → dropped", proposed["confirm"]["summary"])
        cancelled = router.handle({"text": "取消", "session": "l2"})
        self.assertIn("已取消", cancelled["message"])
        self.assertEqual(self._item(self.exam_id)["status"], "pending")
        # 低置信度/未验证地点写入必须 L2 确认
        router2, _llm2 = self._router([
            {"mode": "tool", "tool": "ddl_update",
             "args": {"id": self.exam_id, "location": "二教999"}},
        ])
        proposed2 = router2.handle({"text": "随便填个地点", "session": "l2b"})
        self.assertIsNotNone(proposed2["confirm"])
        self.assertEqual(self._item(self.exam_id)["location"], "")
        # 修改起止时间 / 删除 / 批量均为 L2
        for idx, args in enumerate((
                {"id": self.exam_id, "due": "2026-12-31 11:00"},
                {"id": self.exam_id, "title": "改", "course": "示例数学A（一）"},
                {"ids": [self.exam_id], "title": "批量"})):
            self.assertEqual(
                router.classify_write_tier("ddl_update", args, user_text=""),
                "L2_confirm", (idx, args))
        self.assertEqual(router.classify_write_tier(
            "ddl_delete", {"id": self.exam_id}), "L2_confirm")
        self.assertEqual(router.classify_write_tier(
            "ddl_complete", {"id": self.exam_id}), "L2_confirm")
        # 超时：确认窗口 60 秒过期后不落库
        clock = {"now": router.now_provider()}
        router3 = CommandRouter(Workspace.open(self.wb), llm=FakeLLM([
            {"mode": "confirm", "tool": "ddl_update",
             "args": {"id": self.exam_id, "status": "dropped"},
             "summary": "标记丢弃"}]),
            now_provider=lambda: clock["now"])
        self.assertIsNotNone(router3.handle(
            {"text": "丢弃", "session": "l2c"}).get("confirm"))
        clock["now"] = clock["now"] + timedelta(seconds=61)
        expired = router3.handle({"text": "确认", "session": "l2c"})
        self.assertIn("过期", expired["message"] or "当前没有待确认操作（可能已过期）")
        self.assertEqual(self._item(self.exam_id)["status"], "pending")

    def test_claimed_write_guard_and_multiturn_flow(self):
        # 未调写工具却声称已精简：必须拦截为如实回执
        router, _llm = self._router([
            {"mode": "tool", "tool": "ddl_get", "args": {"id": self.exam_id}},
            {"mode": "chat", "reply": "已帮你精简好了，改好了。"}])
        resp = router.handle({"text": "我让你改的那个改好了吗",
                              "session": "claim"})
        self.assertIn("还没有真正执行修改", resp["message"])
        self.assertTrue(resp["result"].get("claimed_without_tool"))
        self.assertEqual(self._item(self.exam_id)["title"], "期末考试信息通知")
        # 多轮指代：简化标题 → 按学号填地点 → 撤回
        llm = FakeLLM([
            {"mode": "tool", "tool": "ddl_get", "args": {"id": self.exam_id}},
            {"mode": "tool", "tool": "ddl_update",
             "args": {"id": self.exam_id, "title": "期末考试"}},
            {"mode": "tool", "tool": "resolve_exam_room",
             "args": {"ddl_id": self.exam_id}},
            {"mode": "tool", "tool": "ddl_update",
             "args": {"id": self.exam_id, "location": "二教301"}},
        ])
        config = {"enabled": True, "mode": "cli",
                  "cli": {"command": [sys.executable, "-c", "print('x')"]}}
        payload = load_json(self.wb / "workspace.json")
        payload["llm"] = config
        save_json(self.wb / "workspace.json", payload)
        router2 = CommandRouter(Workspace.open(self.wb), llm=llm)
        with patch.dict(os.environ, {"STUDY_STUDENT_ID": SID_HIGH}):
            first = router2.handle({
                "text": "这个标题精简一下", "session": "mt",
                "ui_context": {"tab": "affairs", "view": "list",
                               "filters": {"status": "pending",
                                           "kind": "exam"},
                               "selected_ddl_id": self.exam_id,
                               "visible_ddl_ids": [self.exam_id]}})
            self.assertEqual(first["result"]["write_tier"], "L1_auto")
            self.assertIn('"selected_ddl_id": %d' % self.exam_id,
                          llm.calls[0]["system"])
            second = router2.handle({"text": "根据学号把地点填上",
                                     "session": "mt",
                                     "ui_context": {"selected_ddl_id":
                                                    self.exam_id}})
            self.assertEqual(second["result"]["write_tier"], "L1_auto")
        self.assertEqual(self._item(self.exam_id)["title"], "期末考试")
        self.assertEqual(self._item(self.exam_id)["location"], "二教301")
        entities = router2.agent.store.active_entities("mt")
        self.assertEqual(entities["last_ddl_id"], self.exam_id)
        self.assertTrue(router2.agent.store.tool_log("mt"))
        third = router2.handle({"text": "撤回", "session": "mt"})
        self.assertIn("已撤回", third["message"])
        self.assertEqual(self._item(self.exam_id)["location"], "")
        self.assertEqual(self._item(self.exam_id)["title"], "期末考试")
        fourth = router2.handle({"text": "撤回", "session": "mt"})
        self.assertIn("已撤回", fourth["message"])
        self.assertEqual(self._item(self.exam_id)["title"],
                         "期末考试信息通知")

    def test_student_room_fast_path_idempotent_no_llm(self):
        router, llm = self._router([])
        cmd = "按学号填 #%d 的考场" % self.exam_id
        env = {"STUDY_STUDENT_ID": SID_HIGH}
        with patch.dict(os.environ, env):
            first = router.handle({"text": cmd, "session": "room"})
            second = router.handle({"text": cmd, "session": "room"})
        self.assertEqual(len(llm.calls), 0)
        self.assertIsNone(first.get("confirm"))
        self.assertTrue(first["ok"])
        self.assertEqual(first["result"]["write_tier"], "L1_auto")
        self.assertTrue(first["result"]["undo_id"])
        self.assertIn("已执行：", first["message"])
        self.assertIn("地点：(空) → 二教301", first["message"])
        self.assertIn("撤回", first["message"])
        self.assertEqual(self._item(self.exam_id)["location"], "二教301")
        # 第二次完全相同请求：幂等提示、不写盘、不调用 LLM
        self.assertTrue(second["ok"])
        self.assertTrue(second["result"].get("noop"))
        self.assertTrue(second["result"].get("no_change"))
        self.assertIn("DDL #%d 地点已为 二教301（已按学号规则核对），无需修改"
                      % self.exam_id, second["message"])
        self.assertIsNone(second.get("confirm"))
        self.assertEqual(self._item(self.exam_id)["location"], "二教301")
        self.assertEqual(
            assistant_state.peek_l1_undo(self.wb)["undo_id"],
            first["result"]["undo_id"])
        trace_rows = [json.loads(line) for line in (
            self.wb / "state" / "assistant_tool_trace.jsonl"
        ).read_text(encoding="utf-8").splitlines() if line.strip()]
        tools = [row["tool_name"] for row in trace_rows
                 if row.get("route") == "fast_path"]
        self.assertEqual(tools.count("ddl_get"), 2)
        self.assertEqual(tools.count("resolve_exam_room"), 2)
        self.assertEqual(tools.count("ddl_update"), 1)
        self.assertTrue(any(row.get("tool_name") == "ddl_update"
                            and row.get("write_tier") == "L1_auto"
                            and row.get("undo_id") == first["result"]["undo_id"]
                            and row.get("matched_ids") == [self.exam_id]
                            for row in trace_rows))
        # 未配置学号：如实返回解析状态，不改地点
        router.handle({"text": "撤回", "session": "room"})
        self.assertEqual(self._item(self.exam_id)["location"], "")
        with patch.dict(os.environ, {"STUDY_STUDENT_ID": ""}):
            missing = router.handle({"text": "按学号查 #%d 的考场" % self.exam_id,
                                     "session": "room_no_sid"})
        self.assertEqual(missing["result"].get("status"), "no_student_id")
        self.assertIn("未配置", missing["message"])
        self.assertEqual(self._item(self.exam_id)["location"], "")
        self.assertEqual(len(llm.calls), 0)
        # 关闭 L1 开关：走 L2 60 秒确认并带 diff
        payload = load_json(self.wb / "workspace.json")
        payload["llm"] = {
            "enabled": True, "mode": "cli",
            "allow_light_write_without_confirm": False,
            "cli": {"command": [sys.executable, "-c", "print('x')"]}}
        save_json(self.wb / "workspace.json", payload)
        router_l2 = CommandRouter(Workspace.open(self.wb), llm=FakeLLM([]))
        with patch.dict(os.environ, env):
            confirm = router_l2.handle({
                "text": "按学号填 #%d 的考场" % self.exam_id,
                "session": "room_l2"})
        self.assertIsNotNone(confirm.get("confirm"))
        self.assertEqual(confirm["result"]["write_tier"], "L2_confirm")
        self.assertIn("地点：(空) → 二教301",
                      confirm["confirm"]["summary"])
        self.assertEqual(self._item(self.exam_id)["location"], "")
        done = router_l2.handle({"text": "确认", "session": "room_l2"})
        self.assertIn("已执行：", done["message"])
        self.assertEqual(self._item(self.exam_id)["location"], "二教301")

    def test_false_tool_failure_guard_and_parse_debug(self):
        # 根因复现：ddl_get 成功后第二轮模型输出非 JSON 文本并谎称工具失败
        router, llm = self._router([
            {"mode": "tool", "tool": "ddl_get", "args": {"id": self.exam_id}},
            "我调用 resolve_exam_room 时失败了，因为当前没有连上这个工具，"
            "再走确认改写。",
        ])
        resp = router.handle({
            "text": "帮我核对下 #%d 的考场" % self.exam_id,
            "session": "g1", "debug_trace": True})
        system = llm.calls[0]["system"]
        self.assertIn("resolve_exam_room 是当前已挂载的可用只读工具", system)
        self.assertIn("必须真实调用", system)
        self.assertIn("严禁在回复里声称某工具", system)
        self.assertIn("没有收到任何工具错误记录", resp["message"])
        self.assertIn("工具当前可用", resp["message"])
        self.assertNotIn("没有连上这个工具", resp["message"])
        self.assertTrue(resp["result"].get("false_tool_failure_guard"))
        traces = resp.get("trace")
        rows = traces if isinstance(traces, list) else [traces]
        self.assertTrue(any(row and row.get("raw_mode") == "unparsed"
                            and row.get("step_parse_error")
                            and "resolve_exam_room" in row["step_parse_error"]
                            for row in rows))
        # 模型输出合法 JSON chat，但同样虚假声称工具失败 → 同样拦截
        router2, _llm2 = self._router([
            {"mode": "tool", "tool": "ddl_get", "args": {"id": self.exam_id}},
            {"mode": "chat",
             "reply": "我调用 resolve_exam_room 时失败了，当前没有连上这个工具。"},
        ])
        resp2 = router2.handle({
            "text": "帮我核对下 #%d 的考场" % self.exam_id,
            "session": "g2"})
        self.assertTrue(resp2["result"].get("false_tool_failure_guard"))
        self.assertIn("没有收到任何工具错误记录", resp2["message"])
        self.assertNotIn("没有连上这个工具", resp2["message"])
        self.assertEqual(self._item(self.exam_id)["location"], "")

    def test_memory_md_append_undo_and_trace_sanitized(self):
        llm = FakeLLM([
            {"mode": "tool", "tool": "memory_note_add",
             "args": {"text": "课程别名：示例数学 = 示例数学A（一）"}}])
        config = {"enabled": True, "mode": "cli",
                  "allow_light_write_without_confirm": True,
                  "cli": {"command": [sys.executable, "-c", "print('x')"]}}
        payload = load_json(self.wb / "workspace.json")
        payload["llm"] = config
        save_json(self.wb / "workspace.json", payload)
        router = CommandRouter(Workspace.open(self.wb), llm=llm)
        resp = router.handle({"text": "记住：课程别名：示例数学 = 示例数学A（一）",
                              "session": "mem"})
        self.assertEqual(resp["result"]["write_tier"], "L1_auto")
        md_path = self.wb / "state" / "assistant_memory.md"
        self.assertTrue(md_path.is_file())
        self.assertIn("示例数学", md_path.read_text(encoding="utf-8"))
        # 下次调用注入只读记忆
        router2, llm2 = self._router([
            {"mode": "chat", "reply": "好的"}])
        router2.handle({"text": "你好", "session": "mem2"})
        self.assertIn("assistant_memory.md", llm2.calls[-1]["system"])
        self.assertIn("示例数学", llm2.calls[-1]["system"])
        # 敏感内容拒绝写入
        with self.assertRaises(ValueError):
            assistant_state.append_assistant_memory_md(
                self.wb, "学号 " + SID_LOW + " 密码 abc")
        # 撤回追加
        undone = router.handle({"text": "撤回", "session": "mem"})
        self.assertIn("已撤回", undone["message"])
        self.assertNotIn("示例数学", md_path.read_text(encoding="utf-8"))
        # tool trace 脱敏且写入 JSONL
        router3, _llm3 = self._router([
            {"mode": "chat", "reply": "已修改，全部搞定"}])
        long_id = "9" * 10
        with patch.dict(os.environ, {"STUDY_STUDENT_ID": long_id}):
            router3.handle({
                "text": "按学号 " + long_id + " 改，token=sk-test-abcdefghijklmnopqrst",
                "session": "trace"})
        trace_path = self.wb / "state" / "assistant_tool_trace.jsonl"
        self.assertTrue(trace_path.is_file())
        raw = trace_path.read_text(encoding="utf-8")
        self.assertNotIn(long_id, raw)
        self.assertNotIn("sk-test-abcdefghijklmnopqrst", raw)
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        self.assertTrue(any(row.get("entry") == "web" and row.get("turn_id")
                            for row in rows))
        self.assertNotIn(long_id, tool_trace.sanitize_text(
            "学号 " + long_id + " token=abc"))
        self.assertEqual(tool_trace.sanitize_args(
            {"student_id": "1", "cookie": "x"})["cookie"], "[redacted]")


class FrontendMarkersTests(unittest.TestCase):
    def test_page_has_location_precision_filters_and_ui_context(self):
        for marker in (
                "ddlPrecisionHint", "时间待定", "结束待定", "d-precision-hint",
                'class="d-place"', 'id="ddl-edit-location"',
                "location: $(\"#ddl-edit-location\").value.trim()",
                '["pending","未完成"]', "仅任务 (task)", "仅日程·考试 (event)",
                "纯考试", "ddl-kind-filter", "ddlMatchesAffairsFilter",
                "collectUiContext", "selected_ddl_id", "visible_ddl_ids",
                "ui_context:collectUiContext()", "affairsFilter: ()=>"):
            self.assertIn(marker, PAGE, marker)
        self.assertNotIn('["pending","待办"]', PAGE)


class Batch2ChatTraceAndIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)

    def test_sanitize_text_and_public_trace_strip_paths_and_secrets(self) -> None:
        win_sample = "C:\\" + "Users" + "\\sampleuser\\private\\secret.txt"
        posix_sample = "/" + "home" + "/sampleuser/.env"
        tok_sample = "sk-test-" + ("a" * 24)
        sample = f"读取 {win_sample} 和 {posix_sample} token={tok_sample}"
        cleaned = tool_trace.sanitize_text(sample, limit=300)
        self.assertNotIn("sampleuser", cleaned)
        self.assertNotIn("secret.txt", cleaned)
        self.assertNotIn(tok_sample, cleaned)
        self.assertIn("[redacted-path]", cleaned)
        self.assertIn("[redacted]", cleaned)

        win_doc = "C:\\" + "Users" + "\\sampleuser\\docs\\plan.md"
        view = tool_trace.sanitize_traces([{
            "turn_id": "turn-1",
            "tool_name": "ddl_update",
            "result_count": 1,
            "write_tier": "L2_confirm",
            "status": "ok",
            "matched_ids": [12],
            "sanitized_args": {
                "path": win_doc,
                "api_key": "secret-xyz",
                "due": "2026-12-30 23:59",
            },
            "diff_summary": {"before": {"due": "2026-12-20"},
                             "after": {"due": "2026-12-30 23:59"},
                             "diff": ["截止 2026-12-20 -> 2026-12-30 23:59"]},
            "internal_secret": "should-not-appear",
        }])[0]
        self.assertNotIn("internal_secret", view)
        self.assertEqual(view["sanitized_args"]["api_key"], "[redacted]")
        self.assertNotIn("sampleuser", view["sanitized_args"]["path"])
        self.assertIn("diff_summary", view)
        self.assertEqual(view["diff_summary"]["after"]["due"], "2026-12-30 23:59")

    def test_slash_and_index_ref_ttl_stale_ambiguous_and_confirm_gate(self) -> None:
        from datetime import datetime, timedelta
        from src.common.workspace import Workspace
        from src.gateway.router import CommandRouter

        base_now = datetime(2026, 12, 16, 10, 0)
        now_holder = {"now": base_now}
        ws = Workspace.open(self.wb)
        router = CommandRouter(ws, now_provider=lambda: now_holder["now"])

        # 无 LLM 模式：/ddl list 产出带序号列表、绑定 list_message_id 与脱敏 traces
        res_list = router.handle({
            "text": "/ddl list pending", "session": "idx1",
            "request_id": "msg-list-a",
        })
        self.assertTrue(res_list["ok"])
        self.assertTrue(res_list.get("traces"))
        self.assertEqual(res_list["traces"][0]["tool_name"], "ddl_list")
        self.assertEqual(res_list["list_message_id"], "msg-list-a")
        first_id = int(res_list["index_map"]["1"])
        self.assertIn("[1]", res_list["message"])

        # 若携旧消息 ID 刷新列表后被覆盖 -> 拒绝静默误操作
        res_list_b = router.handle({
            "text": "/ddl list pending", "session": "idx1",
            "request_id": "msg-list-b",
        })
        self.assertEqual(res_list_b["list_message_id"], "msg-list-b")
        stale = router.handle({
            "text": "1 完成", "session": "idx1",
            "target_message_id": "msg-list-a",
        })
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["error"]["code"], "index_ref_stale_message")
        self.assertIsNone(stale.get("confirm"))

        # 歧义多序号 & 越界序号 -> 拒绝
        ambig = router.handle({"text": "1 和 2 删除", "session": "idx1"})
        self.assertFalse(ambig["ok"])
        self.assertEqual(ambig["error"]["code"], "ambiguous_index_ref")
        oor = router.handle({"text": "99 完成", "session": "idx1"})
        self.assertFalse(oor["ok"])
        self.assertEqual(oor["error"]["code"], "index_ref_out_of_range")

        # 正常序号改期 -> 必须走确认门禁，未确认不改数据
        defer = router.handle({
            "text": "1 推迟到明天", "session": "idx1",
            "target_message_id": "msg-list-b",
        })
        self.assertTrue(defer["ok"])
        self.assertIsNotNone(defer.get("confirm"))
        self.assertEqual(defer["result"]["ddl_id"], first_id)
        self.assertIn("2026-12-17", defer["confirm"]["summary"])
        # 取消本次待确认，验证未改盘
        router.handle({"text": "取消", "session": "idx1"})

        # TTL 过期 -> 自动拒绝
        now_holder["now"] = base_now + timedelta(
            seconds=assistant_state.DEFAULT_INDEX_TTL_SEC + 5)
        expired = router.handle({"text": "1 完成", "session": "idx1"})
        self.assertFalse(expired["ok"])
        self.assertEqual(expired["error"]["code"], "index_ref_expired")

    def test_chat_drawer_trace_toggle_and_badges_wiring(self) -> None:
        for token in (
            'id="chat-trace-switch"',
            'data-trace-level="compact"',
            'data-trace-level="detail"',
            'data-trace-level="full"',
            "CHAT_TRACE_LEVEL_KEY",
            "buildChatTraceNode",
            "buildChatIndexBadgesNode",
            "chat-index-badge",
            "setChatTraceLevel",
        ):
            self.assertIn(token, PAGE, token)

    def test_append_chat_compacts_large_traces_without_mutating_input(self) -> None:
        from src.web import data as web_data

        raw_traces = []
        for idx in range(15):
            raw_traces.append({
                "turn_id": f"t-{idx}",
                "tool_name": f"ddl_tool_{idx}",
                "result_count": idx,
                "write_tier": "L2_confirm",
                "status": "ok",
                "matched_ids": list(range(1, 30)),
                "sanitized_args": {f"k{j}": f"val-{j}" for j in range(12)},
                "diff_summary": {
                    "before": {"note": "x" * 600, "extra": "big-snapshot"},
                    "after": {"status": "completed"},
                    "diff": [f"change-{idx}"],
                },
            })
        # 第 2 条注入超 2KB 长报错字段测试回退截断
        raw_traces[1]["sanitized_args"]["huge"] = "v" * 2500
        # tool_trace 会限制 160 字，再多塞几个长字符串键测试总体积超 2048B 时的回退裁剪
        for extra_k in range(8):
            raw_traces[1]["sanitized_args"][f"long_{extra_k}"] = "z" * 150

        snapshot_len = len(raw_traces)
        web_data.append_chat(
            self.wb, "测试长 trace", "完成", session="compact-sess",
            assistant_meta={"traces": raw_traces},
        )
        # 原始输入未受影响
        self.assertEqual(len(raw_traces), snapshot_len)
        self.assertIn("before", raw_traces[0]["diff_summary"])

        msgs = web_data.load_chat(self.wb, session="compact-sess")
        assistant_msg = [m for m in msgs if m.get("role") == "assistant"][-1]
        saved_traces = assistant_msg["traces"]
        self.assertEqual(len(saved_traces), 10)
        self.assertEqual(saved_traces[0]["tool_name"], "ddl_tool_0")
        self.assertNotIn("before", saved_traces[0]["diff_summary"])
        self.assertEqual(saved_traces[0]["diff_summary"]["diff"], ["change-0"])
        self.assertLessEqual(len(saved_traces[0]["matched_ids"]), 10)
        for row in saved_traces:
            self.assertLessEqual(
                len(json.dumps(row, ensure_ascii=False).encode("utf-8")), 2048)

    def test_chat_index_inline_actions_confirm_gate_and_stale_disable(self) -> None:
        from src.common.workspace import Workspace
        from src.gateway.router import CommandRouter

        ws = Workspace.open(self.wb)
        router = CommandRouter(ws)
        listed = router.handle({"text": "/ddl list pending", "session": "inline-s1",
                                "request_id": "m-list-1"})
        first_id = int(listed["index_map"]["1"])

        # +1天与转通知均必须经过确认门禁，不静默写盘
        shift = router.handle({"text": "1 +1天", "session": "inline-s1",
                               "target_message_id": "m-list-1"})
        self.assertTrue(shift["ok"])
        self.assertIsNotNone(shift.get("confirm"))
        self.assertEqual(shift["result"]["ddl_id"], first_id)
        router.handle({"text": "取消", "session": "inline-s1"})

        notice = router.handle({"text": "1 转通知", "session": "inline-s1",
                                "target_message_id": "m-list-1"})
        self.assertTrue(notice["ok"])
        self.assertIsNotNone(notice.get("confirm"))
        self.assertIn("转为通知", notice["confirm"]["summary"])
        router.handle({"text": "取消", "session": "inline-s1"})

        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node 不可用")
        chat_js = (ROOT / "src" / "web" / "assets" / "app"
                   / "chat.js").read_text(encoding="utf-8")
        start = chat_js.index("function buildChatIndexBadgesNode(")
        end = chat_js.index("let CHAT_ATTACHMENTS =", start)
        block = chat_js[start:end]
        harness = r"""
const code = process.argv[1];
const makeEl = tag => {
  const el = {
    tagName: tag, className: '', attrs: {}, children: [],
    disabled: false, title: '', innerHTML: '', textContent: '', dataset: {},
    setAttribute(k, v){ this.attrs[k] = String(v); },
    appendChild(c){ this.children.push(c); return c; },
  };
  return el;
};
const document = { createElement: makeEl };
const esc = v => String(v == null ? '' : v);
const $ = () => null;
const sent = [];
const sendChatMessage = m => sent.push(m);
const fn = new Function('document', 'esc', '$', 'sendChatMessage',
  code + '; return buildChatIndexBadgesNode;')(document, esc, $, sendChatMessage);
const msg = { list_message_id: 'm1', items_preview: [{index: 1, id: 42}] };
const fresh = fn(msg, true);
const stale = fn(msg, false);
fresh.children[0].children[2].onclick();
stale.children[0].children[1].onclick();
process.stdout.write(JSON.stringify({
  freshOps: fresh.children[0].children.slice(1).map(b => ({t: b.textContent, d: b.disabled})),
  staleClass: stale.className,
  staleOps: stale.children[0].children.slice(1).map(b => ({t: b.textContent, d: b.disabled})),
  sent,
}));
"""
        cp = subprocess.run([node, "-e", harness, block],
                            capture_output=True, text=True,
                            encoding="utf-8", timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        res = json.loads(cp.stdout)
        self.assertIn("is-stale", res["staleClass"])
        self.assertEqual([x["t"] for x in res["freshOps"]], ["完成", "+1天", "转通知"])
        self.assertTrue(all(not x["d"] for x in res["freshOps"]))
        self.assertTrue(all(x["d"] for x in res["staleOps"]))
        self.assertEqual(res["sent"], ["1 +1天"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
