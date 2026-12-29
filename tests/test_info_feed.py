# -*- coding: utf-8 -*-
"""Info Feed：状态初始化、订阅/筛选、加待办去重、同步路由与页面接线。"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.planner.ddl import load_items  # noqa: E402
from src.plugins.health import HostApi  # noqa: E402
from src.web.server import create_web_server  # noqa: E402
from plugins.info_feed import (  # noqa: E402
    calendar, delivery, routes, store, widgets)

BUNDLE = ROOT / "registry" / "bundles" / "info_feed"
LOOPBACK = ".".join(("127", "0", "0", "1"))
NODE = shutil.which("node")


def start_json_hook(response: dict):
    """本机一次性 JSON webhook：返回 (base_url, requests, shutdown)。"""
    requests: list[bytes] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: D102 - 测试静默
            pass

        def do_POST(self):  # noqa: N802 - http.server 约定
            length = int(self.headers.get("Content-Length") or 0)
            requests.append(self.rfile.read(length))
            body = json.dumps(response, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer((LOOPBACK, 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def shutdown():
        server.shutdown()
        server.server_close()

    return f"http://{LOOPBACK}:{server.server_address[1]}", requests, shutdown


class FakeRegistry:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def notify_event(self, event: str, payload: dict | None = None) -> None:
        self.events.append((event, payload or {}))


class FeedStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.workspace = Workspace.open(self.wb)

    def test_state_initializes_from_examples(self) -> None:
        store.ensure_state(self.workspace)
        for name in ("feed_catalog.json", "feed_items.json",
                     "feed_subscriptions.json", "feed_added.json",
                     "feed_read.json"):
            self.assertTrue((self.wb / "state" / name).is_file(), name)
        catalog = store.load_catalog(self.workspace)
        self.assertEqual([group["id"] for group in catalog["groups"]],
                         ["org_main", "dept_cs"])
        self.assertEqual(catalog["quick_links"][0]["type"], "calendar_widget")
        types = {source["type"] for group in catalog["groups"]
                 for source in group["sources"]}
        self.assertEqual(types, {"web", "rss", "local_push"})
        items = store.load_items(self.workspace)
        self.assertEqual(len(items), 8)
        self.assertEqual(store.load_subscriptions(self.workspace),
                         ["cs_news", "org_calendar", "org_notice"])

    def test_view_filter_and_keyword_search(self) -> None:
        subscribed = store.view(self.workspace, filter_mode="subscribed")
        self.assertEqual(len(subscribed["items"]), 7)
        self.assertNotIn("demo-007",
                         [row["id"] for row in subscribed["items"]])
        everything = store.view(self.workspace, filter_mode="all")
        self.assertEqual(len(everything["items"]), 8)
        self.assertIn("demo-007",
                      [row["id"] for row in everything["items"]])
        hit = store.view(self.workspace, filter_mode="all", query="体育馆")
        self.assertEqual([row["id"] for row in hit["items"]], ["demo-004"])
        by_source = store.view(self.workspace, filter_mode="all",
                               query="院系公告")
        self.assertTrue(by_source["items"])
        self.assertTrue(all(row["source_name"] == "院系公告"
                            for row in by_source["items"]))
        self.assertEqual(hit["counts"]["total"], 8)

    def test_subscription_persists(self) -> None:
        saved = store.save_subscriptions(self.workspace,
                                         ["cs_push", "org_notice"])
        self.assertEqual(saved, ["cs_push", "org_notice"])
        view = store.view(self.workspace, filter_mode="subscribed")
        self.assertEqual({row["source_id"] for row in view["items"]},
                         {"cs_push", "org_notice"})
        result = routes.post_subscriptions(
            self.workspace, {"toggles": {"cs_news": True}})
        self.assertEqual(result["source_ids"],
                         ["cs_news", "cs_push", "org_notice"])

    def test_sync_local_push_items(self) -> None:
        result = routes.post_sync(self.workspace, {"items": [{
            "id": "push-1", "source_id": "cs_push",
            "title": "本地推送条目", "category": "未知分类",
            "published_at": "2026-12-13 09:00",
            "summary": "来自本地推送的示例",
        }, {
            "id": "bad-1", "source_id": "missing_source",
            "title": "无信源",
        }]})
        self.assertTrue(result["ok"])
        self.assertEqual(result["added"], 1)
        self.assertTrue(result["warnings"])
        row = next(item for item in store.load_items(self.workspace)
                   if item["id"] == "push-1")
        self.assertEqual(row["category"], "其他")
        self.assertEqual(row["date"], "2026-12-13")

    def test_catalog_sync_and_gateway_ingest(self) -> None:
        payload = load_json(BUNDLE / "feed_catalog.example.json")
        payload["groups"][1]["sources"].append({
            "id": "dept_push2", "name": "本地推送备用",
            "type": "local_push", "default_subscribed": True})
        payload["quick_links"].append({
            "id": "portal", "label": "信息门户",
            "type": "link", "url": "https://example.com/portal"})
        result = routes.post_catalog(self.workspace, payload)
        self.assertIn("dept_push2",
                      [source["id"] for group in result["groups"]
                       for source in group["sources"]])
        self.assertIn("portal",
                      [link["id"] for link in result["quick_links"]])
        first = routes.gateway_feed(
            self.workspace,
            ["单篇转发标题", "|", "https://example.com/article"])
        self.assertTrue(first["ok"])
        item = first["result"]["item"]
        self.assertEqual(item["url"], "https://example.com/article")
        source = next(source for group in store.load_catalog(
            self.workspace)["groups"] for source in group["sources"]
            if source["id"] == item["source_id"])
        self.assertEqual(source["type"], "local_push")
        second = routes.gateway_feed(
            self.workspace,
            ["单篇转发标题", "|", "https://example.com/article"])
        self.assertEqual(second["result"]["item"]["id"], item["id"])
        self.assertEqual(
            len([row for row in store.load_items(self.workspace)
                 if row["id"] == item["id"]]), 1)

    def test_catalog_replacement_seeds_default_subscriptions(self) -> None:
        replacement = {
            "groups": [{
                "id": "fresh", "name": "新分组",
                "sources": [
                    {"id": "fresh_main", "name": "主信源",
                     "type": "web", "default_subscribed": True},
                    {"id": "fresh_push", "name": "本地推送",
                     "type": "local_push", "default_subscribed": False},
                ],
            }],
            "quick_links": [{"id": "calendar", "label": "校历",
                             "type": "calendar_widget", "url": ""}],
        }
        result = routes.post_catalog(self.workspace, replacement)
        status = {source["id"]: source["subscribed"]
                  for group in result["groups"] for source in group["sources"]}
        self.assertEqual(status, {"fresh_main": True, "fresh_push": False})
        self.assertEqual(result["counts"]["subscribed_sources"], 1)

    def test_host_api_add_ddl_and_dedupe(self) -> None:
        registry = FakeRegistry()
        store.bind_host_api(self.wb, HostApi(self.wb, "info_feed",
                                             registry=registry))
        first = routes.post_add_ddl(self.workspace, {"item_id": "demo-001"})
        self.assertFalse(first["already"])
        self.assertEqual(first["due"], "2026-12-15 17:00")
        second = routes.post_add_ddl(self.workspace, {"item_id": "demo-001"})
        self.assertTrue(second["already"])
        self.assertEqual(first["ddl_id"], second["ddl_id"])
        items = load_items(self.wb / "ddls.json")
        added = [item for item in items if item.title == "春季学期选课安排（示例）"]
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0].link,
                         "https://example.com/notices/course-selection")
        self.assertIn("综合信息网", added[0].note)
        self.assertEqual(registry.events[0][0], "ddl.added")
        added_state = store.load_added(self.workspace)
        self.assertEqual(added_state["demo-001"]["ddl_id"], first["ddl_id"])

    def test_notify_ingest_creates_action_card_and_auto_ddl(self) -> None:
        now = datetime(2026, 12, 15, 10, 0)
        result = store.ingest_notification(self.workspace, {
            "channel": "course_site", "kind": "assignment", "tier": "action",
            "course": "示例课程A", "title": "第五章作业",
            "summary": "请于12月20日 23:59前提交", "deadline": "2026-12-20 23:59",
            "url": "https://example.com/assign/5",
            "published_at": "2026-12-15 10:00",
        }, now=now)
        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "created")
        self.assertEqual(result["channels"], ["course_site"])
        self.assertEqual(result["channel_label"], "教学网")
        self.assertEqual(result["tier"], "action")
        self.assertGreater(result["ddl_id"], 0)
        self.assertTrue(result["ddl_created"])
        self.assertEqual(result["unread"], 9)
        items = store.load_items(self.workspace)
        card = next(row for row in items if row["course"] == "示例课程A")
        self.assertEqual(card["tier"], "action")
        self.assertEqual(card["deadline"], "2026-12-20 23:59")
        self.assertTrue(card["url"].startswith("https://example.com/"))
        ddls = load_items(self.wb / "ddls.json")
        created = [row for row in ddls if row.title == "第五章作业"]
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].course, "示例课程A")
        self.assertEqual(created[0].due, "2026-12-20 23:59")
        self.assertEqual(created[0].source_label, "info_feed")
        self.assertEqual(created[0].link, "https://example.com/assign/5")
        added = store.load_added(self.workspace)
        self.assertEqual(added[card["id"]]["ddl_id"], result["ddl_id"])
        self.assertTrue(added[card["id"]]["auto"])
        catalog = store.load_catalog(self.workspace)
        notify_group = next(group for group in catalog["groups"]
                            if group["id"] == "notify")
        self.assertEqual({source["id"] for source in notify_group["sources"]},
                         {"notify_course", "notify_mail"})
        self.assertIn("notify_course",
                      store.load_subscriptions(self.workspace))
        view = store.view(self.workspace, filter_mode="all", show_read=True)
        row = next(item for item in view["items"] if item["id"] == card["id"])
        self.assertTrue(row["added"])
        self.assertTrue(row["added_auto"])
        self.assertEqual(row["channel_label"], "教学网")

    def test_notify_exam_range_creates_event_span_not_fallback(self) -> None:
        now = datetime(2026, 12, 21, 10, 6)
        summary = "\n".join((
            "各位同学，期末考试将于12月31日(周四)上午8:30-10:30进行，请按时参加考试。",
            "考场按学号分配如下：",
            "学号小于等于900001575的同学在二教306教室考试。",
            "学号大于900001575的同学在二教301教室考试。",
            "发帖者：示例学院 示例教师",
        ))
        result = store.ingest_notification(self.workspace, {
            "channel": "course_site", "kind": "exam", "kind_label": "考试",
            "tier": "action", "course": "示例课程A", "title": "期末考试信息通知",
            "summary": summary,
            "event_time": "2026-12-31 08:30",
            "event_end": "2026-12-31 10:30",
            "deadline": "", "time_precision": "exact",
            "published_at": "2026-12-21 09:53",
        }, now=now)
        self.assertEqual(result["tier"], "action")
        self.assertTrue(result["ddl_created"])
        card = next(row for row in store.load_items(self.workspace)
                    if row["id"] == result["item_id"])
        self.assertEqual(card["kind"], "exam")
        self.assertEqual(card["kind_label"], "考试")
        self.assertEqual(card["event_time"], "2026-12-31 08:30")
        self.assertEqual(card["event_end"], "2026-12-31 10:30")
        self.assertEqual(card["deadline"], "")
        self.assertEqual(card["time_precision"], "exact")
        self.assertIn("二教306", card["summary"])
        ddls = [row for row in load_items(self.wb / "ddls.json")
                if row.id == result["ddl_id"]]
        self.assertEqual(len(ddls), 1)
        ddl = ddls[0]
        self.assertEqual(ddl.start_at, "2026-12-31 08:30")
        self.assertEqual(ddl.due, "2026-12-31 10:30")
        self.assertEqual(ddl.kind, "event")
        self.assertEqual(ddl.time_precision, "exact")
        self.assertIn("二教301", ddl.note)
        self.assertIn("发帖者：示例学院 示例教师", ddl.note)
        self.assertNotIn("2026-12-22 23:59", ddl.due)

    def test_notify_scope_notice_no_fake_time_no_ddl(self) -> None:
        now = datetime(2026, 12, 15, 10, 0)
        result = store.ingest_notification(self.workspace, {
            "channel": "course_site", "kind": "exam_scope",
            "kind_label": "考试范围", "tier": "info",
            "course": "示例课程B", "title": "期末考试命题范围",
            "summary": "期末考试命题范围限于教材前八章。\n本周及下周不再布置新的作业。\n"
                       "发帖者：示例中心 示例老师",
            "published_at": "2026-12-14 21:20",
        }, now=now)
        self.assertEqual(result["tier"], "info")
        self.assertEqual(result["ddl_id"], 0)
        self.assertFalse(result["ddl_created"])
        card = next(row for row in store.load_items(self.workspace)
                    if row["id"] == result["item_id"])
        self.assertEqual(card["event_time"], "")
        self.assertEqual(card["event_end"], "")
        self.assertEqual(card["deadline"], "")
        self.assertEqual(card["time_precision"], "")
        self.assertEqual(card["kind"], "exam_scope")
        self.assertEqual(card["kind_label"], "考试范围")
        self.assertNotIn(result["item_id"], store.load_added(self.workspace))
        self.assertFalse(any(row.title == "期末考试命题范围"
                             for row in load_items(self.wb / "ddls.json")))
        self.assertTrue(store.parse_notice_schedule(
            "期末考试命题范围限于教材前八章。", now=now)["time_precision"] == "")

    def test_notify_action_without_time_marks_fallback_not_exact(self) -> None:
        now = datetime(2026, 12, 21, 10, 6)
        result = store.ingest_notification(self.workspace, {
            "channel": "course_site", "kind": "exam", "tier": "action",
            "course": "示例课程C", "title": "考试安排待定通知",
            "summary": "考试时间另行通知，请关注后续通知。",
            "published_at": "2026-12-21 09:00",
        }, now=now)
        self.assertGreater(result["ddl_id"], 0)
        ddl = next(row for row in load_items(self.wb / "ddls.json")
                   if row.id == result["ddl_id"])
        self.assertEqual(ddl.due, "2026-12-22 23:59")
        self.assertEqual(ddl.time_precision, "fallback")

    def test_notify_parses_range_from_summary_when_fields_missing(self) -> None:
        now = datetime(2026, 12, 15, 10, 0)
        result = store.ingest_notification(self.workspace, {
            "channel": "course_site", "kind": "exam", "tier": "action",
            "course": "示例课程D", "title": "期末考试信息通知",
            "summary": "期末考试将于12月31日(周四)上午8:30-10:30进行。",
            "published_at": "2026-12-15 10:00",
        }, now=now)
        card = next(row for row in store.load_items(self.workspace)
                    if row["id"] == result["item_id"])
        self.assertEqual(card["event_time"], "2026-12-31 08:30")
        self.assertEqual(card["event_end"], "2026-12-31 10:30")
        self.assertEqual(card["time_precision"], "exact")
        ddl = next(row for row in load_items(self.wb / "ddls.json")
                   if row.id == result["ddl_id"])
        self.assertEqual(ddl.start_at, "2026-12-31 08:30")
        self.assertEqual(ddl.due, "2026-12-31 10:30")
        self.assertEqual(ddl.time_precision, "exact")

    def test_notify_merge_backfills_title_only_card(self) -> None:
        now = datetime(2026, 12, 14, 22, 5)
        old = store.ingest_notification(self.workspace, {
            "channel": "course_site", "kind": "announcement", "tier": "info",
            "course": "示例课程E", "title": "期末复习范围",
            "summary": "期末复习范围",
            "published_at": "2026-12-14 21:20",
        }, now=now)
        self.assertEqual(old["action"], "created")
        new = store.ingest_notification(self.workspace, {
            "channel": "course_site", "kind": "exam_scope",
            "kind_label": "考试范围", "tier": "info",
            "course": "示例课程E", "title": "期末复习范围",
            "summary": "期末复习范围：教材前八章。\n发帖者：示例中心 示例老师",
            "published_at": "2026-12-14 21:20",
        }, now=now)
        self.assertEqual(new["action"], "merged")
        self.assertEqual(new["item_id"], old["item_id"])
        self.assertEqual(new["ddl_id"], 0)
        items = [row for row in store.load_items(self.workspace)
                 if row["course"] == "示例课程E"]
        self.assertEqual(len(items), 1)
        card = items[0]
        self.assertEqual(card["kind"], "exam_scope")
        self.assertEqual(card["kind_label"], "考试范围")
        self.assertIn("教材前八章", card["summary"])
        self.assertEqual(card["deadline"], "")
        self.assertEqual(card["time_precision"], "")

    def test_cross_source_merge_counts_unread_once(self) -> None:
        now = datetime(2026, 12, 15, 10, 0)
        site = store.ingest_notification(self.workspace, {
            "channel": "course_site", "kind": "assignment", "tier": "action",
            "course": "示例课程A", "title": "第五章作业",
            "summary": "请于12月20日 23:59前提交",
            "deadline": "2026-12-20 23:59",
            "url": "https://example.com/assign/5",
            "published_at": "2026-12-15 10:00",
        }, now=now)
        self.assertEqual(site["unread"], 9)
        email = store.ingest_notification(self.workspace, {
            "channel": "email", "kind": "mail", "tier": "info",
            "course": "示例课程A",
            "title": "【教学网通知】示例课程A 第五章作业 作业提交提醒",
            "summary": "邮件摘要：周五前提交作业",
            "email_summary": "邮件摘要：周五前提交作业",
            "email_body": "邮件原文：请提交 PDF 至教学网。",
            "published_at": "2026-12-15 10:05",
        }, now=now)
        self.assertTrue(email["ok"])
        self.assertEqual(email["action"], "merged")
        self.assertEqual(email["item_id"], site["item_id"])
        self.assertEqual(email["channels"], ["course_site", "email"])
        self.assertEqual(email["channel_label"], "教学网 · 邮件同步")
        self.assertEqual(email["ddl_id"], site["ddl_id"])
        self.assertEqual(email["unread"], 9)
        items = [row for row in store.load_items(self.workspace)
                 if row["course"] == "示例课程A"]
        self.assertEqual(len(items), 1)
        card = items[0]
        self.assertEqual(card["channels"], ["course_site", "email"])
        self.assertEqual(card["channel_label"], "教学网 · 邮件同步")
        self.assertEqual(card["url"], "https://example.com/assign/5")
        self.assertEqual(card["email_summary"], "邮件摘要：周五前提交作业")
        self.assertEqual(card["email_body"], "邮件原文：请提交 PDF 至教学网。")
        ddls = [row for row in load_items(self.wb / "ddls.json")
                if row.title == "第五章作业"]
        self.assertEqual(len(ddls), 1)
        duplicate = store.ingest_notification(self.workspace, {
            "channel": "email", "kind": "mail", "tier": "info",
            "course": "示例课程A",
            "title": "【教学网通知】示例课程A 第五章作业 作业提交提醒",
            "summary": "邮件摘要：周五前提交作业",
            "published_at": "2026-12-15 10:05",
        }, now=now)
        self.assertEqual(duplicate["action"], "duplicate")
        self.assertEqual(duplicate["unread"], 9)
        self.assertEqual(len([row for row in store.load_items(self.workspace)
                              if row["course"] == "示例课程A"]), 1)
        by_site = store.view(self.workspace, filter_mode="all",
                             show_read=True, channel="course_site")
        by_mail = store.view(self.workspace, filter_mode="all",
                             show_read=True, channel="email")
        self.assertEqual([row["id"] for row in by_site["items"]],
                         [site["item_id"]])
        self.assertEqual([row["id"] for row in by_mail["items"]],
                         [site["item_id"]])
        self.assertEqual(by_site["counts"]["unread"], 9)
        self.assertEqual(by_mail["counts"]["unread_channels"]["email"], 1)
        marked = routes.post_read(self.workspace,
                                  {"item_id": site["item_id"], "read": True})
        self.assertEqual(marked["unread"], 8)
        unread = store.view(self.workspace, filter_mode="all",
                            show_read=False, unread_only=True)
        self.assertNotIn(site["item_id"], [row["id"] for row in unread["items"]])
        self.assertEqual(unread["counts"]["unread"], 8)
        restored = routes.post_read(self.workspace,
                                    {"item_id": site["item_id"], "read": False})
        self.assertEqual(restored["unread"], 9)
        read_all = routes.post_read_all(self.workspace, {})
        self.assertEqual(read_all["marked"], 9)
        self.assertEqual(read_all["unread"], 0)
        again = routes.post_read_all(self.workspace, {})
        self.assertEqual(again["marked"], 0)
        from plugins.info_feed import plugin as feed_plugin
        self.assertEqual(feed_plugin.nav_badge(str(self.wb)),
                         {"info_feed": 0})

    def test_ingest_base_key_window_tier_upgrade_and_system_ignored(self) -> None:
        now = datetime(2026, 12, 15, 10, 0)
        info = store.ingest_notification(self.workspace, {
            "channel": "email", "kind": "mail", "tier": "info",
            "course": "示例课程B", "title": "期中论文",
            "summary": "常规邮件摘要",
            "published_at": "2026-12-15 09:00",
        }, now=now)
        self.assertEqual(info["action"], "created")
        self.assertEqual(info["tier"], "info")
        self.assertEqual(info["ddl_id"], 0)
        self.assertEqual(info["unread"], 9)
        upgraded = store.ingest_notification(self.workspace, {
            "channel": "course_site", "kind": "assignment", "tier": "action",
            "course": "示例课程B", "title": "【新作业提醒】示例课程B 期中论文",
            "summary": "请于12月28日 23:59前提交",
            "deadline": "2026-12-28 23:59",
            "url": "https://example.com/assign/paper",
            "published_at": "2026-12-16 09:00",
        }, now=now)
        self.assertEqual(upgraded["action"], "merged")
        self.assertEqual(upgraded["item_id"], info["item_id"])
        self.assertEqual(upgraded["channels"], ["course_site", "email"])
        self.assertEqual(upgraded["channel_label"], "教学网 · 邮件同步")
        self.assertEqual(upgraded["tier"], "action")
        self.assertGreater(upgraded["ddl_id"], 0)
        self.assertEqual(upgraded["unread"], 9)
        cards = [row for row in store.load_items(self.workspace)
                 if row["course"] == "示例课程B"]
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["deadline"], "2026-12-28 23:59")
        self.assertEqual(cards[0]["url"],
                         "https://example.com/assign/paper")
        self.assertEqual(cards[0]["email_summary"], "常规邮件摘要")
        duplicate = store.ingest_notification(self.workspace, {
            "channel": "course_site", "kind": "assignment", "tier": "action",
            "course": "示例课程B", "title": "【新作业提醒】示例课程B 期中论文",
            "summary": "请于12月28日 23:59前提交",
            "deadline": "2026-12-28 23:59",
            "url": "https://example.com/assign/paper",
            "published_at": "2026-12-16 09:00",
        }, now=now)
        self.assertEqual(duplicate["action"], "duplicate")
        ddls = [row for row in load_items(self.wb / "ddls.json")
                if row.title == "期中论文"]
        self.assertEqual(len(ddls), 1)
        far = store.ingest_notification(self.workspace, {
            "channel": "email", "kind": "mail", "tier": "info",
            "course": "示例课程B", "title": "期中论文",
            "summary": "十天后的新提醒", "published_at": "2026-12-26 09:00",
        }, now=now)
        self.assertEqual(far["action"], "created")
        self.assertEqual(far["unread"], 10)
        system = store.ingest_notification(self.workspace, {
            "channel": "course_site", "tier": "system",
            "title": "教学网登录态告警",
        }, now=now)
        self.assertEqual(system["action"], "ignored")
        self.assertEqual(system["reason"], "system_ops")
        self.assertEqual(system["unread"], 10)
        self.assertEqual(len(store.load_items(self.workspace)), 10)

    def test_ingest_links_existing_matching_ddl(self) -> None:
        from src.planner.ddl import add_ddl
        existing = add_ddl(
            self.wb / "ddls.json", course="示例课程C", title="第六章作业",
            due="2026-12-22 23:59", source_label="manual")
        now = datetime(2026, 12, 15, 10, 0)
        result = store.ingest_notification(self.workspace, {
            "channel": "course_site", "kind": "assignment", "tier": "action",
            "course": "示例课程C", "title": "第六章作业",
            "deadline": "2026-12-22 23:59",
            "published_at": "2026-12-15 10:00",
        }, now=now)
        self.assertEqual(result["action"], "created")
        self.assertEqual(result["ddl_id"], existing["id"])
        self.assertFalse(result["ddl_created"])
        ddls = [row for row in load_items(self.wb / "ddls.json")
                if row.title == "第六章作业"]
        self.assertEqual(len(ddls), 1)

    def test_expired_deadline_downgrades_to_info_without_ddl(self) -> None:
        now = datetime(2026, 12, 15, 10, 0)
        self.assertTrue(store.deadline_expired("2026-11-20 23:59", now=now))
        self.assertFalse(store.deadline_expired("2026-12-20 23:59", now=now))
        self.assertFalse(store.deadline_expired("2026-12-15", now=now))
        result = store.ingest_notification(self.workspace, {
            "channel": "email", "kind": "mail", "tier": "action",
            "course": "示例课程A", "title": "过期作业通知",
            "summary": "请于 2026-11-20 23:59 前提交",
            "deadline": "2026-11-20 23:59",
            "published_at": "2026-12-15 10:00",
        }, now=now)
        self.assertEqual(result["action"], "created")
        self.assertEqual(result["tier"], "info")
        self.assertEqual(result["ddl_id"], 0)
        self.assertFalse(result["ddl_created"])
        self.assertEqual(result["unread"], 9)
        card = next(row for row in store.load_items(self.workspace)
                    if row["id"] == result["item_id"])
        self.assertEqual(card["tier"], "info")
        self.assertEqual(card["deadline"], "2026-11-20 23:59")
        self.assertFalse(any(row.title == "过期作业通知"
                             for row in load_items(self.wb / "ddls.json")))
        # 正文里解析出的过期截止时间同样降级（即使 payload 未显式带 deadline）
        parsed = store.ingest_notification(self.workspace, {
            "channel": "email", "kind": "mail", "tier": "action",
            "course": "示例课程A", "title": "往期作业归档提醒",
            "summary": "请于 2026-11-20 23:59 前提交",
            "published_at": "2026-12-15 10:00",
        }, now=now)
        self.assertEqual(parsed["tier"], "info")
        self.assertEqual(parsed["ddl_id"], 0)
        future = store.ingest_notification(self.workspace, {
            "channel": "course_site", "kind": "assignment", "tier": "action",
            "course": "示例课程A", "title": "第五章作业",
            "deadline": "2026-12-20 23:59",
            "published_at": "2026-12-15 10:00",
        }, now=now)
        self.assertEqual(future["tier"], "action")
        self.assertGreater(future["ddl_id"], 0)

    def test_read_state_filters_and_sync_keeps(self) -> None:
        default = store.view(self.workspace, filter_mode="all")
        self.assertEqual(default["counts"]["visible"], 8)
        marked = routes.post_read(self.workspace, {"item_id": "demo-001"})
        self.assertTrue(marked["ok"])
        self.assertTrue((self.wb / "state" / "feed_read.json").is_file())
        hidden = store.view(self.workspace, filter_mode="all")
        self.assertEqual(hidden["counts"]["visible"], 7)
        self.assertEqual(hidden["counts"]["read"], 1)
        self.assertNotIn("demo-001", [row["id"] for row in hidden["items"]])
        shown = store.view(self.workspace, filter_mode="all", show_read=True)
        self.assertEqual(shown["counts"]["visible"], 8)
        row = next(item for item in shown["items"] if item["id"] == "demo-001")
        self.assertTrue(row["read"])
        self.assertTrue(row["read_at"])
        # 增量同步同一条目不得重置已阅状态
        store.sync_items(self.workspace, [{
            "id": "demo-001", "source_id": "org_notice",
            "title": "春季学期选课安排（示例）",
            "published_at": "2026-12-10 09:00",
        }])
        hidden = store.view(self.workspace, filter_mode="all")
        self.assertNotIn("demo-001", [row["id"] for row in hidden["items"]])
        restored = routes.post_read(self.workspace,
                                    {"item_id": "demo-001", "read": False})
        self.assertFalse(restored["read"])
        self.assertEqual(
            store.view(self.workspace, filter_mode="all")["counts"]["visible"],
            8)

    def test_calendar_priority_and_current_week(self) -> None:
        payload = load_json(BUNDLE / "academic_calendar.example.json")
        saved = routes.post_academic_calendar(self.workspace, {
            "calendar": payload, "source": "manual", "source_priority": 100,
        })
        self.assertTrue(saved["ok"])
        view = calendar.view_calendar(self.workspace,
                                      now=datetime(2026, 12, 14, 12, 0))
        self.assertEqual(view["current"]["week"], 15)
        self.assertEqual(view["current"]["phase"], "teaching")
        self.assertIn("第一学期 · 第 15 周", view["current"]["banner"])
        spring = calendar.view_calendar(self.workspace,
                                        now=datetime(2027, 3, 1, 9, 0))
        self.assertEqual(spring["current"]["semester_name"], "第二学期")
        self.assertEqual(spring["current"]["week"], 3)
        self.assertEqual(spring["calendar"]["semesters"][0]["weeks"][0]["index"],
                         1)
        blocked = routes.post_academic_calendar(self.workspace, {
            "calendar": payload, "source": "sync", "source_priority": 10,
        })
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["error"]["code"], "calendar_protected")
        forced = routes.post_academic_calendar(self.workspace, {
            "calendar": payload, "source": "sync", "source_priority": 10,
            "force": True,
        })
        self.assertTrue(forced["ok"])
        self.assertEqual(calendar.load_calendar(
            self.workspace)["source_priority"], 10)

    def test_calendar_parse_image_requires_local_hook(self) -> None:
        result = routes.post_calendar_parse_image(self.workspace, {
            "image_base64": "data:image/png;base64,AAAA",
        })
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "hook_unavailable")
        self.assertIn("提示词", result["message"])

    def test_calendar_parse_image_with_local_hook(self) -> None:
        base, requests, shutdown = start_json_hook({
            "ok": True,
            "calendar": load_json(BUNDLE / "academic_calendar.example.json"),
        })
        self.addCleanup(shutdown)
        hook_dir = self.wb / "state"
        hook_dir.mkdir(parents=True, exist_ok=True)
        save_json(hook_dir / "academic_calendar_hook.json",
                  {"webhook": base + "/parse", "timeout_sec": 5})
        result = routes.post_calendar_parse_image(self.workspace, {
            "image_base64": "data:image/png;base64,AAAA",
        })
        self.assertTrue(result["ok"], result)
        self.assertEqual(len(result["calendar"]["semesters"]), 2)
        self.assertEqual(len(requests), 1)
        self.assertIn(b"image_base64", requests[0])

    def test_widget_example_push_and_catalog_link(self) -> None:
        example = routes.get_widget(self.workspace,
                                    query={"widget_id": ["sample_grid"]})
        self.assertTrue(example["example"])
        self.assertEqual(example["widget"]["view"], "slot_grid")
        self.assertEqual(len(example["widget"]["payload"]["rooms"]), 4)
        saved = routes.post_widget(self.workspace, {
            "view": "occupancy_list",
            "title": "本地负载",
            "payload": {
                "days": [{"date": "2026-12-14", "label": "今天",
                          "weekday": "周一"}],
                "default_date": "2026-12-14",
                "places": [{"name": "A 食堂", "status": "open",
                            "status_label": "开餐中", "count": 3,
                            "capacity": 10}],
            },
        }, query={"widget_id": ["local_places"]})
        self.assertTrue(saved["ok"])
        fetched = routes.get_widget(self.workspace,
                                    query={"widget_id": ["local_places"]})
        self.assertFalse(fetched["example"])
        self.assertEqual(fetched["widget"]["payload"]["places"][0]["count"], 3)
        catalog = load_json(BUNDLE / "feed_catalog.example.json")
        catalog["quick_links"].append({
            "id": "local", "label": "本地负载", "type": "widget",
            "widget_id": "local_places", "url": ""})
        catalog["quick_links"].append({
            "id": "broken", "label": "缺少 id", "type": "widget",
            "url": ""})
        updated = routes.post_catalog(self.workspace, catalog)
        self.assertIn("local",
                      [link["id"] for link in updated["quick_links"]])
        self.assertNotIn("broken",
                         [link["id"] for link in updated["quick_links"]])

    def test_widget_refresh_cooldown_with_hook(self) -> None:
        base, requests, shutdown = start_json_hook({
            "ok": True, "started": True, "message": "已开始拉取"})
        self.addCleanup(shutdown)
        widget_dir = self.wb / "state" / "feed_widgets"
        widget_dir.mkdir(parents=True, exist_ok=True)
        save_json(widget_dir / "webhooks.json", {"widgets": {
            "sample_grid": {"webhook": base + "/refresh",
                            "cooldown_sec": 60}}})
        first = widgets.refresh_widget(
            self.workspace, "sample_grid", now=datetime(2026, 12, 14, 12, 0))
        self.assertTrue(first["ok"])
        self.assertTrue(first["started"])
        second = widgets.refresh_widget(
            self.workspace, "sample_grid", now=datetime(2026, 12, 14, 12, 0, 10))
        self.assertTrue(second["cooldown"])
        self.assertGreater(second["retry_after"], 0)
        third = widgets.refresh_widget(
            self.workspace, "sample_grid", now=datetime(2026, 12, 14, 12, 2, 0))
        self.assertTrue(third["ok"])
        self.assertEqual(len(requests), 2)

    def test_delivery_queue_example_save_and_filters(self) -> None:
        example = routes.get_delivery_queue(self.workspace)
        self.assertTrue(example["ok"])
        self.assertEqual(example["summary"]["total"], 4)
        self.assertEqual(example["summary"]["dropped"], 1)
        self.assertEqual(len(example["records"]), 4)
        dropped = routes.get_delivery_queue(
            self.workspace, query={"status": ["dropped"]})
        self.assertEqual([row["status"] for row in dropped["records"]],
                         ["dropped"])
        self.assertIn("目标通道未绑定", dropped["records"][0]["detail"])
        hit = routes.get_delivery_queue(self.workspace, query={"q": ["早报"]})
        self.assertTrue(hit["records"])
        self.assertTrue(all("早报" in row["title"]
                            or "早报" in row["source"]
                            for row in hit["records"]))
        saved = routes.post_delivery_queue(self.workspace, {
            "summary": {"total": 40, "pending": 5, "sent": 30, "dropped": 5},
            "records": [{
                "id": "rec-a", "source": "通知队列", "status": "sent",
                "timestamp": "2026-12-14 08:00", "title": "早报",
                "detail": "已送达",
            }, {
                "id": "rec-b", "source": "通知队列", "status": "dropped",
                "timestamp": "2026-12-14 08:10", "title": "提醒",
                "detail": "丢弃：通道未绑定",
            }, {
                "id": "rec-c", "source": "通知队列", "status": "queued",
                "timestamp": "2026-12-14 08:20", "title": "补发",
                "detail": "",
            }, {
                "id": "rec-d", "source": "通知队列", "status": "unknown",
                "title": "非法状态",
            }],
        })
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["summary"]["total"], 40)
        view = routes.get_delivery_queue(self.workspace)
        self.assertEqual(len(view["records"]), 3)
        self.assertEqual(view["records"][0]["id"], "rec-c")
        self.assertEqual(view["records"][0]["status"], "pending")
        self.assertEqual(view["summary"]["dropped"], 5)
        self.assertTrue((self.wb / "state" / "delivery_queue.json").is_file())
        computed = delivery.normalize_queue({"records": [
            {"id": "x1", "status": "sent", "title": "a"},
            {"id": "x2", "status": "dropped", "title": "b"},
        ]})
        self.assertEqual(computed["summary"],
                         {"total": 2, "pending": 0, "sent": 1, "dropped": 1})

    def test_widget_slot_filter_is_single_config(self) -> None:
        default = widgets.normalize_widget("grid", {
            "view": "slot_grid", "payload": {"rooms": []},
        })
        self.assertEqual(default["payload"]["filter"],
                         {"label": "现在空的", "mode": "now"})
        custom = widgets.normalize_widget("grid2", {
            "view": "slot_grid",
            "payload": {"filter": {"label": "剩余时段全空",
                                   "mode": "rest"}, "rooms": []},
        })
        self.assertEqual(custom["payload"]["filter"],
                         {"label": "剩余时段全空", "mode": "rest"})
        fallback = widgets.normalize_widget("grid3", {
            "view": "slot_grid",
            "payload": {"filter": {"label": "", "mode": "bogus"},
                        "rooms": []},
        })
        self.assertEqual(fallback["payload"]["filter"],
                         {"label": "现在空的", "mode": "now"})


class FeedWebTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        state_dir = self.wb / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        save_json(state_dir / "plugins.json", {
            "schema_version": "1.0",
            "plugins": {"info_feed": {"enabled": True, "source": "user"}},
        })
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=30) as response:
            return response.status, json.loads(response.read())

    def _post(self, path: str, payload: dict):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read())

    def test_nav_and_feed_routes(self) -> None:
        plugins = self._get("/api/plugins?probe=0")[1]
        self.assertIn("info_feed",
                      [tab["id"] for tab in plugins["nav_tabs"]])
        feed = self._get("/api/info_feed?filter=all")[1]
        self.assertTrue(feed["ok"])
        self.assertEqual(len(feed["items"]), 8)
        self.assertEqual(feed["semester"]["id"], "2026-fall")
        filtered = self._post("/api/info_feed/subscriptions",
                              {"source_ids": ["org_notice"]})
        self.assertEqual(filtered["source_ids"], ["org_notice"])
        subscribed = self._get("/api/info_feed?filter=subscribed")[1]
        self.assertTrue(all(row["source_id"] == "org_notice"
                            for row in subscribed["items"]))
        added = self._post("/api/info_feed/add-ddl", {"item_id": "demo-001"})
        self.assertTrue(added["ok"])
        again = self._post("/api/info_feed/add-ddl", {"item_id": "demo-001"})
        self.assertTrue(again["already"])
        synced = self._post("/api/info_feed/sync", {"items": [{
            "id": "push-web", "source_id": "cs_push",
            "title": "网页同步条目", "published_at": "2026-12-14",
        }]})
        self.assertEqual(synced["added"], 1)
        catalog = load_json(BUNDLE / "feed_catalog.example.json")
        catalog["quick_links"].append({
            "id": "portal", "label": "信息门户",
            "type": "link", "url": "https://example.com/portal"})
        updated = self._post("/api/info_feed/catalog", catalog)
        self.assertTrue(updated["ok"])
        self.assertIn("portal",
                      [link["id"] for link in updated["quick_links"]])

    def test_summary_route_is_lightweight_and_tracks_unread(self) -> None:
        summary = self._get("/api/info_feed?summary=1")[1]
        self.assertTrue(summary["ok"])
        self.assertTrue(summary["summary"])
        self.assertEqual(summary["counts"]["unread"], 8)
        self.assertIsInstance(summary["counts"]["unread_today"], int)
        self.assertLessEqual(summary["counts"]["unread_today"], 8)
        self.assertEqual(len(summary["unread_items"]), 5)
        self.assertEqual(
            set(summary["unread_items"][0]),
            {"id", "title", "source_id", "date", "channels", "url"})
        self.assertNotIn("items", summary)
        self.assertNotIn("groups", summary)
        marked = self._post("/api/info_feed/read", {"item_id": "demo-001"})
        refreshed = self._get("/api/info_feed?summary=1")[1]
        self.assertEqual(refreshed["counts"]["unread"], marked["unread"])
        self.assertEqual(refreshed["counts"]["unread"], 7)

    def test_feed_script_handles_foreground_refresh_event(self) -> None:
        source = (BUNDLE / "web" / "feed.js").read_text(encoding="utf-8")
        for marker in ("folioforge:info-feed-refresh", "detail.counts",
                       "load(PANEL)"):
            self.assertIn(marker, source)

    def test_calendar_read_widget_routes(self) -> None:
        calendar_view = self._get(
            "/api/info_feed/academic-calendar?semester=2026-fall")[1]
        self.assertTrue(calendar_view["ok"])
        self.assertTrue(calendar_view["calendar"]["semesters"])
        self.assertIn("banner", calendar_view["current"])
        marked = self._post("/api/info_feed/read", {"item_id": "demo-001"})
        self.assertTrue(marked["ok"])
        feed = self._get("/api/info_feed?filter=all")[1]
        self.assertEqual(feed["counts"]["visible"], 7)
        self.assertNotIn("demo-001", [row["id"] for row in feed["items"]])
        shown = self._get("/api/info_feed?filter=all&show_read=1")[1]
        self.assertEqual(shown["counts"]["visible"], 8)
        self.assertTrue(shown["show_read"])
        widget = self._get(
            "/api/info_feed/widgets/sample_grid?semester=2026-fall")[1]
        self.assertTrue(widget["ok"])
        self.assertEqual(widget["widget"]["view"], "slot_grid")
        self.assertTrue(widget["example"])
        saved = self._post("/api/info_feed/widgets/local_grid", {
            "view": "slot_grid",
            "title": "本地时段",
            "payload": {
                "days": [{"date": "2026-12-14", "label": "今天",
                          "weekday": "周一"}],
                "periods": [1, 2, 3],
                "rooms": [{"area": "east", "name": "A101", "seats": 30,
                           "slots": {"2026-12-14": {"1": "free"}}}],
            },
        })
        self.assertTrue(saved["ok"])
        fetched = self._get(
            "/api/info_feed/widgets/local_grid?semester=2026-fall")[1]
        self.assertFalse(fetched["example"])
        self.assertEqual(fetched["widget"]["payload"]["periods"][0]["index"], 1)
        refresh = self._post(
            "/api/info_feed/widgets/local_grid/refresh", {})
        self.assertFalse(refresh["ok"])
        self.assertEqual(refresh["error"]["code"], "hook_unavailable")
        queue = self._get(
            "/api/info_feed/delivery-queue?semester=2026-fall")[1]
        self.assertTrue(queue["ok"])
        self.assertEqual(queue["summary"]["total"], 4)
        pushed = self._post("/api/info_feed/delivery-queue", {
            "summary": {"total": 3, "pending": 1, "sent": 1, "dropped": 1},
            "records": [
                {"id": "w1", "source": "网关", "status": "sent",
                 "timestamp": "2026-12-14 08:00", "title": "早报",
                 "detail": "已送达"},
                {"id": "w2", "source": "网关", "status": "dropped",
                 "timestamp": "2026-12-14 08:05", "title": "提醒",
                 "detail": "丢弃：通道未绑定"},
            ],
        })
        self.assertTrue(pushed["ok"])
        dropped = self._get(
            "/api/info_feed/delivery-queue?status=dropped&semester=2026-fall")[1]
        self.assertEqual([row["id"] for row in dropped["records"]], ["w2"])
        self.assertIn("通道未绑定", dropped["records"][0]["detail"])

    def test_notify_read_all_and_nav_badge_routes(self) -> None:
        plugins = self._get("/api/plugins?probe=0")[1]
        tab = next(item for item in plugins["nav_tabs"]
                   if item["id"] == "info_feed")
        self.assertEqual(tab["badge"], 8)
        now = datetime(2026, 12, 15, 10, 0)
        with mock.patch.object(store, "_now", return_value=now):
            site = self._post("/api/info_feed/notify", {
                "channel": "course_site", "kind": "assignment", "tier": "action",
                "course": "示例课程A", "title": "第五章作业",
                "summary": "请于12月20日 23:59前提交",
                "deadline": "2026-12-20 23:59",
                "url": "https://example.com/assign/5",
                "published_at": "2026-12-15 10:00",
            })
        self.assertTrue(site["ok"])
        self.assertEqual(site["action"], "created")
        self.assertEqual(site["channel_label"], "教学网")
        self.assertGreater(site["ddl_id"], 0)
        with mock.patch.object(store, "_now", return_value=now):
            email = self._post("/api/info_feed/notify", {
                "channel": "email", "kind": "mail", "tier": "info",
                "course": "示例课程A",
                "title": "【教学网通知】示例课程A 第五章作业 作业提交提醒",
                "summary": "邮件摘要：周五前提交作业",
                "published_at": "2026-12-15 10:05",
            })
        self.assertEqual(email["action"], "merged")
        self.assertEqual(email["channel_label"], "教学网 · 邮件同步")
        self.assertEqual(email["item_id"], site["item_id"])
        feed = self._get(
            "/api/info_feed?filter=all&show_read=1&channel=email&semester=2026-fall")[1]
        self.assertEqual([row["id"] for row in feed["items"]],
                         [site["item_id"]])
        row = feed["items"][0]
        self.assertEqual(row["channel_label"], "教学网 · 邮件同步")
        self.assertEqual(row["url"], "https://example.com/assign/5")
        self.assertEqual(row["email_summary"], "邮件摘要：周五前提交作业")
        tab = next(item for item in self._get("/api/plugins?probe=0")[1]["nav_tabs"]
                   if item["id"] == "info_feed")
        self.assertEqual(tab["badge"], 9)
        marked = self._post("/api/info_feed/read",
                            {"item_id": site["item_id"], "read": True})
        self.assertEqual(marked["unread"], 8)
        unread = self._get(
            "/api/info_feed?filter=all&show_read=0&unread=1&semester=2026-fall")[1]
        self.assertEqual(len(unread["items"]), 8)
        tab = next(item for item in self._get("/api/plugins?probe=0")[1]["nav_tabs"]
                   if item["id"] == "info_feed")
        self.assertEqual(tab["badge"], 8)
        read_all = self._post("/api/info_feed/read-all", {})
        self.assertEqual(read_all["marked"], 8)
        self.assertEqual(read_all["unread"], 0)
        empty = self._get(
            "/api/info_feed?filter=all&show_read=0&unread=1&semester=2026-fall")[1]
        self.assertEqual(empty["items"], [])
        tab = next(item for item in self._get("/api/plugins?probe=0")[1]["nav_tabs"]
                   if item["id"] == "info_feed")
        self.assertEqual(tab["badge"], 0)


class FeedWiringTests(unittest.TestCase):
    def test_examples_and_manifest_are_neutral(self) -> None:
        catalog = load_json(BUNDLE / "feed_catalog.example.json")
        items = load_json(BUNDLE / "feed_items.example.json")["items"]
        self.assertEqual([group["id"] for group in catalog["groups"]],
                         ["org_main", "dept_cs"])
        self.assertEqual(catalog["quick_links"][0]["type"],
                         "calendar_widget")
        self.assertTrue(items and all("source_id" in row for row in items))
        manifest = load_json(BUNDLE / "plugin.json")
        self.assertEqual(manifest["id"], "info_feed")
        self.assertFalse(manifest["default_enabled"])
        self.assertEqual(manifest["nav_tabs"][0]["render"], "web/feed.js")
        paths = [entry["path"] for entry in manifest["api_handlers"]]
        for path in ("/api/info_feed", "/api/info_feed/subscriptions",
                     "/api/info_feed/add-ddl", "/api/info_feed/sync",
                     "/api/info_feed/catalog", "/api/info_feed/read",
                     "/api/info_feed/read-all", "/api/info_feed/notify",
                     "/api/info_feed/academic-calendar",
                     "/api/info_feed/academic-calendar/parse-image",
                     "/api/info_feed/delivery-queue",
                     "/api/info_feed/widgets/<widget_id>",
                     "/api/info_feed/widgets/<widget_id>/refresh"):
            self.assertIn(path, paths)
        self.assertEqual(manifest["version"], "1.3.3")
        self.assertEqual(manifest["gateway_commands"][0]["name"], "feed")
        self.assertTrue((BUNDLE / "academic_calendar.example.json").is_file())
        self.assertTrue((BUNDLE / "widgets.example.json").is_file())
        self.assertTrue((BUNDLE / "delivery_queue.example.json").is_file())
        calendar_example = load_json(
            BUNDLE / "academic_calendar.example.json")
        self.assertEqual(len(calendar_example["semesters"]), 2)
        widget_example = load_json(BUNDLE / "widgets.example.json")
        self.assertEqual(set(widget_example["widgets"]),
                         {"sample_grid", "sample_places"})
        self.assertEqual(
            widget_example["widgets"]["sample_grid"]["payload"]["filter"],
            {"label": "现在空的", "mode": "now"})
        delivery_example = load_json(BUNDLE / "delivery_queue.example.json")
        self.assertEqual(delivery_example["summary"]["total"], 4)
        self.assertEqual(
            {row["status"] for row in delivery_example["records"]},
            {"sent", "pending", "dropped"})
        self.assertEqual(
            {link["type"] for link in catalog["quick_links"]},
            {"calendar_widget", "widget"})
        neutral = json.dumps([catalog, calendar_example, widget_example,
                              delivery_example], ensure_ascii=False)
        for url in re.findall(r"https?://[^\s\"']+", neutral):
            self.assertTrue(url.startswith(("https://example.com",
                                            "http://example.com",
                                            "https://example.org",
                                            "http://example.org")), url)
        self.assertNotIn("://localhost", neutral)
        js = (BUNDLE / "web" / "feed.js").read_text(encoding="utf-8")
        for token in ("quick_links", "calendar_widget", "+ 添加订阅",
                      "已订阅", "一键转为 DDL", "已转 DDL", "标为已读",
                      "标为未读", "打开原链接", "今天", "明天",
                      "feedDateLabel", "state/feed_subscriptions.json",
                      "要报名", "截止", "state/feed_read.json",
                      "academic-calendar", "parse-image", "照片转校历",
                      "复制校历识别提示词", "保存并应用", "slot_grid",
                      "occupancy_list", "现在空的", "当前可用", "返回资讯",
                      "widgets/", "投递记录", "delivery-queue", "if-dq",
                      "if-w-filter", "roomMatchesFilter",
                      "教学网 · 邮件同步", "一键全部已读", "if-mode-filter",
                      "if-read-all", "read-all", "channelMeta",
                      "/api/info_feed/add-ddl", "email_summary",
                      "data-mode=\"unread\"", "data-mode=\"course_site\"",
                      "data-mode=\"email\"",
                      'value="${esc(source.id)}"',
                      ".map(el=>el.dataset.source)"):
            self.assertIn(token, js, token)
        self.assertNotIn("已加待办", js)
        self.assertNotIn("取消已阅", js)
        from src.web.page import combined_page_source
        page = combined_page_source()
        for token in ("tab-unread", "setTabBadge", "renderTabBadge",
                      "通知入库", "source_label === \"info_feed\"",
                      "手机配对", 'title="手机访问 / 配对码"',
                      "@media(max-width:1440px)", ".topbar .tab",
                      ".topbar .top-actions .btn"):
            self.assertIn(token, page, token)
        self.assertNotIn('<span class="pairing-long">手机访问 / 配对码</span>',
                         page)
        self.assertEqual(js.count('id="if-w-filter"'), 1)
        self.assertNotIn("if-w-now-free", js)
        self.assertNotIn("if-w-all-free", js)
        self.assertNotIn(b"\r\n", js.encode("utf-8"))


@unittest.skipUnless(NODE, "node 未安装，跳过 JS 用例")
class FeedJsTests(unittest.TestCase):
    def test_node_check_and_date_labels(self) -> None:
        js_path = BUNDLE / "web" / "feed.js"
        result = subprocess.run([NODE, "--check", str(js_path)],
                                capture_output=True, text=True, timeout=60,
                                encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
function grab(sig){
  const start = src.indexOf(sig);
  if(start < 0) throw new Error('missing ' + sig);
  const end = src.indexOf('\n  }\n', start);
  return src.slice(start, end + 4);
}
const weekLine = src.slice(src.indexOf('const WEEKDAYS ='),
  src.indexOf('\n', src.indexOf('const WEEKDAYS =')) + 1);
eval(weekLine.replace('const WEEKDAYS', 'var WEEKDAYS'));
eval(grab('function parseFeedDate('));
eval(grab('function feedDateLabel('));
const today = new Date(2026, 11, 13);
process.stdout.write(JSON.stringify([
  feedDateLabel('2026-12-13', today),
  feedDateLabel('2026-12-14', today),
  feedDateLabel('2026-12-18', today),
  feedDateLabel('', today),
]));
"""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        (tmp / "date.js").write_text(harness, encoding="utf-8")
        result = subprocess.run([NODE, str(tmp / "date.js"), str(js_path)],
                                capture_output=True, text=True, timeout=60,
                                encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout),
                         ["今天", "明天", "12月18日 周五", "日期待定"])

    def test_slot_filter_single_checkbox(self) -> None:
        js_path = BUNDLE / "web" / "feed.js"
        js = js_path.read_text(encoding="utf-8")
        self.assertEqual(js.count('id="if-w-filter"'), 1)
        self.assertNotIn("if-w-now-free", js)
        self.assertNotIn("if-w-all-free", js)
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
function grab(sig){
  const start = src.indexOf(sig);
  if(start < 0) throw new Error('missing ' + sig);
  const end = src.indexOf('\n  }\n', start);
  return src.slice(start, end + 4);
}
eval(grab('function roomMatchesFilter('));
const periods = [{index: 1}, {index: 2}, {index: 3}];
const room = {slots: {d: {'1': 'free', '2': 'free', '3': 'busy'}}};
const allFree = {slots: {d: {'1': 'free', '2': 'free', '3': 'free'}}};
process.stdout.write(JSON.stringify([
  roomMatchesFilter(room, 'd', periods, 2, 'now'),
  roomMatchesFilter(room, 'd', periods, 2, 'rest'),
  roomMatchesFilter(allFree, 'd', periods, 2, 'rest'),
  roomMatchesFilter(room, 'd', periods, 3, 'now'),
]));
"""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        (tmp / "filter.js").write_text(harness, encoding="utf-8")
        result = subprocess.run([NODE, str(tmp / "filter.js"),
                                 str(js_path)],
                                capture_output=True, text=True, timeout=60,
                                encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout),
                         [True, False, True, False])

    def test_channel_meta_labels(self) -> None:
        js_path = BUNDLE / "web" / "feed.js"
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
function line(prefix){
  const start = src.indexOf(prefix);
  if(start < 0) throw new Error('missing ' + prefix);
  return src.slice(start, src.indexOf('\n', start) + 1);
}
function grab(sig){
  const start = src.indexOf(sig);
  if(start < 0) throw new Error('missing ' + sig);
  const end = src.indexOf('\n  }\n', start);
  return src.slice(start, end + 4);
}
eval(line('const CHANNEL_TONES =').replace('const CHANNEL_TONES', 'var CHANNEL_TONES'));
eval(grab('function channelMeta('));
process.stdout.write(JSON.stringify([
  channelMeta({channels: ["course_site", "email"]}),
  channelMeta({channels: ["course_site"]}),
  channelMeta({channels: ["email"]}),
  channelMeta({channels: []}),
]));
"""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        (tmp / "channel.js").write_text(harness, encoding="utf-8")
        result = subprocess.run([NODE, str(tmp / "channel.js"), str(js_path)],
                                capture_output=True, text=True, timeout=60,
                                encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        values = json.loads(result.stdout)
        self.assertEqual(values[0],
                         {"tone": "violet", "label": "教学网 · 邮件同步"})
        self.assertEqual(values[1], {"tone": "blue", "label": "教学网"})
        self.assertEqual(values[2], {"tone": "teal", "label": "邮箱"})
        self.assertIsNone(values[3])

    def test_mode_filter_badge_only_on_unread_when_unread_positive(self) -> None:
        js_path = BUNDLE / "web" / "feed.js"
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
function grab(sig){
  const start = src.indexOf(sig);
  if(start < 0) throw new Error('missing ' + sig);
  const end = src.indexOf('\n  }\n', start);
  return src.slice(start, end + 4);
}
const MODE_LABELS = {all: "全部", unread: "未读", course_site: "教学网", email: "邮箱"};
const esc = value => String(value);
let STATE = {mode: "all"};
let DATA = null;
let PANEL = null;
eval(grab('function paintModeFilter('));
function run(counts){
  DATA = {counts};
  const nodes = ["all", "unread", "course_site", "email"].map(mode=>({
    dataset: {mode}, innerHTML: "", active: false,
    classList: {toggle(cls, on){ if(cls === "active") this._active = on; }},
  }));
  const root = {querySelectorAll: ()=>nodes};
  paintModeFilter(root);
  return Object.fromEntries(nodes.map(node=>[node.dataset.mode, node.innerHTML]));
}
process.stdout.write(JSON.stringify({
  zero: run({total: 8, unread: 0, unread_channels: {course_site: 0, email: 0}}),
  three: run({total: 8, unread: 3, unread_channels: {course_site: 2, email: 1}}),
}));
"""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        (tmp / "mode_badge.js").write_text(harness, encoding="utf-8")
        result = subprocess.run([NODE, str(tmp / "mode_badge.js"), str(js_path)],
                                capture_output=True, text=True, timeout=60,
                                encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        values = json.loads(result.stdout)
        zero = values["zero"]
        three = values["three"]
        for mode in ("all", "unread", "course_site", "email"):
            self.assertNotIn("if-unread-count", zero[mode])
        for mode in ("all", "course_site", "email"):
            self.assertNotIn("if-unread-count", three[mode])
            self.assertEqual(three[mode], {"all": "全部", "course_site": "教学网",
                                           "email": "邮箱"}[mode])
        self.assertEqual(three["unread"],
                         '未读 <span class="if-unread-count">3</span>')

    def test_feed_time_window_kind_and_precision_helpers(self) -> None:
        js_path = BUNDLE / "web" / "feed.js"
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
function grab(sig){
  const start = src.indexOf(sig);
  if(start < 0) throw new Error('missing ' + sig);
  const end = src.indexOf('\n  }\n', start);
  return src.slice(start, end + 4);
}
const kStart = src.indexOf('const KIND_LABELS =');
const kEnd = src.indexOf('const STATUS_TONES =', kStart);
eval(src.slice(kStart, kEnd).replace(/const /g, 'var '));
eval(grab('function fmtWhenShort('));
eval(grab('function fmtEventWindow('));
eval(grab('function kindMeta('));
eval(grab('function precisionLabel('));
process.stdout.write(JSON.stringify({
  exam: fmtEventWindow({event_time: "2026-12-31 08:30", event_end: "2026-12-31 10:30"}),
  cross: fmtEventWindow({event_time: "2026-12-31 23:00", event_end: "2027-01-01 01:00"}),
  single: fmtEventWindow({event_time: "2026-12-31 08:30"}),
  scopeKind: kindMeta({kind: "exam_scope", kind_label: "考试范围"}),
  examKind: kindMeta({kind: "exam"}),
  exact: precisionLabel("exact"),
  fallback: precisionLabel("fallback"),
}));
"""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        (tmp / "window.js").write_text(harness, encoding="utf-8")
        result = subprocess.run([NODE, str(tmp / "window.js"), str(js_path)],
                                capture_output=True, text=True, timeout=60,
                                encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        values = json.loads(result.stdout)
        self.assertEqual(values["exam"], "12-31 08:30–10:30")
        self.assertEqual(values["cross"], "12-31 23:00–01-01 01:00")
        self.assertEqual(values["single"], "12-31 08:30")
        self.assertEqual(values["scopeKind"], {"tone": "amber", "label": "考试范围"})
        self.assertEqual(values["examKind"], {"tone": "red", "label": "考试"})
        self.assertIn("精确", values["exact"])
        self.assertIn("fallback", values["fallback"])
        self.assertIn("非精确", values["fallback"])


class FeedCardSubscriptionTests(unittest.TestCase):
    def test_card_subscription_toggle_wiring_and_sync_with_node(self) -> None:
        js_path = BUNDLE / "web" / "feed.js"
        src = js_path.read_text(encoding="utf-8")
        for token in (
            "data-sub-toggle=",
            "function toggleCardSubscription(",
            "/api/info_feed/subscriptions",
            "已订阅 ",
            "+ 订阅 ",
        ):
            self.assertIn(token, src)
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const fnStart = src.indexOf('async function toggleCardSubscription(btn){');
const fnEnd = src.indexOf('\n  async function addTodo(', fnStart);
if (fnStart < 0 || fnEnd < 0) throw new Error('missing toggleCardSubscription');
function makeBtn(sourceId, sourceName, sub){
  return {
    dataset: {subToggle: sourceId, subName: sourceName, subState: sub ? '1' : '0'},
    disabled: false,
    title: '',
    textContent: sub ? `已订阅 ${sourceName}` : `+ 订阅 ${sourceName}`,
    _cls: {active: sub},
    classList: {toggle(c, on){ this._owner._cls[c] = Boolean(on); }},
  };
}
const b1 = makeBtn('cs_news', '院系新闻', false);
const b2 = makeBtn('cs_news', '院系新闻', false);
const b3 = makeBtn('lib_notice', '图书馆', true);
[b1, b2, b3].forEach(b=>{ b.classList._owner = b; });
let apiCalls = [];
let toasts = [];
let renderCountsCalls = 0;
let paintCalls = 0;
const PANEL = {querySelectorAll: ()=>[b1, b2, b3]};
const STATE = {filter: 'all'};
const DATA = {
  groups: [], counts: {},
  items: [{source_id: 'cs_news', subscribed: false}, {source_id: 'lib_notice', subscribed: true}],
};
const F = {
  async api(path, opts){
    apiCalls.push({path, method: opts.method, body: JSON.parse(opts.body)});
    return {groups: [{id: 'g1'}], counts: {subscribed_sources: 2}};
  },
  toast(msg){ toasts.push(msg); },
};
const renderCounts = ()=>{ renderCountsCalls += 1; };
const paintModeFilter = ()=>{ paintCalls += 1; };
const load = async ()=>{};
const document = PANEL;
eval(src.slice(fnStart, fnEnd));
toggleCardSubscription(b1).then(()=>{
  process.stdout.write(JSON.stringify({
    apiCalls, toasts, renderCountsCalls, paintCalls,
    b1: {state: b1.dataset.subState, text: b1.textContent, sub: b1._cls.active, disabled: b1.disabled},
    b2: {state: b2.dataset.subState, text: b2.textContent, sub: b2._cls.active, disabled: b2.disabled},
    b3: {state: b3.dataset.subState, text: b3.textContent, sub: b3._cls.active},
    itemSub: DATA.items[0].subscribed,
  }));
});
"""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        (tmp / "card_sub.js").write_text(harness, encoding="utf-8")
        result = subprocess.run(
            [NODE, str(tmp / "card_sub.js"), str(js_path)],
            capture_output=True, text=True, timeout=60, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout)
        self.assertEqual(out["apiCalls"], [{
            "path": "/api/info_feed/subscriptions",
            "method": "POST",
            "body": {"toggles": {"cs_news": True}},
        }])
        self.assertEqual(out["b1"]["state"], "1")
        self.assertEqual(out["b1"]["text"], "已订阅 院系新闻")
        self.assertEqual(out["b2"]["state"], "1")
        self.assertEqual(out["b2"]["text"], "已订阅 院系新闻")
        self.assertTrue(out["b2"]["sub"])
        self.assertFalse(out["b2"]["disabled"])
        self.assertTrue(out["itemSub"])

    def test_info_feed_calendar_button_only_for_dated_items(self) -> None:
        js_path = BUNDLE / "web" / "feed.js"
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const s1 = src.indexOf('const WEEKDAYS =');
const e1 = src.indexOf('function kindMeta(', s1);
const s2 = src.indexOf('function itemCard(item){');
const e2 = src.indexOf('function renderTimeline(', s2);
const pad2 = n => String(n).padStart(2, '0');
const esc = s => String(s == null ? '' : s);
const badge = (c, t) => `<span>${t}</span>`;
const channelMeta = () => null;
const kindMeta = () => null;
const CATEGORY_TONES = {};
const precisionLabel = v => String(v || '');
const F = { fmtWhen: s => String(s || ''), esc: s => String(s == null ? '' : s), badge: (c, t) => `<span>${t}</span>` };
eval(src.slice(s1, e1) + '\n' + src.slice(s2, e2));
const datedHtml = itemCard({id: 'd1', title: '带期中时间', deadline: '2026-10-20 18:00'});
const rangeHtml = itemCard({id: 'd2', title: '讲座时段', event_time: '2026-10-22 14:00', event_end: '2026-10-22 16:00'});
const plainHtml = itemCard({id: 'd3', title: '纯通知无日程', published_at: '2026-10-18 09:00'});
process.stdout.write(JSON.stringify({datedHtml, rangeHtml, plainHtml}));
"""
        cp = subprocess.run([NODE, "-e", harness, str(js_path)],
                            capture_output=True, text=True,
                            encoding="utf-8", timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        res = json.loads(cp.stdout)
        self.assertIn('data-feed-calendar="2026-10-20"', res["datedHtml"])
        self.assertIn("在日历中查看", res["datedHtml"])
        self.assertIn('data-feed-calendar="2026-10-22"', res["rangeHtml"])
        self.assertNotIn("data-feed-calendar", res["plainHtml"])
        self.assertNotIn("在日历中查看", res["plainHtml"])

    def test_info_feed_summary_polling_gated_by_enabled_plugin(self) -> None:
        core_path = Path(__file__).resolve().parents[1] / "src" / "web" / "assets" / "app" / "core.js"
        main_path = Path(__file__).resolve().parents[1] / "src" / "web" / "assets" / "app" / "main.js"
        harness = r"""
const fs = require('fs');
const coreSrc = fs.readFileSync(process.argv[1], 'utf8');
const mainSrc = fs.readFileSync(process.argv[2], 'utf8');
const grab = (src, startTok, endTok) => {
  const s = src.indexOf(startTok);
  if (s < 0) throw new Error('missing ' + startTok);
  const e = src.indexOf(endTok, s);
  if (e < 0) throw new Error('missing ' + endTok);
  return src.slice(s, e);
};
let state = {
  PLUGIN_META: {plugins: [], nav_tabs: []},
  PLUGIN_META_LOADED: false,
  PLUGIN_META_PROMISE: null,
  LOCAL_CLIENT: true,
  TABLET_LAYOUT: false,
  loaders: {
    applyDeviceBridgeState: () => {},
    loadTabletWorkspace: () => {},
  },
};
let apiCalls = [];
let pluginsResp = {plugins: [], nav_tabs: []};
const api = async (path) => {
  apiCalls.push(path);
  if (path.startsWith('/api/plugins')) return pluginsResp;
  if (path === '/api/info_feed?summary=1') return {ok: true, unread: 3};
  throw new Error('unexpected api ' + path);
};
const rebuildNav = () => {};
const renderAffairsShortcuts = () => {};
const scheduleNavOverflow = () => {};
const applied = [];
const applyInfoFeedSummary = (data, reason) => applied.push({unread: data.unread, reason});
const writeHomeSnapshot = () => {};
eval(grab(coreSrc, 'function pluginEnabled(', 'function deviceBridgeEnabled('));
eval(grab(coreSrc, 'let _pluginMetaResolve = null;', 'function loadScript('));
eval(grab(mainSrc, 'async function refreshInfoFeedUnread(', 'function runForegroundInstantSync('));

(async () => {
  // 1) Cold-start race before refreshPlugins finishes: must wait and skip when info_feed absent
  ensurePluginMetaPromise();
  const coldTask = refreshInfoFeedUnread('cold_start');
  await new Promise(r => setTimeout(r, 15));
  const callsBeforeResolve = apiCalls.slice();
  pluginsResp = {plugins: [{id: 'study_pack', enabled: true}], nav_tabs: []};
  await refreshPlugins(false, false);
  const coldDisabledRes = await coldTask;
  const callsAfterDisabled = apiCalls.slice();

  // 2) Enabled info_feed during cold start resolves and triggers /api/info_feed?summary=1
  apiCalls = [];
  state.PLUGIN_META = {plugins: [], nav_tabs: []};
  state.PLUGIN_META_LOADED = false;
  state.PLUGIN_META_PROMISE = null;
  ensurePluginMetaPromise();
  const coldTask2 = refreshInfoFeedUnread('cold_start');
  pluginsResp = {plugins: [{id: 'info_feed', enabled: true}], nav_tabs: []};
  await refreshPlugins(false, false);
  const coldEnabledRes = await coldTask2;
  const callsAfterEnabled = apiCalls.slice();

  // 3) Toggle off later suppresses foreground polling immediately
  apiCalls = [];
  state.PLUGIN_META = {plugins: [{id: 'info_feed', enabled: false}], nav_tabs: []};
  const fgDisabledRes = await refreshInfoFeedUnread('foreground');

  process.stdout.write(JSON.stringify({
    callsBeforeResolve,
    coldDisabledRes,
    callsAfterDisabled,
    coldEnabledRes,
    callsAfterEnabled,
    fgDisabledRes,
    callsWhenDisabledAfterLoad: apiCalls.slice(),
    applied,
  }));
})().catch(err => { console.error(err); process.exit(1); });
"""
        cp = subprocess.run([NODE, "-e", harness, str(core_path), str(main_path)],
                            capture_output=True, text=True,
                            encoding="utf-8", timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        res = json.loads(cp.stdout)
        self.assertEqual(res["callsBeforeResolve"], [])
        self.assertIsNone(res["coldDisabledRes"])
        self.assertEqual(res["callsAfterDisabled"], ["/api/plugins?probe=0"])
        self.assertEqual(res["coldEnabledRes"], {"ok": True, "unread": 3})
        self.assertEqual(res["callsAfterEnabled"],
                         ["/api/plugins?probe=0", "/api/info_feed?summary=1"])
        self.assertIsNone(res["fgDisabledRes"])
        self.assertEqual(res["callsWhenDisabledAfterLoad"], [])
        self.assertEqual(res["applied"], [{"unread": 3, "reason": "cold_start"}])


if __name__ == "__main__":
    unittest.main()
