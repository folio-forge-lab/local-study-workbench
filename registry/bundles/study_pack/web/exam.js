/* Study Pack · 考试：随机/自选组卷、双卷分离导出、渐进提示、解析渲染与错题入库。 */
(function(){
  const F = window.FolioForge;
  let EXAM = {courses: []};
  let ANSWERS_OPEN = {};
  let LAST_PANEL = null;
  let PENDING_COURSE = "";
  let BUILDER_MODE = "random";
  let BASKET = [];

  function esc(value){ return F.esc(value); }
  function badge(cls, text){ return F.badge(cls, text); }
  function mdInline(text){ return F.mdInline ? F.mdInline(text || "") : esc(text); }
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
              <div class="nt-sub-title">已选题目篮（<span id="sp-basket-count">0</span> 题）</div>
              <div class="toolbar" style="gap:6px">
                <span class="meta">批量留白行 (0–8)：</span>
                <input type="number" id="sp-custom-blank-batch" value="2" min="0" max="8" style="width:64px">
                <button type="button" class="btn small" id="sp-custom-blank-apply">一键设置</button>
                <button type="button" class="btn primary small" id="sp-custom-generate" style="margin-left:auto" disabled>生成自选双卷</button>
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
      BASKET = [];
      renderCustomBuilder(panel);
    });
    panel.querySelector("#sp-custom-search").addEventListener("input", ()=>renderCustomCandidates(panel));
    panel.querySelector("#sp-custom-source").addEventListener("change", ()=>renderCustomCandidates(panel));
    panel.querySelector("#sp-custom-blank-apply").onclick = ()=>{
      const val = clampBlank(panel.querySelector("#sp-custom-blank-batch").value);
      BASKET = BASKET.map(item=>Object.assign({}, item, {blank_lines: val}));
      renderCustomBasket(panel);
    };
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
    const pickedKeys = new Set(BASKET.map(item=>`${item.source_type}|${item.id}`));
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
    F.renderMath(box);
    box.querySelectorAll("[data-pick-cand]").forEach(btn=>{
      btn.onclick = ()=>{
        const key = btn.dataset.pickCand;
        const idx = BASKET.findIndex(row=>`${row.source_type}|${row.id}` === key);
        if(idx >= 0){
          BASKET.splice(idx, 1);
        }else{
          const found = pool.find(row=>`${row.source_type}|${row.id}` === key);
          if(found){
            const batchEl = panel.querySelector("#sp-custom-blank-batch");
            BASKET.push(Object.assign({}, found, {
              blank_lines: clampBlank(batchEl ? batchEl.value : 2),
            }));
          }
        }
        renderCustomBuilder(panel);
      };
    });
  }

  function renderCustomBasket(panel){
    const box = panel.querySelector("#sp-custom-basket");
    const countEl = panel.querySelector("#sp-basket-count");
    const runBtn = panel.querySelector("#sp-custom-generate");
    if(countEl) countEl.textContent = String(BASKET.length);
    if(runBtn) runBtn.disabled = BASKET.length === 0;
    if(!box) return;
    if(!BASKET.length){
      box.innerHTML = `<div class="empty">从左侧勾选题目或例题砖块加入已选题目篮。</div>`;
      return;
    }
    box.innerHTML = BASKET.map((item, idx)=>{
      const isExcluded = String(item.exam_scope || "").toLowerCase() === "excluded";
      return `<div class="sp-basket-row" data-basket-idx="${idx}">
        <span class="nt-picked-order">${idx + 1}</span>
        <div class="grow">
          <div><b>${mdInline(item.title)}</b>
            ${isExcluded ? `<span class="sp-scope-warn">excluded 范围提醒</span>` : ""}</div>
          <div class="meta">${esc(item.source_type === "brick" ? "知识砖" : "题库")} · ${esc(item.id)}</div>
        </div>
        <label class="meta" style="display:inline-flex;align-items:center;gap:4px">留白
          <input type="number" min="0" max="8" value="${clampBlank(item.blank_lines)}"
            data-basket-blank="${idx}" style="width:52px"></label>
        <button type="button" class="btn ghost small" data-basket-move="${idx}|-1"
          ${idx === 0 ? "disabled" : ""}>↑</button>
        <button type="button" class="btn ghost small" data-basket-move="${idx}|1"
          ${idx === BASKET.length - 1 ? "disabled" : ""}>↓</button>
        <button type="button" class="btn ghost small" data-basket-drop="${idx}">移除</button>
      </div>`;
    }).join("");
    F.renderMath(box);
    box.querySelectorAll("[data-basket-blank]").forEach(input=>{
      input.onchange = ()=>{
        const idx = Number(input.dataset.basketBlank);
        if(BASKET[idx]){
          BASKET[idx].blank_lines = clampBlank(input.value);
          input.value = String(BASKET[idx].blank_lines);
        }
      };
    });
    box.querySelectorAll("[data-basket-move]").forEach(btn=>{
      btn.onclick = ()=>{
        const parts = btn.dataset.basketMove.split("|").map(Number);
        const from = parts[0], to = parts[0] + parts[1];
        if(to < 0 || to >= BASKET.length) return;
        const row = BASKET.splice(from, 1)[0];
        BASKET.splice(to, 0, row);
        renderCustomBasket(panel);
      };
    });
    box.querySelectorAll("[data-basket-drop]").forEach(btn=>{
      btn.onclick = ()=>{
        const idx = Number(btn.dataset.basketDrop);
        BASKET.splice(idx, 1);
        renderCustomBuilder(panel);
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
      <div class="space-block"><h3>${esc(course.name)}</h3>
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
    F.renderMath(statsBox);
    if(BUILDER_MODE === "custom") renderCustomBuilder(panel);
  }

  async function load(panel){
    LAST_PANEL = panel;
    try{
      EXAM = await F.api("/api/exam");
      const options = (EXAM.courses || []).map(course=>
        `<option value="${esc(course.slug)}">${esc(course.name)}</option>`).join("");
      panel.querySelector("#sp-exam-course").innerHTML = options;
      panel.querySelector("#sp-ingest-course").innerHTML = options;
      if(PENDING_COURSE){
        const hasTarget = (EXAM.courses || []).some(course=>course.slug === PENDING_COURSE);
        if(existsCourse(hasTarget)){
          panel.querySelector("#sp-exam-course").value = PENDING_COURSE;
          panel.querySelector("#sp-ingest-course").value = PENDING_COURSE;
        }
        PENDING_COURSE = "";
      }
      renderStats(panel);
      const paper = panel.querySelector("#sp-paper");
      if(!(paper.querySelector(".item") || paper.querySelector(".empty"))){
        const anyQuestions = (EXAM.courses || []).some(course=>Number(course.questions || 0) > 0);
        paper.innerHTML = anyQuestions ? "" : `<div class="empty">这些空间还没有题目。导入题库或生成知识砖后再组卷。
          <div class="empty-actions">${F.emptyButton("spaces", "去导入资料")}</div></div>`;
        F.bindEmptyActions(paper);
      }
    }catch(err){
      panel.querySelector("#sp-exam-stats").innerHTML =
        `<div class="empty">${esc(err.message)}</div>`;
    }
  }
  function existsCourse(flag){ return Boolean(flag); }

  function questionCard(question, index){
    const qid = String(question.question_id || "");
    const safeId = qid.replace(/[^A-Za-z0-9_-]/g, "_");
    return `<div class="item exam-question" data-qid="${esc(qid)}">
      <div class="title">${index + 1}. ${mdInline(question.title)}（${question.points} 分）
        ${question.range_warning ? `<span class="sp-scope-warn">excluded 范围提醒</span>` : ""}</div>
      <div class="meta">${esc(qid)} · ${esc(question.chapter || "")} ·
        难度 ${question.difficulty}</div>
      ${question.stem_md ? `<div class="md question-stem">${F.mdToHtml(question.stem_md)}</div>` : ""}
      <div class="actions">
        ${[1, 2, 3].map(level=>`<button class="btn small" data-hint="${esc(qid)}"
          data-level="${level}">提示 ${level}</button>`).join("")}
        ${question.answer_md ? `<button class="btn ghost small" data-answer="${esc(qid)}">显示解析</button>` : ""}
        <button class="btn small" data-grade="${esc(qid)}"
          data-result="wrong" style="color:var(--red)">答错</button>
        <button class="btn small" data-grade="${esc(qid)}"
          data-result="correct" style="color:var(--green)">答对</button>
      </div>
      <div class="md exam-hint" id="sp-hint-${safeId}"></div>
      ${question.answer_md ? `<div class="md exam-answer" id="sp-answer-${safeId}" style="display:none">
        <b>解析</b>${F.mdToHtml(question.answer_md)}</div>` : ""}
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

  function paintGeneratedPaper(panel, result){
    const paper = result && result.paper;
    if(!paper){ F.toast("组卷结果为空"); return; }
    ANSWERS_OPEN = {};
    const paperBox = panel.querySelector("#sp-paper");
    paperBox.innerHTML = `<h3>${esc(paper.paper_title || paper.exam_id)} · 限时 ${paper.duration_min} 分钟</h3>
      ${artifactsBarHtml(result, paper)}
      ${paper.questions.map((question, index)=>questionCard(question, index)).join("")}`;
    F.renderMath(paperBox);
    paperBox.querySelectorAll("button[data-hint]").forEach(btn=>{
      btn.onclick = async ()=>{
        try{
          const data = await F.action("exam.hint", {course: paper.course_slug,
            question_id: btn.dataset.hint, level: Number(btn.dataset.level)});
          const safeId = btn.dataset.hint.replace(/[^A-Za-z0-9_-]/g, "_");
          const target = document.getElementById("sp-hint-" + safeId);
          target.innerHTML = `<b>提示 ${data.level}/3</b>` +
            F.mdToHtml(data.hint || "（空）");
          F.renderMath(target);
        }catch(err){ F.toast(err.message); }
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
        if(open) F.renderMath(target);
      };
    });
    paperBox.querySelectorAll("button[data-grade]").forEach(btn=>{
      btn.onclick = async ()=>{
        try{
          await F.action("exam.grade", {course: paper.course_slug,
            question_id: btn.dataset.grade, result: btn.dataset.result});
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

  async function generateCustom(panel){
    const course = panel.querySelector("#sp-exam-course").value;
    if(!course){ F.toast("请先新建空间或加载演示数据"); return; }
    if(!BASKET.length){ F.toast("请先在左侧选择至少 1 道题目或知识砖"); return; }
    const btn = panel.querySelector("#sp-custom-generate");
    if(btn) btn.disabled = true;
    try{
      const selected_items = BASKET.map(item=>({
        id: item.id,
        source_type: item.source_type,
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
      F.toast("已生成自选双卷（学生原卷 / 教师解析卷）");
    }catch(err){
      F.toast(err.message);
    }finally{
      if(btn) btn.disabled = BASKET.length === 0;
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

  F.openExamCourse = function(slug){
    PENDING_COURSE = String(slug || "");
    if(LAST_PANEL && LAST_PANEL.querySelector("#sp-exam-course")){
      const select = LAST_PANEL.querySelector("#sp-exam-course");
      const exists = Array.from(select.options || []).some(opt=>opt.value === PENDING_COURSE);
      if(exists){
        select.value = PENDING_COURSE;
        const ingest = LAST_PANEL.querySelector("#sp-ingest-course");
        if(ingest) ingest.value = PENDING_COURSE;
        PENDING_COURSE = "";
      }
    }
  };

  F.registerTab("exam", function(panel){
    LAST_PANEL = panel;
    if(!panel.querySelector("#sp-exam-course")) skeleton(panel);
    load(panel);
  });
})();
