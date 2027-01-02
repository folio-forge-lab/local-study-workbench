# -*- coding: utf-8 -*-
"""P2 界面减负：概览瘦身、薄弱点默认收起、空间导入折叠条与学期设置收拢。"""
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

from src.web.page import PAGE, combined_page_source  # noqa: E402

APP = ROOT / "src" / "web" / "assets" / "app"
NODE = shutil.which("node")


class P2StaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.combined = combined_page_source()
        cls.today = (APP / "today.js").read_text(encoding="utf-8")
        cls.nav = (APP / "semesters_nav.js").read_text(encoding="utf-8")
        cls.core = (APP / "core.js").read_text(encoding="utf-8")
        cls.spaces = (APP / "spaces.js").read_text(encoding="utf-8")
        cls.affairs = (APP / "affairs.js").read_text(encoding="utf-8")
        cls.home = (APP / "home_snapshot.js").read_text(encoding="utf-8")

    def _slice_page(self, start: str, end: str) -> str:
        i = PAGE.index(start)
        j = PAGE.index(end, i)
        return PAGE[i:j]

    def test_overview_removed_duplicate_blocks_and_health_card(self) -> None:
        today = self._slice_page(
            '<section class="panel active" id="tab-today">',
            '<section class="panel" id="tab-plugin-guide">')
        for gone in ('id="overview-health"', 'id="health-brief-body"',
                     'id="today-spaces"', 'id="today-events"',
                     "后台健康简报", "活跃空间", "监控提醒"):
            self.assertNotIn(gone, today, gone)
        self.assertIn('id="plugin-widgets"', today)
        self.assertIn("renderWidgets", self.today)
        for gone in ("renderHealthBrief", "overview-health",
                     "health-brief-body", "today-spaces", "today-events"):
            self.assertNotIn(gone, self.today, gone)
            self.assertNotIn(gone, self.home, gone)
        self.assertNotIn("overview-health", self.affairs)
        self.assertIn('id="service-status"', PAGE)
        self.assertIn('id="service-status-text"', PAGE)
        self.assertIn("openHealthDrawer", self.home)
        self.assertIn("loadHealth", self.today)

    def test_weakness_card_defaults_collapsed(self) -> None:
        self.assertIn("let WEAKNESS_COLLAPSED = true;", self.home)
        self.assertIn('id="weakness-card"', PAGE)
        toggle_at = PAGE.index('id="weakness-toggle"')
        toggle_block = PAGE[toggle_at:toggle_at + 220]
        self.assertIn('aria-expanded="false"', toggle_block)
        self.assertIn("展开", toggle_block)
        self.assertNotIn('aria-expanded="true"', toggle_block)
        body_tag = re.search(r'<div[^>]*id="weakness-body"[^>]*>', PAGE)
        self.assertIsNotNone(body_tag)
        self.assertIn("display:none", body_tag.group(0))

    def test_overview_sprint_empty_copy_updated(self) -> None:
        self.assertIn("可在「复习 → 掌握度看板」导入或生成后开始冲刺。",
                      self.today)
        self.assertNotIn("可在「看板」导入或生成后开始冲刺", self.today)

    def test_spaces_import_hub_is_collapsed_details(self) -> None:
        spaces = self._slice_page(
            '<section class="panel" id="tab-spaces">',
            '<section class="panel" id="tab-affairs">')
        hub_tag = re.search(r'<details[^>]*id="import-hub"[^>]*>', spaces)
        self.assertIsNotNone(hub_tag, "import-hub 需为 details 折叠容器")
        self.assertNotRegex(hub_tag.group(0), r"\bopen\b")
        self.assertIn('class="card import-hub"', hub_tag.group(0))
        summary_start = spaces.index("<summary>")
        summary_end = spaces.index("</summary>") + len("</summary>")
        summary = spaces[summary_start:summary_end]
        for token in ("导入资料", "拖拽或上传 PDF / Markdown / 音视频到空间",
                      'id="bind-folder-open"', "绑定本地文件夹",
                      'id="upload-files-open"', "选择文件上传"):
            self.assertIn(token, summary, token)
        for ctrl in ('id="import-drop"', 'id="import-file-input"',
                     'id="import-space-select"', 'id="import-drop-browse"',
                     'id="import-status"'):
            self.assertIn(ctrl, spaces, ctrl)
            self.assertGreater(spaces.index(ctrl), summary_end, ctrl)
        self.assertNotIn('data-empty="ddl"', spaces)
        self.assertIn('id="open-studio"', spaces)
        self.assertIn('data-empty="space"', spaces)
        self.assertIn('.import-hub>summary', self.combined)
        self.assertIn('["dragenter", "dragover"].forEach(name=>hub.addEventListener',
                      self.spaces)
        self.assertIn("ev.stopPropagation()", self.spaces)

    def test_semester_config_removed_from_topbar(self) -> None:
        self.assertNotIn('id="semester-config"', PAGE)
        self.assertIn('id="semester-select"', PAGE)
        self.assertIn('id="teaching-week"', PAGE)
        self.assertNotIn('$("#semester-config")', self.nav)
        self.assertIn('<option value="__manage__">管理学期…</option>', self.nav)
        self.assertIn('value === "__manage__"', self.nav)
        self.assertIn('id="settings-semester-open"', self.core)
        self.assertIn("学期设置", self.core)
        self.assertIn(
            "semesterSettingsBtn.onclick = ()=>openSemesterConfig();",
            self.core)


