import {
  state, $, api, toast, badge, fmtWhen, fmtDdlWindow, READ_ONLY,
  bridgeFetch, semesterized, deviceBridgeEnabled, localBootstrapToken, applyBootstrapToken,
  renderOnboarding, setTabBadge,
} from "./core.js";
import { esc } from "./rich_text.js";
import { openDrawer } from "./modal.js";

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
  try{ if(state.LAST_OVERVIEW){ renderOnboarding(state.LAST_OVERVIEW); state.loaders.renderSprintCard(state.LAST_OVERVIEW); state.loaders.renderExamCard(state.LAST_OVERVIEW); if(typeof state.loaders.syncStudySummaryCard === "function") state.loaders.syncStudySummaryCard(state.LAST_OVERVIEW); } }catch(err){}
  try{ if(typeof state.loaders.renderTodayExtras === "function") state.loaders.renderTodayExtras(state.LAST_OVERVIEW, state.LAST_AFFAIRS); }catch(err){}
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
function bindHealthMonitorDom(){
  const ss = $("#service-status");
  if(ss) ss.onclick = openHealthDrawer;
  setInterval(()=>{ loadHealth(); }, 60000);
}

export {
  DAEMON_HEARTBEAT_LABEL_SUFFIXES, DAEMON_HEARTBEATS, daemonHeartbeatFallback,
  daemonHeartbeatBody, daemonHeartbeatsHtml, loadDaemonHeartbeats,
  weaknessFallback, weaknessCardBody, renderWeaknessCard, loadWeaknessSummary,
  HOME_SNAPSHOT_KEY, readHomeSnapshot, writeHomeSnapshot, isAuthError, ddlTodayCard, affairsCard,
  showAuthHint, hideAuthHint, hasCachedAffairs, hasCachedDaemonHeartbeats, reconnectAuth,
  applyInfoFeedSummary, hydrateHomeFromCache, fetchTodayBundle, applyTodayBundle,
  refreshTodayCore, refreshHomeFastData, openHealthDrawer, loadHealth, bindHealthMonitorDom,
};
