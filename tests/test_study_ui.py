# -*- coding: utf-8 -*-
"""Study Pack UI：Markdown/KaTeX 渲染管线、冲刺分页、看板筛选与页面接线。"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()

NODE = shutil.which("node")

MD_CASES = [
    {"inline": "**重点** 与 `code` 和 $x_1$ 和 [链接](https://example.com/a)",
     "md": "## 标题\n\n**加粗** 与 `行内代码`，公式 $\\varepsilon>0$。"},
    {"md": "$$\n\\begin{aligned}\na &= b + c \\\\\nd &= e\n\\end{aligned}\n$$\n\n后文段落。"},
    {"md": "$$\nE = mc^2\n$$"},
    {"md": "- 第一项\n- 第二项\n\n1. 有序一\n2. 有序二"},
    {"md": "<script>alert(1)</script> **x** <img src=x onerror=alert(2)>"},
    {"md": "```python\nprint('<b>hi</b>')\n```"},
]

NODE_HARNESS = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,
  c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}
function grab(sig){
  const start = src.indexOf(sig);
  if(start < 0) throw new Error('missing ' + sig);
  const end = src.indexOf('\n}', start);
  if(end < 0) throw new Error('unterminated ' + sig);
  return src.slice(start, end + 2);
}
eval(grab('function isLikelyMathExpr('));
eval(grab('function findClosingDollar('));
eval(grab('function mdInline(text){'));
eval(grab('function mdToHtml(src){'));
const cases = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
process.stdout.write(JSON.stringify(cases.map(c => ({
  inline: mdInline(c.inline || ''),
  html: mdToHtml(c.md || ''),
}))));
"""


@unittest.skipUnless(NODE, "node 未安装，跳过真实 JS 渲染用例")
class MarkdownRenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        (tmp / "page.html").write_text(PAGE, encoding="utf-8")
        (tmp / "cases.json").write_text(
            json.dumps(MD_CASES, ensure_ascii=False), encoding="utf-8")
        (tmp / "harness.js").write_text(NODE_HARNESS, encoding="utf-8")
        result = subprocess.run(
            [NODE, str(tmp / "harness.js"), str(tmp / "page.html"),
             str(tmp / "cases.json")],
            capture_output=True, text=True, timeout=60, encoding="utf-8")
        if result.returncode != 0:
            raise RuntimeError(result.stderr)
        cls.rendered = json.loads(result.stdout)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_inline_markdown_and_math_untouched(self) -> None:
        out = self.rendered[0]["inline"]
        self.assertIn("<strong>重点</strong>", out)
        self.assertIn("<code>code</code>", out)
        self.assertIn("$x_1$", out)
        self.assertIn('href="https://example.com/a"', out)
        html = self.rendered[0]["html"]
        self.assertIn("<h2>标题</h2>", html)
        self.assertIn("<strong>加粗</strong>", html)
        self.assertIn("$\\varepsilon&gt;0$", html)

    def test_block_math_preserves_lines(self) -> None:
        html = self.rendered[1]["html"]
        self.assertIn('<div class="math-block">$$', html)
        self.assertIn("\\begin{aligned}", html)
        self.assertIn("a &amp;= b + c \\\\", html)
        self.assertIn("后文段落", html)
        self.assertIn("E = mc^2", self.rendered[2]["html"])

    def test_lists_tables_headings(self) -> None:
        html = self.rendered[3]["html"]
        self.assertIn("<ul><li>第一项</li><li>第二项</li></ul>", html)
        self.assertIn("<ol><li>有序一</li><li>有序二</li></ol>", html)

    def test_unsafe_html_is_escaped(self) -> None:
        html = self.rendered[4]["html"]
        self.assertNotIn("<script>", html)
        self.assertNotIn("<img", html)
        self.assertIn("&lt;script&gt;", html)
        code = self.rendered[5]["html"]
        self.assertIn("<pre><code>", code)
        self.assertIn("&lt;b&gt;hi&lt;/b&gt;", code)


