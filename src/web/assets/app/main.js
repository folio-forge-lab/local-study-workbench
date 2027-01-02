import {
  state, ASSET_VERSION, isDynamicAssetVersion, $, $$, esc, badge, fmtWhen, fmtSize, fmtDdlWindow,
  STATUS_CLS, fmtStatus, KIND_BADGE, LECTURE_BADGE, REPEAT_LABELS, TAB_RENDERERS, BASE_TABS,
  PLUGIN_ROUTE_INFO, READ_ONLY,
  api, action, toast, applyBootstrapToken, semesterized,
  openDrawer, closeDrawer, openPdf, openMaterial, openArtifact, openLecture, openStudio,
  bindEmptyActions, openPluginCenter, openPluginSettings, registerSettings, setTabBadge, hasTab,
  notifyDdlChanged, openPairingModal, copyPlainText, switchTab, refreshPlugins, ensurePluginMetaPromise, loadSemesters,
  pluginEnabled, deviceBridgeEnabled, bridgeFetch,
  readAffairsView, applyInfoFeedSummary, hydrateHomeFromCache, writeHomeSnapshot,
  loadDaemonHeartbeats, loadWeaknessSummary, refreshTodayCore, refreshHomeFastData, loadHealth,
  loadUiPrefs, getUiPref, saveUiPref, applyAffairsChrome, setAffairsView, maybeShowSetupWizard,
  loadScript, pluginAssetVer, hydrateBaseTabIcons, syncShellToolSlots, applyTheme, toggleTheme,
} from "./core.js";
import {
  renderMath, mdToHtml, mdInline, renderRichMd,
  sanitizeMathText, normalizeDisplayBlocks, promoteDisplayStyle, mathBoxedPreprocess,
  parseClockSeconds, decorateTimestamps,
} from "./rich_text.js";
import { bindModalDom } from "./modal.js";
import { bindHealthMonitorDom } from "./home_snapshot.js";
import { bindSearchDom } from "./search_ui.js";
import { bindSemestersNavDom } from "./semesters_nav.js";
import { loadToday } from "./today.js";
import { refreshImportSpaceSelect, bindImportHub } from "./spaces.js";
import {
  renderAffairsList, loadAffairs, registerCalendarView, openDdlQuickAdd, openCalendarWeek,
  openTimetableManager,
} from "./affairs.js";
import {
  renderAssistantMeta, askAssistant, loadChat, resumePendingChatPull, wakeChatPull,
} from "./chat.js";

/* ---------- 插件 JS 接口 ---------- */
window.FolioForge = {
  api, action, toast, esc, badge, renderMath, mdToHtml, mdInline,
  richText: {
    esc, renderMath, mdToHtml, mdInline, renderRichMd,
    sanitizeMathText, normalizeDisplayBlocks, promoteDisplayStyle, mathBoxedPreprocess,
    parseClockSeconds, decorateTimestamps,
  },
  fmtWhen, fmtSize,
  fmtDdlWindow,
  fmtStatus, STATUS_CLS, KIND_BADGE, LECTURE_BADGE, REPEAT_LABELS,
  switchTab, openDrawer, closeDrawer, openPdf, openMaterial, openArtifact,
  openLecture, openStudio, bindEmptyActions, openPluginCenter,
  openPluginSettings, registerSettings, setTabBadge, loadScript, pluginAssetVer,
  registerCalendarView, hasTab, notifyDdlChanged,
  openDdlQuickAdd, openCalendarWeek,
  openTimetableManager,
  openAffairsUnconfirmed: ()=>{
    state.AFFAIRS_VIEW = "list";
    state.AFFAIRS_FILTER.status = "pending";
    state.AFFAIRS_FILTER.kind = "unconfirmed";
    switchTab("affairs");
    if(state.LAST_AFFAIRS) renderAffairsList(state.LAST_AFFAIRS);
  },
  openPairingModal, copyPlainText, applyTheme, toggleTheme,
  askAssistant,
  withSemester: semesterized, readOnly: READ_ONLY,
  affairsView: ()=>state.AFFAIRS_VIEW,
  affairsFilter: ()=>Object.assign({}, state.AFFAIRS_FILTER),
  selectedDdlId: ()=>state.SELECTED_DDL_ID,
  refreshOverview: ()=>loadToday(),
  getUiPref, saveUiPref,
  spaces: ()=>state.SPACES,
  overview: ()=>state.LAST_OVERVIEW,
  setStudyIntent: (view, course)=>{
    state.STUDY_VIEW = view === "exam" || view === "board" ? view : "practice";
    if(course !== undefined && course !== null) state.STUDY_COURSE = String(course || "");
  },
  studyView: ()=>state.STUDY_VIEW,
  takeStudyCourse: ()=>{
    const slug = String(state.STUDY_COURSE || "");
    state.STUDY_COURSE = "";
    return slug;
  },
  openRecallCourse: (slug)=>{
    state.STUDY_VIEW = "practice";
    state.STUDY_COURSE = String(slug || "");
    switchTab("recall", {keepStudyView: true});
  },
  openExamCourse: (slug)=>{
    state.STUDY_VIEW = "exam";
    state.STUDY_COURSE = String(slug || "");
    switchTab("recall", {keepStudyView: true});
  },
  openStudySubview: (view, opts)=>{
    const target = view === "exam" || view === "board" ? view : "practice";
    state.STUDY_VIEW = target;
    if(opts && opts.course !== undefined && opts.course !== null)
      state.STUDY_COURSE = String(opts.course || "");
    switchTab("recall", {keepStudyView: true});
  },
  openNotesCourse: (slug, opts)=>{
    state.NOTES_TARGET = {course: String(slug || ""),
      focus: String((opts && opts.focus) || "")};
    if(typeof window.FolioForge._openNotesCourseImpl === "function")
      return window.FolioForge._openNotesCourseImpl(slug, opts);
    switchTab("notes");
  },
  takeNotesTarget: ()=>{
    const target = state.NOTES_TARGET;
    state.NOTES_TARGET = null;
    return target;
  },
  registerTab: (id, render)=>{ TAB_RENDERERS[id] = render; },
  emptyButton: (kind,label,primary)=>
    `<button class="btn ${primary?"primary":""} small" data-empty="${esc(kind)}">${esc(label)}</button>`,
};
window.F = window.FolioForge;

