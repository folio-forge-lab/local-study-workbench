/* Study Pack · 考试：随机/自选组卷、双卷分离导出、渐进提示、解析渲染与错题入库。 */
(function(){
  const F = window.FolioForge;
  const RT = (F && F.richText) || {
    esc: v => F.esc(v),
    mdInline: t => (F && F.mdInline ? F.mdInline(t || "") : F.esc(t)),
    mdToHtml: s => (F && F.mdToHtml ? F.mdToHtml(s || "") : F.esc(s)),
    renderMath: el => { if(F && F.renderMath) F.renderMath(el); },
  };
  let EXAM = {courses: []};
  let ANSWERS_OPEN = {};
  let LAST_PANEL = null;
  let PENDING_COURSE = "";
  let BUILDER_MODE = "random";
  let BASKET_SCOPE = "course";
  let BASKET_ANS_MODE = "appendix";
  let PAPER_GRADED = {};
  let BASKET_UNSUB = null;
  let SHOW_ARCHIVED = false;

  function toastBasketBatch(res){
    if(!res) return;
    if(!res.added && res.limitReached){
      F.toast("组卷篮已达 100 题上限，未能继续加入");
      return;
    }
    const suffix = res.limitReached ? "（已达 100 题上限）" : "";
    F.toast(`新增 ${res.added || 0} 题 / 已在篮中 ${res.skipped || 0} 题${suffix}`);
  }

  function batchAddBasket(rawItems, defaultCourse){
    const rows = Array.isArray(rawItems) ? rawItems : [];
    if(!rows.length){
      F.toast("当前没有可入篮的题目");
      return Promise.resolve(null);
    }
    return ensureSharedBasket().then(()=>{
      const api = window.FolioForgeExamBasket;
      if(!api) return null;
      const res = typeof api.addMany === "function"
        ? api.addMany(rows, {course: defaultCourse || ""})
        : {added: rows.reduce((n, r)=>n + (api.add(r, {course: defaultCourse || ""}).added ? 1 : 0), 0), skipped: 0};
      toastBasketBatch(res);
      if(LAST_PANEL && BUILDER_MODE === "custom") renderCustomBuilder(LAST_PANEL);
      return res;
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
  function basketItems(slug){
    const api = window.FolioForgeExamBasket;
    if(!api) return [];
    return api.list(slug || "");
  }
  function basketItemId(item){
    return String((item && (item.item_id || item.id)) || "");
  }
  function basketSourceType(item){
    const kind = String((item && (item.source_type || item.kind)) || "").toLowerCase();
    return kind === "question" ? "question" : "brick";
  }

  function esc(value){ return RT.esc(value); }
  function badge(cls, text){ return F.badge(cls, text); }
  function mdInline(text){ return RT.mdInline(text || ""); }
  function clampBlank(value){
    if(value === "" || value === null || value === undefined) return 2;
    const n = Number(value);
    if(!isFinite(n)) return 2;
    return Math.max(0, Math.min(8, Math.round(n)));
  }
  function selectedCourse(panel){
    const slug = panel && panel.querySelector("#sp-exam-course")
      ? panel.querySelector("#sp-exam-course").value : "";
    return (EXAM.courses || []).find(c=>c.slug === slug) || (EXAM.courses || [])[0] || null;
  }
  function customPool(course){
    if(!course) return [];
    const qs = Array.isArray(course.custom_questions) && course.custom_questions.length
      ? course.custom_questions
      : (course.questions_list || []).map(q=>({
          id: q.question_id, source_type: "question", title: q.title,
          chapter: q.chapter || "", tags: q.tags || [],
          difficulty: q.difficulty || 2, exam_scope: q.exam_scope || "core",
        }));
    const bs = Array.isArray(course.custom_bricks) ? course.custom_bricks : [];
    return qs.concat(bs);
  }

  function skeleton(panel){
    panel.innerHTML = `
      <div class="card">
        <div class="card-hd">
          <div><h2>模拟考试</h2>
            <span class="sub">支持按章节随机抽题或自选组卷；导出学生原卷与教师解析卷，答错自动联动错题本</span></div>
          <div class="actions" style="margin-left:auto">
            <button type="button" class="btn ghost small" id="sp-exam-archive-toggle"
              aria-pressed="false" title="默认只展示活跃备考科目；切换后可浏览已结课/归档科目的题库与错题">已结课 / 归档</button>
          </div>
          <div class="seg" id="sp-exam-builder-switch" aria-label="组卷模式">
            <button type="button" data-builder-mode="random" class="active">随机抽题</button>
            <button type="button" data-builder-mode="custom">自选组卷</button>
          </div>
        </div>
        <div class="toolbar" id="sp-random-toolbar">
          <select id="sp-exam-course" class="sp-course-select"></select>
          <select id="sp-exam-mode">
            <option value="written">笔试</option><option value="oj">OJ 限时</option>
          </select>
          <input type="number" id="sp-exam-count" value="5" min="1" max="30" style="width:84px">
          <input type="number" id="sp-exam-seed" placeholder="随机种子（可选）" style="width:140px">
          <label class="meta" title="默认仅抽 core 主考区；勾选后按需拉入 prereq 先导工具区（第1–3章），excluded 始终屏蔽"><input type="checkbox" id="sp-exam-prereq"> 含先导题</label>
          <button class="btn primary" id="sp-exam-generate">生成试卷</button>
        </div>
        <div class="sp-custom-builder" id="sp-custom-builder" style="display:none">
          <div class="toolbar" style="margin-bottom:8px">
            <input id="sp-custom-title" placeholder="试卷标题（可选，默认按课程生成）" style="min-width:220px;flex:1">
            <input type="number" id="sp-custom-duration" value="120" min="10" max="300" style="width:92px" title="限时（分钟）">
            <span class="meta">分钟</span>
          </div>
          <div class="sp-custom-grid">
            <div class="sp-custom-col">
              <div class="nt-sub-title">备选题库与课程知识砖</div>
              <div class="toolbar" style="gap:6px">
                <input id="sp-custom-search" placeholder="搜索标题 / ID / 章节…" style="flex:1;min-width:120px">
                <select id="sp-custom-source">
                  <option value="all">全部来源</option>
                  <option value="question">题库题目</option>
                  <option value="brick">知识砖（例题/考点）</option>
                </select>
              </div>
              <div class="sp-custom-list" id="sp-custom-candidates"></div>
            </div>
            <div class="sp-custom-col">
              <div class="toolbar" style="gap:6px;margin-bottom:6px;align-items:center">
                <div class="nt-sub-title" style="margin:0">已选题目篮<span id="sp-basket-total-meta" class="meta"></span></div>
                <div class="seg" id="sp-basket-scope-switch" style="margin-left:auto" aria-label="题目篮范围">
                  <button type="button" data-basket-scope="course" class="active">本课 (<span id="sp-basket-count">0</span>)</button>
                  <button type="button" data-basket-scope="all">全部课程 (<span id="sp-basket-all-count">0</span>)</button>
                </div>
              </div>
              <div class="toolbar" style="gap:6px">
                <span class="meta">批量留白行 (0–8)：</span>
                <input type="number" id="sp-custom-blank-batch" value="2" min="0" max="8" style="width:64px">
                <button type="button" class="btn small" id="sp-custom-blank-apply">一键设置</button>
                <button type="button" class="btn ghost small" id="sp-custom-sort">按章节/来源整理</button>
                <button type="button" class="btn ghost small" id="sp-custom-clear">清空本课</button>
              </div>
              <div class="toolbar" style="gap:6px;margin-top:4px;flex-wrap:wrap;align-items:center">
                <div class="seg" id="sp-basket-ans-switch" aria-label="复习卷答案位置">
                  <button type="button" data-basket-ans="inline">答案随题</button>
                  <button type="button" data-basket-ans="appendix" class="active">卷末附录</button>
                  <button type="button" data-basket-ans="none">无答案刷题</button>
                </div>
                <label class="meta" style="display:inline-flex;align-items:center;gap:4px">
                  <input type="checkbox" id="sp-custom-clear-after"> 生成后清空</label>
                <button type="button" class="btn small" id="sp-basket-export" style="margin-left:auto" disabled>直出离线复习卷</button>
                <button type="button" class="btn primary small" id="sp-custom-generate" disabled>生成自选双卷</button>
              </div>
              <div class="sp-custom-list" id="sp-custom-basket"></div>
            </div>
          </div>
        </div>
        <div id="sp-exam-stats"></div>
        <div id="sp-paper"></div>
      </div>
      <div class="card">
        <div class="card-hd"><h2>图片错题入库</h2>
          <span class="sub">支持 OCR / 视觉钩子，失败时手动补题干</span></div>
        <div class="toolbar">
          <select id="sp-ingest-course" class="sp-course-select"></select>
          <input type="file" id="sp-ingest-image" accept="image/*">
          <input id="sp-ingest-bricks" placeholder="关联砖块（可选，逗号分隔）" style="min-width:260px">
        </div>
        <textarea id="sp-ingest-text" placeholder="手动题干（无本地 OCR 时必填；有图片时优先尝试 OCR/视觉钩子）"></textarea>
        <div class="actions"><button class="btn primary" id="sp-ingest-submit">录入错题</button></div>
      </div>`;
    panel.querySelector("#sp-exam-generate").onclick = ()=>generate(panel);
    panel.querySelector("#sp-custom-generate").onclick = ()=>generateCustom(panel);
    const archiveToggle = panel.querySelector("#sp-exam-archive-toggle");
    if(archiveToggle){
      archiveToggle.onclick = async ()=>{
        SHOW_ARCHIVED = !SHOW_ARCHIVED;
        archiveToggle.classList.toggle("active", SHOW_ARCHIVED);
        archiveToggle.setAttribute("aria-pressed", SHOW_ARCHIVED ? "true" : "false");
        archiveToggle.textContent = SHOW_ARCHIVED ? "返回活跃备考" : "已结课 / 归档";
        await load(panel);
      };
    }
    const basketExportBtn = panel.querySelector("#sp-basket-export");
    if(basketExportBtn) basketExportBtn.onclick = ()=>exportBasketReview(panel);
    panel.querySelectorAll("[data-basket-scope]").forEach(btn=>{
      btn.onclick = ()=>{
        BASKET_SCOPE = btn.dataset.basketScope === "all" ? "all" : "course";
        panel.querySelectorAll("[data-basket-scope]").forEach(other=>
          other.classList.toggle("active", other === btn));
        renderCustomBasket(panel);
      };
    });
    panel.querySelectorAll("[data-basket-ans]").forEach(btn=>{
      btn.onclick = ()=>{
        const next = String(btn.dataset.basketAns || "appendix");
        BASKET_ANS_MODE = ["inline", "appendix", "none"].includes(next) ? next : "appendix";
        panel.querySelectorAll("[data-basket-ans]").forEach(other=>
          other.classList.toggle("active", other === btn));
      };
    });
    panel.querySelector("#sp-ingest-submit").onclick = ()=>ingest(panel);
    panel.querySelectorAll("[data-builder-mode]").forEach(btn=>{
      btn.onclick = ()=>{
        BUILDER_MODE = btn.dataset.builderMode === "custom" ? "custom" : "random";
        panel.querySelectorAll("[data-builder-mode]").forEach(other=>
          other.classList.toggle("active", other === btn));
        const customBox = panel.querySelector("#sp-custom-builder");
        const countEl = panel.querySelector("#sp-exam-count");
        const seedEl = panel.querySelector("#sp-exam-seed");
        const prereqEl = panel.querySelector("#sp-exam-prereq") && panel.querySelector("#sp-exam-prereq").closest("label");
        const genBtn = panel.querySelector("#sp-exam-generate");
        const isCustom = BUILDER_MODE === "custom";
        if(customBox) customBox.style.display = isCustom ? "" : "none";
        if(countEl) countEl.style.display = isCustom ? "none" : "";
        if(seedEl) seedEl.style.display = isCustom ? "none" : "";
        if(prereqEl) prereqEl.style.display = isCustom ? "none" : "";
        if(genBtn) genBtn.style.display = isCustom ? "none" : "";
        if(isCustom) renderCustomBuilder(panel);
      };
    });
    panel.querySelector("#sp-exam-course").addEventListener("change", ()=>{
      renderCustomBuilder(panel);
    });
    panel.querySelector("#sp-custom-search").addEventListener("input", ()=>renderCustomCandidates(panel));
    panel.querySelector("#sp-custom-source").addEventListener("change", ()=>renderCustomCandidates(panel));
    panel.querySelector("#sp-custom-blank-apply").onclick = ()=>{
      const val = clampBlank(panel.querySelector("#sp-custom-blank-batch").value);
      const course = selectedCourse(panel);
      const api = window.FolioForgeExamBasket;
      const targetCourse = BASKET_SCOPE === "all" ? "" : (course ? course.slug : "");
      if(api && (BASKET_SCOPE === "all" || course)){
        api.setAllBlankLines(targetCourse, val);
      }
      renderCustomBasket(panel);
    };
    const sortBtn = panel.querySelector("#sp-custom-sort");
    if(sortBtn){
      sortBtn.onclick = ()=>{
        const course = selectedCourse(panel);
        const api = window.FolioForgeExamBasket;
        const targetCourse = BASKET_SCOPE === "all" ? "" : (course ? course.slug : "");
        if(api && typeof api.sortBySource === "function"){
          api.sortBySource(targetCourse);
          renderCustomBasket(panel);
          F.toast("已按章节与来源讲次整理排序");
        }
      };
    }
    const clearBtn = panel.querySelector("#sp-custom-clear");
    if(clearBtn){
      clearBtn.onclick = ()=>{
        const course = selectedCourse(panel);
        const api = window.FolioForgeExamBasket;
        if(api){
          api.clear(BASKET_SCOPE === "all" ? "" : (course ? course.slug : ""));
        }
        renderCustomBuilder(panel);
      };
    }
    if(BASKET_UNSUB){ BASKET_UNSUB(); BASKET_UNSUB = null; }
    ensureSharedBasket(()=>{
      if(window.FolioForgeExamBasket){
        BASKET_UNSUB = window.FolioForgeExamBasket.subscribe(()=>{
          if(LAST_PANEL && BUILDER_MODE === "custom") renderCustomBuilder(LAST_PANEL);
        });
      }
      if(LAST_PANEL && BUILDER_MODE === "custom") renderCustomBuilder(LAST_PANEL);
    });
  }

  function renderCustomBuilder(panel){
    renderCustomCandidates(panel);
    renderCustomBasket(panel);
  }

  function renderCustomCandidates(panel){
    const box = panel.querySelector("#sp-custom-candidates");
    if(!box) return;
    const course = selectedCourse(panel);
    const pool = customPool(course);
    const query = String((panel.querySelector("#sp-custom-search") || {}).value || "").trim().toLowerCase();
    const srcFilter = String((panel.querySelector("#sp-custom-source") || {}).value || "all");
    const basket = basketItems(course ? course.slug : "");
    const pickedKeys = new Set(basket.map(item=>`${basketSourceType(item)}|${basketItemId(item)}`));
    const filtered = pool.filter(item=>{
      if(srcFilter !== "all" && item.source_type !== srcFilter) return false;
      if(!query) return true;
      const hay = [item.id, item.title, item.chapter, ...(item.tags || [])].join(" ").toLowerCase();
      return hay.includes(query);
    });
    if(!filtered.length){
      box.innerHTML = `<div class="empty">没有匹配的备选题目或知识砖。</div>`;
      return;
    }
    box.innerHTML = filtered.slice(0, 80).map(item=>{
      const key = `${item.source_type}|${item.id}`;
      const picked = pickedKeys.has(key);
      const isExcluded = String(item.exam_scope || "").toLowerCase() === "excluded";
      const typeBadge = item.source_type === "brick"
        ? badge("violet", item.kind_label || "知识砖")
        : badge("blue", "题库");
      return `<div class="sp-cand-row" data-cand-key="${esc(key)}">
        <div class="grow">
          <div>${typeBadge} <b>${mdInline(item.title)}</b>
            ${isExcluded ? `<span class="sp-scope-warn" title="当前考纲标为 excluded，自选入卷会提示范围提醒">超纲 / excluded</span>` : ""}</div>
          <div class="meta">${esc(item.id)}${item.chapter ? " · " + esc(item.chapter) : ""}</div>
        </div>
        <button type="button" class="btn small ${picked ? "ghost" : "primary"}"
          data-pick-cand="${esc(key)}">${picked ? "移出" : "+ 选入"}</button>
      </div>`;
    }).join("");
    RT.renderMath(box);
    box.querySelectorAll("[data-pick-cand]").forEach(btn=>{
      btn.onclick = ()=>{
        const key = btn.dataset.pickCand;
        const api = window.FolioForgeExamBasket;
        const cSlug = course ? course.slug : "";
        const found = pool.find(row=>`${row.source_type}|${row.id}` === key);
        if(!api || !found || !cSlug) return;
        const batchEl = panel.querySelector("#sp-custom-blank-batch");
        const res = api.toggle({
          item_id: found.id,
          kind: found.source_type === "brick" ? (found.kind || "brick") : "question",
          course: cSlug,
          title: found.title || found.id,
          source_stem: found.lecture_stem || "",
          blank_lines: clampBlank(batchEl ? batchEl.value : 2),
          exam_scope: found.exam_scope || "",
        });
        if(res && !res.ok && res.reason === "limit") F.toast("组卷篮最多保存 100 道题");
        renderCustomBuilder(panel);
      };
    });
  }

  function courseDisplayName(slug){
    const hit = (EXAM.courses || []).find(c=>c.slug === slug);
    return (hit && hit.name) || slug || "未指定课程";
  }

  function renderBasketRow(item, idx, scopeByKey, showCourse){
    const itemId = basketItemId(item);
    const srcType = basketSourceType(item);
    const scope = String(item.exam_scope || scopeByKey[`${item.course || ""}::${srcType}|${itemId}`] ||
      scopeByKey[`${srcType}|${itemId}`] || "").toLowerCase();
    const isExcluded = scope === "excluded";
    const metaBits = [
      showCourse && item.course ? courseDisplayName(item.course) : "",
      srcType === "brick" ? "知识砖" : "题库",
      itemId,
      item.source_stem || "",
    ].filter(Boolean);
    return `<div class="sp-basket-row" data-basket-idx="${idx}">
      <span class="nt-picked-order">${idx + 1}</span>
      <div class="grow">
        <div><b>${mdInline(item.title)}</b>
          ${isExcluded ? `<span class="sp-scope-warn">excluded 范围提醒</span>` : ""}</div>
        <div class="meta">${esc(metaBits.join(" · "))}</div>
      </div>
      <label class="meta" style="display:inline-flex;align-items:center;gap:4px">留白
        <input type="number" min="0" max="8" value="${clampBlank(item.blank_lines)}"
          data-basket-blank="${idx}" style="width:52px"></label>
      <button type="button" class="btn ghost small" data-basket-move="${idx}|-1"
        ${idx === 0 ? "disabled" : ""}>↑</button>
      <button type="button" class="btn ghost small" data-basket-move="${idx}|1">↓</button>
      <button type="button" class="btn ghost small" data-basket-drop="${idx}">移除</button>
    </div>`;
  }

  function renderCustomBasket(panel){
    const box = panel.querySelector("#sp-custom-basket");
    const countEl = panel.querySelector("#sp-basket-count");
    const allCountEl = panel.querySelector("#sp-basket-all-count");
    const totalMetaEl = panel.querySelector("#sp-basket-total-meta");
    const runBtn = panel.querySelector("#sp-custom-generate");
    const exportBtn = panel.querySelector("#sp-basket-export");
    const sortBtn = panel.querySelector("#sp-custom-sort");
    const clearBtn = panel.querySelector("#sp-custom-clear");
    const course = selectedCourse(panel);
    const cSlug = course ? course.slug : "";
    const courseBasket = basketItems(cSlug);
    const allBasket = basketItems("");
    const activeBasket = BASKET_SCOPE === "all" ? allBasket : courseBasket;
    const scopeByKey = {};
    (EXAM.courses || []).forEach(c=>{
      customPool(c).forEach(row=>{
        scopeByKey[`${c.slug}::${row.source_type}|${row.id}`] = String(row.exam_scope || "").toLowerCase();
        if(c.slug === cSlug){
          scopeByKey[`${row.source_type}|${row.id}`] = String(row.exam_scope || "").toLowerCase();
        }
      });
    });
    if(countEl) countEl.textContent = String(courseBasket.length);
    if(allCountEl) allCountEl.textContent = String(allBasket.length);
    if(totalMetaEl){
      totalMetaEl.textContent = allBasket.length > courseBasket.length
        ? ` · 跨课共 ${allBasket.length} 题` : "";
    }
    if(clearBtn) clearBtn.textContent = BASKET_SCOPE === "all" ? "清空全部" : "清空本课";
    if(sortBtn) sortBtn.disabled = activeBasket.length < 2;
    if(runBtn) runBtn.disabled = activeBasket.length === 0;
    if(exportBtn) exportBtn.disabled = activeBasket.length === 0;
    if(!box) return;
    if(!activeBasket.length){
      box.innerHTML = `<div class="empty">从左侧勾选题目，或在「笔记 / 速读 / 刷题 / 看板」视图点「+ 加入组卷篮」。</div>`;
      return;
    }
    if(BASKET_SCOPE === "all"){
      const groups = [];
      const byCourse = {};
      activeBasket.forEach((item, idx)=>{
        const key = item.course || "__none__";
        if(!byCourse[key]){
          byCourse[key] = {course: item.course || "", rows: []};
          groups.push(byCourse[key]);
        }
        byCourse[key].rows.push({item, idx});
      });
      box.innerHTML = groups.map(group=>{
        const header = `<div class="meta" style="font-weight:600;padding:4px 2px;margin-top:4px;border-bottom:1px dashed var(--line)">
          ${esc(courseDisplayName(group.course))}（${group.rows.length} 题）</div>`;
        return header + group.rows.map(r=>renderBasketRow(r.item, r.idx, scopeByKey, false)).join("");
      }).join("");
    }else{
      box.innerHTML = activeBasket.map((item, idx)=>renderBasketRow(item, idx, scopeByKey, false)).join("");
    }
    activeBasket.forEach((_item, idx)=>{
      const down = box.querySelector(`[data-basket-move="${idx}|1"]`);
      if(down && idx === activeBasket.length - 1) down.disabled = true;
    });
    RT.renderMath(box);
    const scopeArg = item => (BASKET_SCOPE === "all" ? "" : (cSlug || item.course || ""));
    box.querySelectorAll("[data-basket-blank]").forEach(input=>{
      input.onchange = ()=>{
        const idx = Number(input.dataset.basketBlank);
        const row = activeBasket[idx];
        const api = window.FolioForgeExamBasket;
        if(row && api){
          const next = api.setBlankLines(row.course || cSlug, basketItemId(row), input.value, row.kind);
          if(next != null) input.value = String(next);
        }
      };
    });
    box.querySelectorAll("[data-basket-move]").forEach(btn=>{
      btn.onclick = ()=>{
        const parts = btn.dataset.basketMove.split("|").map(Number);
        const row = activeBasket[parts[0]];
        const api = window.FolioForgeExamBasket;
        if(row && api){
          api.move(scopeArg(row), basketItemId(row), parts[1], row.kind);
          renderCustomBasket(panel);
        }
      };
    });
    box.querySelectorAll("[data-basket-drop]").forEach(btn=>{
      btn.onclick = ()=>{
        const idx = Number(btn.dataset.basketDrop);
        const row = activeBasket[idx];
        const api = window.FolioForgeExamBasket;
        if(row && api){
          api.remove(row.course || cSlug, basketItemId(row), row.kind);
          renderCustomBuilder(panel);
        }
      };
    });
  }

  function renderStats(panel){
    const statsBox = panel.querySelector("#sp-exam-stats");
    const hasCourses = (EXAM.courses || []).length > 0;
    panel.querySelector("#sp-exam-generate").disabled = !hasCourses;
    panel.querySelector("#sp-ingest-submit").disabled = !hasCourses;
    if(!hasCourses){
      statsBox.innerHTML = `<div class="empty">还没有空间。先到「空间与资料」新建空间或加载演示数据。
        <div class="empty-actions">${F.emptyButton("spaces", "去空间", true)}</div></div>`;
      F.bindEmptyActions(statsBox);
      return;
    }
    statsBox.innerHTML = EXAM.courses.map(course=>`
      <div class="space-block"><div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
          <h3 style="margin:0">${esc(course.name)}</h3>
          ${(course.wrong_items || []).length ? `<button type="button" class="btn ghost small"
            data-course-wrong-basket="${esc(course.slug)}">错题本入篮（${course.wrong_items.length}）</button>` : ""}
        </div>
        <div class="meta">题库 ${course.questions} 题 · 错题 ${course.wrong_questions} 条 ·
          砖块 ${course.bricks} 块 · 红 ${(course.mastery_counts || {}).red || 0} /
          黄 ${(course.mastery_counts || {}).yellow || 0}</div>
        ${(course.recent_exams || []).length ? `<div class="meta">最近试卷：
          ${course.recent_exams.map(item=>esc(item.exam_id)).join("、")}</div>` : ""}
        ${(course.questions_list || []).length ? `<details class="lecture"><summary>
          <span class="badge blue">题库</span>
          <span class="lec-title">题目索引（前 ${course.questions_list.length} 题）</span>
          </summary><div class="lec-body">
          ${course.questions_list.map(question=>`<div class="item" data-qid="${esc(question.question_id)}">
            <div class="title">${mdInline(question.title)}</div>
            <div class="meta">${esc(question.question_id)} · ${esc(question.chapter || "")} ·
              难度 ${question.difficulty}
              ${(question.tags || []).map(tag=>badge("slate", tag)).join(" ")}</div>
          </div>`).join("")}
          </div></details>` : ""}
      </div>`).join("");
    RT.renderMath(statsBox);
    statsBox.querySelectorAll("[data-course-wrong-basket]").forEach(btn=>{
      btn.onclick = ()=>{
        const cSlug = btn.dataset.courseWrongBasket;
        const course = (EXAM.courses || []).find(c=>c.slug === cSlug);
        const items = ((course && course.wrong_items) || []).map(w=>({
          item_id: w.question_id,
          kind: String(w.question_id || "").startsWith("brick:") ? "brick" : "question",
          course: cSlug,
          title: w.title || w.question_id,
          chapter: w.chapter || "",
        }));
        void batchAddBasket(items, cSlug);
      };
    });
    if(BUILDER_MODE === "custom") renderCustomBuilder(panel);
  }

  async function load(panel){
    LAST_PANEL = panel;
    try{
      EXAM = await F.api("/api/exam" + (SHOW_ARCHIVED ? "?include_archived=1" : ""));
      const courseSelect = panel.querySelector("#sp-exam-course");
      const ingestSelect = panel.querySelector("#sp-ingest-course");
      const prevCourse = courseSelect ? courseSelect.value : "";
      const options = (EXAM.courses || []).map(course=>{
        const tags = [];
        if(course.archived) tags.push(course.auto_archived ? "已考完·自动归档" : "已结课/归档");
        if(course.inherited_from) tags.push("沿用主课归档");
        if(course.evergreen) tags.push("常青");
        if(course.review_active) tags.push("复习已激活");
        const suffix = tags.length ? "（" + tags.join(" · ") + "）" : "";
        return `<option value="${esc(course.slug)}">${esc(course.name)}${suffix}</option>`;
      }).join("");
      if(courseSelect) courseSelect.innerHTML = options;
      if(ingestSelect) ingestSelect.innerHTML = options;
      const wanted = PENDING_COURSE
        || (prevCourse && (EXAM.courses || []).some(course=>course.slug === prevCourse)
          ? prevCourse : "");
      if(wanted){
        const hasTarget = (EXAM.courses || []).some(course=>course.slug === wanted);
        if(hasTarget && courseSelect){
          courseSelect.value = wanted;
          if(ingestSelect) ingestSelect.value = wanted;
        }
        if(PENDING_COURSE) PENDING_COURSE = "";
      }
      renderStats(panel);
      const paper = panel.querySelector("#sp-paper");
      if(!(paper.querySelector(".item") || paper.querySelector(".empty"))){
        const anyQuestions = (EXAM.courses || []).some(course=>Number(course.questions || 0) > 0);
        paper.innerHTML = anyQuestions ? "" : `<div class="empty">当前没有活跃备考科目的题目；已结课/归档科目可点右上角「已结课 / 归档」查看历史题库与错题。若尚未导入资料，可先导入题库或生成知识砖后再组卷。
          <div class="empty-actions">${F.emptyButton("spaces", "去导入资料")}</div></div>`;
        F.bindEmptyActions(paper);
      }
    }catch(err){
      panel.querySelector("#sp-exam-stats").innerHTML =
        `<div class="empty">${esc(err.message)}</div>`;
    }
  }
  function existsCourse(flag){ return Boolean(flag); }

  function questionCard(question, index, paperCourse){
    const qid = String(question.question_id || "");
    const safeId = qid.replace(/[^A-Za-z0-9_-]/g, "_");
    const firstBrick = Array.isArray(question.brick_ids) && question.brick_ids[0]
      ? String(question.brick_ids[0]) : (question.brick_id ? String(question.brick_id) : "");
    const stemFromBrick = firstBrick.includes("#") ? firstBrick.split("#")[0] : "";
    const stemFromId = qid.startsWith("brick:") && qid.includes("#")
      ? qid.slice("brick:".length).split("#")[0] : "";
    const jumpStem = String(question.lecture_stem || stemFromBrick || stemFromId || "").trim();
    const jumpCourse = String(question.source_course || paperCourse || "").trim();
    return `<div class="item exam-question" data-qid="${esc(qid)}">
      <div class="title">${index + 1}. ${mdInline(question.title)}（${question.points} 分）
        ${question.range_warning ? `<span class="sp-scope-warn">excluded 范围提醒</span>` : ""}</div>
      <div class="meta">${esc(qid)} · ${esc(question.chapter || "")} ·
        难度 ${question.difficulty}</div>
      ${question.stem_md ? `<div class="md question-stem">${RT.mdToHtml(question.stem_md)}</div>` : ""}
      <div class="actions">
        ${[1, 2, 3].map(level=>`<button class="btn small" data-hint="${esc(qid)}"
          data-level="${level}">提示 ${level}</button>`).join("")}
        ${question.answer_md ? `<button class="btn ghost small" data-answer="${esc(qid)}">显示解析</button>` : ""}
        ${jumpStem ? `<button type="button" class="btn ghost small" data-exam-jump-notes="${esc(jumpStem)}"
          data-exam-jump-brick="${esc(firstBrick)}" data-exam-jump-course="${esc(jumpCourse)}">回到对应知识点/讲义</button>` : ""}
        <button class="btn small" data-grade="${esc(qid)}"
          data-result="wrong" style="color:var(--red)">答错</button>
        <button class="btn small" data-grade="${esc(qid)}"
          data-result="correct" style="color:var(--green)">答对</button>
      </div>
      <div class="md exam-hint" id="sp-hint-${safeId}"></div>
      ${question.answer_md ? `<div class="md exam-answer" id="sp-answer-${safeId}" style="display:none">
        <b>解析</b>${RT.mdToHtml(question.answer_md)}</div>` : ""}
    </div>`;
  }

  const PDF_BACKEND_LABELS = {
    browser_katex: "KaTeX PDF",
    xelatex: "XeLaTeX",
    reportlab: "纯文本降级",
    none: "Markdown / HTML",
  };

  function artifactsBarHtml(result, paper){
    const artifacts = (result && result.artifacts) || (paper && paper.artifacts) || [];
    const rangeWarnings = (result && result.range_warnings) || (paper && paper.range_warnings) || [];
    const warnHtml = rangeWarnings.length
      ? `<div class="sp-range-warnings">范围提醒：${rangeWarnings.map(w=>esc(w)).join("；")}</div>`
      : "";
    if(!artifacts.length) return warnHtml;
    const backend = (result && result.pdf_backend) || (paper && paper.pdf_backend) || "none";
    const backendLabel = PDF_BACKEND_LABELS[backend] || backend;
    const buttons = artifacts.map(art=>{
      const isHtml = art.format === "html";
      const dlAttr = isHtml ? "" : ` download="${esc(art.filename)}"`;
      return `<a class="btn small ${art.role === "student" && art.format !== "md" ? "primary" : ""}"
        href="${esc(art.url)}"${dlAttr}
        target="_blank" rel="noreferrer">${esc(art.label)}</a>`;
    }).join("");
    return `${warnHtml}<div class="sp-exam-artifacts">
      <b>双卷导出</b>
      ${buttons}
      <span class="meta">PDF 引擎：${esc(backendLabel)}</span>
    </div>`;
  }

  function wrongCountForPaper(paper){
    const qs = (paper && paper.questions) || [];
    return qs.filter(q=>PAPER_GRADED[q.question_id] !== "correct").length;
  }

  function paintGeneratedPaper(panel, result){
    const paper = result && result.paper;
    if(!paper){ F.toast("组卷结果为空"); return; }
    ANSWERS_OPEN = {};
    PAPER_GRADED = {};
    const paperBox = panel.querySelector("#sp-paper");
    paperBox.innerHTML = `<div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
        <h3 style="margin:0">${esc(paper.paper_title || paper.exam_id)} · 限时 ${paper.duration_min} 分钟</h3>
        <button type="button" class="btn small" id="sp-paper-wrong-basket" style="margin-left:auto">
          错题全部入篮（<span id="sp-paper-wrong-cnt">${wrongCountForPaper(paper)}</span>）</button>
      </div>
      ${artifactsBarHtml(result, paper)}
      ${paper.questions.map((question, index)=>questionCard(question, index, paper.course_slug)).join("")}`;
    RT.renderMath(paperBox);
    const wrongBatchBtn = paperBox.querySelector("#sp-paper-wrong-basket");
    if(wrongBatchBtn){
      wrongBatchBtn.onclick = ()=>{
        const picked = (paper.questions || []).filter(q=>PAPER_GRADED[q.question_id] !== "correct");
        const payloads = picked.map(q=>({
          item_id: q.brick_id || q.question_id,
          kind: q.source_type === "brick" ? "brick" : "question",
          course: q.source_course || paper.course_slug || "",
          title: q.title || q.question_id,
          source_stem: q.source_label || q.chapter || "",
          blank_lines: clampBlank(q.blank_lines),
          exam_scope: q.exam_scope || "core",
        }));
        void batchAddBasket(payloads, paper.course_slug || "");
      };
    }
    paperBox.querySelectorAll("button[data-hint]").forEach(btn=>{
      btn.onclick = async ()=>{
        try{
          const data = await F.action("exam.hint", {course: paper.course_slug,
            question_id: btn.dataset.hint, level: Number(btn.dataset.level)});
          const safeId = btn.dataset.hint.replace(/[^A-Za-z0-9_-]/g, "_");
          const target = document.getElementById("sp-hint-" + safeId);
          target.innerHTML = `<b>提示 ${data.level}/3</b>` +
            RT.mdToHtml(data.hint || "（空）");
          RT.renderMath(target);
        }catch(err){ F.toast(err.message); }
      };
    });
    paperBox.querySelectorAll("button[data-exam-jump-notes]").forEach(btn=>{
      btn.onclick = ()=>{
        const stem = btn.dataset.examJumpNotes || "";
        const brickId = btn.dataset.examJumpBrick || "";
        const cSlug = btn.dataset.examJumpCourse || paper.course_slug || "";
        if(!stem || !cSlug) return;
        if(F.openNotesLecture){
          F.openNotesLecture(cSlug, stem, {
            highlightBrick: brickId,
            returnTab: "exam",
            returnLabel: "← 返回模拟考",
          });
        }
        F.switchTab("notes");
      };
    });
    paperBox.querySelectorAll("button[data-answer]").forEach(btn=>{
      btn.onclick = ()=>{
        const safeId = btn.dataset.answer.replace(/[^A-Za-z0-9_-]/g, "_");
        const target = document.getElementById("sp-answer-" + safeId);
        if(!target) return;
        const open = target.style.display === "none";
        target.style.display = open ? "" : "none";
        btn.textContent = open ? "收起解析" : "显示解析";
        if(open) RT.renderMath(target);
      };
    });
    paperBox.querySelectorAll("button[data-grade]").forEach(btn=>{
      btn.onclick = async ()=>{
        const qid = btn.dataset.grade;
        const verdict = btn.dataset.result;
        PAPER_GRADED[qid] = verdict;
        const card = btn.closest(".exam-question");
        if(card){
          card.querySelectorAll("button[data-grade]").forEach(other=>{
            other.classList.toggle("active", other === btn);
          });
        }
        const cntEl = paperBox.querySelector("#sp-paper-wrong-cnt");
        if(cntEl) cntEl.textContent = String(wrongCountForPaper(paper));
        try{
          await F.action("exam.grade", {course: paper.course_slug,
            question_id: qid, result: verdict});
          F.toast("已记录答题结果");
          await load(panel);
        }catch(err){ F.toast(err.message); }
      };
    });
  }

  async function generate(panel){
    const course = panel.querySelector("#sp-exam-course").value;
    if(!course){ F.toast("请先新建空间或加载演示数据"); return; }
    try{
      const result = await F.action("exam.paper", {
        course, mode: panel.querySelector("#sp-exam-mode").value,
        limit: Number(panel.querySelector("#sp-exam-count").value) || 5,
        seed: panel.querySelector("#sp-exam-seed").value
          ? Number(panel.querySelector("#sp-exam-seed").value) : null,
        include_prereq: Boolean(panel.querySelector("#sp-exam-prereq")
          && panel.querySelector("#sp-exam-prereq").checked)});
      paintGeneratedPaper(panel, result);
    }catch(err){ F.toast(err.message); }
  }

  async function exportBasketReview(panel){
    const course = selectedCourse(panel);
    const cSlug = course ? course.slug : "";
    const api = window.FolioForgeExamBasket;
    const basket = api ? api.list(BASKET_SCOPE === "all" ? "" : cSlug) : [];
    if(!basket.length){ F.toast("请先向组卷篮加入至少 1 道题目或知识砖"); return; }
    const btn = panel.querySelector("#sp-basket-export");
    if(btn) btn.disabled = true;
    try{
      const selected_items = basket.map(item=>({
        id: basketItemId(item),
        source_type: basketSourceType(item),
        course: item.course || cSlug,
        blank_lines: clampBlank(item.blank_lines),
      }));
      const primaryCourse = cSlug || (basket[0] && basket[0].course) || "";
      const result = await F.api("/api/exam/basket_export", {
        method: "POST",
        body: JSON.stringify({
          course: primaryCourse,
          mode: panel.querySelector("#sp-exam-mode").value || "written",
          duration: Number((panel.querySelector("#sp-custom-duration") || {}).value) || 90,
          paper_title: String((panel.querySelector("#sp-custom-title") || {}).value || "").trim(),
          answer_placement: BASKET_ANS_MODE,
          selected_items,
        }),
      });
      paintGeneratedPaper(panel, result);
      const clearAfter = panel.querySelector("#sp-custom-clear-after");
      if(clearAfter && clearAfter.checked && api){
        api.clear(BASKET_SCOPE === "all" ? "" : cSlug);
        renderCustomBuilder(panel);
      }
      F.toast("已直出离线 KaTeX 复习卷");
    }catch(err){
      F.toast(err.message);
    }finally{
      if(btn) btn.disabled = basketItems(BASKET_SCOPE === "all" ? "" : cSlug).length === 0;
    }
  }

  async function generateCustom(panel){
    const course = panel.querySelector("#sp-exam-course").value;
    if(!course){ F.toast("请先新建空间或加载演示数据"); return; }
    const api = window.FolioForgeExamBasket;
    const basket = api ? api.list(course) : [];
    if(!basket.length){ F.toast("本课组卷篮为空；若需跨课直出，请点「直出离线复习卷」"); return; }
    const btn = panel.querySelector("#sp-custom-generate");
    if(btn) btn.disabled = true;
    try{
      const selected_items = api ? api.toSelectedItems(course) : basket.map(item=>({
        id: basketItemId(item),
        source_type: basketSourceType(item),
        blank_lines: clampBlank(item.blank_lines),
      }));
      const result = await F.action("exam.paper", {
        course,
        mode: panel.querySelector("#sp-exam-mode").value || "written",
        duration: Number((panel.querySelector("#sp-custom-duration") || {}).value) || 120,
        paper_title: String((panel.querySelector("#sp-custom-title") || {}).value || "").trim(),
        selected_items,
      });
      paintGeneratedPaper(panel, result);
      const clearAfter = panel.querySelector("#sp-custom-clear-after");
      if(clearAfter && clearAfter.checked && api){
        api.clear(course);
        renderCustomBuilder(panel);
      }
      F.toast("已生成自选双卷（学生原卷 / 教师解析卷）");
    }catch(err){
      F.toast(err.message);
    }finally{
      if(btn) btn.disabled = basketItems(course).length === 0;
    }
  }

  async function ingest(panel){
    const course = panel.querySelector("#sp-ingest-course").value;
    if(!course){ F.toast("请先新建空间或加载演示数据"); return; }
    const file = panel.querySelector("#sp-ingest-image").files[0];
    let imageBase64 = "";
    if(file){
      const buffer = await file.arrayBuffer();
      const bytes = new Uint8Array(buffer);
      let binary = "";
      bytes.forEach(value=>{ binary += String.fromCharCode(value); });
      imageBase64 = btoa(binary);
    }
    const brickIds = panel.querySelector("#sp-ingest-bricks").value
      .split(",").map(item=>item.trim()).filter(Boolean);
    try{
      const data = await F.api("/api/ingest/wrong-image", {method:"POST",
        body: JSON.stringify({course, image_base64: imageBase64,
          text: panel.querySelector("#sp-ingest-text").value,
          brick_ids: brickIds})});
      if(data.status === "needs_text"){ F.toast(data.error || "需要手动题干"); return; }
      F.toast("已录入错题：" + data.question_id);
      await load(panel);
    }catch(err){ F.toast(err.message); }
  }

  function mountExam(panel, options){
    options = options || {};
    if(options.course) PENDING_COURSE = String(options.course || "");
    LAST_PANEL = panel;
    if(!panel.querySelector("#sp-exam-course")) skeleton(panel);
    load(panel);
  }

  F.openExamCourse = function(slug){
    const target = String(slug || "");
    PENDING_COURSE = target;
    if(typeof F.setStudyIntent === "function") F.setStudyIntent("exam", target);
    if(typeof F.openStudySubview === "function"){
      F.openStudySubview("exam", {course: target});
      return;
    }
    if(typeof F.switchTab === "function"){
      F.switchTab("recall", {keepStudyView: true});
    }
  };

  F.mountExam = mountExam;
  F.registerTab("exam", mountExam);
})();
