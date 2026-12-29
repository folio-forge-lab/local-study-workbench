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

from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()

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


class NotesTrackSwitcherTests(unittest.TestCase):
    def test_three_track_markup_and_lazy_transcript_wiring(self) -> None:
        notes_js = (ROOT / "registry" / "bundles" / "study_pack"
                    / "web" / "notes.js").read_text(encoding="utf-8")
        for token in (
            'id="nt-track-switch"',
            "精编讲义",
            "砖块精简",
            "时间戳原文",
            "/api/lecture/transcript",
            "bareTimestamps: true",
            "buildBricksDigestMarkdown",
        ):
            self.assertIn(token, notes_js)

    def test_bricks_digest_filters_core_kinds_with_node(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        notes_js_path = (ROOT / "registry" / "bundles" / "study_pack"
                         / "web" / "notes.js")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const kStart = src.indexOf('const BRICK_DIGEST_KINDS =');
const kEnd = src.indexOf('const esc =', kStart);
const fStart = src.indexOf('function buildBricksDigestMarkdown(');
const fEnd = src.indexOf('\n  async function loadLectureMarkdown(', fStart);
if (kStart < 0 || kEnd < 0 || fStart < 0 || fEnd < 0) {
  throw new Error('missing digest helpers');
}
const helpers = src.slice(kStart, kEnd).replace(/const /g, 'var ');
const fmtStub = 'function fmtClock(sec){ const s = Math.round(sec); return String(Math.floor(s/60)).padStart(2,"0")+":"+String(s%60).padStart(2,"0"); }';
const fnSrc = src.slice(fStart, fEnd);
const runFn = new Function(helpers + '\n' + fmtStub + '\n' + fnSrc + '; return buildBricksDigestMarkdown;');
const buildBricksDigestMarkdown = runFn();
const md = buildBricksDigestMarkdown([
  {kind: 'definition', title: '极限定义', section: '1-1', body_md: '存在 N 使得成立', video_ref: {start_sec: 130}},
  {kind: 'remark', title: '闲聊过渡', section: '1-1', body_md: '不应该出现在砖块精简中'},
  {kind: 'theorem', title: '夹逼定理', section: '1-2', body_md: '两侧极限相等', video_ref: {start_sec: 330}},
  {kind: 'method', title: '洛必达法则', section: '', body_md: '0/0 型求导'},
  {kind: 'example', title: '经典例题 1', section: '', body_md: '解答过程清晰'},
]);
process.stdout.write(md);
"""
        with tempfile.TemporaryDirectory() as tmp:
            harness_path = Path(tmp) / "digest.js"
            harness_path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(harness_path), str(notes_js_path)],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        out = cp.stdout
        self.assertIn("极限定义", out)
        self.assertIn("夹逼定理", out)
        self.assertIn("洛必达法则", out)
        self.assertIn("经典例题 1", out)
        self.assertIn("02:10", out)
        self.assertNotIn("闲聊过渡", out)
        self.assertNotIn("不应该出现在砖块精简中", out)

    def test_track_switch_hidden_in_pdf_mode_and_restored_in_md(self) -> None:
        notes_js = (ROOT / "registry" / "bundles" / "study_pack"
                    / "web" / "notes.js").read_text(encoding="utf-8")
        self.assertIn('const showTracks = view === "md"', notes_js)
        self.assertIn('trackBar.style.display = showTracks ? "" : "none"', notes_js)
        self.assertIn("if(!userPinnedList && !listCollapsed)", notes_js)

    def test_side_by_side_compare_contract_and_asr_uncertainty_flags(self) -> None:
        notes_js_path = (ROOT / "registry" / "bundles" / "study_pack"
                         / "web" / "notes.js")
        notes_js = notes_js_path.read_text(encoding="utf-8")
        for token in (
            "nt-side-compare",
            "canWideCompare",
            "compareTranscriptMd",
            "decorateAsrUncertainties",
            "highlightMatchingAnchor",
            "has-compare",
            "nt-asr-flag",
        ):
            self.assertIn(token, notes_js, token)
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const m = src.match(/const ASR_UNCERTAIN_RE = (\/.*\/[gimsuy]*);/);
if (!m) throw new Error('missing ASR_UNCERTAIN_RE');
const re = eval(m[1]);
const text = '00:10 [听不清] 这里先讨论 [?] 与 [unclear]，还有 [inaudible] 和 [音乐] 结束。';
const hits = text.match(re) || [];
process.stdout.write(JSON.stringify({hits}));
"""
        cp = subprocess.run(
            [NODE, "-e", harness, str(notes_js_path)],
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        hits = json.loads(cp.stdout)["hits"]
        self.assertEqual(hits, ["[听不清]", "[?]", "[unclear]", "[inaudible]", "[音乐]"])

    def test_deep_jump_highlight_and_return_target_contract(self) -> None:
        notes_js = (ROOT / "registry" / "bundles" / "study_pack"
                    / "web" / "notes.js").read_text(encoding="utf-8")
        reader_css = (ROOT / "src" / "web" / "assets"
                      / "styles" / "reader.css").read_text(encoding="utf-8")
        for token in ("nt-jump-return", "applyJumpHighlight",
                      "pendingJumpTarget", "jumpReturnTarget"):
            self.assertIn(token, notes_js, token)
        self.assertIn(".nt-jump-highlight", reader_css)


if __name__ == "__main__":
    unittest.main()