class P2BehaviorTests(unittest.TestCase):
    def _run_node(self, harness: str, source_path: Path) -> dict:
        if not NODE:
            self.skipTest("node 不可用")
        with tempfile.TemporaryDirectory() as tmp:
            harness_path = Path(tmp) / "harness.js"
            harness_path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(harness_path), str(source_path)],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return json.loads(cp.stdout)

    def test_weakness_toggle_expand_and_collapse(self) -> None:
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('let WEAKNESS_SUMMARY = null;');
const end = src.indexOf('const HOME_SNAPSHOT_KEY =', start);
if (start < 0 || end < 0) throw new Error('weakness block missing');
const esc = v => String(v == null ? '' : v).replace(/[&<>"']/g,
  c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtWhen = v => String(v || '').replace('T', ' ').slice(0, 16);
const badge = (cls, text) => `<span class="badge ${cls}">${esc(text)}</span>`;
const elements = {
  '#weakness-body': {style: {}, innerHTML: '', textContent: '',
    querySelectorAll: () => []},
  '#weakness-sub': {textContent: ''},
  '#weakness-toggle': {textContent: '', attrs: {}, onclick: null,
    setAttribute(k, v){ this.attrs[k] = v; }}
};
const $ = sel => elements[sel] || null;
function writeHomeSnapshot(){}
const summary = {
  ok: true, available: true, summary: {subjects: 2, weak_points: 2},
  updated_at: '2026-12-16T12:00:00+08:00',
  subjects: [
    {course_slug: 'fixture-a', course_name: '科目甲', weak_points: [
      {kp: '知识点一', label: '知识点一', wrong_count: 3,
       accuracy_percent: 25, mistake_summary: '注意符号与边界'}]},
    {course_slug: 'fixture-b', course_name: '科目乙', weak_points: [
      {kp: '知识点二', label: '知识点二', wrong_count: 1,
       accuracy_percent: 80, mistake_summary: '核心公式 A+B'}]}
  ]
};
const api = async () => summary;
eval(src.slice(start, end));
(async () => {
  await loadWeaknessSummary();
  const read = () => ({
    display: elements['#weakness-body'].style.display,
    toggleText: elements['#weakness-toggle'].textContent,
    aria: elements['#weakness-toggle'].attrs['aria-expanded'],
    body: elements['#weakness-body'].innerHTML
  });
  const initial = read();
  elements['#weakness-toggle'].onclick();
  const expanded = read();
  elements['#weakness-toggle'].onclick();
  const collapsed = read();
  process.stdout.write(JSON.stringify({initial, expanded, collapsed}));
})().catch(err => { console.error(err); process.exit(1); });
"""
        result = self._run_node(harness, APP / "home_snapshot.js")
        self.assertEqual(result["initial"]["display"], "none")
        self.assertEqual(result["initial"]["toggleText"], "展开")
        self.assertEqual(result["initial"]["aria"], "false")
        self.assertEqual(result["expanded"]["display"], "")
        self.assertEqual(result["expanded"]["toggleText"], "收起")
        self.assertEqual(result["expanded"]["aria"], "true")
        for marker in ("科目甲", "科目乙", "知识点一", "注意符号与边界",
                       "错 3 次", "正确率 25%", "weakness-item"):
            self.assertIn(marker, result["expanded"]["body"], marker)
        self.assertEqual(result["collapsed"]["display"], "none")
        self.assertEqual(result["collapsed"]["toggleText"], "展开")
        self.assertEqual(result["collapsed"]["aria"], "false")

    def test_import_hub_drag_expand_and_quick_buttons(self) -> None:
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('function bindImportHub(){');
const end = src.indexOf('function openBindFolderModal(', start);
if (start < 0 || end < 0) throw new Error('bindImportHub block missing');
function makeEl(extra){
  const handlers = {};
  return Object.assign({
    handlers,
    addEventListener(name, fn){ (handlers[name] = handlers[name] || []).push(fn); },
    classList: {add(){}, remove(){}}
  }, extra || {});
}
const drop = makeEl();
const hub = makeEl({open: false});
const input = makeEl();
const select = makeEl({value: 'space-a'});
const browse = makeEl();
const openBtn = makeEl();
const bindBtn = makeEl();
const map = {
  '#import-drop': drop, '#import-hub': hub, '#import-file-input': input,
  '#import-space-select': select, '#import-drop-browse': browse,
  '#upload-files-open': openBtn, '#bind-folder-open': bindBtn
};
const $ = sel => map[sel] || null;
const calls = {picker: 0, bind: [], uploads: []};
function openUploadPicker(){ calls.picker += 1; }
function openBindFolderModal(slug){ calls.bind.push(slug); }
function uploadFilesToSpace(files, slug){ calls.uploads.push({count: files.length, slug}); }
function toast(){}
const esc = v => String(v == null ? '' : v);
const bindImportHub = new Function('$', 'openUploadPicker', 'openBindFolderModal',
  'uploadFilesToSpace', 'toast', 'esc',
  src.slice(start, end) + '; return bindImportHub;')(
  $, openUploadPicker, openBindFolderModal, uploadFilesToSpace, toast, esc);
bindImportHub();
bindImportHub();
hub.handlers.dragenter[0]({});
const afterDragEnter = hub.open;
hub.open = false;
hub.handlers.dragover[0]({});
const afterDragOver = hub.open;
function click(el){
  const ev = {prevented: false, stopped: false,
    preventDefault(){ this.prevented = true; },
    stopPropagation(){ this.stopped = true; }};
  el.onclick(ev);
  return {prevented: ev.prevented, stopped: ev.stopped};
}
const openEv = click(openBtn);
const bindEv = click(bindBtn);
const fakeFiles = [{name: 'a.md'}, {name: 'b.md'}];
const dropEvent = {preventDefault(){}, stopPropagation(){},
  dataTransfer: {files: fakeFiles}};
drop.handlers.drop.forEach(fn => fn(dropEvent));
process.stdout.write(JSON.stringify({
  afterDragEnter, afterDragOver, openEv, bindEv, calls,
  hubDragHandlers: hub.handlers.dragenter.length,
  hubDragBound: hub._dragBound === true,
  dropDragBound: Boolean(drop.handlers.dragenter && drop.handlers.dragover),
  dropBound: drop._bound === true
}));
"""
        result = self._run_node(harness, APP / "spaces.js")
        self.assertTrue(result["afterDragEnter"])
        self.assertTrue(result["afterDragOver"])
        self.assertEqual(result["hubDragHandlers"], 1)
        self.assertTrue(result["hubDragBound"])
        self.assertEqual(result["openEv"],
                         {"prevented": True, "stopped": True})
        self.assertEqual(result["bindEv"],
                         {"prevented": True, "stopped": True})
        self.assertEqual(result["calls"]["picker"], 1)
        self.assertEqual(result["calls"]["bind"], ["space-a"])
        self.assertEqual(result["calls"]["uploads"],
                         [{"count": 2, "slug": "space-a"}])
        self.assertTrue(result["dropDragBound"])
        self.assertTrue(result["dropBound"])

    def test_semester_manage_option_opens_config_modal(self) -> None:
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
function slice(a, b){
  const i = src.indexOf(a);
  const j = src.indexOf(b, i);
  if (i < 0 || j < 0) throw new Error('missing slice ' + a + ' / ' + b);
  return src.slice(i, j);
}
const code = [
  slice('function currentSemesterEntry(){', 'async function loadSemesters(){'),
  slice('function openSemesterConfig(){', '/* ---------- 事务视图'),
  slice('function bindSemestersNavDom(){', '\nexport {')
].join('\n');
const select = {innerHTML: '', value: '', onchange: null};
const badge = {style: {}, textContent: ''};
const banner = {style: {}, innerHTML: ''};
const tabButtons = [{dataset: {tab: 'today'}, onclick: null}];
const $ = sel => ({'#semester-select': select, '#teaching-week': badge,
  '#readonly-banner': banner}[sel] || null);
const $$ = sel => sel === '#tabs .tab' ? tabButtons : [];
const state = {SEMESTER: {active: 'sem-now', current: 'sem-now', list: [
  {id: 'sem-old', display_name: '旧学期', active: false, teaching_week: null},
  {id: 'sem-now', display_name: '现学期', active: true, teaching_week: 3}
]}};
const esc = v => String(v == null ? '' : v);
function READ_ONLY(){ return state.SEMESTER.current !== state.SEMESTER.active; }
const switched = [];
function switchSemester(id){ switched.push(id); }
const modalTitles = [];
function showModal(title, html){ modalTitles.push({title, html}); }
function closeModal(){}
const api = async () => ({});
function toast(){}
const fns = new Function('state', '$', '$$', 'esc', 'READ_ONLY',
  'switchSemester', 'showModal', 'closeModal', 'api', 'toast',
  code + '; return {applySemesterChrome, bindSemestersNavDom, openSemesterConfig};')(
  state, $, $$, esc, READ_ONLY, switchSemester, showModal, closeModal, api, toast);
fns.applySemesterChrome();
const optionHtml = select.innerHTML;
fns.bindSemestersNavDom();
select.value = '__manage__';
select.onchange({target: select});
const afterManage = {
  value: select.value,
  switched: switched.slice(),
  modalTitles: modalTitles.map(row => row.title),
  modalHasName: /id="sem-name"/.test(modalTitles[0] && modalTitles[0].html || '')
};
select.value = 'sem-old';
select.onchange({target: select});
process.stdout.write(JSON.stringify({
  optionHtml, afterManage, afterSwitch: switched.slice(),
  teachingWeek: badge.textContent, bannerDisplay: banner.style.display,
  tabBound: typeof tabButtons[0].onclick === 'function'
}));
"""
        result = self._run_node(harness, APP / "semesters_nav.js")
        option_html = result["optionHtml"]
        self.assertTrue(
            option_html.endswith('<option value="__manage__">管理学期…</option>'))
        self.assertGreater(option_html.index("__manage__"),
                           option_html.index("sem-now"))
        self.assertEqual(result["afterManage"]["value"], "sem-now")
        self.assertEqual(result["afterManage"]["switched"], [])
        self.assertEqual(result["afterManage"]["modalTitles"], ["学期设置"])
        self.assertTrue(result["afterManage"]["modalHasName"])
        self.assertEqual(result["afterSwitch"], ["sem-old"])
        self.assertEqual(result["teachingWeek"], "第 3 教学周")
        self.assertEqual(result["bannerDisplay"], "none")
        self.assertTrue(result["tabBound"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
