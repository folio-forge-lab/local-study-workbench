# -*- coding: utf-8 -*-
"""P1 学习模块 5 → 3 收敛：导航兼容路由、复习三子视图、空间去重与笔记速查表。"""
from __future__ import annotations

import json
import re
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

from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()
APP = ROOT / "src" / "web" / "assets" / "app"
STUDY = ROOT / "registry" / "bundles" / "study_pack"
NODE = shutil.which("node")


class StudyConvergenceStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = json.loads(
            (STUDY / "plugin.json").read_text(encoding="utf-8"))
        cls.recall = (STUDY / "web" / "recall.js").read_text(encoding="utf-8")
        cls.exam = (STUDY / "web" / "exam.js").read_text(encoding="utf-8")
        cls.board = (STUDY / "web" / "board.js").read_text(encoding="utf-8")
        cls.notes = (STUDY / "web" / "notes.js").read_text(encoding="utf-8")
        cls.spaces = (APP / "spaces.js").read_text(encoding="utf-8")
        cls.core = (APP / "core.js").read_text(encoding="utf-8")
        cls.nav = (APP / "semesters_nav.js").read_text(encoding="utf-8")
        cls.main = (APP / "main.js").read_text(encoding="utf-8")

    def test_study_nav_only_notes_and_recall(self) -> None:
        self.assertEqual([tab["id"] for tab in self.manifest["nav_tabs"]],
                         ["notes", "recall"])
        self.assertNotIn('"id": "board"', json.dumps(
            self.manifest["nav_tabs"], ensure_ascii=False))
        self.assertNotIn('"id": "exam"', json.dumps(
            self.manifest["nav_tabs"], ensure_ascii=False))
        self.assertIn(
            '{id: "study", label: "学习", tabs: ["spaces", "notes", "recall"]}',
            self.core)
        self.assertIn("canonicalTabId", self.core)
        self.assertIn("resolveTabRoute", self.nav)
        self.assertIn('state.STUDY_VIEW = route.view', self.nav)
        self.assertIn("#recall", self.nav)
        self.assertIn("state.STUDY_VIEW", self.main)
        self.assertIn("takeNotesTarget", self.main)

    def test_recall_page_contains_three_subviews(self) -> None:
        for token in (
            'id="sp-view-switch"', 'data-study-view="practice"',
            'data-study-view="exam"', 'data-study-view="board"',
            "做题与过知识点", "模拟考试", "掌握度看板",
            'data-study-pane="practice"', 'data-study-pane="exam"',
            'data-study-pane="board"', "sp-exam-mount", "sp-board-mount",
            "mountStudySubview", "loadStudySubviewScript",
            "F.openStudySubview", "F.openRecallCourse",
            "setStudyView",
        ):
            self.assertIn(token, self.recall, token)
        self.assertIn("F.mountExam = mountExam", self.exam)
        self.assertIn("F.registerTab(\"exam\", mountExam)", self.exam)
        self.assertIn("F.mountBoard = render", self.board)
        self.assertIn("F.registerTab(\"board\", render)", self.board)
        self.assertIn("/plugin-assets/study_pack/web/", self.recall)
        self.assertIn("F.openExamCourse", self.exam)
        self.assertIn("F.openStudySubview", self.exam)

    def test_spaces_card_removed_duplicate_blocks(self) -> None:
        for gone in ('class="lecture"', "笔记与讲次", "速查表与合订本",
                     "artifact-row", "data-build-sheet", "data-sheet="):
            self.assertNotIn(gone, self.spaces, gone)
        for token in ("data-space-shortcut", "阅读笔记",
                      "查看合订本/速查表", "去复习刷题",
                      "openNotesCourse", "openRecallCourse",
                      "data-open-studio"):
            self.assertIn(token, self.spaces, token)
        for token in ("nt-course-artifacts", "renderCourseArtifacts",
                      "cheatsheet_md", "cheatsheet_pdf",
                      "data-open-artifact", "data-open-pdf",
                      "预览 Markdown", "预览 PDF", "_openNotesCourseImpl"):
            self.assertIn(token, self.notes, token)


