/* Info Feed · 资讯与公告聚合：快捷入口、订阅树、时间轴卡片、已阅收纳、学年校历与快捷子视图。 */
(function(){
  const F = window.FolioForge;
  if(!F) return;
  const PLUGIN_ID = "info_feed";
  const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
  const CATEGORY_TONES = {
    "教务": "blue", "学术": "violet", "就业": "teal",
    "活动": "amber", "通知": "slate", "其他": "slate",
  };
  const MODE_LABELS = {
    all: "全部", unread: "未读", course_site: "教学网", email: "邮箱",
  };
  const CHANNEL_TONES = { course_site: "blue", email: "teal", merged: "violet" };
  const KIND_LABELS = {
    announcement: "公告", exam: "考试", exam_scope: "考试范围",
    assignment: "作业", assignment_update: "作业改期", graded: "作业/测验",
    content_assign: "作业附件", quiz: "测验", mail: "邮件",
  };
  const KIND_TONES = {
    announcement: "slate", exam: "red", exam_scope: "amber",
    assignment: "blue", assignment_update: "amber", graded: "blue",
    content_assign: "blue", quiz: "violet", mail: "teal",
  };
  const PRECISION_LABELS = {
    exact: "精确（exact）", date_only: "仅日期（date_only）",
    period: "时段（period）", fallback: "兜底时间（fallback，非精确）",
  };
  const STATUS_TONES = {
    open: ["green", "开餐中"], closed: ["slate", "已闭餐"],
    planned: ["blue", "按作息"], unknown: ["amber", "时段未配置"],
  };
  const STYLE_ID = "info-feed-style";
  const CALENDAR_PROMPT = [
    "你是校历信息提取助手。请从图片中识别学年校历，只输出一个 JSON 对象，",
    "不要输出解释、前言或 Markdown 代码块。JSON 结构如下：",
    "{",
    "  \"academic_year\": \"2026-2027\",",
    "  \"title\": \"2026–2027 学年校历\",",
    "  \"semesters\": [",
    "    {",
    "      \"id\": \"2026-2027-fall\",",
    "      \"name\": \"第一学期\",",
    "      \"start_date\": \"YYYY-MM-DD\",",
    "      \"teaching_weeks\": 16,",
    "      \"closures\": [{\"label\": \"停课名称\", \"start\": \"YYYY-MM-DD\", \"end\": \"YYYY-MM-DD\"}],",
    "      \"makeups\": [{\"label\": \"照常上课\", \"date\": \"YYYY-MM-DD\"}],",
    "      \"exam_weeks\": {\"label\": \"考试周\", \"start\": \"YYYY-MM-DD\", \"end\": \"YYYY-MM-DD\"},",
    "      \"vacation\": {\"label\": \"寒假\", \"start\": \"YYYY-MM-DD\", \"end\": \"YYYY-MM-DD\"}",
    "    }",
    "  ]",
    "}",
    "字段说明：日期一律 YYYY-MM-DD；teaching_weeks 为教学周数量；closures 记录停课，",
    "makeups 记录周末照常上课；exam_weeks 与 vacation 可省略；暑假等无结束日期时 end 留空。",
    "不确定的字段请省略，不要编造。",
  ].join("\n");
  const EMPTY_WIDGET_UI = {
    area: "", day: "", status: "", q: "", filterOn: false,
  };

  let DATA = null;
  let STATE = {
    mode: "all", q: "",
    view: "feed", widgetId: "", widget: null,
    widgetUi: Object.assign({}, EMPTY_WIDGET_UI),
    calendar: null, calendarMode: "view", importImage: "", importCalendar: null,
    deliveryStatus: "",
  };
  let PANEL = null;
  let searchTimer = null;
  let jsonTimer = null;

  const esc = value => F.esc(value);
  const badge = (cls, text) => F.badge(cls, text);
  const pad2 = n => String(n).padStart(2, "0");

  const CSS = `
  .if-page{display:flex;flex-direction:column;gap:12px}
  .if-toolbar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:10px 12px}
  .if-quick{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
  .if-toolbar input[type=search]{flex:1;min-width:200px;max-width:340px}
  .if-toggle{display:flex;align-items:center;gap:4px;font-size:12px;color:var(--muted);
    white-space:nowrap;cursor:pointer}
  .if-counts{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:0 2px}
  .if-subs-badge{cursor:pointer;border:1px solid var(--blue-line);background:var(--blue-soft);color:var(--blue);
    border-radius:999px;padding:2px 10px;font-size:11.5px;font-weight:650}
  .if-subs-badge:hover{filter:brightness(.95)}
  .if-timeline{display:flex;flex-direction:column;gap:14px}
  .if-group{display:flex;flex-direction:column;gap:8px}
  .if-group-hd{display:flex;align-items:center;gap:8px;padding:2px 2px 0}
  .if-group-hd b{font-size:13.5px;color:var(--ink)}
  .if-group-hd .if-line{flex:1;height:1px;background:var(--line)}
  .if-cards{display:flex;flex-direction:column;gap:8px}
  .if-card{background:var(--card);border:1px solid var(--line);border-radius:12px;
    padding:11px 13px;box-shadow:var(--shadow-1)}
  .if-card.read{opacity:.78;background:var(--surface-subtle)}
  .if-card-top{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
  .if-source{font-size:11.5px;color:var(--muted)}
  .if-group-name{font-size:11px;color:var(--faint);margin-left:auto}
  .if-title{font-weight:650;font-size:13.5px;color:var(--ink);margin-top:5px;
    word-break:break-word}
  .if-meta{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:11.5px;
    color:var(--muted);margin-top:4px}
  .if-sep{color:var(--faint)}
  .if-deadline{color:var(--amber);font-weight:650}
  .if-summary{font-size:12.5px;color:var(--text);margin-top:5px;line-height:1.65;
    white-space:pre-line;word-break:break-word}
  .if-precision{color:var(--muted)}
  .if-email-note{font-size:12px;color:var(--muted);margin-top:5px;line-height:1.6;
    background:var(--soft);border-radius:8px;padding:5px 8px;word-break:break-word}
  .if-email-note b{color:var(--text);margin-right:5px;font-weight:650}
  .if-unread-count{display:inline-block;min-width:16px;padding:0 5px;line-height:16px;
    border-radius:999px;background:var(--red);color:#fff;font-size:10.5px;
    font-weight:700;text-align:center;font-variant-numeric:tabular-nums}
  .if-actions{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-top:8px}
  .if-actions .if-sub-btn.active{background:var(--blue-soft);border-color:var(--blue-line);color:var(--blue);font-weight:600}
  .if-card .hint{margin-left:2px}
  .if-modal-mask{position:fixed;inset:0;background:rgba(15,23,42,.46);z-index:70;
    display:flex;align-items:center;justify-content:center;padding:16px}
  .if-modal{background:var(--card);border-radius:16px;border:1px solid var(--line);
    box-shadow:var(--shadow-lg);width:min(720px,calc(100vw - 24px));
    max-height:86vh;display:flex;flex-direction:column}
  .if-modal.wide{width:min(980px,calc(100vw - 20px))}
  .if-modal>header{display:flex;align-items:center;gap:8px;padding:11px 14px;
    border-bottom:1px solid var(--line)}
  .if-modal-body{padding:12px 14px 16px;overflow:auto}
  .if-custom-source{border:1px solid var(--line);border-radius:12px;padding:9px 11px;
    margin-bottom:12px;background:var(--surface-subtle)}
  .if-custom-source>summary{cursor:pointer;display:flex;align-items:center;gap:8px;
    flex-wrap:wrap;font-size:13px;font-weight:650}
  .if-custom-form{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:9px}
  .if-custom-form input{width:100%}
  .if-cs-wide{grid-column:1/-1}
  .if-cs-interval{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--muted)}
  .if-cs-interval input{width:84px}
  .if-cs-msg{grid-column:1/-1;font-size:11.5px;color:var(--red)}
  @media(max-width:640px){.if-custom-form{grid-template-columns:1fr}}
  .if-cal-top{display:flex;align-items:center;gap:10px;flex-wrap:wrap;
    background:var(--blue-soft);border:1px solid var(--blue-line);
    border-radius:12px;padding:10px 12px;margin-bottom:12px}
  .if-cal-top b{font-size:14px;color:var(--ink)}
  .if-cal-top .if-cal-banner{font-size:13px;font-weight:700;color:var(--blue)}
  .if-cal-top .spacer{flex:1}
  .if-cal-sem{border:1px solid var(--line);border-radius:12px;padding:10px 12px;
    margin-bottom:12px}
  .if-cal-sem-hd{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;
    margin-bottom:8px}
  .if-cal-sem-hd b{font-size:13.5px;color:var(--ink)}
  .if-cal-sem-hd span{font-size:11.5px;color:var(--muted)}
  .if-cal-chips{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px}
  .if-cal-chip{background:var(--soft);border-radius:8px;padding:3px 8px;
    font-size:11.5px;color:var(--text)}
  .if-cal-chip.amber{background:var(--amber-bg);color:var(--amber)}
  .if-cal-chip.blue{background:var(--blue-soft);color:var(--blue)}
  .if-weeks{display:grid;grid-template-columns:repeat(auto-fill,minmax(84px,1fr));
    gap:6px;margin:8px 0}
  .if-week{background:var(--soft);border:1px solid transparent;border-radius:9px;
    padding:6px 8px;display:flex;flex-direction:column;gap:2px}
  .if-week b{font-size:11.5px;color:var(--ink)}
  .if-week span{font-size:10.5px;color:var(--muted)}
  .if-week.now{background:var(--blue-soft);border-color:var(--blue);box-shadow:0 0 0 2px var(--blue-ring) inset}
  .if-week.now b{color:var(--blue)}
  .if-cal-lines{display:flex;flex-direction:column;gap:4px;margin-top:6px}
  .if-cal-line{font-size:11.5px;color:var(--text);line-height:1.6}
  .if-cal-line b{color:var(--ink);margin-right:4px}
  .if-cal-import{border:1px dashed var(--blue-line);border-radius:12px;padding:10px 12px;
    margin-bottom:10px;background:var(--surface-subtle)}
  .if-cal-drop{border:1px dashed var(--line-2);border-radius:10px;padding:18px 12px;
    text-align:center;color:var(--muted);font-size:12.5px;cursor:pointer;
    background:var(--card)}
  .if-cal-drop:hover{border-color:var(--blue);color:var(--blue)}
  .if-cal-img{max-width:100%;max-height:260px;border-radius:10px;margin-top:8px;
    display:none;border:1px solid var(--line)}
  .if-cal-json{width:100%;min-height:120px;border:1px solid var(--line);
    border-radius:10px;padding:8px 10px;font-family:ui-monospace,Consolas,monospace;
    font-size:11.5px;line-height:1.55;resize:vertical}
  .if-cal-preview{margin-top:10px}
  .if-tree{display:flex;flex-direction:column;gap:10px;margin-top:8px}
  .if-tree-group{border:1px solid var(--line);border-radius:11px;overflow:hidden}
  .if-tree-hd{display:flex;align-items:center;gap:8px;padding:8px 11px;
    background:var(--soft)}
  .if-tree-hd .hint{margin-left:auto}
  .if-tree-row{display:flex;align-items:center;gap:8px;padding:8px 11px;
    border-top:1px dashed var(--line);font-size:12.5px;cursor:pointer}
  .if-tree-row:hover{background:var(--surface-subtle)}
  .if-tree-row input{flex:none}
  .if-tree-name{font-weight:600;min-width:0;word-break:break-word}
  .if-tree-row .hint{margin-left:auto;white-space:nowrap}
  .if-widget{display:flex;flex-direction:column;gap:10px}
  .if-widget-bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;
    background:var(--card);border:1px solid var(--line);border-radius:12px;
    padding:9px 12px}
  .if-widget-bar b{font-size:13.5px;color:var(--ink)}
  .if-widget-bar .spacer{flex:1}
  .if-widget-panel{background:var(--card);border:1px solid var(--line);
    border-radius:12px;padding:12px}
  .if-w-controls{display:flex;align-items:center;gap:8px;flex-wrap:wrap;
    margin-bottom:10px}
  .if-w-controls select,.if-w-controls input{border:1px solid var(--line);
    border-radius:8px;padding:4px 8px;font-size:12px;background:var(--input-bg)}
  .if-w-days{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px}
  .if-w-day{border:1px solid var(--line);background:var(--card);color:var(--text);border-radius:9px;
    padding:5px 10px;font-size:12px;cursor:pointer;display:flex;flex-direction:column;
    align-items:center;gap:1px;min-width:64px}
  .if-w-day span{font-size:10px;color:var(--muted)}
  .if-w-day.active{background:var(--blue-soft);border-color:var(--blue);color:var(--blue);
    font-weight:650}
  .if-w-day[disabled]{opacity:.45;cursor:not-allowed}
  .if-w-grid-wrap{overflow:auto;border:1px solid var(--line);border-radius:10px}
  .if-w-grid{border-collapse:collapse;width:100%;font-size:11.5px}
  .if-w-grid th,.if-w-grid td{border-bottom:1px solid var(--line);
    border-right:1px solid var(--line);padding:4px 5px;text-align:center;
    white-space:nowrap}
  .if-w-grid th{background:var(--soft);color:var(--muted);font-weight:600}
  .if-w-grid th.now{border:2px solid var(--blue);color:var(--blue);background:var(--blue-soft)}
  .if-w-grid td.room{text-align:left;font-weight:600;color:var(--ink)}
  .if-w-grid td.seats{color:var(--muted)}
  .if-w-cell{width:26px;height:20px;border-radius:5px;display:inline-block}
  .if-w-cell.free{background:rgba(76,175,80,.85)}
  .if-w-cell.busy{background:var(--soft-2)}
  .if-w-cell.unknown{background:var(--surface-subtle);border:1px dashed var(--line-2)}
  .if-w-legend{display:flex;gap:12px;font-size:11px;color:var(--muted);margin-top:8px}
  .if-w-legend i{display:inline-block;width:12px;height:12px;border-radius:4px;
    margin-right:4px;vertical-align:-2px}
  .if-w-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));
    gap:8px}
  .if-w-card{border:1px solid var(--line);border-radius:11px;padding:10px 11px;
    display:flex;flex-direction:column;gap:5px;background:var(--card)}
  .if-w-card.open{border-color:var(--green-line);box-shadow:0 0 0 2px var(--green-bg) inset}
  .if-w-card-hd{display:flex;align-items:center;gap:6px}
  .if-w-card-hd b{font-size:13px;color:var(--ink)}
  .if-w-card-hd .hint{margin-left:auto}
  .if-w-periods{font-size:11px;color:var(--muted)}
  .if-w-note{font-size:11.5px;color:var(--text)}
  .if-w-bar{height:8px;border-radius:99px;background:var(--soft);overflow:hidden}
  .if-w-bar span{display:block;height:100%;background:#22c55e}
  .if-w-bar.warn span{background:#f59e0b}
  .if-w-count{font-size:11px;color:var(--muted)}
  .if-dq-top{display:flex;align-items:center;gap:8px;flex-wrap:wrap;
    margin-bottom:10px}
  .if-dq-pills{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px}
  .if-dq-pill{border:1px solid var(--line);background:var(--card);border-radius:999px;
    padding:4px 12px;font-size:12px;cursor:pointer;color:var(--text)}
  .if-dq-pill.active{background:var(--blue-soft);border-color:var(--blue);color:var(--blue);
    font-weight:650}
  .if-dq-list{display:flex;flex-direction:column;gap:8px}
  .if-dq-card{border:1px solid var(--line);border-left:4px solid var(--line-2);
    border-radius:10px;padding:9px 11px;background:var(--card)}
  .if-dq-card.sent{border-left-color:var(--green)}
  .if-dq-card.pending{border-left-color:var(--amber)}
  .if-dq-card.dropped{border-left-color:var(--red);background:var(--red-bg)}
  .if-dq-hd{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
  .if-dq-hd b{font-size:13px;color:var(--ink)}
  .if-dq-hd .hint{margin-left:auto}
  .if-dq-detail{font-size:12px;color:var(--text);margin-top:4px;
    line-height:1.6;word-break:break-word}
  .if-dq-card.dropped .if-dq-detail{color:#b91c1c}
  @media(max-width:720px){
    .if-toolbar input[type=search]{max-width:none;width:100%;flex:1 1 100%}
    .if-toolbar .if-quick{flex:1 1 100%}
    .if-group-name{display:none}
  }
  `;

  function ensureStyle(){
    if(document.getElementById(STYLE_ID)) return;
    const tag = document.createElement("style");
    tag.id = STYLE_ID;
    tag.textContent = CSS;
    document.head.appendChild(tag);
  }

  function parseFeedDate(value){
    const match = String(value || "").match(/^(\d{4})-(\d{2})-(\d{2})/);
    if(!match) return null;
    const day = new Date(Number(match[1]), Number(match[2]) - 1,
      Number(match[3]));
    return isNaN(day.getTime()) ? null : day;
  }

  function feedItemCalendarDate(item){
    if(!item || typeof item !== "object") return "";
    const candidates = [item.event_time, item.event_end, item.due_at, item.deadline];
    for(const raw of candidates){
      const parsed = parseFeedDate(raw);
      if(parsed) return fmtDate(parsed);
    }
    return "";
  }

  function feedDateLabel(value, today){
    const day = parseFeedDate(value);
    if(!day) return "日期待定";
    const base = today || new Date();
    const start = new Date(base.getFullYear(), base.getMonth(),
      base.getDate());
    const diff = Math.round((day.getTime() - start.getTime()) / 86400000);
    if(diff === 0) return "今天";
    if(diff === 1) return "明天";
    return `${day.getMonth() + 1}月${day.getDate()}日 ${WEEKDAYS[day.getDay()]}`;
  }

  function fmtDate(day){
    if(!day) return "—";
    return `${day.getFullYear()}-${pad2(day.getMonth() + 1)}-${pad2(day.getDate())}`;
  }

  function fmtClock(value){
    const match = String(value || "").match(/(\d{2}):(\d{2})/);
    return match ? `${match[1]}:${match[2]}` : "";
  }

  function fmtWhenShort(value){
    const text = String(value || "").trim();
    const m = text.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
    if(m) return `${m[2]}-${m[3]} ${m[4]}:${m[5]}`;
    const d = text.match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if(d) return `${d[2]}-${d[3]}`;
    return text;
  }

  function fmtEventWindow(item){
    const start = item && item.event_time ? String(item.event_time) : "";
    const end = item && item.event_end ? String(item.event_end) : "";
    if(!start && !end) return "";
    if(start && end && end !== start){
      const s = fmtWhenShort(start);
      const e = fmtWhenShort(end);
      if(s.slice(0, 5) === e.slice(0, 5) && s.length >= 11 && e.length >= 11)
        return `${s}–${e.slice(6)}`;
      return `${s}–${e}`;
    }
    return fmtWhenShort(start || end);
  }

  function kindMeta(item){
    const key = String((item && item.kind) || "").trim().toLowerCase();
    const label = String((item && item.kind_label) || KIND_LABELS[key] || key).trim();
    if(!label) return null;
    return {tone: KIND_TONES[key] || "slate", label};
  }

  function precisionLabel(value){
    const key = String(value || "").trim().toLowerCase();
    return PRECISION_LABELS[key] || key;
  }

  function fmtRange(item){
    if(!item || !item.start) return "";
    const start = parseFeedDate(item.start);
    const end = parseFeedDate(item.end);
    const head = start ? `${start.getMonth() + 1}月${start.getDate()}日` : item.start;
    if(!end || item.end === item.start){
      return `${head}${start ? " " + WEEKDAYS[start.getDay()] : ""}`;
    }
    return `${head}–${end.getMonth() + 1}月${end.getDate()}日`;
  }

  function closeModal(){
    const mask = document.getElementById("if-modal-mask");
    if(mask) mask.remove();
  }

  function openModal(title, html, opts){
    closeModal();
    const wide = opts && opts.wide ? " wide" : "";
    const mask = document.createElement("div");
    mask.className = "if-modal-mask";
    mask.id = "if-modal-mask";
    mask.innerHTML = `<div class="if-modal${wide}">
      <header><b>${esc(title)}</b><span class="spacer"></span>
        <button type="button" class="btn ghost small" id="if-modal-close">关闭</button></header>
      <div class="if-modal-body">${html}</div>
    </div>`;
    document.body.appendChild(mask);
    mask.querySelector("#if-modal-close").onclick = closeModal;
    mask.addEventListener("click", event=>{
      if(event.target === mask) closeModal();
    });
    return mask;
  }

  function modalTitle(mask, text){
    const node = mask && mask.querySelector("header b");
    if(node) node.textContent = text;
  }

  function setFeedVisible(showFeed){
    const feed = document.getElementById("if-feed-view");
    const widget = document.getElementById("if-widget-view");
    if(feed) feed.hidden = !showFeed;
    if(widget) widget.hidden = showFeed;
  }

  /* -------------------------------------------------- 学年校历面板 ---- */
  function fmtEventLine(label, items, rangeMode){
    if(!items || !items.length) return "";
    const text = items.map(item=>{
      if(rangeMode && item.end && item.end !== item.start){
        return `${fmtRange(item)} ${esc(item.label || label)}`;
      }
      return `${fmtRange(item)}${item.label ? " " + esc(item.label) : ""}`;
    }).join("；");
    return `<div class="if-cal-line"><b>${esc(label)}</b>${text}</div>`;
  }

  function calendarSemesterHtml(semester, compact){
    const weeks = semester.weeks || [];
    const weekCards = weeks.map(week=>`<div class="if-week ${week.is_current ? "now" : ""}">
      <b>第 ${week.index} 周</b><span>${esc(week.label)}</span></div>`).join("");
    const exam = semester.exam_weeks;
    const vacation = semester.vacation;
    const chips = [];
    if(exam && exam.start){
      chips.push(`<span class="if-cal-chip blue">${esc(exam.label || "考试周")} ${fmtRange(exam)}</span>`);
    }
    if(vacation && vacation.start){
      chips.push(`<span class="if-cal-chip amber">${esc(vacation.label || "假期")} ${fmtRange(vacation)}${vacation.end ? "" : " 起"}</span>`);
    }
    return `<section class="if-cal-sem">
      <div class="if-cal-sem-hd"><b>${esc(semester.name)}</b>
        <span>开学 ${esc(semester.start_date)} · 教学周 1–${semester.teaching_weeks}</span></div>
      <div class="if-cal-chips">${chips.join("")}</div>
      <div class="if-weeks">${weekCards}</div>
      <div class="if-cal-lines">
        <div class="if-cal-line"><b>开学</b>${fmtRange({start: semester.start_date})}</div>
        ${fmtEventLine("停课", semester.closures, true)}
        ${fmtEventLine("照常上课", semester.makeups, false)}
        ${!compact && exam && exam.start
          ? `<div class="if-cal-line"><b>${esc(exam.label || "考试周")}</b>${fmtRange(exam)}</div>` : ""}
        ${!compact && vacation && vacation.start
          ? `<div class="if-cal-line"><b>${esc(vacation.label || "假期")}</b>${fmtRange(vacation)}${vacation.end ? "" : " 起"}</div>` : ""}
      </div>
    </section>`;
  }

  function calendarBodyHtml(view, compact){
    const calendar = (view && view.calendar) || view || {};
    const current = (view && view.current) || {};
    const banner = current.banner
      ? `<div class="if-cal-banner">${esc(current.banner)}</div>` : "";
    const semesters = calendar.semesters || [];
    if(!semesters.length){
      return `<div class="empty">尚未配置校历。可点右上角「导入 / 照片转校历」，
        或粘贴 JSON 生成预览后保存。</div>`;
    }
    const importButton = compact ? "" :
      `<button type="button" class="btn primary small" id="if-cal-import-open">导入 / 照片转校历</button>`;
    return `<div class="if-cal-top">
        <b>${esc(calendar.title || "学年校历")}</b>${banner}
        <span class="spacer"></span>${importButton}</div>
      ${semesters.map(item=>calendarSemesterHtml(item, compact)).join("")}
      ${compact ? "" : `<p class="hint">校历保存在 <code>state/academic_calendar.json</code>；
        手动导入的优先级高于自动同步，不会被定时同步覆盖。</p>`}`;
  }

  async function openAcademicCalendar(){
    STATE.calendarMode = "view";
    const mask = openModal("校历 / 周期视图",
      `<div class="empty">加载中…</div>`, {wide: true});
    await fetchCalendar(mask);
  }

  async function fetchCalendar(mask){
    try{
      const data = await F.api("/api/info_feed/academic-calendar");
      STATE.calendar = data;
      STATE.calendarMode = "view";
      modalTitle(mask, "校历 / 周期视图");
      mask.querySelector(".if-modal-body").innerHTML = calendarBodyHtml(data);
      const open = mask.querySelector("#if-cal-import-open");
      if(open) open.onclick = ()=>renderCalendarImport(mask);
    }catch(err){
      mask.querySelector(".if-modal-body").innerHTML =
        `<div class="empty">${esc(err.message)}</div>`;
    }
  }

  function renderCalendarImport(mask){
    STATE.calendarMode = "import";
    STATE.importImage = "";
    STATE.importCalendar = null;
    modalTitle(mask, "导入 / 照片转校历");
    mask.querySelector(".if-modal-body").innerHTML = `
      <div class="if-cal-top">
        <button type="button" class="btn ghost small" id="if-cal-back">‹ 返回校历</button>
        <b>照片转校历</b><span class="spacer"></span>
        <button type="button" class="btn small" id="if-cal-copy-prompt">复制校历识别提示词</button>
      </div>
      <div class="if-cal-import">
        <div class="if-cal-drop" id="if-cal-drop">点击选择校历照片，或按 Ctrl+V 粘贴截图</div>
        <input type="file" id="if-cal-file" accept="image/*" hidden>
        <img class="if-cal-img" id="if-cal-img" alt="校历预览">
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px">
          <button type="button" class="btn primary small" id="if-cal-parse">解析图片</button>
          <span class="hint" id="if-cal-parse-status">未配置本地解析钩子时，请走下方通用模式。</span>
        </div>
      </div>
      <p class="hint">通用模式：复制上方提示词交给任意多模态助手识别，把返回的 JSON
        粘贴到下方文本框，实时预览确认后保存。</p>
      <textarea class="if-cal-json" id="if-cal-json"
        placeholder="在此粘贴校历 JSON…"></textarea>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px">
        <button type="button" class="btn small" id="if-cal-parse-json">生成预览</button>
        <button type="button" class="btn primary small" id="if-cal-save" disabled>保存并应用</button>
        <span class="hint" id="if-cal-import-status"></span>
      </div>
      <div class="if-cal-preview" id="if-cal-import-preview"></div>`;
    bindCalendarImport(mask);
  }

  function setImportPreview(mask, calendar){
    const box = mask.querySelector("#if-cal-import-preview");
    if(!box) return;
    if(!calendar){
      box.innerHTML = "";
      const save = mask.querySelector("#if-cal-save");
      if(save) save.disabled = true;
      return;
    }
    const today = new Date();
    const fakeView = {
      calendar, current: {
        banner: `${calendar.title || "校历预览"} · 数据待保存`,
      },
    };
    box.innerHTML = `<div class="if-cal-top"><b>预览</b>
      <span class="hint">确认学期与周次无误后保存</span></div>
      ${calendarBodyHtml(fakeView, true)}`;
    const save = mask.querySelector("#if-cal-save");
    if(save) save.disabled = false;
  }

  function parseCalendarJson(text){
    let raw;
    try{
      raw = JSON.parse(text);
    }catch(err){
      throw new Error("JSON 解析失败：" + err.message);
    }
    if(raw && raw.calendar && !raw.semesters) raw = raw.calendar;
    if(!raw || typeof raw !== "object") throw new Error("JSON 顶层必须是对象。");
    const semesters = Array.isArray(raw.semesters) ? raw.semesters : [];
    if(!semesters.length) throw new Error("semesters 至少需要一个学期。");
    const cleaned = semesters.map((item, index)=>{
      if(!item || typeof item !== "object") return null;
      const start = String(item.start_date || "").trim();
      if(!/^\d{4}-\d{2}-\d{2}$/.test(start)){
        throw new Error(`第 ${index + 1} 个学期缺少合法的 start_date。`);
      }
      const weeks = Math.max(1, Math.min(30,
        Number(item.teaching_weeks || 16) || 16));
      return {
        id: String(item.id || `semester-${index + 1}`),
        name: String(item.name || `第${index + 1}学期`),
        start_date: start,
        teaching_weeks: weeks,
        closures: Array.isArray(item.closures) ? item.closures : [],
        makeups: Array.isArray(item.makeups) ? item.makeups : [],
        exam_weeks: item.exam_weeks || null,
        vacation: item.vacation || null,
      };
    }).filter(Boolean);
    return {
      academic_year: String(raw.academic_year || ""),
      title: String(raw.title || (raw.academic_year
        ? raw.academic_year + " 学年校历" : "学年校历")),
      semesters: cleaned,
    };
  }

  function bindCalendarImport(mask){
    const back = mask.querySelector("#if-cal-back");
    if(back) back.onclick = ()=>{
      STATE.calendarMode = "view";
      STATE.importImage = "";
      STATE.importCalendar = null;
      modalTitle(mask, "校历 / 周期视图");
      mask.querySelector(".if-modal-body").innerHTML =
        calendarBodyHtml(STATE.calendar || {});
      const open = mask.querySelector("#if-cal-import-open");
      if(open) open.onclick = ()=>renderCalendarImport(mask);
    };
    const drop = mask.querySelector("#if-cal-drop");
    const file = mask.querySelector("#if-cal-file");
    const img = mask.querySelector("#if-cal-img");
    const setImage = dataUrl =>{
      STATE.importImage = dataUrl || "";
      if(img){
        img.src = STATE.importImage;
        img.style.display = STATE.importImage ? "block" : "none";
      }
    };
    drop.onclick = ()=>file.click();
    file.onchange = ()=>{
      const picked = file.files && file.files[0];
      if(!picked) return;
      const reader = new FileReader();
      reader.onload = ()=>setImage(String(reader.result || ""));
      reader.readAsDataURL(picked);
    };
    mask._setImage = setImage;

    const copy = mask.querySelector("#if-cal-copy-prompt");
    copy.onclick = async ()=>{
      try{
        await navigator.clipboard.writeText(CALENDAR_PROMPT);
        F.toast("已复制校历识别提示词");
      }catch(err){
        const ta = document.createElement("textarea");
        ta.value = CALENDAR_PROMPT;
        document.body.appendChild(ta);
        ta.select();
        try{ document.execCommand("copy"); F.toast("已复制校历识别提示词"); }
        catch(e){ F.toast("复制失败，请手动选中提示词"); }
        ta.remove();
      }
    };

    const status = mask.querySelector("#if-cal-parse-status");
    mask.querySelector("#if-cal-parse").onclick = async ()=>{
      const dataUrl = STATE.importImage;
      if(!dataUrl){ F.toast("请先选择或粘贴校历照片"); return; }
      status.textContent = "解析中…";
      try{
        const data = await F.api("/api/info_feed/academic-calendar/parse-image",
          {method: "POST", body: JSON.stringify({
            image_base64: dataUrl,
            mime_type: (dataUrl.match(/^data:([^;]+)/) || [])[1] || "image/png",
          })});
        const calendar = data.calendar || data;
        const text = JSON.stringify(calendar, null, 2);
        mask.querySelector("#if-cal-json").value = text;
        applyJsonPreview(mask, text);
        status.textContent = "已解析，请核对预览。";
      }catch(err){
        status.textContent = err.message;
        F.toast(err.message);
      }
    };

    const applyJsonPreview = (target, text)=>{
      const importStatus = target.querySelector("#if-cal-import-status");
      try{
        const calendar = parseCalendarJson(text);
        STATE.importCalendar = calendar;
        setImportPreview(target, calendar);
        if(importStatus) importStatus.textContent = "预览已更新。";
      }catch(err){
        STATE.importCalendar = null;
        setImportPreview(target, null);
        if(importStatus) importStatus.textContent = err.message;
      }
    };
    const textarea = mask.querySelector("#if-cal-json");
    textarea.oninput = ()=>{
      clearTimeout(jsonTimer);
      jsonTimer = setTimeout(()=>applyJsonPreview(mask, textarea.value), 360);
    };
    mask.querySelector("#if-cal-parse-json").onclick =
      ()=>applyJsonPreview(mask, textarea.value);
    mask.querySelector("#if-cal-save").onclick = async ()=>{
      const calendar = STATE.importCalendar;
      if(!calendar){ F.toast("请先生成预览"); return; }
      try{
        await F.api("/api/info_feed/academic-calendar", {
          method: "POST",
          body: JSON.stringify({
            calendar, source: "manual", source_priority: 100,
          }),
        });
        F.toast("校历已保存并应用");
        await fetchCalendar(mask);
      }catch(err){
        F.toast(err.message);
      }
    };
  }

  document.addEventListener("paste", event=>{
    if(STATE.calendarMode !== "import") return;
    const mask = document.getElementById("if-modal-mask");
    if(!mask || typeof mask._setImage !== "function") return;
    const items = (event.clipboardData && event.clipboardData.items) || [];
    for(const item of items){
      if(item.type && item.type.indexOf("image/") === 0){
        const file = item.getAsFile();
        if(!file) continue;
        const reader = new FileReader();
        reader.onload = ()=>mask._setImage(String(reader.result || ""));
        reader.readAsDataURL(file);
        event.preventDefault();
        F.toast("已粘贴校历图片");
        return;
      }
    }
  });

  /* -------------------------------------------------- 快捷入口 ---- */
  function renderQuick(panel){
    const box = panel.querySelector("#if-quick");
    const links = (DATA && DATA.quick_links) || [];
    box.innerHTML = links.map(link=>{
      if(link.type === "calendar_widget"){
        return `<button type="button" class="btn small" data-quick="${esc(link.id)}">
          📅 ${esc(link.label)}</button>`;
      }
      if(link.type === "widget"){
        return `<button type="button" class="btn small" data-widget="${esc(link.widget_id)}">
          ▦ ${esc(link.label)}</button>`;
      }
      return `<a class="btn small" href="${esc(link.url)}" target="_blank"
        rel="noreferrer">${esc(link.label)}</a>`;
    }).join("") + `<button type="button" class="btn small" id="if-delivery-open">
      📮 投递记录</button>`;
    box.querySelectorAll("[data-quick]").forEach(btn=>{
      btn.onclick = openAcademicCalendar;
    });
    box.querySelectorAll("[data-widget]").forEach(btn=>{
      btn.onclick = ()=>openWidget(btn.dataset.widget);
    });
    const deliveryBtn = box.querySelector("#if-delivery-open");
    if(deliveryBtn) deliveryBtn.onclick = openDeliveryQueue;
  }

  function renderCounts(panel){
    const box = panel.querySelector("#if-counts");
    const counts = (DATA && DATA.counts) || {};
    box.innerHTML = [
      badge("blue", `共 ${counts.visible || 0} 条`),
      `<button type="button" class="if-subs-badge" id="if-subs-badge"
        title="点击管理订阅">信源已订阅 ${counts.subscribed_sources || 0}/${counts.sources || 0}</button>`,
      badge("amber", `未读 ${counts.unread || 0} 条`),
      badge("slate", `今天 ${counts.today || 0} 条`),
      `<span class="hint">${(DATA && DATA.unread_only) ? "仅未读" : "含已阅"}</span>`,
      `<span class="spacer"></span>`,
      `<button type="button" class="btn ghost small" id="if-read-all"
        title="已阅状态保存在 state/feed_read.json"
        ${(counts.unread || 0) > 0 ? "" : "disabled"}>一键全部已读</button>`,
    ].join("");
    const badgeBtn = box.querySelector("#if-subs-badge");
    if(badgeBtn) badgeBtn.onclick = ()=>openSubscriptions(PANEL || panel);
    const readAll = box.querySelector("#if-read-all");
    if(readAll) readAll.onclick = ()=>markAllRead(readAll);
  }

  function channelMeta(item){
    const channels = Array.isArray(item && item.channels) ? item.channels : [];
    const hasCourse = channels.indexOf("course_site") >= 0;
    const hasMail = channels.indexOf("email") >= 0;
    if(hasCourse && hasMail){
      return {tone: CHANNEL_TONES.merged,
        label: (item && item.channel_label) || "教学网 · 邮件同步"};
    }
    if(hasCourse){
      return {tone: CHANNEL_TONES.course_site,
        label: (item && item.channel_label) || "教学网"};
    }
    if(hasMail){
      return {tone: CHANNEL_TONES.email,
        label: (item && item.channel_label) || "邮箱"};
    }
    return null;
  }

  function itemCard(item){
    const tone = CATEGORY_TONES[item.category] || "slate";
    const ch = channelMeta(item);
    const kind = kindMeta(item);
    const meta = [];
    if(item.course) meta.push(`📚 ${esc(item.course)}`);
    if(item.published_at) meta.push(`🕘 ${esc(F.fmtWhen(item.published_at))}`);
    if(item.event_time || item.event_end){
      meta.push(`🕒 ${esc(fmtEventWindow(item))}`);
    }
    if(item.location) meta.push(`📍 ${esc(item.location)}`);
    if(item.deadline){
      meta.push(`<span class="if-deadline">截止 ${esc(F.fmtWhen(item.deadline))}</span>`);
    }
    if(item.time_precision){
      meta.push(`<span class="if-precision">时间精度：${esc(precisionLabel(item.time_precision))}</span>`);
    }
    const emailNote = item.email_summary && item.email_summary !== item.summary
      ? `<div class="if-email-note"><b>邮件摘要</b>${esc(item.email_summary)}</div>`
      : ((item.email_body && Array.isArray(item.channels) && item.channels.indexOf("email") >= 0)
        ? `<div class="if-email-note"><b>邮件原文</b>${esc(String(item.email_body).slice(0, 220))}</div>`
        : "");
    return `<article class="if-card ${item.read ? "read" : ""}" data-item-id="${esc(item.id)}">
      <div class="if-card-top">
        ${ch ? badge(ch.tone, ch.label) : ""}
        ${kind ? badge(kind.tone, kind.label) : ""}
        ${badge(tone, item.category)}
        ${item.requires_signup ? badge("red", "要报名") : ""}
        ${item.tier === "action" ? badge("red", "强行动") : ""}
        ${item.added ? badge("amber", item.added_auto ? "已自动转 DDL" : "已关联 DDL") : ""}
        ${item.read ? badge("slate", "已阅") : badge("blue", "未读")}
        <span class="if-source">${esc(item.source_name)}</span>
        <span class="if-group-name">${esc(item.group_name)}</span>
      </div>
      <div class="if-title">${esc(item.title)}</div>
      ${meta.length ? `<div class="if-meta">${meta.join('<span class="if-sep">·</span>')}</div>` : ""}
      ${item.summary ? `<div class="if-summary">${esc(item.summary)}</div>` : ""}
      ${emailNote}
      <div class="if-actions">
        <button type="button" class="btn small ${item.added ? "" : "primary"}"
          data-add="${esc(item.id)}" ${item.added ? "disabled" : ""}>
          ${item.added ? "已转 DDL" : "一键转为 DDL"}</button>
        ${(()=>{ const calDate = feedItemCalendarDate(item); return calDate ? `<button type="button" class="btn ghost small" data-feed-calendar="${esc(calDate)}">在日历中查看</button>` : ""; })()}
        <button type="button" class="btn ghost small"
          data-read-toggle="${esc(item.id)}" data-read-state="${item.read ? "1" : "0"}">
          ${item.read ? "标为未读" : "标为已读"}</button>
        ${item.source_id ? `<button type="button"
          class="btn ghost small if-sub-btn ${item.subscribed ? "active" : ""}"
          data-sub-toggle="${esc(item.source_id)}"
          data-sub-state="${item.subscribed ? "1" : "0"}"
          data-sub-name="${esc(item.source_name || item.source_id)}">
          ${item.subscribed ? `已订阅 ${esc(item.source_name || item.source_id)}` : `+ 订阅 ${esc(item.source_name || item.source_id)}`}</button>` : ""}
        ${item.url ? `<a class="btn ghost small" href="${esc(item.url)}"
          target="_blank" rel="noreferrer">打开原链接</a>` : ""}
        ${item.added && item.added_at
          ? `<span class="hint">已加于 ${esc(F.fmtWhen(item.added_at))}</span>` : ""}
        ${item.read && item.read_at
          ? `<span class="hint">已阅于 ${esc(F.fmtWhen(item.read_at))}</span>` : ""}
      </div>
    </article>`;
  }

  function renderTimeline(panel){
    const box = panel.querySelector("#if-timeline");
    const items = (DATA && DATA.items) || [];
    if(!items.length){
      const unreadOnly = !!(DATA && DATA.unread_only);
      box.innerHTML = `<div class="card"><div class="empty">
        暂无匹配资讯；请调整关键词，${unreadOnly ? "或切换到「全部」查看已阅条目，" : ""}
        或点右上角「+ 添加订阅」选择更多信源。</div></div>`;
      return;
    }
    const order = [];
    const groups = new Map();
    items.forEach(item=>{
      const key = item.date || "";
      if(!groups.has(key)){
        groups.set(key, []);
        order.push(key);
      }
      groups.get(key).push(item);
    });
    box.innerHTML = order.map(date=>`<section class="if-group">
      <div class="if-group-hd"><b>${esc(feedDateLabel(date))}</b>
        <span class="hint">${groups.get(date).length} 条</span>
        <span class="if-line"></span></div>
      <div class="if-cards">${groups.get(date).map(itemCard).join("")}</div>
    </section>`).join("");
    box.querySelectorAll("[data-add]").forEach(btn=>{
      btn.onclick = ()=>addTodo(btn);
    });
    box.querySelectorAll("[data-read-toggle]").forEach(btn=>{
      btn.onclick = ()=>toggleRead(btn);
    });
    box.querySelectorAll("[data-sub-toggle]").forEach(btn=>{
      btn.onclick = ()=>toggleCardSubscription(btn);
    });
    box.querySelectorAll("[data-feed-calendar]").forEach(btn=>{
      btn.onclick = ()=>{
        const date = String(btn.dataset.feedCalendar || "").trim();
        if(typeof F.openCalendarWeek === "function"){
          F.openCalendarWeek(date ? {date} : {});
        }else if(typeof F.switchTab === "function"){
          F.switchTab("affairs");
        }
      };
    });
  }

  async function toggleCardSubscription(btn){
    const sourceId = String(btn.dataset.subToggle || "").trim();
    if(!sourceId) return;
    const sourceName = btn.dataset.subName || sourceId;
    const nextSub = btn.dataset.subState !== "1";
    const root = PANEL || document;
    const sameBtns = Array.from(root.querySelectorAll("[data-sub-toggle]"))
      .filter(el=>el.dataset.subToggle === sourceId);
    sameBtns.forEach(el=>{ el.disabled = true; });
    try{
      const toggles = {};
      toggles[sourceId] = nextSub;
      const data = await F.api("/api/info_feed/subscriptions", {
        method: "POST", body: JSON.stringify({toggles}),
      });
      if(DATA){
        DATA.groups = data.groups || DATA.groups;
        DATA.counts = data.counts || DATA.counts;
        (DATA.items || []).forEach(row=>{
          if(row && row.source_id === sourceId) row.subscribed = nextSub;
        });
      }
      F.toast(nextSub ? `已订阅「${sourceName}」` : `已退订「${sourceName}」`);
      if(STATE.filter === "subscribed" && !nextSub){
        await load(PANEL);
      }else{
        renderCounts(PANEL);
        paintModeFilter(PANEL);
        sameBtns.forEach(el=>{
          const name = el.dataset.subName || sourceId;
          el.dataset.subState = nextSub ? "1" : "0";
          el.classList.toggle("active", nextSub);
          el.textContent = nextSub ? `已订阅 ${name}` : `+ 订阅 ${name}`;
          el.disabled = false;
        });
      }
    }catch(err){
      sameBtns.forEach(el=>{ el.disabled = false; });
      F.toast(err.message);
    }
  }

  async function addTodo(btn){
    const itemId = btn.dataset.add;
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = "转换中…";
    try{
      const data = await F.api("/api/info_feed/add-ddl", {
        method: "POST", body: JSON.stringify({item_id: itemId}),
      });
      const item = ((DATA && DATA.items) || []).find(row=>row.id === itemId);
      if(item){
        item.added = true;
        item.added_ddl_id = data.ddl_id;
        item.added_at = new Date().toISOString();
      }
      btn.textContent = "已转 DDL";
      if(data.course_archived){
        F.toast("已转 DDL（所属课程已归档，默认在待办中隐藏）");
      }else{
        F.toast(data.already ? "该条目已关联 DDL" : "已转为 DDL 并写入近期紧急 DDL");
      }
    }catch(err){
      btn.disabled = false;
      btn.textContent = old;
      F.toast(err.message);
    }
  }

  async function toggleRead(btn){
    const itemId = btn.dataset.readToggle;
    const nextRead = btn.dataset.readState !== "1";
    btn.disabled = true;
    try{
      const result = await F.api("/api/info_feed/read", {
        method: "POST",
        body: JSON.stringify({item_id: itemId, read: nextRead}),
      });
      if(result && result.queued){
        F.toast("已离线暂存，联网后自动回放");
        btn.disabled = false;
        return;
      }
      F.toast(nextRead ? "已标为已读" : "已标为未读");
      await load(PANEL);
    }catch(err){
      btn.disabled = false;
      F.toast(err.message);
    }
  }

  async function markAllRead(btn){
    if(btn) btn.disabled = true;
    try{
      const data = await F.api("/api/info_feed/read-all", {
        method: "POST", body: JSON.stringify({}),
      });
      F.toast(`已全部标为已读（${data.marked || 0} 条）`);
      await load(PANEL);
    }catch(err){
      if(btn) btn.disabled = false;
      F.toast(err.message);
    }
  }

  function paintModeFilter(panel){
    const root = panel || PANEL || document;
    const counts = (DATA && DATA.counts) || {};
    const unread = Math.max(0, Number(counts.unread || 0));
    root.querySelectorAll("#if-mode-filter [data-mode]").forEach(btn=>{
      const mode = btn.dataset.mode || "all";
      const label = MODE_LABELS[mode] || mode;
      btn.classList.toggle("active", mode === STATE.mode);
      // 红色未读角标只跟随「未读」按钮，且严格仅在存在未读时显示；未读为 0 时彻底隐藏。
      const badge = mode === "unread" && unread > 0
        ? ` <span class="if-unread-count">${unread > 99 ? "99+" : unread}</span>`
        : "";
      btn.innerHTML = `${esc(label)}${badge}`;
    });
  }

  /* -------------------------------------------------- 订阅树 ---- */
  function paintTree(mask){
    const box = mask.querySelector("#if-tree");
    const groups = (DATA && DATA.groups) || [];
    const subscribed = [];
    groups.forEach(group=>{
      (group.sources || []).forEach(source=>{
        if(source.subscribed){
          subscribed.push(Object.assign({group_name: group.name}, source));
        }
      });
    });
    const summary = `<section class="if-tree-group">
      <div class="if-tree-hd"><b>当前已订阅（${subscribed.length}）</b>
        <span class="hint">取消勾选立即生效</span></div>
      ${subscribed.length ? subscribed.map(source=>`
        <label class="if-tree-row">
          <input type="checkbox" data-source="${esc(source.id)}"
            value="${esc(source.id)}" checked>
          <span class="if-tree-name">${esc(source.name)}</span>
          ${badge("slate", source.group_name)}
          <span class="hint">近期 ${source.recent_count} 条</span>
        </label>`).join("") : `<div class="if-tree-row">
          <span class="hint">还没有订阅任何信源</span></div>`}
      </section>`;
    box.innerHTML = `<p class="meta">勾选后立即保存到本机
      <code>state/feed_subscriptions.json</code>；「已订阅」视图只展示勾选信源。</p>
      <div class="if-tree">${summary}${groups.map(group=>`
        <section class="if-tree-group">
          <div class="if-tree-hd"><b>${esc(group.name)}</b>
            <span class="hint">已订阅 ${group.subscribed_count}/${group.source_count}</span></div>
          ${group.sources.map(source=>`
            <div class="if-tree-row">
              <label style="display:flex;align-items:center;gap:8px;flex:1;min-width:0">
                <input type="checkbox" data-source="${esc(source.id)}"
                  value="${esc(source.id)}" ${source.subscribed ? "checked" : ""}>
                <span class="if-tree-name">${esc(source.name)}</span>
                ${badge("slate", source.type_label)}
                <span class="hint">近期 ${source.recent_count} 条</span>
              </label>
              ${source.custom ? `<span class="if-custom-actions">
                <button type="button" class="btn ghost small"
                  data-custom-preview="${esc(source.id)}">立即抓取预览</button>
                <button type="button" class="btn ghost small"
                  data-custom-delete="${esc(source.id)}">删除自定义源</button>
              </span>` : ""}
            </div>`).join("")}
        </section>`).join("")}</div>`;
    box.querySelectorAll("[data-custom-preview]").forEach(btn=>{
      btn.onclick = ()=>previewCustomSource(btn, mask);
    });
    box.querySelectorAll("[data-custom-delete]").forEach(btn=>{
      btn.onclick = ()=>deleteCustomSource(btn, mask);
    });
    box.querySelectorAll("[data-source]").forEach(input=>{
      input.onchange = async ()=>{
        const ids = Array.from(new Set(Array.from(
          box.querySelectorAll("[data-source]:checked"))
          .map(el=>el.dataset.source)));
        input.disabled = true;
        try{
          const data = await F.api("/api/info_feed/subscriptions", {
            method: "POST", body: JSON.stringify({source_ids: ids}),
          });
          if(DATA){
            DATA.groups = data.groups || DATA.groups;
            DATA.counts = data.counts || DATA.counts;
          }
          F.toast("订阅已保存");
          if(mask._panel) await load(mask._panel);
          paintTree(mask);
        }catch(err){
          F.toast(err.message);
          input.checked = !input.checked;
        }finally{
          input.disabled = false;
        }
      };
    });
  }

  function customSourceFormHtml(){
    return `<details class="if-custom-source" id="if-custom-source" open>
      <summary>自定义 RSS / 网页源 URL
        <span class="hint" style="font-weight:400">支持 RSS / Atom 订阅源与公开公告页</span></summary>
      <div class="if-custom-form">
        <input id="if-cs-name" class="if-cs-wide" placeholder="名称（必填），如：学院公告">
        <input id="if-cs-url" class="if-cs-wide"
          placeholder="https://example.com/feed.xml 或公告页 URL">
        <select id="if-cs-category" title="分类">
          <option value="自定义订阅">自定义订阅</option>
          <option value="教务">教务</option>
          <option value="学术">学术</option>
          <option value="就业">就业</option>
          <option value="活动">活动</option>
          <option value="通知">通知</option>
        </select>
        <select id="if-cs-type" title="源类型">
          <option value="">自动识别类型</option>
          <option value="rss">RSS / Atom</option>
          <option value="web">网页公告</option>
        </select>
        <label class="if-cs-interval">抓取间隔
          <input type="number" id="if-cs-interval" value="60" min="1" max="1440"> 分钟</label>
        <button type="button" class="btn primary small" id="if-cs-add">保存并订阅</button>
        <div class="if-cs-msg" id="if-cs-msg"></div>
      </div>
    </details>`;
  }

  async function saveCustomSource(mask){
    const name = String((mask.querySelector("#if-cs-name") || {}).value || "").trim();
    const url = String((mask.querySelector("#if-cs-url") || {}).value || "").trim();
    const category = String((mask.querySelector("#if-cs-category") || {}).value || "自定义订阅");
    const type = String((mask.querySelector("#if-cs-type") || {}).value || "");
    const interval = Number((mask.querySelector("#if-cs-interval") || {}).value || 60);
    const msg = mask.querySelector("#if-cs-msg");
    if(msg) msg.textContent = "";
    if(!name){
      if(msg) msg.textContent = "请填写订阅源名称";
      return;
    }
    if(!/^https?:\/\//i.test(url)){
      if(msg) msg.textContent = "请填写合法的 http(s) URL";
      return;
    }
    const btn = mask.querySelector("#if-cs-add");
    if(btn){ btn.disabled = true; btn.textContent = "保存中…"; }
    try{
      const data = await F.api("/api/info_feed/custom-source", {
        method: "POST",
        body: JSON.stringify({name, url, category, type,
          fetch_interval_min: interval}),
      });
      if(DATA){
        DATA.groups = data.groups || DATA.groups;
        DATA.counts = data.counts || DATA.counts;
      }
      F.toast(data.message || "已保存自定义订阅源");
      if(mask._panel) await load(mask._panel);
      paintTree(mask);
      const nameInput = mask.querySelector("#if-cs-name");
      const urlInput = mask.querySelector("#if-cs-url");
      if(nameInput) nameInput.value = "";
      if(urlInput) urlInput.value = "";
    }catch(err){
      if(msg) msg.textContent = err.message;
      F.toast(err.message);
    }finally{
      if(btn){ btn.disabled = false; btn.textContent = "保存并订阅"; }
    }
  }

  async function previewCustomSource(btn, mask){
    const sourceId = btn.dataset.customPreview;
    if(btn){ btn.disabled = true; btn.textContent = "抓取中…"; }
    try{
      const data = await F.api("/api/info_feed/custom-source/preview", {
        method: "POST", body: JSON.stringify({source_id: sourceId}),
      });
      const msg = data.message || (data.ok ? "抓取完成" : "抓取失败");
      F.toast(msg);
      if(mask){
        const box = mask.querySelector("#if-cs-msg");
        if(box) box.textContent = msg;
      }
      if(data.ok && mask && mask._panel) await load(mask._panel);
    }catch(err){
      F.toast(err.message);
      if(mask){
        const box = mask.querySelector("#if-cs-msg");
        if(box) box.textContent = err.message;
      }
    }finally{
      if(btn){ btn.disabled = false; btn.textContent = "立即抓取预览"; }
    }
  }

  async function deleteCustomSource(btn, mask){
    const sourceId = btn.dataset.customDelete;
    if(!window.confirm("删除这个自定义订阅源？已抓取的相关条目也会一并移除。")) return;
    if(btn){ btn.disabled = true; btn.textContent = "删除中…"; }
    try{
      const data = await F.api("/api/info_feed/custom-source/delete", {
        method: "POST", body: JSON.stringify({source_id: sourceId}),
      });
      if(DATA){
        DATA.groups = data.groups || DATA.groups;
        DATA.counts = data.counts || DATA.counts;
      }
      F.toast(data.message || "已删除自定义订阅源");
      if(mask && mask._panel) await load(mask._panel);
      if(mask) paintTree(mask);
    }catch(err){
      F.toast(err.message);
      if(btn){ btn.disabled = false; btn.textContent = "删除自定义源"; }
    }
  }

  function openSubscriptions(panel){
    const mask = openModal("添加订阅",
      `${customSourceFormHtml()}<div id="if-tree">
      <div class="empty">加载中…</div></div>`);
    mask._panel = panel;
    paintTree(mask);
    const addBtn = mask.querySelector("#if-cs-add");
    if(addBtn) addBtn.onclick = ()=>saveCustomSource(mask);
  }

  /* -------------------------------------------------- 投递记录 ---- */
  function deliveryCard(record){
    const tone = record.status === "sent" ? "green"
      : (record.status === "dropped" ? "red" : "amber");
    const label = record.status === "sent" ? "已发"
      : (record.status === "dropped" ? "丢弃" : "待发");
    return `<article class="if-dq-card ${esc(record.status)}">
      <div class="if-dq-hd">
        ${badge(tone, label)}
        <b>${esc(record.title)}</b>
        <span class="hint">${esc(record.source || "外部 Bot")}
          · ${esc(F.fmtWhen(record.timestamp))}</span>
      </div>
      ${record.detail ? `<div class="if-dq-detail">${esc(record.detail)}</div>` : ""}
    </article>`;
  }

  function deliveryBody(data){
    const summary = data.summary || {};
    const active = STATE.deliveryStatus || "";
    const pills = [
      ["", "总记录", summary.total || 0],
      ["pending", "待发", summary.pending || 0],
      ["sent", "已发", summary.sent || 0],
      ["dropped", "丢弃", summary.dropped || 0],
    ].map(([status, label, count])=>`<button type="button"
      class="if-dq-pill ${status === active ? "active" : ""}"
      data-dq-status="${status}">${label} ${count}</button>`).join("");
    const records = (data.records || []).filter(record=>
      !active || record.status === active);
    const list = records.length
      ? `<div class="if-dq-list">${records.map(deliveryCard).join("")}</div>`
      : `<div class="empty">没有匹配的投递记录。</div>`;
    return `<div class="if-dq-top">
        <span class="hint">数据来自 <code>state/delivery_queue.json</code>（只读）；
          丢弃记录会高亮原因</span>
        <span class="spacer"></span>
        <span class="hint">更新于 ${esc(F.fmtWhen(data.updated_at))}</span>
        <button type="button" class="btn ghost small" id="if-dq-refresh">刷新</button>
      </div>
      <div class="if-dq-pills">${pills}</div>
      ${list}`;
  }

  async function openDeliveryQueue(){
    STATE.deliveryStatus = "";
    const mask = openModal("投递记录",
      `<div class="empty">加载中…</div>`, {wide: true});
    const paint = async ()=>{
      try{
        const data = await F.api("/api/info_feed/delivery-queue");
        mask.querySelector(".if-modal-body").innerHTML = deliveryBody(data);
        mask.querySelectorAll("[data-dq-status]").forEach(btn=>{
          btn.onclick = ()=>{
            STATE.deliveryStatus = btn.dataset.dqStatus;
            paint();
          };
        });
        const refresh = mask.querySelector("#if-dq-refresh");
        if(refresh) refresh.onclick = paint;
      }catch(err){
        mask.querySelector(".if-modal-body").innerHTML =
          `<div class="empty">${esc(err.message)}</div>`;
      }
    };
    await paint();
  }

  /* -------------------------------------------------- 快捷子视图 ---- */
  function widgetBarHtml(widget){
    const updated = widget.updated_at ? `更新于 ${esc(F.fmtWhen(widget.updated_at))}` : "";
    return `<div class="if-widget-bar">
      <button type="button" class="btn ghost small" id="if-widget-back">‹ 返回资讯</button>
      <b>${esc(widget.title)}</b>
      <span class="hint">${updated}${widget.source_label ? " · " + esc(widget.source_label) : ""}</span>
      <span class="spacer"></span>
      <button type="button" class="btn small" id="if-widget-refresh">刷新</button>
    </div>`;
  }

  function roomMatchesFilter(room, day, periods, currentPeriod, mode){
    const daySlots = (room.slots || {})[day] || {};
    if(mode === "rest"){
      let seen = false;
      for(const period of periods){
        if(Number(period.index) < currentPeriod) continue;
        seen = true;
        if(daySlots[String(period.index)] !== "free") return false;
      }
      return seen;
    }
    return daySlots[String(currentPeriod)] === "free";
  }

  function slotGridHtml(widget){
    const payload = widget.payload || {};
    const days = payload.days || [];
    const periods = payload.periods || [];
    const rooms = payload.rooms || [];
    const areas = payload.areas || [];
    const current = payload.current || {};
    const filterCfg = payload.filter || {};
    const filterMode = filterCfg.mode === "rest" ? "rest" : "now";
    const filterLabel = filterCfg.label || (filterMode === "rest"
      ? "当前可用" : "现在空的");
    const ui = STATE.widgetUi;
    if(!ui.area && areas.length) ui.area = areas[0].id;
    if(!ui.day && days.length){
      const available = days.find(item=>item.available !== false);
      ui.day = (available || days[0]).date;
    }
    const dayButtons = days.map(day=>{
      const active = day.date === ui.day ? " active" : "";
      const disabled = day.available === false ? " disabled" : "";
      return `<button type="button" class="if-w-day${active}" data-w-day="${esc(day.date)}"
        ${disabled}><b>${esc(day.label)}</b><span>${esc(day.weekday || "")}</span></button>`;
    }).join("");
    const areaOptions = areas.map(area=>`<option value="${esc(area.id)}"
      ${area.id === ui.area ? "selected" : ""}>${esc(area.label)}</option>`).join("");
    const currentPeriod = Number(current.period || 0);
    const isCurrentDay = ui.day === current.date;
    const head = periods.map(period=>{
      const now = isCurrentDay && Number(period.index) === currentPeriod;
      return `<th class="${now ? "now" : ""}" title="${esc(period.time || "")}">
        ${esc(period.label)}</th>`;
    }).join("");
    const dayInfo = days.find(day=>day.date === ui.day) || {};
    const dayRooms = rooms.filter(room=>!ui.area || room.area === ui.area);
    let filtered = dayRooms;
    if(ui.filterOn && isCurrentDay && currentPeriod){
      filtered = filtered.filter(room=>roomMatchesFilter(
        room, ui.day, periods, currentPeriod, filterMode));
    }
    const rows = filtered.map(room=>{
      const daySlots = (room.slots || {})[ui.day] || {};
      const cells = periods.map(period=>{
        const state = daySlots[String(period.index)];
        const cls = state === "free" ? "free" : (state === "busy" ? "busy" : "unknown");
        return `<td><span class="if-w-cell ${cls}" title="第 ${period.index} 节"></span></td>`;
      }).join("");
      return `<tr><td class="room">${esc(room.name)}</td>
        <td class="seats">${room.seats || "—"}</td>${cells}</tr>`;
    }).join("");
    const note = widget.note ? `<p class="hint">${esc(widget.note)}</p>` : "";
    const emptyHint = dayInfo.available === false
      ? `<div class="empty">该日期暂无数据；上游只提供最近几天的时段。</div>`
      : (filtered.length ? "" : `<div class="empty">当前筛选条件下没有可用场所。</div>`);
    return `<div class="if-widget-panel">
      <div class="if-w-controls">
        <select id="if-w-area">${areaOptions}</select>
        <label class="if-toggle"><input type="checkbox" id="if-w-filter"
          ${ui.filterOn ? "checked" : ""} ${isCurrentDay ? "" : "disabled"}>
          ${esc(filterLabel)}</label>
        <span class="hint">${esc(widget.subtitle || "")}</span>
        <span class="spacer"></span>
        <span class="hint">${isCurrentDay && currentPeriod
          ? `当前第 ${currentPeriod} 节${current.in_session ? "" : "（即将开始）"}` : ""}</span>
      </div>
      ${note}
      <div class="if-w-days">${dayButtons}</div>
      ${dayInfo.available === false ? emptyHint :
        `<div class="if-w-grid-wrap"><table class="if-w-grid">
          <thead><tr><th>教室</th><th>座位</th>${head}</tr></thead>
          <tbody>${rows}</tbody></table></div>
         <div class="if-w-legend">
           <span><i style="background:rgba(76,175,80,.85)"></i>空闲</span>
           <span><i style="background:#e5e7eb"></i>占用</span>
           <span><i style="background:#f8fafc;border:1px dashed #e2e8f0"></i>未知</span>
         </div>${emptyHint}`}
    </div>`;
  }

  function occupancyHtml(widget){
    const payload = widget.payload || {};
    const days = payload.days || [];
    const places = payload.places || [];
    const ui = STATE.widgetUi;
    if(!ui.day && days.length){
      ui.day = payload.default_date
        || (days.find(day=>day.available !== false) || days[0]).date;
    }
    const dayButtons = days.map(day=>{
      const active = day.date === ui.day ? " active" : "";
      const disabled = day.available === false ? " disabled" : "";
      return `<button type="button" class="if-w-day${active}" data-if-day="${esc(day.date)}"
        ${disabled}><b>${esc(day.label)}</b><span>${esc(day.weekday || "")}</span></button>`;
    }).join("");
    const statusOptions = [
      ["", "全部状态"], ["open", "开餐中"], ["closed", "已闭餐"],
      ["planned", "按作息"], ["unknown", "时段未配置"],
    ].map(([value, label])=>`<option value="${value}"
      ${ui.status === value ? "selected" : ""}>${label}</option>`).join("");
    const keyword = ui.q.trim().toLowerCase();
    const filtered = places.filter(place=>{
      if(ui.status && place.status !== ui.status) return false;
      if(keyword){
        const hay = [place.name, place.area, place.note, place.open_periods]
          .join(" ").toLowerCase();
        if(hay.indexOf(keyword) < 0) return false;
      }
      return true;
    });
    const cards = filtered.map(place=>{
      const tone = STATUS_TONES[place.status] || STATUS_TONES.unknown;
      const label = place.status_label || tone[1];
      const capacity = Number(place.capacity || 0);
      const count = place.count;
      const ratio = capacity > 0 && count != null
        ? Math.min(100, Math.round((count / capacity) * 100)) : null;
      const bar = ratio == null ? "" : `<div class="if-w-bar ${ratio >= 85 ? "warn" : ""}">
        <span style="width:${ratio}%"></span></div>
        <div class="if-w-count">${count} / ${capacity} 人（${ratio}%）</div>`;
      const updated = place.updated_at
        ? `<span class="hint">${esc(F.fmtWhen(place.updated_at))}</span>` : "";
      return `<article class="if-w-card ${place.status}">
        <div class="if-w-card-hd"><b>${esc(place.name)}</b>
          ${badge(tone[0], label)}${updated}</div>
        ${place.area ? `<div class="if-w-periods">${esc(place.area)}</div>` : ""}
        ${place.open_periods ? `<div class="if-w-periods">开放时段：${esc(place.open_periods)}</div>` : ""}
        ${place.note ? `<div class="if-w-note">${esc(place.note)}</div>` : ""}
        ${bar}
      </article>`;
    }).join("");
    const dayInfo = days.find(day=>day.date === ui.day) || {};
    const planHint = dayInfo.available === false
      ? `<div class="empty">该日期暂无实时数据；可参考开餐时段。</div>` : "";
    const note = widget.note ? `<p class="hint">${esc(widget.note)}</p>` : "";
    return `<div class="if-widget-panel">
      <div class="if-w-controls">
        <select id="if-w-status">${statusOptions}</select>
        <input type="search" id="if-w-search" placeholder="搜索场所 / 备注"
          value="${esc(ui.q)}">
        <span class="hint">${esc(widget.subtitle || "")}</span>
      </div>
      ${note}
      <div class="if-w-days">${dayButtons}</div>
      ${planHint}
      <div class="if-w-cards">${cards || `<div class="empty">没有匹配的场所。</div>`}</div>
    </div>`;
  }

  function renderWidgetBody(widget){
    const body = document.getElementById("if-widget-body");
    if(!body) return;
    const viewHtml = widget.view === "slot_grid" ? slotGridHtml(widget)
      : (widget.view === "occupancy_list" ? occupancyHtml(widget)
        : `<div class="empty">未知快捷视图类型。</div>`);
    body.innerHTML = widgetBarHtml(widget) + viewHtml;
    const back = body.querySelector("#if-widget-back");
    if(back) back.onclick = ()=>{
      STATE.view = "feed";
      STATE.widgetId = "";
      STATE.widget = null;
      setFeedVisible(true);
      load(PANEL);
    };
    const refresh = body.querySelector("#if-widget-refresh");
    if(refresh) refresh.onclick = ()=>refreshWidget(refresh);
    const area = body.querySelector("#if-w-area");
    if(area) area.onchange = ()=>{
      STATE.widgetUi.area = area.value;
      renderWidgetBody(widget);
    };
    const status = body.querySelector("#if-w-status");
    if(status) status.onchange = ()=>{
      STATE.widgetUi.status = status.value;
      renderWidgetBody(widget);
    };
    const search = body.querySelector("#if-w-search");
    if(search) search.oninput = ()=>{
      clearTimeout(searchTimer);
      searchTimer = setTimeout(()=>{
        STATE.widgetUi.q = search.value.trim();
        renderWidgetBody(widget);
      }, 220);
    };
    const filterBox = body.querySelector("#if-w-filter");
    if(filterBox) filterBox.onchange = ()=>{
      STATE.widgetUi.filterOn = filterBox.checked;
      renderWidgetBody(widget);
    };
    body.querySelectorAll("[data-w-day]").forEach(btn=>{
      btn.onclick = ()=>{
        if(btn.disabled) return;
        STATE.widgetUi.day = btn.dataset.wDay;
        renderWidgetBody(widget);
      };
    });
    body.querySelectorAll("[data-if-day]").forEach(btn=>{
      btn.onclick = ()=>{
        if(btn.disabled) return;
        STATE.widgetUi.day = btn.dataset.ifDay;
        renderWidgetBody(widget);
      };
    });
  }

  async function loadWidgetView(){
    const box = document.getElementById("if-widget-view");
    if(!box || STATE.view !== "widget") return;
    const widgetId = STATE.widgetId;
    try{
      const data = await F.api(`/api/info_feed/widgets/${encodeURIComponent(widgetId)}`);
      if(STATE.view !== "widget" || STATE.widgetId !== widgetId) return;
      STATE.widget = data.widget;
      box.innerHTML = `<div id="if-widget-body"></div>`;
      if(data.example){
        const note = document.createElement("p");
        note.className = "hint";
        note.textContent = "当前展示的是中性示例数据；接入同步脚本后会自动切换为真实数据。";
        box.querySelector("#if-widget-body").appendChild(note);
      }
      renderWidgetBody(data.widget);
    }catch(err){
      box.innerHTML = `<div class="card"><div class="empty">${esc(err.message)}
        <div><button type="button" class="btn ghost small" id="if-widget-back2">
        ‹ 返回资讯</button></div></div></div>`;
      const back = box.querySelector("#if-widget-back2");
      if(back) back.onclick = ()=>{
        STATE.view = "feed";
        setFeedVisible(true);
        load(PANEL);
      };
    }
  }

  function openWidget(widgetId){
    if(!widgetId) return;
    STATE.view = "widget";
    STATE.widgetId = widgetId;
    STATE.widget = null;
    STATE.widgetUi = Object.assign({}, EMPTY_WIDGET_UI);
    setFeedVisible(false);
    const box = document.getElementById("if-widget-view");
    if(box) box.innerHTML = `<div class="empty">加载中…</div>`;
    loadWidgetView();
  }

  async function refreshWidget(btn){
    const widgetId = STATE.widgetId;
    if(!widgetId) return;
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = "触发中…";
    try{
      const data = await F.api(
        `/api/info_feed/widgets/${encodeURIComponent(widgetId)}/refresh`,
        {method: "POST", body: JSON.stringify({})});
      F.toast(data.message || "已触发刷新");
      if(data.cooldown){
        btn.textContent = old;
        btn.disabled = false;
        return;
      }
      if(data.started || data.running){
        [5000, 15000, 30000, 50000].forEach(delay=>{
          setTimeout(()=>{ if(STATE.view === "widget") loadWidgetView(); }, delay);
        });
        btn.textContent = "刷新中…";
        setTimeout(()=>{ btn.textContent = old; btn.disabled = false; }, 55000);
      }else{
        await loadWidgetView();
        btn.textContent = old;
        btn.disabled = false;
      }
    }catch(err){
      F.toast(err.message);
      btn.textContent = old;
      btn.disabled = false;
    }
  }

  /* -------------------------------------------------- 主流程 ---- */
  async function load(panel){
    const target = panel || PANEL || document.getElementById("if-page-root");
    if(!target) return;
    try{
      const params = new URLSearchParams();
      params.set("filter", "all");
      params.set("q", STATE.q || "");
      if(STATE.mode === "unread"){
        params.set("show_read", "0");
        params.set("unread", "1");
      }else{
        params.set("show_read", "1");
        if(STATE.mode === "course_site" || STATE.mode === "email"){
          params.set("channel", STATE.mode);
        }
      }
      const data = await F.api(`/api/info_feed?${params.toString()}`);
      DATA = data;
      paintModeFilter(target);
      renderQuick(target);
      renderCounts(target);
      renderTimeline(target);
      if(F.setTabBadge){
        F.setTabBadge(PLUGIN_ID, (data.counts || {}).unread || 0);
      }
    }catch(err){
      const box = target.querySelector("#if-timeline");
      if(box) box.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
    }
  }

  function skeleton(panel){
    ensureStyle();
    PANEL = panel;
    panel.innerHTML = `<div class="if-page" id="if-page-root">
      <div id="if-feed-view">
        <div class="card if-toolbar">
          <div class="if-quick" id="if-quick"></div>
          <span class="spacer"></span>
          <div class="seg if-mode-filter" id="if-mode-filter">
            <button type="button" data-mode="all">全部</button>
            <button type="button" data-mode="unread">未读</button>
            <button type="button" data-mode="course_site">教学网</button>
            <button type="button" data-mode="email">邮箱</button>
          </div>
          <input type="search" id="if-search" placeholder="搜索标题 / 课程 / 来源 / 摘要">
          <button type="button" class="btn primary small" id="if-subscribe">+ 添加订阅</button>
        </div>
        <div class="if-counts" id="if-counts"></div>
        <div class="if-timeline" id="if-timeline">
          <div class="empty">加载中…</div></div>
      </div>
      <div id="if-widget-view" hidden></div>
    </div>`;
    const root = panel.querySelector("#if-page-root");
    panel.querySelectorAll("#if-mode-filter [data-mode]").forEach(btn=>{
      btn.onclick = ()=>{
        const mode = btn.dataset.mode || "all";
        STATE.mode = ["all", "unread", "course_site", "email"].indexOf(mode) >= 0
          ? mode : "all";
        load(root);
      };
    });
    panel.querySelector("#if-search").oninput = event=>{
      clearTimeout(searchTimer);
      const value = event.target.value.trim();
      searchTimer = setTimeout(()=>{
        STATE.q = value;
        load(root);
      }, 260);
    };
    panel.querySelector("#if-subscribe").onclick = ()=>openSubscriptions(root);
    setFeedVisible(true);
    load(root);
  }

  function render(panel){
    closeModal();
    STATE = Object.assign(STATE, {
      mode: "all", q: "",
      view: "feed", widgetId: "", widget: null,
      widgetUi: Object.assign({}, EMPTY_WIDGET_UI),
      calendarMode: "view", importImage: "", importCalendar: null,
      deliveryStatus: "",
    });
    skeleton(panel);
  }

  document.addEventListener("keydown", event=>{
    if(event.key === "Escape") closeModal();
  });
  document.addEventListener("folioforge:tab-change", closeModal);
  document.addEventListener("folioforge:info-feed-refresh", event=>{
    const detail = (event && event.detail) || {};
    if(detail.counts && F.setTabBadge){
      F.setTabBadge(PLUGIN_ID, (detail.counts || {}).unread || 0);
    }
    if(STATE.view !== "feed" || !PANEL) return;
    const feed = document.getElementById("if-feed-view");
    if(!feed || feed.hidden) return;
    load(PANEL);
  });

  F.registerTab(PLUGIN_ID, render);
})();
