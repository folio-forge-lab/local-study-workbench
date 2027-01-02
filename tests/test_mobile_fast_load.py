# -*- coding: utf-8 -*-
"""移动端首屏：SWR 快照、/api/today 水合、纯 CSS 移动首帧与并行刷新接线。"""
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

from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()

NODE = shutil.which("node")


class FastLoadWiringTests(unittest.TestCase):
    def _slice(self, start_marker: str, end_marker: str) -> str:
        start = PAGE.index(start_marker)
        end = PAGE.index(end_marker, start)
        return PAGE[start:end]

    def test_cache_and_refresh_wiring_in_page(self) -> None:
        for marker in (
                "folioforge_home_snapshot_v1", "readHomeSnapshot",
                "writeHomeSnapshot", "hydrateHomeFromCache",
                "refreshHomeFastData", "refreshTodayCore", "fetchTodayBundle",
                "/api/today", "Promise.allSettled", "home_snapshot"):
            self.assertIn(marker, PAGE)
        load_today = self._slice("async function loadToday(){",
                                 "/* ---------- 空间与资料 ---------- */")
        self.assertLess(load_today.index("hydrateHomeFromCache()"),
                        load_today.index("await Promise.allSettled"),
                        "loadToday must render cached snapshot before awaiting network")
        self.assertIn("fetchTodayBundle()", load_today)
        self.assertIn("applyTodayBundle(", load_today)
        fast = self._slice("async function refreshHomeFastData(",
                           "async function openHealthDrawer(){")
        for endpoint in ("checkService()", "refreshInfoFeedUnread(reason)",
                         "loadDaemonHeartbeats()", "loadWeaknessSummary()",
                         "refreshTodayCore()"):
            self.assertIn(endpoint, fast)
        self.assertIn("Promise.allSettled(tasks)", fast)
        foreground = self._slice("function runForegroundInstantSync(",
                                 "function installForegroundInstantSync(")
        self.assertIn("hydrateHomeFromCache()", foreground)
        self.assertIn("refreshTodayCore()", foreground)
        self.assertIn("Promise.allSettled(tasks)", foreground)
        for marker in ("/api/health", "/api/info_feed?summary=1",
                       "/api/daemons/heartbeats", "/api/study/weakness_summary",
                       "/api/today"):
            self.assertIn(marker, PAGE)
        # 同步首帧水合在 DOMContentLoaded 与任何 await 之前顶层执行
        top_hydrate = PAGE.index("/* 同步首帧水合")
        dom_ready = PAGE.index('document.addEventListener("DOMContentLoaded"')
        self.assertLess(top_hydrate, dom_ready)
        cold = self._slice('document.addEventListener("DOMContentLoaded"',
                           '$("#plugin-center").onclick')
        self.assertIn("hydrateHomeFromCache()", cold)
        self.assertIn('refreshHomeFastData("cold_start")', cold)
        self.assertIn("Promise.allSettled([coldFast, loadHealth()])", cold)
        install = self._slice("function installForegroundInstantSync(",
                              "async function checkService(){")
        self.assertIn("hydrateHomeFromCache()", install)
        daemon = self._slice("async function loadDaemonHeartbeats(){",
                             "document.addEventListener(\"click\"")
        self.assertIn("writeHomeSnapshot({daemons: DAEMON_HEARTBEATS})", daemon)
        weakness = self._slice("async function loadWeaknessSummary(){",
                               "const HOME_SNAPSHOT_KEY")
        self.assertIn("writeHomeSnapshot({weakness: WEAKNESS_SUMMARY})", weakness)
        timetable = self._slice("async function loadTimetable(){",
                                "function openTimetableEditor")
        self.assertIn("writeHomeSnapshot({timetable: state.TIMETABLE})", timetable)

    def test_pure_css_mobile_first_frame_layout(self) -> None:
        start = PAGE.index("@media(max-width:768px)")
        end = PAGE.index("/* ---------- 多端", start) if "/* ---------- 多端" in PAGE[start:] else start + 4000
        block = PAGE[start:end]
        self.assertIn(".topbar .tabs{display:none!important}", block)
        self.assertIn(".mobile-nav{display:flex", block)
        self.assertIn("grid-template-columns:minmax(0,1fr)!important", block)
        self.assertIn(".top-actions>#pairing-toggle{display:inline-flex", block)
        self.assertIn(".top-actions>.mobile-more-btn", block)

    def test_weakness_empty_state_not_duplicated(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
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
    setAttribute(k, v){this.attrs[k] = v;}}
};
const $ = sel => elements[sel] || null;
function writeHomeSnapshot(){}
const api = async () => ({ok: true, available: false, source: 'empty',
  message: '暂无模考或错题薄弱点数据', subjects: [],
  summary: {subjects: 0, weak_points: 0}});