class StudyRoutingTests(unittest.TestCase):
    def test_resolve_tab_route_and_switch_tab_alias_with_node(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const core = fs.readFileSync(process.argv[2], 'utf8');
const nav = fs.readFileSync(process.argv[3], 'utf8');
const hStart = core.indexOf('function canonicalTabId(');
const hEnd = core.indexOf('function toast(', hStart);
if (hStart < 0 || hEnd < 0) throw new Error('missing route helpers');
const helpers = new Function(core.slice(hStart, hEnd)
  + '; return {canonicalTabId, resolveTabRoute};')();
const hasTabStart = core.indexOf('function hasTab(');
const hasTabEnd = core.indexOf('function pluginEnabled(', hasTabStart);
const hasTab = new Function('canonicalTabId', 'BASE_TABS', 'state',
  core.slice(hasTabStart, hasTabEnd) + '; return hasTab;')(
  helpers.canonicalTabId, {today: () => {}},
  {PLUGIN_META: {nav_tabs: [{id: 'recall'}]}});
const s = nav.indexOf('function switchTab(');
const e = nav.indexOf('\nasync function loadPluginTab(', s);
if (s < 0 || e < 0) throw new Error('missing switchTab');
const state = {
  STUDY_VIEW: 'practice',
  PLUGIN_META: {nav_tabs: [{id: 'recall', plugin_id: 'study_pack',
    render: 'web/recall.js'}]},
  loaders: {syncMobileNav: () => {}},
};
const loaded = [];
const calls = [];
const switchTab = new Function(
  'state', 'BASE_TABS', 'resolveTabRoute', 'PLUGIN_ROUTE_INFO',
  'closePluginOverlays', '$$', 'scheduleNavOverflow', 'affairsHash',
  'history', 'location', 'loadPluginTab', 'showPluginGuide',
  nav.slice(s, e) + '; return switchTab;'
)(state, {}, helpers.resolveTabRoute,
  {recall: {}, exam: {}, board: {}}, () => {},
  () => [], () => {}, () => '#affairs', {
    replaceState: (_a, _b, url) => { state.lastHash = url; },
  }, {search: ''}, name => loaded.push(name), () => {});
function invoke(name, opts) {
  loaded.length = 0;
  switchTab(name, opts);
  calls.push({name, loaded: loaded.slice(), view: state.STUDY_VIEW,
    hash: state.lastHash});
}
invoke('exam');
invoke('board');
invoke('recall');
invoke('recall', {studyView: 'exam'});
invoke('recall', {keepStudyView: true});
process.stdout.write(JSON.stringify({
  hasTabExam: hasTab('exam'),
  hasTabBoard: hasTab('board'),
  hasTabRecall: hasTab('recall'),
  hasTabNotes: hasTab('notes'),
  routes: {
    exam: helpers.resolveTabRoute('exam', {}),
    board: helpers.resolveTabRoute('board', {}),
    recall: helpers.resolveTabRoute('recall', {}),
    recallKeep: helpers.resolveTabRoute('recall', {keepStudyView: true}),
    recallExam: helpers.resolveTabRoute('recall', {studyView: 'exam'}),
  },
  calls,
}));
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "routing.js"
            path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(path), str(APP / "core.js"),
                 str(APP / "semesters_nav.js")],
                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        self.assertTrue(data["hasTabExam"])
        self.assertTrue(data["hasTabBoard"])
        self.assertTrue(data["hasTabRecall"])
        self.assertFalse(data["hasTabNotes"])
        self.assertEqual(data["routes"], {
            "exam": {"tab": "recall", "view": "exam"},
            "board": {"tab": "recall", "view": "board"},
            "recall": {"tab": "recall", "view": "practice"},
            "recallKeep": {"tab": "recall", "view": ""},
            "recallExam": {"tab": "recall", "view": "exam"},
        })
        calls = {row["name"] + ":" + str(i): row
                 for i, row in enumerate(data["calls"])}
        self.assertEqual(data["calls"][0]["loaded"], ["recall"])
        self.assertEqual(data["calls"][0]["view"], "exam")
        self.assertEqual(data["calls"][0]["hash"], "#recall/exam")
        self.assertEqual(data["calls"][1]["loaded"], ["recall"])
        self.assertEqual(data["calls"][1]["view"], "board")
        self.assertEqual(data["calls"][1]["hash"], "#recall/board")
        self.assertEqual(data["calls"][2]["view"], "practice")
        self.assertEqual(data["calls"][2]["hash"], "#recall")
        self.assertEqual(data["calls"][3]["view"], "exam")
        self.assertEqual(data["calls"][4]["view"], "exam")

    def test_recall_subview_switching_helpers_with_node(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const rStart = src.indexOf('function normalizeStudyView(');
const rEnd = src.indexOf('function skeleton(panel){', rStart);
if (rStart < 0 || rEnd < 0) throw new Error('missing recall view helpers');
global.window = {};
let mounted = [];
let lastHash = '';
const stateObj = {STUDY_VIEW: 'practice'};
const F = {
  studyView: () => stateObj.STUDY_VIEW,
  setStudyIntent: (view, course) => {
    stateObj.STUDY_VIEW = view;
    if (course !== undefined) stateObj.STUDY_COURSE = String(course || '');
  },
  takeStudyCourse: () => '',
  mountExam: (box, opts) => mounted.push(['exam', box.dataset.mount, opts]),
  mountBoard: (box, opts) => mounted.push(['board', box.dataset.mount, opts]),
};
const RT = {renderMath: () => {}};
const document = {
  querySelector: () => ({dataset: {tab: 'recall'}}),
  addEventListener: () => {},
  body: {classList: {contains: () => false}},
  getElementById: () => null,
};
const location = {search: ''};
const history = {replaceState: (_a, _b, url) => { lastHash = url; }};
const body = src.slice(rStart, rEnd);
const helpers = new Function(
  'F', 'RT', 'state', '$', '$$', 'document', 'location', 'history',
  'load', 'renderAll', 'ensureDrillUi', 'loadQueue', 'loadCodingBoard',
  'focusOn', 'modeOf', 'ACTIVE_VIEW', 'RECALL_DATA_LOADED', 'focusCourse',
  body + '; return {normalizeStudyView, setStudyView};'
)(F, RT, stateObj, () => null, () => [], document, location, history,
  () => {}, () => {}, cb => cb(), () => {}, () => {}, () => {},
  () => 'written', 'practice', true, '');
const panel = {
  querySelectorAll: () => [],
  querySelector: sel => {
    if (sel === '#sp-exam-mount') return {dataset: {mount: 'exam'}};
    if (sel === '#sp-board-mount') return {dataset: {mount: 'board'}};
    return null;
  },
};
(async () => {
  await helpers.setStudyView(panel, 'exam', {course: 'calculus-1'});
  await helpers.setStudyView(panel, 'board', {});
  await helpers.setStudyView(panel, 'practice', {course: 'intro-cs'});
  process.stdout.write(JSON.stringify({
    mounted, view: stateObj.STUDY_VIEW, lastHash,
  }));
})();
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "recall_views.js"
            path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(path), str(STUDY / "web" / "recall.js")],
                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        self.assertEqual(data["view"], "practice")
        self.assertEqual(data["lastHash"], "#recall")
        self.assertEqual(data["mounted"], [
            ["exam", "exam", {"course": "calculus-1"}],
            ["board", "board", {}],
        ])


