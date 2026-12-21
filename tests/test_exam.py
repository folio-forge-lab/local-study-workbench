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


if __name__ == "__main__":
    unittest.main()
