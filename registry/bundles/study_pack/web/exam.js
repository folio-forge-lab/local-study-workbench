/* Study Pack · 考试：组卷、渐进提示、解析渲染、判分联动与图片错题入库。 */
(function(){
  const F = window.FolioForge;
  let EXAM = {courses: []};
  let ANSWERS_OPEN = {};
  let LAST_PANEL = null;
  let PENDING_COURSE = "";

  function esc(value){ return F.esc(value); }
  function badge(cls, text){ return F.badge(cls, text); }
  function mdInline(text){ return F.mdInline ? F.mdInline(text || "") : esc(text); }

  function skeleton(panel){
    panel.innerHTML = `
      <div class="card">
        <div class="card-hd"><h2>模拟考试</h2>
          <span class="sub">按章节 / 标签加权抽题；答错自动联动错题本与掌握度</span></div>
        <div class="toolbar">
          <select id="sp-exam-course"></select>
          <select id="sp-exam-mode">
            <option value="written">笔试</option><option value="oj">OJ 限时</option>
          </select>
          <input type="number" id="sp-exam-count" value="5" min="1" max="30" style="width:84px">
          <input type="number" id="sp-exam-seed" placeholder="随机种子（可选）" style="width:140px">
          <label class="meta" title="默认仅抽 core 主考区；勾选后按需拉入 prereq 先导工具区（第1–3章），excluded 始终屏蔽"><input type="checkbox" id="sp-exam-prereq"> 含先导题</label>
          <button class="btn primary" id="sp-exam-generate">生成试卷</button>
        </div>
        <div id="sp-exam-stats"></div>
        <div id="sp-paper"></div>
      </div>
      <div class="card">
        <div class="card-hd"><h2>图片错题入库</h2>
          <span class="sub">支持 OCR / 视觉钩子，失败时手动补题干</span></div>
        <div class="toolbar">
          <select id="sp-ingest-course"></select>
          <input type="file" id="sp-ingest-image" accept="image/*">
          <input id="sp-ingest-bricks" placeholder="关联砖块（可选，逗号分隔）" style="min-width:260px">
        </div>
        <textarea id="sp-ingest-text" placeholder="手动题干（无本地 OCR 时必填；有图片时优先尝试 OCR/视觉钩子）"></textarea>
        <div class="actions"><button class="btn primary" id="sp-ingest-submit">录入错题</button></div>
      </div>`;
    panel.querySelector("#sp-exam-generate").onclick = ()=>generate(panel);
    panel.querySelector("#sp-ingest-submit").onclick = ()=>ingest(panel);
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
        if(hasTarget){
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

  function questionCard(question, index){
    const qid = String(question.question_id || "");
    const safeId = qid.replace(/[^A-Za-z0-9_-]/g, "_");
    return `<div class="item exam-question" data-qid="${esc(qid)}">
      <div class="title">${index + 1}. ${mdInline(question.title)}（${question.points} 分）</div>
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
      const paper = result && result.paper;
      if(!paper){ F.toast("组卷结果为空"); return; }
      ANSWERS_OPEN = {};
      const paperBox = panel.querySelector("#sp-paper");
      paperBox.innerHTML = `<h3>${esc(paper.exam_id)} · 限时 ${paper.duration_min} 分钟</h3>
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
    }catch(err){ F.toast(err.message); }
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
