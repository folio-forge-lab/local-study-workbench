# -*- coding: utf-8 -*-
"""Wave 2B：结构化早报数据与 study_pack 实时薄弱点聚合（离线、虚拟演示数据）。"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import datetime
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json, snapshot  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.planner import brief as brief_mod  # noqa: E402
from src.planner.brief import build_brief, build_brief_data  # noqa: E402
from src.web.server import create_web_server  # noqa: E402
from src.web.weakness_summary import build_weakness_payload  # noqa: E402
from plugins.study_pack import weakness as sp_weakness  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def _sample_snapshot() -> dict:
    return {
        "schema_version": "1.0",
        "generated_at": "2027-01-01T12:00:00+08:00",
        "updated_at": "2027-01-01T12:00:00+08:00",
        "available": True,
        "subjects": [{
            "course_id": "STATIC-1",
            "course_slug": "static-subject",
            "course_name": "静态科目甲",
            "weak_points": [{
                "kp": "静态知识点",
                "wrong_count": 3,
                "attempts": 4,
                "accuracy": 0.25,
                "mistake_summary": "静态摘要",
                "last_practiced_at": "2027-01-01T10:00:00",
            }],
        }],
    }


class BriefDataTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.now = datetime(2027, 1, 2, 9, 0)
        # 归档 intro-cs：其 DDL / 冲刺 / 考试均应被隐藏。
        courses = load_json(self.wb / "courses.json")
        for row in courses["courses"]:
            if row["course_slug"] == "intro-cs":
                row["archived"] = True
                row["archive_status"] = "completed"
                row["archived_at"] = "2027-01-01 18:00"
                row["archived_by"] = "tester"
            else:
                row["display_name"] = "演练课A"
        save_json(self.wb / "courses.json", courses)
        rows = load_json(self.wb / "ddls.json")
        rows += [
            {"id": 101, "course": "calculus-1", "title": "演练逾期作业",
             "due": "2027-01-01 10:00", "status": "pending",
             "time_precision": "exact"},
            {"id": 102, "course": "calculus-1", "title": "演练24小时作业",
             "due": "2027-01-02 20:00", "status": "pending",
             "time_precision": "exact"},
            {"id": 103, "course": "calculus-1", "title": "演练7天内作业",
             "due": "2027-01-05 12:00", "status": "pending",
             "time_precision": "exact"},
            {"id": 104, "course": "calculus-1", "title": "演练之后作业",
             "due": "2027-01-20 12:00", "status": "pending",
             "time_precision": "exact"},
            {"id": 105, "course": "calculus-1", "title": "演练待核验作业",
             "due": "2027-01-02 12:00", "status": "pending_confirm",
             "time_precision": "exact"},
            {"id": 106, "course": "intro-cs", "title": "演练归档隐藏作业",
             "due": "2027-01-02 12:00", "status": "pending",
             "time_precision": "exact"},
            {"id": 107, "course": "calculus-1", "title": "演练忽略作业",
             "due": "2027-01-02 12:00", "status": "ignored",
             "time_precision": "exact"},
            {"id": 108, "course": "calculus-1", "title": "期末考试（演练）",
             "start_at": "2027-01-08 09:00", "due": "2027-01-08 11:00",
             "kind": "event", "place": "演示楼101", "status": "pending",
             "time_precision": "exact"},
            {"id": 109, "course": "calculus-1", "title": "期末考试（演练待核验）",
             "kind": "event", "due": "2027-01-09 10:00",
             "status": "pending_confirm", "time_precision": "exact"},
        ]
        save_json(self.wb / "ddls.json", rows)
        events = load_json(self.wb / "watch_events.json")
        events["events"].append({
            "event_id": "evt-demo-ignored", "target": "Demo Notices",
            "course": "calculus-1", "title": "已忽略事件（演练）",
            "url": "", "summary": "", "published_at": "2027-01-01",
            "detected_at": "2027-01-01 10:00:00", "status": "ignored",
            "matched_keywords": [], "ddl_id": None, "due": "",
        })
        save_json(self.wb / "watch_events.json", events)

    def test_build_brief_data_structure_buckets_archive_pending_and_readonly(
            self) -> None:
        before = snapshot(self.wb)
        data = build_brief_data(self.wb, now=self.now)
        self.assertEqual(snapshot(self.wb), before,
                         "build_brief_data 必须只读，不得写入工作区")

        for key in ("exams", "buckets", "sprints", "events", "archive",
                    "pending_confirm_count", "generated_at", "date",
                    "weekday", "counts"):
            self.assertIn(key, data)
        self.assertTrue(data["ok"])
        self.assertEqual(data["date"], "2027-01-02")
        self.assertEqual(data["weekday"], "周六")

        # Workspace 对象与路径调用结果一致。
        by_obj = build_brief_data(Workspace.open(self.wb), now=self.now)
        self.assertEqual(by_obj["counts"], data["counts"])
        self.assertEqual([row["slug"] for row in by_obj["sprints"]],
                         [row["slug"] for row in data["sprints"]])

        # 活跃冲刺：归档课程隐藏，仅保留活跃课程。
        self.assertEqual([row["slug"] for row in data["sprints"]],
                         ["calculus-1"])
        self.assertEqual(data["sprints"][0]["name"], "演练课A")

        # 归档过滤信息。
        archive = data["archive"]
        self.assertEqual(archive["hidden_slugs"], ["intro-cs"])
        self.assertEqual(archive["hidden_count"], 1)
        self.assertEqual(archive["hidden_courses"][0]["slug"], "intro-cs")
        self.assertEqual(archive["hidden_courses"][0]["archive_reason"],
                         "completed")

        # 活跃考试：含倒计时 / 时间 / 地点；归档与 pending_confirm 排除。
        self.assertEqual([row["slug"] for row in data["exams"]],
                         ["calculus-1"])
        exam = data["exams"][0]
        self.assertEqual(exam["date"], "2027-01-08")
        self.assertEqual(exam["days_left"], 6)
        self.assertEqual(exam["countdown_days"], 6)
        self.assertEqual(exam["time_text"], "09:00–11:00")
        self.assertEqual(exam["place"], "演示楼101")
        self.assertEqual(exam["id"], 108)
        self.assertNotIn(109, exam["todo_ids"])
        self.assertEqual(exam["review_mode"], "written")

        # DDL 四档分桶；pending_confirm / ignored / 归档课程 DDL 全部排除。
        buckets = data["buckets"]
        ids = {key: [int(row["id"]) for row in items]
               for key, items in buckets.items()}
        self.assertIn(101, ids["overdue"])
        self.assertIn(102, ids["within_24h"])
        self.assertIn(103, ids["within_7d"])
        self.assertIn(108, ids["within_7d"])
        self.assertIn(104, ids["later"])
        all_ids = {item for values in ids.values() for item in values}
        for excluded in (105, 106, 107, 109):
            self.assertNotIn(excluded, all_ids)

        # 待确认计数与最近事件（ignored 事件不出现）。
        self.assertEqual(data["pending_confirm_count"], 2)
        event_ids = [event["event_id"] for event in data["events"]]
        self.assertIn("evt-demo-0001", event_ids)
        self.assertIn("evt-demo-0002", event_ids)
        self.assertNotIn("evt-demo-ignored", event_ids)
        self.assertLessEqual(len(data["events"]), 5)

    def test_build_brief_renders_directly_from_brief_data(self) -> None:
        data = build_brief_data(self.wb, now=self.now)
        custom = copy.deepcopy(data)
        custom["sprints"] = [{
            "slug": "custom-sprint", "name": "自定义冲刺课程（演练）",
            "selected": 1, "top": ["自定义冲刺块"], "built": True,
            "counts": {"red": 1, "yellow": 0, "green": 0, "unrated": 0},
        }]
        custom["buckets"] = {
            "overdue": [], "within_24h": [],
            "within_7d": [{
                "id": 901, "title": "来自结构化数据的作业",
                "due": "2027-01-05 12:00", "course": "演练课A",
                "kind": "",
            }],
            "later": [],
        }
        custom["events"] = [{
            "event_id": "evt-custom", "title": "来自结构化数据的事件",
            "url": "", "due": "",
        }]
        writes: list[bool] = []

        def fake_build(*args, **kwargs):
            writes.append(True)
            return custom

        with mock.patch.object(brief_mod, "build_brief_data",
                               side_effect=fake_build), \
                mock.patch.object(brief_mod, "bucketize",
                                  side_effect=AssertionError("不应重复分桶")), \
                mock.patch.object(brief_mod, "_course_sprints",
                                  side_effect=AssertionError("不应重复冲刺")), \
                mock.patch.object(brief_mod, "_recent_events",
                                  side_effect=AssertionError("不应重复事件")):
            result = build_brief(self.wb, date="2027-01-02",
                                 now=self.now)
        self.assertEqual(len(writes), 1)
        markdown = Path(result["paths"]["markdown"]).read_text(
            encoding="utf-8")
        self.assertIn("# 晨间复习简报 · 2027-01-02 周六", markdown)
        self.assertIn("自定义冲刺课程（演练）", markdown)
        self.assertIn("自定义冲刺块", markdown)
        self.assertIn("来自结构化数据的作业", markdown)
        self.assertIn("来自结构化数据的事件", markdown)
        self.assertNotIn("Calculus I (Demo)", markdown)
        self.assertEqual(result["counts"]["courses"], 1)
        self.assertEqual(result["counts"]["within_7d"], 1)
        self.assertEqual(result["counts"]["events"], 1)
        self.assertEqual(set(result), {
            "ok", "task", "date", "weekday", "paths", "counts", "weather",
            "html_degraded",
        })

    def test_brief_data_handles_missing_and_corrupt_ddls(self) -> None:
        (self.wb / "ddls.json").write_text("{broken", encoding="utf-8")
        data = build_brief_data(self.wb, now=self.now)
        self.assertEqual(data["pending_confirm_count"], 0)
        self.assertEqual(data["buckets"], {
            "overdue": [], "within_24h": [], "within_7d": [], "later": []})


class LiveWeaknessTests(unittest.TestCase):
    """mastery + wrong_book + review_state 合成夹具（全部虚拟演示数据）。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.now = datetime(2027, 1, 2, 9, 0)
        self._write_fixture()

    def _write_fixture(self) -> None:
        courses = load_json(self.wb / "courses.json")
        for row in courses["courses"]:
            if row["course_slug"] == "calculus-1":
                row["display_name"] = "演练课A"
            elif row["course_slug"] == "intro-cs":
                row["display_name"] = "演练课B"
        save_json(self.wb / "courses.json", courses)

        # 演练课A：低掌握度砖块 + 高频错题 + 机试/根因状态。
        _write_json(self.wb / "courses" / "calculus-1" / "bricks"
                    / "bricks_index.json", {
                        "lectures": [{
                            "lecture_stem": "演示讲次",
                            "bricks": [
                                {"brick_id": "b1", "title": "演练知识点一"},
                                {"brick_id": "b2", "title": "演练知识点二"},
                                {"brick_id": "b3", "title": "演练知识点三"},
                            ],
                        }],
                    })
        _write_json(self.wb / "courses" / "calculus-1" / "mastery.json", {
            "schema_version": "1.0",
            "updated_at": "2027-01-01T20:00:00+08:00",
            "bricks": {
                "b1": {
                    "status": "red", "wrong_count": 3, "lookup_count": 4,
                    "due_at": "2027-01-01 09:00", "course_id": "DEMO-ALPHA",
                    "last_reviewed_at": "2026-12-30T10:00:00+08:00",
                },
                "b2": {
                    "status": "yellow", "wrong_count": 1, "lookup_count": 2,
                    "due_at": "2027-01-05 09:00", "course_id": "DEMO-ALPHA",
                    "last_reviewed_at": "2026-12-31T10:00:00+08:00",
                },
                "b3": {
                    "status": "green", "wrong_count": 0, "lookup_count": 5,
                    "due_at": "2027-01-20 09:00", "course_id": "DEMO-ALPHA",
                },
            },
        })
        _write_json(self.wb / "courses" / "calculus-1" / "bank"
                    / "wrong_book.json", {
                        "schema_version": "1.0",
                        "course_slug": "calculus-1",
                        "updated_at": "2027-01-01T20:10:00+08:00",
                        "items": [
                            {"question_id": "q-demo-1", "title": "演练错题主题",
                             "chapter": "演练章节", "wrong_count": 4,
                             "attempts": 5, "status": "red",
                             "note": "符号易错",
                             "last_wrong_at": "2027-01-01 20:00"},
                            {"question_id": "q-demo-2", "title": "已掌握错题",
                             "wrong_count": 2, "status": "mastered"},
                        ],
                    })
        # 演练课B：一条低掌握度砖块。
        _write_json(self.wb / "courses" / "intro-cs" / "mastery.json", {
            "schema_version": "1.0",
            "updated_at": "2027-01-01T19:00:00+08:00",
            "bricks": {
                "b-intro": {
                    "status": "red", "wrong_count": 2, "lookup_count": 2,
                    "due_at": "2027-01-01 08:00",
                },
            },
        })
        _write_json(self.wb / "courses" / "intro-cs" / "bank"
                    / "wrong_book.json", {"items": []})
        _write_json(self.wb / "plugin_data" / "study_pack"
                    / "review_state.json", {
                        "schema_version": "1.0",
                        "updated_at": "2027-01-01T21:00:00+08:00",
                        "courses": {
                            "calculus-1": {
                                "independent": {
                                    "checklist": [
                                        {"id": "c-1", "text": "演练事项",
                                         "done": False},
                                        {"id": "c-2", "text": "已完成事项",
                                         "done": True},
                                    ],
                                    "resources": [],
                                },
                                "coding": {
                                    "problems": {
                                        "oj-1": "redo",
                                        "oj-2": "hint_ac",
                                        "oj-3": "independent_ac",
                                    },
                                    "hint_levels": {},
                                    "root_causes": {
                                        "brick:b1": {
                                            "verdict": "",
                                            "tags": ["边界特判"],
                                            "updated_at":
                                                "2027-01-01T20:30:00+08:00",
                                        },
                                        "wrong:q-demo-1": {
                                            "verdict": "WA",
                                            "tags": ["题意漏读"],
                                            "updated_at":
                                                "2027-01-01T20:40:00+08:00",
                                        },
                                    },
                                },
                            },
                        },
                    })

    def test_live_payload_combines_mastery_wrong_book_and_review_state(
            self) -> None:
        payload = sp_weakness.build_live_weakness_payload(
            Workspace.open(self.wb), now=self.now)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["available"])
        self.assertEqual(payload["source"], "live")
        self.assertEqual(payload["message"], "")
        self.assertEqual(payload["summary"], {"subjects": 2,
                                              "weak_points": 6})
        self.assertEqual({row["course_slug"] for row in payload["subjects"]},
                         {"calculus-1", "intro-cs"})

        alpha = next(row for row in payload["subjects"]
                     if row["course_slug"] == "calculus-1")
        self.assertEqual(alpha["course_name"], "演练课A")
        self.assertEqual(alpha["course_id"], "DEMO-ALPHA")
        points = {point["kp"]: point for point in alpha["weak_points"]}
        self.assertEqual(set(points), {
            "演练知识点一", "演练知识点二", "演练错题主题", "oj-1", "oj-2",
        })
        # 按 wrong_count 降序：高频错题主题首位。
        self.assertEqual(alpha["weak_points"][0]["kp"], "演练错题主题")

        wrong_point = points["演练错题主题"]
        self.assertEqual(wrong_point["wrong_count"], 4)
        self.assertEqual(wrong_point["attempts"], 5)
        self.assertEqual(wrong_point["accuracy"], 0.2)
        self.assertEqual(wrong_point["accuracy_percent"], 20.0)
        self.assertIn("wrong_book", wrong_point["sources"])
        self.assertIn("符号易错", wrong_point["mistake_summary"])
        self.assertIn("章节", wrong_point["mistake_summary"])
        self.assertIn("WA", wrong_point["mistake_summary"])
        self.assertIn("题意漏读", wrong_point["mistake_summary"])

        red_point = points["演练知识点一"]
        self.assertEqual(red_point["wrong_count"], 3)
        self.assertEqual(red_point["attempts"], 4)
        self.assertEqual(red_point["accuracy"], 0.25)
        self.assertIn("mastery", red_point["sources"])
        self.assertIn("掌握度：红", red_point["mistake_summary"])
        self.assertIn("边界特判", red_point["mistake_summary"])
        self.assertEqual(red_point["brick_id"], "b1")
        self.assertEqual(red_point["due_at"], "2027-01-01 09:00")

        yellow_point = points["演练知识点二"]
        self.assertEqual(yellow_point["wrong_count"], 1)
        self.assertEqual(yellow_point["accuracy"], 0.5)
        self.assertNotIn("演练知识点三", points)
        self.assertNotIn("已掌握错题", points)

        redo = points["oj-1"]
        self.assertEqual(redo["coding_state"], "redo")
        self.assertIn("review_state", redo["sources"])
        self.assertIn("待重敲", redo["mistake_summary"])
        hint = points["oj-2"]
        self.assertEqual(hint["coding_state"], "hint_ac")
        self.assertIn("看提示 AC", hint["mistake_summary"])

        stats = alpha["stats"]
        self.assertEqual(stats["mastery"], 2)
        self.assertEqual(stats["wrong_book"], 1)
        self.assertEqual(stats["review_state"], 2)
        self.assertEqual(stats["due_review"], 1)
        self.assertEqual(stats["overdue_review"], 1)
        self.assertEqual(stats["upcoming_review"], 1)
        self.assertEqual(stats["independent_open"], 1)
        self.assertEqual(stats["independent_done"], 1)
        self.assertEqual(alpha["due_review_count"], 1)
        self.assertEqual(alpha["upcoming_review_count"], 1)
        self.assertEqual(alpha["review_pressure"], 2)
        self.assertEqual(alpha["wrong_items_count"], 1)
        self.assertTrue(alpha["updated_at"])

        beta = next(row for row in payload["subjects"]
                    if row["course_slug"] == "intro-cs")
        self.assertEqual(beta["course_name"], "演练课B")
        self.assertEqual([point["kp"] for point in beta["weak_points"]],
                         ["b-intro"])
        self.assertEqual(beta["weak_points"][0]["wrong_count"], 2)
        self.assertEqual(beta["stats"]["overdue_review"], 1)

    def test_live_excludes_archived_courses_and_pending_confirm_items(
            self) -> None:
        courses = load_json(self.wb / "courses.json")
        for row in courses["courses"]:
            if row["course_slug"] == "intro-cs":
                row["archived"] = True
                row["archive_status"] = "completed"
        save_json(self.wb / "courses.json", courses)
        wrong = load_json(self.wb / "courses" / "calculus-1" / "bank"
                          / "wrong_book.json")
        wrong["items"].append({
            "question_id": "q-pending", "title": "待核验错题主题",
            "wrong_count": 3, "status": "pending_confirm",
        })
        save_json(self.wb / "courses" / "calculus-1" / "bank"
                  / "wrong_book.json", wrong)

        payload = sp_weakness.build_live_weakness_payload(
            Workspace.open(self.wb), now=self.now)
        self.assertTrue(payload["available"])
        self.assertEqual([row["course_slug"] for row in payload["subjects"]],
                         ["calculus-1"])
        points = {point["kp"] for point in
                  payload["subjects"][0]["weak_points"]}
        self.assertNotIn("待核验错题主题", points)
        self.assertNotIn("b-intro", points)

    def test_live_empty_state_without_weak_data(self) -> None:
        _write_json(self.wb / "courses" / "calculus-1" / "mastery.json",
                    {"schema_version": "1.0", "bricks": {}})
        _write_json(self.wb / "courses" / "calculus-1" / "bank"
                    / "wrong_book.json", {"items": []})
        _write_json(self.wb / "courses" / "intro-cs" / "mastery.json",
                    {"schema_version": "1.0", "bricks": {}})
        _write_json(self.wb / "courses" / "intro-cs" / "bank"
                    / "wrong_book.json", {"items": []})
        state_file = (self.wb / "plugin_data" / "study_pack"
                      / "review_state.json")
        if state_file.is_file():
            state_file.unlink()
        payload = sp_weakness.build_live_weakness_payload(
            Workspace.open(self.wb), now=self.now)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["available"])
        self.assertEqual(payload["source"], "live")
        self.assertEqual(payload["subjects"], [])
        self.assertEqual(payload["summary"],
                         {"subjects": 0, "weak_points": 0})
        self.assertTrue(payload["message"])

    def test_static_fallback_source_labels(self) -> None:
        static_path = self.tmp / "state" / "exam_weakness_summary.json"
        _write_json(static_path, _sample_snapshot())

        # 无实时提供者：直接读取静态快照。
        static_payload = build_weakness_payload(static_path)
        self.assertTrue(static_payload["available"])
        self.assertEqual(static_payload["source"], "static")
        self.assertEqual(static_payload["summary"],
                         {"subjects": 1, "weak_points": 1})
        self.assertEqual(static_payload["subjects"][0]["course_name"],
                         "静态科目甲")

        # 实时数据为空：回退静态快照。
        empty_live = lambda workspace, now=None: {
            "ok": True, "available": False, "source": "live",
            "subjects": [], "summary": {"subjects": 0, "weak_points": 0},
        }
        fallback = build_weakness_payload(static_path,
                                          live_provider=empty_live)
        self.assertEqual(fallback["source"], "static")
        self.assertTrue(fallback["available"])

        # 实时数据可用：优先实时并标注 live。
        live_provider = lambda workspace, now=None: {
            "ok": True, "available": True, "source": "live",
            "generated_at": "2027-01-01T12:00:00+08:00",
            "updated_at": "2027-01-01T12:00:00+08:00",
            "subjects": [{
                "course_slug": "live-course", "course_name": "实时科目",
                "weak_points": [{"kp": "实时知识点", "wrong_count": 2,
                                 "attempts": 2}],
            }],
        }
        live = build_weakness_payload(static_path,
                                      live_provider=live_provider)
        self.assertEqual(live["source"], "live")
        self.assertTrue(live["available"])
        self.assertEqual(live["subjects"][0]["course_name"], "实时科目")
        self.assertEqual(live["summary"],
                         {"subjects": 1, "weak_points": 1})

        # 两者都无：保持原有空态。
        missing_path = self.tmp / "state" / "absent.json"
        empty = build_weakness_payload(
            missing_path,
            live_provider=lambda workspace, now=None: {
                "ok": True, "available": False, "source": "live",
                "subjects": []})
        self.assertFalse(empty["available"])
        self.assertEqual(empty["source"], "missing")
        self.assertEqual(empty["subjects"], [])
        self.assertEqual(empty["summary"],
                         {"subjects": 0, "weak_points": 0})


class WeaknessEndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        # 远期考试日期，避免运行日期变化导致活跃课程被自动归档。
        courses = load_json(self.wb / "courses.json")
        for row in courses["courses"]:
            row["exam"] = {"date": "2099-01-08", "kind": "final"}
        save_json(self.wb / "courses.json", courses)
        for slug in ("calculus-1", "intro-cs"):
            meta_path = self.wb / "courses" / slug / "course_meta.json"
            meta = load_json(meta_path)
            meta["exam"] = {"date": "2099-01-08", "kind": "final"}
            save_json(meta_path, meta)
        _write_json(self.wb / "courses" / "calculus-1" / "mastery.json", {
            "schema_version": "1.0",
            "bricks": {"b-live": {"status": "red", "wrong_count": 2,
                                   "lookup_count": 2}},
        })
        _write_json(self.wb / "courses" / "calculus-1" / "bank"
                    / "wrong_book.json", {"items": []})
        _write_json(self.wb / "courses" / "intro-cs" / "mastery.json",
                    {"schema_version": "1.0", "bricks": {}})
        _write_json(self.wb / "courses" / "intro-cs" / "bank"
                    / "wrong_book.json", {"items": []})
        self.static_path = self.tmp / "state" / "exam_weakness_summary.json"
        _write_json(self.static_path, _sample_snapshot())

        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _get(self, path: str):
        request = urllib.request.Request(self.base + path)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(
                response.read().decode("utf-8"))

    def test_endpoint_prefers_live_then_static_then_empty(self) -> None:
        # 学习数据命中 -> study_pack 自动启用 -> 实时优先（覆盖静态快照）。
        status, live = self._get("/api/study/weakness_summary")
        self.assertEqual(status, 200)
        self.assertTrue(live["ok"])
        self.assertTrue(live["available"])
        self.assertEqual(live["source"], "live")
        self.assertIn("calculus-1",
                      {row["course_slug"] for row in live["subjects"]})
        self.assertNotIn("静态科目甲",
                         {row["course_name"] for row in live["subjects"]})

        # 清空实时数据 -> 回退旧静态快照并标注 static。
        for slug in ("calculus-1", "intro-cs"):
            _write_json(self.wb / "courses" / slug / "mastery.json",
                        {"schema_version": "1.0", "bricks": {}})
        status, fallback = self._get("/api/study/weakness_summary")
        self.assertEqual(status, 200)
        self.assertTrue(fallback["available"])
        self.assertEqual(fallback["source"], "static")
        self.assertEqual(fallback["subjects"][0]["course_name"], "静态科目甲")

        # 删除静态快照且实时为空 -> 一致空态。
        self.static_path.unlink()
        status, empty = self._get("/api/study/weakness_summary")
        self.assertEqual(status, 200)
        self.assertTrue(empty["ok"])
        self.assertFalse(empty["available"])
        self.assertEqual(empty["subjects"], [])
        self.assertEqual(empty["summary"],
                         {"subjects": 0, "weak_points": 0})

    def test_study_pack_manifest_route_and_handler(self) -> None:
        manifest = load_json(ROOT / "registry" / "bundles" / "study_pack"
                             / "plugin.json")
        routes_map = {entry["path"]: entry
                      for entry in manifest["api_handlers"]}
        self.assertIn("/api/study/weakness_summary", routes_map)
        self.assertEqual(routes_map["/api/study/weakness_summary"]["handler"],
                         "get_weakness_summary")
        from plugins.study_pack import plugin as sp_plugin
        self.assertTrue(callable(sp_plugin.get_weakness_summary))
        result = sp_plugin.get_weakness_summary(Workspace.open(self.wb))
        self.assertEqual(result["source"], "live")
        self.assertTrue(result["available"])


if __name__ == "__main__":
    unittest.main()
