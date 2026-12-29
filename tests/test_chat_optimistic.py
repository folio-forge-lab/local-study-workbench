# -*- coding: utf-8 -*-
"""网页 AI 助手乐观更新与思考占位气泡的前端接线测试。"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(ROOT))

from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()

NODE = shutil.which("node")


class ChatOptimisticPageTests(unittest.TestCase):
    def test_page_markers_and_optimistic_send_order(self) -> None:
        for marker in (
                'id="chat-send-btn"',
                "正在思考主人的问题喵......",
                "chat-thinking", "chat-error", "chat-msg-attachments",
                "chat-msg-att-thumb", "chat-msg-att-name",
                "data-chat-optimistic", "chatBreathe",
                "appendChatOptimisticUser", "appendChatThinking",
                "replaceChatPlaceholderError", "setChatSending",
                "normalizeChatSendText", "chatAttachmentPreviewItem",
                "chatErrorBubbleText", "state.CHAT_SENDING",
                "timeoutMs:CHAT_REQUEST_TIMEOUT_MS",
                "clearChatAttachments({keepUrls: true})",
                "loadChat({fromSend: true})", "Promise.race"):
            self.assertIn(marker, PAGE, marker)
        # 防重复改为严格 in-flight 语义：不再使用 1.5s 定时去重窗口
        self.assertNotIn("CHAT_LAST_SEND", PAGE)
        self.assertNotIn("CHAT_DEDUPE_WINDOW_MS", PAGE)
        start = PAGE.index("async function sendChatMessage(")
        end = PAGE.index('$("#chat-form").onsubmit', start)
        block = PAGE[start:end]
        request_at = block.index('api("/api/chat"')
        self.assertLess(block.index("if(state.CHAT_SENDING) return;"), request_at)
        self.assertLess(block.index("setChatSending(true)"), request_at)
        self.assertLess(block.index("clearChatAttachments({keepUrls: true})"),
                        request_at)
        self.assertLess(block.index("appendChatOptimisticUser"), request_at)
        self.assertLess(block.index("appendChatThinking"), request_at)
        self.assertLess(block.index("appendChatOptimisticUser"),
                        block.index("appendChatThinking"))
        self.assertLess(block.index("setChatSending(true)"), request_at)
        self.assertIn("Promise.race", block)
        self.assertIn("replaceChatPlaceholderError", block)
        self.assertIn("setChatSending(false)", block)
        load_start = PAGE.index("async function loadChat(options){")
        load_end = PAGE.index("async function sendChatMessage(", load_start)
        load_block = PAGE[load_start:load_end]
        self.assertIn("if(state.CHAT_SENDING && !options.fromSend) return false;",
                      load_block)
        self.assertIn("return true;", load_block)
        submit_block = PAGE[PAGE.index('$("#chat-form").onsubmit'):]
        self.assertIn("if(state.CHAT_SENDING) return;", submit_block)

    def test_pure_chat_helpers_in_node(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('const CHAT_THINKING_TEXT =');
const end = src.indexOf('function renderChatAttachments(){', start);
if (start < 0 || end < 0) throw new Error('chat helper block missing');
const api = new Function(src.slice(start, end) + '; return {'
  + 'CHAT_THINKING_TEXT, normalizeChatSendText, chatAttachmentPreviewItem, chatErrorBubbleText'
  + '};')();
process.stdout.write(JSON.stringify({
  thinking: api.CHAT_THINKING_TEXT,
  empty: api.normalizeChatSendText(''),
  spaces: api.normalizeChatSendText('  你好  '),
  image: api.chatAttachmentPreviewItem({name: 'hw.png', mime: 'image/png',
    preview_url: '/api/assistant/attachments/att-1/preview'}),
  file: api.chatAttachmentPreviewItem({name: 'hw.pdf', mime: 'application/pdf'}),
  timeout: api.chatErrorBubbleText(new Error('请求超时')),
  fallback: api.chatErrorBubbleText({})
}));
"""
        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / "page_source.js"
            js_path.write_text(PAGE, encoding="utf-8", newline="\n")
            harness_path = Path(tmp) / "chat_optimistic.js"
            harness_path.write_text(harness, encoding="utf-8", newline="\n")
            cp = subprocess.run([NODE, str(harness_path), str(js_path)],
                                capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        result = json.loads(cp.stdout)
        self.assertEqual(result["thinking"], "正在思考主人的问题喵......")
        self.assertEqual(result["empty"], "请查看附件")
        self.assertEqual(result["spaces"], "你好")
        self.assertTrue(result["image"]["isImage"])
        self.assertEqual(
            result["image"]["src"],
            "/api/assistant/attachments/att-1/preview")
        self.assertFalse(result["file"]["isImage"])
        self.assertEqual(result["file"]["name"], "hw.pdf")
        self.assertIn("请求超时", result["timeout"])
        self.assertIn("请稍后重试", result["timeout"])
        self.assertIn("网络异常或服务暂不可用", result["fallback"])

    def test_inline_scripts_syntax(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        scripts = re.findall(r"<script[^>]*>(.*?)</script>", PAGE, re.S)
        self.assertTrue(scripts)
        with tempfile.TemporaryDirectory() as tmp:
            for index, script in enumerate(scripts):
                target = Path(tmp) / ("inline_%d.js" % index)
                target.write_text(script, encoding="utf-8", newline="\n")
                cp = subprocess.run([NODE, "--check", str(target)],
                                    capture_output=True, text=True,
                                    encoding="utf-8", errors="replace",
                                    timeout=60)
                self.assertEqual(cp.returncode, 0, cp.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
