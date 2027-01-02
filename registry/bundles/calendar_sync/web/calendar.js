/* Calendar Sync · 可视化周 / 月日历（原生 CSS Grid + Vanilla JS，零外部依赖）。
 * 挂载：window.FolioForge.registerCalendarView("calendar_sync", mount)。
 * 数据：GET /api/plugins/calendar_sync/grid（教学周推算与课程 / 待办 / 考试聚合）。
 * 写操作一律走宿主 /api/action（ddl.complete / ddl.update），由宿主广播事件后
 * 自动联动本插件的订阅源刷新。 */
(function(){
  const F = window.FolioForge;
  if(!F) return;
  const PLUGIN_ID = "calendar_sync";
  const CSS_HREF = "/plugin-assets/calendar_sync/web/calendar.css?v=1.2.3";
  const DAY_START = 8;
  const DAY_END = 22;
  const HOURS = DAY_END - DAY_START;
  const BASE_HOUR_PX = 42;
  const COMPACT_GAP_PX = 24;
  const MIN_GAP_HOURS = 2;
  const COMPACT_STORAGE_KEY = "folioforge_cal_compact_v1";
  const GRID_BOTTOM_PAD = 10;
  const DESKTOP_WEEK_MQ = "(min-width: 961px)";
  let HOUR_PX = BASE_HOUR_PX;
  let TOTAL_PX = HOURS * HOUR_PX;
  let CURRENT_SCALE = null;
  /* 课程色板与全天 DDL（珊瑚 / 琥珀）和考试（深红 / 紫罗兰）彻底区隔。 */
  const PALETTE = [
    {bg:"#e8f0fe", bd:"#a8c7fa", ink:"#174ea6"},
    {bg:"#e6f4ea", bd:"#a8dab5", ink:"#137333"},
    {bg:"#f3e8fd", bd:"#d7aefb", ink:"#681da8"},
    {bg:"#e0f7fa", bd:"#80deea", ink:"#006064"},
    {bg:"#e8eaf6", bd:"#9fa8da", ink:"#283593"},
    {bg:"#e3f2f6", bd:"#9cc7d4", ink:"#0b4f60"},
  ];

  let ROOT = null;
  let GRID = null;
  let MODE = "week";
  let WEEK = null;
  let MONTH = null;
  let FOCUS_DATE = "";
  let SHOW_OFFWEEK = false;
  let SHOW_COMPLETED = false;
  let COMPACT_HOURS = false;
  let MOBILE_OPTS_OPEN = false;
  try{ COMPACT_HOURS = localStorage.getItem(COMPACT_STORAGE_KEY) === "1"; }catch(err){}
  let BUSY = false;
  let NOW_TIMER = null;
  let POPOVER = null;
  let OPTIONS = {};

  function esc(value){ return F.esc(value); }
  function pad2(value){ return String(value).padStart(2, "0"); }

  function ensureCss(){
    if(document.getElementById("cal-sync-style")) return;
    const link = document.createElement("link");
    link.id = "cal-sync-style";
    link.rel = "stylesheet";
    link.href = CSS_HREF;
    document.head.appendChild(link);
  }

  function hashKey(text){
    let hash = 0x811c9dc5;
    const raw = String(text || "");
    for(let i = 0; i < raw.length; i += 1){
      hash ^= raw.charCodeAt(i);
      hash = Math.imul(hash, 16777619);
    }
    return hash >>> 0;
  }
  function colorFor(key){
    return PALETTE[hashKey(key) % PALETTE.length];
  }

  function minutesOf(value){
    const match = String(value || "").match(/^(\d{1,2}):(\d{2})/);
    return match ? Number(match[1]) * 60 + Number(match[2]) : null;
  }
  function fmtClock(value){
    const minutes = minutesOf(value);
    if(minutes === null) return String(value || "");
    return pad2(Math.floor(minutes / 60)) + ":" + pad2(minutes % 60);
  }
  function fmtRange(start, end){
    const left = String(start || "").slice(5).replace("-", "/");
    const right = String(end || "").slice(5).replace("-", "/");
    return left && right ? left + " – " + right : "";
  }
  function fmtMoment(value){
    const text = String(value || "").trim();
    if(!text) return "";
    return text.length > 16 && text[10] === "T" ? text.slice(0, 16).replace("T", " ") : text;
  }
  function ddlRangeLabel(ddl){
    if(ddl.start_at) return "开始 " + fmtMoment(ddl.start_at) + " ~ 截止 " + fmtMoment(ddl.due);
    if(ddl.due) return "截止 " + fmtMoment(ddl.due);
    return "";
  }
  function ddlWhenText(ddl){
    if(ddl.day_start && ddl.day_end) return fmtClock(ddl.day_start) + "–" + fmtClock(ddl.day_end);
    if(ddl.start_at) return ddlRangeLabel(ddl);
    return ddl.time ? "截止 " + ddl.time : "";
  }
  function ddlPlace(ddl){
    return String((ddl && (ddl.location || ddl.place)) || "").trim();
  }
  function hostFilter(){
    try{ return (F.affairsFilter && F.affairsFilter()) || {}; }catch(err){ return {}; }
  }
  function normCourse(value){
    let text = String(value || "");
    try{ text = text.normalize("NFKC"); }catch(err){}
    return text.replace(/\s+/g, "")
      .replace(/[()（）\[\]【】\-_/·.,，。:：]+/g, "").toLowerCase();
  }
  function ddlKindIsEvent(ddl){
    const kind = String((ddl && ddl.kind) || "").trim().toLowerCase();
    return kind === "event" || kind === "exam" || kind === "活动";
  }
  function ddlIsExam(ddl){
    if(!ddl) return false;
    if(ddl.is_exam) return true;
    if(!ddlKindIsEvent(ddl)) return false;
    const text = [ddl.title, ddl.note, ddl.summary, ddl.source_label, ddl.category]
      .map(value => String(value || "")).join(" ");
    return ["考试", "期末", "期中", "补考", "缓考", "机试", "机考", "笔试", "考核"]
      .some(marker => text.includes(marker)) || /exam/i.test(text);
  }
  function ddlMatchesFilter(ddl){
    const filter = hostFilter();
    if(filter.course && normCourse(ddl.course) !== normCourse(filter.course)) return false;
    const kind = String(filter.kind || "").trim().toLowerCase();
    if(kind === "task") return !ddlKindIsEvent(ddl);
    if(kind === "event") return ddlKindIsEvent(ddl);
    if(kind === "exam") return ddlIsExam(ddl);
    return true;
  }
  function applyFilters(data){
    if(!data) return data;
    const filter = hostFilter();
    const hasCourse = Boolean(filter.course);
    const clone = JSON.parse(JSON.stringify(data));
    const filterDay = day => {
      if(!day || typeof day !== "object") return;
      if(Array.isArray(day.ddls)) day.ddls = day.ddls.filter(ddlMatchesFilter);
      if(hasCourse){
        if(Array.isArray(day.exams)){
          day.exams = day.exams.filter(exam =>
            normCourse(exam.name || exam.course || "") === normCourse(filter.course));
        }
        if(Array.isArray(day.courses)){
          day.courses = day.courses.filter(course =>
            normCourse(course.title || "") === normCourse(filter.course));
        }
      }
      if(day.ddl_count !== undefined) day.ddl_count = (day.ddls || []).length;
      if(day.exam_count !== undefined) day.exam_count = (day.exams || []).length;
      if(day.course_count !== undefined) day.course_count = (day.courses || []).length;
    };
    if(clone.week && Array.isArray(clone.week.days)) clone.week.days.forEach(filterDay);
    if(clone.month && Array.isArray(clone.month.days)) clone.month.days.forEach(filterDay);
    return clone;
  }
  function ddlMetaText(ddl){
    return [ddlWhenText(ddl), ddlPlace(ddl)].filter(Boolean).join(" · ");
  }
  function ddlSubtitle(ddl, fallback){
    return [ddl.course || fallback || "通用 / 未归属", ddlPlace(ddl),
      ddlRangeLabel(ddl)].filter(Boolean).join(" · ");
  }
  function ddlAllDayVisible(ddl){
    return !ddlBlockBounds(ddl) && !ddl.done;
  }
  function alldayItems(day){
    const ddls = (day.ddls || []).filter(ddlAllDayVisible);
    const exams = day.exams || [];
    return {ddls: ddls, exams: exams,
      empty: !ddls.length && !exams.length};
  }
  function weekHourScale(scrollHeight, fixedHeight, scaleInfo){
    const space = Number(scrollHeight) - Number(fixedHeight);
    if(!isFinite(space) || space <= 0) return BASE_HOUR_PX;
    const openHours = scaleInfo && scaleInfo.openHours > 0 ? scaleInfo.openHours : HOURS;
    const gapPx = scaleInfo ? Number(scaleInfo.gapPx || 0) : 0;
    const net = Math.max(0, space - gapPx);
    return Math.max(BASE_HOUR_PX,
      Math.floor((net / openHours) * 100) / 100);
  }
  function applyHourScale(px){
    HOUR_PX = Math.max(BASE_HOUR_PX, Number(px) || BASE_HOUR_PX);
    if(COMPACT_HOURS && GRID && GRID.week){
      CURRENT_SCALE = buildTimeScale(
        detectGapBands(GRID.week.days || [], SHOW_OFFWEEK, true), HOUR_PX);
      TOTAL_PX = CURRENT_SCALE.totalHeight;
    }else{
      TOTAL_PX = HOURS * HOUR_PX;
    }
  }
  function detectGapBands(days, showOffWeek, compact){
    if(!compact || !Array.isArray(days) || !days.length) return [];
    const busyHours = new Set();
    days.forEach(day => {
      if(!day || typeof day !== "object") return;
      (day.courses || []).forEach(course => {
        if(!course.in_week && !showOffWeek) return;
        const start = minutesOf(course.start_time);
        const end = minutesOf(course.end_time);
        if(start === null || end === null || end <= start) return;
        for(let h = DAY_START; h < DAY_END; h += 1){
          if(start < (h + 1) * 60 && end > h * 60) busyHours.add(h);
        }
      });
      (day.ddls || []).forEach(ddl => {
        const start = minutesOf(ddl.day_start);
        const end = minutesOf(ddl.day_end);
        if(start === null || end === null || end <= start) return;
        for(let h = DAY_START; h < DAY_END; h += 1){
          if(start < (h + 1) * 60 && end > h * 60) busyHours.add(h);
        }
      });
    });
    const bands = [];
    let runStart = null;
    for(let h = DAY_START; h < DAY_END; h += 1){
      if(!busyHours.has(h)){
        if(runStart === null) runStart = h;
      }else if(runStart !== null){
        if(h - runStart >= MIN_GAP_HOURS){
          bands.push({
            startHour: runStart, endHour: h,
            startMin: runStart * 60, endMin: h * 60,
            label: `${pad2(runStart)}:00–${pad2(h)}:00 无日程`,
          });
        }
        runStart = null;
      }
    }
    if(runStart !== null && DAY_END - runStart >= MIN_GAP_HOURS){
      bands.push({
        startHour: runStart, endHour: DAY_END,
        startMin: runStart * 60, endMin: DAY_END * 60,
        label: `${pad2(runStart)}:00–${pad2(DAY_END)}:00 无日程`,
      });
    }
    return bands;
  }
  function buildTimeScale(gaps, hourPx){
    const pxPerHour = Math.max(BASE_HOUR_PX, Number(hourPx) || BASE_HOUR_PX);
    const list = Array.isArray(gaps) ? gaps : [];
    const segments = [];
    let cursorMin = DAY_START * 60;
    let cursorY = 0;
    let gapPx = 0;
    let foldedMinutes = 0;
    list.forEach(gap => {
      if(gap.startMin > cursorMin){
        const h = (gap.startMin - cursorMin) * pxPerHour / 60;
        segments.push({
          kind: "open", startMin: cursorMin, endMin: gap.startMin,
          yStart: cursorY, yEnd: cursorY + h,
        });
        cursorY += h;
      }
      const gHeight = COMPACT_GAP_PX;
      segments.push({
        kind: "gap", startMin: gap.startMin, endMin: gap.endMin,
        yStart: cursorY, yEnd: cursorY + gHeight,
        label: gap.label || `${pad2(Math.floor(gap.startMin / 60))}:00–${pad2(Math.floor(gap.endMin / 60))}:00 无日程`,
      });
      cursorY += gHeight;
      gapPx += gHeight;
      foldedMinutes += (gap.endMin - gap.startMin);
      cursorMin = gap.endMin;
    });
    const winEnd = DAY_END * 60;
    if(cursorMin < winEnd){
      const h = (winEnd - cursorMin) * pxPerHour / 60;
      segments.push({
        kind: "open", startMin: cursorMin, endMin: winEnd,
        yStart: cursorY, yEnd: cursorY + h,
      });
      cursorY += h;
    }
    return {
      segments, totalHeight: cursorY, hourPx: pxPerHour,
      gapPx, openHours: Math.max(1, HOURS - foldedMinutes / 60),
    };
  }
  function timeToY(minutes, scale){
    const sc = scale || CURRENT_SCALE || buildTimeScale([], HOUR_PX);
    const winStart = DAY_START * 60;
    const winEnd = DAY_END * 60;
    const m = Math.max(winStart, Math.min(winEnd, Number(minutes)));
    if(!isFinite(m)) return 0;
    for(let i = 0; i < sc.segments.length; i += 1){
      const seg = sc.segments[i];
      if(m <= seg.endMin || i === sc.segments.length - 1){
        const spanMin = Math.max(1, seg.endMin - seg.startMin);
        return seg.yStart + ((m - seg.startMin) / spanMin) * (seg.yEnd - seg.yStart);
      }
    }
    return sc.totalHeight;
  }
  function yToTime(y, scale){
    const sc = scale || CURRENT_SCALE || buildTimeScale([], HOUR_PX);
    const py = Math.max(0, Math.min(sc.totalHeight, Number(y)));
    if(!isFinite(py)) return DAY_START * 60;
    for(let i = 0; i < sc.segments.length; i += 1){
      const seg = sc.segments[i];
      if(py <= seg.yEnd || i === sc.segments.length - 1){
        const spanY = Math.max(0.0001, seg.yEnd - seg.yStart);
        return seg.startMin + ((py - seg.yStart) / spanY) * (seg.endMin - seg.startMin);
      }
    }
    return DAY_END * 60;
  }
  function unscheduledCount(grid){
    const summary = grid && grid.unscheduled_summary;
    if(summary && typeof summary.total === "number") return Math.max(0, summary.total);
    return 0;
  }
  function ddlBlockBounds(ddl){
    const start = minutesOf(ddl.day_start);
    const end = minutesOf(ddl.day_end);
    if(start === null || end === null || end <= start) return null;
    const winStart = DAY_START * 60;
    const winEnd = DAY_END * 60;
    if(end <= winStart || start >= winEnd) return null;
    const toY = m => (typeof timeToY === "function"
      ? timeToY(m) : (m - winStart) * HOUR_PX / 60);
    const top = toY(Math.max(start, winStart));
    const bottom = toY(Math.min(end, winEnd));
    if(bottom - top < 8) return null;
    return {top: top, bottom: bottom};
  }
  function ddlBlockHtml(ddl){
    const bounds = ddlBlockBounds(ddl);
    if(!bounds) return "";
    const title = [ddl.title, ddlMetaText(ddl), ddl.course]
      .filter(Boolean).join(" · ");
    return `<button type="button" class="cal-ddl-block ${ddl.done ? "is-done" : "is-pending"}"
      title="${esc(title)}" data-ddl-id="${esc(ddl.id)}"
      style="top:${bounds.top}px;height:${bounds.bottom - bounds.top}px">
      <span class="cal-ddl-block-title">${esc(ddl.title)}</span>
      <span class="cal-ddl-block-meta">${esc(ddlMetaText(ddl))}${ddl.done ? " ✓" : ""}</span>
    </button>`;
  }
  function shiftMonth(value, delta){
    const parts = String(value || "").split("-").map(Number);
    const base = new Date(parts[0] || 2026, (parts[1] || 1) - 1 + delta, 1);
    return base.getFullYear() + "-" + pad2(base.getMonth() + 1);
  }

  function notifyHost(){
    try{
      document.dispatchEvent(new CustomEvent("folioforge:ddl-changed",
        {detail:{source: PLUGIN_ID}}));
    }catch(err){ /* 自定义事件不可用时静默降级 */ }
  }

  async function apiGrid(){
    const params = ["view=" + encodeURIComponent(MODE)];
    if(MODE === "week" && WEEK) params.push("week=" + encodeURIComponent(WEEK));
    else if(MODE === "week" && FOCUS_DATE) params.push("date=" + encodeURIComponent(FOCUS_DATE));
    if(MODE === "month" && MONTH) params.push("month=" + encodeURIComponent(MONTH));
    if(SHOW_COMPLETED) params.push("include_completed=1");
    return F.api("/api/plugins/calendar_sync/grid?" + params.join("&"));
  }

  async function reload(){
    if(!ROOT || BUSY) return;
    BUSY = true;
    try{
      const data = await apiGrid();
      FOCUS_DATE = "";
      GRID = applyFilters(data);
      if(MODE === "week" && GRID.week) WEEK = GRID.week.number;
      if(MODE === "month" && GRID.month){
        MONTH = GRID.month.year + "-" + pad2(GRID.month.month);
      }
      paint();
    }catch(err){
      stopNowTimer();
      ROOT.innerHTML = `<div class="cal-shell"><div class="cal-card">
        <div class="empty">日历数据加载失败：${esc(err.message)}
          <div class="actions"><button class="btn small" data-cal-retry>重试</button></div>
        </div></div></div>`;
      const retry = ROOT.querySelector("[data-cal-retry]");
      if(retry) retry.onclick = () => reload();
    }finally{
      BUSY = false;
    }
  }

  /* ------------------------------------------------------------ 渲染 ---- */
  function paint(){
    if(!ROOT || !GRID) return;
    closePopover();
    const warnings = (GRID.warnings || []).map(text =>
      `<div>${esc(text)}</div>`).join("");
    ROOT.innerHTML = `<div class="cal-shell">
      <div class="cal-card">
        ${toolbarHtml()}
      </div>
      ${warnings ? `<div class="cal-warnings">${warnings}</div>` : ""}
      ${MODE === "week" ? weekHtml() : monthHtml()}
    </div>`;
    bindToolbar();
    if(MODE === "week"){
      applyWeekLayout();
      bindWeek();
      startNowTimer();
    }else{
      stopNowTimer();
      bindMonth();
    }
  }

  function toolbarHtml(){
    const week = GRID.week || {};
    const month = GRID.month || {};
    const modeButtons = [["week", "周视图"], ["month", "月视图"]].map(entry =>
      `<button type="button" data-cal-mode="${entry[0]}"
        class="${MODE === entry[0] ? "active" : ""}">${entry[1]}</button>`).join("");
    let nav = "";
    if(MODE === "week"){
      const navigable = week.number !== null && week.number !== undefined;
      const label = navigable
        ? `第 ${week.number} 教学周${week.is_current ? "（本周）" : ""}`
        : "未配置开学日期";
      nav = `
        <button type="button" class="btn ghost small" data-cal-nav="prev"
          ${navigable ? "" : "disabled"}>‹ 上一周</button>
        <b class="cal-nav-label">${esc(label)}</b>
        <span class="meta">${esc(fmtRange(week.monday, week.sunday))}</span>
        <button type="button" class="btn ghost small" data-cal-nav="next"
          ${navigable ? "" : "disabled"}>下一周 ›</button>
        <button type="button" class="btn small" data-cal-nav="today"
          ${week.is_current ? "disabled" : ""}>回到本周</button>
        <label class="chk cal-ghost-toggle"><input type="checkbox" id="cal-show-offweek"
          ${SHOW_OFFWEEK ? "checked" : ""}> 显示非本周课程</label>
        <label class="chk cal-compact-toggle"><input type="checkbox" id="cal-compact-hours"
          ${COMPACT_HOURS ? "checked" : ""}> 紧凑时段</label>`;
    }else{
      nav = `
        <button type="button" class="btn ghost small" data-cal-nav="prev">‹ 上一月</button>
        <b class="cal-nav-label">${esc(month.label || "")}</b>
        <button type="button" class="btn ghost small" data-cal-nav="next">下一月 ›</button>
        <button type="button" class="btn small" data-cal-nav="today"
          ${month.is_current ? "disabled" : ""}>回到本月</button>`;
    }
    const unschedTotal = unscheduledCount(GRID);
    const unschedBtn = `<button type="button" id="cal-unsched-jump"
      class="cal-unsched-btn ${unschedTotal === 0 ? "is-zero" : ""}"
      ${unschedTotal === 0 ? "disabled" : ""}
      title="${unschedTotal > 0 ? "点击前往待办清单处理待确认/未排期条目" : "暂无未排期或待确认条目"}">
      未排期/待确认 ${esc(unschedTotal)} 件</button>`;
    return `<div class="cal-toolbar${MOBILE_OPTS_OPEN ? " show-mobile-opts" : ""}">
      <div class="seg cal-mode-switch">${modeButtons}</div>
      <label class="chk cal-completed-toggle"><input type="checkbox" id="cal-show-completed"
        ${SHOW_COMPLETED ? "checked" : ""}> 显示已完成</label>
      <button type="button" class="btn ghost small cal-timetable-btn" id="cal-manage-timetable">课表管理</button>
      ${MODE === "week" ? `<button type="button" class="btn ghost small cal-opts-toggle" id="cal-opts-toggle" aria-expanded="${MOBILE_OPTS_OPEN ? "true" : "false"}">筛选</button>` : ""}
      <div class="cal-nav">${nav}</div>
      ${unschedBtn}
    </div>`;
  }

  function bindToolbar(){
    if(!ROOT) return;
    ROOT.querySelectorAll("[data-cal-mode]").forEach(btn => {
      btn.addEventListener("click", () => {
        const next = btn.dataset.calMode === "month" ? "month" : "week";
        if(next === MODE) return;
        if(next === "month"){
          const anchor = (GRID && GRID.week && GRID.week.monday) ||
            (GRID && GRID.today) || "";
          MONTH = String(anchor).slice(0, 7) || MONTH;
        }else if(GRID && GRID.month){
          WEEK = GRID.now_week || WEEK;
        }
        MODE = next;
        reload();
      });
    });
    ROOT.querySelectorAll("[data-cal-nav]").forEach(btn => {
      btn.addEventListener("click", () => {
        const action = btn.dataset.calNav;
        if(!GRID) return;
        if(MODE === "week"){
          const current = GRID.week && GRID.week.number;
          if(action === "today"){
            WEEK = GRID.now_week || (current || 1);
          }else if(current === null || current === undefined){
            return;
          }else{
            WEEK = action === "prev" ? Math.max(1, current - 1)
              : Math.min(30, current + 1);
          }
        }else{
          const month = GRID.month || {};
          const base = (month.year && month.month)
            ? month.year + "-" + pad2(month.month)
            : String(GRID.today || "").slice(0, 7);
          MONTH = action === "today" ? String(GRID.today || "").slice(0, 7)
            : shiftMonth(base, action === "prev" ? -1 : 1);
        }
        reload();
      });
    });
    const ghost = ROOT.querySelector("#cal-show-offweek");
    if(ghost){
      ghost.addEventListener("change", () => {
        SHOW_OFFWEEK = Boolean(ghost.checked);
        paint();
      });
    }
    const compactChk = ROOT.querySelector("#cal-compact-hours");
    if(compactChk){
      compactChk.addEventListener("change", () => {
        COMPACT_HOURS = Boolean(compactChk.checked);
        try{ localStorage.setItem(COMPACT_STORAGE_KEY, COMPACT_HOURS ? "1" : "0"); }catch(err){}
        if(typeof F.saveUiPref === "function") F.saveUiPref({cal_compact_hours: COMPACT_HOURS});
        paint();
        if(MODE === "week"){
          applyWeekLayout();
          bindWeek();
          updateNowLine();
        }
      });
    }
    const completedChk = ROOT.querySelector("#cal-show-completed");
    if(completedChk){
      completedChk.addEventListener("change", () => {
        SHOW_COMPLETED = Boolean(completedChk.checked);
        reload();
      });
    }
    const timetableBtn = ROOT.querySelector("#cal-manage-timetable");
    if(timetableBtn){
      timetableBtn.addEventListener("click", () => {
        if(typeof F.openTimetableManager === "function") F.openTimetableManager();
        else if(typeof F.switchTab === "function") F.switchTab("affairs");
      });
    }
    const unschedJump = ROOT.querySelector("#cal-unsched-jump");
    if(unschedJump){
      unschedJump.addEventListener("click", () => {
        if(unschedJump.disabled) return;
        if(typeof F.openAffairsUnconfirmed === "function") F.openAffairsUnconfirmed();
        else if(typeof F.switchTab === "function") F.switchTab("affairs");
      });
    }
    const optsToggle = ROOT.querySelector("#cal-opts-toggle");
    if(optsToggle){
      optsToggle.addEventListener("click", () => {
        MOBILE_OPTS_OPEN = !MOBILE_OPTS_OPEN;
        const bar = ROOT.querySelector(".cal-toolbar");
        if(bar) bar.classList.toggle("show-mobile-opts", MOBILE_OPTS_OPEN);
        optsToggle.setAttribute("aria-expanded", MOBILE_OPTS_OPEN ? "true" : "false");
      });
    }
  }

  /* ------------------------------------------------------------ 周视图 ---- */
  function weekHtml(){
    const week = GRID.week || {days: []};
    const days = week.days || [];
    const gaps = detectGapBands(days, SHOW_OFFWEEK, COMPACT_HOURS);
    CURRENT_SCALE = buildTimeScale(gaps, HOUR_PX);
    TOTAL_PX = CURRENT_SCALE.totalHeight;
    const isInsideGap = min => gaps.some(g => min > g.startMin && min < g.endMin);
    const hours = [];
    for(let hour = DAY_START; hour <= DAY_END; hour += 1){
      if(!isInsideGap(hour * 60)) hours.push(hour);
    }
    const head = `<div class="cal-week-head">
      <div class="cal-corner"></div>
      ${days.map(day => `<div class="cal-day-head ${day.is_today ? "is-today" : ""}">
        <span class="cal-dow">${esc(day.weekday_label)}</span>
        <span class="cal-date">${esc(String(day.date).slice(5).replace("-", "/"))}</span>
        ${day.teaching_week ? `<span class="cal-wk">W${esc(day.teaching_week)}</span>` : ""}
      </div>`).join("")}
    </div>`;
    const alldayCells = days.map(day => ({day: day, items: alldayItems(day)}));
    const hasAllday = alldayCells.some(cell => !cell.items.empty);
    const allDay = hasAllday ? `<div class="cal-allday">
      <div class="cal-allday-label">全天<br>截止</div>
      ${alldayCells.map(cell => `<div class="cal-allday-cell ${cell.day.is_today ? "is-today" : ""}">
        ${cell.items.ddls.map(ddlCapsuleHtml).join("")}
        ${cell.items.exams.map(examBadgeHtml).join("")}
        ${cell.items.empty ? `<span class="cal-allday-empty">—</span>` : ""}
      </div>`).join("")}
    </div>` : "";
    const gapSegs = CURRENT_SCALE.segments.filter(seg => seg.kind === "gap");
    const grid = `<div class="cal-week-grid">
      <div class="cal-time-col" style="height:${TOTAL_PX + GRID_BOTTOM_PAD}px">
        ${hours.map(hour => `<div class="cal-hour-label"
          style="top:${timeToY(hour * 60)}px">${pad2(hour)}:00</div>`).join("")}
        ${gapSegs.map(seg => `<div class="cal-gap-time-label"
          style="top:${seg.yStart}px;height:${seg.yEnd - seg.yStart}px"
          title="${esc(seg.label)}">${pad2(Math.floor(seg.startMin / 60))}–${pad2(Math.floor(seg.endMin / 60))}</div>`).join("")}
      </div>
      ${days.map((day, idx) => `<div class="cal-day-col ${day.is_today ? "is-today" : ""}"
        data-day="${esc(day.date)}" style="height:${TOTAL_PX + GRID_BOTTOM_PAD}px">
        ${hours.map(hour => `<div class="cal-hour-line"
          style="top:${timeToY(hour * 60)}px"></div>`).join("")}
        ${gapSegs.map(seg => `<div class="cal-gap-row" data-cal-gap="1"
          style="top:${seg.yStart}px;height:${seg.yEnd - seg.yStart}px">${idx === 0 ? esc(seg.label) : ""}</div>`).join("")}
        ${(day.courses || []).map(courseBlockHtml).join("")}
        ${(day.ddls || []).map(ddlBlockHtml).join("")}
        ${day.is_today ? `<div class="cal-now-line" data-cal-now></div>` : ""}
      </div>`).join("")}
    </div>`;
    return `<div class="cal-week">
      <div class="cal-week-scroll" data-cal-scroll>
        ${head}
        ${allDay}
        ${grid}
      </div>
      ${agendaHtml(days)}
    </div>`;
  }

  function weekLayoutTargets(weekEl){
    const rect = weekEl.getBoundingClientRect();
    const topDoc = rect.top + window.scrollY;
    const main = weekEl.closest("main");
    const pad = main ? (parseFloat(getComputedStyle(main).paddingBottom) || 0) : 0;
    const available = Math.max(280, Math.floor(window.innerHeight - topDoc - pad));
    const borderY = Math.max(0, weekEl.offsetHeight - weekEl.clientHeight);
    const scrollHeight = Math.max(0, available - borderY);
    const head = weekEl.querySelector(".cal-week-head");
    const allDay = weekEl.querySelector(".cal-allday");
    const fixedHeight = (head ? head.getBoundingClientRect().height : 0) +
      (allDay && getComputedStyle(allDay).display !== "none"
        ? allDay.getBoundingClientRect().height : 0);
    return {available: available,
      hourPx: weekHourScale(
        Math.max(0, scrollHeight - GRID_BOTTOM_PAD - 1), fixedHeight, CURRENT_SCALE)};
  }

  function applyWeekLayout(){
    if(!ROOT || MODE !== "week" || !GRID) return false;
    const weekEl = ROOT.querySelector(".cal-week");
    if(!weekEl || !weekEl.getClientRects().length) return false;
    if(!window.matchMedia(DESKTOP_WEEK_MQ).matches){
      weekEl.style.height = "";
      if(Math.abs(HOUR_PX - BASE_HOUR_PX) > 0.01){
        applyHourScale(BASE_HOUR_PX);
        const holder = document.createElement("div");
        holder.innerHTML = weekHtml();
        const next = holder.firstElementChild;
        if(next){ weekEl.replaceWith(next); return true; }
      }
      return false;
    }
    const target = weekLayoutTargets(weekEl);
    weekEl.style.height = target.available + "px";
    if(Math.abs(target.hourPx - HOUR_PX) > 0.01){
      applyHourScale(target.hourPx);
      const holder = document.createElement("div");
      holder.innerHTML = weekHtml();
      const next = holder.firstElementChild;
      if(next){
        next.style.height = target.available + "px";
        weekEl.replaceWith(next);
        return true;
      }
    }
    return false;
  }

  let LAYOUT_RAF = null;
  function scheduleWeekLayout(){
    if(LAYOUT_RAF) cancelAnimationFrame(LAYOUT_RAF);
    LAYOUT_RAF = requestAnimationFrame(() => {
      LAYOUT_RAF = null;
      if(!ROOT || MODE !== "week" || !GRID) return;
      if(applyWeekLayout()){
        bindWeek();
        updateNowLine();
      }
    });
  }

  function agendaCourseHtml(course){
    if(!course.in_week && !SHOW_OFFWEEK) return "";
    const color = colorFor(course.color_key || course.title);
    return `<button type="button" class="cal-mobile-course"
      data-course-key="${esc(course.color_key || course.title)}"
      data-course-title="${esc(course.title)}"
      data-course-start="${esc(course.start_time)}"
      data-course-end="${esc(course.end_time)}"
      data-course-loc="${esc(course.location || "")}"
      data-course-weeks="${esc(course.weeks_text || "")}"
      data-course-space="${esc(course.space_id || "")}"
      data-course-inweek="${course.in_week ? "1" : "0"}"
      style="--c-bg:${color.bg};--c-bd:${color.bd};--c-ink:${color.ink}">
      <b>${esc(course.title)}</b>
      <span>${esc(fmtClock(course.start_time))}–${esc(fmtClock(course.end_time))}${course.location ? " · " + esc(course.location) : ""}</span>
    </button>`;
  }

  function agendaHtml(days){
    const rows = days.map(day=>{
      const courses=(day.courses || []).filter(course=>course.in_week || SHOW_OFFWEEK);
      const ddls=day.ddls || [];
      const exams=day.exams || [];
      if(!courses.length && !ddls.length && !exams.length && !day.is_today) return "";
      return `<section class="cal-mobile-day ${day.is_today ? "is-today" : ""}">
        <header><b>${esc(day.weekday_label)}</b><span>${esc(String(day.date).slice(5).replace("-", "/"))}</span>
          ${day.teaching_week ? `<span class="cal-wk">W${esc(day.teaching_week)}</span>` : ""}</header>
        <div class="cal-mobile-items">
          ${courses.map(agendaCourseHtml).join("")}
          ${ddls.map(ddl=>`<button type="button" class="cal-mobile-ddl ${ddl.done?"is-done":""}"
            data-ddl-id="${esc(ddl.id)}"><b>${esc(ddl.title)}</b>
            <span>${esc(ddlMetaText(ddl))}${ddl.done ? " · 已完成" : ""}</span></button>`).join("")}
          ${exams.map(exam=>`<div class="cal-mobile-exam">▣ ${esc(exam.name)}</div>`).join("")}
          ${(!courses.length && !ddls.length && !exams.length) ? `<div class="cal-mobile-empty">今日无课 · 无截止</div>` : ""}
        </div>
      </section>`;
    }).filter(Boolean).join("");
    return `<div class="cal-mobile-agenda">${rows || `<div class="cal-mobile-empty">本周暂无课程或截止事项</div>`}</div>`;
  }

  function courseBlockHtml(course){
    const start = minutesOf(course.start_time);
    const end = minutesOf(course.end_time);
    if(start === null || end === null || end <= start) return "";
    if(!course.in_week && !SHOW_OFFWEEK) return "";
    const winStart = DAY_START * 60;
    const winEnd = DAY_END * 60;
    if(end <= winStart || start >= winEnd) return "";
    const top = timeToY(Math.max(winStart, start));
    const bottom = timeToY(Math.min(winEnd, end));
    if(bottom - top < 8) return "";
    const color = colorFor(course.color_key || course.title);
    const title = course.title + " · " + fmtClock(course.start_time) +
      "–" + fmtClock(course.end_time) + (course.location ? " @" + course.location : "");
    return `<button type="button" class="cal-course ${course.in_week ? "" : "is-offweek"}"
      title="${esc(title)}"
      data-course-key="${esc(course.color_key || course.title)}"
      data-course-title="${esc(course.title)}"
      data-course-start="${esc(course.start_time)}"
      data-course-end="${esc(course.end_time)}"
      data-course-loc="${esc(course.location || "")}"
      data-course-weeks="${esc(course.weeks_text || "")}"
      data-course-space="${esc(course.space_id || "")}"
      data-course-inweek="${course.in_week ? "1" : "0"}"
      style="top:${top}px;height:${bottom - top}px;--c-bg:${color.bg};
        --c-bd:${color.bd};--c-ink:${color.ink}">
      <span class="cal-course-title">${esc(course.title)}</span>
      <span class="cal-course-meta">${esc(fmtClock(course.start_time))}–${esc(fmtClock(course.end_time))}${course.location ? " · " + esc(course.location) : ""}</span>
    </button>`;
  }

  function ddlCapsuleHtml(ddl){
    const label = ddl.start_at ? ddlRangeLabel(ddl)
      : (ddl.time ? ddl.time + " " : "") + ddl.title + (ddl.done ? " ✓" : "");
    const tip = [ddl.title, ddlRangeLabel(ddl), ddlPlace(ddl)]
      .filter(Boolean).join(" · ");
    return `<button type="button" class="cal-ddl ${ddl.done ? "is-done" : "is-pending"}"
      data-ddl-id="${esc(ddl.id)}" title="${esc(tip)}">
      <span class="cal-ddl-dot"></span>${esc(label)}
    </button>`;
  }

  function examBadgeHtml(exam){
    return `<span class="cal-exam" title="${esc(exam.name)} · ${esc(exam.date)}">
      ▣ ${esc(exam.name)}</span>`;
  }

  function bindWeek(){
    if(!ROOT) return;
    ROOT.querySelectorAll(".cal-course").forEach(btn => {
      btn.addEventListener("click", event => {
        event.stopPropagation();
        openCoursePopover(btn);
      });
    });
    ROOT.querySelectorAll(".cal-ddl,.cal-mobile-ddl,.cal-ddl-block").forEach(btn => {
      btn.addEventListener("click", event => {
        event.stopPropagation();
        const ddl = findDdl(btn.dataset.ddlId);
        if(ddl) openDdlPopover(ddl, btn);
      });
    });
    ROOT.querySelectorAll(".cal-mobile-course").forEach(btn => {
      btn.addEventListener("click", event => {
        event.stopPropagation();
        openCoursePopover(btn);
      });
    });
    ROOT.querySelectorAll(".cal-day-col[data-day]").forEach(col => {
      col.addEventListener("click", event => {
        if(event.target.closest(".cal-course,.cal-ddl-block,[data-cal-gap]")) return;
        const rect = col.getBoundingClientRect();
        const offsetY = event.clientY - rect.top;
        const snapped = Math.round(yToTime(offsetY) / 30) * 30;
        const clamped = Math.max(DAY_START * 60, Math.min(DAY_END * 60 - 30, snapped));
        const timeStr = pad2(Math.floor(clamped / 60)) + ":" + pad2(clamped % 60);
        if(F.openDdlQuickAdd) F.openDdlQuickAdd(col.dataset.day, "", timeStr);
      });
    });
  }

  /* ------------------------------------------------------------ 月视图 ---- */
  function monthHtml(){
    const month = GRID.month || {days: []};
    const cells = [];
    const lead = Math.max(1, Number(month.first_weekday || 1));
    for(let index = 1; index < lead; index += 1){
      cells.push(`<div class="cal-month-cell is-empty"></div>`);
    }
    (month.days || []).forEach(day => {
      const marks = [];
      if(day.course_count) marks.push(`<span class="cal-mark course">课 ${day.course_count}</span>`);
      if(day.ddl_count) marks.push(`<span class="cal-mark ddl">DDL ${day.ddl_count}</span>`);
      if(day.exam_count) marks.push(`<span class="cal-mark exam">考 ${day.exam_count}</span>`);
      cells.push(`<div class="cal-month-cell ${day.is_today ? "is-today" : ""}"
        data-month-day="${esc(day.date)}">
        <div class="cal-month-cell-hd">
          <span class="cal-month-date">${esc(String(day.date).slice(8))}</span>
          <button type="button" class="cal-month-add" data-quick-add="${esc(day.date)}"
            title="添加待办">+</button>
        </div>
        <div class="cal-month-marks">${marks.join("")}</div>
        ${day.teaching_week ? `<span class="cal-month-wk">W${esc(day.teaching_week)}</span>` : ""}
      </div>`);
    });
    while(cells.length % 7 !== 0){
      cells.push(`<div class="cal-month-cell is-empty"></div>`);
    }
    return `<div class="cal-month-wrap">
      <div class="cal-month-grid">
        ${["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
          .map(label => `<div class="cal-month-head">${label}</div>`).join("")}
        ${cells.join("")}
      </div>
      <div class="cal-month-detail" id="cal-month-detail">
        <div class="empty">点击任意日期查看当天课程、待办与考试详情。</div>
      </div>
    </div>`;
  }

  function bindMonth(){
    if(!ROOT) return;
    ROOT.querySelectorAll("[data-month-day]").forEach(cell => {
      cell.addEventListener("click", event => {
        if(event.target.closest("[data-quick-add]")) return;
        const day = findDay(cell.dataset.monthDay);
        if(day) paintMonthDetail(day);
      });
    });
    ROOT.querySelectorAll("[data-quick-add]").forEach(btn => {
      btn.addEventListener("click", event => {
        event.stopPropagation();
        quickAdd(btn.dataset.quickAdd, btn);
      });
    });
  }

  function paintMonthDetail(day){
    const box = ROOT ? ROOT.querySelector("#cal-month-detail") : null;
    if(!box) return;
    const rows = [];
    (day.courses || []).forEach(course => {
      const color = colorFor(course.color_key || course.title);
      rows.push(`<div class="cal-detail-row">
        <span class="cal-swatch" style="background:${color.bd}"></span>
        <span class="grow"><b>${esc(course.title)}</b>
          <span class="meta">${esc(fmtClock(course.start_time))}–${esc(fmtClock(course.end_time))}
          ${course.location ? " · " + esc(course.location) : ""} · 第 ${esc(course.weeks_text || "")} 周</span></span>
        ${course.space_id ? `<button class="btn ghost small"
          data-detail-notes="${esc(course.space_id)}">课程笔记</button>` : ""}
      </div>`);
    });
    (day.ddls || []).forEach(ddl => {
      rows.push(`<div class="cal-detail-row">
        <span class="cal-ddl ${ddl.done ? "is-done" : "is-pending"}"
          data-ddl-id="${esc(ddl.id)}"><span class="cal-ddl-dot"></span>
          ${esc(ddl.title)}</span>
        <span class="meta grow">${esc(ddlSubtitle(ddl, "通用"))}</span>
        <button class="btn ghost small" data-detail-ddl="${esc(ddl.id)}">详情</button>
      </div>`);
    });
    (day.exams || []).forEach(exam => {
      rows.push(`<div class="cal-detail-row">
        ${examBadgeHtml(exam)}
        <span class="meta grow">${esc(exam.name)} · ${esc(exam.date)}</span>
      </div>`);
    });
    box.innerHTML = `
      <div class="cal-detail-hd"><b>${esc(day.date)}</b>
        <span class="meta">${esc(day.weekday_label)}
          ${day.teaching_week ? " · 第 " + esc(day.teaching_week) + " 教学周" : ""}</span>
        <button class="btn small" data-quick-add="${esc(day.date)}"
          style="margin-left:auto">+ 添加待办</button>
      </div>
      ${rows.join("") || `<div class="empty">这一天没有课程、待办或考试。</div>`}`;
    box.querySelectorAll("[data-quick-add]").forEach(btn => {
      btn.onclick = () => quickAdd(btn.dataset.quickAdd, btn);
    });
    box.querySelectorAll("[data-detail-ddl]").forEach(btn => {
      btn.onclick = event => {
        if(event) event.stopPropagation();
        const ddl = findDdl(btn.dataset.detailDdl);
        if(ddl) openDdlPopover(ddl, btn);
      };
    });
    box.querySelectorAll("[data-detail-notes]").forEach(btn => {
      btn.onclick = event => {
        if(event) event.stopPropagation();
        openNotes(btn.dataset.detailNotes);
      };
    });
  }

  function findDay(isoDate){
    const weekDays = (GRID && GRID.week && GRID.week.days) || [];
    const monthDays = (GRID && GRID.month && GRID.month.days) || [];
    return weekDays.concat(monthDays)
      .find(day => day.date === isoDate) || null;
  }

  function findDdl(id){
    const pools = [];
    if(GRID && GRID.week) pools.push(...(GRID.week.days || []));
    if(GRID && GRID.month) pools.push(...(GRID.month.days || []));
    for(const day of pools){
      const found = (day.ddls || []).find(item => String(item.id) === String(id));
      if(found) return found;
    }
    return null;
  }

  /* -------------------------------------------------------- 轻量浮层 ---- */
  function closePopover(){
    if(POPOVER){
      POPOVER.remove();
      POPOVER = null;
    }
  }

  function placePopover(anchor){
    const pop = POPOVER;
    if(!pop || !anchor) return;
    const rect = anchor.getBoundingClientRect();
    const width = pop.offsetWidth;
    const height = pop.offsetHeight;
    let left = rect.right + 8;
    if(left + width > window.innerWidth - 8) left = Math.max(8, rect.left - width - 8);
    let top = rect.top;
    if(top + height > window.innerHeight - 8) top = Math.max(8, window.innerHeight - height - 8);
    pop.style.left = Math.max(8, left) + "px";
    pop.style.top = Math.max(8, top) + "px";
  }

  function showPopover(anchor, html){
    closePopover();
    const pop = document.createElement("div");
    pop.className = "cal-pop";
    pop.innerHTML = html + `<button type="button" class="cal-pop-close"
      aria-label="关闭">×</button>`;
    document.body.appendChild(pop);
    POPOVER = pop;
    placePopover(anchor);
    const close = pop.querySelector(".cal-pop-close");
    if(close) close.onclick = () => closePopover();
    return pop;
  }

  function openCoursePopover(anchor){
    const space = anchor.dataset.courseSpace || "";
    const inWeek = anchor.dataset.courseInweek === "1";
    const pop = showPopover(anchor, `
      <div class="cal-pop-hd"><b>${esc(anchor.dataset.courseTitle)}</b>
        ${inWeek ? F.badge("blue", "本周生效") : F.badge("slate", "非本周预览")}</div>
      <div class="cal-pop-meta">${esc(fmtClock(anchor.dataset.courseStart))}–${esc(fmtClock(anchor.dataset.courseEnd))}
        ${anchor.dataset.courseLoc ? " · @" + esc(anchor.dataset.courseLoc) : ""}</div>
      <div class="cal-pop-meta">生效周次：第 ${esc(anchor.dataset.courseWeeks || "—")} 周</div>
      <div class="actions">
        <button type="button" class="btn small" data-pop-notes
          ${space ? "" : "disabled"}>打开课程笔记</button>
        <button type="button" class="btn ghost small" data-pop-board
          ${space ? "" : "disabled"}>知识看板</button>
      </div>
      ${space ? "" : `<div class="meta" style="margin-top:6px">该课程未关联空间，绑定后可一键跳转笔记与看板。</div>`}`);
    const notes = pop.querySelector("[data-pop-notes]");
    if(notes) notes.onclick = () => openNotes(space);
    const board = pop.querySelector("[data-pop-board]");
    if(board) board.onclick = () => openBoard(space);
  }

  function openNotes(space){
    closePopover();
    if(F.hasTab && F.hasTab("notes")) F.switchTab("notes");
    else F.toast("请先在插件中心启用 Study Pack，再打开课程笔记");
  }

  function openBoard(space){
    closePopover();
    if(F.hasTab && F.hasTab("board")) F.switchTab("board");
    else F.toast("请先在插件中心启用 Study Pack，再打开知识看板");
  }

  function openDdlPopover(ddl, anchor){
    const pop = showPopover(anchor, `
      <div class="cal-pop-hd"><b>${esc(ddl.title)}</b>
        ${ddl.done ? F.badge("green", "已完成") : F.badge("amber", "待办")}
        ${ddl.repeat ? F.badge("violet", "周期") : ""}</div>
      <div class="cal-pop-meta">${esc(ddlSubtitle(ddl))}</div>
      ${ddl.note ? `<div class="cal-pop-note">${esc(ddl.note)}</div>` : ""}
      <div class="cal-pop-field">
        <label>开始时间（可选）</label>
        <input data-ddl-start value="${esc(ddl.start_at || "")}" placeholder="YYYY-MM-DD HH:MM">
      </div>
      <div class="cal-pop-field">
        <label>结束 / 截止时间</label>
        <input data-ddl-due value="${esc(ddl.due)}" placeholder="YYYY-MM-DD HH:MM">
      </div>
      <div class="cal-pop-field" style="justify-content:flex-end">
        <button type="button" class="btn small" data-ddl-save>保存时间</button>
      </div>
      <div class="actions">
        ${ddl.done
          ? `<button type="button" class="btn small" data-ddl-reopen>恢复未完成</button>`
          : `<button type="button" class="btn primary small" data-ddl-complete>标记完成</button>`}
      </div>`);
    const save = pop.querySelector("[data-ddl-save]");
    if(save) save.onclick = async () => {
      const startInput = pop.querySelector("[data-ddl-start]");
      const input = pop.querySelector("[data-ddl-due]");
      const startValue = startInput ? String(startInput.value || "").trim() : "";
      const value = input ? String(input.value || "").trim() : "";
      if(!value){ F.toast("请填写结束 / 截止时间"); return; }
      save.disabled = true; save.textContent = "保存中…";
      try{
        await F.action("ddl.update", {id: Number(ddl.id), start_at: startValue, due: value});
        F.toast("起止时间已更新，日历订阅将自动同步");
        closePopover();
        notifyHost();
        await reload();
      }catch(err){
        F.toast(err.message);
        save.disabled = false; save.textContent = "保存时间";
      }
    };
    const done = pop.querySelector("[data-ddl-complete]");
    if(done) done.onclick = async () => {
      done.disabled = true;
      try{
        const result = await F.action("ddl.complete", {id: Number(ddl.id)});
        const next = result && result.item && result.item.next;
        F.toast(next ? "已完成，已顺延下一期：" + next.due : "待办已完成");
        closePopover();
        notifyHost();
        await reload();
      }catch(err){
        F.toast(err.message);
        done.disabled = false;
      }
    };
    const reopen = pop.querySelector("[data-ddl-reopen]");
    if(reopen) reopen.onclick = async () => {
      reopen.disabled = true;
      try{
        await F.action("ddl.update", {id: Number(ddl.id), status: "pending"});
        F.toast("已恢复为未完成");
        closePopover();
        notifyHost();
        await reload();
      }catch(err){
        F.toast(err.message);
        reopen.disabled = false;
      }
    };
  }

  function quickAdd(date, anchor){
    if(!F.openDdlQuickAdd){
      F.toast("当前宿主版本不支持快速添加待办");
      return;
    }
    F.openDdlQuickAdd(date);
  }

  /* ------------------------------------------------------ 实时时间线 ---- */
  function startNowTimer(){
    stopNowTimer();
    updateNowLine();
    NOW_TIMER = setInterval(updateNowLine, 60000);
  }
  function stopNowTimer(){
    if(NOW_TIMER){ clearInterval(NOW_TIMER); NOW_TIMER = null; }
  }
  function updateNowLine(){
    if(!ROOT) return;
    const now = new Date();
    const minutes = now.getHours() * 60 + now.getMinutes();
    ROOT.querySelectorAll("[data-cal-now]").forEach(line => {
      if(minutes < DAY_START * 60 || minutes > DAY_END * 60){
        line.style.display = "none";
        return;
      }
      line.style.display = "";
      line.style.top = Math.min(TOTAL_PX, timeToY(minutes)) + "px";
    });
  }

  /* ------------------------------------------------------------ 挂载 ---- */
  function mount(container, options){
    if(!container) return;
    ensureCss();
    closePopover();
    ROOT = container;
    OPTIONS = options || {};
    MODE = OPTIONS.mode === "month" ? "month" : "week";
    WEEK = OPTIONS.week || null;
    FOCUS_DATE = String(OPTIONS.date || "").trim().slice(0, 10);
    MONTH = OPTIONS.month || null;
    SHOW_OFFWEEK = Boolean(OPTIONS.showOffWeek);
    SHOW_COMPLETED = Boolean(OPTIONS.showCompleted || OPTIONS.includeCompleted);
    if(typeof F.getUiPref === "function"){
      const prefCompact = F.getUiPref("cal_compact_hours", null);
      if(typeof prefCompact === "boolean"){
        COMPACT_HOURS = prefCompact;
        try{ localStorage.setItem(COMPACT_STORAGE_KEY, COMPACT_HOURS ? "1" : "0"); }catch(err){}
      }
    }
    ROOT.classList.add("cal-host");
    ROOT.innerHTML = `<div class="cal-shell"><div class="cal-card">
      <div class="empty">正在加载日历…</div></div></div>`;
    reload();
  }

  document.addEventListener("click", event => {
    if(POPOVER && !event.target.closest(".cal-pop")) closePopover();
  });
  document.addEventListener("keydown", event => {
    if(event.key === "Escape") closePopover();
  });
  window.addEventListener("scroll", () => closePopover(), true);
  window.addEventListener("resize", () => {
    closePopover();
    scheduleWeekLayout();
  });
  document.addEventListener("folioforge:ddl-changed", event => {
    const source = event && event.detail ? event.detail.source : "";
    if(source === PLUGIN_ID) return;
    if(ROOT && document.body.contains(ROOT)) reload();
  });
  document.addEventListener("folioforge:affairs-filter-changed", () => {
    if(ROOT && document.body.contains(ROOT)) reload();
  });

  if(typeof F.registerCalendarView === "function"){
    F.registerCalendarView(PLUGIN_ID, mount);
  }
})();
