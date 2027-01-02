import {
  state, $, $$, esc, badge, CAT_BADGE, REPEAT_LABELS, READ_ONLY,
  fmtWhen, fmtDdlWindow, ddlKindLabel, ddlPrecisionLabel, ddlPrecisionHint,
  ddlMatchesAffairsFilter, normCourseName, joinDdlMoment, fillDdlMoment, whenHtml, ddlMomentParts,
  api, action, toast, showModal, closeModal, openMaterial, openLecture, switchTab, hasTab,
  bindEmptyActions, notifyDdlChanged, markCompleteButtons, markReopenButtons, ddlTone,
  openPluginSettings, openPluginCenter, togglePlugin, openSmartParse, closeAffairsMenu,
  writeHomeSnapshot, isAuthError, showAuthHint, hideAuthHint, affairsCard, hasCachedAffairs,
  readHomeSnapshot, hydrateHomeFromCache, renderAffairsShortcuts, applyAffairsChrome, setAffairsView,
  saveUiPref, loadScript, pluginAssetVer,
} from "./core.js";
import { mdToHtml } from "./rich_text.js";
import { loadToday, renderOverviewKpis } from "./today.js";
import { findMaterial } from "./spaces.js";

/* ---------- 事务与监控 ---------- */
function computeQuickReschedule(item, preset, nowDate){
  const ref = nowDate instanceof Date ? nowDate : new Date();
  const parseMoment = raw => {
    const m = String(raw || "").trim().match(/^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}:\d{2}))?/);
    if(!m) return null;
    return {year: Number(m[1]), month: Number(m[2]), day: Number(m[3]), time: m[4] || ""};
  };
  const fmtShift = (parts, deltaDays) => {
    const d = new Date(parts.year, parts.month - 1, parts.day + deltaDays);
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}${parts.time ? " " + parts.time : ""}`;
  };
  const baseDue = parseMoment(item && item.due) || {
    year: ref.getFullYear(), month: ref.getMonth() + 1, day: ref.getDate(), time: ""
  };
  const baseDate = new Date(baseDue.year, baseDue.month - 1, baseDue.day);
  let delta = 1;
  if(preset === "7d") delta = 7;
  else if(preset === "next_mon"){
    const dow = baseDate.getDay();
    delta = ((8 - dow) % 7) || 7;
  }
  const nextDue = fmtShift(baseDue, delta);
  const startParts = parseMoment(item && item.start_at);
  const nextStart = startParts ? fmtShift(startParts, delta) : "";
  const result = {due: nextDue};
  if(startParts) result.start_at = nextStart;
  return result;
}
function renderDdl(d, tone){
  const isEvent = d.kind === "event" || d.kind === "exam";
  const isNotice = String(d.kind || "").trim().toLowerCase() === "notice";
  const placeText = String(d.location || d.place || "").trim();
  const precisionHint = ddlPrecisionHint(d);
  const rows = [
    ["空间", d.course], ["类型", ddlKindLabel(d.kind)], ["地点", placeText],
    ["开始时间", d.start_at ? fmtWhen(d.start_at) : ""],
    ["结束 / 截止", d.due ? fmtWhen(d.due) : ""],
    ["原文说法", d.raw_time_phrase || ""],
    ["来源", d.source_label || d.source], ["发布时间", d.published_at],
    ["时间精度", ddlPrecisionLabel(d.time_precision) + (precisionHint ? " · " + precisionHint : "")],
    ["重复周期", d.repeat ? (REPEAT_LABELS[d.repeat] || d.repeat) : ""],
    ["截止确认", d.due_confirmed === true ? "已确认" : (d.due_confirmed === false ? "待确认" : "")],
    ["完成时间", d.completed_at], ["完成人", d.completed_by],
  ].filter(([k,v])=>v !== undefined && v !== null && String(v).trim() !== "");
  const sourceRef = (d.source_ref && typeof d.source_ref === "object") ? d.source_ref : null;
  const sourceStem = sourceRef ? String(sourceRef.lecture_stem || "").trim() : "";
  const attachItems = d.attachments || [];
  const attachTotal = Number(d.attachments_total || attachItems.length || 0);
  const attach = attachItems.length ? `
    <details class="ddl-attach-group"${d.attachments_collapsed ? "" : " open"}>
      <summary class="sec-title" style="margin-top:10px">关联资料
        <span class="hint">展示 ${attachItems.length} / 共 ${attachTotal} 份 · 已优先匹配总复习 / 速查 / 真题 / 习题 / 最新讲义，点击展开</span></summary>
      ${attachItems.map(m=>`<div class="attach-row">
        ${badge((CAT_BADGE[m.category]||["slate","其他"])[0],m.category)}
        <span class="a-name">${esc(m.name)}</span>
        <button class="btn small" data-ddl-preview="${esc(m.key)}">预览</button>
        <a class="btn small" href="${esc(m.url)}" target="_blank" rel="noreferrer">新窗口</a>
      </div>`).join("")}
    </details>` : "";
  const link = d.link ? `<div class="actions"><a class="btn small" href="${esc(d.link)}"
    target="_blank" rel="noreferrer">打开来源链接</a></div>` : "";
  const statusBadge = d.status === "completed"
    ? `<button type="button" class="badge slate ddl-reopen-badge" data-reopen="${esc(d.id)}"
        data-title="${esc(d.title||"")}" title="点击恢复为待办" aria-label="恢复待办">✓ 已完成</button>`
    : (isNotice
      ? badge("slate", "通知")
      : badge(tone==="red"?"red":tone==="amber"?"amber":tone==="blue"?"blue":isEvent?"blue":"slate",
          isEvent ? "日程" : "待办"));
  const unconfirmedBadge = d.due_confirmed === false
    ? `<span class="badge amber ddl-unconfirmed-badge">待确认</span>` : "";
  const isReadOnly = typeof READ_ONLY === "function" ? READ_ONLY() : false;
  const selected = typeof state !== "undefined" && state.SELECTED_DDL_IDS &&
    state.SELECTED_DDL_IDS.has(String(d.id));
  const quickResched = (d.status === "pending" && !isNotice) ? `<span class="ddl-quick-shifts">
      <button type="button" class="btn ghost small" data-ddl-resched="${d.id}" data-ddl-preset="1d"${isReadOnly ? " disabled" : ""}>+1天</button>
      <button type="button" class="btn ghost small" data-ddl-resched="${d.id}" data-ddl-preset="next_mon"${isReadOnly ? " disabled" : ""}>下周一</button>
      <button type="button" class="btn ghost small" data-ddl-resched="${d.id}" data-ddl-preset="7d"${isReadOnly ? " disabled" : ""}>+7天</button>
    </span>` : "";
  return `<div class="ddl-card-row" data-ddl-row="${esc(d.id)}">
    <input type="checkbox" class="ddl-bulk-chk" data-ddl-select="${esc(d.id)}"
      aria-label="选择待办 #${esc(d.id)}"${selected ? " checked" : ""}${isReadOnly ? " disabled" : ""}>
    <details class="ddl-card ${tone}" data-ddl-id="${esc(d.id)}">
    <summary>
      ${statusBadge}
      ${unconfirmedBadge}
      ${d.repeat?badge("violet",REPEAT_LABELS[d.repeat]||d.repeat):""}
      <span class="d-title">${esc(d.title)}</span>
      <span class="d-due">${esc(fmtDdlWindow(d))}${precisionHint?`<span class="d-precision-hint">（${esc(precisionHint)}）</span>`:""}</span>
      ${placeText?`<span class="d-place">@${esc(placeText)}</span>`:""}
      <span class="meta">#${d.id}${d.course?" · "+esc(d.course):""}</span>
      <button type="button" class="ddl-summary-ignore" data-ddl-ignore="${esc(d.id)}"
        title="忽略该条目" aria-label="忽略该条目"${isReadOnly?" disabled":""}>忽略</button>
    </summary>
    <div class="d-body">
      ${(d.summary||d.note||d.quote)?`<div class="md" style="margin-bottom:8px">${mdToHtml([d.summary,d.note,d.quote].filter(Boolean).join("\n\n"))}</div>`:""}
      ${rows.length?`<div class="meta-grid">${rows.map(([k,v])=>`<div><b>${esc(k)}</b>${esc(v)}</div>`).join("")}</div>`:""}
      ${(d.sources||[]).length?`<div class="meta">来源：${d.sources.map(s=>esc(s)).join(" · ")}</div>`:""}
      ${link}
      ${attach}
      <div class="actions">
        ${d.due_confirmed===false ? `<button type="button" class="btn small" data-ddl-confirm="${d.id}"
          ${isReadOnly?"disabled":""}>确认日期</button>` : ""}
        <button class="btn small" data-ddl-edit="${d.id}"
          ${isReadOnly?"disabled":""}>编辑</button>
        ${(!isNotice && d.status==="pending") ? `<button type="button" class="btn ghost small" data-ddl-notice="${d.id}"
          ${isReadOnly?"disabled":""}>转为通知</button>` : ""}
        ${(isNotice && d.status==="pending") ? `<button type="button" class="btn ghost small" data-ddl-unnotice="${d.id}"
          ${isReadOnly?"disabled":""}>恢复为待办</button>` : ""}
        <button type="button" class="btn ghost small" data-ddl-ignore="${d.id}"
          ${isReadOnly?"disabled":""}>忽略</button>
        ${quickResched}
        ${sourceStem ? `<button type="button" class="btn small" data-ddl-lecture="${esc(d.course||"")}|${esc(sourceStem)}">定位到讲义</button>` : ""}
        ${(typeof state !== "undefined" ? state.DDL_SUBMIT_ENABLED : (typeof DDL_SUBMIT_ENABLED !== "undefined" && DDL_SUBMIT_ENABLED)) ? `<button class="btn small" data-ddl-submit="${d.id}"
          data-course="${esc(d.course||"")}" data-title="${esc(d.title||"")}">投递附件…</button>` : ""}
        ${d.status==="pending"
          ? `<button class="btn primary small" data-complete="${d.id}"
              data-title="${esc(d.title||"")}">标记完成</button>`
          : `<button class="btn small" data-reopen="${d.id}"
              data-title="${esc(d.title||"")}">↩ 恢复待办</button>`}
      </div>
    </div>
  </details>
  </div>`;
}

/* ---------- 待确认收件箱（pending_confirm；无条目时完全不渲染） ---------- */
function renderPendingConfirmInbox(items){
  const rows = (items || []).filter(item =>
    item && String(item.status || "") === "pending_confirm");
  if(!rows.length) return "";
  const isReadOnly = typeof READ_ONLY === "function" ? READ_ONLY() : false;
  return `<details class="ddl-inbox">
    <summary><span class="ddl-inbox-title">待确认（${rows.length} 条）</span>
      <span class="ddl-inbox-hint">抽取的待核验条目，确认后才进入待办与提醒</span></summary>
    <div class="ddl-inbox-body">
      ${rows.map(d=>{
        const when = String(d.published_at || d.timestamp || d.due || "").trim();
        return `<div class="ddl-inbox-row" data-ddl-inbox-row="${esc(d.id)}">
          <span class="ddl-inbox-name">${esc(d.title || "")}</span>
          <span class="ddl-inbox-meta">${d.course ? esc(d.course) : "未归属"}${when ? " · " + esc(fmtWhen(when)) : ""}</span>
          <span class="ddl-inbox-actions">
            <button type="button" class="btn primary small" data-ddl-pconfirm="${esc(d.id)}"${isReadOnly ? " disabled" : ""}>确认</button>
            <button type="button" class="btn ghost small" data-ddl-pignore="${esc(d.id)}"${isReadOnly ? " disabled" : ""}>忽略</button>
          </span>
        </div>`;
      }).join("")}
    </div>
  </details>`;
}

function renderAffairsList(data){
  const box = $("#affairs-body");
  if(!box) return;
  const pending = data.pending_ddls || [];
  const completed = data.completed_ddls || [];
  const inbox = data.pending_confirm_ddls || [];
  const hasDdls = pending.length > 0 || completed.length > 0 || inbox.length > 0;
  const emptyBanner = hasDdls ? "" : `<div class="onboard-card">
      <div><div class="onboard-kicker">事务</div>
        <h2>还没有待办</h2>
        <p>添加第一条待办；也可以回概览页加载生活与项目演示数据，看看完整的 DDL 与周期性提醒。</p></div>
      <div class="onboard-actions">
        <button class="btn primary small" data-empty="ddl">添加待办</button>
        <button class="btn small" data-empty="demo">加载演示数据</button>
        <button class="btn small" data-empty="today">回到概览</button>
      </div></div>`;
  const courseMap = new Map();
  [...pending, ...completed].forEach(item => {
    const name = String(item.course || "").trim();
    if(!name) return;
    const key = normCourseName(name);
    if(!courseMap.has(key)) courseMap.set(key, name);
  });
  const courses = Array.from(courseMap.values()).sort();
  if(state.AFFAIRS_FILTER.course && !courses.some(name =>
      normCourseName(name) === normCourseName(state.AFFAIRS_FILTER.course))){
    state.AFFAIRS_FILTER.course = "";
  }
  const match = item => ddlMatchesAffairsFilter(item);
  const pendingRows = pending.filter(match);
  const completedRows = completed.filter(match);
  const status = state.AFFAIRS_FILTER.status;
  const statusPills = [["pending","未完成"],["completed","已完成"],["all","全部"]]
    .map(([key,label])=>`<button type="button" data-ddl-status="${key}"
      class="${status === key ? "active" : ""}">${label}</button>`).join("");
  const courseOptions = [`<option value="">全部课程</option>`].concat(
    courses.map(name=>`<option value="${esc(name)}"
      ${normCourseName(state.AFFAIRS_FILTER.course) === normCourseName(name) ? "selected" : ""}>${esc(name)}</option>`)).join("");
  const kindFilter = String(state.AFFAIRS_FILTER.kind || "");
  const kindOptions = [["", "全部类型"], ["task", "仅任务 (task)"],
    ["event", "仅日程·考试 (event)"], ["exam", "纯考试"],
    ["unconfirmed", "待确认 / 未排期"]]
    .map(([key,label])=>`<option value="${key}"
      ${kindFilter === key ? "selected" : ""}>${label}</option>`).join("");
  const notifyFilterChanged = ()=>{
    try{
      document.dispatchEvent(new CustomEvent("folioforge:affairs-filter-changed",
        {detail: {status: state.AFFAIRS_FILTER.status, course: state.AFFAIRS_FILTER.course,
                  kind: state.AFFAIRS_FILTER.kind}}));
    }catch(e){}
  };
  let content = "";
  if(!hasDdls){
    content = `<div class="empty ddl-empty-tip">还没有待办。点上方「+ 添加待办」，
      或在「更多操作 → 智能解析待办」粘贴一段通知。</div>`;
  }else if(status === "pending"){
    content = pendingRows.length
      ? pendingRows.map(d=>renderDdl(d, ddlTone(d))).join("")
      : `<div class="empty">这个筛选下没有未完成待办。</div>`;
  }else if(status === "completed"){
    content = completedRows.length
      ? completedRows.map(d=>renderDdl(d, "slate")).join("")
      : `<div class="empty">还没有已完成待办。</div>`;
  }else{
    content = (pendingRows.map(d=>renderDdl(d, ddlTone(d))).join("")
      || `<div class="empty">没有未完成待办。</div>`) +
      (completedRows.length ? `<details class="ddl-done-group">
        <summary>已完成 ${completedRows.length} 条（默认折叠）</summary>
        ${completedRows.map(d=>renderDdl(d, "slate")).join("")}
      </details>` : "");
  }
  box.innerHTML = `${renderPendingConfirmInbox(inbox)}${emptyBanner}
    <div class="card">
      <div class="card-hd">
        <div><h2>待办清单</h2>
          <p class="sub">共 ${pending.length} 条未完成${completed.length
            ? ` · ${completed.length} 条已完成` : ""}；勾选左侧方块可批量选择，再用上方「批量完成」一键标记完成。</p></div>
      </div>
      <div class="ddl-filter-bar">
        <div class="seg status" id="ddl-status-filter">${statusPills}</div>
        <select id="ddl-course-filter" title="按课程筛选">${courseOptions}</select>
        <select id="ddl-kind-filter" title="按类型筛选">${kindOptions}</select>
        <span class="spacer"></span>
        <span class="hint">按截止时间排序</span>
      </div>
      <div class="ddl-bulk-bar" id="ddl-bulk-bar" hidden>
        <b id="ddl-bulk-count">已选 0 项</b>
        <button type="button" class="btn ghost small" data-ddl-bulk-select="all">全选当前</button>
        <button type="button" class="btn ghost small" data-ddl-bulk-select="clear">清空</button>
        <span class="spacer"></span>
        <button type="button" class="btn primary small" data-ddl-bulk="complete">批量完成</button>
        <button type="button" class="btn small" data-ddl-bulk="confirm">批量确认日期</button>
        <button type="button" class="btn ghost small" data-ddl-bulk="notice">批量转为通知</button>
        <button type="button" class="btn ghost small" data-ddl-bulk="unnotice">批量恢复为待办</button>
      </div>
      <div id="ddl-list">${content}</div>
    </div>`;
  box.querySelectorAll("[data-ddl-status]").forEach(btn=>{
    btn.onclick = ()=>{
      state.AFFAIRS_FILTER.status = btn.dataset.ddlStatus;
      renderAffairsList(state.LAST_AFFAIRS || data);
      notifyFilterChanged();
    };
  });
  const courseSelect = box.querySelector("#ddl-course-filter");
  if(courseSelect){
    courseSelect.onchange = ()=>{
      state.AFFAIRS_FILTER.course = courseSelect.value;
      renderAffairsList(state.LAST_AFFAIRS || data);
      notifyFilterChanged();
    };
  }
  const kindSelect = box.querySelector("#ddl-kind-filter");
  if(kindSelect){
    kindSelect.onchange = ()=>{
      state.AFFAIRS_FILTER.kind = kindSelect.value;
      renderAffairsList(state.LAST_AFFAIRS || data);
      notifyFilterChanged();
    };
  }
  box.querySelectorAll("details.ddl-card").forEach(card=>{
    card.addEventListener("toggle", ()=>{
      if(card.open) state.SELECTED_DDL_ID = String(card.dataset.ddlId || "");
    });
    card.addEventListener("click", ()=>{
      state.SELECTED_DDL_ID = String(card.dataset.ddlId || "");
    });
  });
  markCompleteButtons(box, ()=>loadAffairs());
  markReopenButtons(box, ()=>loadAffairs());
  box.querySelectorAll("[data-ddl-edit]").forEach(btn=>{
    btn.onclick = ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      openDdlEdit(btn.dataset.ddlEdit);
    };
  });
  box.querySelectorAll("[data-ddl-confirm]").forEach(btn=>{
    btn.onclick = async ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      const ddlId = Number(btn.dataset.ddlConfirm);
      const record = findDdlRecord(ddlId);
      if(!record || !String(record.due || "").trim()){
        openDdlEdit(ddlId);
        return;
      }
      btn.disabled = true;
      try{
        await action("ddl.update", {id: ddlId, due_confirmed: true});
        toast("已确认日期");
        notifyDdlChanged("host");
        loadToday();
        loadAffairs();
      }catch(err){
        toast(err.message);
        btn.disabled = false;
      }
    };
  });
  box.querySelectorAll("[data-ddl-notice]").forEach(btn=>{
    btn.onclick = async ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      const ddlId = Number(btn.dataset.ddlNotice);
      btn.disabled = true;
      try{
        await action("ddl.update", {id: ddlId, kind: "notice"});
        toast("已转为通知");
        notifyDdlChanged("host");
        loadToday();
        loadAffairs();
      }catch(err){
        toast(err.message);
        btn.disabled = false;
      }
    };
  });
  box.querySelectorAll("[data-ddl-unnotice]").forEach(btn=>{
    btn.onclick = async ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      const ddlId = Number(btn.dataset.ddlUnnotice);
      btn.disabled = true;
      try{
        await action("ddl.update", {id: ddlId, kind: "assignment"});
        toast("已恢复为待办");
        notifyDdlChanged("host");
        loadToday();
        loadAffairs();
      }catch(err){
        toast(err.message);
        btn.disabled = false;
      }
    };
  });
  box.querySelectorAll("[data-ddl-pconfirm]").forEach(btn=>{
    btn.onclick = async ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      if(READ_ONLY()){ toast("历史学期为只读视图，请先切回活跃学期再写入。"); return; }
      const ddlId = Number(btn.dataset.ddlPconfirm);
      btn.disabled = true;
      try{
        await action("ddl.confirm_pending", {id: ddlId});
        toast("已确认，转入待办");
        notifyDdlChanged("host");
        loadToday();
        loadAffairs();
      }catch(err){
        toast(err.message);
        btn.disabled = false;
      }
    };
  });
  box.querySelectorAll("[data-ddl-ignore]").forEach(btn=>{
    btn.onclick = async ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      if(READ_ONLY()){ toast("历史学期为只读视图，请先切回活跃学期再写入。"); return; }
      const ddlId = Number(btn.dataset.ddlIgnore);
      btn.disabled = true;
      try{
        await action("ddl.update", {id: ddlId, status: "ignored"});
        toast("已忽略，不再显示");
        notifyDdlChanged("host");
        loadToday();
        loadAffairs();
      }catch(err){
        toast(err.message);
        btn.disabled = false;
      }
    };
  });
  box.querySelectorAll("[data-ddl-pignore]").forEach(btn=>{
    btn.onclick = async ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      if(READ_ONLY()){ toast("历史学期为只读视图，请先切回活跃学期再写入。"); return; }
      const ddlId = Number(btn.dataset.ddlPignore);
      btn.disabled = true;
      try{
        await action("ddl.ignore_pending", {id: ddlId});
        toast("已忽略，不再提醒");
        notifyDdlChanged("host");
        loadToday();
        loadAffairs();
      }catch(err){
        toast(err.message);
        btn.disabled = false;
      }
    };
  });
  box.querySelectorAll("[data-ddl-lecture]").forEach(btn=>{
    btn.onclick = ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      const spec = btn.dataset.ddlLecture || "";
      const [course, stem] = spec.split("|");
      if(course && stem && hasTab("notes") && window.FolioForge &&
         typeof window.FolioForge.openNotesLecture === "function"){
        window.FolioForge.openNotesLecture(course, stem);
        switchTab("notes");
      }else{
        openLecture(spec);
      }
    };
  });
  box.querySelectorAll("[data-ddl-submit]").forEach(btn=>{
    btn.onclick = ()=>submitDdlAttachment(btn);
  });
  box.querySelectorAll("[data-ddl-preview]").forEach(btn=>{
    btn.onclick=()=>openMaterial(findMaterial(btn.dataset.ddlPreview));
  });
  const syncBulkBar = ()=>{
    const sel = state.SELECTED_DDL_IDS || (state.SELECTED_DDL_IDS = new Set());
    const visibleIds = new Set(Array.from(box.querySelectorAll("[data-ddl-select]")).map(el=>String(el.dataset.ddlSelect)));
    Array.from(sel).forEach(id=>{ if(!visibleIds.has(id)) sel.delete(id); });
    const bar = box.querySelector("#ddl-bulk-bar");
    const cnt = box.querySelector("#ddl-bulk-count");
    if(bar) bar.hidden = sel.size === 0;
    if(cnt) cnt.textContent = `已选 ${sel.size} 项`;
  };
  syncBulkBar();
  box.querySelectorAll("[data-ddl-select]").forEach(chk=>{
    chk.onchange = ()=>{
      const id = String(chk.dataset.ddlSelect || "");
      if(chk.checked) state.SELECTED_DDL_IDS.add(id);
      else state.SELECTED_DDL_IDS.delete(id);
      syncBulkBar();
    };
  });
  box.querySelectorAll("[data-ddl-bulk-select]").forEach(btn=>{
    btn.onclick = ()=>{
      const selectAll = btn.dataset.ddlBulkSelect === "all";
      box.querySelectorAll("[data-ddl-select]").forEach(chk=>{
        if(chk.disabled) return;
        chk.checked = selectAll;
        const id = String(chk.dataset.ddlSelect || "");
        if(selectAll) state.SELECTED_DDL_IDS.add(id);
        else state.SELECTED_DDL_IDS.delete(id);
      });
      syncBulkBar();
    };
  });
  box.querySelectorAll("[data-ddl-bulk]").forEach(btn=>{
    btn.onclick = async ()=>{
      if(READ_ONLY()){ toast("历史学期为只读视图，请先切回活跃学期再写入。"); return; }
      const ids = Array.from(state.SELECTED_DDL_IDS || []).map(Number).filter(n=>n > 0);
      if(!ids.length) return;
      const mode = btn.dataset.ddlBulk;
      box.querySelectorAll("[data-ddl-bulk]").forEach(b=>{ b.disabled = true; });
      let ok = 0, failed = 0;
      for(const ddlId of ids){
        try{
          if(mode === "complete") await action("ddl.complete", {id: ddlId});
          else if(mode === "confirm") await action("ddl.update", {id: ddlId, due_confirmed: true});
          else if(mode === "notice") await action("ddl.update", {id: ddlId, kind: "notice"});
          else if(mode === "unnotice") await action("ddl.update", {id: ddlId, kind: "assignment"});
          ok += 1;
        }catch(err){ failed += 1; }
      }
      state.SELECTED_DDL_IDS.clear();
      notifyDdlChanged("host");
      await Promise.allSettled([loadToday(), loadAffairs()]);
      toast(failed ? `批量操作成功 ${ok} 项，失败 ${failed} 项` : `已完成批量操作（${ok} 项）`);
    };
  });
  box.querySelectorAll("[data-ddl-resched]").forEach(btn=>{
    btn.onclick = async ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      if(READ_ONLY()){ toast("历史学期为只读视图，请先切回活跃学期再写入。"); return; }
      const ddlId = Number(btn.dataset.ddlResched);
      const record = findDdlRecord(ddlId);
      if(!record){ toast("未找到该待办"); return; }
      const patch = computeQuickReschedule(record, btn.dataset.ddlPreset);
      btn.disabled = true;
      try{
        await action("ddl.update", Object.assign({id: ddlId}, patch));
        toast("已改期至 " + patch.due);
        notifyDdlChanged("host");
        loadToday();
        loadAffairs();
      }catch(err){
        toast(err.message);
        btn.disabled = false;
      }
    };
  });
  bindEmptyActions(box);
}

function fileToBase64(file){
  return new Promise((resolve, reject)=>{
    const reader = new FileReader();
    reader.onerror = ()=>reject(new Error("读取文件失败"));
    reader.onload = ()=>{
      const text = String(reader.result||"");
      resolve(text.includes(",") ? text.split(",",2)[1] : text);
    };
    reader.readAsDataURL(file);
  });
}
async function submitDdlAttachment(btn){
  const ddlId = btn.dataset.ddlSubmit;
  const title = btn.dataset.title || "";
  const course = btn.dataset.course || "";
  const picker = document.createElement("input");
  picker.type = "file";
  picker.onchange = async ()=>{
    const file = picker.files && picker.files[0];
    if(!file) return;
    if(file.size > 25 * 1024 * 1024){ toast("附件需在 25MB 以内"); return; }
    if(!window.confirm(`确认把《${title || "该待办"}》的附件「${file.name}」投递给外部系统？`)) return;
    btn.disabled = true; btn.textContent = "投递中…";
    try{
      const filedata_b64 = await fileToBase64(file);
      const data = await api("/api/ddl/submit",{method:"POST",body:JSON.stringify({
        ddl_id: ddlId, course_id: course, title: title,
        filename: file.name, filedata_b64: filedata_b64
      })});
      toast(data.reply || "已投递");
    }catch(err){ toast(err.message); }
    finally{ btn.disabled = false; btn.textContent = "投递附件…"; }
  };
  picker.click();
}

function _syncCount(value){
  if(value === null || value === undefined || value === "") return null;
  const num = Number(value);
  return Number.isFinite(num) ? Math.max(0, Math.floor(num)) : null;
}
function syncEntryBadge(entry){
  entry = entry || {};
  const summary = String(entry.summary || "");
  const source = String(entry.source || "");
  let fresh = _syncCount(entry.new_items);
  if(fresh === null) fresh = _syncCount(entry.new_count);
  if(fresh === null){
    const match = summary.match(/本轮新处理\s*(\d+)/);
    if(match) fresh = Number(match[1]);
  }
  let unread = _syncCount(entry.unread);
  if(unread === null){
    const match = summary.match(/未读\s*(\d+)\s*封/);
    if(match) unread = Number(match[1]);
  }
  const isMail = /邮箱|邮件|mail/i.test(source) ||
    /未读\s*\d+\s*封/.test(summary) || /本轮新处理/.test(summary);
  if(isMail){
    if(fresh !== null && fresh > 0) return badge("blue", "新增 " + fresh);
    return badge("slate", "未读 " + (unread === null ? 0 : unread));
  }
  if(fresh !== null && fresh > 0) return badge("blue", "新增 " + fresh);
  const found = _syncCount(entry.items_found);
  return found && found > 0 ? badge("blue", "新增 " + found) : "";
}

function renderAffairsSideCards(data){
  const sync = data.sync || {entries:[],
    watch:{enabled:false,targets:0,recent_events:0}, hint:""};
  const syncBox = $("#monitor-sync-entries");
  if(syncBox){
    syncBox.innerHTML = (sync.entries||[]).map(entry=>`
      <div class="sync-card">
        <div class="sync-card-hd">
          ${badge(entry.status==="ok"?"green":entry.status==="error"?"red":"amber", entry.source)}
          ${whenHtml(entry.last_run_at)}
          ${syncEntryBadge(entry)}
        </div>
        <div class="sync-card-sum">${esc(entry.summary||"")}</div>
        ${(entry.highlights||[]).map(text=>`<div class="sync-high">· ${esc(text)}</div>`).join("")}
      </div>`).join("")
      || `<div class="empty">${esc(sync.hint||"暂无外部同步摘要。")}</div>`;
  }
  const watchBox = $("#monitor-watch");
  if(watchBox) watchBox.innerHTML = `
    ${badge(sync.watch.enabled?"green":"slate", sync.watch.enabled?"网页监控已启用":"网页监控未启用")}
    <span class="meta">${sync.watch.targets} 条规则 · 最近事件 ${sync.watch.recent_events} 条</span>`;
  const brief = data.brief || {};
  const detail = data.notify_detail || {counts:{},items:[]};
  const briefBox = $("#brief-body");
  if(briefBox){
    briefBox.innerHTML = `
      <h3>今日简报与监控规则</h3>
      ${brief.exists ? `
        <div class="meta">${esc(brief.name||"")} · 生成于 ${esc(brief.generated_at||"")}</div>
        <div class="brief-text">${esc((brief.markdown||"").slice(0,2400))}</div>`
        : `<div class="empty">${esc(brief.hint||"还没有简报。")}</div>`}
      <h3>通知队列明细流</h3>
      <div class="badges" style="margin-bottom:6px">
        ${badge("slate",`总记录 ${(detail.counts||{}).total||0}`)}
        ${badge("amber",`待发 ${(detail.counts||{}).queued||0}`)}
        ${badge("green",`已发 ${(detail.counts||{}).sent||0}`)}
        ${badge("red",`丢弃 ${(detail.counts||{}).dropped||0}`)}
      </div>
      ${(detail.items||[]).map(item=>`
        <details class="queue-row">
          <summary>${badge(item.bucket==="sent"?"green":item.bucket==="dropped"?"red":item.bucket==="failed"?"amber":"slate", item.status)}
            <span class="meta">${esc(item.updated||item.timestamp||"")}</span>
            <span class="meta">${esc((item.content||"").slice(0,80))}</span></summary>
          <div class="queue-content">${esc(item.content||"")}
            ${item.last_error?`\n错误：${esc(item.last_error)}`:""}</div>
        </details>`).join("")||`<div class="empty">队列为空。</div>`}
      <h3>监控规则</h3>
      <div class="meta">${(data.watch||{}).enabled?"已启用":"未启用"} ·
        ${((data.watch||{}).targets||[]).map(t=>esc(t)).join("、")||"还没有监控规则"}</div>`;
  }
  const statusSummary = $("#affairs-status-summary");
  if(statusSummary){
    const entries = sync.entries || [];
    const okCount = entries.filter(entry=>entry.status === "ok").length;
    const queued = Number((detail.counts||{}).queued || 0);
    const rules = (data.watch || {}).targets || [];
    const watchState = (data.watch || {}).enabled ? "已启用" : "未启用";
    statusSummary.textContent = `外部同步 ${entries.length} 项${entries.length ? `（正常 ${okCount}）` : ""} · 晨报 ${brief.exists ? "已生成" : "未生成"} · 待发 ${queued} · 监控${watchState} ${rules.length} 条`;
  }
}

async function loadAffairs(){
  try{
    const data = await api("/api/affairs");
    state.LAST_AFFAIRS = data;
    state.AFFAIRS_DATA = data;
    applyAffairsChrome();
    renderAffairsList(data);
    renderAffairsSideCards(data);
    renderAffairsShortcuts();
    loadTimetable();
    if(state.AFFAIRS_VIEW === "calendar"){
      mountAffairsCalendar(state.CALENDAR_MOUNT_OPTIONS);
      state.CALENDAR_MOUNT_OPTIONS = null;
    }
    hideAuthHint(affairsCard());
  }catch(err){
    const body = $("#affairs-body");
    if(isAuthError(err) && hasCachedAffairs()){
      if(!state.LAST_AFFAIRS && readHomeSnapshot()){
        try{ hydrateHomeFromCache(); }catch(hydrateErr){}
      }
      if(body && !(body.querySelector && body.querySelector(".card")) && state.LAST_AFFAIRS){
        try{
          state.AFFAIRS_DATA = state.LAST_AFFAIRS;
          applyAffairsChrome();
          renderAffairsList(state.LAST_AFFAIRS);
          renderAffairsSideCards(state.LAST_AFFAIRS);
          renderAffairsShortcuts();
        }catch(renderErr){}
      }
      showAuthHint(affairsCard(), "affairs");
      return;
    }
    if(isAuthError(err)){
      if(body && !(body.querySelector && body.querySelector(".card"))){
        body.innerHTML = `<div class="card"><div class="card-hd"><div><h2>待办清单</h2>
          <p class="sub">未鉴权，暂无已缓存内容。</p></div></div>
          <div class="empty">请点击右上角「未鉴权 / 点击自动重连」恢复数据。</div></div>`;
      }
      showAuthHint(affairsCard(), "affairs");
      return;
    }
    if(body) body.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
  }
}
$("#watch-run").onclick = async ()=>{
  try{ const result = await action("watchers.run",{dry_run:true});
    toast(`监控预览：${result.counts.events} 条事件 / ${result.counts.ddls} 条 DDL`);
    loadAffairs(); }catch(err){ toast(err.message); }
};
$("#notify-preview").onclick = async ()=>{
  try{ const result = await action("notifier.flush",{dry_run:true});
    toast(`队列预览：${result.counts.selected} 条待发`); loadAffairs();
  }catch(err){ toast(err.message); }
};
$("#brief-build").onclick = async ()=>{
  try{
    const result = await action("brief.build",{});
    toast("晨间简报已生成：" + (result.date || ""));
    loadAffairs();
  }catch(err){ toast(err.message); }
};

/* ---------- 可视化日历挂载（calendar_sync 插件 + 内置只读降级） ---------- */
function calendarPlugin(){
  return (state.PLUGIN_META.plugins||[]).find(plugin =>
    plugin.enabled && plugin.calendar_view &&
    plugin.calendar_view.render) || null;
}
function registerCalendarView(pluginId, mountFn){
  if(pluginId && typeof mountFn === "function"){
    state.CALENDAR_RENDERERS[pluginId] = mountFn;
  }
}
async function ensureCalendarRenderer(){
  const plugin = calendarPlugin();
  if(!plugin) return null;
  if(state.CALENDAR_RENDERERS[plugin.id]) return state.CALENDAR_RENDERERS[plugin.id];
  const ver = pluginAssetVer(plugin.version);
  const src = "/plugin-assets/" + plugin.id + "/" + plugin.calendar_view.render
    + "?v=" + encodeURIComponent(ver);
  try{
    if(!state.CALENDAR_SCRIPT) state.CALENDAR_SCRIPT = loadScript(src);
    await state.CALENDAR_SCRIPT;
  }catch(err){
    toast("日历组件加载失败：" + err.message);
    state.CALENDAR_SCRIPT = null;
    return null;
  }
  return state.CALENDAR_RENDERERS[plugin.id] || null;
}
function renderFallbackCalendar(box, options){
  const plugin = (state.PLUGIN_META.plugins||[]).find(item=>item.id === "calendar_sync");
  const enabled = Boolean(plugin && plugin.enabled);
  const entries = (state.TIMETABLE && state.TIMETABLE.entries) || [];
  const week = state.TIMETABLE && state.TIMETABLE.today ? state.TIMETABLE.today.teaching_week : null;
  const days = TT_WEEKDAYS.map((label, index)=>{
    const rows = entries.filter(entry =>
      Number(entry.weekday) === index + 1 &&
      (week === null || week === undefined ||
        (entry.weeks||[]).map(Number).includes(week)));
    return `<div class="cal-fallback-day"><b>${label}</b>
      ${rows.map(row=>`<div class="fc-item">${esc(String(row.start_time||"").slice(0,5))} ${esc(row.title)}</div>`).join("")
      || `<span class="meta">—</span>`}</div>`;
  }).join("");
  box.innerHTML = `<div class="card">
    <div class="card-hd">
      <div><h2>日历视图 · 只读排期</h2>
        <p class="sub">可视化周 / 月日历由 calendar_sync 官方插件提供挂载；${enabled
          ? "插件已启用但组件暂未就绪，以下为内置只读排期。"
          : "插件当前处于停用状态，以下为本学期内置只读排期。"}</p></div>
      <div class="actions" style="margin-left:auto">
        <button class="btn primary small" id="enable-calendar-plugin"
          ${enabled ? "disabled" : ""}>${enabled ? "组件加载中" : "一键启用 calendar_sync"}</button>
        <button class="btn ghost small" id="open-plugin-center-cal">插件中心</button>
      </div>
    </div>
    <div class="cal-fallback-grid">${days}</div>
  </div>`;
  const enable = box.querySelector("#enable-calendar-plugin");
  if(enable && !enabled) enable.onclick = async ()=>{
    enable.disabled = true; enable.textContent = "启用中…";
    try{
      await togglePlugin("calendar_sync", enable);
      state.CALENDAR_SCRIPT = null;
      state.AFFAIRS_VIEW = "calendar";
      await mountAffairsCalendar(options);
    }catch(err){
      toast("启用失败：" + err.message);
      enable.disabled = false; enable.textContent = "一键启用 calendar_sync";
    }
  };
  const center = box.querySelector("#open-plugin-center-cal");
  if(center) center.onclick = ()=>openPluginCenter("installed");
}
async function mountAffairsCalendar(options){
  const box = $("#calendar-mount");
  if(!box) return;
  const renderer = await ensureCalendarRenderer();
  if(renderer){
    try{ renderer(box, options || {}); return; }
    catch(err){ toast("日历渲染失败：" + err.message); }
  }
  renderFallbackCalendar(box, options);
}
function openCalendarWeek(options){
  state.AFFAIRS_VIEW = "calendar";
  saveUiPref({affairs_view: "calendar"});
  state.CALENDAR_MOUNT_OPTIONS = Object.assign({mode:"week"}, options || {});
  switchTab("affairs");
  if(state.AFFAIRS_DATA) applyAffairsChrome();
}
function openAffairsList(){
  state.AFFAIRS_VIEW = "list";
  saveUiPref({affairs_view: "list"});
  switchTab("affairs");
}
function openCalendarSubscribe(){
  const plugin = (state.PLUGIN_META.plugins||[]).find(item=>item.id === "calendar_sync");
  if(plugin && plugin.enabled && plugin.settings){
    openPluginSettings("calendar_sync");
    return;
  }
  toast("calendar_sync 插件未启用：可在插件中心启用后再配置日历订阅");
  openPluginCenter("installed");
}

/* ---------- 待办起止时间表单（添加 / 编辑共用） ---------- */
function ddlTimeFieldsHtml(prefix, values){
  const v = values || {};
  return `
    <div class="ddl-time-group">
      <div class="ddl-time-group-title">开始时间（可选）<span class="meta" style="font-weight:500">留空表示只设结束 / 截止时间</span></div>
      <div class="parse-row">
        <div class="parse-field"><label>开始日期</label>
          <input id="${prefix}-start-date" type="date" value="${esc(v.startDate||"")}"></div>
        <div class="parse-field"><label>开始时间</label>
          <input id="${prefix}-start-time" type="time" value="${esc(v.startTime||"")}"></div>
      </div>
    </div>
    <div class="ddl-time-group">
      <div class="ddl-time-group-title">结束 / 截止时间</div>
      <div class="parse-row">
        <div class="parse-field"><label>结束日期</label>
          <input id="${prefix}-date" type="date" value="${esc(v.endDate||"")}"></div>
        <div class="parse-field"><label>结束时间</label>
          <input id="${prefix}-time" type="time" value="${esc(v.endTime||"")}"></div>
      </div>
    </div>`;
}
function bindDdlTimeFields(prefix){
  const startDate = $("#" + prefix + "-start-date");
  const endDate = $("#" + prefix + "-date");
  if(!startDate || !endDate) return;
  startDate.addEventListener("change", ()=>{
    if(startDate.value && !endDate.value) endDate.value = startDate.value;
  });
}
function readDdlTimeFields(prefix){
  const value = id => String((($("#" + prefix + id) || {}).value) || "").trim();
  const startDate = value("-start-date");
  const startTime = value("-start-time");
  const endDate = value("-date");
  const endTime = value("-time");
  if(!endDate) return {error: "结束日期不能为空"};
  if(startTime && !startDate) return {error: "填写开始时间前请先选择开始日期"};
  return {
    start_at: joinDdlMoment(startDate, startTime),
    due: joinDdlMoment(endDate, endTime),
  };
}

/* ---------- 快速添加待办（日历空白日期格 / 通用） ---------- */
function openDdlQuickAdd(prefillDate, prefillCourse, prefillTime){
  if(READ_ONLY()){ toast("历史学期为只读视图，请先切回活跃学期再写入。"); return; }
  const rows = (state.SPACES||[]).length ? state.SPACES
    : ((state.LAST_OVERVIEW && state.LAST_OVERVIEW.courses) || []);
  const options = [`<option value="">通用 / 未归属</option>`].concat(
    rows.map(space=>`<option value="${esc(space.slug)}"
      ${space.slug === prefillCourse ? "selected" : ""}>${esc(space.name)}</option>`)).join("");
  const initDate = prefillDate || "";
  const initTime = prefillTime || (prefillDate ? "23:59" : "");
  showModal("添加待办", `
    <div class="form-grid" style="grid-template-columns:1fr">
      <section>
        <details class="ddl-smart-fold" id="quick-ddl-smart-fold">
          <summary>智能文本解析（可选）：粘贴通知自动填表</summary>
          <div class="parse-zone">
            <textarea id="quick-ddl-smart-text"
              placeholder="例如：12月16日 10:10-12:00 提交读书报告"></textarea>
            <div class="actions">
              <button class="btn small" type="button" id="quick-ddl-smart-fill">解析并填入表单</button>
              <span class="meta" id="quick-ddl-smart-msg"></span>
            </div>
          </div>
        </details>
        <div class="field"><label>标题</label>
          <input id="quick-ddl-title" placeholder="例如：提交本周作业"></div>
        ${ddlTimeFieldsHtml("quick-ddl", {endDate: initDate, endTime: initTime})}
        <div class="parse-row" style="margin-top:8px">
          <div class="parse-field"><label>所属空间 / 分类</label>
            <select id="quick-ddl-course">${options}</select></div>
          <div class="parse-field"><label>优先级</label>
            <select id="quick-ddl-priority">
              <option value="normal">普通</option>
              <option value="high">高</option>
              <option value="low">低</option>
            </select></div>
        </div>
        <div class="field"><label>备注（可选）</label>
          <input id="quick-ddl-note"></div>
        <div class="actions">
          <button class="btn primary" id="quick-ddl-save">保存</button>
        </div>
      </section>
    </div>`);
  bindDdlTimeFields("quick-ddl");
  const smartFill = $("#quick-ddl-smart-fill");
  if(smartFill) smartFill.onclick = async ()=>{
    const msg = $("#quick-ddl-smart-msg");
    const text = (($("#quick-ddl-smart-text") || {}).value || "").trim();
    if(!text){ if(msg) msg.textContent = "请先粘贴通知或输入一句话待办"; return; }
    smartFill.disabled = true; smartFill.textContent = "解析中…";
    try{
      const data = await api("/api/v1/affairs/parse",{method:"POST", body:JSON.stringify({text})});
      const f = data.fields || {};
      const titleEl = $("#quick-ddl-title");
      if(titleEl && f.title) titleEl.value = f.title;
      fillDdlMoment(f.start_at, "#quick-ddl-start-date", "#quick-ddl-start-time");
      fillDdlMoment(f.due, "#quick-ddl-date", "#quick-ddl-time");
      const courseEl = $("#quick-ddl-course");
      if(courseEl && f.course) courseEl.value = f.course;
      const noteEl = $("#quick-ddl-note");
      if(noteEl && f.note) noteEl.value = f.note;
      if(msg) msg.textContent = (data.warnings||[]).length
        ? (data.warnings||[]).join("；") : "已填入表单，请核对后保存";
    }catch(err){
      if(msg) msg.textContent = err.message;
    }finally{
      smartFill.disabled = false; smartFill.textContent = "解析并填入表单";
    }
  };
  const save = $("#quick-ddl-save");
  if(!save) return;
  save.onclick = async ()=>{
    const title = $("#quick-ddl-title").value.trim();
    if(!title){ toast("标题不能为空"); return; }
    const times = readDdlTimeFields("quick-ddl");
    if(times.error){ toast(times.error); return; }
    save.disabled = true; save.textContent = "保存中…";
    try{
      await api("/api/action", {method:"POST", body:JSON.stringify({
        action:"ddl.add", args:{
          course: $("#quick-ddl-course").value,
          title, start_at: times.start_at, due: times.due,
          priority: $("#quick-ddl-priority").value,
          note: $("#quick-ddl-note").value.trim(),
          source_label: "web"}})});
      closeModal();
      toast("待办已添加");
      notifyDdlChanged("host");
      const active = document.querySelector("#tabs .tab.active");
      if(active && active.dataset.tab === "today") loadToday();
      if(active && active.dataset.tab === "affairs" && state.AFFAIRS_VIEW === "list") loadAffairs();
    }catch(err){
      toast(err.message);
      save.disabled = false; save.textContent = "保存";
    }
  };
  setTimeout(()=>{ const target = $("#quick-ddl-title"); if(target) target.focus(); }, 30);
}

/* ---------- 编辑待办（列表卡片 / 查看与修改起止时间） ---------- */
function findDdlRecord(id){
  const data = state.AFFAIRS_DATA || state.LAST_AFFAIRS || {};
  const pools = [];
  Object.values(data.ddls || {}).forEach(list=>{
    if(Array.isArray(list)) pools.push(...list);
  });
  pools.push(...(data.pending_ddls || []), ...(data.completed_ddls || []),
             ...(data.pending_confirm_ddls || []));
  return pools.find(item => item && String(item.id) === String(id)) || null;
}
function openDdlEdit(ddlId){
  if(READ_ONLY()){ toast("历史学期为只读视图，请先切回活跃学期再写入。"); return; }
  state.SELECTED_DDL_ID = String(ddlId || "");
  const d = findDdlRecord(ddlId);
  if(!d){ toast("未找到该待办，请刷新后重试"); return; }
  const rows = (state.SPACES||[]).length ? state.SPACES
    : ((state.LAST_OVERVIEW && state.LAST_OVERVIEW.courses) || []);
  const course = String(d.course || "");
  const options = [`<option value="">通用 / 未归属</option>`].concat(
    rows.map(space=>`<option value="${esc(space.slug)}"
      ${space.slug === course ? "selected" : ""}>${esc(space.name)}</option>`));
  if(course && !rows.some(space=>space.slug === course)){
    options.push(`<option value="${esc(course)}" selected>${esc(course)}</option>`);
  }
  const start = ddlMomentParts(d.start_at) || {date:"", time:""};
  const end = ddlMomentParts(d.due) || {date:"", time:""};
  const priority = String(d.priority || "normal");
  const curKind = String(d.kind || "").trim().toLowerCase();
  const baseKinds = [
    ["assignment", "作业 / 待办 (assignment)"],
    ["event", "日程 / 活动 (event)"],
    ["notice", "纯通知 (notice)"],
    ["", "未分类"],
  ];
  if(curKind && !baseKinds.some(([k])=>k===curKind)){
    baseKinds.unshift([curKind, ddlKindLabel(curKind)]);
  }
  const kindSelectOpts = baseKinds.map(([k, label])=>
    `<option value="${esc(k)}" ${curKind===k?"selected":""}>${esc(label)}</option>`
  ).join("");
  showModal("编辑待办", `
    <div class="form-grid" style="grid-template-columns:1fr">
      <section>
        <div class="field"><label>标题</label>
          <input id="ddl-edit-title" value="${esc(d.title || "")}"></div>
        <div class="field"><label>地点 / 考场（可选）</label>
          <input id="ddl-edit-location" value="${esc(d.location || d.place || "")}"
            placeholder="例如：二教301"></div>
        ${ddlTimeFieldsHtml("ddl-edit", {
          startDate: start.date, startTime: start.time,
          endDate: end.date, endTime: end.time,
        })}
        <div class="parse-row" style="margin-top:8px">
          <div class="parse-field"><label>所属空间 / 分类</label>
            <select id="ddl-edit-course">${options.join("")}</select></div>
          <div class="parse-field"><label>类型</label>
            <select id="ddl-edit-kind">${kindSelectOpts}</select></div>
          <div class="parse-field"><label>优先级</label>
            <select id="ddl-edit-priority">
              <option value="normal" ${priority === "normal" ? "selected" : ""}>普通</option>
              <option value="high" ${priority === "high" ? "selected" : ""}>高</option>
              <option value="low" ${priority === "low" ? "selected" : ""}>低</option>
            </select></div>
        </div>
        <div class="field"><label>备注（可选）</label>
          <input id="ddl-edit-note" value="${esc(d.note || "")}"></div>
        <div class="actions">
          <button class="btn primary" id="ddl-edit-save">保存修改</button>
        </div>
      </section>
    </div>`);
  bindDdlTimeFields("ddl-edit");
  const save = $("#ddl-edit-save");
  if(!save) return;
  save.onclick = async ()=>{
    const title = $("#ddl-edit-title").value.trim();
    if(!title){ toast("标题不能为空"); return; }
    const times = readDdlTimeFields("ddl-edit");
    if(times.error){ toast(times.error); return; }
    save.disabled = true; save.textContent = "保存中…";
    try{
      await action("ddl.update", {
        id: Number(d.id),
        title,
        location: $("#ddl-edit-location").value.trim(),
        course: $("#ddl-edit-course").value,
        kind: $("#ddl-edit-kind").value,
        start_at: times.start_at,
        due: times.due,
        priority: $("#ddl-edit-priority").value,
        note: $("#ddl-edit-note").value.trim(),
      });
      closeModal();
      toast("待办已更新");
      notifyDdlChanged("host");
      const active = document.querySelector("#tabs .tab.active");
      if(active && active.dataset.tab === "today") loadToday();
      if(active && active.dataset.tab !== "today") loadAffairs();
    }catch(err){
      toast(err.message);
      save.disabled = false; save.textContent = "保存修改";
    }
  };
  setTimeout(()=>{ const target = $("#ddl-edit-title"); if(target) target.focus(); }, 30);
}

/* ---------- 周期课表 ---------- */
const TT_WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
function ttWeeksText(weeks){
  const ordered = Array.from(new Set((weeks || []).map(Number)
    .filter(w=>w>=1 && w<=30))).sort((a,b)=>a-b);
  const parts = []; let start = null, prev = null;
  ordered.forEach(week=>{
    if(start === null){ start = prev = week; return; }
    if(week === prev + 1){ prev = week; return; }
    parts.push(prev > start ? start + "-" + prev : String(start));
    start = prev = week;
  });
  if(start !== null) parts.push(prev > start ? start + "-" + prev : String(start));
  return parts.join(",");
}
function ttParseWeeks(text){
  const weeks = new Set(); let error = "";
  String(text || "").replace(/[，、]/g, ",").split(",").forEach(part=>{
    part = part.trim(); if(!part) return;
    const range = part.match(/^(\d{1,2})\s*[-–—~至]\s*(\d{1,2})$/);
    if(range){
      let low = Number(range[1]), high = Number(range[2]);
      if(low > high){ const temp = low; low = high; high = temp; }
      for(let w = low; w <= high; w++) weeks.add(w);
      return;
    }
    if(/^\d{1,2}$/.test(part)){ weeks.add(Number(part)); return; }
    error = part;
  });
  if(error) throw new Error("无法识别的教学周写法：" + error);
  return Array.from(weeks).sort((a,b)=>a-b);
}
function ttStatusBadge(status){
  return ({ongoing:badge("green","进行中"), next:badge("blue","下一节"),
    upcoming:badge("slate","稍后"), done:badge("slate","已结束")})[status] || "";
}
function ttNextText(next){
  if(!next || !next.entry) return "";
  const date = String(next.date || "").slice(5);
  const time = String(next.start || "").slice(11, 16);
  const place = next.entry.location ? " @" + next.entry.location : "";
  return `${date} ${time} ${next.entry.title}${place}`;
}
function renderTodayTimetable(){
  const card = $("#today-timetable-card");
  const box = $("#today-timetable");
  if(!card || !box) return;
  const data = state.TIMETABLE;
  if(!data || !(data.entries || []).length){
    card.classList.remove("is-tt-empty");
    card.style.display = "none";
    return;
  }
  card.style.display = "";
  const today = data.today || {};
  const metaParts = [today.date || "", today.weekday_label || "",
    today.teaching_week ? "第 " + today.teaching_week + " 教学周" : ""].filter(Boolean);
  const sub = $("#tt-today-sub");
  if(sub) sub.textContent = metaParts.join(" · ");
  const items = today.items || [];
  if(!items.length){
    card.classList.add("is-tt-empty");
    const ico = state.loaders.svgIcon ? state.loaders.svgIcon("calendar") : "";
    const nextPart = (today.next && today.next.date !== today.date)
      ? `<span class="tt-empty-meta">下一节：${esc(ttNextText(today.next))}</span>` : "";
    box.innerHTML = `<div class="tt-empty-bar">
      <span class="tt-empty-ico">${ico}</span>
      <span class="tt-empty-text">今天无课</span>
      ${metaParts.length ? `<span class="tt-empty-meta">${esc(metaParts.join(" · "))}</span>` : ""}
      ${nextPart}
      <div class="actions"><button type="button" class="btn ghost small" data-open-week-calendar="1">查看完整周课表 →</button></div>
    </div>`;
    const inlineWeekBtn = box.querySelector("[data-open-week-calendar]");
    if(inlineWeekBtn) inlineWeekBtn.onclick = openCalendarWeek;
    renderOverviewKpis();
    return;
  }
  card.classList.remove("is-tt-empty");
  const rows = items.map(row=>{
    const entry = row.entry || {};
    const cls = row.status === "ongoing" ? "tt-now" : row.status === "next" ? "tt-next" : "";
    return `<div class="tt-row ${cls}">
      <span class="tt-time">${esc(String(row.start || "").slice(11,16))}–${esc(String(row.end || "").slice(11,16))}</span>
      <span class="tt-title">${esc(entry.title || "")}</span>
      ${entry.location ? `<span class="tt-loc">@${esc(entry.location)}</span>` : ""}
      ${ttStatusBadge(row.status)}</div>`;
  }).join("");
  const nextHint = (today.next && today.next.date !== today.date)
    ? `<div class="meta" style="margin-top:6px">下一节：${esc(ttNextText(today.next))}</div>` : "";
  box.innerHTML = rows + nextHint;
  renderOverviewKpis();
}
function renderTimetableBody(){
  const box = $("#timetable-body");
  if(!box) return;
  const data = state.TIMETABLE;
  if(!data){ box.innerHTML = `<div class="empty">加载中…</div>`; return; }
  const entries = data.entries || [];
  const readonly = READ_ONLY();
  const rows = entries.map(entry=>{
    const dates = entry.dates || [];
    const range = dates.length
      ? `${String(dates[0].date).slice(5)} ~ ${String(dates[dates.length-1].date).slice(5)}（${dates.length} 次）`
      : "—";
    return `<div class="tt-manage-row">
      <span class="badge blue">${esc(entry.weekday_label || TT_WEEKDAYS[(entry.weekday||1)-1])}</span>
      <span class="tt-time">${esc(entry.start_time)}–${esc(entry.end_time)}</span>
      <span class="tt-title">${esc(entry.title)}</span>
      <span class="meta">${entry.location ? esc(entry.location) + " · " : ""}第 ${esc(entry.weeks_text || "")} 周 · ${esc(range)}</span>
      <span class="actions">
        <button class="btn small" data-tt-edit="${esc(entry.id)}" ${readonly?"disabled":""}>编辑</button>
        <button class="btn ghost small" data-tt-del="${esc(entry.id)}" ${readonly?"disabled":""}>删除</button>
      </span></div>`;
  }).join("") || `<div class="empty">还没有周期课程；点「新增课程」或导入 JSON / ICS。</div>`;
  const note = !data.start_date
    ? `<div class="parse-warnings">当前学期未配置开学日期：日期与教学周无法计算，可在顶栏「学期」中补充。</div>`
    : "";
  box.innerHTML = `<div class="meta">当前学期 ${esc(data.semester || "")} · 开学日期 ${esc(data.start_date || "未配置")} · 共 ${entries.length} 门固定课程</div>
    ${note}${rows}${readonly ? `<div class="meta" style="margin-top:8px">历史学期为只读视图，切回活跃学期后可编辑。</div>` : ""}`;
  const accSummary = $("#tt-acc-summary");
  if(accSummary){
    const weeks = [];
    entries.forEach(entry => (entry.weeks || []).forEach(week => {
      const value = Number(week);
      if(value >= 1) weeks.push(value);
    }));
    const range = weeks.length
      ? ` · 第 ${Math.min.apply(null, weeks)}–${Math.max.apply(null, weeks)} 周` : "";
    const start = data.start_date ? ` · 开学 ${data.start_date}` : "";
    accSummary.textContent = entries.length
      ? `已配置 ${entries.length} 节固定课${range}${start}`
      : `还没有周期课程${start}`;
  }
  box.querySelectorAll("[data-tt-edit]").forEach(btn=>{
    btn.onclick = ()=>{
      const entry = entries.find(row=>row.id === btn.dataset.ttEdit);
      openTimetableEditor(entry);
    };
  });
  box.querySelectorAll("[data-tt-del]").forEach(btn=>{
    btn.onclick = async ()=>{
      if(!window.confirm("删除这门周期课程？已同步到日历的事件会在下次刷新后消失。")) return;
      try{
        const data2 = await api("/api/timetable/delete",
          {method:"POST", body:JSON.stringify({id:btn.dataset.ttDel})});
        state.TIMETABLE = data2;
        renderTodayTimetable(); renderTimetableBody();
        toast("已删除周期课程");
      }catch(err){ toast(err.message); }
    };
  });
}
async function loadTimetable(){
  let ok = false;
  try{
    state.TIMETABLE = await api("/api/timetable");
    ok = true;
  }catch(err){
    state.TIMETABLE = null;
  }
  if(ok && state.TIMETABLE) writeHomeSnapshot({timetable: state.TIMETABLE});
  renderTodayTimetable();
  renderTimetableBody();
  renderOverviewKpis();
}
function openTimetableEditor(entry){
  if(READ_ONLY()){ toast("历史学期为只读视图：请先切回活跃学期"); return; }
  const current = entry || {};
  const spaceOptions = [`<option value="">不关联空间</option>`]
    .concat((state.SPACES || []).map(space=>`<option value="${esc(space.slug)}"
      ${space.slug === current.space_id ? "selected" : ""}>${esc(space.name)}</option>`)).join("");
  const weekdayOptions = TT_WEEKDAYS.map((label, index)=>
    `<option value="${index+1}" ${Number(current.weekday) === index+1 ? "selected" : ""}>${label}</option>`).join("");
  showModal(entry ? "编辑周期课程" : "新增周期课程", `
    <div class="form-grid" style="grid-template-columns:1fr">
      <section>
        <div class="field"><label>课程名称</label>
          <input id="tt-title" value="${esc(current.title || "")}" placeholder="例如：高等数学（示例）"></div>
        <div class="field"><label>关联空间（可选）</label>
          <select id="tt-space">${spaceOptions}</select></div>
        <div class="parse-row">
          <div class="parse-field"><label>星期</label>
            <select id="tt-weekday">${weekdayOptions}</select></div>
          <div class="parse-field"><label>教学周</label>
            <input id="tt-weeks" value="${esc(ttWeeksText(current.weeks || []))}" placeholder="例如 11-16 或 11,13,15"></div>
        </div>
        <div class="parse-row">
          <div class="parse-field"><label>开始时间</label>
            <input id="tt-start" type="time" value="${esc(current.start_time || "08:00")}"></div>
          <div class="parse-field"><label>结束时间</label>
            <input id="tt-end" type="time" value="${esc(current.end_time || "09:50")}"></div>
        </div>
        <div class="field"><label>地点</label>
          <input id="tt-location" value="${esc(current.location || "")}" placeholder="例如：教一 101"></div>
        <div class="field"><label>备注（可选）</label>
          <input id="tt-note" value="${esc(current.note || "")}"></div>
        <div class="actions"><button class="btn primary" id="tt-save">保存</button></div>
      </section>
    </div>`);
  $("#tt-save").onclick = async ()=>{
    let weeks;
    try{ weeks = ttParseWeeks($("#tt-weeks").value); }
    catch(err){ toast(err.message); return; }
    if(!weeks.length){ toast("教学周不能为空"); return; }
    const payload = {
      id: current.id || "",
      title: $("#tt-title").value.trim(),
      space_id: $("#tt-space").value,
      weekday: Number($("#tt-weekday").value),
      start_time: $("#tt-start").value,
      end_time: $("#tt-end").value,
      location: $("#tt-location").value.trim(),
      weeks,
      note: $("#tt-note").value.trim(),
    };
    if(!payload.title){ toast("课程名称不能为空"); return; }
    try{
      const data = await api("/api/timetable/save",
        {method:"POST", body:JSON.stringify({entry:payload})});
      closeModal();
      state.TIMETABLE = data;
      renderTodayTimetable();
      toast("周期课程已保存");
      openTimetableManager();
    }catch(err){ toast(err.message); }
  };
}
async function openTimetableManager(){
  showModal("课表管理", `
    <div class="tt-manager">
      <div class="tt-manager-hd">
        <div><b>周期课表</b>
          <div class="meta" id="tt-acc-summary">按学期隔离的每周固定课程</div></div>
        <div class="actions">
          <button type="button" class="btn primary small" id="tt-add"
            ${READ_ONLY() ? "disabled" : ""}>新增课程</button>
          <button type="button" class="btn ghost small" id="tt-import"
            ${READ_ONLY() ? "disabled" : ""}>JSON / ICS 导入</button>
        </div>
      </div>
      <div id="timetable-body" class="tt-manager-body"><div class="empty">加载中…</div></div>
    </div>`);
  const addBtn = $("#tt-add");
  if(addBtn) addBtn.onclick = ()=>openTimetableEditor(null);
  const importBtn = $("#tt-import");
  if(importBtn) importBtn.onclick = openTimetableImport;
  if(!state.TIMETABLE){
    try{ state.TIMETABLE = await api("/api/timetable"); }
    catch(err){ state.TIMETABLE = null; }
  }
  renderTimetableBody();
}
function openTimetableImport(){
  if(READ_ONLY()){ toast("历史学期为只读视图：请先切回活跃学期"); return; }
  showModal("导入周期课表", `
    <div class="parse-zone">
      <div class="parse-row">
        <div class="parse-field"><label>格式</label>
          <select id="tt-format">
            <option value="json">JSON 条目数组</option>
            <option value="ics">ICS 日历文件</option>
          </select></div>
        <div class="parse-field"><label>选择文件（可选）</label>
          <input type="file" id="tt-file" accept=".json,.ics,application/json,text/calendar"></div>
      </div>
      <div class="parse-field"><label>粘贴内容</label>
        <textarea id="tt-content" placeholder='[{"title":"示例课程","weekday":2,"start_time":"08:00","end_time":"09:50","location":"教一 101","weeks":[11,12,13,14,15,16]}]'></textarea></div>
      <label class="chk"><input type="checkbox" id="tt-replace"> 导入前清空本学期现有课表</label>
      <div class="actions"><button class="btn primary" id="tt-import-run">导入</button></div>
      <p class="meta">ICS 支持每周重复事件（RRULE FREQ=WEEKLY + COUNT/UNTIL），按学期开学日期换算教学周与星期。</p>
    </div>`);
  const fileInput = $("#tt-file");
  fileInput.onchange = async ()=>{
    const file = fileInput.files[0];
    if(!file) return;
    $("#tt-content").value = await file.text();
    if(String(file.name).toLowerCase().endsWith(".ics")) $("#tt-format").value = "ics";
  };
  $("#tt-import-run").onclick = async ()=>{
    const content = $("#tt-content").value.trim();
    if(!content){ toast("请粘贴或选择要导入的内容"); return; }
    try{
      const data = await api("/api/timetable/import", {method:"POST",
        body:JSON.stringify({format: $("#tt-format").value, content,
          replace: $("#tt-replace").checked})});
      closeModal();
      state.TIMETABLE = data;
      renderTodayTimetable();
      const info = data.import || {};
      toast(`导入完成：新增 ${info.added || 0} / 更新 ${info.updated || 0}`);
      openTimetableManager();
    }catch(err){ toast(err.message); }
  };
}

/* ---------- 概览 / 事务视图接线 ---------- */
$$("#affairs-view-switch [data-affairs-view]").forEach(btn=>{
  btn.onclick = ()=>setAffairsView(btn.dataset.affairsView);
});
const calendarSubscribeBtn = $("#calendar-subscribe");
if(calendarSubscribeBtn) calendarSubscribeBtn.onclick = openCalendarSubscribe;
const smartParseMenuBtn = $("#smart-parse-menu");
if(smartParseMenuBtn) smartParseMenuBtn.onclick = ()=>{
  closeAffairsMenu();
  openSmartParse();
};
const timetableMenuBtn = $("#timetable-manage-menu");
if(timetableMenuBtn) timetableMenuBtn.onclick = ()=>{
  closeAffairsMenu();
  openTimetableManager();
};
const affairsInfoLink = $("#affairs-info-link");
if(affairsInfoLink) affairsInfoLink.onclick = ev=>{
  if(ev){ ev.preventDefault(); ev.stopPropagation(); }
  if(hasTab("info_feed")) switchTab("info_feed");
  else toast("请先在插件中心启用「资讯」插件");
};
const openWeekBtn = $("#open-week-calendar");
if(openWeekBtn) openWeekBtn.onclick = openCalendarWeek;
const viewAllDdlsBtn = $("#view-all-ddls");
if(viewAllDdlsBtn) viewAllDdlsBtn.onclick = openAffairsList;
const startSprintBtn = $("#start-sprint");
if(startSprintBtn) startSprintBtn.onclick = ()=>{
  if(hasTab("recall")) switchTab("recall");
  else toast("请先在插件中心启用 Study Pack，再开始今日冲刺");
};
const healthCard = $("#overview-health");
if(healthCard) healthCard.onclick = event=>{
  if(event.target.closest("button")) return;
  switchTab("affairs");
};


state.loaders.loadAffairs = loadAffairs;
state.loaders.loadTimetable = loadTimetable;
state.loaders.renderAffairsList = renderAffairsList;
state.loaders.renderTodayTimetable = renderTodayTimetable;
state.loaders.renderTimetableBody = renderTimetableBody;
state.loaders.mountAffairsCalendar = mountAffairsCalendar;
state.loaders.openDdlQuickAdd = openDdlQuickAdd;
state.loaders.openDdlEdit = openDdlEdit;
state.loaders.findDdlRecord = findDdlRecord;

export {
  computeQuickReschedule,
  renderDdl, renderPendingConfirmInbox, renderAffairsList, submitDdlAttachment,
  renderAffairsSideCards, syncEntryBadge, loadAffairs,
  registerCalendarView, ensureCalendarRenderer, renderFallbackCalendar, mountAffairsCalendar,
  openCalendarWeek, openAffairsList, openCalendarSubscribe,
  openDdlQuickAdd, findDdlRecord, openDdlEdit,
  ttWeeksText, ttParseWeeks, renderTodayTimetable, renderTimetableBody, loadTimetable,
  openTimetableManager, openTimetableEditor, openTimetableImport,
};