/* ---------- 多端伴侣：手机/平板布局、PWA 与 SSE ---------- */
function closeMobileMenu(){
  document.body.classList.remove("sheet-open");
  const sheet = $("#mobile-sheet");
  if(sheet) sheet.classList.remove("open");
  const toggle = $("#mobile-more-toggle");
  if(toggle) toggle.setAttribute("aria-expanded", "false");
}
function closeAffairsAside(){
  document.body.classList.remove("aside-open");
  const toggle = $("#affairs-aside-toggle");
  if(toggle) toggle.setAttribute("aria-expanded", "false");
}
function closeMobilePanels(){
  closeMobileMenu();
  closeAffairsAside();
}
function mobileMenuItems(){
  const base = [
    {id:"today", label:"今日概览", icon:"today"},
    {id:"spaces", label:"空间与资料", icon:"spaces"},
    {id:"affairs", label:"事务与监控", icon:"affairs"},
  ];
  const plugins = (state.PLUGIN_META.nav_tabs || []).map(tab=>({
    id:tab.id, label:tab.label || tab.id, icon:tab.id,
    badge: Math.max(0, Math.floor(Number(tab.badge || 0))),
  }));
  const seen = new Set();
  return base.concat(plugins).filter(item=>{
    if(seen.has(item.id)) return false;
    seen.add(item.id); return true;
  });
}
function openMobileMenu(){
  const body = $("#mobile-sheet-body");
  const sheet = $("#mobile-sheet");
  if(!body || !sheet) return;
  closeAffairsAside();
  const active = (document.querySelector("#tabs .tab.active") || {}).dataset || {};
  const activeId = active.tab || "today";
  const ico = state.loaders.svgIcon || ((name)=>esc(name));
  const nav = mobileMenuItems().map(item=>`
    <button type="button" class="mobile-sheet-item ${item.id===activeId?"active":""}"
      data-mobile-tab="${esc(item.id)}"><i>${ico(item.icon)}</i><span>${esc(item.label)}${Number(item.badge||0)>0?`<span class="tab-unread">${Number(item.badge)>99?"99+":Number(item.badge)}</span>`:""}</span></button>`).join("");
  const isDark = ((document.documentElement && document.documentElement.dataset.theme) || "light") === "dark";
  body.innerHTML = `
    <div class="mobile-sheet-section">页面</div>
    <div class="mobile-sheet-grid">${nav}</div>
    <div class="mobile-sheet-section">工具</div>
    <div class="mobile-sheet-grid">
      <button type="button" class="mobile-sheet-item" data-mobile-action="search"><i>${ico("search")}</i><span>搜索</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="plugins"><i>${ico("plugins")}</i><span>插件中心</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="timetable"><i>${ico("calendar")}</i><span>课表管理</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="calendar-subscribe"><i>${ico("calendar")}</i><span>日历订阅</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="settings"><i>${ico("settings")}</i><span>设置</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="theme"><i>${ico(isDark ? "sun" : "moon")}</i><span>${isDark ? "浅色模式" : "深色模式"}</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="desktop"><i>${ico("desktop")}</i><span>电脑布局</span></button>
    </div>
    <div class="mobile-sheet-section">快捷操作</div>
    <div class="mobile-sheet-grid">
      <button type="button" class="mobile-sheet-item" data-mobile-action="smart-parse"><i>${ico("smart_parse")}</i><span>智能解析待办</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="watch-run"><i>${ico("watch")}</i><span>预览监控</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="notify-preview"><i>${ico("notify")}</i><span>预览通知</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="brief-build"><i>${ico("brief")}</i><span>生成简报</span></button>
    </div>`;
  body.querySelectorAll("[data-mobile-tab]").forEach(btn=>{
    btn.onclick = ()=>{
      closeMobilePanels();
      switchTab(btn.dataset.mobileTab);
    };
  });
  body.querySelectorAll("[data-mobile-action]").forEach(btn=>{
    btn.onclick = ()=>{
      const action = btn.dataset.mobileAction;
      closeMobilePanels();
      if(action === "desktop"){
        try{
          const url = new URL(location.href);
          url.searchParams.set("layout", "desktop");
          location.href = url.href;
        }catch(e){ location.href = "?layout=desktop"; }
        return;
      }
      if(action === "timetable"){
        setTimeout(()=>openTimetableManager(), 40);
        return;
      }
      const targets = {
        "search":"#global-search", "plugins":"#plugin-center",
        "settings":"#settings-toggle", "theme":"#theme-toggle", "calendar-subscribe":"#calendar-subscribe",
        "smart-parse":"#smart-parse-menu", "watch-run":"#watch-run",
        "notify-preview":"#notify-preview", "brief-build":"#brief-build",
      };
      const target = targets[action] && $(targets[action]);
      if(target) target.click();
    };
  });
  document.body.classList.add("sheet-open");
  sheet.classList.add("open");
  const toggle = $("#mobile-more-toggle");
  if(toggle) toggle.setAttribute("aria-expanded", "true");
}
function syncMobileNav(name){
  const map = {today:"today", affairs:"affairs", notes:"notes",
               recall:"recall", chat:"chat"};
  $$("#mobile-nav [data-mobile-go]").forEach(btn=>{
    const active = map[btn.dataset.mobileGo] === name;
    btn.classList.toggle("active", active);
    if(active) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });
  closeMobilePanels();
}
function mobileGo(target){
  const map = {today:"today", affairs:"affairs", notes:"notes", recall:"recall",
               chat:"chat"};
  const dest = map[target] || "today";
  closeMobilePanels();
  if(dest === "chat"){
    ($("#chat-panel") && $("#chat-panel").classList.add("open"));
    syncMobileNav("chat");
    return;
  }
  if(dest !== "today" && dest !== "affairs" && !hasTab(dest)){
    toast("该页面需要先在插件中心启用对应插件");
    return;
  }
  switchTab(dest);
}
$$("#mobile-nav [data-mobile-go]").forEach(btn=>{
  btn.onclick = ()=>mobileGo(btn.dataset.mobileGo);
});
const mobileMoreToggle = $("#mobile-more-toggle");
if(mobileMoreToggle) mobileMoreToggle.onclick = openMobileMenu;
const mobileSheetClose = $("#mobile-sheet-close");
if(mobileSheetClose) mobileSheetClose.onclick = closeMobileMenu;
const mobileSheetMask = $("#mobile-sheet-mask");
if(mobileSheetMask) mobileSheetMask.onclick = closeMobileMenu;
const affairsAsideToggle = $("#affairs-aside-toggle");
function openAffairsAside(){
  closeMobileMenu();
  openTimetableManager();
}
if(affairsAsideToggle) affairsAsideToggle.onclick = openAffairsAside;
document.addEventListener("keydown", event=>{
  if(event.key === "Escape") closeMobilePanels();
});
syncMobileNav("today");

