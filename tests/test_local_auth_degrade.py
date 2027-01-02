# -*- coding: utf-8 -*-
"""本机回环 Web Token 自动引导与 401 快照降级保留测试。"""
from __future__ import annotations

import http.client
import json
import re
import shutil
import subprocess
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

from _demo_support import copy_demo  # noqa: E402
from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))
REMOTE = "203.0.113.40"
NODE = shutil.which("node")
BIND = "/api/auth/local_bootstrap"
TOKEN = "fixture-" + "local-boot-token"


class LocalBootstrapServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wb = copy_demo(Path(self._tmp.name))
        self.server = create_web_server(
            self.wb, host="localhost", port=0, require_token=True)
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]
        self.base = f"http://{LOOPBACK}:{self.port}"

    def _call(self, path: str, *, method: str = "GET",
              headers: dict | None = None):
        request = urllib.request.Request(
            self.base + path, headers=dict(headers or {}), method=method)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                raw = response.read()
                return response.status, response.headers, raw
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read()

    def _json(self, path: str, **kwargs):
        status, headers, raw = self._call(path, **kwargs)
        payload = json.loads(raw.decode("utf-8")) if raw else None
        return status, headers, payload

    def test_loopback_bootstrap_returns_current_token_and_cookie(self) -> None:
        token = self.server.token
        self.assertTrue(token)
        status, headers, payload = self._json(BIND)
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["local"])
        self.assertTrue(payload["require_token"])
        self.assertEqual(payload["token"], token)
        self.assertEqual(payload["token_source"], "file")
        cookie = headers.get("Set-Cookie", "")
        self.assertIn("folioforge_token=" + token, cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertIn("no-store", headers.get("Cache-Control", ""))
        # POST 同样可用
        status, headers, payload = self._json(BIND, method="POST")
        self.assertEqual(status, 200)
        self.assertEqual(payload["token"], token)
        self.assertIn("folioforge_token=" + token,
                      headers.get("Set-Cookie", ""))
        # Token 文件被热轮换后，引导接口立即返回新的有效 Token
        (self.wb / "state" / "web_token.txt").write_text(
            TOKEN + "\n", encoding="utf-8")
        status, headers, payload = self._json(BIND)
        self.assertEqual(status, 200)
        self.assertEqual(payload["token"], TOKEN)
        self.assertEqual(self.server.token, TOKEN)
        self.assertIn("folioforge_token=" + TOKEN,
                      headers.get("Set-Cookie", ""))
        self.assertNotIn(token, json.dumps(payload, ensure_ascii=False))

    def test_non_local_and_cross_origin_bootstrap_rejected(self) -> None:
        status, headers, payload = self._json(
            BIND, headers={"X-Forwarded-For": REMOTE})
        self.assertEqual(status, 403)
        self.assertEqual(payload["error"]["code"], "local_only")
        self.assertNotIn("token", payload)
        self.assertNotIn("Set-Cookie", headers)

        status, _headers, payload = self._json(
            BIND, headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertNotIn("token", payload)

        status, _headers, payload = self._json(
            BIND, headers={"Origin": "https://evil.example",
                           "X-Forwarded-For": REMOTE})
        self.assertEqual(status, 403)
        self.assertNotIn("token", payload)

        # Host 头非本机（DNS 重绑定形态）同样拒绝
        conn = http.client.HTTPConnection(LOOPBACK, self.port, timeout=20)
        try:
            conn.request("GET", BIND, headers={"Host": "evil.example"})
            response = conn.getresponse()
            raw = response.read()
            payload = json.loads(raw.decode("utf-8"))
            self.assertEqual(response.status, 403)
            self.assertNotIn("token", payload)
        finally:
            conn.close()

    def test_bootstrap_token_works_for_remote_and_local_apis_stay_open(self) -> None:
        # 本机回环无 Token 仍可直接访问业务接口（桌面端开箱即用）
        status, _headers, payload = self._json("/api/affairs")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        # 外部来源仍受 Token 保护
        status, _headers, payload = self._json(
            "/api/overview", headers={"X-Forwarded-For": REMOTE})
        self.assertEqual(status, 401)
        self.assertIn("需要 Web Token", payload["error"]["message"])
        # 引导接口取得的 Token 可作为标准 Bearer 凭据用于外部链路
        token = self._json(BIND)[2]["token"]
        status, _headers, payload = self._json(
            "/api/overview", headers={"X-Forwarded-For": REMOTE,
                                      "Authorization": "Bearer " + token})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])


