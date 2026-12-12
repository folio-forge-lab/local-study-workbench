# -*- coding: utf-8 -*-
"""Web 控制台：五标签页、离线资产、Token 鉴权、动作与图片录题。"""
from __future__ import annotations

import json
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


class NetTests(unittest.TestCase):
    def test_loopback_detection(self) -> None:
        self.assertTrue(is_local_host("localhost"))
        self.assertTrue(is_local_host("127" ".0.0.1"))
        self.assertTrue(is_local_host("::1"))
        self.assertFalse(is_local_host("192.0.2.1"))
        self.assertFalse(is_local_host(""))


class WebTests(unittest.TestCase):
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
        self.base = f"http://localhost:{self.server.server_address[1]}"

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

    def test_five_tabs_and_offline_katex(self) -> None:
        status, body, _headers = self._get("/")
        self.assertEqual(status, 200)
        page = body.decode("utf-8")
        self.assertEqual(page.count('data-tab="'), 5)
        self.assertEqual(page.count('<button class="tab'), 5)
        for label in ("冲刺", "看板", "工坊", "考试", "事务"):
            self.assertIn(label, page)
        self.assertIn("全部展开", page)
        self.assertIn("全部收起", page)
        self.assertIn("--radius", page)
        self.assertIn("/api/v1/studio/open", page)
        self.assertIn("三步快速上手", page)
        self.assertNotIn("先在工作区 courses.json", page)
        self.assertIn("/assets/katex/katex.min.css", page)
        self.assertIn("/assets/katex/contrib/auto-render.min.js", page)
        self.assertNotIn("cdn.", page.lower())
        status, asset, headers = self._get("/assets/katex/katex.min.js")
        self.assertEqual(status, 200)
        self.assertGreater(len(asset), 1000)
        self.assertIn("javascript", headers.get("Content-Type", ""))
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/assets/katex/../server.py")
        self.assertEqual(ctx.exception.code, 404)

    def test_all_views(self) -> None:
        for path in ("/api/overview", "/api/sprint", "/api/recall",
                     "/api/board", "/api/workshop", "/api/exam",
                     "/api/affairs"):
            status, body, _headers = self._get(path)
            self.assertEqual(status, 200, path)
            payload = json.loads(body)
            self.assertTrue(payload["ok"], path)
        board = json.loads(self._get("/api/board")[1])
        self.assertEqual(len(board["bricks"]), 13)
        self.assertEqual(len(board["heatmap"]), 4)
        workshop = json.loads(self._get("/api/workshop")[1])
        self.assertEqual(len(workshop["courses"]), 2)
        exam = json.loads(self._get("/api/exam")[1])
        self.assertEqual(len(exam["courses"]), 2)
        affairs = json.loads(self._get("/api/affairs")[1])
        self.assertEqual(len(affairs["events"]), 2)
        overview = json.loads(self._get("/api/overview")[1])
        self.assertEqual(len(overview["courses"]), 2)
        self.assertEqual(overview["totals"]["bricks"], 13)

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
        self.base = f"http://localhost:{self.server.server_address[1]}"

    def test_token_required_and_cookie(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(self.base + "/", timeout=10)
        self.assertEqual(ctx.exception.code, 401)

        request = urllib.request.Request(
            self.base + "/?token=demo-web-token")
        with urllib.request.urlopen(request, timeout=10) as response:
            self.assertEqual(response.status, 200)
            cookie = response.headers.get("Set-Cookie", "")
        self.assertIn("folioforge_token=demo-web-token", cookie)
        cookie_value = cookie.split(";", 1)[0]

        request = urllib.request.Request(
            self.base + "/api/overview", headers={"Cookie": cookie_value})
        with urllib.request.urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertTrue(payload["ok"])

        request = urllib.request.Request(
            self.base + "/api/action",
            data=json.dumps({"action": "watchers.run",
                             "args": {"dry_run": True}}).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer demo-web-token"},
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
    """完全空工作区：首屏引导、演示课程加载/清空、首门课程与 Studio 引导。"""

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
        self.base = f"http://localhost:{self.server.server_address[1]}"

    def _get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=30) as response:
            return response.status, response.read()

    def _post(self, path: str, payload: dict):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(
                response.read().decode("utf-8"))

    def test_empty_page_and_overview(self) -> None:
        status, body = self._get("/")
        self.assertEqual(status, 200)
        page = body.decode("utf-8")
        self.assertIn("三步快速上手", page)
        self.assertIn("/api/v1/studio/open", page)
        self.assertNotIn("先在工作区 courses.json", page)
        overview = json.loads(self._get("/api/overview")[1])
        self.assertEqual(overview["courses"], [])
        self.assertTrue(overview["demo"]["can_load"])
        self.assertFalse(overview["demo"]["loaded"])

    def test_demo_roundtrip_and_first_course(self) -> None:
        status, payload = self._post("/api/v1/onboarding/demo/load", {})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["courses"], 2)
        self.assertEqual(payload["bricks"], 13)
        self.assertGreater(payload["questions"], 0)
        overview = json.loads(self._get("/api/overview")[1])
        self.assertEqual(len(overview["courses"]), 2)
        self.assertTrue(overview["demo"]["loaded"])
        self.assertEqual(overview["totals"]["bricks"], 13)

        status, payload = self._post("/api/v1/onboarding/demo/clear", {})
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "cleared")
        overview = json.loads(self._get("/api/overview")[1])
        self.assertEqual(overview["courses"], [])
        self.assertFalse(overview["demo"]["loaded"])

        status, payload = self._post("/api/v1/onboarding/course",
                                     {"name": "测试课程", "domain": "测试"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["course"]["slug"], "course-1")
        self.assertTrue((self.wb / "inbox" / "course-1").is_dir())
        overview = json.loads(self._get("/api/overview")[1])
        self.assertEqual(len(overview["courses"]), 1)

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


if __name__ == "__main__":
    unittest.main()
