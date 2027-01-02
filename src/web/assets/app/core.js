import { esc, mdInline, mdToHtml, renderMath, decorateTimestamps } from "./rich_text.js";
import {
  showModal, closeModal, openDrawer, closeDrawer, openMaterial, openArtifact,
  openLecture, ensureLecture,
} from "./modal.js";
import {
  DAEMON_HEARTBEAT_LABEL_SUFFIXES, DAEMON_HEARTBEATS, daemonHeartbeatFallback,
  daemonHeartbeatBody, daemonHeartbeatsHtml, loadDaemonHeartbeats,
  weaknessFallback, weaknessCardBody, renderWeaknessCard, loadWeaknessSummary,
  HOME_SNAPSHOT_KEY, readHomeSnapshot, writeHomeSnapshot, isAuthError, ddlTodayCard, affairsCard,
  showAuthHint, hideAuthHint, hasCachedAffairs, hasCachedDaemonHeartbeats, reconnectAuth,
  applyInfoFeedSummary, hydrateHomeFromCache, fetchTodayBundle, applyTodayBundle,
  refreshTodayCore, refreshHomeFastData, openHealthDrawer, loadHealth,
} from "./home_snapshot.js";
import { openGlobalSearch } from "./search_ui.js";
import {
  PLUGIN_ROUTE_INFO,
  applySemesterChrome, loadSemesters, switchSemester, openSemesterConfig,
  loadUiPrefs, getUiPref, saveUiPref,
  readAffairsView, applyAffairsChrome, setAffairsView, affairsHash,
  switchTab,
} from "./semesters_nav.js";

const state = {
  SPACES: [],
  MAT: {spaces: [], status_labels: {}},
  LAST_OVERVIEW: null,
  LAST_AFFAIRS: null,
  FILTER: {q:"", category:"", year:"", status:""},
  ALL_OPEN: false,
  ONBOARDING_BUSY: false,
  ONBOARDING_ACTIVE: false,
  PLUGIN_META: {plugins: [], nav_tabs: [], studio: {}, widgets: []},
  PLUGIN_META_LOADED: false,
  PLUGIN_META_PROMISE: null,
  SEMESTER: {active: "", current: "", list: []},
  HEALTH: null,
  HEALTH_STATE: "loading",
  AI_STATUS: {llm_enabled: false, llm_mode: "", assistant_tools: []},
  DDL_SUBMIT_ENABLED: false,
  PARSE_TIMER: null,
  AFFAIRS_VIEW: "list",
  AFFAIRS_FILTER: {status: "pending", course: "", kind: ""},
  SELECTED_DDL_ID: null,
  AFFAIRS_DATA: null,
  STUDY_VIEW: "practice",
  STUDY_COURSE: "",
  NOTES_TARGET: null,
  CALENDAR_RENDERERS: {},
  CALENDAR_SCRIPT: null,
  CALENDAR_MOUNT_OPTIONS: null,
  TIMETABLE: null,
  CLIENT_ID: "",
  LOCAL_CLIENT: true,
  CURRENT_LAYOUT: "desktop",
  MOBILE_LAYOUT: false,
  TABLET_LAYOUT: false,
  BRIDGE: null,
  UI_PREFS: {affairs_view: "list", cal_compact_hours: false, chat_trace_level: "concise", exam_basket: []},
  UI_PREFS_LOADED: false,
  SELECTED_DDL_IDS: new Set(),
  CHAT_TRACE_LEVEL: "compact",
  CHAT_LATEST_LIST_MSG_ID: "",
  CHAT_SENDING: false,
  loaders: {
    loadToday: async ()=>{},
    loadSpaces: async ()=>{},
    loadAffairs: async ()=>{},
    loadTriage: async ()=>{},
    loadTimetable: async ()=>{},
    renderTodayDdls: ()=>{},
    renderSprintCard: ()=>{},
    renderExamCard: ()=>{},
    renderTodayTimetable: ()=>{},
    renderTimetableBody: ()=>{},
    renderOverviewKpis: ()=>{},
    renderAffairsList: ()=>{},
    mountAffairsCalendar: async ()=>{},
    openDdlQuickAdd: ()=>{},
    openDdlEdit: ()=>{},
    findDdlRecord: ()=>null,
    findMaterial: ()=>null,
    refreshImportSpaceSelect: ()=>{},
    bindImportHub: ()=>{},
    openUploadPicker: ()=>{},
    openBindFolderModal: ()=>{},
    renderAssistantMeta: ()=>{},
    loadChat: async ()=>false,
    resumePendingChatPull: async ()=>false,
    wakeChatPull: ()=>{},
    askAssistant: ()=>{},
    initChatTraceSwitch: ()=>{},
    applyDeviceBridgeState: ()=>{},
    syncMobileNav: ()=>{},
    closeMobilePanels: ()=>{},
    loadTabletWorkspace: async ()=>{},
    checkService: async ()=>null,
    refreshInfoFeedUnread: async ()=>null,
    showSwUpdateBanner: ()=>{},
  },
};

const ASSET_PLACEHOLDER = "__FOLIO_" + "ASSET_V__";
const ASSET_VERSION = String((typeof window !== "undefined" && window.__FOLIO_RUNTIME_ASSET_V__) || ASSET_PLACEHOLDER);
function isDynamicAssetVersion(){
  return Boolean(ASSET_VERSION && ASSET_VERSION !== ASSET_PLACEHOLDER);
}
function pluginAssetVer(fallback){
  return isDynamicAssetVersion() ? ASSET_VERSION : (fallback || "0");
}
const $ = s => document.querySelector(s);
const $$ = s => Array.from(document.querySelectorAll(s));
const LAYOUT_PARAM = (()=>{
  try{
    const value = new URLSearchParams(location.search || "").get("layout") || "";
    return ["mobile", "tablet", "desktop"].includes(value) ? value : "";
  }catch(e){ return ""; }
})();
const MOBILE_MQ = window.matchMedia ? window.matchMedia("(max-width:768px)") : null;
const TABLET_MQ = window.matchMedia
  ? window.matchMedia("(pointer:coarse) and (min-width:769px) and (max-width:1366px)")
  : null;
function detectLayout(){
  if(LAYOUT_PARAM) return LAYOUT_PARAM;
  try{
    if(MOBILE_MQ && MOBILE_MQ.matches) return "mobile";
    if(TABLET_MQ && TABLET_MQ.matches) return "tablet";
  }catch(e){}
  return "desktop";
}
state.CURRENT_LAYOUT = detectLayout();
state.MOBILE_LAYOUT = state.CURRENT_LAYOUT === "mobile";
state.TABLET_LAYOUT = state.CURRENT_LAYOUT === "tablet";
function applyLayoutClass(layout){
  document.body.classList.remove("layout-mobile", "layout-tablet", "layout-desktop");
  document.body.classList.add("layout-" + layout);
  state.CURRENT_LAYOUT = layout;
  state.MOBILE_LAYOUT = layout === "mobile";
  state.TABLET_LAYOUT = layout === "tablet";
}
applyLayoutClass(state.CURRENT_LAYOUT);
state.CLIENT_ID = "";
function ensureClientId(){
  try{
    let value = localStorage.getItem("folioforge_client_id");
    if(!value){
      value = (window.crypto && crypto.randomUUID)
        ? crypto.randomUUID().replace(/-/g, "")
        : ("c" + Date.now().toString(36) + Math.random().toString(36).slice(2, 10));
      localStorage.setItem("folioforge_client_id", value);
    }
    return String(value).replace(/[^A-Za-z0-9_-]/g, "").slice(0, 64);
  }catch(err){ return ""; }
}
state.CLIENT_ID = state.CURRENT_LAYOUT === "desktop" ? "" : ensureClientId();
function isDesktopSidebarActive(){
  return state.CURRENT_LAYOUT === "desktop" && window.innerWidth >= 1024;
}
function syncShellToolSlots(){
  const sidebar = $("#app-sidebar");
  const footer = $("#sidebar-footer");
  const tabs = $("#tabs");
  const topbar = document.querySelector(".topbar");
  const topActions = $("#top-actions") || document.querySelector(".top-actions");
  const pairingBtn = $("#pairing-toggle");
  const pairingSlot = $("#sidebar-pairing-slot");
  const chatBtn = $("#chat-toggle");
  const serviceEl = $("#service-status");
  if(!sidebar || !topbar || !tabs) return;
  const sidebarMode = isDesktopSidebarActive();
  if(sidebarMode){
    if(footer && tabs.parentElement !== sidebar){
      sidebar.insertBefore(tabs, footer);
    }
    if(footer && pairingBtn && pairingBtn.parentElement !== footer){
      if(pairingSlot && pairingSlot.parentElement === footer){
        footer.insertBefore(pairingBtn, pairingSlot.nextSibling);
      }else{
        footer.insertBefore(pairingBtn, $("#plugin-center") || footer.firstChild);
      }
    }
  }else{
    if(tabs.parentElement !== topbar){
      topbar.insertBefore(tabs, topActions || null);
    }
    if(topActions && pairingBtn && pairingBtn.parentElement !== topActions){
      if(serviceEl && serviceEl.parentElement === topActions){
        topActions.insertBefore(pairingBtn, serviceEl.nextSibling);
      }else if(chatBtn && chatBtn.parentElement === topActions){
        topActions.insertBefore(pairingBtn, chatBtn);
      }else{
        topActions.appendChild(pairingBtn);
      }
    }
  }
}
function readThemePref(){
  try{
    const val = localStorage.getItem("folioforge_theme");
    return val === "dark" ? "dark" : "light";
  }catch(err){ return "light"; }
}
function applyTheme(theme){
  const next = theme === "dark" ? "dark" : "light";
  try{ document.documentElement.dataset.theme = next; }catch(err){}
  try{ localStorage.setItem("folioforge_theme", next); }catch(err){}
  try{
    const meta = document.querySelector('meta[name="theme-color"]');
    if(meta) meta.setAttribute("content", next === "dark" ? "#0e0e10" : "#ffffff");
  }catch(err){}
  const btn = $("#theme-toggle");
  if(btn){
    const isDark = next === "dark";
    btn.setAttribute("aria-pressed", isDark ? "true" : "false");
    btn.innerHTML = `${svgIcon(isDark ? "sun" : "moon")}<span id="theme-toggle-label">${isDark ? "浅色模式" : "深色模式"}</span>`;
  }
  return next;
}
function toggleTheme(){
  const cur = (document.documentElement && document.documentElement.dataset.theme) || readThemePref();
  return applyTheme(cur === "dark" ? "light" : "dark");
}
function updateResponsiveLayout(){
  const next = detectLayout();
  if(next !== state.CURRENT_LAYOUT){
    applyLayoutClass(next);
    state.CLIENT_ID = state.CURRENT_LAYOUT === "desktop" ? "" : ensureClientId();
    if(typeof state.loaders.closeMobilePanels === "function") state.loaders.closeMobilePanels();
    if(state.TABLET_LAYOUT && typeof state.loaders.loadTabletWorkspace === "function") state.loaders.loadTabletWorkspace();
  }
  syncShellToolSlots();
  scheduleNavOverflow();
}
function bindLayoutMedia(mq){
  if(!mq) return;
  const handler = ()=>updateResponsiveLayout();
  if(mq.addEventListener) mq.addEventListener("change", handler);
  else if(mq.addListener) mq.addListener(handler);
}
bindLayoutMedia(MOBILE_MQ);
bindLayoutMedia(TABLET_MQ);
window.addEventListener("resize", updateResponsiveLayout);
window.addEventListener("orientationchange", updateResponsiveLayout);
let NAV_OVERFLOW_TIMER = null;
function scheduleNavOverflow(){
  clearTimeout(NAV_OVERFLOW_TIMER);
  NAV_OVERFLOW_TIMER = setTimeout(refreshNavOverflow, 24);
}
function refreshNavOverflow(){
  const nav = $("#tabs");
  const more = $("#nav-more");
  const menu = $("#nav-more-menu");
  const moreBtn = $("#nav-more-btn");
  if(!nav || !more || !menu) return;
  const tabs = Array.from(nav.querySelectorAll(".tab"));
  const sep = nav.querySelector(".tab-sep");
  tabs.forEach(tab=>tab.classList.remove("tab-overflow"));
  if(sep) sep.style.display = "";
  more.classList.remove("show", "open", "active");
  if(menu) menu.innerHTML = "";
  if(moreBtn) moreBtn.setAttribute("aria-expanded", "false");
  if(isDesktopSidebarActive() || state.CURRENT_LAYOUT !== "desktop" || !tabs.length) return;
  const navStyle = window.getComputedStyle(nav);
  const gap = parseFloat(navStyle.columnGap || navStyle.gap || "4") || 4;
  const sepWidth = sep ? (sep.getBoundingClientRect().width || sep.offsetWidth || 1) + gap : 0;
  const available = nav.clientWidth
    - (parseFloat(navStyle.paddingLeft) || 0)
    - (parseFloat(navStyle.paddingRight) || 0);
  if(available <= 0) return;
  const widths = tabs.map(tab=>tab.getBoundingClientRect().width || tab.offsetWidth || 0);
  const total = widths.reduce((sum, width, idx)=>sum + width + (idx ? gap : 0), 0) + sepWidth;
  if(total <= available + 1) return;
  more.classList.add("show");
  const moreWidth = (moreBtn && moreBtn.getBoundingClientRect().width) || 88;
  const budget = Math.max(0, available - moreWidth - gap - sepWidth);
  const visible = [];
  let used = 0;
  tabs.forEach((tab, idx)=>{
    const next = used + (visible.length ? gap : 0) + widths[idx];
    if(idx === 0 || next <= budget + 1){
      used = next;
      visible.push(tab);
    }else{
      tab.classList.add("tab-overflow");
    }
  });
  const hidden = tabs.filter(tab=>tab.classList.contains("tab-overflow"));
  if(sep){
    const hasVisibleExt = tabs.some(tab=>!tab.classList.contains("tab-overflow") && navOrderOf(tab.dataset.tab) >= 6);
    sep.style.display = hasVisibleExt ? "" : "none";
  }
  if(!hidden.length){ more.classList.remove("show"); return; }
  menu.innerHTML = hidden.map(tab=>{
    const clone = tab.cloneNode(true);
    clone.classList.remove("tab-overflow", "active");
    return `<button type="button" class="nav-more-item ${tab.classList.contains("active")?"active":""}"
      role="menuitem" data-nav-more-tab="${esc(tab.dataset.tab || "")}">${clone.innerHTML}</button>`;
  }).join("");
  menu.querySelectorAll("[data-nav-more-tab]").forEach(btn=>{
    btn.onclick = ()=>{
      more.classList.remove("open");
      if(moreBtn) moreBtn.setAttribute("aria-expanded", "false");
      switchTab(btn.dataset.navMoreTab);
    };
  });
  more.classList.toggle("active", hidden.some(tab=>tab.classList.contains("active")));
}
const navMoreEl = $("#nav-more");
const navMoreBtn = $("#nav-more-btn");
if(navMoreBtn) navMoreBtn.onclick = event=>{
  event.stopPropagation();
  if(!navMoreEl) return;
  const open = !navMoreEl.classList.contains("open");
  navMoreEl.classList.toggle("open", open);
  navMoreBtn.setAttribute("aria-expanded", open ? "true" : "false");
};
document.addEventListener("click", event=>{
  if(!navMoreEl || event.target.closest("#nav-more")) return;
  navMoreEl.classList.remove("open");
  if(navMoreBtn) navMoreBtn.setAttribute("aria-expanded", "false");
});
document.addEventListener("keydown", event=>{
  if(event.key === "Escape" && navMoreEl && navMoreEl.classList.contains("open")){
    navMoreEl.classList.remove("open");
    if(navMoreBtn) navMoreBtn.setAttribute("aria-expanded", "false");
  }
});
const TOPBAR_EL = document.querySelector(".topbar");
if(window.ResizeObserver && TOPBAR_EL){
  new ResizeObserver(()=>updateResponsiveLayout()).observe(TOPBAR_EL);
}
state.LOCAL_CLIENT = true;
function chatSessionQuery(){
  return state.CLIENT_ID ? ("?client_id=" + encodeURIComponent(state.CLIENT_ID)) : "";
}