let TABLET_PDF_URL = "";
function selectTabletPdf(url, title){
  TABLET_PDF_URL = String(url || "");
  const frame = $("#tablet-pdf");
  if(frame && TABLET_PDF_URL) frame.src = TABLET_PDF_URL;
  const open = $("#tablet-pdf-open");
  const download = $("#tablet-pdf-download");
  if(open) open.href = TABLET_PDF_URL;
  if(download) download.href = TABLET_PDF_URL;
  const source = $("#tablet-source");
  if(source) source.textContent = title || "已选择 PDF";
  const actions = $("#tablet-pdf-actions");
  if(actions) actions.style.display = TABLET_PDF_URL ? "flex" : "none";
  $$("#tablet-library [data-tablet-pdf]").forEach(btn=>
    btn.classList.toggle("active", btn.dataset.tabletPdf === TABLET_PDF_URL));
}
async function loadTabletLibrary(){
  const wrap = $("#tablet-library");
  if(!wrap) return;
  wrap.innerHTML = `<div class="empty">正在读取合订本与讲义…</div>`;
  const rows = [];
  try{
    const comp = await api("/api/compendiums");
    (comp.entries || []).forEach(entry=>{
      if(entry && entry.pdf_url){
        rows.push({course: entry.space_id || "", title: entry.title || entry.file_name || "合订本",
                   kind: entry.kind_label || "合订本", url: entry.pdf_url});
      }
    });
  }catch(err){ /* 未启用学习插件时跳过 */ }
  try{
    const notes = await api("/api/notes");
    (notes.courses || []).forEach(course=>{
      (course.lectures || []).forEach(lecture=>{
        if(lecture && lecture.pdf && lecture.pdf.url){
          rows.push({course: course.name || course.slug || "",
                     title: lecture.title || lecture.stem || "讲义",
                     kind: lecture.kind_label || "讲义", url: lecture.pdf.url});
        }
      });
    });
  }catch(err){ /* 未启用学习插件时跳过 */ }
  const seen = new Set();
  const unique = rows.filter(row=>{
    if(!row.url || seen.has(row.url)) return false;
    seen.add(row.url); return true;
  }).slice(0, 120);
  if(!unique.length){
    wrap.innerHTML = `<div class="empty">还没有可阅读的 PDF。先在「笔记」页上传合订本或生成讲义。</div>`;
    return;
  }
  wrap.innerHTML = `<div class="tablet-list">${unique.map((row, index)=>`
    <button type="button" data-tablet-pdf="${esc(row.url)}"
      data-tablet-title="${esc(row.course + " · " + row.title)}">
      <b>${esc(row.title)}</b><small>${esc(row.course)} · ${esc(row.kind)}</small>
    </button>`).join("")}</div>`;
  wrap.querySelectorAll("[data-tablet-pdf]").forEach(btn=>{
    btn.onclick = ()=>selectTabletPdf(btn.dataset.tabletPdf, btn.dataset.tabletTitle);
  });
  const first = wrap.querySelector("[data-tablet-pdf]");
  if(first && !TABLET_PDF_URL) selectTabletPdf(first.dataset.tabletPdf, first.dataset.tabletTitle);
}
async function loadTabletCards(){
  const wrap = $("#tablet-cards");
  if(!wrap) return;
  wrap.innerHTML = `<div class="empty">正在读取闪卡…</div>`;
  let rows = [];
  try{
    const recall = await api("/api/recall");
    rows = [...(recall.due || []), ...(recall.upcoming || [])];
  }catch(err){ /* 未启用学习插件时回退看板 */ }
  if(!rows.length){
    try{
      const board = await api("/api/board");
      rows = (board.bricks || []).slice(0, 20);
    }catch(err){ /* 保持空状态 */ }
  }
  if(!rows.length){
    wrap.innerHTML = `<div class="empty">今天没有到期闪卡；启用 Study Pack 后这里会显示知识砖。</div>`;
    return;
  }
  wrap.innerHTML = rows.map(row=>`
    <details class="tablet-card">
      <summary><b>${esc(row.title || row.brick_id || "知识砖")}</b>
        <span class="meta">${esc(row.course_name || row.course || "")} · ${esc(row.kind_label || row.status_label || "知识砖")}</span>
      </summary>
      <div class="md">${mdToHtml(String(row.body_md || "暂无正文，可在看板中查看详情。"))}</div>
    </details>`).join("");
  renderMath(wrap);
}
async function loadTabletWorkspace(){
  if(!state.TABLET_LAYOUT) return;
  const sub = $("#tablet-sub");
  if(sub) sub.textContent = "左侧选择 PDF 合订本或讲义，右侧对照闪卡与知识砖。";
  await Promise.all([loadTabletLibrary(), loadTabletCards()]);
}
const tabletRefresh = $("#tablet-refresh");
if(tabletRefresh) tabletRefresh.onclick = ()=>loadTabletWorkspace();
const tabletCardsRefresh = $("#tablet-cards-refresh");
if(tabletCardsRefresh) tabletCardsRefresh.onclick = ()=>loadTabletCards();

