# -*- coding: utf-8 -*-
"""统一题驱动刷题引擎（P1/P2/P3/P4）回归测试。

覆盖：4 级题源装载与过滤、线代按章归桶、笔记旁挂归一化、真题 scope 过滤、
组卷（梯度兼容 / 笔记 / 真题 / 综合 v2 / 错题本）、跨轮薄弱错题本销账、
掌握度回写（schedule_review）、知识点回查抽屉、覆盖度体检、AI 变式
（prompt 降级 / JSON 导入 / 挂载复测 / 防套娃）、旧会话向后兼容与路由接线。
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from plugins.study_pack import drill, routes  # noqa: E402


def _ext_row(pid, book, bucket, hint_count, **extra):
    row = {
        "problem_id": pid, "book_id": book, "bucket": bucket,
        "latex": f"${pid}$",
        "hints": [{"step": i + 1, "hint": f"提示{i + 1}"}
                  for i in range(hint_count)],
    }
    row.update(extra)
    return row


def _note_row(pid, source_type, title, stem, answer, **extra):
    row = {
        "id": pid, "course_id": "calculus-1", "kp_ids": [], "kp_names": [],
        "bucket": "第一讲 极限", "source_type": source_type, "difficulty": 2,
        "title": title, "stem_md": stem, "stem_latex": "",
        "hints": ["先想定义"], "answer_md": answer, "pitfall_md": "量词顺序易错",
        "note_anchor": {"lecture_date": "2026-09-07", "brick_id": "",
                        "video_ts": "00:12:30", "source_file": "demo.md",
                        "lecture_stem": "2026-09-07_limits", "section": "§1"},
        "ai_meta": None,
    }
    row.update(extra)
    return row


VARIANT_PROTOCOL_OK = """<<<STEM>>>
求 $$\\lim_{x\\to 0}\\frac{\\sin x}{x}$$ 的值（$x\\ne 0$）。
<<<HINTS>>>
- 用重要极限
- 注意定义域前提
<<<SOLUTION>>>
由 $x\\ne 0$ 时
$$
\\begin{aligned}
\\lim_{x\\to 0}\\frac{\\sin x}{x} &= 1
\\end{aligned}
$$
所以结论为
$$
\\boxed{1}
$$
<<<SELF_CHECK>>>
取 $x=0.1$ 时 $\\frac{\\sin 0.1}{0.1}\\approx 0.998$，符号与边界一致。
<<<META_JSON>>>
{"title":"变式：重要极限","difficulty":1,"kp_names":["重要极限"],"change_summary":"换函数","answer_summary":"1"}
"""

SOLUTION_PROTOCOL_OK = """<<<SOLUTION>>>
当 $x\\ne 0$ 时，由重要极限
$$
\\begin{aligned}
\\lim_{x\\to 0}\\frac{\\sin x}{x} &= 1
\\end{aligned}
$$
故最终结论为
$$
\\boxed{1}
$$
<<<SELF_CHECK>>>
取 $x=0.1$ 验算得约 $0.998$，与结论 $1$ 一致；符号正确。
<<<META_JSON>>>
{"answer_summary":"1","preconditions":["$x\\ne 0$"]}
"""


class DrillSourcesBase(unittest.TestCase):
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
            _ext_row("ma1-1", "math-analysis-1", "极限与连续", 2),
        ]
        first["video_refs"] = [{
            "lecture": "第1讲（2026-09-07）", "video_file": "demo_lecture.mp4",
            "start_sec": 750, "timestamp": "00:12:30", "snippet": "量词顺序",
        }]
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
                _note_row("np-1", "note_example", "例题 1：ε-δ 证明",
                          "用定义证明 $\\lim_{x\\to2}(3x+1)=7$。",
                          "**证明**：取 $\\delta=\\varepsilon/3$。",
                          kp_ids=[first["kp_id"]], kp_names=[first["name"]],
                          note_anchor={"lecture_date": "2026-09-07",
                                       "brick_id": "2026-09-07_limits#b001",
                                       "video_ts": "00:12:30",
                                       "source_file": "demo.md",
                                       "lecture_stem": "2026-09-07_limits",
                                       "section": "§1"}),
                _note_row("np-2", "note_selftest", "Q1：量词顺序",
                          "ε 与 δ 的量词顺序是什么？", "ε 在前，δ 依赖 ε。",
                          difficulty=1,
                          note_anchor={"lecture_date": "2026-09-07",
                                       "brick_id": "2026-09-07_limits#b001",
                                       "video_ts": "",
                                       "source_file": "demo.md",
                                       "lecture_stem": "2026-09-07_limits",
                                       "section": "§1"}),
            ],
            "pending_review": [], "stats": {},
        })

    def start(self, **kwargs):
        return drill.start_session(self.workspace, self.slug, **kwargs)


class SourceLoadingTests(DrillSourcesBase):
    def test_ext_excluded_and_oj_skip(self):
        problems = drill.load_problems(self.paths["kp_sources"])
        self.assertEqual(set(problems), {"b1-1", "ma1-1"})
        self.assertEqual(problems["b1-1"]["tier"], "easy")
        self.assertEqual(problems["ma1-1"]["tier"], "hard")

    def test_chapter_title_bucket_fallback(self):
        km = {"by_kp_id": {"kp1": {
            "kp_id": "kp1", "name": "矩阵相似", "exam_scope": "core",
            "compendium": {"lecture_date": "2026-11-02"},
            "ext_problems": [{
                "problem_id": "5-2-1", "chapter_title": "第五章 矩阵的相抵与相似",
                "latex": "$A$", "hints": [{"step": 1, "hint": "h"}] * 5,
            }],
        }}}
        path = self.paths["knowledge_map_dir"] / "linear_km.json"
        save_json(path, km)
        problems = drill.load_problems(path)
        row = problems["5-2-1"]
        self.assertEqual(row["buckets"], ["第五章 矩阵的相抵与相似"])
        self.assertEqual(row["tier"], "easy")
        self.assertEqual(drill._chapter_sort_key("第五章 矩阵的相抵与相似")[0:2],
                         (0, 5))

    def test_note_problems_normalization(self):
        note = drill.load_note_problems(self.paths["knowledge_map_dir"])
        self.assertEqual(set(note), {"np-1", "np-2"})
        self.assertEqual(note["np-1"]["source"], "note")
        self.assertEqual(note["np-1"]["brick_ids"], ["2026-09-07_limits#b001"])
        self.assertEqual(note["np-2"]["source"], "selftest")
        self.assertEqual(note["np-2"]["tier"], "easy")
        self.assertEqual(note["np-1"]["kps"][0]["lecture_date"], "2026-09-07")

    def test_bank_scope_filter(self):
        core = drill.load_bank_core(self.paths["question_bank"])
        self.assertEqual([row["problem_id"] for row in core], ["q-0001"])
        rows = drill.load_bank_rows(self.paths["question_bank"])
        self.assertEqual([row["problem_id"] for row in rows], ["q-0001"])
        self.assertEqual(rows[0]["tier"], "exam")

    def test_filter_pool(self):
        pools = drill.load_sources(self.workspace, self.slug)
        merged = pools["merged"]
        self.assertEqual(set(drill.filter_pool(merged, "exam")), {"q-0001"})
        self.assertEqual(set(drill.filter_pool(merged, "note")), {"np-1", "np-2"})
        self.assertEqual(set(drill.filter_pool(merged, "external")),
                         {"b1-1", "ma1-1"})
        self.assertNotIn("q-0001", drill.filter_pool(merged, "external"))
        with self.assertRaises(ValueError):
            drill.filter_pool(merged, "bogus")

    def test_bucket_catalog(self):
        pools = drill.load_sources(self.workspace, self.slug)
        catalog = drill.bucket_catalog(pools)
        self.assertEqual(catalog[0], "极限与连续")
        linear_pools = {"ext": {
            "a": {"book_id": "", "buckets": ["第五章 矩阵的相抵与相似"]},
            "b": {"book_id": "", "buckets": ["第二章 行列式"]},
        }, "oj": {}, "note": {
            "n": {"source": "note", "buckets": ["1.1 小节标题"]},
        }}
        self.assertEqual(drill.bucket_catalog(linear_pools),
                         ["第二章 行列式", "第五章 矩阵的相抵与相似"])
        note_only = {"ext": {}, "oj": {}, "note": {
            "n": {"source": "selftest", "buckets": ["第01讲 国防动员"]}}}
        self.assertEqual(drill.bucket_catalog(note_only), ["第01讲 国防动员"])

    def test_oj_gating(self):
        self.assertEqual(drill.load_oj_problems(self.workspace, self.slug), {})
        km = load_json(self.paths["kp_sources"])
        first = next(iter(km["by_kp_id"].values()))
        first["ext_problems"].append({
            "source": "oj", "problem_id": "oj-1", "algorithm_bucket": "模拟",
            "title": "签到题", "latex": "输出 hello",
            "hints": [{"step": 1, "hint": "直接输出"}],
        })
        save_json(self.paths["kp_sources"], km)
        save_json(self.paths["knowledge_map_dir"] / "oj_pool.json",
                  {"oj_pool": []})
        oj = drill.load_oj_problems(self.workspace, self.slug)
        self.assertIn("oj-1", oj)
        self.assertEqual(oj["oj-1"]["source"], "oj")
        ext_rows = drill.load_problems(self.paths["kp_sources"])
        self.assertNotIn("oj-1", ext_rows)

    def test_oj_link_sidecar_enrichment(self):
        km = load_json(self.paths["kp_sources"])
        first = next(iter(km["by_kp_id"].values()))
        first["ext_problems"].append({
            "source": "oj", "problem_id": "oj-9", "algorithm_bucket": "模拟",
            "title": "签到题", "latex": "输出 hello",
            "hints": [{"step": 1, "hint": "直接输出"}],
        })
        save_json(self.paths["kp_sources"], km)
        save_json(self.paths["knowledge_map_dir"] / "oj_pool.json", {"oj_pool": []})
        save_json(self.paths["knowledge_map_dir"] / "oj_kp_links.json", {
            "links": [
                {"problem_id": "oj-9", "in_pool": True,
                 "kp_ids": [first["kp_id"]], "kp_names": [first["name"]]},
                {"problem_id": "oj-9", "in_pool": False,
                 "kp_ids": ["ignored-kp"], "kp_names": ["未入池"]},
            ],
        })
        oj = drill.load_oj_problems(self.workspace, self.slug)
        self.assertIn("oj-9", oj)
        kp_ids = {kp["kp_id"] for kp in oj["oj-9"]["kps"]}
        self.assertIn(first["kp_id"], kp_ids)
        self.assertNotIn("ignored-kp", kp_ids)


class QueueBuildingTests(DrillSourcesBase):
    def test_gradient_backward_compat(self):
        problems = drill.load_problems(self.paths["kp_sources"])
        queue, warnings = drill.build_gradient_queue(
            problems, "极限与连续", 1, 1, 42, set())
        self.assertTrue(queue)
        self.assertEqual(queue[0]["tier"], "screen")
        self.assertIsInstance(warnings, list)

    def test_note_session(self):
        result = self.start(mode="note", count=2, seed=7, force=True)
        session = result["session"]
        self.assertEqual(session["mode"], "note")
        self.assertEqual({row["source"] for row in session["queue"]},
                         {"note", "selftest"})
        self.assertTrue(all(row.get("candidates") is not None
                            for row in session["queue"]))

    def test_exam_session(self):
        result = self.start(mode="exam", count=3, seed=7, force=True)
        queue = result["session"]["queue"]
        self.assertEqual([row["problem_id"] for row in queue], ["q-0001"])
        self.assertTrue(result["session"]["warnings"])

    def test_mixed_v2_priority(self):
        pools = drill.load_sources(self.workspace, self.slug)
        queue, _warnings = drill.build_mixed_queue_v2(pools, 4, 7, set())
        sources = [row["source"] for row in queue]
        self.assertIn("bank", sources)
        self.assertIn("note", sources + ["selftest"])

    def test_wrong_queue_and_resolve(self):
        self.start(mode="note", count=2, seed=7, force=True)
        first = drill.get_session(self.workspace, self.slug)["session"]["queue"][0]
        drill.grade(self.workspace, self.slug, rating="red", write=False)
        weak = drill.weak_view(self.workspace, self.slug)
        self.assertEqual(weak["active"], 1)
        self.assertEqual(weak["entries"][0]["problem_id"], first["problem_id"])
        result = self.start(mode="wrong", count=4, seed=7, force=True)
        self.assertIn(first["problem_id"],
                      [row["problem_id"] for row in result["session"]["queue"]])
        drill.grade(self.workspace, self.slug, rating="green", write=False)
        weak = drill.weak_view(self.workspace, self.slug)
        self.assertEqual(weak["active"], 0)
        self.assertEqual(weak["resolved"], 1)

    def test_grade_writes_mastery_and_backup(self):
        self.start(mode="note", count=1, seed=7, force=True)
        session = drill.get_session(self.workspace, self.slug)["session"]
        candidates = session["queue"][0]["candidates"]
        self.assertTrue(candidates)
        result = drill.grade(self.workspace, self.slug, rating="yellow",
                             brick_id=candidates[0]["brick_id"], write=True)
        self.assertEqual(result["mastery_record"]["status"], "yellow")
        mastery = load_json(self.paths["mastery"])
        self.assertIn(candidates[0]["brick_id"], mastery["bricks"])
        backups = list((self.wb / "plugin_data" / "study_pack" / "backups")
                       .glob("mastery_calculus-1_*_pre_drill.json"))
        self.assertTrue(backups)

    def test_old_session_compat(self):
        old = {"schema_version": "1.0", "course_slug": self.slug,
               "mode": "gradient", "bucket": "极限与连续", "seed": 1,
               "created_at": "2026-12-27T15:33:08+08:00",
               "updated_at": "2026-12-27T15:33:08+08:00",
               "pos": 0, "queue": [{
                   "problem_id": "b1-1", "source": "ext",
                   "book_id": "advanced-math-b1", "buckets": ["极限与连续"],
                   "latex": "$x$", "hints": ["h"], "kps": [], "tier": "easy",
               }], "results": {}, "warnings": [], "mastery_backed_up": False}
        state_file = self.wb / "plugin_data" / "study_pack" / "drill_state.json"
        state_file.parent.mkdir(parents=True, exist_ok=True)
        save_json(state_file,
                  {"schema_version": "1.0", "updated_at": "",
                   "courses": {self.slug: {"history": [], "session": old}}})
        result = drill.get_session(self.workspace, self.slug)
        self.assertEqual(result["session"]["queue"][0]["problem_id"], "b1-1")
        self.assertFalse(result["finished"])
        with self.assertRaises(ValueError):
            self.start(mode="note", count=1)
        forced = self.start(mode="note", count=1, force=True)
        self.assertEqual(forced["session"]["mode"], "note")


class KnowledgeAndCoverageTests(DrillSourcesBase):
    def test_kp_view_full_body(self):
        self.start(mode="note", count=2, seed=7, force=True)
        data = drill.kp_view(self.workspace, self.slug, "np-1")
        self.assertTrue(data["bricks"])
        self.assertTrue(any(brick["body_md"] for brick in data["bricks"]))
        self.assertEqual(data["lecture"]["date"], "2026-09-07")
        self.assertEqual(data["lecture"]["video_ts"], "00:12:30")
        self.assertTrue(data["video_refs"])
        self.assertEqual(data["video_refs"][0]["start_sec"], 750)
        self.assertIn("query", data["search"])

    def test_coverage_sidecar_and_fallback(self):
        report = {"totals": {"core_kp": 1, "p1": 2, "p2": 1, "p3": 2,
                             "zero": 0, "thin": 1},
                  "zero_kps": [], "thin_kps": [{"kp_id": "k", "name": "n",
                                                "total": 2}],
                  "thin_buckets": [], "lecture_coverage": [],
                  "bank_questions": 1, "bank_scopes": {"core": 1},
                  "note_problems": 2, "note_pending": 0,
                  "kp_index_empty": False, "generated_at": "2026-12-27"}
        save_json(self.paths["knowledge_map_dir"] / "coverage_report.json",
                  report)
        data = drill.coverage_view(self.workspace, self.slug)
        self.assertTrue(data["sidecar"])
        self.assertEqual(data["totals"]["p1"], 2)
        (self.paths["knowledge_map_dir"] / "coverage_report.json").unlink()
        data = drill.coverage_view(self.workspace, self.slug)
        self.assertFalse(data["sidecar"])
        self.assertEqual(data["totals"]["core_kp"], 1)
        self.assertEqual(data["totals"]["p3"], 2)

    def test_buckets_view_totals(self):
        data = drill.buckets_view(self.workspace, self.slug)
        totals = data["totals"]
        self.assertEqual(totals["p1"], 1)
        self.assertEqual(totals["p2"], 2)
        self.assertEqual(totals["p3_ext"], 2)
        self.assertEqual(totals["bank_core"], 1)
        self.assertTrue(data["note_buckets"])
        self.assertIn("all", data["source_filters"])


class VariantTests(DrillSourcesBase):
    def test_prompt_mode_and_llm_disabled_fallback(self):
        self.start(mode="note", count=1, seed=7, force=True)
        result = drill.generate_variant(self.workspace, self.slug, mode="prompt")
        self.assertEqual(result["mode"], "prompt")
        self.assertIn("同构变式", result["prompt"])
        auto = drill.generate_variant(self.workspace, self.slug, mode="auto")
        self.assertEqual(auto["mode"], "prompt")
        self.assertIn("未启用", auto["reason"])

    def test_import_variant_links_and_inserts(self):
        self.start(mode="note", count=2, seed=7, force=True)
        session = drill.get_session(self.workspace, self.slug)["session"]
        origin = session["queue"][0]
        drill.grade(self.workspace, self.slug, rating="red", write=False)
        payload = {"title": "变式：ε-δ 证明", "stem_md": "证明 $\\lim_{x\\to1}(2x+1)=3$。",
                   "hints": ["取 δ=ε/2"], "answer_md": "**证明**：略。",
                   "difficulty": 2, "kp_names": ["ε-δ 定义"],
                   "change_summary": "换了函数与趋近点"}
        result = drill.import_variant(
            self.workspace, self.slug,
            origin_problem_id=origin["problem_id"], problem=payload)
        self.assertEqual(result["mode"], "imported")
        row = result["problem"]
        self.assertEqual(row["source"], "ai_generated")
        self.assertIn("需核验", row["ai_meta"]["notice"])
        self.assertTrue(row["ai_meta"]["imported"])
        queue = result["session"]["queue"]
        ids = [item["problem_id"] for item in queue]
        self.assertIn(row["problem_id"], ids)
        self.assertGreater(ids.index(row["problem_id"]),
                           ids.index(origin["problem_id"]))
        weak = drill.weak_view(self.workspace, self.slug)
        entry = next(e for e in weak["entries"]
                     if e["problem_id"] == origin["problem_id"])
        self.assertEqual(entry["variants"][0]["problem_id"], row["problem_id"])
        with self.assertRaises(ValueError):
            drill.generate_variant(self.workspace, self.slug,
                                   problem_id=row["problem_id"], mode="prompt")

    def test_variant_json_parse_tolerates_fences(self):
        reply = '```json\n{"stem_md":"题干 $x$","hints":["h"],"answer_md":"a"}\n```'
        data = drill._parse_variant_json(reply)
        self.assertEqual(data["stem_md"], "题干 $x$")
        with self.assertRaises(ValueError):
            drill._parse_variant_json("没有 JSON")

    def test_parse_dirty_json_latex_samples(self):
        samples = [
            # 代码围栏 + 前后解释文字
            '好的，这是变式题：\n```json\n{"stem_md":"求 $\\\\int_0^1 x\\\\,dx$","answer_md":"$\\\\frac12$"}\n```\n希望有帮助。',
            # 单反斜杠 LaTeX（非法 JSON 转义 \i \a \f 等）
            '{"stem_md":"计算 $\\int_0^1 \\alpha x\\,dx$","answer_md":"$\\frac{\\alpha}{2}$","hints":["用 \\frac 公式"]}',
            # \nabla / \nu / \text / \begin 等以合法转义字母开头的 LaTeX 命令
            '{"stem_md":"设 $\\nabla f=0$，$\\nu$ 为单位向量，$\\text{验证}$","answer_md":"\\begin{pmatrix}1\\\\0\\end{pmatrix}"}',
            # 尾逗号
            '{"stem_md":"求 $\\sqrt{2}$ 的近似值，","answer_md":"1.414","hints":["夹逼",],}',
            # 无围栏纯 JSON 含 \sum \lim
            '{"stem_md":"求 $\\sum_{k=1}^n k$ 与 $\\lim_{n\\to\\infty}\\frac1n$","answer_md":"$\\frac{n(n+1)}2$；0"}',
        ]
        for reply in samples:
            data = drill._parse_variant_json(reply)
            self.assertTrue(data.get("stem_md"), reply[:40])
        # 校验 LaTeX 反斜杠被正确保留（解析后含 \int / \frac / \nabla）
        d = drill._parse_variant_json(samples[1])
        self.assertIn("\\int", d["stem_md"])
        self.assertIn("\\alpha", d["stem_md"])
        self.assertIn("\\frac", d["answer_md"])
        d2 = drill._parse_variant_json(samples[2])
        self.assertIn("\\nabla", d2["stem_md"])
        self.assertIn("\\nu", d2["stem_md"])
        self.assertIn("\\text", d2["stem_md"])

    def test_repair_preserves_valid_json_escapes(self):
        raw = '{"stem_md":"第一行\\n第二行\\t制表符 \\u0041 与 \\"引号\\"","answer_md":"ok"}'
        data = drill._parse_variant_json(raw)
        self.assertIn("\n", data["stem_md"])
        self.assertIn("\t", data["stem_md"])
        self.assertIn("A", data["stem_md"])
        self.assertIn('"引号"', data["stem_md"])

    def test_generate_variant_protocol_success(self):
        from unittest import mock
        self.start(mode="note", count=1, seed=7, force=True)

        class FakeClient:
            mode = "cli"

            def __init__(self):
                self.calls = 0

            def complete(self, prompt, *, system=""):
                self.calls += 1
                self.assert_system = system
                return VARIANT_PROTOCOL_OK

        fake = FakeClient()
        with mock.patch("src.common.llm.client_for", return_value=fake):
            result = drill.generate_variant(self.workspace, self.slug, mode="auto")
        self.assertEqual(result["mode"], "generated")
        self.assertEqual(fake.calls, 1)
        row = result["problem"]
        self.assertIn("\\frac", row["stem_md"])
        self.assertIn("\\begin{aligned}", row["answer_md"])
        self.assertIn("\\boxed", row["answer_md"])
        self.assertIn("0.998", row["self_check"])
        self.assertEqual(row["answer_summary"], "1")
        self.assertEqual(row["protocol_version"], drill.PROTOCOL_VERSION)
        self.assertEqual(result["placement"], "session")
        self.assertIn("需核验", row["ai_meta"]["notice"])
        self.assertIn("<<<SELF_CHECK>>>", drill._variant_prompt({"stem_md": "x"}))
        self.assertIn("\\frac", drill._variant_prompt({"stem_md": "x"}))

    def test_generate_variant_invalid_reply_no_retry_degrades_to_prompt(self):
        from unittest import mock
        self.start(mode="note", count=1, seed=7, force=True)

        class GarbageClient:
            mode = "cli"

            def __init__(self):
                self.calls = 0

            def complete(self, prompt, *, system=""):
                self.calls += 1
                return "完全不是分段协议的自然语言回答"

        fake = GarbageClient()
        with mock.patch("src.common.llm.client_for", return_value=fake):
            result = drill.generate_variant(self.workspace, self.slug, mode="auto")
        self.assertEqual(result["mode"], "prompt")
        self.assertEqual(fake.calls, 1)
        self.assertIn("校验失败", result["reason"])
        self.assertIn("<<<SOLUTION>>>", result["prompt"])
        state = load_json(self.wb / "plugin_data" / "study_pack" / "drill_state.json")
        self.assertFalse((state.get("courses", {}).get(self.slug, {})
                          .get("ai_problems") or {}))

    def test_generate_variant_missing_self_check_degrades_to_prompt(self):
        from unittest import mock
        self.start(mode="note", count=1, seed=7, force=True)
        broken = VARIANT_PROTOCOL_OK.split("<<<SELF_CHECK>>>")[0] + \
            "<<<META_JSON>>>\n" + VARIANT_PROTOCOL_OK.split("<<<META_JSON>>>")[1]

        class BrokenClient:
            mode = "cli"

            def __init__(self):
                self.calls = 0

            def complete(self, prompt, *, system=""):
                self.calls += 1
                return broken

        fake = BrokenClient()
        with mock.patch("src.common.llm.client_for", return_value=fake):
            result = drill.generate_variant(self.workspace, self.slug, mode="auto")
        self.assertEqual(result["mode"], "prompt")
        self.assertEqual(fake.calls, 1)
        self.assertIn("SELF_CHECK", result["reason"])

    def test_generate_variant_no_retry_on_transport_error(self):
        from unittest import mock
        from src.common.llm import LLMError
        self.start(mode="note", count=1, seed=7, force=True)

        class FailClient:
            mode = "cli"

            def __init__(self):
                self.calls = 0

            def complete(self, prompt, *, system=""):
                self.calls += 1
                raise LLMError("CLI 桥接超时")

        fake = FailClient()
        with mock.patch("src.common.llm.client_for", return_value=fake):
            result = drill.generate_variant(self.workspace, self.slug, mode="auto")
        self.assertEqual(result["mode"], "prompt")
        self.assertEqual(fake.calls, 1)
        self.assertIn("超时", result["reason"])

    def test_import_variant_accepts_markdown_protocol_text(self):
        self.start(mode="note", count=1, seed=7, force=True)
        session = drill.get_session(self.workspace, self.slug)["session"]
        origin = session["queue"][0]["problem_id"]
        result = routes.action_drill_variant_import(self.workspace, {
            "course": self.slug, "origin_problem_id": origin,
            "problem": VARIANT_PROTOCOL_OK})
        self.assertEqual(result["mode"], "imported")
        row = result["problem"]
        self.assertIn("\\begin{aligned}", row["answer_md"])
        self.assertIn("0.998", row["self_check"])
        self.assertTrue(row["ai_meta"]["imported"])


class RouteWiringTests(DrillSourcesBase):
    def test_get_handlers(self):
        self.start(mode="note", count=1, seed=7, force=True)
        query = {"course": [self.slug]}
        self.assertTrue(routes.get_drill_buckets(self.workspace, None, query)["ok"])
        self.assertTrue(routes.get_drill_session(self.workspace, None, query)["ok"])
        self.assertTrue(routes.get_drill_kp(self.workspace, None, query)["ok"])
        self.assertTrue(routes.get_drill_coverage(self.workspace, None, query)["ok"])
        self.assertTrue(routes.get_drill_weak(self.workspace, None, query)["ok"])
        with self.assertRaises(ValueError):
            routes.get_drill_kp(self.workspace, None, {"course": [""]})

    def test_action_start_with_sources(self):
        result = routes.action_drill_start(self.workspace, {
            "course": self.slug, "mode": "note", "count": 2,
            "sources": "note", "force": True})
        self.assertEqual(result["session"]["sources"], "note")

    def test_action_variant_import_accepts_json_string(self):
        self.start(mode="note", count=1, seed=7, force=True)
        session = drill.get_session(self.workspace, self.slug)["session"]
        origin = session["queue"][0]["problem_id"]
        result = routes.action_drill_variant_import(self.workspace, {
            "course": self.slug, "origin_problem_id": origin,
            "problem": json.dumps({"stem_md": "变式题干", "answer_md": "解"})})
        self.assertEqual(result["mode"], "imported")
        with self.assertRaises(ValueError):
            routes.action_drill_variant_import(self.workspace, {
                "course": self.slug, "origin_problem_id": origin,
                "problem": "{bad json"})


class BrickMatchingSafetyTests(DrillSourcesBase):
    def _bricks(self):
        unary = {"brick_id": "L15#b1", "title": "定理 8：复合函数连续性",
                 "kind": "theorem", "kp_hints": [],
                 "lecture_title": "极限与连续函数", "date": "2026-09-15"}
        mv1 = {"brick_id": "L24#b1", "title": "定理 3：二元初等函数的连续性",
               "kind": "theorem", "kp_hints": [],
               "lecture_title": "多元函数的极限与连续性", "date": "2026-11-24"}
        mv2 = {"brick_id": "L24#b2", "title": "例题 6：证明二元初等函数在整个平面上连续",
               "kind": "example", "kp_hints": [],
               "lecture_title": "多元函数的极限与连续性", "date": "2026-11-24"}
        generic = {"brick_id": "L15#m1", "title": "解题思路 / Proof Strategy",
                   "kind": "method", "kp_hints": ["极限", "连续"],
                   "lecture_title": "极限与连续函数", "date": "2026-09-15"}
        return unary, mv1, mv2, generic

    def test_numbering_strip_and_multivar_filter(self):
        unary, mv1, mv2, generic = self._bricks()
        by_date = {"2026-09-15": [unary, generic], "2026-11-24": [mv1, mv2]}
        problem = {
            "problem_id": "p1", "buckets": ["极限与连续"],
            "title": "利用初等函数的连续性及定理 3 求下列极限",
            "latex": "$\\lim_{x\\to+\\infty}\\cos\\frac{\\sqrt{x+1}-\\sqrt{x}}{x}$",
            "kps": [{"kp_id": "k1", "name": "二元初等函数", "lecture_date": "2026-11-24"},
                    {"kp_id": "k2", "name": "连续函数性质", "lecture_date": "2026-09-15"}],
        }
        cands = drill.brick_candidates(problem, by_date, [unary, mv1, mv2, generic])
        self.assertTrue(cands)
        self.assertEqual(cands[0]["brick_id"], "L15#b1")
        self.assertTrue(all(not c["brick_id"].startswith("L24") for c in cands))
        self.assertTrue(all("解题思路" not in c["title"] for c in cands))
        # 编号词不单独构成命中
        self.assertNotIn("定理 3", drill._strip_brick_numbering("定理 3：二元初等函数的连续性"))

    def test_multivar_problem_keeps_multivar_bricks(self):
        unary, mv1, mv2, generic = self._bricks()
        by_date = {"2026-09-15": [unary, generic], "2026-11-24": [mv1, mv2]}
        problem = {"problem_id": "p2", "buckets": ["多元函数微分学"],
                   "title": "求二元函数的偏导数", "latex": "$\\partial f/\\partial x$",
                   "kps": [{"kp_id": "k1", "name": "二元初等函数",
                            "lecture_date": "2026-11-24"}]}
        cands = drill.brick_candidates(problem, by_date, [unary, mv1, mv2, generic])
        self.assertTrue(any(c["brick_id"].startswith("L24") for c in cands))

    def test_gradient_screen_prefers_answer_bearing_p1_p2(self):
        problems = {
            "b1": {"problem_id": "b1", "source": "bank", "tier": "exam",
                   "buckets": ["极限与连续"], "answer_md": "解", "hints": []},
            "n1": {"problem_id": "n1", "source": "note", "tier": "easy",
                   "buckets": ["极限与连续"], "answer_md": "解", "hints": []},
            "e1": {"problem_id": "e1", "source": "ext", "tier": "easy",
                   "book_id": "advanced-math-b1", "buckets": ["极限与连续"],
                   "answer_md": "", "hints": ["h"], "latex": "x"},
        }
        queue, _warnings = drill.build_gradient_queue(
            problems, "极限与连续", 2, 1, 7, set())
        screen = [row for row in queue if row["tier"] == "screen"]
        self.assertEqual(len(screen), 2)
        self.assertTrue(all(row["source"] in ("bank", "note") for row in screen))
        self.assertTrue(all(row["answer_md"] for row in screen))

    def test_calculus_topic_bucket_mapping_in_sources(self):
        pools = drill.load_sources(self.workspace, self.slug)
        self.assertIn("极限与连续", pools["note"]["np-1"]["buckets"])
        bank_row = next(r for r in pools["bank"] if r["problem_id"] == "q-0001")
        self.assertIn("极限与连续", bank_row["buckets"])
        result = self.start(mode="gradient", bucket="极限与连续",
                            screen=2, per_tier=1, seed=7, force=True)
        queue = result["session"]["queue"]
        screen = [row for row in queue if row["tier"] == "screen"]
        self.assertTrue(screen)
        self.assertTrue(all(row["source"] in ("bank", "note", "exercise", "selftest")
                            and row["answer_md"] for row in screen))


class SolutionTests(DrillSourcesBase):
    def test_solution_prompt_fallback_when_llm_disabled(self):
        res = drill.generate_solution(self.workspace, self.slug,
                                      problem_id="b1-1", mode="auto")
        self.assertEqual(res["mode"], "prompt")
        self.assertIn("参考解答", res["prompt"])
        self.assertIn("需自行核验", res["notice"])
        self.assertIn("未启用", res["reason"])
        self.assertIsNone(drill.solution_view(self.workspace, self.slug, "b1-1")["solution"])

    def test_solution_generated_cached_from_protocol(self):
        from unittest import mock

        class Fake:
            mode = "cli"

            def __init__(self):
                self.calls = 0

            def complete(self, prompt, *, system=""):
                self.calls += 1
                return SOLUTION_PROTOCOL_OK

        fake = Fake()
        with mock.patch("src.common.llm.client_for", return_value=fake):
            res = drill.generate_solution(self.workspace, self.slug,
                                          problem_id="b1-1", mode="auto")
        self.assertEqual(res["mode"], "generated")
        self.assertEqual(fake.calls, 1)
        row = res["solution"]
        self.assertIn("\\frac", row["solution_md"])
        self.assertIn("\\begin{aligned}", row["solution_md"])
        self.assertIn("0.998", row["self_check"])
        self.assertEqual(row["answer_summary"], "1")
        self.assertIn("需自行核验", row["notice"])
        cached = drill.solution_view(self.workspace, self.slug, "b1-1")["solution"]
        self.assertEqual(cached["solution_md"], row["solution_md"])
        state = load_json(self.wb / "plugin_data" / "study_pack" / "drill_state.json")
        self.assertIn("b1-1", state["courses"][self.slug]["ai_solutions"])

    def test_solution_rejects_problem_with_answer(self):
        self.start(mode="note", count=1, seed=7, force=True)
        with self.assertRaises(ValueError):
            drill.generate_solution(self.workspace, self.slug,
                                    problem_id="np-1", mode="auto")

    def test_solution_invalid_output_no_retry_and_transport_no_retry(self):
        from unittest import mock
        from src.common.llm import LLMError

        class TwoShot:
            mode = "cli"

            def __init__(self):
                self.calls = 0

            def complete(self, prompt, *, system=""):
                self.calls += 1
                if self.calls == 1:
                    return "抱歉无法给出分段协议"
                return SOLUTION_PROTOCOL_OK

        fake = TwoShot()
        with mock.patch("src.common.llm.client_for", return_value=fake):
            res = drill.generate_solution(self.workspace, self.slug,
                                          problem_id="b1-1", mode="auto")
        self.assertEqual(res["mode"], "prompt")
        self.assertEqual(fake.calls, 1)
        self.assertIn("校验失败", res["reason"])

        class FailClient:
            mode = "cli"

            def __init__(self):
                self.calls = 0

            def complete(self, prompt, *, system=""):
                self.calls += 1
                raise LLMError("CLI 桥接超时")

        fail = FailClient()
        with mock.patch("src.common.llm.client_for", return_value=fail):
            res2 = drill.generate_solution(self.workspace, self.slug,
                                           problem_id="b1-1", mode="auto")
        self.assertEqual(res2["mode"], "prompt")
        self.assertEqual(fail.calls, 1)
        self.assertIn("超时", res2["reason"])
        self.assertIsNone(drill.solution_view(self.workspace, self.slug, "b1-1")["solution"])

    def test_variant_parser_pure_frac_not_corrupted(self):
        data = drill._parse_variant_json('{"stem_md":"$\\frac12$","answer_md":"a"}')
        self.assertIn("\\frac", data["stem_md"])
        self.assertNotIn("\x0c", data["stem_md"])

    def test_stale_session_candidates_auto_repaired(self):
        self.start(mode="note", count=1, seed=7, force=True)
        state_file = self.wb / "plugin_data" / "study_pack" / "drill_state.json"
        state = load_json(state_file)
        session = state["courses"][self.slug]["session"]
        session["queue"][0]["candidates"] = [{
            "brick_id": "WRONG#b1", "title": "定理 3：二元初等函数的连续性",
            "kind": "theorem"}]
        save_json(state_file, state)
        view = drill.get_session(self.workspace, self.slug)
        ids = [c["brick_id"] for c in view["session"]["queue"][0]["candidates"]]
        self.assertNotIn("WRONG#b1", ids)
        self.assertTrue(any(i.endswith("#b001") for i in ids))
        state2 = load_json(state_file)
        persisted = [c["brick_id"] for c in
                     state2["courses"][self.slug]["session"]["queue"][0]["candidates"]]
        self.assertNotIn("WRONG#b1", persisted)
        kp = drill.kp_view(self.workspace, self.slug, "np-2")
        self.assertTrue(all(b["brick_id"] != "WRONG#b1" for b in kp["bricks"]))
        self.assertTrue(kp["bricks"])

    def test_solution_routes(self):
        query = {"course": [self.slug], "problem_id": ["b1-1"]}
        view = routes.get_drill_solution(self.workspace, None, query)
        self.assertTrue(view["ok"])
        self.assertIsNone(view["solution"])
        res = routes.action_drill_solution(self.workspace, {
            "course": self.slug, "problem_id": "b1-1", "mode": "prompt"})
        self.assertEqual(res["mode"], "prompt")


class BrickMatchingV137Tests(DrillSourcesBase):
    def test_problem_like_prefix_and_expression_overlap_prefers_counterexample(self):
        problem = {
            "problem_id": "p-3-2", "buckets": [],
            "title": "2022 秋季期末 · 第 3-2 题 — 用曲线路径判别二元极限",
            "stem_md": "判断 $$\\lim_{(x,y)\\to(0,0)}\\frac{x^2y}{x^4+y^2}$$ 是否存在，并说明理由。",
            "kps": [],
        }
        bricks = [
            {"brick_id": "B#q4", "kind": "theorem", "kp_hints": [], "date": "2026-12-02",
             "lecture_title": "",
             "title": "Q4（完整计算）设 $z=\\dfrac{xy}{\\sqrt{x^2+y^2}}$，求 $z_x,z_y$"},
            {"brick_id": "B#q7", "kind": "note", "kp_hints": [], "date": "2026-12-02",
             "lecture_title": "",
             "title": "Q7（含参数分类讨论）设 $p,q\\ge0$，$f_{p,q}(x,y)=\\dfrac{|x|^p|y|^q}{x^2+y^2}$"},
            {"brick_id": "B#q4b", "kind": "note", "kp_hints": [], "date": "2026-12-02",
             "lecture_title": "",
             "title": "Q4：判定 $f(x,y)=\\dfrac{x^4-y^2}{x^4+y^2}$ 的极限，并对 $g(x,y)=x^2y$ 求导"},
            {"brick_id": "B#ex4", "kind": "example", "kp_hints": [], "date": "2026-12-24",
             "lecture_title": "",
             "title": "反例 4：$f_4(x,y)=\\dfrac{x^2y}{x^2+y^2}$（$(x,y)\\ne(0,0)$）"},
            {"brick_id": "B#ex2", "kind": "example", "kp_hints": [], "date": "2026-12-24",
             "lecture_title": "",
             "title": "反例 2：$f_2(x,y)=\\dfrac{x^2y}{x^4+y^2}$（$(x,y)\\ne(0,0)$），$f_2(0,0)=0$"},
        ]
        cands = drill.brick_candidates(problem, {}, bricks)
        self.assertTrue(cands)
        self.assertEqual(cands[0]["brick_id"], "B#ex2")
        exprs = drill._core_math_exprs(
            "$f_2(x,y)=\\dfrac{x^2y}{x^4+y^2}$")
        self.assertIn("\\frac{x^2y}{x^4+y^2}", exprs)
        self.assertIn("x^2y", exprs)
        self.assertIn("x^4+y^2", exprs)
        # 编号前缀剥离与题目/例题判定
        self.assertTrue(drill.PROBLEM_LIKE_RE.match("Q4（完整计算）"))
        self.assertTrue(drill.PROBLEM_LIKE_RE.match("反例 2：..."))
        self.assertTrue(drill.PROBLEM_LIKE_RE.match("习题 6.5 第 3 题"))
        self.assertNotIn("Q4", drill._strip_brick_numbering("Q4：完整计算"))
        self.assertNotIn("反例 2", drill._strip_brick_numbering("反例 2：$x$"))
        self.assertIn("x^2y", drill._strip_brick_numbering("反例 2：$x^2y$"))

    def test_exact_title_beats_theorem_kind_bonus(self):
        problem = {
            "problem_id": "p-ex", "buckets": [],
            "title": "例 1（教材例 1，印刷页 219）",
            "stem_md": "求极限。", "kps": [],
        }
        bricks = [
            {"brick_id": "B#th", "kind": "theorem", "kp_hints": [], "date": "2026-10-29",
             "lecture_title": "",
             "title": "定理 1（Peano 余项，教材印刷页 227）"},
            {"brick_id": "B#ex1", "kind": "example", "kp_hints": [], "date": "2026-10-29",
             "lecture_title": "",
             "title": "例 1（教材例 1，印刷页 219）"},
        ]
        cands = drill.brick_candidates(problem, {}, bricks)
        self.assertEqual(cands[0]["brick_id"], "B#ex1")

    def test_note_anchor_date_limits_brick_pool(self):
        problem = {
            "problem_id": "np-x", "buckets": [],
            "title": "Q1：核心关系辨析",
            "stem_md": "说明正交变换与正交矩阵的关系。", "kps": [],
            "note_anchor": {"lecture_date": "2026-12-09"},
        }
        by_date = {
            "2026-12-09": [
                {"brick_id": "L09#b1", "title": "正交变换的等价刻画", "kind": "method",
                 "kp_hints": [], "date": "2026-12-09", "lecture_title": "正交变换"}],
            "2026-09-07": [
                {"brick_id": "L01#b1", "title": "线性方程组消元法", "kind": "method",
                 "kp_hints": [], "date": "2026-09-07", "lecture_title": "线性方程组"}],
        }
        cands = drill.brick_candidates(problem, by_date,
                                       by_date["2026-12-09"] + by_date["2026-09-07"])
        self.assertTrue(cands)
        self.assertTrue(all(c["brick_id"].startswith("L09") for c in cands))


class LectureOverrideTests(DrillSourcesBase):
    def _write_override(self, overrides):
        save_json(self.paths["knowledge_map_dir"] / "kp_lecture_overrides.json",
                  {"schema_version": "1.0", "overrides": overrides})

    def test_override_merges_into_problems_kp_view_and_coverage(self):
        km = load_json(self.paths["kp_sources"])
        kp_id = next(iter(km["by_kp_id"]))
        self._write_override({
            kp_id: {"lecture_date": "2027-01-05",
                    "lecture_dates": ["2027-01-05", "2027-01-07"],
                    "lecture_title": "真实讲次", "lecture_index": 29,
                    "reason": "错位修正"}})
        problems = drill.load_problems(self.paths["kp_sources"])
        self.assertEqual(problems["b1-1"]["kps"][0]["lecture_date"], "2027-01-05")
        self.start(mode="note", count=1, seed=7, force=True)
        view = drill.kp_view(self.workspace, self.slug, "np-1")
        self.assertEqual(view["compendium"]["lecture_date"], "2027-01-05")
        self.assertEqual(view["compendium"]["lecture_dates"],
                         ["2027-01-05", "2027-01-07"])
        self.assertEqual(view["compendium"]["lecture_title"], "真实讲次")
        self.assertEqual(view["compendium"]["override_source"],
                         "kp_lecture_overrides.json")
        save_json(self.paths["knowledge_map_dir"] / "coverage_report.json", {
            "totals": {"core_kp": 1}, "zero_kps": [{"kp_id": kp_id, "name": "n"}],
            "thin_kps": [{"kp_id": kp_id, "name": "n", "total": 1}],
            "thin_buckets": [], "lecture_coverage": [],
        })
        cov = drill.coverage_view(self.workspace, self.slug)
        self.assertEqual(cov["kp_overrides"], 1)
        self.assertEqual(cov["zero_kps"][0]["lecture_date"], "2027-01-05")
        self.assertEqual(cov["thin_kps"][0]["lecture_dates"],
                         ["2027-01-05", "2027-01-07"])

    def test_override_malformed_degrades_safely(self):
        (self.paths["knowledge_map_dir"] / "kp_lecture_overrides.json").write_text(
            "{bad json", encoding="utf-8")
        self.assertEqual(drill.load_kp_overrides(self.paths["knowledge_map_dir"]), {})
        self._write_override({
            "kp-bad": {"lecture_date": "not-a-date"},
            "kp-ok": {"lecture_dates": ["2027-02-01"]}})
        ov = drill.load_kp_overrides(self.paths["knowledge_map_dir"])
        self.assertNotIn("kp-bad", ov)
        self.assertEqual(ov["kp-ok"]["lecture_date"], "2027-02-01")


class RecallDrillUiRegressionTests(unittest.TestCase):
    def _assets(self):
        base = ROOT / "registry" / "bundles" / "study_pack" / "web"
        return ((base / "recall.js").read_text(encoding="utf-8"),
                (base / "drill_ui.js").read_text(encoding="utf-8"))

    def test_recall_js_is_thin_mount_and_drill_ui_owns_drill(self):
        recall, drill_ui = self._assets()
        for token in ("ensureDrillUi", "FolioForgeDrill", "drill-focus-mode",
                      "sp-sprint-header", "sp-recall-card", "sp-written-focus",
                      "syncRecallCardVisibility", "F.registerTab",
                      "renderWrittenHome", "loadHome", "mountLibraryArea",
                      "renderActive"):
            self.assertIn(token, recall, token)
        # 刷题实现已彻底拆出 recall.js，仅保留入口挂载与视图切换
        for token in ("function renderDrillProblem", "function renderDrillSetup",
                      "data-drill-brick-select", "SELF_CHECK",
                      "data-drill-variant", "data-drill-reformat",
                      "entryHtml", "bindEntry"):
            self.assertNotIn(token, recall, token)
        for token in (
                "显示参考解答", "收起答案", "data-drill-collapse",
                "splitTitleSpoiler", "hasHints", "data-drill-brick-select",
                "仅记练习 / 不写砖", "drillBrickSubtitle",
                "drillBrickOptionLabel", "drillShortBrickTitle",
                "收起抽屉", "data-kp-close", "data-drill-section",
                "data-drill-keys", "ArrowLeft", "ArrowRight", "Space",
                "sp-drill-actionbar", "sp-conclusion", "sp-answer-src",
                "data-drill-reformat", "立即查看这道变式", "data-drill-jump",
                "data-job-clock", "data-job-cancel", "data-job-prompt",
                "AI 参考 · 需核验", "drill-focus-mode", "panel.drill-focus-mode #sp-sprint-header",
                "panel.drill-focus-mode #sp-pills", "panel.drill-focus-mode #sp-recall-card",
                "sp-conf-chip"):
            self.assertIn(token, drill_ui, token)
        self.assertNotIn("data-drill-brick-radio", drill_ui)
        self.assertNotIn("卡壳再逐级展开提示", drill_ui)
        # 刷题一屏顺序：题干 → 提示/解答 → 操作栏（含变式按钮）→ 回写砖下拉 → 知识点抽屉
        start = drill_ui.index("function renderDrillProblem")
        end = drill_ui.index("function renderDrillFinished")
        render_js = drill_ui[start:end]
        idx = [render_js.index(f'data-drill-section="{name}"')
               for name in ("stem", "hints", "actions", "brick")]
        self.assertEqual(idx, sorted(idx))
        self.assertLess(idx[-1], render_js.index("kpDrawerShell(problem)"))
        # 变式按钮位于主操作栏附近，而非回写砖下拉右侧
        actions_start = render_js.index('data-drill-section="actions"')
        brick_start = render_js.index('data-drill-section="brick"')
        actions_js = render_js[actions_start:brick_start]
        brick_js = render_js[brick_start:]
        self.assertIn("sp-drill-ai-row", actions_js)
        self.assertIn("${variantControl}", actions_js)
        self.assertIn("data-drill-variant", render_js)
        self.assertNotIn("data-drill-variant", brick_js)
        # 防剧透：默认答案块为空，只有 state.revealed / cachedSol 才显示
        self.assertIn("state.revealed && hasAnswer", drill_ui)
        self.assertIn("titleRevealed && titleInfo.spoiler", drill_ui)
        # 低置信度默认选中「仅记练习 / 不写砖」
        self.assertIn("CONFIDENT_LEVELS.includes(confidence)", drill_ui)
        self.assertIn("!confident || !candidates.length", drill_ui)
        # 快捷键在输入控件内不生效
        self.assertIn('tag === "select"', drill_ui)
        self.assertIn("isTypingTarget(ev.target)", drill_ui)


class MarkdownProtocolTests(unittest.TestCase):
    def test_parse_variant_protocol_multiline_frac_aligned_boxed(self):
        data = drill.parse_variant_protocol(VARIANT_PROTOCOL_OK)
        self.assertEqual(data["title"], "变式：重要极限")
        self.assertIn("\\frac", data["stem_md"])
        self.assertIn("\\begin{aligned}", data["answer_md"])
        self.assertIn("\\boxed", data["answer_md"])
        self.assertEqual(len(data["hints"]), 2)
        self.assertIn("0.998", data["self_check"])
        self.assertEqual(data["answer_summary"], "1")
        self.assertEqual(data["protocol_version"], drill.PROTOCOL_VERSION)
        self.assertEqual(data["difficulty"], 1)

    def test_parse_solution_protocol(self):
        data = drill.parse_solution_protocol(SOLUTION_PROTOCOL_OK)
        self.assertIn("\\begin{aligned}", data["solution_md"])
        self.assertIn("\\boxed", data["solution_md"])
        self.assertIn("0.998", data["self_check"])
        self.assertEqual(data["answer_summary"], "1")

    def test_missing_critical_sections_rejected(self):
        cases = [
            ("STEM", lambda t: t.replace("<<<STEM>>>", "<<<NO_STEM>>>")),
            ("SOLUTION", lambda t: t.split("<<<SOLUTION>>>")[0] +
             "<<<META_JSON>>>\n" + t.split("<<<META_JSON>>>")[1]),
            ("SELF_CHECK", lambda t: t.split("<<<SELF_CHECK>>>")[0] +
             "<<<META_JSON>>>\n" + t.split("<<<META_JSON>>>")[1]),
            ("META_JSON", lambda t: t.split("<<<META_JSON>>>")[0]),
        ]
        for name, mutate in cases:
            reply = mutate(VARIANT_PROTOCOL_OK)
            with self.assertRaises(drill.ProtocolError) as ctx:
                drill.parse_variant_protocol(reply)
            self.assertTrue(str(ctx.exception), name)

    def test_unbalanced_dollar_rejected(self):
        broken = VARIANT_PROTOCOL_OK.replace("（$x\\ne 0$）", "（$x\\ne 0）")
        with self.assertRaises(drill.ProtocolError) as ctx:
            drill.parse_variant_protocol(broken)
        self.assertIn("不成对", str(ctx.exception))
        broken2 = VARIANT_PROTOCOL_OK.replace("x\\ne 0$", "x\\ne 0")
        broken2 = broken2.replace("$$\\boxed{1}$$", "$\\boxed{1}$$")
        with self.assertRaises(drill.ProtocolError):
            drill.parse_variant_protocol(broken2)

    def test_meta_json_and_empty_conclusion_rejected(self):
        no_summary = VARIANT_PROTOCOL_OK.replace('"answer_summary":"1"',
                                                  '"answer_summary":""')
        with self.assertRaises(drill.ProtocolError) as ctx:
            drill.parse_variant_protocol(no_summary)
        self.assertIn("结论为空", str(ctx.exception))
        bad_json = VARIANT_PROTOCOL_OK.replace(
            '"title":"变式：重要极限"', '"title":')
        with self.assertRaises(drill.ProtocolError):
            drill.parse_variant_protocol(bad_json)
        no_title = VARIANT_PROTOCOL_OK.replace('"title":"变式：重要极限",', "")
        with self.assertRaises(drill.ProtocolError):
            drill.parse_variant_protocol(no_title)
        missing_self_check = SOLUTION_PROTOCOL_OK.split("<<<SELF_CHECK>>>")[0] + \
            "<<<META_JSON>>>\n" + SOLUTION_PROTOCOL_OK.split("<<<META_JSON>>>")[1]
        with self.assertRaises(drill.ProtocolError):
            drill.parse_solution_protocol(missing_self_check)

    def test_legacy_json_parsers_retained(self):
        data = drill._parse_variant_json(
            '{"stem_md":"$\\frac12$","answer_md":"a"}')
        self.assertIn("\\frac", data["stem_md"])
        sol = drill._parse_solution_json(
            '```json\n{"solution_md":"旧缓存解答正文足够长","answer_summary":"1"}\n```')
        self.assertIn("旧缓存", sol)
        with self.assertRaises(ValueError):
            drill.parse_variant_protocol("纯自然语言，没有任何分段标记")


class AsyncJobTests(DrillSourcesBase):
    def setUp(self):
        super().setUp()
        drill.reset_job_manager()
        self.addCleanup(drill.reset_job_manager)

    def _start_note(self):
        self.start(mode="note", count=2, seed=7, force=True)
        session = drill.get_session(self.workspace, self.slug)["session"]
        return session["queue"][0]["problem_id"]

    def test_variant_job_dedupe_poll_and_success(self):
        from unittest import mock
        origin = self._start_note()
        started, release = threading.Event(), threading.Event()

        class SlowClient:
            mode = "cli"

            def __init__(self):
                self.calls = 0

            def complete(self, prompt, *, system=""):
                self.calls += 1
                started.set()
                release.wait(3)
                return VARIANT_PROTOCOL_OK

        fake = SlowClient()
        with mock.patch("src.common.llm.client_for", return_value=fake):
            first = drill.submit_job(self.workspace, self.slug, "variant",
                                     origin, timeout=5)
            self.assertEqual(first["mode"], "job")
            self.assertIn("job_id", first)
            self.assertIn("<<<SOLUTION>>>", first["prompt"])
            self.assertTrue(started.wait(2))
            second = drill.submit_job(self.workspace, self.slug, "variant",
                                      origin, timeout=5)
            self.assertTrue(second["deduped"])
            self.assertEqual(second["job_id"], first["job_id"])
            running = drill.get_job(self.workspace, self.slug, first["job_id"])
            self.assertIn(running["job"]["status"], ("queued", "running"))
            release.set()
            job = drill.wait_job(self.workspace, self.slug, first["job_id"],
                                 timeout=5)
        self.assertEqual(job["status"], "succeeded")
        self.assertEqual(fake.calls, 1)
        result = job["result"]
        self.assertEqual(result["placement"], "session")
        row = result["problem"]
        self.assertEqual(row["source"], "ai_generated")
        self.assertIn("0.998", row["self_check"])
        self.assertIn("<<<SELF_CHECK>>>",
                      drill._variant_prompt({"stem_md": "x"}))
        queue_ids = [q["problem_id"] for q in result["session"]["queue"]]
        self.assertIn(row["problem_id"], queue_ids)
        self.assertGreater(queue_ids.index(row["problem_id"]),
                           queue_ids.index(origin))
        state = load_json(self.wb / "plugin_data" / "study_pack" / "drill_state.json")
        self.assertIn(row["problem_id"],
                      state["courses"][self.slug]["ai_problems"])
        self.assertEqual(job["backend"], "cli")

    def test_variant_job_cancel_discards_result(self):
        from unittest import mock
        origin = self._start_note()
        started, release = threading.Event(), threading.Event()

        class BlockingClient:
            mode = "cli"

            def complete(self, prompt, *, system=""):
                started.set()
                release.wait(3)
                return VARIANT_PROTOCOL_OK

        with mock.patch("src.common.llm.client_for",
                        return_value=BlockingClient()):
            job = drill.submit_job(self.workspace, self.slug, "variant",
                                   origin, timeout=5)
            self.assertTrue(started.wait(2))
            cancelled = drill.cancel_job(self.workspace, self.slug,
                                         job["job_id"])
            self.assertTrue(cancelled["cancelled"])
            self.assertEqual(cancelled["job"]["status"], "cancelled")
            release.set()
            time.sleep(0.08)
            after = drill.get_job(self.workspace, self.slug, job["job_id"])
        self.assertEqual(after["job"]["status"], "cancelled")
        state = load_json(self.wb / "plugin_data" / "study_pack" / "drill_state.json")
        self.assertFalse((state.get("courses", {}).get(self.slug, {})
                          .get("ai_problems") or {}))

    def test_variant_job_timeout_no_retry_and_no_cache(self):
        from unittest import mock
        origin = self._start_note()

        class SlowClient:
            mode = "cli"

            def __init__(self):
                self.calls = 0

            def complete(self, prompt, *, system=""):
                self.calls += 1
                time.sleep(0.25)
                return VARIANT_PROTOCOL_OK

        fake = SlowClient()
        with mock.patch("src.common.llm.client_for", return_value=fake):
            job = drill.submit_job(self.workspace, self.slug, "variant",
                                   origin, timeout=0.05)
            time.sleep(0.09)
            timed = drill.get_job(self.workspace, self.slug, job["job_id"])
            self.assertEqual(timed["job"]["status"], "timeout")
            self.assertIn("超时", timed["job"]["reason"])
            time.sleep(0.25)
            again = drill.get_job(self.workspace, self.slug, job["job_id"])
        self.assertEqual(again["job"]["status"], "timeout")
        self.assertEqual(fake.calls, 1)
        state = load_json(self.wb / "plugin_data" / "study_pack" / "drill_state.json")
        self.assertFalse((state.get("courses", {}).get(self.slug, {})
                          .get("ai_problems") or {}))

    def test_variant_job_transport_error_no_retry(self):
        from unittest import mock
        from src.common.llm import LLMError
        origin = self._start_note()

        class FailClient:
            mode = "cli"

            def __init__(self):
                self.calls = 0

            def complete(self, prompt, *, system=""):
                self.calls += 1
                raise LLMError("CLI 桥接超时")

        fake = FailClient()
        with mock.patch("src.common.llm.client_for", return_value=fake):
            job = drill.submit_job(self.workspace, self.slug, "variant",
                                   origin, timeout=5)
            done = drill.wait_job(self.workspace, self.slug, job["job_id"],
                                  timeout=5)
        self.assertEqual(done["status"], "failed")
        self.assertEqual(fake.calls, 1)
        self.assertEqual(done["fallback"], "prompt")
        self.assertIn("超时", done["reason"])
        self.assertIn("<<<SOLUTION>>>", done["prompt"])

    def test_variant_job_invalid_output_degrades_prompt(self):
        from unittest import mock
        origin = self._start_note()

        class GarbageClient:
            mode = "cli"

            def __init__(self):
                self.calls = 0

            def complete(self, prompt, *, system=""):
                self.calls += 1
                return "不是分段协议"

        fake = GarbageClient()
        with mock.patch("src.common.llm.client_for", return_value=fake):
            job = drill.submit_job(self.workspace, self.slug, "variant",
                                   origin, timeout=5)
            done = drill.wait_job(self.workspace, self.slug, job["job_id"],
                                  timeout=5)
        self.assertEqual(done["status"], "invalid")
        self.assertEqual(fake.calls, 1)
        self.assertEqual(done["fallback"], "prompt")
        self.assertIn("校验失败", done["reason"])
        self.assertIn("<<<STEM>>>", done["prompt"])
        state = load_json(self.wb / "plugin_data" / "study_pack" / "drill_state.json")
        self.assertFalse((state.get("courses", {}).get(self.slug, {})
                          .get("ai_problems") or {}))

    def test_job_needs_prompt_when_llm_disabled(self):
        from unittest import mock
        origin = self._start_note()
        with mock.patch("src.common.llm.client_for", return_value=None):
            job = drill.submit_job(self.workspace, self.slug, "variant",
                                   origin, timeout=5)
            done = drill.wait_job(self.workspace, self.slug, job["job_id"],
                                  timeout=5)
        self.assertEqual(done["status"], "needs_prompt")
        self.assertEqual(done["fallback"], "prompt")
        self.assertIn("未启用", done["reason"])
        self.assertIn("<<<SOLUTION>>>", done["prompt"])

    def test_solution_and_reformat_jobs_cache_separately(self):
        from unittest import mock
        origin = self._start_note()

        class OkClient:
            mode = "cli"

            def complete(self, prompt, *, system=""):
                return SOLUTION_PROTOCOL_OK

        with mock.patch("src.common.llm.client_for", return_value=OkClient()):
            sol_job = drill.submit_job(self.workspace, self.slug, "solution",
                                       "b1-1", timeout=5)
            sol_done = drill.wait_job(self.workspace, self.slug,
                                      sol_job["job_id"], timeout=5)
            ref_job = drill.submit_job(self.workspace, self.slug, "reformat",
                                       origin, timeout=5)
            ref_done = drill.wait_job(self.workspace, self.slug,
                                      ref_job["job_id"], timeout=5)
        self.assertEqual(sol_done["status"], "succeeded")
        self.assertIn("0.998", sol_done["result"]["solution"]["self_check"])
        cached = drill.solution_view(self.workspace, self.slug, "b1-1")
        self.assertIsNotNone(cached["solution"])
        self.assertIsNone(cached["reformat"])
        self.assertEqual(ref_done["status"], "succeeded")
        view = drill.solution_view(self.workspace, self.slug, origin)
        self.assertIsNotNone(view["reformat"])
        self.assertIsNone(view["solution"])
        self.assertIn("\\begin{aligned}", view["reformat"]["solution_md"])
        state = load_json(self.wb / "plugin_data" / "study_pack" / "drill_state.json")
        self.assertIn(origin, state["courses"][self.slug]["ai_reformats"])

    def test_job_route_handlers(self):
        from unittest import mock
        origin = self._start_note()
        with mock.patch("src.common.llm.client_for", return_value=None):
            started = routes.action_drill_variant(
                self.workspace, {"course": self.slug, "problem_id": origin})
            self.assertTrue(started["ok"])
            self.assertIn("job_id", started)
            view = routes.get_drill_job(self.workspace, None, {
                "course": [self.slug], "id": [started["job_id"]]})
            self.assertTrue(view["ok"])
            cancelled = routes.post_drill_job_cancel(
                self.workspace, {"course": self.slug, "id": started["job_id"]})
            self.assertTrue(cancelled["ok"])
            time.sleep(0.05)


class MatcherConfidenceTests(DrillSourcesBase):
    def test_2023_1_2_hits_taylor_peano_not_composite_definition(self):
        bricks = [
            {"brick_id": "L0908#b026", "kind": "definition", "kp_hints": [],
             "lecture_title": "实数系、完备性与函数的概念", "date": "2026-09-08",
             "title": "定义 8：复合函数（Composition；讲义 Definition 1.8）"},
            {"brick_id": "L1029#b021", "kind": "definition", "kp_hints": [],
             "lecture_title": "洛必达法则与泰勒公式", "date": "2026-10-29",
             "title": "泰勒多项式与 Peano 余项"},
            {"brick_id": "L1029#b022", "kind": "theorem", "kp_hints": [],
             "lecture_title": "洛必达法则与泰勒公式", "date": "2026-10-29",
             "title": "定理 1（Peano 余项，教材印刷页 227）"},
            {"brick_id": "L1103#b009", "kind": "theorem", "kp_hints": [],
             "lecture_title": "泰勒公式与极值问题初步", "date": "2026-11-03",
             "title": "定理 4.8：带皮亚诺余项的泰勒公式（Taylor's Formula with Peano Remainder）"},
        ]
        problem = {
            "problem_id": "205306-Q0018", "buckets": ["极限与连续"],
            "title": "2023 秋季期末 · 第 1-2 题 — 复合函数展开与主项相消",
            "stem_md": "设 $f$ 在 $0$ 处 $n+1$ 阶可导，求 "
                       "$$\\lim_{x\\to0}\\frac{f(e^x-1)-f(x)}{x^{n+1}}$$。",
            "answer_md": "记 $b=f^{(n+1)}(0)/(n+1)!$。Peano 形式给出展开。"
                         "所以极限是 $\\boxed{a/[2(n-1)!]}$。",
            "kps": [],
        }
        info = drill.match_problem(problem, {}, bricks)
        self.assertEqual(info["confidence"], "method")
        top = info["candidates"][0]
        self.assertTrue(any(tok in top["title"] for tok in ("泰勒", "Peano", "皮亚诺")),
                        top["title"])
        self.assertNotIn("定义 8", top["title"])
        self.assertNotIn("复合函数", top["title"])
        self.assertTrue(any(s["reasons"] and any(
            r.startswith("method:taylor_peano") for r in s["reasons"])
            for s in info["scores"]))

    def test_2022_3_2_counterexample_b012_is_top1(self):
        bricks = [
            {"brick_id": "L1202#b051", "kind": "theorem", "kp_hints": [],
             "lecture_title": "", "date": "2026-12-02",
             "title": "Q4（完整计算）设 $z=\\dfrac{xy}{\\sqrt{x^2+y^2}}$，求 $z_x,z_y$"},
            {"brick_id": "L1224#b014", "kind": "example", "kp_hints": [],
             "lecture_title": "", "date": "2026-12-24",
             "title": "反例 4：$f_4(x,y)=\\dfrac{x^2y}{x^2+y^2}$（$(x,y)\\ne(0,0)$）"},
            {"brick_id": "L1224#b012", "kind": "example", "kp_hints": [],
             "lecture_title": "", "date": "2026-12-24",
             "title": "反例 2：$f_2(x,y)=\\dfrac{x^2y}{x^4+y^2}$（$(x,y)\\ne(0,0)$），$f_2(0,0)=0$"},
        ]
        problem = {
            "problem_id": "205306-Q0031", "buckets": ["极限与连续"],
            "title": "2022 秋季期末 · 第 3-2 题 — 用曲线路径判别二元极限",
            "stem_md": "判断 $$\\lim_{(x,y)\\to(0,0)}\\frac{x^2y}{x^4+y^2}$$ 是否存在。",
            "answer_md": "沿 $y=0$ 与 $y=x^2$ 路径极限不同。",
            "kps": [],
        }
        info = drill.match_problem(problem, {}, bricks)
        self.assertEqual(info["confidence"], "method")
        self.assertEqual(info["candidates"][0]["brick_id"], "L1224#b012")
        self.assertIn("#b012", info["candidates"][0]["brick_id"])

    def test_1_5_5_1_hits_0915_unary_and_folds_kps(self):
        bricks = [
            {"brick_id": "L0915#b047", "kind": "theorem", "kp_hints": [],
             "lecture_title": "极限的严格定义与连续函数", "date": "2026-09-15",
             "title": "定理 8：复合函数连续性"},
            {"brick_id": "L1124#b031", "kind": "theorem", "kp_hints": [],
             "lecture_title": "多元函数的极限与连续性", "date": "2026-11-24",
             "title": "定理 3：二元初等函数的连续性"},
        ]
        kp_names = ["$e^{xy}-1$ 的阶", "两个重要极限", "无穷大量与无界的区别",
                    "含 $e^n $求和", "实数幂的定义", "等价无穷小", "连续函数与极限复合",
                    "连续函数性质", "二元初等函数", "极限唯一性", "夹逼准则",
                    "单调有界准则", "闭区间连续性质", "一致连续"]
        problem = {
            "problem_id": "1-5-5-1", "buckets": ["极限与连续"],
            "title": "利用初等函数的连续性及定理 3 求下列极限",
            "stem_md": "利用初等函数的连续性及定理 3 求下列极限："
                       "$\\lim_{x\\to+\\infty}\\cos\\frac{\\sqrt{x+1}-\\sqrt{x}}{x}$。",
            "answer_md": "", "hints": ["h1", "h2", "h3", "h4"], "kps": [
                {"kp_id": "k1", "name": name,
                 "lecture_date": "2026-09-15" if i < 8 else "2026-11-24"}
                for i, name in enumerate(kp_names)],
        }
        info = drill.match_problem(problem, {}, bricks)
        self.assertEqual(info["confidence"], "method")
        top = info["candidates"][0]
        self.assertEqual(top["brick_id"], "L0915#b047")
        self.assertNotIn("二元", top["title"])
        for brick in info["candidates"]:
            self.assertNotIn("L1124", brick["brick_id"])
        kp = info["kp_matches"]
        self.assertEqual(kp["total"], 14)
        self.assertLessEqual(len(kp["chosen"]), 3)
        self.assertGreaterEqual(len(kp["rest"]), 11)
        self.assertNotIn("二元初等函数", kp["chosen"])

    def test_weak_and_none_confidence_and_overrides(self):
        bricks = [
            {"brick_id": "B#1", "kind": "definition", "kp_hints": [],
             "lecture_title": "", "date": "2026-09-15",
             "title": "函数极限连续性定义"},
            {"brick_id": "B#2", "kind": "theorem", "kp_hints": [],
             "lecture_title": "", "date": "2026-10-29",
             "title": "泰勒多项式与 Peano 余项"},
        ]
        weak_problem = {
            "problem_id": "w-1", "buckets": [], "kps": [],
            "title": "函数极限与函数连续性定义",
            "stem_md": "", "answer_md": "",
        }
        weak_info = drill.match_problem(weak_problem, {}, bricks)
        self.assertIn(weak_info["confidence"], ("weak", "none"))
        none_problem = {
            "problem_id": "n-1", "buckets": [], "kps": [],
            "title": "矩阵正交对角化与特征值", "stem_md": "", "answer_md": "",
        }
        none_info = drill.match_problem(none_problem, {}, bricks)
        self.assertEqual(none_info["confidence"], "none")
        self.assertEqual(none_info["candidates"], [])

        save_json(self.paths["knowledge_map_dir"]
                  / "problem_brick_overrides.json",
                  {"schema_version": "1.0", "overrides": {
                      "n-1": {"brick_ids": ["B#2"], "reason": "人工指定"}}})
        overrides = drill.load_problem_overrides(
            self.paths["knowledge_map_dir"])
        self.assertEqual(overrides["n-1"], ["B#2"])
        forced = drill.match_problem(none_problem, {}, bricks,
                                     overrides=overrides)
        self.assertEqual(forced["confidence"], "exact")
        self.assertEqual(forced["candidates"][0]["brick_id"], "B#2")
        (self.paths["knowledge_map_dir"]
         / "problem_brick_overrides.json").write_text("{bad", encoding="utf-8")
        self.assertEqual(drill.load_problem_overrides(
            self.paths["knowledge_map_dir"]), {})


class JobAndProtocolFrontendContractTests(unittest.TestCase):
    def test_manifest_routes_actions_and_version(self):
        manifest = load_json(ROOT / "registry" / "bundles" / "study_pack"
                             / "plugin.json")
        self.assertEqual(manifest["version"], "2.2.0")
        routes_map = {e["path"]: e for e in manifest["api_handlers"]}
        self.assertEqual(routes_map["/api/drill/job"]["method"], "GET")
        self.assertEqual(routes_map["/api/drill/job/cancel"]["method"], "POST")
        actions = {e["id"] for e in manifest["actions"]}
        for action_id in ("drill.variant", "drill.solution", "drill.reformat",
                          "drill.jump", "drill.collapse"):
            self.assertIn(action_id, actions)
        self.assertIn("drill.variant", actions)
        self.assertEqual(routes_map["/api/drill/tree"]["method"], "GET")
        self.assertEqual(routes_map["/api/drill/tree"]["handler"], "get_drill_tree")


if __name__ == "__main__":
    unittest.main()