const STATUS_CLS = s => s || "unrated";
const fmtStatus = s => ({"red":"红","yellow":"黄","green":"绿","":"未评"}[s] || "未评");
const KIND_BADGE = {definition:["blue","定义"],theorem:["violet","定理"],
  method:["teal","方法"],example:["amber","例题"],pitfall:["red","易错"],
  code:["slate","代码"],note:["slate","笔记"],analysis:["green","分析"]};
const LECTURE_BADGE = {note:["slate","笔记"],lecture:["blue","讲义"],
  exercise:["amber","习题"],recitation:["amber","习题课"],
  summary:["green","摘要"],record:["violet","真题"],exam:["violet","真题"]};
const CAT_BADGE = {"真题":["red","真题"],"讲义":["blue","讲义"],
  "复习资料":["green","复习资料"],"导入笔记":["violet","导入笔记"],"其他":["slate","其他"]};
const SPACE_CAT_BADGE = {life:["teal","生活"],project:["violet","项目"],
  work:["amber","工作"],study:["blue","学习"],"":["slate","通用"]};
const REPEAT_LABELS = {daily:"每天",weekly:"每周",monthly:"每月"};
const TAB_RENDERERS = {};
const TAB_SCRIPTS = {};
const BASE_TABS = {today: ()=>state.loaders.loadToday(), spaces: ()=>state.loaders.loadSpaces(), affairs: ()=>state.loaders.loadAffairs()};
const READ_ONLY = ()=>Boolean(state.SEMESTER.current && state.SEMESTER.active &&
  state.SEMESTER.current !== state.SEMESTER.active);
function canonicalTabId(id){
  const raw = String(id || "");
  return raw === "exam" || raw === "board" ? "recall" : raw;
}
function resolveTabRoute(name, options){
  options = options || {};
  const raw = String(name || "");
  const aliasView = raw === "exam" || raw === "board" ? raw : "";
  const tab = aliasView ? "recall" : raw;
  let view = "";
  if(aliasView) view = aliasView;
  else if(tab === "recall"){
    if(options.studyView)
      view = options.studyView === "exam" || options.studyView === "board"
        ? options.studyView : "practice";
    else if(!options.keepStudyView) view = "practice";
  }
  return {tab, view};
}

function toast(text, options){
  const t = $("#toast");
  if(!t) return;
  options = options || {};
  const duration = Math.max(800, Number(options.duration || 2200));
  t.innerHTML = "";
  const label = document.createElement("span");
  label.textContent = String(text == null ? "" : text);
  t.appendChild(label);
  if(options.actionLabel && typeof options.onAction === "function"){
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "toast-action";
    btn.textContent = String(options.actionLabel);
    btn.onclick = async ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      clearTimeout(t._timer);
      t.classList.remove("show");
      try{ await options.onAction(); }
      catch(err){ toast(err.message); }
    };
    t.appendChild(btn);
  }
  t.classList.add("show");
  clearTimeout(t._timer);
  t._timer = setTimeout(()=>t.classList.remove("show"), duration);
}
function semesterized(path){
  if(!path.startsWith("/api/")) return path;
  if(path.includes("semester=")) return path;
  if(/^\/api\/(semesters|search|health|plugins|v1\/plugins|v1\/setup)/.test(path)) return path;
  if(!state.SEMESTER.current) return path;
  return path + (path.includes("?") ? "&" : "?") + "semester=" +
    encodeURIComponent(state.SEMESTER.current);
}
state.BRIDGE = null;
let LOCAL_AUTH_PROMISE = (window.__FOLIO_AUTH_READY__ && typeof window.__FOLIO_AUTH_READY__.then === "function")
  ? window.__FOLIO_AUTH_READY__ : Promise.resolve(null);
let LOCAL_AUTH_APPLIED = false;
let LAST_BOOTSTRAP_TOKEN = "";
function applyBootstrapToken(token){
  const fresh = String(token || "").trim();
  if(!fresh) return;
  try{ localStorage.setItem("folioforge_token", fresh); }catch(err){}
  if(LAST_BOOTSTRAP_TOKEN === fresh) return;
  LAST_BOOTSTRAP_TOKEN = fresh;
  if(state.BRIDGE && typeof state.BRIDGE.setToken === "function"){
    try{ state.BRIDGE.setToken(fresh); }catch(err){}
  }
}
async function waitLocalAuth(){
  let token = null;
  try{ token = await LOCAL_AUTH_PROMISE; }catch(err){ token = null; }
  if(token && !LOCAL_AUTH_APPLIED){
    LOCAL_AUTH_APPLIED = true;
    applyBootstrapToken(token);
  }
  return token;
}
async function bridgeFetch(path, options){
  await waitLocalAuth();
  const target = semesterized(path);
  if(deviceBridgeEnabled() && state.BRIDGE && typeof state.BRIDGE.bridgeFetch === "function"){
    return state.BRIDGE.bridgeFetch(target, options || {});
  }
  return fetch(target, options);
}
async function localBootstrapToken(){
  try{
    const res = await fetch("/api/auth/local_bootstrap", {
      method: "GET", credentials: "same-origin", cache: "no-store"
    });
    if(!res || !res.ok) return "";
    const data = await res.json();
    const token = String((data && data.token) || "").trim();
    if(token){
      applyBootstrapToken(token);
      window.__FOLIO_BOOTSTRAP_TOKEN__ = token;
    }
    return token;
  }catch(err){ return ""; }
}
async function api(path, options){
  options = options || {};
  const method = String(options.method || "GET").toUpperCase();
  if(READ_ONLY() && method === "POST" &&
     !/^\/api\/(v1\/affairs\/parse|llm\/|device_bridge\/|device-bridge\/|ui_prefs)/.test(path)){
    throw new Error("历史学期为只读视图：请先从顶栏切回当前活跃学期再写入。");
  }
  const headers = Object.assign({"Content-Type":"application/json"},
    options.headers || {});
  const requestOptions = Object.assign({}, options, {headers});
  let res;
  try{
    res = await bridgeFetch(path, requestOptions);
  }catch(err){
    const canQueue = options.offlineQueue === true ||
      (state.BRIDGE && state.BRIDGE.outboxEligible && state.BRIDGE.outboxEligible(path, method));
    if(err && err.offline && canQueue && state.BRIDGE && state.BRIDGE.enqueueOutbox){
      try{
        await state.BRIDGE.enqueueOutbox({
          method, path: semesterized(path),
          body: options.body == null ? "" : String(options.body),
          headers, label: path
        });
        toast("已离线暂存，联网后自动回放");
        return {ok: true, queued: true, offline: true};
      }catch(queueErr){ /* IndexedDB 不可用时继续抛出原始离线错误 */ }
    }
    throw err;
  }
  let data; try{ data = await res.json(); }catch(e){
    const parseError = new Error(res.status === 401
      ? "需要 Web Token（?token= 或 Authorization: Bearer）" : "响应不是 JSON");
    parseError.status = res.status;
    throw parseError;
  }
  if(!res.ok || data.ok === false){
    const err = data.error;
    const error = new Error(typeof err === "string" ? err
      : (err && err.message) || "请求失败");
    error.status = res.status;
    error.code = (err && typeof err === "object" && err.code) || "";
    error.payload = data;
    throw error;
  }
  return data;
}
async function action(name,args){
  return api("/api/action",{method:"POST",body:JSON.stringify({action:name,args:args||{}})});
}
function fmtSize(bytes){const n=Number(bytes||0); if(!n) return "";
  if(n<1024) return n+" B"; if(n<1048576) return (n/1024).toFixed(1)+" KB";
  return (n/1048576).toFixed(1)+" MB";}
function badge(cls,text){return `<span class="badge ${cls}">${esc(text)}</span>`;}
function spaceCategoryBadge(space){
  const item = SPACE_CAT_BADGE[space.category] || ["slate", space.category_label || "通用"];
  return badge(item[0], space.category_label || item[1]);
}

/* ---------- 通用：时间戳 / 下拉菜单 / 插件设置 ---------- */
function pad2(n){ return String(n).padStart(2,"0"); }
function fmtWhen(value){
  const text = String(value == null ? "" : value).trim();
  if(!text) return "";
  const m = text.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
  if(m) return `${m[2]}-${m[3]} ${m[4]}:${m[5]}`;
  return text;
}
function ddlMomentParts(value){
  const text = String(value == null ? "" : value).trim();
  const m = text.match(/^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/);
  if(!m) return null;
  return {
    date: `${m[1]}-${m[2]}-${m[3]}`,
    shortDate: `${m[2]}-${m[3]}`,
    time: m[4] ? `${m[4]}:${m[5]}` : "",
  };
}
function fmtDdlWindow(item){
  const dueText = String((item && item.due) || "").trim();
  const startText = String((item && item.start_at) || "").trim();
  if(!startText) return fmtWhen(dueText);
  const start = ddlMomentParts(startText);
  const end = ddlMomentParts(dueText);
  if(!start || !end) return `开始 ${fmtWhen(startText)} ~ 结束 ${fmtWhen(dueText)}`;
  const startTime = start.time || "00:00";
  const endTime = end.time || "23:59";
  if(start.date === end.date){
    if(start.time || end.time) return `${start.shortDate} ${startTime}–${endTime}`;
    return start.shortDate;
  }
  if(start.time || end.time) return `${start.shortDate} ${startTime}–${end.shortDate} ${endTime}`;
  return `${start.shortDate}–${end.shortDate}`;
}
const DDL_KIND_LABELS = {
  event: "考试 / 日程（event）", exam: "考试（exam）", exam_scope: "考试范围（exam_scope）",
  homework: "作业（homework）", quiz: "测验（quiz）", notice: "通知（notice）",
};
function ddlKindLabel(kind){
  const key = String(kind || "").trim();
  return DDL_KIND_LABELS[key.toLowerCase()] || key;
}
const DDL_PRECISION_LABELS = {
  exact: "exact（精确）", date_only: "date_only（仅日期）",
  period: "period（时段）", fallback: "fallback（兜底时间，非精确）",
};
function ddlPrecisionLabel(precision){
  const key = String(precision || "").trim().toLowerCase();
  return DDL_PRECISION_LABELS[key] || String(precision || "");
}
function ddlPrecisionHint(item){
  const key = String((item && item.time_precision) || "").trim().toLowerCase();
  if(key === "exact") return "";
  const due = String((item && item.due) || "").trim();
  const start = String((item && item.start_at) || "").trim();
  if(key === "period") return "结束待定";
  if(key === "date_only" || key === "fallback") return "时间待定";
  if(!key){
    if(/:/.test(due) && !start) return "结束待定";
    return "时间待定";
  }
  return "时间待定";
}
function ddlKindIsEvent(item){
  const kind = String((item && item.kind) || "").trim().toLowerCase();
  return kind === "event" || kind === "exam" || kind === "活动";
}
const DDL_EXAM_MARKERS = ["考试", "期末", "期中", "补考", "缓考", "机试", "机考", "笔试", "考核"];
function ddlIsExam(item){
  if(!item) return false;
  if(item.is_exam) return true;
  if(!ddlKindIsEvent(item)) return false;
  const text = [item.title, item.note, item.summary, item.source_label, item.category]
    .map(v=>String(v || "")).join(" ");
  return DDL_EXAM_MARKERS.some(marker => text.includes(marker)) || /exam/i.test(text);
}
function normCourseName(value){
  let text = String(value || "");
  try{ text = text.normalize("NFKC"); }catch(e){}
  return text.replace(/\s+/g, "")
    .replace(/[()（）\[\]【】\-_/·.,，。:：]+/g, "").toLowerCase();
}
function ddlMatchesAffairsFilter(item){
  const filter = state.AFFAIRS_FILTER || {};
  if(filter.course && normCourseName(item.course) !== normCourseName(filter.course)) return false;
  const kind = String(filter.kind || "").trim().toLowerCase();
  if(kind === "task") return !ddlKindIsEvent(item);
  if(kind === "event") return ddlKindIsEvent(item);
  if(kind === "exam") return ddlIsExam(item);
  if(kind === "unconfirmed"){
    if(String(item.kind || "").trim().toLowerCase() === "notice") return false;
    const prec = String(item.time_precision || "").trim().toLowerCase();
    return item.due_confirmed === false || !String(item.due || "").trim() ||
      prec === "fallback" || prec === "unscheduled" || prec === "tbd";
  }
  return true;
}
function joinDdlMoment(dateText, timeText){
  const date = String(dateText || "").trim();
  const time = String(timeText || "").trim();
  if(!date) return "";
  return time ? date + " " + time : date;
}
function fillDdlMoment(value, dateSel, timeSel){
  const parts = ddlMomentParts(value) || {date:"", time:""};
  const dateEl = typeof dateSel === "string" ? $(dateSel) : dateSel;
  const timeEl = typeof timeSel === "string" ? $(timeSel) : timeSel;
  if(dateEl) dateEl.value = parts.date || "";
  if(timeEl) timeEl.value = parts.time || "";
}
function whenHtml(value, cls){
  const full = String(value == null ? "" : value).trim();
  return `<span class="${cls||"meta"}" title="${esc(full)}">${esc(fmtWhen(full))}</span>`;
}
function closeAffairsMenu(){
  const menu = $("#affairs-more");
  if(!menu) return;
  menu.classList.remove("open");
  const toggle = $("#affairs-more-toggle");
  if(toggle) toggle.setAttribute("aria-expanded", "false");
}
if($("#affairs-more-toggle")){
  $("#affairs-more-toggle").onclick = event=>{
    event.stopPropagation();
    const menu = $("#affairs-more");
    const open = menu.classList.toggle("open");
    $("#affairs-more-toggle").setAttribute("aria-expanded", open ? "true" : "false");
  };
  $$("#affairs-more-list .menu-item").forEach(el=>{
    el.addEventListener("click", closeAffairsMenu);
  });
  document.addEventListener("click", event=>{
    if(!event.target.closest("#affairs-more")) closeAffairsMenu();
  });
}

