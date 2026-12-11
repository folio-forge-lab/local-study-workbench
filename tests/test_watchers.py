# -*- coding: utf-8 -*-
"""通用监控器：日期提取、三类适配器、过滤/去重/间隔与 DDL 幂等归并。"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.watchers import (  # noqa: E402
    GithubReleaseWatcher,
    HtmlSelectorWatcher,
    RssWatcher,
    extract_due,
    normalize_published,
    run_watch,
)

RSS_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Demo Feed</title>
<item><title>Demo deadline notice</title>
<link>https://example.edu/notices/1</link>
<description>报名截止 2099-01-15 23:59。</description>
<pubDate>Mon, 21 Sep 2026 10:00:00 GMT</pubDate>
<guid>demo-1</guid></item>
<item><title>Old expired item</title>
<link>https://example.edu/notices/2</link>
<description>截止 2000-01-01。</description>
<guid>demo-2</guid></item>
<item><title>Unrelated sports news</title>
<link>https://example.edu/notices/3</link>
<description>No dates here.</description>
<guid>demo-3</guid></item>
</channel></rss>
"""

ATOM_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
<title>Demo Atom</title>
<entry>
<id>atom-1</id>
<title>Atom demo notice</title>
<link rel="alternate" href="https://example.edu/atom/1"/>
<summary>Due 2099-02-03 09:00.</summary>
<updated>2026-09-21T10:00:00Z</updated>
</entry>
</feed>
"""

HTML_PAGE = """<!doctype html><html><body>
<ul>
<li class="notice"><a href="/n/1">Exam notice future</a>
  <span class="date">2099-03-01 09:00</span></li>
<li class="notice"><a href="/n/2">Exam notice past</a>
  <span class="date">2000-01-01</span></li>
<li class="notice"><a href="/n/3">Exam schedule updated</a>
  <span class="date">待定</span></li>
<li class="notice"><span>No link here</span></li>
</ul>
</body></html>
"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        route = self.server.routes.get(self.path)
        if route is None:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"not found")
            return
        body, content_type = route
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


def _start_http(routes: dict[str, tuple[bytes, str]]):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.routes = routes
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    return server, base


class DateExtractionTests(unittest.TestCase):
    def test_common_formats(self) -> None:
        now = datetime(2026, 9, 1, 9, 0)
        self.assertEqual(extract_due("报名截止 2026-09-28 23:59", now),
                         "2026-09-28 23:59")
        self.assertEqual(extract_due("Deadline: Sep 28, 2026", now),
                         "2026-09-28")
        self.assertEqual(extract_due("Due 28 Sep 2026 11:59 PM", now),
                         "2026-09-28 23:59")
        self.assertEqual(extract_due("截止 9月28日 17:00", now),
                         "2026-09-28 17:00")
        self.assertEqual(extract_due("没有日期的通知", now), "")

    def test_month_day_rolls_into_next_year(self) -> None:
        now = datetime(2026, 12, 11, 9, 0)
        self.assertEqual(extract_due("截止 1月5日", now), "2027-01-05")

    def test_normalize_published(self) -> None:
        self.assertEqual(
            normalize_published("Mon, 21 Sep 2026 10:00:00 GMT"), "2026-09-21")
        self.assertEqual(normalize_published("2026-09-21T10:00:00Z"),
                         "2026-09-21")
        self.assertEqual(normalize_published(""), "")


class AdapterTests(unittest.TestCase):
    def test_rss_and_atom(self) -> None:
        watcher = RssWatcher({"name": "rss", "url": "https://example.edu/feed"},
                             {})
        items = watcher.fetch_items(
            lambda url, timeout=10, headers=None: RSS_FEED.encode("utf-8"))
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0].uid, "demo-1")
        self.assertEqual(items[0].url, "https://example.edu/notices/1")

        atom = RssWatcher({"name": "atom", "url": "https://example.edu/atom"},
                          {})
        atom_items = atom.fetch_items(
            lambda url, timeout=10, headers=None: ATOM_FEED.encode("utf-8"))
        self.assertEqual(len(atom_items), 1)
        self.assertEqual(atom_items[0].url, "https://example.edu/atom/1")
        self.assertEqual(atom_items[0].published_at,
                         "2026-09-21T10:00:00Z")

    def test_github_release_and_tags(self) -> None:
        releases = json.dumps([{
            "id": 101, "tag_name": "v1.2.0", "name": "Release 1.2",
            "html_url": "https://github.com/example/demo/releases/tag/v1.2.0",
            "body": "Fixed deadline handling.",
            "published_at": "2026-09-21T10:00:00Z",
        }]).encode("utf-8")
        calls: list[str] = []

        def fetcher(url, timeout=10, headers=None):
            calls.append(url)
            return releases

        watcher = GithubReleaseWatcher(
            {"name": "gh", "repo": "example/demo"}, {})
        items = watcher.fetch_items(fetcher)
        self.assertTrue(calls[0].endswith("/repos/example/demo/releases"))
        self.assertEqual(items[0].title, "Release 1.2")
        self.assertEqual(items[0].uid, "101")

        tags = json.dumps([{"name": "v1.0.0", "commit": {"sha": "abc123"}}]
                          ).encode("utf-8")
        tag_watcher = GithubReleaseWatcher(
            {"name": "gh", "repo": "example/demo", "kind": "tags"}, {})
        tag_items = tag_watcher.fetch_items(
            lambda url, timeout=10, headers=None: tags)
        self.assertEqual(tag_items[0].title, "Tag v1.0.0")
        self.assertIn("releases/tag/v1.0.0", tag_items[0].url)

    def test_html_selector(self) -> None:
        watcher = HtmlSelectorWatcher({
            "name": "html", "url": "https://example.edu/notices",
            "selector": "li.notice", "link_selector": "a",
            "date_selector": ".date"}, {})
        items = watcher.fetch_items(
            lambda url, timeout=10, headers=None: HTML_PAGE.encode("utf-8"))
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0].title, "Exam notice future")
        self.assertEqual(items[0].url, "https://example.edu/n/1")
        self.assertEqual(items[0].date_text, "2099-03-01 09:00")


class EngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.server, self.base = _start_http({
            "/feed.xml": (RSS_FEED.encode("utf-8"), "application/rss+xml"),
            "/notices": (HTML_PAGE.encode("utf-8"), "text/html"),
        })
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.now = datetime(2026, 12, 11, 9, 0)

    def _rules(self, **overrides) -> dict:
        rules = {
            "schema_version": "1.1",
            "enabled": True,
            "timeout_sec": 5,
            "min_interval_sec": 60,
            "allow_past": False,
            "keywords": ["deadline", "截止", "exam"],
            "targets": [
                {"name": "Local RSS", "type": "rss", "course": "calculus-1",
                 "url": f"{self.base}/feed.xml",
                 "keywords": ["deadline", "截止"], "min_interval_sec": 60},
                {"name": "Local HTML", "type": "html_selector",
                 "course": "intro-cs", "url": f"{self.base}/notices",
                 "selector": "li.notice", "link_selector": "a",
                 "date_selector": ".date", "keywords": ["exam"]},
            ],
        }
        rules.update(overrides)
        return rules

    def test_run_filters_dedupes_and_merges_ddls(self) -> None:
        save_json(self.wb / "watch_rules.json", self._rules())
        events_before = load_json(self.wb / "watch_events.json")["events"]
        ddls_before = load_json(self.wb / "ddls.json")

        result = run_watch(self.wb, now=self.now)
        self.assertTrue(result["ok"])
        self.assertEqual(result["counts"]["events"], 3)
        self.assertEqual(result["counts"]["ddls"], 2)
        rss_report = next(item for item in result["targets"]
                          if item["name"] == "Local RSS")
        self.assertEqual(rss_report["skipped_past"], 1)
        self.assertEqual(rss_report["skipped_keywords"], 1)

        events = load_json(self.wb / "watch_events.json")["events"]
        self.assertEqual(len(events), len(events_before) + 3)
        new_events = events[-3:]
        self.assertTrue(all(event["source_type"] in (
            "rss", "html_selector") for event in new_events))
        due_events = [event for event in new_events if event.get("due")]
        self.assertEqual(len(due_events), 2)
        self.assertTrue(all(event["status"] == "queued"
                            for event in due_events))
        self.assertTrue(all(event["ddl_id"] for event in due_events))

        ddls = load_json(self.wb / "ddls.json")
        self.assertEqual(len(ddls), len(ddls_before) + 2)
        new_ddl = next(item for item in ddls
                       if item["title"] == "Exam notice future")
        self.assertEqual(new_ddl["due"], "2099-03-01 09:00")
        self.assertEqual(new_ddl["time_precision"], "exact")
        self.assertEqual(new_ddl["source_label"], "watch:Local HTML")

        again = run_watch(self.wb, now=self.now, force=True)
        self.assertEqual(again["counts"]["events"], 0)
        self.assertEqual(again["counts"]["ddls"], 0)
        self.assertEqual(again["counts"]["duplicates"], 3)
        self.assertEqual(len(load_json(self.wb / "ddls.json")),
                         len(ddls))

        skipped = run_watch(self.wb, now=self.now)
        self.assertEqual(skipped["counts"]["executed"], 0)
        self.assertTrue(all(item["status"] == "skipped_interval"
                            for item in skipped["targets"]))

    def test_dry_run_does_not_write(self) -> None:
        save_json(self.wb / "watch_rules.json", self._rules())
        events_path = self.wb / "watch_events.json"
        before = events_path.read_bytes()
        result = run_watch(self.wb, now=self.now, dry_run=True)
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["counts"]["events"], 3)
        self.assertEqual(result["counts"]["ddls"], 2)
        self.assertEqual(events_path.read_bytes(), before)
        self.assertFalse((self.wb / "state" / "watch_state.json").exists())

    def test_allow_past_creates_overdue_ddl(self) -> None:
        save_json(self.wb / "watch_rules.json", {
            "schema_version": "1.1", "enabled": True, "timeout_sec": 5,
            "allow_past": True, "keywords": ["截止"],
            "targets": [{
                "name": "Past RSS", "type": "rss", "course": "calculus-1",
                "url": f"{self.base}/feed.xml", "keywords": ["截止"],
                "allow_past": True,
            }],
        })
        result = run_watch(self.wb, now=self.now)
        self.assertEqual(result["counts"]["events"], 2)
        self.assertEqual(result["counts"]["ddls"], 2)
        ddls = load_json(self.wb / "ddls.json")
        created = next(item for item in ddls
                       if item["title"] == "Old expired item")
        self.assertEqual(created["due"], "2000-01-01")
        self.assertEqual(created["time_precision"], "date_only")

    def test_cli_list(self) -> None:
        cp = subprocess.run(
            [sys.executable, "-m", "src.watchers", "list",
             "--data-dir", str(self.wb), "--json"],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        payload = json.loads(cp.stdout)
        self.assertEqual(len(payload["targets"]), 3)
        self.assertFalse(payload["enabled"])


if __name__ == "__main__":
    unittest.main()
