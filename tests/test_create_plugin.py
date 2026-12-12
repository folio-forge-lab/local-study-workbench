# -*- coding: utf-8 -*-
"""插件脚手架工具：生成目录、清单、前端脚本与基础测试。"""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_tool():
    path = ROOT / "tools" / "create_plugin.py"
    spec = importlib.util.spec_from_file_location("create_plugin_tool", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CreatePluginTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.tool = _load_tool()

    def test_scaffold_generates_loadable_plugin(self) -> None:
        from src.common.workspace import Workspace
        from src.plugins import PluginRegistry

        result = self.tool.create_plugin(
            "demo_pulse", name="演示脉冲", root=self.root, emit=lambda _t: None)
        self.assertTrue(result["ok"])
        plugin_dir = self.root / "plugins" / "demo_pulse"
        for relative in ("__init__.py", "plugin.json", "plugin.py",
                         "web/demo_pulse.js"):
            self.assertTrue((plugin_dir / relative).is_file(), relative)
        test_path = self.root / "tests" / "test_demo_pulse_plugin.py"
        self.assertTrue(test_path.is_file())
        self.assertIn("GeneratedDemoPulsePluginTests",
                      test_path.read_text(encoding="utf-8"))
        manifest = json.loads((plugin_dir / "plugin.json").read_text(
            encoding="utf-8"))
        self.assertEqual(manifest["id"], "demo_pulse")
        self.assertFalse(manifest["default_enabled"])
        self.assertTrue(manifest["host_api"])
        self.assertEqual(manifest["nav_tabs"][0]["id"], "demo_pulse")
        self.assertEqual(manifest["gateway_commands"][0]["name"],
                         "demo_pulse")
        compile((plugin_dir / "plugin.py").read_text(encoding="utf-8"),
                str(plugin_dir / "plugin.py"), "exec")

        workspace = self.root / "workspace"
        workspace.mkdir()
        registry = PluginRegistry(workspace, plugins_dir=self.root / "plugins")
        self.assertIsNotNone(registry.manifest("demo_pulse"))
        self.assertFalse(registry.enabled("demo_pulse"))
        registry.toggle("demo_pulse")
        self.assertIn("demo_pulse",
                      [tab["id"] for tab in registry.nav_tabs()])
        handler = registry.find_route("GET", "/api/demo_pulse/ping")
        self.assertIsNotNone(handler)
        self.assertTrue(handler(Workspace.open(workspace), None, {})["pong"])
        action = registry.actions()["demo_pulse.ping"]
        self.assertEqual(action(None, {"value": 3})["echo"], 3)
        self.assertTrue(registry.widgets(None))
        self.assertIsNotNone(registry.gateway_command("demo_pulse"))

    def test_refuses_overwrite_without_force(self) -> None:
        self.tool.create_plugin("demo_pulse", root=self.root,
                                emit=lambda _t: None)
        with self.assertRaises(self.tool.ScaffoldError):
            self.tool.create_plugin("demo_pulse", root=self.root,
                                    emit=lambda _t: None)
        self.tool.create_plugin("demo_pulse", root=self.root, force=True,
                                emit=lambda _t: None)

    def test_rejects_invalid_ids(self) -> None:
        for bad in ("Demo", "1abc", "has-dash", "中文", ""):
            with self.assertRaises(self.tool.ScaffoldError):
                self.tool.create_plugin(bad, root=self.root,
                                        emit=lambda _t: None)


if __name__ == "__main__":
    unittest.main()