const SETTINGS_RENDERERS = {};
const SETTINGS_SCRIPTS = {};
function registerSettings(pluginId, render){ SETTINGS_RENDERERS[pluginId] = render; }
async function openPluginSettings(pluginId){
  const plugin = (state.PLUGIN_META.plugins || []).find(item=>item.id === pluginId);
  const settings = plugin && plugin.settings;
  if(!plugin || !settings || !settings.render){
    toast("该插件没有配置面板；请先启用插件。");
    return;
  }
  try{
    if(!SETTINGS_SCRIPTS[pluginId]){
      const ver = pluginAssetVer(plugin.version);
      SETTINGS_SCRIPTS[pluginId] = loadScript(
        "/plugin-assets/" + pluginId + "/" + settings.render
        + "?v=" + encodeURIComponent(ver));
    }
    await SETTINGS_SCRIPTS[pluginId];
    const render = SETTINGS_RENDERERS[pluginId];
    if(!render){ toast("配置面板没有注册渲染函数"); return; }
    await render(plugin);
  }catch(err){ toast("打开配置失败：" + err.message); }
}
function renderAffairsShortcuts(){
  const box = $("#affairs-shortcuts");
  if(!box) return;
  const rows = [];
  (state.PLUGIN_META.plugins || []).forEach(plugin=>{
    if(!plugin.enabled) return;
    /* calendar_sync 使用工具栏固定的「日历订阅」入口，避免重复按钮。 */
    if(plugin.id === "calendar_sync") return;
    (plugin.shortcuts || []).forEach(shortcut=>{
      if((shortcut.surface || "affairs") !== "affairs") return;
      rows.push({plugin, shortcut});
    });
  });
  box.innerHTML = rows.map(row=>`<button class="btn ghost small"
    data-plugin-settings="${esc(row.plugin.id)}">${esc(row.shortcut.label || "插件配置")}</button>`).join("");
  box.querySelectorAll("[data-plugin-settings]").forEach(btn=>{
    btn.onclick = ()=>openPluginSettings(btn.dataset.pluginSettings);
  });
}


/* ---------- 手机访问 / 配对码（多链路配对弹窗，固定顶栏入口） ---------- */
const PAIRING_KIND_LABELS = {lan:"局域网直连", mesh:"Tailscale 组网", tunnel_named:"固定域名隧道", tunnel_quick:"临时公网隧道", current:"当前地址"};
function pairingPort(){ return String(location.port || "").trim() || "8765"; }
function pairingKindLabel(kind){ return PAIRING_KIND_LABELS[kind] || kind || "链路"; }
function copyPlainText(text, label){
  const value = String(text || "").trim();
  if(!value){ toast("暂无可复制的链接"); return; }
  const done = ()=>toast("已复制" + (label ? "：" + label : ""));
  const fallback = ()=>{
    try{
      const area = document.createElement("textarea");
      area.value = value; area.style.position = "fixed"; area.style.opacity = "0";
      document.body.appendChild(area); area.select(); document.execCommand("copy");
      area.remove(); done();
    }catch(err){ toast("复制失败，请手动复制"); }
  };
  if(navigator.clipboard && navigator.clipboard.writeText){
    navigator.clipboard.writeText(value).then(done).catch(fallback);
  }else fallback();
}
const ROTATION_GRACE_OPTIONS = [
  [0, "立即失效（推荐）"],
  [60, "宽限 1 分钟"],
  [300, "宽限 5 分钟"],
  [900, "宽限 15 分钟"]
];
function rotationGraceLabel(seconds){
  const hit = ROTATION_GRACE_OPTIONS.find(row=>row[0] === Number(seconds));
  if(!hit) return Number(seconds) > 0 ? (seconds + " 秒") : "立即失效";
  return hit[1].replace("宽限 ", "");
}
function rotationGraceSelect(attr, network){
  const defaults = Number((network && network.token_policy && network.token_policy.grace_default_sec) || 0);
  const current = ROTATION_GRACE_OPTIONS.some(row=>row[0] === defaults) ? defaults : 0;
  return `<select ${attr} title="轮换时旧访问密钥的宽限窗口" style="min-height:32px;border:1px solid var(--line);border-radius:9px;padding:4px 8px;background:#fff;font-size:12px">
    ${ROTATION_GRACE_OPTIONS.map(row=>`<option value="${row[0]}" ${row[0]===current?"selected":""}>${esc(row[1])}</option>`).join("")}
  </select>`;
}
async function rotateAccessTokenFromUi(graceSeconds, afterRotate){
  const seconds = Math.max(0, Math.floor(Number(graceSeconds || 0)));
  const scope = seconds > 0
    ? `旧访问密钥在 ${rotationGraceLabel(seconds)}内仍可使用，到期后已配对设备需重新扫码/输入新配对码`
    : "旧访问密钥会立即失效，已配对设备需重新扫码/输入新配对码";
  if(!window.confirm(scope + "。继续轮换访问密钥？")) return null;
  try{
    const data = await api("/api/device_bridge/rotate-token?port=" + encodeURIComponent(pairingPort()), {
      method: "POST",
      body: JSON.stringify({grace_seconds: seconds})
    });
    if(state.BRIDGE && state.BRIDGE.setToken && data && data.token) state.BRIDGE.setToken(data.token);
    toast(seconds > 0
      ? ("访问密钥已轮换，旧密钥宽限至 " + String(data.grace_until_at || ""))
      : "访问密钥已轮换，旧密钥已立即失效");
    if(typeof afterRotate === "function") await afterRotate(data);
    return data;
  }catch(err){
    toast(err.message);
    return null;
  }
}
function pairingEndpointCopy(ep, data){
  const base = String((ep && ep.url) || "").replace(/\/+$/, "");
  if(!base) return "";
  const token = String((data && data.token) || "");
  return token ? (base + "/?token=" + encodeURIComponent(token)) : base;
}
function pairingQrBlock(data, size){
  const width = size || 176;
  if(!data || !data.qr_svg)
    return `<div class="empty" style="font-size:12px;width:${width}px">二维码暂不可用，请复制链接</div>`;
  return `<div class="db-qr" style="width:${width}px;flex:none;background:#fff;border:1px solid var(--line);border-radius:12px;padding:7px">${data.qr_svg}</div>`;
}
function pairingEndpointRows(data){
  const rows = (data && data.endpoints) || [];
  if(!rows.length) return `<div class="empty" style="font-size:12px">暂无可用链路地址</div>`;
  return rows.map((ep, idx)=>`<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:7px 9px;border:1px solid var(--line);border-radius:10px;margin-top:6px;background:#fbfcff">
      <span class="meta" style="font-weight:650;min-width:92px">${esc(pairingKindLabel(ep.kind))}</span>
      <code style="flex:1;min-width:140px;font-size:11.5px;word-break:break-all">${esc(ep.url||"")}</code>
      <span class="badge slate" data-pairing-status="${idx}">检测中…</span>
      <button class="btn ghost small" type="button" data-pairing-copy-endpoint="${idx}">复制</button>
    </div>`).join("");
}
async function probePairingEndpoint(ep, token){
  const ctrl = (typeof AbortController !== "undefined") ? new AbortController() : null;
  let timer = null;
  try{
    const target = String((ep && ep.url) || "").replace(/\/+$/, "") + "/api/bridge/ping";
    const headers = token ? {Authorization: "Bearer " + token} : {};
    const timeout = new Promise((_, rej)=>{ timer = setTimeout(()=>{ if(ctrl){ try{ctrl.abort();}catch(e){} } rej(new Error("timeout")); }, 3500); });
    const res = await Promise.race([
      fetch(target, {method:"GET", cache:"no-store", mode:"cors", headers, signal: ctrl ? ctrl.signal : undefined}),
      timeout
    ]);
    if(res.status === 429) return {label:"429 限流", cls:"amber"};
    if(res.status === 401 || res.status === 403) return {label:"可达 · 需配对", cls:"blue"};
    if(res.ok) return {label:"在线", cls:"green"};
    return {label:"HTTP " + res.status, cls:"red"};
  }catch(err){
    return {label:"不可达", cls:"red"};
  }finally{
    if(timer) clearTimeout(timer);
  }
}
async function runPairingProbes(root, data){
  const rows = (data && data.endpoints) || [];
  await Promise.all(rows.map(async (ep, idx)=>{
    const result = await probePairingEndpoint(ep, data && data.token ? data.token : "");
    const el = root && root.querySelector(`[data-pairing-status="${idx}"]`);
    if(el){ el.className = "badge " + result.cls; el.textContent = result.label; }
  }));
}
async function loadPairingNetwork(){
  const data = await api("/api/device_bridge/network?port=" + encodeURIComponent(pairingPort()));
  if(data && !Array.isArray(data.endpoints)) data.endpoints = [];
  return data;
}
function applyPairingLinks(root, data){
  if(!root) return;
  const copyMain = root.querySelector("[data-pairing-copy-main]");
  if(copyMain) copyMain.onclick = ()=>copyPlainText((data && (data.pairing_url || data.named_pairing_url)) || "", "配对链接");
  root.querySelectorAll("[data-pairing-copy-endpoint]").forEach(btn=>{
    btn.onclick = ()=>{
      const idx = Number(btn.dataset.pairingCopyEndpoint);
      const ep = ((data && data.endpoints) || [])[idx];
      copyPlainText(pairingEndpointCopy(ep, data), pairingKindLabel(ep && ep.kind));
    };
  });
  const refresh = root.querySelector("[data-pairing-refresh]");
  if(refresh) refresh.onclick = ()=>openPairingModal();
  const bindBtn = root.querySelector("[data-pairing-bind-code]");
  if(bindBtn) bindBtn.onclick = ()=>requestChannelBindCode(root);
  const rotateBtn = root.querySelector("[data-pairing-rotate]");
  if(rotateBtn) rotateBtn.onclick = async ()=>{
    const graceEl = root.querySelector("[data-pairing-grace]");
    rotateBtn.disabled = true;
    const result = await rotateAccessTokenFromUi(
      graceEl ? graceEl.value : 0,
      ()=>{ if(document.body.contains(root)) openPairingModal(); });
    if(!result) rotateBtn.disabled = false;
  };
}
async function requestChannelBindCode(root, btn){
  const box = root && root.querySelector("[data-pairing-bind-result], #settings-bind-result");
  if(btn) btn.disabled = true;
  try{
    const result = await api("/api/bridge/bind-code", {method:"POST", body:"{}"});
    if(box){
      box.innerHTML = `${badge("blue","通道绑定码 " + result.code)} <span class="meta">5 分钟内有效（至 ${esc(result.expires_at_text)}）· 在任意通道发送 <code>/bind ${esc(result.code)}</code></span>`;
    }
    toast("已生成通道绑定码（5 分钟有效）");
  }catch(err){
    if(box) box.textContent = err.message;
    toast(err.message);
  }finally{
    if(btn) btn.disabled = false;
  }
}
async function openPairingModal(){
  showModal("手机访问 / 配对码", `<div id="pairing-modal-body"><div class="empty">正在读取配对信息…</div></div>`);
  const root = $("#pairing-modal-body");
  let data = null;
  let remoteFallback = false;
  try{
    data = await loadPairingNetwork();
  }catch(err){
    remoteFallback = true;
    const stored = (state.BRIDGE && state.BRIDGE.endpoints) ? state.BRIDGE.endpoints : [];
    const token = (state.BRIDGE && state.BRIDGE.getToken) ? state.BRIDGE.getToken() : "";
    data = {
      ok: true,
      endpoints: stored.map((ep, idx)=>({kind: ep.kind || "current", url: ep.url, priority: idx})),
      pairing_url: String(location.origin || "").replace(/\/+$/, "") + "/?token=" + encodeURIComponent(token || ""),
      qr_svg: "",
      token: token || "",
      _remote: true, _error: err.message
    };
  }
  if(!root || !document.body.contains(root)) return;
  const endpoints = data.endpoints || [];
  const hasNamed = endpoints.some(ep=>ep.kind === "tunnel_named") || Boolean(data.named_tunnel_url);
  const hasQuick = endpoints.some(ep=>ep.kind === "tunnel_quick");
  root.innerHTML = `
    <div class="db-pair" style="align-items:flex-start">
      ${pairingQrBlock(data)}
      <div class="db-pair-main">
        <div class="row" style="display:flex;gap:6px;flex-wrap:wrap">
          ${badge("green","多链路配对")}
          ${data.quick_tunnel_suppressed ? badge("blue","固定域名隧道优先") : ""}
          ${hasNamed ? badge("violet","固定域名隧道") : ""}
          ${hasQuick ? badge("amber","临时公网隧道") : ""}
        </div>
        <div class="meta">配对链接（含多链路清单与 Token）</div>
        <code class="db-url" id="pairing-modal-url">${esc(data.pairing_url || data.named_pairing_url || "")}</code>
        <div class="actions">
          <button class="btn primary small" type="button" data-pairing-copy-main>一键复制链接</button>
          <button class="btn small" type="button" data-pairing-refresh>刷新状态</button>
          <button class="btn small" type="button" data-pairing-bind-code>生成通道绑定码</button>
          ${remoteFallback ? "" : `<button class="btn small" type="button" data-pairing-rotate>轮换访问密钥</button>${rotationGraceSelect("data-pairing-grace", data)}`}
        </div>
        <div class="meta" data-pairing-bind-result></div>
        ${data.token_grace_active ? `<div class="db-warn">旧访问密钥宽限中，至 ${esc(data.grace_until_at || "")} 自动失效；到期后已配对设备需重新扫码/输入新配对码。</div>` : ""}
        <div class="meta">${remoteFallback ? "当前设备已配对，展示已保存的链路清单（二维码仅电脑本机生成）。" : (data.quick_tunnel_suppressed ? "已配置固定域名隧道，自动跳过 trycloudflare 临时隧道，避免 429 限流。" : "扫码后自动保存多链路清单，任一链路可用时自动切换。")}${remoteFallback ? "" : " 轮换访问密钥后，旧密钥按所选宽限窗口失效，到期后已配对设备需重新扫码/输入新配对码。"}</div>
      </div>
    </div>
    <div style="margin-top:12px">
      <div class="meta" style="font-weight:650">各链路状态（按优先级：局域网 → Tailscale 组网 → 固定域名隧道 → 临时公网隧道）</div>
      <div data-pairing-endpoints>${pairingEndpointRows(data)}</div>
    </div>
    <div class="db-hint" style="margin-top:10px">若手机代理把 <code>100.64.0.0/10</code> 走代理，Tailscale 组网会显示不可达；请在代理规则中设为直连。</div>`;
  applyPairingLinks(root, data);
  runPairingProbes(root, data);
}
$("#pairing-toggle").onclick = ()=>{
  if(!deviceBridgeEnabled()){ toast("手机配对插件尚未启用，可在插件中心启用"); return; }
  openPairingModal();
};