class SpacesAndNotesConvergenceTests(unittest.TestCase):
    def test_spaces_shortcuts_and_no_duplicate_content(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('function renderSpaceBodyHtml(');
const end = src.indexOf('/* ---------- 空间导入', start);
const block = src.slice(start, end);
const state = {ALL_OPEN: true, FILTER: {q: '', category: '', year: '', status: ''}};
const esc = s => String(s == null ? '' : s);
const badge = (c, t) => `<span class="badge ${c}">${t}</span>`;
const spaceCategoryBadge = () => '<span>学习</span>';
const materialMatches = () => true;
const renderMaterial = m => `<div class="material">${m.name}</div>`;
const fn = new Function('state', 'esc', 'badge', 'spaceCategoryBadge',
  'materialMatches', 'renderMaterial', 'CAT_BADGE',
  block + '; return {renderSpace, renderSpaceBodyHtml};')(
    state, esc, badge, spaceCategoryBadge, materialMatches, renderMaterial, {});
const html = fn.renderSpace({
  slug: 'calc', name: '微积分',
  items: [{name: 'exam.pdf', category: '真题', year: '2026'}],
  lectures: [{stem: '01', title: '极限'}, {stem: '02', title: '导数'}],
  artifacts: {
    cheatsheet_md: {exists: true, url: '/api/file?course=calc&md=1'},
    cheatsheet_pdf: {exists: true, url: '/api/file?course=calc&pdf=1'},
  },
  compendium: [{prefix: 'CALC'}],
});
process.stdout.write(html);
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "spaces.js"
            path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(path), str(APP / "spaces.js")],
                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        html = cp.stdout
        for gone in ('class="lecture"', "笔记与讲次", "速查表与合订本",
                     "artifact-row", 'class="compendium"',
                     "data-build-sheet", "data-sheet="):
            self.assertNotIn(gone, html, gone)
        self.assertIn("阅读笔记 (2 讲) →", html)
        self.assertIn("查看合订本/速查表 →", html)
        self.assertIn("去复习刷题 →", html)
        self.assertIn('data-space-shortcut="notes"', html)
        self.assertIn('data-space-shortcut="compendiums"', html)
        self.assertIn('data-space-shortcut="recall"', html)
        self.assertIn('data-open-studio="1"', html)

    def test_notes_compendium_previews_cheatsheet_md_and_pdf(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('function renderCourseArtifacts(');
const end = src.indexOf('function renderCompendiums(', start);
if (start < 0 || end < 0) throw new Error('missing renderCourseArtifacts');
const esc = s => String(s == null ? '' : s);
let opened = [];
const openArtifact = (url, label) => opened.push(['md', url, label]);
const F = {
  openPdf: (url, label) => opened.push(['pdf', url, label]),
  action: async () => ({ok: true}),
  toast: () => {},
};
async function load() {}
const box = {innerHTML: '', querySelectorAll: () => []};
const panel = {querySelector: sel => sel === '#nt-course-artifacts' ? box : null};
const fn = new Function('esc', 'openArtifact', 'F', 'load',
  src.slice(start, end) + '; return renderCourseArtifacts;')(
    esc, openArtifact, F, load);
fn(panel, {
  slug: 'calc', name: '微积分',
  artifacts: {
    cheatsheet_md: {exists: true, url: '/api/file?course=calc&md=1'},
    cheatsheet_pdf: {exists: true, url: '/api/file?course=calc&pdf=1'},
    weak_md: {exists: true, url: '/api/file?course=calc&weak=1'},
    weak_pdf: {exists: false, url: ''},
  },
});
const withArtifacts = box.innerHTML;
const missingBox = {innerHTML: '', querySelectorAll: () => []};
const missingPanel = {querySelector: sel => sel === '#nt-course-artifacts' ? missingBox : null};
fn(missingPanel, {slug: 'calc2', name: '无速查', artifacts: {}});
process.stdout.write(JSON.stringify({
  withArtifacts, missing: missingBox.innerHTML,
}));
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notes_artifacts.js"
            path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(path), str(STUDY / "web" / "notes.js")],
                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        html = data["withArtifacts"]
        self.assertIn("速查表与资料预览", html)
        self.assertIn("预览 Markdown", html)
        self.assertIn("预览 PDF", html)
        self.assertIn("data-open-artifact=", html)
        self.assertIn("data-open-pdf=", html)
        self.assertIn("/api/file?course=calc&md=1", html)
        self.assertIn("/api/file?course=calc&pdf=1", html)
        self.assertIn("更新速查表", html)
        self.assertIn("薄弱点汇编", html)
        self.assertIn("生成速查表", data["missing"])


if __name__ == "__main__":
    unittest.main()
