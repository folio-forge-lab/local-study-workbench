# -*- coding: utf-8 -*-
"""AI 助手附件 PDF 直读（纯后端 v1+v2：粘性守卫 / pdf_meta / 芯片）回归测试。

全程使用 tempfile 与合成 PDF 字节，不包含真实路径或个人信息。
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.gateway import agent as agent_mod  # noqa: E402
from src.gateway import assistant as assistant_ops  # noqa: E402
from src.gateway.agent import AgentSessionStore  # noqa: E402
from src.gateway.router import CommandRouter  # noqa: E402

# 1x1 透明 PNG（合成字节）
PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000d49444154789c6360000002000001e221bc330000000049454e44ae"
    "426082")


def make_pdf_bytes(pages, *, password: str = "") -> bytes:
    """用 reportlab 生成合成 PDF；password 非空时用 pypdf 加密。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    for text in pages:
        y = 800
        for line in str(text or "").splitlines():
            pdf.drawString(40, y, line[:160])
            y -= 12
        pdf.showPage()
    pdf.save()
    raw = buffer.getvalue()
    if password:
        from pypdf import PdfReader, PdfWriter

        reader = PdfReader(io.BytesIO(raw))
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        writer.encrypt(password)
        out = io.BytesIO()
        writer.write(out)
        raw = out.getvalue()
    return raw


def long_text(chars: int, marker: str) -> str:
    body = marker + "\n" + ("L" * max(0, chars - len(marker) - 1))
    lines = [body[i:i + 120] for i in range(0, len(body), 120)]
    return "\n".join(lines)


class RecordingLLM:
    mode = "stub"

    def __init__(self, replies=None) -> None:
        self.replies = list(replies or [])
        self.calls: list[dict] = []

    def complete(self, prompt: str, *, system: str = "") -> str:
        return self.complete_messages([{"role": "user", "content": prompt}],
                                      system=system)

    def complete_messages(self, messages, *, system: str = "",
                          attachments=None) -> str:
        self.calls.append({
            "messages": list(messages),
            "system": system,
            "attachments": list(attachments or []),
        })
        reply = self.replies.pop(0) if self.replies else {
            "mode": "chat", "reply": "已读取"}
        if isinstance(reply, dict):
            return json.dumps(reply, ensure_ascii=False)
        return str(reply)


class ExtractPdfTextTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wb_pdf_test_")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.root = self.base / "wb"
        self.root.mkdir(parents=True)

    def _save(self, name: str, data: bytes) -> dict:
        return assistant_ops.save_attachment(
            self.root, name, data, content_type="application/pdf")

    def _extract(self, meta: dict, **kwargs) -> dict:
        return assistant_ops.extract_pdf_text(
            meta["path"], root=self.root, mime=meta.get("mime", ""), **kwargs)

    def test_normal_single_page_pdf(self) -> None:
        meta = self._save("exam.pdf", make_pdf_bytes(["UNIQUE_MARKER_ALPHA\nQuestion one"]))
        result = self._extract(meta)
        self.assertTrue(result["ok"])
        self.assertEqual(result["pages"], 1)
        self.assertEqual(result["pages_read"], 1)
        self.assertIn("UNIQUE_MARKER_ALPHA", result["text"])
        self.assertEqual(result["chars"], len(result["text"]))
        self.assertFalse(result["truncated"])
        self.assertEqual(result["note"], "")
        self.assertEqual(
            set(result.keys()),
            {"ok", "pages", "pages_read", "chars", "text", "truncated", "note"})

    def test_blank_page_returns_scanned_hint(self) -> None:
        meta = self._save("scan.pdf", make_pdf_bytes([""]))
        result = self._extract(meta)
        self.assertTrue(result["ok"])
        self.assertEqual(result["pages"], 1)
        self.assertEqual(result["pages_read"], 1)
        self.assertEqual(result["chars"], 0)
        self.assertEqual(result["text"], "")
        self.assertFalse(result["truncated"])
        self.assertEqual(result["note"], assistant_ops.PDF_SCANNED_NOTE)
        self.assertIn("扫描版", result["note"])
        self.assertIn("无文本层", result["note"])
        self.assertIn("上传截图或手动录入", result["note"])

    def test_multi_page_limit_and_char_limit(self) -> None:
        pages = ["PAGE-%d-MARKER %s" % (i, "x" * 300) for i in range(1, 6)]
        meta = self._save("multi.pdf", make_pdf_bytes(pages))
        result = self._extract(meta, max_pages=2)
        self.assertTrue(result["ok"])
        self.assertEqual(result["pages"], 5)
        self.assertEqual(result["pages_read"], 2)
        self.assertTrue(result["truncated"])
        self.assertIn("PAGE-1-MARKER", result["text"])
        self.assertIn("PAGE-2-MARKER", result["text"])
        self.assertNotIn("PAGE-3-MARKER", result["text"])
        self.assertIn("仅读取前 2/5 页", result["note"])

        long_meta = self._save("long.pdf", make_pdf_bytes([long_text(3000, "LONG_MARK")]))
        limited = self._extract(long_meta, max_chars=120)
        self.assertTrue(limited["ok"])
        self.assertTrue(limited["truncated"])
        self.assertEqual(limited["chars"], 120)
        self.assertEqual(len(limited["text"]), 120)
        self.assertIn("LONG_MARK", limited["text"])
        self.assertIn("已截断", limited["note"])

    def test_encrypted_and_corrupt_pdf(self) -> None:
        encrypted = self._save(
            "locked.pdf", make_pdf_bytes(["SECRET_BODY"], password="pw123"))
        result = self._extract(encrypted)
        self.assertFalse(result["ok"])
        self.assertEqual(result["text"], "")
        self.assertIn("加密", result["note"])

        corrupt = self._save("corrupt.pdf", b"%PDF-1.7\nthis is not a real pdf\n")
        result = self._extract(corrupt)
        self.assertFalse(result["ok"])
        self.assertIn("解析失败", result["note"])

        bad_header = self._save("fake.pdf", b"not a pdf at all")
        result = self._extract(bad_header)
        self.assertFalse(result["ok"])
        self.assertIn("文件头不是有效的 PDF", result["note"])

    def test_missing_pypdf_returns_readable_error(self) -> None:
        meta = self._save("nopypdf.pdf", make_pdf_bytes(["TEXT"]))
        with patch.dict(sys.modules, {"pypdf": None}):
            result = self._extract(meta)
        self.assertFalse(result["ok"])
        self.assertEqual(result["text"], "")
        self.assertIn("pypdf", result["note"])
        self.assertIn("上传截图或手动录入", result["note"])

    def test_path_traversal_symlink_and_type_checks(self) -> None:
        outside = self.base / "outside.pdf"
        outside.write_bytes(make_pdf_bytes(["OUTSIDE_SECRET"]))
        result = assistant_ops.extract_pdf_text(outside, root=self.root,
                                                mime="application/pdf")
        self.assertFalse(result["ok"])
        self.assertIn("附件目录", result["note"])

        meta = self._save("real.pdf", make_pdf_bytes(["REAL_TEXT"]))
        # 非 .pdf 后缀且无 PDF mime：拒绝
        other = self.root / "state" / "assistant_attachments" / "note.txt"
        other.write_bytes(make_pdf_bytes(["TEXT"]))
        result = assistant_ops.extract_pdf_text(other, root=self.root)
        self.assertFalse(result["ok"])
        self.assertIn("不是 PDF 附件", result["note"])
        # 带 application/pdf mime 时允许（随后仍会校验文件头）
        result = assistant_ops.extract_pdf_text(
            other, root=self.root, mime="application/pdf")
        self.assertTrue(result["ok"])

        # 符号链接：系统不允许创建时跳过该断言
        link = self.root / "state" / "assistant_attachments" / "link.pdf"
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            link = None
        if link is not None:
            result = assistant_ops.extract_pdf_text(link, root=self.root)
            self.assertFalse(result["ok"])
            self.assertIn("符号链接", result["note"])
        self.assertTrue(self._extract(meta)["ok"])

    def test_extract_is_cached_by_path_fingerprint(self) -> None:
        meta = self._save("cached.pdf", make_pdf_bytes(["CACHE_MARKER"]))
        first = self._extract(meta)
        self.assertTrue(first["ok"])
        with patch("pypdf.PdfReader", side_effect=AssertionError("应命中缓存")):
            second = self._extract(meta)
        self.assertEqual(first, second)


class AgentPdfInjectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wb_pdf_agent_")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        config = {"enabled": True, "mode": "cli",
                  "cli": {"command": [sys.executable, "-c", "print('x')"]}}
        save_json(self.wb / "workspace.json", {
            **load_json(self.wb / "workspace.json"), "llm": config})
        self.llm = RecordingLLM()
        self.router = CommandRouter(Workspace.open(self.wb), llm=self.llm)

    def _upload_pdf(self, name: str, pages, *, password: str = "") -> dict:
        return assistant_ops.save_attachment(
            self.wb, name, make_pdf_bytes(pages, password=password),
            content_type="application/pdf")

    def _upload_png(self, name: str = "shot.png") -> dict:
        return assistant_ops.save_attachment(
            self.wb, name, PNG_BYTES, content_type="image/png")

    def test_pdf_injected_and_excluded_from_multimodal(self) -> None:
        pdf = self._upload_pdf("试卷.pdf", ["PDF_MARKER_ONE\nQ1 content"])
        self.router.handle({
            "text": "看看这份 PDF", "session": "s1",
            "attachment_ids": [pdf["id"]]})
        call = self.llm.calls[-1]
        content = call["messages"][-1]["content"]
        self.assertIn("附件 PDF 文本节选", content)
        self.assertIn("试卷.pdf", content)
        self.assertIn("PDF_MARKER_ONE", content)
        self.assertIn("共 1 页", content)
        self.assertEqual(call["attachments"], [])
        self.assertIn("PDF", call["system"])
        self.assertIn("抽取文本节选", call["system"])
        self.assertNotIn("以上图片已随本次请求附带", call["system"])

    def test_mixed_image_and_pdf_only_image_goes_multimodal(self) -> None:
        pdf = self._upload_pdf("mixed.pdf", ["MIXED_PDF_MARKER"])
        image = self._upload_png("mixed.png")
        self.router.handle({
            "text": "图片和 PDF 一起看", "session": "s2",
            "attachment_ids": [image["id"], pdf["id"]]})
        call = self.llm.calls[-1]
        self.assertEqual(call["attachments"], [image["path"]])
        self.assertNotIn(pdf["path"], call["attachments"])
        content = call["messages"][-1]["content"]
        self.assertIn("MIXED_PDF_MARKER", content)
        self.assertIn("以上图片已随本次请求附带", call["system"])
        self.assertIn("PDF 不随多模态发送", call["system"])

    def test_scanned_encrypted_and_corrupt_notes_reach_user_message(self) -> None:
        scan = self._upload_pdf("scan.pdf", [""])
        self.router.handle({
            "text": "读扫描件", "session": "s3",
            "attachment_ids": [scan["id"]]})
        content = self.llm.calls[-1]["messages"][-1]["content"]
        self.assertIn("可能为扫描版或无文本层", content)
        self.assertIn("可改为上传截图或手动录入", content)

        locked = self._upload_pdf("locked.pdf", ["LOCKED"], password="pw")
        self.router.handle({
            "text": "读加密件", "session": "s4",
            "attachment_ids": [locked["id"]]})
        content = self.llm.calls[-1]["messages"][-1]["content"]
        self.assertIn("加密", content)
        self.assertEqual(self.llm.calls[-1]["attachments"], [])

        bad = assistant_ops.save_attachment(
            self.wb, "bad.pdf", b"not a pdf", content_type="application/pdf")
        self.router.handle({
            "text": "读坏文件", "session": "s5",
            "attachment_ids": [bad["id"]]})
        content = self.llm.calls[-1]["messages"][-1]["content"]
        self.assertIn("文件头不是有效的 PDF", content)

    def test_multi_turn_followup_injects_excerpt_once_without_history_growth(self) -> None:
        pdf = self._upload_pdf("followup.pdf", ["FOLLOWUP_MARKER_42\nQ3 text"])
        self.router.handle({
            "text": "读一下这份 PDF", "session": "s6",
            "attachment_ids": [pdf["id"]]})
        self.assertEqual(self.llm.calls[0]["messages"][-1]["content"].count(
            "FOLLOWUP_MARKER_42"), 1)

        # 第 2 轮追问：不带 attachment_ids（前端发送后会清空附件）
        self.router.handle({"text": "那第 3 题呢？", "session": "s6"})
        second = self.llm.calls[1]["messages"]
        joined = "\n".join(str(m.get("content") or "") for m in second)
        self.assertEqual(joined.count("FOLLOWUP_MARKER_42"), 1)
        self.assertIn("那第 3 题呢？", second[-1]["content"])
        # 第 3 轮继续追问：仍然只出现一次，不随历史累加
        self.router.handle({"text": "再解释一下", "session": "s6"})
        third = self.llm.calls[2]["messages"]
        joined3 = "\n".join(str(m.get("content") or "") for m in third)
        self.assertEqual(joined3.count("FOLLOWUP_MARKER_42"), 1)
        self.assertLessEqual(len(third), 5)

        # 会话历史只保存原文，不保存 PDF 节选
        history = self.router.agent.store.history("s6")
        history_text = "\n".join(item["content"] for item in history)
        self.assertNotIn("FOLLOWUP_MARKER_42", history_text)
        self.assertIn("读一下这份 PDF", history_text)
        self.assertEqual(
            self.router.agent.store.pdf_attachment_ids("s6"), [pdf["id"]])

    def test_new_non_pdf_attachment_does_not_reuse_old_pdf(self) -> None:
        pdf = self._upload_pdf("old.pdf", ["OLD_PDF_MARKER"])
        self.router.handle({
            "text": "先看 PDF", "session": "s7",
            "attachment_ids": [pdf["id"]]})
        image = self._upload_png("new.png")
        self.router.handle({
            "text": "换一张图", "session": "s7",
            "attachment_ids": [image["id"]]})
        call = self.llm.calls[-1]
        self.assertNotIn("OLD_PDF_MARKER", call["messages"][-1]["content"])
        self.assertEqual(call["attachments"], [image["path"]])

    def test_multi_pdf_total_char_budget(self) -> None:
        self.assertEqual(agent_mod.PDF_PER_FILE_MAX_CHARS, 16000)
        self.assertEqual(agent_mod.PDF_TOTAL_CHARS_BUDGET, 32000)
        self.assertEqual(agent_mod.PDF_MAX_PAGES, 40)
        pdfs = [
            self._upload_pdf("p1.pdf", [long_text(400, "FILE1_MARK")]),
            self._upload_pdf("p2.pdf", [long_text(400, "FILE2_MARK")]),
            self._upload_pdf("p3.pdf", [long_text(400, "FILE3_MARK")]),
        ]
        with patch.object(agent_mod, "PDF_PER_FILE_MAX_CHARS", 100), \
                patch.object(agent_mod, "PDF_TOTAL_CHARS_BUDGET", 150):
            self.router.handle({
                "text": "三份都读", "session": "s8",
                "attachment_ids": [p["id"] for p in pdfs]})
        content = self.llm.calls[-1]["messages"][-1]["content"]
        self.assertIn("FILE1_MARK", content)
        self.assertIn("FILE2_MARK", content)
        self.assertNotIn("FILE3_MARK", content)
        self.assertIn("已达本轮 PDF 文本总预算 150 字符", content)
        # 节选正文不超过总预算（去掉标题/元信息后）
        self.assertLessEqual(content.count("L"), 200)

    def test_store_pdf_attachment_ids_reset_clears_memory(self) -> None:
        store = AgentSessionStore(self.wb, turns=4, ttl_min=30)
        placeholder = "att-abc123def4567890"
        store.remember_pdf_attachments("s9", [placeholder])
        self.assertEqual(store.pdf_attachment_ids("s9"), [placeholder])
        self.assertEqual(store.pdf_memory_state("s9"),
                         {"ids": [placeholder], "followups_left": 3})
        store.reset("s9")
        self.assertEqual(store.pdf_attachment_ids("s9"), [])

    def test_followup_turn_limit_stops_injection_and_clears_memory(self) -> None:
        pdf = self._upload_pdf("limit.pdf", ["LIMIT_MARKER_77"])
        self.router.handle({"text": "读一下 PDF", "session": "s10",
                            "attachment_ids": [pdf["id"]]})
        self.assertEqual(self.router.agent.store.pdf_memory_state("s10"),
                         {"ids": [pdf["id"]], "followups_left": 3})
        for idx in range(3):
            self.router.handle({"text": "追问 %d" % (idx + 1), "session": "s10"})
            content = self.llm.calls[-1]["messages"][-1]["content"]
            self.assertIn("LIMIT_MARKER_77", content)
            self.assertEqual(content.count("LIMIT_MARKER_77"), 1)
        # 连续 3 轮自动沿用后记忆清零；第 4 轮不再注入
        self.assertEqual(self.router.agent.store.pdf_attachment_ids("s10"), [])
        self.router.handle({"text": "第四次追问", "session": "s10"})
        content = self.llm.calls[-1]["messages"][-1]["content"]
        self.assertNotIn("LIMIT_MARKER_77", content)
        self.assertEqual(self.llm.calls[-1]["attachments"], [])

    def test_unrelated_topic_switch_and_clear_command_skip_injection(self) -> None:
        pdf = self._upload_pdf("switch.pdf", ["SWITCH_MARKER_88"])
        self.router.handle({"text": "看看这个 PDF", "session": "s11",
                            "attachment_ids": [pdf["id"]]})
        self.router.handle({"text": "帮我查一下今天的课表", "session": "s11"})
        self.assertNotIn("SWITCH_MARKER_88",
                         self.llm.calls[-1]["messages"][-1]["content"])
        self.assertEqual(self.router.agent.store.pdf_attachment_ids("s11"), [])
        # 切换后即便再问题目，也不再回到旧 PDF 上下文
        self.router.handle({"text": "那第 3 题呢？", "session": "s11"})
        self.assertNotIn("SWITCH_MARKER_88",
                         self.llm.calls[-1]["messages"][-1]["content"])

        pdf2 = self._upload_pdf("clear.pdf", ["CLEAR_MARKER_99"])
        self.router.handle({"text": "看 PDF", "session": "s12",
                            "attachment_ids": [pdf2["id"]]})
        self.router.handle({"text": "忘掉这份 PDF", "session": "s12"})
        self.assertNotIn("CLEAR_MARKER_99",
                         self.llm.calls[-1]["messages"][-1]["content"])
        self.assertEqual(self.router.agent.store.pdf_attachment_ids("s12"), [])

        # 反例：问题本身在问 PDF 内容（含“课表”字样）不应误判为切换
        pdf3 = self._upload_pdf("topic.pdf", ["TOPIC_MARKER_66"])
        self.router.handle({"text": "看 PDF", "session": "s15",
                            "attachment_ids": [pdf3["id"]]})
        self.router.handle({"text": "看看这份 PDF 里的课表是哪门课", "session": "s15"})
        self.assertIn("TOPIC_MARKER_66",
                      self.llm.calls[-1]["messages"][-1]["content"])

    def test_document_reference_questions_are_not_treated_as_switch(self) -> None:
        keep = ["把这份 PDF 里的 DDL 列成表", "里面那封邮件截止时间是什么",
                "文档里写了课表吗"]
        switch = ["查一下今天的课表", "看看我有哪些 DDL", "今天天气怎么样"]
        for text in keep:
            self.assertFalse(agent_mod._is_pdf_unrelated_switch(text), text)
        for text in switch:
            self.assertTrue(agent_mod._is_pdf_unrelated_switch(text), text)
        self.assertTrue(agent_mod._is_pdf_clear_command("忘掉这份 PDF"))
        # 端到端：文档内提及 DDL 的追问仍注入 PDF 并消耗追问轮数
        pdf = self._upload_pdf("docref.pdf", ["DOCREF_MARKER_31"])
        self.router.handle({"text": "看 PDF", "session": "s16",
                            "attachment_ids": [pdf["id"]]})
        self.router.handle({"text": "把这份 PDF 里的 DDL 列成表", "session": "s16"})
        self.assertIn("DOCREF_MARKER_31",
                      self.llm.calls[-1]["messages"][-1]["content"])
        self.assertEqual(
            self.router.agent.store.pdf_memory_state("s16")["followups_left"], 2)

    def test_deleted_attachment_followup_degrades_gracefully(self) -> None:
        pdf = self._upload_pdf("gone.pdf", ["GONE_MARKER_55"])
        self.router.handle({"text": "读一下 PDF", "session": "s13",
                            "attachment_ids": [pdf["id"]]})
        meta = assistant_ops.resolve_attachment_ids(self.wb, [pdf["id"]])[0]
        Path(meta["path"]).unlink()
        resp = self.router.handle({"text": "那第 3 题呢？", "session": "s13"})
        self.assertTrue(resp["ok"])
        content = self.llm.calls[-1]["messages"][-1]["content"]
        self.assertNotIn("GONE_MARKER_55", content)
        self.assertIn("已失效", content)
        self.assertEqual(self.router.agent.store.pdf_attachment_ids("s13"), [])
        # 记忆清理后，下一轮不再重复失效提示
        self.router.handle({"text": "普通问题", "session": "s13"})
        self.assertNotIn("已失效", self.llm.calls[-1]["messages"][-1]["content"])

    def test_consecutive_pdf_upload_overwrites_memory_and_resets_turns(self) -> None:
        pdf_a = self._upload_pdf("a.pdf", ["OVERWRITE_MARKER_A"])
        pdf_b = self._upload_pdf("b.pdf", ["OVERWRITE_MARKER_B"])
        self.router.handle({"text": "看 A", "session": "s14",
                            "attachment_ids": [pdf_a["id"]]})
        self.router.handle({"text": "看 B", "session": "s14",
                            "attachment_ids": [pdf_b["id"]]})
        self.assertEqual(self.router.agent.store.pdf_memory_state("s14"),
                         {"ids": [pdf_b["id"]], "followups_left": 3})
        content = self.llm.calls[-1]["messages"][-1]["content"]
        self.assertIn("OVERWRITE_MARKER_B", content)
        self.assertNotIn("OVERWRITE_MARKER_A", content)


