# -*- coding: utf-8 -*-
"""P0 平台体验与界面清爽化：布局收敛、文案/交互、同步徽章、今日按钮与侧栏分组。"""
from __future__ import annotations

import json
import shutil
import subprocess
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
from src.web import affairs_tools  # noqa: E402
from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()
APP = ROOT / "src" / "web" / "assets" / "app"
STYLES = ROOT / "src" / "web" / "assets" / "styles"
CAL_JS = ROOT / "registry" / "bundles" / "calendar_sync" / "web" / "calendar.js"
NODE = shutil.which("node")


class P0LayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.page = PAGE
        cls.affairs = (APP / "affairs.js").read_text(encoding="utf-8")
        cls.core = (APP / "core.js").read_text(encoding="utf-8")
        cls.main = (APP / "main.js").read_text(encoding="utf-8")
        cls.today = (APP / "today.js").read_text(encoding="utf-8")
        cls.layout_css = (STYLES / "layout.css").read_text(encoding="utf-8")
        cls.base_css = (STYLES / "base.css").read_text(encoding="utf-8")
        cls.calendar = CAL_JS.read_text(encoding="utf-8")

    def test_affairs_layout_is_slim_and_single_column(self) -> None:
        for probe in (
            'id="affairs-status-bar"', 'id="affairs-status-summary"',
            'id="affairs-info-link"', "去资讯页查看 →",
            'id="monitor-sync-entries"', 'id="monitor-watch"',
            'id="brief-body"', 'id="timetable-manage-menu"', "课表管理",
            'class="affairs-workspace list-mode"',
        ):
            self.assertIn(probe, self.page, probe)
        for gone in (
            'id="affairs-side"', 'id="monitor-sync-card"',
            'id="monitor-events"', 'id="monitor-events-count"',
            'id="monitor-read-slot"', 'id="events-read"',
            'id="timetable-wrap"', 'id="timetable-card"',
            'id="brief-card"', "最新监控事件",
        ):
            self.assertNotIn(gone, self.page, gone)
        self.assertIn("grid-template-columns:minmax(0,1fr)", self.layout_css)
        self.assertIn(".affairs-status-bar", self.layout_css)
        self.assertIn(".asb-info-link", self.layout_css)
        self.assertIn('id="affairs-info-link"', self.page)
        self.assertIn('switchTab("info_feed")', self.affairs)
        self.assertIn('<details class="card affairs-status-bar"', self.page)
        self.assertNotIn('id="affairs-status-bar" open', self.page)

    def test_timetable_manager_modal_and_calendar_toolbar(self) -> None:
        self.assertIn("function openTimetableManager()", self.affairs)
        self.assertIn('showModal("课表管理"', self.affairs)
        for token in ("tt-add", "tt-import", "timetable-body",
                      "/api/timetable/save", "/api/timetable/import",
                      "新增课程", "JSON / ICS 导入"):
            self.assertIn(token, self.affairs, token)
        self.assertIn("openTimetableManager", self.main)
        self.assertIn("openTimetableManager", self.calendar)
        self.assertIn("cal-manage-timetable", self.calendar)
        self.assertIn("课表管理", self.calendar)
        self.assertIn("timetable-manage-menu", self.page)
        if not NODE:
            return
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('async function openTimetableManager(){');
const end = src.indexOf('\nfunction openTimetableImport(){', start);
if (start < 0 || end < 0) throw new Error('missing openTimetableManager');
let title = '', html = '', clicks = {}, renders = 0;
const nodes = {
  '#tt-add': {onclick: null},
  '#tt-import': {onclick: null},
};
const $ = sel => nodes[sel] || null;
const showModal = (t, h) => { title = t; html = h; };
const READ_ONLY = () => false;
const state = {TIMETABLE: {entries: [], start_date: '2026-09-07',
  semester: '2026-fall'}};