if(window.BridgeRouterCore){
  const bridgeStore = window.BridgeRouterCore.createIndexedDbStore(window.indexedDB);
  state.BRIDGE = new window.BridgeRouterCore.BridgeRouter({
    storage: window.localStorage,
    origin: location.origin,
    store: bridgeStore,
    autoListeners: false
  });
  state.BRIDGE.outbox = new window.BridgeRouterCore.Outbox(bridgeStore, {});
  state.BRIDGE.persistState();
  if(window.__FOLIO_BOOTSTRAP_TOKEN__) applyBootstrapToken(window.__FOLIO_BOOTSTRAP_TOKEN__);
  window.FOLIOFORGE_BRIDGE = state.BRIDGE;
  state.BRIDGE.onForeground(info=>{
    deviceEventRetries = 0;
    wakeChatPull();
    Promise.resolve(resumePendingChatPull()).catch(()=>{});
    if(info && info.online && deviceBridgeEnabled()){
      deviceSseDegraded = false;
      connectDeviceEvents({force: true});
    }
    try{ loadToday(); }catch(err){}
    if(state.LAST_AFFAIRS) Promise.resolve(loadAffairs()).catch(()=>{});
    try{
      if($("#chat-panel") && $("#chat-panel").classList.contains("open"))
        Promise.resolve(loadChat()).catch(()=>{});
    }catch(err){}
    try{ loadHealth(); }catch(err){}
    if(info && info.replay && info.replay.replayed){
      toast("离线暂存已回放 " + info.replay.replayed + " 条");
    }
  });
}
let deviceEventSource = null;
let deviceEventRetries = 0;
let deviceEventTimer = null;
let deviceEventReadyTimer = null;
let deviceEventWatchdog = null;
let deviceEventLastBeat = 0;
let devicePollTimer = null;
let devicePollInterval = 3000;
let deviceSseProbeTimer = null;
let deviceSseDegraded = false;
let pwaRegistration = null;
let deviceHeartbeatTimer = null;
async function devicePollTick(){
  if(!deviceBridgeEnabled()){ stopDevicePolling(); return; }
  if(document.visibilityState === "hidden") return;
  wakeChatPull();
  Promise.resolve(resumePendingChatPull()).catch(()=>{});
  try{ await Promise.resolve(loadToday()).catch(()=>{}); }catch(err){}
  if(state.LAST_AFFAIRS){ try{ await Promise.resolve(loadAffairs()).catch(()=>{}); }catch(err){} }
  try{
    if(($("#chat-panel") && $("#chat-panel").classList.contains("open")))
      await Promise.resolve(loadChat()).catch(()=>{});
  }catch(err){}
  try{ loadHealth(); }catch(err){}
}
function scheduleDevicePoll(){
  if(devicePollTimer || !deviceSseDegraded) return;
  devicePollTimer = setTimeout(async ()=>{
    devicePollTimer = null;
    if(!deviceBridgeEnabled() || !deviceSseDegraded){ return; }
    await devicePollTick();
    if(deviceSseDegraded && !devicePollTimer){
      devicePollInterval = Math.min(10000, devicePollInterval + 1500);
      scheduleDevicePoll();
    }
  }, devicePollInterval);
}
function startDevicePolling(){
  if(!deviceBridgeEnabled()) return;
  deviceSseDegraded = true;
  if(!devicePollTimer){
    devicePollInterval = 3000;
    scheduleDevicePoll();
  }
  if(!deviceSseProbeTimer){
    deviceSseProbeTimer = setTimeout(probeDeviceEventsRecovery, 15000);
  }
}
function stopDevicePolling(){
  if(devicePollTimer){ clearTimeout(devicePollTimer); devicePollTimer = null; }
  if(deviceSseProbeTimer){ clearTimeout(deviceSseProbeTimer); deviceSseProbeTimer = null; }
  devicePollInterval = 3000;
  deviceSseDegraded = false;
}
function clearDeviceReadyTimer(){
  if(deviceEventReadyTimer){
    clearTimeout(deviceEventReadyTimer);
    deviceEventReadyTimer = null;
  }
}
function closeDeviceEventSource(){
  clearDeviceReadyTimer();
  if(deviceEventWatchdog){ clearInterval(deviceEventWatchdog); deviceEventWatchdog = null; }
  if(deviceEventSource){ try{ deviceEventSource.close(); }catch(err){} }
  deviceEventSource = null;
}
function disconnectDeviceEvents(){
  if(deviceEventTimer){ clearTimeout(deviceEventTimer); deviceEventTimer = null; }
  closeDeviceEventSource();
  stopDevicePolling();
}
function deviceEventsUrl(){
  let origin = location.origin;
  const base = (state.BRIDGE && state.BRIDGE.activeUrl) ? state.BRIDGE.activeUrl : location.origin;
  try{ origin = new URL(base, location.href).origin; }catch(err){ origin = location.origin; }
  const sameOrigin = origin === location.origin;
  const token = (state.BRIDGE && state.BRIDGE.getToken) ? state.BRIDGE.getToken() : "";
  let url = (sameOrigin ? "" : origin) + "/api/device_bridge/events";
  if(!sameOrigin && token) url += "?token=" + encodeURIComponent(token);
  return url;
}
function downgradeDeviceEvents(reason){
  closeDeviceEventSource();
  deviceSseDegraded = true;
  deviceEventRetries = 3;
  startDevicePolling();
}
function probeDeviceEventsRecovery(){
  deviceSseProbeTimer = null;
  if(!deviceSseDegraded || !deviceBridgeEnabled()) return;
  if(document.visibilityState === "hidden"){
    deviceSseProbeTimer = setTimeout(probeDeviceEventsRecovery, 15000);
    return;
  }
  const probe = (state.BRIDGE && state.BRIDGE.race) ? state.BRIDGE.race() : Promise.resolve();
  Promise.resolve(probe).then(()=>{
    if(!deviceSseDegraded) return;
    connectDeviceEvents({probe: true});
  }).catch(()=>{});
  deviceSseProbeTimer = setTimeout(probeDeviceEventsRecovery, 15000);
}
function connectDeviceEvents(options){
  options = options || {};
  if(!window.EventSource || !deviceBridgeEnabled()){
    if(!window.EventSource) startDevicePolling();
    return;
  }
  if(deviceEventSource && !options.force) return;
  if(deviceEventSource){ closeDeviceEventSource(); }
  if(deviceEventTimer){ clearTimeout(deviceEventTimer); deviceEventTimer = null; }
  try{
    const url = deviceEventsUrl();
    const source = new EventSource(url);
    deviceEventSource = source;
    deviceEventLastBeat = Date.now();
    const beat = ()=>{ deviceEventLastBeat = Date.now(); };
    deviceEventReadyTimer = setTimeout(()=>{
      if(deviceEventSource === source) downgradeDeviceEvents("ready_timeout");
    }, 20000);
    if(deviceEventWatchdog) clearInterval(deviceEventWatchdog);
    deviceEventWatchdog = setInterval(()=>{
      if(deviceEventSource !== source) return;
      if(Date.now() - deviceEventLastBeat > 22000){
        downgradeDeviceEvents("heartbeat_timeout");
      }
    }, 2000);
    source.onopen = ()=>{ beat(); deviceEventRetries = 0; };
    source.addEventListener("ready", ()=>{
      beat();
      clearDeviceReadyTimer();
      deviceEventRetries = 0;
      stopDevicePolling();
      deviceSseDegraded = false;
    });
    source.addEventListener("heartbeat", ()=>{
      beat();
      deviceEventRetries = 0;
    });
    source.addEventListener("ddl_changed", ()=>{
      beat();
      devicePollInterval = 3000;
      loadToday();
      if(state.LAST_AFFAIRS) loadAffairs();
    });
    source.addEventListener("chat_changed", ()=>{
      beat();
      wakeChatPull();
      if(($("#chat-panel") && $("#chat-panel").classList.contains("open"))) loadChat();
    });
    source.addEventListener("delivery_changed", ()=>{
      beat();
      if(state.LAST_AFFAIRS) loadAffairs();
    });
    source.addEventListener("notify_changed", ()=>{ beat(); loadHealth(); });
    source.addEventListener("disabled", ()=>{
      if(deviceEventSource === source) closeDeviceEventSource();
    });
    source.addEventListener("busy", ()=>{
      if(deviceEventSource === source) closeDeviceEventSource();
      startDevicePolling();
    });
    source.onerror = ()=>{
      if(deviceEventSource !== source) return;
      clearDeviceReadyTimer();
      closeDeviceEventSource();
      if(deviceEventRetries >= 3){ startDevicePolling(); return; }
      deviceEventRetries += 1;
      deviceEventTimer = setTimeout(()=>connectDeviceEvents(), 2000 * deviceEventRetries);
    };
  }catch(err){ closeDeviceEventSource(); startDevicePolling(); }
}
function deviceHeartbeatAllowed(){
  const host = String(location.hostname || "").toLowerCase();
  return !["localhost", "127.0.0.1", "::1"].includes(host);
}
function sendDeviceHeartbeat(){
  if(!deviceBridgeEnabled() || !deviceHeartbeatAllowed()) return;
  bridgeFetch("/api/device-bridge/tunnel/heartbeat", {
    method:"POST", credentials:"same-origin",
    headers:{"Content-Type":"application/json"}, body:"{}"
  }).catch(()=>{});
}
function startDeviceHeartbeat(){
  if(!deviceBridgeEnabled() || !deviceHeartbeatAllowed()) return;
  if(deviceHeartbeatTimer) return;
  sendDeviceHeartbeat();
  deviceHeartbeatTimer = setInterval(sendDeviceHeartbeat, 5 * 60 * 1000);
  document.addEventListener("visibilitychange", ()=>{
    if(document.visibilityState === "visible") sendDeviceHeartbeat();
  });
}
function stopDeviceHeartbeat(){
  if(deviceHeartbeatTimer){ clearInterval(deviceHeartbeatTimer); deviceHeartbeatTimer = null; }
}
let SW_UPDATE_DISMISSED = false;
function showSwUpdateBanner(){
  if(SW_UPDATE_DISMISSED) return;
  const bar = $("#sw-update-banner");
  if(!bar) return;
  bar.classList.add("show");
  const reloadBtn = $("#sw-update-reload");
  if(reloadBtn && !reloadBtn._bound){
    reloadBtn._bound = true;
    reloadBtn.onclick = ()=>location.reload();
  }
  const dismissBtn = $("#sw-update-dismiss");
  if(dismissBtn && !dismissBtn._bound){
    dismissBtn._bound = true;
    dismissBtn.onclick = ()=>{
      SW_UPDATE_DISMISSED = true;
      bar.classList.remove("show");
    };
  }
}
function bindServiceWorkerUpdates(reg){
  if(!reg || reg._updateBound) return;
  reg._updateBound = true;
  if(reg.waiting && navigator.serviceWorker && navigator.serviceWorker.controller){
    showSwUpdateBanner();
  }
  reg.addEventListener("updatefound", ()=>{
    const worker = reg.installing;
    if(!worker) return;
    worker.addEventListener("statechange", ()=>{
      if(worker.state === "installed" && navigator.serviceWorker && navigator.serviceWorker.controller){
        showSwUpdateBanner();
      }
    });
  });
}
if("serviceWorker" in navigator && !window.__FOLIO_SW_CTRL_BOUND__){
  window.__FOLIO_SW_CTRL_BOUND__ = true;
  let initialController = navigator.serviceWorker.controller;
  navigator.serviceWorker.addEventListener("controllerchange", ()=>{
    if(initialController) showSwUpdateBanner();
    initialController = navigator.serviceWorker.controller;
  });
}
function applyDeviceBridgeState(){
  const enabled = deviceBridgeEnabled();
  const pairingBtn = document.getElementById("pairing-toggle");
  if(pairingBtn){
    pairingBtn.style.display = enabled ? "" : "none";
    pairingBtn.setAttribute("aria-hidden", enabled ? "false" : "true");
    pairingBtn.disabled = !enabled;
  }
  if(state.BRIDGE) state.BRIDGE.disabled = !enabled;
  if(enabled && state.BRIDGE && typeof state.BRIDGE.race === "function" && !document._bridgeRaced){
    document._bridgeRaced = true;
    Promise.resolve(state.BRIDGE.race()).then(()=>state.BRIDGE.replayOutbox()).then(result=>{
      if(result && result.replayed) toast("离线暂存已回放 " + result.replayed + " 条");
    }).catch(()=>{});
  }
  let manifest = document.getElementById("folioforge-pwa-manifest");
  if(enabled){
    if(!manifest){
      manifest = document.createElement("link");
      manifest.id = "folioforge-pwa-manifest";
      manifest.rel = "manifest";
      manifest.href = "/manifest.webmanifest";
      document.head.appendChild(manifest);
    }
    const apple = document.createElement("link");
    apple.rel = "apple-touch-icon";
    apple.href = "/plugin-assets/device_bridge/web/icons/icon-192.png";
    if(!document.getElementById("folioforge-apple-icon")){
      apple.id = "folioforge-apple-icon";
      document.head.appendChild(apple);
    }
    if("serviceWorker" in navigator && window.isSecureContext && !pwaRegistration){
      navigator.serviceWorker.register("/sw.js").then(reg=>{
        pwaRegistration = reg;
        bindServiceWorkerUpdates(reg);
      }).catch(()=>{});
    }
    connectDeviceEvents();
    startDeviceHeartbeat();
  }else{
    stopDeviceHeartbeat();
    if(manifest) manifest.remove();
    const apple = document.getElementById("folioforge-apple-icon");
    if(apple) apple.remove();
    disconnectDeviceEvents();
    if("serviceWorker" in navigator){
      navigator.serviceWorker.getRegistrations().then(rows=>{
        rows.forEach(row=>{
          const script = row.active && row.active.scriptURL || "";
          if(script.endsWith("/sw.js")) row.unregister().catch(()=>{});
        });
      }).catch(()=>{});
      pwaRegistration = null;
    }
  }
}


