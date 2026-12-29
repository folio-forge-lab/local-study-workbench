# -*- coding: utf-8 -*-
"""个人深度体验增强与通用化改造：跨批次回归用例。"""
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

from _demo_support import copy_demo  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.plugins import PluginRegistry  # noqa: E402
from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()


class ResponsiveNavMarkupTests(unittest.TestCase):
    def test_layout_is_dynamic_not_static(self) -> None:
        self.assertNotIn("const LAYOUT = (()=>{", PAGE)
        for token in (
            "ResizeObserver", "matchMedia", "detectLayout",
            "updateResponsiveLayout", "scheduleNavOverflow",
            "refreshNavOverflow", "MOBILE_LAYOUT", "TABLET_LAYOUT",
            'id="nav-more"', 'id="nav-more-btn"', 'id="nav-more-menu"',
            "更多 ▾", "tab-overflow", "data-nav-more-tab",
            "@media(max-width:1024px)", "@media(max-width:430px)",
        ):
            self.assertIn(token, PAGE, token)
        self.assertNotIn('<span class="pairing-short">手机配对</span>', PAGE)
        self.assertIn('<span class="pairing-short">配对</span>', PAGE)
        self.assertIn('<span class="pairing-long">手机配对</span>', PAGE)

    def test_today_cards_are_merged(self) -> None:
        self.assertNotIn('id="sprint-card"', PAGE)
        self.assertNotIn('id="exam-card"', PAGE)
        for token in (
            'id="study-summary-card"', 'id="exam-list"', 'id="sprint-bars"',
            "考试倒计时与复习摘要", 'id="first-pass-guide"',
            "首刷推荐讲次", "bricksAllUnrated", "loadFirstPassGuide",
        ):
            self.assertIn(token, PAGE, token)


    def test_ddl_reopen_and_undo_wiring(self) -> None:
        for token in (
            "ddl.reopen", "markReopenButtons", "data-reopen",
            "↩ 恢复待办", "ddl-reopen-badge", "toast-action",
            'actionLabel: "撤销"', "duration: 5000", "已标记完成「",
            "已撤销，恢复为待办", 'initial === "ddl"', "max-width:118px",
        ):
            self.assertIn(token, PAGE, token)
        backend = "\n".join(
            p.read_text(encoding="utf-8")
            for p in [
                ROOT / "src" / "web" / "data.py",
                *sorted((ROOT / "src" / "web" / "views").glob("*.py")),
            ]
        )
        for token in ('"ddl.reopen"', '"ddl.uncomplete"', "reopen_ddl",
                      "remove_next_id"):
            self.assertIn(token, backend, token)
        self.assertIn("reopen_ddl", (
            ROOT / "src" / "planner" / "__init__.py").read_text(
                encoding="utf-8"))
        planner = (ROOT / "src" / "planner" / "ddl.py").read_text(
            encoding="utf-8")
        for token in ("def reopen_ddl", "removed_next_id",
                      "item.completed_at = \"\"", "item.completed_by = \"\""):
            self.assertIn(token, planner, token)


class TodayWidgetDedupTests(unittest.TestCase):
    def test_study_widgets_hidden_from_widget_strip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wb = copy_demo(Path(tmp))
            workspace = Workspace.open(wb)
            registry = PluginRegistry(wb)
            widgets = {item["id"]: item for item in registry.widgets(workspace)}
            self.assertIn("due_recall", widgets)
            self.assertIn("exam_countdown", widgets)
            self.assertTrue(widgets["due_recall"].get("hidden"))
            self.assertTrue(widgets["exam_countdown"].get("hidden"))

    def test_manifest_marks_merged_widgets_hidden(self) -> None:
        manifest = json.loads((
            ROOT / "registry" / "bundles" / "study_pack" / "plugin.json"
        ).read_text(encoding="utf-8"))
        entries = {item["id"]: item for item in manifest["overview_widgets"]}
        self.assertTrue(entries["due_recall"].get("hidden"))
        self.assertTrue(entries["exam_countdown"].get("hidden"))


if __name__ == "__main__":
    unittest.main()