eval(src.slice(start, end));
(async () => {
  await loadWeaknessSummary();
  renderWeaknessCard();
  const body = elements['#weakness-body'].innerHTML;
  const sub = elements['#weakness-sub'].textContent;
  const phrase = '暂无模考或错题薄弱点数据';
  const count = (body + sub).split(phrase).length - 1;
  const initial = {
    display: elements['#weakness-body'].style.display,
    toggleText: elements['#weakness-toggle'].textContent,
    aria: elements['#weakness-toggle'].attrs['aria-expanded'],
    clickable: typeof elements['#weakness-toggle'].onclick === 'function'
  };
  elements['#weakness-toggle'].onclick();
  const expanded = {
    display: elements['#weakness-body'].style.display,
    toggleText: elements['#weakness-toggle'].textContent,
    aria: elements['#weakness-toggle'].attrs['aria-expanded'],
    body: elements['#weakness-body'].innerHTML
  };
  elements['#weakness-toggle'].onclick();
  const collapsed = {
    display: elements['#weakness-body'].style.display,
    toggleText: elements['#weakness-toggle'].textContent,
    aria: elements['#weakness-toggle'].attrs['aria-expanded']
  };
  process.stdout.write(JSON.stringify({
    body, sub, count, initial, expanded, collapsed
  }));
})().catch(err => { console.error(err); process.exit(1); });
"""
        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / "page_source.js"
            js_path.write_text(PAGE, encoding="utf-8")
            harness_path = Path(tmp) / "check_weakness.js"
            harness_path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(harness_path), str(js_path)],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        result = json.loads(cp.stdout)
        self.assertEqual(result["count"], 1, result)
        self.assertIn("暂无模考或错题薄弱点数据", result["body"])
        self.assertNotIn("暂无模考或错题薄弱点数据", result["sub"])
        self.assertEqual(result["initial"], {
            "display": "none", "toggleText": "展开",
            "aria": "false", "clickable": True,
        })
        self.assertEqual(result["expanded"]["display"], "")
        self.assertEqual(result["expanded"]["toggleText"], "收起")
        self.assertEqual(result["expanded"]["aria"], "true")
        self.assertIn("暂无模考或错题薄弱点数据", result["expanded"]["body"])
        self.assertEqual(result["collapsed"], {
            "display": "none", "toggleText": "展开", "aria": "false",
        })

    def test_swr_cache_hydrates_today_timetable_sync_and_refreshes_parallel(self) -> None:
        if not NODE:
            self.skipTest("node 不可用")
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('const HOME_SNAPSHOT_KEY =');
const end = src.indexOf('async function openHealthDrawer(){', start);
if (start < 0 || end < 0) throw new Error('cache block missing');
let DAEMON_HEARTBEATS = null;
let WEAKNESS_SUMMARY = null;
const rendered = [];
const renderOnboarding = () => rendered.push('onboarding');
const renderOverviewKpis = () => rendered.push('kpis');
const renderSprintCard = () => rendered.push('sprint');
const renderExamCard = () => rendered.push('exam');
const renderTodayDdls = () => rendered.push('ddls');
const renderTodayTimetable = () => rendered.push('timetable');
const renderTimetableBody = () => rendered.push('timetableBody');
const renderDaemonHeartbeatCards = () => rendered.push('heartbeats');
const renderWeaknessCard = () => rendered.push('weakness');
const setTabBadge = (id, count) => rendered.push('badge:' + id + ':' + count);
let checkCalls = 0;
const checkService = () => { checkCalls += 1; return Promise.resolve({ok: true}); };
const infoCalls = [];
const refreshInfoFeedUnread = (reason) => { infoCalls.push(reason); return Promise.resolve({}); };
const state = {
  LAST_OVERVIEW: null,
  LAST_AFFAIRS: null,
  HEALTH: null,
  TIMETABLE: null,
  loaders: {
    renderOverviewKpis, renderSprintCard, renderExamCard, renderTodayDdls,
    renderTodayTimetable, renderTimetableBody,
    checkService, refreshInfoFeedUnread,
  },
};
const events = [];
const document = { dispatchEvent: ev => events.push(ev) };
const CustomEvent = function(name, init){ this.type = name; this.detail = init && init.detail; };
const localStorage = {
  _data: {
    folioforge_home_snapshot_v1: JSON.stringify({
      today: {
        overview: {spaces: [{name: '示例空间'}], totals: {red: 1},
          ddls: {pending: 2}, exams: [{name: '示例考试', days_left: 5}]},
        affairs: {pending_ddls: [{title: '示例待办', due: '2026-12-17 10:00'}]},
        timetable: {entries: [{id: 't1', title: '示例课程'}],
          today: {date: '2026-12-16', items: [{entry: {title: '示例课程'}}]}}
      },
      info_feed: {counts: {unread: 4}, unread_items: []},
      daemons: {available: true, daemons: []},
      weakness: {available: false, subjects: [], message: '暂无模考或错题薄弱点数据'},
      health: {status: 'healthy', healthy: 2, total: 2}
    })
  },
  getItem(k){ return Object.prototype.hasOwnProperty.call(this._data, k) ? this._data[k] : null; },
  setItem(k, v){ this._data[k] = String(v); }
};
const daemonCalls = [];
const loadDaemonHeartbeats = () => { daemonCalls.push(1); return Promise.resolve({}); };
const weakCalls = [];
const loadWeaknessSummary = () => { weakCalls.push(1); return Promise.resolve({}); };
const apiCalls = [];
const api = async (path) => {
  apiCalls.push(path);
  if (path === '/api/today') return {
    ok: true,
    overview: {spaces: [{name: '新空间'}], totals: {}},
    affairs: {pending_ddls: [{title: '刷新待办'}]},
    timetable: {entries: [{id: 't2', title: '刷新课程'}],
      today: {date: '2026-12-16', items: []}}
  };
  throw new Error('unexpected api ' + path);
};
eval(src.slice(start, end));
const hydrated = hydrateHomeFromCache();
const before = rendered.slice();
const snapshotBefore = {
  overview: state.LAST_OVERVIEW && state.LAST_OVERVIEW.spaces && state.LAST_OVERVIEW.spaces[0].name,
  affairs: state.LAST_AFFAIRS && state.LAST_AFFAIRS.pending_ddls.length,
  timetable: state.TIMETABLE && state.TIMETABLE.entries && state.TIMETABLE.entries[0].id,
  daemon: DAEMON_HEARTBEATS && DAEMON_HEARTBEATS.available,
  weakness: WEAKNESS_SUMMARY && WEAKNESS_SUMMARY.available,
  health: state.HEALTH && state.HEALTH.status,
  events: events.map(ev => ev.type + ':' + (ev.detail && ev.detail.reason)),
  callsDuringHydrate: apiCalls.length
};
writeHomeSnapshot({weakness: {available: true, subjects: []}});
const savedBeforeRefresh = JSON.parse(localStorage._data['folioforge_home_snapshot_v1']);
(async () => {
  const settled = await refreshHomeFastData('probe');
  const afterSaved = JSON.parse(localStorage._data['folioforge_home_snapshot_v1']);
  process.stdout.write(JSON.stringify({
    hydrated, before, snapshotBefore, savedWeakness: savedBeforeRefresh.weakness.available,
    savedToday: Boolean(savedBeforeRefresh.today),
    savedOverview: Boolean(savedBeforeRefresh.overview),
    afterOverview: state.LAST_OVERVIEW && state.LAST_OVERVIEW.spaces && state.LAST_OVERVIEW.spaces[0].name,
    afterTimetable: state.TIMETABLE && state.TIMETABLE.entries && state.TIMETABLE.entries[0].id,
    afterTodaySnapshot: Boolean(afterSaved.today && afterSaved.overview && afterSaved.timetable),
    checkCalls, infoCalls, daemonCalls: daemonCalls.length, weakCalls: weakCalls.length,
    apiCalls, settledCount: Array.isArray(settled) ? settled.length : -1
  }));
})().catch(err => { console.error(err); process.exit(1); });
"""
        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / "page_source.js"
            js_path.write_text(PAGE, encoding="utf-8")
            harness_path = Path(tmp) / "check_swr.js"
            harness_path.write_text(harness, encoding="utf-8")
            cp = subprocess.run(
                [NODE, str(harness_path), str(js_path)],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        result = json.loads(cp.stdout)
        self.assertTrue(result["hydrated"])
        self.assertEqual(result["snapshotBefore"]["callsDuringHydrate"], 0,
                         "cache hydration must render synchronously before any network call")
        self.assertEqual(result["snapshotBefore"]["overview"], "示例空间")
        self.assertEqual(result["snapshotBefore"]["affairs"], 1)
        self.assertEqual(result["snapshotBefore"]["timetable"], "t1")
        self.assertTrue(result["snapshotBefore"]["daemon"])
        self.assertFalse(result["snapshotBefore"]["weakness"])
        self.assertEqual(result["snapshotBefore"]["health"], "healthy")
        self.assertEqual(result["snapshotBefore"]["events"],
                         ["folioforge:info-feed-refresh:cache"])
        for item in ("onboarding", "kpis", "sprint", "exam", "ddls",
                     "timetable", "timetableBody",
                     "heartbeats", "weakness",
                     "badge:info_feed:4"):
            self.assertIn(item, result["before"])
        self.assertNotIn("health", result["before"])
        self.assertTrue(result["savedWeakness"])
        self.assertTrue(result["savedToday"])
        self.assertFalse(result["savedOverview"])
        self.assertEqual(result["checkCalls"], 1)
        self.assertEqual(result["infoCalls"], ["probe"])
        self.assertEqual(result["daemonCalls"], 1)
        self.assertEqual(result["weakCalls"], 1)
        self.assertEqual(result["apiCalls"], ["/api/today"])
        self.assertEqual(result["settledCount"], 5)
        self.assertEqual(result["afterOverview"], "新空间")
        self.assertEqual(result["afterTimetable"], "t2")
        self.assertTrue(result["afterTodaySnapshot"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
