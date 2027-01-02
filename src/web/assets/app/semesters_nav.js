import {
  state, $, $$, api, toast, READ_ONLY, BASE_TABS, TAB_RENDERERS,
  hasTab, loadCatalog, refreshPlugins, loadScript, setTabBadge,
  pluginAssetVer, scheduleNavOverflow, resolveTabRoute,
} from "./core.js";
import { esc } from "./rich_text.js";
import { showModal, closeModal } from "./modal.js";

/* ---------- 学期切换 / 教学周 ---------- */
function currentSemesterEntry(){
  return (state.SEMESTER.list||[]).find(item=>item.id === state.SEMESTER.current) || null;
}
function applySemesterChrome(){
  const select = $("#semester-select");
  select.innerHTML = (state.SEMESTER.list||[]).map(item=>`
    <option value="${esc(item.id)}" ${item.id===state.SEMESTER.current?"selected":""}>
      ${esc(item.display_name||item.id)}${item.active?"（活跃）":""}</option>`).join("") +
    `<option value="__manage__">管理学期…</option>`;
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
      switchTab(routeName, routeName === "recall" ? {keepStudyView: true} : undefined);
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
    switchTab(routeName, routeName === "recall" ? {keepStudyView: true} : undefined);
  }catch(err){
    toast("启用失败：" + err.message);
    if(btn){ btn.disabled = false; btn.textContent = "一键启用并打开"; }
  }
}
function switchTab(name, options){
  options = options || {};
  const route = resolveTabRoute(name, options);
  name = route.tab;
  if(route.view) state.STUDY_VIEW = route.view;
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
  const hash = name === "affairs" ? affairsHash()
    : name === "recall"
      ? ("#recall" + (state.STUDY_VIEW === "exam" || state.STUDY_VIEW === "board"
          ? "/" + state.STUDY_VIEW : ""))
      : "#" + name;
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
function bindSemestersNavDom(){
  const sel = $("#semester-select");
  if(sel) sel.onchange = event=>{
    const value = event.target.value;
    if(value === "__manage__"){
      event.target.value = state.SEMESTER.current;
      openSemesterConfig();
      return;
    }
    switchSemester(value);
  };
  $$("#tabs .tab").forEach(btn=>btn.onclick=()=>switchTab(btn.dataset.tab));
}

export {
  PLUGIN_ROUTE_INFO,
  applySemesterChrome, loadSemesters, switchSemester, openSemesterConfig,
  loadUiPrefs, getUiPref, saveUiPref,
  readAffairsView, applyAffairsChrome, setAffairsView, affairsHash,
  switchTab, bindSemestersNavDom,
};
