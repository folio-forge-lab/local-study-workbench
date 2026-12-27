/* Study Pack · 复习：题驱动课程视图（笔试做题检漏 / 抽背先测后看 / 机试 / 独立备考）。 */
(function(){
  const F = window.FolioForge;
  const PAGE_SIZE = 18;
  const RECALL_BATCH = 20;
  const TRACKED_MODES = ["written", "memorization", "coding"];
  const DEFAULT_MODES = [
    {value: "written", label: "笔试主线"},
    {value: "memorization", label: "抽背翻卡"},
    {value: "coding", label: "机试靶向"},
    {value: "independent", label: "独立备考"},
    {value: "none", label: "免考空间"},
  ];
  const SOURCE_FILTERS = [
    {value: "all", label: "全部"},
    {value: "exam", label: "真题优先"},
    {value: "note", label: "笔记与习题课"},
    {value: "external", label: "外部梯度"},
    {value: "wrong", label: "仅错题"},
    {value: "ai", label: "含 AI 补题"},
  ];
  const DRILL_MODES = [
    {value: "gradient", label: "按章梯度"},
    {value: "note", label: "笔记与习题课专练"},
    {value: "mixed", label: "跨章综合"},
    {value: "exam", label: "真题专练"},
    {value: "wrong", label: "薄弱错题本"},
  ];
  let SPRINT = {courses: []};
  let RECALL = {due: [], upcoming: []};
  let MODES = {modes: DEFAULT_MODES, labels: {}, courses: [], independent: []};
  let CODING = {};
  let HINTS_OPEN = {};
  let focusCourse = "";
  let LAST_PANEL = null;
  let queue = {course: "", items: [], total: 0, hasMore: false, loading: false};
  let recallShown = RECALL_BATCH;
  let DRILL = {active: false, slug: "", session: null, buckets: null,
    resumeOffer: false, busy: false, variantBusy: false, solutionBusy: false, meta: {},
    setup: {mode: "gradient", bucket: "", noteBucket: "", screen: 2,
      perTier: 2, count: 6, sources: "all", includeVariants: true}};
  let KP_CACHE = {};
  let SOLUTION_CACHE = {};
  let SOLUTION_FETCHED = {};
  let LIB_OPEN = {};
  let LIB_Q = {};
  let LIB_WEAK = {};
  let MEM_WEAK = {};
  const DRILL_TIER = {screen: "快筛", easy: "易", mid: "中", hard: "难", exam: "真题"};
  const DRILL_BOOK = {"advanced-math-b1": "高数B·基础", "math-analysis-1": "数分·提高"};
  const AI_NOTICE = "AI 生成题（ai_generated）：需核验条件与解答严密性，不得当作真题。";

  const esc = value => F.esc(value);
  const badge = (cls, text) => F.badge(cls, text);
  function mdInline(text){ return F.mdInline ? F.mdInline(text || "") : esc(text); }
  function statusBadge(status, label){
    return badge(F.STATUS_CLS(status), label || F.fmtStatus(status));
  }
  function reasonLabel(reason){
    return ({
      red_due: "到期 · 红", yellow_due: "到期 · 黄",
      new_key_brick: "未复习 · 重点", new_brick: "未复习",
    })[reason] || "";
  }
  function safeId(value){
    return String(value || "").replace(/[^A-Za-z0-9_-]/g, "_");
  }
  function isTracked(mode){ return TRACKED_MODES.includes(mode); }
  function modeLabel(mode){
    const found = (MODES.modes || DEFAULT_MODES).find(item=>item.value === mode);
    return (MODES.labels || {})[mode] || (found && found.label) || mode || "";
  }
  function courseMeta(slug){
    return (MODES.courses || []).find(row=>row.slug === slug) ||
      (SPRINT.courses || []).find(row=>row.slug === slug) || null;
  }
  function modeOf(slug){
    if(!slug) return "";
    const meta = (MODES.courses || []).find(row=>row.slug === slug);
    if(meta && meta.review_mode) return meta.review_mode;
    const course = (SPRINT.courses || []).find(row=>row.slug === slug);
    return course ? (course.review_mode || "written") : "";
  }
  function courseName(slug){
    const meta = courseMeta(slug);
    const card = (MODES.independent || []).find(row=>row.slug === slug);
    return (meta && meta.name) || (card && card.name) || slug;
  }
  function independentCard(slug){
    return (MODES.independent || []).find(row=>row.slug === slug) || null;
  }
  function examCountdownText(row){
    if(!row || row.days_left === null || row.days_left === undefined)
      return "考试日期未设置";
    const days = Number(row.days_left);
    if(days === 0) return "今天考试";
    if(days > 0) return `还有 ${days} 天`;
    return `已过 ${-days} 天`;
  }
  function examDateText(row){
    return (row && row.exam_date) || (row && row.exam && row.exam.date) || "";
  }
  function sourceBadge(problem){
    const source = String((problem && problem.source) || "");
    if(source === "bank")
      return badge("blue", problem.exam_scope === "core" ? "真题" : "题库");
    if(source === "note") return badge("slate", "笔记例题");
    if(source === "exercise") return badge("slate", "习题课");
    if(source === "selftest") return badge("slate", "自测问答");
    if(source === "oj") return badge("amber", "外部·OJ");
    if(source === "ext" || DRILL_BOOK[problem.book_id]){
      const book = DRILL_BOOK[problem.book_id] || "题库";
      return badge("amber", "外部·" + book);
    }
    if(source === "ai_generated") return badge("violet", "AI 补题");
    return badge("slate", source || "题目");
  }
  function fmtClock(sec){
    const value = Number(sec);
    if(!isFinite(value) || value < 0) return "";
    const h = Math.floor(value / 3600), m = Math.floor((value % 3600) / 60),
      s = Math.floor(value % 60);
    const pad = n => String(n).padStart(2, "0");
    return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  }
  function mediaUrl(slug, file, startSec){
    if(!file) return "";
    let url = "/api/file?course=" + encodeURIComponent(slug) +
      "&root=media&path=" + encodeURIComponent(file);
    const sec = Number(startSec);
    if(isFinite(sec) && sec > 0) url += "#t=" + Math.floor(sec);
    return url;
  }

  function markButtonList(course, brickId){
    return `<button class="btn small" data-mark="red" data-course="${esc(course)}"
        data-brick="${esc(brickId)}" style="color:var(--red)">红</button>
      <button class="btn small" data-mark="yellow" data-course="${esc(course)}"
        data-brick="${esc(brickId)}" style="color:var(--amber)">黄</button>
      <button class="btn small" data-mark="green" data-course="${esc(course)}"
        data-brick="${esc(brickId)}" style="color:var(--green)">绿</button>`;
  }

  function bindMarks(root, after){
    root.querySelectorAll("button[data-mark]").forEach(btn=>{
      btn.onclick = async ()=>{
        try{
          await F.action("bricks.review", {course: btn.dataset.course,
            brick_id: btn.dataset.brick, rating: btn.dataset.mark});
          F.toast("已标记：" + btn.dataset.brick);
          if(after) after();
        }catch(err){ F.toast(err.message); }
      };
    });
  }

  function bindCardToggles(root){
    root.querySelectorAll("[data-expand]").forEach(btn=>{
      btn.onclick = ()=>{
        const card = btn.closest(".sprint-card");
        const body = card ? card.querySelector(".sprint-body") : null;
        if(!body) return;
        const open = body.classList.toggle("open");
        btn.textContent = open
          ? (btn.dataset.labelOpen || "收起内容")
          : (btn.dataset.labelClosed || "展开内容");
        if(open) F.renderMath(body);
      };
    });
  }

  function modeSelect(slug, current){
    const options = (MODES.modes && MODES.modes.length)
      ? MODES.modes : DEFAULT_MODES;
    return `<select class="sp-mode-select" data-mode-select="${esc(slug)}"
        title="手工覆盖复习模式" style="max-width:130px">
      ${options.map(item=>`<option value="${esc(item.value)}"
        ${item.value === current ? "selected" : ""}>${esc(item.label)}</option>`).join("")}
    </select>`;
  }

  function bindFocusCommon(root, panel){
    const exit = root.querySelector("#sp-exit-focus");
    if(exit) exit.onclick = ()=>focusOn(panel, "");
    root.querySelectorAll("[data-mode-select]").forEach(sel=>{
      sel.onchange = async ()=>{
        try{
          await F.action("review.mode", {course: sel.dataset.modeSelect,
            review_mode: sel.value});
          F.toast("复习模式已切换");
          focusCourse = "";
          await load(panel);
        }catch(err){
          F.toast(err.message);
          await load(panel);
        }
      };
    });
  }

  function bindTabButtons(root){
    root.querySelectorAll("[data-tab-jump]").forEach(btn=>{
      btn.onclick = ()=>F.switchTab(btn.dataset.tabJump);
    });
  }

  function skeleton(panel){
    panel.innerHTML = `
      <div class="card">
        <div class="card-hd"><h2>今日冲刺</h2><span class="badge blue">优先红 / 黄</span>
          <div class="actions" style="margin-left:auto">
            <button class="btn small" id="sp-sprint-build">生成知识砖</button>
          </div></div>
        <div class="pill-row" id="sp-pills"><span class="hint">课程加载中…</span></div>
        <div id="sp-sprint"><div class="empty">加载中…</div></div>
      </div>
      <div class="card" id="sp-recall-card">
        <div class="card-hd"><h2>复习队列</h2><span class="badge">到期优先</span></div>
        <div id="sp-recall"><div class="empty">加载中…</div></div>
      </div>`;
    panel.querySelector("#sp-sprint-build").onclick = async ()=>{
      const slug = focusCourse ||
        (SPRINT.courses[0] && SPRINT.courses[0].slug) ||
        ((F.spaces() || []).find(space=>isTracked(modeOf(space.slug)))
          || {}).slug;
      if(!slug){ F.toast("请先在「空间与资料」新建空间"); return; }
      try{
        await F.action("bricks.build", {course: slug});
        F.toast("知识砖已生成");
        await load(panel);
      }catch(err){ F.toast(err.message); }
    };
  }

  function totalCounts(){
    const totals = {red: 0, yellow: 0, green: 0, unrated: 0};
    (SPRINT.courses || []).forEach(course=>{
      Object.keys(totals).forEach(key=>{
        totals[key] += Number((course.counts || {})[key] || 0);
      });
    });
    return totals;
  }

  function renderPills(panel){
    const box = panel.querySelector("#sp-pills");
    if(!box) return;
    const rows = [{slug: "", name: "全部课程", kind: "all", counts: totalCounts()}]
      .concat((SPRINT.courses || []).map(course=>({
        slug: course.slug, name: course.name, kind: "tracked",
        mode: course.review_mode || "written", counts: course.counts || {}})))
      .concat((MODES.independent || []).map(card=>({
        slug: card.slug, name: card.name, kind: "independent",
        mode: "independent"})));
    box.innerHTML = rows.map(row=>{
      const active = focusCourse === row.slug;
      if(row.kind === "independent"){
        return `<button class="pill ${active ? "active" : ""}" data-pill="${esc(row.slug)}">
          <span>${esc(row.name)}</span>
          <span class="pill-counts">考前</span>
        </button>`;
      }
      if(row.mode === "coding"){
        return `<button class="pill ${active ? "active" : ""}" data-pill="${esc(row.slug)}">
          <span>${esc(row.name)}</span>
          <span class="pill-counts">机试</span>
        </button>`;
      }
      const red = Number((row.counts || {}).red || 0);
      const yellow = Number((row.counts || {}).yellow || 0);
      return `<button class="pill ${active ? "active" : ""}" data-pill="${esc(row.slug)}">
        <span>${esc(row.name)}</span>
        <span class="pill-counts"><i class="p-red">${red}</i><i class="p-amber">${yellow}</i></span>
      </button>`;
    }).join("");
    box.querySelectorAll("[data-pill]").forEach(btn=>{
      btn.onclick = ()=>{
        const slug = btn.dataset.pill;
        if(slug === focusCourse) return;
        focusOn(panel, slug);
      };
    });
  }

  function focusOn(panel, slug){
    focusCourse = slug || "";
    recallShown = RECALL_BATCH;
    queue = {course: "", items: [], total: 0, hasMore: false, loading: false};
    DRILL.active = false; DRILL.session = null; DRILL.resumeOffer = false;
    renderAll(panel);
    const mode = modeOf(focusCourse);
    if(focusCourse && mode === "written") loadDrillMeta(panel, focusCourse);
    if(focusCourse && mode === "memorization") loadQueue(panel, true);
    if(focusCourse && mode === "coding") loadCodingBoard(panel, focusCourse, true);
  }

  function distbar(counts){
    const countsSafe = counts || {};
    const total = ["red", "yellow", "green", "unrated"]
      .reduce((sum, key)=>sum + Number(countsSafe[key] || 0), 0) || 1;
    const cell = (key, cls) =>
      `<i class="${cls}" style="width:${(Number(countsSafe[key] || 0) / total * 100).toFixed(2)}%"></i>`;
    return `<div class="distbar">${cell("red", "red")}${cell("yellow", "amber")}
      ${cell("green", "green")}${cell("unrated", "gray")}</div>`;
  }

  function renderCourseCards(courses){
    return (courses || []).map(course=>{
      const counts = course.counts || {};
      const total = ["red", "yellow", "green", "unrated"]
        .reduce((sum, key)=>sum + Number(counts[key] || 0), 0);
      const mode = course.review_mode || "written";
      const actionLabel = mode === "coding" ? "进入机试看板"
        : mode === "memorization" ? "开始抽背" : "做题检漏";
      if(mode === "coding"){
        return `<div class="sprint-card course-summary">
          <div class="scc-hd"><b>${esc(course.name)}</b>
            ${badge("blue", "机试靶向")}
            <span class="meta">机试看板为主视角 · 知识砖 ${total} 块保留备查</span>
            <button class="btn small primary" data-focus="${esc(course.slug)}">${actionLabel}</button></div>
          ${course.warning ? `<div class="meta">${esc(course.warning)}</div>` : ""}
        </div>`;
      }
      const modeNote = mode === "memorization"
        ? "先测后看翻卡 · 红黄重练" : "首屏做题检漏 · 知识库按需查阅";
      return `<div class="sprint-card course-summary">
        <div class="scc-hd"><b>${esc(course.name)}</b>
          ${mode === "memorization" ? badge("amber", "抽背翻卡") : badge("slate", "笔试主线")}
          <span class="meta">${total} 块 · 生/红 ${counts.red || 0} / 模糊/黄 ${counts.yellow || 0}
            / 熟/绿 ${counts.green || 0} / 未评 ${counts.unrated || 0} · ${modeNote}</span>
          <button class="btn small primary" data-focus="${esc(course.slug)}">${actionLabel}</button></div>
        ${distbar(counts)}
        ${course.warning ? `<div class="meta">${esc(course.warning)}</div>` : ""}
      </div>`;
    }).join("");
  }

  function renderIndependentCards(cards){
    return (cards || []).map(card=>{
      const independent = card.independent || {};
      const checklist = independent.checklist || [];
      const done = checklist.filter(item=>item && item.done).length;
      return `<div class="sprint-card course-summary">
        <div class="scc-hd"><b>${esc(card.name)}</b> ${badge("blue", "独立备考")}
          <span class="meta">${esc(examDateText(card) || "未设置考试日期")} ·
            ${esc(examCountdownText(card))} · 清单 ${done}/${checklist.length}</span>
          <button class="btn small primary" data-focus="${esc(card.slug)}">查看考前卡片</button></div>
        <div class="meta">不展示知识砖掌握度；合订本与全文检索继续保留。</div>
      </div>`;
    }).join("");
  }

  function renderExemptCards(cards){
    if(!(cards || []).length) return "";
    return `<div class="sec-title" style="margin-top:10px">免考空间（${cards.length}）</div>` +
      cards.map(card=>`<div class="sprint-card course-summary">
        <div class="scc-hd"><b>${esc(card.name)}</b> ${badge("slate", "免考空间")}
          <span class="meta">不计入复习队列与总进度；用右侧下拉切回其他模式即恢复。</span>
          ${modeSelect(card.slug, "none")}</div>
      </div>`).join("");
  }

  /* ---------- 统一题驱动刷题（P1 真题 / P2 笔记习题课 / P3 外部 / P4 AI） ---------- */
  function ensureRecallStyles(){
    if(document.getElementById("sp-drill-style")) return;
    const style = document.createElement("style");
    style.id = "sp-drill-style";
    style.textContent = `
      .sp-drill-progress{height:6px;background:var(--soft);border-radius:3px;margin:6px 0 4px;overflow:hidden}
      .sp-drill-progress i{display:block;height:100%;background:var(--blue);border-radius:3px;transition:width .2s}
      .sp-drill-card{padding:9px 11px;margin:7px 0}
      .sp-drill-focus{padding-top:8px}
      .sp-drill-focus>.card-hd,.sp-drill-focus #sp-pills{display:none}
      .sp-drill-stem{white-space:pre-wrap;word-break:break-word;line-height:1.82;margin:4px 0;font-size:1.04em}
      .sp-drill-stem .katex{font-size:1.06em}
      .sp-drill-stem .katex-display{font-size:1.1em;margin:.45em 0;overflow-x:auto;overflow-y:hidden;padding-bottom:2px}
      .sp-drill-title{font-size:12.5px;color:var(--muted);margin-bottom:2px}
      .sp-brick-pick{display:flex;flex-direction:column;gap:6px;margin:6px 0}
      .sp-brick-opt{display:flex;align-items:flex-start;gap:6px;padding:6px 8px;border:1px solid var(--line);border-radius:8px;background:#fff;cursor:pointer;font-size:13px;line-height:1.5}
      .sp-brick-opt input{margin-top:3px;flex:0 0 auto}
      .sp-brick-opt .meta{display:block;font-weight:400}
      .sp-kp-more{margin-top:4px}
      .sp-kp-more>summary{cursor:pointer;font-size:12px;color:var(--muted,#667)}
      .sp-ai-solution{border:1px dashed var(--violet-line,#e9d5ff);border-radius:10px;padding:8px 10px;margin-top:8px;background:#fff}
      .sp-drill-hint{padding:6px 10px;background:var(--soft);border-radius:8px;margin:6px 0;line-height:1.7}
      .sp-drill-buckets{display:grid;grid-template-columns:repeat(auto-fill,minmax(215px,1fr));gap:8px;margin:8px 0}
      .sp-drill-bucket{text-align:left;border:1px solid var(--line);border-radius:10px;padding:8px 10px;background:#fff;cursor:pointer;font:inherit}
      .sp-drill-bucket.active{border-color:var(--blue);box-shadow:0 0 0 1px var(--blue)}
      .sp-drill-bucket .meta{display:block;margin-top:2px}
      .sp-drill-controls{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin:8px 0}
      .sp-drill-controls label{display:flex;align-items:center;gap:6px;font-size:13px}
      .sp-drill-controls select{min-height:30px;border:1px solid var(--line);border-radius:8px;padding:2px 6px;background:#fff;max-width:100%}
      .sp-drill-hint-actions{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:6px}
      .sp-drill-hint-actions:empty{display:none}
      .sp-drill-actionbar{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center}
      .sp-drill-grade{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
      .sp-drill-nav{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
      .sp-drill-keys{flex:1 1 100%;font-size:11px;line-height:1.35;color:var(--faint,#94a3b8)}
      .sp-drill-brick-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:4px}
      .sp-drill-brick-select{flex:1 1 220px;min-width:0;max-width:100%;min-height:32px;border:1px solid var(--line);border-radius:8px;padding:4px 8px;background:#fff;font:inherit;font-size:13px}
      .sp-drill-brick-row .btn{flex:0 0 auto}
      .sp-kp-close-row{display:flex;justify-content:center;margin-top:10px}
      .sp-drill-stats{display:flex;flex-wrap:wrap;gap:16px;margin:10px 0;font-size:15px}
      .sp-drill-kps{margin:4px 0;line-height:1.6}
      .sp-entry-actions{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}
      .sp-entry-actions .btn{flex:0 1 auto}
      .sp-source-pills{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
      .sp-kp-drawer{border:1px solid var(--line);border-radius:10px;margin:7px 0;background:#fff}
      .sp-kp-drawer>summary{cursor:pointer;padding:7px 10px;font-weight:600;list-style-position:inside}
      .sp-kp-body{padding:0 10px 9px}
      .sp-kp-brick{border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin:8px 0}
      .sp-kp-brick .md{line-height:1.75}
      .sp-kp-video{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:4px 0}
      .sp-ai-notice{padding:6px 10px;border-radius:8px;background:var(--violet-bg,#f3e8ff);border:1px solid var(--violet-line,#e9d5ff);margin:6px 0;line-height:1.6}
      .sp-lib-toolbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:8px 0}
      .sp-lib-toolbar input[type="search"]{flex:1 1 180px;min-width:140px;min-height:32px;border:1px solid var(--line);border-radius:8px;padding:4px 8px}
      .sp-lib-details{border:1px solid var(--line);border-radius:12px;margin-top:10px;background:#fff}
      .sp-lib-details>summary{cursor:pointer;padding:10px 12px;font-weight:600}
      .sp-lib-inner{padding:0 12px 12px}
      .sprint-card .sprint-body.mem-body{display:none;max-height:none}
      .sprint-card .sprint-body.mem-body.open{display:block}
      .sprint-card .sprint-body.mem-body:not(.open)::after{content:none}
      .sp-cov-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:8px;margin:8px 0}
      .sp-cov-cell{border:1px solid var(--line);border-radius:10px;padding:8px;text-align:center}
      .sp-cov-cell b{display:block;font-size:20px}
      .sp-weak-entry{border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin:6px 0}
      .sp-var-textarea{width:100%;min-height:150px;border:1px solid var(--line);border-radius:8px;padding:8px;font:inherit;box-sizing:border-box}
      @media (max-width:640px){
        .sp-drill-buckets{grid-template-columns:1fr 1fr}
        .sp-drill-grade .btn{flex:1 1 auto}
        .sp-drill-nav .btn{flex:1 1 auto}
        .sp-drill-actionbar{gap:6px}
        .sp-drill-keys{font-size:10.5px}
        .sp-drill-brick-select{flex:1 1 100%}
        .sp-entry-actions .btn{flex:1 1 46%}
        .sp-cov-grid{grid-template-columns:repeat(auto-fill,minmax(100px,1fr))}
      }
      @media (max-width:420px){ .sp-drill-buckets{grid-template-columns:1fr} }
    `;
    document.head.appendChild(style);
  }

  function drillMathText(text){
    /* KaTeX auto-render 不跨行匹配 $...$；外部题库题干多为 $\n...\n$，升级为 $$ 块级。 */
    const block = String(text || "").replace(/\$\s*\n([\s\S]*?)\n\s*\$/g,
      (match, inner)=>"$$" + inner + "$$");
    /* 行内公式含 \frac/\lim/\sum/\int 时提升为 \displaystyle，提升分式与极限可读性。 */
    const parts = block.split("$$");
    return parts.map((seg, idx)=>{
      if(idx % 2 === 1) return seg;
      return seg.replace(/\$([^$\n]+)\$/g, (m, inner)=>{
        if(/\\displaystyle/.test(inner)) return m;
        if(/\\(frac|dfrac|lim|sum|int|prod|oint)\b/.test(inner))
          return "$\\displaystyle " + inner + "$";
        return m;
      });
    }).join("$$");
  }

  function drillStemHtml(problem){
    if(problem.stem_md && problem.source !== "ext" && !DRILL_BOOK[problem.book_id])
      return `<div class="md sp-drill-stem">${F.mdToHtml(problem.stem_md)}</div>`;
    return `<div class="sp-drill-stem">${esc(drillMathText(problem.latex || problem.stem_md || "（题干为空）"))}</div>`;
  }

  function splitTitleSpoiler(title){
    const raw = String(title || "").trim();
    if(!raw) return {main: "", spoiler: ""};
    const m = raw.match(/^(.*?)\s*[—–]\s*(.+)$/);
    if(m) return {main: m[1].trim(), spoiler: m[2].trim()};
    return {main: raw, spoiler: ""};
  }

  function drillBrickNo(brick){
    const id = String((brick && brick.brick_id) || "");
    const m = id.match(/#(b\d+)$/i);
    return m ? ("#" + m[1]) : (id ? "#" + id.split("#").pop() : "");
  }

  function drillLectureShort(brick){
    let title = String((brick && brick.lecture_title) || "").trim();
    if(!title){
      const id = String((brick && brick.brick_id) || "").replace(/#b\d+$/i, "");
      const parts = id.split("_");
      title = parts.length > 1 ? parts[parts.length - 1] : id;
    } else {
      title = title.replace(
        /^(?:高等数学(?:A（一）)?(?:习题)?|高数|线性代数(?:（B）)?(?:习题)?)_\d{4}-\d{2}-\d{2}_[^_]*_/,
        "");
      const parts = title.split("_");
      if(parts.length > 1) title = parts[parts.length - 1];
    }
    title = title.replace(/^第\d+(?:[-–]\d+)?节[·\s]*/, "").trim();
    return title.length > 24 ? title.slice(0, 24) + "…" : title;
  }

  function drillBrickSubtitle(brick){
    return [String((brick && brick.date) || ""), drillLectureShort(brick),
      drillBrickNo(brick)].filter(Boolean).join(" · ");
  }

  function drillPlainMath(text){
    const symbolMap = {
      "\\Rightarrow": "⇒", "\\Leftarrow": "⇐", "\\Leftrightarrow": "⇔",
      "\\to": "→", "\\rightarrow": "→", "\\le": "≤", "\\leq": "≤",
      "\\ge": "≥", "\\geq": "≥", "\\ne": "≠", "\\neq": "≠",
      "\\times": "×", "\\cdot": "·", "\\pi": "π", "\\infty": "∞"
    };
    let s = String(text || "");
    for(let i = 0; i < 2; i++){
      s = s.replace(/\\(?:dfrac|frac)\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g, "$1/$2");
    }
    s = s.replace(/\\sqrt\s*\{([^{}]*)\}/g, "√$1");
    s = s.replace(/\\[a-zA-Z]+/g, m => symbolMap[m] !== undefined ? " " + symbolMap[m] + " " : " ");
    return s.replace(/[${}]/g, "").replace(/\s+/g, " ").trim();
  }

  function drillBrickOptionLabel(brick){
    const rawTitle = String((brick && brick.title) || (brick && brick.brick_id) || "").trim();
    const title = drillPlainMath(rawTitle);
    const shortTitle = title.length > 30 ? title.slice(0, 30) + "…" : title;
    const sub = drillBrickSubtitle(brick);
    return sub ? `${shortTitle} — ${sub}` : shortTitle;
  }

  function drillHeadHtml(title, extra){
    return `<div class="sprint-head"><b>${esc(title)}</b> ${extra || ""}
      <button class="btn ghost small" data-drill-back style="margin-left:auto">返回</button></div>`;
  }

  function drillSummaryHtml(summary){
    return `<div class="sp-drill-stats">
      <span style="color:var(--red)">红 ${summary.wrong || 0}</span>
      <span style="color:var(--amber)">黄 ${summary.partial || 0}</span>
      <span style="color:var(--green)">绿 ${summary.correct || 0}</span>
      <span class="meta">跳过 ${summary.skipped || 0}</span></div>`;
  }

  function sourceFilterPills(){
    return `<div class="sp-source-pills">${SOURCE_FILTERS.map(item=>
      `<button class="pill ${DRILL.setup.sources === item.value ? "active" : ""}"
        data-source-filter="${item.value}"><span>${esc(item.label)}</span></button>`).join("")}</div>`;
  }

  function renderDrillSetup(box){
    const buckets = DRILL.buckets;
    const setup = DRILL.setup;
    const totals = buckets.totals || {};
    const modePills = DRILL_MODES.map(item=>
      `<button class="pill ${setup.mode === item.value ? "active" : ""}" data-drill-mode="${item.value}">
        <span>${esc(item.label)}</span></button>`).join("");
    let body = "";
    if(setup.mode === "gradient"){
      body = `<div class="sp-drill-buckets">${(buckets.buckets || []).map(row=>`
        <button class="sp-drill-bucket ${setup.bucket === row.name ? "active" : ""}"
            data-drill-bucket="${esc(row.name)}">
          <b>${esc(row.name)}</b> ${row.thin ? badge("slate", "薄") : ""}
          <span class="meta">${row.total} 题 · 易 ${row.easy} / 中 ${row.mid} / 难 ${row.hard}
            ${row.cross ? ` · 跨专题 ${row.cross}` : ""}
            ${(row.p1 || row.p2) ? ` · 真题 ${row.p1 || 0} / 笔记 ${row.p2 || 0}` : ""}</span>
        </button>`).join("") || `<div class="empty">本课没有可用的专题桶。</div>`}</div>
        <div class="sp-drill-controls">
          <label>快筛题数<select data-drill-screen>${[0, 1, 2, 3].map(n=>
            `<option value="${n}" ${setup.screen === n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
          <label>易/中/难每档<select data-drill-pertier>${[1, 2, 3, 4].map(n=>
            `<option value="${n}" ${setup.perTier === n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        </div>`;
    }else if(setup.mode === "note"){
      const noteBuckets = buckets.note_buckets || [];
      body = `<div class="sp-drill-controls">
          <label>讲次/章节<select data-drill-notebucket>
            <option value="">全部讲次</option>
            ${noteBuckets.map(row=>`<option value="${esc(row.name)}"
              ${setup.noteBucket === row.name ? "selected" : ""}>${esc(row.name)}（${row.total}）</option>`).join("")}
          </select></label>
          <label>题数<select data-drill-count>${[3, 4, 6, 8, 10, 12].map(n=>
            `<option value="${n}" ${setup.count === n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        </div>
        <div class="meta">P2 笔记例题 / 习题课 / 课后自测共 ${totals.p2 || 0} 道（由笔记旁挂索引抽取，含解答与易错点）。</div>
        ${totals.p2 ? "" : `<div class="empty">本课暂无 P2 题目；可先运行笔记题目抽取脚本，或改用真题/外部梯度。</div>`}`;
    }else if(setup.mode === "exam"){
      body = `<div class="sp-drill-controls">
          <label>真题题数<select data-drill-count>${[3, 4, 6, 8, 10, 12].map(n=>
            `<option value="${n}" ${setup.count === n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        </div>
        <div class="meta">P1 题库可用 ${totals.p1 || 0} 道（core 真题 ${totals.bank_core || 0} 道优先；excluded/prereq 已过滤）。限时模考请走「考试」页。</div>
        ${totals.p1 ? "" : `<div class="empty">本课没有可用真题/题库题。</div>`}`;
    }else if(setup.mode === "wrong"){
      body = `<div class="sp-drill-controls">
          <label>复测题数<select data-drill-count>${[3, 4, 6, 8, 10, 12].map(n=>
            `<option value="${n}" ${setup.count === n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
          <label><input type="checkbox" data-drill-variants ${setup.includeVariants ? "checked" : ""}> 含 AI 同构变式</label>
        </div>
        <div class="meta">跨轮薄弱错题本：活跃红/黄错题 ${totals.weak_active || 0} 道（答绿自动销账，变式挂在原题下）。</div>
        ${totals.weak_active ? "" : `<div class="empty">错题本为空；先做一轮题并自评红/黄。</div>`}`;
    }else{
      body = `<div class="sp-drill-controls">
          <label>综合题数<select data-drill-count>${[3, 4, 6, 8, 10, 12].map(n=>
            `<option value="${n}" ${setup.count === n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
          <span class="meta">跨专题外部题 → P1 真题 → P2 笔记/习题课递补；core 真题 ${totals.bank_core || 0} 道。</span>
        </div>`;
    }
    const canStart = setup.mode === "gradient" ? (buckets.buckets || []).length
      : setup.mode === "note" ? totals.p2
      : setup.mode === "exam" ? totals.p1
      : setup.mode === "wrong" ? totals.weak_active : true;
    box.innerHTML = drillHeadHtml(`做题检漏 · ${courseName(DRILL.slug)}`,
        badge("blue", "组卷")) +
      `<div class="sprint-card">
        <div class="pill-row">${modePills}</div>
        <div class="meta">题源筛选（作用于组卷池；「仅错题」请直接使用薄弱错题本模式）：</div>
        ${sourceFilterPills()}
        ${body}
        <div class="meta">4 级题源：P1 真题 ${totals.p1 || 0} · P2 笔记/习题课 ${totals.p2 || 0} ·
          P3 外部 ${ (totals.p3_ext || 0) + (totals.p3_oj || 0) }（外部题库 ${totals.p3_ext || 0} / OJ ${totals.p3_oj || 0}）·
          P4 AI 变式 ${totals.p4_ai || 0}。自评红/黄/绿回写知识砖并记入跨轮错题本。</div>
        <div class="actions" style="margin-top:8px">
          <button class="btn small primary" data-drill-start ${canStart ? "" : "disabled"}>开始刷题</button>
        </div>
      </div>`;
  }

  function renderDrillResume(box){
    const session = DRILL.session;
    const total = session.queue.length;
    box.innerHTML = drillHeadHtml(`做题检漏 · ${courseName(DRILL.slug)}`,
        badge("amber", "有未完成会话")) +
      `<div class="sprint-card">
        <div class="meta">${drillModeLabel(session)} · 进度 ${session.pos}/${total}
          · 创建于 ${esc(String(session.created_at || "").slice(0, 16).replace("T", " "))}</div>
        ${drillSummaryHtml(DRILL.summary || {})}
        <div class="actions" style="margin-top:8px">
          <button class="btn small primary" data-drill-continue>继续本轮</button>
          <button class="btn small" data-drill-new>开始新一轮</button>
        </div>
      </div>`;
  }

  function drillModeLabel(session){
    const mode = session.mode;
    if(mode === "mixed") return "跨章综合";
    if(mode === "redo") return "红黄重练";
    if(mode === "note") return "笔记与习题课专练";
    if(mode === "exam") return "真题专练";
    if(mode === "wrong") return "薄弱错题本";
    return esc(session.bucket || "按章梯度");
  }

  function kpDrawerShell(problem){
    return `<details class="sp-kp-drawer" data-kp-drawer="${esc(problem.problem_id)}" data-drill-section="kp">
      <summary>查看关联知识点 / 讲义依据（Top-3 知识砖完整正文）</summary>
      <div class="sp-kp-body" data-kp-body="${esc(problem.problem_id)}">
        <div class="meta">展开后加载关联知识砖、回放时间戳与讲义定位…</div>
      </div>
    </details>`;
  }

  function kpDrawerHtml(data, slug){
    const lecture = data.lecture || {};
    const bricks = data.bricks || [];
    const comp = data.compendium || {};
    const brickHtml = bricks.map(brick=>{
      const video = brick.video || {};
      const ts = video.timestamp_label || fmtClock(video.start_sec);
      const replay = mediaUrl(slug, video.original_name, video.start_sec);
      return `<div class="sp-kp-brick">
        <div class="sp-ttl">${mdInline(brick.title || brick.brick_id)}
          ${badge("slate", brick.kind || "砖块")}</div>
        <div class="meta">${esc(drillBrickSubtitle(brick))}${ts ? " · 回放 " + esc(ts) : ""}</div>
        ${brick.body_md ? `<div class="md">${F.mdToHtml(brick.body_md)}</div>`
          : `<div class="meta">（该砖暂无正文）</div>`}
        ${brick.corner_cases ? `<div class="meta">易错/边界：${esc(brick.corner_cases)}</div>` : ""}
        <div class="sp-kp-video">
          ${replay ? `<button class="btn small" data-kp-replay="${esc(replay)}">回放定位${ts ? " " + esc(ts) : ""}</button>` : ""}
          ${brick.lecture_stem ? `<button class="btn small ghost" data-kp-lecture="${esc(slug)}|${esc(brick.lecture_stem)}">讲义原文</button>` : ""}
        </div>
      </div>`;
    }).join("");
    const compHtml = comp.lecture_title
      ? `<div class="meta">合订本：第 ${esc(String(comp.lecture_index || "?"))} 讲《${esc(comp.lecture_title)}》${esc(comp.lecture_date || "")}
          · 物理页 ${esc(String(comp.physical_page_start || "?"))}–${esc(String(comp.physical_page_end || "?"))}
          ${(comp.matched_physical_pages || []).length ? " · 命中页 " + esc(comp.matched_physical_pages.join(", ")) : ""}</div>`
      : "";
    const anchorHtml = (lecture.date || lecture.source_file)
      ? `<div class="meta">笔记锚点：${esc(lecture.date || "")} ${esc(lecture.section || "")}
          ${lecture.video_ts ? " · 回放 " + esc(lecture.video_ts) : ""}
          ${lecture.source_file ? " · " + esc(lecture.source_file) : ""}</div>`
      : "";
    const search = data.search || {};
    return `${anchorHtml}${compHtml}
      ${brickHtml || `<div class="empty">未找到关联知识砖；可用看板全局搜索。</div>`}
      ${data.pitfall_md ? `<div class="sec-title">考前暗示与易错点</div><div class="md">${F.mdToHtml(data.pitfall_md)}</div>` : ""}
      <div class="sp-kp-video">
        ${(data.cheatsheet || {}).exists ? `<button class="btn small" data-kp-cheatsheet="${esc(slug)}">精简 CheatSheet</button>` : ""}
        ${lecture.stem ? `<button class="btn small ghost" data-kp-lecture="${esc(slug)}|${esc(lecture.stem)}">本题讲义原文</button>` : ""}
        <button class="btn small ghost" data-kp-search="${esc(search.query || "")}">看板全局搜索</button>
      </div>
      <div class="sp-kp-close-row"><button class="btn small ghost" data-kp-close>收起抽屉</button></div>`;
  }

  async function loadKpDrawer(panel, box, drawer){
    const pid = drawer.dataset.kpDrawer;
    const body = box.querySelector(`[data-kp-body="${CSS.escape(pid)}"]`);
    if(!body) return;
    if(KP_CACHE[pid]){
      body.innerHTML = kpDrawerHtml(KP_CACHE[pid], DRILL.slug);
      F.renderMath(body);
      bindKpDrawerActions(body);
      return;
    }
    body.innerHTML = `<div class="meta">关联知识点加载中…</div>`;
    try{
      const data = await F.api("/api/drill/kp?course=" + encodeURIComponent(DRILL.slug) +
        "&problem_id=" + encodeURIComponent(pid));
      KP_CACHE[pid] = data;
      body.innerHTML = kpDrawerHtml(data, DRILL.slug);
      F.renderMath(body);
      bindKpDrawerActions(body);
    }catch(err){
      body.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
    }
  }

  function bindKpDrawerActions(body){
    body.querySelectorAll("[data-kp-replay]").forEach(btn=>{
      btn.onclick = ()=>window.open(btn.dataset.kpReplay, "_blank", "noopener");
    });
    body.querySelectorAll("[data-kp-lecture]").forEach(btn=>{
      btn.onclick = ()=>F.openLecture(btn.dataset.kpLecture);
    });
    body.querySelectorAll("[data-kp-cheatsheet]").forEach(btn=>{
      btn.onclick = ()=>openCheatsheet(null, btn.dataset.kpCheatsheet);
    });
    body.querySelectorAll("[data-kp-search]").forEach(btn=>{
      btn.onclick = ()=>{
        F.switchTab("board");
        F.toast("在看板搜索框输入：" + (btn.dataset.kpSearch || "考点关键词"));
      };
    });
    body.querySelectorAll("[data-kp-close]").forEach(btn=>{
      btn.onclick = ()=>{
        const drawer = btn.closest("details[data-kp-drawer]");
        if(drawer) drawer.open = false;
      };
    });
  }

  function relevantKps(problem){
    const text = String((problem.title || "") + " " + (problem.stem_md || problem.latex || "")).toLowerCase();
    const seen = new Set();
    const rows = [];
    (problem.kps || []).forEach(kp=>{
      const raw = String((kp && kp.name) || "").trim();
      if(!raw) return;
      const plain = raw.replace(/\$[^$]*\$/g, " ").replace(/[\\{}^_]/g, " ");
      const key = plain.replace(/\s+/g, "").toLowerCase();
      if(!key || seen.has(key)) return;
      seen.add(key);
      let score = 0;
      if(text.includes(raw.toLowerCase())) score += 20;
      const terms = plain.match(/[\u4e00-\u9fff]{2,}|[A-Za-z]{3,}/g) || [];
      terms.forEach(t=>{
        const tl = t.toLowerCase();
        if(tl && text.includes(tl)) score += Math.min(t.length, 6);
      });
      rows.push({name: raw, score: score});
    });
    rows.sort((a, b)=>b.score - a.score);
    const top = rows.filter(r=>r.score > 0).slice(0, 3);
    const chosen = top.length ? top : rows.slice(0, 2);
    const chosenSet = new Set(chosen.map(r=>r.name));
    const rest = rows.filter(r=>!chosenSet.has(r.name)).map(r=>r.name);
    return {chosen: chosen.map(r=>r.name), rest: rest, total: rows.length};
  }

  function renderDrillProblem(box){
    const session = DRILL.session;
    const problem = session.queue[session.pos];
    const state = (session.results || {})[problem.problem_id] || {};
    const total = session.queue.length;
    const pct = Math.round(session.pos / total * 100);
    const tier = DRILL_TIER[problem.tier] || problem.tier;
    const kpInfo = relevantKps(problem);
    const kpHtml = kpInfo.chosen.length
      ? `<div class="meta sp-drill-kps">关联考点：${esc(kpInfo.chosen.join("、"))}${kpInfo.total > kpInfo.chosen.length ? `（共 ${kpInfo.total} 个）` : ""}
          ${kpInfo.rest.length ? `<details class="sp-kp-more"><summary>展开其余 ${kpInfo.rest.length} 个关联考点</summary>
            <div class="meta" style="margin-top:4px">${esc(kpInfo.rest.join("、"))}</div></details>` : ""}</div>`
      : "";
    const hints = problem.hints || [];
    const used = Math.min(Number(state.hints_used || 0), hints.length);
    const hasHints = hints.length > 0;
    const hasAnswer = !!(problem.answer_md && String(problem.answer_md).trim());
    const solKey = DRILL.slug + "|" + problem.problem_id;
    const cachedSol = SOLUTION_CACHE[solKey] || null;
    const showAiSolution = !hasAnswer;
    const titleInfo = splitTitleSpoiler(problem.title);
    const titleRevealed = !!state.revealed || (showAiSolution && !!cachedSol);
    const titleHtml = (titleInfo.main || titleInfo.spoiler)
      ? `<div class="sp-drill-title" data-drill-title>${esc(drillMathText(titleInfo.main))}${titleRevealed && titleInfo.spoiler ? " — " + esc(drillMathText(titleInfo.spoiler)) : ""}</div>`
      : "";
    const hintsHtml = hints.slice(0, used).map((hint, i)=>
      `<div class="sp-drill-hint"><span class="meta">提示 ${i + 1}/${hints.length}</span><br>${esc(drillMathText(hint))}</div>`).join("");
    const answerHtml = (state.revealed && hasAnswer)
      ? `<div class="sec-title" style="margin-top:8px">参考解答</div><div class="md sp-drill-answer">${F.mdToHtml(problem.answer_md)}</div>` : "";
    const pitfallHtml = (state.revealed && problem.pitfall_md)
      ? `<div class="sec-title" style="margin-top:8px">考前暗示与易错点</div><div class="md">${F.mdToHtml(problem.pitfall_md)}</div>` : "";
    const solHtml = (showAiSolution && cachedSol)
      ? `<div class="sp-ai-solution">
          <div class="sp-ai-notice">${badge("violet", "AI 生成参考解答")} ${esc(cachedSol.notice || "AI 生成参考解答，需自行核验。")}
            <span class="meta"> · ${esc(String(cachedSol.generated_at || "").slice(0, 16).replace("T", " "))}${cachedSol.backend ? " · " + esc(cachedSol.backend) : ""}</span></div>
          <div class="md">${F.mdToHtml(cachedSol.solution_md || "")}</div></div>`
      : "";
    const showNextHint = hasHints && used < hints.length;
    const showRevealAnswer = hasAnswer && !state.revealed;
    const showRevealHintChain = !hasAnswer && hasHints && !state.revealed && used < hints.length;
    const hintsTitleHtml = hasHints
      ? `<div class="sec-title">渐进提示 ${used}/${hints.length}</div>
        ${hintsHtml || `<div class="meta">先自己做；卡壳再用下一级提示。</div>`}`
      : "";
    const hintActionsHtml = (showNextHint || showRevealAnswer || showRevealHintChain)
      ? `<div class="sp-drill-hint-actions">
          ${showNextHint ? `<button class="btn small" data-drill-hint>下一级提示</button>` : ""}
          ${showRevealAnswer ? `<button class="btn small primary" data-drill-reveal>显示参考解答</button>` : ""}
          ${showRevealHintChain ? `<button class="btn small" data-drill-reveal>展开全部提示链</button>` : ""}
        </div>` : "";
    const aiSolutionBtnHtml = showAiSolution
      ? `<div class="sp-drill-hint-actions">
          <button class="btn small primary" data-drill-solution="${esc(problem.problem_id)}" ${DRILL.solutionBusy ? "disabled" : ""}>${cachedSol ? "重新生成 AI 参考解答" : "AI 生成本题完整解答"}</button>
          <span class="meta">用户主动触发 · 结果缓存复用 · 不覆盖原题源 · 需自行核验</span>
        </div>` : "";
    const candidates = problem.candidates || [];
    const isAi = problem.source === "ai_generated";
    const brickSelectHtml = `<div class="sp-drill-brick-row">
        <select class="sp-drill-brick-select" data-drill-brick-select aria-label="回写知识砖选择">
          ${candidates.length
            ? candidates.map((brick, i)=>
                `<option value="${esc(brick.brick_id)}" ${i === 0 ? "selected" : ""}>${esc(drillBrickOptionLabel(brick))}</option>`).join("") +
              `<option value="">仅记练习 / 不写砖</option>`
            : `<option value="" selected>仅记练习 / 不写砖</option>`}
        </select>
        ${isAi ? `<span class="meta">AI 补题仅用于复测，不再嵌套生成变式。</span>`
          : `<button class="btn small" data-drill-variant="${esc(problem.problem_id)}"
              ${DRILL.variantBusy ? "disabled" : ""}>AI 同构变式复测</button>`}
      </div>
      <div class="meta">${candidates.length ? "默认选 #1；可改选或选“仅记练习 / 不写砖”" : "未匹配到可靠知识砖 · 仅记练习（不写砖）"}${isAi ? "" : " · 红/黄自动记入跨轮错题本"}</div>`;
    const aiMeta = problem.ai_meta || null;
    const aiHtml = aiMeta
      ? `<div class="sp-ai-notice">${badge("violet", "ai_generated")} ${esc(aiMeta.notice || AI_NOTICE)}
          ${aiMeta.change_summary ? `<br><span class="meta">变式改动：${esc(aiMeta.change_summary)}</span>` : ""}
          ${aiMeta.origin_problem_id ? `<br><span class="meta">原题：${esc(aiMeta.origin_problem_id)} · ${esc(aiMeta.backend || "")}${aiMeta.imported ? " · 手动导入" : ""}</span>` : ""}</div>`
      : "";
    box.innerHTML = drillHeadHtml("做题检漏",
        badge("blue", tier) + sourceBadge(problem) +
        (problem.cross ? badge("slate", "跨专题") : "") +
        `<span class="meta">${session.pos + 1}/${total} · ${drillModeLabel(session)}</span>`) +
      `<div class="sp-drill-progress"><i style="width:${pct}%"></i></div>
      ${aiHtml}
      <div class="sprint-card sp-drill-card" data-drill-section="stem">
        ${kpHtml}
        ${titleHtml}
        ${drillStemHtml(problem)}
        ${problem.url ? `<div class="actions"><a class="btn small ghost" href="${esc(problem.url)}" target="_blank" rel="noreferrer">OJ 原题链接</a></div>` : ""}
      </div>
      <div class="sprint-card sp-drill-card" data-drill-section="hints">
        ${hintsTitleHtml}
        ${answerHtml}
        ${pitfallHtml}
        ${hintActionsHtml}
        ${aiSolutionBtnHtml}
        ${solHtml}
      </div>
      <div class="sprint-card sp-drill-card sp-drill-actionbar" data-drill-section="actions">
        <div class="sp-drill-grade">
          <button class="btn small" data-drill-grade="red" style="color:var(--red)">红 · 不会</button>
          <button class="btn small" data-drill-grade="yellow" style="color:var(--amber)">黄 · 模糊</button>
          <button class="btn small" data-drill-grade="green" style="color:var(--green)">绿 · 会</button>
        </div>
        <div class="sp-drill-nav">
          <button class="btn small" data-drill-nav="prev" ${session.pos === 0 ? "disabled" : ""}>上一题</button>
          <button class="btn small" data-drill-nav="next">下一题</button>
          <button class="btn small ghost" data-drill-skip>跳过</button>
        </div>
        <span class="sp-drill-keys" data-drill-keys>快捷键：Space 提示/答案 · 1/2/3 红/黄/绿 · ←/→ 上一题/下一题 · k 知识点</span>
      </div>
      <div class="sprint-card sp-drill-card" data-drill-section="brick">
        <div class="sec-title" style="margin:2px 0 2px">回写知识砖</div>
        ${brickSelectHtml}
      </div>
      ${kpDrawerShell(problem)}`;
    F.renderMath(box);
    if(showAiSolution && !(solKey in SOLUTION_CACHE) && !SOLUTION_FETCHED[solKey]){
      SOLUTION_FETCHED[solKey] = true;
      F.api("/api/drill/solution?course=" + encodeURIComponent(DRILL.slug) +
        "&problem_id=" + encodeURIComponent(problem.problem_id))
        .then(data=>{
          const sol = (data && data.solution) || null;
          SOLUTION_CACHE[solKey] = sol;
          if(sol && LAST_PANEL && DRILL.active) renderSprint(LAST_PANEL);
        })
        .catch(()=>{ SOLUTION_CACHE[solKey] = null; });
    }
  }

  function renderDrillFinished(box){
    const session = DRILL.session;
    const summary = DRILL.summary || {};
    const weak = (summary.wrong || 0) + (summary.partial || 0);
    const aiCount = session.queue.filter(p=>p.source === "ai_generated").length;
    box.innerHTML = drillHeadHtml(`做题检漏 · ${courseName(DRILL.slug)}`,
        badge("green", "本轮完成")) +
      `<div class="sprint-card">
        <div class="meta">${drillModeLabel(session)} · 共 ${session.queue.length} 题${aiCount ? `（含 AI 变式 ${aiCount}）` : ""}</div>
        ${drillSummaryHtml(summary)}
        <div class="actions" style="margin-top:8px">
          <button class="btn small primary" data-drill-redo ${weak ? "" : "disabled"}>只重练本轮红/黄题（${weak}）</button>
          <button class="btn small" data-drill-weakbook>薄弱错题本（跨轮）</button>
          <button class="btn small" data-drill-new>再来一轮</button>
        </div>
        <div class="meta">红/黄题已记入跨轮错题本；可对原题生成 AI 同构变式复测（显式 ai_generated 标记，需核验）。</div>
      </div>`;
  }

  function renderDrill(panel, box){
    ensureRecallStyles();
    if(!DRILL.buckets){
      box.innerHTML = `<div class="empty">刷题数据加载中…</div>`;
      return;
    }
    if(DRILL.resumeOffer && DRILL.session){
      renderDrillResume(box);
    }else if(!DRILL.session){
      renderDrillSetup(box);
    }else if(DRILL.session.pos >= DRILL.session.queue.length){
      renderDrillFinished(box);
    }else{
      renderDrillProblem(box);
    }
    bindDrill(panel, box);
  }

  async function drillAction(name, args){
    if(DRILL.busy) return null;
    DRILL.busy = true;
    try{
      const res = await F.action(name, Object.assign({course: DRILL.slug}, args || {}));
      if(res && res.session){
        DRILL.session = res.session;
        DRILL.summary = res.summary || DRILL.summary;
        DRILL.resumeOffer = false;
      }
      return res;
    }catch(err){
      F.toast(err.message);
      return null;
    }finally{
      DRILL.busy = false;
    }
  }

  async function gradeCurrent(panel, box, rating){
    const select = box.querySelector("[data-drill-brick-select]");
    const brickId = select ? select.value : "";
    const res = await drillAction("drill.grade", {
      rating: rating, brick_id: brickId, write: !!brickId});
    if(res){
      if(res.mastery_record) F.toast("已回写知识砖：" + res.mastery_record.status);
      renderSprint(panel);
    }
  }

  function isTypingTarget(target){
    if(!target) return false;
    const tag = String(target.tagName || "").toLowerCase();
    return tag === "input" || tag === "textarea" || tag === "select" ||
      !!target.isContentEditable;
  }

  function activeDrillContext(){
    if(!DRILL.active || DRILL.busy) return null;
    if(!LAST_PANEL || !LAST_PANEL.offsetParent) return null;
    if(document.body.classList.contains("drawer-open")) return null;
    const session = DRILL.session;
    if(!session || DRILL.resumeOffer) return null;
    if(session.pos >= (session.queue || []).length) return null;
    const problem = session.queue[session.pos];
    if(!problem) return null;
    const box = LAST_PANEL.querySelector("#sp-sprint");
    return box ? {session, problem, box, panel: LAST_PANEL} : null;
  }

  async function drillShortcutAction(name, args){
    const res = await drillAction(name, args || {});
    if(res && LAST_PANEL) renderSprint(LAST_PANEL);
  }

  function onDrillKeydown(ev){
    if(ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if(isTypingTarget(ev.target)) return;
    const ctx = activeDrillContext();
    if(!ctx) return;
    const {session, problem, box, panel} = ctx;
    const state = (session.results || {})[problem.problem_id] || {};
    const hints = problem.hints || [];
    const used = Math.min(Number(state.hints_used || 0), hints.length);
    const hasAnswer = !!(problem.answer_md && String(problem.answer_md).trim());
    const key = ev.key;
    if(ev.code === "Space" || key === " " || key === "Spacebar"){
      ev.preventDefault();
      if(used < hints.length) drillShortcutAction("drill.hint");
      else if(!state.revealed && (hasAnswer || hints.length))
        drillShortcutAction("drill.reveal");
      return;
    }
    if(key === "1" || key === "2" || key === "3"){
      ev.preventDefault();
      const rating = {"1": "red", "2": "yellow", "3": "green"}[key];
      gradeCurrent(panel, box, rating);
      return;
    }
    if(key === "ArrowLeft" || key === "ArrowRight"){
      ev.preventDefault();
      drillShortcutAction("drill.nav", {dir: key === "ArrowLeft" ? "prev" : "next"});
      return;
    }
    if(key === "k" || key === "K"){
      const drawer = box.querySelector("details[data-kp-drawer]");
      if(!drawer) return;
      ev.preventDefault();
      drawer.open = !drawer.open;
      if(drawer.open && drawer.scrollIntoView)
        drawer.scrollIntoView({block: "nearest", behavior: "smooth"});
      return;
    }
  }

  function bindDrill(panel, box){
    const rerender = ()=>renderSprint(panel);
    const back = box.querySelector("[data-drill-back]");
    if(back) back.onclick = async ()=>{
      const slug = DRILL.slug;
      DRILL.active = false; DRILL.session = null; DRILL.resumeOffer = false;
      await load(panel);
      if(slug && modeOf(slug) === "written") loadDrillMeta(panel, slug);
    };
    box.querySelectorAll("[data-drill-mode]").forEach(btn=>{
      btn.onclick = ()=>{ DRILL.setup.mode = btn.dataset.drillMode; rerender(); };
    });
    box.querySelectorAll("[data-source-filter]").forEach(btn=>{
      btn.onclick = ()=>{
        DRILL.setup.sources = btn.dataset.sourceFilter;
        if(DRILL.setup.sources === "wrong") DRILL.setup.mode = "wrong";
        rerender();
      };
    });
    box.querySelectorAll("[data-drill-bucket]").forEach(btn=>{
      btn.onclick = ()=>{ DRILL.setup.bucket = btn.dataset.drillBucket; rerender(); };
    });
    const screen = box.querySelector("[data-drill-screen]");
    if(screen) screen.onchange = ()=>{ DRILL.setup.screen = Number(screen.value); };
    const pertier = box.querySelector("[data-drill-pertier]");
    if(pertier) pertier.onchange = ()=>{ DRILL.setup.perTier = Number(pertier.value); };
    const count = box.querySelector("[data-drill-count]");
    if(count) count.onchange = ()=>{ DRILL.setup.count = Number(count.value); };
    const noteBucket = box.querySelector("[data-drill-notebucket]");
    if(noteBucket) noteBucket.onchange = ()=>{ DRILL.setup.noteBucket = noteBucket.value; };
    const variants = box.querySelector("[data-drill-variants]");
    if(variants) variants.onchange = ()=>{ DRILL.setup.includeVariants = variants.checked; };
    const start = box.querySelector("[data-drill-start]");
    if(start) start.onclick = async ()=>{
      const setup = DRILL.setup;
      if(setup.mode === "gradient" && !setup.bucket){ F.toast("请先选择一个专题桶"); return; }
      const res = await drillAction("drill.start", {
        mode: setup.mode,
        bucket: setup.mode === "note" ? setup.noteBucket : setup.bucket,
        screen: setup.screen, per_tier: setup.perTier, count: setup.count,
        sources: setup.sources, include_variants: setup.includeVariants,
        force: true});
      if(res) rerender();
    };
    const cont = box.querySelector("[data-drill-continue]");
    if(cont) cont.onclick = ()=>{ DRILL.resumeOffer = false; rerender(); };
    const fresh = box.querySelector("[data-drill-new]");
    if(fresh) fresh.onclick = ()=>{
      DRILL.session = null; DRILL.resumeOffer = false; rerender();
    };
    const hint = box.querySelector("[data-drill-hint]");
    if(hint) hint.onclick = async ()=>{ if(await drillAction("drill.hint")) rerender(); };
    box.querySelectorAll("[data-drill-reveal]").forEach(btn=>{
      btn.onclick = async ()=>{ if(await drillAction("drill.reveal")) rerender(); };
    });
    box.querySelectorAll("[data-drill-grade]").forEach(btn=>{
      btn.onclick = ()=>gradeCurrent(panel, box, btn.dataset.drillGrade);
    });
    box.querySelectorAll("[data-drill-nav]").forEach(btn=>{
      btn.onclick = async ()=>{ if(await drillAction("drill.nav", {dir: btn.dataset.drillNav})) rerender(); };
    });
    const skip = box.querySelector("[data-drill-skip]");
    if(skip) skip.onclick = async ()=>{ if(await drillAction("drill.skip")) rerender(); };
    const redo = box.querySelector("[data-drill-redo]");
    if(redo) redo.onclick = async ()=>{ if(await drillAction("drill.redo")) rerender(); };
    const weakbook = box.querySelector("[data-drill-weakbook]");
    if(weakbook) weakbook.onclick = ()=>openWeakBook(panel, DRILL.slug);
    const variant = box.querySelector("[data-drill-variant]");
    if(variant) variant.onclick = ()=>runVariant(panel, box, variant.dataset.drillVariant);
    const solBtn = box.querySelector("[data-drill-solution]");
    if(solBtn) solBtn.onclick = ()=>runSolution(panel, box, solBtn.dataset.drillSolution);
    box.querySelectorAll("[data-kp-drawer]").forEach(drawer=>{
      drawer.addEventListener("toggle", ()=>{
        if(drawer.open) loadKpDrawer(panel, box, drawer);
      });
    });
  }

  async function runVariant(panel, box, problemId){
    if(DRILL.variantBusy) return;
    DRILL.variantBusy = true;
    renderSprint(panel);
    F.toast("AI 同构变式生成中（本地助手直调，约 1 分钟）…");
    try{
      const res = await F.api("/api/action", {method: "POST",
        body: JSON.stringify({action: "drill.variant",
          args: {course: DRILL.slug, problem_id: problemId || ""}}),
        timeoutMs: 150000});
      if(res.mode === "generated" && res.problem){
        if(res.session){ DRILL.session = res.session; DRILL.summary = res.summary || DRILL.summary; }
        KP_CACHE = {};
        F.toast(res.placement === "session"
          ? "变式已插入本轮（原题之后），带 ai_generated 标记"
          : "变式已挂到原题错题本下，可从薄弱错题本复测");
        renderSprint(panel);
      }else{
        openVariantPromptDrawer(res);
      }
    }catch(err){
      F.toast(err.message);
    }finally{
      DRILL.variantBusy = false;
      renderSprint(panel);
    }
  }

  async function runSolution(panel, box, problemId){
    if(DRILL.solutionBusy) return;
    DRILL.solutionBusy = true;
    renderSprint(panel);
    F.toast("AI 参考解答生成中（本地助手直调，约 1 分钟）…");
    try{
      const res = await F.api("/api/action", {method: "POST",
        body: JSON.stringify({action: "drill.solution",
          args: {course: DRILL.slug, problem_id: problemId || ""}}),
        timeoutMs: 150000});
      if(res.mode === "generated" && res.solution){
        SOLUTION_CACHE[DRILL.slug + "|" + (res.problem_id || problemId)] = res.solution;
        F.toast("已生成参考解答（AI 生成，需自行核验）");
      }else{
        openSolutionPromptDrawer(res);
      }
    }catch(err){
      F.toast(err.message);
    }finally{
      DRILL.solutionBusy = false;
      renderSprint(panel);
    }
  }

  function openSolutionPromptDrawer(res){
    const prompt = String(res.prompt || "");
    F.openDrawer("AI 参考解答 · Prompt 复制", `
      <div class="sp-ai-notice">${esc(res.notice || "AI 生成参考解答，需自行核验。")}</div>
      ${res.reason ? `<div class="meta">${esc(res.reason)}</div>` : ""}
      <div class="sec-title">复制 Prompt 到任意 AI 助手生成完整解答</div>
      <textarea class="sp-var-textarea" id="sp-sol-prompt" readonly>${esc(prompt)}</textarea>
      <div class="actions" style="margin:8px 0">
        <button class="btn small primary" id="sp-sol-copy">复制 Prompt</button>
        <button class="btn small" id="sp-sol-ask">填入网页助手输入框</button>
      </div>
      <div class="meta">降级路径不落盘、不覆盖题源；后端直调可用时结果会缓存在本地会话状态以便复用。</div>`);
    const copyBtn = document.getElementById("sp-sol-copy");
    if(copyBtn) copyBtn.onclick = ()=>F.copyPlainText(prompt, "解题 Prompt");
    const askBtn = document.getElementById("sp-sol-ask");
    if(askBtn) askBtn.onclick = ()=>{ F.closeDrawer(); F.askAssistant(prompt); };
  }

  function openVariantPromptDrawer(res){
    const prompt = String(res.prompt || "");
    const origin = String(res.origin_problem_id || "");
    F.openDrawer("AI 同构变式 · Prompt 复制 + JSON 导入", `
      <div class="sp-ai-notice">${esc(res.notice || AI_NOTICE)}</div>
      ${res.reason ? `<div class="meta">${esc(res.reason)}</div>` : ""}
      <div class="sec-title">① 复制 Prompt 到任意 AI 助手生成</div>
      <textarea class="sp-var-textarea" id="sp-var-prompt" readonly>${esc(prompt)}</textarea>
      <div class="actions" style="margin:8px 0">
        <button class="btn small primary" id="sp-var-copy">复制 Prompt</button>
        <button class="btn small" id="sp-var-ask">填入网页助手输入框</button>
      </div>
      <div class="sec-title">② 把生成的 JSON 粘贴导入（挂到原题 ${esc(origin)} 下复测）</div>
      <textarea class="sp-var-textarea" id="sp-var-import"
        placeholder='{"title":"…","stem_md":"…","hints":["…"],"answer_md":"…","difficulty":2,"kp_names":["…"],"change_summary":"…"}'></textarea>
      <div class="actions" style="margin:8px 0">
        <button class="btn small primary" id="sp-var-import-btn">导入并挂载复测</button>
      </div>
      <div class="meta">导入题同样显式标记 ai_generated 与核验提示；不会冒充真题。</div>`);
    const copyBtn = document.getElementById("sp-var-copy");
    if(copyBtn) copyBtn.onclick = ()=>F.copyPlainText(prompt, "变式 Prompt");
    const askBtn = document.getElementById("sp-var-ask");
    if(askBtn) askBtn.onclick = ()=>{ F.closeDrawer(); F.askAssistant(prompt); };
    const importBtn = document.getElementById("sp-var-import-btn");
    if(importBtn) importBtn.onclick = async ()=>{
      const area = document.getElementById("sp-var-import");
      const text = (area && area.value || "").trim();
      if(!text){ F.toast("请先粘贴变式题 JSON"); return; }
      try{
        const res2 = await F.action("drill.variant_import", {
          course: DRILL.slug, origin_problem_id: origin, problem: text});
        if(res2.session){ DRILL.session = res2.session; DRILL.summary = res2.summary || DRILL.summary; }
        KP_CACHE = {};
        F.toast("变式已导入并挂载（ai_generated）");
        F.closeDrawer();
        if(LAST_PANEL) renderSprint(LAST_PANEL);
      }catch(err){ F.toast(err.message); }
    };
  }

  async function openWeakBook(panel, slug){
    const title = "薄弱错题本 · " + courseName(slug);
    F.openDrawer(title, `<div class="empty">加载中…</div>`);
    try{
      const data = await F.api("/api/drill/weak?course=" + encodeURIComponent(slug));
      if(!drawerStillOurs(title)) return;
      const entries = data.entries || [];
      const html = `
        <div class="meta">活跃 ${data.active || 0} · 已销账 ${data.resolved || 0}（答绿自动销账；红/黄累计次数排序）</div>
        <div class="actions" style="margin:8px 0">
          <button class="btn small primary" id="sp-weak-start" ${data.active ? "" : "disabled"}>开始错题复测（含变式）</button>
        </div>
        ${entries.map(entry=>`<div class="sp-weak-entry">
          <div class="sp-ttl">${mdInline(entry.title || entry.problem_id)}
            ${entry.resolved ? badge("green", "已销账") : badge("red", "活跃")}</div>
          <div class="meta">${esc(entry.problem_id)} · ${esc(entry.bucket || "")} ·
            错 ${entry.wrong_count} 次 · 最近 ${esc(String(entry.last_at || "").slice(0, 16).replace("T", " "))}
            · ${esc(entry.last_result || "")}</div>
          ${(entry.variants || []).length ? `<div class="meta">AI 变式：${entry.variants.map(v=>
            `<span class="badge violet">${esc(v.problem_id)}</span>`).join(" ")}</div>` : ""}
          <div class="actions" style="margin-top:6px">
            ${entry.resolved ? "" : `<button class="btn small" data-weak-variant="${esc(entry.problem_id)}">生成同构变式</button>`}
          </div>
        </div>`).join("") || `<div class="empty">错题本为空。先做一轮题并自评红/黄。</div>`}`;
      F.openDrawer(title, html);
      const body = document.getElementById("drawer-body");
      const start = body.querySelector("#sp-weak-start");
      if(start) start.onclick = async ()=>{
        try{
          const res = await F.action("drill.start", {course: slug, mode: "wrong",
            count: 8, force: true, include_variants: true});
          F.closeDrawer();
          DRILL.active = true; DRILL.slug = slug;
          DRILL.session = res.session; DRILL.summary = res.summary;
          DRILL.resumeOffer = false; DRILL.buckets = null;
          focusCourse = slug;
          if(LAST_PANEL){
            renderSprint(LAST_PANEL);
            const buckets = await F.api("/api/drill/buckets?course=" + encodeURIComponent(slug));
            DRILL.buckets = buckets;
            renderSprint(LAST_PANEL);
          }
        }catch(err){ F.toast(err.message); }
      };
      body.querySelectorAll("[data-weak-variant]").forEach(btn=>{
        btn.onclick = async ()=>{
          const pid = btn.dataset.weakVariant;
          btn.disabled = true;
          F.toast("AI 同构变式生成中（约 1 分钟）…");
          try{
            const res = await F.api("/api/action", {method: "POST",
              body: JSON.stringify({action: "drill.variant",
                args: {course: slug, problem_id: pid}}), timeoutMs: 150000});
            if(res.mode === "generated"){
              F.toast("变式已挂到该错题下（ai_generated），可开始错题复测");
              openWeakBook(panel, slug);
            }else{
              DRILL.slug = slug;
              openVariantPromptDrawer(res);
            }
          }catch(err){ F.toast(err.message); btn.disabled = false; }
        };
      });
    }catch(err){
      if(!drawerStillOurs(title)) return;
      F.openDrawer(title, `<div class="empty">${esc(err.message)}</div>`);
    }
  }

  async function openCoverage(panel, slug){
    const title = "考点覆盖度体检 · " + courseName(slug);
    F.openDrawer(title, `<div class="empty">加载中…</div>`);
    try{
      const data = await F.api("/api/drill/coverage?course=" + encodeURIComponent(slug));
      if(!drawerStillOurs(title)) return;
      const t = data.totals || {};
      const cell = (label, value, cls)=>
        `<div class="sp-cov-cell"><b style="${cls ? `color:var(--${cls})` : ""}">${value}</b><span class="meta">${esc(label)}</span></div>`;
      const zeroList = (data.zero_kps || []).map(kp=>
        `<div class="meta">· ${esc(kp.name)} <span class="hint">${esc(kp.kp_id)}</span></div>`).join("");
      const thinList = (data.thin_kps || []).map(kp=>
        `<div class="meta">· ${esc(kp.name)}（${kp.total} 题）</div>`).join("");
      const thinBuckets = (data.thin_buckets || []).map(row=>
        `<div class="meta">· ${esc(row.bucket)}：${row.links} 条外部挂载</div>`).join("");
      const lectures = (data.lecture_coverage || []).map(row=>
        `<div class="meta">· ${esc(row.file)}：自测 ${row.selftest} / 例题 ${row.example}</div>`).join("");
      const html = `
        <div class="meta">core 考点 ${t.core_kp || 0} 个 · P1 真题链接 ${t.p1 || 0} · P2 笔记题 ${t.p2 || 0} ·
          P3 外部挂载 ${t.p3 || 0} · 题库 ${data.bank_questions || 0} 题 ·
          P2 旁挂 ${data.note_problems || 0} 题（待核 ${data.note_pending || 0}）
          ${data.sidecar ? " · 体检报告 " + esc(String(data.generated_at || "").slice(0, 16).replace("T", " ")) : " · 实时计算"}</div>
        <div class="sp-cov-grid">
          ${cell("零题裸奔考点", t.zero || 0, (t.zero || 0) ? "red" : "green")}
          ${cell("薄桶考点（≤2题）", t.thin || 0, (t.thin || 0) ? "amber" : "green")}
          ${cell("P1 真题", t.p1 || 0)}
          ${cell("P2 笔记/习题课", t.p2 || 0)}
          ${cell("P3 外部梯度", t.p3 || 0)}
        </div>
        ${data.kp_index_empty ? `<div class="sec-title">本课 KP 索引为空（按讲次自测覆盖）</div>${lectures || `<div class="empty">无讲次自测数据</div>`}` : ""}
        ${(t.zero || 0) ? `<div class="sec-title" style="color:var(--red)">零题裸奔考点（P1/P2/P3 全空，建议 AI 补题或补录真题）</div>${zeroList}` : ""}
        ${(t.thin || 0) ? `<div class="sec-title" style="color:var(--amber)">薄桶考点（≤2 题）</div>${thinList}` : ""}
        ${thinBuckets ? `<div class="sec-title">外部挂载薄桶</div>${thinBuckets}` : ""}
        <div class="meta">口径：P1 按 kp_sources.past_exams 真题 refs；P2 按旁挂 kp_ids 关联；P3 按外部题库/OJ 挂载。excluded 考点已剔除。</div>`;
      F.openDrawer(title, html);
      F.renderMath(document.getElementById("drawer-body"));
    }catch(err){
      if(!drawerStillOurs(title)) return;
      F.openDrawer(title, `<div class="empty">${esc(err.message)}</div>`);
    }
  }

  async function openDrill(panel, slug, mode){
    DRILL.active = true; DRILL.slug = slug;
    DRILL.session = null; DRILL.buckets = null; DRILL.resumeOffer = false;
    DRILL.summary = null;
    if(mode) DRILL.setup.mode = mode;
    ensureRecallStyles();
    renderSprint(panel);
    try{
      const [sess, buckets] = await Promise.all([
        F.api("/api/drill/session?course=" + encodeURIComponent(slug)),
        F.api("/api/drill/buckets?course=" + encodeURIComponent(slug))]);
      DRILL.buckets = buckets;
      DRILL.session = sess.session || null;
      DRILL.summary = sess.summary || null;
      DRILL.resumeOffer = !!(sess.session && !sess.finished);
      if(!DRILL.setup.bucket){
        const first = (buckets.buckets || []).find(row=>!row.thin) || (buckets.buckets || [])[0];
        DRILL.setup.bucket = first ? first.name : "";
      }
    }catch(err){
      F.toast(err.message);
      DRILL.active = false;
    }
    renderSprint(panel);
  }

  async function loadDrillMeta(panel, slug){
    if(!slug) return;
    DRILL.meta[slug] = {loading: true};
    renderSprint(panel);
    try{
      const [buckets, sess, weak] = await Promise.all([
        F.api("/api/drill/buckets?course=" + encodeURIComponent(slug)),
        F.api("/api/drill/session?course=" + encodeURIComponent(slug)),
        F.api("/api/drill/weak?course=" + encodeURIComponent(slug))]);
      DRILL.meta[slug] = {buckets, session: sess.session || null,
        summary: sess.summary || null, finished: !!sess.finished,
        weakActive: Number(weak.active || 0)};
    }catch(err){
      DRILL.meta[slug] = {error: err.message};
    }
    if(focusCourse === slug && !DRILL.active) renderSprint(panel);
  }

  function renderCard(course, item, options){
    const opts = options || {};
    const body = item.body_md ? F.mdToHtml(item.body_md) : "";
    const mem = opts.memorization;
    const bodyCls = mem ? "md sprint-body mem-body" : "md sprint-body";
    const expandLabel = mem ? "显示答案/知识点" : "展开内容";
    const collapseLabel = mem ? "收起答案" : "收起内容";
    return `<div class="sprint-card">
      <div class="sp-ttl">${mdInline(item.title || item.brick_id)}</div>
      <div class="meta">${esc(item.brick_id)} · ${esc(item.kind_label || "砖块")}
        ${statusBadge(item.status, item.status_label)}
        ${item.due_at ? " · 到期 " + esc(String(item.due_at).slice(0, 16).replace("T", " ")) : ""}
        ${item.reason ? " · " + esc(reasonLabel(item.reason)) : ""}</div>
      ${body ? `<div class="${bodyCls}">${body}</div>` : ""}
      <div class="actions">${body ? `<button class="btn ghost small" data-expand
        data-label-open="${esc(collapseLabel)}" data-label-closed="${esc(expandLabel)}">${expandLabel}</button>` : ""}
        ${markButtonList(course.slug, item.brick_id)}</div>
    </div>`;
  }

  function focusHeader(slug, name, mode){
    return `<div class="sprint-head">
      <b>${esc(name)}</b> ${badge("blue", modeLabel(mode))}
      ${modeSelect(slug, mode)}
      <button class="btn ghost small" id="sp-exit-focus">返回全部课程</button></div>`;
  }

  function openCheatsheet(panel, slug){
    return F.api(`/api/cheatsheet?course=${encodeURIComponent(slug)}`)
      .then(data=>{
        F.openDrawer("精简 CheatSheet", `<div class="md" id="sp-cheat-body"></div>`);
        const body = document.getElementById("sp-cheat-body");
        if(body){
          body.innerHTML = F.mdToHtml(data.markdown || "（速查表为空）");
          F.renderMath(body);
        }
      }).catch(err=>F.toast(err.message));
  }

  function drawerStillOurs(title){
    return document.body.classList.contains("drawer-open") &&
      (document.getElementById("drawer-title") || {}).textContent === title;
  }

  async function openCompendiumsDrawer(slug){
    const title = "精简 PDF / 合订本 · " + courseName(slug);
    F.openDrawer(title, `<div class="empty">加载中…</div>`);
    try{
      const data = await F.api("/api/compendiums?course=" + encodeURIComponent(slug));
      if(!drawerStillOurs(title)) return;
      const entries = data.entries || [];
      const html = entries.map(entry=>`<div class="sp-weak-entry">
        <div class="sp-ttl">${esc(entry.title)} ${badge("slate", entry.kind_label || entry.kind || "资料")}</div>
        <div class="meta">${entry.page_count ? entry.page_count + " 页 · " : ""}${esc(entry.source || "")}</div>
        <div class="actions" style="margin-top:6px">
          ${entry.pdf_url ? `<button class="btn small primary" data-comp-pdf="${esc(entry.pdf_url)}"
            data-comp-title="${esc(entry.title)}">打开 PDF</button>` : `<span class="meta">无 PDF</span>`}
        </div>
      </div>`).join("") || `<div class="empty">该空间暂无合订本；可在「笔记」页上传或装订。</div>`;
      F.openDrawer(title, html);
      document.getElementById("drawer-body").querySelectorAll("[data-comp-pdf]").forEach(btn=>{
        btn.onclick = ()=>{
          if(F.openPdf) F.openPdf(btn.dataset.compPdf, btn.dataset.compTitle || "PDF");
          else window.open(btn.dataset.compPdf, "_blank", "noopener");
        };
      });
    }catch(err){
      if(!drawerStillOurs(title)) return;
      F.openDrawer(title, `<div class="empty">${esc(err.message)}</div>`);
    }
  }

  function libraryItems(slug){
    const q = String(LIB_Q[slug] || "").trim().toLowerCase();
    const weakOnly = !!LIB_WEAK[slug];
    return (queue.items || []).filter(item=>{
      if(weakOnly && !["red", "yellow"].includes(item.status)) return false;
      if(!q) return true;
      const hay = [item.title, item.brick_id, item.section, item.lecture_stem]
        .join(" ").toLowerCase();
      return hay.includes(q);
    });
  }

  function renderLibraryQueue(panel){
    const box = panel.querySelector("#sp-lib-queue");
    if(!box) return;
    const slug = focusCourse;
    const course = (SPRINT.courses || []).find(row=>row.slug === slug) || {slug};
    const items = libraryItems(slug);
    const cards = items.map(item=>renderCard(course, item)).join("");
    const more = queue.hasMore
      ? `<button class="btn small" id="sp-more">${queue.loading ? "加载中…" : "加载下一批"}</button>`
      : (queue.items.length ? `<span class="meta">已显示全部队列</span>` : "");
    box.innerHTML = (cards || `<div class="empty">${queue.loading ? "加载中…"
      : esc(course.warning || "今天没有到期砖块")}</div>`) +
      `<div class="batch-bar"><span class="meta">每批 ${PAGE_SIZE} 张 · 已加载 ${queue.items.length}/${queue.total || 0}${(LIB_Q[slug] || LIB_WEAK[slug]) ? " · 筛选已加载批次" : ""}</span>${more}</div>`;
    F.renderMath(box);
    bindMarks(box, ()=>refreshAfterMark(panel));
    bindCardToggles(box);
    const moreBtn = box.querySelector("#sp-more");
    if(moreBtn) moreBtn.onclick = ()=>loadQueue(panel, false);
  }

  function renderWrittenFocus(panel, box, course){
    ensureRecallStyles();
    const slug = course.slug;
    const meta = DRILL.meta[slug];
    const header = `<div class="sprint-head">
      <b>${esc(course.name)}</b> ${badge("blue", "笔试主线")}
      ${modeSelect(slug, "written")}
      <button class="btn ghost small" id="sp-exit-focus">返回全部课程</button></div>`;
    if(!meta || meta.loading){
      box.innerHTML = header + `<div class="sprint-card"><div class="empty">题源与会话加载中…</div></div>`;
      bindFocusCommon(box, panel);
      return;
    }
    if(meta.error){
      box.innerHTML = header + `<div class="sprint-card"><div class="empty">${esc(meta.error)}</div></div>`;
      bindFocusCommon(box, panel);
      return;
    }
    const totals = (meta.buckets && meta.buckets.totals) || {};
    const counts = course.counts || {};
    const session = meta.session;
    const unfinished = session && !meta.finished;
    const external = (totals.p3_ext || 0) + (totals.p3_oj || 0);
    const entries = `<div class="sprint-card">
      <div class="scc-hd"><b>做题检漏 · 以题驱动</b>
        <span class="meta">先做题检漏 → 卡壳开提示 → 原地回查知识砖/讲义/回放 → 同构变式复测 → 红黄绿回写</span></div>
      ${distbar(counts)}
      <div class="meta">掌握度：红 ${counts.red || 0} / 黄 ${counts.yellow || 0} / 绿 ${counts.green || 0} / 未评 ${counts.unrated || 0}
        · 活跃错题 ${meta.weakActive || 0} · 题源 P1 ${totals.p1 || 0} / P2 ${totals.p2 || 0} / P3 ${external}${totals.p4_ai ? ` / P4 AI ${totals.p4_ai}` : ""}</div>
      <div class="sp-entry-actions">
        ${unfinished ? `<button class="btn small primary" data-drill-resume>继续未完成会话（${session.pos}/${session.queue.length}）</button>` : ""}
        <button class="btn small ${unfinished ? "" : "primary"}" data-coverage>考点覆盖度概览</button>
        <button class="btn small" data-exam-jump>真题与限时模考</button>
        <button class="btn small" data-drill-open-mode="gradient">按章梯度刷题</button>
        <button class="btn small" data-drill-open-mode="note" ${totals.p2 ? "" : "disabled"}
          title="${totals.p2 ? "笔记例题 / 习题课 / 课后自测" : "本课暂无 P2 题目"}">笔记与习题课专练</button>
        <button class="btn small" data-drill-open-mode="mixed">跨章综合</button>
        <button class="btn small" data-weak-book>薄弱错题本（${meta.weakActive || 0}）</button>
      </div>
      <div class="meta">题源筛选（作用于下一次组卷）：</div>
      ${sourceFilterPills()}
      ${unfinished ? "" : `<div class="meta">没有未完成会话；选一种模式开始做题检漏。Recall 知识砖队列已折叠到下方「知识库查阅」。</div>`}
    </div>`;
    const libOpen = !!LIB_OPEN[slug];
    const library = `<details class="sp-lib-details" id="sp-library" ${libOpen ? "open" : ""}>
      <summary>知识库查阅（按需展开）· Recall 队列 ${queue.total || course.queue_total || 0} 块</summary>
      <div class="sp-lib-inner">
        <div class="sp-lib-toolbar">
          <input type="search" id="sp-lib-search" placeholder="搜索已加载砖块（标题/编号/讲次）"
            value="${esc(LIB_Q[slug] || "")}">
          <label class="meta" style="display:flex;align-items:center;gap:4px">
            <input type="checkbox" id="sp-lib-weak" ${LIB_WEAK[slug] ? "checked" : ""}> 只看红/黄</label>
          <button class="btn small" data-written-cheatsheet="${esc(slug)}">精简 CheatSheet</button>
          <button class="btn small" data-comp-open="${esc(slug)}">精简 PDF / 合订本</button>
          <button class="btn small ghost" data-tab-jump="notes">讲义 / 合订本</button>
          <button class="btn small ghost" data-tab-jump="board">看板全局搜索</button>
        </div>
        <div id="sp-lib-queue"></div>
      </div>
    </details>`;
    box.innerHTML = header + entries + library;
    F.renderMath(box);
    bindFocusCommon(box, panel);
    bindTabButtons(box);
    const resume = box.querySelector("[data-drill-resume]");
    if(resume) resume.onclick = async ()=>{
      await openDrill(panel, slug);
      DRILL.resumeOffer = false;
      renderSprint(panel);
    };
    const coverage = box.querySelector("[data-coverage]");
    if(coverage) coverage.onclick = ()=>openCoverage(panel, slug);
    const examJump = box.querySelector("[data-exam-jump]");
    if(examJump) examJump.onclick = ()=>{
      if(F.openExamCourse) F.openExamCourse(slug);
      F.switchTab("exam");
    };
    box.querySelectorAll("[data-drill-open-mode]").forEach(btn=>{
      btn.onclick = ()=>openDrill(panel, slug, btn.dataset.drillOpenMode);
    });
    const weak = box.querySelector("[data-weak-book]");
    if(weak) weak.onclick = ()=>openWeakBook(panel, slug);
    box.querySelectorAll("[data-source-filter]").forEach(btn=>{
      btn.onclick = ()=>{
        DRILL.setup.sources = btn.dataset.sourceFilter;
        if(DRILL.setup.sources === "wrong") DRILL.setup.mode = "wrong";
        renderSprint(panel);
      };
    });
    const cheat = box.querySelector("[data-written-cheatsheet]");
    if(cheat) cheat.onclick = ()=>openCheatsheet(panel, cheat.dataset.writtenCheatsheet);
    const comp = box.querySelector("[data-comp-open]");
    if(comp) comp.onclick = ()=>openCompendiumsDrawer(comp.dataset.compOpen);
    const details = box.querySelector("#sp-library");
    if(details) details.addEventListener("toggle", ()=>{
      LIB_OPEN[slug] = details.open;
      if(details.open && queue.course !== slug && !queue.loading) loadQueue(panel, true);
      else renderLibraryQueue(panel);
    });
    const search = box.querySelector("#sp-lib-search");
    if(search) search.oninput = ()=>{
      LIB_Q[slug] = search.value;
      renderLibraryQueue(panel);
    };
    const weakChk = box.querySelector("#sp-lib-weak");
    if(weakChk) weakChk.onchange = ()=>{
      LIB_WEAK[slug] = weakChk.checked;
      renderLibraryQueue(panel);
    };
    renderLibraryQueue(panel);
    if(libOpen && queue.course !== slug && !queue.loading) loadQueue(panel, true);
  }

  function renderMemorizationFocus(panel, box, course){
    ensureRecallStyles();
    const counts = course.counts || {};
    const green = Number(counts.green || 0);
    const yellow = Number(counts.yellow || 0);
    const red = Number(counts.red || 0);
    const unrated = Number(counts.unrated || 0);
    const total = green + yellow + red + unrated;
    const weak = red + yellow;
    const weakOn = !!MEM_WEAK[course.slug];
    box.innerHTML = `<div class="sprint-head">
        <b>${esc(course.name)}</b> ${badge("amber", "抽背翻卡")}
        ${modeSelect(course.slug, "memorization")}
        <span class="meta">生/红 ${red} · 模糊/黄 ${yellow} · 熟/绿 ${green} · 未评 ${unrated}</span>
        <button class="btn ghost small" id="sp-exit-focus">返回全部课程</button></div>
      <div class="sprint-card">
        <div class="scc-hd"><b>先测后看 · 抽背翻卡</b>
          <span class="meta">共 ${total} 张 · 薄弱 ${weak} 张 · 默认遮挡答案，点「显示答案/知识点」后再自评</span></div>
        ${distbar(counts)}
        <div class="sp-entry-actions">
          <button class="btn small primary" id="sp-weak-recall">薄弱抽背（${weak}）</button>
          <button class="btn small ${weakOn ? "primary" : ""}" id="sp-mem-weak-toggle">${weakOn ? "退出红/黄重练" : "只重练红/黄题（" + weak + "）"}</button>
          <button class="btn small" data-mem-cheatsheet="${esc(course.slug)}">精简 CheatSheet</button>
          <button class="btn small" data-mem-comp="${esc(course.slug)}">精简 PDF / 冲刺合订本</button>
        </div>
        <div class="meta">下方「复习队列」即翻卡队列（含 #补-* 增补卡）；红/黄重练只筛选到期与薄弱砖。模考与公式区已弱化，可点顶部模式切换。</div>
      </div>`;
    bindFocusCommon(box, panel);
    const weakBtn = box.querySelector("#sp-weak-recall");
    if(weakBtn) weakBtn.onclick = ()=>{
      recallShown = RECALL_BATCH;
      renderRecall(panel);
      const target = panel.querySelector("#sp-recall");
      if(target) target.scrollIntoView({behavior: "smooth"});
    };
    const toggle = box.querySelector("#sp-mem-weak-toggle");
    if(toggle) toggle.onclick = ()=>{
      MEM_WEAK[course.slug] = !MEM_WEAK[course.slug];
      recallShown = RECALL_BATCH;
      renderSprint(panel);
      renderRecall(panel);
      const target = panel.querySelector("#sp-recall");
      if(target) target.scrollIntoView({behavior: "smooth"});
    };
    const cheat = box.querySelector("[data-mem-cheatsheet]");
    if(cheat) cheat.onclick = ()=>openCheatsheet(panel, cheat.dataset.memCheatsheet);
    const comp = box.querySelector("[data-mem-comp]");
    if(comp) comp.onclick = ()=>openCompendiumsDrawer(comp.dataset.memComp);
  }

  function codingStateButton(problemId, state, current, label, color){
    const active = current === state;
    const style = active ? `border-color:var(--${color});color:var(--${color})` : "";
    return `<button class="btn small" data-coding-mark="${esc(problemId)}"
      data-coding-state="${esc(state)}" style="${style}">${esc(label)}</button>`;
  }

  function rootCauseButtons(type, id, rootCause, board){
    const options = board.root_cause || {};
    const verdicts = options.verdicts || ["WA", "TLE", "RE"];
    const tags = options.tags || [];
    const currentVerdict = (rootCause && rootCause.verdict) || "";
    const currentTags = (rootCause && rootCause.tags) || [];
    const verdictHtml = verdicts.map(value=>`<button class="btn small"
      data-rc-verdict="${esc(value)}" data-rc-type="${esc(type)}" data-rc-id="${esc(id)}"
      style="${currentVerdict === value ? "border-color:var(--red);color:var(--red)" : ""}">
      ${esc(value)}</button>`).join("");
    const tagHtml = tags.map(tag=>`<button class="btn small"
      data-rc-tag="${esc(tag)}" data-rc-type="${esc(type)}" data-rc-id="${esc(id)}"
      style="${currentTags.includes(tag) ? "border-color:var(--amber);color:var(--amber)" : ""}">
      ${esc(tag)}</button>`).join("");
    return `<div class="actions">${verdictHtml}${tagHtml}</div>`;
  }

  function renderCodingHints(slug, board){
    if(!HINTS_OPEN[slug]) return "";
    const problems = ((board.oj || {}).problems) || [];
    return `<div class="sprint-card" id="sp-coding-hints-panel">
      <div class="scc-hd"><b>三步 OJ 提示</b>
        <span class="meta">复用 OJ 旁挂提示 · 共 ${problems.length} 题 /
          ${Number((board.oj || {}).unique_hint_count || 0)} 条三级提示</span></div>
      ${problems.map(problem=>`<div class="item" style="margin-bottom:6px">
        <div class="title">${mdInline(problem.title)}
          <span class="meta">${esc(problem.bucket || "")} · ${esc(problem.tier_label || "")} ·
            ${esc(problem.state_label || "")} · 可用提示 ${problem.hint_count}/3</span></div>
        <div class="actions">
          ${[1, 2, 3].map(level=>`<button class="btn small" data-oj-hint="${esc(problem.question_id)}"
            data-oj-level="${level}" ${level > Number(problem.hint_count || 0) ? "disabled" : ""}>提示 ${level}</button>`).join("")}
          ${problem.url ? `<a class="btn small" href="${esc(problem.url)}" target="_blank" rel="noreferrer">题目链接</a>` : ""}
        </div>
        <div class="md" data-oj-hint-box="${esc(problem.question_id)}"></div>
      </div>`).join("") || `<div class="empty">暂无 OJ 提示数据</div>`}
    </div>`;
  }

  function renderCodingFocus(panel, box, course){
    const slug = focusCourse;
    const board = CODING[slug];
    if(!board || board.loading){
      box.innerHTML = focusHeader(slug, courseName(slug), "coding") +
        `<div class="empty">机试看板加载中…</div>`;
      bindFocusCommon(box, panel);
      return;
    }
    if(board.error){
      box.innerHTML = focusHeader(slug, courseName(slug), "coding") +
        `<div class="empty">${esc(board.error)}</div>`;
      bindFocusCommon(box, panel);
      return;
    }
    const oj = board.oj || {};
    const source = oj.source || {};
    const exam = board.exam || {};
    const tiers = board.tiers || [];
    const matrix = board.matrix || [];
    const wrongItems = board.wrong_items || [];
    const redBricks = board.red_bricks || [];
    const materials = board.materials || {};
    const examText = exam.days_left === null || exam.days_left === undefined
      ? "未设置考试日期"
      : (Number(exam.days_left) === 0 ? "今天考试" : `还有 ${Number(exam.days_left)} 天`);
    const hintMeta = Number(source.hint_count || 0) || Number(oj.unique_hint_count || 0);
    const html = `${focusHeader(slug, courseName(slug), "coding")}
      <div class="sprint-card">
        <div class="scc-hd"><b>机试靶向看板</b>
          <span class="meta">${esc(exam.date || "")} · ${esc(examText)} ·
            OJ ${Number(oj.problem_count || 0)} 题 · 三级提示 ${hintMeta} 条</span></div>
        <div class="actions">
          <button class="btn small primary" data-coding-mock="all">T1–T4 限时模考</button>
          ${tiers.map(tier=>`<button class="btn small" data-coding-tier="${tier.tier}"
            ${Number(tier.count || 0) ? "" : "disabled"}>${esc(tier.label)}（${tier.count}）</button>`).join("")}
          <button class="btn small" data-coding-weak>薄弱靶向模拟</button>
          <button class="btn ghost small" data-coding-hints>${HINTS_OPEN[slug] ? "收起三步提示" : "三步 OJ 提示"}</button>
        </div>
        <div class="meta">${Number(board.weak_problem_ids ? board.weak_problem_ids.length : 0)} 个薄弱题待重敲 / 看提示 AC / 错题本优先。</div>
        <div id="sp-coding-paper"></div>
      </div>
      ${renderCodingHints(slug, board)}
      <div class="sprint-card">
        <div class="scc-hd"><b>题型矩阵</b>
          <span class="meta">独立 AC / 看提示 AC / 待重敲（可手动标记，模考判分自动联动）</span></div>
        ${matrix.map(category=>{
          const counts = category.counts || {};
          return `<div class="item" style="margin-bottom:8px">
            <div class="title">${esc(category.label)}
              <span class="meta">共 ${category.total} 题 · 独立 AC ${counts.independent_ac || 0}
                / 看提示 AC ${counts.hint_ac || 0} / 待重敲 ${counts.redo || 0}</span></div>
            ${(category.problems || []).map(problem=>`<div class="meta"
                style="display:flex;flex-wrap:wrap;gap:4px;align-items:center;margin:4px 0">
              <span style="min-width:180px;flex:1">${mdInline(problem.title)}
                <span class="hint">${esc(problem.bucket || "")} · ${esc(problem.state_label || "")}</span></span>
              ${codingStateButton(problem.problem_id, "independent_ac", problem.state, "独立 AC", "green")}
              ${codingStateButton(problem.problem_id, "hint_ac", problem.state, "看提示 AC", "amber")}
              ${codingStateButton(problem.problem_id, "redo", problem.state, "待重敲", "red")}
            </div>`).join("")}
          </div>`;
        }).join("") || `<div class="empty">暂无题型矩阵数据；可在下方错题/根因区或资料栏查阅。</div>`}
      </div>
      <div class="sprint-card">
        <div class="scc-hd"><b>错题根因标签</b>
          <span class="meta">WA / TLE / RE 与原因标签（可选，本地持久化）</span></div>
        ${wrongItems.map(item=>`<div class="item" style="margin-bottom:8px">
          <div class="title">${mdInline(item.title || item.question_id)}
            <span class="meta">${esc(item.question_id)} · 错 ${item.wrong_count || 0} 次
              ${item.note ? " · " + esc(item.note) : ""}</span></div>
          ${rootCauseButtons("wrong", item.question_id, item.root_cause, board)}
        </div>`).join("")}
        ${redBricks.map(brick=>`<div class="item" style="margin-bottom:8px">
          <div class="title">${mdInline(brick.title)}
            <span class="meta">红砖 · ${esc(brick.brick_id)} · 错 ${brick.wrong_count || 0} 次</span></div>
          ${rootCauseButtons("brick", brick.brick_id, brick.root_cause, board)}
        </div>`).join("")}
        ${(!wrongItems.length && !redBricks.length)
          ? `<div class="empty">暂无错题或红砖记录；模考判错后会自动进入这里。</div>` : ""}
      </div>
      <div class="sprint-card">
        <div class="scc-hd"><b>资料工具栏</b>
          <span class="meta">C++ 常用模板速查 · pitfall 坑位砖 · 全量合订本备用查阅</span></div>
        <div class="sec-title">模板速查</div>
        <div class="actions">
          ${(materials.templates || []).map(entry=>`<button class="btn small primary"
            data-open-pdf="${esc(entry.pdf_url)}" data-open-title="${esc(entry.title)}">
            ${esc(entry.title)}${entry.page_count ? `（${entry.page_count} 页）` : ""}</button>`).join("")
            || `<span class="meta">暂未发现模板速查合订本。</span>`}
        </div>
        <div class="sec-title">pitfall 坑位砖（${Number(materials.pitfall_total || 0)}）</div>
        ${(materials.pitfall_bricks || []).map(brick=>`<div class="item" style="margin-bottom:6px">
          <div class="title">${mdInline(brick.title)}
            ${badge("amber", brick.kind_label || "易错")}
            <span class="meta">${esc(brick.lecture_stem || "")} · ${esc(brick.brick_id)}</span></div>
          <div class="md">${F.mdToHtml(brick.body_md || "")}</div>
        </div>`).join("") || `<div class="empty">没有 pitfall 砖块。</div>`}
        <details class="lecture"><summary><span class="badge blue">备用查阅</span>
          <span class="lec-title">全量合订本与资料汇编（${(materials.all_compendiums || []).length}）</span>
          </summary><div class="lec-body">
          <div class="actions">
            ${(materials.all_compendiums || []).map(entry=>`<button class="btn small"
              data-open-pdf="${esc(entry.pdf_url)}" data-open-title="${esc(entry.title)}">
              ${esc(entry.title)}（${esc(entry.kind_label || "")}）</button>`).join("")
              || `<span class="meta">暂无合订本；可在「笔记」页上传或装订。</span>`}
          </div>
          <div class="actions">
            <button class="btn ghost small" data-tab-jump="notes">打开笔记 / 合订本阅读器</button>
            <button class="btn ghost small" data-tab-jump="board">看板检索全部知识砖</button>
          </div>
        </div></details>
      </div>`;
    box.innerHTML = html;
    F.renderMath(box);
    bindFocusCommon(box, panel);
    bindTabButtons(box);
    bindCodingBoardEvents(panel, box, slug, board);
  }

  function bindCodingBoardEvents(panel, box, slug, board){
    box.querySelectorAll("[data-coding-mock]").forEach(btn=>{
      btn.onclick = ()=>generateCodingPaper(panel, slug, {limit: 4, duration: 90});
    });
    box.querySelectorAll("[data-coding-tier]").forEach(btn=>{
      btn.onclick = ()=>{
        const tier = Number(btn.dataset.codingTier);
        const info = (board.tiers || []).find(row=>Number(row.tier) === tier);
        if(!info || !Number(info.count || 0)){ F.toast("该档暂无题目"); return; }
        generateCodingPaper(panel, slug, {limit: 4, tier, duration: 45});
      };
    });
    box.querySelectorAll("[data-coding-weak]").forEach(btn=>{
      btn.onclick = ()=>generateCodingPaper(panel, slug, {limit: 4, weak: true, duration: 60});
    });
    box.querySelectorAll("[data-coding-hints]").forEach(btn=>{
      btn.onclick = ()=>{
        HINTS_OPEN[slug] = !HINTS_OPEN[slug];
        renderSprint(panel);
      };
    });
    box.querySelectorAll("[data-coding-mark]").forEach(btn=>{
      btn.onclick = async ()=>{
        try{
          await F.action("coding.mark", {course: slug,
            problem_id: btn.dataset.codingMark, state: btn.dataset.codingState});
          F.toast("题型状态已更新");
          await loadCodingBoard(panel, slug, true);
        }catch(err){ F.toast(err.message); }
      };
    });
    box.querySelectorAll("[data-oj-hint]").forEach(btn=>{
      btn.onclick = async ()=>{
        const qid = btn.dataset.ojHint;
        try{
          const data = await F.action("exam.hint", {course: slug,
            question_id: qid, level: Number(btn.dataset.ojLevel)});
          const target = Array.from(box.querySelectorAll("[data-oj-hint-box]"))
            .find(node=>node.dataset.ojHintBox === qid);
          if(target){
            target.innerHTML = `<b>提示 ${data.level}/3</b>` +
              F.mdToHtml(data.hint || "（空）");
            F.renderMath(target);
          }
        }catch(err){ F.toast(err.message); }
      };
    });
    box.querySelectorAll("[data-rc-verdict]").forEach(btn=>{
      btn.onclick = async ()=>{
        const type = btn.dataset.rcType;
        const id = btn.dataset.rcId;
        const current = ((board.root_cause || {}).root_causes || {})[`${type}:${id}`] || {};
        const verdict = current.verdict === btn.dataset.rcVerdict ? "" : btn.dataset.rcVerdict;
        try{
          await F.action("coding.rootcause", {course: slug, target_type: type,
            target_id: id, verdict, tags: current.tags || []});
          await loadCodingBoard(panel, slug, true);
        }catch(err){ F.toast(err.message); }
      };
    });
    box.querySelectorAll("[data-rc-tag]").forEach(btn=>{
      btn.onclick = async ()=>{
        const type = btn.dataset.rcType;
        const id = btn.dataset.rcId;
        const current = ((board.root_cause || {}).root_causes || {})[`${type}:${id}`] || {};
        const tags = (current.tags || []).slice();
        const tag = btn.dataset.rcTag;
        const index = tags.indexOf(tag);
        if(index >= 0) tags.splice(index, 1); else tags.push(tag);
        try{
          await F.action("coding.rootcause", {course: slug, target_type: type,
            target_id: id, verdict: current.verdict || "", tags});
          await loadCodingBoard(panel, slug, true);
        }catch(err){ F.toast(err.message); }
      };
    });
    box.querySelectorAll("[data-open-pdf]").forEach(btn=>{
      btn.onclick = ()=>{
        const url = btn.dataset.openPdf;
        if(!url){ F.toast("该条目没有可打开的 PDF"); return; }
        if(F.openPdf) F.openPdf(url, btn.dataset.openTitle || "PDF");
        else window.open(url, "_blank", "noopener");
      };
    });
  }

  function codingQuestionCard(question, index){
    const qid = String(question.question_id || "");
    const id = safeId(qid);
    return `<div class="item exam-question" data-qid="${esc(qid)}">
      <div class="title">${index + 1}. ${question.tier_label ? `[${esc(question.tier_label)}] ` : ""}${mdInline(question.title)}（${question.points} 分）</div>
      <div class="meta">${esc(qid)} · ${esc(question.bucket || question.chapter || "")} ·
        难度 ${question.difficulty}${question.hint_count ? " · 提示 " + question.hint_count + "/3" : ""}</div>
      ${question.stem_md ? `<div class="md question-stem">${F.mdToHtml(question.stem_md)}</div>` : ""}
      <div class="actions">
        ${[1, 2, 3].map(level=>`<button class="btn small" data-coding-hint="${esc(qid)}"
          data-level="${level}">提示 ${level}</button>`).join("")}
        <button class="btn small" data-coding-grade="${esc(qid)}"
          data-result="wrong" style="color:var(--red)">答错</button>
        <button class="btn small" data-coding-grade="${esc(qid)}"
          data-result="correct" style="color:var(--green)">答对</button>
      </div>
      <div class="md exam-hint" id="sp-coding-hint-${id}"></div>
    </div>`;
  }

  async function generateCodingPaper(panel, slug, options){
    const target = panel.querySelector("#sp-coding-paper");
    if(target) target.innerHTML = `<div class="empty">组卷中…</div>`;
    const args = {course: slug, mode: "oj",
      limit: Number(options.limit || 4), weak: Boolean(options.weak)};
    if(options.tier) args.tags = [`t${options.tier}`];
    if(options.duration) args.duration = Number(options.duration);
    try{
      const result = await F.action("exam.paper", args);
      const paper = result && result.paper;
      if(!paper){ F.toast("组卷结果为空"); return; }
      renderCodingPaper(panel, slug, paper);
    }catch(err){
      if(target) target.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
    }
  }

  function renderCodingPaper(panel, slug, paper){
    const box = panel.querySelector("#sp-coding-paper");
    if(!box) return;
    box.innerHTML = `<div class="sec-title">${esc(paper.exam_id)} · 限时 ${paper.duration_min} 分钟
        ${paper.filters && paper.filters.weak ? "· 薄弱靶向" : ""}</div>
      ${(paper.questions || []).map((question, index)=>codingQuestionCard(question, index)).join("")}`;
    F.renderMath(box);
    box.querySelectorAll("[data-coding-hint]").forEach(btn=>{
      btn.onclick = async ()=>{
        try{
          const data = await F.action("exam.hint", {course: slug,
            question_id: btn.dataset.codingHint, level: Number(btn.dataset.level)});
          const target = document.getElementById("sp-coding-hint-" + safeId(btn.dataset.codingHint));
          if(target){
            target.innerHTML = `<b>提示 ${data.level}/3</b>` + F.mdToHtml(data.hint || "（空）");
            F.renderMath(target);
          }
        }catch(err){ F.toast(err.message); }
      };
    });
    box.querySelectorAll("[data-coding-grade]").forEach(btn=>{
      btn.onclick = async ()=>{
        try{
          await F.action("exam.grade", {course: slug,
            question_id: btn.dataset.codingGrade, result: btn.dataset.result});
          F.toast("已记录答题结果");
          await loadCodingBoard(panel, slug, true);
        }catch(err){ F.toast(err.message); }
      };
    });
  }

  function independentResourceLink(resource){
    const url = String((resource && resource.url) || "");
    const label = esc((resource && resource.label) || url);
    if(/^https?:\/\//i.test(url) || url.startsWith("/")){
      return `<a class="btn small" href="${esc(url)}" target="_blank" rel="noreferrer">${label}</a>`;
    }
    return `<span class="btn small" style="cursor:default">${label}</span>`;
  }

  function renderIndependentFocus(panel, box, card){
    if(!card){
      box.innerHTML = `<div class="empty">独立备考卡片不存在。</div>`;
      return;
    }
    const independent = card.independent || {};
    const checklist = independent.checklist || [];
    const resources = independent.resources || [];
    const compendiums = card.compendiums || [];
    box.innerHTML = `<div class="sprint-head">
        <b>${esc(card.name)}</b> ${badge("blue", "独立备考")}
        ${modeSelect(card.slug, "independent")}
        <button class="btn ghost small" id="sp-exit-focus">返回全部课程</button></div>
      <div class="sprint-card">
        <div class="scc-hd"><b>考试倒计时</b>
          <span class="meta">${esc(examDateText(card) || "未设置考试日期")} ·
            ${esc(examCountdownText(card))}</span></div>
        <div class="meta">考课分离：不展示知识砖掌握度、不计入砖块总数分母、不强推课堂笔记翻卡。</div>
      </div>
      <div class="sprint-card">
        <div class="scc-hd"><b>自主备考清单</b>
          <span class="meta">按实际考型自填勾选 · 已完成 ${checklist.filter(item=>item.done).length}/${checklist.length}</span></div>
        <div class="toolbar">
          <input id="sp-ind-checklist-input" placeholder="新增一条自主备考事项（按实际考型自填）" style="flex:1;min-width:220px">
          <button class="btn primary small" id="sp-ind-checklist-add">添加</button>
        </div>
        <div id="sp-ind-checklist">
          ${checklist.map(item=>`<div class="item" style="display:flex;gap:6px;align-items:center;margin:4px 0">
            <input type="checkbox" data-ind-toggle="${esc(item.id)}" ${item.done ? "checked" : ""}>
            <span style="${item.done ? "text-decoration:line-through;opacity:.65" : ""};flex:1">${esc(item.text)}</span>
            <button class="btn ghost small" data-ind-remove="${esc(item.id)}">删除</button>
          </div>`).join("") || `<div class="empty">还没有自主备考事项，在上方输入后回车或点「添加」。</div>`}
        </div>
      </div>
      <div class="sprint-card">
        <div class="scc-hd"><b>资料 / 链接直达</b>
          <span class="meta">留空即可配置，只显示已存在的合订本与你填写的入口</span></div>
        <div class="toolbar">
          <input id="sp-ind-res-label" placeholder="资料名称" style="min-width:140px">
          <input id="sp-ind-res-url" placeholder="链接或站内路径（可留空）" style="flex:1;min-width:200px">
          <button class="btn primary small" id="sp-ind-res-add">添加入口</button>
        </div>
        <div class="actions">
          ${resources.map(res=>`<span style="display:inline-flex;gap:4px;align-items:center">
            ${independentResourceLink(res)}
            <button class="btn ghost small" data-ind-res-remove="${esc(res.id)}">×</button></span>`).join("")}
        </div>
        <div class="sec-title">已有合订本与资料</div>
        <div class="actions">
          ${compendiums.map(entry=>`<button class="btn small" data-open-pdf="${esc(entry.pdf_url)}"
            data-open-title="${esc(entry.title)}">${esc(entry.title)}${entry.page_count ? `（${entry.page_count} 页）` : ""}</button>`).join("")
            || `<span class="meta">该空间暂无合订本；可到「笔记」页上传或装订。</span>`}
        </div>
        <div class="actions">
          <button class="btn primary small" data-tab-jump="notes">打开笔记 / 合订本与全文检索</button>
          <button class="btn ghost small" data-tab-jump="board">打开看板</button>
        </div>
      </div>`;
    bindFocusCommon(box, panel);
    bindTabButtons(box);
    const applyPayload = payload=>{
      const stored = independentCard(card.slug);
      if(stored && payload){
        stored.independent = {checklist: payload.checklist || [],
          resources: payload.resources || []};
      }
      renderAll(panel);
    };
    const addBtn = box.querySelector("#sp-ind-checklist-add");
    const input = box.querySelector("#sp-ind-checklist-input");
    const addItem = async ()=>{
      const text = (input && input.value || "").trim();
      if(!text){ F.toast("请填写备考事项"); return; }
      try{
        const data = await F.action("independent.checklist", {course: card.slug,
          op: "add", text});
        applyPayload(data);
      }catch(err){ F.toast(err.message); }
    };
    if(addBtn) addBtn.onclick = addItem;
    if(input) input.onkeydown = ev=>{ if(ev.key === "Enter"){ ev.preventDefault(); addItem(); } };
    box.querySelectorAll("[data-ind-toggle]").forEach(chk=>{
      chk.onchange = async ()=>{
        try{
          const data = await F.action("independent.checklist", {course: card.slug,
            op: "toggle", id: chk.dataset.indToggle, done: chk.checked});
          applyPayload(data);
        }catch(err){ F.toast(err.message); }
      };
    });
    box.querySelectorAll("[data-ind-remove]").forEach(btn=>{
      btn.onclick = async ()=>{
        try{
          const data = await F.action("independent.checklist", {course: card.slug,
            op: "remove", id: btn.dataset.indRemove});
          applyPayload(data);
        }catch(err){ F.toast(err.message); }
      };
    });
    const resAdd = box.querySelector("#sp-ind-res-add");
    if(resAdd) resAdd.onclick = async ()=>{
      const labelInput = box.querySelector("#sp-ind-res-label");
      const urlInput = box.querySelector("#sp-ind-res-url");
      const label = (labelInput && labelInput.value || "").trim();
      const url = (urlInput && urlInput.value || "").trim();
      if(!label && !url){ F.toast("资料名称与链接至少填写一项"); return; }
      try{
        const data = await F.action("independent.resource", {course: card.slug,
          op: "add", label, url});
        applyPayload(data);
      }catch(err){ F.toast(err.message); }
    };
    box.querySelectorAll("[data-ind-res-remove]").forEach(btn=>{
      btn.onclick = async ()=>{
        try{
          const data = await F.action("independent.resource", {course: card.slug,
            op: "remove", id: btn.dataset.indResRemove});
          applyPayload(data);
        }catch(err){ F.toast(err.message); }
      };
    });
    box.querySelectorAll("[data-open-pdf]").forEach(btn=>{
      btn.onclick = ()=>{
        const url = btn.dataset.openPdf;
        if(!url){ F.toast("该条目没有可打开的 PDF"); return; }
        if(F.openPdf) F.openPdf(url, btn.dataset.openTitle || "PDF");
        else window.open(url, "_blank", "noopener");
      };
    });
  }

  function syncRecallCardVisibility(){
    const card = (LAST_PANEL && LAST_PANEL.querySelector("#sp-recall-card")) ||
      document.getElementById("sp-recall-card");
    const sprint = (LAST_PANEL && LAST_PANEL.querySelector("#sp-sprint")) ||
      document.getElementById("sp-sprint");
    const hide = !!(focusCourse && DRILL.active && DRILL.slug === focusCourse);
    if(card){
      card.hidden = hide;
      card.style.display = hide ? "none" : "";
    }
    const shell = sprint && sprint.closest ? sprint.closest(".card") : null;
    if(shell) shell.classList.toggle("sp-drill-focus", hide);
  }

  function renderSprint(panel){
    syncRecallCardVisibility();
    const box = panel.querySelector("#sp-sprint");
    if(!box) return;
    const courses = SPRINT.courses || [];
    const independent = MODES.independent || [];
    const exempt = (MODES.courses || [])
      .filter(row=>row.review_mode === "none");
    if(!focusCourse){
      if(!courses.length && !independent.length && !exempt.length){
        box.innerHTML = `<div class="empty">还没有知识砖。先到「空间与资料」导入讲义，或打开 Note Studio 生成笔记。
          <div class="empty-actions">${F.emptyButton("spaces", "去导入资料", true)}</div></div>`;
        F.bindEmptyActions(box);
        return;
      }
      box.innerHTML = renderCourseCards(courses) + renderIndependentCards(independent)
        + renderExemptCards(exempt);
      box.querySelectorAll("[data-focus]").forEach(btn=>{
        btn.onclick = ()=>focusOn(panel, btn.dataset.focus);
      });
      bindFocusCommon(box, panel);
      return;
    }
    const mode = modeOf(focusCourse);
    if(DRILL.active){
      if(DRILL.slug === focusCourse){ renderDrill(panel, box); return; }
      DRILL.active = false;
    }
    if(mode === "independent"){
      renderIndependentFocus(panel, box, independentCard(focusCourse));
      return;
    }
    const course = courses.find(item=>item.slug === focusCourse);
    if(mode === "coding"){
      renderCodingFocus(panel, box, course || {slug: focusCourse});
      return;
    }
    if(!course){
      box.innerHTML = `<div class="empty">课程不存在或已移除。</div>`;
      return;
    }
    if(mode === "memorization"){
      renderMemorizationFocus(panel, box, course);
      return;
    }
    renderWrittenFocus(panel, box, course);
  }

  function renderRecall(panel){
    const box = panel.querySelector("#sp-recall");
    if(!box) return;
    const mode = focusCourse ? modeOf(focusCourse) : "";
    if(mode === "independent"){
      box.innerHTML = `<div class="empty">独立备考模式不展示知识砖掌握度与课堂笔记翻卡；请使用上方考前卡片，合订本与全文检索在「笔记」页保留。</div>`;
      return;
    }
    if(mode === "coding"){
      box.innerHTML = `<div class="empty">机试看板为主视角；知识砖抽背作为备用入口，可在「看板」「笔记」检索全部资料。</div>`;
      return;
    }
    if(mode === "written"){
      box.innerHTML = `<div class="empty">笔试主线的知识库查阅（Recall 队列 / 搜索 / 红黄筛选 / CheatSheet / 讲义合订本）已并入上方课程视图的折叠面板。</div>`;
      return;
    }
    const memWeak = mode === "memorization" && !!MEM_WEAK[focusCourse];
    let due = (RECALL.due || []).filter(row=>!focusCourse || row.course === focusCourse);
    let newCards = [];
    if(mode === "memorization" && queue.course === focusCourse){
      const dueIds = new Set(due.map(row=>row.brick_id));
      newCards = (queue.items || []).filter(item=>!dueIds.has(item.brick_id))
        .map(item=>Object.assign({}, item, {course: focusCourse,
          course_name: courseName(focusCourse)}));
    }
    let rows = due.concat(newCards);
    if(memWeak) rows = rows.filter(row=>["red", "yellow"].includes(row.status));
    const upcoming = (RECALL.upcoming || [])
      .filter(row=>!focusCourse || row.course === focusCourse);
    const shownDue = rows.slice(0, recallShown);
    const row = item => renderCard({slug: item.course || focusCourse}, item,
      {memorization: mode === "memorization"});
    const dueTitle = mode === "memorization"
      ? (memWeak ? "抽背翻卡 · 红/黄重练" : "抽背翻卡（先测后看 · 到期/薄弱 + 新卡）")
      : "到期 / 薄弱";
    box.innerHTML = `<div class="sec-title">${dueTitle}（${rows.length}）</div>
      ${shownDue.map(row).join("") || `<div class="empty">${memWeak ? "当前没有红/黄砖块" : "没有到期砖块"}</div>`}
      ${rows.length > shownDue.length ? `<div class="batch-bar">
        <button class="btn small" id="sp-recall-more">加载更多</button>
        <span class="meta">已显示 ${shownDue.length}/${rows.length}</span></div>` : ""}
      ${(memWeak || mode === "memorization") ? "" : `<div class="sec-title">未来 7 天（${upcoming.length}）</div>
      ${upcoming.map(row).join("") || `<div class="empty">暂无排期</div>`}`}`;
    F.renderMath(box);
    bindMarks(box, ()=>refreshAfterMark(panel));
    bindCardToggles(box);
    const more = box.querySelector("#sp-recall-more");
    if(more) more.onclick = ()=>{ recallShown += RECALL_BATCH; renderRecall(panel); };
  }

  function renderAll(panel){
    renderPills(panel);
    renderSprint(panel);
    renderRecall(panel);
  }

  async function loadQueue(panel, reset){
    if(!focusCourse || queue.loading) return;
    if(reset){
      queue = {course: "", items: [], total: 0, hasMore: false, loading: false};
    }
    queue.loading = true;
    renderSprint(panel);
    try{
      const data = await F.api(`/api/sprint?course=${encodeURIComponent(focusCourse)}` +
        `&offset=${queue.items.length}&limit=${PAGE_SIZE}`);
      const course = (data.courses || [])[0];
      if(course){
        queue.items = queue.items.concat(course.items || []);
        queue.total = Number(course.queue_total || queue.items.length);
        queue.hasMore = Boolean(course.has_more);
      }else{
        queue.hasMore = false;
      }
      queue.course = focusCourse;
    }catch(err){ F.toast(err.message); }
    finally{
      queue.loading = false;
      renderSprint(panel);
      if(focusCourse && modeOf(focusCourse) === "memorization") renderRecall(panel);
    }
  }

  async function loadCodingBoard(panel, slug, force){
    if(!slug) return;
    const current = CODING[slug];
    if(!force && current) return;
    CODING[slug] = {loading: true};
    if(focusCourse === slug) renderSprint(panel);
    try{
      CODING[slug] = await F.api(`/api/coding_board?course=${encodeURIComponent(slug)}`);
    }catch(err){
      CODING[slug] = {error: err.message};
    }finally{
      if(focusCourse === slug) renderSprint(panel);
    }
  }

  async function refreshAfterMark(panel){
    await load(panel);
    if(focusCourse && modeOf(focusCourse) === "written"){
      loadDrillMeta(panel, focusCourse);
      if(LIB_OPEN[focusCourse]) loadQueue(panel, true);
    }
    if(focusCourse && modeOf(focusCourse) === "memorization"){
      loadQueue(panel, true);
    }
  }

  async function load(panel){
    try{
      const [sprint, recall, modes] = await Promise.all([
        F.api("/api/sprint"), F.api("/api/recall"),
        F.api("/api/review_modes").catch(()=>({
          modes: DEFAULT_MODES, labels: {}, courses: [], independent: []}))]);
      SPRINT = sprint || {courses: []};
      RECALL = recall || {due: [], upcoming: []};
      MODES = modes || {modes: DEFAULT_MODES, labels: {},
        courses: [], independent: []};
      if(focusCourse && !(SPRINT.courses || []).some(item=>item.slug === focusCourse)
          && !(MODES.independent || []).some(item=>item.slug === focusCourse)){
        focusCourse = "";
      }
      renderAll(panel);
      if(focusCourse && modeOf(focusCourse) === "written"){
        loadDrillMeta(panel, focusCourse);
      }
      if(focusCourse && modeOf(focusCourse) === "memorization"){
        loadQueue(panel, true);
      }
      if(focusCourse && modeOf(focusCourse) === "coding"){
        loadCodingBoard(panel, focusCourse, true);
      }
    }catch(err){
      const box = panel.querySelector("#sp-recall");
      if(box) box.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
    }
  }

  F.openRecallCourse = function(slug){
    focusCourse = String(slug || "");
    if(LAST_PANEL){
      if(LAST_PANEL.querySelector("#sp-sprint")) focusOn(LAST_PANEL, focusCourse);
      else load(LAST_PANEL);
    }
  };

  document.addEventListener("keydown", onDrillKeydown);

  F.registerTab("recall", function(panel){
    LAST_PANEL = panel;
    if(!panel.querySelector("#sp-sprint")) skeleton(panel);
    load(panel);
  });
})();