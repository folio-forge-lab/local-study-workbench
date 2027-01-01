# -*- coding: utf-8 -*-
"""插件路径隔离：外部宿主同名 plugins/ 包不得劫持工作台官方插件加载。"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
OFFICIAL_PLUGINS = (
    "calendar_sync",
    "device_bridge",
    "habit_pulse",
    "info_feed",
    "quick_inbox",
    "snooker_rankings",
    "study_pack",
)

_PROBE = r'''
import json
import sys
from pathlib import Path

repo = Path(sys.argv[1]).resolve()
external = Path(sys.argv[2]).resolve()
workspace = Path(sys.argv[3]).resolve()
mode = sys.argv[4]

sys.path.insert(0, str(external))
if mode == "package":
    import plugins as foreign  # noqa: F401 - 模拟外部宿主已缓存同名包
sys.path.insert(1, str(repo))
sys.path.insert(2, str(repo / "tests"))

from src.plugins import PluginRegistry

registry = PluginRegistry(workspace)
state_dir = workspace / "state"
state_dir.mkdir(parents=True, exist_ok=True)
enabled = {pid: {"enabled": True, "source": "test"}
           for pid in registry.manifests}
(state_dir / "plugins.json").write_text(json.dumps({
    "schema_version": "1.0",
    "auto_enabled": [],
    "plugins": enabled,
}, ensure_ascii=False), encoding="utf-8")

registry = PluginRegistry(workspace)
registry.bootstrap()
loaded = {}
for pid in sorted(registry.manifests):
    module = registry.module(pid)
    if module is None:
        raise SystemExit(f"failed {pid}: {registry.errors.get(pid)}")
    loaded[pid] = str(Path(module.__file__).resolve())

expected = set(sys.argv[5].split(","))
missing = expected - set(loaded)
if missing:
    raise SystemExit(f"missing plugins: {sorted(missing)}")
for pid, path in loaded.items():
    resolved = Path(path).resolve()
    resolved.relative_to(repo)
    if external in resolved.parents:
        raise SystemExit(f"hijacked by external host: {pid} -> {path}")
if Path(sys.path[0]).resolve() != repo:
    raise SystemExit(f"sys.path[0] not workbench root: {sys.path[0]}")
plugins = sys.modules.get("plugins")
search = [Path(p).resolve() for p in getattr(plugins, "__path__", [])]
if (repo / "plugins").resolve() not in search:
    raise SystemExit(f"plugins.__path__ missing workbench plugins: {search}")
print("OK:" + ",".join(sorted(loaded)))
'''


class PluginPathIsolationTests(unittest.TestCase):
    def _run_case(self, mode: str) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            external = base / "external_host"
            (external / "plugins").mkdir(parents=True)
            if mode == "package":
                (external / "plugins" / "__init__.py").write_text(
                    "", encoding="utf-8")
            workspace = base / "workspace"
            workspace.mkdir()
            completed = subprocess.run(
                [sys.executable, "-X", "utf8", "-c", _PROBE,
                 str(ROOT), str(external), str(workspace), mode,
                 ",".join(OFFICIAL_PLUGINS)],
                cwd=str(ROOT), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                encoding="utf-8", timeout=120)
            output = (completed.stdout or "") + (completed.stderr or "")
            self.assertEqual(completed.returncode, 0, output)
            self.assertIn("OK:", completed.stdout)
            for plugin_id in OFFICIAL_PLUGINS:
                self.assertIn(plugin_id, completed.stdout)

    def test_external_regular_plugins_package_cannot_hijack(self) -> None:
        self._run_case("package")

    def test_external_empty_plugins_namespace_cannot_hijack(self) -> None:
        self._run_case("namespace")


if __name__ == "__main__":
    unittest.main()
