# -*- coding: utf-8 -*-
"""模拟考：笔试试卷、OJ 模式、渐进提示与错题本/掌握度联动。"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json  # noqa: E402
from src.exam import (  # noqa: E402
    ExamError,
    create_paper,
    exam_stats,
    grade_answer,
    reveal_hint,
)


class ExamTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.course_dir = self.wb / "courses" / "calculus-1"
        self.now = datetime(2026, 12, 11, 9, 0, 0)

    def test_written_paper_chapter_filter_and_seed(self) -> None:
        result = create_paper(self.course_dir, "calculus-1",
                              chapters=["limits"], seed=42, now=self.now)
        paper = result["paper"]
        self.assertEqual(paper["mode"], "written")
        self.assertEqual({item["question_id"] for item in paper["questions"]},
                         {"q-0001", "q-0002"})
        self.assertEqual(paper["counts"]["points_total"], 100)
        self.assertTrue(Path(result["paths"]["json"]).is_file())
        self.assertTrue(Path(result["paths"]["markdown"]).is_file())
        paper_md = Path(result["paths"]["markdown"]).read_text(encoding="utf-8")
        self.assertNotIn("答案", paper_md)

        again = create_paper(self.course_dir, "calculus-1",
                             chapters=["limits"], seed=42, now=self.now)
        self.assertEqual(
            [item["question_id"] for item in paper["questions"]],
            [item["question_id"] for item in again["paper"]["questions"]])

    def test_exam_scope_gate_filters_excluded_and_optional_prereq(self) -> None:
        bank_path = self.course_dir / "bank" / "question_bank.json"
        bank = load_json(bank_path)
        by_id = {item["question_id"]: item for item in bank["questions"]}
        by_id["q-0001"]["exam_scope"] = "core"
        by_id["q-0002"]["exam_scope"] = "prereq"
        by_id["q-0002"]["scope_verify"] = True
        by_id["q-0003"]["exam_scope"] = "excluded"
        bank_path.write_text(json.dumps(bank, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")

        default = create_paper(self.course_dir, "calculus-1", limit=5,
                               seed=7, now=self.now)
        paper = default["paper"]
        self.assertEqual(
            [item["question_id"] for item in paper["questions"]], ["q-0001"])
        self.assertEqual(paper["questions"][0]["exam_scope"], "core")
        self.assertFalse(paper["filters"]["include_prereq"])
        self.assertEqual(exam_stats(self.course_dir)["questions"], 1)

        with_prereq = create_paper(self.course_dir, "calculus-1", limit=5,
                                   seed=7, now=self.now, include_prereq=True)
        paper = with_prereq["paper"]
        self.assertEqual(
            {item["question_id"] for item in paper["questions"]},
            {"q-0001", "q-0002"})
        self.assertTrue(paper["filters"]["include_prereq"])
        self.assertNotIn("q-0003",
                         {item["question_id"] for item in paper["questions"]})

        from src.contracts.models import QuestionItem
        roundtrip = QuestionItem.from_dict(by_id["q-0002"]).to_dict()
        self.assertEqual(roundtrip["exam_scope"], "prereq")
        self.assertTrue(roundtrip["scope_verify"])
        plain = QuestionItem.from_dict(by_id["q-0003"]).to_dict()
        self.assertEqual(plain["exam_scope"], "excluded")
        self.assertNotIn("scope_verify", plain)

    def test_oj_mode(self) -> None:
        intro_dir = self.wb / "courses" / "intro-cs"
        result = create_paper(intro_dir, "intro-cs", tags=["python"],
                              mode="oj", duration_min=90, seed=3, now=self.now)
        paper = result["paper"]
        self.assertEqual(paper["mode"], "oj")
        self.assertEqual(paper["duration_min"], 90)
        self.assertEqual({item["question_id"] for item in paper["questions"]},
                         {"q-0003", "q-0004"})
        self.assertTrue(all("python" in item["tags"]
                            for item in paper["questions"]))

    def test_hints_progressive_reveal(self) -> None:
        bank = load_json(self.course_dir / "bank" / "question_bank.json")
        question = next(item for item in bank["questions"]
                        if item["question_id"] == "q-0001")
        for level in (1, 2, 3):
            revealed = reveal_hint(self.course_dir, "q-0001", level)
            self.assertEqual(revealed["hint"], question["hints"][level - 1])
            self.assertFalse(revealed["is_empty"])
        with self.assertRaises(ExamError):
            reveal_hint(self.course_dir, "q-0001", 4)
        with self.assertRaises(ExamError):
            reveal_hint(self.course_dir, "q-9999", 1)

    def test_grade_wrong_updates_wrong_book_and_mastery(self) -> None:
        wrong_path = self.course_dir / "bank" / "wrong_book.json"
        before = load_json(wrong_path)
        original = next(item for item in before["items"]
                        if item["question_id"] == "q-0002")
        self.assertEqual(original["wrong_count"], 2)

        result = grade_answer(self.course_dir, "calculus-1", "q-0002",
                              result="wrong", note="冒烟错因", now=self.now)
        self.assertEqual(result["wrong_book"]["wrong_count"], 3)
        self.assertEqual(result["linked_bricks"],
                         ["2026-09-07_limits#b002"])
        self.assertTrue(result["mastery_updates"])
        record = result["mastery_updates"][0]
        self.assertEqual(record["status"], "red")
        self.assertEqual(record["wrong_count"], 1)

        after = load_json(wrong_path)
        item = next(item for item in after["items"]
                    if item["question_id"] == "q-0002")
        self.assertEqual(item["wrong_count"], 3)
        self.assertEqual(item["due_at"], "2026-12-12")
        mastery = load_json(self.course_dir / "mastery.json")
        self.assertEqual(
            mastery["bricks"]["2026-09-07_limits#b002"]["status"], "red")

        grade_answer(self.course_dir, "calculus-1", "q-0002",
                     result="wrong", now=self.now)
        after_again = load_json(wrong_path)
        item = next(item for item in after_again["items"]
                    if item["question_id"] == "q-0002")
        self.assertEqual(item["wrong_count"], 4)

    def test_grade_correct_leaves_wrong_book(self) -> None:
        wrong_path = self.course_dir / "bank" / "wrong_book.json"
        before = wrong_path.read_bytes()
        result = grade_answer(self.course_dir, "calculus-1", "q-0001",
                              result="correct", now=self.now)
        self.assertEqual(result["result"], "correct")
        self.assertIsNone(result["wrong_book"])
        self.assertEqual(wrong_path.read_bytes(), before)

    def test_stats(self) -> None:
        stats = exam_stats(self.course_dir)
        self.assertEqual(stats["questions"], 3)
        self.assertEqual(stats["wrong_questions"], 2)
        self.assertEqual(stats["bricks"], 7)

    def test_cli_paper(self) -> None:
        cp = subprocess.run(
            [sys.executable, "-m", "src.exam", "paper",
             "--data-dir", str(self.wb), "--course", "calculus-1",
             "--chapter", "limits", "--seed", "5", "--json"],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        payload = json.loads(cp.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["paper"]["counts"]["questions"], 2)


class CustomExamAndDualExportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.course_dir = self.wb / "courses" / "calculus-1"
        self.now = datetime(2026, 12, 11, 10, 0, 0)

    def test_custom_selection_order_dedupe_blank_clamp_and_excluded_warning(self) -> None:
        bank_path = self.course_dir / "bank" / "question_bank.json"
        bank = load_json(bank_path)
        for q in bank["questions"]:
            if q["question_id"] == "q-0001":
                q["hints"] = ["SECRET_HINT_ALPHA", "SECOND_HINT_MARKER"]
                q["answer_md"] = "SECRET_ANSWER_OMEGA：由极限法则得解。"
            elif q["question_id"] == "q-0003":
                q["exam_scope"] = "excluded"
                q["hints"] = ["EXCLUDED_HINT_TOKEN"]
                q["answer_md"] = "EXCLUDED_ANSWER_TOKEN"
        bank_path.write_text(
            json.dumps(bank, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")

        # 写入一条含解答例题砖与一条无解答方法砖
        bricks_dir = self.course_dir / "bricks"
        (bricks_dir / "2026-09-22_custom.bricks.json").write_text(
            json.dumps({
                "schema_version": "1.0",
                "source_file": "custom.md",
                "lecture_stem": "2026-09-07_limits",
                "date": "2026-09-07",
                "brick_count": 2,
                "bricks": [
                    {
                        "brick_id": "2026-09-07_limits#b801",
                        "lecture_stem": "2026-09-07_limits",
                        "date": "2026-09-07",
                        "section": "例题演练",
                        "kind": "example",
                        "title": "自选例题砖",
                        "body_md": "证明该数列单调有界。\n\n**解答**：\nBRICK_SECRET_SOL",
                    },
                    {
                        "brick_id": "2026-09-07_limits#b802",
                        "lecture_stem": "2026-09-07_limits",
                        "date": "2026-09-07",
                        "section": "结论卡",
                        "kind": "theorem",
                        "title": "无答案定理砖",
                        "body_md": "单调有界数列必有极限。",
                    },
                ],
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        from plugins.study_pack.bricks.library import build_library
        from src.common.workspace import Workspace
        build_library(Workspace.open(self.wb), "calculus-1")

        # 倒序、含重复 q-0001、超限 blank_lines (-5 与 99)、excluded 题目与知识砖
        result = create_paper(
            self.course_dir, "calculus-1", now=self.now,
            paper_title="自选强化测验", xelatex=False,
            selected_items=[
                {"id": "q-0003", "source_type": "question", "blank_lines": -5},
                {"id": "2026-09-07_limits#b801", "source_type": "brick", "blank_lines": 99},
                {"id": "q-0001", "source_type": "question", "blank_lines": 4},
                {"id": "q-0001", "source_type": "question", "blank_lines": 1},
                {"id": "brick:2026-09-07_limits#b802", "source_type": "auto", "blank_lines": 0},
            ],
        )
        paper = result["paper"]
        self.assertEqual(paper["selection_mode"], "custom")
        # 严格去重并保持首次出现顺序
        self.assertEqual(
            [q["question_id"] for q in paper["questions"]],
            ["q-0003", "brick:2026-09-07_limits#b801", "q-0001",
             "brick:2026-09-07_limits#b802"],
        )
        # blank_lines 钳制在 0–8
        self.assertEqual(
            [q["blank_lines"] for q in paper["questions"]],
            [0, 8, 4, 0],
        )
        # excluded 题目不阻断，但产出 range_warnings
        self.assertTrue(result["range_warnings"])
        self.assertIn("q-0003", result["range_warnings"][0])
        self.assertIn("excluded", result["range_warnings"][0])

        student_md = Path(result["paths"]["student_md"]).read_text(encoding="utf-8")
        teacher_md = Path(result["paths"]["teacher_md"]).read_text(encoding="utf-8")
        self.assertIn("自选强化测验（学生原卷）", student_md)
        self.assertIn("证明该数列单调有界", student_md)
        self.assertIn("预留 8 行", student_md)
        for leak in ("SECRET_HINT_ALPHA", "SECRET_ANSWER_OMEGA",
                     "EXCLUDED_HINT_TOKEN", "EXCLUDED_ANSWER_TOKEN",
                     "BRICK_SECRET_SOL", "分步提示", "参考答案与解析"):
            self.assertNotIn(leak, student_md, leak)

        for expected in ("自选强化测验（教师解析卷）", "SECRET_HINT_ALPHA",
                         "SECRET_ANSWER_OMEGA", "EXCLUDED_ANSWER_TOKEN",
                         "BRICK_SECRET_SOL", "（暂无参考答案）"):
            self.assertIn(expected, teacher_md, expected)

        # 优先 browser_katex，无浏览器时自动降级 reportlab，且两者均严禁泄漏学生卷答案
        try:
            from pypdf import PdfReader
            import reportlab  # noqa: F401
        except ImportError:
            PdfReader = None  # type: ignore
        if PdfReader is not None:
            from plugins.study_pack.export_html import find_browser_pdf_binary
            expected_backend = (
                "browser_katex" if find_browser_pdf_binary() else "reportlab"
            )
            self.assertEqual(result["pdf_backend"], expected_backend)
            s_text = "\n".join(
                (p.extract_text() or "")
                for p in PdfReader(result["paths"]["student_pdf"]).pages
            )
            t_text = "\n".join(
                (p.extract_text() or "")
                for p in PdfReader(result["paths"]["teacher_pdf"]).pages
            )
            self.assertNotIn("SECRET_ANSWER_OMEGA", s_text)
            self.assertNotIn("SECRET_HINT_ALPHA", s_text)
            self.assertNotIn("BRICK_SECRET_SOL", s_text)
            self.assertIn("SECRET_ANSWER_OMEGA", t_text)
            self.assertIn("SECRET_HINT_ALPHA", t_text)
            self.assertIn("BRICK_SECRET_SOL", t_text)
            # 显式验证 reportlab 降级分支
            rl_res = create_paper(
                self.course_dir, "calculus-1", now=self.now,
                selected_items=["q-0001"], xelatex=False,
                pdf_backend="reportlab")
            self.assertEqual(rl_res["pdf_backend"], "reportlab")
            self.assertTrue(Path(rl_res["paths"]["student_pdf"]).is_file())
            self.assertTrue(Path(rl_res["paths"]["teacher_html"]).is_file())

        # 模拟无 PDF 后端兜底为 none 且双 Markdown 仍正常写出
        no_pdf = create_paper(
            self.course_dir, "calculus-1", now=self.now,
            selected_items=["q-0001"], pdf_backend="none")
        self.assertEqual(no_pdf["pdf_backend"], "none")
        self.assertTrue(Path(no_pdf["paths"]["student_md"]).is_file())
        self.assertTrue(Path(no_pdf["paths"]["teacher_md"]).is_file())
        self.assertEqual(no_pdf["paths"]["student_pdf"], "")

    def test_web_custom_exam_routes_and_js_wiring(self) -> None:
        import shutil
        import threading
        import urllib.error
        import urllib.request
        from src.web.server import create_web_server

        server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        with urllib.request.urlopen(base + "/api/exam", timeout=30) as resp:
            exam_data = json.loads(resp.read().decode("utf-8"))
        calc = next(c for c in exam_data["courses"] if c["slug"] == "calculus-1")
        self.assertTrue(calc["custom_questions"])
        self.assertTrue(calc["custom_bricks"])

        req = urllib.request.Request(
            base + "/api/action",
            data=json.dumps({
                "action": "exam.paper",
                "args": {
                    "course": "calculus-1",
                    "paper_title": "网页自选模考",
                    "export_pdf": False,
                    "selected_items": [
                        {"id": "q-0002", "source_type": "question", "blank_lines": 3},
                    ],
                },
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            created = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(created["ok"])
        self.assertEqual(created["pdf_backend"], "none")
        arts = created["artifacts"]
        self.assertEqual({a["role"] for a in arts}, {"student", "teacher"})
        student_md_art = next(
            a for a in arts if a["role"] == "student" and a["format"] == "md")
        with urllib.request.urlopen(base + student_md_art["url"], timeout=30) as resp:
            self.assertEqual(resp.status, 200)
            body = resp.read().decode("utf-8")
        self.assertIn("网页自选模考（学生原卷）", body)
        self.assertNotIn("参考答案与解析", body)

        student_html_art = next(
            a for a in arts if a["role"] == "student" and a["format"] == "html")
        with urllib.request.urlopen(base + student_html_art["url"], timeout=30) as resp:
            self.assertEqual(resp.status, 200)
            csp = resp.headers.get("Content-Security-Policy") or ""
            self.assertIn("default-src 'self' 'unsafe-inline' data:", csp)
            html_body = resp.read().decode("utf-8")
        self.assertNotIn("file:///", html_body)
        self.assertNotIn("http://", html_body)
        self.assertNotIn("https://", html_body)
        self.assertIn("/assets/katex/katex.min.css", html_body)
        self.assertIn("/assets/katex/katex.min.js", html_body)
        self.assertNotIn("参考答案与解析", html_body)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(
                base + "/api/file?course=calculus-1&root=exams&source=&path=../question_bank.json",
                timeout=30)
        self.assertEqual(ctx.exception.code, 400)

        exam_js = (ROOT / "registry" / "bundles" / "study_pack"
                   / "web" / "exam.js")
        js_text = exam_js.read_text(encoding="utf-8")
        for marker in ("随机抽题", "自选组卷", "sp-custom-basket",
                       "生成自选双卷", "sp-exam-artifacts", "双卷导出"):
            self.assertIn(marker, js_text, marker)
        engine_text = (ROOT / "registry" / "bundles" / "study_pack"
                       / "exam" / "engine.py").read_text(encoding="utf-8")
        self.assertIn("下载学生原卷", engine_text)
        self.assertIn("下载教师解析卷", engine_text)
        node = shutil.which("node")
        if node:
            cp = subprocess.run([node, "--check", str(exam_js)],
                                capture_output=True, text=True,
                                encoding="utf-8", timeout=60)
            self.assertEqual(cp.returncode, 0, cp.stderr)

    def test_tex_rendering_preserves_paren_math_and_escapes_inline_code(self) -> None:
        from registry.bundles.study_pack.exam.paper_render import render_paper_tex

        paper = {
            "exam_id": "tex-escape-001",
            "mode": "written",
            "duration_min": 60,
            "counts": {"questions": 1, "points_total": 100},
            "questions": [{
                "question_id": "q-tex",
                "title": "公式与代码_50%",
                "points": 100,
                "stem_md": r"求 \(f(x)=\frac{a_1}{b_2}\)；变量 `snake_case_var` 与 50% #1。",
                "answer_md": "ANS_ONLY",
                "hints": ["HINT_ONLY"],
                "blank_lines": 2,
            }],
        }
        s_tex = render_paper_tex(paper, "TeX 校验", role="student")
        self.assertIn(r"\(f(x)=\frac{a_1}{b_2}\)", s_tex)
        self.assertIn(r"\texttt{snake\_case\_var}", s_tex)
        self.assertIn(r"50\% \#1", s_tex)
        self.assertNotIn("ANS_ONLY", s_tex)
        self.assertNotIn("HINT_ONLY", s_tex)

    def test_tex_rendering_escapes_currency_pairs_without_breaking_math(self) -> None:
        from registry.bundles.study_pack.exam.paper_render import render_paper_tex

        paper = {
            "exam_id": "tex-currency-001",
            "mode": "written",
            "duration_min": 60,
            "counts": {"questions": 1, "points_total": 100},
            "questions": [{
                "question_id": "q-curr",
                "title": "货币与公式混排",
                "points": 100,
                "stem_md": (
                    r"某题售价从 $10 至 $20，其中 $\alpha + \beta$ 与 $\frac{a_1}{b_2}$ "
                    r"以及 $$\int_0^1 x^2 dx$$ 与 \(\sum_{i=1}^n i\) 均应保持数学式；"
                    r"代码 `snake_case` 仍转义。"
                ),
                "answer_md": "ANS_ONLY",
                "hints": [],
                "blank_lines": 1,
            }],
        }
        s_tex = render_paper_tex(paper, "TeX 货币校验", role="student")
        self.assertIn(r"\$10 至 \$20", s_tex)
        self.assertIn(r"$\alpha + \beta$", s_tex)
        self.assertIn(r"$\frac{a_1}{b_2}$", s_tex)
        self.assertIn(r"$$\int_0^1 x^2 dx$$", s_tex)
        self.assertIn(r"\(\sum_{i=1}^n i\)", s_tex)
        self.assertIn(r"\texttt{snake\_case}", s_tex)

    def test_export_html_offline_xss_currency_and_fallback(self) -> None:
        from unittest.mock import patch
        from registry.bundles.study_pack.exam.paper_render import (
            export_dual_papers,
            render_paper_html,
        )

        paper = {
            "exam_id": "html-offline-001",
            "mode": "written",
            "duration_min": 60,
            "counts": {"questions": 1, "points_total": 100},
            "questions": [{
                "question_id": "q-xss",
                "title": "安全与货币校验",
                "points": 100,
                "stem_md": (
                    r"预算 $10 至 $20；公式 $\frac{a_1}{b_2}$ 与 $$x^2$$；"
                    "原始脚本 <script>alert(1)</script> 必须转义。"
                ),
                "answer_md": "ANS_HTML_SECRET",
                "hints": ["HINT_HTML_SECRET"],
                "blank_lines": 2,
            }],
        }
        s_html = render_paper_html(paper, "HTML 离线测试", role="student")
        self.assertNotIn("http://", s_html)
        self.assertNotIn("https://", s_html)
        self.assertIn("$10 至 $20", s_html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", s_html)
        self.assertNotIn("<script>alert(1)</script>", s_html)
        self.assertNotIn("ANS_HTML_SECRET", s_html)
        self.assertNotIn("HINT_HTML_SECRET", s_html)

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            with patch("registry.bundles.study_pack.exam.paper_render.find_browser_pdf_binary",
                       return_value=None):
                fb = export_dual_papers(out_dir, paper, "降级测试", xelatex=False)
            self.assertIn(fb["pdf_backend"], ("reportlab", "none"))
            self.assertTrue(Path(fb["paths"]["student_html"]).is_file())
            self.assertTrue(Path(fb["paths"]["teacher_html"]).is_file())
            self.assertTrue(Path(fb["paths"]["student_md"]).is_file())
            self.assertTrue(Path(fb["paths"]["teacher_md"]).is_file())

    def test_appendix_paper_hides_zero_points_and_missing_generated_at(self) -> None:
        from registry.bundles.study_pack.exam.paper_render import (
            render_paper_html,
            render_paper_tex,
            render_student_markdown,
            render_teacher_markdown,
        )

        paper = {
            "exam_id": "appendix-style-001",
            "mode": "written",
            "duration_min": 60,
            "counts": {"questions": 3, "points_total": 15},
            "questions": [{
                "question_id": "q-scored",
                "title": "计分题",
                "points": 10,
                "score": 10,
                "stem_md": "计分题题干",
                "answer_md": "计分题答案",
                "hints": [],
                "blank_lines": 1,
            }, {
                "question_id": "q-unscored",
                "title": "未计分练习",
                "points": 0,
                "score": 0,
                "stem_md": "未计分练习题干",
                "answer_md": "未计分练习答案",
                "hints": [],
                "blank_lines": 1,
            }, {
                "question_id": "q-score-only",
                "title": "仅分数键题",
                "score": 5,
                "stem_md": "仅分数键题题干",
                "answer_md": "仅分数键题答案",
                "hints": [],
                "blank_lines": 1,
            }],
        }
        rendered = [
            render_student_markdown(paper, "样式校验"),
            render_teacher_markdown(paper, "样式校验", answer_placement="appendix"),
            render_paper_html(paper, "样式校验", role="student"),
            render_paper_html(paper, "样式校验", role="review",
                              answer_placement="appendix"),
            render_paper_tex(paper, "样式校验", role="student"),
        ]
        for text in rendered:
            self.assertNotIn("生成时间：", text)
            self.assertIn("（10 分）", text)
            self.assertIn("（5 分）", text)
            self.assertNotIn("（0 分）", text)

        dated = dict(paper, generated_at="2026-12-29T10:00:00+08:00")
        self.assertIn("生成时间：2026-12-29T10:00:00+08:00",
                      render_paper_html(dated, "样式校验", role="student"))
        self.assertIn("- 生成时间：2026-12-29T10:00:00+08:00",
                      render_student_markdown(dated, "样式校验"))

    def test_missing_cjk_system_font_skips_browser_pdf_binary(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from plugins.study_pack import export_html

        export_html._has_cjk_system_font.cache_clear()
        with patch.object(export_html, "_has_cjk_system_font", return_value=False), \
                patch.object(export_html.shutil, "which", return_value="/usr/bin/google-chrome"):
            self.assertIsNone(export_html.find_browser_pdf_binary())

        # 模拟 Linux 下 fc-list :lang=zh 返回空（即便系统装有纯拉丁 NotoSerif-Regular）
        export_html._has_cjk_system_font.cache_clear()
        try:
            with patch.object(export_html.os, "name", "posix"), \
                    patch.object(export_html.sys, "platform", "linux"), \
                    patch.object(export_html.shutil, "which", return_value="/usr/bin/fc-list"), \
                    patch.object(export_html.subprocess, "run",
                                 return_value=SimpleNamespace(returncode=0, stdout="")):
                self.assertFalse(export_html._has_cjk_system_font())
        finally:
            export_html._has_cjk_system_font.cache_clear()

    def test_exam_basket_js_dedup_order_cross_course_and_cap_100(self) -> None:
        import shutil

        node = shutil.which("node")
        if not node:
            self.skipTest("node 不可用")
        basket_js = (ROOT / "registry" / "bundles" / "study_pack"
                     / "web" / "shared" / "exam_basket.js")
        card_js = (ROOT / "registry" / "bundles" / "study_pack"
                   / "web" / "shared" / "item_card.js")
        harness = r"""
