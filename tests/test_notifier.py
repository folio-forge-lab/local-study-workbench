# -*- coding: utf-8 -*-
"""通知队列与多通道发送器（全部离线：localhost / mock）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.notifier import channels, queue  # noqa: E402


class _CaptureHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            payload = {}
        self.server.posts.append({
            "path": self.path,
            "payload": payload,
            "headers": {key.lower(): value for key, value in self.headers.items()},
        })
        body = b'{"ok": true}'
        self.send_response(self.server.response_status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


class FakeTransport:
    def __init__(self):
        self.calls: list[tuple] = []

    def request(self, method, url, payload=None, headers=None, timeout=10):
        self.calls.append((method, url, payload))
        return 200, "ok"


class NotifierQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.now = datetime(2026, 12, 11, 9, 0)

    def test_priority_and_key_dedupe(self) -> None:
        first = queue.enqueue(self.wb, content="urgent one", priority="crit",
                              key="k-1", target="webhook", now=self.now)
        self.assertEqual(first["item"]["priority"], "urgent")
        self.assertEqual(first["item"]["status"], "queued")
        second = queue.enqueue(self.wb, content="urgent dup", priority="urgent",
                               key="k-1", target="webhook", now=self.now)
        self.assertTrue(second["deduped"])
        with_key = [item for item in queue.load_queue(self.wb)["items"]
                    if item.get("key") == "k-1"]
        self.assertEqual(len(with_key), 1)
        queue.enqueue(self.wb, content="normal one", priority="normal",
                      now=self.now)
        queued = queue.list_queue(self.wb, status="queued")
        self.assertEqual(queued[0]["priority"], "urgent")

    def test_digest_folding_and_manual_fold(self) -> None:
        first = queue.enqueue(self.wb, content="A", priority="digest",
                              tag="Demo_Digest", target="webhook",
                              now=self.now)
        second = queue.enqueue(self.wb, content="B", priority="digest",
                               tag="Demo_Digest", target="webhook",
                               now=self.now)
        self.assertTrue(second["folded"])
        self.assertEqual(second["item"]["id"], first["item"]["id"])
        self.assertIn("A\n\n---\n\nB", second["item"]["content"])
        other = queue.enqueue(self.wb, content="C", priority="digest",
                              tag="Other", target="webhook", now=self.now)
        self.assertFalse(other["folded"])

        queue.enqueue(self.wb, content="D1", priority="digest", tag="Manual",
                      target="webhook", force=True, now=self.now)
        queue.enqueue(self.wb, content="D2", priority="digest", tag="Manual",
                      target="webhook", force=True, now=self.now)
        result = queue.fold_digest(self.wb, now=self.now)
        self.assertGreaterEqual(result["folded"], 1)
        manual = [item for item in queue.load_queue(self.wb)["items"]
                  if item.get("tag") == "Manual"]
        self.assertEqual(len(manual), 1)
        self.assertIn("D1", manual[0]["content"])
        self.assertIn("D2", manual[0]["content"])

    def test_confirm_approve_reject_and_expiry(self) -> None:
        result = queue.enqueue(self.wb, content="needs confirm",
                               priority="urgent", confirm=True,
                               ttl_sec=300, now=self.now)
        self.assertEqual(result["item"]["status"], "pending")
        self.assertTrue(result["confirm_id"])
        self.assertEqual(len(queue.pending_confirms(self.wb)), 1)
        approved = queue.resolve_confirm(self.wb, result["confirm_id"],
                                         approve=True, now=self.now)
        self.assertEqual(approved["item"]["status"], "queued")
        self.assertEqual(len(queue.pending_confirms(self.wb)), 0)

        rejected = queue.enqueue(self.wb, content="reject me", confirm=True,
                                 now=self.now)
        outcome = queue.resolve_confirm(self.wb, rejected["confirm_id"],
                                        approve=False, now=self.now)
        self.assertEqual(outcome["item"]["status"], "dropped")
        self.assertEqual(outcome["item"]["last_cause"], "user_cancelled")

        expiring = queue.enqueue(self.wb, content="expire me", confirm=True,
                                 ttl_sec=1, now=self.now)
        swept = queue.sweep_expired(
            self.wb, now=self.now + timedelta(seconds=5))
        self.assertEqual(swept, 1)
        item = next(entry for entry in queue.load_queue(self.wb)["items"]
                    if entry["id"] == expiring["item"]["id"])
        self.assertEqual(item["status"], "dropped")
        self.assertEqual(item["last_cause"], "confirm_expired")


class FlushTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.now = datetime(2026, 12, 11, 9, 0)
        self.server = ThreadingHTTPServer(("localhost", 0), _CaptureHandler)
        self.server.posts = []
        self.server.response_status = 200
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://localhost:{self.server.server_address[1]}"
        config = load_json(self.wb / "workspace.json")
        config["notifier"] = {
            "default": "webhook",
            "timeout_sec": 5,
            "channels": {
                "webhook": {"enabled": True, "url": f"{self.base}/hook"},
            },
        }
        save_json(self.wb / "workspace.json", config)
        self.workspace = Workspace.open(self.wb)

    def _item(self, item_id: str) -> dict:
        return next(item for item in queue.load_queue(self.wb)["items"]
                    if item["id"] == item_id)

    def test_flush_sends_in_priority_order(self) -> None:
        urgent = queue.enqueue(self.wb, content="U", priority="urgent",
                               target="webhook", now=self.now)
        digest = queue.enqueue(self.wb, content="D", priority="digest",
                               target="webhook", now=self.now)
        result = channels.flush(self.wb, self.workspace, channel="webhook",
                                now=self.now)
        self.assertEqual(result["counts"]["sent"], 2)
        self.assertEqual(len(self.server.posts), 2)
        self.assertEqual(self.server.posts[0]["payload"]["content"], "U")
        self.assertEqual(self.server.posts[1]["payload"]["content"], "D")
        self.assertEqual(self._item(urgent["item"]["id"])["status"], "sent")
        self.assertEqual(self._item(digest["item"]["id"])["attempts"], 1)
        self.assertTrue(self._item(urgent["item"]["id"])["sent_at"])

    def test_flush_retries_then_fails(self) -> None:
        item = queue.enqueue(self.wb, content="will fail", priority="urgent",
                             target="webhook", now=self.now)
        self.server.response_status = 500
        first = channels.flush(self.wb, self.workspace, channel="webhook",
                               now=self.now)
        self.assertEqual(first["counts"]["failed"], 1)
        record = self._item(item["item"]["id"])
        self.assertEqual(record["status"], "queued")
        self.assertEqual(record["attempts"], 1)
        channels.flush(self.wb, self.workspace, channel="webhook", now=self.now)
        channels.flush(self.wb, self.workspace, channel="webhook", now=self.now)
        record = self._item(item["item"]["id"])
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["attempts"], 3)

    def test_flush_channel_unavailable_and_dry_run(self) -> None:
        item = queue.enqueue(self.wb, content="no channel",
                             priority="urgent", target="webhook", now=self.now)
        config = load_json(self.wb / "workspace.json")
        config["notifier"]["channels"]["webhook"]["enabled"] = False
        save_json(self.wb / "workspace.json", config)
        workspace = Workspace.open(self.wb)
        result = channels.flush(self.wb, workspace, channel="webhook",
                                now=self.now)
        self.assertEqual(result["counts"]["failed"], 1)
        record = self._item(item["item"]["id"])
        self.assertEqual(record["status"], "queued")
        self.assertEqual(record["attempts"], 0)
        self.assertEqual(record["last_cause"], "channel_unavailable")

        preview = channels.flush(self.wb, workspace, channel="webhook",
                                 dry_run=True, now=self.now)
        self.assertTrue(preview["dry_run"])
        self.assertTrue(preview["items"][0]["dry_run"])
        self.assertEqual(self._item(item["item"]["id"])["status"], "queued")


class SenderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        config = load_json(self.wb / "workspace.json")
        config["notifier"] = {}
        save_json(self.wb / "workspace.json", config)
        self.workspace = Workspace.open(self.wb)
        self.item = {
            "id": "demo-item", "content": "演示正文", "priority": "urgent",
            "tag": "Demo", "sender_opts": {"title": "演示标题"},
        }

    def test_bark_get_and_post(self) -> None:
        config = load_json(self.wb / "workspace.json")
        config["notifier"] = {"channels": {
            "bark": {"base_url": "https://bark.example.invalid",
                     "method": "GET"}}}
        save_json(self.wb / "workspace.json", config)
        workspace = Workspace.open(self.wb)
        with mock.patch.dict(os.environ, {"STUDY_BARK_KEY": "demo-key"}):
            cfg = channels.resolve_channel("bark", workspace)
            self.assertTrue(cfg["enabled"])
            transport = FakeTransport()
            result = channels.send_item(self.item, "bark", cfg,
                                        transport=transport)
            self.assertTrue(result["ok"])
            method, url, _payload = transport.calls[0]
            self.assertEqual(method, "GET")
            self.assertTrue(url.startswith("https://bark.example.invalid/demo-key/"))

        config["notifier"]["channels"]["bark"]["method"] = "POST"
        save_json(self.wb / "workspace.json", config)
        workspace = Workspace.open(self.wb)
        with mock.patch.dict(os.environ, {"STUDY_BARK_KEY": "demo-key"}):
            cfg = channels.resolve_channel("bark", workspace)
            transport = FakeTransport()
            result = channels.send_item(self.item, "bark", cfg,
                                        transport=transport)
            self.assertTrue(result["ok"])
            method, url, payload = transport.calls[0]
            self.assertEqual(method, "POST")
            self.assertEqual(payload["title"], "演示标题")
            self.assertEqual(payload["body"], "演示正文")

    def test_telegram(self) -> None:
        transport = FakeTransport()
        env = {"STUDY_TELEGRAM_BOT_TOKEN": "demo-token",
               "STUDY_TELEGRAM_CHAT_ID": "42"}
        with mock.patch.dict(os.environ, env):
            cfg = channels.resolve_channel("telegram", self.workspace)
            self.assertTrue(cfg["enabled"])
            result = channels.send_item(self.item, "telegram", cfg,
                                        transport=transport)
        self.assertTrue(result["ok"])
        method, url, payload = transport.calls[0]
        self.assertEqual(method, "POST")
        self.assertTrue(url.endswith("/botdemo-token/sendMessage"))
        self.assertEqual(payload["chat_id"], "42")
        self.assertIn("演示正文", payload["text"])

    def test_smtp_via_factory(self) -> None:
        created: list = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=None):
                self.host = host
                self.port = port
                self.messages = []
                self.started = False
                self.logged = False
                created.append(self)

            def starttls(self):
                self.started = True

            def login(self, user, password):
                self.logged = (user, password)

            def send_message(self, message):
                self.messages.append(message)

            def quit(self):
                pass

        env = {
            "STUDY_SMTP_HOST": "smtp.example.invalid",
            "STUDY_SMTP_PORT": "587",
            "STUDY_SMTP_USER": "demo@example.com",
            "STUDY_SMTP_PASSWORD": "demo-pass",
            "STUDY_SMTP_FROM": "demo@example.com",
            "STUDY_SMTP_TO": "a@example.com,b@example.com",
        }
        with mock.patch.dict(os.environ, env):
            cfg = channels.resolve_channel("smtp", self.workspace)
            self.assertTrue(cfg["enabled"])
            result = channels.send_item(
                self.item, "smtp", cfg,
                smtp_factory=lambda host, port, timeout=None: FakeSMTP(
                    host, port, timeout))
        self.assertTrue(result["ok"])
        client = created[0]
        self.assertTrue(client.started)
        self.assertEqual(client.logged, ("demo@example.com", "demo-pass"))
        message = client.messages[0]
        self.assertEqual(message["Subject"], "演示标题")
        self.assertIn("演示正文", message.get_content())

    def test_describe_channels_masks_secrets(self) -> None:
        config = load_json(self.wb / "workspace.json")
        config["notifier"] = {"channels": {
            "webhook": {"enabled": True,
                        "url": "https://example.invalid/hook?secret=abc"}}}
        save_json(self.wb / "workspace.json", config)
        workspace = Workspace.open(self.wb)
        rows = {row["name"]: row for row in
                channels.describe_channels(workspace)}
        self.assertNotIn("secret", rows["webhook"]["endpoint"])
        self.assertIn("…", rows["webhook"]["endpoint"])

    def test_cli_channels(self) -> None:
        cp = subprocess.run(
            [sys.executable, "-m", "src.notifier", "channels",
             "--data-dir", str(self.wb), "--json"],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        payload = json.loads(cp.stdout)
        self.assertEqual({row["name"] for row in payload["channels"]},
                         set(channels.CHANNEL_NAMES))


if __name__ == "__main__":
    unittest.main()
