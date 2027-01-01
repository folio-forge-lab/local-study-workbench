# -*- coding: utf-8 -*-
"""Wave 3A：工作区路径解耦原语与配置加载展开（离线、虚拟演示数据）。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, save_json  # noqa: E402
from src.common.llm import (  # noqa: E402
    create_client,
    load_llm_config,
    read_workspace_config,
    save_llm_config,
)
from src.common.paths import (  # noqa: E402
    expand_media_roots,
    expand_workspace_config_paths,
    resolve_workspace_command,
    resolve_workspace_path,
)
from src.common.workspace import (  # noqa: E402
    Workspace,
    build_sessions_index,
    resolve_source_root,
)
from src.contracts.models import load_course_bindings  # noqa: E402


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


class PathPrimitiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.root = self.base / "demo-workspace"
        self.root.mkdir()

    def test_workspace_root_placeholder_anywhere(self) -> None:
        self.assertEqual(resolve_workspace_path("${WORKSPACE_ROOT}", self.root),
                         str(self.root))
        self.assertEqual(
            resolve_workspace_path("${WORKSPACE_ROOT}/courses/demo", self.root),
            str(self.root / "courses" / "demo"))
        self.assertEqual(
            resolve_workspace_path("${WORKSPACE_ROOT}/videos/../notes",
                                   self.root),
            str(self.root / "notes"))

    def test_parent_root_and_python_placeholders(self) -> None:
        expected = str(self.base / "llm_cli_bridge.py")
        self.assertEqual(
            resolve_workspace_path("${PARENT_ROOT}/llm_cli_bridge.py",
                                   self.root),
            expected)
        self.assertEqual(
            resolve_workspace_path("../llm_cli_bridge.py", self.root),
            expected)
        self.assertEqual(resolve_workspace_path("${PYTHON_EXE}", self.root),
                         sys.executable)
        self.assertEqual(
            resolve_workspace_path("${PYTHON_EXE}", str(self.root)),
            sys.executable)

    def test_relative_paths_and_dotdot_normalized(self) -> None:
        self.assertEqual(resolve_workspace_path("courses/x", self.root),
                         str(self.root / "courses" / "x"))
        self.assertEqual(resolve_workspace_path("../videos/demo", self.root),
                         str(self.base / "videos" / "demo"))
        self.assertEqual(
            resolve_workspace_path("courses/./a/../b", self.root),
            str(self.root / "courses" / "b"))

    def test_absolute_paths_backward_compatible(self) -> None:
        absolute = str(self.base / "external" / "notes")
        self.assertEqual(resolve_workspace_path(absolute, self.root), absolute)
        win_path = "C:\\demo\\videos\\demo"
        self.assertEqual(resolve_workspace_path(win_path, self.root), win_path)
        self.assertEqual(
            resolve_workspace_path("C:\\demo\\videos\\..\\notes", self.root),
            "C:\\demo\\notes")
        self.assertEqual(resolve_workspace_path("/opt/demo/notes", self.root),
                         "/opt/demo/notes")

    def test_unknown_placeholder_preserved(self) -> None:
        raw = "${UNKNOWN_ROOT}/videos/demo"
        self.assertEqual(resolve_workspace_path(raw, self.root), raw)
        raw_flag = "--target=${UNKNOWN_ROOT}/x"
        self.assertEqual(resolve_workspace_path(raw_flag, self.root), raw_flag)
        mixed = resolve_workspace_path(
            "${WORKSPACE_ROOT}/${UNKNOWN_ROOT}/x", self.root)
        self.assertIn("${UNKNOWN_ROOT}", mixed)
        self.assertTrue(mixed.startswith(str(self.root)))

    def test_empty_none_non_string_safe(self) -> None:
        self.assertEqual(resolve_workspace_path("", self.root), "")
        self.assertEqual(resolve_workspace_path(None, self.root), "")
        self.assertEqual(resolve_workspace_path(123, self.root), 123)
        sentinel = ["keep-me"]
        self.assertEqual(resolve_workspace_path(sentinel, self.root), sentinel)
        self.assertEqual(resolve_workspace_path("   ", self.root), "   ")

    def test_command_tokens_expand_paths_only(self) -> None:
        argv = resolve_workspace_command([
            "${PYTHON_EXE}",
            "-c",
            "print('demo')",
            "${PARENT_ROOT}/llm_cli_bridge.py",
            "../scripts/demo.py",
            "tools/demo_tool.py",
            "demo-cli",
            "--model",
            "demo",
        ], self.root)
        self.assertEqual(argv, [
            sys.executable,
            "-c",
            "print('demo')",
            str(self.base / "llm_cli_bridge.py"),
            str(self.base / "scripts" / "demo.py"),
            str(self.root / "tools" / "demo_tool.py"),
            "demo-cli",
            "--model",
            "demo",
        ])

    def test_config_helpers_expand_dict_and_list_without_mutating(self) -> None:
        payload = {
            "llm": {
                "enabled": True,
                "mode": "cli",
                "cli": {"command": ["${PYTHON_EXE}",
                                    "${PARENT_ROOT}/demo_bridge.py"]},
            },
            "media_roots": {
                "calculus-1": "../videos/demo",
                "intro-cs": "${PARENT_ROOT}/replays/demo",
            },
        }
        expanded = expand_workspace_config_paths(payload, self.root)
        self.assertEqual(expanded["llm"]["cli"]["command"], [
            sys.executable, str(self.base / "demo_bridge.py")])
        self.assertEqual(expanded["media_roots"], {
            "calculus-1": str(self.base / "videos" / "demo"),
            "intro-cs": str(self.base / "replays" / "demo"),
        })
        # 不修改原始载荷，保存配置时占位符不会丢失。
        self.assertEqual(payload["llm"]["cli"]["command"][1],
                         "${PARENT_ROOT}/demo_bridge.py")
        self.assertEqual(payload["media_roots"]["calculus-1"],
                         "../videos/demo")
        listed = expand_media_roots(
            ["../videos/demo", "${WORKSPACE_ROOT}/media"], self.root)
        self.assertEqual(listed, [
            str(self.base / "videos" / "demo"),
            str(self.root / "media"),
        ])


class WorkspaceJsonExpansionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.wb = copy_demo(self.base)

    def test_workspace_json_loading_expands_llm_and_media_roots(self) -> None:
        workspace_path = self.wb / "workspace.json"
        payload = load_json(workspace_path)
        payload["llm"] = {
            "enabled": True,
            "mode": "cli",
            "cli": {
                "command": [
                    "${PYTHON_EXE}",
                    "-c",
                    "print('demo')",
                    "${PARENT_ROOT}/llm_cli_bridge.py",
                ],
                "timeout": 20,
            },
        }
        payload["media_roots"] = {
            "calculus-1": "../videos/demo",
            "intro-cs": "${PARENT_ROOT}/replays/demo",
        }
        save_json(workspace_path, payload)

        workspace = Workspace.open(self.wb)
        self.assertEqual(workspace.workspace["media_roots"], {
            "calculus-1": str(self.base / "videos" / "demo"),
            "intro-cs": str(self.base / "replays" / "demo"),
        })
        expected_command = [
            sys.executable,
            "-c",
            "print('demo')",
            str(self.base / "llm_cli_bridge.py"),
        ]
        self.assertEqual(
            workspace.workspace["llm"]["cli"]["command"], expected_command)
        # Workspace 实例与根目录两种入口得到一致结果。
        self.assertEqual(load_llm_config(workspace)["cli"]["command"],
                         expected_command)
        self.assertEqual(load_llm_config(self.wb)["cli"]["command"],
                         expected_command)
        self.assertEqual(read_workspace_config(self.wb)["media_roots"],
                         workspace.workspace["media_roots"])

    def test_cli_bridge_invokes_expanded_script_path(self) -> None:
        bridge = self.base / "demo_bridge.py"
        bridge.write_text(
            "import sys\nsys.stdin.read()\nprint('BRIDGE_OK')\n",
            encoding="utf-8", newline="\n")
        workspace_path = self.wb / "workspace.json"
        payload = load_json(workspace_path)
        payload["llm"] = {
            "enabled": True,
            "mode": "cli",
            "cli": {
                "command": ["${PYTHON_EXE}", "${PARENT_ROOT}/demo_bridge.py"],
                "timeout": 20,
            },
        }
        save_json(workspace_path, payload)
        config = load_llm_config(Workspace.open(self.wb))
        self.assertEqual(config["cli"]["command"], [
            sys.executable, str(bridge)])
        client = create_client(config)
        self.assertIsNotNone(client)
        self.assertEqual(client.complete("你好"), "BRIDGE_OK")

    def test_save_llm_config_keeps_placeholders_on_disk(self) -> None:
        workspace_path = self.wb / "workspace.json"
        payload = load_json(workspace_path)
        payload["media_roots"] = {"calculus-1": "../videos/demo"}
        save_json(workspace_path, payload)
        save_llm_config(self.wb, {
            "enabled": True,
            "mode": "cli",
            "cli": {
                "command": ["${PYTHON_EXE}",
                            "${PARENT_ROOT}/llm_cli_bridge.py"],
                "timeout": 20,
            },
        })
        raw = load_json(workspace_path)
        self.assertEqual(raw["media_roots"],
                         {"calculus-1": "../videos/demo"})
        self.assertEqual(raw["llm"]["cli"]["command"], [
            "${PYTHON_EXE}", "${PARENT_ROOT}/llm_cli_bridge.py"])
        loaded = load_llm_config(self.wb)
        self.assertEqual(loaded["cli"]["command"], [
            sys.executable, str(self.base / "llm_cli_bridge.py")])

    def test_legacy_llm_command_expands_on_load(self) -> None:
        workspace_path = self.wb / "workspace.json"
        payload = load_json(workspace_path)
        payload["llm"] = {
            "enabled": True,
            "mode": "cli",
            "command": ["${PYTHON_EXE}", "${PARENT_ROOT}/llm_cli_bridge.py"],
            "timeout": 15,
        }
        save_json(workspace_path, payload)
        config = load_llm_config(Workspace.open(self.wb))
        self.assertEqual(config["cli"]["command"], [
            sys.executable, str(self.base / "llm_cli_bridge.py")])
        self.assertEqual(config["cli"]["timeout"], 15)


class CoursesJsonExpansionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.wb = copy_demo(self.base)
        courses_path = self.wb / "courses.json"
        payload = load_json(courses_path)
        for course in payload["courses"]:
            for source in course["sources"]:
                if course["course_slug"] == "calculus-1" and \
                        source["source_id"] == "calc-lecture":
                    source["root"] = "${PARENT_ROOT}/demo_upstream/core_output"
                elif course["course_slug"] == "calculus-1" and \
                        source["source_id"] == "calc-recitation":
                    source["root"] = "../demo_upstream/recitation_notes"
                elif course["course_slug"] == "intro-cs":
                    source["root"] = "${WORKSPACE_ROOT}/_demo_upstream/core_output"
        save_json(courses_path, payload)

    def test_workspace_open_expands_every_source_root(self) -> None:
        workspace = Workspace.open(self.wb)
        by_slug = {item.course_slug: item
                   for item in workspace.all_courses}
        roots = {
            source.source_id: source.root
            for binding in workspace.all_courses
            for source in binding.sources
        }
        self.assertEqual(roots, {
            "calc-lecture": str(self.base / "demo_upstream" / "core_output"),
            "calc-recitation": str(self.base / "demo_upstream"
                                   / "recitation_notes"),
            "ics-lecture": str(self.wb / "_demo_upstream" / "core_output"),
        })
        # 下游 resolve_source_root / 扫描入口无感使用展开后的路径。
        calculus = by_slug["calculus-1"]
        lecture = next(source for source in calculus.sources
                       if source.source_id == "calc-lecture")
        self.assertEqual(resolve_source_root(lecture, workspace.root),
                         (self.base / "demo_upstream" / "core_output").resolve())
        payload = build_sessions_index(workspace, "calculus-1")
        self.assertGreater(payload["counts"]["total"], 0)

    def test_load_course_bindings_expands_directly(self) -> None:
        bindings = load_course_bindings(self.wb / "courses.json")
        roots = {source.source_id: source.root
                 for binding in bindings for source in binding.sources}
        self.assertEqual(roots["calc-lecture"],
                         str(self.base / "demo_upstream" / "core_output"))
        self.assertEqual(roots["calc-recitation"],
                         str(self.base / "demo_upstream" / "recitation_notes"))
        self.assertEqual(roots["ics-lecture"],
                         str(self.wb / "_demo_upstream" / "core_output"))
        # 显式传入工作区根时结果一致。
        explicit = load_course_bindings(self.wb / "courses.json",
                                        workspace_root=self.wb)
        self.assertEqual(
            {source.source_id: source.root
             for binding in explicit for source in binding.sources},
            roots)


if __name__ == "__main__":
    unittest.main()


class LegacyOverdueStatusCompatTests(unittest.TestCase):
    def test_from_dict_normalizes_legacy_overdue_to_pending(self) -> None:
        from src.contracts.models import DdlItem
        item = DdlItem.from_dict({
            "id": 81, "course": "demo-course", "title": "待办",
            "due": "2026-12-31 23:59", "status": "overdue",
        })
        self.assertEqual(item.status, "pending")
        item.validate()

    def test_planner_loads_legacy_overdue_row_and_buckets_it(self) -> None:
        import json, tempfile
        from datetime import datetime
        from pathlib import Path
        from src.planner import ddl as planner_ddl
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ddls.json"
            path.write_text(json.dumps([
                {"id": 1, "course": "demo-course", "title": "旧逾期",
                 "due": "2026-12-31 23:59", "status": "overdue"},
            ], ensure_ascii=False), encoding="utf-8")
            items = planner_ddl.load_items(path)
            self.assertEqual([i.status for i in items], ["pending"])
            buckets = planner_ddl.bucketize(
                path, datetime(2027, 1, 1, 12, 0))
            self.assertEqual([i["id"] for i in buckets["overdue"]], [1])