const renderTimetableBody = () => { renders += 1; };
const openTimetableEditor = () => { clicks.edit = true; };
const openTimetableImport = () => { clicks.import = true; };
(async () => {
  const fn = new Function('$', 'showModal', 'READ_ONLY', 'state',
    'renderTimetableBody', 'openTimetableEditor', 'openTimetableImport',
    src.slice(start, end) + '; return openTimetableManager;');
  const open = fn($, showModal, READ_ONLY, state, renderTimetableBody,
    openTimetableEditor, openTimetableImport);
  await open();
  nodes['#tt-add'].onclick();
  nodes['#tt-import'].onclick();
  process.stdout.write(JSON.stringify({title, html, clicks, renders}));
})();
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tt_manager.js"
            path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(path), str(APP / "affairs.js")],
                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        self.assertEqual(data["title"], "课表管理")
        for token in ("tt-add", "tt-import", "timetable-body",
                      "新增课程", "JSON / ICS 导入"):
            self.assertIn(token, data["html"], token)
        self.assertEqual(data["clicks"], {"edit": True, "import": True})
        self.assertEqual(data["renders"], 1)

    def test_checkbox_copy_matches_bulk_selection(self) -> None:
        self.assertNotIn("勾选左侧方块可直接标记完成", self.page)
        self.assertIn("勾选左侧方块可批量选择", self.page)
        self.assertIn('data-ddl-bulk="complete"', self.page)
        self.assertIn('data-ddl-select="${esc(d.id)}"', self.affairs)

    def test_summary_hover_ignore_button(self) -> None:
        self.assertIn("ddl-summary-ignore", self.affairs)
        self.assertIn('data-ddl-ignore="${esc(d.id)}"', self.affairs)
        summary_block = self.affairs.split("<summary>", 1)[1].split(
            "</summary>", 1)[0]
        self.assertIn("ddl-summary-ignore", summary_block)
        self.assertIn("ev.preventDefault(); ev.stopPropagation();", self.affairs)
        self.assertIn('action("ddl.update", {id: ddlId, status: "ignored"})',
                      self.affairs)
        self.assertIn(".ddl-summary-ignore", self.layout_css)
        self.assertIn(".ddl-card>summary:hover .ddl-summary-ignore",
                      self.layout_css)

    def test_today_exam_buttons_are_chinese(self) -> None:
        self.assertNotIn('return "Recall"', self.today)
        self.assertNotIn('return "Mock"', self.today)
        self.assertIn('if(type === "recall") return "复习";', self.today)
        self.assertIn('if(type === "mock") return "模考";', self.today)
        if not NODE:
            return
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('const examActionLabel = (link, type)=>{');
const end = src.indexOf('\n  };', start) + 4;
if (start < 0 || end < 4) throw new Error('missing examActionLabel');
const examActionLabel = new Function(src.slice(start, end) + '; return examActionLabel;')();
process.stdout.write(JSON.stringify([
  examActionLabel({label: 'Recall'}, 'recall'),
  examActionLabel({label: 'Mock'}, 'mock'),
  examActionLabel({label: '自定义'}, 'mock'),
  examActionLabel({label: '冲刺 PDF'}, 'pdf'),
]));
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "today_labels.js"
            path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(path), str(APP / "today.js")],
                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(json.loads(cp.stdout),
                         ["复习", "模考", "模考", "速查 PDF"])

    def test_sidebar_groups_static_and_helpers(self) -> None:
        for token in (
            'data-nav-group="daily"', 'data-nav-group-title="daily"', "日常",
            'data-nav-group="study"', 'data-nav-group-title="study"', "学习",
            'data-nav-group="ext"', 'data-nav-group-title="ext"',
            "兴趣 / 扩展",
        ):
            self.assertIn(token, self.page, token)
        for token in (
            ".sidebar .nav-group-title", ".sidebar .nav-group[hidden]",
            ".topbar .tabs .nav-group{display:contents}",
            ".topbar .tabs .nav-group-title{display:none!important}",
        ):
            self.assertIn(token, self.base_css, token)
        self.assertIn("function renderNavGroups()", self.core)
        self.assertIn("renderNavGroups();", self.core)
        self.assertIn("navGroupElement(tab.id)", self.core)
        if not NODE:
            return
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('const NAV_GROUPS = [');
const end = src.indexOf('function ensureNavGroups(){', start);
if (start < 0 || end < 0) throw new Error('missing nav groups block');
const navGroupOf = new Function(src.slice(start, end) + '; return navGroupOf;')();
const groupStart = src.indexOf('function renderNavGroups(){');
const groupEnd = src.indexOf('const NAV_PRIORITY =', groupStart);
if (groupStart < 0 || groupEnd < 0) throw new Error('missing renderNavGroups');
let groups = [];
const $ = sel => sel === '#tabs' ? {
  querySelectorAll: () => groups
} : null;
const renderNavGroups = new Function('$', src.slice(groupStart, groupEnd)
  + '; return renderNavGroups;')($);
