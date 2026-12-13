# -*- coding: utf-8 -*-
"""事务与监控：智能解析 300 秒确认、简报、通知明细与同步摘要。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.contracts.models import load_ddls  # noqa: E402
from src.web import affairs_tools  # noqa: E402


class ParseTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))

    def test_parse_and_confirm(self) -> None:
        workspace = Workspace.open(self.wb)
        now = datetime(2026, 12, 13, 9, 0)
        payload = affairs_tools.parse_notice(
            workspace,
            "提醒我 2026-12-20 18:00 前提交 Calculus I (Demo) 作业，地点：教三305",
            now=now)
        fields = payload["fields"]
        self.assertIn("2026-12-20 18:00", fields["due"])
        self.assertEqual(fields["course"], "calculus-1")
        self.assertEqual(fields["kind"], "homework")
        self.assertIn("教三305", fields["place"])
        self.assertEqual(payload["ttl_sec"], 300)
        result = affairs_tools.confirm_notice(
            workspace, payload["token"], now=now + timedelta(seconds=30),
            overrides={"title": "提交高数作业"})
        self.assertEqual(result["item"]["title"], "提交高数作业")
        items = load_ddls(self.wb / "ddls.json")
        self.assertTrue(any(item.title == "提交高数作业" for item in items))
        with self.assertRaises(affairs_tools.AffairsToolError):
            affairs_tools.confirm_notice(workspace, payload["token"])

    def test_expired_token_rejected(self) -> None:
        workspace = Workspace.open(self.wb)
        now = datetime(2026, 12, 13, 9, 0)
        payload = affairs_tools.parse_notice(
            workspace, "明天下午 5 点交实验报告", now=now, ttl_sec=1)
        with self.assertRaises(affairs_tools.AffairsToolError) as ctx:
            affairs_tools.confirm_notice(
                workspace, payload["token"],
                now=now + timedelta(seconds=10))
        self.assertIn("300 秒", str(ctx.exception))

    def test_relative_dates_and_repeat(self) -> None:
        workspace = Workspace.open(self.wb)
        now = datetime(2026, 12, 14, 10, 0)  # 周一
        payload = affairs_tools.parse_notice(
            workspace, "每周五 18:00 前提交周报", now=now)
        self.assertTrue(payload["fields"]["due"].startswith("2026-12-18"))
        self.assertEqual(payload["fields"]["repeat"], "weekly")


class PanelsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.workspace = Workspace.open(self.wb)

    def test_brief_and_queue_and_sync(self) -> None:
        briefs = self.wb / "briefs"
        briefs.mkdir()
        (briefs / "morning_brief_2026-12-13.md").write_text(
            "# 晨间复习简报\n- 今日冲刺\n", encoding="utf-8")
        brief = affairs_tools.latest_brief(self.workspace)
        self.assertTrue(brief["exists"])
        self.assertIn("晨间复习简报", brief["markdown"])

        (self.wb / "notify_queue.json").write_text(json.dumps({
            "version": 1,
            "items": [
                {"id": "q1", "status": "queued", "content": "待发",
                 "timestamp": "2026-12-13 08:00:00"},
                {"id": "q2", "status": "sent", "content": "已发",
                 "timestamp": "2026-12-13 07:00:00"},
                {"id": "q3", "status": "dropped", "content": "丢弃",
                 "timestamp": "2026-12-13 06:00:00"},
            ],
        }, ensure_ascii=False), encoding="utf-8")
        detail = affairs_tools.notify_detail(self.workspace)
        self.assertEqual(detail["counts"]["total"], 3)
        self.assertEqual(detail["counts"]["queued"], 1)
        self.assertEqual(detail["counts"]["sent"], 1)
        self.assertEqual(detail["counts"]["dropped"], 1)

        (self.wb / "state").mkdir(exist_ok=True)
        (self.wb / "state" / "sync_status.json").write_text(json.dumps({
            "schema_version": "1.0",
            "sources": [{
                "source": "外部轮询示例", "status": "ok",
                "last_run_at": "2026-12-13T08:00:00+08:00",
                "items_found": 2, "summary": "拉取 2 条公告",
                "highlights": ["高优先：考试安排"],
            }],
        }, ensure_ascii=False), encoding="utf-8")
        sync = affairs_tools.sync_summary(self.workspace)
        self.assertEqual(sync["schema_version"], "1.0")
        self.assertEqual(len(sync["entries"]), 1)
        self.assertEqual(sync["entries"][0]["items_found"], 2)
        self.assertEqual(sync["entries"][0]["highlights"],
                         ["高优先：考试安排"])


if __name__ == "__main__":
    unittest.main()
