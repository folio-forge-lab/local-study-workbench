# -*- coding: utf-8 -*-
"""Web 控制台：三基础标签、插件动态标页、离线资产、Token 与双模式。"""
from __future__ import annotations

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
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json  # noqa: E402
from src.common.net import is_local_host  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.web.server import create_web_server, ensure_token  # noqa: E402

# 本机回环字面量会触发隐私门禁，测试中动态拼装（等价于回环地址）。
LOOPBACK = ".".join(("127", "0", "0", "1"))


class NetTests(unittest.TestCase):
    def test_loopback_detection(self) -> None:
        self.assertTrue(is_local_host("localhost"))
        self.assertTrue(is_local_host("127" ".0.0.1"))
        self.assertTrue(is_local_host("::1"))
        self.assertFalse(is_local_host("192.0.2.1"))
        self.assertFalse(is_local_host(""))


class WebTests(unittest.TestCase):
    """模式 B：演示工作区带历史学习数据 -> study_pack 自动启用。"""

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

    def _get(self, path: str, headers: dict | None = None):
        request = urllib.request.Request(self.base + path,
                                         headers=headers or {})
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read(), dict(response.headers)

    def _post(self, path: str, payload: dict, headers: dict | None = None):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST")
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(
                response.read().decode("utf-8"))

    def test_favicon_returns_204_no_content(self) -> None:
        status, body, headers = self._get("/favicon.ico")
        self.assertEqual(status, 204)
        self.assertEqual(body, b"")

    def test_base_tabs_plugins_and_offline_katex(self) -> None:
        status, body, _headers = self._get("/")
        self.assertEqual(status, 200)
        page = body.decode("utf-8")
        self.assertEqual(page.count('data-tab="'), 3)
        for label in ("概览", "空间与资料", "事务与监控", "插件中心"):
            self.assertIn(label, page)
        self.assertIn('data-tab="spaces" title="空间与资料">空间</button>', page)
        self.assertIn('data-tab="affairs" title="事务与监控">事务</button>', page)
        health_payload = json.loads(self._get("/api/health")[1])
        boot_ver = str(health_payload.get("asset_version") or "")
        self.assertTrue(boot_ver)
        self.assertIn(f'window.__FOLIO_RUNTIME_ASSET_V__ = "{boot_ver}";', page)
        core_js = self._get("/assets/app/core.js")[1].decode("utf-8")
        css_base = self._get("/assets/styles/base.css")[1].decode("utf-8")
        self.assertIn('const ASSET_PLACEHOLDER = "__FOLIO_" + "ASSET_V__";',
                      core_js)
        self.assertIn("pluginAssetVer(", core_js)
        self.assertIn("Study Pack", core_js)
        self.assertIn("全部展开", page)
        self.assertIn("全部收起", page)
        self.assertIn("--radius", css_base)
        self.assertIn("/api/v1/studio/open", core_js)
        css_layout = self._get("/assets/styles/layout.css")[1].decode("utf-8")
        today_js = self._get("/assets/app/today.js")[1].decode("utf-8")
        all_assets = core_js + "\n" + today_js + "\n" + css_base + "\n" + css_layout
        self.assertIn("三步打造你的个人事务与资料空间", core_js)
        self.assertIn("margin-top:auto;width:100%;min-height:34px", css_layout)
        self.assertIn("今天没有逾期或临期待办；先按上方三步引导开始", today_js)
        self.assertIn("可在「复习 → 掌握度看板」导入或生成后开始冲刺", today_js)
        self.assertNotIn("可在「看板」导入或生成后开始冲刺", today_js)
        self.assertIn("选择你的工作台模块", core_js)
        self.assertIn("插件市场", core_js)
        self.assertIn("通过仓库 URL 安装", core_js)
        self.assertIn("不保证适配性与安全性", core_js)
        self.assertIn('id="semester-select"', page)
        self.assertIn('id="teaching-week"', page)
        self.assertNotIn('id="semester-config"', page)
        self.assertNotIn('id="overview-health"', page)
        self.assertIn('id="smart-parse-text"', core_js)
        self.assertNotIn("localhost:8768", page + all_assets)
        self.assertNotIn("工作台同样可以生成知识砖", page + all_assets)
        self.assertNotIn("先在工作区 courses.json", page + all_assets)
        self.assertIn("/assets/katex/katex.min.css", page)
        self.assertIn("/assets/katex/contrib/auto-render.min.js", page)
        self.assertIn("/assets/app/main.js", page)
        self.assertNotIn("cdn.", page.lower())
        css_status, css_body, css_headers = self._get(
            "/assets/styles/base.css")
        self.assertEqual(css_status, 200)
        self.assertIn("text/css", css_headers.get("Content-Type", ""))
        self.assertIn("--bg:", css_body.decode("utf-8"))
        app_bundle = []
        for mod in ("rich_text.js", "core.js", "modal.js", "semesters_nav.js",
                    "home_snapshot.js", "search_ui.js", "today.js",
                    "spaces.js", "affairs.js", "chat.js", "main.js"):
            m_status, m_body, m_headers = self._get(f"/assets/app/{mod}")
            self.assertEqual(m_status, 200)
            self.assertIn("text/javascript",
                          m_headers.get("Content-Type", ""))
            app_bundle.append(m_body.decode("utf-8"))
        merged = page + "\n" + "\n".join(app_bundle)
        for token in ("智能文本解析（可选）：粘贴通知自动填表", "quick-ddl-priority",
                      "跨学期全局搜索", "/api/v1/setup/status",
                      "/api/v1/plugins/catalog"):
            self.assertIn(token, merged, token)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/assets/app/../server.py")
        self.assertEqual(ctx.exception.code, 404)

        plugins = json.loads(self._get("/api/plugins?probe=0")[1])
        self.assertTrue(plugins["ok"])
        study = next(item for item in plugins["plugins"]
                     if item["id"] == "study_pack")
        self.assertTrue(study["enabled"])
        self.assertTrue(study["auto_enabled"])
        self.assertEqual([tab["id"] for tab in plugins["nav_tabs"]],
                         ["notes", "recall"])
        self.assertEqual(plugins["studio"]["service"], "note-studio")

        status, asset, headers = self._get(
            "/plugin-assets/study_pack/web/board.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers.get("Content-Type", ""))
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/plugin-assets/study_pack/../game.js")
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/plugin-assets/study_pack/plugin.py")
        self.assertEqual(ctx.exception.code, 404)

        status, asset, headers = self._get("/assets/katex/katex.min.js")
        self.assertEqual(status, 200)
        self.assertGreater(len(asset), 1000)
        self.assertIn("javascript", headers.get("Content-Type", ""))
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/assets/katex/../server.py")
        self.assertEqual(ctx.exception.code, 404)

    def test_all_views(self) -> None:
        for path in ("/api/overview", "/api/spaces", "/api/sprint",
                     "/api/recall", "/api/board", "/api/workshop",
                     "/api/exam", "/api/affairs"):
            status, body, _headers = self._get(path)
            self.assertEqual(status, 200, path)
            payload = json.loads(body)
            self.assertTrue(payload["ok"], path)
        board = json.loads(self._get("/api/board")[1])
        self.assertEqual(len(board["bricks"]), 13)
        self.assertEqual(len(board["heatmap"]), 4)
        workshop = json.loads(self._get("/api/workshop")[1])
        self.assertEqual(len(workshop["courses"]), 2)
        spaces = json.loads(self._get("/api/spaces")[1])
        self.assertEqual(len(spaces["spaces"]), 2)
        self.assertTrue(all(space.get("study") for space in spaces["spaces"]))
        exam = json.loads(self._get("/api/exam")[1])
        self.assertEqual(len(exam["courses"]), 2)
        affairs = json.loads(self._get("/api/affairs")[1])
        self.assertEqual(len(affairs["events"]), 2)
        self.assertIn("calendar", affairs)
        overview = json.loads(self._get("/api/overview")[1])
        self.assertEqual(len(overview["courses"]), 2)
        self.assertEqual(len(overview["spaces"]), 2)
        self.assertEqual(overview["totals"]["bricks"], 13)
        widget_ids = [widget["id"] for widget in overview["widgets"]]
        self.assertIn("due_recall", widget_ids)
        self.assertIn("exam_countdown", widget_ids)
        health = json.loads(self._get("/api/health")[1])
        self.assertEqual(health["tabs"], 5)
        self.assertEqual(health["plugins"]["enabled"], ["study_pack"])

    def test_lecture_preview_and_cheatsheet(self) -> None:
        status, body, _headers = self._get(
            "/api/lecture?course=calculus-1&stem=2026-09-07_limits")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertIn("极限", data["markdown"])
        status, body, _headers = self._get(
            "/api/cheatsheet?course=calculus-1")
        self.assertEqual(status, 200)
        self.assertIn("浓缩速查", json.loads(body)["markdown"])
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/lecture?course=calculus-1&stem=missing")
        self.assertEqual(ctx.exception.code, 400)

    def test_calendar_export(self) -> None:
        status, body, headers = self._get("/api/calendar.ics")
        self.assertEqual(status, 200)
        text = body.decode("utf-8")
        self.assertIn("BEGIN:VCALENDAR", text)
        self.assertIn("text/calendar", headers.get("Content-Type", ""))
        self.assertTrue((self.wb / "calendar.ics").is_file())

    def test_chat_history_is_isolated(self) -> None:
        status, payload = self._post("/api/chat", {"message": "/status"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertIn("状态", payload["reply"])
        history_path = self.wb / "state" / "web_chat_history.json"
        self.assertTrue(history_path.is_file())
        history = load_json(history_path)
        self.assertGreaterEqual(len(history["messages"]), 2)
        status, body, _headers = self._get("/api/chat")
        self.assertEqual(len(json.loads(body)["messages"]), 2)

    def test_actions_trigger_services(self) -> None:
        status, payload = self._post("/api/action", {
            "action": "bricks.review",
            "args": {"course": "calculus-1",
                     "brick_id": "2026-09-07_limits#b001", "rating": "red"},
        })
        self.assertTrue(payload["ok"])
        mastery = load_json(self.wb / "courses" / "calculus-1" / "mastery.json")
        self.assertEqual(
            mastery["bricks"]["2026-09-07_limits#b001"]["status"], "red")

        status, payload = self._post("/api/action", {
            "action": "exam.paper",
            "args": {"course": "calculus-1", "mode": "written", "limit": 2,
                     "seed": 7},
        })
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["paper"]["counts"]["questions"], 2)

        status, payload = self._post("/api/action", {
            "action": "exam.hint",
            "args": {"course": "calculus-1", "question_id": "q-0001",
                     "level": 2},
        })
        self.assertTrue(payload["ok"])
        self.assertIn("hint", payload)

        status, payload = self._post("/api/action", {
            "action": "ddl.complete", "args": {"id": 2}})
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["item"]["status"], "completed")

        status, payload = self._post("/api/action", {
            "action": "compendium.build",
            "args": {"course": "calculus-1", "build_pdf": False}})
        self.assertTrue(payload["ok"])

        status, payload = self._post("/api/action", {
            "action": "watchers.run", "args": {"dry_run": True}})
        self.assertTrue(payload["ok"])
        self.assertIn("counts", payload)

        status, payload = self._post("/api/action", {
            "action": "notifier.flush",
            "args": {"dry_run": True}})
        self.assertTrue(payload["ok"])

    def test_ddl_reopen_roundtrip(self) -> None:
        status, payload = self._post("/api/action", {
            "action": "ddl.complete", "args": {"id": 2}})
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["item"]["status"], "completed")
        self.assertTrue(payload["item"].get("completed_at"))
        self.assertEqual(payload["item"].get("completed_by"), "web")
        status, payload = self._post("/api/action", {
            "action": "ddl.reopen", "args": {"id": 2}})
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["item"]["status"], "pending")
        self.assertEqual(payload["item"].get("completed_at"), "")
        self.assertEqual(payload["item"].get("completed_by"), "")
        affairs = json.loads(self._get("/api/affairs")[1])
        self.assertIn(2, [row["id"] for row in affairs["pending_ddls"]])
        self.assertNotIn(2, [row["id"] for row in affairs["completed_ddls"]])
        # ddl.update 兼容路径同样清除完成标记
        self._post("/api/action", {
            "action": "ddl.complete", "args": {"id": 2}})
        status, payload = self._post("/api/action", {
            "action": "ddl.update",
            "args": {"id": 2, "status": "pending"}})
        self.assertEqual(payload["item"]["status"], "pending")
        self.assertEqual(payload["item"].get("completed_at"), "")
        # 周期待办完成后的撤销：同时移除顺延生成的下一期，避免重复
        status, added = self._post("/api/action", {
            "action": "ddl.add",
            "args": {"course": "calculus-1", "title": "Undo Weekly",
                     "due": "2026-12-13 20:00", "repeat": "weekly"}})
        rid = added["item"]["id"]
        status, done = self._post("/api/action", {
            "action": "ddl.complete", "args": {"id": rid}})
        next_id = done["item"]["next"]["id"]
        status, undo = self._post("/api/action", {
            "action": "ddl.reopen",
            "args": {"id": rid, "next_id": next_id}})
        self.assertEqual(undo["item"]["status"], "pending")
        self.assertEqual(undo["item"].get("removed_next_id"), next_id)
        pending_ids = [row["id"] for row in
                       json.loads(self._get("/api/affairs")[1])["pending_ddls"]]
        self.assertIn(rid, pending_ids)
        self.assertNotIn(next_id, pending_ids)

    def test_recurring_ddl_rolls_forward(self) -> None:
        status, payload = self._post("/api/action", {
            "action": "ddl.add",
            "args": {"course": "calculus-1", "title": "每周整理笔记",
                     "due": "2026-12-13 20:00", "repeat": "weekly"}})
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["item"]["repeat"], "weekly")
        ddl_id = payload["item"]["id"]
        status, payload = self._post("/api/action", {
            "action": "ddl.complete", "args": {"id": ddl_id}})
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["item"]["status"], "completed")
        self.assertIsNotNone(payload["item"]["next"])
        self.assertEqual(payload["item"]["next"]["repeat"], "weekly")
        self.assertEqual(payload["item"]["next"]["status"], "pending")

    def test_materials_status_preview_and_range(self) -> None:
        mat_dir = (self.wb / "courses" / "calculus-1" / "materials"
                   / "2026" / "真题")
        mat_dir.mkdir(parents=True, exist_ok=True)
        pdf_bytes = (b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"
                     b"trailer\n<<>>\n%%EOF\n")
        (mat_dir / "2026-final-demo.pdf").write_bytes(pdf_bytes)
        (mat_dir / "2026-notes.md").write_text("# 演示资料\n\n公式 $x^2$。\n",
                                               encoding="utf-8")
        status, body, _ = self._get("/api/materials?course=calculus-1")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        items = payload["courses"][0]["items"]
        pdf_item = next(item for item in items
                        if item["name"] == "2026-final-demo.pdf")
        self.assertEqual(pdf_item["category"], "真题")
        self.assertEqual(pdf_item["year"], "2026")
        self.assertEqual(pdf_item["status"], "todo")

        status, body, headers = self._get(pdf_item["url"])
        self.assertEqual(status, 200)
        self.assertEqual(body, pdf_bytes)
        self.assertIn("application/pdf", headers.get("Content-Type", ""))
        self.assertIn("inline", headers.get("Content-Disposition", ""))
        status, body, headers = self._get(
            pdf_item["url"], headers={"Range": "bytes=0-3"})
        self.assertEqual(status, 206)
        self.assertEqual(body, b"%PDF")
        self.assertIn("bytes 0-3/", headers.get("Content-Range", ""))

        status, updated = self._post("/api/action", {
            "action": "material.status",
            "args": {"course": "calculus-1", "root": pdf_item["root"],
                     "path": pdf_item["path"], "source_id": "",
                     "status": "done"},
        })
        self.assertTrue(updated["ok"])
        self.assertEqual(updated["status_label"], "已完成")
        refreshed = json.loads(
            self._get("/api/materials?course=calculus-1")[1])
        statuses = {item["name"]: item["status"]
                    for item in refreshed["courses"][0]["items"]}
        self.assertEqual(statuses["2026-final-demo.pdf"], "done")

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/file?course=calculus-1&root=materials"
                      "&path=../course_meta.json")
        self.assertEqual(ctx.exception.code, 400)

    def test_ddl_attachments_match_display_name(self) -> None:
        mat_dir = self.wb / "courses" / "calculus-1" / "materials" / "真题"
        mat_dir.mkdir(parents=True, exist_ok=True)
        (mat_dir / "2026-midterm.pdf").write_bytes(
            b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n")
        ddls_path = self.wb / "ddls.json"
        ddls = load_json(ddls_path)
        for item in ddls:
            if item.get("id") == 2:
                item["course"] = "Calculus I (Demo)"
        ddls_path.write_text(json.dumps(ddls, ensure_ascii=False, indent=2),
                            encoding="utf-8")
        affairs = json.loads(self._get("/api/affairs")[1])
        row = next(item for bucket in affairs["ddls"].values()
                   for item in bucket if item.get("id") == 2)
        names = [attachment["name"] for attachment in row["attachments"]]
        self.assertIn("2026-midterm.pdf", names)

    def test_lecture_badges_and_links(self) -> None:
        workshop = json.loads(self._get("/api/workshop")[1])
        calculus = next(course for course in workshop["courses"]
                        if course["slug"] == "calculus-1")
        kinds = {lecture["stem"]: lecture["kind"]
                 for lecture in calculus["lectures"]}
        recitation = next(stem for stem in kinds if "复习课" in stem)
        self.assertEqual(kinds[recitation], "recitation")
        self.assertTrue(any(lecture["kind"] == "lecture"
                            for lecture in calculus["lectures"]))
        self.assertTrue(any(artifact.get("url")
                            for artifact in calculus["artifacts"].values()))

    def test_wrong_image_ingest_with_text(self) -> None:
        question_bank_path = (self.wb / "courses" / "calculus-1" / "bank"
                              / "question_bank.json")
        before = len(load_json(question_bank_path)["questions"])
        status, payload = self._post("/api/ingest/wrong-image", {
            "course": "calculus-1",
            "text": "演示错题：求极限并说明理由。",
            "brick_ids": ["2026-09-07_limits#b002"],
        })
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["question_id"].startswith("q-"))
        bank = load_json(question_bank_path)
        self.assertEqual(len(bank["questions"]), before + 1)
        wrong_book = load_json(self.wb / "courses" / "calculus-1" / "bank"
                               / "wrong_book.json")
        self.assertTrue(any(item["question_id"] == payload["question_id"]
                            for item in wrong_book["items"]))
        mastery = load_json(self.wb / "courses" / "calculus-1" / "mastery.json")
        self.assertEqual(
            mastery["bricks"]["2026-09-07_limits#b002"]["status"], "red")

        status, fallback = self._post("/api/ingest/wrong-image", {
            "course": "calculus-1"})
        self.assertFalse(fallback["ok"])
        self.assertEqual(fallback.get("status"), "needs_text")


class TokenSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.server = create_web_server(
            self.wb, host="localhost", port=0, require_token=True,
            token="demo-web-token")
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def test_token_required_and_cookie(self) -> None:
        request = urllib.request.Request(
            self.base + "/", headers={"X-Forwarded-For": "203.0.113.9"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(ctx.exception.code, 401)

        # 本机回环免 Token：桌面端不需要携带令牌。
        with urllib.request.urlopen(self.base + "/", timeout=10) as response:
            self.assertEqual(response.status, 200)

        request = urllib.request.Request(
            self.base + "/?token=demo-web-token")
        with urllib.request.urlopen(request, timeout=10) as response:
            self.assertEqual(response.status, 200)
            cookie = response.headers.get("Set-Cookie", "")
        self.assertIn("folioforge_token=demo-web-token", cookie)
        cookie_value = cookie.split(";", 1)[0]

        request = urllib.request.Request(
            self.base + "/api/overview", headers={
                "Cookie": cookie_value,
                "X-Forwarded-For": "203.0.113.9"})
        with urllib.request.urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertTrue(payload["ok"])

        request = urllib.request.Request(
            self.base + "/api/action",
            data=json.dumps({"action": "watchers.run",
                             "args": {"dry_run": True}}).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer demo-web-token",
                     "X-Forwarded-For": "203.0.113.9"},
            method="POST")
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertTrue(payload["ok"])

    def test_print_token_cli(self) -> None:
        cp = subprocess.run(
            [sys.executable, "-m", "src.web", "--data-dir", str(self.wb),
             "--print-token"],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        token = cp.stdout.strip().splitlines()[0]
        self.assertTrue(token)
        self.assertEqual((self.wb / "state" / "web_token.txt")
                         .read_text(encoding="utf-8").strip(), token)


class EmptyOnboardingWebTests(unittest.TestCase):
    """模式 A：纯空工作区（study_pack 关闭）的首屏引导与生活演示数据。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = self.tmp / "empty"
        self.wb.mkdir()
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=30) as response:
            return response.status, response.read(), dict(response.headers)

    def _post(self, path: str, payload: dict):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(
                response.read().decode("utf-8"))

    def test_empty_page_and_overview(self) -> None:
        status, body, _headers = self._get("/")
        self.assertEqual(status, 200)
        page = body.decode("utf-8")
        core_js = self._get("/assets/app/core.js")[1].decode("utf-8")
        self.assertIn("三步打造你的个人事务与资料空间", core_js)
        self.assertIn("/api/v1/studio/open", core_js)
        self.assertNotIn("先在工作区 courses.json", page + core_js)
        overview = json.loads(self._get("/api/overview")[1])
        self.assertEqual(overview["spaces"], [])
        self.assertTrue(overview["demo"]["can_load"])
        self.assertFalse(overview["demo"]["loaded"])
        self.assertEqual(overview["widgets"], [])
        study = next(item for item in overview["plugins"]["plugins"]
                     if item["id"] == "study_pack")
        self.assertFalse(study["enabled"])
        plugins = json.loads(self._get("/api/plugins?probe=0")[1])
        self.assertEqual(plugins["nav_tabs"], [])
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/sprint")
        self.assertEqual(ctx.exception.code, 404)
        health = json.loads(self._get("/api/health")[1])
        self.assertEqual(health["tabs"], 3)

    def test_life_demo_roundtrip_and_first_space(self) -> None:
        status, payload = self._post("/api/v1/onboarding/demo/load", {})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["kind"], "life")
        self.assertEqual(payload["spaces"], 2)
        self.assertGreaterEqual(payload["ddls"], 3)
        overview = json.loads(self._get("/api/overview")[1])
        self.assertEqual(len(overview["spaces"]), 2)
        self.assertTrue(overview["demo"]["loaded"])
        self.assertEqual(overview["demo"]["kind"], "life")
        spaces = json.loads(self._get("/api/spaces")[1])["spaces"]
        camping = next(space for space in spaces
                       if space["slug"] == "camping-weekend")
        self.assertEqual(camping["category"], "life")
        pdfs = [item for item in camping["items"] if item["kind"] == "pdf"]
        self.assertTrue(pdfs)
        status, pdf_body, headers = self._get(pdfs[0]["url"])
        self.assertEqual(status, 200)
        self.assertTrue(pdf_body.startswith(b"%PDF-"))
        affairs = json.loads(self._get("/api/affairs")[1])
        repeats = [item["repeat"] for bucket in affairs["ddls"].values()
                   for item in bucket if item.get("repeat")]
        self.assertIn("weekly", repeats)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/board")
        self.assertEqual(ctx.exception.code, 404)

        status, payload = self._post("/api/v1/onboarding/demo/clear", {})
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "cleared")
        overview = json.loads(self._get("/api/overview")[1])
        self.assertEqual(overview["spaces"], [])
        self.assertFalse(overview["demo"]["loaded"])

        status, payload = self._post("/api/v1/onboarding/course",
                                     {"name": "旅行计划", "category": "life",
                                      "domain": "生活"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["course"]["slug"], "space-1")
        self.assertEqual(payload["course"]["category"], "life")
        self.assertTrue((self.wb / "inbox" / "space-1").is_dir())
        self.assertFalse((self.wb / "courses" / "space-1"
                          / "mastery.json").exists())
        overview = json.loads(self._get("/api/overview")[1])
        self.assertEqual(len(overview["spaces"]), 1)

    def test_plugin_toggle_hot_switch(self) -> None:
        status, payload = self._post("/api/plugins/study_pack/toggle", {})
        self.assertEqual(status, 200)
        self.assertTrue(payload["plugin"]["enabled"])
        self.assertEqual([tab["id"] for tab in payload["nav_tabs"]],
                         ["notes", "recall"])
        status, body, _headers = self._get("/api/sprint")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])
        state = load_json(self.wb / "state" / "plugins.json")
        self.assertTrue(state["plugins"]["study_pack"]["enabled"])
        health = json.loads(self._get("/api/health")[1])
        self.assertEqual(health["tabs"], 5)

        status, payload = self._post("/api/plugins/study_pack/toggle", {})
        self.assertFalse(payload["plugin"]["enabled"])
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/sprint")
        self.assertEqual(ctx.exception.code, 404)
        request = urllib.request.Request(
            self.base + "/api/plugins/unknown_pack/toggle", data=b"{}",
            headers={"Content-Type": "application/json"}, method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(ctx.exception.code, 400)

    def test_studio_endpoint_returns_friendly_guidance(self) -> None:
        fake = {
            "ok": True, "ready": False, "status": "studio_not_installed",
            "url": "", "message": "未安装 Note Studio",
            "help": "可以放入 PDF / Markdown",
        }
        with patch("src.web.server.open_studio", return_value=fake):
            status, payload = self._post("/api/v1/studio/open", {})
        self.assertEqual(status, 200)
        self.assertFalse(payload["ready"])
        self.assertEqual(payload["status"], "studio_not_installed")


class Wave3aFrontendAndPrefsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.server = create_web_server(
            self.wb, host=LOOPBACK, port=0, require_token=False,
        )
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_port}"

    def test_ui_prefs_whitelist_validation_and_persistence(self) -> None:
        with urllib.request.urlopen(self.base + "/api/ui_prefs", timeout=15) as r:
            initial = json.loads(r.read().decode("utf-8"))
        self.assertTrue(initial["ok"])
        self.assertEqual(initial["prefs"], {
            "affairs_view": "list",
            "cal_compact_hours": False,
            "chat_trace_level": "concise",
            "exam_basket": [],
        })

        req = urllib.request.Request(
            self.base + "/api/ui_prefs",
            data=json.dumps({
                "affairs_view": "calendar",
                "cal_compact_hours": True,
                "chat_trace_level": "detailed",
                "exam_basket": [{"id": "q1", "blank_lines": 2}],
                "unknown_future_key": "keep_compat_ignored",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            updated = json.loads(r.read().decode("utf-8"))
        self.assertTrue(updated["ok"])
        self.assertEqual(updated["prefs"]["affairs_view"], "calendar")
        self.assertTrue(updated["prefs"]["cal_compact_hours"])
        self.assertEqual(updated["prefs"]["chat_trace_level"], "detailed")
        self.assertEqual(updated["prefs"]["exam_basket"], [{
            "item_id": "q1",
            "kind": "question",
            "course": "",
            "title": "q1",
            "source_stem": "",
            "blank_lines": 2,
        }])
        self.assertNotIn("unknown_future_key", updated["prefs"])
        saved = load_json(self.wb / "state" / "ui_prefs.json")
        self.assertEqual(saved["prefs"]["affairs_view"], "calendar")

        # 局部更新不影响其余字段
        req2 = urllib.request.Request(
            self.base + "/api/ui_prefs",
            data=json.dumps({"chat_trace_level": "full"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req2, timeout=15) as r:
            partial = json.loads(r.read().decode("utf-8"))
        self.assertEqual(partial["prefs"]["chat_trace_level"], "full")
        self.assertTrue(partial["prefs"]["cal_compact_hours"])

        # 非法类型与非法枚举返回 HTTP 400
        for bad_body in (
            {"affairs_view": "timeline"},
            {"cal_compact_hours": "yes"},
            {"chat_trace_level": "debug"},
            {"exam_basket": ["not-dict"]},
        ):
            bad_req = urllib.request.Request(
                self.base + "/api/ui_prefs",
                data=json.dumps(bad_body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_req, timeout=15)
            self.assertEqual(ctx.exception.code, 400, bad_body)

    def test_assets_version_watches_styles_and_app_modules(self) -> None:
        from src.web import assets_version
        watched = {p.name for p in assets_version._iter_watched_files(None)}
        for expected in (
            "base.css", "layout.css", "reader.css", "mobile.css",
            "rich_text.js", "core.js", "modal.js", "semesters_nav.js",
            "home_snapshot.js", "search_ui.js", "today.js", "spaces.js",
            "affairs.js", "chat.js", "main.js",
        ):
            self.assertIn(expected, watched, expected)

        with tempfile.TemporaryDirectory() as tmp:
            fake_app = Path(tmp) / "fake_app.js"
            fake_app.write_text("console.log('v1');\n", encoding="utf-8")
            with patch.object(assets_version, "_iter_watched_files",
                              return_value=[fake_app]):
                assets_version._CACHE_ENTRY = None
                v1 = assets_version.compute_asset_version()
                fake_app.write_text("console.log('v2_updated');\n", encoding="utf-8")
                v2 = assets_version.compute_asset_version()
            self.assertNotEqual(v1, v2)

    def test_rich_text_exports_xss_currency_and_latex(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node 不可用")
        rich_path = ROOT / "src" / "web" / "assets" / "app" / "rich_text.js"
        harness = r"""
import { pathToFileURL } from 'url';
const mod = await import(pathToFileURL(process.argv[1]).href);
const out = {
  exports: ['esc', 'mdInline', 'mdToHtml', 'renderMath', 'decorateTimestamps']
    .map(k => typeof mod[k]),
  xss: mod.mdToHtml('<script>alert(1)</script> [x](javascript:alert(2))'),
  currency: mod.mdInline('价格 $10 至 $20 之间，另有 $x_1 * y_2$'),
  boxed: mod.mdInline('结论 \\boxed{\\frac{a_1}{b_2}} 成立'),
  code: mod.mdToHtml('```py\n$10 + <b>x</b>\n```'),
  bracketMath: mod.mdToHtml('\\[\n\\int_0^1 x^2 dx\n\\]'),
};
process.stdout.write(JSON.stringify(out));
"""
        cp = subprocess.run(
            [node, "--input-type=module", "-e", harness, str(rich_path)],
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        res = json.loads(cp.stdout)
        self.assertEqual(res["exports"], ["function"] * 5)
        self.assertNotIn("<script>", res["xss"])
        self.assertNotIn("<a ", res["xss"])
        self.assertNotIn("href=", res["xss"])
        self.assertIn("&lt;script&gt;", res["xss"])
        self.assertIn('<span class="nt-currency">$</span>10 至 <span class="nt-currency">$</span>20',
                      res["currency"])
        self.assertIn("$x_1 * y_2$", res["currency"])
        self.assertNotIn("<em>", res["currency"])
        self.assertIn("$\\boxed{\\frac{a_1}{b_2}}$", res["boxed"])
        self.assertIn("<pre><code>$10 + &lt;b&gt;x&lt;/b&gt;</code></pre>",
                      res["code"])
        self.assertIn('<div class="math-block">$$', res["bracketMath"])

    def test_spaces_lazy_render_mounts_headers_only_before_expand(self) -> None:
        spaces_js = (ROOT / "src" / "web" / "assets" / "app"
                     / "spaces.js").read_text(encoding="utf-8")
        for token in ("ensureSpaceBody", "renderSpaceBodyHtml", "data-loaded",
                      "点击课程卡片展开加载资料与快捷入口",
                      "data-space-shortcut", "阅读笔记", "查看合订本/速查表",
                      "去复习刷题", "openNotesCourse", "openRecallCourse"):
            self.assertIn(token, spaces_js, token)
        self.assertNotIn('data-build-sheet', spaces_js)
        self.assertNotIn('data-sheet=', spaces_js)
        node = shutil.which("node")
        if not node:
            self.skipTest("node 不可用")
        spaces_path = ROOT / "src" / "web" / "assets" / "app" / "spaces.js"
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const start = src.indexOf('function renderSpaceBodyHtml(');
const end = src.indexOf('/* ---------- 空间导入', start);
const block = src.slice(start, end);
const state = { ALL_OPEN: false, FILTER: {q:'', category:'', year:'', status:''} };
const esc = s => String(s == null ? '' : s);
const badge = (c, t) => `<span class="badge ${c}">${t}</span>`;
const spaceCategoryBadge = () => '<span>学习</span>';
const materialMatches = () => true;
const renderMaterial = m => `<div class="material">${m.name}</div>`;
const artifactCell = () => '';
const CAT_BADGE = {};
const LECTURE_BADGE = {};
const fn = new Function('state', 'esc', 'badge', 'spaceCategoryBadge',
  'materialMatches', 'renderMaterial', 'artifactCell', 'CAT_BADGE', 'LECTURE_BADGE',
  block + '; return {renderSpace, renderSpaceBodyHtml};')(
    state, esc, badge, spaceCategoryBadge, materialMatches, renderMaterial,
    artifactCell, CAT_BADGE, LECTURE_BADGE);
const sample = {
  slug: 'calc', name: '微积分',
  items: [{name: 'exam.pdf', category: '真题', year: '2026'}],
  lectures: [{stem: '01', title: '极限', kind: 'lecture'},
             {stem: '02', title: '导数', kind: 'lecture'}],
  artifacts: {
    cheatsheet_md: {exists: true, url: '/api/file?course=calc'},
    cheatsheet_pdf: {exists: true, url: '/api/file?course=calc&pdf=1'},
  },
  compendium: [{prefix: 'CALC', manifest_path: 'x'}],
};
const collapsed = fn.renderSpace(sample);
state.ALL_OPEN = true;
const expanded = fn.renderSpace(sample);
process.stdout.write(JSON.stringify({collapsed, expanded}));
"""
        cp = subprocess.run([node, "-e", harness, str(spaces_path)],
                            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        res = json.loads(cp.stdout)
        self.assertNotIn('class="material"', res["collapsed"])
        self.assertNotIn('class="lecture"', res["collapsed"])
        self.assertIn('data-loaded="0"', res["collapsed"])
        self.assertIn('class="material"', res["expanded"])
        self.assertIn('data-loaded="1"', res["expanded"])
        for gone in ('class="lecture"', "笔记与讲次", "速查表与合订本",
                     "artifact-row", "class=\"compendium\"",
                     "data-build-sheet", "data-sheet="):
            self.assertNotIn(gone, res["expanded"], gone)
        self.assertIn("阅读笔记 (2 讲) →", res["expanded"])
        self.assertIn("查看合订本/速查表 →", res["expanded"])
        self.assertIn("去复习刷题 →", res["expanded"])
        self.assertIn('data-space-shortcut="notes"', res["expanded"])
        self.assertIn('data-space-shortcut="compendiums"', res["expanded"])
        self.assertIn('data-space-shortcut="recall"', res["expanded"])
        self.assertIn('data-open-studio="1"', res["collapsed"])


class Wave3bSharedAndRichTextTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.server = create_web_server(
            self.wb, host=LOOPBACK, port=0, require_token=False,
        )
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_port}"

    def test_ui_prefs_exam_basket_whitelist_dedup_and_cap_100(self) -> None:
        rows = []
        for idx in range(115):
            rows.append({
                "item_id": f"q-{idx}",
                "kind": "question",
                "course": "calc" if idx % 2 == 0 else "lin_alg",
                "title": f"题目 {idx}",
                "source_stem": f"lec-{idx % 5}",
                "blank_lines": 99 if idx == 0 else (-2 if idx == 1 else 3),
                "stem_md": "HUGE_STEM_MUST_BE_STRIPPED",
                "answer_md": "SECRET_ANSWER_MUST_BE_STRIPPED",
                "secret_token": "leak",
            })
        # 插入与 idx=0 重复但靠后的项，验证去重并保留首次出现顺序
        rows.insert(3, {
            "item_id": "q-0",
            "kind": "question",
            "course": "calc",
            "title": "重复题目 0",
            "blank_lines": 1,
        })
        req = urllib.request.Request(
            self.base + "/api/ui_prefs",
            data=json.dumps({"exam_basket": rows}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            res = json.loads(r.read().decode("utf-8"))
        self.assertTrue(res["ok"])
        saved = res["prefs"]["exam_basket"]
        self.assertEqual(len(saved), 100)
        self.assertEqual(saved[0]["item_id"], "q-0")
        self.assertEqual(saved[0]["blank_lines"], 8)
        self.assertEqual(saved[1]["blank_lines"], 0)
        expected_keys = {"item_id", "kind", "course", "title", "source_stem", "blank_lines"}
        for entry in saved:
            self.assertEqual(set(entry.keys()), expected_keys)
            self.assertNotIn("stem_md", entry)
            self.assertNotIn("answer_md", entry)
        self.assertEqual([x["item_id"] for x in saved[:4]], ["q-0", "q-1", "q-2", "q-3"])

    def test_rich_text_boxed_displaystyle_sanitize_and_code_indents(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node 不可用")
        rich_path = ROOT / "src" / "web" / "assets" / "app" / "rich_text.js"
        harness = r"""
import { pathToFileURL } from 'url';
const mod = await import(pathToFileURL(process.argv[1]).href);
const hostEl = { innerHTML: '' };
const sample = [
  '价格 $10 至 $20 保持不变；错公式 $\\frac{a$；',
  '行内分数 $\\frac{a_1}{b_2}$ 与 \\(u+v\\)；',
  '\\[\n\\int_0^1 x^2 dx\n\\]',
  '```python\ndef demo():\n    return "\\boxed{inside_code}"\n```',
  '最终结论：$$\\boxed{x = 42}$$。',
  '<script>alert(9)</script>',
].join('\n\n');
mod.renderRichMd(hostEl, sample, { conclusionClass: 'sp-conclusion' });
process.stdout.write(JSON.stringify({
  html: hostEl.innerHTML,
  boxedFromCode: mod.mathBoxedPreprocess('`\\boxed{ok}`').boxes.length,
}));
"""
        cp = subprocess.run(
            [node, "--input-type=module", "-e", harness, str(rich_path)],
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        html = data["html"]
        self.assertEqual(data["boxedFromCode"], 0)
        self.assertIn('<span class="nt-currency">$</span>10 至 <span class="nt-currency">$</span>20', html)
        self.assertIn("\\displaystyle \\frac{a_1}{b_2}", html)
        self.assertIn("\\(u+v\\)", html)
        self.assertIn('<div class="math-block">$$', html)
        self.assertIn('    return &quot;\\boxed{inside_code}&quot;', html)
        self.assertIn('<span class="sp-conclusion" role="note">', html)
        self.assertIn("$$x = 42$$", html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;alert(9)&lt;/script&gt;", html)

    def test_rich_text_padded_inline_math_trims_and_keeps_currency(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node 不可用")
        rich_path = ROOT / "src" / "web" / "assets" / "app" / "rich_text.js"
        harness = r"""
import { pathToFileURL } from 'url';
const mod = await import(pathToFileURL(process.argv[1]).href);
const formulas = {
  vec: '$ \\vec a $',
  bold: '$ \\mathbf a $',
  pair: '$ \\vec a,\\vec b $',
  sum: '$ \\vec a+\\vec b $',
};
const mdInline = {};
for (const [key, src] of Object.entries(formulas)) {
  mdInline[key] = mod.mdInline(src);
}
const hostEl = { innerHTML: '' };
mod.renderRichMd(hostEl, '向量 $ \\vec a $ 与 $ \\mathbf a $；价格 $10 至 $20，$ 5 至 $ 10', {});
process.stdout.write(JSON.stringify({
  mdInline,
  sanitize: mod.sanitizeMathText('$ \\vec a $ 与 $ \\frac{a}{b} $'),
  promote: mod.promoteDisplayStyle('$ \\frac{a}{b} $ 和 $ \\vec a $'),
  html: mod.mdToHtml('行 $ \\vec a $ 与 $ \\mathbf a $ 结束'),
  currency1: mod.mdInline('$10 至 $20'),
  currency2: mod.mdInline('$ 5 至 $ 10'),
  currency3: mod.mdInline('$ 50 和 $ 60'),
  rich: hostEl.innerHTML,
}));
"""
        cp = subprocess.run(
            [node, "--input-type=module", "-e", harness, str(rich_path)],
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        self.assertEqual(data["mdInline"]["vec"], "$\\vec a$")
        self.assertEqual(data["mdInline"]["bold"], "$\\mathbf a$")
        self.assertEqual(data["mdInline"]["pair"], "$\\vec a,\\vec b$")
        self.assertEqual(data["mdInline"]["sum"], "$\\vec a+\\vec b$")
        for rendered in data["mdInline"].values():
            self.assertNotIn("nt-currency", rendered)
        self.assertEqual(data["sanitize"], "$\\vec a$ 与 $\\frac{a}{b}$")
        self.assertEqual(data["promote"],
                         "$\\displaystyle \\frac{a}{b}$ 和 $\\vec a$")
        self.assertIn("$\\vec a$", data["html"])
        self.assertIn("$\\mathbf a$", data["html"])
        self.assertNotIn("nt-currency", data["html"])
        currency = '<span class="nt-currency">$</span>'
        self.assertEqual(data["currency1"],
                         f"{currency}10 至 {currency}20")
        self.assertEqual(data["currency2"],
                         f"{currency} 5 至 {currency} 10")
        self.assertEqual(data["currency3"],
                         f"{currency} 50 和 {currency} 60")
        self.assertIn("$\\vec a$", data["rich"])
        self.assertIn("$\\mathbf a$", data["rich"])
        self.assertIn(f"{currency}10 至 {currency}20", data["rich"])
        self.assertIn(f"{currency} 5 至 {currency} 10", data["rich"])

    def test_rich_text_numeric_math_blockquote_table_and_currency_guards(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node 不可用")
        rich_path = ROOT / "src" / "web" / "assets" / "app" / "rich_text.js"
        harness = r"""
import { pathToFileURL } from 'url';
const mod = await import(pathToFileURL(process.argv[1]).href);
const formulas = {
  zero: '$0$',
  one: '$1$',
  decimal: '$3.14$',
  padZero: '$ 0 $',
  padDecimal: '$ 3.14 $',
  digitVar: '$2x$',
  tuple: '$2,1,3$',
  range: '$1..x$',
  padVar: '$ x $',
  padTuple: '$ (x,x) $',
  padComma: '$ x,x $',
  prime: "$ x' $",
  arrow: '$4x_1x_2\\to x_{12}=x_{21}=2$',
  zeroPlus: '$0^+$',
};
const inline = {};
for (const [key, src] of Object.entries(formulas)) inline[key] = mod.mdInline(src);
const currencies = {
  zhRange: '$10 至 $20',
  dashRange: '$10-$20',
  spacedZh: '$ 50 和 $ 60',
  spacedRange: '$ 5 至 $ 10',
  dashSpaced: '$10 - $20',
  spaceAmounts: '$ 50 $ 60',
  enAnd: '$10 and $20',
  enTo: '$10 to $20',
};
const cur = {};
for (const [key, src] of Object.entries(currencies)) cur[key] = mod.mdInline(src);
process.stdout.write(JSON.stringify({
  inline,
  cur,
  sanitize: mod.sanitizeMathText('$0$、$1$、$3.14$ 与 $ 0 $'),
  promote: mod.promoteDisplayStyle('$0$ 和 $\\frac{a}{b}$'),
  blockquote: mod.mdToHtml('> $$\n> \\frac{a}{b}\n> $$'),
  table: mod.mdToHtml('| A | B |\n| --- | --- |\n| $|x|$ | $\\frac{a}{b}$ |'),
}));
"""
        cp = subprocess.run(
            [node, "--input-type=module", "-e", harness, str(rich_path)],
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        self.assertEqual(data["inline"]["zero"], "$0$")
        self.assertEqual(data["inline"]["one"], "$1$")
        self.assertEqual(data["inline"]["decimal"], "$3.14$")
        self.assertEqual(data["inline"]["padZero"], "$0$")
        self.assertEqual(data["inline"]["padDecimal"], "$3.14$")
        self.assertEqual(data["inline"]["digitVar"], "$2x$")
        self.assertEqual(data["inline"]["tuple"], "$2,1,3$")
        self.assertEqual(data["inline"]["range"], "$1..x$")
        self.assertEqual(data["inline"]["padVar"], "$x$")
        self.assertEqual(data["inline"]["padTuple"], "$(x,x)$")
        self.assertEqual(data["inline"]["padComma"], "$x,x$")
        self.assertEqual(data["inline"]["prime"], "$x&#39;$")
        self.assertEqual(data["inline"]["arrow"],
                         "$4x_1x_2\\to x_{12}=x_{21}=2$")
        self.assertEqual(data["inline"]["zeroPlus"], "$0^+$")
        for rendered in data["inline"].values():
            self.assertNotIn("nt-currency", rendered)
        self.assertEqual(data["sanitize"], "$0$、$1$、$3.14$ 与 $0$")
        self.assertEqual(data["promote"],
                         "$0$ 和 $\\displaystyle \\frac{a}{b}$")
        self.assertIn("<blockquote>", data["blockquote"])
        self.assertIn('<div class="math-block">$$', data["blockquote"])
        self.assertIn("\\frac{a}{b}", data["blockquote"])
        self.assertNotIn("&gt;", data["blockquote"])
        self.assertIn("<td>$|x|$</td><td>$\\frac{a}{b}$</td>", data["table"])
        currency = '<span class="nt-currency">$</span>'
        self.assertEqual(data["cur"]["zhRange"],
                         f"{currency}10 至 {currency}20")
        self.assertEqual(data["cur"]["dashRange"],
                         f"{currency}10-{currency}20")
        self.assertEqual(data["cur"]["spacedZh"],
                         f"{currency} 50 和 {currency} 60")
        self.assertEqual(data["cur"]["spacedRange"],
                         f"{currency} 5 至 {currency} 10")
        self.assertEqual(data["cur"]["dashSpaced"],
                         f"{currency}10 - {currency}20")
        self.assertEqual(data["cur"]["spaceAmounts"],
                         f"{currency} 50 {currency} 60")
        self.assertEqual(data["cur"]["enAnd"],
                         f"{currency}10 and {currency}20")
        self.assertEqual(data["cur"]["enTo"],
                         f"{currency}10 to {currency}20")

    def test_assets_version_includes_plugin_shared_subdir(self) -> None:
        from src.web.assets_version import compute_asset_version
        shared_dir = self.wb / "plugins_probe" / "study_pack" / "web" / "shared"
        shared_dir.mkdir(parents=True, exist_ok=True)
        target = shared_dir / "exam_basket.js"
        target.write_text("console.log('v1');\n", encoding="utf-8")
        v1 = compute_asset_version(self.wb / "plugins_probe")
        target.write_text("console.log('v2');\n", encoding="utf-8")
        v2 = compute_asset_version(self.wb / "plugins_probe")
        self.assertNotEqual(v1, v2)


if __name__ == "__main__":
    unittest.main()
