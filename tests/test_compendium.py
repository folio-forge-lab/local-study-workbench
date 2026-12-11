# -*- coding: utf-8 -*-
"""速查表编译：双栏布局、二次原子覆盖、无 TeX 降级保护与同步。"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.compendium import build_cheatsheet  # noqa: E402


class FakeCompiler:
    """测试用编译器：写一个可辨识的假 PDF；可模拟失败。"""

    def __init__(self, tag: str = "A", fail: bool = False) -> None:
        self.tag = tag
        self.fail = fail
        self.calls = 0

    def __call__(self, tex_path: Path, work_dir: Path, timeout: int) -> dict:
        self.calls += 1
        if self.fail:
            return {"ok": False, "log": "fake compile failure",
                    "pdf_path": ""}
        pdf = Path(work_dir) / "fake.pdf"
        pdf.write_bytes(f"%PDF-1.4 {self.tag}-{self.calls}\n".encode())
        return {"ok": True, "pdf_path": str(pdf), "log": "fake ok"}


class CheatsheetTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.course_dir = self.wb / "courses" / "calculus-1"
        self.out_dir = self.course_dir / "cheatsheets"

    def _build(self, **kwargs):
        return build_cheatsheet(data_dir=self.wb, course=kwargs.pop(
            "course", "calculus-1"), **kwargs)

    def _read(self, name: str) -> str:
        return (self.out_dir / name).read_text(encoding="utf-8")

    def test_outputs_layout_and_weak_pack(self) -> None:
        result = self._build(compiler=FakeCompiler("A"))
        self.assertTrue(result["ok"])
        for name in ("calculus-1_cheatsheet.md", "calculus-1_cheatsheet.tex",
                     "calculus-1_cheatsheet.pdf",
                     "calculus-1_weak_pack.md", "calculus-1_weak_pack.tex",
                     "calculus-1_weak_pack.pdf"):
            self.assertTrue((self.out_dir / name).is_file(), name)
        self.assertEqual(result["pdf"]["status"], "ok")
        self.assertEqual(result["counts"]["bricks"], 7)
        self.assertGreater(result["counts"]["weak_bricks"], 0)
        self.assertEqual(result["compendium"][0]["prefix"], "CALC")

        markdown = self._read("calculus-1_cheatsheet.md")
        self.assertIn("浓缩速查", markdown)
        self.assertIn("ε-δ 极限定义的三个量词", markdown)
        self.assertIn("薄弱点汇编", self._read("calculus-1_weak_pack.md"))
        self.assertNotIn("三个量词", self._read("calculus-1_weak_pack.md"))

        tex = self._read("calculus-1_cheatsheet.tex")
        self.assertIn("\\begin{multicols}{2}", tex)
        self.assertIn("\\columnbreak", tex)
        self.assertIn("\\end{document}", tex)
        self.assertNotIn("write18", tex)
        self.assertIsNone(
            re.search(r"\\hfill\{[^}]*\}\\par\s*\\columnbreak", tex),
            "分栏不得拆散砖块标题与正文")
        self.assertTrue(
            (self.out_dir / "calculus-1_cheatsheet.pdf")
            .read_bytes().startswith(b"%PDF-1.4 A-1"))

    def test_double_overwrite_and_failure_preserve(self) -> None:
        self._build(compiler=FakeCompiler("A"),
                    generated_at="2026-12-11T09:00:00+08:00")
        pdf_path = self.out_dir / "calculus-1_cheatsheet.pdf"
        first_pdf = pdf_path.read_bytes()
        first_md = self._read("calculus-1_cheatsheet.md")

        self._build(compiler=FakeCompiler("B"),
                    generated_at="2026-12-11T09:01:00+08:00")
        second_pdf = pdf_path.read_bytes()
        self.assertNotEqual(first_pdf, second_pdf)
        self.assertNotEqual(first_md, self._read("calculus-1_cheatsheet.md"))

        result = self._build(compiler=FakeCompiler("C", fail=True),
                             generated_at="2026-12-11T09:02:00+08:00")
        self.assertEqual(result["pdf"]["status"], "compile_failed")
        self.assertTrue(result["pdf"]["preserved_previous_pdf"])
        self.assertEqual(pdf_path.read_bytes(), second_pdf,
                         "编译失败必须保留旧 PDF")

    def test_no_tex_degradation_preserves_pdf(self) -> None:
        self._build(compiler=FakeCompiler("A"),
                    generated_at="2026-12-11T09:00:00+08:00")
        pdf_path = self.out_dir / "calculus-1_cheatsheet.pdf"
        previous = pdf_path.read_bytes()
        markdown_before = self._read("calculus-1_cheatsheet.md")

        result = self._build(compiler=None, xelatex="",
                             generated_at="2026-12-11T09:05:00+08:00")
        self.assertEqual(result["pdf"]["status"], "missing_xelatex")
        self.assertTrue(result["pdf"]["preserved_previous_pdf"])
        self.assertEqual(pdf_path.read_bytes(), previous)
        self.assertNotEqual(markdown_before,
                            self._read("calculus-1_cheatsheet.md"))
        self.assertTrue(result["warnings"])

    def test_no_tex_first_build_writes_markdown_only(self) -> None:
        result = self._build(course="intro-cs", compiler=None, xelatex="")
        intro_dir = self.wb / "courses" / "intro-cs" / "cheatsheets"
        self.assertEqual(result["pdf"]["status"], "missing_xelatex")
        self.assertEqual(result["outputs"]["pdf"], "")
        self.assertTrue((intro_dir / "intro-cs_cheatsheet.md").is_file())
        self.assertTrue((intro_dir / "intro-cs_cheatsheet.tex").is_file())
        self.assertFalse((intro_dir / "intro-cs_cheatsheet.pdf").is_file())

    def test_filters_only_kinds_and_weak_only(self) -> None:
        filtered = self._build(only_kinds=["theorem", "pitfall"],
                               compiler=FakeCompiler("K"))
        markdown = Path(filtered["outputs"]["markdown"]).read_text(
            encoding="utf-8")
        self.assertIn("夹逼定理", markdown)
        self.assertIn("链式法则漏乘内层导数", markdown)
        self.assertNotIn("差商与导数", markdown)
        self.assertNotIn("四步模板", markdown)
        self.assertEqual(filtered["filters"]["only_kinds"],
                         ["pitfall", "theorem"])

        weak = self._build(weak_only=True, compiler=FakeCompiler("W"))
        weak_md = Path(weak["outputs"]["markdown"]).read_text(encoding="utf-8")
        self.assertEqual(weak["counts"]["bricks"],
                         weak["counts"]["weak_bricks"])
        self.assertNotIn("三个量词", weak_md)
        self.assertIn("左右极限", weak_md)

    def test_unsafe_tex_is_sanitized_or_dropped(self) -> None:
        bricks_path = self.course_dir / "bricks" / "2026-09-07_limits.bricks.json"
        payload = load_json(bricks_path)
        payload["bricks"][0]["body_tex"] += "\n\\write18{echo danger}\n"
        payload["bricks"][-1]["body_tex"] = "\\begingroup\n未闭合分组"
        save_json(bricks_path, payload)

        result = self._build(compiler=FakeCompiler("S"))
        tex = Path(result["outputs"]["tex"]).read_text(encoding="utf-8")
        self.assertNotIn("write18", tex)
        self.assertNotIn("begingroup", tex)
        self.assertTrue(result["warnings"])
        self.assertEqual(result["pdf"]["status"], "ok")

    def test_sync_dir_copies_latest_pdf(self) -> None:
        sync_dir = self.tmp / "sync-out"
        workspace_cfg = load_json(self.wb / "workspace.json")
        workspace_cfg["sync_dir"] = str(sync_dir)
        save_json(self.wb / "workspace.json", workspace_cfg)

        result = self._build(compiler=FakeCompiler("Y"))
        synced = sync_dir / "calculus-1_cheatsheet.pdf"
        self.assertTrue(synced.is_file())
        self.assertEqual(
            synced.read_bytes(),
            (self.out_dir / "calculus-1_cheatsheet.pdf").read_bytes())
        self.assertTrue(any(entry["target"].endswith(
            "calculus-1_cheatsheet.pdf") for entry in result["sync"]))

    def test_cli_build_no_pdf(self) -> None:
        cp = subprocess.run(
            [sys.executable, "-m", "src.compendium", "build",
             "--data-dir", str(self.wb), "--course", "calculus-1", "--no-pdf",
             "--json"],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        payload = json.loads(cp.stdout)
        self.assertEqual(payload["pdf"]["status"], "skipped")
        self.assertTrue(Path(payload["outputs"]["markdown"]).is_file())


if __name__ == "__main__":
    unittest.main()