/* ---------- 智能解析 ---------- */
function closeParseTimer(){
  if(state.PARSE_TIMER){ clearInterval(state.PARSE_TIMER); state.PARSE_TIMER = null; }
}
function parsePreviewHtml(data){
  const f = data.fields || {};
  const spaceRows = (state.SPACES||[]).length ? state.SPACES
    : ((state.LAST_OVERVIEW && state.LAST_OVERVIEW.courses) || []);
  const courseOptions = [`<option value="">通用 / 未归属</option>`]
    .concat(spaceRows.map(space=>`<option value="${esc(space.slug)}"
      ${space.slug===f.course?"selected":""}>${esc(space.name)}</option>`)).join("");
  return `
    <div class="parse-head">
      ${badge(data.confidence>=0.75?"green":data.confidence>=0.45?"amber":"slate",
        "解析结果 · 置信度 "+Math.round((data.confidence||0)*100)+"%")}
      <span class="meta">可直接修改下列字段后确认写入</span>
    </div>
    <div class="parse-row" style="margin-top:10px">
      <div class="parse-field"><label>标题</label>
        <input id="parse-title" value="${esc(f.title||"")}"></div>
      <div class="parse-field"><label>空间</label>
        <select id="parse-course">${courseOptions}</select></div>
      <div class="parse-field"><label>开始时间（可选）</label>
        <input id="parse-start" value="${esc(f.start_at||"")}" placeholder="YYYY-MM-DD HH:MM"></div>
      <div class="parse-field"><label>结束 / 截止时间</label>
        <input id="parse-due" value="${esc(f.due||"")}" placeholder="YYYY-MM-DD HH:MM"></div>
      <div class="parse-field"><label>类型</label>
        <select id="parse-kind">
          ${["notice","homework","exam","registration"].map(kind=>
            `<option value="${kind}" ${f.kind===kind?"selected":""}>${
              ({notice:"通知",homework:"作业",exam:"考试",registration:"报名"})[kind]}</option>`).join("")}
        </select></div>
      <div class="parse-field"><label>地点</label>
        <input id="parse-place" value="${esc(f.place||"")}"></div>
      <div class="parse-field"><label>重复</label>
        <select id="parse-repeat">
          <option value="">一次性</option>
          <option value="daily" ${f.repeat==="daily"?"selected":""}>每天</option>
          <option value="weekly" ${f.repeat==="weekly"?"selected":""}>每周</option>
          <option value="monthly" ${f.repeat==="monthly"?"selected":""}>每月</option>
        </select></div>
      <div class="parse-field parse-note"><label>备注 / 原文</label>
        <textarea id="parse-note">${esc(f.note||"")}</textarea></div>
    </div>
    ${(data.warnings||[]).length?`<div class="parse-warnings">
      ${(data.warnings||[]).map(item=>esc(item)).join("<br>")}</div>`:""}
    <div class="actions" style="margin-top:10px">
      <button class="btn primary" id="parse-confirm">确认写入</button>
      <button class="btn ghost" id="parse-reparse">重新解析</button>
    </div>`;
}
function bindParsePreview(data){
  const confirm = $("#parse-confirm");
  closeParseTimer();
  const reparse = $("#parse-reparse");
  if(reparse) reparse.onclick = ()=>{
    const text = $("#smart-parse-text").value.trim();
    closeModal();
    if(text) runSmartParse(text);
  };
  if(confirm) confirm.onclick = async ()=>{
    const fields = {
      title: $("#parse-title").value.trim(),
      course: $("#parse-course").value,
      start_at: ($("#parse-start") || {}).value ? $("#parse-start").value.trim() : "",
      due: $("#parse-due").value.trim(),
      kind: $("#parse-kind").value,
      place: $("#parse-place").value.trim(),
      repeat: $("#parse-repeat").value,
      note: $("#parse-note").value.trim(),
    };
    if(!fields.title || !fields.due){ toast("标题与截止时间不能为空"); return; }
    confirm.disabled = true; confirm.textContent = "写入中…";
    try{
      await api("/api/v1/affairs/confirm",{method:"POST",
        body:JSON.stringify({token:data.token, fields})});
      closeModal(); closeParseTimer();
      toast("待办已写入");
      state.loaders.loadToday(); state.loaders.loadAffairs();
    }catch(err){
      toast(err.message);
      confirm.disabled = false; confirm.textContent = "确认写入";
    }
  };
}
async function runSmartParse(text){
  const body = String(text||"").trim();
  if(!body){ toast("请先粘贴通知或输入口语指令"); return; }
  try{
    const data = await api("/api/v1/affairs/parse",{method:"POST",
      body:JSON.stringify({text:body})});
    showModal("智能解析核对", parsePreviewHtml(data));
    bindParsePreview(data);
  }catch(err){ toast(err.message); }
}
function openSmartParse(){
  if(READ_ONLY()){ toast("历史学期为只读视图，请先切回活跃学期"); return; }
  showModal("智能解析待办", `
    <div class="parse-zone">
      <textarea id="smart-parse-text"
        placeholder="例如：提醒我周五 18:00 前提交高数作业，地点教三 305。"></textarea>
      <div class="actions">
        <button class="btn primary small" id="smart-parse-run">智能解析</button>
        <span class="meta">解析后会给出结构化预览，核对或修改后即可写入。</span>
      </div>
    </div>`);
  const run = $("#smart-parse-run");
  if(run) run.onclick = ()=>runSmartParse($("#smart-parse-text").value);
  setTimeout(()=>{ const input = $("#smart-parse-text"); if(input) input.focus(); }, 30);
}


/* ---------- Note Studio ---------- */
function showStudioGuide(data){
  const message = (data && data.message) || "Note Studio 暂时不可用。";
  const help = (data && data.help) ||
    "如果已安装 Note Studio，请把它放在本工作台同级目录；也可以直接在空间里导入 PDF / Markdown 资料。";
  const url = data && data.url ? String(data.url) : "";
  showModal("打开 Note Studio", `
    <p>${esc(message)}</p>
    <p class="meta" style="margin-top:8px">${esc(help)}</p>
    <div class="actions">
      ${url ? `<a class="btn" href="${esc(url)}" target="_blank" rel="noreferrer">打开 Note Studio</a>` : ""}
      <button class="btn primary" id="studio-retry">重试</button>
      <button class="btn" id="studio-spaces">去空间导入资料</button>
    </div>`);
  const retry = $("#studio-retry");
  if(retry) retry.onclick = ()=>{ closeModal(); openStudio(); };
  const spaces = $("#studio-spaces");
  if(spaces) spaces.onclick = ()=>{ closeModal(); switchTab("spaces"); };
}
async function openStudio(btn){
  const old = btn ? btn.textContent : "";
  if(btn){ btn.disabled = true; btn.textContent = "正在唤醒 Note Studio…"; }
  let win = null;
  try{
    win = window.open("about:blank", "_blank");
    if(win){ win.document.write("<p style='font-family:sans-serif;padding:24px;color:#334155'>正在启动 Note Studio…</p>"); }
  }catch(e){ win = null; }
  try{
    const data = await api("/api/v1/studio/open", {method:"POST", body:"{}"});
    if(data.ready && data.url){
      if(win){ try{ win.location.replace(data.url); }catch(e){ window.open(data.url, "_blank", "noopener"); } }
      else { window.open(data.url, "_blank", "noopener"); }
      toast("Note Studio 已就绪");
    }else{
      if(win){ try{ win.close(); }catch(e){} }
      showStudioGuide(data);
    }
  }catch(err){
    if(win){ try{ win.close(); }catch(e){} }
    showStudioGuide({message:"Note Studio 暂时无法启动：" + err.message, status:"error"});
  }finally{
    if(btn){ btn.disabled = false; btn.textContent = old; }
  }
}

