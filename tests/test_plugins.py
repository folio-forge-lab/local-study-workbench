# -*- coding: utf-8 -*-
"""微内核插件系统：清单契约、状态迁移、热切换、导入钩子与桥接契约。"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.gateway import create_server as create_gateway  # noqa: E402
from src.gateway.imports import import_bundle  # noqa: E402
from src.planner.ddl import add_ddl, complete_ddl, next_repeat_due  # noqa: E402
from src.plugins import PluginRegistry, learning_data_hits  # noqa: E402
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))
STUDY_WORKSPACE_MARKERS = ("courses/calculus-1/bricks",)


def _write_probe_plugin(plugins_dir: Path) -> Path:
    package = plugins_dir / "probe_pack"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "plugin.json").write_text(json.dumps({
        "id": "probe_pack",
        "name": "探针插件",
        "version": "0.1.0",
        "host_api": "1.6",
        "description": "测试用最小插件",
        "default_enabled": True,
        "entry": "plugin.py",
        "nav_tabs": [{
            "id": "probe", "label": "探针", "icon": "◆",
            "render": "web/probe.js", "handler": "tab_probe"}],
        "overview_widgets": [{
            "id": "probe", "title": "探针卡片",
            "handler": "widget_probe", "tab": "probe"}],
        "api_handlers": [{
            "method": "GET", "path": "/api/probe/ping",
            "handler": "get_ping"}, {
            "method": "GET", "path": "/api/probe/widgets/<widget_id>",
            "handler": "get_widget_probe"}],
        "actions": [{"id": "probe.ping", "handler": "act_probe"}],
        "import_hooks": [{"id": "probe", "handler": "hook_probe"}],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    (package / "plugin.py").write_text(
        "from pathlib import Path\n\n"
        "def _mark(ctx, event):\n"
        "    state = Path(ctx['workspace_root']) / 'state'\n"
        "    state.mkdir(parents=True, exist_ok=True)\n"
        "    with (state / 'probe_hooks.log').open('a', encoding='utf-8') as f:\n"
        "        f.write(event + '\\n')\n\n"
        "def on_load(ctx):\n    _mark(ctx, 'load')\n\n"
        "def on_enable(ctx):\n    _mark(ctx, 'enable')\n\n"
        "def on_disable(ctx):\n    _mark(ctx, 'disable')\n\n"
        "def tab_probe(ctx=None):\n    return {'id': 'probe'}\n\n"
        "def get_ping(workspace, payload=None, query=None):\n"
        "    return {'ok': True, 'pong': True}\n\n"
        "def get_widget_probe(workspace, payload=None, query=None):\n"
        "    values = (query or {}).get('widget_id') or []\n"
        "    return {'ok': True,"
        " 'widget_id': values[0] if values else ''}\n\n"
        "def act_probe(workspace, args=None):\n"
        "    return {'ok': True, 'echo': (args or {}).get('value')}\n\n"
        "def widget_probe(workspace):\n"
        "    return {'id': 'probe', 'title': '探针卡片', 'items': [],"
        " 'empty': '无内容'}\n\n"
        "def hook_probe(ctx):\n"
        "    ctx.write_file('probe/payload.json', b'{}\\n')\n"
        "    return {'summary': {'count': 1}, 'warnings': ['probe-warning']}\n\n"
        "def extend_spaces(workspace, rows):\n"
        "    for row in rows:\n        row['probe'] = True\n"
        "    return rows\n\n"
        "def overview_extension(workspace):\n"
        "    return {'totals': {'probe': 1}}\n",
        encoding="utf-8")
    web_dir = package / "web"
    web_dir.mkdir()
    (web_dir / "probe.js").write_text(
        "window.FolioForge.registerTab('probe', function(){});\n",
        encoding="utf-8")
    return plugins_dir


class RegistryStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_empty_workspace_defaults_off_and_persists(self) -> None:
        root = self.tmp / "empty"
        root.mkdir()
        registry = PluginRegistry(root)
        self.assertFalse(registry.enabled("study_pack"))
        self.assertFalse(registry.enabled("study_pack"))
        state = load_json(root / "state" / "plugins.json")
        self.assertFalse(state["plugins"]["study_pack"]["enabled"])
        self.assertEqual(state["auto_enabled"], [])
        self.assertEqual(registry.nav_tabs(), [])

    def test_legacy_learning_data_auto_enables(self) -> None:
        workspace = copy_demo(self.tmp)
        hits = learning_data_hits(workspace)
        self.assertTrue(any(marker in hits
                            for marker in STUDY_WORKSPACE_MARKERS))
        registry = PluginRegistry(workspace)
        self.assertTrue(registry.enabled("study_pack"))
        self.assertIn("study_pack", registry.auto_enabled)
        self.assertEqual([tab["id"] for tab in registry.nav_tabs()],
                         ["board", "notes", "recall", "exam"])
        state = load_json(workspace / "state" / "plugins.json")
        self.assertTrue(state["plugins"]["study_pack"]["enabled"])
        self.assertEqual(state["plugins"]["study_pack"]["source"], "auto")

    def test_top_level_bricks_and_banks_are_detected(self) -> None:
        root = self.tmp / "legacy"
        (root / "bricks").mkdir(parents=True)
        (root / "bricks" / "old.bricks.json").write_text("{}", encoding="utf-8")
        (root / "banks").mkdir()
        (root / "banks" / "question_bank.json").write_text("{}",
                                                           encoding="utf-8")
        registry = PluginRegistry(root)
        self.assertTrue(registry.enabled("study_pack"))

    def test_toggle_persists_across_instances(self) -> None:
        root = self.tmp / "toggle"
        root.mkdir()
        first = PluginRegistry(root)
        first.toggle("study_pack")
        second = PluginRegistry(root)
        self.assertTrue(second.enabled("study_pack"))
        second.toggle("study_pack")
        third = PluginRegistry(root)
        self.assertFalse(third.enabled("study_pack"))
        with self.assertRaises(Exception):
            third.toggle("missing_plugin")


class ProbePluginContractTests(unittest.TestCase):
    """第三方插件只依赖 plugin.json + 生命周期钩子即可接入。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = self.tmp / "wb"
        self.wb.mkdir()
        self.plugins = _write_probe_plugin(self.tmp / "plugins")

    def test_declarative_surface_and_lifecycle(self) -> None:
        registry = PluginRegistry(self.wb, plugins_dir=self.plugins)
        registry.bootstrap()
        log = (self.wb / "state" / "probe_hooks.log").read_text(
            encoding="utf-8").split()
        self.assertIn("load", log)
        self.assertIn("enable", log)

        self.assertTrue(registry.enabled("probe_pack"))
        tabs = registry.nav_tabs()
        self.assertEqual(tabs[0]["id"], "probe")
        self.assertEqual(tabs[0]["plugin_id"], "probe_pack")

        route = registry.find_route("GET", "/api/probe/ping")
        self.assertIsNotNone(route)
        workspace = Workspace.open(self.wb)
        self.assertTrue(route(workspace, None, {})["pong"])

        dynamic = registry.find_route_entry("GET", "/api/probe/widgets/abc")
        self.assertIsNotNone(dynamic)
        self.assertEqual(dynamic["params"], {"widget_id": "abc"})
        self.assertEqual(dynamic["handler"](workspace, None,
                                           {"widget_id": ["abc"]})["widget_id"],
                         "abc")
        self.assertIsNone(registry.find_route_entry("GET",
                                                    "/api/probe/widgets"))

        actions = registry.actions()
        self.assertEqual(actions["probe.ping"](workspace, {"value": 7}),
                         {"ok": True, "echo": 7})

        widgets = registry.widgets(workspace)
        self.assertEqual(widgets[0]["id"], "probe")
        self.assertEqual(widgets[0]["plugin_id"], "probe_pack")

        rows = [{"slug": "demo"}]
        registry.extend_spaces(workspace, rows)
        self.assertTrue(rows[0]["probe"])
        self.assertEqual(registry.overview_extension(workspace)["totals"],
                         {"probe": 1})

        result = registry.toggle("probe_pack")
        self.assertFalse(result["plugin"]["enabled"])
        self.assertIsNone(registry.find_route("GET", "/api/probe/ping"))
        self.assertEqual(registry.actions(), {})
        log = (self.wb / "state" / "probe_hooks.log").read_text(
            encoding="utf-8").split()
        self.assertIn("disable", log)

        registry.toggle("probe_pack")
        log = (self.wb / "state" / "probe_hooks.log").read_text(
            encoding="utf-8").split()
        self.assertEqual(log.count("enable"), 2)

    def test_import_hook_and_file_registration(self) -> None:
        workspace = Workspace.open(self.wb)
        registry = PluginRegistry(self.wb, plugins_dir=self.plugins)
        payload = {
            "schema_version": "1.0",
            "import_id": "probe-import",
            "course": {"slug": "probe-space"},
            "notes": {"markdown": "# probe"},
            "probe": {"anything": True},
        }
        result = import_bundle(workspace, payload, registry=registry)
        self.assertTrue(result["ok"])
        paths = [item["path"] for item in result["files"]]
        self.assertIn("probe/payload.json", paths)
        self.assertIn("probe-warning", result["warnings"])
        metadata = load_json(self.wb / "courses" / "probe-space" / "imports"
                             / "probe-import" / "metadata.json")
        self.assertEqual(metadata["files"][-1]["path"], "probe/payload.json")

    def test_broken_plugin_is_isolated(self) -> None:
        broken = self.tmp / "broken_plugins" / "broken_pack"
        broken.mkdir(parents=True)
        (broken / "plugin.json").write_text(json.dumps({
            "id": "broken_pack", "name": "坏插件", "host_api": "1.6",
            "default_enabled": True,
            "entry": "plugin.py"}), encoding="utf-8")
        (broken / "plugin.py").write_text(
            "raise RuntimeError('boom')\n", encoding="utf-8")
        registry = PluginRegistry(self.tmp / "wb2",
                                  plugins_dir=broken.parent)
        registry.bootstrap()
        self.assertIn("broken_pack", registry.errors)
        described = registry.describe()
        self.assertIn("error", described["plugins"][0])
        self.assertEqual(registry.nav_tabs(), [])


class ImportHookTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def _bundle(self, **overrides):
        bundle = {
            "schema_version": "1.0",
            "import_id": "hook-import-1",
            "course": {"slug": "hook-space", "display_name": "钩子空间"},
            "session": {"session_id": "2026-05-01_lecture", "title": "演示"},
            "notes": {"markdown": "# 笔记"},
            "bricks": [{"brick_id": "2026-05-01_lecture#b001",
                        "title": "演示砖", "kind": "note"}],
            "questions": [{
                "question_id": "q-9001",
                "title": "演示题",
                "stem_md": "求 1+1。",
                "answer_md": "2",
                "hints": ["想加法", "数手指", "等于 2"],
                "tags": ["demo"],
                "difficulty": 2,
            }],
        }
        bundle.update(overrides)
        return bundle

    def test_bricks_and_questions_are_written_when_enabled(self) -> None:
        wb = self.tmp / "wb"
        wb.mkdir()
        registry = PluginRegistry(wb)
        registry.toggle("study_pack")
        workspace = Workspace.open(wb)
        result = import_bundle(workspace, self._bundle())
        self.assertTrue(result["ok"])
        paths = [item["path"] for item in result["files"]]
        self.assertIn(
            "bricks/2026-05-01_lecture.bricks.json", paths)
        self.assertIn("questions/questions.json", paths)
        bank = load_json(wb / "courses" / "hook-space" / "bank"
                         / "question_bank.json")
        self.assertEqual([item["question_id"] for item in bank["questions"]],
                         ["q-9001"])
        self.assertTrue((wb / "courses" / "hook-space" / "bank"
                         / "kb_fts.sqlite").is_file())
        metadata = load_json(wb / "courses" / "hook-space" / "imports"
                             / "hook-import-1" / "metadata.json")
        self.assertEqual(metadata["bricks"]["count"], 1)
        self.assertEqual(metadata["questions"]["imported"], 1)

        second = import_bundle(workspace, self._bundle(
            overwrite=True,
            questions=[{"question_id": "q-9001", "title": "演示题改名",
                        "stem_md": "求 1+1。", "hints": []}]))
        self.assertTrue(second["ok"])
        bank = load_json(wb / "courses" / "hook-space" / "bank"
                         / "question_bank.json")
        self.assertEqual(len(bank["questions"]), 1)
        self.assertEqual(bank["questions"][0]["title"], "演示题改名")

    def test_question_hints_drop_none_placeholders(self) -> None:
        wb = self.tmp / "wb-hints"
        wb.mkdir()
        registry = PluginRegistry(wb)
        registry.toggle("study_pack")
        workspace = Workspace.open(wb)
        questions = [
            {"question_id": "q-empty", "title": "全占位", "stem_md": "题干",
             "hints": ["None", "none", " ", None]},
            {"question_id": "q-fields", "title": "hint 字段全空",
             "stem_md": "题干", "hint1": None, "hint2": "none",
             "hint3": "  "},
            {"question_id": "q-mixed", "title": "混合", "stem_md": "题干",
             "hints": [None, "先画图", "none", ""]},
            {"question_id": "q-normal", "title": "正常", "stem_md": "题干",
             "hints": ["第一层", "第二层", "第三层"]},
        ]
        result = import_bundle(workspace, self._bundle(questions=questions))
        self.assertTrue(result["ok"])
        bank = load_json(wb / "courses" / "hook-space" / "bank"
                         / "question_bank.json")
        by_id = {item["question_id"]: item for item in bank["questions"]}
        self.assertEqual(by_id["q-empty"]["hints"], [])
        self.assertEqual(by_id["q-fields"]["hints"], [])
        self.assertEqual(by_id["q-mixed"]["hints"], ["先画图", "", ""])
        self.assertEqual(by_id["q-normal"]["hints"],
                         ["第一层", "第二层", "第三层"])

    def test_disabled_plugin_falls_back_to_legacy_archive(self) -> None:
        wb = self.tmp / "wb-disabled"
        wb.mkdir()
        workspace = Workspace.open(wb)
        result = import_bundle(workspace, self._bundle(
            import_id="hook-import-2"))
        self.assertTrue(result["ok"])
        paths = [item["path"] for item in result["files"]]
        self.assertIn("bricks/2026-05-01_lecture.bricks.json", paths)
        self.assertNotIn("questions/questions.json", paths)
        self.assertTrue(any("questions" in warning
                            for warning in result["warnings"]))
        self.assertFalse((wb / "courses" / "hook-space" / "bank"
                          / "question_bank.json").is_file())


class RecurringDdlTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "ddls.json"

    def test_next_due_keeps_precision(self) -> None:
        from datetime import datetime
        now = datetime(2026, 12, 12, 9, 0)
        self.assertEqual(
            next_repeat_due("2026-12-10 18:30", "daily", now),
            "2026-12-12 18:30")
        self.assertEqual(
            next_repeat_due("2026-12-01", "weekly", now), "2026-12-15")
        self.assertEqual(
            next_repeat_due("2026-01-31", "monthly", now), "2026-12-31")
        # 未到期也要至少顺延一期，避免同日重复生成。
        self.assertEqual(
            next_repeat_due("2026-12-13 19:00", "weekly", now),
            "2026-12-20 19:00")

    def test_complete_spawns_next_occurrence(self) -> None:
        item = add_ddl(self.path, course="life-space", title="浇花",
                       due="2026-12-10 08:00", repeat="weekly",
                       source_label="test")
        done = complete_ddl(self.path, item["id"])
        self.assertEqual(done["status"], "completed")
        self.assertIsNotNone(done["next"])
        self.assertEqual(done["next"]["status"], "pending")
        self.assertEqual(done["next"]["repeat"], "weekly")
        self.assertNotEqual(done["next"]["id"], item["id"])
        items = load_json(self.path)
        self.assertEqual(len(items), 2)
        # 重复完成同一期不得重复生成下一期。
        again = complete_ddl(self.path, item["id"])
        self.assertEqual(again["status"], "completed")
        self.assertIsNone(again["next"])
        self.assertEqual(len(load_json(self.path)), 2)