const FOREGROUND_SYNC_DEBOUNCE_MS = 4000;
let FOREGROUND_SYNC = null;
async function refreshInfoFeedUnread(reason){
  if(!state.PLUGIN_META_LOADED && state.PLUGIN_META_PROMISE){
    await state.PLUGIN_META_PROMISE;
  }
  if(!pluginEnabled("info_feed")) return null;
  const data = await api("/api/info_feed?summary=1");
  applyInfoFeedSummary(data, reason);
  writeHomeSnapshot({info_feed: data});
  return data;
}
function runForegroundInstantSync(reason){
  // 切回前台先用本地快照 0ms 渲染，再并行刷新健康 / 资讯未读 / 守护心跳 / 考前速查 / 概览课表 DDL 与链路复位回放。
  hydrateHomeFromCache();
  wakeChatPull();
  const tasks = [
    checkService(),
    refreshInfoFeedUnread(reason),
    loadDaemonHeartbeats(),
    loadWeaknessSummary(),
    refreshTodayCore(),
    resumePendingChatPull()
  ].map(task=>Promise.resolve(task).catch(()=>null));
  if(state.BRIDGE && typeof state.BRIDGE.handleForeground === "function"){
    tasks.push(Promise.resolve().then(()=>state.BRIDGE.handleForeground(reason)).catch(()=>null));
  }else if(deviceBridgeEnabled()){
    tasks.push(Promise.resolve().then(()=>{
      deviceSseDegraded = false;
      connectDeviceEvents({force: true});
    }).catch(()=>null));
  }
  return Promise.allSettled(tasks);
}
function installForegroundInstantSync(){
  if(FOREGROUND_SYNC) return FOREGROUND_SYNC;
  if(typeof window !== "undefined" && !window.__folioCacheForegroundBound){
    if(document && document.addEventListener){
      document.addEventListener("visibilitychange", ()=>{
        if(document.visibilityState === "visible") hydrateHomeFromCache();
      });
    }
    if(window.addEventListener){
      window.addEventListener("online", ()=>hydrateHomeFromCache());
      window.addEventListener("pageshow", ()=>hydrateHomeFromCache());
    }
    window.__folioCacheForegroundBound = true;
  }
  const core = window.BridgeRouterCore || {};
  if(typeof core.createForegroundSync === "function"){
    FOREGROUND_SYNC = core.createForegroundSync({
      debounceMs: FOREGROUND_SYNC_DEBOUNCE_MS,
      onSync: runForegroundInstantSync
    });
    FOREGROUND_SYNC.install();
    return FOREGROUND_SYNC;
  }
  let lastRunAt = 0;
  let timer = null;
  let pendingReason = "";
  function trigger(reason){
    const now = Date.now();
    if(!timer && now - lastRunAt >= FOREGROUND_SYNC_DEBOUNCE_MS){
      lastRunAt = now;
      Promise.resolve(runForegroundInstantSync(reason)).catch(()=>{});
      return true;
    }
    pendingReason = reason;
    if(timer) return false;
    timer = setTimeout(()=>{
      timer = null;
      lastRunAt = Date.now();
      const nextReason = pendingReason || reason;
      pendingReason = "";
      Promise.resolve(runForegroundInstantSync(nextReason)).catch(()=>{});
    }, Math.max(0, FOREGROUND_SYNC_DEBOUNCE_MS - (now - lastRunAt)));
    return false;
  }
  document.addEventListener("visibilitychange", ()=>{
    if(document.visibilityState === "visible"){
      hydrateHomeFromCache();
      trigger("visibility");
    }
  });
  window.addEventListener("online", ()=>{
    hydrateHomeFromCache();
    trigger("online");
  });
  window.addEventListener("pageshow", ()=>hydrateHomeFromCache());
  FOREGROUND_SYNC = {trigger};
  return FOREGROUND_SYNC;
}

