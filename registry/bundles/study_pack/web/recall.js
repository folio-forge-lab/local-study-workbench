/* Study Pack · 复习：课程胶囊 + 今日冲刺批次加载 + 到期 / 薄弱砖块。 */
(function(){
  const F = window.FolioForge;
  const PAGE_SIZE = 18;
  const RECALL_BATCH = 20;
  let SPRINT = {courses: []};
  let RECALL = {due: [], upcoming: []};
  let focusCourse = "";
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
        (F.spaces()[0] && F.spaces()[0].slug);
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
    const rows = [{slug: "", name: "全部课程", counts: totalCounts()}]
      .concat((SPRINT.courses || []).map(course=>({
        slug: course.slug, name: course.name, counts: course.counts || {}})));
    box.innerHTML = rows.map(row=>{
      const active = focusCourse === row.slug;
      const red = Number(row.counts.red || 0);
      const yellow = Number(row.counts.yellow || 0);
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
    if(focusCourse) loadQueue(panel, true);
  }

  function distbar(counts){
    const total = ["red", "yellow", "green", "unrated"]
      .reduce((sum, key)=>sum + Number(counts[key] || 0), 0) || 1;
    const cell = (key, cls) =>
      `<i class="${cls}" style="width:${(Number(counts[key] || 0) / total * 100).toFixed(2)}%"></i>`;
    return `<div class="distbar">${cell("red", "red")}${cell("yellow", "amber")}
      ${cell("green", "green")}${cell("unrated", "gray")}</div>`;
  }

  function renderCourseCards(courses){
    return courses.map(course=>{
      const counts = course.counts || {};
      const total = ["red", "yellow", "green", "unrated"]
        .reduce((sum, key)=>sum + Number(counts[key] || 0), 0);
      return `<div class="sprint-card course-summary">
        <div class="scc-hd"><b>${esc(course.name)}</b>
          <span class="meta">${total} 块 · 红 ${counts.red || 0} / 黄 ${counts.yellow || 0}
            / 绿 ${counts.green || 0} / 未评 ${counts.unrated || 0}</span>
          <button class="btn small primary" data-focus="${esc(course.slug)}">开始冲刺</button></div>
        ${distbar(counts)}
        ${course.warning ? `<div class="meta">${esc(course.warning)}</div>` : ""}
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

  function renderSprint(panel){
    const box = panel.querySelector("#sp-sprint");
    if(!box) return;
    const courses = SPRINT.courses || [];
    if(!courses.length){
      box.innerHTML = `<div class="empty">还没有知识砖。先到「空间与资料」导入讲义，或打开 Note Studio 生成笔记。
        <div class="empty-actions">${F.emptyButton("spaces", "去导入资料", true)}</div></div>`;
      F.bindEmptyActions(box);
      return;
    }
    if(!focusCourse){
      box.innerHTML = renderCourseCards(courses);
      box.querySelectorAll("[data-focus]").forEach(btn=>{
        btn.onclick = ()=>focusOn(panel, btn.dataset.focus);
      });
      return;
    }
    const course = courses.find(item=>item.slug === focusCourse);
    if(!course){
      box.innerHTML = `<div class="empty">课程不存在或已移除。</div>`;
      return;
    }
    if(queue.course !== focusCourse && !queue.loading) loadQueue(panel, true);
    const header = `<div class="sprint-head">
      <b>${esc(course.name)}</b>
      <span class="meta">队列 ${queue.total || course.queue_total || 0} 块 · 已显示 ${queue.items.length}</span>
      <button class="btn ghost small" id="sp-exit-focus">返回全部课程</button></div>`;
    const cards = queue.items.map(item=>renderCard(course, item)).join("");
    const more = queue.hasMore
      ? `<button class="btn small" id="sp-more">${queue.loading ? "加载中…" : "加载下一批"}</button>`
      : (queue.items.length ? `<span class="meta">已显示全部队列</span>` : "");
    box.innerHTML = header + (cards ||
      `<div class="empty">${esc(course.warning || "今天没有到期砖块")}</div>`) +
      `<div class="batch-bar"><span class="meta">每批 ${PAGE_SIZE} 张</span>${more}</div>`;
    F.renderMath(box);
    bindMarks(box, ()=>refreshAfterMark(panel));
    bindCardToggles(box);
    const exit = box.querySelector("#sp-exit-focus");
    if(exit) exit.onclick = ()=>focusOn(panel, "");
    const moreBtn = box.querySelector("#sp-more");
    if(moreBtn) moreBtn.onclick = ()=>loadQueue(panel, false);
  }

  function renderRecall(panel){
    const box = panel.querySelector("#sp-recall");
    if(!box) return;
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
    box.innerHTML = `<div class="sec-title">到期 / 薄弱（${due.length}）</div>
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

  async function refreshAfterMark(panel){
    await load(panel);
    if(focusCourse) loadQueue(panel, true);
  }

  async function load(panel){
    try{
      const [sprint, recall] = await Promise.all([
        F.api("/api/sprint"), F.api("/api/recall")]);
      SPRINT = sprint;
      RECALL = recall;
      if(focusCourse && !(SPRINT.courses || []).some(item=>item.slug === focusCourse)){
        focusCourse = "";
      }
      renderAll(panel);
      if(focusCourse) loadQueue(panel, true);
    }catch(err){
      const box = panel.querySelector("#sp-recall");
      if(box) box.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
    }
  }

  F.registerTab("recall", function(panel){
    if(!panel.querySelector("#sp-sprint")) skeleton(panel);
    load(panel);
  });
})();
