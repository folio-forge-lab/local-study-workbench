/* Study Pack · 复习：题驱动课程视图（笔试做题检漏 / 抽背先测后看 / 机试 / 独立备考）。 */
(function(){
  const F = window.FolioForge;
  const RT = (F && F.richText) || {
    esc: v => F.esc(v),
    mdInline: t => (F && F.mdInline ? F.mdInline(t || "") : F.esc(t)),
    mdToHtml: s => (F && F.mdToHtml ? F.mdToHtml(s || "") : F.esc(s)),
    renderMath: el => { if(F && F.renderMath) F.renderMath(el); },
  };
  const PAGE_SIZE = 18;
  const RECALL_BATCH = 20;
  const TRACKED_MODES = ["written", "memorization", "coding"];
  const DRILL_BOOK = {"advanced-math-b1": "高数B·基础", "math-analysis-1": "数分·提高"};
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
  let LIB_OPEN = {};
  let LIB_Q = {};
  let LIB_WEAK = {};
  let MEM_WEAK = {};
  let BASKET_SUB_DONE = false;
  let focusCardIdx = -1;
  let kbdHelpOpen = false;
  let RECALL_KEYBOUND = false;
  let SHOW_ARCHIVED = false;
  let ACTIVE_VIEW = "practice";
  let RECALL_DATA_LOADED = false;
  const STUDY_SCRIPT_PROMISES = {};

  function archiveQuery(){
    return SHOW_ARCHIVED ? "?include_archived=1" : "";
  }

  function archiveBadge(course){
    if(!course) return "";
    if(course.archived){
      if(course.review_active){
        return course.inherited_from
          ? badge("blue", "复习已激活") + " " + badge("slate", "沿用主课归档")
          : badge("blue", "复习已激活");
      }
      const mark = badge("slate", course.auto_archived ? "已考完 · 自动归档" : "已结课 / 归档");
      return course.inherited_from ? mark + " " + badge("slate", "沿用主课归档") : mark;
    }
    if(course.inherited_from) return badge("slate", "沿用主课归档");
    return "";
  }

  function archiveControls(course){
    if(!course || !course.slug) return "";
    const slug = esc(course.slug);
    const parts = [];
    if(course.evergreen) parts.push(badge("amber", "常青参考"));
    if(course.archived){
      parts.push(`<button class="btn small" data-archive-action="reactivate"
        data-course="${slug}" title="写入 review_active 显式标记，不会被自动过期兜底再次隐藏">重新激活复习</button>`);
    }else{
      parts.push(`<button class="btn ghost small" data-archive-action="complete"
        data-course="${slug}" title="退出主动推送与默认活跃队列，历史笔记/砖块/错题完整保留">标记已考完</button>`);
    }
    parts.push(`<button class="btn ghost small" data-archive-action="evergreen"
      data-course="${slug}">${course.evergreen ? "取消常青" : "设为常青"}</button>`);
    return parts.join("");
  }

  function bindArchiveControls(root, panel){
    root.querySelectorAll("[data-archive-action]").forEach(btn=>{
      btn.onclick = async (ev)=>{
        if(ev && ev.stopPropagation) ev.stopPropagation();
        const action = btn.dataset.archiveAction;
        const slug = btn.dataset.course;
        if(!slug) return;
        try{
          if(action === "complete"){
            await F.action("course.complete", {course: slug});
            F.toast("已标记为已考完：已退出主动推送与默认活跃队列");
          }else if(action === "reactivate"){
            await F.action("course.reactivate", {course: slug});
            F.toast("已重新激活复习：" + slug);
          }else{
            await F.action("course.evergreen", {course: slug});
            F.toast("已更新常青参考标签");
          }
          await load(panel);
        }catch(err){
          F.toast(err && err.message ? err.message : "操作失败");
          await load(panel);
        }
      };
    });
  }

  function syncArchiveToggle(panel){
    const btn = panel && panel.querySelector("#sp-archive-toggle");
    if(!btn) return;
    btn.classList.toggle("active", SHOW_ARCHIVED);
    btn.setAttribute("aria-pressed", SHOW_ARCHIVED ? "true" : "false");
    btn.textContent = SHOW_ARCHIVED ? "返回活跃备考" : "已结课 / 归档";
  }

  function isTypingTarget(target){
    if(!target) return false;
    const tag = String(target.tagName || "").toLowerCase();
    if(tag === "input" || tag === "textarea" || tag === "select" ||
       !!target.isContentEditable) return true;
    return Boolean(target.closest && target.closest("input, textarea, select, [contenteditable]"));
  }
  function hasOpenModal(){
    if(document.body.classList.contains("drawer-open")) return true;
    const m = document.getElementById("modal-mask");
    if(m && (m.classList.contains("show") || m.classList.contains("open"))) return true;
    return Boolean(document.querySelector(".nt-modal-mask"));
  }
  function visibleRecallCards(panel){
    if(!panel) return [];
    return Array.from(panel.querySelectorAll("#sp-recall .sprint-card[data-brick-id], #sp-lib-queue .sprint-card[data-brick-id]"));
  }
  function applyRecallCardFocus(panel, shouldScroll){
    const cards = visibleRecallCards(panel);
    if(!cards.length){ focusCardIdx = -1; return null; }
    if(focusCardIdx >= cards.length) focusCardIdx = cards.length - 1;
    cards.forEach((el, idx)=>el.classList.toggle("sp-card-focus", idx === focusCardIdx));
    const active = focusCardIdx >= 0 ? cards[focusCardIdx] : null;
    if(shouldScroll && active && active.scrollIntoView){
      try{ active.scrollIntoView({block: "nearest", behavior: "smooth"}); }
      catch(e){ active.scrollIntoView(); }
    }
    return active;
  }
  function stepRecallCard(panel, delta){
    const cards = visibleRecallCards(panel);
    if(!cards.length) return;
    if(focusCardIdx < 0) focusCardIdx = delta >= 0 ? 0 : cards.length - 1;
    else focusCardIdx = Math.max(0, Math.min(cards.length - 1, focusCardIdx + delta));
    applyRecallCardFocus(panel, true);
  }
  function focusedRecallCard(panel){
    const cards = visibleRecallCards(panel);
    if(!cards.length) return null;
    if(focusCardIdx < 0){ focusCardIdx = 0; applyRecallCardFocus(panel, false); }
    return cards[focusCardIdx] || null;
  }
  function toggleRecallHelp(panel){
    kbdHelpOpen = !kbdHelpOpen;
    if(panel) renderRecall(panel);
  }
  function onRecallKeydown(ev){
    const panel = LAST_PANEL;
    if(!panel || !panel.classList.contains("active")) return;
    if(ACTIVE_VIEW !== "practice") return;
    if(window.FolioForgeKpReader && window.FolioForgeKpReader.isActive()) return;
    if(window.FolioForgeDrill && window.FolioForgeDrill.isActive()) return;
    if(ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if(isTypingTarget(ev.target)) return;
    if(hasOpenModal()) return;
    const key = String(ev.key || "");
    if(key === "?" || (ev.shiftKey && key === "/")){
      ev.preventDefault();
      toggleRecallHelp(panel);
      return;
    }
    if(key === "Escape" && kbdHelpOpen){
      ev.preventDefault();
      kbdHelpOpen = false;
      renderRecall(panel);
      return;
    }
    if(key === "j" || key === "J" || key === "ArrowDown"){
      const cards = visibleRecallCards(panel);
      if(!cards.length) return;
      ev.preventDefault();
      stepRecallCard(panel, 1);
      return;
    }
    if(key === "k" || key === "K" || key === "ArrowUp"){
      const cards = visibleRecallCards(panel);
      if(!cards.length) return;
      ev.preventDefault();
      stepRecallCard(panel, -1);
      return;
    }
    if(ev.code === "Space" || key === " " || key === "Spacebar"){
      const tgt = ev.target;
      if(tgt && tgt.closest && tgt.closest("button, a[href], summary")) return;
      const card = focusedRecallCard(panel);
      if(!card) return;
      ev.preventDefault();
      const expand = card.querySelector("[data-expand]");
      if(expand) expand.click();
      return;
    }
    if(key === "m" || key === "M"){
      const card = focusedRecallCard(panel);
      const btn = card && (card.querySelector('[data-mark="good"]') || card.querySelector("[data-mark]"));
      if(!btn) return;
      ev.preventDefault();
      btn.click();
      return;
    }
    if(key === "b" || key === "B"){
      const card = focusedRecallCard(panel);
      if(!card) return;
      ev.preventDefault();
      const btn = card.querySelector("[data-basket-toggle]");
      if(btn){ btn.click(); return; }
      ensureSharedBasket(()=>{
        const bApi = window.FolioForgeExamBasket;
        const cMod = window.FolioForgeItemCard;
        if(!bApi) return;
        const res = bApi.toggle({
          item_id: card.dataset.brickId || "",
          kind: card.dataset.brickKind || "brick",
          course: card.dataset.course || focusCourse || "",
          title: card.dataset.brickTitle || card.dataset.brickId || "",
          source_stem: card.dataset.brickStem || "",
        });
        if(F && typeof F.toast === "function"){
          F.toast(res && res.inBasket ? "已加入组卷篮" : "已从组卷篮移出");
        }
        if(cMod) cMod.syncButtons(panel, bApi);
      });
    }
  }

  function ensureSharedBasket(cb){
    if(window.FolioForgeExamBasket && window.FolioForgeItemCard){
      window.FolioForgeExamBasket.init().catch(()=>{});
      if(cb) cb();
      return Promise.resolve();
    }
    if(!window.__spSharedModulesPromise){
      const ver = F && typeof F.pluginAssetVer === "function" ? F.pluginAssetVer("2.3.0") : "2.3.0";
      const loadJs = src => (F && typeof F.loadScript === "function"
        ? F.loadScript(src)
        : new Promise((resolve, reject)=>{
            const s = document.createElement("script");
            s.src = src; s.onload = resolve; s.onerror = reject;
            document.head.appendChild(s);
          }));
      window.__spSharedModulesPromise = loadJs("/plugin-assets/study_pack/web/shared/exam_basket.js?v=" + encodeURIComponent(ver))
        .then(()=>loadJs("/plugin-assets/study_pack/web/shared/item_card.js?v=" + encodeURIComponent(ver)))
        .then(()=>window.FolioForgeExamBasket && window.FolioForgeExamBasket.init().catch(()=>{}))
        .catch(()=>{ window.__spSharedModulesPromise = null; });
    }
    return window.__spSharedModulesPromise.then(()=>{ if(cb) cb(); });
  }

  function recallBasketPayload(courseSlug, item){
    return {
      item_id: (item && (item.brick_id || item.question_id)) || "",
      kind: (item && item.kind) || (item && item.brick_id ? "brick" : "question"),
      course: courseSlug || (item && item.course) || "",
      title: (item && (item.title || item.brick_id || item.question_id)) || "",
      source_stem: (item && (item.lecture_stem || item.bucket)) || "",
    };
  }

  function toastBasketBatch(res){
    if(!res) return;
    if(!res.added && res.limitReached){
      F.toast("组卷篮已达 100 题上限");
      return;
    }
    F.toast(`新增 ${res.added || 0} 题 / 已在篮中 ${res.skipped || 0} 题`);
  }

  function syncRecallBasketUi(box){
    ensureSharedBasket(()=>{
      const cardMod = window.FolioForgeItemCard;
      const basket = window.FolioForgeExamBasket;
      if(!cardMod || !basket || !box) return;
      box.querySelectorAll(".sprint-card[data-brick-id]").forEach(card=>{
        const actions = card.querySelector(".actions");
        if(actions && !actions.querySelector("[data-basket-toggle]")){
          actions.insertAdjacentHTML("beforeend", cardMod.basketToggleHtml({
            item_id: card.dataset.brickId || "",
            kind: card.dataset.brickKind || "brick",
            course: card.dataset.course || focusCourse || "",
            title: card.dataset.brickTitle || card.dataset.brickId || "",
            source_stem: card.dataset.brickStem || "",
          }, null, {basket, className: "btn small ghost"}));
        }
      });
      cardMod.bindBasketButtons(box, null, basket);
      cardMod.syncButtons(box, basket);
    });
  }

  const esc = value => RT.esc(value);
  const badge = (cls, text) => F.badge(cls, text);
  function mdInline(text){ return RT.mdInline(text || ""); }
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
        if(open) RT.renderMath(body);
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

  function normalizeStudyView(view){
    return view === "exam" || view === "board" ? view : "practice";
  }
  function currentStudyIntent(){
    const fromHost = typeof F.studyView === "function" ? F.studyView() : "";
    return normalizeStudyView(fromHost || ACTIVE_VIEW || "practice");
  }
  function setStudyIntent(view, course){
    if(typeof F.setStudyIntent === "function")
      F.setStudyIntent(normalizeStudyView(view), course);
  }
  function takeStudyCourse(){
    return typeof F.takeStudyCourse === "function"
      ? String(F.takeStudyCourse() || "") : "";
  }
  function syncStudyHash(view){
    try{
      const active = document.querySelector("#tabs .tab.active");
      if(active && active.dataset.tab === "recall"){
        const suffix = view === "exam" || view === "board" ? "/" + view : "";
        history.replaceState(null, "", (location.search || "") + "#recall" + suffix);
      }
    }catch(e){}
  }
  function applyStudyViewDom(panel, view){
    if(!panel) return;
    panel.querySelectorAll("#sp-view-switch [data-study-view]").forEach(btn=>{
      const active = btn.dataset.studyView === view;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
    panel.querySelectorAll("[data-study-pane]").forEach(pane=>{
      pane.hidden = pane.dataset.studyPane !== view;
    });
  }
  function loadStudySubviewScript(view){
    if(view === "exam" && typeof F.mountExam === "function")
      return Promise.resolve(F.mountExam);
    if(view === "board" && typeof F.mountBoard === "function")
      return Promise.resolve(F.mountBoard);
    const key = view === "exam" ? "exam" : "board";
    if(!STUDY_SCRIPT_PROMISES[key]){
      const ver = F && typeof F.pluginAssetVer === "function"
        ? F.pluginAssetVer("2.3.0") : "2.3.0";
      const src = "/plugin-assets/study_pack/web/" + key + ".js?v="
        + encodeURIComponent(ver);
      STUDY_SCRIPT_PROMISES[key] = (F && typeof F.loadScript === "function")
        ? F.loadScript(src)
        : new Promise((resolve, reject)=>{
            const tag = document.createElement("script");
            tag.src = src;
            tag.onload = resolve;
            tag.onerror = ()=>reject(new Error("组件加载失败：" + key));
            document.head.appendChild(tag);
          });
    }
    return STUDY_SCRIPT_PROMISES[key].then(()=>{
      const mount = key === "exam" ? F.mountExam : F.mountBoard;
      if(typeof mount !== "function")
        throw new Error(key === "exam" ? "模拟考试组件未就绪" : "掌握度看板组件未就绪");
      return mount;
    }).catch(err=>{
      delete STUDY_SCRIPT_PROMISES[key];
      throw err;
    });
  }
  function mountStudySubview(panel, view, course){
    const box = panel && panel.querySelector(
      view === "exam" ? "#sp-exam-mount" : "#sp-board-mount");
    if(!box) return Promise.resolve();
    return loadStudySubviewScript(view).then(mount=>{
      const opts = course && String(course).trim() ? {course: String(course).trim()} : {};
      mount(box, opts);
    }).catch(err=>{
      box.innerHTML = `<div class="card"><div class="empty">${esc(err.message)}</div></div>`;
    });
  }
  function setStudyView(panel, view, options){
    options = options || {};
    const target = normalizeStudyView(view);
    ACTIVE_VIEW = target;
    setStudyIntent(target);
    applyStudyViewDom(panel, target);
    syncStudyHash(target);
    if(target === "practice"){
      if(options.course) focusCourse = String(options.course || "");
      if(!RECALL_DATA_LOADED && panel && panel.querySelector("#sp-recall")){
        load(panel);
      }else if(panel && panel.querySelector("#sp-recall")){
        renderAll(panel);
      }
      if(focusCourse && modeOf(focusCourse) === "written" && window.FolioForgeDrill){
        (window.FolioForgeDrill.loadHome || window.FolioForgeDrill.loadMeta)(panel, focusCourse);
      }else if(focusCourse && modeOf(focusCourse) === "memorization"){
        loadQueue(panel, true);
      }else if(focusCourse && modeOf(focusCourse) === "coding"){
        loadCodingBoard(panel, focusCourse, true);
      }
      return Promise.resolve();
    }
    const course = options.course !== undefined
      ? String(options.course || "")
      : (target === "exam" ? String(focusCourse || "") : "");
    return mountStudySubview(panel, target, course);
  }

  function skeleton(panel){
    RECALL_DATA_LOADED = false;
    panel.innerHTML = `
      <div class="card sp-study-bar">
        <div class="sp-study-bar-hd">
          <div class="seg sp-study-switch" id="sp-view-switch" role="tablist" aria-label="复习子视图">
            <button type="button" data-study-view="practice" class="active" aria-pressed="true">做题与过知识点</button>
            <button type="button" data-study-view="exam" aria-pressed="false">模拟考试</button>
            <button type="button" data-study-view="board" aria-pressed="false">掌握度看板</button>
          </div>
          <span class="meta sp-study-hint">同一页承载做题、模考与掌握度看板</span>
        </div>
      </div>
      <div class="sp-study-pane" data-study-pane="practice">
        <div class="card">
          <div class="card-hd" id="sp-sprint-header"><h2>今日冲刺</h2><span class="badge blue">优先红 / 黄</span>
            <div class="actions" style="margin-left:auto">
              <button class="btn ghost small" id="sp-archive-toggle" type="button"
                aria-pressed="false" title="默认只展示当前活跃备考科目；切换后查看已结课/归档科目并重新激活复习">已结课 / 归档</button>
              <button class="btn small" id="sp-sprint-build">生成知识砖</button>
            </div></div>
          <div class="pill-row" id="sp-pills"><span class="hint">课程加载中…</span></div>
          <div id="sp-sprint"><div class="empty">加载中…</div></div>
        </div>
        <div class="card" id="sp-recall-card">
          <div class="card-hd"><h2>复习队列</h2><span class="badge">到期优先</span></div>
          <div id="sp-recall"><div class="empty">加载中…</div></div>
        </div>
      </div>
      <div class="sp-study-pane" data-study-pane="exam" hidden>
        <div id="sp-exam-mount"><div class="empty">加载模拟考试…</div></div>
      </div>
      <div class="sp-study-pane" data-study-pane="board" hidden>
        <div id="sp-board-mount"><div class="empty">加载掌握度看板…</div></div>
      </div>`;
    panel.querySelectorAll("#sp-view-switch [data-study-view]").forEach(btn=>{
      btn.onclick = ()=>setStudyView(panel, btn.dataset.studyView);
    });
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
    const archiveToggle = panel.querySelector("#sp-archive-toggle");
    if(archiveToggle){
      archiveToggle.onclick = async ()=>{
        SHOW_ARCHIVED = !SHOW_ARCHIVED;
        syncArchiveToggle(panel);
        if(!SHOW_ARCHIVED && focusCourse){
          const active = ((SPRINT.courses || []).some(c=>c.slug === focusCourse && !c.archived)) ||
            ((MODES.independent || []).some(c=>c.slug === focusCourse && !c.archived));
          if(!active) focusCourse = "";
        }
        focusCourse = SHOW_ARCHIVED ? focusCourse : "";
        await load(panel);
      };
    }
    syncArchiveToggle(panel);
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
        mode: course.review_mode || "written", counts: course.counts || {},
        drill_stats: course.drill_stats || {},
        archived: Boolean(course.archived), evergreen: Boolean(course.evergreen)})))
      .concat((MODES.independent || []).map(card=>({
        slug: card.slug, name: card.name, kind: "independent",
        mode: "independent", archived: Boolean(card.archived),
        evergreen: Boolean(card.evergreen)})));
    box.innerHTML = rows.map(row=>{
      const active = focusCourse === row.slug;
      if(row.kind === "independent"){
        return `<button class="pill ${active ? "active" : ""}" data-pill="${esc(row.slug)}">
          <span>${esc(row.name)}${row.archived ? " · 归档" : ""}${row.evergreen ? " · 常青" : ""}</span>
          <span class="pill-counts">考前</span>
        </button>`;
      }
      if(row.mode === "coding"){
        return `<button class="pill ${active ? "active" : ""}" data-pill="${esc(row.slug)}">
          <span>${esc(row.name)}${row.archived ? " · 归档" : ""}</span>
          <span class="pill-counts">${row.evergreen ? "常青" : "机试"}</span>
        </button>`;
      }
      const stats = row.drill_stats || {};
      const red = stats.wrong_open !== undefined
        ? Number(stats.wrong_open || 0) : Number((row.counts || {}).red || 0);
      const yellow = stats.review_kps_total !== undefined
        ? Number(stats.review_kps_total || 0) : Number((row.counts || {}).yellow || 0);
      const redLabel = stats.wrong_open !== undefined ? `错 ${red}` : `${red}`;
      const yellowLabel = stats.review_kps_total !== undefined ? `复 ${yellow}` : `${yellow}`;
      return `<button class="pill ${active ? "active" : ""}" data-pill="${esc(row.slug)}"
          title="本轮错题 / 待复盘知识点">
        <span>${esc(row.name)}${row.archived ? " · 归档" : ""}${row.evergreen ? " · 常青" : ""}</span>
        <span class="pill-counts"><i class="p-red" title="本轮错题">${esc(redLabel)}</i><i class="p-amber" title="待复盘知识点">${esc(yellowLabel)}</i></span>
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
    if(window.FolioForgeDrill) window.FolioForgeDrill.reset();
    renderAll(panel);
    const mode = modeOf(focusCourse);
    if(focusCourse && mode === "written" && window.FolioForgeDrill)
      (window.FolioForgeDrill.loadHome || window.FolioForgeDrill.loadMeta)(panel, focusCourse);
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
            ${badge("blue", "机试靶向")} ${archiveBadge(course)}
            <span class="meta">机试看板为主视角 · 知识砖 ${total} 块保留备查</span>
            <div class="actions" style="margin-left:auto">${archiveControls(course)}
            <button class="btn small primary" data-focus="${esc(course.slug)}">${actionLabel}</button></div></div>
          ${course.warning ? `<div class="meta">${esc(course.warning)}</div>` : ""}
        </div>`;
      }
      const modeNote = mode === "memorization"
        ? "先测后看翻卡 · 红黄重练" : "首屏做题检漏 · 知识库按需查阅";
      return `<div class="sprint-card course-summary">
        <div class="scc-hd"><b>${esc(course.name)}</b>
          ${mode === "memorization" ? badge("amber", "抽背翻卡") : badge("slate", "笔试主线")}
          ${archiveBadge(course)}
          <span class="meta">知识砖 ${total} 块 · 已掌握 ${counts.green || 0}
            · 薄弱/待复盘 ${(Number(counts.red || 0) + Number(counts.yellow || 0))} · ${modeNote}</span>
          <div class="actions" style="margin-left:auto">${archiveControls(course)}
          <button class="btn small primary" data-focus="${esc(course.slug)}">${actionLabel}</button></div></div>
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
        <div class="scc-hd"><b>${esc(card.name)}</b> ${badge("blue", "独立备考")} ${archiveBadge(card)}
          <span class="meta">${esc(examDateText(card) || "未设置考试日期")} ·
            ${esc(examCountdownText(card))} · 清单 ${done}/${checklist.length}</span>
          <div class="actions" style="margin-left:auto">${archiveControls(card)}
          <button class="btn small primary" data-focus="${esc(card.slug)}">查看考前卡片</button></div></div>
        <div class="meta">不展示知识砖掌握度；合订本与全文检索继续保留。</div>
      </div>`;
    }).join("");
  }

  function renderExemptCards(cards){
    if(!(cards || []).length) return "";
    return `<div class="sec-title" style="margin-top:10px">免考空间（${cards.length}）</div>` +
      cards.map(card=>`<div class="sprint-card course-summary">
        <div class="scc-hd"><b>${esc(card.name)}</b> ${badge("slate", "免考空间")} ${archiveBadge(card)}
          <span class="meta">不计入复习队列与总进度；用右侧下拉切回其他模式即恢复。</span>
          <div class="actions" style="margin-left:auto">${archiveControls(card)}${modeSelect(card.slug, "none")}</div></div>
      </div>`).join("");
  }

  function ensureRecallStyles(){
    if(document.getElementById("sp-recall-style")) return;
    const style = document.createElement("style");
    style.id = "sp-recall-style";
    style.textContent = `
      .sp-lib-toolbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:8px 0}
      .sp-lib-toolbar input[type="search"]{flex:1 1 180px;min-width:140px;min-height:32px;border:1px solid var(--line);border-radius:8px;padding:4px 8px}
      .sp-lib-details{border:1px solid var(--line);border-radius:12px;margin-top:10px;background:var(--card)}
      .sp-lib-details>summary{cursor:pointer;padding:10px 12px;font-weight:600}
      .sp-lib-inner{padding:0 12px 12px}
      .panel.sp-written-focus #sp-recall-card{display:none !important}
      .sp-home-library{margin-top:8px}
      .sp-entry-actions{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}
      .sp-entry-actions .btn{flex:0 1 auto}
      .sp-source-pills{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
      .sp-weak-entry{border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin:6px 0}
      .sprint-card .sprint-body.mem-body{display:none;max-height:none}
      .sprint-card.sp-card-focus{outline:2px solid var(--blue);outline-offset:2px;background:var(--blue-soft)}
      .sp-kbd-popover{margin:6px 0 10px;padding:8px 12px;border:1px solid var(--blue-line);border-radius:10px;background:var(--blue-soft);font-size:12px;line-height:1.65;color:var(--text);display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center}
      .sp-kbd-popover kbd{display:inline-block;padding:1px 5px;border:1px solid var(--blue-line);border-radius:4px;background:var(--card);font-family:var(--mono,monospace);font-size:11px;color:var(--blue)}
      .sprint-card .sprint-body.mem-body.open{display:block}
      .sprint-card .sprint-body.mem-body:not(.open)::after{content:none}
      @media (max-width:640px){
        .sp-entry-actions .btn{flex:1 1 46%}
        #tab-recall #sp-pills{flex-wrap:nowrap;overflow-x:auto;-webkit-overflow-scrolling:touch;padding-bottom:4px}
        #tab-recall #sp-pills .pill{flex:0 0 auto}
      }
    `;
    document.head.appendChild(style);
  }

  function renderCard(course, item, options){
    const opts = options || {};
    const body = item.body_md ? RT.mdToHtml(item.body_md) : "";
    const mem = opts.memorization;
    const bodyCls = mem ? "md sprint-body mem-body" : "md sprint-body";
    const expandLabel = mem ? "显示答案/知识点" : "展开内容";
    const collapseLabel = mem ? "收起答案" : "收起内容";
    const cSlug = (course && course.slug) || item.course || focusCourse || "";
    const cardMod = window.FolioForgeItemCard;
    const basketHtml = cardMod
      ? cardMod.basketToggleHtml(recallBasketPayload(cSlug, item), null,
          {basket: window.FolioForgeExamBasket, className: "btn small ghost"})
      : "";
    return `<div class="sprint-card" data-brick-id="${esc(item.brick_id || "")}"
      data-brick-kind="${esc(item.kind || "brick")}"
      data-brick-title="${esc(item.title || item.brick_id || "")}"
      data-brick-stem="${esc(item.lecture_stem || "")}"
      data-course="${esc(cSlug)}">
      <div class="sp-ttl">${mdInline(item.title || item.brick_id)}</div>
      <div class="meta">${esc(item.brick_id)} · ${esc(item.kind_label || "砖块")}
        ${statusBadge(item.status, item.status_label)}
        ${item.due_at ? " · 到期 " + esc(String(item.due_at).slice(0, 16).replace("T", " ")) : ""}
        ${item.reason ? " · " + esc(reasonLabel(item.reason)) : ""}</div>
      ${body ? `<div class="${bodyCls}">${body}</div>` : ""}
      <div class="actions">${body ? `<button class="btn ghost small" data-expand
        data-label-open="${esc(collapseLabel)}" data-label-closed="${esc(expandLabel)}">${expandLabel}</button>` : ""}
        ${markButtonList(cSlug, item.brick_id)}
        ${basketHtml}</div>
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
          body.innerHTML = RT.mdToHtml(data.markdown || "（速查表为空）");
          RT.renderMath(body);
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
    RT.renderMath(box);
    bindMarks(box, ()=>refreshAfterMark(panel));
    bindCardToggles(box);
    syncRecallBasketUi(box);
    applyRecallCardFocus(panel, false);
    const helpBtn = box.querySelector("#sp-recall-help-toggle");
    if(helpBtn) helpBtn.onclick = ()=>toggleRecallHelp(panel);
    const moreBtn = box.querySelector("#sp-more");
    if(moreBtn) moreBtn.onclick = ()=>loadQueue(panel, false);
  }

  function mountLibraryArea(panel, box, slug){
    const area = box.querySelector("#sp-library-area");
    if(!area) return;
    if(area.dataset.mounted === "1") return;
    area.dataset.mounted = "1";
    area.hidden = false;
    area.innerHTML = `<details class="sp-lib-details" id="sp-library" open>
      <summary>知识库查阅（按需搜索）· 已加载 ${queue.items.length}/${queue.total || 0} 块</summary>
      <div class="sp-lib-inner">
        <div class="sp-lib-toolbar">
          <input type="search" id="sp-lib-search" placeholder="搜索知识砖（标题/编号/讲次）"
            value="${esc(LIB_Q[slug] || "")}">
          <label class="meta" style="display:flex;align-items:center;gap:4px">
            <input type="checkbox" id="sp-lib-weak" ${LIB_WEAK[slug] ? "checked" : ""}> 只看红/黄</label>
          <button class="btn small ghost" data-tab-jump="board">看板全局搜索</button>
        </div>
        <div id="sp-lib-queue"></div>
      </div>
    </details>`;
    const search = area.querySelector("#sp-lib-search");
    if(search) search.oninput = ()=>{
      LIB_Q[slug] = search.value;
      renderLibraryQueue(panel);
    };
    const weakChk = area.querySelector("#sp-lib-weak");
    if(weakChk) weakChk.onchange = ()=>{
      LIB_WEAK[slug] = weakChk.checked;
      renderLibraryQueue(panel);
    };
    const boardJump = area.querySelector('[data-tab-jump="board"]');
    if(boardJump) boardJump.onclick = ()=>F.switchTab("board");
    renderLibraryQueue(panel);
    if(queue.course !== slug && !queue.loading) loadQueue(panel, true);
  }

  function renderWrittenFocus(panel, box, course){
    ensureRecallStyles();
    const slug = course.slug;
    const FDrill = window.FolioForgeDrill;
    if(!FDrill || !FDrill.renderWrittenHome){
      box.innerHTML = `<div class="empty">刷题模块加载中…</div>`;
      return;
    }
    FDrill.renderWrittenHome(panel, box, course);
    bindFocusCommon(box, panel);
    bindTabButtons(box);
    if(LIB_OPEN[slug]) mountLibraryArea(panel, box, slug);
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
        <b>${esc(course.name)}</b>
        ${modeSelect(course.slug, "memorization")}
        <span class="meta">熟 ${green} · 模糊 ${yellow} · 薄弱 ${red}</span>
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
        <div class="meta">先测后看；下方即翻卡队列，红/黄可单独重练。</div>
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
          <span class="meta">WA / TLE / RE 与原因标签（可选，本地持久化）</span>
          ${(wrongItems.length || redBricks.length)
            ? `<button type="button" class="btn small ghost" id="sp-coding-weak-basket" style="margin-left:auto">红砖/错题入篮</button>` : ""}
        </div>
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
          <div class="md">${RT.mdToHtml(brick.body_md || "")}</div>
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
    RT.renderMath(box);
    bindFocusCommon(box, panel);
    bindTabButtons(box);
    bindCodingBoardEvents(panel, box, slug, board);
  }

  function bindCodingBoardEvents(panel, box, slug, board){
    const codingWeakBtn = box.querySelector("#sp-coding-weak-basket");
    if(codingWeakBtn){
      codingWeakBtn.onclick = ()=>{
        const wrongItems = (board && board.wrong_items) || [];
        const redBricks = (board && board.red_bricks) || [];
        const payloads = wrongItems.map(item=>({
          item_id: item.question_id,
          kind: "question",
          course: slug,
          title: item.title || item.question_id,
        })).concat(redBricks.map(b=>recallBasketPayload(slug, b)));
        if(!payloads.length) return;
        ensureSharedBasket(()=>{
          const basket = window.FolioForgeExamBasket;
          if(!basket) return;
          const res = typeof basket.addMany === "function"
            ? basket.addMany(payloads)
            : {added: payloads.reduce((n, p)=>n + (basket.add(p).added ? 1 : 0), 0), skipped: 0};
          toastBasketBatch(res);
        });
      };
    }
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
              RT.mdToHtml(data.hint || "（空）");
            RT.renderMath(target);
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
      ${question.stem_md ? `<div class="md question-stem">${RT.mdToHtml(question.stem_md)}</div>` : ""}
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
    RT.renderMath(box);
    box.querySelectorAll("[data-coding-hint]").forEach(btn=>{
      btn.onclick = async ()=>{
        try{
          const data = await F.action("exam.hint", {course: slug,
            question_id: btn.dataset.codingHint, level: Number(btn.dataset.level)});
          const target = document.getElementById("sp-coding-hint-" + safeId(btn.dataset.codingHint));
          if(target){
            target.innerHTML = `<b>提示 ${data.level}/3</b>` + RT.mdToHtml(data.hint || "（空）");
            RT.renderMath(target);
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

  function syncRecallCardVisibility(panelArg){
    const panel = panelArg || LAST_PANEL || document.getElementById("tab-recall");
    if(!panel) return;
    const drillUi = window.FolioForgeDrill;
    const inDrill = !!(focusCourse && drillUi && drillUi.isActive() &&
      drillUi.currentSlug() === focusCourse);
    panel.classList.toggle("drill-focus-mode", inDrill);
    const writtenFocus = !!(focusCourse && modeOf(focusCourse) === "written");
    panel.classList.toggle("sp-written-focus", writtenFocus);
    const sprint = panel.querySelector("#sp-sprint");
    const shell = sprint && sprint.closest ? sprint.closest(".card") : null;
    if(shell) shell.classList.toggle("sp-drill-focus", inDrill);
  }

  function renderSprint(panel){
    if(window.FolioForgeKpReader && window.FolioForgeKpReader.isActive()
        && window.FolioForgeKpReader.panel() === panel) return;
    syncRecallCardVisibility(panel);
    const box = panel.querySelector("#sp-sprint");
    if(!box) return;
    const courses = SPRINT.courses || [];
    const independent = MODES.independent || [];
    const exempt = (MODES.courses || [])
      .filter(row=>row.review_mode === "none");
    if(!focusCourse){
      if(!courses.length && !independent.length && !exempt.length){
        box.innerHTML = `<div class="empty">当前没有活跃备考科目；已考完/归档科目可点右上角「已结课 / 归档」查看并重新激活复习。若尚未导入资料，可先到「空间与资料」导入讲义或打开 Note Studio 生成笔记。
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
      bindArchiveControls(box, panel);
      return;
    }
    const mode = modeOf(focusCourse);
    const FDrill = window.FolioForgeDrill;
    if(FDrill && FDrill.isActive()){
      if(FDrill.currentSlug() === focusCourse){ FDrill.renderActive(panel, box); return; }
      FDrill.reset();
      syncRecallCardVisibility(panel);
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
      box.innerHTML = `<div class="empty">笔试主线的知识库查阅请用课程首页的「搜知识库」展开。</div>`;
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
    box.innerHTML = `<div class="sec-title" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <span>${dueTitle}（${rows.length}）</span>
        ${rows.length ? `<button type="button" class="btn small ghost" id="sp-recall-weak-basket">本组薄弱项入篮</button>` : ""}
        <button type="button" class="btn small ghost" id="sp-recall-help-toggle" title="快捷键帮助 (?)">?</button>
      </div>
      ${kbdHelpOpen ? `<div class="sp-kbd-popover" id="sp-recall-kbd-help">
        <span><kbd>j</kbd>/<kbd>↓</kbd> 下一张</span>
        <span><kbd>k</kbd>/<kbd>↑</kbd> 上一张</span>
        <span><kbd>Space</kbd> 展开/收起答案</span>
        <span><kbd>m</kbd> 标记已掌握</span>
        <span><kbd>b</kbd> 加入/移出组卷篮</span>
        <span><kbd>?</kbd> 关闭提示</span>
      </div>` : ""}
      ${shownDue.map(row).join("") || `<div class="empty">${memWeak ? "当前没有红/黄砖块" : "没有到期砖块"}</div>`}
      ${rows.length > shownDue.length ? `<div class="batch-bar">
        <button class="btn small" id="sp-recall-more">加载更多</button>
        <span class="meta">已显示 ${shownDue.length}/${rows.length}</span></div>` : ""}
      ${(memWeak || mode === "memorization") ? "" : `<div class="sec-title">未来 7 天（${upcoming.length}）</div>
      ${upcoming.map(row).join("") || `<div class="empty">暂无排期</div>`}`}`;
    RT.renderMath(box);
    bindMarks(box, ()=>refreshAfterMark(panel));
    bindCardToggles(box);
    syncRecallBasketUi(box);
    applyRecallCardFocus(panel, false);
    const helpBtn = box.querySelector("#sp-recall-help-toggle");
    if(helpBtn) helpBtn.onclick = ()=>toggleRecallHelp(panel);
    const weakBatchBtn = box.querySelector("#sp-recall-weak-basket");
    if(weakBatchBtn){
      weakBatchBtn.onclick = ()=>{
        const weakRows = rows.filter(r=>["red", "yellow"].includes(r.status));
        const targets = weakRows.length ? weakRows : rows;
        ensureSharedBasket(()=>{
          const basket = window.FolioForgeExamBasket;
          if(!basket || !targets.length) return;
          const payloads = targets.map(r=>recallBasketPayload(r.course || focusCourse || "", r));
          const res = typeof basket.addMany === "function"
            ? basket.addMany(payloads)
            : {added: payloads.reduce((n, p)=>n + (basket.add(p).added ? 1 : 0), 0), skipped: 0};
          toastBasketBatch(res);
          syncRecallBasketUi(panel);
        });
      };
    }
    const more = box.querySelector("#sp-recall-more");
    if(more) more.onclick = ()=>{ recallShown += RECALL_BATCH; renderRecall(panel); };
  }

  function renderAll(panel){
    syncArchiveToggle(panel);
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
    if(focusCourse && modeOf(focusCourse) === "written" && window.FolioForgeDrill){
      (window.FolioForgeDrill.loadHome || window.FolioForgeDrill.loadMeta)(panel, focusCourse);
      if(LIB_OPEN[focusCourse]) loadQueue(panel, true);
    }
    if(focusCourse && modeOf(focusCourse) === "memorization"){
      loadQueue(panel, true);
    }
  }

  async function load(panel){
    try{
      const suffix = archiveQuery();
      const [sprint, recall, modes] = await Promise.all([
        F.api("/api/sprint" + suffix), F.api("/api/recall" + suffix),
        F.api("/api/review_modes" + suffix).catch(()=>({
          modes: DEFAULT_MODES, labels: {}, courses: [], independent: []}))]);
      SPRINT = sprint || {courses: []};
      RECALL = recall || {due: [], upcoming: []};
      MODES = modes || {modes: DEFAULT_MODES, labels: {},
        courses: [], independent: []};
      if(focusCourse && !(SPRINT.courses || []).some(item=>item.slug === focusCourse)
          && !(MODES.independent || []).some(item=>item.slug === focusCourse)
          && !(MODES.courses || []).some(item=>item.slug === focusCourse)){
        focusCourse = "";
      }
      RECALL_DATA_LOADED = true;
      renderAll(panel);
      if(focusCourse && modeOf(focusCourse) === "written" && window.FolioForgeDrill){
        (window.FolioForgeDrill.loadHome || window.FolioForgeDrill.loadMeta)(panel, focusCourse);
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

  const DRILL_UI_VERSION = (function(){
    try{
      const src = document.currentScript && document.currentScript.src;
      if(!src) return "2.0.0";
      return new URL(src, location.href).searchParams.get("v") || "2.0.0";
    }catch(e){ return "2.0.0"; }
  })();
  let DRILL_UI_LOADING = null;
  function makeDrillBridge(){
    return {
      courseName: courseName,
      modeOf: modeOf,
      sourceBadge: sourceBadge,
      distbar: distbar,
      panel: ()=>LAST_PANEL,
      focusSlug: ()=>focusCourse,
      setFocusCourse: (slug)=>{
        focusCourse = String(slug || "");
        recallShown = RECALL_BATCH;
        queue = {course: "", items: [], total: 0, hasMore: false, loading: false};
      },
      rerender: (panel)=>renderSprint(panel || LAST_PANEL),
      openCheatsheet: (panel, slug)=>openCheatsheet(panel, slug),
      openCompendiumsDrawer: (slug)=>openCompendiumsDrawer(slug),
      modeSelectHtml: (slug, current)=>modeSelect(slug, current),
      mountLibraryArea: (panel, box, slug)=>mountLibraryArea(panel, box, slug),
      libraryOpen: (slug)=>!!LIB_OPEN[slug],
      setLibraryOpen: (slug, open)=>{
        LIB_OPEN[slug] = !!open;
      },
    };
  }
  function ensureDrillUi(cb){
    if(window.FolioForgeDrill){
      if(!window.__spDrillInited){
        window.FolioForgeDrill.init(makeDrillBridge());
        window.__spDrillInited = true;
      }
      cb();
      return;
    }
    if(!DRILL_UI_LOADING){
      DRILL_UI_LOADING = new Promise((resolve, reject)=>{
        const tag = document.createElement("script");
        tag.src = "/plugin-assets/study_pack/web/drill_ui.js?v=" + encodeURIComponent(DRILL_UI_VERSION);
        tag.onload = ()=>{
          window.FolioForgeDrill.init(makeDrillBridge());
          window.__spDrillInited = true;
          resolve();
        };
        tag.onerror = ()=>reject(new Error("刷题模块加载失败"));
        document.head.appendChild(tag);
      });
    }
    DRILL_UI_LOADING.then(()=>cb()).catch(err=>{
      if(LAST_PANEL){
        const box = LAST_PANEL.querySelector("#sp-sprint");
        if(box) box.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
      }
    });
  }

  /* ---------- 知识点速读器：按需加载 web/kp_reader.js 并注入宿主桥 ---------- */
  const KP_READER_VERSION = (function(){
    try{
      const src = document.currentScript && document.currentScript.src;
      if(!src) return "2.3.0";
      return new URL(src, location.href).searchParams.get("v") || "2.3.0";
    }catch(e){ return "2.3.0"; }
  })();
  let KP_READER_LOADING = null;
  function makeKpBridge(){
    return {
      courseName: courseName,
      panel: ()=>LAST_PANEL,
      openCheatsheet: (panel, slug)=>openCheatsheet(panel, slug),
      openCompendiumsDrawer: (slug)=>openCompendiumsDrawer(slug),
      currentDrillSection: ()=>{
        const drill = window.FolioForgeDrill;
        if(!drill || !drill.isActive()) return "";
        try{
          const st = drill.state ? drill.state() : null;
          const tb = st && st.session && st.session.textbook;
          return tb && tb.section_id ? String(tb.section_id) : "";
        }catch(e){ return ""; }
      },
      startDrill: (panel, slug, args)=>new Promise(resolve=>{
        ensureDrillUi(async ()=>{
          try{
            const ok = await window.FolioForgeDrill.startTextbookSession(
              panel, slug, args || {});
            resolve(!!ok);
          }catch(err){
            F.toast(err.message || "启动练习失败");
            resolve(false);
          }
        });
      }),
      restore: (panel, slug, opts)=>{
        const box = panel && panel.querySelector("#sp-sprint");
        const drill = window.FolioForgeDrill;
        if(drill && drill.isActive() && drill.currentSlug() === slug && box){
          drill.renderActive(panel, box);
          return;
        }
        renderSprint(panel);
        if(drill && drill.loadHome) drill.loadHome(panel, slug);
      },
    };
  }
  function ensureKpReader(cb){
    if(window.FolioForgeKpReader){
      if(!window.__spKpReaderInited){
        window.FolioForgeKpReader.init(makeKpBridge());
        window.__spKpReaderInited = true;
      }
      if(cb) cb();
      return;
    }
    if(!KP_READER_LOADING){
      KP_READER_LOADING = new Promise((resolve, reject)=>{
        const tag = document.createElement("script");
        tag.src = "/plugin-assets/study_pack/web/kp_reader.js?v=" +
          encodeURIComponent(KP_READER_VERSION);
        tag.onload = ()=>{
          window.FolioForgeKpReader.init(makeKpBridge());
          window.__spKpReaderInited = true;
          resolve();
        };
        tag.onerror = ()=>reject(new Error("知识点速读器加载失败"));
        document.head.appendChild(tag);
      });
    }
    KP_READER_LOADING.then(()=>{ if(cb) cb(); }).catch(err=>{
      F.toast(err.message || "知识点速读器加载失败");
    });
  }
  F.openKpReader = function(panel, slug, opts){
    const target = panel || LAST_PANEL || document.getElementById("tab-recall");
    if(!target) return;
    ensureKpReader(()=>window.FolioForgeKpReader.open(target, slug, opts || {}));
  };

  F.openStudySubview = function(view, opts){
    opts = opts || {};
    const target = normalizeStudyView(view);
    const courseArg = opts.course !== undefined ? String(opts.course || "") : undefined;
    if(LAST_PANEL && LAST_PANEL.classList.contains("active")){
      takeStudyCourse();
      return setStudyView(LAST_PANEL, target, opts);
    }
    setStudyIntent(target, courseArg);
    if(typeof F.switchTab === "function"){
      F.switchTab("recall", {keepStudyView: true});
    }
    return Promise.resolve();
  };

  F.openRecallCourse = function(slug){
    const target = String(slug || "");
    focusCourse = target;
    if(LAST_PANEL && LAST_PANEL.classList.contains("active")){
      takeStudyCourse();
      setStudyIntent("practice");
      setStudyView(LAST_PANEL, "practice", {course: target});
      ensureDrillUi(()=>{
        if(LAST_PANEL && LAST_PANEL.querySelector("#sp-sprint"))
          focusOn(LAST_PANEL, target);
      });
      return;
    }
    setStudyIntent("practice", target);
    if(typeof F.switchTab === "function"){
      F.switchTab("recall", {keepStudyView: true});
    }
  };

  F.registerTab("recall", function(panel){
    LAST_PANEL = panel;
    if(!RECALL_KEYBOUND && typeof document !== "undefined"){
      RECALL_KEYBOUND = true;
      document.addEventListener("keydown", onRecallKeydown);
    }
    if(!BASKET_SUB_DONE && typeof document !== "undefined"){
      BASKET_SUB_DONE = true;
      document.addEventListener("study_pack:exam-basket-change", ()=>{
        if(LAST_PANEL && window.FolioForgeItemCard && window.FolioForgeExamBasket){
          window.FolioForgeItemCard.syncButtons(LAST_PANEL, window.FolioForgeExamBasket);
        }
      });
    }
    if(window.FolioForgeKpReader) window.FolioForgeKpReader.deactivate(panel);
    ensureDrillUi(()=>{
      if(!panel.querySelector("#sp-view-switch")) skeleton(panel);
      const desired = currentStudyIntent();
      const pendingCourse = takeStudyCourse();
      if(desired === "practice" && pendingCourse) focusCourse = pendingCourse;
      ACTIVE_VIEW = desired;
      applyStudyViewDom(panel, desired);
      syncStudyHash(desired);
      load(panel);
      if(desired !== "practice"){
        setStudyView(panel, desired,
          pendingCourse ? {course: pendingCourse} : {});
      }
    });
  });
})();
