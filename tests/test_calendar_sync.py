# -*- coding: utf-8 -*-
"""Calendar Sync 插件：.ics 生成、Gist 推送、令牌订阅、事件自动同步与健康探针。"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.planner.ddl import add_ddl  # noqa: E402
from src.plugins import PluginRegistry  # noqa: E402
from src.plugins.catalog import find_entry, load_catalog  # noqa: E402
from src.plugins.health import register_external_probes  # noqa: E402
from src.plugins.loader import load_manifest  # noqa: E402
from src.web.server import create_web_server  # noqa: E402

BUNDLE = ROOT / "registry" / "bundles" / "calendar_sync"
LOOPBACK = ".".join(("127", "0", "0", "1"))

_spec = importlib.util.spec_from_file_location(
    "calendar_sync_plugin_under_test", BUNDLE / "plugin.py")
plugin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(plugin)

CLOCK = datetime(2026, 12, 13, 10, 0).astimezone()


def _asset(workspace: Path) -> Workspace:
    return Workspace.open(workspace)


class CalendarSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.workspace = _asset(self.wb)

    def tearDown(self) -> None:
        plugin.on_disable({"workspace_root": str(self.wb)})

    def _config(self) -> dict:
        return plugin.ensure_config(self.wb)

    def test_manifest_settings_shortcuts_permissions(self) -> None:
        manifest = load_manifest(BUNDLE / "plugin.json")
        self.assertEqual(manifest.plugin_id, "calendar_sync")
        self.assertIn("host.events.read", manifest.permissions)
        self.assertIn("network.gist", manifest.permissions)
        self.assertEqual(manifest.settings["render"], "web/settings.js")
        self.assertEqual(manifest.settings["label"], "日历订阅 & 配置")
        self.assertEqual(manifest.shortcuts[0]["surface"], "affairs")
        self.assertEqual(manifest.health_checks[0]["id"], "calendar_sync.sync")
        raw_routes = {entry["path"]: entry for entry in manifest.api_handlers}
        self.assertTrue(raw_routes["/api/plugins/calendar_sync/feed.ics"]["raw"])
        self.assertTrue(raw_routes["/api/plugins/calendar_sync/feed.ics"]["public"])
        catalog = load_catalog()
        entry = find_entry("calendar_sync", catalog)
        self.assertEqual(entry["source_type"], "official")
        self.assertTrue(entry["verified"])
        self.assertTrue((ROOT / entry["bundle_path"] / "plugin.json").is_file())

    def test_mobile_agenda_assets(self) -> None:
        source = (BUNDLE / "web" / "calendar.js").read_text(encoding="utf-8")
        styles = (BUNDLE / "web" / "calendar.css").read_text(encoding="utf-8")
        self.assertIn("cal-mobile-agenda", source)
        self.assertIn("agendaHtml", source)
        self.assertIn("?v=1.2.3", source)
        self.assertIn("@media(max-width:767px)", styles)
        self.assertIn(".cal-mobile-agenda", styles)
        self.assertIn(".cal-mobile-course", styles)

    def test_ics_rfc_vtimezone_valarm_and_escaping(self) -> None:
        config = self._config()
        config["events"]["alarm_minutes"] = 45
        add_ddl(self.wb / "ddls.json", course="calculus-1",
                title="极限, 作业; 第二行\n续行", due="2026-12-20 18:30",
                semester="2026-fall", source_label="test")
        add_ddl(self.wb / "ddls.json", course="intro-cs",
                title="只含日期的待办", due="2026-12-22",
                semester="2026-fall", source_label="test")
        built = plugin.build_ics(self.workspace, config, now=CLOCK)
        content = built["content"]
        self.assertTrue(content.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertTrue(content.endswith("END:VCALENDAR\r\n"))
        self.assertIn("VERSION:2.0", content)
        self.assertIn("BEGIN:VTIMEZONE", content)
        self.assertIn("TZID:Asia/Shanghai", content)
        self.assertIn("TZOFFSETTO:+0800", content)
        self.assertIn("BEGIN:VALARM", content)
        self.assertIn("TRIGGER:-PT45M", content)
        self.assertIn("DTSTART;TZID=Asia/Shanghai:20261220T183000", content)
        self.assertIn("DTSTART;VALUE=DATE:20261222", content)
        self.assertIn("SUMMARY:极限\\, 作业\\; 第二行\\n续行", content)
        self.assertIn("BEGIN:VEVENT", content)
        self.assertGreaterEqual(built["counts"]["ddl"], 4)
        # intro-cs 已有 pending DDL 考试事件（ddl-4 期中测验），不再重复输出全天 exam-intro-cs。
        self.assertEqual(built["counts"]["exams"], 1)
        self.assertIn("UID:exam-calculus-1@", content)
        self.assertIn("UID:ddl-4@", content)
        self.assertNotIn("UID:exam-intro-cs@", content)
        for line in content.split("\r\n"):
            self.assertLessEqual(len(line.encode("utf-8")), 75,
                                 f"超过 75 字节未折行：{line[:40]}…")
        no_alarm = dict(config)
        no_alarm["events"] = dict(config["events"], alarm_minutes=0)
        self.assertNotIn("BEGIN:VALARM",
                         plugin.build_ics(self.workspace, no_alarm,
                                          now=CLOCK)["content"])

    def test_semester_scope_filter(self) -> None:
        config = self._config()
        add_ddl(self.wb / "ddls.json", course="calculus-1",
                title="历史学期待办", due="2026-12-21",
                semester="2024-2025-spring", source_label="test")
        active_content = plugin.build_ics(self.workspace, config,
                                          now=CLOCK)["content"]
        self.assertNotIn("历史学期待办", active_content)
        all_config = dict(config)
        all_config["events"] = dict(config["events"], scope="all")
        all_content = plugin.build_ics(self.workspace, all_config,
                                       now=CLOCK)["content"]
        self.assertIn("历史学期待办", all_content)

    def test_exam_toggle_and_invalid_due_warning(self) -> None:
        config = self._config()
        config["events"]["include_exams"] = False
        built = plugin.build_ics(self.workspace, config, now=CLOCK)
        self.assertEqual(built["counts"]["exams"], 0)
        items = load_json(self.wb / "ddls.json")
        items.append({"id": 99, "course": "calculus-1", "title": "坏日期",
                      "due": "not-a-date", "status": "pending", "semester": ""})
        save_json(self.wb / "ddls.json", items)
        built = plugin.build_ics(self.workspace, config, now=CLOCK)
        self.assertTrue(any("DDL #99" in text for text in built["warnings"]))

    def test_exam_ddl_dedupe_per_course_and_completed_fallback(self) -> None:
        config = self._config()
        built = plugin.build_ics(self.workspace, config, now=CLOCK)
        content = built["content"]
        # intro-cs 的 pending 考试 DDL 已覆盖，不再出现 exam-intro-cs；calculus-1 保留全天考试事件。
        self.assertIn("UID:exam-calculus-1@", content)
        self.assertNotIn("UID:exam-intro-cs@", content)
        self.assertEqual(built["counts"]["exams"], 1)
        # 把 intro-cs 的考试 DDL 标完成：不再输出 ddl-4，由全天考试事件兜底，仍然每课 1 条。
        items = load_json(self.wb / "ddls.json")
        for item in items:
            if item.get("id") == 4:
                item["status"] = "completed"
        save_json(self.wb / "ddls.json", items)
        rebuilt = plugin.build_ics(Workspace.open(self.wb), config, now=CLOCK)
        content2 = rebuilt["content"]
        self.assertNotIn("UID:ddl-4@", content2)
        self.assertIn("UID:exam-intro-cs@", content2)
        self.assertEqual(rebuilt["counts"]["exams"], 2)

    def test_feed_download_and_token_reset(self) -> None:
        token = self._config()["webcal"]["token"]
        feed = plugin.get_feed(self.workspace, None, {"token": [token]})
        self.assertEqual(feed["status"], 200)
        self.assertEqual(feed["content_type"], "text/calendar; charset=utf-8")
        self.assertIn("BEGIN:VCALENDAR", feed["body"])
        self.assertEqual(plugin.get_feed(self.workspace, None,
                                         {"token": ["wrong"]})["status"], 403)
        self.assertEqual(plugin.get_feed(self.workspace, None,
                                         {"token": [""]})["status"], 403)
        download = plugin.get_calendar(self.workspace)
        self.assertEqual(download["status"], 200)
        self.assertIn("attachment", download["headers"]["Content-Disposition"])
        rotated = plugin.post_reset_token(self.workspace)["config"]["webcal"]["token"]
        self.assertNotEqual(rotated, token)
        self.assertEqual(plugin.get_feed(self.workspace, None,
                                         {"token": [token]})["status"], 403)
        self.assertEqual(plugin.get_feed(self.workspace, None,
                                         {"token": [rotated]})["status"], 200)

    def test_config_masks_gist_token_and_validates(self) -> None:
        view = plugin.post_config(self.workspace, {
            "gist": {"enabled": True, "gist_id": "abcdef123456",
                     "filename": "plan.ics", "token": "demo-gist-token"},
            "events": {"alarm_minutes": 999999, "timezone": "UTC",
                       "scope": "all", "include_exams": False},
        })
        gist = view["config"]["gist"]
        self.assertTrue(gist["enabled"])
        self.assertTrue(gist["token_set"])
        self.assertNotIn("token", gist)  # 绝不下发 Token 原文
        self.assertEqual(view["config"]["events"]["alarm_minutes"], 10080)
        self.assertEqual(view["config"]["events"]["timezone"], "UTC")
        self.assertEqual(view["config"]["events"]["scope"], "all")
        with self.assertRaises(ValueError):
            plugin.post_config(self.workspace, {
                "gist": {"filename": "bad name.txt"}})
        with self.assertRaises(ValueError):
            plugin.post_config(self.workspace, {
                "gist": {"gist_id": "含中文"}})
        cleared = plugin.post_config(self.workspace,
                                     {"clear_gist_token": True})
        self.assertFalse(cleared["config"]["gist"]["token_set"])

    def test_gist_push_success_failure_and_unchanged(self) -> None:
        calls = []

        def fake_poster(url, payload, headers, timeout):
            calls.append({"url": url, "payload": payload,
                          "auth": headers.get("Authorization", "")})
            return 200, json.dumps({"owner": {"login": "demo-user"}})

        plugin.post_config(self.workspace, {
            "gist": {"enabled": True, "gist_id": "abcdef123456",
                     "filename": "schedule.ics", "token": "demo-gist-token"}})
        first = plugin.sync_now(self.workspace, force=True,
                                reason="manual", now=CLOCK,
                                poster=fake_poster)
        self.assertEqual(first["status"], "ok")
        self.assertEqual(first["gist"]["status"], "ok")
        self.assertEqual(len(calls), 1)
        self.assertIn("Bearer demo-gist-token", calls[0]["auth"])
        self.assertTrue(calls[0]["url"].endswith("/gists/abcdef123456"))
        self.assertIn("schedule.ics", calls[0]["payload"]["files"])
        view = plugin.get_config(self.workspace)
        self.assertEqual(view["links"]["gist_https"],
                         "https://gist.githubusercontent.com/demo-user/"
                         "abcdef123456/raw/schedule.ics")
        self.assertTrue(view["links"]["gist_webcal"].startswith("webcal://"))
        self.assertEqual(plugin.health_calendar_sync(self.workspace)["status"],
                         "healthy")
        # 内容未变时默认不重复推送
        second = plugin.sync_now(self.workspace, force=False, now=CLOCK,
                                 poster=fake_poster)
        self.assertEqual(second["gist"]["status"], "unchanged")
        self.assertEqual(len(calls), 1)

        def failing_poster(url, payload, headers, timeout):
            return 401, "{}"

        failed = plugin.sync_now(self.workspace, force=True, now=CLOCK,
                                 poster=failing_poster)
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["status"], "error")
        health = plugin.health_calendar_sync(self.workspace)
        self.assertEqual(health["status"], "degraded")
        self.assertIn("失败", health["summary"])
        # 本地订阅文件仍然可用
        self.assertTrue(Path(plugin.ics_path(self.wb)).is_file())

    def test_event_driven_debounced_sync(self) -> None:
        os.environ[plugin.EVENT_DEBOUNCE_ENV] = "0.02"
        self.addCleanup(os.environ.pop, plugin.EVENT_DEBOUNCE_ENV, None)
        target = Path(plugin.ics_path(self.wb))
        if target.exists():
            target.unlink()
        add_ddl(self.wb / "ddls.json", course="calculus-1",
                title="事件驱动新增待办", due="2026-12-25 09:00",
                semester="2026-fall", source_label="test")
        plugin.on_host_event({"workspace_root": str(self.wb)},
                             "ddl.added", {"id": 1})
        deadline = time.time() + 5.0
        text = ""
        while time.time() < deadline:
            if target.is_file():
                text = target.read_text(encoding="utf-8")
                if "事件驱动新增待办" in text:
                    break
            time.sleep(0.05)
        self.assertIn("事件驱动新增待办", text)

    def test_timetable_updated_event_and_web_api_trigger_sync(self) -> None:
        os.environ[plugin.EVENT_DEBOUNCE_ENV] = "0.02"
        self.addCleanup(os.environ.pop, plugin.EVENT_DEBOUNCE_ENV, None)
        self.assertIn("timetable.updated", plugin.SYNC_EVENTS)
        self._prepare_semester_timetable()
        state_dir = self.wb / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        save_json(state_dir / "plugins.json", {
            "schema_version": "1.0",
            "plugins": {"calendar_sync": {"enabled": True,
                                           "source": "user"}},
        })
        server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://{LOOPBACK}:{server.server_address[1]}"

        def post(path: str, payload: dict) -> dict:
            request = urllib.request.Request(
                base + path, data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))

        target = Path(plugin.ics_path(self.wb))
        if target.exists():
            target.unlink()
        saved = post("/api/timetable/save", {"entry": {
            "title": "示例课表课程", "weekday": 4,
            "start_time": "10:10", "end_time": "12:00",
            "location": "示例楼 202", "weeks": [11, 12, 13, 14]}})
        self.assertTrue(saved["ok"])
        entry_id = saved["entry"]["id"]
        deadline = time.time() + 5.0
        text = ""
        while time.time() < deadline:
            if target.is_file():
                text = target.read_text(encoding="utf-8")
                if "示例课表课程" in text:
                    break
            time.sleep(0.05)
        self.assertIn("示例课表课程", text)
        self.assertIn("COUNT=4", text)
        deleted = post("/api/timetable/delete", {"id": entry_id})
        self.assertTrue(deleted["deleted"])
        deadline = time.time() + 5.0
        while time.time() < deadline:
            text = target.read_text(encoding="utf-8") if target.is_file() else ""
            if "示例课表课程" not in text:
                break
            time.sleep(0.05)
        self.assertNotIn("示例课表课程", text)

    def test_registry_event_broadcast_and_settings_surface(self) -> None:
        os.environ[plugin.EVENT_DEBOUNCE_ENV] = "0.02"
        self.addCleanup(os.environ.pop, plugin.EVENT_DEBOUNCE_ENV, None)
        registry = PluginRegistry(self.wb, plugins_dir=ROOT / "plugins")
        registry.toggle("calendar_sync")  # enable + on_enable
        self.assertTrue(registry.enabled("calendar_sync"))
        described = registry.describe()
        row = next(item for item in described["plugins"]
                   if item["id"] == "calendar_sync")
        self.assertEqual(row["settings"]["render"], "web/settings.js")
        self.assertTrue(row["shortcuts"])
        routes = registry.api_routes()
        feed = next(route for route in routes
                    if route["path"] == "/api/plugins/calendar_sync/feed.ics")
        self.assertTrue(feed["raw"] and feed["public"])
        self.assertIn("/api/plugins/calendar_sync/feed.ics",
                      registry.public_paths("GET"))
        target = Path(plugin.ics_path(self.wb))
        if target.exists():
            target.unlink()
        add_ddl(self.wb / "ddls.json", course="intro-cs",
                title="注册表广播待办", due="2026-12-26",
                semester="2026-fall", source_label="test")
        registry.notify_event("ddl.added", {"id": 2, "title": "注册表广播待办"})
        deadline = time.time() + 5.0
        while time.time() < deadline:
            if target.is_file() and "注册表广播待办" in target.read_text(
                    encoding="utf-8"):
                break
            time.sleep(0.05)
        self.assertIn("注册表广播待办",
                      target.read_text(encoding="utf-8"))
        registry.toggle("calendar_sync")  # disable（不得删除任何数据）
        self.assertFalse(registry.enabled("calendar_sync"))
        self.assertTrue(target.is_file())

    def test_web_public_feed_and_download(self) -> None:
        registry = PluginRegistry(self.wb, plugins_dir=ROOT / "plugins")
        registry.toggle("calendar_sync")
        server = create_web_server(self.wb, host="localhost", port=0,
                                   require_token=True)
        base = f"http://{LOOPBACK}:{server.server_address[1]}"
        import threading
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        token = plugin.ensure_config(self.wb)["webcal"]["token"]
        with urllib.request.urlopen(
                f"{base}/api/plugins/calendar_sync/feed.ics?token={token}",
                timeout=20) as response:
            body = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn("text/calendar", response.headers.get("Content-Type"))
            self.assertIn("BEGIN:VCALENDAR", body)
        with self.assertRaises(urllib.error.HTTPError) as wrong:
            urllib.request.urlopen(
                f"{base}/api/plugins/calendar_sync/feed.ics?token=bad",
                timeout=20)
        self.assertEqual(wrong.exception.code, 403)
        # 外部设备未带宿主 Token 的配置接口应被拒绝（本机回环免 Token）
        with self.assertRaises(urllib.error.HTTPError) as denied:
            request = urllib.request.Request(
                f"{base}/api/plugins/calendar_sync/config",
                headers={"X-Forwarded-For": "203.0.113.9"})
            urllib.request.urlopen(request, timeout=20)
        self.assertEqual(denied.exception.code, 401)
        request = urllib.request.Request(
            f"{base}/api/plugins/calendar_sync/config",
            headers={"Authorization": f"Bearer {server.token}"})
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["config"]["webcal"]["token"])
        request = urllib.request.Request(
            f"{base}/api/plugins/calendar_sync/calendar.ics",
            headers={"Authorization": f"Bearer {server.token}"})
        with urllib.request.urlopen(request, timeout=20) as response:
            self.assertIn("BEGIN:VCALENDAR",
                          response.read().decode("utf-8"))
        request = urllib.request.Request(
            f"{base}/api/v1/health",
            headers={"Authorization": f"Bearer {server.token}"})
        with urllib.request.urlopen(request, timeout=20) as response:
            health = json.loads(response.read().decode("utf-8"))
            items = {item["id"]: item for item in health["items"]}
            self.assertIn("calendar_sync.sync", items)
            self.assertEqual(items["calendar_sync.sync"]["status"], "healthy")
            self.assertIn(health["status"], ("healthy", "degraded"))

    def test_health_standby_without_targets(self) -> None:
        config = self._config()
        config["gist"]["enabled"] = False
        config["webcal"]["enabled"] = False
        plugin.save_config(self.wb, config)
        health = plugin.health_calendar_sync(self.workspace)
        self.assertEqual(health["status"], "healthy")
        self.assertIn("待命", health["summary"])

    def test_external_probe_lists_in_status_health(self) -> None:
        register_external_probes(self.wb, [{
            "probe_id": "demo.connector",
            "label": "示例连接器",
            "status": "degraded",
            "summary": "演示用的降级探针",
        }])
        from src.gateway import CommandRouter
        router = CommandRouter(self.workspace,
                               now_provider=lambda: CLOCK.replace(
                                   tzinfo=None))
        status = router.handle({"text": "/status"})
        self.assertIn("健康：", status["message"])
        self.assertIn("示例连接器", status["message"])
        issues = status["result"]["health"]["issues"]
        self.assertTrue(any(item["id"] == "demo.connector"
                            for item in issues))

    def _prepare_semester_timetable(self) -> None:
        from src.common import timetable as tt
        self.workspace.register_semester("2026-fall",
                                         display_name="2026 秋季学期",
                                         start_date="2026-09-07")
        self.workspace.set_active_semester("2026-fall")
        tt.upsert_entry(self.wb, "2026-fall", {
            "title": "高等数学（示例）", "weekday": 2,
            "start_time": "08:00", "end_time": "09:50",
            "location": "教一 101", "weeks": [11, 12, 13, 14, 15, 16]})

    def test_merged_ics_includes_timetable_with_rrule(self) -> None:
        self._prepare_semester_timetable()
        config = self._config()
        config["events"]["include_timetable"] = True
        add_ddl(self.wb / "ddls.json", course="calculus-1",
                title="演练课程A 作业", due="2026-12-20 23:59",
                semester="2026-fall", source_label="test")
        items = load_json(self.wb / "ddls.json")
        items.append({"id": 901, "course": "calculus-1",
                      "title": "未确认条目", "due": "2026-12-21 23:59",
                      "status": "pending", "due_confirmed": False,
                      "semester": "2026-fall"})
        save_json(self.wb / "ddls.json", items)
        built = plugin.build_ics(self.workspace, config, now=CLOCK)
        content = built["content"]
        self.assertEqual(built["counts"]["timetable"], 6)
        self.assertIn("UID:tt-", content)
        self.assertIn("RRULE:FREQ=WEEKLY;BYDAY=TU;COUNT=6", content)
        self.assertIn("LOCATION:教一 101", content)
        self.assertIn("DTSTART;TZID=Asia/Shanghai:20261117T080000", content)
        self.assertNotIn("演练课程A", content)
        self.assertNotIn("未确认条目", content)
        ddl_only = plugin.build_ics(self.workspace, config, now=CLOCK,
                                    sources="ddl")
        self.assertEqual(ddl_only["counts"]["timetable"], 0)
        self.assertNotIn("UID:tt-", ddl_only["content"])
        tt_only = plugin.build_ics(self.workspace, config, now=CLOCK,
                                   sources="timetable")
        self.assertEqual(tt_only["counts"]["timetable"], 6)
        self.assertNotIn("UID:ddl-", tt_only["content"])

    def test_split_mode_pushes_two_files_and_filters_feeds(self) -> None:
        self._prepare_semester_timetable()
        plugin.post_config(self.workspace, {
            "gist": {"enabled": True, "gist_id": "abcdef123456",
                     "filename": "schedule.ics", "token": "demo-token"},
            "events": {"calendar_mode": "split", "include_timetable": True},
        })
        calls = []

        def fake_poster(url, payload, headers, timeout):
            calls.append(payload)
            return 200, json.dumps({"owner": {"login": "demo-user"}})

        result = plugin.sync_now(self.workspace, force=True, poster=fake_poster,
                                 now=CLOCK)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["mode"], "split")
        self.assertEqual(sorted(calls[0]["files"]),
                         ["schedule.ics", "timetable.ics"])
        self.assertIn("RRULE:FREQ=WEEKLY",
                      calls[0]["files"]["timetable.ics"]["content"])
        self.assertNotIn("UID:tt-", calls[0]["files"]["schedule.ics"]["content"])
        view = plugin.get_config(self.workspace)
        self.assertEqual(view["links"]["mode"], "split")
        self.assertEqual(view["state"]["counts"]["timetable"], 6)
        self.assertEqual(view["state"]["mode"], "split")
        self.assertTrue(view["links"]["timetable_gist_https"].endswith(
            "/raw/timetable.ics"))
        token = plugin.ensure_config(self.wb)["webcal"]["token"]
        feed_tt = plugin.get_feed(self.workspace, None,
                                  {"token": [token], "source": ["timetable"]})
        self.assertEqual(feed_tt["status"], 200)
        self.assertIn("UID:tt-", feed_tt["body"])
        self.assertNotIn("UID:ddl-", feed_tt["body"])
        feed_ddl = plugin.get_feed(self.workspace, None,
                                   {"token": [token], "source": ["ddl"]})
        self.assertIn("UID:ddl-", feed_ddl["body"])
        self.assertNotIn("UID:tt-", feed_ddl["body"])
        default_feed = plugin.get_feed(self.workspace, None,
                                       {"token": [token]})
        self.assertNotIn("UID:tt-", default_feed["body"])

    def test_config_mode_validation(self) -> None:
        with self.assertRaises(ValueError):
            plugin.post_config(self.workspace,
                               {"events": {"calendar_mode": "bad"}})


if __name__ == "__main__":
    unittest.main()
