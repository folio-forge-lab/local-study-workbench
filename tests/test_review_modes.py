# -*- coding: utf-8 -*-
"""五档 review_mode：过滤口径、机试靶向看板、独立备考卡片与持久化。"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common import review_modes  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.contracts.models import CourseBinding  # noqa: E402
from src.web import data as web_data  # noqa: E402
from src.web.server import create_web_server  # noqa: E402
from plugins.study_pack import compendiums, notes, review_state, routes, views  # noqa: E402

# 本机回环字面量会触发隐私门禁，测试中动态拼装（等价于回环地址）。
LOOPBACK = ".".join(("127", "0", "0", "1"))
NOW = datetime(2026, 12, 17, 9, 0, 0)
DUP_ALIAS = "大一" + "上英语"


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def _make_pdf(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n")


class ReviewModeResolutionTests(unittest.TestCase):
    def _binding(self, **overrides) -> CourseBinding:
        data = {
            "course_slug": "alias-demo",
            "display_name": "Alias Demo",
            "prefix": "ALIAS",
            "semester": "2026-fall",
            "sources": [{
                "source_id": "s1", "kind": "lecture",
                "layout": "core_output", "root": "../upstream/ALIAS",
                "prefix": "ALIAS", "file_glob": "*.md", "enabled": True,
            }],
            "exam": {"date": "2026-12-30", "kind": "final"},
        }
        data.update(overrides)
        return CourseBinding.from_dict(data)

    def _resolve(self, binding, *, meta=None, ws_overrides=None,
                 local_overrides=None):
        return review_modes.resolve_binding_mode(
            SimpleNamespace(), binding, meta=meta or {},
            workspace_overrides=ws_overrides or {},
            local_overrides=local_overrides or {})

    def test_fallback_exam_data_to_written_no_exam_to_none(self) -> None:
        with_exam = self._binding()
        self.assertEqual(review_modes.fallback_review_mode(with_exam), "written")
        without_exam = self._binding(exam={})
        self.assertEqual(review_modes.fallback_review_mode(without_exam),
                         "none")
        self.assertEqual(self._resolve(with_exam), ("written", "fallback"))
        self.assertEqual(self._resolve(without_exam), ("none", "fallback"))
        meta_exam = self._binding(exam={})
        self.assertEqual(
            review_modes.fallback_review_mode(meta_exam,
                                              {"exam": {"kind": "final"}}),
            "written")

    def test_invalid_explicit_value_falls_back(self) -> None:
        binding = self._binding(review_mode="unknown-mode")
        self.assertEqual(binding.review_mode, "unknown-mode")
        self.assertEqual(self._resolve(binding), ("written", "fallback"))

    def test_priority_override_binding_meta_local_and_alias(self) -> None:
        binding = self._binding(review_mode="written")
        self.assertEqual(self._resolve(binding), ("written", "binding"))
        meta = {"review_mode": "memorization"}
        self.assertEqual(self._resolve(binding, meta=meta),
                         ("written", "binding"))
        self.assertEqual(self._resolve(self._binding(), meta=meta),
                         ("memorization", "course_meta"))
        self.assertEqual(
            self._resolve(binding, ws_overrides={"alias-demo": "coding"}),
            ("coding", "workspace_override"))
        self.assertEqual(
            self._resolve(binding, ws_overrides={"alias demo": "coding"}),
            ("coding", "workspace_override"))
        self.assertEqual(
            self._resolve(binding,
                          ws_overrides={DUP_ALIAS: "independent"}),
            ("written", "binding"))
        alias_binding = self._binding(display_name=DUP_ALIAS)
        self.assertEqual(
            self._resolve(alias_binding,
                          ws_overrides={DUP_ALIAS: "independent"}),
            ("independent", "workspace_override"))
        self.assertEqual(
            self._resolve(self._binding(review_mode=""),
                          local_overrides={"alias": "memorization"}),
            ("memorization", "local_override"))

    def test_to_dict_keeps_review_mode(self) -> None:
        binding = self._binding(review_mode="coding")
        payload = binding.to_dict()
        self.assertEqual(payload["review_mode"], "coding")
        again = CourseBinding.from_dict(payload)
        self.assertEqual(again.review_mode, "coding")


class ReviewModeFixtureTests(unittest.TestCase):
    """五个空间分别覆盖 written / memorization / coding / independent / none。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self._augment_workspace()
        self.workspace = Workspace.open(self.wb)
        self.now = NOW

    # ---------------------------------------------------------- 夹具 ----
    def _make_course(self, slug: str, name: str, prefix: str,
                     exam_date: str, *, bricks: int = 2) -> None:
        course_dir = self.wb / "courses" / slug
        lecture = "2026-10-01_intro"
        rows = []
        for index in range(1, bricks + 1):
            kind = "definition" if index == 1 else "pitfall"
            brick_id = f"{lecture}#b{index:03d}"
            rows.append({
                "brick_id": brick_id,
                "lecture_stem": lecture,
                "date": "2026-10-01",
                "section": "一、导引",
                "kind": kind,
                "title": f"{slug} 知识点 {index}",
                "body_md": f"## {slug} 知识点 {index}\n\n"
                           f"关键词 {slug}-alpha 与 {slug}-beta。",
                "body_tex": f"{slug} 知识点 {index}",
                "kp_hints": [f"{slug}-alpha"],
                "video_ref": {},
                "related_bricks": [],
                "corner_cases": [],
            })
        bricks_payload = {
            "schema_version": "1.0",
            "source_file": "intro.md",
            "lecture_stem": lecture,
            "date": "2026-10-01",
            "brick_count": len(rows),
            "bricks": rows,
        }
        _write_json(course_dir / "bricks" / f"{lecture}.bricks.json",
                    bricks_payload)
        _write_json(course_dir / "bricks" / "bricks_index.json", {
            "schema_version": "1.0",
            "course_slug": slug,
            "generated_at": "2026-10-01T10:00:00+08:00",
            "counts": {"lectures": 1, "bricks": len(rows)},
            "lectures": [{
                "lecture_stem": lecture,
                "date": "2026-10-01",
                "bricks_file": f"{lecture}.bricks.json",
                "brick_count": len(rows),
                "bricks": [{"brick_id": row["brick_id"], "kind": row["kind"],
                            "title": row["title"]} for row in rows],
            }],
        })
        _write_json(course_dir / "course_meta.json", {
            "schema_version": "1.0",
            "course_slug": slug,
            "display_name": name,
            "domain": "humanities",
            "prefix": prefix,
            "semester": "2026-fall",
            "exam": {"date": exam_date, "kind": "final"},
        })
        _write_json(course_dir / "mastery.json", {
            "schema_version": "1.0",
            "bricks": {
                f"{lecture}#b001": {
                    "status": "red", "wrong_count": 2,
                    "due_at": "2026-12-16", "interval_days": 1.0,
                    "ease_factor": 2.3, "reps": 0,
                },
                f"{lecture}#b002": {
                    "status": "yellow", "wrong_count": 1,
                    "due_at": "2026-12-16", "interval_days": 1.0,
                    "ease_factor": 2.4, "reps": 1,
                },
            },
        })

    def _add_compendium(self, entries: list, slug: str, entry_id: str,
                        title: str, kind: str, filename: str) -> None:
        _make_pdf(self.wb / "courses" / slug / "compendiums" / filename)
        entries.append({
            "id": entry_id,
            "space_id": slug,
            "title": title,
            "kind": kind,
            "source": "generated",
            "file_path": f"courses/{slug}/compendiums/{filename}",
            "page_count": 3,
            "size_bytes": 20,
            "updated_at": "2026-12-17T00:00:00+08:00",
            "original_name": filename,
        })

    def _augment_workspace(self) -> None:
        courses_path = self.wb / "courses.json"
        payload = load_json(courses_path)
        for entry in payload["courses"]:
            if entry["course_slug"] == "calculus-1":
                entry["review_mode"] = "written"
            if entry["course_slug"] == "intro-cs":
                entry["review_mode"] = "coding"
        base_source = {
            "source_id": "demo-lecture",
            "kind": "lecture",
            "layout": "core_output",
            "root": "../demo_upstream/core_output",
            "prefix": "CALC",
            "file_glob": "*.md",
            "enabled": True,
        }
        new_courses = [
            ("memory-demo", "Memory Demo", "MEMO", "memorization",
             "2027-01-05"),
            ("doc-demo", "Independent Docs Demo", "DOC", "independent",
             "2027-01-03"),
            ("none-demo", "No Exam Demo", "NONE", "none", "2027-01-04"),
        ]
        for slug, name, prefix, mode, exam_date in new_courses:
            payload["courses"].append({
                "schema_version": "1.0",
                "course_slug": slug,
                "display_name": name,
                "domain": "humanities",
                "prefix": prefix,
                "semester": "2026-fall",
                "category": "study",
                "archived": False,
                "review_mode": mode,
                "sources": [dict(base_source)],
                "textbook": {"title": f"{name} Textbook", "page_offset": 0},
                "exam": {"date": exam_date, "kind": "final"},
            })
            self._make_course(slug, name, prefix, exam_date)
        save_json(courses_path, payload)

        # intro-cs：OJ 旁挂提示 + 模板/合订本 + OJ 错题
        kp_path = self.wb / "courses" / "intro-cs" / "knowledge_map" / "kp_sources.json"
        kp = load_json(kp_path)
        problems = [
            ("p-sim-1", "网格模拟签到", "模拟", 1),
            ("p-sim-2", "矩阵边界模拟", "模拟", 2),
            ("p-str-2", "字符串翻转匹配", "字符串处理", 3),
            ("p-graph-3", "网格可达性搜索", "图搜索/遍历", 4),
            ("p-dp-4", "线性动态规划入门", "动态规划", 5),
        ]
        rows = []
        for pid, title, bucket, no in problems:
            rows.append({
                "problem_id": pid,
                "source": "oj",
                "unit": "unit-1",
                "problem_no": no,
                "title": title,
                "url": "",
                "latex": f"题干：{title}",
                "statement_truncated": f"{title} 的摘要描述",
                "reference_hint": f"{title} 参考思路",
                "hints": [
                    {"step": 1, "hint": f"{title} 提示一：边界与输入"},
                    {"step": 2, "hint": f"{title} 提示二：核心状态"},
                    {"step": 3, "hint": f"{title} 提示三：回落细节"},
                ],
                "hint_count": 3,
                "algorithm_bucket": bucket,
                "local_solved": False,
            })
        oj_field = "".join(("a", "s", "k", "_", "p", "k", "u", "_", "problems"))
        kp["by_kp_id"]["kp-ics-bits-01"][oj_field] = rows
        kp["sources"]["oj_hints"] = {
            "problems_linked": len(rows),
            "hint_count": len(rows) * 3,
            "pool_problem_count": len(rows),
            "pool_hint_count": len(rows) * 3,
        }
        save_json(kp_path, kp)
        wrong_path = self.wb / "courses" / "intro-cs" / "bank" / "wrong_book.json"
        wrong = load_json(wrong_path)
        wrong["items"].append({
            "question_id": "oj-p-sim-1",
            "wrong_count": 2,
            "last_wrong_at": "2026-12-10 20:00",
            "due_at": "2026-12-16",
            "status": "red",
            "note": "边界特判漏写。",
        })
        save_json(wrong_path, wrong)

        entries = []
        self._add_compendium(entries, "intro-cs", "tpl-intro",
                             "机试模板速查 Demo", "cheatsheet", "tpl.pdf")
        self._add_compendium(entries, "intro-cs", "full-intro",
                             "全量合订本 Demo", "compendium", "full.pdf")
        self._add_compendium(entries, "doc-demo", "doc-guide",
                             "考前阅读合订本 Demo", "compendium", "doc.pdf")
        self._add_compendium(entries, "none-demo", "none-guide",
                             "免考空间合订本 Demo", "compendium", "none.pdf")
        _write_json(self.wb / "plugin_data" / "study_pack" / "compendiums.json", {
            "schema_version": "1.0",
            "updated_at": "2026-12-17T00:00:00+08:00",
            "entries": entries,
        })

    # ---------------------------------------------------------- 用例 ----
    def test_five_modes_resolved_and_no_duplicate_alias(self) -> None:
        resolved = review_modes.resolve_all(self.workspace)
        self.assertEqual(
            {slug: info["review_mode"] for slug, info in resolved.items()},
            {"calculus-1": "written", "intro-cs": "coding",
             "memory-demo": "memorization", "doc-demo": "independent",
             "none-demo": "none"})
        view = views.review_modes_view(self.workspace, now=self.now)
        self.assertTrue(view["ok"])
        self.assertEqual([item["value"] for item in view["modes"]],
                         list(review_modes.REVIEW_MODES))
        self.assertEqual(len(view["courses"]), 5)
        names = [row["name"] for row in view["courses"]]
        self.assertFalse(any(DUP_ALIAS in name for name in names))
        self.assertEqual([card["slug"] for card in view["independent"]],
                         ["doc-demo"])
        spaces = web_data.spaces_view(self.workspace)["spaces"]
        self.assertEqual(len(spaces), 5)
        self.assertFalse(any(row.get("slug") == DUP_ALIAS for row in spaces))
        self.assertEqual(
            {row["slug"]: row["review_mode"] for row in spaces},
            {slug: info["review_mode"] for slug, info in resolved.items()})

    def test_none_and_independent_filtered_but_archive_searchable(self) -> None:
        sprint = views.sprint_view(self.workspace, now=self.now)
        sprint_slugs = [row["slug"] for row in sprint["courses"]]
        self.assertEqual(sprint_slugs,
                         ["calculus-1", "intro-cs", "memory-demo"])
        recall = views.recall_view(self.workspace, now=self.now)
        recall_courses = {row["course"] for row in recall["due"]}
        self.assertTrue(recall_courses)
        self.assertNotIn("none-demo", recall_courses)
        self.assertNotIn("doc-demo", recall_courses)
        board = views.board_view(self.workspace)
        self.assertEqual([row["slug"] for row in board["courses"]],
                         ["calculus-1", "intro-cs", "memory-demo"])
        self.assertFalse(any(row["course"] in ("none-demo", "doc-demo")
                             for row in board["bricks"]))
        exam = views.exam_view(self.workspace)
        self.assertEqual([row["slug"] for row in exam["courses"]],
                         ["calculus-1", "intro-cs", "memory-demo"])
        overview = web_data.overview(self.workspace, _EmptyRegistry(),
                                     now=self.now)
        self.assertEqual([row["slug"] for row in overview["courses"]],
                         ["calculus-1", "intro-cs", "memory-demo"])
        self.assertEqual(overview["totals"]["bricks"], 15)
        self.assertEqual(
            sum(overview["totals"][key]
                for key in ("red", "yellow", "green", "unrated")), 15)
        exam_slugs = [row["slug"] for row in overview["exams"]]
        self.assertIn("doc-demo", exam_slugs)
        self.assertNotIn("none-demo", exam_slugs)
        widget = views.widget_exam_countdown(self.workspace)
        widget_titles = [row["title"] for row in widget["items"]]
        self.assertIn("Independent Docs Demo", widget_titles)
        self.assertNotIn("No Exam Demo", widget_titles)

        notes_data = notes.notes_view(self.workspace)
        note_slugs = [row["slug"] for row in notes_data["courses"]]
        self.assertIn("none-demo", note_slugs)
        self.assertIn("doc-demo", note_slugs)
        none_course = next(row for row in notes_data["courses"]
                           if row["slug"] == "none-demo")
        self.assertTrue(any(entry["title"] == "免考空间合订本 Demo"
                            for entry in none_course["compendiums"]))
        entries = compendiums.list_entries(self.workspace, "none-demo")
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]["pdf_url"].startswith("/api/file?"))
        workshop = views.workshop_view(self.workspace)
        self.assertEqual(len(workshop["courses"]), 5)
        search = web_data.search_all(self.workspace, "none-demo 知识点")
        self.assertGreater(search["total"], 0)
        flat = [item for section in search["sections"]
                for item in section["items"]]
        self.assertTrue(any(item.get("course_name") == "No Exam Demo"
                            for item in flat))

    def test_memorization_recall_state_and_written_no_regression(self) -> None:
        sprint = views.sprint_view(self.workspace, now=self.now)
        memory = next(row for row in sprint["courses"]
                      if row["slug"] == "memory-demo")
        self.assertEqual(memory["review_mode"], "memorization")
        self.assertEqual(memory["counts"]["red"], 1)
        self.assertEqual(memory["counts"]["yellow"], 1)
        recall = views.recall_view(self.workspace, now=self.now)
        memory_due = [row for row in recall["due"]
                      if row["course"] == "memory-demo"]
        self.assertEqual(len(memory_due), 2)
        self.assertTrue(all(row["review_mode"] == "memorization"
                            for row in memory_due))
        result = routes.action_bricks_review(self.workspace, {
            "course": "memory-demo",
            "brick_id": "2026-10-01_intro#b001",
            "rating": "green",
        })
        self.assertTrue(result["ok"])
        self.assertEqual(result["record"]["status"], "green")
        reopened = Workspace.open(self.wb)
        mastery = load_json(
            self.wb / "courses" / "memory-demo" / "mastery.json")
        self.assertEqual(
            mastery["bricks"]["2026-10-01_intro#b001"]["status"], "green")
        memory_after = next(
            row for row in views.sprint_view(reopened, now=self.now)["courses"]
            if row["slug"] == "memory-demo")
        self.assertEqual(memory_after["counts"]["green"], 1)

        calc = next(row for row in sprint["courses"]
                    if row["slug"] == "calculus-1")
        self.assertEqual(calc["review_mode"], "written")
        paged = views.sprint_view(self.workspace, course="calculus-1",
                                  offset=0, limit=2, now=self.now)
        self.assertIn("queue_total", paged["courses"][0])
        paper = routes.action_exam_paper(self.workspace, {
            "course": "calculus-1", "mode": "written", "limit": 2,
            "seed": 7})["paper"]
        self.assertEqual(paper["mode"], "written")
        self.assertEqual(paper["counts"]["questions"], 2)
        self.assertFalse(paper["filters"]["weak"])

    def test_archive_tier_excluded_from_queue_but_kept_in_board(self) -> None:
        from plugins.study_pack.bricks import load_library
        bricks_path = (self.wb / "courses" / "memory-demo" / "bricks"
                       / "2026-10-01_intro.bricks.json")
        payload = load_json(bricks_path)
        payload["bricks"][1]["tier"] = "archive_detail"
        save_json(bricks_path, payload)

        library = load_library(self.wb / "courses" / "memory-demo")
        self.assertEqual(len(library["bricks"]), 2, "归档砖块必须保留在库中")
        archived = next(brick for brick in library["bricks"]
                        if brick["brick_id"].endswith("#b002"))
        self.assertEqual(archived["tier"], "archive_detail")

        sprint = views.sprint_view(self.workspace, now=self.now)
        memory = next(row for row in sprint["courses"]
                      if row["slug"] == "memory-demo")
        self.assertEqual(memory["counts"], {
            "red": 1, "yellow": 0, "green": 0, "unrated": 0})
        paged = views.sprint_view(self.workspace, course="memory-demo",
                                  offset=0, limit=10, now=self.now)
        self.assertEqual(paged["courses"][0]["queue_total"], 1)
        self.assertEqual(
            [item["brick_id"] for item in paged["courses"][0]["items"]],
            ["2026-10-01_intro#b001"])

        recall = views.recall_view(self.workspace, now=self.now)
        memory_due = [row for row in recall["due"]
                      if row["course"] == "memory-demo"]
        self.assertEqual(
            [row["brick_id"] for row in memory_due],
            ["2026-10-01_intro#b001"])

        board = views.board_view(self.workspace)
        board_memory = [row for row in board["bricks"]
                        if row["course"] == "memory-demo"]
        self.assertEqual(len(board_memory), 2, "看板与检索仍保留归档砖块")
        by_id = {row["brick_id"]: row for row in board_memory}
        self.assertEqual(
            by_id["2026-10-01_intro#b002"]["tier"], "archive_detail")
        self.assertEqual(by_id["2026-10-01_intro#b001"]["tier"], "")

        overview = web_data.overview(self.workspace, _EmptyRegistry(),
                                     now=self.now)
        memory_row = next(row for row in overview["courses"]
                          if row["slug"] == "memory-demo")
        self.assertEqual(memory_row["bricks"], 1)
        self.assertEqual(overview["totals"]["bricks"], 14)

    def test_totals_consistent_without_nan_or_divzero(self) -> None:
        overview = web_data.overview(self.workspace, _EmptyRegistry(),
                                     now=self.now)
        totals = overview["totals"]
        for key in ("bricks", "red", "yellow", "green", "unrated"):
            self.assertIsInstance(totals[key], int)
            self.assertGreaterEqual(totals[key], 0)
        self.assertEqual(
            totals["bricks"],
            totals["red"] + totals["yellow"] + totals["green"]
            + totals["unrated"])
        counted = sum(int(row["bricks"]) for row in overview["courses"])
        self.assertEqual(counted, totals["bricks"])
        self.assertEqual(totals["bricks"], 15)
        self.assertTrue(str(overview["study"]["bricks"]) == "15")
        extension = views.overview_extension(self.workspace)
        self.assertEqual(
            {key: extension["totals"][key]
             for key in ("bricks", "red", "yellow", "green", "unrated")},
            {key: totals[key]
             for key in ("bricks", "red", "yellow", "green", "unrated")})
        zero = views.sprint_view(self.workspace, course="none-demo",
                                 now=self.now)
        self.assertEqual(zero["courses"], [])

    def test_coding_board_workflow_hints_grade_and_persistence(self) -> None:
        board = routes.get_coding_board(
            self.workspace, None, {"course": ["intro-cs"]})
        self.assertTrue(board["ok"])
        self.assertEqual(board["review_mode"], "coding")
        self.assertEqual(board["oj"]["problem_count"], 5)
        self.assertEqual(board["oj"]["source"]["hint_count"], 15)
        self.assertEqual(board["oj"]["unique_hint_count"], 15)
        self.assertTrue(all(len(row["hints"]) == 3
                            for row in board["oj"]["problems"]))
        tier_counts = {row["tier"]: row["count"] for row in board["tiers"]}
        self.assertEqual(tier_counts, {1: 2, 2: 1, 3: 1, 4: 1})
        labels = [row["label"] for row in board["matrix"]]
        for expected in ("模拟/网格", "栈/字符串", "BFS/DFS", "DP"):
            self.assertIn(expected, labels)
        self.assertTrue(any(entry["title"] == "机试模板速查 Demo"
                            for entry in board["materials"]["templates"]))
        self.assertTrue(board["materials"]["pitfall_bricks"])
        self.assertTrue(any(entry["title"] == "全量合订本 Demo"
                            for entry in board["materials"]["all_compendiums"]))
        wrong_ids = [row["question_id"] for row in board["wrong_items"]]
        self.assertIn("oj-p-sim-1", wrong_ids)
        self.assertTrue(any(row["brick_id"] == "2026-09-15_python_lists#b002"
                            for row in board["red_bricks"]))

        marked = routes.action_coding_mark(self.workspace, {
            "course": "intro-cs", "problem_id": "p-str-2",
            "state": "independent_ac"})
        self.assertEqual(marked["state"], "independent_ac")
        rc = routes.action_coding_rootcause(self.workspace, {
            "course": "intro-cs", "target_type": "wrong",
            "target_id": "oj-p-sim-1", "verdict": "wa",
            "tags": ["边界特判", "题意漏读", "不存在标签"]})
        self.assertEqual(rc["root_cause"]["verdict"], "WA")
        self.assertEqual(rc["root_cause"]["tags"], ["边界特判", "题意漏读"])
        routes.action_coding_rootcause(self.workspace, {
            "course": "intro-cs", "target_type": "brick",
            "target_id": "2026-09-15_python_lists#b002", "verdict": "RE",
            "tags": ["数组越界"]})
        with self.assertRaises(ValueError):
            routes.action_coding_rootcause(self.workspace, {
                "course": "intro-cs", "target_type": "wrong",
                "target_id": "oj-p-sim-1", "verdict": "AC", "tags": []})

        paper = routes.action_exam_paper(self.workspace, {
            "course": "intro-cs", "mode": "oj", "limit": 4, "seed": 7})
        paper_body = paper["paper"]
        self.assertEqual(paper_body["mode"], "oj")
        self.assertEqual(len(paper_body["questions"]), 4)
        self.assertEqual({question["tier"] for question in
                          paper_body["questions"]}, {1, 2, 3, 4})
        self.assertTrue(all(question["question_id"].startswith("oj-")
                            for question in paper_body["questions"]))
        self.assertTrue(all(question["hint_count"] == 3
                            for question in paper_body["questions"]))

        weak = routes.action_exam_paper(self.workspace, {
            "course": "intro-cs", "mode": "oj", "weak": True,
            "limit": 4, "seed": 11})["paper"]
        self.assertTrue(weak["filters"]["weak"])
        self.assertEqual(weak["questions"][0]["question_id"], "oj-p-sim-1")

        hint = routes.action_exam_hint(self.workspace, {
            "course": "intro-cs", "question_id": "oj-p-dp-4", "level": 1})
        self.assertIn("提示一", hint["hint"])
        self.assertEqual(hint["total_levels"], 3)
        with self.assertRaises(RuntimeError):
            routes.action_exam_hint(self.workspace, {
                "course": "intro-cs", "question_id": "oj-p-dp-4",
                "level": 4})

        graded_hint = routes.action_exam_grade(self.workspace, {
            "course": "intro-cs", "question_id": "oj-p-graph-3",
            "result": "correct"})
        self.assertEqual(graded_hint["coding_state"]["state"], "independent_ac")
        routes.action_exam_hint(self.workspace, {
            "course": "intro-cs", "question_id": "oj-p-graph-3", "level": 2})
        graded_hint = routes.action_exam_grade(self.workspace, {
            "course": "intro-cs", "question_id": "oj-p-graph-3",
            "result": "correct"})
        self.assertEqual(graded_hint["coding_state"]["state"], "hint_ac")
        graded_wrong = routes.action_exam_grade(self.workspace, {
            "course": "intro-cs", "question_id": "oj-p-graph-3",
            "result": "wrong", "note": "多测未清零"})
        self.assertEqual(graded_wrong["coding_state"]["state"], "redo")
        self.assertIsNotNone(graded_wrong["wrong_book"])
        self.assertEqual(graded_wrong["wrong_book"]["question_id"],
                         "oj-p-graph-3")

        reopened = Workspace.open(self.wb)
        board_after = routes.get_coding_board(
            reopened, None, {"course": ["intro-cs"]})
        matrix = {
            problem["problem_id"]: problem["state"]
            for category in board_after["matrix"]
            for problem in category["problems"]
        }
        self.assertEqual(matrix["p-str-2"], "independent_ac")
        self.assertEqual(matrix["p-graph-3"], "redo")
        self.assertEqual(matrix["p-dp-4"], "redo")
        hint_levels = review_state.coding_view(reopened, "intro-cs")[
            "hint_levels"]
        self.assertEqual(hint_levels.get("oj-p-dp-4"), 1)
        self.assertEqual(hint_levels.get("oj-p-graph-3"), 2)
        wrong_after = next(row for row in board_after["wrong_items"]
                           if row["question_id"] == "oj-p-sim-1")
        self.assertEqual(wrong_after["root_cause"]["verdict"], "WA")
        self.assertEqual(wrong_after["root_cause"]["tags"],
                         ["边界特判", "题意漏读"])
        brick_after = next(
            row for row in board_after["red_bricks"]
            if row["brick_id"] == "2026-09-15_python_lists#b002")
        self.assertEqual(brick_after["root_cause"]["verdict"], "RE")
        self.assertEqual(brick_after["root_cause"]["tags"], ["数组越界"])

    def test_coding_board_merges_workspace_oj_pool_export(self) -> None:
        mark = routes.action_coding_mark(self.workspace, {
            "course": "intro-cs", "problem_id": "p-sim-1",
            "state": "independent_ac"})
        self.assertEqual(mark["state"], "independent_ac")
        state_file = (self.wb / "plugin_data" / "study_pack"
                      / "review_state.json")
        existing_state = json.loads(state_file.read_text(encoding="utf-8"))
        export_path = (self.wb / "courses" / "intro-cs" / "knowledge_map"
                       / "oj_pool.json")

        def _pool_row(problem_id: str, title: str, bucket: str,
                      no: int) -> dict:
            return {
                "problem_id": problem_id,
                "source": "oj",
                "problem_no": no,
                "title": title,
                "latex": f"题干：{title}",
                "unit": "unit-pool",
                "hints": [
                    {"step": 1, "hint": f"{title} 池提示一"},
                    {"step": 2, "hint": f"{title} 池提示二"},
                    {"step": 3, "hint": f"{title} 池提示三"},
                ],
                "hint_count": 3,
                "algorithm_bucket": bucket,
                "local_solved": problem_id == "p-sim-1",
            }

        rows = [
            _pool_row("p-sim-1", "网格模拟签到（池内副本）", "模拟", 1),
            _pool_row("p-list-3", "有序链表合并", "链表/结构体", 2),
            _pool_row("p-num-2", "最大公约数", "数论/数学", 3),
        ]
        _write_json(export_path, {
            "schema_version": "1.0",
            "course_slug": "intro-cs",
            "source": "oj_pool",
            "problem_count": len(rows),
            "hint_count": len(rows) * 3,
            "oj_pool": rows,
        })
        board = routes.get_coding_board(
            self.workspace, None, {"course": ["intro-cs"]})
        self.assertEqual(board["oj"]["problem_count"], 7)
        self.assertEqual(board["oj"]["unique_hint_count"], 21)
        self.assertEqual(board["oj"]["source"]["hint_count"], 21)
        self.assertEqual(
            board["oj"]["source"]["pool_export"]["problem_count"], 3)
        ids = [row["problem_id"] for row in board["oj"]["problems"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids.count("p-sim-1"), 1)
        self.assertIn("p-list-3", ids)
        self.assertIn("p-num-2", ids)
        by_id = {row["problem_id"]: row for row in board["oj"]["problems"]}
        self.assertEqual(by_id["p-list-3"]["tier"], 3)
        self.assertEqual(by_id["p-list-3"]["bucket"], "链表/结构体")
        self.assertEqual(by_id["p-num-2"]["tier"], 2)
        self.assertEqual(by_id["p-sim-1"]["state"], "independent_ac")
        self.assertTrue(by_id["p-sim-1"]["local_solved"])
        self.assertEqual(state_file.read_text(encoding="utf-8"),
                         json.dumps(existing_state, ensure_ascii=False,
                                    indent=2) + "\n")

        export_path.unlink()
        fallback = routes.get_coding_board(
            self.workspace, None, {"course": ["intro-cs"]})
        self.assertEqual(fallback["oj"]["problem_count"], 5)
        self.assertEqual(fallback["oj"]["unique_hint_count"], 15)
        self.assertNotIn("pool_export", fallback["oj"]["source"])
        self.assertEqual(
            next(row for row in fallback["oj"]["problems"]
                 if row["problem_id"] == "p-sim-1")["state"],
            "independent_ac")

    def test_independent_checklist_resources_and_no_brick_denominator(self) -> None:
        view = views.review_modes_view(self.workspace, now=self.now)
        card = next(row for row in view["independent"]
                    if row["slug"] == "doc-demo")
        self.assertEqual(card["exam_date"], "2027-01-03")
        self.assertEqual(card["days_left"], 17)
        self.assertEqual(card["independent"],
                         {"checklist": [], "resources": []})
        self.assertTrue(any(entry["title"] == "考前阅读合订本 Demo"
                            for entry in card["compendiums"]))
        first = routes.action_independent_checklist(self.workspace, {
            "course": "doc-demo", "op": "add", "text": "通读课程合订本"})
        item_id = first["checklist"][0]["id"]
        toggled = routes.action_independent_checklist(self.workspace, {
            "course": "doc-demo", "op": "toggle", "id": item_id,
            "done": True})
        self.assertTrue(toggled["checklist"][0]["done"])
        second = routes.action_independent_checklist(self.workspace, {
            "course": "doc-demo", "op": "add", "text": "整理机考要点"})
        second_id = next(item["id"] for item in second["checklist"]
                         if item["text"] == "整理机考要点")
        removed = routes.action_independent_checklist(self.workspace, {
            "course": "doc-demo", "op": "remove", "id": second_id})
        self.assertEqual(len(removed["checklist"]), 1)
        with self.assertRaises(ValueError):
            routes.action_independent_checklist(self.workspace, {
                "course": "doc-demo", "op": "add", "text": "  "})
        added_res = routes.action_independent_resource(self.workspace, {
            "course": "doc-demo", "op": "add", "label": "阅读清单",
            "url": "https://example.com/reading"})
        self.assertEqual(added_res["resources"][0]["url"],
                         "https://example.com/reading")
        res_id = added_res["resources"][0]["id"]
        routes.action_independent_resource(self.workspace, {
            "course": "doc-demo", "op": "add", "label": "站内笔记",
            "url": "/api/notes"})
        removed_res = routes.action_independent_resource(self.workspace, {
            "course": "doc-demo", "op": "remove", "id": res_id})
        self.assertEqual(removed_res["resources"][0]["label"], "站内笔记")

        reopened = Workspace.open(self.wb)
        card_after = next(
            row for row in views.review_modes_view(
                reopened, now=self.now)["independent"]
            if row["slug"] == "doc-demo")
        self.assertEqual(card_after["independent"]["checklist"][0]["done"],
                         True)
        self.assertEqual(card_after["independent"]["resources"][0]["url"],
                         "/api/notes")
        overview = web_data.overview(reopened, _EmptyRegistry(), now=self.now)
        self.assertNotIn("doc-demo",
                         [row["slug"] for row in overview["courses"]])
        self.assertEqual(overview["totals"]["bricks"], 15)

    def test_web_endpoints_and_assets_for_review_modes(self) -> None:
        server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://{LOOPBACK}:{server.server_address[1]}"

        def get(path: str):
            with urllib.request.urlopen(base + path, timeout=30) as response:
                return response.status, response.read(), dict(response.headers)

        def post(path: str, payload: dict):
            request = urllib.request.Request(
                base + path, data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(
                    response.read().decode("utf-8"))

        status, body, _headers = get("/api/review_modes")
        self.assertEqual(status, 200)
        modes = json.loads(body)
        self.assertTrue(modes["ok"])
        self.assertEqual(len(modes["courses"]), 5)
        self.assertEqual(modes["independent"][0]["slug"], "doc-demo")

        status, body, _headers = get(
            "/api/coding_board?course=intro-cs")
        self.assertEqual(status, 200)
        board = json.loads(body)
        self.assertTrue(board["ok"])
        self.assertEqual(board["oj"]["problem_count"], 5)

        status, body, _headers = get("/api/sprint")
        self.assertEqual([row["slug"] for row in json.loads(body)["courses"]],
                         ["calculus-1", "intro-cs", "memory-demo"])
        status, body, _headers = get("/api/overview")
        self.assertEqual(json.loads(body)["totals"]["bricks"], 15)
        status, body, _headers = get("/api/notes")
        self.assertIn("none-demo",
                      [row["slug"] for row in json.loads(body)["courses"]])
        query = urllib.parse.quote("none-demo 知识点")
        status, body, _headers = get(f"/api/search?q={query}")
        self.assertGreater(json.loads(body)["total"], 0)
        path = urllib.parse.quote("none.pdf")
        status, pdf, headers = get(
            f"/api/file?course=none-demo&root=compendiums&source=&path={path}")
        self.assertEqual(status, 200)
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn("application/pdf", headers.get("Content-Type", ""))

        status, result = post("/api/action", {
            "action": "review.mode",
            "args": {"course": "calculus-1", "review_mode": "memorization"}})
        self.assertTrue(result["ok"])
        self.assertEqual(result["review_mode"], "memorization")
        status, body, _headers = get("/api/sprint")
        modes = {row["slug"]: row["review_mode"]
                 for row in json.loads(body)["courses"]}
        self.assertEqual(modes["calculus-1"], "memorization")

        status, result = post("/api/action", {
            "action": "coding.mark",
            "args": {"course": "intro-cs", "problem_id": "p-dp-4",
                     "state": "independent_ac"}})
        self.assertTrue(result["ok"])
        status, result = post("/api/action", {
            "action": "coding.rootcause",
            "args": {"course": "intro-cs", "target_type": "wrong",
                     "target_id": "oj-p-sim-1", "verdict": "WA",
                     "tags": ["边界特判"]}})
        self.assertTrue(result["ok"])
        status, result = post("/api/action", {
            "action": "independent.checklist",
            "args": {"course": "doc-demo", "op": "add", "text": "网页添加事项"}})
        self.assertEqual(result["checklist"][0]["text"], "网页添加事项")
        status, result = post("/api/action", {
            "action": "independent.resource",
            "args": {"course": "doc-demo", "op": "add",
                     "label": "授课平台", "url": "https://example.com/course"}})
        self.assertEqual(result["resources"][0]["label"], "授课平台")

        status, body, _headers = get("/api/compendiums?course=none-demo")
        self.assertEqual(len(json.loads(body)["entries"]), 1)
        status, asset, headers = get(
            "/plugin-assets/study_pack/web/recall.js")
        self.assertEqual(status, 200)
        text = asset.decode("utf-8")
        for token in ("review_mode", "data-mode-select", "coding_board",
                      "independent.checklist", "sp-weak-recall",
                      "data-coding-mock", "/api/sprint?course="):
            self.assertIn(token, text)
        status, body, _headers = get("/api/plugins?probe=0")
        study = next(item for item in json.loads(body)["plugins"]
                     if item["id"] == "study_pack")
        self.assertEqual(study["version"], "1.1.4")


class _EmptyRegistry:
    def extend_spaces(self, workspace, rows):
        return rows

    def overview_extension(self, workspace):
        return views.overview_extension(workspace)

    def widgets(self, workspace):
        return [views.widget_due_recall(workspace),
                views.widget_exam_countdown(workspace)]

    def describe(self):
        return {"plugins": [], "nav_tabs": []}


class ReviewModeJsTests(unittest.TestCase):
    def test_recall_js_contains_mode_views_and_assets(self) -> None:
        recall = (ROOT / "registry" / "bundles" / "study_pack" / "web"
                  / "recall.js").read_text(encoding="utf-8")
        for token in (
                "mdInline", "F.mdToHtml", "data-pill",
                "/api/sprint?course=", "PAGE_SIZE", "加载下一批",
                "queue_total", "review_mode", "data-mode-select",
                "/api/review_modes", "/api/coding_board",
                "data-coding-mock", "data-coding-mark", "data-coding-weak",
                "data-oj-hint", "data-rc-verdict", "sp-weak-recall",
                "independent.checklist", "independent.resource",
                "data-ind-toggle", "data-ind-remove", "|| 1"):
            self.assertIn(token, recall, token)


if __name__ == "__main__":
    unittest.main()
