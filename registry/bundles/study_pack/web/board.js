/* Study Pack · 看板：两级知识砖热力图、课程胶囊联动、筛选与分页。 */
(function(){
  const F = window.FolioForge;
  const RT = (F && F.richText) || {
    esc: v => F.esc(v),
    mdInline: t => (F && F.mdInline ? F.mdInline(t || "") : F.esc(t)),
    mdToHtml: s => (F && F.mdToHtml ? F.mdToHtml(s || "") : F.esc(s)),
    renderMath: el => { if(F && F.renderMath) F.renderMath(el); },
  };
  const PAGE_SIZE = 24;
  let BOARD = {bricks: [], courses: [], heatmap: []};
  let filter = {q: "", kind: "", status: "", lecture: ""};
  let heatCourse = "";
  let heatCollapsed = false;
  let page = 1;
  let BASKET_SUB_DONE = false;
  let SHOW_ARCHIVED = false;

  function archiveBadge(course){
    if(!course) return "";
    const parts = [];
    if(course.archived) parts.push(badge("slate", course.auto_archived ? "已考完 · 自动归档" : "已结课 / 归档"));
    if(course.inherited_from) parts.push(badge("slate", "沿用主课归档"));
    return parts.join(" ");
  }

  function archiveControls(course){
    if(!course || !course.slug) return "";
    const slug = esc(course.slug);
    const parts = [];
    if(course.evergreen) parts.push(badge("amber", "常青参考"));
    if(course.archived){
      parts.push(`<button class="btn small" data-archive-action="reactivate" data-course="${slug}">重新激活复习</button>`);
    }else{
      parts.push(`<button class="btn ghost small" data-archive-action="complete" data-course="${slug}">标记已考完</button>`);
    }
    parts.push(`<button class="btn ghost small" data-archive-action="evergreen" data-course="${slug}">${course.evergreen ? "取消常青" : "设为常青"}</button>`);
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
          if(action === "complete") await F.action("course.complete", {course: slug});
          else if(action === "reactivate") await F.action("course.reactivate", {course: slug});
          else await F.action("course.evergreen", {course: slug});
          F.toast(action === "complete" ? "已标记为已考完"
            : action === "reactivate" ? "已重新激活复习" : "已更新常青参考标签");
          await load(panel);
        }catch(err){
          F.toast(err && err.message ? err.message : "操作失败");
          await load(panel);
        }
      };
    });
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

  function boardBasketPayload(brick){
    return {
      item_id: (brick && brick.brick_id) || "",
      kind: (brick && brick.kind) || "brick",
      course: (brick && brick.course) || "",
      title: (brick && (brick.title || brick.brick_id)) || "",
      source_stem: (brick && brick.lecture_stem) || "",
    };
  }

  function syncBoardBasket(root, itemsByIdx){
    ensureSharedBasket(()=>{
      const cardMod = window.FolioForgeItemCard;
      const basket = window.FolioForgeExamBasket;
      if(!cardMod || !basket || !root) return;
      if(Array.isArray(itemsByIdx)){
        root.querySelectorAll(".item[data-brick-idx]").forEach(el=>{
          const brick = itemsByIdx[Number(el.dataset.brickIdx)];
          const actions = el.querySelector(".actions");
          if(brick && actions && !actions.querySelector("[data-basket-toggle]")){
            actions.insertAdjacentHTML("beforeend",
              cardMod.basketToggleHtml(boardBasketPayload(brick), null, {basket, className: "btn small ghost"}));
          }
        });
      }
      cardMod.bindBasketButtons(root, null, basket);
      cardMod.syncButtons(root, basket);
    });
  }

  function esc(value){ return RT.esc(value); }
  function badge(cls, text){ return F.badge(cls, text); }
  function mdInline(text){ return RT.mdInline(text || ""); }

  function skeleton(panel){
    panel.innerHTML = `
      <div class="card">
        <div class="card-hd"><h2>知识砖热力图</h2>
          <span class="sub">默认按课程聚合；点击课程联动下方砖块面板</span>
          <div class="actions" style="margin-left:auto">
            <select id="sp-heat-course"><option value="">全部课程</option></select>
            <button class="btn ghost small" id="sp-heat-fold">收起明细</button>
            <button class="btn ghost small" id="sp-board-archive-toggle" type="button"
              aria-pressed="false" title="默认只展示活跃备考科目；切换后查看已结课/归档知识砖">已结课 / 归档</button>
            <button class="btn small" id="sp-board-rebuild">生成知识砖</button>
          </div></div>
        <div id="sp-heatmap"><div class="empty">加载中…</div></div>
      </div>
      <div class="card">
        <div class="card-hd"><h2>砖块列表</h2>
          <span class="sub" id="sp-board-sub">默认按课程折叠；选中课程后可按状态与讲次筛选</span></div>
        <div class="pill-row" id="sp-board-pills"><span class="hint">课程加载中…</span></div>
        <div class="toolbar" id="sp-board-filters">
          <input type="search" id="sp-board-search" placeholder="搜索标题 / 考点 / brick_id">
          <select id="sp-board-status">
            <option value="">全部状态</option>
            <option value="red">红</option><option value="yellow">黄</option>
            <option value="green">绿</option><option value="unrated">未评</option>
          </select>
          <select id="sp-board-lecture"><option value="">全部讲次</option></select>
          <select id="sp-board-kind">
            <option value="">全部类型</option>
            <option value="definition">定义</option><option value="theorem">定理</option>
            <option value="method">方法</option><option value="pitfall">易错</option>
            <option value="code">代码</option><option value="note">笔记</option>
          </select>
        </div>
        <div id="sp-board-list"><div class="empty">加载中…</div></div>
      </div>`;
    panel.querySelector("#sp-board-search").oninput = ()=>{
      filter.q = panel.querySelector("#sp-board-search").value.trim().toLowerCase();
      page = 1;
      renderList(panel);
    };
    panel.querySelector("#sp-board-kind").onchange = ()=>{
      filter.kind = panel.querySelector("#sp-board-kind").value;
      page = 1;
      renderList(panel);
    };
    panel.querySelector("#sp-board-status").onchange = ()=>{
      filter.status = panel.querySelector("#sp-board-status").value;
      page = 1;
      renderList(panel);
    };
    panel.querySelector("#sp-board-lecture").onchange = ()=>{
      filter.lecture = panel.querySelector("#sp-board-lecture").value;
      page = 1;
      renderList(panel);
    };
    panel.querySelector("#sp-heat-course").onchange = event=>{
      setCourse(panel, event.target.value);
    };
    panel.querySelector("#sp-heat-fold").onclick = ()=>{
      heatCollapsed = !heatCollapsed;
      renderHeat(panel);
    };
    panel.querySelector("#sp-board-rebuild").onclick = async ()=>{
      const slug = heatCourse || (BOARD.courses[0] && BOARD.courses[0].slug) ||
        (F.spaces()[0] && F.spaces()[0].slug);
      if(!slug){ F.toast("请先在「空间与资料」新建空间"); return; }
      try{
        await F.action("bricks.build", {course: slug});
        F.toast("知识砖已生成");
        await load(panel);
      }catch(err){ F.toast(err.message); }
    };
    const archiveToggle = panel.querySelector("#sp-board-archive-toggle");
    if(archiveToggle){
      archiveToggle.onclick = async ()=>{
        SHOW_ARCHIVED = !SHOW_ARCHIVED;
        archiveToggle.classList.toggle("active", SHOW_ARCHIVED);
        archiveToggle.setAttribute("aria-pressed", SHOW_ARCHIVED ? "true" : "false");
        archiveToggle.textContent = SHOW_ARCHIVED ? "返回活跃备考" : "已结课 / 归档";
        heatCourse = "";
        await load(panel);
      };
    }
  }

  function zeroCounts(){
    return {red: 0, yellow: 0, green: 0, unrated: 0};
  }

  function aggregate(){
    const byCourse = {};
    (BOARD.heatmap || []).forEach(row=>{
      const slug = row.course;
      if(!byCourse[slug]){
        byCourse[slug] = {
          slug,
          name: row.course_name || slug,
          counts: zeroCounts(),
          lectures: [],
        };
      }
      const entry = byCourse[slug];
      entry.lectures.push(row);
      ["red", "yellow", "green", "unrated"].forEach(key=>{
        entry.counts[key] += Number((row.counts || {})[key] || 0);
      });
    });
    Object.values(byCourse).forEach(entry=>{
      entry.lectures.sort((a,b)=>String(a.date || "").localeCompare(String(b.date || ""))
        || String(a.lecture_stem || "").localeCompare(String(b.lecture_stem || "")));
      entry.total = ["red", "yellow", "green", "unrated"]
        .reduce((sum,key)=>sum + entry.counts[key], 0);
    });
    return byCourse;
  }

  function cells(counts){
    return ["red", "yellow", "green", "unrated"].map(key=>`
      <div class="heat-cell ${key === "yellow" ? "amber" : key}" title="${key}">
        ${counts[key] || 0}</div>`).join("");
  }

  function setCourse(panel, slug){
    heatCourse = slug || "";
    heatCollapsed = false;
    page = 1;
    filter.lecture = "";
    renderHeat(panel);
    renderList(panel);
  }

  function renderHeat(panel){
    const box = panel.querySelector("#sp-heatmap");
    const select = panel.querySelector("#sp-heat-course");
    const fold = panel.querySelector("#sp-heat-fold");
    if(!(BOARD.courses || []).length){
      box.innerHTML = `<div class="empty">当前没有活跃备考科目；已考完/归档科目可点右上角「已结课 / 归档」查看。也可先到「空间与资料」新建空间或加载演示数据。
        <div class="empty-actions">${F.emptyButton("spaces", "去空间")}</div></div>`;
      F.bindEmptyActions(box);
      return;
    }
    if(!(BOARD.heatmap || []).length){
      box.innerHTML = `<div class="empty">这些空间还没有知识砖。把讲义放进空间或打开 Note Studio 生成笔记，然后点「生成知识砖」。
        <div class="empty-actions">${F.emptyButton("spaces", "去导入资料")}</div></div>`;
      F.bindEmptyActions(box);
      select.innerHTML = `<option value="">全部课程</option>`;
      return;
    }
    const courses = aggregate();
    const metaBySlug = {};
    (BOARD.courses || []).forEach(course=>{ metaBySlug[course.slug] = course; });
    const names = Object.values(courses).sort((a,b)=>{
      const ma = metaBySlug[a.slug] || {}, mb = metaBySlug[b.slug] || {};
      return (Number(Boolean(mb.evergreen)) - Number(Boolean(ma.evergreen)))
        || (Number(Boolean(ma.archived)) - Number(Boolean(mb.archived)))
        || String(a.name).localeCompare(String(b.name));
    });
    if(!names.some(row=>row.slug === heatCourse)) heatCourse = "";
    select.innerHTML = `<option value="">全部课程</option>` +
      names.map(row=>`<option value="${esc(row.slug)}"
        ${row.slug === heatCourse ? "selected" : ""}>${esc(row.name)}</option>`).join("");
    fold.style.display = heatCourse ? "" : "none";
    fold.textContent = heatCollapsed ? "展开明细" : "收起明细";

    if(!heatCourse){
      box.innerHTML = `<div class="heat-summary">
        <div class="heat-row heat-head"><div class="heat-label">课程</div>
          <div class="heat-cell head">红</div><div class="heat-cell head">黄</div>
          <div class="heat-cell head">绿</div><div class="heat-cell head">未评</div></div>
        ${names.map(row=>`
          <div class="heat-row heat-course-row" data-heat-course="${esc(row.slug)}"
            title="点击展开讲次明细">
            <div class="heat-label">${esc(row.name)}
              <span class="hint">${row.lectures.length} 讲</span></div>
            ${cells(row.counts)}
          </div>`).join("")}
      </div>`;
      box.querySelectorAll("[data-heat-course]").forEach(el=>{
        el.onclick = ()=>setCourse(panel, el.dataset.heatCourse);
      });
      return;
    }

    const course = courses[heatCourse];
    const detail = course ? course.lectures : [];
    box.innerHTML = `
      <div class="heat-detail-head">
        <b>${esc(course ? course.name : heatCourse)}</b>
        <span class="meta">${detail.length} 讲 ·
          红 ${course ? course.counts.red : 0} / 黄 ${course ? course.counts.yellow : 0} /
          绿 ${course ? course.counts.green : 0} / 未评 ${course ? course.counts.unrated : 0}</span>
        <button class="btn ghost small" id="sp-heat-back">返回课程总览</button>
      </div>
      <div class="heat-detail ${heatCollapsed ? "collapsed" : ""}" id="sp-heat-detail">
        ${detail.map(row=>`
          <div class="heat-row"><div class="heat-label" title="${esc(row.title)}">
            ${esc(row.date)} · ${esc(row.title)}</div>
            ${cells(row.counts || zeroCounts())}
          </div>`).join("") || `<div class="empty">该课程还没有讲次级统计。</div>`}
      </div>`;
    const back = box.querySelector("#sp-heat-back");
    if(back) back.onclick = ()=>setCourse(panel, "");
  }

  function renderPills(panel){
    const box = panel.querySelector("#sp-board-pills");
    if(!box) return;
    const courses = BOARD.courses || [];
    const rows = [{slug: "", name: "全部课程"}].concat(
      courses.map(course=>({slug: course.slug, name: course.name})));
    box.innerHTML = rows.map(row=>`
      <button class="pill ${heatCourse === row.slug ? "active" : ""}"
        data-board-pill="${esc(row.slug)}">${esc(row.name)}</button>`).join("");
    box.querySelectorAll("[data-board-pill]").forEach(btn=>{
      btn.onclick = ()=>{
        if(btn.dataset.boardPill === heatCourse) return;
        setCourse(panel, btn.dataset.boardPill);
      };
    });
  }

  function renderLectureOptions(panel){
    const select = panel.querySelector("#sp-board-lecture");
    if(!select) return;
    const lectures = (BOARD.heatmap || [])
      .filter(row=>row.course === heatCourse);
    if(!heatCourse){
      select.disabled = true;
      select.innerHTML = `<option value="">全部讲次（选课程后可用）</option>`;
      return;
    }
    select.disabled = false;
    select.innerHTML = `<option value="">全部讲次</option>` +
      lectures.map(row=>`<option value="${esc(row.lecture_stem)}"
        ${filter.lecture === row.lecture_stem ? "selected" : ""}>${esc(row.date || "")} · ${esc(row.title || row.lecture_stem)}</option>`).join("");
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

  function brickMatches(brick){
    if(heatCourse && brick.course !== heatCourse) return false;
    if(filter.status && (brick.status || "unrated") !== filter.status) return false;
    if(filter.lecture && String(brick.lecture_stem || "") !== filter.lecture) return false;
    if(filter.kind && brick.kind !== filter.kind) return false;
    if(!filter.q) return true;
    return [brick.title, brick.brick_id, brick.section,
      (brick.kp_hints || []).join(" ")]
      .join(" ").toLowerCase().includes(filter.q);
  }

  function renderCourseSummaries(panel, box){
    const courses = BOARD.courses || [];
    const summary = aggregate();
    box.innerHTML = courses.map(course=>{
      const entry = summary[course.slug] || {counts: zeroCounts(), lectures: []};
      const counts = entry.counts;
      const total = ["red", "yellow", "green", "unrated"]
        .reduce((sum,key)=>sum + counts[key], 0);
      return `<div class="sprint-card course-summary">
        <div class="scc-hd"><b>${esc(course.name)}</b>
          ${archiveBadge(course)}
          <span class="meta">${total} 块 · ${entry.lectures.length} 讲 ·
            红 ${counts.red} / 黄 ${counts.yellow} / 绿 ${counts.green} / 未评 ${counts.unrated}</span>
          <div class="actions" style="margin-left:auto">${archiveControls(course)}
          <button class="btn small" data-board-focus="${esc(course.slug)}">查看砖块</button></div></div>
        <div class="distbar">${["red", "yellow", "green", "unrated"].map((key, index)=>{
          const cls = ["red", "amber", "green", "gray"][index];
          const width = total ? (counts[key] / total * 100).toFixed(2) : 0;
          return `<i class="${cls}" style="width:${width}%"></i>`;
        }).join("")}</div>
      </div>`;
    }).join("") || `<div class="empty">还没有知识砖。先导入资料，或点「生成知识砖」。</div>`;
    box.querySelectorAll("[data-board-focus]").forEach(btn=>{
      btn.onclick = ()=>setCourse(panel, btn.dataset.boardFocus);
    });
    bindArchiveControls(box, panel);
  }

  function renderList(panel){
    renderPills(panel);
    renderLectureOptions(panel);
    const box = panel.querySelector("#sp-board-list");
    const sub = panel.querySelector("#sp-board-sub");
    if(!(BOARD.courses || []).length){
      box.innerHTML = `<div class="empty">当前没有活跃备考科目；已考完/归档科目可点右上角「已结课 / 归档」查看。</div>`;
      return;
    }
    const filtering = Boolean(filter.q || filter.kind || filter.status || filter.lecture);
    if(!heatCourse && !filtering){
      if(sub) sub.textContent = "默认按课程折叠；选中课程后可按状态与讲次筛选";
      renderCourseSummaries(panel, box);
      return;
    }
    const bricks = (BOARD.bricks || []).filter(brickMatches);
    const totalPages = Math.max(1, Math.ceil(bricks.length / PAGE_SIZE));
    page = Math.min(Math.max(1, page), totalPages);
    const start = (page - 1) * PAGE_SIZE;
    const shown = bricks.slice(start, start + PAGE_SIZE);
    if(sub) sub.textContent = heatCourse
      ? `当前课程 ${bricks.length} 块 · 每页 ${PAGE_SIZE} 条`
      : `全部课程筛选结果 ${bricks.length} 块 · 每页 ${PAGE_SIZE} 条`;
    const weakHeader = shown.length ? `<div class="toolbar" style="margin-bottom:8px;justify-content:flex-end">
      <button type="button" class="btn small ghost" id="sp-board-weak-basket">当前薄弱项入篮</button>
    </div>` : "";
    box.innerHTML = weakHeader + (shown.map((brick, index)=>{
      const kb = F.KIND_BADGE[brick.kind] || ["slate", brick.kind_label || "砖块"];
      const cardMod = window.FolioForgeItemCard;
      const basketBtn = cardMod
        ? cardMod.basketToggleHtml(boardBasketPayload(brick), null,
            {basket: window.FolioForgeExamBasket, className: "btn small ghost"})
        : "";
      return `<div class="item" data-brick-idx="${index}"><div class="title">${mdInline(brick.title)}
        ${badge(F.STATUS_CLS(brick.status), F.fmtStatus(brick.status))} ${badge(kb[0], kb[1])}</div>
        <div class="meta">${esc(brick.course_name)} · ${esc(brick.lecture_stem)} ·
          ${esc(brick.section || "")} · ${esc(brick.brick_id)}</div>
        <div class="actions">
          <button class="btn small" data-open="${index}">展开</button>
          <button class="btn small" data-lecture="${esc(brick.course)}|${esc(brick.lecture_stem)}">笔记预览</button>
          ${basketBtn}
        </div></div>`;
    }).join("") || `<div class="empty">${(BOARD.bricks || []).length
      ? "没有匹配砖块" : "还没有知识砖。先导入资料，或点「生成知识砖」。"}</div>`);
    if(shown.length) RT.renderMath(box);
    syncBoardBasket(box, shown);
    const weakBatchBtn = box.querySelector("#sp-board-weak-basket");
    if(weakBatchBtn){
      weakBatchBtn.onclick = ()=>{
        const weakRows = bricks.filter(b=>["red", "yellow"].includes(b.status));
        const targets = weakRows.length ? weakRows : (filtering ? bricks : []);
        if(!targets.length){
          F.toast("当前没有红/黄薄弱知识砖");
          return;
        }
        ensureSharedBasket(()=>{
          const basket = window.FolioForgeExamBasket;
          if(!basket) return;
          const payloads = targets.map(boardBasketPayload);
          const res = typeof basket.addMany === "function"
            ? basket.addMany(payloads)
            : {added: payloads.reduce((n, p)=>n + (basket.add(p).added ? 1 : 0), 0), skipped: 0};
          F.toast(`新增 ${res.added || 0} 题 / 已在篮中 ${res.skipped || 0} 题`);
          syncBoardBasket(box);
        });
      };
    }
    const pageBar = bricks.length > PAGE_SIZE ? `<div class="page-bar">
      <button class="btn ghost small" data-page="prev" ${page <= 1 ? "disabled" : ""}>上一页</button>
      <span class="meta">第 ${page} / ${totalPages} 页</span>
      <button class="btn ghost small" data-page="next" ${page >= totalPages ? "disabled" : ""}>下一页</button>
    </div>` : "";
    box.insertAdjacentHTML("beforeend", pageBar);
    box.querySelectorAll("[data-page]").forEach(btn=>{
      btn.onclick = ()=>{
        page += btn.dataset.page === "next" ? 1 : -1;
        renderList(panel);
      };
    });
    box.querySelectorAll("button[data-open]").forEach(btn=>{
      btn.onclick = ()=>openBrick(panel, shown[Number(btn.dataset.open)]);
    });
    box.querySelectorAll("button[data-lecture]").forEach(btn=>{
      btn.onclick = ()=>F.openLecture(btn.dataset.lecture);
    });
  }

  function openBrick(panel, brick){
    if(!brick) return;
    const kb = F.KIND_BADGE[brick.kind] || ["slate", brick.kind_label || "砖块"];
    const cardMod = window.FolioForgeItemCard;
    const drawerBasket = cardMod
      ? cardMod.basketToggleHtml(boardBasketPayload(brick), null,
          {basket: window.FolioForgeExamBasket, className: "btn small ghost"})
      : "";
    F.openDrawer(brick.title, `
      <div class="meta">${esc(brick.course_name)} · ${esc(brick.lecture_stem)} ·
        ${esc(brick.section || "")} · ${esc(brick.brick_id)} ${badge(kb[0], kb[1])}</div>
      <div class="actions">${markButtonList(brick.course, brick.brick_id)} ${drawerBasket}</div>
      <div class="md" id="sp-brick-body"></div>
      <div class="actions"><button class="btn small" id="sp-brick-lecture">笔记预览</button></div>`);
    const body = document.getElementById("sp-brick-body");
    body.innerHTML = RT.mdToHtml(brick.body_md || "（无正文）");
    RT.renderMath(body);
    const drawerBody = document.getElementById("drawer-body");
    bindMarks(drawerBody, ()=>load(panel));
    syncBoardBasket(drawerBody);
    const lectureBtn = document.getElementById("sp-brick-lecture");
    if(lectureBtn){
      lectureBtn.onclick = ()=>F.openLecture(brick.course + "|" + brick.lecture_stem);
    }
  }

  async function load(panel){
    try{
      BOARD = await F.api("/api/board" + (SHOW_ARCHIVED ? "?include_archived=1" : ""));
      if(heatCourse && !(BOARD.courses || []).some(item=>item.slug === heatCourse)){
        heatCourse = "";
      }
      renderHeat(panel);
      renderList(panel);
    }catch(err){
      const box = panel.querySelector("#sp-board-list");
      if(box) box.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
    }
  }

  function render(panel, options){
    options = options || {};
    if(options.course){
      const target = String(options.course || "");
      if((BOARD.courses || []).some(item=>item.slug === target) || !(BOARD.courses || []).length)
        heatCourse = target;
    }
    if(!BASKET_SUB_DONE && typeof document !== "undefined"){
      BASKET_SUB_DONE = true;
      document.addEventListener("study_pack:exam-basket-change", ()=>{
        if(window.FolioForgeItemCard && window.FolioForgeExamBasket){
          window.FolioForgeItemCard.syncButtons(panel, window.FolioForgeExamBasket);
        }
      });
    }
    if(!panel.querySelector("#sp-board-list")) skeleton(panel);
    load(panel);
  }

  F.mountBoard = render;
  F.registerTab("board", render);
})();
