import { esc, mdInline, mdToHtml, renderMath, decorateTimestamps } from "./rich_text.js";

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
    renderHealthBrief: ()=>{},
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
function updateResponsiveLayout(){
  const next = detectLayout();
  if(next !== state.CURRENT_LAYOUT){
    applyLayoutClass(next);
    state.CLIENT_ID = state.CURRENT_LAYOUT === "desktop" ? "" : ensureClientId();
    if(typeof state.loaders.closeMobilePanels === "function") state.loaders.closeMobilePanels();
    if(state.TABLET_LAYOUT && typeof state.loaders.loadTabletWorkspace === "function") state.loaders.loadTabletWorkspace();
  }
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
  tabs.forEach(tab=>tab.classList.remove("tab-overflow"));
  more.classList.remove("show", "open", "active");
  if(menu) menu.innerHTML = "";
  if(moreBtn) moreBtn.setAttribute("aria-expanded", "false");
  if(state.CURRENT_LAYOUT !== "desktop" || !tabs.length) return;
  const navStyle = window.getComputedStyle(nav);
  const gap = parseFloat(navStyle.columnGap || navStyle.gap || "4") || 4;
  const available = nav.clientWidth
    - (parseFloat(navStyle.paddingLeft) || 0)
    - (parseFloat(navStyle.paddingRight) || 0);
  if(available <= 0) return;
  const widths = tabs.map(tab=>tab.getBoundingClientRect().width || tab.offsetWidth || 0);
  const total = widths.reduce((sum, width, idx)=>sum + width + (idx ? gap : 0), 0);
  if(total <= available + 1) return;
  more.classList.add("show");
  const moreWidth = (moreBtn && moreBtn.getBoundingClientRect().width) || 88;
  const budget = Math.max(0, available - moreWidth - gap);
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

/* ---------- 学期切换 / 教学周 ---------- */
function currentSemesterEntry(){
  return (state.SEMESTER.list||[]).find(item=>item.id === state.SEMESTER.current) || null;
}
function applySemesterChrome(){
  const select = $("#semester-select");
  select.innerHTML = (state.SEMESTER.list||[]).map(item=>`
    <option value="${esc(item.id)}" ${item.id===state.SEMESTER.current?"selected":""}>
      ${esc(item.display_name||item.id)}${item.active?"（活跃）":""}</option>`).join("");
  const entry = currentSemesterEntry();
  const week = entry ? entry.teaching_week : null;
  const badgeEl = $("#teaching-week");
  if(entry && week !== null && week !== undefined){
    badgeEl.style.display = "";
    badgeEl.textContent = week > 0 ? `第 ${week} 教学周` : "未开学";
  }else{
    badgeEl.style.display = "none";
  }
  const banner = $("#readonly-banner");
  if(READ_ONLY()){
    banner.style.display = "";
    banner.innerHTML = `历史学期「${esc(entry?entry.display_name:state.SEMESTER.current)}」为只读视图：冲刺、DDL、热力图、模考等仅展示该学期数据；切回活跃学期后才可写入。`;
  }else{
    banner.style.display = "none";
    banner.innerHTML = "";
  }
}
async function loadSemesters(){
  const data = await api("/api/semesters");
  state.SEMESTER.active = data.active || "";
  state.SEMESTER.list = data.semesters || [];
  if(!state.SEMESTER.current || !state.SEMESTER.list.some(item=>item.id===state.SEMESTER.current)){
    state.SEMESTER.current = state.SEMESTER.active;
  }
  applySemesterChrome();
  return data;
}
async function switchSemester(semesterId){
  state.SEMESTER.current = semesterId;
  applySemesterChrome();
  const activeTab = document.querySelector("#tabs .tab.active");
  const name = activeTab ? activeTab.dataset.tab : "today";
  switchTab(name);
  toast(READ_ONLY() ? "已切换到历史学期（只读）" : "已切换到活跃学期");
}
$("#semester-select").onchange = event=>switchSemester(event.target.value);

function openSemesterConfig(){
  const entry = currentSemesterEntry() || {};
  showModal("学期设置", `
    <div class="form-grid" style="grid-template-columns:1fr">
      <section>
        <h3>当前学期：${esc(entry.display_name || state.SEMESTER.current)}</h3>
        <div class="field"><label>显示名称</label>
          <input id="sem-name" value="${esc(entry.display_name||"")}"></div>
        <div class="field"><label>开学日期（可选，用于教学周徽标）</label>
          <input id="sem-start" placeholder="YYYY-MM-DD" value="${esc(entry.start_date||"")}"></div>
        <div class="actions">
          <button class="btn primary" id="sem-save">保存</button>
          ${entry.active?"":`<button class="btn" id="sem-activate">设为活跃学期</button>`}
        </div>
      </section>
      <section>
        <h3>新建学期</h3>
        <div class="field"><label>学期标识</label>
          <input id="new-sem-id" placeholder="例如 2026-2027-spring"></div>
        <div class="field"><label>显示名称</label>
          <input id="new-sem-name" placeholder="例如 2026-2027 春季学期"></div>
        <div class="field"><label>开学日期（可选）</label>
          <input id="new-sem-start" placeholder="YYYY-MM-DD"></div>
        <div class="actions"><button class="btn" id="sem-create">创建学期</button></div>
      </section>
    </div>
    <p class="meta" style="margin-top:8px">历史学期只读；课程的物理目录按 <code>courses/&lt;semester&gt;/&lt;course&gt;/</code> 隔离，旧路径可兼容读取。</p>`);
  const save = $("#sem-save");
  if(save) save.onclick = async ()=>{
    try{
      await api("/api/semesters/update",{method:"POST",body:JSON.stringify({
        id: state.SEMESTER.current, display_name: $("#sem-name").value.trim(),
        start_date: $("#sem-start").value.trim()})});
      closeModal(); await loadSemesters(); toast("学期设置已保存");
    }catch(err){ toast(err.message); }
  };
  const activate = $("#sem-activate");
  if(activate) activate.onclick = async ()=>{
    try{
      await api("/api/semesters/active",{method:"POST",
        body:JSON.stringify({id:state.SEMESTER.current})});
      closeModal(); await loadSemesters(); switchSemester(state.SEMESTER.active);
      toast("已设为活跃学期");
    }catch(err){ toast(err.message); }
  };
  const create = $("#sem-create");
  if(create) create.onclick = async ()=>{
    const id = $("#new-sem-id").value.trim();
    if(!id){ toast("请填写学期标识"); return; }
    try{
      await api("/api/semesters/register",{method:"POST",body:JSON.stringify({
        id, display_name: $("#new-sem-name").value.trim(),
        start_date: $("#new-sem-start").value.trim()})});
      closeModal(); await loadSemesters(); await switchSemester(id);
      toast("学期已创建");
    }catch(err){ toast(err.message); }
  };
}
$("#semester-config").onclick = openSemesterConfig;

/* ---------- 健康监控 ---------- */
const HEALTH_LABELS = {healthy:"正常", degraded:"需关注", stale:"未上报", error:"异常"};
function healthBadgeClass(status){
  return status === "healthy" ? "green"
    : status === "error" ? "red"
    : status === "degraded" ? "amber" : "slate";
}
const DAEMON_HEARTBEAT_LABEL_SUFFIXES = [
  ["_Bot_Tray", "托盘守护"],
  ["_Notes_Watcher", "笔记精编监听"],
  ["_Morning_Brief", "每日早报"],
];
const DAEMON_HEARTBEAT_STATUS = {
  healthy: ["green", "健康"],
  stale: ["amber", "延迟"],
  error: ["red", "异常"],
};
let DAEMON_HEARTBEATS = null;
let DAEMON_HEARTBEATS_AUTH = false;
function daemonHeartbeatLabel(id){
  const text = String(id || "");
  const hit = DAEMON_HEARTBEAT_LABEL_SUFFIXES.find(row=>text.endsWith(row[0]));
  return hit ? hit[1] : text;
}
function daemonHeartbeatFallback(message){
  return {
    ok: true, available: false, source: "fallback",
    expected: [], daemon_labels: {}, daemons: [],
    summary: {total: 0, healthy: 0, stale: 0, error: 0},
    message: message || "心跳文件尚未生成",
  };
}
function daemonHeartbeatBody(data){
  const info = data || daemonHeartbeatFallback();
  const daemons = Array.isArray(info.daemons) ? info.daemons : [];
  const expected = Array.isArray(info.expected) ? info.expected : [];
  const byId = {};
  daemons.forEach(d=>{ if(d && d.id) byId[d.id] = d; });
  const ids = expected.slice();
  daemons.forEach(d=>{ if(d && d.id && ids.indexOf(d.id) < 0) ids.push(d.id); });
  const summary = info.summary || {};
  const headMeta = info.available
    ? `健康 ${Number(summary.healthy || 0)} / 延迟 ${Number(summary.stale || 0)} / 异常 ${Number(summary.error || 0)}${info.updated_at ? " · 更新 " + fmtWhen(info.updated_at) : ""}`
    : (info.message || "心跳文件尚未生成");
  const authHint = DAEMON_HEARTBEATS_AUTH
    ? `<button class="auth-hint" type="button" data-auth-reconnect="heartbeats">未鉴权 / 点击自动重连</button>`
    : "";
  const head = `<div class="daemon-hb-head"><b>后台守护心跳</b><span class="meta">${esc(headMeta)}</span><span class="spacer"></span>${authHint}<button class="btn ghost small" type="button" data-daemon-refresh>刷新</button></div>`;
  if(!ids.length){
    return `${head}<div class="empty" style="padding:8px 0">暂无守护心跳记录</div>`;
  }
  const rows = ids.map(id=>{
    const d = byId[id];
    const label = (d && d.label) || (info.daemon_labels && info.daemon_labels[id]) || daemonHeartbeatLabel(id);
    if(!d || d.missing){
      const hint = (info.available && d) ? "尚未收到该任务心跳" : "心跳文件尚未生成";
      return `<div class="daemon-hb-row" data-daemon-id="${esc(id)}"><div class="daemon-hb-main"><b>${esc(label)}</b> <span class="meta">${esc(id)}</span><div class="daemon-hb-sum">${esc(hint)}</div></div>${badge("slate","未上报")}</div>`;
    }
    const meta = DAEMON_HEARTBEAT_STATUS[d.status] || ["slate", d.status || "未知"];
    const parts = [];
    parts.push(d.last_run_at ? fmtWhen(d.last_run_at) : "从未上报");
    if(d.age_sec !== null && d.age_sec !== undefined) parts.push(String(d.age_sec) + "s 前");
    if(Number(d.duration_ms || 0) > 0) parts.push(String(d.duration_ms) + "ms");
    const interval = Number(d.next_expected_interval_sec || 0);
    if(interval > 0) parts.push("周期 " + (interval >= 3600 ? Math.round(interval / 3600) + "h" : interval >= 60 ? Math.round(interval / 60) + "m" : interval + "s"));
    return `<div class="daemon-hb-row" data-daemon-id="${esc(id)}" data-daemon-status="${esc(d.status || "")}"><div class="daemon-hb-main"><div><b>${esc(label)}</b> <span class="meta">${esc(id)} · ${esc(parts.join(" · "))}</span></div><div class="daemon-hb-sum">${esc(d.summary || "—")}</div></div>${badge(meta[0], meta[1])}</div>`;
  }).join("");
  return `${head}<div>${rows}</div>`;
}
function daemonHeartbeatsHtml(data){
  return `<section class="daemon-hb-card" id="daemon-heartbeats-card" aria-label="后台守护心跳"><div data-daemon-heartbeats>${daemonHeartbeatBody(data)}</div></section>`;
}
function renderDaemonHeartbeatCards(){
  document.querySelectorAll("[data-daemon-heartbeats]").forEach(box=>{
    box.innerHTML = daemonHeartbeatBody(DAEMON_HEARTBEATS || daemonHeartbeatFallback());
  });
}
async function loadDaemonHeartbeats(){
  let ok = false;
  try{
    DAEMON_HEARTBEATS = await api("/api/daemons/heartbeats");
    DAEMON_HEARTBEATS_AUTH = false;
    ok = true;
  }catch(err){
    if(isAuthError(err) && hasCachedDaemonHeartbeats()){
      DAEMON_HEARTBEATS_AUTH = true;
      if(!DAEMON_HEARTBEATS){
        const snap = readHomeSnapshot();
        if(snap && snap.daemons && typeof snap.daemons === "object"){
          DAEMON_HEARTBEATS = snap.daemons;
        }
      }
      renderDaemonHeartbeatCards();
      return DAEMON_HEARTBEATS || daemonHeartbeatFallback();
    }
    DAEMON_HEARTBEATS_AUTH = false;
    DAEMON_HEARTBEATS = daemonHeartbeatFallback("守护心跳暂不可用：" + ((err && err.message) || "请求失败"));
  }
  if(ok) writeHomeSnapshot({daemons: DAEMON_HEARTBEATS});
  renderDaemonHeartbeatCards();
  return DAEMON_HEARTBEATS;
}
document.addEventListener("click", event=>{
  const target = event.target;
  const btn = target && target.closest ? target.closest("[data-daemon-refresh]") : null;
  if(!btn) return;
  event.preventDefault();
  loadDaemonHeartbeats();
});
document.addEventListener("click", event=>{
  const target = event.target;
  const btn = target && target.closest ? target.closest("[data-auth-reconnect]") : null;
  if(!btn) return;
  event.preventDefault();
  event.stopPropagation();
  reconnectAuth(btn);
});
let WEAKNESS_SUMMARY = null;
let WEAKNESS_SUBJECT = "";
let WEAKNESS_COLLAPSED = false;
function weaknessFallback(message){
  return {ok:true, available:false, source:"fallback", subjects:[],
    summary:{subjects:0, weak_points:0}, message: message || "暂无薄弱点数据"};
}
function weaknessSubjectId(subject, index){
  return String((subject && (subject.id || subject.course_slug || subject.course_id || subject.name)) || ("subject-" + index));
}
function weaknessCardBody(data){
  const info = data || weaknessFallback();
  const subjects = Array.isArray(info.subjects) ? info.subjects.filter(s=>s && Array.isArray(s.weak_points)) : [];
  if(!info.available || !subjects.length){
    return `<div class="weakness-empty">${esc(info.message || "暂无模考或错题薄弱点数据")}</div>`;
  }
  let selected = null;
  subjects.forEach((subject, index)=>{
    const id = weaknessSubjectId(subject, index);
    if(!selected && (!WEAKNESS_SUBJECT || WEAKNESS_SUBJECT === id)) selected = subject;
  });
  if(!selected) selected = subjects[0];
  WEAKNESS_SUBJECT = weaknessSubjectId(selected, Math.max(0, subjects.indexOf(selected)));
  const tabs = subjects.map((subject, index)=>{
    const id = weaknessSubjectId(subject, index);
    const name = subject.name || subject.course_name || subject.course_slug || "科目";
    return `<button type="button" class="weakness-subject-btn${id === WEAKNESS_SUBJECT ? " active" : ""}"
      data-weakness-subject="${esc(id)}">${esc(name)}</button>`;
  }).join("");
  const points = (selected.weak_points || []).map(point=>{
    const label = point.label || point.kp || "知识点";
    const wrong = Number(point.wrong_count || 0);
    const acc = (point.accuracy_percent !== null && point.accuracy_percent !== undefined)
      ? `<span class="meta">正确率 ${esc(String(point.accuracy_percent))}%</span>` : "";
    const note = point.mistake_summary || point.quick_note || "暂无速查要点";
    const last = point.last_practiced_at ? `<div class="weakness-meta">最近练习 ${esc(fmtWhen(point.last_practiced_at))}</div>` : "";
    return `<div class="weakness-item" data-weakness-kp="${esc(label)}">
      <div class="weakness-item-head"><b>${esc(label)}</b>
        <span class="weakness-badge">${badge("red", "错 " + wrong + " 次")}</span>${acc}</div>
      <div class="weakness-note">${esc(note)}</div>${last}
    </div>`;
  }).join("");
  return `<div class="weakness-subjects" role="tablist" aria-label="按科目筛选">${tabs}</div>
    <div class="weakness-list">${points || `<div class="weakness-empty">该科目暂无薄弱点</div>`}</div>`;
}
function renderWeaknessCard(){
  const body = $("#weakness-body");
  if(!body) return;
  const info = WEAKNESS_SUMMARY || weaknessFallback();
  const sub = $("#weakness-sub");
  if(sub){
    const summary = info.summary || {};
    if(info.available){
      sub.textContent = `${Number(summary.subjects || 0)} 科 · ${Number(summary.weak_points || 0)} 个薄弱点${info.updated_at ? " · 更新 " + fmtWhen(info.updated_at) : ""}`;
    }else{
      // 空态提示只在卡片正文渲染一次，避免副标题与正文重复显示同一句话。
      sub.textContent = info.source === "fallback" ? "暂不可用" : "暂无记录";
    }
  }
  const toggle = $("#weakness-toggle");
  if(toggle){
    toggle.textContent = WEAKNESS_COLLAPSED ? "展开" : "收起";
    toggle.setAttribute("aria-expanded", WEAKNESS_COLLAPSED ? "false" : "true");
    toggle.onclick = ()=>{ WEAKNESS_COLLAPSED = !WEAKNESS_COLLAPSED; renderWeaknessCard(); };
  }
  body.style.display = WEAKNESS_COLLAPSED ? "none" : "";
  body.innerHTML = weaknessCardBody(info);
  body.querySelectorAll("[data-weakness-subject]").forEach(btn=>{
    btn.onclick = ()=>{ WEAKNESS_SUBJECT = btn.dataset.weaknessSubject || ""; renderWeaknessCard(); };
  });
}
async function loadWeaknessSummary(){
  let ok = false;
  try{
    WEAKNESS_SUMMARY = await api("/api/study/weakness_summary");
    ok = true;
  }catch(err){
    WEAKNESS_SUMMARY = weaknessFallback("考前速查暂不可用：" + ((err && err.message) || "请求失败"));
  }
  if(ok) writeHomeSnapshot({weakness: WEAKNESS_SUMMARY});
  renderWeaknessCard();
  return WEAKNESS_SUMMARY;
}
const HOME_SNAPSHOT_KEY = "folioforge_home_snapshot_v1";
function readHomeSnapshot(){
  try{
    if(typeof localStorage === "undefined") return null;
    const raw = localStorage.getItem(HOME_SNAPSHOT_KEY);
    if(!raw) return null;
    const data = JSON.parse(raw);
    return data && typeof data === "object" ? data : null;
  }catch(err){ return null; }
}
function writeHomeSnapshot(patch){
  try{
    if(typeof localStorage === "undefined") return;
    const current = readHomeSnapshot() || {};
    const next = Object.assign({}, current, patch || {}, {saved_at: Date.now()});
    localStorage.setItem(HOME_SNAPSHOT_KEY, JSON.stringify(next));
  }catch(err){ /* 隐私模式或配额不足时静默降级 */ }
}
function isAuthError(err){
  if(!err) return false;
  if(Number(err.status) === 401) return true;
  if(String(err.code || "") === "unauthorized") return true;
  return /需要 Web Token|unauthorized/i.test(String(err.message || ""));
}
function ddlTodayCard(){
  if(typeof $ !== "function") return null;
  const box = $("#today-ddls");
  return box && box.closest ? box.closest(".card") : null;
}
function affairsCard(){
  if(typeof $ !== "function") return null;
  const body = $("#affairs-body");
  if(!body) return null;
  return (body.querySelector && body.querySelector(".card")) || body;
}
function ensureAuthHint(card, key){
  if(!card || !card.querySelector) return null;
  const hd = card.querySelector(".card-hd") || card;
  let actions = hd.querySelector ? hd.querySelector(".actions") : null;
  if(!actions){
    if(typeof document === "undefined" || !document.createElement) return null;
    actions = document.createElement("div");
    actions.className = "actions";
    actions.style.marginLeft = "auto";
    hd.appendChild(actions);
  }
  let hint = actions.querySelector ? actions.querySelector("[data-auth-reconnect]") : null;
  if(!hint){
    if(typeof document === "undefined" || !document.createElement) return null;
    hint = document.createElement("button");
    hint.type = "button";
    hint.className = "auth-hint";
    hint.setAttribute("data-auth-reconnect", String(key || "1"));
    hint.textContent = "未鉴权 / 点击自动重连";
    actions.appendChild(hint);
  }
  return hint;
}
function showAuthHint(cardOrSelector, key){
  const card = typeof cardOrSelector === "string"
    ? (typeof $ === "function" ? $(cardOrSelector) : null) : cardOrSelector;
  const hint = ensureAuthHint(card, key);
  if(hint){
    hint.disabled = false;
    hint.classList.remove("is-busy");
    hint.textContent = "未鉴权 / 点击自动重连";
  }
  return hint;
}
function hideAuthHint(cardOrSelector){
  const card = typeof cardOrSelector === "string"
    ? (typeof $ === "function" ? $(cardOrSelector) : null) : cardOrSelector;
  if(!card || !card.querySelectorAll) return;
  card.querySelectorAll("[data-auth-reconnect]").forEach(node=>{
    if(node && node.parentNode) node.parentNode.removeChild(node);
    else if(node && node.remove) node.remove();
  });
}
function hasCachedAffairs(){
  const snap = readHomeSnapshot();
  if(snap && ((snap.affairs && typeof snap.affairs === "object") ||
      (snap.today && snap.today.affairs && typeof snap.today.affairs === "object"))) return true;
  return Boolean((typeof state.LAST_AFFAIRS !== "undefined" && state.LAST_AFFAIRS) ||
    (typeof state.AFFAIRS_DATA !== "undefined" && state.AFFAIRS_DATA));
}
function hasCachedDaemonHeartbeats(){
  const snap = readHomeSnapshot();
  if(snap && snap.daemons && typeof snap.daemons === "object") return true;
  return Boolean((typeof DAEMON_HEARTBEATS !== "undefined" && DAEMON_HEARTBEATS && DAEMON_HEARTBEATS.source !== "fallback"));
}
let AUTH_RECONNECTING = false;
async function reconnectAuth(btn){
  if(AUTH_RECONNECTING) return;
  AUTH_RECONNECTING = true;
  const buttons = (typeof document !== "undefined" && document.querySelectorAll)
    ? Array.from(document.querySelectorAll("[data-auth-reconnect]")) : [];
  buttons.forEach(node=>{
    if(node === btn || !btn){
      node.disabled = true;
      node.classList.add("is-busy");
      node.textContent = "自动重连中…";
    }
  });
  try{
    const token = await localBootstrapToken();
    const active = (typeof document !== "undefined" && document.querySelector)
      ? document.querySelector("#tabs .tab.active") : null;
    const tasks = [loadHealth(), loadDaemonHeartbeats(), refreshTodayCore()];
    const affairsActive = (typeof state.AFFAIRS_DATA !== "undefined" && state.AFFAIRS_DATA) ||
      (active && active.dataset && active.dataset.tab === "affairs");
    if(affairsActive) tasks.push(state.loaders.loadAffairs());
    await Promise.allSettled(tasks.map(task=>Promise.resolve(task).catch(err=>null)));
    const still = (typeof document !== "undefined" && document.querySelector)
      ? document.querySelector("[data-auth-reconnect]") : null;
    if(still){
      toast(token ? "自动重连未完全成功，请稍后重试"
        : "自动重连失败：请在手机端重新扫码配对或检查访问令牌");
    }else{
      toast(token ? "已自动补全本机访问令牌并重新连接" : "已重新连接");
    }
  }finally{
    AUTH_RECONNECTING = false;
    buttons.forEach(node=>{
      if(node && node.isConnected !== false){
        node.disabled = false;
        node.classList.remove("is-busy");
        node.textContent = "未鉴权 / 点击自动重连";
      }
    });
  }
}
function applyInfoFeedSummary(data, reason){
  if(!data || typeof data !== "object") return;
  const counts = data.counts || {};
  const unread = Math.max(0, Number(counts.unread || 0));
  try{ setTabBadge("info_feed", unread); }catch(err){}
  try{
    document.dispatchEvent(new CustomEvent("folioforge:info-feed-refresh", {
      detail: {counts, unread_items: data.unread_items || [], reason: reason || ""}
    }));
  }catch(err){}
}
function hydrateHomeFromCache(){
  const snap = readHomeSnapshot();
  if(!snap) return false;
  const today = (snap.today && typeof snap.today === "object") ? snap.today : {};
  const overview = snap.overview || today.overview;
  const affairs = snap.affairs || today.affairs;
  const timetable = snap.timetable || today.timetable;
  if(overview && typeof overview === "object") state.LAST_OVERVIEW = overview;
  if(affairs && typeof affairs === "object") state.LAST_AFFAIRS = affairs;
  if(timetable && typeof timetable === "object") state.TIMETABLE = timetable;
  if(state.LAST_OVERVIEW){
    try{ renderOnboarding(state.LAST_OVERVIEW); }catch(err){}
    try{ state.loaders.renderSprintCard(state.LAST_OVERVIEW); state.loaders.renderExamCard(state.LAST_OVERVIEW); }catch(err){}
  }
  if(state.LAST_AFFAIRS){
    try{ state.loaders.renderTodayDdls(state.LAST_AFFAIRS); }catch(err){}
  }
  if(state.TIMETABLE){
    try{ state.loaders.renderTodayTimetable(); state.loaders.renderTimetableBody(); }catch(err){}
  }
  if(state.LAST_OVERVIEW){ try{ state.loaders.renderOverviewKpis(); }catch(err){} }
  if(snap.daemons && typeof snap.daemons === "object"){
    DAEMON_HEARTBEATS = snap.daemons;
    try{ renderDaemonHeartbeatCards(); }catch(err){}
  }
  if(snap.weakness && typeof snap.weakness === "object"){
    WEAKNESS_SUMMARY = snap.weakness;
    try{ renderWeaknessCard(); }catch(err){}
  }
  if(snap.health && typeof snap.health === "object"){ state.HEALTH = snap.health; }
  if(snap.info_feed && typeof snap.info_feed === "object"){
    try{ applyInfoFeedSummary(snap.info_feed, "cache"); }catch(err){}
  }
  try{ state.loaders.renderHealthBrief(); }catch(err){}
  return true;
}
let TODAY_BUNDLE_PROMISE = null;
function normalizeTodayBundle(payload){
  const bundle = (payload && typeof payload === "object") ? payload : {};
  return {
    ok: bundle.ok !== false,
    overview: (bundle.overview && typeof bundle.overview === "object") ? bundle.overview : null,
    affairs: (bundle.affairs && typeof bundle.affairs === "object") ? bundle.affairs : null,
    timetable: (bundle.timetable && typeof bundle.timetable === "object") ? bundle.timetable : null
  };
}
function fetchTodayBundle(){
  if(TODAY_BUNDLE_PROMISE) return TODAY_BUNDLE_PROMISE;
  TODAY_BUNDLE_PROMISE = (async ()=>{
    try{
      return normalizeTodayBundle(await api("/api/today"));
    }catch(err){
      const settled = await Promise.allSettled([
        api("/api/overview"), api("/api/affairs"), api("/api/timetable")
      ]);
      const bundle = {
        ok: settled.some(item=>item.status === "fulfilled"),
        overview: settled[0].status === "fulfilled" ? settled[0].value : null,
        affairs: settled[1].status === "fulfilled" ? settled[1].value : null,
        timetable: settled[2].status === "fulfilled" ? settled[2].value : null
      };
      if(!bundle.ok) throw err;
      return bundle;
    }
  })().finally(()=>{ TODAY_BUNDLE_PROMISE = null; });
  return TODAY_BUNDLE_PROMISE;
}
function applyTodayBundle(bundle){
  const data = normalizeTodayBundle(bundle);
  let changed = false;
  if(data.overview){ state.LAST_OVERVIEW = data.overview; changed = true; }
  if(data.affairs){ state.LAST_AFFAIRS = data.affairs; changed = true; }
  if(data.timetable){ state.TIMETABLE = data.timetable; changed = true; }
  if(!changed) return data;
  writeHomeSnapshot({
    overview: state.LAST_OVERVIEW,
    affairs: state.LAST_AFFAIRS,
    timetable: state.TIMETABLE,
    today: {ok: true, overview: state.LAST_OVERVIEW, affairs: state.LAST_AFFAIRS, timetable: state.TIMETABLE}
  });
  try{ if(state.LAST_OVERVIEW){ renderOnboarding(state.LAST_OVERVIEW); state.loaders.renderSprintCard(state.LAST_OVERVIEW); state.loaders.renderExamCard(state.LAST_OVERVIEW); } }catch(err){}
  try{ if(state.LAST_AFFAIRS) state.loaders.renderTodayDdls(state.LAST_AFFAIRS); }catch(err){}
  try{ if(state.TIMETABLE){ state.loaders.renderTodayTimetable(); state.loaders.renderTimetableBody(); } }catch(err){}
  try{ state.loaders.renderOverviewKpis(); }catch(err){}
  try{ state.loaders.renderHealthBrief(); }catch(err){}
  if(data.affairs){ try{ hideAuthHint(ddlTodayCard()); }catch(err){} }
  return data;
}
async function refreshTodayCore(){
  return applyTodayBundle(await fetchTodayBundle());
}
async function refreshHomeFastData(reason){
  // 所有首屏接口完全并行发出（健康、资讯未读、守护心跳、考前速查、今日概览/课表/DDL），不阻塞本地快照渲染。
  const tasks = [
    state.loaders.checkService(),
    state.loaders.refreshInfoFeedUnread(reason),
    loadDaemonHeartbeats(),
    loadWeaknessSummary(),
    refreshTodayCore()
  ].map(task=>Promise.resolve(task).catch(()=>null));
  return Promise.allSettled(tasks);
}
function renderHealthStrip(data){
  if(data) state.HEALTH = data;
  state.loaders.renderHealthBrief();
}
async function openHealthDrawer(){
  if(!state.HEALTH){ try{ await loadHealth(); }catch(err){} }
  let heartbeats = DAEMON_HEARTBEATS || daemonHeartbeatFallback();
  try{ heartbeats = await loadDaemonHeartbeats(); }
  catch(err){ heartbeats = DAEMON_HEARTBEATS || daemonHeartbeatFallback(); }
  if(!state.HEALTH){ toast("健康数据暂不可用，请稍后重试"); return; }
  openDrawer("系统健康监控", `
    <p class="sub">${esc(state.HEALTH.label||"")} · 正常 ${state.HEALTH.healthy}/${state.HEALTH.total}；
      探针数量随已启用插件动态增减。</p>
    ${(state.HEALTH.items||[]).map(item=>`
      <div class="item">
        <div class="title">${esc(item.label)}
          ${badge(healthBadgeClass(item.status), HEALTH_LABELS[item.status]||item.status)}
          ${item.scope==="plugin"?badge("violet","插件 · "+(item.plugin_name||item.plugin_id)):badge("slate","宿主")}</div>
        <div class="meta">${esc(item.summary||"")}</div>
        <div class="health-metrics">
          ${Object.entries(item.metrics||{}).map(([key,value])=>
            `<span>${esc(key)}：${esc(String(value))}</span>`).join("")}
          ${item.last_at?`<span>心跳：${esc(item.last_at)}</span>`:""}
        </div>
      </div>`).join("")}
    ${daemonHeartbeatsHtml(heartbeats)}
    <div class="actions"><button class="btn small" id="health-refresh">刷新</button></div>`);
  const refresh = $("#health-refresh");
  if(refresh) refresh.onclick = async ()=>{
    await Promise.all([loadHealth(), loadDaemonHeartbeats()]);
    openHealthDrawer();
  };
}
async function loadHealth(){
  try{
    state.HEALTH = await api("/api/v1/health");
    state.HEALTH_STATE = "ok";
    hideAuthHint($("#overview-health"));
    const status = $("#service-status");
    const text = $("#service-status-text");
    status.classList.toggle("warn", state.HEALTH.status === "degraded");
    status.classList.toggle("error", state.HEALTH.status === "error");
    status.classList.remove("offline");
    text.textContent = `${state.HEALTH.label||"系统"} · ${state.HEALTH.healthy}/${state.HEALTH.total}`;
    renderHealthStrip(state.HEALTH);
  }catch(err){
    const status = $("#service-status");
    const text = $("#service-status-text");
    const authFailed = isAuthError(err);
    if(status){
      status.classList.add("offline");
      if(authFailed) status.classList.add("auth-required"); else status.classList.remove("auth-required");
    }
    if(text) text.textContent = authFailed ? "未鉴权" : "本地";
    state.HEALTH_STATE = authFailed ? "auth" : "offline";
    if(authFailed) showAuthHint($("#overview-health"), "health");
    state.loaders.renderHealthBrief();
  }
}
$("#service-status").onclick = openHealthDrawer;
setInterval(()=>{ loadHealth(); }, 60000);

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

/* ---------- 跨学期全域统一搜索 ---------- */
const GSEARCH_FILTERS = [
  ["all", "全部"], ["notes", "讲义砖块"], ["ddl", "DDL"],
  ["info_feed", "信息流"], ["clips", "剪藏"], ["questions", "题库"],
  ["habits", "习惯"]
];
function highlightQuery(text, query){
  const source = String(text == null ? "" : text);
  const needle = String(query || "").trim();
  if(!needle) return esc(source);
  const lower = source.toLowerCase();
  const target = needle.toLowerCase();
  let out = "", cursor = 0;
  while(true){
    const pos = lower.indexOf(target, cursor);
    if(pos < 0){ out += esc(source.slice(cursor)); break; }
    out += esc(source.slice(cursor, pos)) +
      `<mark class="gs-mark">${esc(source.slice(pos, pos + target.length))}</mark>`;
    cursor = pos + target.length;
  }
  return out;
}
function searchSourceBadgeTone(type){
  return ({lecture:"blue", brick:"violet", material:"slate", ddl:"amber",
    info_feed:"teal", clip:"slate", habit:"green", question:"violet"})[type] || "slate";
}
function collectSearchSections(data, filterId){
  const sections = (data.sections || []).filter(section=>
    filterId === "all" || section.category === filterId);
  if((data.sections || []).length) return sections;
  const byType = {};
  (data.groups || []).forEach(group=>(group.items || []).forEach(item=>{
    const type = item.source_type || item.type || "material";
    if(!byType[type]){
      byType[type] = {source_type:type, label:item.source_label || type,
        category:item.category || "notes", items:[]};
    }
    byType[type].items.push(item);
  }));
  return Object.values(byType).filter(section=>
    filterId === "all" || section.category === filterId);
}
function searchJumpSelectors(item){
  const anchor = item.anchor || {};
  const type = item.source_type || item.type || "";
  if(type === "ddl") return `[data-ddl-id="${anchor.id != null ? anchor.id : item.id}"]`;
  if(type === "info_feed") return `[data-item-id="${anchor.id || item.id}"]`;
  if(type === "clip") return `[data-clip="${anchor.id || item.id}"]`;
  if(type === "habit") return `[data-habit="${anchor.id || item.id}"]`;
  if(type === "question") return `[data-qid="${anchor.question_id || item.id}"]`;
  return "";
}
function flashSearchTarget(node){
  if(!node) return false;
  if(node.tagName === "DETAILS") node.open = true;
  const details = node.closest("details");
  if(details) details.open = true;
  node.classList.add("search-hit-flash");
  try{ node.scrollIntoView({block:"center", behavior:"smooth"}); }
  catch(e){ node.scrollIntoView(); }
  setTimeout(()=>node.classList.remove("search-hit-flash"), 2800);
  return true;
}
function waitForSearchTarget(selector, tries){
  const remaining = tries == null ? 24 : tries;
  if(!selector) return;
  const node = document.querySelector(selector);
  if(node){ flashSearchTarget(node); return; }
  if(remaining <= 0) return;
  setTimeout(()=>waitForSearchTarget(selector, remaining - 1), 150);
}
async function navigateSearchResult(item, semesterId){
  if(!item) return;
  if(semesterId && semesterId !== state.SEMESTER.current){
    try{ await switchSemester(semesterId); }catch(err){ toast(err.message); }
  }
  const anchor = item.anchor || {};
  const type = item.source_type || item.type || "";
  const tab = anchor.tab || ({lecture:"notes", brick:"board", question:"exam",
    ddl:"affairs", info_feed:"info_feed", clip:"clips", habit:"habits"}[type] || "today");
  closeModal();
  if(type === "material"){
    openMaterial({kind:anchor.kind || item.kind || "file",
      url:anchor.url || item.url || "", name:item.title});
    return;
  }
  if(type === "lecture" || type === "brick"){
    if(anchor.course && anchor.stem){
      if(hasTab("notes")) switchTab("notes");
      openLecture(anchor.course + "|" + anchor.stem);
    }else{
      toast("该讲次暂无可预览的讲义");
    }
    return;
  }
  if(tab === "affairs") setAffairsView("list");
  if(!hasTab(tab)){
    toast("对应插件尚未启用，请先在插件中心启用后查看");
    return;
  }
  switchTab(tab);
  const selector = searchJumpSelectors(item);
  if(selector) setTimeout(()=>waitForSearchTarget(selector), 120);
  else toast("已跳转到「" + (item.source_label || tab) + "」");
}
function openGlobalSearch(){
  showModal("跨学期全局搜索", `
    <div class="parse-zone">
      <div class="gsearch-bar">
        <input type="search" id="gsearch-input" placeholder="搜索讲次、知识砖、DDL、资讯、剪藏、题库…（Ctrl/⌘ + K）">
        <span class="gsearch-kbd">↑↓ 选择 · Enter 打开 · Esc 关闭</span>
      </div>
      <div class="gsearch-filters" id="gsearch-filters"></div>
      <div id="gsearch-results"><div class="empty">输入关键词开始全域检索。</div></div>
    </div>`);
  const input = $("#gsearch-input");
  const box = $("#gsearch-results");
  const filterBox = $("#gsearch-filters");
  let timer = null, activeFilter = "all", lastData = null;
  let flatRows = [], cursor = -1, requestSeq = 0;
  const renderFilters = data=>{
    const counts = {};
    ((data && data.categories) || []).forEach(cat=>{ counts[cat.id] = cat.count || 0; });
    const defs = GSEARCH_FILTERS.filter(([id])=>id !== "habits" || counts.habits > 0);
    filterBox.innerHTML = defs.map(([id, label])=>`
      <button type="button" class="gsearch-filter ${id === activeFilter ? "active" : ""}"
        data-gfilter="${id}">${esc(label)}<span class="count">${Number(counts[id] || 0)}</span></button>`).join("");
    filterBox.querySelectorAll("[data-gfilter]").forEach(btn=>{
      btn.onclick = ()=>{ activeFilter = btn.dataset.gfilter; cursor = -1; renderResults(); };
    });
  };
  const renderResults = ()=>{
    if(!lastData) return;
    renderFilters(lastData);
    const q = input.value.trim();
    const sections = collectSearchSections(lastData, activeFilter);
    flatRows = [];
    if(!sections.length){
      box.innerHTML = `<div class="empty">${activeFilter === "all"
        ? "没有匹配结果。" : "当前分类下没有匹配结果，可切换到「全部」查看。"}</div>`;
      return;
    }
    box.innerHTML = sections.map(section=>`
      <div class="gsearch-section-hd">
        ${badge(searchSourceBadgeTone(section.source_type), section.label || section.source_type)}
        <span class="hint">${(section.items || []).length} 条</span>
      </div>
      ${(section.items || []).map(item=>{
        const idx = flatRows.length;
        flatRows.push(item);
        const tags = (item.tags || []).filter(Boolean).slice(0, 4);
        return `<div class="gsearch-result" data-gsidx="${idx}">
          <div class="title">${highlightQuery(item.title, q)}
            ${badge(searchSourceBadgeTone(item.source_type), item.source_label || item.source_type)}
            ${item.course_name ? badge("slate", item.course_name) : ""}</div>
          ${item.snippet ? `<div class="gsearch-snippet">${highlightQuery(item.snippet, q)}</div>` : ""}
          <div class="meta">${esc(item.meta || "")}</div>
          ${tags.length ? `<div class="gsearch-tags">${tags.map(tag=>badge("slate", "#" + tag)).join("")}</div>` : ""}
        </div>`;
      }).join("")}`).join("");
    const nodes = Array.from(box.querySelectorAll(".gsearch-result"));
    const paintCursor = ()=>{
      nodes.forEach((node, idx)=>node.classList.toggle("active", idx === cursor));
      if(cursor >= 0 && nodes[cursor]) nodes[cursor].scrollIntoView({block:"nearest"});
    };
    const openRow = idx=>{
      const item = flatRows[idx];
      if(!item) return;
      navigateSearchResult(item, item.semester_id || "");
    };
    nodes.forEach((node, idx)=>{
      node.onmouseenter = ()=>{ cursor = idx; paintCursor(); };
      node.onclick = ()=>openRow(Number(node.dataset.gsidx));
    });
    input.onkeydown = event=>{
      if(!flatRows.length) return;
      if(event.key === "ArrowDown"){
        event.preventDefault();
        cursor = Math.min(flatRows.length - 1, cursor + 1); paintCursor();
      }else if(event.key === "ArrowUp"){
        event.preventDefault();
        cursor = Math.max(0, cursor - 1); paintCursor();
      }else if(event.key === "Enter"){
        event.preventDefault();
        openRow(cursor >= 0 ? cursor : 0);
      }
    };
  };
  input.oninput = ()=>{
    clearTimeout(timer);
    const q = input.value.trim();
    if(!q){
      lastData = null; flatRows = []; filterBox.innerHTML = "";
      box.innerHTML = `<div class="empty">输入关键词开始全域检索。</div>`;
      return;
    }
    timer = setTimeout(async ()=>{
      const seq = ++requestSeq;
      try{
        const data = await api(`/api/search?q=${encodeURIComponent(q)}&limit=80`);
        if(seq !== requestSeq) return;
        lastData = data; cursor = -1;
        renderResults();
      }catch(err){
        if(seq !== requestSeq) return;
        box.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
      }
    }, 220);
  };
  setTimeout(()=>input.focus(), 30);
}
$("#global-search").onclick = openGlobalSearch;
document.addEventListener("keydown", event=>{
  if((event.ctrlKey || event.metaKey) &&
     String(event.key || "").toLowerCase() === "k"){
    event.preventDefault();
    openGlobalSearch();
  }
});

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

/* ---------- 弹窗 / 抽屉 ---------- */
function showModal(title, html){
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = html;
  $("#modal").classList.add("open");
  $("#modal-mask").classList.add("open");
  $("#modal").setAttribute("aria-hidden", "false");
  $("#modal-mask").setAttribute("aria-hidden", "false");
  document.body.classList.add("modal-open");
  renderMath($("#modal-body"));
  const first = $("#modal-body input, #modal-body select, #modal-body button");
  if(first) setTimeout(()=>first.focus(), 30);
}
function closeModal(){
  closeParseTimer();
  $("#modal").classList.remove("open");
  $("#modal-mask").classList.remove("open");
  $("#modal").setAttribute("aria-hidden", "true");
  $("#modal-mask").setAttribute("aria-hidden", "true");
  document.body.classList.remove("modal-open");
  $("#modal-body").innerHTML = "";
}
$("#modal-close").onclick = closeModal;
$("#modal-mask").onclick = closeModal;
document.addEventListener("keydown", ev=>{ if(ev.key === "Escape") closeModal(); });

function openDrawer(title, html){
  $("#drawer-title").textContent = title || "预览";
  $("#drawer-body").innerHTML = html;
  $("#drawer").classList.add("open");
  $("#drawer-mask").classList.add("open");
  document.body.classList.add("drawer-open");
}
function closeDrawer(){
  const drawer = $("#drawer");
  document.body.classList.remove("drawer-open");
  drawer.classList.remove("open", "pdf-immersive");
  $("#drawer-mask").classList.remove("open");
  $("#drawer-body").innerHTML = "";
  if(document.fullscreenElement && drawer.contains(document.fullscreenElement)){
    document.exitFullscreen().catch(()=>{});
  }
}
$("#drawer-close").onclick = closeDrawer;
$("#drawer-mask").onclick = closeDrawer;
document.addEventListener("keydown", e=>{ if(e.key === "Escape") closeDrawer(); });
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
function openMaterial(m){
  if(!m) return;
  if(m.kind === "pdf"){ openPdf(m.url, m.name); return; }
  if(m.kind === "image"){
    openDrawer(m.name, `<img class="preview" src="${esc(m.url)}" alt="${esc(m.name)}">
      <div class="actions"><a class="btn small" href="${esc(m.url)}" target="_blank" rel="noreferrer">新窗口打开</a></div>`);
    return;
  }
  if(m.kind === "text"){
    openDrawer(m.name, `<div class="empty">加载中…</div>`);
    fetch(m.url).then(r=>r.text()).then(text=>{
      openDrawer(m.name, `<div class="md">${mdToHtml(text)}</div>`);
      renderMath($("#drawer-body"));
    }).catch(err=>openDrawer(m.name, `<div class="empty">${esc(err.message)}</div>`));
    return;
  }
  if(m.kind === "video" || m.kind === "audio"){
    const tag = m.kind === "video" ? "video" : "audio";
    openDrawer(m.name, `<${tag} class="media-preview ${tag}" controls preload="metadata"
        src="${esc(m.url)}" style="width:100%"></${tag}>
      <div class="actions" style="margin-top:10px">
        <a class="btn small" href="${esc(m.url)}" download="${esc(m.name)}">下载</a>
        <a class="btn small" href="${esc(m.url)}" target="_blank" rel="noreferrer">新窗口</a>
      </div>`);
    return;
  }
  window.open(m.url, "_blank", "noopener");
}
function openArtifact(url, name){
  if(!url) return;
  if(String(url).includes(".pdf") || String(name).toLowerCase().endsWith(".pdf")){
    openPdf(url, name); return;
  }
  openDrawer(name, `<div class="empty">加载中…</div>`);
  fetch(url).then(r=>r.text()).then(text=>{
    openDrawer(name, `<div class="md">${mdToHtml(text)}</div>`);
    renderMath($("#drawer-body"));
  }).catch(err=>openDrawer(name, `<div class="empty">${esc(err.message)}</div>`));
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
async function refreshPlugins(probe, rebuild){
  const data = await api("/api/plugins" + (probe ? "" : "?probe=0"));
  state.PLUGIN_META = data;
  state.LOCAL_CLIENT = data.local !== false;
  if(rebuild) rebuildNav();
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
const NAV_PRIORITY = {today:0,spaces:1,notes:2,recall:3,exam:4,affairs:5,info_feed:6,board:7,clips:8,snooker:9};
function navOrderOf(tabId){
  return Object.prototype.hasOwnProperty.call(NAV_PRIORITY, tabId) ? NAV_PRIORITY[tabId] : 50;
}
function rebuildNav(){
  $$("#tabs .tab[data-plugin-id]").forEach(el=>el.remove());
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
    btn.innerHTML = `${tab.icon?`<span class="tab-icon">${esc(tab.icon)}</span>`:""}${esc(tab.label)}${renderTabBadge(tab)}`;
    btn.onclick = ()=>switchTab(tab.id);
    const tabsEl = $("#tabs");
    const moreAnchor = $("#nav-more");
    if(tabsEl){
      const existing = Array.from(tabsEl.querySelectorAll(".tab"));
      const myOrder = navOrderOf(tab.id);
      const insertBeforeEl = existing.find(el=>navOrderOf(el.dataset.tab) > myOrder) || moreAnchor;
      if(insertBeforeEl) tabsEl.insertBefore(btn, insertBeforeEl);
      else tabsEl.appendChild(btn);
    }
    const panel = document.createElement("section");
    panel.className = "panel";
    panel.id = "tab-" + tab.id;
    panel.dataset.pluginId = tab.plugin_id;
    $("main").appendChild(panel);
  });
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
      <span class="meta">保存后即时生效，无需重启网关。</span>
    </div>
    ${daemonHeartbeatsHtml(heartbeats)}
    ${channelSettingsHtml(network)}`);
  bindLlmForm("settings");
  bindChannelSettings();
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

/* ---------- 事务视图：列表 / 日历（后端 ui_prefs + localStorage + hash 记忆） ---------- */
function mirrorUiPrefsToLocal(prefs){
  if(!prefs || typeof prefs !== "object") return;
  try{
    if(prefs.affairs_view === "calendar" || prefs.affairs_view === "list"){
      localStorage.setItem("folioforge.affairs.view", prefs.affairs_view);
    }
    if(typeof prefs.cal_compact_hours === "boolean"){
      localStorage.setItem("folioforge_cal_compact_v1", prefs.cal_compact_hours ? "1" : "0");
    }
    if(typeof prefs.chat_trace_level === "string" && prefs.chat_trace_level){
      const mapped = prefs.chat_trace_level === "detailed" ? "detail"
        : (prefs.chat_trace_level === "concise" ? "compact" : prefs.chat_trace_level);
      if(mapped === "compact" || mapped === "detail" || mapped === "full"){
        localStorage.setItem("folioforge_chat_trace_level_v1", mapped);
      }
    }
    if(Array.isArray(prefs.exam_basket)){
      localStorage.setItem("folioforge_exam_basket_v1", JSON.stringify(prefs.exam_basket));
    }
  }catch(e){ /* 隐私模式下静默降级 */ }
  if(Array.isArray(prefs.exam_basket) && hasTab("exam")){
    setTabBadge("exam", prefs.exam_basket.length > 0 ? prefs.exam_basket.length : "");
  }
}
async function loadUiPrefs(){
  try{
    const data = await api("/api/ui_prefs");
    if(data && data.prefs && typeof data.prefs === "object"){
      state.UI_PREFS = Object.assign({}, state.UI_PREFS, data.prefs);
      state.UI_PREFS_LOADED = true;
      mirrorUiPrefsToLocal(state.UI_PREFS);
      if(typeof document !== "undefined" && typeof CustomEvent === "function"){
        try{
          document.dispatchEvent(new CustomEvent("folioforge:ui-prefs-loaded", {
            detail: state.UI_PREFS,
          }));
        }catch(e){}
      }
      return state.UI_PREFS;
    }
  }catch(e){ /* 离线或 401 时回退 localStorage */ }
  return null;
}
function getUiPref(key, fallback){
  if(state.UI_PREFS && Object.prototype.hasOwnProperty.call(state.UI_PREFS, key)){
    return state.UI_PREFS[key];
  }
  return fallback;
}
async function saveUiPref(patch){
  if(!patch || typeof patch !== "object") return null;
  state.UI_PREFS = Object.assign({}, state.UI_PREFS, patch);
  mirrorUiPrefsToLocal(state.UI_PREFS);
  try{
    const data = await api("/api/ui_prefs", {method:"POST", body:JSON.stringify(patch)});
    if(data && data.prefs && typeof data.prefs === "object"){
      state.UI_PREFS = Object.assign({}, state.UI_PREFS, data.prefs);
      state.UI_PREFS_LOADED = true;
      mirrorUiPrefsToLocal(state.UI_PREFS);
      return state.UI_PREFS;
    }
  }catch(e){ /* 离线或 401 时已保留 localStorage 镜像 */ }
  return null;
}
function affairsHash(){ return "#affairs" + (state.AFFAIRS_VIEW === "calendar" ? "/calendar" : ""); }
function readAffairsView(){
  const raw = String(location.hash || "").replace("#", "");
  if(raw === "affairs/calendar") return "calendar";
  try{
    const params = new URLSearchParams(location.search || "");
    const view = params.get("view");
    if(view === "calendar" || view === "list") return view;
  }catch(e){ /* 老浏览器不支持 URLSearchParams 时忽略 */ }
  if(state.UI_PREFS_LOADED && (state.UI_PREFS.affairs_view === "calendar" || state.UI_PREFS.affairs_view === "list")){
    return state.UI_PREFS.affairs_view;
  }
  try{
    if(localStorage.getItem("folioforge.affairs.view") === "calendar") return "calendar";
  }catch(e){ /* 隐私模式下 localStorage 不可用时保持默认 */ }
  return "list";
}
function applyAffairsChrome(){
  $$("#affairs-view-switch [data-affairs-view]").forEach(btn=>
    btn.classList.toggle("active", btn.dataset.affairsView === state.AFFAIRS_VIEW));
  const listMode = $("#affairs-list-mode");
  const calendarMode = $("#affairs-calendar-mode");
  if(listMode) listMode.style.display = state.AFFAIRS_VIEW === "list" ? "" : "none";
  if(calendarMode) calendarMode.style.display = state.AFFAIRS_VIEW === "calendar" ? "" : "none";
  const active = document.querySelector("#tabs .tab.active");
  if(active && active.dataset.tab === "affairs"){
    try{ history.replaceState(null, "", affairsHash()); }catch(e){}
  }
}
function setAffairsView(view, options){
  state.AFFAIRS_VIEW = view === "calendar" ? "calendar" : "list";
  saveUiPref({affairs_view: state.AFFAIRS_VIEW});
  applyAffairsChrome();
  if(state.AFFAIRS_VIEW === "calendar"){
    state.loaders.mountAffairsCalendar(options || state.CALENDAR_MOUNT_OPTIONS || null);
    state.CALENDAR_MOUNT_OPTIONS = null;
  }else if(state.AFFAIRS_DATA){
    state.loaders.loadAffairs();
  }
}

/* ---------- 标签切换 ---------- */
const PLUGIN_ROUTE_INFO = {
  info_feed: {plugin:"info_feed", name:"资讯与公告聚合（Info Feed）",
    desc:"校园公告、院系通知与常用网页订阅会集中显示在这里，支持标为已读与一键转待办。"},
  notes: {plugin:"study_pack", name:"学习与考试（Study Pack）",
    desc:"讲义阅读、合订本与笔记管理由「学习与考试」插件提供。"},
  recall: {plugin:"study_pack", name:"学习与考试（Study Pack）",
    desc:"间隔复习、知识砖与每日冲刺由「学习与考试」插件提供。"},
  exam: {plugin:"study_pack", name:"学习与考试（Study Pack）",
    desc:"模拟考试与错题练习由「学习与考试」插件提供。"},
  board: {plugin:"study_pack", name:"学习与考试（Study Pack）",
    desc:"知识砖看板与掌握度热力图由「学习与考试」插件提供。"},
};
function closePluginOverlays(){
  document.querySelectorAll(".if-modal-mask, .nt-modal-mask").forEach(el=>el.remove());
  try{ document.dispatchEvent(new CustomEvent("folioforge:tab-change")); }catch(err){}
}
function showPluginGuide(routeName){
  const info = PLUGIN_ROUTE_INFO[routeName];
  if(!info) return;
  closePluginOverlays();
  let panel = $("#tab-plugin-guide");
  if(!panel){
    panel = document.createElement("section");
    panel.className = "panel";
    panel.id = "tab-plugin-guide";
    $("main").appendChild(panel);
  }
  $$("#tabs .tab").forEach(btn=>btn.classList.remove("active"));
  $$("main > .panel").forEach(el=>el.classList.toggle("active", el === panel));
  panel.innerHTML = `<div class="card"><div class="empty" style="padding:30px 16px">
    <div class="onboard-kicker">插件模块</div>
    <h2 style="margin:8px 0">${esc(info.name)}尚未启用</h2>
    <p>${esc(info.desc)}</p>
    <p class="meta">启用后即可在当前页面打开；你也可以随时在「插件中心」停用它。</p>
    <div class="empty-actions" style="justify-content:center">
      <button class="btn primary" type="button" data-enable-plugin-route="${esc(routeName)}">一键启用并打开</button>
      <button class="btn ghost" type="button" data-guide-today="1">返回概览</button>
    </div></div></div>`;
  const enableBtn = panel.querySelector("[data-enable-plugin-route]");
  if(enableBtn) enableBtn.onclick = ()=>enablePluginAndOpen(routeName, enableBtn);
  const backBtn = panel.querySelector("[data-guide-today]");
  if(backBtn) backBtn.onclick = ()=>switchTab("today");
  scheduleNavOverflow();
}
async function enablePluginAndOpen(routeName, btn){
  const info = PLUGIN_ROUTE_INFO[routeName];
  if(!info) return;
  if(btn){ btn.disabled = true; btn.textContent = "正在启用…"; }
  try{
    let catalog = null;
    try{ catalog = await loadCatalog(); }catch(err){ catalog = null; }
    const entry = catalog ? (catalog.plugins||[]).find(item=>item.id === info.plugin) : null;
    if(entry && entry.enabled){
      await refreshPlugins(true, true);
      switchTab(routeName);
      return;
    }
    if(entry && entry.installed){
      await api("/api/plugins/" + encodeURIComponent(info.plugin) + "/toggle",
        {method:"POST", body:"{}"});
    }else{
      const result = await api("/api/v1/plugins/install",
        {method:"POST", body:JSON.stringify({ids:[info.plugin]})});
      const failed = (result.results||[]).find(item=>!item.ok);
      if(failed) throw new Error(failed.error || "启用失败");
    }
    await refreshPlugins(true, true);
    try{ await loadSemesters(); }catch(err){}
    toast(info.name + "已启用");
    state.loaders.loadToday();
    switchTab(routeName);
  }catch(err){
    toast("启用失败：" + err.message);
    if(btn){ btn.disabled = false; btn.textContent = "一键启用并打开"; }
  }
}
function switchTab(name, options){
  options = options || {};
  const isBase = Boolean(BASE_TABS[name]);
  const pluginTab = (state.PLUGIN_META.nav_tabs||[]).find(tab=>tab.id === name);
  if(!isBase && !pluginTab){
    if(PLUGIN_ROUTE_INFO[name]){ showPluginGuide(name); return; }
    name = "today";
  }
  closePluginOverlays();
  $$("#tabs .tab").forEach(btn=>btn.classList.toggle("active",btn.dataset.tab===name));
  $$("main > .panel").forEach(panel=>panel.classList.toggle("active",panel.id==="tab-"+name));
  scheduleNavOverflow();
  let layout = "";
  try{ layout = new URLSearchParams(location.search || "").get("layout") || ""; }catch(e){}
  const search = layout ? ("?layout=" + encodeURIComponent(layout)) : "";
  const hash = name === "affairs" ? affairsHash() : "#"+name;
  try{ history.replaceState(null,"", search + hash); }catch(e){}
  state.loaders.syncMobileNav(name);
  if(options.skipFetch) return;
  if(BASE_TABS[name]){ BASE_TABS[name](); return; }
  loadPluginTab(name);
}
async function loadPluginTab(name){
  const tab = (state.PLUGIN_META.nav_tabs||[]).find(item=>item.id === name);
  if(!tab) return;
  const panel = $("#tab-" + name);
  if(!panel) return;
  if(!tab._loaded){
    if(!tab.render){
      panel.innerHTML = `<div class="card"><div class="empty">插件未声明渲染入口。</div></div>`;
      return;
    }
    try{
      const ver = pluginAssetVer(tab.plugin_version);
      await loadScript("/plugin-assets/" + tab.plugin_id + "/" + tab.render
                       + "?v=" + encodeURIComponent(ver));
      tab._loaded = true;
    }catch(err){
      panel.innerHTML = `<div class="card"><div class="empty">插件脚本加载失败：${esc(err.message)}</div></div>`;
      return;
    }
  }
  const render = TAB_RENDERERS[name];
  if(!render){
    panel.innerHTML = `<div class="card"><div class="empty">插件没有注册渲染函数：${esc(name)}</div></div>`;
    return;
  }
  try{ render(panel); }
  catch(err){ panel.innerHTML = `<div class="card"><div class="empty">${esc(err.message)}</div></div>`; }
}
$$("#tabs .tab").forEach(btn=>btn.onclick=()=>switchTab(btn.dataset.tab));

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

/* ---------- 讲义预览 ---------- */
async function openLecture(spec){
  const [course,stem] = String(spec||"").split("|");
  try{
    const data = await api(`/api/lecture?course=${encodeURIComponent(course)}&stem=${encodeURIComponent(stem)}`);
    let lecture = null;
    for(const space of state.SPACES){
      if(space.slug === course){
        lecture = (space.lectures||[]).find(item=>String(item.stem)===String(stem));
      }
    }
    const pdf = lecture && lecture.pdf;
    openDrawer(data.title+" · 笔记", `
      <div class="meta">${esc(data.date||"")} · ${esc(data.course)}</div>
      <div class="actions">${pdf?`<button class="btn small" id="lec-pdf">PDF 预览</button>`:""}</div>
      <div class="md" id="lecture-body"></div>`);
    const body = $("#lecture-body"); body.innerHTML = mdToHtml(data.markdown);
    renderMath(body);
    if(pdf) $("#lec-pdf").onclick=()=>openPdf(pdf.url, pdf.name);
  }catch(err){ toast(err.message); }
}
async function ensureLecture(det){
  if(det.dataset.loaded === "1") return;
  det.dataset.loaded = "1";
  const body = det.querySelector(".lec-body");
  const course = det.dataset.space, stem = det.dataset.stem;
  try{
    const data = await api(`/api/lecture?course=${encodeURIComponent(course)}&stem=${encodeURIComponent(stem)}`);
    const pdfBtn = det.querySelector("[data-pdf-url]");
    body.innerHTML = `<div class="lec-tools">${pdfBtn ? pdfBtn.outerHTML : ""}</div>
      <div class="md">${mdToHtml(data.markdown)}</div>`;
    body.querySelectorAll("[data-pdf-url]").forEach(btn=>{
      btn.onclick=()=>openPdf(btn.dataset.pdfUrl, btn.dataset.pdfTitle||"PDF 预览");
    });
    renderMath(body);
  }catch(err){
    det.dataset.loaded = "";
    body.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
  }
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
  return `<div class="ddl-line ${dueCls}">
    <button type="button" class="ddl-check" data-complete="${item.id}"
      data-title="${esc(item.title||"")}"
      title="标记完成" aria-label="标记完成">✓</button>
    <div class="d-main">
      <div class="d-title">${esc(item.title)} ${item.repeat?badge("violet",REPEAT_LABELS[item.repeat]||item.repeat):""} ${notifyCls?badge("amber","通知入库"):""}</div>
      <div class="d-meta">${item.course?esc(item.course):"通用"}${item.place?" · "+esc(item.place):""}</div>
    </div>
    <span class="d-due">${esc(fmtDdlWindow(item))}</span>
  </div>`;
}
function hasTab(id){
  return Boolean(BASE_TABS[id]) ||
    (state.PLUGIN_META.nav_tabs||[]).some(tab=>tab.id === id);
}
function pluginEnabled(pluginId){
  return (state.PLUGIN_META.plugins || []).some(plugin=>
    plugin.id === pluginId && plugin.enabled);
}
function deviceBridgeEnabled(){
  return (state.PLUGIN_META.plugins || []).some(
    plugin=>plugin.id === "device_bridge" && plugin.enabled);
}

export { esc };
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
  copyPlainText, openPairingModal, loadPairingNetwork, openGlobalSearch, openSmartParse,
  showModal, closeModal, openDrawer, closeDrawer, openPdf, openMaterial, openArtifact, openStudio,
  refreshPlugins, loadScript, setTabBadge, renderTabBadge, rebuildNav, openPluginCenter, togglePlugin,
  readAffairsView, applyAffairsChrome, setAffairsView, affairsHash,
  loadUiPrefs, getUiPref, saveUiPref,
  switchTab, hasTab, pluginEnabled, deviceBridgeEnabled,
  bindEmptyActions, renderOnboarding, maybeShowSetupWizard, openQuickModal, openLecture, ensureLecture,
  notifyDdlChanged, markCompleteButtons, markReopenButtons, ddlTone, renderDdlRow,
  updateResponsiveLayout, scheduleNavOverflow, chatSessionQuery,
};
