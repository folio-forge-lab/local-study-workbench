# -*- coding: utf-8 -*-
"""通用 MCP 原语与原生 Agent 钩子回归（离线，全部用临时工作区与合成数据）。

覆盖：ddl_get 全文不截断、ddl_list 过滤、ddl_create/update 的真实 diff、
ddl_delete 软删除、undo_last 按 undo_id 回滚、memory_read/append、
exam_list / search_knowledge、hook 优先级（旧快路径不拦截）与回退语义、
trace 脱敏与 stage/真实 meta 字段。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.llm import LLMError  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.gateway import tool_trace  # noqa: E402
from src.gateway.mcp_primitives import WorkbenchPrimitives  # noqa: E402
from src.gateway.router import CommandRouter  # noqa: E402

LONG_NOTE = (
    "名单如下：\n"
    + "\n".join(f"学号 90001{i:02d} 张三在二教404；" for i in range(1, 60))
    + "\n学号 9000157 本人在二教405；\n"
    + "备注" * 400
)


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.last_meta = {}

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


class PrimitivesBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        rows = load_json(self.wb / "ddls.json")
        self.base_id = max(int(row.get("id") or 0) for row in rows) + 1
        rows.append({
            "id": self.base_id, "course": "示例数学A（一）", "title": "期末考试",
            "due": "2027-01-06 10:30", "start_at": "2027-01-06 08:30",
            "status": "pending", "kind": "event", "location": "",
            "place": "", "note": LONG_NOTE, "time_precision": "exact",
            "source_label": "test", "semester": "2026-fall",
        })
        rows.append({
            "id": self.base_id + 1, "course": "示例数学A（一）",
            "title": "旧噪音（已丢弃）", "due": "2026-12-22",
            "start_at": "", "status": "dropped", "kind": "",
            "time_precision": "date_only", "note": "噪音", "summary": "噪音",
            "location": "", "place": "", "semester": "2026-fall",
        })
        save_json(self.wb / "ddls.json", rows)
        self.router = CommandRouter(Workspace.open(self.wb), llm=FakeLLM([]))
        self.prim = WorkbenchPrimitives(self.router)
        self.prim.trace_ctx = {"turn_id": "turn-test", "entry": "web",
                               "user_query_preview": "测试",
                               "route": "sdk", "stage": "sdk",
                               "started": __import__("time").monotonic()}
        self.collected = []
        self.prim.trace_sink = self.collected.append

    @staticmethod
    def _parse(result):
        return json.loads(result["content"][0]["text"])

    def _row(self, ddl_id):
        return next(row for row in load_json(self.wb / "ddls.json")
                    if int(row.get("id") or 0) == ddl_id)


class DdlPrimitiveTests(PrimitivesBase):
    def test_ddl_get_returns_full_text_without_truncation(self):
        result = self._parse(asyncio.run(self.prim.ddl_get({"id": "#%d" % self.base_id})))
        self.assertTrue(result["ok"])
        self.assertEqual(result["id"], self.base_id)
        self.assertEqual(result["note"], LONG_NOTE)
        self.assertEqual(result["source_excerpt"], LONG_NOTE)
        self.assertGreater(len(result["source_excerpt"]), 2000)
        self.assertEqual(result["location"], "")
        self.assertEqual(result["time_precision"], "exact")
        # 全部元数据字段保留
        for key in ("course", "title", "due", "start_at", "status", "kind",
                    "semester", "source_label"):
            self.assertIn(key, result)
        self.assertEqual(self.collected[-1]["tool_name"], "ddl_get")

    def test_ddl_list_filters_and_include_dropped(self):
        res = self._parse(asyncio.run(self.prim.ddl_list({})))
        ids = [item["id"] for item in res["items"]]
        self.assertIn(self.base_id, ids)
        self.assertNotIn(self.base_id + 1, ids)   # dropped hidden by default
        res_all = self._parse(asyncio.run(self.prim.ddl_list({"include_dropped": True})))
        self.assertIn(self.base_id + 1, [i["id"] for i in res_all["items"]])
        res_dropped = self._parse(asyncio.run(self.prim.ddl_list({"status": "dropped"})))
        self.assertEqual([i["id"] for i in res_dropped["items"]],
                         [self.base_id + 1])
        res_q = self._parse(asyncio.run(self.prim.ddl_list({"query": "期末考试"})))
        self.assertTrue(all(i["id"] != self.base_id + 1 for i in res_q["items"]))
        res_kind = self._parse(asyncio.run(self.prim.ddl_list({"kind": "exam"})))
        self.assertIn(self.base_id, [i["id"] for i in res_kind["items"]])

    def test_ddl_update_diff_and_undo_by_id(self):
        res = self._parse(asyncio.run(self.prim.ddl_update({
            "id": self.base_id,
            "fields": {"title": "期末考试（已改）", "location": "二教405"}})))
        self.assertTrue(res["ok"])
        self.assertTrue(res["undo_id"].startswith("undo-"))
        fields = {c["field"]: c for c in res["changes"]}
        self.assertEqual(fields["title"]["before"], "期末考试")
        self.assertEqual(fields["title"]["after"], "期末考试（已改）")
        self.assertEqual(fields["location"]["before"], "")
        self.assertEqual(fields["location"]["after"], "二教405")
        self.assertTrue(any("二教405" in line for line in res["diff"]))
        self.assertEqual(self._row(self.base_id)["location"], "二教405")

        undo = self._parse(asyncio.run(self.prim.undo_last({"undo_id": res["undo_id"]})))
        self.assertTrue(undo["ok"])
        row = self._row(self.base_id)
        self.assertEqual(row["title"], "期末考试")
        self.assertEqual(row.get("location", ""), "")

    def test_ddl_delete_is_soft_delete_and_undo_restores(self):
        res = self._parse(asyncio.run(self.prim.ddl_delete({"id": self.base_id})))
        self.assertTrue(res["ok"])
        self.assertTrue(res["undo_id"])
        row = self._row(self.base_id)          # 行仍在文件里，不是物理删除
        self.assertEqual(row["status"], "deleted")
        self.assertEqual(res["changes"][0]["after"], "deleted")
        listed = self._parse(asyncio.run(self.prim.ddl_list({})))
        self.assertNotIn(self.base_id, [i["id"] for i in listed["items"]])

        # 幂等：再次软删除不产生新快照
        again = self._parse(asyncio.run(self.prim.ddl_delete({"id": self.base_id})))
        self.assertTrue(again.get("noop"))
        self.assertEqual(again["undo_id"], "")

        undo = self._parse(asyncio.run(self.prim.undo_last({"undo_id": res["undo_id"]})))
        self.assertTrue(undo["ok"])
        self.assertEqual(self._row(self.base_id)["status"], "pending")

    def test_ddl_create_and_undo_soft_deletes(self):
        res = self._parse(asyncio.run(self.prim.ddl_create({
            "title": "新作业", "due": "2027-01-10 23:59",
            "course": "示例数学A（一）", "note": "第 1 章"})))
        self.assertTrue(res["ok"])
        new_id = int(res["id"])
        self.assertTrue(res["undo_id"].startswith("undo-"))
        self.assertTrue(any(c["field"] == "title" and c["before"] is None
                            and c["after"] == "新作业" for c in res["changes"]))
        self.assertEqual(self._row(new_id)["title"], "新作业")

        undo = self._parse(asyncio.run(self.prim.undo_last({"undo_id": res["undo_id"]})))
        self.assertTrue(undo["ok"])
        self.assertEqual(self._row(new_id)["status"], "deleted")

    def test_undo_last_without_id_rolls_back_latest(self):
        first = self._parse(asyncio.run(self.prim.ddl_update({
            "id": self.base_id, "fields": {"title": "第一改"}})))
        second = self._parse(asyncio.run(self.prim.ddl_update({
            "id": self.base_id, "fields": {"title": "第二改"}})))
        self.assertNotEqual(first["undo_id"], second["undo_id"])
        undo = self._parse(asyncio.run(self.prim.undo_last({})))
        self.assertTrue(undo["ok"])
        self.assertEqual(self._row(self.base_id)["title"], "第一改")
        undo2 = self._parse(asyncio.run(self.prim.undo_last({})))
        self.assertTrue(undo2["ok"])
        self.assertEqual(self._row(self.base_id)["title"], "期末考试")
        empty = self._parse(asyncio.run(self.prim.undo_last({})))
        self.assertFalse(empty["ok"])

    def test_memory_append_read_undo_and_sensitive_rejected(self):
        res = self._parse(asyncio.run(self.prim.memory_append({"note": "喜欢先看结论"})))
        self.assertTrue(res["ok"])
        self.assertTrue(res["undo_id"])
        read = self._parse(asyncio.run(self.prim.memory_read({})))
        self.assertIn("喜欢先看结论", read["text"])
        undo = self._parse(asyncio.run(self.prim.undo_last({"undo_id": res["undo_id"]})))
        self.assertTrue(undo["ok"])
        read2 = self._parse(asyncio.run(self.prim.memory_read({})))
        self.assertNotIn("喜欢先看结论", read2["text"])
        bad = asyncio.run(self.prim.memory_append({"note": "密码：abc123"}))
        payload = self._parse(bad)
        self.assertFalse(payload["ok"])
        self.assertTrue(bad.get("is_error"))

    def test_exam_list_and_search_knowledge(self):
        exams = self._parse(asyncio.run(self.prim.exam_list({})))
        self.assertTrue(exams["ok"])
        self.assertIsInstance(exams.get("exams"), list)
        self.assertGreaterEqual(exams["total"], 1)
        search = self._parse(asyncio.run(self.prim.search_knowledge({"query": "函数", "limit": 5})))
        self.assertTrue(search["ok"])
        self.assertIn("sections", search)
        self.assertIn("total", search)

    def test_tool_trace_sanitizes_student_id_and_keeps_stage(self):
        with patch.dict(os.environ, {"STUDY_STUDENT_ID": "9001575"}):
            asyncio.run(self.prim.ddl_update({
                "id": self.base_id, "fields": {"title": "含 9001575 的标题"}}))
            records = []
            for record in self.collected:
                records.append(tool_trace.append_trace(self.wb, record))
        raw = (self.wb / "state" / "assistant_tool_trace.jsonl").read_text(
            encoding="utf-8")
        self.assertNotIn("9001575", raw)
        self.assertTrue(any(r.get("stage") == "sdk" for r in records))

    def test_tool_trace_redacts_configured_user_name(self):
        with patch.dict(os.environ, {"STUDY_USER_NAME": "示例姓名"}):
            self.assertEqual(
                tool_trace.sanitize_text("查询 二教405 示例姓名"), "查询 二教405 [redacted-name]")
            args = tool_trace.sanitize_args({"query": "二教405 示例姓名"})
            self.assertEqual(args["query"], "二教405 [redacted-name]")
            self.assertNotIn("示例姓名", json.dumps(args, ensure_ascii=False))

    def test_duplicate_inflight_message_is_deduped_backend(self):
        import threading
        import time

        mod = types.ModuleType("wb_test_hook_blocking")
        entered = threading.Event()
        release = threading.Event()
        calls = []

        def respond(router, text, **kwargs):
            calls.append(text)
            entered.set()
            release.wait(5)
            return {"ok": True, "message": "OK:" + text,
                    "result": {"handled": True, "mode": "hook"}}

        mod.respond = respond
        sys.modules[mod.__name__] = mod
        self.addCleanup(lambda: sys.modules.pop(mod.__name__, None))
        with patch.dict(os.environ, {"STUDY_WORKBENCH_AGENT_HOOK": mod.__name__}):
            router = CommandRouter(Workspace.open(self.wb), llm=FakeLLM([]))
            box = {}

            def _first():
                box["first"] = router.handle(
                    {"text": "同一条请求", "session": "dup-session",
                     "debug_trace": False, "ui_context": {}})

            th = threading.Thread(target=_first, daemon=True)
            th.start()
            self.assertTrue(entered.wait(3))
            dup = router.handle({"text": "同一条请求", "session": "dup-session"})
            self.assertTrue((dup.get("result") or {}).get("duplicate_inflight"))
            self.assertIn("同一条消息正在处理中", dup["message"])
            self.assertEqual(len(calls), 1)
            # 不同会话的相同文本不受影响
            release.set()
            th.join(5)
            self.assertEqual(box["first"]["message"], "OK:同一条请求")
            again = router.handle({"text": "同一条请求", "session": "dup-session"})
            self.assertEqual(again["message"], "OK:同一条请求")
            self.assertEqual(len(calls), 2)


class AgentHookTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        rows = load_json(self.wb / "ddls.json")
        self.target_id = int(rows[0]["id"])

    def _cleanup_modules(self, *names):
        for name in names:
            sys.modules.pop(name, None)

    def test_hook_takes_precedence_and_slash_still_works(self):
        mod = types.ModuleType("wb_test_hook_precedence")
        calls = []

        def respond(router, text, **kwargs):
            calls.append((text, kwargs))
            return {"ok": True, "message": "HOOK:" + text,
                    "result": {"handled": True, "mode": "hook"}}

        def reset(session_id):
            calls.append(("reset", session_id))

        mod.respond = respond
        mod.reset = reset
        sys.modules[mod.__name__] = mod
        self.addCleanup(self._cleanup_modules, mod.__name__)
        with patch.dict(os.environ, {"STUDY_WORKBENCH_AGENT_HOOK": mod.__name__}):
            router = CommandRouter(Workspace.open(self.wb), llm=FakeLLM([]))
            self.assertIsNotNone(router.agent_hook)
            # 旧「按学号填 #id 考场」快路径不再拦截主流程
            resp = router.handle({
                "text": "按学号填 #%d 考场" % self.target_id, "session": "s1"})
            self.assertTrue(resp["message"].startswith("HOOK:"), resp["message"])
            router.handle({"text": "/reset", "session": "s1"})
            self.assertIn(("reset", "s1"), calls)
            # 显式斜杠指令仍走原路由
            status = router.handle({"text": "/status", "session": "s1"})
            self.assertFalse(str(status["message"]).startswith("HOOK:"))

    def test_hook_none_or_exception_falls_back_to_legacy_engine(self):
        mod_none = types.ModuleType("wb_test_hook_none")
        mod_none.respond = lambda *a, **k: None
        mod_raise = types.ModuleType("wb_test_hook_raise")

        def _boom(*a, **k):
            raise RuntimeError("hook down")

        mod_raise.respond = _boom
        sys.modules[mod_none.__name__] = mod_none
        sys.modules[mod_raise.__name__] = mod_raise
        self.addCleanup(self._cleanup_modules, mod_none.__name__, mod_raise.__name__)
        for mod in (mod_none, mod_raise):
            with patch.dict(os.environ, {"STUDY_WORKBENCH_AGENT_HOOK": mod.__name__}):
                router = CommandRouter(
                    Workspace.open(self.wb),
                    llm=FakeLLM([{"mode": "chat", "reply": "旧引擎回复"}]))
                resp = router.handle({"text": "你好呀", "session": "s2"})
                self.assertEqual(resp["message"], "旧引擎回复")
                self.assertIsNone(resp["confirm"])

    def test_agent_error_trace_keeps_real_meta_and_strips_meta_text(self):
        class ErrLLM:
            mode = "cli"

            def __init__(self):
                self.last_meta = {}

            def complete(self, prompt, *, system=""):
                return self.complete_messages(
                    [{"role": "user", "content": prompt}], system=system)

            def complete_messages(self, messages, *, system=""):
                self.last_meta = {
                    "stage": "none", "model": "none", "fallback_used": True,
                    "latency_ms": 77000, "tokens": None,
                    "error": "本机 CLI 正忙（另一个任务占用中），请稍后再试"}
                raise LLMError(
                    "CLI 命令返回码 1：本机 CLI 正忙（另一个任务占用中），请稍后再试")

        router = CommandRouter(Workspace.open(self.wb), llm=ErrLLM())
        resp = router.handle({"text": "帮我看看今天有什么", "session": "s-err"})
        message = str(resp.get("message") or "")
        self.assertNotIn("__LLM_META__", message)
        self.assertIn("正忙", message)
        trace_path = self.wb / "state" / "assistant_tool_trace.jsonl"
        rows = [json.loads(line) for line in
                trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        row = rows[-1]
        self.assertEqual(row["route"], "cli")
        self.assertEqual(row["stage"], "none")
        self.assertEqual(row["model"], "none")
        self.assertTrue(row["fallback_used"])
        self.assertEqual(row["status"], "error")
        self.assertNotIn("__LLM_META__", str(row.get("error") or ""))
        self.assertIn("正忙", str(row.get("error") or ""))


if __name__ == "__main__":
    unittest.main()
