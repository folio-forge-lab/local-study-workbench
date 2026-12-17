# -*- coding: utf-8 -*-
"""契约模型：加载、校验、默认值兼容与 demo 数据一致性。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.contracts import (  # noqa: E402
    BrickMastery,
    BricksFile,
    ContractError,
    CourseBinding,
    DdlItem,
    KpSourceMap,
    MasteryRecord,
    NotifyQueue,
    QuestionItem,
    SessionIndexEntry,
    UpstreamSource,
    load_bricks_file,
    load_course_bindings,
    load_ddls,
    load_kp_sources,
    load_mastery,
    load_notify_queue,
    load_question_bank,
    load_watch_events,
    load_watch_rules,
    normalize_status,
    normalize_watch_rules,
    validate_slug,
)

DEMO = ROOT / "examples" / "demo_workspace"


class CourseBindingTests(unittest.TestCase):
    def test_demo_courses_bind_multiple_sources(self) -> None:
        bindings = load_course_bindings(DEMO / "courses.json")
        self.assertEqual([item.course_slug for item in bindings],
                         ["calculus-1", "intro-cs"])
        calculus = bindings[0]
        kinds = {source.source_id: source.kind for source in calculus.sources}
        self.assertEqual(kinds, {
            "calc-lecture": "lecture",
            "calc-recitation": "recitation",
        })
        self.assertEqual(len(calculus.enabled_sources()), 2)
        self.assertEqual(calculus.textbook["page_offset"], 12)
        self.assertFalse(calculus.archived)
        self.assertIn("archived", calculus.to_dict())
        archived = CourseBinding.from_dict({
            "course_slug": "demo", "archived": True,
            "sources": [{"source_id": "s1", "kind": "lecture",
                         "layout": "flat_dir", "root": "x"}],
        })
        self.assertTrue(archived.archived)
        self.assertTrue(archived.to_dict()["archived"])

    def test_binding_rejects_unknown_layout(self) -> None:
        binding = CourseBinding.from_dict({
            "course_slug": "demo",
            "sources": [{
                "source_id": "src-1", "kind": "lecture",
                "layout": "remote", "root": "x", "prefix": "P",
            }],
        })
        with self.assertRaises(ContractError):
            binding.validate()

    def test_core_output_requires_prefix(self) -> None:
        binding = CourseBinding.from_dict({
            "course_slug": "demo",
            "sources": [{
                "source_id": "src-1", "kind": "lecture",
                "layout": "core_output", "root": "x",
            }],
        })
        with self.assertRaises(ContractError):
            binding.validate()

    def test_slug_validation(self) -> None:
        self.assertEqual(validate_slug("calculus-1"), "calculus-1")
        for bad in ("../evil", "Calculus", "-x", "a b", ""):
            with self.assertRaises(ContractError):
                validate_slug(bad)


class SessionIndexTests(unittest.TestCase):
    def test_demo_sessions_index_entries(self) -> None:
        data = json.loads(
            (DEMO / "courses" / "calculus-1" / "sessions_index.json")
            .read_text(encoding="utf-8"))
        entries = [SessionIndexEntry.from_dict(item) for item in data["sessions"]]
        for entry in entries:
            entry.validate()
        self.assertEqual(len(entries), 3)
        self.assertEqual({entry.layout for entry in entries},
                         {"core_output", "flat_dir"})
        recitation = next(entry for entry in entries
                          if entry.source_kind == "recitation")
        self.assertEqual(recitation.lecture_date, "2026-09-10")
        self.assertEqual(recitation.section, "第1-2节")
        self.assertTrue(recitation.bricks_file.endswith(".bricks.json"))

    def test_entry_defaults_tolerate_unknown_fields(self) -> None:
        entry = SessionIndexEntry.from_dict({
            "session_id": "s1", "source_id": "src", "layout": "flat_dir",
            "future_field": {"anything": True},
        })
        entry.validate()
        self.assertEqual(entry.status, "ok")
        self.assertEqual(entry.warnings, [])
        with self.assertRaises(ContractError):
            SessionIndexEntry.from_dict(
                {"source_id": "src", "layout": "flat_dir"}).validate()


class BricksTests(unittest.TestCase):
    def test_demo_bricks_file(self) -> None:
        bricks = load_bricks_file(
            DEMO / "courses" / "calculus-1" / "bricks"
            / "2026-09-07_limits.bricks.json")
        self.assertEqual(bricks.brick_count, 4)
        self.assertEqual(len(bricks.bricks), 4)
        first = bricks.bricks[0]
        self.assertEqual(first.brick_id, "2026-09-07_limits#b001")
        self.assertTrue(first.kp_hints)
        self.assertTrue(first.video_ref.original_name.endswith(".mp4"))
        self.assertTrue(first.corner_cases[0].guard_tip)

    def test_brick_count_mismatch_rejected(self) -> None:
        data = json.loads(
            (DEMO / "courses" / "calculus-1" / "bricks"
             / "2026-09-07_limits.bricks.json").read_text(encoding="utf-8"))
        data["brick_count"] = 99
        with self.assertRaises(ContractError):
            BricksFile.from_dict(data).validate()


class MasteryTests(unittest.TestCase):
    def test_demo_mastery(self) -> None:
        mastery = load_mastery(
            DEMO / "courses" / "calculus-1" / "mastery.json")
        self.assertEqual(len(mastery.bricks), 3)
        self.assertEqual(mastery.bricks["2026-09-07_limits#b001"].status, "green")

    def test_status_normalization_and_defaults(self) -> None:
        self.assertEqual(normalize_status("红"), "red")
        self.assertEqual(normalize_status("已掌握"), "green")
        self.assertIsNone(normalize_status("purple"))
        record = MasteryRecord.from_dict({"status": "黄"})
        self.assertEqual(record.status, "yellow")
        self.assertEqual(record.ease_factor, 2.5)
        self.assertEqual(record.interval_days, 0.0)
        with self.assertRaises(ContractError):
            MasteryRecord.from_dict({"status": "purple"})
        empty = BrickMastery.from_dict({"bricks": {}})
        empty.validate()

    def test_unknown_record_fields_ignored(self) -> None:
        record = MasteryRecord.from_dict({
            "status": "red", "future_counter": 7, "ease_factor": 0.1,
        })
        self.assertEqual(record.ease_factor, 1.3)


class DdlTests(unittest.TestCase):
    def test_demo_ddls(self) -> None:
        items = load_ddls(DEMO / "ddls.json")
        self.assertEqual([item.id for item in items], [1, 2, 3, 4])
        self.assertEqual(items[0].status, "completed")
        self.assertEqual(items[3].kind, "event")
        self.assertEqual(items[3].place, "Demo Hall 101")
        self.assertTrue(items[1].due_confirmed)

    def test_invalid_status_rejected(self) -> None:
        with self.assertRaises(ContractError):
            DdlItem.from_dict(
                {"id": 9, "title": "x", "status": "unknown"}).validate()
        with self.assertRaises(ContractError):
            DdlItem.from_dict({"id": 0, "title": "x"}).validate()


class WatchTests(unittest.TestCase):
    def test_watch_events(self) -> None:
        events = load_watch_events(DEMO / "watch_events.json")
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0].status, "confirmed")
        self.assertEqual(events[0].ddl_id, 2)
        self.assertIsNone(events[1].ddl_id)
        self.assertEqual(events[1].matched_keywords, ["exam"])

    def test_watch_rules_defaults(self) -> None:
        rules = load_watch_rules(DEMO / "watch_rules.json")
        self.assertFalse(rules["enabled"])
        self.assertEqual(rules["timeout_sec"], 10)
        minimal = normalize_watch_rules({"targets": [{"name": "t", "url": "u"}]})
        self.assertFalse(minimal["enabled"])
        self.assertTrue(minimal["notify"])
        self.assertEqual(minimal["keywords"], [])
        self.assertEqual(minimal["targets"][0]["course"], "")


class NotifyTests(unittest.TestCase):
    def test_demo_queue(self) -> None:
        queue = load_notify_queue(DEMO / "notify_queue.json")
        self.assertEqual(queue.version, 1)
        self.assertEqual(len(queue.items), 2)
        self.assertEqual({item.status for item in queue.items},
                         {"sent", "pending"})
        self.assertEqual(queue.items[1].sender_opts, {"timeout": 30})

    def test_duplicate_ids_rejected(self) -> None:
        queue = NotifyQueue.from_dict({
            "version": 1,
            "items": [{"id": "a", "content": "1"}, {"id": "a", "content": "2"}],
        })
        with self.assertRaises(ContractError):
            queue.validate()


class KpSourceTests(unittest.TestCase):
    def test_demo_offset_mapping(self) -> None:
        kp_map = load_kp_sources(
            DEMO / "courses" / "calculus-1" / "knowledge_map" / "kp_sources.json")
        self.assertEqual(kp_map.textbook_page_offset, 12)
        self.assertEqual(kp_map.printed_page(39), 51)
        self.assertIn("+ 12", kp_map.offset_formula)
        entry = kp_map.by_kp_id["kp-calc-limits-01"]
        kinds = {source["kind"] for source in entry["sources"]}
        self.assertEqual(kinds, {"textbook", "lecture", "recitation"})
        self.assertEqual(kp_map.coverage_summary["total_kps"], 3)

    def test_skeleton_defaults(self) -> None:
        kp_map = KpSourceMap.from_dict({"course_slug": "demo"})
        kp_map.validate()
        self.assertEqual(kp_map.textbook_page_offset, 0)
        self.assertIn("+ 0", kp_map.to_dict()["offset_formula"])


class QuestionBankTests(unittest.TestCase):
    def test_demo_bank_has_three_level_hints(self) -> None:
        bank = load_question_bank(
            DEMO / "courses" / "calculus-1" / "bank" / "question_bank.json")
        self.assertEqual(len(bank.questions), 3)
        for question in bank.questions:
            self.assertEqual(len(question.hints), 3)
            self.assertTrue(question.stem_md.strip())
        self.assertEqual(bank.questions[0].tags, ["limits", "epsilon-delta"])

    def test_hints_padded_and_difficulty_checked(self) -> None:
        question = QuestionItem.from_dict({
            "question_id": "q-x", "stem_md": "题干", "hints": ["只有一级"],
        })
        self.assertEqual(question.hints, ["只有一级", "", ""])
        question.validate()
        with self.assertRaises(ContractError):
            QuestionItem.from_dict({
                "question_id": "q-y", "stem_md": "题干", "difficulty": 9,
            }).validate()


if __name__ == "__main__":
    unittest.main()
