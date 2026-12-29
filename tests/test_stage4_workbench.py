# -*- coding: utf-8 -*-
"""第四阶段 Workbench 验收：考前速查/薄弱点接口与卡片、info_feed 截止字段只读暴露。"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo  # noqa: E402
from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()
from src.web.server import create_web_server  # noqa: E402
from src.web.weakness_summary import build_weakness_payload  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))
NODE = shutil.which("node")


def _sample_snapshot() -> dict:
    return {
        "schema_version": "1.0",
        "generated_at": "2026-12-16T12:00:00+08:00",
        "updated_at": "2026-12-16T12:00:00+08:00",
        "available": True,
        "subjects": [
            {
                "course_id": "X1", "course_slug": "fixture-a",
                "course_name": "科目甲",
                "weak_points": [
                    {"kp": "知识点一", "wrong_count": 3, "attempts": 4,
                     "accuracy": 0.25, "mistake_summary": "注意符号与边界",
                     "last_practiced_at": "2026-12-16T10:00:00"},
                    {"kp": "知识点二", "wrong_count": 1, "attempts": 2,
                     "accuracy": 0.5, "mistake_summary": "核心公式 A+B",
                     "last_practiced_at": "2026-12-15T09:00:00"},
                ],
            },
            {
                "course_id": "X2", "course_slug": "fixture-b",
                "course_name": "科目乙",
                "weak_points": [
                    {"kp": "知识点三", "wrong_count": 5, "attempts": 5,
                     "accuracy": 0.0, "mistake_summary": "先判定义域",
                     "last_practiced_at": "2026-12-14T08:00:00"},
                ],
            },
        ],
    }


class WeaknessPayloadUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.path = self.tmp / "state" / "exam_weakness_summary.json"
        self.path.parent.mkdir(parents=True)

    def test_missing_invalid_and_empty_payload_degrade(self) -> None:
        missing = build_weakness_payload(self.path)
        self.assertTrue(missing["ok"])
        self.assertFalse(missing["available"])
        self.assertEqual(missing["source"], "missing")
        self.assertEqual(missing["subjects"], [])
        self.path.write_text("{broken", encoding="utf-8")
        invalid = build_weakness_payload(self.path)
        self.assertTrue(invalid["ok"])
        self.assertFalse(invalid["available"])
        self.assertEqual(invalid["source"], "invalid")
        self.path.write_text(json.dumps({"subjects": []}), encoding="utf-8")
        empty = build_weakness_payload(self.path)
        self.assertTrue(empty["ok"])
        self.assertFalse(empty["available"])
        self.assertEqual(empty["subjects"], [])

    def test_normalization_and_accuracy_fallback(self) -> None:
        self.path.write_text(json.dumps({
            "subjects": [{
                "name": "科目甲",
                "weak_points": [
                    {"kp": "知识点A", "wrong_count": 2, "attempts": 5,
                     "mistake_summary": "易错点"},
                    {"kp": "知识点B", "wrong_count": 4,
                     "accuracy_percent": 20, "quick_note": "公式"},
                ],
            }],
        }, ensure_ascii=False), encoding="utf-8")
        payload = build_weakness_payload(self.path)
        self.assertTrue(payload["available"])
        subject = payload["subjects"][0]
        self.assertEqual(subject["course_name"], "科目甲")
        self.assertEqual(subject["weak_points"][0]["kp"], "知识点B")
        self.assertEqual(subject["weak_points"][0]["wrong_count"], 4)
        self.assertEqual(subject["weak_points"][0]["accuracy"], 0.2)
        self.assertEqual(subject["weak_points"][0]["summary"], "公式")
        second = subject["weak_points"][1]
        self.assertEqual(second["kp"], "知识点A")
        self.assertEqual(second["accuracy"], 0.6)
        self.assertEqual(second["accuracy_percent"], 60.0)


class WorkbenchStage4ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        state_dir = self.wb / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "plugins.json").write_text(json.dumps({
            "schema_version": "1.0",
            "plugins": {"info_feed": {"enabled": True, "source": "user"}},
        }), encoding="utf-8")
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"
        self.summary_path = self.tmp / "state" / "exam_weakness_summary.json"
        self.summary_path.parent.mkdir(parents=True, exist_ok=True)

    def _get(self, path: str):
        request = urllib.request.Request(self.base + path)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(
                response.read().decode("utf-8"))

    def _post(self, path: str, payload: dict):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(
                response.read().decode("utf-8"))

    def test_missing_summary_returns_200_available_false(self) -> None:
        status, payload = self._get("/api/study/weakness_summary")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["available"])
        self.assertEqual(payload["subjects"], [])
        self.assertEqual(payload["summary"],
                         {"subjects": 0, "weak_points": 0})

    def test_summary_renders_dynamic_subject_data(self) -> None:
        self.summary_path.write_text(json.dumps(
            _sample_snapshot(), ensure_ascii=False), encoding="utf-8")
        status, payload = self._get("/api/study/weakness_summary")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["available"])
        self.assertEqual(payload["summary"],
                         {"subjects": 2, "weak_points": 3})
        names = [row["course_name"] for row in payload["subjects"]]
        self.assertEqual(names, ["科目乙", "科目甲"])
        jia = next(row for row in payload["subjects"]
                   if row["course_name"] == "科目甲")
        self.assertEqual([p["kp"] for p in jia["weak_points"]],
                         ["知识点一", "知识点二"])
        first = jia["weak_points"][0]
        self.assertEqual(first["wrong_count"], 3)
        self.assertEqual(first["accuracy_percent"], 25.0)
        self.assertIn("注意符号", first["mistake_summary"])

        # 删除快照后优雅降级
        self.summary_path.unlink()
        status2, empty = self._get("/api/study/weakness_summary")
        self.assertEqual(status2, 200)
        self.assertFalse(empty["available"])

    def test_info_feed_api_exposes_id_title_due_at_and_read(self) -> None:
        status, _ = self._post("/api/info_feed/sync", {"items": [{
            "id": "due-api-1", "source_id": "cs_push",
            "title": "截止字段检查", "category": "通知",
            "published_at": "2026-12-16 09:00",
            "deadline": "2026-12-17 09:00",
            "due_at": "2026-12-17T09:00:00",
        }]})
        self.assertEqual(status, 200)
        status, payload = self._get(
            "/api/info_feed?filter=all&show_read=1")
        self.assertEqual(status, 200)
        row = next(item for item in payload["items"]
                   if item["id"] == "due-api-1")
        self.assertEqual(row["title"], "截止字段检查")
        self.assertEqual(row["due_at"], "2026-12-17T09:00:00")
        self.assertIs(row["read"], False)
        self._post("/api/info_feed/read",
                    {"item_id": "due-api-1", "read": True})
        _status, payload2 = self._get(
            "/api/info_feed?filter=all&show_read=1")
        row2 = next(item for item in payload2["items"]
                    if item["id"] == "due-api-1")
        self.assertIs(row2["read"], True)
        self.assertEqual(row2["due_at"], "2026-12-17T09:00:00")

    def test_page_wiring_collapse_filter_and_foreground_refresh(self) -> None:
        parts = []
        for path in ("/", "/assets/styles/layout.css", "/assets/styles/mobile.css",
                     "/assets/app/core.js", "/assets/app/home_snapshot.js",
                     "/assets/app/today.js", "/assets/app/main.js"):
            request = urllib.request.Request(self.base + path)
            with urllib.request.urlopen(request, timeout=30) as response:
                self.assertEqual(response.status, 200)
                parts.append(response.read().decode("utf-8"))
        page = "\n".join(parts)
        for marker in ("weakness-card", "考前速查 / 薄弱点",
                       "weakness-toggle", "weakness-body",
                       "loadWeaknessSummary", "/api/study/weakness_summary",
                       "data-weakness-subject", "weakness-item",
                       "weakness-note", "weakness-list",
                       "grid-template-columns:1fr", "@media(max-width:767px)"):
            self.assertIn(marker, page)
        start = page.index("function runForegroundInstantSync(")
        end = page.index("function installForegroundInstantSync(", start)
        self.assertIn("loadWeaknessSummary()", page[start:end])
        today_start = page.index("async function loadToday(){")
        today_end = page.index("state.loaders.loadToday", today_start + 10)
        self.assertIn("loadWeaknessSummary()", page[today_start:today_end])

    def test_frontend_weakness_renderer(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('let WEAKNESS_SUMMARY = null;');
const end = src.indexOf('function renderHealthStrip(data){', start);
if (start < 0 || end < 0) throw new Error('weakness renderer block missing');
const esc = v => String(v == null ? '' : v).replace(/[&<>"']/g,
  c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtWhen = v => String(v || '').replace('T', ' ').slice(0, 16);
const badge = (cls, text) => `<span class="badge ${cls}">${esc(text)}</span>`;
eval(src.slice(start, end));
const data = {
  ok: true, available: true,
  summary: {subjects: 2, weak_points: 2},
  updated_at: '2026-12-16T12:00:00+08:00',
  subjects: [
    {course_slug: 'fixture-a', course_name: '科目甲', weak_points: [
      {kp: '知识点一', label: '知识点一', wrong_count: 3,
       accuracy_percent: 25, mistake_summary: '注意符号与边界',
       last_practiced_at: '2026-12-16T10:00:00'}
    ]},
    {course_slug: 'fixture-b', course_name: '科目乙', weak_points: [
      {kp: '知识点二', label: '知识点二', wrong_count: 1,
       accuracy_percent: 80, mistake_summary: '核心公式 A+B',
       last_practiced_at: '2026-12-15T09:00:00'}
    ]}
  ]
};
const empty = weaknessFallback('暂无模考或错题薄弱点数据');
const dataB = Object.assign({}, data, {subjects: [data.subjects[1]]});
process.stdout.write(JSON.stringify({
  body: weaknessCardBody(data),
  bodyB: weaknessCardBody(dataB),
  empty: weaknessCardBody(empty)
}));
"""
        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / "page_source.js"
            js_path.write_text(PAGE, encoding="utf-8")
            harness_path = Path(tmp) / "render_weakness.js"
            harness_path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(harness_path), str(js_path)],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        result = json.loads(cp.stdout)
        html = result["body"]
        for marker in ("科目甲", "科目乙", "知识点一",
                       "data-weakness-subject=\"fixture-a\"",
                       "data-weakness-subject=\"fixture-b\"",
                       "active", "错 3 次", "正确率 25%",
                       "注意符号与边界", "weakness-item", "weakness-note"):
            self.assertIn(marker, html)
        self.assertIn("知识点二", result["bodyB"])
        self.assertIn("核心公式 A+B", result["bodyB"])
        self.assertIn("暂无模考或错题薄弱点数据", result["empty"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
