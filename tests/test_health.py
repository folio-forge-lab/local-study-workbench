# -*- coding: utf-8 -*-
"""动态健康监控：清单探针、host_api 心跳、聚合数量随启停变化。"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.plugins import PluginRegistry  # noqa: E402
from src.plugins.health import collect_health, load_reports  # noqa: E402
from src.plugins.loader import discover  # noqa: E402
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))


class ManifestHealthTests(unittest.TestCase):
    def test_official_plugins_declare_health_checks(self) -> None:
        manifests = discover(ROOT / "plugins", {})
        ids = {check["id"] for check in
               manifests["study_pack"].health_checks}
        self.assertEqual(ids, {"study_pack.bricks", "study_pack.questions"})
        self.assertEqual(
            [check["id"] for check in manifests["quick_inbox"].health_checks],
            ["quick_inbox.store"])
        self.assertEqual(
            [check["id"] for check in manifests["habit_pulse"].health_checks],
            ["habit_pulse.store"])


class HealthAggregationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))

    def test_base_probes_and_dynamic_plugin_count(self) -> None:
        registry = PluginRegistry(self.wb)
        registry.bootstrap()
        payload = collect_health(Workspace.open(self.wb), registry)
        base = [item for item in payload["items"]
                if item["scope"] == "host"]
        plugin = [item for item in payload["items"]
                  if item["scope"] == "plugin"]
        self.assertEqual(len(base), 2)
        self.assertEqual({item["id"] for item in plugin},
                         {"study_pack.bricks", "study_pack.questions"})
        before = payload["total"]

        registry.toggle("quick_inbox")
        payload = collect_health(Workspace.open(self.wb),
                                 PluginRegistry(self.wb))
        self.assertEqual(payload["total"], before + 1)
        self.assertIn("quick_inbox.store",
                      {item["id"] for item in payload["items"]})

        registry = PluginRegistry(self.wb)
        registry.toggle("quick_inbox")
        payload = collect_health(Workspace.open(self.wb),
                                 PluginRegistry(self.wb))
        self.assertEqual(payload["total"], before)

    def test_report_health_updates_status(self) -> None:
        registry = PluginRegistry(self.wb)
        registry.toggle("quick_inbox")
        registry = PluginRegistry(self.wb)
        payload = collect_health(Workspace.open(self.wb), registry)
        item = next(row for row in payload["items"]
                    if row["id"] == "quick_inbox.store")
        self.assertIn(item["status"], ("stale", "healthy"))
        reports = load_reports(self.wb)
        self.assertIn("quick_inbox.store", reports["quick_inbox"])
        payload = collect_health(Workspace.open(self.wb),
                                 PluginRegistry(self.wb))
        item = next(row for row in payload["items"]
                    if row["id"] == "quick_inbox.store")
        self.assertEqual(item["status"], "healthy")
        self.assertTrue(item["last_at"])


class HealthHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def _post(self, path: str, payload: dict):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_health_endpoint_and_toggle(self) -> None:
        payload = self._get("/api/v1/health")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["total"], 4)
        self.assertEqual(payload["counts"].get("healthy", 0) >= 1, True)
        self._post("/api/plugins/study_pack/toggle", {})
        payload = self._get("/api/v1/health")
        self.assertEqual(payload["total"], 2)


if __name__ == "__main__":
    unittest.main()
