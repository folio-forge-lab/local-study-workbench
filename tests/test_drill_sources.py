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
                          difficulty=1),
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

    def test_generate_variant_retry_on_parse_failure(self):
        from unittest import mock
        self.start(mode="note", count=1, seed=7, force=True)

        class FakeClient:
            mode = "cli"

            def __init__(self):
                self.calls = []
                self.replies = [
                    "抱歉我无法输出 JSON。",  # 第一次：不可解析
                    '```json\n{"stem_md":"变式 $\\\\frac12$","answer_md":"解","hints":["h"]}\n```',
                ]

            def complete(self, prompt, *, system=""):
                self.calls.append(system)
                return self.replies[len(self.calls) - 1]

        fake = FakeClient()
        with mock.patch("src.common.llm.client_for", return_value=fake):
            result = drill.generate_variant(self.workspace, self.slug, mode="auto")
        self.assertEqual(result["mode"], "generated")
        self.assertEqual(len(fake.calls), 2)
        self.assertIn("双写", fake.calls[1])
        self.assertIn("\\frac", result["problem"]["stem_md"])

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

    def test_generate_variant_prompt_after_two_parse_failures(self):
        from unittest import mock
        self.start(mode="note", count=1, seed=7, force=True)

        class GarbageClient:
            mode = "cli"

            def __init__(self):
                self.calls = 0

            def complete(self, prompt, *, system=""):
                self.calls += 1
                return "完全不是 JSON 的自然语言回答"

        fake = GarbageClient()
        with mock.patch("src.common.llm.client_for", return_value=fake):
            result = drill.generate_variant(self.workspace, self.slug, mode="auto")
        self.assertEqual(result["mode"], "prompt")
        self.assertEqual(fake.calls, 2)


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


if __name__ == "__main__":
    unittest.main()