async function checkService(){
  try{
    const health = await api("/api/health");
    if(health && health.asset_version && isDynamicAssetVersion() &&
       String(health.asset_version) !== String(ASSET_VERSION)){
      showSwUpdateBanner();
    }
    state.DDL_SUBMIT_ENABLED = Boolean(health.ddl_submit);
    state.AI_STATUS = {
      llm_enabled: Boolean(health.llm_enabled),
      llm_mode: health.llm_mode || "",
      assistant_tools: Array.isArray(health.assistant_tools) ? health.assistant_tools : []
    };
    renderAssistantMeta();
    const statusEl = $("#service-status");
    if(statusEl) statusEl.classList.remove("offline");
    return health;
  }
  catch(err){
    const statusEl = $("#service-status");
    if(statusEl) statusEl.classList.add("offline");
    return null;
  }
}

state.loaders.applyDeviceBridgeState = applyDeviceBridgeState;
state.loaders.syncMobileNav = syncMobileNav;
state.loaders.closeMobilePanels = closeMobilePanels;
state.loaders.loadTabletWorkspace = loadTabletWorkspace;
state.loaders.checkService = checkService;
state.loaders.refreshInfoFeedUnread = refreshInfoFeedUnread;
state.loaders.showSwUpdateBanner = showSwUpdateBanner;

