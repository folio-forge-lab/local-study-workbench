# -*- coding: utf-8 -*-
"""网页 AI 助手附件上传、邮件草稿状态机与前端交互接线测试。"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo  # noqa: E402
from src.common.llm import create_client  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.gateway import assistant as assistant_ops  # noqa: E402
from src.gateway.router import CommandRouter  # noqa: E402
from src.gateway.server import create_server  # noqa: E402
from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))
NODE = shutil.which("node")
GATEWAY_TOKEN = "demo-" + "gateway-token"
PNG_A = b"\x89PNG\r\n\x1a\n" + b"page-one" * 12
PNG_B = b"\x89PNG\r\n\x1a\n" + b"page-two" * 12
PNG_C = b"\x89PNG\r\n\x1a\n" + b"page-three" * 12


def multipart_body(files, boundary="----folioassistantboundary"):
    chunks = []
    for index, (name, data, ctype) in enumerate(files):
        chunks.append(("--%s\r\n" % boundary).encode("utf-8"))
        chunks.append(
            ('Content-Disposition: form-data; name="file%d"; filename="%s"\r\n'
             % (index, name)).encode("utf-8"))
        chunks.append(("Content-Type: %s\r\n\r\n" % ctype).encode("utf-8"))
        chunks.append(bytes(data))
        chunks.append(b"\r\n")
    chunks.append(("--%s--\r\n" % boundary).encode("utf-8"))
    return b"".join(chunks), "multipart/form-data; boundary=" + boundary


class FakeMailHook:
    """测试用 MailDraftManager 钩子：行为与跨端共享实现保持一致。"""

    def __init__(self) -> None:
        self.drafts: dict[tuple[str, str], dict[str, Any]] = {}
        self.sent: list[dict[str, Any]] = []
        self.confirm_calls = 0

    @staticmethod
    def _key(channel, session_id):
        return (str(channel or "web"), str(session_id or "default"))

    @staticmethod
    def _preview(draft):
        names = [item.get("name") for item in draft.get("attachments") or []]
        lines = ["📧 待确认：发送邮件",
                 "收件人：%s" % (draft.get("to") or "待填写"),
                 "主题：%s" % (draft.get("subject") or "（未填写主题）")]
        if names:
            lines.append("附件：共 %d 个文件（%s）"
                         % (len(names), "、".join(names[:8])))
        else:
            lines.append("附件：无")
        return "\n".join(lines)

    def create_draft(self, channel, session_id, *, to="", subject="", body="",
                     attachments=None, workspace_root=None):
        key = self._key(channel, session_id)
        draft = {
            "id": "mail-test-%d" % (len(self.drafts) + len(self.sent) + 1),
            "kind": "email", "to": str(to or ""), "subject": str(subject or ""),
            "body": str(body or ""),
            "attachments": [dict(item) for item in (attachments or [])
                            if isinstance(item, Mapping)],
            "ttl": 300.0,
        }
        draft["preview"] = self._preview(draft)
        self.drafts[key] = draft
        return dict(draft)

    def get_draft(self, channel, session_id, *, workspace_root=None):
        draft = self.drafts.get(self._key(channel, session_id))
        return dict(draft) if draft else None

    def update_draft(self, channel, session_id, patch, *, workspace_root=None):
        key = self._key(channel, session_id)
        draft = self.drafts.get(key)
        if not draft:
            return None
        patch = patch if isinstance(patch, Mapping) else {}
        for field in ("to", "subject", "body"):
            if field in patch and patch[field] is not None:
                draft[field] = str(patch[field])
        if "attachments" in patch and patch["attachments"] is not None:
            draft["attachments"] = [dict(item) for item in patch["attachments"]]
        items = list(draft.get("attachments") or [])
        for add in patch.get("add_attachments") or []:
            if not isinstance(add, Mapping):
                continue
            if not any(item.get("path") == add.get("path") for item in items):
                items.append(dict(add))
        removals = patch.get("remove_attachments") or []
        if removals:
            tokens = {str(item).strip() for item in removals if str(item).strip()}
            items = [item for item in items
                     if item.get("id") not in tokens
                     and item.get("path") not in tokens
                     and item.get("name") not in tokens]
        draft["attachments"] = items
        draft["preview"] = self._preview(draft)
        return dict(draft)

    def confirm_draft(self, channel, session_id, *, workspace_root=None):
        self.confirm_calls += 1
        key = self._key(channel, session_id)
        draft = self.drafts.get(key)
        if not draft:
            return {"ok": False, "code": "missing", "blocked": False,
                    "sent": False, "message": "当前没有待确认的草稿。",
                    "reason": "当前没有待确认的草稿。", "draft": None}
        body = str(draft.get("body") or "")
        attachments = draft.get("attachments") or []
        if not draft.get("to") or not draft.get("subject") or not body:
            reason = "❌ 邮件草稿缺少收件人/主题/正文，请回复修改意见补齐。"
            return {"ok": False, "code": "incomplete", "blocked": False,
                    "sent": False, "message": reason, "reason": reason,
                    "draft": dict(draft), "preview": draft.get("preview", "")}
        if re.search(r"附件|attach", body, re.I) and not attachments:
            hint = "直接发送作业图片即可自动挂载到当前草稿，或回复「取消」放弃"
            return {"ok": False, "code": "attachment_required",
                    "blocked": True, "sent": False, "message": hint,
                    "reason": hint, "draft": dict(draft),
                    "preview": draft.get("preview", "")}
        self.sent.append(dict(draft))
        self.drafts.pop(key, None)
        suffix = ("（含附件 %d 个）" % len(attachments)) if attachments else ""
        return {"ok": True, "sent": True, "blocked": False, "code": "sent",
                "message": "✅ 邮件已发送：%s · %s%s"
                % (draft["to"], draft["subject"], suffix),
                "reason": "", "draft": dict(draft),
                "preview": draft.get("preview", "")}

    def cancel_draft(self, channel, session_id, *, workspace_root=None):
        removed = self.drafts.pop(self._key(channel, session_id), None)
        return {"ok": True, "cancelled": bool(removed), "draft": None,
                "message": "[已取消] 本次待确认邮件草稿未发送。"
                if removed else "当前没有待确认的邮件草稿。"}


class RecordingLLM:
    mode = "stub"

    def __init__(self, replies=None) -> None:
        self.replies = list(replies or [])
        self.calls: list[dict[str, Any]] = []

    def complete(self, prompt: str, *, system: str = "") -> str:
        return self.complete_messages([{"role": "user", "content": prompt}],
                                      system=system)

    def complete_messages(self, messages, *, system: str = "",
                          attachments=None) -> str:
        self.calls.append({
            "messages": list(messages), "system": system,
            "attachments": list(attachments or []),
        })
        reply = self.replies.pop(0) if self.replies else {
            "mode": "chat", "reply": "默认回复"}
        if isinstance(reply, dict):
            return json.dumps(reply, ensure_ascii=False)
        return str(reply)


def _chat_test_image() -> bytes:
    return PNG_A


class GatewayAssistantTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.hook = FakeMailHook()
        self.llm = RecordingLLM()
        self.server = create_server(
            self.wb, host="localhost", port=0, token=GATEWAY_TOKEN,
            llm=self.llm, mail_hook=self.hook)
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://%s:%d" % (LOOPBACK, self.server.server_address[1])
        self.auth = {"Authorization": "Bearer " + GATEWAY_TOKEN}

    def _post(self, path, payload, *, auth=True):
        headers = {"Content-Type": "application/json", **(self.auth if auth else {})}
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(
                    response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def _upload(self, files):
        body, content_type = multipart_body(files)
        request = urllib.request.Request(
            self.base + "/api/assistant/attachments", data=body,
            headers={"Content-Type": content_type, **self.auth}, method="POST")
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_attachment_upload_multipart_preview_and_auth(self) -> None:
        body, content_type = multipart_body([
            ("hw1.png", PNG_A, "image/png"),
            ("hw2.png", PNG_B, "image/png"),
        ])
        request = urllib.request.Request(
            self.base + "/api/assistant/attachments", data=body,
            headers={"Content-Type": content_type}, method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=20)
        self.assertEqual(ctx.exception.code, 401)

        result = self._upload([("hw1.png", PNG_A, "image/png"),
                               ("hw2.png", PNG_B, "image/png")])
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["attachment_ids"]), 2)
        first = result["attachments"][0]
        self.assertEqual(first["name"], "hw1.png")
        self.assertRegex(first["preview_url"],
                         r"^/api/assistant/attachments/att-[0-9a-f]{16}/preview$")
        self.assertTrue(Path(first["path"]).is_absolute())
        self.assertTrue(Path(first["path"]).is_file())
        self.assertEqual(Path(first["path"]).read_bytes(), PNG_A)
        request = urllib.request.Request(self.base + first["preview_url"],
                                         headers=self.auth)
        with urllib.request.urlopen(request, timeout=20) as response:
            self.assertEqual(response.headers.get("Content-Type"), "image/png")
            self.assertEqual(response.read(), PNG_A)
        # 非 multipart 请求返回 400
        code, payload = self._post("/api/assistant/attachments",
                                   {"not": "multipart"})
        self.assertEqual(code, 400)
        self.assertFalse(payload["ok"])

    def test_chat_draft_with_attachments_update_block_and_send(self) -> None:
        uploaded = self._upload([("hw1.png", PNG_A, "image/png"),
                                 ("hw2.png", PNG_B, "image/png")])
        ids = uploaded["attachment_ids"]
        self.llm.replies[:] = [{
            "mode": "tool", "tool": "draft_email",
            "args": {"to": "导师", "subject": "线代作业（共 2 页）",
                     "body": "老师您好，附件共 2 页作业图片，请查收。"},
        }]
        status, payload = self._post("/api/bot/command", {
            "text": "把这两张作业图发给导师",
            "session": "s1", "attachment_ids": ids,
        })
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        draft = payload["mail_draft"]
        self.assertEqual(draft["to"], "导师")
        self.assertEqual(draft["attachment_count"], 2)
        self.assertEqual([item["id"] for item in draft["attachments"]], ids)
        self.assertTrue(all(item["preview_url"] for item in draft["attachments"]))
        self.assertEqual(draft["warning"], "")
        call = self.llm.calls[-1]
        self.assertEqual(len(call["attachments"]), 2)
        system = call["system"]
        self.assertIn("本次上传附件", system)
        self.assertIn("hw1.png", system)
        self.assertIn("draft_email", system)

        # 更新草稿：修改主题、追加第三张、移除第一张
        code, updated = self._post("/api/assistant/mail_draft/update", {
            "session": "s1", "subject": "线代作业（终稿）"})
        self.assertEqual(code, 200)
        self.assertTrue(updated["ok"])
        self.assertEqual(updated["mail_draft"]["subject"], "线代作业（终稿）")
        self.assertEqual(updated["mail_draft"]["attachment_count"], 2)
        third = self._upload([("hw3.png", PNG_C, "image/png")])
        code, updated = self._post("/api/assistant/mail_draft/update", {
            "session": "s1", "add_attachment_ids": third["attachment_ids"]})
        self.assertEqual(updated["mail_draft"]["attachment_count"], 3)
        code, updated = self._post("/api/assistant/mail_draft/update", {
            "session": "s1", "remove_attachment_ids": [ids[0]]})
        self.assertEqual(updated["mail_draft"]["attachment_count"], 2)
        self.assertNotIn(ids[0],
                         [item["id"] for item in updated["mail_draft"]["attachments"]])

        # 正常确认发送：复用发信器并清空草稿
        code, sent = self._post("/api/assistant/mail_draft/confirm",
                                {"session": "s1"})
        self.assertEqual(code, 200)
        self.assertTrue(sent["ok"])
        self.assertTrue(sent["sent"])
        self.assertIn("已发送", sent["message"])
        self.assertEqual(len(self.hook.sent), 1)
        self.assertEqual(len(self.hook.sent[0]["attachments"]), 2)
        self.assertNotIn(("web", "s1"), self.hook.drafts)

        # 空附件硬拦截：正文提到附件但无附件 → 不发送、保留草稿、提示单次
        self.llm.replies[:] = [{
            "mode": "tool", "tool": "draft_email",
            "args": {"to": "导师", "subject": "带附件作业",
                     "body": "老师您好，详见附件。"},
        }]
        status, payload = self._post("/api/bot/command", {
            "text": "给导师发邮件提交作业", "session": "s2"})
        draft2 = payload["mail_draft"]
        self.assertEqual(draft2["attachment_count"], 0)
        self.assertTrue(draft2["needs_attachment"])
        self.assertIn("附件", draft2["warning"])
        before_calls = self.hook.confirm_calls
        code, blocked = self._post("/api/assistant/mail_draft/confirm",
                                   {"session": "s2"})
        self.assertEqual(code, 200)
        self.assertFalse(blocked["ok"])
        self.assertTrue(blocked["blocked"])
        self.assertFalse(blocked["sent"])
        self.assertEqual(blocked["code"], "attachment_required")
        self.assertEqual(blocked["message"], assistant_ops.WEB_EMPTY_ATTACHMENT_HINT)
        self.assertEqual(self.hook.confirm_calls, before_calls + 1)
        self.assertEqual(len(self.hook.sent), 1)
        self.assertIn(("web", "s2"), self.hook.drafts)
        self.assertIsNotNone(blocked["mail_draft"])
        self.assertTrue(blocked["mail_draft"]["needs_attachment"])
        # 补附件后确认发送（确认前可带上编辑后的字段）
        code, updated = self._post("/api/assistant/mail_draft/update", {
            "session": "s2", "add_attachment_ids": third["attachment_ids"],
            "body": "老师您好，附件是本次作业图片，请查收。"})
        self.assertEqual(updated["mail_draft"]["attachment_count"], 1)
        code, sent2 = self._post("/api/assistant/mail_draft/confirm", {
            "session": "s2", "body": "老师您好，附件是本次作业图片，请查收。",
            "subject": "带附件作业（终稿）"})
        self.assertTrue(sent2["ok"])
        self.assertTrue(sent2["sent"])
        self.assertEqual(len(self.hook.sent), 2)
        self.assertEqual(self.hook.sent[1]["subject"], "带附件作业（终稿）")

    def test_natural_language_update_confirm_cancel_in_chat(self) -> None:
        uploaded = self._upload([("hw1.png", PNG_A, "image/png")])
        ids = uploaded["attachment_ids"]

        def make_draft(session):
            self.llm.replies[:] = [{
                "mode": "tool", "tool": "draft_email",
                "args": {"to": "导师", "subject": "初稿",
                         "body": "老师您好，附件请查收。"},
            }]
            status, payload = self._post("/api/bot/command", {
                "text": "把图片发给导师", "session": session,
                "attachment_ids": ids})
            self.assertTrue(payload["mail_draft"]["attachments"])
            return payload["mail_draft"]

        # 口语修改：LLM 返回 mail_update 工具，宿主复用草稿状态机
        make_draft("nl1")
        self.llm.replies[:] = [{
            "mode": "tool", "tool": "mail_update",
            "args": {"subject": "修改后的主题"}}]
        status, payload = self._post("/api/bot/command", {
            "text": "主题改成修改后的主题", "session": "nl1"})
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["mail_draft"]["subject"], "修改后的主题")
        self.assertEqual(payload["mail_draft"]["attachment_count"], 1)
        self.assertIn("当前待确认邮件草稿", self.llm.calls[-1]["system"])

        # 精确「确认」快速通道：不调用 LLM，直接发送
        calls_before = len(self.llm.calls)
        status, payload = self._post("/api/bot/command", {
            "text": "确认", "session": "nl1"})
        self.assertTrue(payload["ok"])
        self.assertIn("已发送", payload["message"])
        self.assertEqual(len(self.llm.calls), calls_before)
        self.assertEqual(len(self.hook.sent), 1)

        # 口语确认：LLM 返回 mail_confirm
        make_draft("nl2")
        self.llm.replies[:] = [{
            "mode": "tool", "tool": "mail_confirm", "args": {}}]
        status, payload = self._post("/api/bot/command", {
            "text": "就这样发出去吧", "session": "nl2"})
        self.assertTrue(payload["result"]["sent"])
        self.assertEqual(len(self.hook.sent), 2)

        # 口语取消：LLM 返回 mail_cancel，草稿清空且不发送
        make_draft("nl3")
        self.llm.replies[:] = [{
            "mode": "tool", "tool": "mail_cancel", "args": {}}]
        status, payload = self._post("/api/bot/command", {
            "text": "先不要发了", "session": "nl3"})
        self.assertTrue(payload["ok"])
        self.assertNotIn(("web", "nl3"), self.hook.drafts)
        self.assertEqual(len(self.hook.sent), 2)

        # 无草稿时取消提示
        code, cancelled = self._post("/api/assistant/mail_draft/cancel",
                                     {"session": "nl3"})
        self.assertTrue(cancelled["ok"])
        self.assertFalse(cancelled["cancelled"])


class WebAssistantTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.hook = FakeMailHook()
        self.llm = RecordingLLM()
        patcher = patch("src.gateway.router.resolve_llm",
                        return_value=self.llm)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = create_web_server(self.wb, host="localhost", port=0,
                                        mail_hook=self.hook)
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://%s:%d" % (LOOPBACK, self.server.server_address[1])

    def _post(self, path, payload):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(
                    response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def _get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=30) as response:
            return response.status, response.read(), response.headers

    def _upload(self, files):
        body, content_type = multipart_body(files)
        request = urllib.request.Request(
            self.base + "/api/assistant/attachments", data=body,
            headers={"Content-Type": content_type}, method="POST")
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_web_upload_preview_chat_and_draft_ops(self) -> None:
        uploaded = self._upload([("hw1.png", PNG_A, "image/png"),
                                 ("hw2.png", PNG_B, "image/png")])
        ids = uploaded["attachment_ids"]
        preview_url = uploaded["attachments"][0]["preview_url"]
        status, body, headers = self._get(preview_url)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "image/png")
        self.assertEqual(body, PNG_A)

        self.llm.replies[:] = [{
            "mode": "tool", "tool": "draft_email",
            "args": {"to": "导师", "subject": "网页作业",
                     "body": "老师您好，附件是网页上传的作业。"},
        }]
        status, payload = self._post("/api/chat", {
            "message": "把这两张图片发给导师", "client_id": "c1",
            "attachment_ids": ids})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        draft = payload["mail_draft"]
        self.assertEqual(draft["attachment_count"], 2)
        self.assertEqual([item["id"] for item in draft["attachments"]], ids)
        self.assertEqual(len(self.llm.calls[-1]["attachments"]), 2)

        # 聊天历史接口恢复活跃草稿卡片数据
        status, raw, _headers = self._get("/api/chat?client_id=c1")
        history = json.loads(raw.decode("utf-8"))
        self.assertIsNotNone(history["mail_draft"])
        self.assertEqual(history["mail_draft"]["subject"], "网页作业")

        # 编辑正文提到附件 → 删除全部附件 → 前端/后端硬拦截
        code, updated = self._post("/api/assistant/mail_draft/update", {
            "client_id": "c1", "body": "老师您好，详见附件。",
            "remove_attachment_ids": ids})
        self.assertEqual(code, 200)
        self.assertTrue(updated["ok"])
        self.assertEqual(updated["mail_draft"]["attachment_count"], 0)
        self.assertTrue(updated["mail_draft"]["needs_attachment"])
        self.assertIn("正文提到「附件」", updated["mail_draft"]["warning"])
        code, blocked = self._post("/api/assistant/mail_draft/confirm", {
            "client_id": "c1"})
        self.assertFalse(blocked["ok"])
        self.assertTrue(blocked["blocked"])
        self.assertFalse(blocked["sent"])
        self.assertEqual(blocked["message"],
                         assistant_ops.WEB_EMPTY_ATTACHMENT_HINT)
        self.assertEqual(self.hook.sent, [])
        self.assertIn(("web", "web:c1"), self.hook.drafts)

        # 补上传第三张并更新正文 → 确认发送成功
        third = self._upload([("hw3.png", PNG_C, "image/png")])
        code, updated = self._post("/api/assistant/mail_draft/update", {
            "client_id": "c1", "add_attachment_ids": third["attachment_ids"],
            "body": "老师您好，附件共 3 页作业，请查收。"})
        self.assertEqual(updated["mail_draft"]["attachment_count"], 1)
        self.assertEqual(updated["mail_draft"]["warning"], "")
        code, sent = self._post("/api/assistant/mail_draft/confirm", {
            "client_id": "c1"})
        self.assertTrue(sent["ok"])
        self.assertTrue(sent["sent"])
        self.assertEqual(len(self.hook.sent), 1)
        status, raw, _headers = self._get("/api/chat?client_id=c1")
        self.assertIsNone(json.loads(raw.decode("utf-8"))["mail_draft"])

    def test_web_chat_rejects_missing_hook_clearly(self) -> None:
        result = assistant_ops.handle_mail_draft(
            self.wb, None, "confirm", {"session": "web:x"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "mail_unavailable")


class FrontendAssistantTests(unittest.TestCase):
    def test_page_contains_attachment_and_mail_draft_card_markers(self) -> None:
        for marker in (
                "chat-attach-input", "chat-attach-btn", "chat-attachment-strip",
                "data-chat-att-remove", "已选 ${CHAT_ATTACHMENTS.length} 个附件",
                "/api/assistant/attachments", "/api/assistant/mail_draft/",
                "mail-draft-card", "MailDraftCard", "data-md-to",
                "data-md-subject", "data-md-body", "data-md-confirm",
                "data-md-remove", "data-md-add", "data-md-save", "data-md-cancel",
                "mailDraftNeedsAttachment", "renderMailDraftCard",
                "mailDraftRequest", "clipboardData.items", "dragover",
                "请先添加附件后再确认发送"):
            self.assertIn(marker, PAGE, marker)

    def test_mail_draft_validation_helper(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('function mailDraftNeedsAttachment(draft){');
const end = src.indexOf('function removeMailDraftCards(){', start);
if (start < 0 || end < 0) throw new Error('mail draft helper block missing');
eval(src.slice(start, end));
process.stdout.write(JSON.stringify({
  empty: mailDraftNeedsAttachment({body: '老师您好，详见附件。', attachments: []}),
  filled: mailDraftNeedsAttachment({body: '老师您好，详见附件。',
    attachments: [{id: 'att-1', name: 'hw1.png'}]}),
  noMention: mailDraftNeedsAttachment({body: '见信好', attachments: []}),
  english: mailDraftNeedsAttachment({body: 'see attached', attachments: []})
}));
"""
        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / "page_source.js"
            js_path.write_text(PAGE, encoding="utf-8", newline="\n")
            harness_path = Path(tmp) / "mail_card.js"
            harness_path.write_text(harness, encoding="utf-8", newline="\n")
            cp = subprocess.run([NODE, str(harness_path), str(js_path)],
                                capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        result = json.loads(cp.stdout)
        self.assertTrue(result["empty"])
        self.assertFalse(result["filled"])
        self.assertFalse(result["noMention"])
        self.assertTrue(result["english"])


class LLMAttachmentTransportTests(unittest.TestCase):
    def test_cli_client_forwards_attachment_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "hw1.png"
            image.write_bytes(PNG_A)
            script = ("import sys; "
                      "print('|'.join(sys.argv[1:]))")
            client = create_client({
                "enabled": True, "mode": "cli",
                "cli": {"command": [sys.executable, "-c", script],
                        "timeout": 20}})
            reply = client.complete_messages(
                [{"role": "user", "content": "看看这两页"}],
                attachments=[str(image)])
        self.assertEqual(reply, "--attachment|" + str(image))

    def test_http_client_sends_image_data_url(self) -> None:
        requests: list[dict[str, Any]] = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                requests.append(body)
                data = json.dumps({
                    "choices": [{"message": {"content": "收到图片"}}]
                }, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        server = ThreadingHTTPServer(("localhost", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "hw1.png"
            image.write_bytes(PNG_A)
            client = create_client({
                "enabled": True, "mode": "http",
                "http": {"base_url": "http://%s:%d/v1"
                         % (LOOPBACK, server.server_address[1]),
                         "model": "demo", "api_key": "k"}})
            reply = client.complete_messages(
                [{"role": "user", "content": "识别页数"}],
                attachments=[str(image)])
        self.assertEqual(reply, "收到图片")
        messages = requests[-1]["messages"]
        user_row = [row for row in messages if row["role"] == "user"][-1]
        self.assertIsInstance(user_row["content"], list)
        self.assertEqual(user_row["content"][0],
                         {"type": "text", "text": "识别页数"})
        self.assertEqual(user_row["content"][1]["type"], "image_url")
        self.assertTrue(user_row["content"][1]["image_url"]["url"]
                        .startswith("data:image/png;base64,"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
