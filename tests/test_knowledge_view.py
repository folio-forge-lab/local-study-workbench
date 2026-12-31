# -*- coding: utf-8 -*-
"""知识点精要聚合 / 已读状态 / 树接口扩展回归测试。

覆盖：去重去噪与 excluded 过滤、无砖 KP 与小节 gap 诚实标注、
线代 kp_lecture_overrides 合并、印刷↔物理页码偏移换算、
kp_read_state 与 mastery.json / drill_state.json 完全隔离、树新增字段、
路由清单与前端模块契约。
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
from plugins.study_pack.drill_core import knowledge_view  # noqa: E402


def _brick(brick_id, date, stem, section, kind, title, body, hints=None, **extra):
    row = {
        "brick_id": f"{stem}#{brick_id}", "lecture_stem": stem, "date": date,
        "section": section, "kind": kind, "title": title, "body_md": body,
        "body_tex": "", "kp_hints": hints or [],
        "video_ref": {"original_name": "demo.mp4", "start_sec": 120},
        "related_bricks": [], "corner_cases": [], "timestamp_label": "02:00",
    }
    row.update(extra)
    return row


def _kp(kp_id, name, scope="core", lecture="2026-09-07", priority="⭐⭐⭐",
        textbook=None):
    return {
        "kp_id": kp_id, "name": name, "exam_priority": priority,
        "compendium": {
            "lecture_date": lecture,
            "lecture_title": "第一讲 极限与定义",
            "lecture_index": 1,
            "lecture_file": "demo_lecture.md",
            "physical_page_start": 10,
            "physical_page_end": 20,
        },
        "textbook": textbook or {
            "chapter": "第一章", "section": "§1",
            "printed_page_start": 3, "printed_page_end": 5,
        },
        "past_exams": {}, "video_refs": [],
        "exam_scope": scope, "exercise_notes": [],
        "inferred_chapters": ["第一章"],
    }


def _section(sec_id, ch_id, number, number_int, title, printed, physical,
             kp_ids, practice=0, answer=0):
    return {
        "section_id": sec_id, "chapter_id": ch_id, "number": number,
        "number_int": number_int, "starred": False, "raw_section": number,
        "title": title, "display_title": f"§{number_int} {title}",
        "printed_page_start": printed[0], "printed_page_end": printed[1],
        "physical_page_start": physical[0], "physical_page_end": physical[1],
        "kp_ids": kp_ids,
        "scope_counts": {"core": len(kp_ids), "prereq": 0, "excluded": 0},
        "exam_scope": "core", "status": "core",
        "practice_items": [], "practice_count": practice,
        "answer_count": answer, "practice_source_counts": {},
        "exam_items": [], "exam_count": 0, "exam_core_count": 0,
        "past_exam_refs": [], "past_exam_ref_count": 0,
    }


def _tree() -> dict:
    sec1 = _section("ch01-s01", "ch01", "§1", 1, "极限定义", (1, 10), (10, 19),
                    ["kp-calc-limits-01", "kp-calc-limits-02",
                     "kp-excl-01", "kp-no-brick"], practice=6, answer=4)
    sec2 = _section("ch01-s02", "ch01", "§2", 2, "隐函数求导", (11, 20), (20, 29),
                    ["kp-override-01"], practice=3, answer=2)
    sec3 = _section("ch01-s03", "ch01", "§3", 3, "暂无资料", (21, 24), (30, 33),
                    ["kp-empty-01"], practice=1, answer=1)
    return {
        "schema_version": "1.0", "course_slug": "calculus-1",
        "generated_at": "2026-12-28T10:00:00+08:00",
        "textbook": {
            "title": "Demo Book", "pdf_file": "demo.pdf", "total_pages": 100,
            "page_offset": -9, "offset_formula": "printed = physical + (-9)",
            "offset_verified": True, "offset_mismatches": [],
        },
        "notes_hint": "", "default_chapter_id": "ch01",
        "chapters": [{
            "chapter_id": "ch01", "number": 1, "chapter_key": "第一章",
            "title": "函数与极限", "display_title": "第一章 函数与极限",
            "printed_page_start": 1, "printed_page_end": 24,
            "physical_page_start": 10, "physical_page_end": 33,
            "scope_counts": {"core": 4, "prereq": 0, "excluded": 1},
            "excluded_ratio": 0.0, "exam_scope": "core", "status": "core",
            "is_out_of_scope": False,
            "kp_ids": ["kp-calc-limits-01", "kp-calc-limits-02", "kp-excl-01",
                       "kp-no-brick", "kp-override-01", "kp-empty-01"],
            "kp_count": 6, "sections": [sec1, sec2, sec3],
            "review_pool": {
                "section_id": "ch01-review", "chapter_id": "ch01",
                "title": "本章综合 / 待归节", "practice_items": [],
                "practice_count": 0, "answer_count": 0, "exam_items": [],
                "exam_count": 0, "exam_core_count": 0, "past_exam_ref_count": 0,
            },
            "practice_count_total": 10, "exam_count_total": 0,
        }],
        "cross_chapter": {"section_id": "cross_chapter", "title": "跨章综合",
                          "practice_items": [], "practice_count": 0,
                          "answer_count": 0, "exam_items": [], "exam_count": 0,
                          "exam_core_count": 0, "past_exam_ref_count": 0},
        "exam_papers": [], "out_of_scope_chapters": [],
        "problem_locations": {}, "brick_locations": {},
        "stats": {"chapters": 1, "sections": 3},
    }


def _bricks_data() -> dict:
    stem1 = "2026-09-07_limits"
    stem2 = "2026-09-14_override"
    stem3 = "2026-12-10_anchored"
    lecture1 = [
        _brick("b001", "2026-09-07", stem1, "1. ε-δ 定义", "definition",
               "定义 1：ε-δ 极限定义",
               "对任意 $\\varepsilon>0$ 存在 $\\delta>0$，当 $0<|x-a|<\\delta$ 时 "
               "$|f(x)-L|<\\varepsilon$，量词顺序不可交换。",
               ["ε-δ 极限定义", "量词顺序"]),
        _brick("b002", "2026-09-07", stem1, "1. ε-δ 定义", "pitfall",
               "考前暗示与易错点",
               "- **前提限制**：量词顺序写反会把逐点收敛写成一致门槛，考试高频失分。\n"
               "- **常见错误**：忘记去心邻域 $0<|x-a|$。"),
        _brick("b003", "2026-09-07", stem1, "2. 夹逼定理", "theorem",
               "定理 1：夹逼定理",
               "若 $g(x)\\le f(x)\\le h(x)$ 且两端极限同为 $L$，则 $f(x)\\to L$。",
               ["夹逼定理"]),
        _brick("b004", "2026-09-07", stem1, "2. 夹逼定理", "theorem",
               "定理 1：夹逼定理",
               "若 $g(x)\\le f(x)\\le h(x)$ 且两端极限同为 $L$，则 $f(x)\\to L$。",
               ["夹逼定理"]),
        _brick("b005", "2026-09-07", stem1, "2. 夹逼定理", "theorem",
               "空白砖", "---", ["空白"]),
        _brick("b006", "2026-09-07", stem1, "2. 夹逼定理", "definition",
               "听原声碎句", "然后我们看 [听原声] 这个极限就是这样的对吧", ["听原声"]),
        _brick("b007", "2026-09-07", stem1, "2. 夹逼定理", "method",
               "Proof Strategy / 证明思路",
               "先用两端函数把目标夹住，再分别求两端极限，最后取公共极限值并说明不等式传递。",
               ["夹逼定理"]),
        _brick("b008", "2026-09-07", stem1, "1. ε-δ 定义", "method",
               "方法：ε-δ 证明三步模板",
               "先草稿放大 |f(x)-L|≤C|x-a|，再取 δ=ε/C，最后正写量词。",
               ["ε-δ 极限定义"]),
        _brick("b009", "2026-09-07", stem1, "3. 例题", "example",
               "例 1（教材例 1，印刷页 5）",
               "用定义证明 $\\lim_{x\\to2}(3x-1)=5$：取 $\\delta=\\varepsilon/3$。",
               ["ε-δ 极限定义"]),
        _brick("b010", "2026-09-07", stem1, "🎯 一、考前核心重点", "pitfall",
               "本讲核心脉络与考查要求",
               "- **一条主线**：定义 → 性质 → 计算，这一整段只是讲次总览不应进入速览要点列表。"),
        _brick("b011", "2026-09-07", stem1, "2. 夹逼定理", "theorem",
               "纯重复标题砖", "纯重复标题砖", ["重复"]),
        _brick("b012", "2026-09-07", stem1, "4. 代码", "code",
               "yaml 代码实现", "```yaml\na: 1\n```", ["代码"]),
        _brick("b013", "2026-09-07", stem1, "2. 夹逼定理", "pitfall",
               "这个反例真正要记的结论",
               "反例说明：只有 $f_x,f_y$ 存在不能推出可微，必须再用全增量定义核验。"),
    ]
    lecture2 = [
        _brick("b001", "2026-09-14", stem2, "1. 隐函数", "definition",
               "定义 2：隐函数求导",
               "由 $F(x,y)=0$ 确定 $y=f(x)$，则 $y'=-F_x/F_y$（需 $F_y\\ne0$）。",
               ["隐函数求导", "override"]),
    ]
    lecture3 = [
        _brick("b001", "2026-12-10", stem3, "1. 对比复习", "theorem",
               "定理：隐函数求导公式（教材第一章 §2 印刷页 15）",
               "把 $F(x,y)=0$ 两边对 $x$ 求导，利用链式法则得到 $y'=-F_x/F_y$。",
               ["隐函数求导"]),
    ]
    return {
        stem1: {"schema_version": "1.0", "lecture_stem": stem1,
                "date": "2026-09-07", "bricks": lecture1},
        stem2: {"schema_version": "1.0", "lecture_stem": stem2,
                "date": "2026-09-14", "bricks": lecture2},
        stem3: {"schema_version": "1.0", "lecture_stem": stem3,
                "date": "2026-12-10", "bricks": lecture3},
    }


class KnowledgeViewBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.workspace = Workspace.open(self.wb)
        self.slug = "calculus-1"
        self.paths = self.workspace.paths(self.slug)
        km_path = self.paths["kp_sources"]
        km = load_json(km_path)
        kp1 = _kp("kp-calc-limits-01", "ε-δ 极限定义", "core", "2026-09-07")
        kp2 = _kp("kp-calc-limits-02", "夹逼定理", "core", "2026-09-07")
        kp_excl = _kp("kp-excl-01", "范围外极限", "excluded", "2026-09-07")
        kp_gap = _kp("kp-no-brick", "柯西收敛准则", "core", "2026-09-07",
                     priority="⭐⭐")
        kp_ov = _kp("kp-override-01", "隐函数求导", "core", "2026-09-07",
                    textbook={"chapter": "第一章", "section": "§2",
                              "printed_page_start": 12, "printed_page_end": 13})
        kp_empty = _kp("kp-empty-01", "区间套定理", "core", "2026-09-07",
                       textbook={"chapter": "第一章", "section": "§3",
                                 "printed_page_start": 22, "printed_page_end": 23})
        km["by_kp_id"] = {
            row["kp_id"]: row for row in
            (kp1, kp2, kp_excl, kp_gap, kp_ov, kp_empty)
        }
        save_json(km_path, km)
        save_json(self.paths["knowledge_map_dir"] / "textbook_tree.json", _tree())
        save_json(self.paths["knowledge_map_dir"] / "kp_lecture_overrides.json", {
            "schema_version": "1.0", "course_slug": self.slug,
            "overrides": {
                "kp-override-01": {
                    "lecture_date": "2026-09-14",
                    "lecture_dates": ["2026-09-14"],
                    "lecture_index": 2,
                    "lecture_title": "第二讲 隐函数求导",
                    "reason": "错位讲次修正",
                },
            },
        })
        bricks = _bricks_data()
        index_lectures = []
        for stem, payload in bricks.items():
            save_json(self.paths["bricks_dir"] / f"{stem}.bricks.json", payload)
            index_lectures.append({
                "lecture_stem": stem, "date": payload["date"],
                "title": "第一讲 极限与定义" if stem.startswith("2026-09-07")
                else ("第二讲 隐函数求导" if stem.startswith("2026-09-14")
                      else "十二月复习"),
                "bricks_file": f"{stem}.bricks.json",
                "brick_count": len(payload["bricks"]),
                "bricks": [{"brick_id": b["brick_id"], "kind": b["kind"],
                            "title": b["title"]} for b in payload["bricks"]],
            })
        save_json(self.paths["bricks_index"], {
            "schema_version": "1.0", "course_slug": self.slug,
            "counts": {"lectures": len(index_lectures),
                       "bricks": sum(len(p["bricks"]) for p in bricks.values())},
            "lectures": index_lectures,
        })


class KpDigestTests(KnowledgeViewBase):
    def digest(self, **kwargs):
        return drill.kp_digest(self.workspace, self.slug, **kwargs)

    def _all_items(self, section):
        return [item for group in section["groups"]
                for item in group["items"]]

    def test_section_digest_filters_excluded_noise_and_dedupes(self):
        data = self.digest(section_id="ch01-s01")
        self.assertEqual(data["scope"], "section")
        self.assertEqual(len(data["sections"]), 1)
        sec = data["sections"][0]
        kp_ids = [kp["kp_id"] for kp in sec["kps"]]
        self.assertIn("kp-calc-limits-01", kp_ids)
        self.assertIn("kp-calc-limits-02", kp_ids)
        self.assertNotIn("kp-excl-01", kp_ids)
        self.assertEqual(sec["kp_total"], 3)
        self.assertEqual(sec["excluded_kp_count"], 1)
        items = self._all_items(sec)
        titles = [item["title"] for item in items]
        bodies = " ".join(item["body_md"] for item in items)
        # 空白砖 / 听原声碎句 / 纯标题砖 / code 砖 / 考前核心重点总览 全部剔除
        self.assertNotIn("空白砖", titles)
        self.assertNotIn("纯重复标题砖", titles)
        self.assertNotIn("yaml 代码实现", titles)
        self.assertNotIn("听原声", bodies)
        self.assertNotIn("本讲核心脉络与考查要求", titles)
        # 纯重复标题砖只保留一条
        squeeze = [item for item in items if item["raw_title"] == "定理 1：夹逼定理"]
        self.assertEqual(len(squeeze), 1)
        # 定义 / 定理 / 方法 / 易错 / 例题顺序与折叠标记
        group_keys = [group["key"] for group in sec["groups"]]
        self.assertEqual(group_keys, ["definition", "theorem", "method",
                                      "pitfall", "example"])
        by_key = {group["key"]: group for group in sec["groups"]}
        self.assertTrue(by_key["definition"]["items"])
        self.assertTrue(by_key["theorem"]["items"])
        self.assertTrue(by_key["example"]["items"])
        self.assertTrue(all(item["collapsible"] for item in by_key["example"]["items"]))
        # 通用考前暗示砖带上下文标题保留到易错组
        pitfall_titles = [item["title"] for item in by_key["pitfall"]["items"]]
        self.assertTrue(any(t.startswith("易错 · ") for t in pitfall_titles))
        # 证明思路挂到宿主条目折叠
        theorem = by_key["theorem"]["items"][0]
        self.assertTrue(theorem["proof_md"])
        self.assertIn("两端", theorem["proof_md"])
        self.assertNotIn("Proof Strategy", titles)
        # 讲次锚点格式为 日期 · 讲次 · #砖号，不露冗长文件名
        for item in items:
            self.assertNotIn(".bricks.json", item["anchor"])
            self.assertNotIn("demo_lecture", item["anchor"])
            self.assertRegex(item["anchor"], r"^\d{4}-\d{2}-\d{2} · .+ · #b\d+")

    def test_include_excluded_flag(self):
        data = self.digest(section_id="ch01-s01", include_excluded=True)
        sec = data["sections"][0]
        kp_ids = [kp["kp_id"] for kp in sec["kps"]]
        self.assertIn("kp-excl-01", kp_ids)
        self.assertEqual(sec["kp_total"], 4)
        self.assertEqual(sec["excluded_kp_count"], 0)

    def test_gap_marked_honestly_for_kp_and_empty_section(self):
        data = self.digest(chapter_id="ch01")
        self.assertEqual(data["scope"], "chapter")
        sections = {sec["section_id"]: sec for sec in data["sections"]}
        sec1 = sections["ch01-s01"]
        gap_kp = next(kp for kp in sec1["kps"] if kp["kp_id"] == "kp-no-brick")
        self.assertTrue(gap_kp["gap"])
        self.assertFalse(gap_kp["covered"])
        self.assertIn("教材 p.3", gap_kp["anchor"])
        self.assertIn("2026-09-07", gap_kp["anchor"])
        self.assertIn("gap_reason", gap_kp)
        self.assertEqual(sec1["gap_kp_count"], 1)
        self.assertFalse(sec1["gap"])
        # 整节无砖 → gap=true 且带教材页码/讲次说明
        sec3 = sections["ch01-s03"]
        self.assertTrue(sec3["gap"])
        self.assertEqual(sec3["item_count"], 0)
        self.assertEqual(sec3["kp_covered"], 0)
        self.assertEqual(sec3["kp_total"], 1)
        self.assertEqual(sec3["gap_kp_count"], 1)
        self.assertIn("教材 p.21", sec3["gap_note"])
        self.assertIn("2026-09-07", sec3["gap_note"])
        self.assertEqual(data["summary"]["gap_sections"], 1)

    def test_lecture_override_merged_for_linear_algebra_style_mislink(self):
        data = self.digest(section_id="ch01-s02")
        sec = data["sections"][0]
        kp = sec["kps"][0]
        self.assertTrue(kp["covered"])
        self.assertEqual(kp["lecture"]["date"], "2026-09-14")
        self.assertIn("2026-09-14", kp["anchor"])
        self.assertIn("#b001", kp["anchor"])
        self.assertIn("2026-09-14", [row["date"] for row in sec["lecture_anchors"]])
        items = self._all_items(sec)
        self.assertTrue(any("隐函数求导" in item["title"] for item in items))
        # 12 月显式教材锚点砖（第一章 §2 印刷页 15）归入本节并触发 12 月提示
        anchored = [item for item in items if item["lecture"]["date"] == "2026-12-10"]
        self.assertTrue(anchored)
        self.assertTrue(sec["has_december_lecture"])

    def test_printed_to_physical_page_conversion(self):
        data = self.digest(section_id="ch01-s01")
        self.assertEqual(data["textbook"]["page_offset"], -9)
        sec = data["sections"][0]
        self.assertEqual(sec["printed_page_start"], 1)
        self.assertEqual(sec["printed_page_end"], 10)
        self.assertEqual(sec["physical_page_start"], 10)
        self.assertEqual(sec["physical_page_end"], 19)
        link = sec["textbook_link"]
        self.assertEqual(link["page_offset"], -9)
        self.assertTrue(link["offset_verified"])
        self.assertEqual(link["printed_page_start"], link["physical_page_start"] - 9)
        # KP 缺物理页时按 offset 从印刷页推导（printed 3–5 → physical 12–14）
        kp = next(row for row in sec["kps"] if row["kp_id"] == "kp-calc-limits-01")
        self.assertEqual(kp["page"]["printed_page_start"], 3)
        self.assertEqual(kp["page"]["physical_page_start"], 12)
        self.assertEqual(kp["page"]["physical_page_end"], 14)

    def test_chapter_level_extra_kp_and_override_merged(self):
        km_path = self.paths["kp_sources"]
        km = load_json(km_path)
        extra = _kp("kp-extra-01", "自伴变换与对称矩阵", "core", "2026-09-07",
                    textbook={"chapter": "第一章", "section": "§2",
                              "printed_page_start": 12, "printed_page_end": 13})
        km["by_kp_id"]["kp-extra-01"] = extra
        save_json(km_path, km)
        tree_path = self.paths["knowledge_map_dir"] / "textbook_tree.json"
        tree = load_json(tree_path)
        tree["chapters"][0]["kp_ids"].append("kp-extra-01")
        save_json(tree_path, tree)
        ov_path = self.paths["knowledge_map_dir"] / "kp_lecture_overrides.json"
        ov = load_json(ov_path)
        ov["overrides"]["kp-extra-01"] = {
            "lecture_date": "2026-12-10",
            "lecture_dates": ["2026-12-10"],
            "lecture_title": "十二月复习",
            "reason": "错位讲次修正",
        }
        save_json(ov_path, ov)
        data = self.digest(chapter_id="ch01")
        extras = data["chapter_extra_kps"]
        self.assertEqual(len(extras), 1)
        row = extras[0]
        self.assertEqual(row["kp_id"], "kp-extra-01")
        self.assertEqual(row["lecture"]["date"], "2026-12-10")
        self.assertIn("2026-12-10", row["anchor"])
        self.assertEqual(data["summary"]["extra_kp_total"], 1)
        self.assertEqual(data["summary"]["extra_kp_covered"], 0)
        self.assertTrue(row["gap"])
        self.assertIn("教材 p.12", row["anchor"])
        # 树视图章级 kp_count 计入未归节 KP（章内 5 个节级 + 1 个未归节）
        tree_view = drill.tree_view(self.workspace, self.slug)
        ch = tree_view["chapters"][0]
        self.assertEqual(ch["kp_count"], 6)
        self.assertEqual(ch["extra_kp_count"], 1)
        self.assertTrue(ch["sections"][1]["has_december_lecture"])

    def test_digest_bad_params_raise(self):
        with self.assertRaises(ValueError):
            self.digest()
        with self.assertRaises(ValueError):
            self.digest(chapter_id="ch99")
        with self.assertRaises(ValueError):
            self.digest(section_id="ch99-s01")


class KpReadStateIsolationTests(KnowledgeViewBase):
    def test_read_state_isolated_from_mastery_and_drill_state(self):
        mastery_path = self.paths["mastery"]
        drill_state = self.wb / "plugin_data" / "study_pack" / "drill_state.json"
        mastery_before = mastery_path.read_bytes()
        drill_before = drill_state.read_bytes() if drill_state.is_file() else None

        res = drill.mark_kp_read(self.workspace, self.slug,
                                 section_id="ch01-s01", status="skimmed")
        self.assertEqual(res["read_status"], "skimmed")
        self.assertEqual(res["chapter_id"], "ch01")
        res2 = drill.mark_kp_read(self.workspace, self.slug,
                                  section_id="ch01-s02", status="flagged",
                                  viewed=False)
        self.assertEqual(res2["read_status"], "flagged")
        # 只记录浏览位置
        res3 = drill.mark_kp_read(self.workspace, self.slug,
                                  section_id="ch01-s01", status="")
        self.assertEqual(res3["read_status"], "skimmed")
        self.assertEqual(res3["last_viewed"]["section_id"], "ch01-s01")

        state_path = knowledge_view.read_state_path(self.workspace)
        self.assertTrue(state_path.is_file())
        payload = load_json(state_path)
        course = payload["courses"][self.slug]
        self.assertEqual(course["sections"]["ch01-s01"]["status"], "skimmed")
        self.assertEqual(course["sections"]["ch01-s02"]["status"], "flagged")
        self.assertEqual(course["last_viewed"]["section_id"], "ch01-s01")

        # 受保护状态零写入
        self.assertEqual(mastery_path.read_bytes(), mastery_before)
        if drill_before is None:
            self.assertFalse(drill_state.is_file())
        else:
            self.assertEqual(drill_state.read_bytes(), drill_before)

        state = drill.kp_read_state(self.workspace, self.slug)
        self.assertEqual(state["skimmed_sections"], ["ch01-s01"])
        self.assertEqual(state["flagged_sections"], ["ch01-s02"])
        self.assertEqual(state["last_viewed"]["section_id"], "ch01-s01")

    def test_mark_kp_read_validation(self):
        with self.assertRaises(ValueError):
            drill.mark_kp_read(self.workspace, self.slug,
                               section_id="", status="skimmed")
        with self.assertRaises(ValueError):
            drill.mark_kp_read(self.workspace, self.slug,
                               section_id="ch01-s01", status="bogus")
        with self.assertRaises(ValueError):
            drill.mark_kp_read(self.workspace, self.slug,
                               section_id="ch99-s01", status="skimmed")

    def test_tree_view_exposes_kp_count_read_status_and_continue(self):
        drill.mark_kp_read(self.workspace, self.slug,
                           section_id="ch01-s01", status="skimmed")
        tree = drill.tree_view(self.workspace, self.slug)
        self.assertTrue(tree["has_tree"])
        ch = tree["chapters"][0]
        self.assertEqual(ch["skimmed_sections"], 1)
        self.assertEqual(ch["flagged_sections"], 0)
        self.assertEqual(ch["read_status"], "partial")
        # 有效 KP 数：剔除 excluded（sec1 4 个 KP 中 1 个 excluded → 3）
        self.assertEqual(ch["sections"][0]["kp_count"], 3)
        self.assertEqual(ch["sections"][0]["kp_total"], 4)
        self.assertEqual(ch["kp_count"], 5)
        self.assertEqual(ch["sections"][0]["read_status"], "skimmed")
        self.assertEqual(ch["sections"][1]["read_status"], "unseen")
        self.assertTrue(ch["sections"][0]["skimmed"])
        # 新旧字段兼容
        for legacy in ("practice_total", "answer_total", "done", "wrong_open",
                       "mastery", "progress_pct", "recommended", "exam_count"):
            self.assertIn(legacy, ch["sections"][0])
        self.assertTrue(ch["sections"][0]["recommended"])
        # 继续顺过知识点指向最后浏览节；默认回落到默认展开章第一节
        self.assertEqual(tree["kp_continue"]["section_id"], "ch01-s01")
        self.assertFalse(tree["kp_continue"]["fallback"])
        self.assertEqual(tree["kp_read"]["skimmed"], 1)
        self.assertEqual(tree["kp_read"]["total_sections"], 3)
        # 全部标记已过后章节聚合状态为 skimmed
        for sid in ("ch01-s02", "ch01-s03"):
            drill.mark_kp_read(self.workspace, self.slug, section_id=sid,
                               status="skimmed", viewed=False)
        tree2 = drill.tree_view(self.workspace, self.slug)
        self.assertEqual(tree2["chapters"][0]["read_status"], "skimmed")
        self.assertEqual(tree2["chapters"][0]["skimmed_sections"], 3)


class KpRoutesAndFrontendTests(KnowledgeViewBase):
    def test_routes_and_manifest(self):
        data = routes.get_drill_kp_digest(
            self.workspace, None, {"course": [self.slug],
                                   "section_id": ["ch01-s01"]})
        self.assertTrue(data["ok"])
        self.assertEqual(data["sections"][0]["section_id"], "ch01-s01")
        chapter = routes.get_drill_kp_digest(
            self.workspace, None, {"course": [self.slug],
                                   "chapter_id": ["ch01"],
                                   "include_excluded": ["1"]})
        self.assertEqual(chapter["scope"], "chapter")
        self.assertTrue(chapter["include_excluded"])
        self.assertEqual(len(chapter["sections"]), 3)
        posted = routes.post_drill_kp_read(
            self.workspace, {"course": self.slug, "section_id": "ch01-s01",
                             "status": "flagged"}, None)
        self.assertTrue(posted["ok"])
        self.assertEqual(posted["read_status"], "flagged")
        state = routes.get_drill_kp_read_state(
            self.workspace, None, {"course": [self.slug]})
        self.assertIn("ch01-s01", state["flagged_sections"])
        with self.assertRaises(ValueError):
            routes.get_drill_kp_digest(self.workspace, None, {"course": [""]})
        manifest = load_json(ROOT / "registry" / "bundles" / "study_pack"
                             / "plugin.json")
        self.assertEqual(manifest["version"], "2.3.0")
        routes_map = {h["path"]: h for h in manifest["api_handlers"]}
        self.assertEqual(routes_map["/api/drill/kp_digest"]["handler"],
                         "get_drill_kp_digest")
        self.assertEqual(routes_map["/api/drill/kp_read_state"]["handler"],
                         "get_drill_kp_read_state")
        self.assertEqual(routes_map["/api/drill/kp_read"]["method"], "POST")
        self.assertEqual(routes_map["/api/drill/kp_read"]["handler"],
                         "post_drill_kp_read")

    def test_frontend_kp_reader_contract(self):
        base = ROOT / "registry" / "bundles" / "study_pack" / "web"
        reader = (base / "kp_reader.js").read_text(encoding="utf-8")
        recall = (base / "recall.js").read_text(encoding="utf-8")
        drill_ui = (base / "drill_ui.js").read_text(encoding="utf-8")
        self.assertTrue((base / "kp_reader.js").is_file())
        for token in (
                ".panel.kp-reader-mode #sp-sprint-header",
                ".panel.kp-reader-mode #sp-sprint-build",
                ".panel.kp-reader-mode #sp-pills",
                ".panel.kp-reader-mode #sp-recall-card",
                "kp-reader-mode", "精简速览", "自测遮罩",
                "标记已过并下一节", "标为待回头看", "刷本节对应题 →",
                "打开教材", "精简 CheatSheet", "回放 / 讲义原文",
                "点击揭晓", "kp-conclusion", "kp-quiz",
                "范围外/略讲 · 供查阅", "自测遮罩",
                "ArrowLeft", "ArrowRight", "Escape",
                "data-kp-mask", "data-kp-mark-next", "data-kp-flag",
                "data-kp-drill", "data-kp-goto", "kp-toc"):
            self.assertIn(token, reader, token)
        for token in ("openKpReader", "kp_reader.js", "/api/drill/kp_digest",
                      "/api/drill/kp_read", "FolioForgeKpReader"):
            self.assertIn(token, recall + reader, token)
        for token in ("过知识点", "刷本章", "刷本节", "继续顺过知识点",
                      "含 12 月讲义", "本章待归节", "搜知识库",
                      "回到对应知识点", "data-kp-chapter", "data-kp-section",
                      "data-kp-continue", "data-kp-from-drill",
                      "回到对应知识点/讲义"):
            self.assertIn(token, drill_ui, token)
        for token in ("data-kp-filter", "仅未读", "仅薄弱或错题",
                      "kp-prog-track", "kp-item-focus", "kp-kbd-popover",
                      "isTypingTarget", "hasOpenModal"):
            self.assertIn(token, reader, token)
        # recall.js 不得把大弹窗逻辑塞进 kp_reader 之外的模块
        self.assertNotIn("kp_digest", drill_ui)


if __name__ == "__main__":
    unittest.main()