groups = [
  {hidden: null, querySelector: () => ({})},
  {hidden: null, querySelector: () => null},
];
renderNavGroups();
process.stdout.write(JSON.stringify({
  mapping: ['today', 'affairs', 'info_feed', 'clips', 'spaces',
            'notes', 'recall', 'exam', 'board', 'snooker', 'habits',
            'custom_plugin'].map(id => navGroupOf(id)),
  hidden: groups.map(g => g.hidden),
}));
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nav_groups.js"
            path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(path), str(APP / "core.js")],
                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        self.assertEqual(data["mapping"], [
            "daily", "daily", "daily", "daily",
            "study", "study", "study", "study", "study",
            "ext", "ext", "ext",
        ])
        self.assertEqual(data["hidden"], [False, True])

    def test_sync_badge_rules_with_node(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('function _syncCount(');
const end = src.indexOf('function renderAffairsSideCards(', start);
if (start < 0 || end < 0) throw new Error('missing sync badge helpers');
const badge = (cls, text) => cls + ':' + text;
const api = new Function('badge', src.slice(start, end)
  + '; return {syncEntryBadge};')(badge);
const cases = [
  {source: '校内邮箱轮询', summary: '未读 5 封（本轮新处理 0），高优 0', items_found: 5},
  {source: '校内邮箱轮询', summary: '未读 5 封（本轮新处理 2），高优 0', items_found: 2},
  {source: '校内邮箱轮询', summary: '未读 5 封，高优 0', items_found: 5},
  {source: '校内邮箱轮询', new_items: 0, unread: 4, items_found: 4},
  {source: '校内邮箱轮询', new_items: 3, unread: 4, items_found: 3},
  {source: '校内邮箱轮询', new_items: 0, unread: 0, items_found: 0},
  {source: '教学网巡检', items_found: 2, summary: '新增作业 2'},
];
process.stdout.write(JSON.stringify(cases.map(api.syncEntryBadge)));
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sync_badge.js"
            path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(path), str(APP / "affairs.js")],
                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(json.loads(cp.stdout), [
            "slate:未读 5", "blue:新增 2", "slate:未读 5",
            "slate:未读 4", "blue:新增 3", "slate:未读 0",
            "blue:新增 2",
        ])

    def test_side_cards_render_status_without_event_list(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('function _syncCount(');
const end = src.indexOf('\nasync function loadAffairs(){', start);
if (start < 0 || end < 0) throw new Error('missing side cards renderer');
const esc = s => String(s == null ? '' : s);
const badge = (cls, text) => `<span class="badge ${cls}">${text}</span>`;
const whenHtml = v => `<span class="meta">${v || ''}</span>`;
const refs = {
  '#monitor-sync-entries': {innerHTML: ''},
  '#monitor-watch': {innerHTML: ''},
  '#brief-body': {innerHTML: ''},
  '#affairs-status-summary': {textContent: ''},
};
const $ = sel => refs[sel] || null;
const fn = new Function('$', 'esc', 'badge', 'whenHtml',
  src.slice(start, end) + '; return renderAffairsSideCards;')($, esc, badge, whenHtml);
fn({
  sync: {entries: [
    {source: '校内邮箱轮询', status: 'ok', last_run_at: '2027-01-02 10:00',
     items_found: 5, summary: '未读 5 封（本轮新处理 0）', highlights: ['示例']}
  ], watch: {enabled: true, targets: 2, recent_events: 1}},
  brief: {exists: false, hint: '暂无简报'},
  notify_detail: {counts: {total: 1, queued: 1, sent: 0, dropped: 0}, items: []},
  watch: {enabled: true, targets: ['示例规则']},
  events: [{event_id: 'e1', title: '不应出现的事件'}],
});
process.stdout.write(JSON.stringify({
  entries: refs['#monitor-sync-entries'].innerHTML,
  watch: refs['#monitor-watch'].innerHTML,
  brief: refs['#brief-body'].innerHTML,
  summary: refs['#affairs-status-summary'].textContent,
}));
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "side_cards.js"
            path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(path), str(APP / "affairs.js")],
                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        self.assertIn("未读 5", data["entries"])
        self.assertNotIn("新增 5", data["entries"])
        self.assertNotIn("不应出现的事件", data["entries"])
        self.assertIn("网页监控已启用", data["watch"])
        self.assertIn("今日简报与监控规则", data["brief"])
        self.assertIn("外部同步 1 项", data["summary"])
        self.assertIn("晨报 未生成", data["summary"])
        self.assertIn("待发 1", data["summary"])

    def test_sync_summary_normalizes_new_and_unread_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wb = copy_demo(Path(tmp))
            workspace = Workspace.open(wb)
            state_dir = wb / "state"
            state_dir.mkdir(exist_ok=True)
            (state_dir / "sync_status.json").write_text(json.dumps({
                "schema_version": "1.0",
                "sources": [{
                    "source": "校内邮箱轮询", "status": "ok",
                    "items_found": 2, "new_items": 2, "unread": 5,
                    "summary": "未读 5 封（本轮新处理 2）",
                }],
            }, ensure_ascii=False), encoding="utf-8")
            sync = affairs_tools.sync_summary(workspace)
            entry = sync["entries"][0]
            self.assertEqual(entry["items_found"], 2)
            self.assertEqual(entry["new_items"], 2)
            self.assertEqual(entry["unread"], 5)


if __name__ == "__main__":
    unittest.main()
