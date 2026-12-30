import {
  state, $, esc, badge, SPACE_CAT_BADGE, STATUS_CLS, fmtWhen,
  api, action, toast, openPdf, openLecture, switchTab, hasTab, pluginEnabled,
  bindEmptyActions, renderOnboarding, hydrateHomeFromCache, fetchTodayBundle, applyTodayBundle,
  loadWeaknessSummary, loadHealth, isAuthError, showAuthHint, ddlTodayCard, hasCachedAffairs,
  readHomeSnapshot, markCompleteButtons, ddlTone, renderDdlRow,
} from "./core.js";

/* ---------- 概览 ---------- */
function renderOverviewKpis(){
  const box = $("#overview-stats");
  if(!box) return;
  const overview = state.LAST_OVERVIEW || {};
  const affairs = state.LAST_AFFAIRS || {};
  const pending = (affairs.pending_ddls || []).length ||
    Object.values(overview.ddls || {}).reduce(
      (sum, value)=>sum + Number(value || 0), 0);
  const overdue = Number((overview.ddls && overview.ddls.overdue) || 0);
  const todayCount = (state.TIMETABLE && state.TIMETABLE.today &&
    (state.TIMETABLE.today.items || []).length) || 0;
  const totals = overview.totals || {};
  const rush = Number(totals.red || 0) + Number(totals.yellow || 0);
  const exams = (overview.exams || []).filter(row => Number(row.days_left) >= 0);
  const nextExam = exams[0] || null;
  const examIsToday = Boolean(nextExam && Number(nextExam.days_left) === 0);
  const examText = nextExam
    ? (examIsToday ? "今天" : `还有 ${nextExam.days_left} 天`)
    : "—";
  const studyOn = pluginEnabled("study_pack");
  let kpiHtml = `
    <div class="kpi-pill kpi-cell">
      <b>${pending}</b><span>待办 DDL${overdue ? " · 逾期 " + overdue : ""}</span></div>`;
  if(studyOn){
    kpiHtml += `
    <div class="kpi-pill kpi-cell"><b>${todayCount}</b><span>今日课数</span></div>
    <div class="kpi-pill kpi-cell"><b>${rush}</b><span>待冲刺红/黄砖</span></div>
    <div class="kpi-pill kpi-cell ${examIsToday ? "is-urgent" : ""}">
      <b>${esc(examText)}</b><span>${nextExam ? esc(nextExam.name) : "最近考试倒计时"}</span></div>`;
  }
  box.innerHTML = kpiHtml;
  const sumEl = $("#today-summary-line");
  if(sumEl){
    const tt = (state.TIMETABLE && state.TIMETABLE.today) || {};
    const ttEntries = (state.TIMETABLE && state.TIMETABLE.entries) || [];
    const parts = [];
    if(tt.date) parts.push(tt.date);
    if(tt.weekday_label) parts.push(tt.weekday_label);
    if(tt.teaching_week) parts.push("第 " + tt.teaching_week + " 教学周");
    if(ttEntries.length){
      parts.push(todayCount ? `今日 ${todayCount} 节课` : "今日无课");
    }
    if(pending) parts.push(`${pending} 项待办${overdue ? "（逾期 " + overdue + "）" : ""}`);
    sumEl.textContent = parts.length ? parts.join(" · ") : "先清逾期待办，再看今日课表、冲刺进度与后台动态。";
  }
}
function renderTodayDdls(affairs){
  const ddlBox = $("#today-ddls");
  if(!ddlBox) return;
  const all = affairs.pending_ddls || [];
  const rows = all.slice(0, 5);
  const sub = $("#today-ddl-sub");
  if(sub) sub.textContent = all.length ? `共 ${all.length} 条未完成，按截止时间排序` : "";
  ddlBox.innerHTML = rows.length ? rows.map(renderDdlRow).join("")
    : state.ONBOARDING_ACTIVE
    ? `<div class="empty">今天没有逾期或临期待办；先按上方三步引导开始。</div>`
    : `<div class="empty">今天没有逾期或临期待办。
      <div class="empty-actions"><button class="btn primary small" data-empty="ddl">添加第一条待办</button></div></div>`;
  if(all.length > rows.length){
    ddlBox.insertAdjacentHTML("beforeend",
      `<div class="meta" style="padding-top:6px">还有 ${all.length - rows.length} 条未展示，点右上角「查看全部待办 →」。</div>`);
  }
  markCompleteButtons(ddlBox, ()=>{ loadToday(); });
}
function bricksAllUnrated(overview){
  const totals = (overview && overview.totals) || {};
  const total = Number(totals.bricks || 0);
  const reviewed = Number(totals.red || 0) + Number(totals.yellow || 0) +
    Number(totals.green || 0);
  return total > 0 && reviewed === 0;
}
async function loadFirstPassGuide(overview){
  const box = $("#first-pass-guide");
  if(!box) return;
  const study = (state.PLUGIN_META.plugins || []).find(plugin=>plugin.id === "study_pack");
  if(!(study && study.enabled) || !bricksAllUnrated(overview)){
    box.innerHTML = "";
    return;
  }
  const totalBricks = Number((overview.totals || {}).bricks || 0);
  box.innerHTML = `<div class="first-pass-guide">
    <div class="fpg-title">首刷推荐讲次
      <span class="meta" style="font-weight:500">全部 ${totalBricks} 块尚未评级，正在挑选推荐讲次…</span></div>
  </div>`;
  try{
    const board = await api("/api/board");
    const rows = (board.heatmap || [])
      .filter(row=>Number(row.total || 0) > 0)
      .sort((a, b)=>String(a.date || "9999").localeCompare(String(b.date || "9999"))
        || String(a.lecture_stem || "").localeCompare(String(b.lecture_stem || "")))
      .slice(0, 3);
    if(!rows.length){ box.innerHTML = ""; return; }
    const marks = ["1", "2", "3"];
    box.innerHTML = `<div class="first-pass-guide">
      <div class="fpg-title">首刷推荐讲次
        <span class="meta" style="font-weight:500">全部 ${totalBricks} 块尚未评级，建议从以下讲次开始首刷</span></div>
      <div class="fpg-list">${rows.map((row, idx)=>`
        <button type="button" class="btn small fpg-btn"
          data-first-pass-course="${esc(row.course || "")}"
          data-first-pass-stem="${esc(row.lecture_stem || "")}">
          <span>${marks[idx] || "·"} ${esc(row.title || row.lecture_stem || "讲次")}</span>
          <span class="meta">${row.date ? esc(row.date) + " · " : ""}${Number(row.total || 0)} 块未评</span>
        </button>`).join("")}</div>
      <div class="actions" style="margin-top:7px">
        <button type="button" class="btn ghost small" id="first-pass-recall">去复习页开始首刷 →</button>
      </div>
    </div>`;
    box.querySelectorAll("[data-first-pass-stem]").forEach(btn=>{
      btn.onclick = ()=>openLecture(
        btn.dataset.firstPassCourse + "|" + btn.dataset.firstPassStem);
    });
    const go = box.querySelector("#first-pass-recall");
    if(go) go.onclick = ()=>{
      if(hasTab("recall")) switchTab("recall");
      else toast("请先在插件中心启用 Study Pack");
    };
  }catch(err){
    box.innerHTML = "";
  }
}
function renderSprintCard(overview){
  const box = $("#sprint-bars");
  if(!box) return;
  const totals = (overview && overview.totals) || {};
  const study = (state.PLUGIN_META.plugins||[]).find(plugin=>plugin.id === "study_pack");
  const studyOn = Boolean(study && study.enabled);
  const courses = ((overview && overview.courses) || []).filter(row =>
    row && row.counts && Number(row.bricks || 0) > 0);
  const sub = $("#sprint-sub");
  if(sub){
    sub.textContent = `${Number(totals.red || 0)} 红 · ${Number(totals.yellow || 0)} 黄 · ${Number(totals.bricks || 0)} 块知识砖`;
  }
  if(!courses.length){
    box.innerHTML = `<div class="empty">${studyOn
      ? "还没有知识砖；可在「看板」导入或生成后开始冲刺。"
      : "启用 Study Pack 后，这里会展示各科红 / 黄分布与冲刺进度。"}</div>`;
  }else{
    box.innerHTML = courses.map(row=>{
      const counts = row.counts || {};
      const rated = Number(counts.red || 0) + Number(counts.yellow || 0) + Number(counts.green || 0);
      const total = rated + Number(counts.unrated || 0) || 1;
      const pct = Math.min(100, (rated / total * 100)).toFixed(1);
      if(rated === 0){
        return `<div class="sprint-course">
          <span class="sc-name" title="${esc(row.name)}">${esc(row.name)}</span>
          <span class="sprint-bar is-unrated"><i class="u" style="width:100%"></i></span>
          <span class="sprint-count"><i class="sprint-unrated-dot"></i>待评 ${Number(counts.unrated || 0)} 砖</span>
        </div>`;
      }
      return `<div class="sprint-course">
        <span class="sc-name" title="${esc(row.name)}">${esc(row.name)}</span>
        <span class="sprint-bar"><i class="mono" style="width:${pct}%"></i></span>
        <span class="sprint-count">红 ${Number(counts.red || 0)} · 黄 ${Number(counts.yellow || 0)} · 绿 ${Number(counts.green || 0)}</span>
      </div>`;
    }).join("");
  }
  const start = $("#start-sprint");
  if(start){
    start.disabled = !studyOn;
    start.title = studyOn ? "跳到「复习」页开始今日冲刺"
      : "请先在插件中心启用 Study Pack";
  }
}
function examReviewText(row){
  const review = row && row.review;
  if(review && review.kind === "sprint"){
    const total = Number(review.total || 0);
    const unrated = Number(review.unrated || 0);
    let text = `冲刺卡 未评 ${unrated}/${total}`;
    if(Number(review.graded || 0) > 0){
      text += ` · 红 ${Number(review.red || 0)} 黄 ${Number(review.yellow || 0)} 绿 ${Number(review.green || 0)}`;
    }
    return text;
  }
  if(review && review.kind === "core_bank"){
    return `核心题 core ${Number(review.core || 0)} 题`;
  }
  if(review && review.kind === "coding") return "机试靶向";
  if(row && row.review_mode === "independent") return "独立备考 · 暂无冲刺包";
  return "";
}
function renderExamCard(overview){
  const box = $("#exam-list");
  const focusBox = $("#today-focus-exam");
  if(!box) return;
  const upcoming = ((overview && overview.exams) || [])
    .filter(row => Number(row.days_left) >= 0);
  const sub = $("#exam-summary-sub");
  if(sub){
    const next = upcoming[0];
    sub.textContent = next
      ? `${upcoming.length} 场待考 · 最近「${next.name}」${Number(next.days_left) === 0 ? "今天" : "还有 " + next.days_left + " 天"}`
      : "";
  }
  const examActionLabel = (link, type)=>{
    const raw = String((link && link.label) || "").trim();
    if(type === "pdf") return "速查 PDF";
    if(type === "recall") return "Recall";
    if(type === "mock") return raw || "Mock";
    return raw || type;
  };
  const renderExamActionLinks = row => (row.links || []).map(link=>{
    const type = String(link.type || "");
    if(!["pdf", "recall", "mock"].includes(type)) return "";
    return `<button type="button" class="btn-text-action" data-exam-action="${type}"
      data-exam-course="${esc(row.slug || "")}">${esc(examActionLabel(link, type))}</button>`;
  }).join("");
  const bindExamActions = container => {
    if(!container) return;
    container.querySelectorAll("button[data-exam-action]").forEach(btn=>{
      btn.onclick = async ()=>{
        const slug = btn.dataset.examCourse || "";
        const action = btn.dataset.examAction || "";
        if(action === "recall"){
          if(typeof window.FolioForge.openRecallCourse === "function")
            window.FolioForge.openRecallCourse(slug);
          switchTab("recall");
          return;
        }
        if(action === "mock"){
          if(typeof window.FolioForge.openExamCourse === "function")
            window.FolioForge.openExamCourse(slug);
          switchTab("exam");
          return;
        }
        if(action === "pdf"){
          try{
            const data = await api(`/api/compendiums?course=${encodeURIComponent(slug)}`);
            const entries = (data && data.entries) || [];
            const pick = entries.find(entry => String(entry.id || "").startsWith("sprint-"))
              || entries.find(entry => /冲刺|精简速查/.test(String(entry.title || "")))
              || entries.find(entry => /sprint/i.test(String(entry.file_name || "")));
            if(pick && pick.pdf_url) openPdf(pick.pdf_url, pick.title || "冲刺 PDF");
            else toast("该课程暂无冲刺 PDF");
          }catch(err){ toast(err.message); }
        }
      };
    });
  };
  if(focusBox){
    const urgentExam = upcoming.find(row => Number(row.days_left) === 0);
    if(urgentExam){
      const timeText = urgentExam.time_text || "时段待通知";
      const placeForm = [urgentExam.place, urgentExam.form].filter(Boolean).join(" · ");
      const focusLinks = renderExamActionLinks(urgentExam);
      focusBox.innerHTML = `<div class="focus-exam-row">
        <span class="focus-exam-dot" aria-hidden="true"></span>
        <span class="focus-exam-badge">今天</span>
        <span class="focus-exam-title">${esc(urgentExam.name)}</span>
        <span class="focus-exam-meta">${esc(urgentExam.date)} · ${esc(timeText)}${placeForm ? " · " + esc(placeForm) : ""}</span>
        ${focusLinks ? `<div class="focus-exam-actions">${focusLinks}</div>` : ""}
      </div>`;
      bindExamActions(focusBox);
    }else{
      focusBox.innerHTML = "";
    }
  }
  if(!upcoming.length){
    box.innerHTML = `<div class="empty">还没有设置考试日期；可在空间设置中填写考试日期。</div>`;
    return;
  }
  box.innerHTML = upcoming.map(row=>{
    const days = Number(row.days_left);
    const isToday = days === 0;
    const timeText = row.time_text || "时段待通知";
    const whenTitle = row.time_source_label
      ? ` title="时间来源：${esc(row.time_source_label)}"` : "";
    const placeForm = [row.place, row.form].filter(Boolean).join(" · ");
    const metaText = placeForm || "地点/形式待通知";
    const reviewText = examReviewText(row);
    const sourceHint = row.time_status === "tentative"
      ? `<span class="e-tentative">待核对</span>` : "";
    const links = renderExamActionLinks(row);
    const daysBadge = isToday
      ? `<span class="exam-today-tag"><span class="exam-today-dot" aria-hidden="true"></span> 今天</span>`
      : `<span class="exam-days-tag">还有 ${days} 天</span>`;
    return `<div class="exam-item" data-exam-slug="${esc(row.slug || "")}">
      <div class="exam-main">
        <span class="e-main" title="${esc(row.name)}">${isToday ? `<span class="exam-today-dot" aria-hidden="true"></span>` : ""}${esc(row.name)}</span>
        <div class="exam-subline">
          <span class="e-when"${whenTitle}>${esc(row.date)} · ${esc(timeText)}</span>
          ${sourceHint}
          <span class="e-meta">${esc(metaText)}</span>
        </div>
        ${reviewText ? `<div class="exam-review">${esc(reviewText)}</div>` : ""}
      </div>
      <div class="exam-aside">
        <span class="e-badge">${daysBadge}</span>
        ${links ? `<div class="exam-links">${links}</div>` : ""}
      </div>
    </div>`;
  }).join("");
  bindExamActions(box);
}
function renderHealthBrief(){
  const box = $("#health-brief-body");
  if(!box) return;
  const sem = (state.LAST_OVERVIEW && state.LAST_OVERVIEW.semester) || {};
  const sync = (state.LAST_AFFAIRS && state.LAST_AFFAIRS.sync) || {};
  let lastSync = String(sync.updated_at || "");
  if(!lastSync){
    lastSync = ((sync.entries || []).map(entry=>String(entry.last_run_at || ""))
      .filter(Boolean).sort().pop()) || "";
  }
  const healthState = state.HEALTH ? "ok" : state.HEALTH_STATE;
  const healthText = state.HEALTH ? `${state.HEALTH.healthy}/${state.HEALTH.total} 正常`
    : healthState === "auth" ? "未鉴权"
    : healthState === "offline" ? "暂不可用" : "读取中…";
  const healthCls = state.HEALTH
    ? (state.HEALTH.status === "healthy" ? "green"
      : state.HEALTH.status === "error" ? "red" : "amber")
    : healthState === "auth" ? "amber"
    : healthState === "offline" ? "red" : "slate";
  const weekText = (sem.teaching_week !== null && sem.teaching_week !== undefined)
    ? ` · 第 ${sem.teaching_week} 教学周` : "";
  box.innerHTML = `
    <div class="hb-line"><span>活跃学期</span>
      <b>${esc(sem.display_name || sem.id || "—")}${esc(weekText)}</b></div>
    <div class="hb-line"><span>同步 / 聚合健康</span>
      <b>最近同步 ${lastSync ? esc(fmtWhen(lastSync)) : "暂无记录"} · ${badge(healthCls, healthText)}</b></div>`;
}
function renderWidgets(overview){
  const box = $("#plugin-widgets");
  const widgets = (overview.widgets || []).filter(item=>!item.hidden);
  if(!widgets.length){ box.style.display = "none"; box.innerHTML = ""; return; }
  box.style.display = "";
  box.innerHTML = widgets.map(widget=>`
    <div class="card widget">
      <div class="card-hd"><h2>${esc(widget.title)}</h2>
        ${(widget.stats||[]).map(stat=>badge("blue", `${stat.label} ${stat.value}`)).join(" ")}
        ${widget.tab?`<div class="actions" style="margin-left:auto">
          <button class="btn small" data-widget-tab="${esc(widget.tab)}">去查看</button></div>`:""}
      </div>
      ${(widget.items||[]).length ? widget.items.map(item=>`
        <div class="item"><div class="title">${esc(item.title)}</div>
          <div class="meta">${esc(item.meta||"")}
            ${item.status?badge(STATUS_CLS(item.status),item.status_label||item.status):""}</div>
        </div>`).join("") : `<div class="empty">${esc(widget.empty||"暂无内容")}</div>`}
    </div>`).join("");
  box.querySelectorAll("[data-widget-tab]").forEach(btn=>{
    btn.onclick = ()=>switchTab(btn.dataset.widgetTab);
  });
  bindEmptyActions(box);
}
async function loadToday(){
  hydrateHomeFromCache();
  try{
    const settled = await Promise.allSettled([fetchTodayBundle()]);
    if(settled[0].status !== "fulfilled") throw settled[0].reason;
    const bundle = applyTodayBundle(settled[0].value);
    const overview = bundle.overview || state.LAST_OVERVIEW || {};
    const affairs = bundle.affairs || state.LAST_AFFAIRS || {};
    renderOnboarding(overview);
    renderOverviewKpis();
    renderTodayDdls(affairs);
    syncStudySummaryCard(overview);
    renderHealthBrief();
    loadWeaknessSummary();
    renderTodayExtras(overview, affairs);
    state.loaders.loadTriage();
    if(state.HEALTH) renderHealthBrief(); else loadHealth();
    if(state.TIMETABLE){ state.loaders.renderTodayTimetable(); state.loaders.renderTimetableBody(); }
    else state.loaders.loadTimetable();
  }catch(err){
    if(isAuthError(err)){
      if(!state.LAST_AFFAIRS && readHomeSnapshot()){
        try{ hydrateHomeFromCache(); }catch(hydrateErr){}
      }
      showAuthHint(ddlTodayCard(), "today-ddls");
      if(!hasCachedAffairs()){
        const box = $("#today-ddls");
        if(box) box.innerHTML = `<div class="empty">未鉴权：请点击卡片右上角「未鉴权 / 点击自动重连」恢复数据。</div>`;
      }
      return;
    }
    $("#today-ddls").innerHTML = `<div class="empty">${esc(err.message)}</div>`;
  }
}
function syncStudySummaryCard(overview){
  const studyOn = pluginEnabled("study_pack");
  const studyCard = $("#study-summary-card");
  if(studyCard) studyCard.style.display = studyOn ? "" : "none";
  if(studyOn){
    renderSprintCard(overview);
    renderExamCard(overview);
    loadFirstPassGuide(overview);
  }else{
    const examBox = $("#exam-list"); if(examBox) examBox.innerHTML = "";
    const sprintBox = $("#sprint-bars"); if(sprintBox) sprintBox.innerHTML = "";
    const examSub = $("#exam-summary-sub"); if(examSub) examSub.textContent = "";
    const sprintSub = $("#sprint-sub"); if(sprintSub) sprintSub.textContent = "";
    const firstPass = $("#first-pass-guide"); if(firstPass) firstPass.innerHTML = "";
    const startSprint = $("#start-sprint"); if(startSprint) startSprint.disabled = true;
  }
}
function renderTodayExtras(overview, affairs){
  const ov = overview || state.LAST_OVERVIEW || {};
  const af = affairs || state.LAST_AFFAIRS || {};
  const spacesBox = $("#today-spaces");
  if(spacesBox){
    const spaces = ov.spaces || [];
    spacesBox.innerHTML = spaces.length ? spaces.slice(0,6).map(space=>`
      <div class="item"><div class="title">${esc(space.name)} ${badge((SPACE_CAT_BADGE[space.category]||["slate","通用"])[0], space.category_label||"通用")}</div>
        <div class="meta">资料 ${space.items} 份 · 笔记 ${space.notes} 篇
          ${space.domain?" · "+esc(space.domain):""}</div>
      </div>`).join("") : state.ONBOARDING_ACTIVE
      ? `<div class="empty">还没有空间；先按上方三步引导创建一个。</div>`
      : `<div class="empty">还没有空间。
        <div class="empty-actions"><button class="btn primary small" data-empty="space">新建空间</button>
        <button class="btn small" data-empty="demo">加载演示数据</button></div></div>`;
  }
  const eventBox = $("#today-events");
  if(eventBox){
    const events = (af.events||[]).slice(0,4);
    eventBox.innerHTML = events.length ? events.map(event=>`
      <div class="item"><div class="title">${esc(event.title)}</div>
        <div class="meta">${esc(event.target||"")} · ${esc(event.detected_at||"")}
          ${event.due?" · 截止 "+esc(event.due):""} · ${badge("slate",event.status)}</div>
        ${event.url?`<div class="meta"><a href="${esc(event.url)}" target="_blank" rel="noreferrer">来源链接</a></div>`:""}
      </div>`).join("")
      : `<div class="empty">暂无监控事件。启用监控规则后，新公告会出现在这里。</div>`;
  }
  renderWidgets(ov);
  bindEmptyActions($("#tab-today"));
}


state.loaders.loadToday = loadToday;
state.loaders.renderOverviewKpis = renderOverviewKpis;
state.loaders.renderTodayDdls = renderTodayDdls;
state.loaders.renderSprintCard = renderSprintCard;
state.loaders.renderExamCard = renderExamCard;
state.loaders.renderHealthBrief = renderHealthBrief;
state.loaders.syncStudySummaryCard = syncStudySummaryCard;
state.loaders.renderTodayExtras = renderTodayExtras;

export {
  renderOverviewKpis, renderTodayDdls, loadFirstPassGuide,
  renderSprintCard, examReviewText, renderExamCard,
  renderHealthBrief, renderWidgets, loadToday,
};
