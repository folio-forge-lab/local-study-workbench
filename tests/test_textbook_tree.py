# -*- coding: utf-8 -*-
"""教材目录树（textbook_tree.json）与「按教材过一遍 / 真题冲刺」回归测试。

覆盖：旁挂加载与无树回落、范围外/略讲章过滤、按节/章组卷优先有解答题、
不默认混入无答案外部题、仅外部题兜底、exam_sprint 套卷/按章/全局、
统一进度/错题计数口径、旧会话兼容、路由与前端契约。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from plugins.study_pack import drill, routes, views  # noqa: E402
from plugins.study_pack.bricks import schedule_review  # noqa: E402
from plugins.study_pack.drill_core import store  # noqa: E402


def _ext_row(pid, book, bucket, hint_count):
    return {
        "problem_id": pid, "book_id": book, "bucket": bucket,
        "latex": f"$\\lim {pid}$",
        "hints": [{"step": i + 1, "hint": f"hint-{i + 1}"}
                  for i in range(hint_count)],
    }


def _note_row(pid, source_type, title, answer, difficulty=2):
    return {
        "id": pid, "course_id": "calculus-1", "kp_ids": [], "kp_names": [],
        "bucket": "第一讲 极限", "source_type": source_type,
        "difficulty": difficulty, "title": title,
        "stem_md": f"题干 {pid}", "stem_latex": "", "hints": ["先想定义"],
        "answer_md": answer, "pitfall_md": "",
        "note_anchor": {"lecture_date": "2026-09-07", "brick_id": "",
                        "video_ts": "", "source_file": "demo.md",
                        "lecture_stem": "2026-09-07_limits", "section": "§1"},
        "ai_meta": None,
    }


def _practice_item(pid, source="note", has_answer=True, tier="mid", **extra):
    row = {
        "id": pid, "source": source,
        "source_type": "note_example" if source == "note" else (
            "note_selftest" if source == "selftest" else "external"),
        "title": f"题 {pid}", "has_answer": bool(has_answer),
        "has_hints": True, "hint_count": 2, "difficulty": 2, "tier": tier,
    }
    row.update(extra)
    return row


def _empty_bucket(section_id="", chapter_id=""):
    row = {
        "practice_items": [], "practice_count": 0, "answer_count": 0,
        "practice_source_counts": {}, "exam_items": [], "exam_count": 0,
        "exam_core_count": 0, "past_exam_refs": [], "past_exam_ref_count": 0,
    }
    if section_id:
        row.update({
            "section_id": section_id, "chapter_id": chapter_id,
            "number": "综合", "title": "本章综合 / 待归节",
            "display_title": "本章综合 / 待归节",
        })
    return row


def sample_tree() -> dict:
    sec1 = {
        "section_id": "ch01-s01", "chapter_id": "ch01", "number": "§1",
        "number_int": 1, "starred": False, "raw_section": "§1",
        "title": "函数与极限", "display_title": "§1 函数与极限",
        "printed_page_start": 1, "printed_page_end": 10,
        "physical_page_start": 10, "physical_page_end": 19,
        "kp_ids": ["kp-calc-limits-01"],
        "scope_counts": {"core": 1, "prereq": 0, "excluded": 0},
        "exam_scope": "core", "status": "core",
        "practice_items": [
            _practice_item("np-3", "note", False),
            _practice_item("b1-1", "ext", False, "easy",
                           book_id="advanced-math-b1"),
            _practice_item("np-1", "note", True, "mid"),
            _practice_item("np-2", "selftest", True, "easy"),
        ],
        "practice_count": 4, "answer_count": 2,
        "practice_source_counts": {"note": 2, "selftest": 1, "ext": 1},
        "exam_items": [{
            "id": "q-0001", "source": "bank", "source_type": "past_exam",
            "title": "2025秋 期末 · 第1题", "has_answer": True,
            "has_hints": True, "hint_count": 3, "difficulty": 2,
            "tier": "exam", "exam_scope": "core",
            "paper_id": "2025fa-fin", "paper_label": "1",
            "paper_title": "2025 秋期末", "year": "2025",
        }],
        "exam_count": 1, "exam_core_count": 1,
        "past_exam_refs": [], "past_exam_ref_count": 0,
    }
    sec2 = {
        "section_id": "ch01-s02", "chapter_id": "ch01", "number": "§2",
        "number_int": 2, "starred": False, "raw_section": "§2",
        "title": "空节", "display_title": "§2 空节",
        "printed_page_start": 11, "printed_page_end": 15,
        "physical_page_start": 20, "physical_page_end": 24,
        "kp_ids": [], "scope_counts": {"core": 0, "prereq": 0, "excluded": 0},
        "exam_scope": "out_of_scope", "status": "out_of_scope",
        "practice_items": [], "practice_count": 0, "answer_count": 0,
        "practice_source_counts": {}, "exam_items": [], "exam_count": 0,
        "exam_core_count": 0, "past_exam_refs": [], "past_exam_ref_count": 0,
    }
    sec3 = {
        "section_id": "ch01-s03", "chapter_id": "ch01", "number": "§3",
        "number_int": 3, "starred": False, "raw_section": "§3",
        "title": "仅外部题", "display_title": "§3 仅外部题",
        "printed_page_start": 16, "printed_page_end": 18,
        "physical_page_start": 25, "physical_page_end": 27,
        "kp_ids": [], "scope_counts": {"core": 1, "prereq": 0, "excluded": 0},
        "exam_scope": "core", "status": "core",
        "practice_items": [_practice_item("b1-2", "ext", False, "mid",
                                          book_id="advanced-math-b1")],
        "practice_count": 1, "answer_count": 0,
        "practice_source_counts": {"ext": 1},
        "exam_items": [], "exam_count": 0, "exam_core_count": 0,
        "past_exam_refs": [], "past_exam_ref_count": 0,
    }
    review = _empty_bucket("ch01-review", "ch01")
    review.update({
        "practice_items": [_practice_item("np-4", "note", True, "mid")],
        "practice_count": 1, "answer_count": 1,
        "practice_source_counts": {"note": 1},
    })
    ch1 = {
        "chapter_id": "ch01", "number": 1, "chapter_key": "第一章",
        "title": "函数与极限", "display_title": "第一章 函数与极限",
        "printed_page_start": 1, "printed_page_end": 18,
        "physical_page_start": 10, "physical_page_end": 27,
        "scope_counts": {"core": 2, "prereq": 0, "excluded": 0},
        "excluded_ratio": 0.0, "exam_scope": "core", "status": "core",
        "is_out_of_scope": False, "kp_ids": ["kp-calc-limits-01"],
        "kp_count": 1, "sections": [sec1, sec2, sec3], "review_pool": review,
        "practice_count_total": 5, "exam_count_total": 1,
    }
    sec4 = {
        "section_id": "ch02-s01", "chapter_id": "ch02", "number": "§1",
        "number_int": 1, "starred": True, "raw_section": "*§1",
        "title": "酉空间", "display_title": "*§1 酉空间",
        "printed_page_start": 19, "printed_page_end": 22,
        "physical_page_start": 28, "physical_page_end": 31,
        "kp_ids": [], "scope_counts": {"core": 0, "prereq": 0, "excluded": 1},
        "exam_scope": "excluded", "status": "excluded",
        "practice_items": [], "practice_count": 0, "answer_count": 0,
        "practice_source_counts": {}, "exam_items": [], "exam_count": 0,
        "exam_core_count": 0, "past_exam_refs": [], "past_exam_ref_count": 0,
    }
    ch2 = {
        "chapter_id": "ch02", "number": 2, "chapter_key": "第二章",
        "title": "范围外", "display_title": "第二章 范围外",
        "printed_page_start": 19, "printed_page_end": 22,
        "physical_page_start": 28, "physical_page_end": 31,
        "scope_counts": {"core": 0, "prereq": 0, "excluded": 19},
        "excluded_ratio": 0.95, "exam_scope": "out_of_scope",
        "status": "out_of_scope", "is_out_of_scope": True,
        "kp_ids": [], "kp_count": 0, "sections": [sec4],
        "review_pool": _empty_bucket("ch02-review", "ch02"),
        "practice_count_total": 0, "exam_count_total": 0,
    }
    cross = _empty_bucket()
    cross.update({
        "section_id": "cross_chapter", "title": "跨章综合",
        "display_title": "跨章综合",
        "practice_items": [_practice_item("ma1-1", "ext", False, "hard",
                                          book_id="math-analysis-1")],
        "practice_count": 1, "answer_count": 0,
        "practice_source_counts": {"ext": 1},
    })
    loc = {
        "np-1": {"kind": "section", "chapter_id": "ch01", "section_id": "ch01-s01"},
        "np-2": {"kind": "section", "chapter_id": "ch01", "section_id": "ch01-s01"},
        "np-3": {"kind": "section", "chapter_id": "ch01", "section_id": "ch01-s01"},
        "b1-1": {"kind": "section", "chapter_id": "ch01", "section_id": "ch01-s01"},
        "b1-2": {"kind": "section", "chapter_id": "ch01", "section_id": "ch01-s03"},
        "q-0001": {"kind": "section", "chapter_id": "ch01", "section_id": "ch01-s01"},
        "np-4": {"kind": "chapter_review", "chapter_id": "ch01"},
        "ma1-1": {"kind": "cross"},
    }
    return {
        "schema_version": "1.0", "course_slug": "calculus-1",
        "course_id": "demo",
        "generated_at": "2026-12-28T10:00:00+08:00",
        "textbook": {"title": "Demo Book", "pdf_file": "demo.pdf",
                     "total_pages": 100, "page_offset": 9,
                     "offset_formula": "printed = physical + (9)",
                     "offset_verified": True, "offset_mismatches": [],
                     "toc_source": "override_table", "pdf_toc_entries": 0,
                     "pdf_toc_sections_verified": 0},
        "notes_hint": "含 11-29 前真题，12 月新增见各章",
        "chapters": [ch1, ch2],
        "cross_chapter": cross,
        "exam_papers": [{
            "paper_id": "2025fa-fin", "title": "2025 秋期末",
            "problem_ids": ["q-0001"], "count": 1, "core_count": 1,
            "prereq_count": 0, "excluded_count": 0,
            "available_core_count": 1,
            "available_core_problem_ids": ["q-0001"],
        }],
        "out_of_scope_chapters": [{
            "chapter_id": "ch02", "display_title": "第二章 范围外",
            "excluded_ratio": 0.95, "reason": "90% excluded"}],
        "default_chapter_id": "ch01",
        "problem_locations": loc,
        "brick_locations": {
            "2026-09-07_limits#b001": {
                "kind": "section", "chapter_id": "ch01",
                "section_id": "ch01-s01"},
        },
        "stats": {"chapters": 2, "sections": 4},
    }


class TextbookTreeBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.workspace = Workspace.open(self.wb)
        self.slug = "calculus-1"
        self.paths = self.workspace.paths(self.slug)
        km = load_json(self.paths["kp_sources"])
        kps = km["by_kp_id"]
        first = next(iter(kps.values()))
        first["exam_scope"] = "core"
        first["ext_problems"] = [
            _ext_row("b1-1", "advanced-math-b1", "极限与连续", 4),
            _ext_row("b1-2", "advanced-math-b1", "极限与连续", 4),
            _ext_row("ma1-1", "math-analysis-1", "极限与连续", 2),
            _ext_row("skip-1", "advanced-math-b1", "极限与连续", 4),
        ]
        for kp in list(kps.values())[1:]:
            kp["exam_scope"] = "excluded"
            kp["ext_problems"] = [
                _ext_row("skip-1", "advanced-math-b1", "极限与连续", 4)]
        save_json(self.paths["kp_sources"], km)
        bank = load_json(self.paths["question_bank"])
        scopes = {"q-0001": "core", "q-0002": "prereq", "q-0003": "excluded"}
        for question in bank["questions"]:
            if question["question_id"] in scopes:
                question["exam_scope"] = scopes[question["question_id"]]
        save_json(self.paths["question_bank"], bank)
        save_json(self.paths["knowledge_map_dir"] / "note_problems.json", {
            "schema_version": "1.0", "course_slug": self.slug,
            "problems": [
                _note_row("np-1", "note_example", "例题 1", "**解**：取 δ=ε/3。"),
                _note_row("np-2", "note_selftest", "Q1：量词", "ε 在前。", 1),
                _note_row("np-3", "note_example", "例题 2（无解答）", ""),
                _note_row("np-4", "note_example", "综合例题", "**解**：略。"),
            ],
            "pending_review": [], "stats": {},
        })
        self.tree_path = self.paths["knowledge_map_dir"] / "textbook_tree.json"
        save_json(self.tree_path, sample_tree())

    def start(self, **kwargs):
        return drill.start_session(self.workspace, self.slug, **kwargs)


class TreeViewTests(TextbookTreeBase):
    def test_tree_view_counts_scope_and_continue(self):
        data = drill.tree_view(self.workspace, self.slug)
        self.assertTrue(data["has_tree"])
        self.assertEqual(data["textbook"]["page_offset"], 9)
        self.assertEqual(data["notes_hint"], "含 11-29 前真题，12 月新增见各章")
        self.assertEqual(data["default_chapter_id"], "ch01")
        self.assertEqual(data["chapters"][0]["status"], "core")
        self.assertTrue(data["chapters"][0]["default_open"])
        self.assertTrue(data["chapters"][1]["is_out_of_scope"])
        self.assertEqual(data["chapters"][1]["exam_scope"], "out_of_scope")
        sec1 = data["chapters"][0]["sections"][0]
        self.assertEqual(sec1["practice_total"], 4)
        self.assertEqual(sec1["answer_total"], 2)
        self.assertEqual(sec1["printed_page_start"], 1)
        self.assertEqual(sec1["printed_page_end"], 10)
        self.assertTrue(sec1["recommended"])
        sec2 = data["chapters"][0]["sections"][1]
        self.assertFalse(sec2["recommended"])
        self.assertEqual(sec2["exam_scope"], "out_of_scope")
        self.assertEqual(data["exam_papers"][0]["available_core_count"], 1)
        self.assertIsNone(data["continue"])
        self.assertEqual(data["stats"]["practiced"], 0)
        self.assertEqual(data["stats"]["wrong_open"], 0)
        self.assertIn("date", data["exam"])

    def test_unified_stats_distinguish_wrong_and_review_kps(self):
        mastery = load_json(self.paths["mastery"])
        mastery["bricks"] = {}
        save_json(self.paths["mastery"], mastery)
        self.start(mode="textbook_pass", section_id="ch01-s01", count=2,
                   force=True)
        first_id = drill.get_session(self.workspace, self.slug)["session"]["queue"][0]["problem_id"]
        drill.grade(self.workspace, self.slug, rating="red", write=False)
        data = drill.tree_view(self.workspace, self.slug)
        stats = data["stats"]
        self.assertEqual(stats["practiced"], 1)
        self.assertEqual(stats["wrong_open"], 1)
        self.assertEqual(stats["wrong_practice_only"], 1)
        self.assertEqual(stats["review_kps_total"], 0)
        self.assertEqual(data["chapters"][0]["sections"][0]["wrong_open"], 1)
        self.assertEqual(data["chapters"][0]["sections"][0]["done"], 1)
        # 顶部胶囊与首页共用同一口径
        sprint = views.sprint_view(self.workspace)
        course = next(c for c in sprint["courses"] if c["slug"] == self.slug)
        self.assertEqual(course["drill_stats"]["wrong_open"], 1)
        self.assertEqual(course["drill_stats"]["review_kps_total"], 0)
        # 回写知识砖后待复盘知识点 +1，错题仍为 1
        schedule_review(self.paths["mastery"],
                        "2026-09-07_limits#b001", "hard",
                        course_id=self.slug)
        data2 = drill.tree_view(self.workspace, self.slug)
        self.assertEqual(data2["stats"]["wrong_open"], 1)
        self.assertEqual(data2["stats"]["review_kps_total"], 1)
        sec1 = data2["chapters"][0]["sections"][0]
        self.assertEqual(sec1["mastery"]["yellow"], 1)
        self.assertEqual(first_id, "np-1")

    def test_old_session_compat_continue_label(self):
        old = {
            "schema_version": "2.0", "course_slug": self.slug,
            "mode": "gradient", "bucket": "极限与连续", "seed": 1,
            "created_at": "2026-12-27T15:33:08+08:00",
            "updated_at": "2026-12-27T15:33:08+08:00", "pos": 0,
            "queue": [{
                "problem_id": "b1-1", "source": "ext",
                "book_id": "advanced-math-b1", "buckets": ["极限与连续"],
                "latex": "$x$", "hints": ["h"], "kps": [], "tier": "easy",
            }],
            "results": {}, "warnings": [], "mastery_backed_up": False,
        }

        def mut(course):
            course["session"] = old

        store.update_state(self.workspace, self.slug, mut)
        view = drill.get_session(self.workspace, self.slug)
        self.assertEqual(view["session"]["queue"][0]["problem_id"], "b1-1")
        data = drill.tree_view(self.workspace, self.slug)
        self.assertIsNotNone(data["continue"])
        self.assertIn("§1 函数与极限", data["continue"]["label"])
        self.assertEqual(data["continue"]["pos"], 1)
        self.assertEqual(data["continue"]["total"], 1)
        self.assertEqual(data["continue"]["stage"], "other")

    def test_no_tree_fallback_and_starts_rejected(self):
        self.tree_path.unlink()
        self.assertEqual(drill.tree_view(self.workspace, self.slug)["has_tree"], False)
        with self.assertRaises(ValueError):
            self.start(mode="textbook_pass", section_id="ch01-s01", force=True)
        with self.assertRaises(ValueError):
            self.start(mode="exam_sprint", force=True)
        # 旧模式仍可正常组卷
        result = self.start(mode="note", count=2, seed=7, force=True)
        self.assertEqual(result["session"]["mode"], "note")


class TextbookQueueTests(TextbookTreeBase):
    def test_section_pass_prefers_answer_bearing_and_skips_ext(self):
        result = self.start(mode="textbook_pass", section_id="ch01-s01",
                            count=6, force=True)
        session = result["session"]
        ids = [row["problem_id"] for row in session["queue"]]
        self.assertEqual(session["mode"], "textbook_pass")
        self.assertEqual(session["stage"], "stage1")
        self.assertEqual(session["textbook"]["section_id"], "ch01-s01")
        self.assertIn("函数与极限", session["bucket"])
        self.assertEqual(set(ids), {"np-1", "np-2"})
        self.assertNotIn("b1-1", ids)
        self.assertNotIn("np-3", ids)
        self.assertTrue(all(row.get("has_answer") or row.get("answer_md")
                            for row in session["queue"]))
        self.assertTrue(all(row.get("candidates") is not None
                            for row in session["queue"]))

    def test_chapter_pass_includes_sections_and_review_pool(self):
        result = self.start(mode="textbook_pass", chapter_id="ch01",
                            count=8, force=True)
        ids = [row["problem_id"] for row in result["session"]["queue"]]
        self.assertIn("np-1", ids)
        self.assertIn("np-2", ids)
        self.assertIn("np-4", ids)
        self.assertNotIn("b1-1", ids)
        self.assertEqual(result["session"]["textbook"]["chapter_id"], "ch01")
        self.assertEqual(result["session"]["textbook"]["section_id"], "")

    def test_ext_only_section_falls_back_with_warning(self):
        result = self.start(mode="textbook_pass", section_id="ch01-s03",
                            count=3, force=True)
        ids = [row["problem_id"] for row in result["session"]["queue"]]
        self.assertEqual(ids, ["b1-2"])
        self.assertTrue(any("兜底" in w for w in result["session"]["warnings"]))

    def test_out_of_scope_and_unknown_ids_rejected(self):
        with self.assertRaises(ValueError):
            self.start(mode="textbook_pass", section_id="ch02-s01", force=True)
        with self.assertRaises(ValueError):
            self.start(mode="textbook_pass", chapter_id="ch02", force=True)
        with self.assertRaises(ValueError):
            self.start(mode="textbook_pass", section_id="ch01-s02", force=True)
        with self.assertRaises(ValueError):
            self.start(mode="textbook_pass", section_id="nope", force=True)
        with self.assertRaises(ValueError):
            self.start(mode="textbook_pass", force=True)

    def test_exam_sprint_paper_chapter_and_global(self):
        paper = self.start(mode="exam_sprint", paper_id="2025fa-fin",
                           count=5, force=True)
        self.assertEqual(paper["session"]["mode"], "exam_sprint")
        self.assertEqual(paper["session"]["stage"], "stage2")
        self.assertEqual([r["problem_id"] for r in paper["session"]["queue"]],
                         ["q-0001"])
        self.assertEqual(paper["session"]["exam"]["paper_id"], "2025fa-fin")
        chapter = self.start(mode="exam_sprint", chapter_id="ch01",
                             count=5, force=True)
        self.assertEqual([r["problem_id"] for r in chapter["session"]["queue"]],
                         ["q-0001"])
        global_run = self.start(mode="exam_sprint", count=5, force=True)
        global_ids = [r["problem_id"] for r in global_run["session"]["queue"]]
        self.assertEqual(global_ids[0], "q-0001")
        self.assertIn("ma1-1", global_ids)
        with self.assertRaises(ValueError):
            self.start(mode="exam_sprint", paper_id="bogus", force=True)
        with self.assertRaises(ValueError):
            self.start(mode="exam_sprint", chapter_id="ch02", force=True)


class TextbookRouteAndFrontendTests(TextbookTreeBase):
    def test_route_and_manifest(self):
        data = routes.get_drill_tree(self.workspace, None, {"course": [self.slug]})
        self.assertTrue(data["ok"])
        self.assertTrue(data["has_tree"])
        with self.assertRaises(ValueError):
            routes.get_drill_tree(self.workspace, None, {"course": [""]})
        manifest = load_json(ROOT / "registry" / "bundles" / "study_pack"
                             / "plugin.json")
        self.assertEqual(manifest["version"], "2.2.0")
        self.assertTrue(any(h.get("path") == "/api/drill/tree"
                            and h.get("handler") == "get_drill_tree"
                            for h in manifest["api_handlers"]))
        self.assertIn("textbook_pass", drill.MODES)
        self.assertIn("exam_sprint", drill.MODES)

    def test_frontend_home_contract_no_noise(self):
        base = ROOT / "registry" / "bundles" / "study_pack" / "web"
        recall = (base / "recall.js").read_text(encoding="utf-8")
        drill_ui = (base / "drill_ui.js").read_text(encoding="utf-8")
        for token in ("sp-written-focus", "renderWrittenHome", "loadHome",
                      "mountLibraryArea", "返回全部课程"):
            self.assertIn(token, recall if token == "sp-written-focus" else recall + drill_ui)
        for token in (
                "renderWrittenHome", "sp-stage-tabs", "按教材过一遍",
                "刷真题 & 错题", "继续练习 →", "data-start-section",
                "data-start-chapter", "data-home-stage", "data-exam-paper",
                "data-exam-sprint-all", "data-mixed-start", "data-drill-weakbook",
                "sp-tools-row", "搜知识库", "精简 CheatSheet", "讲义 / 合订本",
                "考点覆盖度", "范围外 / 略讲", "本章综合 / 待归节",
                "待复盘知识点", "本轮错题", "仅记练习", "data-open-library-search",
                "sp-out-scope"):
            self.assertIn(token, drill_ui, token)
        # 新首页渲染片段不得含工程代号/流程箭头/挫败大数字
        start = drill_ui.index("function homeHeaderHtml")
        end = drill_ui.index("function bindWrittenHome")
        home_js = drill_ui[start:end]
        for banned in ("P1", "P2", "P3", "P4", "以题驱动", "卡壳开提示",
                       "未评", "题源筛选", "复习队列", "笔试主线"):
            self.assertNotIn(banned, home_js, banned)
        self.assertNotIn("做题检漏 · 以题驱动", drill_ui)
        self.assertNotIn("未评 2693", drill_ui)


if __name__ == "__main__":
    unittest.main()