const basket = require(process.argv[1]);
const card = require(process.argv[2]);
basket._resetForTest([]);
const r1 = basket.add({item_id: 'q1', kind: 'question', course: 'calc', title: '微积分 1', stem_md: 'drop_me'});
const r2 = basket.add({item_id: 'b1', kind: 'example', course: 'lin', title: '线代例 1', source_stem: 'lec01'});
const r3 = basket.add({item_id: 'q2', kind: 'question', course: 'calc', title: '微积分 2', exam_scope: 'excluded'});
const rDup = basket.add({item_id: 'q1', kind: 'question', course: 'calc', title: '重复 1'});
const moved = basket.move('calc', 'q2', -1, 'question');
const calcIds = basket.list('calc').map(x => x.item_id);
const linIds = basket.list('lin').map(x => x.item_id);
const selectedCalc = basket.toSelectedItems('calc');
const excludedBtn = card.basketToggleHtml({item_id: 'q2', kind: 'question', course: 'calc', title: '微积分 2', exam_scope: 'excluded'}, null, {basket});
const badges = card.metaBadgesHtml({item_id: 'b1', kind: 'example', course: 'lin', source_stem: 'lec01', exam_scope: 'excluded'});
for (let i = 0; i < 110; i++) {
  basket.add({item_id: 'extra-' + i, kind: 'question', course: 'calc'});
}
const over = basket.add({item_id: 'over-limit', kind: 'question', course: 'calc'});
process.stdout.write(JSON.stringify({
  r1Added: r1.added, rDupAdded: rDup.added, moved,
  calcIds, linIds, selectedCalc,
  totalCount: basket.count(''),
  overOk: over.ok, overReason: over.reason,
  excludedBtn, badges,
}));
"""
        cp = subprocess.run(
            [node, "-e", harness, str(basket_js), str(card_js)],
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        res = json.loads(cp.stdout)
        self.assertTrue(res["r1Added"])
        self.assertFalse(res["rDupAdded"])
        self.assertTrue(res["moved"])
        self.assertEqual(res["calcIds"], ["q2", "q1"])
        self.assertEqual(res["linIds"], ["b1"])
        self.assertEqual(res["selectedCalc"], [
            {"id": "q2", "source_type": "question", "blank_lines": 2},
            {"id": "q1", "source_type": "question", "blank_lines": 2},
        ])
        self.assertEqual(res["totalCount"], 100)
        self.assertFalse(res["overOk"])
        self.assertEqual(res["overReason"], "limit")
        self.assertIn("已在篮中", res["excludedBtn"])
        self.assertIn("excluded 范围提醒", res["badges"])

    def test_select_custom_questions_resolves_drill_note_problem(self) -> None:
        from plugins.study_pack.exam.engine import select_custom_questions
        note_dir = self.course_dir / "knowledge_map"
        note_dir.mkdir(parents=True, exist_ok=True)
        (note_dir / "note_problems.json").write_text(json.dumps({
            "problems": [{
                "id": "note-prob-99",
                "title": "讲义随堂例题 99",
                "stem_md": "证明矩阵可逆。",
                "answer_md": "参考解析 99",
                "hints": ["提示一", "提示二"],
                "bucket": "线性代数",
                "note_anchor": {"lecture_stem": "lec02", "brick_id": "b-01"},
            }],
        }, ensure_ascii=False), encoding="utf-8")
        entries, warnings = select_custom_questions(
            self.course_dir,
            [{"id": "note-prob-99", "source_type": "brick", "blank_lines": 3}],
        )
        self.assertEqual(warnings, [])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["question_id"], "note-prob-99")
        self.assertEqual(entries[0]["blank_lines"], 3)
        self.assertIn("证明矩阵可逆", entries[0]["stem_md"])

    def test_basket_add_many_dedup_and_sort_by_source(self) -> None:
        import shutil

        node = shutil.which("node")
        if not node:
            self.skipTest("node 不可用")
        basket_js = (ROOT / "registry" / "bundles" / "study_pack"
                     / "web" / "shared" / "exam_basket.js")
        harness = r"""
