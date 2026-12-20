# -*- coding: utf-8 -*-
"""网关：斜杠命令、NL 确认状态机、Bearer Token 与 CLI 调试。"""
from __future__ import annotations

import base64
import http.client
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.gateway import CommandRouter, create_server  # noqa: E402
from src.gateway.imports import (  # noqa: E402
    MAX_IMPORT_BYTES,
    MAX_PDF_BYTES,
    MAX_TEXT_CHARS,
)
from src.plugins.health import register_external_probes  # noqa: E402
from src.web import data as web_data  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))


class Clock:
    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment

    def advance(self, seconds: int) -> None:
        self.moment += timedelta(seconds=seconds)


class StubLLM:
    def __init__(self, payload=None, error: Exception | None = None) -> None:
        self.payload = payload
        self.error = error

    def complete(self, prompt: str, *, system: str = "") -> str:
        if self.error is not None:
            raise self.error
        return json.dumps(self.payload or {}, ensure_ascii=False)

    def complete_messages(self, messages, *, system: str = "") -> str:
        return self.complete(str(messages[-1].get("content") if messages else ""),
                             system=system)


class RouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.workspace = Workspace.open(self.wb)
        self.clock = Clock(datetime(2026, 12, 11, 9, 0))
        self.router = CommandRouter(
            self.workspace, llm=None, now_provider=self.clock,
            confirmation_ttl_sec=60)

    def handle(self, text: str) -> dict:
        return self.router.handle({"text": text})

    def test_help_status_today(self) -> None:
        self.assertIn("/status", self.handle("/help")["message"])
        status = self.handle("/status")
        self.assertTrue(status["ok"])
        self.assertIn("2 门", status["message"])
        self.assertEqual(len(status["result"]["courses"]), 2)
        self.assertEqual(status["result"]["bricks"]["bricks"], 13)
        today = self.handle("/today")
        self.assertTrue(today["ok"])
        self.assertEqual(len(today["result"]["courses"]), 2)

    def test_status_semester_week_and_health_aggregate(self) -> None:
        self.workspace.register_semester(
            "2026-fall", display_name="2026 秋季学期",
            start_date="2026-09-07")
        self.workspace.set_active_semester("2026-fall")
        register_external_probes(self.wb, [{
            "probe_id": "demo.connector",
            "label": "示例连接器",
            "status": "degraded",
            "summary": "演示用的降级探针",
        }], now=self.clock.moment)
        router = CommandRouter(Workspace.open(self.wb), llm=None,
                               now_provider=self.clock)
        status = router.handle({"text": "/status"})
        self.assertTrue(status["ok"])
        # 2026-09-07 起第 14 教学周（2026-12-11）
        self.assertIn("学期：2026-fall · 第 14 教学周", status["message"])
        self.assertIn("健康：", status["message"])
        self.assertIn("示例连接器（需关注）", status["message"])
        self.assertEqual(status["result"]["semester"]["teaching_week"], 14)
        self.assertEqual(status["result"]["semester"]["active"], "2026-fall")
        self.assertGreaterEqual(status["result"]["health"]["total"], 4)
        issues = {item["id"] for item in status["result"]["health"]["issues"]}
        self.assertIn("demo.connector", issues)

    def test_status_without_start_date_only_shows_semester(self) -> None:
        status = self.handle("/status")
        self.assertIn("学期：2026-fall", status["message"])
        self.assertNotIn("教学周", status["message"])
        self.assertIsNone(status["result"]["semester"]["teaching_week"])
        self.assertIn("健康：", status["message"])

    def test_brick_search_detail_and_mark(self) -> None:
        hits = self.handle("/brick 极限")
        self.assertTrue(hits["ok"])
        self.assertTrue(hits["result"]["hits"])
        detail = self.handle("/brick 2026-09-07_limits#b001")
        self.assertIn("ε-δ", detail["message"])
        marked = self.handle("/brick 2026-09-07_limits#b001 yellow")
        self.assertTrue(marked["ok"])
        self.assertEqual(marked["result"]["record"]["status"], "yellow")
        mastery = load_json(self.workspace.paths("calculus-1")["mastery"])
        self.assertEqual(
            mastery["bricks"]["2026-09-07_limits#b001"]["status"], "yellow")

    def test_mock_paper_and_hint(self) -> None:
        paper = self.handle("/mock calculus-1 2")
        self.assertTrue(paper["ok"])
        self.assertEqual(
            paper["result"]["paper"]["counts"]["questions"], 2)
        hint = self.handle("/mock hint calculus-1 q-0001 2")
        self.assertTrue(hint["ok"])
        self.assertIn("提示 2/3", hint["message"])

    def test_ddl_crud_slash(self) -> None:
        added = self.handle(
            '/ddl add calculus-1 "2026-12-15 23:59" 演示任务')
        self.assertTrue(added["ok"])
        self.assertIn("已新增 DDL", added["message"])
        listed = self.handle("/ddl list 7d")
        self.assertTrue(any(item["title"] == "演示任务"
                            for item in listed["result"]["items"]))
        updated = self.handle("/ddl update 5 title=演示任务改名")
        self.assertEqual(updated["result"]["item"]["title"], "演示任务改名")
        completed = self.handle("/ddl done 5")
        self.assertEqual(completed["result"]["item"]["status"], "completed")
        deleted = self.handle("/ddl delete 5")
        self.assertTrue(deleted["ok"])
        self.assertNotIn(5, [item["id"] for item in
                             load_json(self.wb / "ddls.json")])

    def test_legacy_structured_commands(self) -> None:
        added = self.router.handle({
            "command": "add_ddl",
            "args": {"course": "calculus-1", "title": "Legacy 任务",
                     "due": "2026-12-18 23:59"},
        })
        self.assertTrue(added["ok"])
        listed = self.router.handle({"command": "list_ddls",
                                     "args": {"status": "pending"}})
        self.assertTrue(any(item["title"] == "Legacy 任务"
                            for item in listed["result"]["items"]))
        queued = self.router.handle({
            "command": "queue_notify",
            "args": {"content": "演示通知", "priority": "urgent"},
        })
        self.assertTrue(queued["ok"])
        refreshed = self.router.handle({
            "command": "refresh_sessions",
            "args": {"course": "calculus-1"},
        })
        self.assertTrue(refreshed["ok"])

    def test_natural_language_guidance_without_llm(self) -> None:
        response = self.handle("帮我看看今天有什么要复习的")
        self.assertTrue(response["ok"])
        self.assertFalse(response["result"]["handled"])
        self.assertIn("/today", response["message"])

    def test_natural_language_write_requires_confirmation(self) -> None:
        stub = StubLLM({
            "mode": "confirm",
            "tool": "ddl_add",
            "args": {"course": "calculus-1", "title": "自然语言任务",
                     "due": "2026-12-25 23:59"},
            "summary": "新增待办「自然语言任务」截止 12 月 25 日",
        })
        router = CommandRouter(self.workspace, llm=stub,
                               now_provider=self.clock)
        proposed = router.handle({"text": "帮我加一个 12 月 25 日的任务"})
        self.assertTrue(proposed["ok"])
        self.assertIsNotNone(proposed["confirm"])
        self.assertTrue(
            (self.wb / "state" / "pending_actions.json").is_file())
        self.assertFalse(any(item["title"] == "自然语言任务"
                             for item in load_json(self.wb / "ddls.json")))
        confirmed = router.handle({"text": "确认"})
        self.assertTrue(confirmed["ok"])
        self.assertIn("已执行", confirmed["message"])
        self.assertTrue(any(item["title"] == "自然语言任务"
                            for item in load_json(self.wb / "ddls.json")))

    def test_natural_language_cancel_and_expiry(self) -> None:
        stub = StubLLM({
            "mode": "confirm",
            "tool": "ddl_add",
            "args": {"course": "calculus-1", "title": "取消的任务",
                     "due": "2026-12-25 23:59"},
            "summary": "新增待办「取消的任务」",
        })
        router = CommandRouter(self.workspace, llm=stub,
                               now_provider=self.clock)
        router.handle({"text": "加一个任务"})
        cancelled = router.handle({"text": "取消"})
        self.assertIn("已取消", cancelled["message"])

        clock = Clock(datetime(2026, 12, 11, 9, 0))
        router = CommandRouter(self.workspace, llm=stub, now_provider=clock)
        router.handle({"text": "加一个任务"})
        clock.advance(61)
        expired = router.handle({"text": "确认"})
        self.assertIn("没有待确认操作", expired["message"])

    def test_llm_failure_falls_back(self) -> None:
        router = CommandRouter(self.workspace,
                               llm=StubLLM(error=RuntimeError("boom")),
                               now_provider=self.clock)
        response = router.handle({"text": "随便说点什么"})
        self.assertTrue(response["ok"])
        self.assertIn("llm_error", response["result"])
        self.assertIn("/help", response["message"])


class GatewayHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.server = create_server(self.wb, host="localhost", port=0,
                                    token="demo-gateway-token")
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _post(self, payload, headers=None):
        request = urllib.request.Request(
            self.base + "/api/bot/command",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST")
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(
                response.read().decode("utf-8"))

    def test_auth_and_command(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post({"text": "/status"})
        self.assertEqual(ctx.exception.code, 401)

        status, payload = self._post(
            {"text": "/status"},
            {"Authorization": "Bearer demo-gateway-token"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertIn("2 门", payload["message"])

        status, payload = self._post(
            {"command": "/today"},
            {"X-Gateway-Token": "demo-gateway-token"})
        self.assertTrue(payload["ok"])

        request = urllib.request.Request(self.base + "/health")
        with urllib.request.urlopen(request, timeout=10) as response:
            health = json.loads(response.read().decode("utf-8"))
        self.assertTrue(health["ok"])
        self.assertTrue(health["auth"])

    def test_bad_requests(self) -> None:
        request = urllib.request.Request(
            self.base + "/api/bot/command", data=b"not-json",
            headers={"Authorization": "Bearer demo-gateway-token",
                     "Content-Type": "application/json"}, method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(ctx.exception.code, 400)

        request = urllib.request.Request(self.base + "/nope")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(ctx.exception.code, 404)

    def test_studio_endpoint(self) -> None:
        fake = {
            "ok": True, "ready": False, "status": "studio_not_installed",
            "url": "", "message": "未安装 Note Studio",
            "help": "可以放入 PDF / Markdown",
        }
        with patch("src.gateway.server.open_studio", return_value=fake):
            request = urllib.request.Request(
                self.base + "/api/v1/studio/open", data=b"{}",
                headers={"Authorization": "Bearer demo-gateway-token",
                         "Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request, timeout=10) as response:
                payload = json.loads(response.read().decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["ready"])
        self.assertEqual(payload["status"], "studio_not_installed")

    def test_cli_direct_command(self) -> None:
        cp = subprocess.run(
            [sys.executable, "-m", "src.gateway", "--data-dir", str(self.wb),
             "--cmd", "/status", "--json"],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        payload = json.loads(cp.stdout)
        self.assertTrue(payload["ok"])
        self.assertIn("2 门", payload["message"])


class GatewayImportTests(unittest.TestCase):
    """标准插件导入：PDF / Markdown / 知识砖 / 课程元数据。"""

    PDF = (b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"
           b"trailer\n<<>>\n%%EOF\n")

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.server = create_server(self.wb, host="localhost", port=0,
                                    token="demo-gateway-token")
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"
        self.auth = {"Authorization": "Bearer demo-gateway-token"}

    def _post(self, payload, path="/api/v1/import/bundle", headers=None):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST")
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(
                response.read().decode("utf-8"))

    def _bundle(self, **overrides):
        bundle = {
            "schema_version": "1.0",
            "import_id": "demo-import-1",
            "course": {"slug": "demo-import", "display_name": "导入演示课",
                       "domain": "math", "semester": "2026-fall"},
            "session": {"session_id": "2026-03-05_lecture-3",
                        "title": "第 3 讲：演示", "lecture_date": "2026-03-05"},
            "notes": {
                "markdown": "# 第 3 讲\n\n演示公式 $a^2+b^2=c^2$。\n",
                "pdf_base64": base64.b64encode(self.PDF).decode("ascii"),
                "pdf_name": "../第3讲.pdf",
            },
            "bricks": [{"brick_id": "2026-03-05_lecture-3#b001",
                        "title": "演示定理", "kind": "theorem",
                        "body_md": "演示正文"}],
            "metadata": {"pipeline": "demo"},
        }
        bundle.update(overrides)
        return bundle

    def test_import_schema_and_bundle(self) -> None:
        request = urllib.request.Request(
            self.base + "/api/v1/import/schema", headers=self.auth)
        with urllib.request.urlopen(request, timeout=10) as response:
            schema = json.loads(response.read().decode("utf-8"))
        self.assertTrue(schema["ok"])
        self.assertEqual(schema["endpoint"], "/api/v1/import/bundle")
        self.assertIn("notes", schema["fields"])

        status, payload = self._post(self._bundle(), headers=self.auth)
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["import_id"], "demo-import-1")
        self.assertTrue(payload["course_created"])
        self.assertIn("pdf", payload["preview"])

        import_dir = (self.wb / "courses" / "demo-import" / "imports"
                      / "demo-import-1")
        self.assertEqual((import_dir / "notes" / "第3讲.pdf").read_bytes(),
                         self.PDF)
        self.assertTrue((import_dir / "notes" / "notes.md").is_file())
        self.assertTrue((import_dir / "bricks" / "2026-03-05_lecture-3"
                         ".bricks.json").is_file())
        metadata = json.loads((import_dir / "metadata.json").read_text(
            encoding="utf-8"))
        self.assertEqual(metadata["metadata"]["pipeline"], "demo")
        raw_metadata = (import_dir / "metadata.json").read_text(
            encoding="utf-8")
        self.assertNotIn("pdf_base64", raw_metadata)

        courses = load_json(self.wb / "courses.json")
        self.assertIn("demo-import",
                      [row["course_slug"] for row in courses["courses"]])

        workspace = Workspace.open(self.wb)
        materials = web_data.materials_view(workspace, "demo-import")
        items = materials["courses"][0]["items"]
        imported = next(item for item in items
                        if item["name"] == "第3讲.pdf")
        self.assertEqual(imported["category"], "导入笔记")
        self.assertEqual(imported["root"], "imports")

    def test_import_conflict_overwrite_and_invalid(self) -> None:
        self.assertTrue(self._post(self._bundle(), headers=self.auth)[1]["ok"])
        request = urllib.request.Request(
            self.base + "/api/v1/import/bundle",
            data=json.dumps(self._bundle()).encode("utf-8"),
            headers={"Content-Type": "application/json", **self.auth},
            method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=30)
        self.assertEqual(ctx.exception.code, 409)

        status, payload = self._post(
            self._bundle(overwrite=True), headers=self.auth)
        self.assertEqual(status, 200)
        self.assertTrue(payload["overwritten"])

        bad = self._bundle(import_id="demo-bad", notes={
            "pdf_base64": base64.b64encode(b"not a pdf").decode("ascii")})
        request = urllib.request.Request(
            self.base + "/api/v1/import/bundle",
            data=json.dumps(bad).encode("utf-8"),
            headers={"Content-Type": "application/json", **self.auth},
            method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=30)
        self.assertEqual(ctx.exception.code, 400)

        bad_slug = self._bundle(course={"slug": "Bad Slug!"})
        request = urllib.request.Request(
            self.base + "/api/v1/import/bundle",
            data=json.dumps(bad_slug).encode("utf-8"),
            headers={"Content-Type": "application/json", **self.auth},
            method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=30)
        self.assertEqual(ctx.exception.code, 400)

        request = urllib.request.Request(
            self.base + "/api/v1/import/bundle",
            data=json.dumps(self._bundle()).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=30)
        self.assertEqual(ctx.exception.code, 401)

    def test_import_text_char_limit_boundary_returns_400(self) -> None:
        # 随机端口 localhost:0 + 临时工作区（setUp 已隔离，绝不触达 8765/8766）。
        self.assertEqual(MAX_TEXT_CHARS, 5_242_880)
        self.assertEqual(MAX_PDF_BYTES, 83_886_080)
        self.assertEqual(MAX_IMPORT_BYTES, 128_625_322)
        payload = self._bundle(
            import_id="demo-too-long",
            notes={"markdown": "A" * (MAX_TEXT_CHARS + 1)},
        )
        request = urllib.request.Request(
            self.base + "/api/v1/import/bundle",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", **self.auth},
            method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=60)
        self.assertEqual(ctx.exception.code, 400)
        error = json.loads(ctx.exception.read().decode("utf-8"))
        self.assertFalse(error["ok"])
        self.assertIn("notes.markdown 超过长度上限（5242880 字符）。",
                      error["error"]["message"])

    def test_import_content_length_over_limit_returns_400_without_body(self) -> None:
        host, port = self.server.server_address[:2]
        connection = http.client.HTTPConnection(host, port, timeout=10)
        try:
            connection.putrequest("POST", "/api/v1/import/bundle")
            connection.putheader("Host", f"localhost:{port}")
            connection.putheader("Authorization",
                                 self.auth["Authorization"])
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Content-Length", str(MAX_IMPORT_BYTES + 1))
            connection.endheaders()
            response = connection.getresponse()
            raw = response.read().decode("utf-8")
        finally:
            connection.close()
        self.assertEqual(response.status, 400)
        error = json.loads(raw)
        self.assertFalse(error["ok"])
        self.assertEqual(error["error"], "请求体为空或过大")


if __name__ == "__main__":
    unittest.main()
