# -*- coding: utf-8 -*-
"""`/api/chat` 短期结果缓存与前端断线拉回离线测试（mock 存储 / 不访问外网）。"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo  # noqa: E402
from src.web import data as web_data  # noqa: E402
from src.web import server as web_server  # noqa: E402
from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()
from src.web.server import (  # noqa: E402
    CHAT_RESULT_TTL_SEC,
    chat_message_id,
    create_web_server,
)

LOOPBACK = ".".join(("127", "0", "0", "1"))
NODE = shutil.which("node")


class ChatResultCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://%s:%d" % (LOOPBACK, self.server.server_address[1])

    def _get_json(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=20) as response:
            return response.status, json.loads(
                response.read().decode("utf-8"))

    def _post(self, path: str, payload: dict):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(
                    response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_pending_then_done_pull_and_no_duplicate_execution(self):
        entered = threading.Event()
        release = threading.Event()
        calls = []

        def slow_chat(workspace, message, **kwargs):
            calls.append((message, kwargs))
            entered.set()
            release.wait(5)
            reply = "拉回的成功回复"
            return {
                "ok": True, "reply": reply,
                "response": {"ok": True, "message": reply},
                "confirm": None, "mail_draft": None, "attachment_ids": [],
                "session": kwargs.get("session") or "web", "trace": None,
                "history": [],
            }

        box = {}
        with patch.object(web_data, "chat", side_effect=slow_chat):
            def first_post():
                box["result"] = self._post("/api/chat", {
                    "message": "你好", "client_id": "cli-a",
                    "message_id": "msg-pending-1"})

            thread = threading.Thread(target=first_post, daemon=True)
            thread.start()
            self.assertTrue(entered.wait(3), "chat 未进入处理")
            status, pending = self._get_json(
                "/api/chat/status?client_id=cli-a&message_id=msg-pending-1")
            self.assertEqual(status, 200)
            self.assertEqual(pending["status"], "pending")
            self.assertTrue(pending.get("pending"))

            # pending 期间重复 POST 同 message_id：返回 pending，不触发第二次执行
            dup_status, dup = self._post("/api/chat", {
                "message": "你好", "client_id": "cli-a",
                "message_id": "msg-pending-1"})
            self.assertEqual(dup_status, 202)
            self.assertTrue(dup["pending"])
            self.assertEqual(len(calls), 1)

            release.set()
            thread.join(5)
            self.assertEqual(box["result"][0], 200)
            self.assertEqual(box["result"][1]["reply"], "拉回的成功回复")

            # done 后按原消息 ID 拉回
            status, done = self._get_json(
                "/api/chat/status?client_id=cli-a&message_id=msg-pending-1")
            self.assertEqual(status, 200)
            self.assertEqual(done["status"], "done")
            self.assertTrue(done["result"]["replayed"])
            self.assertEqual(done["result"]["reply"], "拉回的成功回复")
            self.assertEqual(done["message_id"], "msg-pending-1")

            # done 后重复 POST 命中缓存，不重新执行
            replay_status, replay = self._post("/api/chat", {
                "message": "你好", "client_id": "cli-a",
                "message_id": "msg-pending-1"})
            self.assertEqual(replay_status, 200)
            self.assertTrue(replay["replayed"])
            self.assertEqual(replay["reply"], "拉回的成功回复")
            self.assertEqual(len(calls), 1)

            # 不同 client_id 不能拉到别人的结果
            _, other = self._get_json(
                "/api/chat/status?client_id=cli-b&message_id=msg-pending-1")
            self.assertEqual(other["status"], "missing")

    def test_error_state_cached_and_pullable(self):
        with patch.object(web_data, "chat",
                          side_effect=web_data.WebError("模拟失败")) as mocked:
            status, payload = self._post("/api/chat", {
                "message": "坏请求", "client_id": "cli-e",
                "message_id": "msg-err-1"})
            self.assertEqual(status, 400)
            self.assertFalse(payload["ok"])
            _, snapshot = self._get_json(
                "/api/chat/status?client_id=cli-e&message_id=msg-err-1")
            self.assertEqual(snapshot["status"], "error")
            self.assertIn("模拟失败", snapshot["error"]["message"])
            # 同 message_id 再次 POST 直接返回缓存错误，不重新执行
            status2, payload2 = self._post("/api/chat", {
                "message": "坏请求", "client_id": "cli-e",
                "message_id": "msg-err-1"})
            self.assertEqual(status2, 400)
            self.assertIn("模拟失败", payload2["error"]["message"])
            self.assertEqual(mocked.call_count, 1)

    def test_status_requires_valid_message_id(self):
        try:
            urllib.request.urlopen(
                self.base + "/api/chat/status?message_id=", timeout=20)
            self.fail("缺少 message_id 应返回 400")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)

    def test_ttl_cleanup_and_max_entries_prefer_keeping_pending(self):
        server = self.server
        self.assertEqual(chat_message_id("msg-abc_1.2:3"), "msg-abc_1.2:3")
        self.assertEqual(chat_message_id("bad id /路径"), "")
        self.assertEqual(chat_message_id("x" * 129), "")

        server.chat_result_begin("web:cli", "m1")
        server.chat_result_finish("web:cli", "m1",
                                  payload={"ok": True, "reply": "hi"})
        snapshot = server.chat_result_get("web:cli", "m1")
        self.assertEqual(snapshot["state"], "done")
        snapshot["payload"]["reply"] = "tampered"
        self.assertEqual(server.chat_result_get("web:cli", "m1")["payload"]["reply"],
                         "hi")
        server._chat_results[("web:cli", "m1")]["updated_at"] = (
            time.time() - CHAT_RESULT_TTL_SEC - 5)
        self.assertIsNone(server.chat_result_get("web:cli", "m1"))
        self.assertNotIn(("web:cli", "m1"), server._chat_results)

        with patch.object(web_server, "CHAT_RESULT_MAX_ENTRIES", 2):
            server.chat_result_begin("web:cli", "p-pending")
            server.chat_result_finish("web:cli", "d-1",
                                      payload={"ok": True, "reply": "one"})
            server.chat_result_finish("web:cli", "d-2",
                                      payload={"ok": True, "reply": "two"})
            keys = set(server._chat_results)
            self.assertIn(("web:cli", "p-pending"), keys)
            self.assertNotIn(("web:cli", "d-1"), keys)
            self.assertIn(("web:cli", "d-2"), keys)
            # 更新已存在的终态条目不应误淘汰别的 pending
            server.chat_result_finish("web:cli", "d-2",
                                      payload={"ok": True, "reply": "two2"})
            self.assertIn(("web:cli", "p-pending"), server._chat_results)
            self.assertIn(("web:cli", "d-2"), server._chat_results)


class ChatPullFrontendTests(unittest.TestCase):
    def test_page_pullback_wiring_and_no_blind_retry(self):
        for marker in (
                "/api/chat/status", "message_id:messageId", "newChatMessageId",
                "chatStatusPath", "waitForChatResult", "resumePendingChatPull",
                "wakeChatPull", "savePendingChat", "clearPendingChat",
                "CHAT_STATUS_POLL_MAX_MS", "CHAT_PENDING_KEY",
                "wakeChatPull();"):
            self.assertIn(marker, PAGE, marker)
        start = PAGE.index("async function sendChatMessage(")
        end = PAGE.index('$("#chat-form").onsubmit', start)
        block = PAGE[start:end]
        # POST 只发一次：断线/超时后走状态拉回，不盲目重试 POST
        self.assertEqual(block.count('api("/api/chat"'), 1)
        self.assertIn("message_id:messageId", block)
        self.assertIn("waitForChatResult", block)
        self.assertIn("clearPendingChat(messageId)", block)
        self.assertIn("setChatSending(false)", block)
        self.assertNotIn("setInterval", block)

    def test_node_pull_helpers_pending_done_error_and_missing(self):
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const helperStart = src.indexOf('const CHAT_THINKING_TEXT =');
const helperEnd = src.indexOf('function renderChatAttachments(){', helperStart);
const pullStart = src.indexOf('function savePendingChat(');
const pullEnd = src.indexOf('async function finishChatSuccess(', pullStart);
if (helperStart < 0 || helperEnd < 0 || pullStart < 0 || pullEnd < 0)
  throw new Error('chat pull helper slice missing');
const code = src.slice(helperStart, helperEnd) + '\n' + src.slice(pullStart, pullEnd);
const realSetTimeout = setTimeout;
function fastTimeout(fn) { return realSetTimeout(fn, 0); }
const store = {};
const localStorage = {
  setItem: (k, v) => { store[k] = String(v); },
  getItem: (k) => (k in store ? store[k] : null),
  removeItem: (k) => { delete store[k]; }
};
const apiFactory = (states) => {
  const calls = [];
  const api = async (path, options) => {
    calls.push({path, options});
    if (!states.length) return {status: 'missing'};
    const next = states.shift();
    if (next && next.throw) throw new Error(next.throw);
    return next;
  };
  return {api, calls};
};
const load = (api) => new Function(
  'api', 'state', 'setTimeout', 'clearTimeout', 'localStorage', 'navigator',
  code + '; return {newChatMessageId, chatStatusPath, waitForChatResult, savePendingChat, readPendingChat, clearPendingChat};'
)(api, {CLIENT_ID: 'cli/1'}, fastTimeout, () => {}, localStorage, {onLine: true});
(async () => {
  const out = {};
  const first = load(async () => ({}));
  const id1 = first.newChatMessageId();
  const id2 = first.newChatMessageId();
  out.idOk = typeof id1 === 'string' && id1.indexOf('msg-') === 0 && id1 !== id2;
  out.path = first.chatStatusPath('msg 1', 'cli/1');
  first.savePendingChat('msg-pending');
  out.pendingSaved = first.readPendingChat();
  first.clearPendingChat('msg-pending');
  out.pendingCleared = first.readPendingChat();

  const okFlow = apiFactory([
    {status: 'pending'},
    {status: 'pending'},
    {status: 'done', result: {ok: true, reply: 'PULLED', replayed: true}}
  ]);
  const flow = load(okFlow.api);
  out.pulled = await flow.waitForChatResult('msg-1', {maxMs: 5000});
  out.pullCalls = okFlow.calls.length;
  out.pullPath = okFlow.calls[0].path;

  const errFlow = apiFactory([{status: 'error', error: {message: 'boom'}}]);
  try {
    await load(errFlow.api).waitForChatResult('msg-2', {maxMs: 5000});
    out.error = '';
  } catch (err) { out.error = err.message; }

  const missFlow = apiFactory([{status: 'missing'}]);
  try {
    await load(missFlow.api).waitForChatResult('msg-3', {maxMs: 5000});
    out.missing = '';
  } catch (err) { out.missing = err.message; }

  // 网络失败后恢复：先异常再 pending 再 done
  const netFlow = apiFactory([
    {throw: 'offline'},
    {status: 'pending'},
    {status: 'done', result: {ok: true, reply: 'AFTER-NET'}}
  ]);
  out.recovered = await load(netFlow.api).waitForChatResult('msg-4', {maxMs: 5000});
  process.stdout.write(JSON.stringify(out));
})().catch((err) => { console.error(err && err.stack || err); process.exit(1); });
"""
        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / "page_source.js"
            js_path.write_text(PAGE, encoding="utf-8", newline="\n")
            harness_path = Path(tmp) / "chat_pull.js"
            harness_path.write_text(harness, encoding="utf-8", newline="\n")
            cp = subprocess.run([NODE, str(harness_path), str(js_path)],
                                capture_output=True, text=True,
                                encoding="utf-8", errors="replace",
                                timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        result = json.loads(cp.stdout)
        self.assertTrue(result["idOk"])
        self.assertEqual(result["path"],
                         "/api/chat/status?message_id=msg%201&client_id=cli%2F1")
        self.assertEqual(result["pendingSaved"]["id"], "msg-pending")
        self.assertIsNone(result["pendingCleared"])
        self.assertEqual(result["pulled"]["reply"], "PULLED")
        self.assertEqual(result["pullCalls"], 3)
        self.assertIn("message_id=msg-1", result["pullPath"])
        self.assertIn("client_id=cli%2F1", result["pullPath"])
        self.assertEqual(result["error"], "boom")
        self.assertIn("未找到这条消息的处理结果", result["missing"])
        self.assertEqual(result["recovered"]["reply"], "AFTER-NET")


if __name__ == "__main__":
    unittest.main(verbosity=2)