def _multipart_payload(files):
    """构造 multipart/form-data 请求体：files = [(name, bytes, mime), ...]。"""
    boundary = "----wb-pdf-v2-test-boundary"
    parts = []
    for name, data, mime in files:
        parts.append(("--%s\r\n" % boundary).encode("utf-8"))
        parts.append(('Content-Disposition: form-data; name="file"; filename="%s"\r\n'
                      % name).encode("utf-8"))
        parts.append(("Content-Type: %s\r\n\r\n" % mime).encode("utf-8"))
        parts.append(bytes(data))
        parts.append(b"\r\n")
    parts.append(("--%s--\r\n" % boundary).encode("utf-8"))
    return "multipart/form-data; boundary=%s" % boundary, b"".join(parts)


class UploadPdfMetaTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wb_pdf_meta_")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "wb"
        self.root.mkdir(parents=True)

    def test_upload_payload_returns_lightweight_pdf_meta(self) -> None:
        ctype, body = _multipart_payload([
            ("meta_ok.pdf", make_pdf_bytes(["META_MARKER"]), "application/pdf"),
            ("meta_blank.pdf", make_pdf_bytes([""]), "application/pdf"),
            ("meta_locked.pdf", make_pdf_bytes(["LOCKED"], password="pw"), "application/pdf"),
            ("meta_bad.pdf", b"not a pdf", "application/pdf"),
            ("shot.png", PNG_BYTES, "image/png"),
        ])
        result = assistant_ops.save_upload_payload(self.root, ctype, body)
        self.assertTrue(result["ok"])
        self.assertEqual(result["count"], 5)
        by_name = {row["name"]: row for row in result["attachments"]}
        ok_meta = by_name["meta_ok.pdf"]["pdf_meta"]
        self.assertEqual(set(ok_meta), {"ok", "pages", "encrypted",
                                        "has_text_sample", "truncated", "note"})
        self.assertTrue(ok_meta["ok"])
        self.assertEqual(ok_meta["pages"], 1)
        self.assertFalse(ok_meta["encrypted"])
        self.assertTrue(ok_meta["has_text_sample"])
        self.assertFalse(ok_meta["truncated"])
        # 响应元信息中绝不包含 PDF 正文
        self.assertNotIn("META_MARKER", json.dumps(result, ensure_ascii=False))
        blank_meta = by_name["meta_blank.pdf"]["pdf_meta"]
        self.assertTrue(blank_meta["ok"])
        self.assertFalse(blank_meta["has_text_sample"])
        self.assertIn("扫描版", blank_meta["note"])
        locked_meta = by_name["meta_locked.pdf"]["pdf_meta"]
        self.assertFalse(locked_meta["ok"])
        self.assertTrue(locked_meta["encrypted"])
        self.assertIn("加密", locked_meta["note"])
        bad_meta = by_name["meta_bad.pdf"]["pdf_meta"]
        self.assertFalse(bad_meta["ok"])
        self.assertIn("文件头", bad_meta["note"])
        self.assertNotIn("pdf_meta", by_name["shot.png"])