/* ---------- 插件中心 / 动态导航 ---------- */
let _pluginMetaResolve = null;
function ensurePluginMetaPromise(){
  if(state.PLUGIN_META_LOADED){
    return state.PLUGIN_META_PROMISE || Promise.resolve(true);
  }
  if(!state.PLUGIN_META_PROMISE){
    state.PLUGIN_META_PROMISE = new Promise(resolve=>{ _pluginMetaResolve = resolve; });
  }
  return state.PLUGIN_META_PROMISE;
}
function settlePluginMeta(ok){
  state.PLUGIN_META_LOADED = true;
  if(_pluginMetaResolve){
    const fn = _pluginMetaResolve;
    _pluginMetaResolve = null;
    fn(Boolean(ok));
  }else if(!state.PLUGIN_META_PROMISE){
    state.PLUGIN_META_PROMISE = Promise.resolve(Boolean(ok));
  }
}
async function refreshPlugins(probe, rebuild){
  ensurePluginMetaPromise();
  let data;
  try{
    data = await api("/api/plugins" + (probe ? "" : "?probe=0"));
    state.PLUGIN_META = data;
    state.LOCAL_CLIENT = data.local !== false;
    settlePluginMeta(true);
  }catch(err){
    settlePluginMeta(false);
    throw err;
  }
  if(rebuild) rebuildNav();
  if(state.LAST_OVERVIEW){
    try{
      if(typeof state.loaders.syncStudySummaryCard === "function"){
        state.loaders.syncStudySummaryCard(state.LAST_OVERVIEW);
      }
      state.loaders.renderOverviewKpis();
    }catch(err){}
  }
  renderAffairsShortcuts();
  state.loaders.applyDeviceBridgeState();
  scheduleNavOverflow();
  if(state.TABLET_LAYOUT) state.loaders.loadTabletWorkspace();
  return data;
}
function loadScript(src){
  if(TAB_SCRIPTS[src]) return TAB_SCRIPTS[src];
  TAB_SCRIPTS[src] = new Promise((resolve, reject)=>{
    const tag = document.createElement("script");
    tag.src = src;
    tag.onload = ()=>resolve();
    tag.onerror = ()=>reject(new Error("脚本加载失败：" + src));
    document.head.appendChild(tag);
  });
  return TAB_SCRIPTS[src];
}
function setTabBadge(tabId, count){
  const n = Math.max(0, Math.floor(Number(count || 0)));
  const meta = (state.PLUGIN_META.nav_tabs || []).find(item=>item.id === tabId);
  if(meta) meta.badge = n;
  const btn = Array.from(document.querySelectorAll("#tabs .tab"))
    .find(el=>el.dataset.tab === tabId);
  if(!btn) return;
  let node = btn.querySelector(".tab-unread");
  if(!n){ if(node) node.remove(); scheduleNavOverflow(); return; }
  if(!node){
    node = document.createElement("span");
    node.className = "tab-unread";
    btn.appendChild(node);
  }
  node.textContent = n > 99 ? "99+" : String(n);
  scheduleNavOverflow();
}
function renderTabBadge(tab){
  const n = Math.max(0, Math.floor(Number((tab && tab.badge) || 0)));
  return n > 99 ? `<span class="tab-unread">99+</span>`
    : n > 0 ? `<span class="tab-unread">${n}</span>` : "";
}
const SVG_ICONS = {
  today: '<path d="m3 10 9-7 9 7v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M9 22V12h6v10"/>',
  spaces: '<path d="M3 6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
  affairs: '<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M8 2v4M16 2v4M3 9h18"/><path d="m9 15 2 2 4-4"/>',
  notes: '<path d="M2 5a2 2 0 0 1 2-2h6a3 3 0 0 1 3 3v14a2 2 0 0 0-2-2H4a2 2 0 0 1-2-2V5Z"/><path d="M22 5a2 2 0 0 0-2-2h-6a3 3 0 0 0-3 3v14a2 2 0 0 1 2-2h7a2 2 0 0 0 2-2V5Z"/>',
  recall: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
  exam: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 7h6M9 12l2 2 4-4M9 17h4"/>',
  board: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  info_feed: '<path d="M4 11a9 9 0 0 1 9 9"/><path d="M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1.2"/>',
  clips: '<circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><path d="M20 4 8.12 15.88M14.47 14.48 20 20M8.12 8.12 12 12"/>',
  habits: '<circle cx="12" cy="12" r="9"/><path d="m9 12 2 2 4-4"/>',
  snooker: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="3.5"/>',
  calendar: '<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M8 2v4M16 2v4M3 9h18"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  plugins: '<path d="M12 2 3 7l9 5 9-5-9-5Z"/><path d="m3 12 9 5 9-5"/><path d="m3 17 9 5 9-5"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.08a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.08a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z"/>',
  desktop: '<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/>',
  smart_parse: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 1 1 3 3L7 19l-4 1 1-4Z"/>',
  watch: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  notify: '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/>',
  brief: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/>',
  chat: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/>',
  moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
};
function svgIcon(name){
  const body = SVG_ICONS[name] || '<circle cx="12" cy="12" r="4"/>';
  return `<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
}
state.loaders.svgIcon = svgIcon;
function hydrateBaseTabIcons(){
  $$("#tabs .tab[data-tab]").forEach(btn=>{
    if(btn.dataset.pluginId || btn.querySelector(".tab-icon")) return;
    const ico = svgIcon(btn.dataset.tab || "");
    const span = document.createElement("span");
    span.className = "tab-icon";
    span.innerHTML = ico;
    btn.insertBefore(span, btn.firstChild);
  });
}
const NAV_GROUPS = [
  {id: "daily", label: "日常", tabs: ["today", "affairs", "info_feed", "clips"]},
  {id: "study", label: "学习", tabs: ["spaces", "notes", "recall"]},
  {id: "ext", label: "兴趣 / 扩展", tabs: []},
];
const NAV_GROUP_BY_TAB = {};
NAV_GROUPS.forEach(group => group.tabs.forEach(id => { NAV_GROUP_BY_TAB[id] = group.id; }));
function navGroupOf(tabId){
  return NAV_GROUP_BY_TAB[tabId] || "ext";
}
function ensureNavGroups(){
  const tabsEl = $("#tabs");
  if(!tabsEl || tabsEl.querySelector(".nav-group")) return;
  const existing = Array.from(tabsEl.querySelectorAll(".tab"));
  const moreAnchor = $("#nav-more");
  NAV_GROUPS.forEach(def=>{
    const group = document.createElement("div");
    group.className = "nav-group";
    group.dataset.navGroup = def.id;
    const title = document.createElement("div");
    title.className = "nav-group-title";
    title.dataset.navGroupTitle = def.id;
    title.textContent = def.label;
    group.appendChild(title);
    existing.filter(tab => navGroupOf(tab.dataset.tab) === def.id)
      .forEach(tab => group.appendChild(tab));
    if(moreAnchor) tabsEl.insertBefore(group, moreAnchor);
    else tabsEl.appendChild(group);
  });
}
function renderNavGroups(){
  const tabsEl = $("#tabs");
  if(!tabsEl) return;
  tabsEl.querySelectorAll(".nav-group").forEach(group=>{
    group.hidden = !group.querySelector(".tab");
  });
}
const NAV_PRIORITY = {today:0,affairs:1,info_feed:2,clips:3,spaces:4,notes:5,recall:6,snooker:7,habits:8};
function navOrderOf(tabId){
  return Object.prototype.hasOwnProperty.call(NAV_PRIORITY, tabId) ? NAV_PRIORITY[tabId] : 50;
}
function navGroupElement(tabId){
  const tabsEl = $("#tabs");
  if(!tabsEl) return null;
  const groupId = navGroupOf(tabId);
  let group = tabsEl.querySelector(`.nav-group[data-nav-group="${groupId}"]`);
  if(group) return group;
  ensureNavGroups();
  group = tabsEl.querySelector(`.nav-group[data-nav-group="${groupId}"]`);
  if(group) return group;
  group = document.createElement("div");
  group.className = "nav-group";
  group.dataset.navGroup = groupId;
  const def = NAV_GROUPS.find(item => item.id === groupId) || {label: groupId};
  const title = document.createElement("div");
  title.className = "nav-group-title";
  title.dataset.navGroupTitle = groupId;
  title.textContent = def.label;
  group.appendChild(title);
  const moreAnchor = $("#nav-more");
  if(moreAnchor) tabsEl.insertBefore(group, moreAnchor);
  else tabsEl.appendChild(group);
  return group;
}
function rebuildNav(){
  hydrateBaseTabIcons();
  ensureNavGroups();
  $$("#tabs .tab[data-plugin-id]").forEach(el=>el.remove());
  $$("#tabs .tab-sep").forEach(el=>el.remove());
  $$("main > .panel[data-plugin-id]").forEach(el=>el.remove());
  const orderedPlugins = (state.PLUGIN_META.nav_tabs || []).slice().sort((a, b)=>
    navOrderOf(a && a.id) - navOrderOf(b && b.id));
  orderedPlugins.forEach(tab=>{
    if(tab && tab.id === "exam" && !tab.badge){
      const pb = state.UI_PREFS && Array.isArray(state.UI_PREFS.exam_basket)
        ? state.UI_PREFS.exam_basket : [];
      if(pb.length) tab.badge = pb.length;
    }
    const btn = document.createElement("button");
    btn.className = "tab";
    btn.dataset.tab = tab.id;
    btn.dataset.pluginId = tab.plugin_id;
    btn.innerHTML = `<span class="tab-icon">${svgIcon(tab.id)}</span>${esc(tab.label)}${renderTabBadge(tab)}`;
    btn.onclick = ()=>switchTab(tab.id);
    const group = navGroupElement(tab.id);
    if(group){
      const existing = Array.from(group.querySelectorAll(".tab"));
      const myOrder = navOrderOf(tab.id);
      const insertBeforeEl = existing.find(el=>navOrderOf(el.dataset.tab) > myOrder);
      if(insertBeforeEl) group.insertBefore(btn, insertBeforeEl);
      else group.appendChild(btn);
    }
    const panel = document.createElement("section");
    panel.className = "panel";
    panel.id = "tab-" + tab.id;
    panel.dataset.pluginId = tab.plugin_id;
    $("main").appendChild(panel);
  });
  renderNavGroups();
  const active = document.querySelector("#tabs .tab.active");
  if(active && !BASE_TABS[active.dataset.tab] &&
     !(state.PLUGIN_META.nav_tabs||[]).some(t=>t.id===active.dataset.tab)){
    switchTab("today");
  }
  scheduleNavOverflow();
}
async function openPluginCenter(activeTab){
  activeTab = activeTab === "market" ? "market" : "installed";
  let data;
  try{ data = await refreshPlugins(true, true); }
  catch(err){ toast("读取插件列表失败：" + err.message); return; }
  showModal("插件中心", `
    <div class="pm-tabs">
      <button class="pm-tab ${activeTab==="installed"?"active":""}" data-ptab="installed">已安装</button>
      <button class="pm-tab ${activeTab==="market"?"active":""}" data-ptab="market">插件市场</button>
    </div>
    <div id="pm-body"></div>`);
  $$("#modal-body [data-ptab]").forEach(btn=>{
    btn.onclick = ()=>openPluginCenter(btn.dataset.ptab);
  });
  const body = $("#pm-body");
  if(activeTab === "market"){ await renderMarketTab(body); }
  else { renderInstalledTab(body, data); }
}
function pluginStatusBadge(plugin){
  if(plugin.error) return badge("red","加载异常");
  return plugin.enabled ? badge("green","已启用") : badge("slate","已停用");
}
function renderInstalledTab(body, data){
  const rows = (data.plugins || []).map(plugin=>`
    <div class="plugin-row">
      <div class="plugin-main">
        <div><b>${esc(plugin.name)}</b>${plugin.version?" "+badge("slate","v"+esc(plugin.version)):""}
          ${pluginStatusBadge(plugin)}
          ${plugin.broken?badge("amber","清单异常"):""}
          ${plugin.auto_enabled?badge("blue","旧数据自动启用"):""}</div>
        <div class="meta">${esc(plugin.description||"")}</div>
        ${plugin.error?`<div class="meta" style="color:var(--red)">${esc(plugin.error)}</div>`:""}
      </div>
      <div class="actions">
        ${plugin.enabled && plugin.settings && plugin.settings.render
          && !(plugin.id === "device_bridge" && !state.LOCAL_CLIENT)
          ? `<button class="btn small" data-plugin-settings="${esc(plugin.id)}">配置</button>` : ""}
        ${plugin.broken?"":`<button class="btn ${plugin.enabled?"":"primary"} small"
          data-plugin-toggle="${esc(plugin.id)}">${plugin.enabled?"停用":"启用"}</button>`}
        <button class="btn ghost small" data-plugin-uninstall="${esc(plugin.id)}">卸载</button>
      </div>
    </div>`).join("");
  const studio = data.studio || {};
  const studioBadge = studio.ready === true ? badge("green","已连接")
    : studio.ready === false ? badge("slate","未连接") : badge("slate","未探测");
  body.innerHTML = `
    <p class="sub">已安装 ${(data.plugins||[]).length} 个插件 · 外部伴生引擎 1 个。
      启停立即生效；卸载只删除代码，不会删除任何数据。</p>
    <div class="plugin-list">
      ${rows || '<div class="empty">还没有安装任何插件；到「插件市场」挑选模块，或通过仓库 URL 安装。</div>'}
      <div class="plugin-row">
        <div class="plugin-main">
          <div><b>Note Studio</b> ${badge("violet","外部引擎")} ${studioBadge}</div>
          <div class="meta">讲义 / 笔记生成器，本机离线运行、实时探测；生成完成后可把 PDF、Markdown 与笔记推送到空间。</div>
        </div>
        <div class="actions"><button class="btn small" data-studio-open="1">打开 / 唤醒</button></div>
      </div>
    </div>`;
  body.querySelectorAll("[data-plugin-toggle]").forEach(btn=>{
    btn.onclick = ()=>togglePlugin(btn.dataset.pluginToggle, btn);
  });
  body.querySelectorAll("[data-plugin-uninstall]").forEach(btn=>{
    btn.onclick = ()=>uninstallPlugin(btn.dataset.pluginUninstall, btn);
  });
  body.querySelectorAll("[data-plugin-settings]").forEach(btn=>{
    btn.onclick = ()=>openPluginSettings(btn.dataset.pluginSettings);
  });
  const studioBtn = body.querySelector("[data-studio-open]");
  if(studioBtn) studioBtn.onclick = ()=>openStudio(studioBtn);
}
async function uninstallPlugin(pluginId, btn){
  if(!window.confirm(`卸载插件 ${pluginId}？只会删除插件代码，不会删除任何数据（plugin_data/、clips/、habits/ 等都会保留）。`)) return;
  if(btn){ btn.disabled = true; btn.textContent = "卸载中…"; }
  try{
    await api("/api/v1/plugins/uninstall",
      {method:"POST", body:JSON.stringify({id:pluginId})});
    await refreshPlugins(true, true);
    const active = document.querySelector("#tabs .tab.active");
    if(active && !BASE_TABS[active.dataset.tab] &&
       !(state.PLUGIN_META.nav_tabs||[]).some(t=>t.id===active.dataset.tab)){
      switchTab("today");
    }
    state.loaders.loadToday();
    toast("插件已卸载，用户数据保持不变");
    openPluginCenter("installed");
  }catch(err){
    toast("卸载失败：" + err.message);
    if(btn){ btn.disabled = false; btn.textContent = "卸载"; }
  }
}
async function renderMarketTab(body){
  body.innerHTML = `<div class="empty">正在读取插件市场…</div>`;
  let catalog;
  try{ catalog = await loadCatalog(); }
  catch(err){ body.innerHTML = `<div class="empty">读取插件市场失败：${esc(err.message)}</div>`; return; }
  const entries = catalog.plugins || [];
  const categories = Array.from(new Set(entries.map(item=>item.category)));
  body.innerHTML = `
    <div class="pm-toolbar">
      <select id="market-cat"><option value="">全部类别</option>
        ${categories.map(cat=>`<option value="${esc(cat)}">${esc(CATEGORY_LABELS[cat]||cat)}</option>`).join("")}
      </select>
      <select id="market-src">
        <option value="">全部来源</option>
        <option value="official">官方</option>
        <option value="third">社区</option>
      </select>
      <span class="spacer" style="flex:1"></span>
      <button class="btn small" id="market-url-toggle">+ 通过仓库 URL 安装</button>
    </div>
    <div class="pm-warn">社区插件由第三方维护：收录不代表官方背书，不保证适配性与安全性；安装前请自行审阅代码并备份数据。</div>
    <div class="plugin-list" id="market-list"></div>
    <div id="market-url-form"></div>`;
  const list = body.querySelector("#market-list");
  const paint = ()=>{
    const cat = body.querySelector("#market-cat").value;
    const src = body.querySelector("#market-src").value;
    const rows = entries.filter(entry=>
      (!cat || entry.category === cat) &&
      (!src || (src === "official"
        ? entry.source_type === "official"
        : entry.source_type !== "official")));
    list.innerHTML = rows.length ? rows.map(entry=>`
      <div class="market-row">
        <div class="market-main">
          <div><b>${esc(entry.name)}</b> ${pluginSourceBadge(entry)}
            ${badge("slate","v"+esc(entry.version))}
            ${entry.verified?badge("blue","已验证适配"):badge("amber","社区来源")}</div>
          <div class="meta">${esc(CATEGORY_LABELS[entry.category]||entry.category)} · 来源：${esc(sourceText(entry.source_type))}</div>
          <p class="meta">${esc(entry.description||"")}</p>
          ${entry.error?`<div class="meta" style="color:var(--red)">${esc(entry.error)}</div>`:""}
        </div>
        <div class="market-actions">
          ${entry.installed
            ? (entry.enabled
              ? badge("green","已安装 · 已启用")
              : `${badge("slate","已安装 · 已停用")} <button class="btn primary small" data-market-enable="${esc(entry.id)}">启用</button>`)
            : `<button class="btn primary small" data-market-install="${esc(entry.id)}">安装并启用</button>`}
        </div>
      </div>`).join("") : `<div class="empty">没有符合筛选条件的插件。</div>`;
    list.querySelectorAll("[data-market-install]").forEach(btn=>{
      btn.onclick = ()=>installFromMarket(btn.dataset.marketInstall, btn);
    });
    list.querySelectorAll("[data-market-enable]").forEach(btn=>{
      btn.onclick = ()=>enableFromMarket(btn.dataset.marketEnable, btn);
    });
  };
  body.querySelector("#market-cat").onchange = paint;
  body.querySelector("#market-src").onchange = paint;
  const urlForm = body.querySelector("#market-url-form");
  body.querySelector("#market-url-toggle").onclick = ()=>{
    if(urlForm.innerHTML){ urlForm.innerHTML = ""; return; }
    urlForm.innerHTML = `
      <div class="url-form">
        <div class="field"><label>GitHub 仓库或 ZIP 地址</label>
          <input id="market-repo-url"
            placeholder="https://github.com/&lt;owner&gt;/&lt;repo&gt; 或 https://…/plugin.zip"></div>
        <div class="grid3">
          <div class="field"><label>分支 / 标签（可选，默认 main）</label>
            <input id="market-repo-ref" placeholder="main"></div>
          <div class="field"><label>子目录（可选）</label>
            <input id="market-repo-subdir" placeholder="plugins/demo"></div>
          <div class="field"><label>&nbsp;</label>
            <button class="btn primary" id="market-url-install">安装</button></div>
        </div>
        <p class="meta">不保证适配性与安全性；安装前会校验 plugin.json 与 host_api，并拦截路径穿越。</p>
      </div>`;
    urlForm.querySelector("#market-url-install").onclick = ()=>installFromUrl(urlForm);
  };
  paint();
}
async function installFromMarket(pluginId, btn){
  if(btn){ btn.disabled = true; btn.textContent = "安装中…"; }
  try{
    const result = await api("/api/v1/plugins/install",
      {method:"POST", body:JSON.stringify({ids:[pluginId]})});
    const failed = (result.results||[]).find(item=>!item.ok);
    if(failed) throw new Error(failed.error || "安装失败");
    await refreshPlugins(true, true);
    state.loaders.loadToday();
    toast("插件已安装并启用");
    openPluginCenter("market");
  }catch(err){
    toast("安装失败：" + err.message);
    if(btn){ btn.disabled = false; btn.textContent = "安装并启用"; }
  }
}
async function enableFromMarket(pluginId, btn){
  if(btn){ btn.disabled = true; btn.textContent = "启用中…"; }
  try{
    await api("/api/plugins/" + encodeURIComponent(pluginId) + "/toggle",
      {method:"POST", body:"{}"});
    await refreshPlugins(true, true);
    state.loaders.loadToday();
    toast("插件已启用");
    openPluginCenter("market");
  }catch(err){
    toast("启用失败：" + err.message);
    if(btn){ btn.disabled = false; btn.textContent = "启用"; }
  }
}
async function installFromUrl(form){
  const url = (form.querySelector("#market-repo-url").value || "").trim();
  if(!url){ toast("请填写 GitHub 仓库或 ZIP 地址"); return; }
  const btn = form.querySelector("#market-url-install");
  btn.disabled = true; btn.textContent = "安装中…";
  try{
    const result = await api("/api/v1/plugins/install",{method:"POST",
      body:JSON.stringify({repo_url: url,
        ref: (form.querySelector("#market-repo-ref").value || "").trim(),
        subdir: (form.querySelector("#market-repo-subdir").value || "").trim()})});
    const failed = (result.results||[]).find(item=>!item.ok);
    if(failed) throw new Error(failed.error || "安装失败");
    await refreshPlugins(true, true);
    state.loaders.loadToday();
    toast("社区插件已安装并启用");
    openPluginCenter("market");
  }catch(err){
    toast("安装失败：" + err.message);
    btn.disabled = false; btn.textContent = "安装";
  }
}
/* ---------- 首次启动向导 ---------- */
const CATEGORY_LABELS = {study:"学习", life:"生活", capture:"灵感收集",
  productivity:"效率", information:"资讯", other:"其他"};
const SOURCE_LABELS = {official:"官方", github:"社区仓库", zip:"社区 ZIP"};
function sourceText(sourceType){ return SOURCE_LABELS[sourceType] || sourceType || "社区"; }
function pluginSourceBadge(entry){
  return entry.source_type === "official" ? badge("green","官方")
    : badge("violet","社区");
}
async function loadCatalog(){
  const data = await api("/api/v1/plugins/catalog");
  return data.catalog || {plugins: []};
}

/* ---------- AI 助手配置表单（首启向导 / 全局设置共用） ---------- */
const LLM_MODE_TIPS = {
  off:"零依赖纯斜杠指令模式；随时可在「设置」里再启用。",
  http:"标准 OpenAI 兼容 /chat/completions；本地 Ollama 填 http://localhost:11434/v1。",
  cli:"任意可执行命令：完整提示词走 stdin，或在命令里写 {prompt} 占位符。"
};
function splitLlmCommand(text){
  const out=[]; let cur=""; let quote="";
  for(const ch of String(text||"")){
    if(quote){ if(ch===quote){ quote=""; } else { cur+=ch; } }
    else if(ch==='"'||ch==="'"){ quote=ch; }
    else if(/\s/.test(ch)){ if(cur){ out.push(cur); cur=""; } }
    else cur+=ch;
  }
  if(cur) out.push(cur);
  return out;
}
function llmFormHtml(prefix, cfg){
  cfg = cfg || {};
  const http = cfg.http || {};
  const cli = cfg.cli || {};
  const current = cfg.enabled ? (cfg.mode || "http") : "off";
  const shownMode = current === "off" ? (cfg.mode || "http") : current;
  const command = Array.isArray(cli.command) ? cli.command.join(" ") : (cli.command || "");
  const hasKey = Boolean(http.has_api_key);
  const radio = (value,label,tip)=>`
    <label class="block"><input type="radio" name="${prefix}-llm-mode" value="${value}"
      ${current===value?"checked":""}> <b>${esc(label)}</b>
      <span class="meta" style="margin-left:6px">${esc(tip)}</span></label>`;
  return `<div class="llm-form" id="${prefix}-llm-form" data-mode="${esc(shownMode)}"
      data-has-key="${hasKey?"1":"0"}">
    <div><b>自然语言 AI 助手</b><span class="meta" style="margin-left:8px">
      选好后可先测试连通性，再保存。</span></div>
    ${radio("off","1. 暂不启用","零依赖纯指令 / 极简笔记管理模式（默认）")}
    ${radio("http","2. 接入 HTTP API","云端兼容接口或本地 Ollama")}
    <div class="llm-fields" data-llm-fields="http" ${shownMode==="http"?"":"hidden"}>
      <input type="text" data-llm="base_url" value="${esc(http.base_url||"")}"
        placeholder="Base URL，如 https://api.example.com/v1 或 http://localhost:11434/v1">
      <input type="password" data-llm="api_key" value=""
        placeholder="${hasKey?"已配置密钥，留空表示保持不变":"API Key（本地 Ollama 可留空）"}">
      <input type="text" data-llm="model" value="${esc(http.model||"")}"
        placeholder="模型名，如 gpt-4o-mini / qwen2.5 / llama3.1">
    </div>
    ${radio("cli","3. 接入本机 CLI 命令","读取本机 CLI 的标准输出")}
    <div class="llm-fields" data-llm-fields="cli" ${shownMode==="cli"?"":"hidden"}>
      <input type="text" data-llm="command" value="${esc(command)}"
        placeholder="命令模板，如 my-llm-cli --model demo（可写 {prompt} 占位符）">
      <input type="number" data-llm="timeout" value="${esc(cli.timeout||60)}"
        placeholder="超时秒数（默认 60）">
    </div>
    <input type="text" data-llm="persona" value="${esc(cfg.persona||"")}"
      placeholder="助手说话风格（可选），如：简洁直接，像靠谱的同学">
    <label class="meta"><input type="checkbox" data-llm="confirm_writes"
      ${cfg.confirm_writes===false?"":"checked"}> 高危写入需要二次确认（默认开启）</label>
    <div class="actions"><button class="btn small" type="button" data-llm-test="${prefix}">
      测试连接</button><span class="llm-result" data-llm-result="${prefix}"></span></div>
  </div>`;
}
function bindLlmForm(prefix){
  const box = document.getElementById(prefix+"-llm-form");
  if(!box) return;
  const sync = ()=>{
    const mode = (box.querySelector(`input[name="${prefix}-llm-mode"]:checked`)||{}).value || "off";
    if(mode !== "off") box.dataset.mode = mode;
    box.querySelectorAll("[data-llm-fields]").forEach(field=>{
      field.hidden = field.getAttribute("data-llm-fields") !== mode;
    });
  };
  box.querySelectorAll(`input[name="${prefix}-llm-mode"]`).forEach(radio=>{
    radio.onchange = sync;
  });
  const testBtn = box.querySelector(`[data-llm-test="${prefix}"]`);
  if(testBtn) testBtn.onclick = ()=>testLlmForm(prefix);
  sync();
}
function readLlmForm(prefix){
  const box = document.getElementById(prefix+"-llm-form");
  if(!box) return null;
  const mode = (box.querySelector(`input[name="${prefix}-llm-mode"]:checked`)||{}).value || "off";
  const value = key=>{
    const node = box.querySelector(`[data-llm="${key}"]`);
    return node ? String(node.value||"").trim() : "";
  };
  const keyField = value("api_key");
  const cfg = {
    enabled: mode !== "off",
    mode: mode === "off" ? (box.dataset.mode || "cli") : mode,
    persona: value("persona"),
    confirm_writes: Boolean(box.querySelector('[data-llm="confirm_writes"]').checked),
    http: {
      base_url: value("base_url"),
      api_key: keyField,
      keep_api_key: !keyField && box.dataset.hasKey === "1",
      model: value("model")
    },
    cli: {
      command: splitLlmCommand(value("command")),
      timeout: Number(value("timeout")) || 60
    }
  };
  return cfg;
}
async function testLlmForm(prefix){
  const box = document.getElementById(prefix+"-llm-form");
  const result = box && box.querySelector(`[data-llm-result="${prefix}"]`);
  const cfg = readLlmForm(prefix);
  if(!box || !cfg) return;
  if(result){ result.textContent = "正在测试…"; result.style.color = "var(--muted)"; }
  try{
    const data = await api("/api/llm/test",{method:"POST",
      body:JSON.stringify({llm:cfg})});
    if(result){
      result.textContent = data.ok
        ? `连接成功（${data.mode} · ${data.elapsed_ms}ms）：${String(data.reply||"").slice(0,60)}`
        : `连接失败：${data.error || "未知错误"}`;
      result.style.color = data.ok ? "var(--green)" : "var(--red)";
    }
  }catch(err){
    if(result){ result.textContent = "连接失败：" + err.message; result.style.color = "var(--red)"; }
  }
}
async function saveLlmForm(prefix){
  const cfg = readLlmForm(prefix);
  if(!cfg) return null;
  return api("/api/llm/config",{method:"POST",body:JSON.stringify({llm:cfg})});
}
function settingsPairingHtml(network){
  if(!network) return `<div class="meta">未能读取多端配对信息（仅运行工作台的电脑本机可查看二维码）。</div>`;
  const endpoints = network.endpoints || [];
  const qr = network.qr_svg
    ? `<div class="db-qr" style="width:160px;flex:none;background:#fff;border:1px solid var(--line);border-radius:12px;padding:7px">${network.qr_svg}</div>`
    : `<div class="empty" style="font-size:12px;width:160px">二维码暂不可用，请复制链接</div>`;
  return `<div class="db-pair" style="align-items:flex-start;margin-top:8px">
      ${qr}
      <div class="db-pair-main">
        <div class="row" style="display:flex;gap:6px;flex-wrap:wrap">${badge("green","多链路配对二维码")}${network.quick_tunnel_suppressed ? badge("blue","固定域名隧道优先") : ""}</div>
        <code class="db-url" id="settings-pairing-url">${esc(network.pairing_url || "")}</code>
        <div class="actions">
          <button class="btn small" id="settings-copy-pairing" type="button">复制配对链接</button>
          <button class="btn small" id="settings-rotate-token" type="button">轮换访问密钥</button>
          ${rotationGraceSelect('id="settings-grace"', network)}
        </div>
        <div class="meta">共 ${endpoints.length} 条链路（局域网 → Tailscale → 固定域名 → 临时隧道），扫码自动切换。轮换后旧访问密钥在所选宽限期内仍有效，到期后已配对设备需重新扫码/输入新配对码；选择“立即失效”则旧密钥立刻失效。</div>
        ${network.token_grace_active ? `<div class="db-warn">旧访问密钥宽限中，至 ${esc(network.grace_until_at || "")} 自动失效；到期后已配对设备需重新扫码/输入新配对码。</div>` : ""}
      </div>
    </div>`;
}
function channelSettingsHtml(network){
  return `<div style="margin-top:16px;padding-top:14px;border-top:1px solid var(--line)">
    <h3 style="font-size:14px;margin-bottom:6px">多端伴侣 · 手机访问 / 配对码</h3>
    ${settingsPairingHtml(network)}
    <div class="actions" style="margin-top:8px">
      <button class="btn small" id="settings-bind-code" type="button">生成通道绑定码</button>
      <button class="btn small" id="settings-open-pairing" type="button">打开完整配对面板</button>
    </div>
    <div id="settings-bind-result" class="meta" style="margin-top:8px"></div>
  </div>
  <div style="margin-top:16px;padding-top:14px;border-top:1px solid var(--line)">
    <h3 style="font-size:14px;margin-bottom:6px">消息通道</h3>
    <p class="sub">6 位通道绑定码 5 分钟内有效：在飞书 / Telegram / 邮件 / 微信任意通道发送 <code>/bind 码</code> 即把该发送人写入白名单。手机锁屏通知需在 .env 配置 VAPID 密钥并开启 PWA。</p>
    <div class="actions" style="margin-top:8px">
      <button class="btn small" id="settings-push-enable" type="button">开启手机锁屏通知</button>
    </div>
    <div id="settings-push-status" class="meta" style="margin-top:4px"></div>
  </div>`;
}
function bindChannelSettings(){
  const bindBtn = $("#settings-bind-code");
  if(bindBtn) bindBtn.onclick = ()=>requestChannelBindCode(
    document.querySelector("#modal-body") || document, bindBtn);
  const copyPairing = $("#settings-copy-pairing");
  if(copyPairing) copyPairing.onclick = ()=>{
    const node = $("#settings-pairing-url");
    copyPlainText(node ? node.textContent : "", "配对链接");
  };
  const openPairing = $("#settings-open-pairing");
  if(openPairing) openPairing.onclick = ()=>openPairingModal();
  const rotateBtn = $("#settings-rotate-token");
  if(rotateBtn) rotateBtn.onclick = async ()=>{
    const graceEl = $("#settings-grace");
    rotateBtn.disabled = true;
    const result = await rotateAccessTokenFromUi(
      graceEl ? graceEl.value : 0,
      ()=>{ if(document.body.contains(rotateBtn)) openPairingModal(); });
    if(!result) rotateBtn.disabled = false;
  };
  const pushBtn = $("#settings-push-enable");
  if(pushBtn) pushBtn.onclick = async ()=>{
    const statusEl = $("#settings-push-status");
    const setStatus = text=>{ if(statusEl) statusEl.textContent = text; };
    try{
      setStatus("正在检查推送支持…");
      if(!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window))
        throw new Error("当前浏览器不支持 Web Push（需要 HTTPS / localhost 安全上下文）");
      const keyData = await api("/api/bridge/web-push/key");
      if(!keyData.key)
        throw new Error("电脑端尚未配置 VAPID 密钥；请在 .env 写入 VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY 后在电脑端刷新通道状态");
      const permission = await Notification.requestPermission();
      if(permission !== "granted") throw new Error("未授予通知权限");
      let registration = await navigator.serviceWorker.getRegistration();
      if(!registration){
        registration = await navigator.serviceWorker.register("/sw.js");
      }
      await Promise.race([navigator.serviceWorker.ready,
        new Promise((_, rej)=>setTimeout(()=>rej(new Error("Service Worker 尚未就绪")), 6000))]);
      let padded = keyData.key.replace(/-/g,"+").replace(/_/g,"/");
      while(padded.length % 4) padded += "=";
      const raw = atob(padded);
      const keyBytes = new Uint8Array(raw.length);
      for(let i = 0; i < raw.length; i++) keyBytes[i] = raw.charCodeAt(i);
      let subscription = await registration.pushManager.getSubscription();
      if(!subscription){
        subscription = await registration.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: keyBytes});
      }
      const result = await api("/api/bridge/web-push/subscribe", {method:"POST",
        body: JSON.stringify({subscription: subscription.toJSON()})});
      setStatus("已开启：锁屏通知将直达本设备（订阅总数 " + result.count + "）");
      toast("已开启手机锁屏通知");
    }catch(err){ setStatus(err.message); toast(err.message); }
  };
}
$("#settings-toggle").onclick = async ()=>{
  let payload = {llm:{}};
  let network = null;
  let heartbeats = DAEMON_HEARTBEATS || daemonHeartbeatFallback();
  try{ payload = await api("/api/llm/config"); }catch(err){ /* 配置读取失败时用空表单 */ }
  try{ network = await loadPairingNetwork(); }catch(err){ network = null; }
  try{ heartbeats = await loadDaemonHeartbeats(); }
  catch(err){ heartbeats = DAEMON_HEARTBEATS || daemonHeartbeatFallback(); }
  showModal("设置 · AI 助手与消息通道", `
    <p class="sub">自然语言助手直接复用 8766 网关的多轮对话与确认机制；不启用时保持零依赖纯指令模式。</p>
    ${llmFormHtml("settings", payload.llm || {})}
    <div class="actions" style="margin-top:12px">
      <button class="btn primary" id="settings-llm-save">保存设置</button>
      <button class="btn small" id="settings-semester-open" type="button">学期设置</button>
      <span class="meta">保存后即时生效，无需重启网关。</span>
    </div>
    ${daemonHeartbeatsHtml(heartbeats)}
    ${channelSettingsHtml(network)}`);
  bindLlmForm("settings");
  bindChannelSettings();
  const semesterSettingsBtn = $("#settings-semester-open");
  if(semesterSettingsBtn) semesterSettingsBtn.onclick = ()=>openSemesterConfig();
  $("#settings-llm-save").onclick = async ()=>{
    try{
      await saveLlmForm("settings");
      toast("AI 助手设置已保存");
      closeModal();
    }catch(err){ toast(err.message); }
  };
};
async function maybeShowSetupWizard(){
  let status;
  try{ status = await api("/api/v1/setup/status"); }
  catch(err){ return; }
  const setup = status.setup || {};
  if(!setup.wizard_required) return;
  let catalog;
  try{ catalog = await loadCatalog(); }
  catch(err){ return; }
  showSetupWizard(catalog.plugins || []);
}
function showSetupWizard(entries){
  if($("#setup-mask") || !entries.length) return;
  const mask = document.createElement("div");
  mask.className = "setup-mask";
  mask.id = "setup-mask";
  mask.innerHTML = `<div class="setup-panel" role="dialog" aria-modal="true"
      aria-label="选择你的工作台模块">
    <div class="setup-kicker">首次启动 · 按需下载</div>
    <h2>选择你的工作台模块</h2>
    <p class="sub">所有模块都按需下载到本机，默认全不勾选；之后随时可以在「插件中心」安装、启用或卸载。社区插件不保证适配性与安全性。</p>
    ${llmFormHtml("setup", {})}
    <div class="setup-grid">
      ${entries.map(entry=>`
        <label class="setup-card" data-setup-card="${esc(entry.id)}">
          <input type="checkbox" value="${esc(entry.id)}">
          <div>
            <div><b>${esc(entry.name)}</b> ${pluginSourceBadge(entry)}
              ${badge("slate","v"+esc(entry.version))}</div>
            <div class="meta">${esc(CATEGORY_LABELS[entry.category]||entry.category)} · ${esc(sourceText(entry.source_type))}</div>
            <p>${esc(entry.description||"")}</p>
          </div>
        </label>`).join("")}
    </div>
    <div class="setup-actions">
      <button class="btn primary" id="setup-install">下载并启用所选模块</button>
      <button class="btn ghost" id="setup-skip">暂不下载，进入纯净底座</button>
      <span class="setup-note">不想安装任何模块时，请选择右侧按钮。</span>
    </div>
  </div>`;
  document.body.appendChild(mask);
  bindLlmForm("setup");
  mask.querySelectorAll("input[type=checkbox]").forEach(box=>{
    box.onchange = ()=>{
      const card = box.closest(".setup-card");
      if(card) card.classList.toggle("on", box.checked);
    };
  });
  mask.querySelector("#setup-skip").onclick = async ()=>{
    try{
      try{ await saveLlmForm("setup"); }
      catch(llmErr){ toast("AI 助手配置未保存：" + llmErr.message); }
      await api("/api/v1/setup/complete",
        {method:"POST", body:JSON.stringify({skipped:true})});
      toast("已进入纯净底座；随时可以在「插件中心」安装模块");
      mask.remove();
    }catch(err){ toast(err.message); }
  };
  mask.querySelector("#setup-install").onclick = async (event)=>{
    const btn = event.target;
    const ids = Array.from(mask.querySelectorAll("input:checked"))
      .map(box=>box.value);
    if(!ids.length){ toast("请先勾选要安装的模块，或选择纯净底座"); return; }
    btn.disabled = true; btn.textContent = "正在下载并启用…";
    try{
      try{ await saveLlmForm("setup"); }
      catch(llmErr){ toast("AI 助手配置未保存：" + llmErr.message); }
      const result = await api("/api/v1/plugins/install",
        {method:"POST", body:JSON.stringify({ids})});
      const failed = (result.results||[]).filter(item=>!item.ok);
      const okIds = ids.filter(id=>!failed.some(item=>item.id === id));
      await api("/api/v1/setup/complete",
        {method:"POST", body:JSON.stringify({skipped:false, installed: okIds})});
      if(failed.length){
        toast("部分模块安装失败：" + failed.map(item=>item.id + "：" + item.error).join("；"));
      }else{
        toast("模块已安装并启用");
      }
      mask.remove();
      await refreshPlugins(true, true);
      state.loaders.loadToday();
    }catch(err){
      toast("安装失败：" + err.message);
      btn.disabled = false; btn.textContent = "下载并启用所选模块";
    }
  };
}
async function togglePlugin(pluginId, btn){
  if(btn){ btn.disabled = true; btn.textContent = "切换中…"; }
  try{
    const data = await api("/api/plugins/" + encodeURIComponent(pluginId) + "/toggle",
      {method:"POST", body:"{}"});
    await refreshPlugins(false, true);
    toast(data.plugin && data.plugin.enabled ? "插件已启用" : "插件已停用");
    const active = document.querySelector("#tabs .tab.active");
    if(active && !BASE_TABS[active.dataset.tab] &&
       !(state.PLUGIN_META.nav_tabs||[]).some(t=>t.id===active.dataset.tab)){
      switchTab("today");
    }
    state.loaders.loadToday();
    openPluginCenter();
  }catch(err){
    toast("切换插件失败：" + err.message);
    if(btn){ btn.disabled = false; btn.textContent = "重试"; }
  }
}


/* ---------- 新手引导 / 演示数据 ---------- */
async function syncWorkspaceAfterDemoChange(){
  try{
    await loadSemesters();
    state.SEMESTER.current = state.SEMESTER.active || state.SEMESTER.current;
    applySemesterChrome();
  }catch(err){ /* 学期接口不可用时保持当前值 */ }
  try{ await refreshPlugins(false, true); }catch(err){}
  try{ state.loaders.renderAssistantMeta(); }catch(err){}
  try{ await loadHealth(); }catch(err){}
  switchTab("today");
  await state.loaders.loadToday();
}
async function loadDemo(btn, kind){
  if(state.ONBOARDING_BUSY) return;
  state.ONBOARDING_BUSY = true;
  const old = btn ? btn.textContent : "";
  if(btn){ btn.disabled = true; btn.textContent = "正在写入演示数据…"; }
  try{
    const data = await api("/api/v1/onboarding/demo/load", {method:"POST",
      body: JSON.stringify(kind ? {kind} : {})});
    const label = kind === "study" ? "学习场景示例" : kind === "life" ? "生活场景示例" : "演示数据";
    toast(data.already ? "演示数据已经在工作区中" : label + "已加载");
    await syncWorkspaceAfterDemoChange();
  }catch(err){
    toast("加载演示数据失败：" + err.message);
  }finally{
    state.ONBOARDING_BUSY = false;
    if(btn){ btn.disabled = false; btn.textContent = old; }
  }
}
async function clearDemo(btn){
  if(!window.confirm("清空演示空间及其中的资料与演示待办？你后来新建的空间和待办会保留。")) return;
  if(state.ONBOARDING_BUSY) return;
  state.ONBOARDING_BUSY = true;
  const old = btn ? btn.textContent : "";
  if(btn){ btn.disabled = true; btn.textContent = "正在清空演示数据…"; }
  try{
    const data = await api("/api/v1/onboarding/demo/clear", {method:"POST", body:"{}"});
    toast(data.status === "cleared" ? "演示数据已清空" : "当前没有演示数据");
    await syncWorkspaceAfterDemoChange();
  }catch(err){
    toast("清空演示数据失败：" + err.message);
  }finally{
    state.ONBOARDING_BUSY = false;
    if(btn){ btn.disabled = false; btn.textContent = old; }
  }
}
async function openQuickModal(focus){
  if(focus === "ddl"){ state.loaders.openDdlQuickAdd(); return; }
  showModal("新建空间", `
    <div class="form-grid" style="grid-template-columns:1fr">
      <section>
        <h3>新建空间</h3>
        <div class="field"><label>空间名称</label>
          <input id="new-space-name" placeholder="例如：周末露营 / 个人网站改版"></div>
        <div class="field"><label>空间标识（可选）</label>
          <input id="new-space-slug" placeholder="留空自动生成 space-1"></div>
        <div class="field"><label>分类</label>
          <select id="new-space-category">
            <option value="">通用</option>
            <option value="life">生活</option>
            <option value="project">项目</option>
            <option value="work">工作</option>
            <option value="study">学习</option>
          </select></div>
        <div class="actions"><button class="btn primary" id="create-space-btn">创建空间</button></div>
      </section>
    </div>
    <p class="meta" style="margin-top:10px">创建空间后，可把 PDF / Markdown 资料放进空间的资料目录，或打开 Note Studio 生成结构化笔记。</p>`);
  const createSpace = $("#create-space-btn");
  createSpace.onclick = async ()=>{
    const name = $("#new-space-name").value.trim();
    if(!name){ toast("请填写空间名称"); $("#new-space-name").focus(); return; }
    createSpace.disabled = true; createSpace.textContent = "创建中…";
    try{
      const category = $("#new-space-category").value;
      const categoryLabels = {"":"通用", life:"生活", project:"项目", work:"工作", study:"学习"};
      const data = await api("/api/v1/onboarding/course", {method:"POST", body:JSON.stringify({
        name, slug:$("#new-space-slug").value.trim(),
        category, domain:categoryLabels[category] || ""})});
      closeModal();
      toast("空间已创建：" + data.course.name);
      switchTab("spaces");
      state.loaders.loadToday();
    }catch(err){
      toast("创建空间失败：" + err.message);
      createSpace.disabled = false; createSpace.textContent = "创建空间";
    }
  };
  setTimeout(()=>{ const target = $("#new-space-name"); if(target) target.focus(); }, 30);
}
function bindEmptyActions(root){
  (root || document).querySelectorAll("[data-empty]").forEach(btn=>{
    if(btn._bound) return;
    btn._bound = true;
    btn.onclick = ()=>{
      const kind = btn.dataset.empty;
      if(kind === "studio") openStudio(btn);
      else if(kind === "demo") loadDemo(btn);
      else if(kind === "demo-study" || kind === "switch-demo-study") loadDemo(btn, "study");
      else if(kind === "demo-life" || kind === "switch-demo-life") loadDemo(btn, "life");
      else if(kind === "upload") state.loaders.openUploadPicker();
      else if(kind === "bind-folder") state.loaders.openBindFolderModal("");
      else if(kind === "clear-demo") clearDemo(btn);
      else if(kind === "space") openQuickModal("space");
      else if(kind === "ddl") openQuickModal("ddl");
      else if(kind === "spaces") switchTab("spaces");
      else if(kind === "affairs") switchTab("affairs");
      else if(kind === "today") switchTab("today");
      else if(kind === "plugin-center") openPluginCenter();
      else if(kind === "enable-study"){
        const study = (state.PLUGIN_META.plugins||[]).find(item=>item.id === "study_pack");
        if(study) togglePlugin("study_pack", btn);
        else openPluginCenter("market");
      }
    };
  });
}
function renderOnboarding(overview){
  state.LAST_OVERVIEW = overview;
  const slot = $("#onboarding-slot");
  if(!slot) return;
  const demo = overview.demo || {};
  const empty = !(overview.spaces || []).length;
  state.ONBOARDING_ACTIVE = Boolean(empty && !demo.loaded);
  const study = (state.PLUGIN_META.plugins||[]).find(plugin=>plugin.id === "study_pack");
  const studyEnabled = Boolean(study && study.enabled);
  if(demo.loaded){
    const life = (demo.kind || "study") === "life";
    const switchKind = life ? "study" : "life";
    slot.innerHTML = `<div class="onboard-card demo-banner">
      <div><div class="onboard-kicker">演示数据</div>
        <h2>${life?"正在体验生活与项目演示空间":"正在体验学习演示空间"}</h2>
        <p>${life?"空间、资料、周期性待办与监控事件都是虚构样例；随时可以一键切换到学习场景，或清空回到干净工作区。":"课程、知识砖、资料、题库和待办都是虚构样例；随时可以一键切换到生活场景，或清空回到干净工作区。"}</p></div>
      <div class="onboard-actions">
        <button class="btn small" data-empty="spaces">继续探索</button>
        <button class="btn small" data-empty="switch-demo-${switchKind}">${life?"切换到学习场景示例":"切换到生活场景示例"}</button>
        <button class="btn ghost small" data-empty="clear-demo">清空演示数据</button>
      </div></div>`;
  }else if(empty){
    slot.innerHTML = `<div class="onboard-card">
      <div class="onboard-kicker">欢迎使用 FolioForge</div>
      <h2>三步打造你的个人事务与资料空间</h2>
      <p>所有数据都保存在本机；空间可以是生活计划、项目、工作或学习资料。</p>
      <div class="onboard-steps">
        <div class="onboard-step">
          <div class="step-head"><div class="step-no">1</div><b>添加第一条待办</b></div>
          <p>DDL、日程与周期性琐事都从这里开始；完成后自动顺延下一期。</p>
          <button class="btn primary small" data-empty="ddl">添加待办</button>
        </div>
        <div class="onboard-step">
          <div class="step-head"><div class="step-no">2</div><b>新建资料空间</b></div>
          <p>为生活、项目或工作建一个空间，把 PDF / Markdown / 音视频资料收进手风琴归档。</p>
          <button class="btn small" data-empty="space">新建空间</button>
        </div>
        <div class="onboard-step">
          <div class="step-head"><div class="step-no">3</div><b>加载示例数据自主体验</b></div>
          <p>一键写入虚构样例，分别体验学习复习与日常生活两种完整工作流。</p>
          <div class="space-tools">
            <button class="btn small primary" data-empty="demo-study">加载学习场景示例</button>
            <button class="btn small" data-empty="demo-life">加载生活场景示例</button>
          </div>
        </div>
      </div>
      <div class="study-cta">
        <div>
          <b>需要备考刷题？</b>
          <span class="sub">知识砖看板、间隔复习、模拟考试与速查表都在 Study Pack 官方插件里，可在插件市场按需安装。</span>
        </div>
        <button class="btn ${studyEnabled?"":"primary"}" data-empty="enable-study"
          ${studyEnabled?"disabled":""}>${studyEnabled?"学习与考试插件已启用":"去插件市场安装学习插件（Study Pack）"}</button>
      </div></div>`;
  }else{
    slot.innerHTML = "";
  }
  bindEmptyActions(slot);
}


/* ---------- 概览 ---------- */
function notifyDdlChanged(source){
  try{
    document.dispatchEvent(new CustomEvent("folioforge:ddl-changed",
      {detail:{source: source || "host"}}));
  }catch(err){ /* 自定义事件不可用时静默降级 */ }
}
function markCompleteButtons(root, after){
  if(!root) return;
  root.querySelectorAll("button[data-complete]").forEach(btn=>{
    btn.onclick = async ()=>{
      const ddlId = Number(btn.dataset.complete);
      const title = btn.dataset.title ||
        ((btn.closest(".ddl-line,.ddl-card") || {}).querySelector
          ? (btn.closest(".ddl-line,.ddl-card").querySelector(".d-title") || {}).textContent || ""
          : "");
      btn.disabled = true;
      try{
        const data = await action("ddl.complete",{id:ddlId});
        const next = data && data.item && data.item.next;
        notifyDdlChanged("host");
        if(after) await after();
        const suffix = next ? "（下一期已顺延）" : "";
        toast(`已标记完成「${String(title || ("#" + ddlId)).trim()}」${suffix}`, {
          actionLabel: "撤销",
          duration: 5000,
          onAction: async ()=>{
            await action("ddl.reopen",{id:ddlId, next_id: next && next.id});
            notifyDdlChanged("host");
            if(after) await after();
            toast("已撤销，恢复为待办");
          }
        });
      }catch(err){ toast(err.message); btn.disabled = false; }
    };
  });
}
function markReopenButtons(root, after){
  if(!root) return;
  root.querySelectorAll("[data-reopen]").forEach(btn=>{
    btn.onclick = async ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      btn.disabled = true;
      try{
        await action("ddl.reopen",{id:Number(btn.dataset.reopen)});
        notifyDdlChanged("host");
        if(after) await after();
        toast("已恢复为待办");
      }catch(err){ toast(err.message); btn.disabled = false; }
    };
  });
}
function ddlTone(item){
  const kind = String((item && item.kind) || "").trim().toLowerCase();
  if(kind === "notice") return "slate";
  const startText = String((item && item.start_at) || "").trim();
  const raw = kind === "event" && startText ? startText : String((item && item.due) || "");
  const due = new Date(raw.replace(" ", "T"));
  if(isNaN(due.getTime())) return "slate";
  const diff = due.getTime() - Date.now();
  if(diff < 0) return "red";
  if(diff <= 24 * 3600 * 1000) return "amber";
  if(diff <= 7 * 24 * 3600 * 1000) return "blue";
  return "slate";
}
function renderDdlRow(item){
  const tone = ddlTone(item);
  const dueCls = tone === "red" ? "overdue" : tone === "amber" ? "today" : "";
  const notifyCls = item.source_label === "info_feed" || item.source === "info_feed";
  const isExam = ddlIsExam(item);
  return `<div class="ddl-line ${dueCls}">
    <button type="button" class="ddl-check" data-complete="${item.id}"
      data-title="${esc(item.title||"")}"
      title="标记完成" aria-label="标记完成"><i>${svgIcon("check")}</i></button>
    <div class="d-main">
      <div class="d-title">${esc(item.title)} ${isExam?`<span class="ddl-kind-exam">考试</span>`:""} ${item.repeat?badge("violet",REPEAT_LABELS[item.repeat]||item.repeat):""} ${notifyCls?`<span class="ddl-origin-tag">通知入库</span>`:""}</div>
      <div class="d-meta">${item.course?esc(item.course):"通用"}${item.place?" · "+esc(item.place):""}</div>
    </div>
    <span class="d-due">${esc(fmtDdlWindow(item))}</span>
  </div>`;
}
function bindMobilePdfTools(){
  const drawer = $("#drawer");
  const button = $("#pdf-mobile-full");
  if(!drawer || !button) return;
  const update = ()=>{
    const native = Boolean(document.fullscreenElement);
    const immersive = drawer.classList.contains("pdf-immersive");
    button.textContent = (native || immersive) ? "退出沉浸" : "⛶ 全屏阅读";
  };
  button.onclick = async ()=>{
    try{
      if(document.fullscreenElement){
        await document.exitFullscreen();
      }else if(drawer.requestFullscreen){
        await drawer.requestFullscreen();
      }else{
        drawer.classList.toggle("pdf-immersive");
      }
    }catch(err){
      drawer.classList.toggle("pdf-immersive");
    }
    update();
  };
  if(!drawer.dataset.pdfFsBound){
    drawer.dataset.pdfFsBound = "1";
    document.addEventListener("fullscreenchange", ()=>{
      if($("#pdf-mobile-full")){
        const native = Boolean(document.fullscreenElement);
        $("#pdf-mobile-full").textContent = native ? "退出沉浸" : "⛶ 全屏阅读";
      }
    });
  }
  update();
}
function openPdf(url, title){
  if(state.MOBILE_LAYOUT){
    openDrawer(title || "PDF 预览", `
      <div class="pdf-mobile-tools">
        <button type="button" class="btn primary small" id="pdf-mobile-full">⛶ 全屏阅读</button>
        <details class="pdf-mobile-more">
          <summary>工具</summary>
          <div class="pdf-mobile-more-body">
            <a class="btn small" href="${esc(url)}" target="_blank" rel="noreferrer">新窗口</a>
            <a class="btn small" href="${esc(url)}" download>下载</a>
          </div>
        </details>
      </div>
      <iframe class="pdf-frame" src="${esc(url)}" title="${esc(title||'PDF')}"></iframe>`);
    bindMobilePdfTools();
    return;
  }
  openDrawer(title || "PDF 预览", `
    <div class="actions" style="margin:0 0 9px">
      <a class="btn small" href="${esc(url)}" target="_blank" rel="noreferrer">新窗口打开</a>
      <a class="btn small" href="${esc(url)}" download>下载 PDF</a>
      <span class="meta">PDF 已内嵌，可直接滚动阅读</span>
    </div>
    <iframe class="pdf-frame" src="${esc(url)}" title="${esc(title||'PDF')}"></iframe>`);
}

function hasTab(id){
  const canonical = canonicalTabId(id);
  return Boolean(BASE_TABS[canonical]) ||
    (state.PLUGIN_META.nav_tabs||[]).some(tab=>tab.id === canonical);
}
function pluginEnabled(pluginId){
  return (state.PLUGIN_META.plugins || []).some(plugin=>
    plugin.id === pluginId && plugin.enabled);
}
function deviceBridgeEnabled(){
  return (state.PLUGIN_META.plugins || []).some(
    plugin=>plugin.id === "device_bridge" && plugin.enabled);
}

export { esc, svgIcon, hydrateBaseTabIcons, syncShellToolSlots, applyTheme, toggleTheme };
export {
  state,
  ASSET_VERSION, ASSET_PLACEHOLDER, isDynamicAssetVersion, pluginAssetVer,
  $, $$,
  STATUS_CLS, fmtStatus, KIND_BADGE, LECTURE_BADGE, CAT_BADGE, SPACE_CAT_BADGE, REPEAT_LABELS,
  TAB_RENDERERS, TAB_SCRIPTS, BASE_TABS, PLUGIN_ROUTE_INFO, READ_ONLY,
  toast, semesterized, applyBootstrapToken, waitLocalAuth, bridgeFetch, localBootstrapToken,
  api, action, fmtSize, badge, spaceCategoryBadge,
  pad2, fmtWhen, ddlMomentParts, fmtDdlWindow, DDL_KIND_LABELS, ddlKindLabel,
  DDL_PRECISION_LABELS, ddlPrecisionLabel, ddlPrecisionHint, ddlKindIsEvent, ddlIsExam,
  normCourseName, ddlMatchesAffairsFilter, joinDdlMoment, fillDdlMoment, whenHtml, closeAffairsMenu,
  registerSettings, openPluginSettings, renderAffairsShortcuts,
  applySemesterChrome, loadSemesters, switchSemester, openSemesterConfig,
  DAEMON_HEARTBEAT_LABEL_SUFFIXES, daemonHeartbeatBody, daemonHeartbeatsHtml,
  loadDaemonHeartbeats, weaknessFallback, weaknessCardBody, renderWeaknessCard, loadWeaknessSummary,
  HOME_SNAPSHOT_KEY, readHomeSnapshot, writeHomeSnapshot, isAuthError, ddlTodayCard, affairsCard,
  showAuthHint, hideAuthHint, hasCachedAffairs, hasCachedDaemonHeartbeats, reconnectAuth,
  applyInfoFeedSummary, hydrateHomeFromCache, fetchTodayBundle, applyTodayBundle,
  refreshTodayCore, refreshHomeFastData, openHealthDrawer, loadHealth,
  copyPlainText, openPairingModal, loadPairingNetwork, openGlobalSearch, openSmartParse, closeParseTimer, loadCatalog,
  showModal, closeModal, openDrawer, closeDrawer, openPdf, openMaterial, openArtifact, openStudio,
  refreshPlugins, ensurePluginMetaPromise, loadScript, setTabBadge, renderTabBadge, rebuildNav, openPluginCenter, togglePlugin,
  readAffairsView, applyAffairsChrome, setAffairsView, affairsHash,
  loadUiPrefs, getUiPref, saveUiPref,
  switchTab, hasTab, canonicalTabId, resolveTabRoute, pluginEnabled, deviceBridgeEnabled,
  bindEmptyActions, renderOnboarding, maybeShowSetupWizard, openQuickModal, openLecture, ensureLecture,
  notifyDdlChanged, markCompleteButtons, markReopenButtons, ddlTone, renderDdlRow,
  updateResponsiveLayout, scheduleNavOverflow, chatSessionQuery,
};
