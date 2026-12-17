# -*- coding: utf-8 -*-
"""LLM 双模式、多轮 Agent、插件扩展目录与 Web 投递钩子。"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.llm import (  # noqa: E402
    create_client,
    load_llm_config,
    normalize_llm_config,
    save_llm_config,
    test_llm as probe_llm,
)
from src.common import timetable as tt  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.gateway.agent import AgentSessionStore  # noqa: E402
from src.gateway.router import CommandRouter  # noqa: E402
from src.gateway.server import create_server  # noqa: E402
from src.planner.ddl import add_ddl, complete_ddl  # noqa: E402
from src.plugins import PluginRegistry  # noqa: E402
from src.web import data as web_data  # noqa: E402
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))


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
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, dict):
            return json.dumps(reply, ensure_ascii=False)
        return str(reply)


class MockJSONHandler(BaseHTTPRequestHandler):
    payload = {}
    requests = []

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            body = {}
        type(self).requests.append({"path": self.path, "body": body})
        data = json.dumps(type(self).payload, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def start_mock(payload):
    handler = type("Handler", (MockJSONHandler,), {"payload": payload,
                                                   "requests": []})
    server = ThreadingHTTPServer(("localhost", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, handler


class LLMConfigTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_old_config_backward_compatible(self):
        config = normalize_llm_config({
            "enabled": True,
            "command": ["my-llm-cli", "--model", "demo"],
            "timeout": 30,
        })
        self.assertTrue(config["enabled"])
        self.assertEqual(config["mode"], "cli")
        self.assertEqual(config["cli"]["command"],
                         ["my-llm-cli", "--model", "demo"])
        self.assertEqual(config["cli"]["timeout"], 30)
        self.assertTrue(config["confirm_writes"])
        self.assertEqual(config["history_turns"], 12)

    def test_missing_llm_uses_defaults(self):
        config = load_llm_config(self.tmp)
        self.assertFalse(config["enabled"])
        self.assertEqual(config["http"]["base_url"], "")
        self.assertEqual(config["cli"]["command"], [])

    def test_save_and_mask_api_key(self):
        saved = save_llm_config(self.tmp, {
            "enabled": True, "mode": "http",
            "http": {"base_url": "http://localhost:1/v1",
                     "api_key": "sk-test-12345678", "model": "demo"},
        })
        self.assertTrue(saved["enabled"])
        payload = json.loads((self.tmp / "workspace.json").read_text(
            encoding="utf-8"))
        self.assertEqual(payload["llm"]["http"]["api_key"], "sk-test-12345678")
        masked = load_llm_config(self.tmp)
        self.assertEqual(masked["mode"], "http")

    def test_cli_test_llm(self):
        config = {"enabled": True, "mode": "cli",
                  "cli": {"command": [sys.executable, "-c",
                                      "print('CLI_OK')"],
                          "timeout": 20}}
        result = probe_llm(config)
        self.assertTrue(result["ok"], result)
        self.assertIn("CLI_OK", result["reply"])

    def test_http_test_llm(self):
        server, handler = start_mock({
            "choices": [{"message": {"content": "HTTP_OK"}}]})
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = "http://localhost:%d/v1" % server.server_address[1]
        result = probe_llm({"enabled": True, "mode": "http",
                            "http": {"base_url": base, "model": "demo",
                                     "api_key": "k"}})
        self.assertTrue(result["ok"], result)
        self.assertIn("HTTP_OK", result["reply"])
        request = handler.requests[-1]
        self.assertEqual(request["path"], "/v1/chat/completions")
        self.assertEqual(request["body"]["model"], "demo")

    def test_http_client_multi_turn(self):
        server, handler = start_mock({
            "choices": [{"message": {"content": "多轮"}}]})
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        client = create_client({"enabled": True, "mode": "http",
                                "http": {"base_url":
                                         "http://localhost:%d/v1"
                                         % server.server_address[1],
                                         "model": "demo"}})
        reply = client.complete_messages([
            {"role": "user", "content": "第一句"},
            {"role": "assistant", "content": "第一答"},
            {"role": "user", "content": "第二句"},
        ], system="系统提示")
        self.assertEqual(reply, "多轮")
        messages = handler.requests[-1]["body"]["messages"]
        self.assertEqual(messages[0], {"role": "system", "content": "系统提示"})
        self.assertEqual(len(messages), 4)


class SessionStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_sliding_window_and_reset(self):
        store = AgentSessionStore(self.root, turns=2, ttl_min=30)
        base = datetime(2026, 12, 14, 9, 0, tzinfo=timezone(timedelta(hours=8)))
        for index in range(3):
            store.append("s1", "u%d" % index, "a%d" % index,
                         now=base + timedelta(minutes=index))
        history = store.history("s1", now=base + timedelta(minutes=5))
        self.assertEqual(len(history), 4)
        self.assertEqual(history[0]["content"], "u1")
        self.assertEqual(store.reset("s1"), 4)
        self.assertEqual(store.history("s1"), [])

    def test_ttl_expiry(self):
        store = AgentSessionStore(self.root, turns=12, ttl_min=30)
        base = datetime(2026, 12, 14, 9, 0, tzinfo=timezone(timedelta(hours=8)))
        store.append("s2", "hello", "hi", now=base)
        self.assertEqual(len(store.history("s2", now=base + timedelta(
            minutes=10))), 2)
        self.assertEqual(store.history("s2", now=base + timedelta(
            minutes=31)), [])


class AgentRoutingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.workspace = Workspace.open(self.wb)

    def _router(self, replies, **llm_extra):
        config = {"enabled": True, "mode": "cli",
                  "cli": {"command": [sys.executable, "-c", "print('x')"]}}
        config.update(llm_extra)
        save_json(self.wb / "workspace.json", {
            **load_json(self.wb / "workspace.json"), "llm": config})
        llm = FakeLLM(replies)
        return CommandRouter(Workspace.open(self.wb), llm=llm), llm

    def test_chat_multi_turn_memory(self):
        router, llm = self._router([
            {"mode": "chat", "reply": "第一答"},
            {"mode": "chat", "reply": "第二答"},
        ])
        first = router.handle({"text": "第一问", "session": "s1"})
        self.assertEqual(first["message"], "第一答")
        second = router.handle({"text": "第二问", "session": "s1"})
        self.assertEqual(second["message"], "第二答")
        messages = llm.calls[-1]["messages"]
        self.assertEqual([m["content"] for m in messages][-3:],
                         ["第一问", "第一答", "第二问"])
        other = router.handle({"text": "别的会话", "session": "s2"})
        self.assertTrue(other["ok"])
        self.assertEqual([m["content"] for m in llm.calls[-1]["messages"]],
                         ["别的会话"])

    def test_tool_call_then_summary(self):
        router, llm = self._router([
            {"mode": "tool", "tool": "ddl_list", "args": {"bucket": "pending"}},
            {"mode": "chat", "reply": "你还有几条待办要处理。"},
        ])
        response = router.handle({"text": "我还有哪些待办", "session": "s1"})
        self.assertTrue(response["ok"])
        self.assertEqual(response["result"]["mode"], "tool")
        self.assertEqual(response["result"]["tool"], "ddl_list")
        self.assertIn("待办", response["message"])

    def test_confirm_write_and_execute(self):
        router, _llm = self._router([
            {"mode": "confirm", "tool": "ddl_add",
             "args": {"course": "calculus-1", "title": "Agent 任务",
                      "due": "2026-12-25 23:59"},
             "summary": "新增待办 Agent 任务"},
        ])
        proposed = router.handle({"text": "加一条任务", "session": "s1"})
        self.assertIsNotNone(proposed["confirm"])
        confirmed = router.handle({"text": "行", "session": "s1"})
        self.assertIn("已执行", confirmed["message"])
        titles = [item["title"] for item in load_json(self.wb / "ddls.json")
                  if isinstance(item, dict)]
        self.assertIn("Agent 任务", titles)

    def test_ddl_window_confirm_persists_start_at_and_due(self):
        router, llm = self._router([
            {"mode": "confirm", "tool": "ddl_add",
             "args": {"course": "calculus-1", "title": "安全培训",
                      "start_at": "2026-12-18 15:00",
                      "due": "2026-12-18 15:40",
                      "kind": "event", "place": "demo-room"},
             "summary": "新增待办 安全培训"},
        ])
        proposed = router.handle({
            "text": "12月18日 15:00-15:40 安全培训", "session": "range"})
        self.assertTrue(proposed["ok"])
        summary = proposed["confirm"]["summary"]
        self.assertIn("2026-12-18 15:00", summary)
        self.assertIn("2026-12-18 15:40", summary)
        system = llm.calls[-1]["system"]
        self.assertIn("start_at", system)
        self.assertIn("15:00-15:40", system)
        self.assertIn("ddl_add(args: course,title,due,start_at?",
                      system)
        confirmed = router.handle({"text": "确认", "session": "range"})
        self.assertTrue(confirmed["ok"])
        self.assertIn("开始 2026-12-18 15:00 ~ 结束 2026-12-18 15:40",
                      confirmed["message"])
        rows = load_json(self.wb / "ddls.json")
        item = next(row for row in rows if row.get("title") == "安全培训")
        self.assertEqual(item["start_at"], "2026-12-18 15:00")
        self.assertEqual(item["due"], "2026-12-18 15:40")

        # 单一截止节点时 start_at 置空，仅写入 due
        router2, _ = self._router([
            {"mode": "confirm", "tool": "ddl_add",
             "args": {"course": "calculus-1", "title": "仅截止作业",
                      "due": "2026-12-25 23:59"},
             "summary": ""},
        ])
        proposed2 = router2.handle({
            "text": "25日 23:59 作业截止", "session": "due"})
        self.assertIn("2026-12-25 23:59",
                      proposed2["confirm"]["summary"])
        router2.handle({"text": "确认", "session": "due"})
        rows = load_json(self.wb / "ddls.json")
        item2 = next(row for row in rows if row.get("title") == "仅截止作业")
        self.assertEqual(item2.get("start_at", ""), "")
        self.assertEqual(item2["due"], "2026-12-25 23:59")

    def test_confirm_writes_false_executes_immediately(self):
        router, _llm = self._router([
            {"mode": "confirm", "tool": "queue_notify",
             "args": {"content": "自动执行通知"},
             "summary": "发送通知"},
        ], confirm_writes=False)
        response = router.handle({"text": "发通知", "session": "s1"})
        self.assertTrue(response["ok"])
        self.assertIn("已执行", response["message"])
        queue = load_json(self.wb / "notify_queue.json")
        self.assertTrue(any("自动执行通知" in str(item.get("content"))
                            for item in queue.get("items") or []))

    def test_prompt_capability_boundaries(self):
        router, llm = self._router([
            {"mode": "chat", "reply": "好的"}])
        router.handle({"text": "从现在开始某门课就没有了", "session": "s1"})
        system = llm.calls[-1]["system"]
        for phrase in (
                "没有课程、空间、课表、学期或配置文件的新增、删除、修改工具",
                "没有长期记忆、偏好记忆或统计排除功能",
                "严禁声称「已记下」「已排除」「已修改」",
                "禁止承诺「告诉我我再处理」",
                "设置页删课入口",
                "停课或改周次 →「事务与监控 → 监控 / 课表 → 周期课表」",
                "增删课程空间需修改工作区 courses.json（暂无界面入口）",
                "「从现在开始停课 / 不上了」指截断未来周次并保留历史",
                "「彻底删除课程 / 从课程列表删掉」才指删除课程绑定 / 空间",
                "ddl_list 必须传 bucket=\"all\" 并传 course 过滤",
                "timetable(args: week?；只读当前周或指定教学周的课表)"):
            self.assertIn(phrase, system, phrase)

    def test_ddl_list_course_filter_and_truncation(self):
        router, _llm = self._router([])
        for index in range(17):
            add_ddl(self.wb / "ddls.json", course="示例课程",
                    title=f"示例待办 {index + 1:02d}",
                    due=f"2026-12-{10 + index % 10:02d} 23:59",
                    semester="2026-fall")
        items = load_json(self.wb / "ddls.json")
        done_ids = [item["id"] for item in items
                    if item.get("course") == "示例课程"][:2]
        for ddl_id in done_ids:
            complete_ddl(self.wb / "ddls.json", ddl_id, by="manual")
        ok, message, result, error = router._execute(
            "ddl_list", {"bucket": "all", "course": "示例课程"})
        self.assertTrue(ok, error)
        self.assertEqual(result["course"], "示例课程")
        self.assertEqual(result["total"], 17)
        self.assertEqual(result["shown"], 15)
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["items"]), 17)
        self.assertTrue(any(item["status"] == "completed"
                            for item in result["items"]))
        self.assertIn("共 17 条", message)
        self.assertIn("仅展示前 15 条", message)
        self.assertIn("课程=示例课程", message)
        router2, llm2 = self._router([
            {"mode": "tool", "tool": "ddl_list",
             "args": {"bucket": "all", "course": "示例课程"}},
            {"mode": "chat", "reply": "已查到该课程历史待办。"}])
        response = router2.handle({"text": "这门课还有哪些历史待办",
                                   "session": "s1"})
        self.assertEqual(response["result"]["tool"], "ddl_list")
        summary_input = llm2.calls[-1]["messages"][-1]["content"]
        self.assertIn('"total": 17', summary_input)
        self.assertIn('"truncated": true', summary_input)
        self.assertIn("示例待办 01", summary_input)

    def test_timetable_read_tool_current_and_history(self):
        save_json(self.wb / "semesters.json", {
            "schema_version": "1.0",
            "active": "2026-fall",
            "semesters": [{
                "id": "2026-fall", "display_name": "示例学期",
                "start_date": "2026-09-07", "aliases": [],
                "status": "active",
            }],
        })
        tt.upsert_entry(self.wb, "2026-fall", {
            "title": "示例课程甲", "weekday": 5,
            "start_time": "18:40", "end_time": "20:30",
            "location": "示例楼 101", "weeks": [11, 12, 13, 14]})
        tt.upsert_entry(self.wb, "2026-fall", {
            "title": "示例课程乙", "weekday": 2,
            "start_time": "08:00", "end_time": "09:50",
            "location": "", "weeks": [11, 12, 13, 14, 15, 16]})
        clock = datetime(2026, 12, 17, 12, 0)
        llm = FakeLLM([
            {"mode": "tool", "tool": "timetable", "args": {"week": 12}},
            {"mode": "chat", "reply": "第 12 周有两门课。"},
        ])
        router = CommandRouter(Workspace.open(self.wb), llm=llm,
                               now_provider=lambda: clock)
        ok, message, result, _error = router._execute("timetable", {})
        self.assertTrue(ok)
        self.assertEqual(result["week"], 15)
        self.assertEqual(result["total"], 1)
        self.assertEqual([row["title"] for row in result["entries"]],
                         ["示例课程乙"])
        self.assertTrue(any("示例课程甲" in row
                            and "第 11-14 周" in row
                            for row in result["all_entries"]))
        self.assertIn("第 15 教学周课表：1 门固定课程", message)
        self.assertNotIn("示例课程甲", message)
        ok, message, result, _error = router._execute(
            "timetable", {"week": 12})
        self.assertTrue(ok)
        self.assertEqual(result["total"], 2)
        self.assertEqual({row["title"] for row in result["entries"]},
                         {"示例课程甲", "示例课程乙"})
        self.assertIn("第 12 教学周课表：2 门固定课程", message)
        response = router.handle(
            {"text": "第12周课表里还有什么课", "session": "tt"})
        self.assertTrue(response["ok"])
        self.assertEqual(response["result"]["tool"], "timetable")
        summary_input = llm.calls[-1]["messages"][-1]["content"]
        self.assertIn("示例课程甲", summary_input)

    def test_reset_clears_context(self):
        router, llm = self._router([
            {"mode": "chat", "reply": "记住我了"},
            {"mode": "chat", "reply": "重新开始"},
        ])
        router.handle({"text": "记住这首歌", "session": "s1"})
        reset = router.handle({"text": "/reset", "session": "s1"})
        self.assertIn("已清空", reset["message"])
        router.handle({"text": "还记吗", "session": "s1"})
        self.assertEqual([m["content"] for m in llm.calls[-1]["messages"]],
                         ["还记吗"])


class PluginExtraDirTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        plugin_dir = self.wb / "private_plugins" / "hello"
        plugin_dir.mkdir(parents=True)
        (plugin_dir / "plugin.json").write_text(json.dumps({
            "id": "hello",
            "name": "本地私有问候",
            "version": "1.0.0",
            "host_api": "1.6",
            "description": "test",
            "default_enabled": True,
            "entry": "plugin.py",
            "builtin": False,
            "gateway_commands": [{
                "name": "hello",
                "handler": "gateway_hello",
                "usage": "/hello <名字>",
                "summary": "测试命令",
                "write": True,
            }],
            "api_handlers": [{
                "method": "POST",
                "path": "/api/plugins/hello/echo",
                "handler": "post_demo",
            }],
        }, ensure_ascii=False), encoding="utf-8")
        (plugin_dir / "plugin.py").write_text(
            "def gateway_hello(workspace, argv):\n"
            "    name = argv[0] if argv else '世界'\n"
            "    if '--confirm-token' in argv:\n"
            "        return {'ok': True, 'message': '已完成：' + name}\n"
            "    return {'ok': True, 'message': '预览：问候 ' + name,\n"
            "            'confirm': {'summary': '问候 ' + name,\n"
            "                        'argv': [name], 'token': 't1'}}\n"
            "def post_demo(workspace, payload, query=None):\n"
            "    return {'ok': True, 'echo': payload}\n",
            encoding="utf-8")
        workspace = load_json(self.wb / "workspace.json")
        workspace["plugins"] = {"extra_dirs": ["private_plugins"]}
        save_json(self.wb / "workspace.json", workspace)

    def test_discovery_and_confirm(self):
        registry = PluginRegistry(self.wb)
        self.assertIn("hello", registry.manifests)
        self.assertTrue(registry.enabled("hello"))
        router = CommandRouter(Workspace.open(self.wb), registry=registry)
        preview = router.handle({"text": "/hello 小柯"})
        self.assertIsNotNone(preview["confirm"])
        self.assertIn("预览", preview["message"])
        done = router.handle({"text": "确认"})
        self.assertIn("已完成：小柯", done["message"])

    def test_escape_extra_dir_ignored(self):
        workspace = load_json(self.wb / "workspace.json")
        workspace["plugins"] = {"extra_dirs": ["../outside"]}
        save_json(self.wb / "workspace.json", workspace)
        registry = PluginRegistry(self.wb)
        self.assertNotIn("hello", registry.manifests)

    def test_gateway_plugin_post_route(self):
        server = create_server(self.wb, host="localhost", port=0,
                               token="plugin-token")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = "http://%s:%d" % (LOOPBACK, server.server_address[1])
        request = urllib.request.Request(
            base + "/api/plugins/hello/echo",
            data=json.dumps({"x": 1}).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer plugin-token"},
            method="POST")
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["echo"], {"x": 1})


class GatewayLLMEndpointTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        save_llm_config(self.wb, {
            "enabled": True, "mode": "cli",
            "cli": {"command": [sys.executable, "-c", "print('ENDPOINT_OK')"],
                    "timeout": 20},
        })
        self.server = create_server(self.wb, host="localhost", port=0,
                                    token="test-token")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://%s:%d" % (LOOPBACK, self.server.server_address[1])

    def _post(self, path, payload):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer test-token"},
            method="POST")
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_llm_test_and_config(self):
        result = self._post("/api/llm/test", {})
        self.assertTrue(result["ok"], result)
        self.assertIn("ENDPOINT_OK", result["reply"])
        request = urllib.request.Request(
            self.base + "/api/llm/config",
            headers={"Authorization": "Bearer test-token"})
        with urllib.request.urlopen(request, timeout=20) as response:
            config = json.loads(response.read().decode("utf-8"))
        self.assertTrue(config["enabled"])
        self.assertEqual(config["llm"]["mode"], "cli")

    def test_chat_uses_gateway_session(self):
        # 无 LLM 的普通聊天仍应返回网关回复与 session 字段
        result = self._post("/api/bot/command",
                            {"text": "你好", "session": "abc"})
        self.assertEqual(result["session"], "abc")


class WebLLMAndSubmitTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.server = create_web_server(self.wb, host="localhost", port=0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://%s:%d" % (LOOPBACK, self.server.server_address[1])

    def _post(self, path, payload):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST")
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_llm_test_override_and_config_mask(self):
        result = self._post("/api/llm/test", {
            "llm": {"enabled": True, "mode": "cli",
                    "cli": {"command": [sys.executable, "-c",
                                        "print('WEB_OK')"]}}})
        self.assertTrue(result["ok"], result)
        self.assertIn("WEB_OK", result["reply"])
        saved = self._post("/api/llm/config", {
            "llm": {"enabled": True, "mode": "http",
                    "http": {"base_url": "http://localhost:1/v1",
                             "api_key": "sk-abcdefgh"}}})
        self.assertTrue(saved["ok"])
        self.assertNotIn("sk-abcdefgh",
                         json.dumps(saved, ensure_ascii=False))

    def test_ddl_submit_local_webhook(self):
        server, handler = start_mock({"ok": True, "message": "已投递"})
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        workspace = load_json(self.wb / "workspace.json")
        workspace["ddl"] = {"submit_webhook":
                            "http://localhost:%d/submit"
                            % server.server_address[1]}
        save_json(self.wb / "workspace.json", workspace)
        result = self._post("/api/ddl/submit", {
            "ddl_id": 7,
            "course_id": "calculus-1",
            "title": "演示作业",
            "filename": "answer.png",
            "filedata_b64": base64.b64encode(b"hello-png").decode("ascii"),
        })
        self.assertTrue(result["ok"])
        self.assertIn("已投递", result["reply"])
        body = handler.requests[-1]["body"]
        self.assertEqual(body["course_id"], "calculus-1")
        self.assertEqual(body["ddl_id"], 7)
        self.assertEqual(base64.b64decode(body["filedata_b64"]), b"hello-png")

    def test_ddl_submit_rejects_non_local(self):
        workspace = load_json(self.wb / "workspace.json")
        workspace["ddl"] = {"submit_webhook": "https://example.com/submit"}
        save_json(self.wb / "workspace.json", workspace)
        with self.assertRaises(urllib.error.HTTPError):
            self._post("/api/ddl/submit", {
                "course_id": "calculus-1",
                "filename": "a.png",
                "filedata_b64": base64.b64encode(b"x").decode("ascii"),
            })


class SetupWizardTests(unittest.TestCase):
    def test_non_interactive_llm_flags(self):
        from tools import setup as setup_tool
        with tempfile.TemporaryDirectory() as tmp:
            wb = copy_demo(Path(tmp))
            stdout = io.StringIO()
            command = '"%s" -c "print(1)"' % sys.executable
            with contextlib.redirect_stdout(stdout):
                code = setup_tool.main([
                    "--data-dir", str(wb), "--skip",
                    "--llm-mode", "cli", "--llm-command", command,
                    "--llm-persona", "测试人设",
                    "--no-desktop-shortcut",
                ])
            self.assertEqual(code, 0, stdout.getvalue())
            config = load_llm_config(wb)
            self.assertTrue(config["enabled"])
            self.assertEqual(config["mode"], "cli")
            self.assertEqual(config["persona"], "测试人设")
            self.assertTrue(config["cli"]["command"])
            setup = load_json(wb / "state" / "setup.json")
            self.assertTrue(setup["skipped"])


if __name__ == "__main__":
    unittest.main()