class FrontendPdfChipTests(unittest.TestCase):
    def test_page_contains_pdf_chip_markers(self) -> None:
        from src.web.page import combined_page_source
        PAGE = combined_page_source()
        for marker in ("chat-att-pdf-badge", "chat-att-meta", "chat-att-pdf-hint",
                       "chat-msg-att-pdf", "chat-msg-att-meta",
                       "PDF · 已加密", "PDF · 无法读取", "无文本层",
                       "PDF 可直接提问 · 追问最多 3 轮"):
            self.assertIn(marker, PAGE, marker)
        self.assertIn("pdf_meta", PAGE)

    def test_chat_attachment_preview_item_pdf_labels_in_node(self) -> None:
        import shutil
        import subprocess
        from src.web.page import combined_page_source
        PAGE = combined_page_source()
        node = shutil.which("node")
        if not node:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('const CHAT_THINKING_TEXT =');
const end = src.indexOf('function renderChatAttachments(){', start);
if (start < 0 || end < 0) throw new Error('chat helper block missing');
const api = new Function(src.slice(start, end) + '; return {chatAttachmentPreviewItem};')();
process.stdout.write(JSON.stringify({
  ok: api.chatAttachmentPreviewItem({name: 'lecture.pdf', mime: 'application/pdf',
    pdf_meta: {ok: true, pages: 12, encrypted: false, has_text_sample: true, note: ''}}),
  encrypted: api.chatAttachmentPreviewItem({name: 'locked.pdf', mime: 'application/pdf',
    pdf_meta: {ok: false, pages: 0, encrypted: true, has_text_sample: false, note: 'PDF 已加密'}}),
  blank: api.chatAttachmentPreviewItem({name: 'scan.pdf', mime: 'application/pdf',
    pdf_meta: {ok: true, pages: 2, encrypted: false, has_text_sample: false, note: '可能为扫描版'}}),
  bad: api.chatAttachmentPreviewItem({name: 'bad.pdf', mime: 'application/pdf',
    pdf_meta: {ok: false, pages: 0, encrypted: false, has_text_sample: false, note: '文件头错误'}}),
  image: api.chatAttachmentPreviewItem({name: 'hw.png', mime: 'image/png',
    preview_url: '/api/assistant/attachments/att-1/preview'})
}));
"""
        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / "page_source.js"
            js_path.write_text(PAGE, encoding="utf-8", newline="\n")
            harness_path = Path(tmp) / "pdf_chip.js"
            harness_path.write_text(harness, encoding="utf-8", newline="\n")
            cp = subprocess.run([node, str(harness_path), str(js_path)],
                                capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        result = json.loads(cp.stdout)
        self.assertTrue(result["ok"]["isPdf"])
        self.assertEqual(result["ok"]["pdfLabel"], "PDF · 12 页")
        self.assertFalse(result["ok"]["isImage"])
        self.assertEqual(result["encrypted"]["pdfLabel"], "PDF · 已加密")
        self.assertIn("加密", result["encrypted"]["pdfHint"])
        self.assertIn("无文本层", result["blank"]["pdfLabel"])
        self.assertEqual(result["bad"]["pdfLabel"], "PDF · 无法读取")
        self.assertTrue(result["image"]["isImage"])
        self.assertFalse(result["image"]["isPdf"])
        self.assertEqual(result["image"]["src"],
                         "/api/assistant/attachments/att-1/preview")


if __name__ == "__main__":
    unittest.main(verbosity=2)
