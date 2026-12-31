# -*- coding: utf-8 -*-
"""计划器：DDL 生命周期、RFC 5545 日历与晨间简报。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.textio import decode_bytes, utf8_child_env  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.planner import (  # noqa: E402
    PlannerError,
    add_ddl,
    bucketize,
    build_brief,
    build_calendar,
    complete_ddl,
    delete_ddl,
    list_ddls,
    reopen_ddl,
    update_ddl,
)


class DdlTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.ddls_path = self.wb / "ddls.json"
        self.now = datetime(2026, 12, 11, 9, 0)

    def test_crud_and_completion(self) -> None:
        added = add_ddl(self.ddls_path, course="calculus-1",
                        title="Demo Task", due="2026-12-20 23:59")
        self.assertEqual(added["id"], 5)
        self.assertEqual(len(list_ddls(self.ddls_path)), 5)

        updated = update_ddl(self.ddls_path, 5, title="Renamed Task",
                             due="2026-12-21 18:00")
        self.assertEqual(updated["title"], "Renamed Task")
        self.assertEqual(updated["time_precision"], "exact")

        completed = complete_ddl(self.ddls_path, 5, by="tester",
                                 now=self.now)
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["completed_at"], "2026-12-11 09:00")
        self.assertEqual(completed["completed_by"], "tester")
        pending_ids = [item["id"] for item in
                       list_ddls(self.ddls_path, bucket="pending")]
        self.assertNotIn(5, pending_ids)

        removed = delete_ddl(self.ddls_path, 5)
        self.assertEqual(removed["id"], 5)
        self.assertNotIn(5, [item["id"] for item in
                             list_ddls(self.ddls_path)])
        with self.assertRaises(PlannerError):
            delete_ddl(self.ddls_path, 5)
        with self.assertRaises(PlannerError):
            add_ddl(self.ddls_path, course="x", title="Bad",
                    due="not-a-date")
        with self.assertRaises(PlannerError):
            update_ddl(self.ddls_path, 2, unknown_field="x")
        with self.assertRaises(PlannerError):
            list_ddls(self.ddls_path, bucket="nope")

    def test_reopen_clears_completion_and_restores_pending(self) -> None:
        added = add_ddl(self.ddls_path, course="calculus-1",
                        title="Reopen Demo", due="2026-12-20 23:59")
        ddl_id = added["id"]
        complete_ddl(self.ddls_path, ddl_id, by="tester", now=self.now)
        reopened = reopen_ddl(self.ddls_path, ddl_id)
        self.assertEqual(reopened["status"], "pending")
        self.assertEqual(reopened["completed_at"], "")
        self.assertEqual(reopened["completed_by"], "")
        pending_ids = [item["id"] for item in
                       list_ddls(self.ddls_path, bucket="pending")]
        self.assertIn(ddl_id, pending_ids)
        # update_ddl 切换到 pending 同样清除完成标记
        complete_ddl(self.ddls_path, ddl_id, by="tester", now=self.now)
        via_update = update_ddl(self.ddls_path, ddl_id, status="pending")
        self.assertEqual(via_update["status"], "pending")
        self.assertEqual(via_update["completed_at"], "")
        self.assertEqual(via_update["completed_by"], "")
        self.assertIn(ddl_id, [item["id"] for item in
                               list_ddls(self.ddls_path, bucket="pending")])

    def test_reopen_recurring_ddl_removes_spawned_next(self) -> None:
        added = add_ddl(self.ddls_path, course="calculus-1",
                        title="Reopen Weekly", due="2026-12-13 20:00",
                        repeat="weekly")
        ddl_id = added["id"]
        done = complete_ddl(self.ddls_path, ddl_id, by="tester", now=self.now)
        next_id = done["next"]["id"]
        reopened = reopen_ddl(self.ddls_path, ddl_id,
                              remove_next_id=next_id)
        self.assertEqual(reopened["status"], "pending")
        self.assertEqual(reopened["removed_next_id"], next_id)
        self.assertNotIn(next_id, [item["id"] for item in
                                   list_ddls(self.ddls_path, bucket="all")])

    def test_buckets_are_disjoint(self) -> None:
        overdue = add_ddl(self.ddls_path, course="demo", title="Overdue",
                          due="2026-12-10 10:00")
        within24 = add_ddl(self.ddls_path, course="demo", title="Soon",
                           due="2026-12-11 11:00")
        within7 = add_ddl(self.ddls_path, course="demo", title="This week",
                          due="2026-12-14 10:00")
        later = add_ddl(self.ddls_path, course="demo", title="Later",
                        due="2026-12-30 10:00")
        buckets = bucketize(self.ddls_path, self.now)
        overdue_ids = [item["id"] for item in buckets["overdue"]]
        within24_ids = [item["id"] for item in buckets["within_24h"]]
        within7_ids = [item["id"] for item in buckets["within_7d"]]
        later_ids = [item["id"] for item in buckets["later"]]
        self.assertIn(overdue["id"], overdue_ids)
        self.assertIn(within24["id"], within24_ids)
        self.assertIn(within7["id"], within7_ids)
        self.assertIn(later["id"], later_ids)
        self.assertNotIn(within24["id"], within7_ids)
        bucket_24h = list_ddls(self.ddls_path, bucket="24h", now=self.now)
        self.assertEqual([item["id"] for item in bucket_24h],
                         [within24["id"]])

    def test_cli_add_and_complete(self) -> None:
        cp = subprocess.run(
            [sys.executable, "-m", "src.planner", "ddl", "add",
             "--data-dir", str(self.wb), "--course", "demo",
             "--title", "CLI Task", "--due", "2026-12-25 23:59", "--json"],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        item = json.loads(cp.stdout)["item"]
        self.assertEqual(item["id"], 5)
        cp = subprocess.run(
            [sys.executable, "-m", "src.planner", "ddl", "complete",
             "--data-dir", str(self.wb), "--id", "5", "--by", "cli", "--json"],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        payload = json.loads(cp.stdout)["item"]
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["completed_by"], "cli")


class IcsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.workspace = Workspace.open(self.wb)
        self.now = datetime(2026, 12, 11, 9, 0)

    def test_build_escape_and_fold(self) -> None:
        long_title = "A, B; C " + "很长的标题" * 12
        add_ddl(self.wb / "ddls.json", course="calculus-1",
                title=long_title, due="2026-12-20 23:59")
        result = build_calendar(self.workspace, now=self.now, sync=False)
        self.assertEqual(result["counts"]["ddl_events"], 3)
        self.assertEqual(result["counts"]["exam_events"], 2)
        text = Path(result["ics_path"]).read_bytes().decode("utf-8")
        self.assertIn("\r\n", text)
        self.assertEqual(text.count("BEGIN:VEVENT"), 5)
        self.assertIn("UID:ddl-5@folioforge.local", text)
        self.assertIn("UID:exam-calculus-1@folioforge.local", text)
        self.assertIn("A\\, B\\; C", text)
        self.assertIn("DTSTART;VALUE=DATE:20270108", text)
        physical = [line for line in text.split("\r\n") if line]
        self.assertLessEqual(max(len(line.encode("utf-8")) for line in physical),
                             75)
        self.assertTrue(any(line.startswith(" ") for line in physical))

    def test_external_sync_path(self) -> None:
        sync_target = self.tmp / "synced" / "calendar.ics"
        config = load_json(self.wb / "workspace.json")
        config["calendar"]["sync_path"] = str(sync_target)
        save_json(self.wb / "workspace.json", config)
        workspace = Workspace.open(self.wb)
        result = build_calendar(workspace, now=self.now)
        self.assertEqual(result["sync"]["external"], str(sync_target))
        self.assertEqual(sync_target.read_bytes(),
                         Path(result["ics_path"]).read_bytes())

    def test_gist_sync_uses_env_token_and_fingerprint(self) -> None:
        config = load_json(self.wb / "workspace.json")
        config["calendar"]["gist"] = {
            "enabled": True, "gist_id": "demo-gist",
            "filename": "study_calendar.ics",
            "api_url": "https://api.example.invalid/gists",
        }
        save_json(self.wb / "workspace.json", config)
        workspace = Workspace.open(self.wb)
        calls: list[tuple] = []

        def poster(url, payload, headers, timeout):
            calls.append((url, payload, headers))
            return 200, "{}"

        env = {"STUDY_WORKBENCH_GIST_TOKEN": "demo-env-token",
               "GITHUB_TOKEN": ""}
        with mock.patch.dict(os.environ, env):
            first = build_calendar(workspace, now=self.now, poster=poster)
            self.assertEqual(first["sync"]["gist"]["status"], "ok")
            self.assertEqual(len(calls), 1)
            url, payload, headers = calls[0]
            self.assertTrue(url.endswith("/demo-gist"))
            self.assertEqual(payload["files"]["study_calendar.ics"]["content"][:15],
                             "BEGIN:VCALENDAR")
            self.assertEqual(headers["Authorization"], "Bearer demo-env-token")

            second = build_calendar(
                workspace, now=datetime(2026, 12, 11, 9, 5), poster=poster)
            self.assertEqual(second["sync"]["gist"]["status"], "unchanged")
            self.assertEqual(len(calls), 1)

            forced = build_calendar(workspace, now=self.now,
                                    force_sync=True, poster=poster)
            self.assertEqual(forced["sync"]["gist"]["status"], "ok")
            self.assertEqual(len(calls), 2)

        with mock.patch.dict(os.environ, {
                "STUDY_WORKBENCH_GIST_TOKEN": "", "GITHUB_TOKEN": ""}):
            missing = build_calendar(workspace, now=self.now, poster=poster)
            self.assertEqual(missing["sync"]["gist"]["status"], "missing_token")


class BriefTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.now = datetime(2026, 12, 11, 8, 0)

    def test_brief_markdown_text_html(self) -> None:
        config = load_json(self.wb / "workspace.json")
        config["brief"]["weather_command"] = [
            sys.executable, "-c", "print('晴 20C 演示')"]
        save_json(self.wb / "workspace.json", config)

        # 模拟英文版 Windows（cp1252）下运行天气子进程：实现必须强制
        # 子进程使用 UTF-8，否则中文 print 会直接失败。
        with mock.patch.dict(os.environ, {
                "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}):
            result = build_brief(self.wb, date="2026-12-11", now=self.now)
        self.assertTrue(result["ok"])
        self.assertEqual(result["weather"], "ok")
        markdown = Path(result["paths"]["markdown"]).read_text(encoding="utf-8")
        self.assertIn("# 晨间复习简报 · 2026-12-11 周五", markdown)
        self.assertIn("今日冲刺", markdown)
        self.assertIn("Calculus I (Demo)", markdown)
        self.assertIn("已逾期", markdown)
        self.assertIn("Problem Set 2 released (Demo)", markdown)
        self.assertIn("晴 20C 演示", markdown)
        # 已过期考试默认退出早报提醒分桶（考完软归档），仅剩普通逾期待办。
        self.assertGreaterEqual(result["counts"]["overdue"], 1)
        self.assertNotIn("期中测验（演示）", markdown)

        plain = Path(result["paths"]["text"]).read_text(encoding="utf-8")
        self.assertNotIn("# ", plain)
        self.assertNotIn("| ---", plain)
        self.assertIn("Calculus I (Demo)", plain)

        page = Path(result["paths"]["html"]).read_text(encoding="utf-8")
        self.assertIn("<html", page)
        self.assertIn("晴 20C 演示", page)

        # 模拟英文版 Windows（cp1252）子进程环境：项目必须强制 UTF-8。
        with mock.patch.dict(os.environ, {
                "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}):
            env = utf8_child_env()
        self.assertEqual(env["PYTHONIOENCODING"], "utf-8")
        self.assertEqual(env["PYTHONUTF8"], "1")
        self.assertEqual(decode_bytes("演示".encode("utf-8")), "演示")

    def test_weather_runner_and_disabled(self) -> None:
        result = build_brief(self.wb, date="2026-12-11", now=self.now)
        self.assertEqual(result["weather"], "disabled")
        markdown = Path(result["paths"]["markdown"]).read_text(encoding="utf-8")
        self.assertNotIn("## 天气", markdown)

        config = load_json(self.wb / "workspace.json")
        config["brief"]["weather_command"] = ["ignored-command"]
        save_json(self.wb / "workspace.json", config)
        result = build_brief(
            self.wb, date="2026-12-12", now=self.now,
            weather_runner=lambda command: "钩子天气：多云")
        self.assertEqual(result["weather"], "ok")
        markdown = Path(result["paths"]["markdown"]).read_text(encoding="utf-8")
        self.assertIn("钩子天气：多云", markdown)


class NoticeCalendarTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.workspace = Workspace.open(self.wb)
        self.now = datetime(2026, 12, 11, 9, 0)

    def test_notice_excluded_from_ics_and_calendar_sync(self) -> None:
        from registry.bundles.calendar_sync.plugin import _calendar_ddl_rows
        notice = add_ddl(
            self.wb / "ddls.json", course="calculus-1",
            title="纯通知不进日历", due="2026-12-10 10:00", kind="notice")
        task = add_ddl(
            self.wb / "ddls.json", course="calculus-1",
            title="正式作业进日历", due="2026-12-20 23:59", kind="assignment")

        result = build_calendar(self.workspace, now=self.now, sync=False)
        ics_text = Path(result["ics_path"]).read_bytes().decode("utf-8")
        self.assertNotIn(f"UID:ddl-{notice['id']}@folioforge.local", ics_text)
        self.assertIn(f"UID:ddl-{task['id']}@folioforge.local", ics_text)

        cal_ids = {row["id"] for row in _calendar_ddl_rows(self.workspace)}
        self.assertNotIn(notice["id"], cal_ids)
        self.assertIn(task["id"], cal_ids)


if __name__ == "__main__":
    unittest.main()