/* 同步首帧水合：脚本解析到此立即用本地快照渲染，不等待网络请求、插件注册或 BridgeRouter 探测。 */
hydrateHomeFromCache();
document.addEventListener("DOMContentLoaded", async ()=>{
  hydrateBaseTabIcons();
  syncShellToolSlots();
  applyTheme((document.documentElement && document.documentElement.dataset.theme) || "light");
  const themeBtn = $("#theme-toggle");
  if(themeBtn) themeBtn.onclick = ()=>toggleTheme();
  bindModalDom();
  bindSemestersNavDom();
  bindHealthMonitorDom();
  bindSearchDom();
  state.AFFAIRS_VIEW = readAffairsView();
  hydrateHomeFromCache();
  ensurePluginMetaPromise();
  const coldFast = refreshHomeFastData("cold_start");
  try{
    const calMode = new URLSearchParams(location.search || "").get("cal");
    if(calMode === "month" || calMode === "week"){
      state.CALENDAR_MOUNT_OPTIONS = {mode: calMode};
    }
  }catch(e){ /* 不支持 URLSearchParams 时忽略深链参数 */ }
  const prefsTask = loadUiPrefs();
  try{ await loadSemesters(); }catch(err){ /* 学期注册表不可用时保持默认值 */ }
  try{ await refreshPlugins(false, true); }catch(err){ /* 插件清单不可用时保持基础三标签 */ }
  try{
    await prefsTask;
    state.AFFAIRS_VIEW = readAffairsView();
    applyAffairsChrome();
  }catch(err){}
  hydrateHomeFromCache();
  await Promise.allSettled([coldFast, loadHealth()]);
  loadChat(); bindEmptyActions(document);
  Promise.resolve(resumePendingChatPull()).catch(()=>{});
  refreshImportSpaceSelect(); bindImportHub();
  let rawHash = (location.hash||"").replace("#","");
  let [initial, initialSub] = rawHash.split("/");
  if(initial === "ddl") initial = "affairs";
  if(initial === "affairs") state.AFFAIRS_FILTER.status = "pending";
  if(initial && (BASE_TABS[initial] || (state.PLUGIN_META.nav_tabs||[]).some(t=>t.id===initial)
      || PLUGIN_ROUTE_INFO[initial])){
    const initialOpts = {skipFetch: initial === "today"};
    if(initial === "recall" && (initialSub === "exam" || initialSub === "board"))
      initialOpts.studyView = initialSub;
    switchTab(initial, initialOpts);
  }else{
    switchTab("today", {skipFetch: true});
  }
  window.addEventListener("hashchange", ()=>{
    let rawTab = (location.hash||"").replace("#","");
    let [hashTab, hashSub] = rawTab.split("/");
    if(hashTab === "ddl"){
      state.AFFAIRS_FILTER.status = "pending";
      hashTab = "affairs";
    }
    if(!hashTab) return;
    if(BASE_TABS[hashTab] || (state.PLUGIN_META.nav_tabs||[]).some(t=>t.id===hashTab)
       || PLUGIN_ROUTE_INFO[hashTab]){
      const opts = {};
      if(hashTab === "recall" && (hashSub === "exam" || hashSub === "board"))
        opts.studyView = hashSub;
      switchTab(hashTab, opts);
    }
  });
  maybeShowSetupWizard();
  installForegroundInstantSync();
});
$("#plugin-center").onclick = ()=>openPluginCenter();