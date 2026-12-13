# -*- coding: utf-8 -*-
"""Study Pack 笔记阅读器：PDF 优先、全屏阅读层与 Markdown 元信息折叠。"""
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
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from src.web.page import PAGE  # noqa: E402

NODE = shutil.which("node")
NOTES_JS = (ROOT / "registry" / "bundles" / "study_pack" / "web"
            / "notes.js")

MD_CASES = [
    {
        "md": "\n".join([
            "# Demo Course - Topic",
            "",
            "- **主讲教师**：示例教师",
            "- **上课时间**：2026-09-08 第 1-2 节（课堂实录时长约 100 分）",
            "- **回放来源**：`demo_video.mp4`",
            "- **核心关键词**：`alpha`、`beta`",
            "",
            "---",
            "",
            "## 核心主线",
            "正文第一段。",
        ]),
    },
    {"md": "## 直接开始\n\n正文一段"},
    {"md": "---\ntitle: demo\nmedia: demo.mp4\n---\n# 标题\n\n正文"},
    {"md": "# 标题\n\n- 第一项\n- 第二项"},
    {"md": "- **录音文件**：a.mp3\n- **回放路径**：/demo\n正文段落"},
]

NODE_HARNESS = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('function splitLectureMarkdown(');
if(start < 0) throw new Error('missing splitLectureMarkdown');
const end = src.indexOf('\n  }\n', start);
if(end < 0) throw new Error('unterminated splitLectureMarkdown');
eval(src.slice(start, end + 4));
const cases = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
process.stdout.write(JSON.stringify(cases.map(c => splitLectureMarkdown(c.md))));
"""


@unittest.skipUnless(NODE, "node 未安装，跳过 Markdown 拆分用例")
class MarkdownSplitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        (tmp / "notes.js").write_text(NOTES_JS.read_text(encoding="utf-8"),
                                      encoding="utf-8", newline="\n")
        (tmp / "cases.json").write_text(
            json.dumps(MD_CASES, ensure_ascii=False), encoding="utf-8")
        (tmp / "harness.js").write_text(NODE_HARNESS, encoding="utf-8")
        result = subprocess.run(
            [NODE, str(tmp / "harness.js"), str(tmp / "notes.js"),
             str(tmp / "cases.json")],
            capture_output=True, text=True, timeout=60, encoding="utf-8")
        if result.returncode != 0:
            raise RuntimeError(result.stderr)
        cls.parts = json.loads(result.stdout)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_leading_metadata_is_folded(self) -> None:
        part = self.parts[0]
        self.assertIn("# Demo Course", part["head"])
        self.assertIn("主讲教师", part["meta"])
        self.assertIn("回放来源", part["meta"])
        self.assertIn("demo_video.mp4", part["meta"])
        self.assertEqual(
            len([line for line in part["meta"].split("\n")
                 if line.strip() and line.strip() != "---"]),
            4)
        self.assertTrue(part["body"].lstrip().startswith("## 核心主线"))
        self.assertNotIn("回放来源", part["body"])

    def test_plain_markdown_keeps_body(self) -> None:
        part = self.parts[1]
        self.assertEqual(part["meta"], "")
        self.assertEqual(part["body"], MD_CASES[1]["md"])
        self.assertEqual(part["head"], "")

    def test_yaml_front_matter_is_folded(self) -> None:
        part = self.parts[2]
        self.assertIn("media: demo.mp4", part["meta"])
        self.assertTrue(part["body"].lstrip().startswith("# 标题"))

    def test_non_metadata_bullets_are_not_folded(self) -> None:
        part = self.parts[3]
        self.assertEqual(part["meta"], "")
        self.assertEqual(part["body"], MD_CASES[3]["md"])

    def test_metadata_without_heading(self) -> None:
        part = self.parts[4]
        self.assertEqual(part["head"], "")
        self.assertIn("录音文件", part["meta"])
        self.assertTrue(part["body"].lstrip().startswith("正文段落"))


class ReaderWiringTests(unittest.TestCase):
    def test_default_pdf_first_and_fullscreen_surfaces(self) -> None:
        source = NOTES_JS.read_text(encoding="utf-8")
        for token in (
            'setLectureView(panel, slug, lecture, hasPdf ? "pdf" : "md")',
            'if(view === "pdf" && !lecture.pdf) view = "md"',
            "nt-fs", 'id="nt-fs-body"', "nt-fs-frame",
            "requestFullscreen", "exitFullscreen",
            "退出全屏 (Esc)", 'event.key === "Escape"',
            "nt-fs-open", "listCollapsed", "list-collapsed",
            "splitLectureMarkdown", "采集信息", "nt-md-meta",
            "nt-toggle-list", "⛶ 全屏阅读",
        ):
            self.assertIn(token, source, token)
        self.assertNotIn("showMarkdown(panel, slug, stem);\n  }",
                         source.split("function openLecture")[1][:4000],
                         "单讲打开时不应无条件显示 Markdown")

    def test_host_css_fullscreen_and_reader_height(self) -> None:
        for token in (
            "z-index:9999", "height:calc(100vh - 44px)",
            "height:calc(100vh - 170px)", "min-height:740px",
            "body.nt-fs-open{overflow:hidden}", ".nt-fs-frame",
            ".notes-split.list-collapsed", ".nt-md-meta",
        ):
            self.assertIn(token, PAGE, token)


if __name__ == "__main__":
    unittest.main()