class SpaceCategoryImportTests(unittest.TestCase):
    """导入分流：生活 / 项目 / 工作空间只做轻量归档，学习钩子仅用于 study。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = Path(self._tmp.name) / "wb"
        self.wb.mkdir()
        self.registry = PluginRegistry(self.wb)
        self.registry.toggle("study_pack")
        self.workspace = Workspace.open(self.wb)

    def _space(self, slug: str, category: str) -> None:
        from src.onboarding import create_course
        create_course(self.workspace, {
            "name": f"{slug} space", "slug": slug, "category": category})

    def _bundle(self, slug: str, *, import_id: str,
                course_category: str = "", **overrides) -> dict:
        course = {"slug": slug, "display_name": f"{slug} 演示"}
        if course_category:
            course["category"] = course_category
        bundle = {
            "schema_version": "1.0",
            "import_id": import_id,
            "course": course,
            "session": {"session_id": "2026-06-01_demo", "title": "演示"},
            "notes": {"markdown": "# 演示资料"},
            "bricks": [{"brick_id": "2026-06-01_demo#b001",
                        "title": "演示砖", "kind": "note"}],
            "questions": [{"question_id": "q-9101", "title": "演示题",
                           "stem_md": "1+1=?", "hints": ["", "", ""]}],
        }
        bundle.update(overrides)
        return bundle

    def test_life_project_work_skip_learning_hooks(self) -> None:
        for index, category in enumerate(("life", "project", "work"), 1):
            slug = f"space-{category}"
            self._space(slug, category)
            result = import_bundle(self.workspace, self._bundle(
                slug, import_id=f"skip-{index}"))
            self.assertTrue(result["ok"])
            paths = [item["path"] for item in result["files"]]
            self.assertIn("payload/bricks.json", paths)
            self.assertIn("payload/questions.json", paths)
            self.assertFalse(any(path.startswith("bricks/") for path in paths))
            self.assertTrue(any("未触发学习结构化处理" in warning
                                for warning in result["warnings"]))
            bank = (self.wb / "courses" / slug / "bank"
                    / "question_bank.json")
            self.assertFalse(bank.is_file(), category)
            metadata = load_json(self.wb / "courses" / slug / "imports"
                                 / f"skip-{index}" / "metadata.json")
            self.assertEqual(metadata["course"]["category"], category)
            self.assertFalse(metadata["study_import"])
            self.assertEqual(sorted(metadata["archived_payloads"]),
                             ["bricks", "questions"])

    def test_study_space_runs_learning_hooks(self) -> None:
        self._space("study-space", "study")
        result = import_bundle(self.workspace,
                               self._bundle("study-space", import_id="study-1"))
        paths = [item["path"] for item in result["files"]]
        self.assertIn("bricks/2026-06-01_demo.bricks.json", paths)
        self.assertIn("questions/questions.json", paths)
        bank = load_json(self.wb / "courses" / "study-space" / "bank"
                         / "question_bank.json")
        self.assertEqual([row["question_id"] for row in bank["questions"]],
                         ["q-9101"])
        metadata = load_json(self.wb / "courses" / "study-space" / "imports"
                             / "study-1" / "metadata.json")
        self.assertEqual(metadata["course"]["category"], "study")
        self.assertTrue(metadata["study_import"])

    def test_unclassified_space_keeps_legacy_hooks(self) -> None:
        self._space("general-space", "")
        result = import_bundle(self.workspace, self._bundle(
            "general-space", import_id="general-1"))
        paths = [item["path"] for item in result["files"]]
        self.assertIn("bricks/2026-06-01_demo.bricks.json", paths)
        bank = load_json(self.wb / "courses" / "general-space" / "bank"
                         / "question_bank.json")
        self.assertEqual(len(bank["questions"]), 1)
        metadata = load_json(self.wb / "courses" / "general-space" / "imports"
                             / "general-1" / "metadata.json")
        self.assertTrue(metadata["study_import"])

    def test_auto_register_uses_payload_category(self) -> None:
        result = import_bundle(self.workspace, self._bundle(
            "auto-life", import_id="auto-1", course_category="life"))
        paths = [item["path"] for item in result["files"]]
        self.assertIn("payload/bricks.json", paths)
        self.assertFalse(any(path.startswith("bricks/") for path in paths))
        workspace = Workspace.open(self.wb)
        binding = workspace.binding("auto-life")
        self.assertEqual(binding.category, "life")
        metadata = load_json(self.wb / "courses" / "auto-life" / "imports"
                             / "auto-1" / "metadata.json")
        self.assertFalse(metadata["study_import"])


class GatewayCommandMetadataTests(unittest.TestCase):
    """GET /api/bot/commands：只读、鉴权、启用/未启用插件命令清单。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.gateway = create_gateway(self.wb, host="localhost", port=0,
                                      token="cmd-token")
        threading.Thread(target=self.gateway.serve_forever, daemon=True).start()
        self.addCleanup(self.gateway.server_close)
        self.addCleanup(self.gateway.shutdown)
        self.base = f"http://{LOOPBACK}:{self.gateway.server_address[1]}"

    def _get(self, path: str, token: str = ""):
        headers = {"Authorization": "Bearer " + token} if token else {}
        request = urllib.request.Request(self.base + path, headers=headers)
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_auth_required(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(self.base + "/api/bot/commands", timeout=10)
        self.assertEqual(ctx.exception.code, 401)
        payload = self._get("/api/bot/commands", "cmd-token")
        self.assertTrue(payload["ok"])

    def test_lists_plugins_and_enabled_commands(self) -> None:
        payload = self._get("/api/bot/commands", "cmd-token")
        plugins = {item["id"]: item for item in payload["plugins"]}
        self.assertTrue(plugins["study_pack"]["enabled"])
        self.assertFalse(plugins["habit_pulse"]["enabled"])
        habit_commands = plugins["habit_pulse"]["gateway_commands"]
        self.assertEqual([item["name"] for item in habit_commands], ["habit"])
        self.assertIn("/habit", habit_commands[0]["usage"])
        self.assertEqual(payload["commands"], [])

        PluginRegistry(self.wb).toggle("habit_pulse")
        enabled = self._get("/api/bot/commands", "cmd-token")
        self.assertEqual([item["name"] for item in enabled["commands"]],
                         ["habit"])
        command = enabled["commands"][0]
        self.assertEqual(command["plugin_id"], "habit_pulse")
        self.assertEqual(command["plugin_name"], "习惯脉冲（Habit Pulse）")
        self.assertNotIn("handler", command)
        # X-Gateway-Token 同样可用
        request = urllib.request.Request(
            self.base + "/api/bot/commands",
            headers={"X-Gateway-Token": "cmd-token"})
        with urllib.request.urlopen(request, timeout=10) as response:
            self.assertTrue(json.loads(response.read())["ok"])


class BridgeContractTests(unittest.TestCase):
    """模拟外部桥接适配器的查询与推送调用（私有适配器不入库）。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.web = create_web_server(self.wb, host="localhost", port=0)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)
        self.web_base = f"http://{LOOPBACK}:{self.web.server_address[1]}"

        self.gateway = create_gateway(self.wb, host="localhost", port=0,
                                      token="bridge-token")
        threading.Thread(target=self.gateway.serve_forever,
                         daemon=True).start()
        self.addCleanup(self.gateway.server_close)
        self.addCleanup(self.gateway.shutdown)
        self.gateway_base = (f"http://{LOOPBACK}:"
                             f"{self.gateway.server_address[1]}")

    def _json(self, base, path, *, payload=None, headers=None):
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            base + path, data=data,
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST" if data is not None else "GET")
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_web_query_surface(self) -> None:
        health = self._json(self.web_base, "/api/health")
        self.assertEqual(health["service"], "folioforge-web")

        overview = self._json(self.web_base, "/api/overview")
        self.assertEqual(len(overview["courses"]), 2)
        self.assertEqual(overview["totals"]["bricks"], 13)
        for key in ("red", "yellow", "green", "unrated"):
            self.assertIn(key, overview["totals"])
        self.assertEqual(set(overview["ddls"]),
                         {"overdue", "within_24h", "within_7d"})

        sprint = self._json(self.web_base, "/api/sprint")
        self.assertEqual(len(sprint["courses"]), 2)
        first = sprint["courses"][0]
        self.assertTrue({"slug", "name", "counts", "items"} <= set(first))

        recall = self._json(self.web_base, "/api/recall")
        self.assertIn("due", recall)
        self.assertIn("upcoming", recall)

        board = self._json(self.web_base, "/api/board")
        self.assertEqual(len(board["bricks"]), 13)
        brick = board["bricks"][0]
        for key in ("brick_id", "title", "body_md", "kind_label", "section"):
            self.assertIn(key, brick)

        reviewed = self._json(self.web_base, "/api/action", payload={
            "action": "bricks.review",
            "args": {"course": "calculus-1",
                     "brick_id": "2026-09-07_limits#b001",
                     "rating": "good"}})
        record = reviewed["record"]
        for key in ("status", "due_at", "interval_days"):
            self.assertIn(key, record)

        paper = self._json(self.web_base, "/api/action", payload={
            "action": "exam.paper",
            "args": {"course": "calculus-1", "mode": "written", "limit": 2}})
        self.assertEqual(paper["paper"]["counts"]["questions"], 2)

    def test_gateway_commands(self) -> None:
        auth = {"Authorization": "Bearer bridge-token"}
        status = self._json(self.gateway_base, "/api/bot/command",
                            payload={"text": "/status"}, headers=auth)
        self.assertTrue(status["ok"])
        self.assertIn("2 门", status["message"])
        self.assertEqual(status["result"]["bricks"]["bricks"], 13)

        detail = self._json(self.gateway_base, "/api/bot/command",
                            payload={"text": "/brick 2026-09-07_limits#b001"},
                            headers=auth)
        self.assertTrue(detail["ok"])
        self.assertIn("ε-δ", detail["message"])
        self.assertIn("brick", detail["result"])

        mock = self._json(self.gateway_base, "/api/bot/command",
                          payload={"text": "/mock calculus-1 2"},
                          headers=auth)
        self.assertTrue(mock["ok"])
        self.assertIn("已生成", mock["message"])

        board = self._json(self.gateway_base, "/api/board", headers=auth)
        self.assertTrue(board["ok"])
        self.assertEqual(len(board["bricks"]), 13)

        plugins = self._json(self.gateway_base, "/api/plugins", headers=auth)
        self.assertTrue(plugins["ok"])
        self.assertEqual(
            [tab["id"] for tab in plugins["nav_tabs"]],
            ["board", "notes", "recall", "exam"])

    def test_gateway_disabled_mode(self) -> None:
        empty = self.tmp / "empty"
        empty.mkdir()
        gateway = create_gateway(empty, host="localhost", port=0,
                                 token="bridge-token")
        threading.Thread(target=gateway.serve_forever, daemon=True).start()
        self.addCleanup(gateway.server_close)
        self.addCleanup(gateway.shutdown)
        base = f"http://{LOOPBACK}:{gateway.server_address[1]}"
        auth = {"Authorization": "Bearer bridge-token"}
        status = self._json(base, "/api/bot/command",
                            payload={"text": "/status"}, headers=auth)
        self.assertTrue(status["ok"])
        self.assertIn("空间：0 个", status["message"])
        brick = self._json(base, "/api/bot/command",
                           payload={"text": "/brick test"}, headers=auth)
        self.assertFalse(brick["ok"])
        self.assertEqual(brick["error"]["code"], "plugin_disabled")
        health = self._json(base, "/health")
        self.assertEqual(health["plugins"], [])

    def test_bridge_direct_import_surface(self) -> None:
        from src.bricks.library import _collect_index  # noqa: F401
        from src.bricks.splitter import build_lecture_payload  # noqa: F401
        from src.bricks.llm import feynman_check  # noqa: F401
        from src.planner.ddl import FileLock  # noqa: F401
        from src.watchers.engine import run_watch  # noqa: F401
        from src.contracts import models  # noqa: F401
        self.assertTrue(callable(_collect_index))
        self.assertTrue(callable(build_lecture_payload))
        self.assertTrue(callable(feynman_check))


if __name__ == "__main__":
    unittest.main()
