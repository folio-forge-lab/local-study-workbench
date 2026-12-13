# -*- coding: utf-8 -*-
"""动态健康监控：清单探针、host_api 心跳、聚合数量随启停变化。"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.plugins import PluginRegistry  # noqa: E402
from src.plugins.health import (  # noqa: E402
    collect_health,
    load_external_probes,
    load_reports,
    register_external_probes,
)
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


class CoreStandbyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.workspace = Workspace.open(self.wb)
        self.registry = PluginRegistry(self.wb)

    def _core_item(self, launcher, configured=""):
        with patch("src.plugins.health.probe_studio", return_value=None), \
                patch("src.plugins.health.find_launcher",
                      return_value=launcher), \
                patch.dict("os.environ",
                           {"FOLIOFORGE_STUDIO_HOME": configured},
                           clear=False):
            payload = collect_health(self.workspace, self.registry)
        return next(item for item in payload["items"]
                    if item["id"] == "host.core_link")

    def test_launcher_present_is_healthy_standby(self) -> None:
        item = self._core_item(Path("app_launcher.py"))
        self.assertEqual(item["status"], "healthy")
        self.assertTrue(item["metrics"]["standby"])
        self.assertIn("Standby", item["summary"])

    def test_not_installed_is_healthy_standby(self) -> None:
        item = self._core_item(None)
        self.assertEqual(item["status"], "healthy")
        self.assertTrue(item["metrics"]["standby"])

    def test_configured_missing_path_is_degraded(self) -> None:
        item = self._core_item(None, configured=str(self.wb / "missing"))
        self.assertEqual(item["status"], "degraded")
        self.assertIn("不可达", item["summary"])

    def test_recent_failure_is_degraded(self) -> None:
        state = self.wb / "state"
        state.mkdir(exist_ok=True)
        (state / "core_engine_status.json").write_text(json.dumps({
            "status": "error", "message": "启动超时",
            "last_run_at": datetime.now().astimezone().isoformat(
                timespec="seconds")}), encoding="utf-8")
        item = self._core_item(Path("app_launcher.py"))
        self.assertEqual(item["status"], "degraded")
        self.assertIn("启动超时", item["summary"])


class ExternalProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))

    def test_register_and_ttl_stale(self) -> None:
        now = datetime(2026, 12, 13, 10, 0)
        register_external_probes(self.wb, [{
            "probe_id": "external.im_bridge", "label": "外部通道连接器",
            "group": "connector", "status": "healthy",
            "summary": "监听器运行中", "metrics": {"queue_dropped": 0},
            "ttl_seconds": 60}], now=now)
        fresh = load_external_probes(self.wb, now=now + timedelta(seconds=10))
        self.assertEqual(fresh[0]["status"], "healthy")
        self.assertEqual(fresh[0]["group"], "connector")
        stale = load_external_probes(self.wb,
                                     now=now + timedelta(seconds=120))
        self.assertEqual(stale[0]["status"], "stale")
        self.assertIn("心跳超时", stale[0]["summary"])

    def test_invalid_probe_id_rejected(self) -> None:
        with self.assertRaises(ValueError):
            register_external_probes(self.wb, [{
                "probe_id": "Bad ID", "status": "healthy"}])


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

    def test_external_probe_report_and_aggregation(self) -> None:
        body = self._post("/api/v1/health/report", {
            "probe_id": "external.course_watcher", "label": "外部采集会话",
            "group": "connector", "status": "healthy",
            "summary": "登录态正常", "metrics": {"failures": 0},
            "ttl_seconds": 900})
        self.assertTrue(body["ok"])
        self.assertEqual(body["registered"][0]["probe_id"],
                         "external.course_watcher")
        payload = self._get("/api/v1/health")
        self.assertEqual(payload["total"], 5)
        item = next(row for row in payload["items"]
                    if row["id"] == "external.course_watcher")
        self.assertEqual(item["scope"], "external")
        self.assertEqual(item["group"], "connector")
        self.assertEqual(item["status"], "healthy")


if __name__ == "__main__":
    unittest.main()