const basket = require(process.argv[1]);
basket._resetForTest([]);
basket.add({item_id: 'q1', kind: 'question', course: 'calc', title: '既有 1', source_stem: 'lec03'});
const batch = basket.addMany([
  {item_id: 'q1', kind: 'question', course: 'calc', title: '重复 1', source_stem: 'lec03'},
  {item_id: 'q2', kind: 'question', course: 'calc', title: '新增 2', source_stem: 'lec01'},
  {item_id: 'b1', kind: 'example', course: 'calc', title: '新增砖 1', source_stem: 'lec02'},
]);
const sorted = basket.sortBySource('calc').map(x => x.item_id);
process.stdout.write(JSON.stringify({
  added: batch.added,
  skipped: batch.skipped,
  sorted,
}));
"""
        cp = subprocess.run(
            [node, "-e", harness, str(basket_js)],
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        res = json.loads(cp.stdout)
        self.assertEqual(res["added"], 2)
        self.assertEqual(res["skipped"], 1)
        self.assertEqual(res["sorted"], ["q2", "b1", "q1"])

    def test_basket_export_three_placements_fallback_and_http_csp(self) -> None:
        import threading
        import urllib.error
        import urllib.request
        from src.common.workspace import CourseBinding, Workspace
        from src.web.server import create_web_server
        from plugins.study_pack.bricks.library import build_library, load_library
        from plugins.study_pack.exam.engine import (
            ExamError,
            create_basket_review_paper,
        )

        # 为 q-0001 写入确定性解析标记并确认存在至少一条知识砖
        bank_path = self.course_dir / "bank" / "question_bank.json"
        bank = load_json(bank_path)
        for q in bank["questions"]:
            if q["question_id"] == "q-0001":
                q["answer_md"] = "SECRET_ANSWER_OMEGA：基础求导验证。"
        bank_path.write_text(
            json.dumps(bank, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        bricks_dir = self.course_dir / "bricks"
        (bricks_dir / "2026-09-22_basket_demo.bricks.json").write_text(
            json.dumps({
                "schema_version": "1.0",
                "source_file": "basket_demo.md",
                "lecture_stem": "2026-09-07_limits",
                "date": "2026-09-07",
                "brick_count": 1,
                "bricks": [{
                    "brick_id": "2026-09-07_limits#b899",
                    "lecture_stem": "2026-09-07_limits",
                    "date": "2026-09-07",
                    "section": "例题演练",
                    "kind": "example",
                    "title": "跨视图例题砖",
                    "body_md": "求函数导数。\n\n**解答**：\nBRICK_ANS_TOKEN",
                }],
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        ws = Workspace.open(self.wb)
        build_library(ws, "calculus-1")
        lib = load_library(self.course_dir)
        sample_brick_id = lib["bricks"][-1]["brick_id"]

        # 增加第二门课程测试跨课混组 + note_problems 跨视图源回退
        note_dir = self.course_dir / "knowledge_map"
        note_dir.mkdir(parents=True, exist_ok=True)
        (note_dir / "note_problems.json").write_text(json.dumps({
            "problems": [{
                "id": "note-fallback-01",
                "title": "讲义回退例题",
                "stem_md": "求函数 $\\sin x / x$ 当 $x \\to 0$ 的极限。",
                "answer_md": "FALLBACK_ANS_SECRET",
                "hints": ["FALLBACK_HINT_SECRET"],
                "bucket": "极限专题",
                "note_anchor": {"lecture_stem": "2026-09-07_limits", "brick_id": sample_brick_id},
            }],
        }, ensure_ascii=False), encoding="utf-8")

        other = [c for c in ws.courses if c.course_slug != "calculus-1"]
        self.assertTrue(other)
        c2_slug = other[0].course_slug
        c2_dir = ws.course_dir(c2_slug)
        (c2_dir / "bank").mkdir(parents=True, exist_ok=True)
        bank2_path = c2_dir / "bank" / "question_bank.json"
        bank2 = load_json(bank2_path) if bank2_path.is_file() else {
            "schema_version": "1.0",
            "course_slug": c2_slug,
            "questions": [],
        }
        bank2_qs = [q for q in bank2.get("questions") or []
                    if q.get("question_id") != "la-0001"]
        bank2_qs.append({
            "question_id": "la-0001",
            "title": "矩阵特征值",
            "chapter": "第4章",
            "difficulty": 3,
            "stem_md": "求二阶实对称矩阵特征值。",
            "answer_md": "LA_ANS_SECRET",
            "hints": ["LA_HINT_SECRET"],
            "exam_scope": "core",
        })
        bank2["questions"] = bank2_qs
        bank2_path.write_text(json.dumps(bank2, ensure_ascii=False, indent=2) + "\n",
                              encoding="utf-8")

        items = [
            {"id": "q-0001", "source_type": "question", "course": "calculus-1", "blank_lines": 2},
            {"id": "note-fallback-01", "source_type": "brick", "course": "calculus-1", "blank_lines": 3},
            {"id": sample_brick_id, "kind": "example", "course": "calculus-1", "blank_lines": 1},
            {"id": "la-0001", "source_type": "question", "course": c2_slug, "blank_lines": 2},
        ]
        extra_dirs = {"calculus-1": self.course_dir, c2_slug: c2_dir}

        with self.assertRaises(ExamError):
            create_basket_review_paper(
                self.course_dir, "calculus-1",
                selected_items=[], pdf_backend="none")
        with self.assertRaises(ExamError):
            create_basket_review_paper(
                self.course_dir, "calculus-1",
                selected_items=items, answer_placement="bad_mode",
                pdf_backend="none")

        app_res = create_basket_review_paper(
            self.course_dir, "calculus-1", now=self.now,
            selected_items=items, answer_placement="appendix",
            pdf_backend="none", extra_course_dirs=extra_dirs)
        self.assertEqual(app_res["answer_placement"], "appendix")
        app_md = Path(app_res["paths"]["review_md"]).read_text(encoding="utf-8")
        app_html = Path(app_res["paths"]["review_html"]).read_text(encoding="utf-8")
        self.assertIn("参考答案与解析附录", app_md)
        self.assertLess(app_md.index("矩阵特征值"), app_md.index("参考答案与解析附录"))
        self.assertLess(app_md.index("参考答案与解析附录"), app_md.index("LA_ANS_SECRET"))
        self.assertIn('class="appendix-break"', app_html)
        self.assertIn("FALLBACK_ANS_SECRET", app_html)

        inl_res = create_basket_review_paper(
            self.course_dir, "calculus-1", now=self.now,
            selected_items=items, answer_placement="inline",
            pdf_backend="none", extra_course_dirs=extra_dirs)
        inl_html = Path(inl_res["paths"]["review_html"]).read_text(encoding="utf-8")
        self.assertNotIn("参考答案与解析附录", inl_html)
        self.assertIn("SECRET_ANSWER_OMEGA", inl_html)

        none_res = create_basket_review_paper(
            self.course_dir, "calculus-1", now=self.now,
            selected_items=items, answer_placement="none",
            pdf_backend="none", extra_course_dirs=extra_dirs)
        none_md = Path(none_res["paths"]["review_md"]).read_text(encoding="utf-8")
        none_html = Path(none_res["paths"]["review_html"]).read_text(encoding="utf-8")
        for secret in ("SECRET_ANSWER_OMEGA", "FALLBACK_ANS_SECRET", "LA_ANS_SECRET", "参考答案与解析附录"):
            self.assertNotIn(secret, none_md)
            self.assertNotIn(secret, none_html)

        # 验证 /api/exam/basket_export 与 /api/file 的离线 HTML CSP 头
        server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        req = urllib.request.Request(
            base + "/api/exam/basket_export",
            data=json.dumps({
                "course": "calculus-1",
                "answer_placement": "appendix",
                "pdf_backend": "none",
                "selected_items": items,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            api_res = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(api_res["ok"])
        html_art = next(a for a in api_res["artifacts"] if a["format"] == "html")
        with urllib.request.urlopen(base + html_art["url"], timeout=30) as hresp:
            body = hresp.read().decode("utf-8")
            csp = hresp.headers.get("Content-Security-Policy", "")
        self.assertIn("/assets/katex/", body)
        self.assertNotIn("file:///", body)
        self.assertIn("default-src 'self'", csp)
        self.assertIn("LA_ANS_SECRET", body)


if __name__ == "__main__":
    unittest.main()