class LocalAuthPageWiringTests(unittest.TestCase):
    def test_page_contains_bootstrap_and_degrade_markers(self) -> None:
        for marker in (
                "/api/auth/local_bootstrap", "__FOLIO_LOCAL_ORIGIN__",
                "__FOLIO_AUTH_READY__", "__FOLIO_BOOTSTRAP_TOKEN__",
                "localBootstrapToken", "waitLocalAuth", "reconnectAuth",
                "isAuthError", "showAuthHint", "hideAuthHint",
                "data-auth-reconnect", "未鉴权 / 点击自动重连",
                "hasCachedAffairs", "hasCachedDaemonHeartbeats",
                "HEALTH_STATE", "DAEMON_HEARTBEATS_AUTH",
                "未鉴权：请点击卡片右上角"):
            self.assertIn(marker, PAGE, marker)


@unittest.skipUnless(NODE, "node 未安装，跳过真实 JS 语法用例")
class LocalAuthFrontendTests(unittest.TestCase):
    def _run_harness(self, harness: str):
        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / "page_source.js"
            js_path.write_text(PAGE, encoding="utf-8", newline="\n")
            harness_path = Path(tmp) / "harness.js"
            harness_path.write_text(harness, encoding="utf-8", newline="\n")
            cp = subprocess.run(
                [NODE, str(harness_path), str(js_path)],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return json.loads(cp.stdout)

    def test_head_script_auto_bootstraps_on_loopback_only(self) -> None:
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const m = src.match(/<script>\n([\s\S]*?)\n<\/script>/);
if (!m) throw new Error('inline script missing');
const code = m[1];
function makeCtx(href, hostname, fetchImpl){
  const store = {};
  const localStorage = {
    getItem(k){ return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null; },
    setItem(k, v){ store[k] = String(v); }
  };
  const history = { replaceState(){} };
  const win = { location: { href: href, hostname: hostname }, fetch: fetchImpl };
  new Function('window', 'localStorage', 'history', 'URL', code)(
    win, localStorage, history, URL);
  return { win: win, store: store };
}
(async () => {
  const out = {};
  const localCalls = [];
  const ctxLocal = makeCtx('http://localhost:8765/', 'localhost',
    async (url, opts) => {
      localCalls.push({ url: url, opts: opts || {} });
      return { ok: true, json: async () => ({
        ok: true, token: 'fresh-local-token', require_token: true }) };
    });
  out.localToken = await ctxLocal.win.__FOLIO_AUTH_READY__;
  out.localStored = ctxLocal.store.folioforge_token || '';
  out.localFlag = ctxLocal.win.__FOLIO_LOCAL_ORIGIN__ === true;
  out.localBoot = ctxLocal.win.__FOLIO_BOOTSTRAP_TOKEN__ || '';
  out.localCalls = localCalls;

  const tokenCalls = [];
  const ctxToken = makeCtx('http://localhost:8765/?token=url-token',
    'localhost', async (url) => {
      tokenCalls.push(url); return { ok: true, json: async () => ({}) };
    });
  out.tokenResolved = await ctxToken.win.__FOLIO_AUTH_READY__;
  out.tokenStored = ctxToken.store.folioforge_token || '';
  out.tokenCalls = tokenCalls.length;

  const lanCalls = [];
  const ctxLan = makeCtx('http://192.168.1.20:8765/', '192.168.1.20',
    async (url) => {
      lanCalls.push(url); return { ok: true, json: async () => ({}) };
    });
  out.lanResolved = await ctxLan.win.__FOLIO_AUTH_READY__;
  out.lanFlag = ctxLan.win.__FOLIO_LOCAL_ORIGIN__ === true;
  out.lanCalls = lanCalls.length;

  const lo = ['127', '0', '0', '1'].join('.');
  const loopCalls = [];
  const ctxLoop = makeCtx('http://' + lo + ':8765/', lo, async (url) => {
    loopCalls.push(url);
    return { ok: true, json: async () => ({ ok: true, token: 'lo-token' }) };
  });
  out.loopToken = await ctxLoop.win.__FOLIO_AUTH_READY__;
  out.loopCalls = loopCalls.length;
  process.stdout.write(JSON.stringify(out));
})().catch(err => { console.error(err); process.exit(1); });
"""
        result = self._run_harness(harness)
        self.assertEqual(result["localToken"], "fresh-local-token")
        self.assertEqual(result["localStored"], "fresh-local-token")
        self.assertTrue(result["localFlag"])
        self.assertEqual(result["localBoot"], "fresh-local-token")
        self.assertEqual(len(result["localCalls"]), 1)
        call = result["localCalls"][0]
        self.assertEqual(call["url"], BIND)
        self.assertEqual(call["opts"]["credentials"], "same-origin")
        self.assertEqual(call["opts"]["cache"], "no-store")
        self.assertIsNone(result["tokenResolved"])
        self.assertEqual(result["tokenStored"], "url-token")
        self.assertEqual(result["tokenCalls"], 0)
        self.assertIsNone(result["lanResolved"])
        self.assertFalse(result["lanFlag"])
        self.assertEqual(result["lanCalls"], 0)
        self.assertEqual(result["loopToken"], "lo-token")
        self.assertEqual(result["loopCalls"], 1)

    def test_401_preserves_snapshot_and_renders_reconnect_hint(self) -> None:
        harness = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
function slice(a, b){
  const i = src.indexOf(a);
  if(i < 0) throw new Error('missing start ' + a);
  const j = src.indexOf(b, i);
  if(j < 0) throw new Error('missing end ' + b);
  return src.slice(i, j);
}
const code = [
  slice('const HOME_SNAPSHOT_KEY = ', 'async function openHealthDrawer(){'),
  slice('const DAEMON_HEARTBEAT_LABEL_SUFFIXES = [', 'let WEAKNESS_SUMMARY = null;'),
  slice('async function openHealthDrawer(){', 'function bindHealthMonitorDom('),
  slice('async function loadToday(){', '/* ---------- 空间与资料 ---------- */'),
  slice('async function loadAffairs(){', '$("#watch-run").onclick'),
  slice('async function api(path, options){', 'async function action(name,args){'),
  slice('let LAST_BOOTSTRAP_TOKEN = "";', 'async function waitLocalAuth(){'),
  slice('async function localBootstrapToken(){', 'async function api(path, options){'),
].join('\n');

function makeNode(tag){
  const node = {
    tagName: String(tag || 'div').toUpperCase(),
    className: '', children: [], attrs: {}, style: {}, disabled: false,
    textContent: '', _innerHTML: '', parentNode: null,
    classList: {
      _set: new Set(),
      add(...items){ items.forEach(item => this._set.add(item)); },
      remove(...items){ items.forEach(item => this._set.delete(item)); },
      contains(item){ return this._set.has(item); },
      toggle(item, force){
        if(force === undefined){
          if(this._set.has(item)){ this._set.delete(item); return false; }
          this._set.add(item); return true;
        }
        if(force) this._set.add(item); else this._set.delete(item);
        return !!force;
      }
    },
    setAttribute(key, value){ this.attrs[key] = String(value); },
    getAttribute(key){ return this.attrs[key] || ''; },
    appendChild(child){ child.parentNode = this; this.children.push(child); return child; },
    removeChild(child){
      const idx = this.children.indexOf(child);
      if(idx >= 0){ this.children.splice(idx, 1); child.parentNode = null; }
    },
    querySelector(sel){ return matchAll(this, sel)[0] || null; },
    querySelectorAll(sel){ return matchAll(this, sel); },
    closest(sel){
      const want = String(sel || '').replace('.', '');
      let cur = this;
      while(cur){
        if(String(cur.className || '').split(/\s+/).includes(want)) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
  };
  Object.defineProperty(node, 'innerHTML', {
    get(){ return this._innerHTML; },
    set(value){ this._innerHTML = String(value); this.children = []; }
  });
  function matches(node, sel){
    if(sel === '.card-hd') return String(node.className || '').split(/\s+/).includes('card-hd');
    if(sel === '.actions') return String(node.className || '').split(/\s+/).includes('actions');
    if(sel === '.card') return String(node.className || '').split(/\s+/).includes('card');
    if(sel === '[data-auth-reconnect]') return Boolean(node.attrs && node.attrs['data-auth-reconnect']);
    if(sel === '[data-daemon-heartbeats]') return Boolean(node.attrs && node.attrs['data-daemon-heartbeats']);
    if(sel === 'button') return node.tagName === 'BUTTON';
    return false;
  }
  function matchAll(root, sel){
    const out = [];
    const walk = n => {
      (n.children || []).forEach(child => {
        if(matches(child, sel)) out.push(child);
        walk(child);
      });
    };
    walk(root);
    return out;
  }
  return node;
}
function makeCard(){
  const card = makeNode('div');
  card.className = 'card dash-card';
  const hd = makeNode('div');
  hd.className = 'card-hd';
  const actions = makeNode('div');
  actions.className = 'actions';
  hd.appendChild(actions);
  card.appendChild(hd);
  return { card: card, hd: hd, actions: actions };
}

let DOM = {};
let DOC_LIST = {};
const document = {
  createElement(tag){ return makeNode(tag); },
  querySelector(sel){ return DOM[sel] || null; },
  querySelectorAll(sel){ return DOC_LIST[sel] || []; },
  addEventListener(){},
};
function $(sel){ return DOM[sel] || null; }
const localStorage = {
  _data: {},
  getItem(k){ return Object.prototype.hasOwnProperty.call(this._data, k) ? this._data[k] : null; },
  setItem(k, v){ this._data[k] = String(v); },
  removeItem(k){ delete this._data[k]; },
};
const window = {};
const toastCalls = [];
function toast(text){ toastCalls.push(String(text)); }
const DRAWER_CALLS = [];
function openDrawer(title, html){ DRAWER_CALLS.push({title: String(title), html: String(html)}); }
function esc(value){
  return String(value == null ? '' : value).replace(/[&<>"']/g,
    ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
}
function badge(cls, text){ return '<span class="badge ' + cls + '">' + esc(text) + '</span>'; }
function fmtWhen(value){ return String(value || ''); }
let WEAKNESS_SUMMARY = null;
function renderTodayDdls(affairs){
  const box = DOM['#today-ddls'];
  if(!box) return;
  const affairsObj = affairs || {};
  const rows = affairsObj.pending_ddls || [];
  box.innerHTML = rows.map(row => '<div class="ddl-line">' + esc(row.title) + '</div>').join('');
}
function renderOnboarding(){}
function renderOverviewKpis(){}
function renderSprintCard(){}
function renderExamCard(){}
function renderTodayTimetable(){}
function renderTimetableBody(){}
function renderWeaknessCard(){}
function loadTimetable(){}
function applyAffairsChrome(){}
function renderAffairsList(){}
function renderAffairsSideCards(){}
function renderAffairsShortcuts(){}
function mountAffairsCalendar(){}
function setTabBadge(){}
function applyInfoFeedSummary(){}
function checkService(){ return Promise.resolve(null); }
function refreshInfoFeedUnread(){ return Promise.resolve(null); }
function loadWeaknessSummary(){ return Promise.resolve(null); }
const state = {
  LAST_OVERVIEW: null, LAST_AFFAIRS: null, TIMETABLE: null,
  HEALTH: null, HEALTH_STATE: 'loading', AFFAIRS_DATA: null,
  BRIDGE: null, AFFAIRS_VIEW: 'list', CALENDAR_MOUNT_OPTIONS: null,
  loaders: {
    renderOverviewKpis, renderSprintCard, renderExamCard, renderTodayDdls,
    renderTodayTimetable, renderTimetableBody,
    mountAffairsCalendar, loadTimetable, checkService, refreshInfoFeedUnread,
  },
};
function authResponse(){
  return { ok: false, status: 401,
    json: async () => ({ ok: false, error: {
      code: 'unauthorized',
      message: '需要 Web Token（?token= 或 Authorization: Bearer）' } }) };
}
let MOCK_FETCH = async () => authResponse();
function bridgeFetch(path, options){ return MOCK_FETCH(path, options); }
function deviceBridgeEnabled(){ return false; }
function semesterized(path){ return path; }
function READ_ONLY(){ return false; }
const FETCH_CALLS = [];
const fetch = async (url, opts) => {
  FETCH_CALLS.push({ url: url, opts: opts || {} });
  return { ok: true, json: async () => ({ ok: true, token: 'fresh-token' }) };
};
let __inspect = null;
eval(code + '\n;__inspect = function(){ return { DAEMON_HEARTBEATS: DAEMON_HEARTBEATS, DAEMON_HEARTBEATS_AUTH: DAEMON_HEARTBEATS_AUTH }; };');

function snapshot(extra){
  const base = {
    today: {
      overview: { semester: { id: '2026-fall', display_name: 'Demo Fall', teaching_week: 3 } },
      affairs: {
        pending_ddls: [{ id: 1, title: '快照待办', due: '2026-12-16 23:59', start_at: '' }],
        ddls: { overdue: [], within_24h: [], within_7d: [], later: [] }
      },
      timetable: { entries: [], today: {} }
    },
    health: { healthy: 2, total: 2, status: 'healthy', label: '系统' },
    daemons: { available: true, source: 'file',
      daemons: [{ id: 'Demo_Task_Morning_Brief', status: 'healthy', summary: 'ok' }],
      expected: ['Demo_Task_Morning_Brief'],
      summary: { total: 1, healthy: 1, stale: 0, error: 0 } }
  };
  return Object.assign(base, extra || {});
}
function reset(snap){
  DOM = {}; DOC_LIST = {};
  localStorage._data = {};
  toastCalls.length = 0;
  DRAWER_CALLS.length = 0;
  FETCH_CALLS.length = 0;
  state.LAST_OVERVIEW = null; state.LAST_AFFAIRS = null; state.TIMETABLE = null; WEAKNESS_SUMMARY = null;
  state.HEALTH = null; state.HEALTH_STATE = 'loading'; state.AFFAIRS_DATA = null;
  window.__FOLIO_BOOTSTRAP_TOKEN__ = '';
  if(snap !== null && snap !== undefined){
    localStorage._data['folioforge_home_snapshot_v1'] = JSON.stringify(snap);
  }
  MOCK_FETCH = async () => authResponse();
}
function hintTexts(card){ return card.actions.children.map(n => n.textContent); }

(async () => {
  const out = {};

  // api 解析 401 响应时保留 status / code，供降级逻辑识别
  reset(null);
  MOCK_FETCH = async () => authResponse();
  let apiErr = null;
  try { await api('/api/affairs'); } catch(err) { apiErr = err; }
  out.api = {
    status: apiErr && apiErr.status,
    code: apiErr && apiErr.code,
    auth: apiErr ? isAuthError(apiErr) : false
  };

  // 首页 /api/today（及 /api/affairs 回退）401：保留已渲染快照列表，仅加卡片右上角提示
  reset(snapshot());
  const today = makeCard();
  const todayDdls = makeNode('div');
  todayDdls.closest = sel => (sel === '.card' ? today.card : null);
  DOM['#today-ddls'] = todayDdls;
  await loadToday();
  out.today = {
    html: todayDdls.innerHTML,
    hints: hintTexts(today),
    cached: hasCachedAffairs()
  };

  // 无快照时 401：显示友好未鉴权提示而非原始 Token 报错
  reset(null);
  const today2 = makeCard();
  const todayDdls2 = makeNode('div');
  todayDdls2.closest = sel => (sel === '.card' ? today2.card : null);
  DOM['#today-ddls'] = todayDdls2;
  await loadToday();
  out.todayEmpty = { html: todayDdls2.innerHTML, hints: hintTexts(today2) };

  // 事务列表 /api/affairs 401：保留已渲染快照列表
  reset(snapshot());
  const affairs = makeCard();
  const affairsBody = makeNode('div');
  affairsBody.innerHTML = '<div class="card"><div id="ddl-list"><div class="ddl-line">快照待办</div></div></div>';
  affairsBody.querySelector = () => affairs.card;
  DOM['#affairs-body'] = affairsBody;
  state.LAST_AFFAIRS = JSON.parse(localStorage._data['folioforge_home_snapshot_v1']).affairs;
  state.AFFAIRS_DATA = null;
  await loadAffairs();
  out.affairs = { html: affairsBody.innerHTML, hints: hintTexts(affairs) };

  // 健康接口 /api/v1/health 401：保留快照健康值，顶栏状态降级为未鉴权，健康抽屉仍可打开
  function statusClasses(){ return Array.from(DOM['#service-status'].classList._set || []).sort(); }
  reset(snapshot());
  DOM['#service-status'] = makeNode('span');
  DOM['#service-status-text'] = makeNode('span');
  hydrateHomeFromCache();
  await loadHealth();
  await openHealthDrawer();
  out.healthCached = {
    stateValue: state.HEALTH_STATE,
    healthy: state.HEALTH && state.HEALTH.healthy,
    statusText: DOM['#service-status-text'].textContent,
    statusClasses: statusClasses(),
    drawers: DRAWER_CALLS.map(call => ({
      title: call.title, hasHealth: /正常 2\/2/.test(call.html)
    }))
  };

  // 无快照健康值时 401：退出「读取中…」，顶栏显示未鉴权，健康抽屉提示暂不可用
  reset((() => { const s = snapshot(); delete s.health; return s; })());
  DOM['#service-status'] = makeNode('span');
  DOM['#service-status-text'] = makeNode('span');
  hydrateHomeFromCache();
  await loadHealth();
  await openHealthDrawer();
  out.healthEmpty = {
    stateValue: state.HEALTH_STATE,
    hasHealth: Boolean(state.HEALTH),
    statusText: DOM['#service-status-text'].textContent,
    statusClasses: statusClasses(),
    drawers: DRAWER_CALLS.length,
    toast: toastCalls[toastCalls.length - 1] || ''
  };

  // /api/daemons/heartbeats 401：保留快照心跳并显示未鉴权重连提示
  const daemonSnap = {
    available: true, source: 'file',
    daemons: [{ id: 'Demo_Task_Morning_Brief', status: 'healthy', summary: 'ok' }],
    expected: ['Demo_Task_Morning_Brief'],
    summary: { total: 1, healthy: 1, stale: 0, error: 0 }
  };
  reset(snapshot({ daemons: daemonSnap }));
  const heartbeatBox = makeNode('div');
  heartbeatBox.setAttribute('data-daemon-heartbeats', '1');
  DOC_LIST['[data-daemon-heartbeats]'] = [heartbeatBox];
  hydrateHomeFromCache();
  const daemonResult = await loadDaemonHeartbeats();
  const daemonState = __inspect();
  out.daemons = {
    resultSource: daemonResult && daemonResult.source,
    sameRef: daemonResult === daemonState.DAEMON_HEARTBEATS,
    authFlag: daemonState.DAEMON_HEARTBEATS_AUTH,
    rendered: heartbeatBox.innerHTML
  };

  // 重连使用的本机 Token 引导函数
  reset(null);
  FETCH_CALLS.length = 0;
  const bootToken = await localBootstrapToken();
  out.bootstrap = {
    token: bootToken,
    call: FETCH_CALLS[0] || null,
    stored: localStorage._data.folioforge_token || '',
    winToken: window.__FOLIO_BOOTSTRAP_TOKEN__ || ''
  };

  process.stdout.write(JSON.stringify(out));
})().catch(err => { console.error(err); process.exit(1); });
"""
        result = self._run_harness(harness)
        self.assertEqual(result["api"], {"status": 401, "code": "unauthorized",
                                         "auth": True})
        self.assertIn("快照待办", result["today"]["html"])
        self.assertNotIn("需要 Web Token", result["today"]["html"])
        self.assertIn("未鉴权 / 点击自动重连", result["today"]["hints"])
        self.assertTrue(result["today"]["cached"])
        self.assertIn("未鉴权", result["todayEmpty"]["html"])
        self.assertNotIn("需要 Web Token", result["todayEmpty"]["html"])
        self.assertIn("未鉴权 / 点击自动重连",
                      result["todayEmpty"]["hints"])
        self.assertIn("快照待办", result["affairs"]["html"])
        self.assertNotIn("需要 Web Token", result["affairs"]["html"])
        self.assertIn("未鉴权 / 点击自动重连", result["affairs"]["hints"])
        self.assertEqual(result["healthCached"]["stateValue"], "auth")
        self.assertEqual(result["healthCached"]["healthy"], 2)
        self.assertEqual(result["healthCached"]["statusText"], "未鉴权")
        self.assertIn("offline", result["healthCached"]["statusClasses"])
        self.assertIn("auth-required", result["healthCached"]["statusClasses"])
        self.assertEqual(result["healthCached"]["drawers"],
                         [{"title": "系统健康监控", "hasHealth": True}])
        self.assertEqual(result["healthEmpty"]["stateValue"], "auth")
        self.assertFalse(result["healthEmpty"]["hasHealth"])
        self.assertEqual(result["healthEmpty"]["statusText"], "未鉴权")
        self.assertIn("offline", result["healthEmpty"]["statusClasses"])
        self.assertIn("auth-required", result["healthEmpty"]["statusClasses"])
        self.assertEqual(result["healthEmpty"]["drawers"], 0)
        self.assertIn("健康数据暂不可用", result["healthEmpty"]["toast"])
        self.assertEqual(result["daemons"]["resultSource"], "file")
        self.assertTrue(result["daemons"]["sameRef"])
        self.assertTrue(result["daemons"]["authFlag"])
        self.assertIn("未鉴权 / 点击自动重连",
                      result["daemons"]["rendered"])
        self.assertIn("健康 1", result["daemons"]["rendered"])
        self.assertEqual(result["bootstrap"]["token"], "fresh-token",
                         result["bootstrap"])
        self.assertEqual(result["bootstrap"]["call"]["url"], BIND)
        self.assertEqual(result["bootstrap"]["call"]["opts"]["credentials"],
                         "same-origin")
        self.assertEqual(result["bootstrap"]["stored"], "fresh-token")
        self.assertEqual(result["bootstrap"]["winToken"], "fresh-token")


if __name__ == "__main__":
    unittest.main(verbosity=2)
