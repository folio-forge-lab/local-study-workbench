# -*- coding: utf-8 -*-
"""学期维度：注册表、物理分桶、迁移工具、导入路由与 DDL 过滤。"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import date
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from _demo_support import copy_demo, load_json  # noqa: E402
from src.common import semesters as semester_registry  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.contracts.models import CourseBinding, UpstreamSource  # noqa: E402
from src.gateway.imports import import_bundle  # noqa: E402
from src.planner.ddl import add_ddl  # noqa: E402
from src.web import data as web_data  # noqa: E402
from src.web.server import create_web_server  # noqa: E402
import migrate_semesters  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))


class SemesterRegistryTests(unittest.TestCase):
    def test_default_active_and_alias_resolution(self) -> None:
        bindings = [
            {"course_slug": "a", "semester": "2026-2027-fall"},
            {"course_slug": "b", "semester": "2026-2027-fall"},
            {"course_slug": "c", "semester": "2027-spring"},
            {"course_slug": "d", "semester": "2026 秋"},
        ]
        registry = semester_registry.build_default(bindings)
        self.assertEqual(registry["active"], "2026-2027-fall")
        self.assertEqual(
            semester_registry.resolve_id(registry, "2026-2027-fall"),
            "2026-2027-fall")
        self.assertEqual(semester_registry.teaching_week("2026-09-07",
                                                         date(2026, 9, 20)), 2)
        self.assertEqual(semester_registry.teaching_week("", date(2026, 9, 20)),
                         None)
        self.assertEqual(semester_registry.normalize_id_safe("2026 秋"), "")

    def test_workspace_view_and_path_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "courses" / "legacy-course").mkdir(parents=True)
            (root / "courses" / "legacy-course" / "sessions_index.json").write_text(
                "{}", encoding="utf-8")
            payload = {
                "schema_version": "1.0",
                "courses": [
                    {"course_slug": "legacy-course", "display_name": "旧课程",
                     "semester": "2026-2027-fall",
                     "sources": [{"source_id": "s", "kind": "lecture",
                                  "layout": "flat_dir", "root": "inbox/x",
                                  "prefix": "", "file_glob": "*.md",
                                  "enabled": True}]},
                    {"course_slug": "spring-course", "display_name": "春季课程",
                     "semester": "2027-spring",
                     "sources": [{"source_id": "s", "kind": "lecture",
                                  "layout": "flat_dir", "root": "inbox/y",
                                  "prefix": "", "file_glob": "*.md",
                                  "enabled": True}]},
                ],
            }
            (root / "courses.json").write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            workspace = Workspace.open(root)
            self.assertEqual(workspace.active_semester, "2026-2027-fall")
            self.assertEqual([binding.course_slug
                              for binding in workspace.courses],
                             ["legacy-course"])
            self.assertEqual(workspace.course_dir("legacy-course"),
                             root / "courses" / "legacy-course")
            workspace.course_dir("spring-course").mkdir(parents=True)
            self.assertEqual(workspace.course_dir("spring-course"),
                             root / "courses" / "2027-spring" / "spring-course")
            spring = Workspace.open(root, semester="2027-spring")
            self.assertEqual([binding.course_slug
                              for binding in spring.courses],
                             ["spring-course"])


class MigrationTests(unittest.TestCase):
    def test_migrate_moves_courses_and_keeps_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            wb = copy_demo(base)
            before = {
                "sessions": len(load_json(wb / "courses" / "calculus-1" /
                                          "sessions_index.json")["sessions"]),
                "bricks": load_json(wb / "courses" / "calculus-1" / "bricks" /
                                    "bricks_index.json")["counts"]["bricks"],
            }
            result = migrate_semesters.migrate(
                wb, semester_id="2026-2027-fall",
                display_name="2026-2027 秋季学期", start_date="2026-09-07",
                apply=True, backup_dir=base / "backup")
            self.assertTrue(result["ok"], result["mismatches"])
            self.assertTrue((wb / "courses" / "2026-2027-fall" /
                             "calculus-1" / "bricks").is_dir())
            self.assertFalse((wb / "courses" / "calculus-1").exists())
            self.assertTrue((base / "backup" / "courses" / "calculus-1").is_dir())
            registry = load_json(wb / "semesters.json")
            self.assertEqual(registry["active"], "2026-2027-fall")
            entry = next(item for item in registry["semesters"]
                         if item["id"] == "2026-2027-fall")
            self.assertIn("2026-fall", entry["aliases"])
            workspace = Workspace.open(wb, semester="2026-fall")
            self.assertEqual(len(workspace.courses), 2)
            after_sessions = load_json(
                wb / "courses" / "2026-2027-fall" / "calculus-1" /
                "sessions_index.json")["sessions"]
            self.assertEqual(len(after_sessions), before["sessions"])
            self.assertEqual(result["after"]["bricks"], result["before"]["bricks"])


class ImportRoutingTests(unittest.TestCase):
    def test_manifest_semester_routes_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wb = copy_demo(Path(tmp))
            workspace = Workspace.open(wb)
            payload = {
                "schema_version": "1.0",
                "course": {"slug": "spring-new", "display_name": "春季新课"},
                "session": {"session_id": "s1"},
                "notes": {"markdown": "# 春季笔记\n"},
                "metadata": {"session_manifest": {
                    "session": {"semester": "2027-spring"}}},
            }
            result = import_bundle(workspace, payload)
            self.assertTrue(result["ok"])
            target = (wb / "courses" / "2027-spring" / "spring-new" /
                      "imports" / result["import_id"] / "metadata.json")
            self.assertTrue(target.is_file())
            binding = Workspace.open(wb).binding_any("spring-new")
            self.assertEqual(binding.semester, "2027-spring")

    def test_missing_semester_falls_back_to_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wb = copy_demo(Path(tmp))
            workspace = Workspace.open(wb)
            result = import_bundle(workspace, {
                "schema_version": "1.0",
                "course": {"slug": "no-sem"},
                "notes": {"markdown": "# x\n"},
            })
            binding = Workspace.open(wb).binding_any("no-sem")
            self.assertEqual(binding.semester, workspace.active_semester)
            self.assertIn(result["import_id"], result["preview"].get(
                "markdown", ""))


class SemesterApiTests(unittest.TestCase):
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

    def test_switcher_and_search(self) -> None:
        payload = self._get("/api/semesters")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["active"], "2026-fall")
        registered = self._post("/api/semesters/register", {
            "id": "2027-spring", "display_name": "2027 春",
            "start_date": "2027-02-22"})
        self.assertTrue(any(item["id"] == "2027-spring"
                            for item in registered["semesters"]))
        switched = self._post("/api/semesters/active", {"id": "2027-spring"})
        self.assertEqual(switched["active"], "2027-spring")
        self.assertEqual(self._get("/api/overview")["spaces"], [])
        fall = self._get("/api/overview?semester=2026-fall")
        self.assertEqual(len(fall["spaces"]), 2)
        from urllib.parse import quote
        search = self._get("/api/search?q=" + quote("极限"))
        self.assertGreaterEqual(search["total"], 1)

    def test_ddl_filtered_by_semester(self) -> None:
        add_ddl(self.wb / "ddls.json", course="calculus-1", title="秋季作业",
                due="2027-06-01 23:59")
        workspace = Workspace.open(self.wb)
        spring = CourseBinding(
            course_slug="spring-course", display_name="春季课程",
            semester="2027-spring",
            sources=[UpstreamSource(source_id="s", kind="lecture",
                                    layout="flat_dir", root="inbox/spring",
                                    file_glob="*.md")])
        workspace.save_binding(spring)
        workspace.semesters = workspace.register_semester(
            "2027-spring", display_name="2027 春")
        add_ddl(self.wb / "ddls.json", course="spring-course",
                title="春季作业", due="2027-07-01 23:59",
                semester="2027-spring")
        add_ddl(self.wb / "ddls.json", course="calculus-1",
                title="显式春季作业", due="2027-08-01 23:59",
                semester="2027-spring")
        fall_view = web_data.affairs_view(Workspace.open(self.wb,
                                                         semester="2026-fall"))
        spring_view = web_data.affairs_view(Workspace.open(self.wb,
                                                           semester="2027-spring"))
        self.assertEqual(len(fall_view["ddls"]["later"]), 1)
        self.assertEqual(fall_view["ddls"]["later"][0]["title"], "秋季作业")
        self.assertEqual(
            {item["title"] for item in spring_view["ddls"]["later"]},
            {"显式春季作业", "春季作业"})


class TeachingWeekTests(unittest.TestCase):
    def test_week_badge_payload(self) -> None:
        registry = semester_registry.build_default(
            [{"course_slug": "a", "semester": "2026-2027-fall"}])
        semester_registry.update_semester(
            registry, "2026-2027-fall", start_date="2026-09-07")
        view = semester_registry.semester_view(
            registry, now=date(2026, 9, 21))
        self.assertEqual(view["semesters"][0]["teaching_week"], 3)


if __name__ == "__main__":
    unittest.main()
