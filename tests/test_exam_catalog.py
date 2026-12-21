# -*- coding: utf-8 -*-
"""考试清单归口：ddls 考试事件 / sprint_summary / course_meta 合并、去重与摘要。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common import exams as exam_catalog  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.planner.ddl import add_ddl  # noqa: E402
from src.web import data as web_data  # noqa: E402

NOW = datetime(2027, 1, 2, 9, 0)


class ExamCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        # 去掉 demo 自带的 intro-cs 期中事件，便于隔离验证各优先级。
        ddls = [item for item in load_json(self.wb / "ddls.json")
                if item.get("id") != 4]
        save_json(self.wb / "ddls.json", ddls)

    def _write_json(self, rel: str, payload) -> Path:
        path = self.wb / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        save_json(path, payload)
        return path

    def test_course_key_normalization(self) -> None:
        self.assertEqual(exam_catalog.normalize_course_key("高等数学 A（一）"),
                         exam_catalog.normalize_course_key("高等数学A(一)"))
        self.assertEqual(exam_catalog.normalize_course_key("线性代数（B）"),
                         exam_catalog.normalize_course_key("线性代数(B)"))
        self.assertNotEqual(exam_catalog.normalize_course_key("高等数学A（一）"),
                            exam_catalog.normalize_course_key("线性代数(B)"))

    def test_priority_merge_and_overview_review_summary(self) -> None:
        # intro-cs：course_meta 仅日期，sprint_summary 提供精确时段与闭卷；
        # bricks_index 冲刺激活 2 张，mastery 1 红 1 未评。
        self._write_json("courses/intro-cs/sprint/sprint_summary.json", {
            "exam": {"date": "2027-01-12", "time": "18:30–20:30",
                     "closed_book": True, "kind": "final"}})
        self._write_json("courses/intro-cs/bricks/bricks_index.json", {
            "counts": {"lectures": 1, "bricks": 2},
            "lectures": [{
                "lecture_stem": "冲刺极简卡", "title": "期末冲刺极简卡",
                "source_id": "sprint", "brick_count": 2,
                "bricks": [{"brick_id": "T1-01", "kind": "definition"},
                           {"brick_id": "T1-02", "kind": "method"}],
            }],
        })
        self._write_json("courses/intro-cs/mastery.json", {
            "schema_version": "1.0",
            "bricks": {"T1-01": {"status": "red"}},
        })
        # calculus-1：题库带 exam_scope，另有冲刺 PDF。
        self._write_json("courses/calculus-1/bank/question_bank.json", {
            "questions": [
                {"question_id": "Q1", "title": "core", "exam_scope": "core"},
                {"question_id": "Q2", "title": "pre", "exam_scope": "prereq"},
                {"question_id": "Q3", "title": "ex", "exam_scope": "excluded"},
            ],
        })
        pdf = self.wb / "courses" / "calculus-1" / "compendiums" / "205306-final-sprint-cheatsheet.pdf"
        pdf.parent.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(b"%PDF-1.4\n")

        # calculus-1：ddls 考试事件优先于 course_meta（含空格/全角差异归一）。
        add_ddl(self.wb / "ddls.json", course="Calculus  I (Demo)",
                title="期末考试", start_at="2027-01-08 09:00",
                due="2027-01-08 11:00", kind="event", place="二教306",
                source_label="info_feed",
                note="教学网通知：学号小于等于1的同学在二教306教室，其余在二教301教室。",
                time_precision="exact", semester="2026-fall")

        ws = Workspace.open(self.wb)
        rows = web_data.exam_rows(ws, now=NOW)
        self.assertEqual([row["slug"] for row in rows],
                         ["calculus-1", "intro-cs"])
        calc, intro = rows
        self.assertEqual(calc["date"], "2027-01-08")
        self.assertEqual(calc["time_text"], "09:00–11:00")
        self.assertEqual(calc["time_status"], "exact")
        self.assertEqual(calc["time_source"], "ddl")
        self.assertIn("教学网通知原文", calc["time_source_label"])
        self.assertEqual(calc["place"], "二教306")
        self.assertEqual(calc["form"], "笔试")
        self.assertTrue(calc["in_todo"])
        self.assertEqual(calc["todo_status"], "pending")
        self.assertEqual(calc["review"]["kind"], "core_bank")
        self.assertEqual(calc["review"]["core"], 1)
        self.assertEqual(calc["review"]["total"], 3)
        self.assertEqual([link["type"] for link in calc["links"]],
                         ["pdf", "recall", "mock"])

        self.assertEqual(intro["date"], "2027-01-12")
        self.assertEqual(intro["time_text"], "18:30–20:30")
        self.assertEqual(intro["time_status"], "exact")
        self.assertEqual(intro["time_source"], "sprint_summary")
        self.assertEqual(intro["form"], "闭卷")
        self.assertFalse(intro["in_todo"])
        self.assertEqual(intro["review"]["kind"], "sprint")
        self.assertEqual(intro["review"]["total"], 2)
        self.assertEqual(intro["review"]["unrated"], 1)
        self.assertEqual(intro["review"]["red"], 1)
        self.assertEqual([link["type"] for link in intro["links"]], ["recall"])

    def test_ddl_date_only_supplemented_by_sprint_time_same_date(self) -> None:
        self._write_json("courses/intro-cs/sprint/sprint_summary.json", {
            "exam": {"date": "2027-01-12", "time": "18:30–20:30",
                     "closed_book": True}})
        add_ddl(self.wb / "ddls.json", course="intro-cs", title="期末考试",
                due="2027-01-12", kind="event",
                time_precision="date_only", semester="2026-fall")
        ws = Workspace.open(self.wb)
        rows = {row["slug"]: row for row in exam_catalog.collect_exam_catalog(ws, now=NOW)}
        intro = rows["intro-cs"]
        self.assertEqual(intro["date"], "2027-01-12")
        self.assertEqual(intro["time_text"], "18:30–20:30")
        self.assertEqual(intro["time_status"], "exact")
        self.assertEqual(intro["time_source"], "sprint_summary")
        self.assertIn("sprint_summary", intro["time_source_label"])
        self.assertTrue(intro["in_todo"])
        self.assertEqual(intro["time_precision"], "exact")

    def test_date_only_exam_display_and_sort(self) -> None:
        add_ddl(self.wb / "ddls.json", course="intro-cs", title="期末考试",
                due="2027-01-12", kind="event",
                time_precision="date_only", semester="2026-fall")
        add_ddl(self.wb / "ddls.json", course="calculus-1", title="期末考试",
                start_at="2027-01-12 08:30", due="2027-01-12 10:30",
                kind="event", time_precision="exact", semester="2026-fall")
        rows = web_data.exam_rows(Workspace.open(self.wb), now=NOW)
        self.assertEqual([row["slug"] for row in rows],
                         ["calculus-1", "intro-cs"])
        intro = rows[1]
        self.assertEqual(intro["time_text"], "")
        self.assertEqual(intro["time_status"], "unspecified")
        self.assertEqual(intro["time_precision"], "date_only")


if __name__ == "__main__":
    unittest.main()
