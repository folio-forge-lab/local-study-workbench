/* Study Pack · 复习：按 review_mode 定制的课程视图（笔试 / 抽背 / 机试 / 独立备考）。 */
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
  let SPRINT = {courses: []};
  let RECALL = {due: [], upcoming: []};
  let MODES = {modes: DEFAULT_MODES, labels: {}, courses: [], independent: []};
  let CODING = {};
  let HINTS_OPEN = {};
  let focusCourse = "";
  let LAST_PANEL = null;
  let queue = {course: "", items: [], total: 0, hasMore: false, loading: false};
  let recallShown = RECALL_BATCH;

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
        btn.textContent = open ? "收起内容" : "展开内容";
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
      <div class="card">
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
    renderAll(panel);
    const mode = modeOf(focusCourse);
    if(focusCourse && mode === "written") loadQueue(panel, true);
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
        : mode === "memorization" ? "开始抽背" : "开始冲刺";
      if(mode === "coding"){
        return `<div class="sprint-card course-summary">
          <div class="scc-hd"><b>${esc(course.name)}</b>
            ${badge("blue", "机试靶向")}
            <span class="meta">机试看板为主视角 · 知识砖 ${total} 块保留备查</span>
            <button class="btn small primary" data-focus="${esc(course.slug)}">${actionLabel}</button></div>
          ${course.warning ? `<div class="meta">${esc(course.warning)}</div>` : ""}
        </div>`;
      }
      return `<div class="sprint-card course-summary">
        <div class="scc-hd"><b>${esc(course.name)}</b>
          ${mode === "memorization" ? badge("amber", "抽背翻卡") : badge("slate", "笔试主线")}
          <span class="meta">${total} 块 · 生/红 ${counts.red || 0} / 模糊/黄 ${counts.yellow || 0}
            / 熟/绿 ${counts.green || 0} / 未评 ${counts.unrated || 0}</span>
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

  function renderCard(course, item){
    const body = item.body_md ? F.mdToHtml(item.body_md) : "";
    return `<div class="sprint-card">
      <div class="sp-ttl">${mdInline(item.title || item.brick_id)}</div>
      <div class="meta">${esc(item.brick_id)} · ${esc(item.kind_label || "砖块")}
        ${statusBadge(item.status, item.status_label)}
        ${item.due_at ? " · 到期 " + esc(String(item.due_at).slice(0, 16).replace("T", " ")) : ""}
        ${item.reason ? " · " + esc(reasonLabel(item.reason)) : ""}</div>
      ${body ? `<div class="md sprint-body">${body}</div>` : ""}
      <div class="actions">${body ? `<button class="btn ghost small" data-expand>展开内容</button>` : ""}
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

  function renderWrittenFocus(panel, box, course){
    if(queue.course !== focusCourse && !queue.loading) loadQueue(panel, true);
    const header = `<div class="sprint-head">
      <b>${esc(course.name)}</b> ${badge("blue", "笔试主线")}
      ${modeSelect(focusCourse, "written")}
      <span class="meta">队列 ${queue.total || course.queue_total || 0} 块 · 已显示 ${queue.items.length}</span>
      <button class="btn ghost small" id="sp-exit-focus">返回全部课程</button></div>`;
    const actions = `<div class="sprint-card">
      <div class="scc-hd"><b>笔试主线入口</b>
        <span class="meta">章节真题 / 推导模拟考 · 精简 CheatSheet · 讲义与合订本</span></div>
      <div class="actions">
        <button class="btn small primary" data-tab-jump="exam">章节真题 / 推导模考</button>
        <button class="btn small" data-written-cheatsheet="${esc(course.slug)}">精简 CheatSheet</button>
        <button class="btn small" data-tab-jump="notes">讲义 / 合订本</button>
      </div>
      <div class="meta">Recall 抽背作为辅助入口保留在下方复习队列。</div>
    </div>`;
    const cards = queue.items.map(item=>renderCard(course, item)).join("");
    const more = queue.hasMore
      ? `<button class="btn small" id="sp-more">${queue.loading ? "加载中…" : "加载下一批"}</button>`
      : (queue.items.length ? `<span class="meta">已显示全部队列</span>` : "");
    box.innerHTML = header + actions + (cards ||
      `<div class="empty">${esc(course.warning || "今天没有到期砖块")}</div>`) +
      `<div class="batch-bar"><span class="meta">每批 ${PAGE_SIZE} 张</span>${more}</div>`;
    F.renderMath(box);
    bindMarks(box, ()=>refreshAfterMark(panel));
    bindCardToggles(box);
    bindFocusCommon(box, panel);
    bindTabButtons(box);
    const cheat = box.querySelector("[data-written-cheatsheet]");
    if(cheat) cheat.onclick = ()=>openCheatsheet(panel, cheat.dataset.writtenCheatsheet);
    const moreBtn = box.querySelector("#sp-more");
    if(moreBtn) moreBtn.onclick = ()=>loadQueue(panel, false);
  }

  function renderMemorizationFocus(panel, box, course){
    const counts = course.counts || {};
    const green = Number(counts.green || 0);
    const yellow = Number(counts.yellow || 0);
    const red = Number(counts.red || 0);
    const unrated = Number(counts.unrated || 0);
    const total = green + yellow + red + unrated;
    const weak = red + yellow;
    box.innerHTML = `<div class="sprint-head">
        <b>${esc(course.name)}</b> ${badge("amber", "抽背翻卡")}
        ${modeSelect(course.slug, "memorization")}
        <span class="meta">生/红 ${red} · 模糊/黄 ${yellow} · 熟/绿 ${green} · 未评 ${unrated}</span>
        <button class="btn ghost small" id="sp-exit-focus">返回全部课程</button></div>
      <div class="sprint-card">
        <div class="scc-hd"><b>Recall 抽背翻卡</b>
          <span class="meta">共 ${total} 张 · 薄弱 ${weak} 张（生 + 模糊）</span>
          <button class="btn small primary" id="sp-weak-recall">薄弱抽背（${weak}）</button></div>
        ${distbar(counts)}
        <div class="sec-title" style="margin-top:8px">熟 · 绿 ${green}</div>
        <div class="sec-title">模糊 · 黄 ${yellow}</div>
        <div class="sec-title">生 · 红 ${red}</div>
        <div class="meta">下方「复习队列」即抽背翻卡队列；模考与公式区已弱化，可点顶部模式切换。</div>
      </div>`;
    bindFocusCommon(box, panel);
    const weakBtn = box.querySelector("#sp-weak-recall");
    if(weakBtn) weakBtn.onclick = ()=>{
      recallShown = RECALL_BATCH;
      renderRecall(panel);
      const target = panel.querySelector("#sp-recall");
      if(target) target.scrollIntoView({behavior: "smooth"});
    };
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

  function renderSprint(panel){
    const box = panel.querySelector("#sp-sprint");
    if(!box) return;
    const courses = SPRINT.courses || [];
    const independent = MODES.independent || [];
    if(!focusCourse){
      if(!courses.length && !independent.length){
        box.innerHTML = `<div class="empty">还没有知识砖。先到「空间与资料」导入讲义，或打开 Note Studio 生成笔记。
          <div class="empty-actions">${F.emptyButton("spaces", "去导入资料", true)}</div></div>`;
        F.bindEmptyActions(box);
        return;
      }
      box.innerHTML = renderCourseCards(courses) + renderIndependentCards(independent);
      box.querySelectorAll("[data-focus]").forEach(btn=>{
        btn.onclick = ()=>focusOn(panel, btn.dataset.focus);
      });
      return;
    }
    const mode = modeOf(focusCourse);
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
    const due = (RECALL.due || []).filter(row=>!focusCourse || row.course === focusCourse);
    const upcoming = (RECALL.upcoming || [])
      .filter(row=>!focusCourse || row.course === focusCourse);
    const shownDue = due.slice(0, recallShown);
    const row = item => `<div class="sprint-card recall-card">
      <div class="sp-ttl">${mdInline(item.title || item.brick_id)}</div>
      <div class="meta">${esc(item.course_name || item.course)} · ${esc(item.brick_id)} ·
        ${statusBadge(item.status, item.status_label)}
        ${item.due_at ? " · 到期 " + esc(String(item.due_at).slice(0, 16).replace("T", " ")) : ""}
        ${item.wrong_count ? " · 错 " + item.wrong_count : ""}</div>
      ${item.body_md ? `<div class="md sprint-body">${F.mdToHtml(item.body_md)}</div>` : ""}
      <div class="actions">${item.body_md ? `<button class="btn ghost small" data-expand>展开内容</button>` : ""}
        ${markButtonList(item.course, item.brick_id)}</div>
    </div>`;
    const dueTitle = mode === "memorization" ? "抽背翻卡（到期 / 薄弱）" : "到期 / 薄弱";
    box.innerHTML = `<div class="sec-title">${dueTitle}（${due.length}）</div>
      ${shownDue.map(row).join("") || `<div class="empty">没有到期砖块</div>`}
      ${due.length > shownDue.length ? `<div class="batch-bar">
        <button class="btn small" id="sp-recall-more">加载更多</button>
        <span class="meta">已显示 ${shownDue.length}/${due.length}</span></div>` : ""}
      <div class="sec-title">未来 7 天（${upcoming.length}）</div>
      ${upcoming.map(row).join("") || `<div class="empty">暂无排期</div>`}`;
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
    if(focusCourse) loadQueue(panel, true);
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
      if(focusCourse && modeOf(focusCourse) === "written") loadQueue(panel, true);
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

  F.registerTab("recall", function(panel){
    LAST_PANEL = panel;
    if(!panel.querySelector("#sp-sprint")) skeleton(panel);
    load(panel);
  });
})();