class PageWiringTests(unittest.TestCase):
    def test_host_page_has_new_surfaces(self) -> None:
        probes = (
            'id="affairs-more-toggle"', "更多操作 ▾", 'id="affairs-shortcuts"',
            'id="affairs-status-bar"', 'id="affairs-info-link"',
            "去资讯页查看 →", 'id="timetable-manage-menu"', "课表管理",
            "sync-cards", "fmtWhen", "math-block",
            "mdInline", "registerSettings", "openPluginSettings",
            "data-plugin-settings", "+ 添加待办", "汇总外部连接器与内置监控源的最近同步状态与通知事件",
            "勾选左侧方块可批量选择",
        )
        for probe in probes:
            self.assertIn(probe, PAGE, probe)
        for gone in ('id="events-read"', 'id="monitor-events"',
                     'id="monitor-sync-card"', 'id="timetable-wrap"',
                     'id="brief-card"', 'id="affairs-side"',
                     "最新监控事件", "勾选左侧方块可直接标记完成"):
            self.assertNotIn(gone, PAGE, gone)
        self.assertNotIn("<h3>日历导出</h3>", PAGE)
        self.assertNotIn("标准 Schema", PAGE)
        for action_id in ("watch-run", "notify-preview", "brief-build"):
            self.assertIn(f'id="{action_id}"', PAGE)

    def test_study_pack_web_assets_use_render_pipeline(self) -> None:
        base = ROOT / "registry" / "bundles" / "study_pack" / "web"
        recall = (base / "recall.js").read_text(encoding="utf-8")
        board = (base / "board.js").read_text(encoding="utf-8")
        exam = (base / "exam.js").read_text(encoding="utf-8")
        for token in ("mdInline", "F.mdToHtml", "data-pill", "/api/sprint?course=",
                      "PAGE_SIZE", "加载下一批", "queue_total",
                      "sp-recall-weak-basket", "sp-recall-kbd-help",
                      "sp-card-focus", "onRecallKeydown"):
            self.assertIn(token, recall, token)
        for token in ("data-board-pill", "sp-board-status", "sp-board-lecture",
                      "PAGE_SIZE", "setCourse", "renderMath",
                      "sp-board-weak-basket"):
            self.assertIn(token, board, token)
        for token in ("stem_md", "answer_md", "显示解析", "mdInline",
                      "F.mdToHtml", "sp-paper-wrong-basket",
                      "sp-basket-export", "data-exam-jump-notes"):
            self.assertIn(token, exam, token)


class SprintPagingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.workspace = Workspace.open(self.wb)
        from plugins.study_pack import views
        self.views = views

    def test_default_sprint_keeps_bridge_shape(self) -> None:
        sprint = self.views.sprint_view(self.workspace)
        self.assertTrue(sprint["ok"])
        self.assertEqual(len(sprint["courses"]), 2)
        for course in sprint["courses"]:
            self.assertLessEqual(len(course["items"]), 5)
            self.assertIn("queue_total", course)

    def test_paged_sprint_is_sliced_and_stable(self) -> None:
        full = self.views.sprint_view(self.workspace, course="calculus-1",
                                      offset=0, limit=10)
        course = full["courses"][0]
        total = course["queue_total"]
        self.assertGreaterEqual(total, 4)
        self.assertEqual(full["queue"]["limit"], 10)
        for item in course["items"]:
            self.assertIn("body_md", item)
        page1 = self.views.sprint_view(self.workspace, course="calculus-1",
                                       offset=0, limit=2)["courses"][0]
        page2 = self.views.sprint_view(self.workspace, course="calculus-1",
                                       offset=2, limit=2)["courses"][0]
        joined = [item["brick_id"] for item in
                  page1["items"] + page2["items"]]
        self.assertEqual(joined,
                         [item["brick_id"] for item in course["items"][:4]])
        self.assertTrue(page1["has_more"])
        self.assertEqual(page1["offset"], 0)
        self.assertEqual(page2["offset"], 2)
        last = self.views.sprint_view(self.workspace, course="calculus-1",
                                      offset=total, limit=2)
        self.assertEqual(last["courses"][0]["items"], [])
        self.assertFalse(last["courses"][0]["has_more"])

    def test_recall_rows_carry_body(self) -> None:
        recall = self.views.recall_view(self.workspace)
        self.assertTrue(recall["due"])
        for row in recall["due"]:
            self.assertIn("body_md", row)
            self.assertTrue(row["body_md"])

    def test_paper_contains_answer_for_exam_ui(self) -> None:
        from plugins.study_pack.exam import create_paper
        paper = create_paper(self.wb / "courses" / "calculus-1",
                             "calculus-1", limit=2, seed=7)["paper"]
        for question in paper["questions"]:
            self.assertIn("answer_md", question)
            self.assertIn("stem_md", question)


if __name__ == "__main__":
    unittest.main()
