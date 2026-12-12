/* Study Pack · 考试：组卷、渐进提示、判分联动与图片错题入库。 */
(function(){
  const F = window.FolioForge;
  let EXAM = {courses: []};

  function esc(value){ return F.esc(value); }
  function badge(cls, text){ return F.badge(cls, text); }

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
        <div class="empty-actions">${F.emptyButton("spaces","去空间", true)}</div></div>`;
      F.bindEmptyActions(statsBox);
      return;
    }
    statsBox.innerHTML = EXAM.courses.map(course=>`
      <div class="space-block"><h3>${esc(course.name)}</h3>
        <div class="meta">题库 ${course.questions} 题 · 错题 ${course.wrong_questions} 条 ·
          砖块 ${course.bricks} 块 · 红 ${(course.mastery_counts||{}).red||0} /
          黄 ${(course.mastery_counts||{}).yellow||0}</div>
        ${(course.recent_exams||[]).length ? `<div class="meta">最近试卷：
          ${course.recent_exams.map(item=>esc(item.exam_id)).join("、")}</div>` : ""}
        ${(course.questions_list||[]).length ? `<details class="lecture"><summary>
          <span class="badge blue">题库</span>
          <span class="lec-title">题目索引（前 ${course.questions_list.length} 题）</span>
          </summary><div class="lec-body">
          ${course.questions_list.map(question=>`<div class="item">
            <div class="title">${esc(question.title)}</div>
            <div class="meta">${esc(question.question_id)} · ${esc(question.chapter||"")} ·
              难度 ${question.difficulty}
              ${(question.tags||[]).map(tag=>badge("slate",tag)).join(" ")}</div>
          </div>`).join("")}
          </div></details>` : ""}
      </div>`).join("");
  }

  async function load(panel){
    try{
      EXAM = await F.api("/api/exam");
      const options = (EXAM.courses || []).map(course=>
        `<option value="${esc(course.slug)}">${esc(course.name)}</option>`).join("");
      panel.querySelector("#sp-exam-course").innerHTML = options;
      panel.querySelector("#sp-ingest-course").innerHTML = options;
      renderStats(panel);
      const paper = panel.querySelector("#sp-paper");
      if(!(paper.querySelector(".item") || paper.querySelector(".empty"))){
        const anyQuestions = (EXAM.courses || []).some(course=>Number(course.questions||0) > 0);
        paper.innerHTML = anyQuestions ? "" : `<div class="empty">这些空间还没有题目。导入题库或生成知识砖后再组卷。
          <div class="empty-actions">${F.emptyButton("spaces","去导入资料")}</div></div>`;
        F.bindEmptyActions(paper);
      }
    }catch(err){
      panel.querySelector("#sp-exam-stats").innerHTML =
        `<div class="empty">${esc(err.message)}</div>`;
    }
  }

  async function generate(panel){
    const course = panel.querySelector("#sp-exam-course").value;
    if(!course){ F.toast("请先新建空间或加载演示数据"); return; }
    try{
      const result = await F.action("exam.paper", {
        course, mode: panel.querySelector("#sp-exam-mode").value,
        limit: Number(panel.querySelector("#sp-exam-count").value) || 5,
        seed: panel.querySelector("#sp-exam-seed").value
          ? Number(panel.querySelector("#sp-exam-seed").value) : null});
      const paper = result && result.paper;
      if(!paper){ F.toast("组卷结果为空"); return; }
      const paperBox = panel.querySelector("#sp-paper");
      paperBox.innerHTML = `<h3>${esc(paper.exam_id)} · 限时 ${paper.duration_min} 分钟</h3>
        ${paper.questions.map((question, index)=>`
          <div class="item" data-qid="${esc(question.question_id)}">
            <div class="title">${index+1}. ${esc(question.title)}（${question.points} 分）</div>
            <div class="meta">${esc(question.question_id)} · ${esc(question.chapter||"")} ·
              难度 ${question.difficulty}</div>
            <div class="actions">
              ${[1,2,3].map(level=>`<button class="btn small" data-hint="${esc(question.question_id)}"
                data-level="${level}">提示 ${level}</button>`).join("")}
              <button class="btn small" data-grade="${esc(question.question_id)}"
                data-result="wrong" style="color:var(--red)">答错</button>
              <button class="btn small" data-grade="${esc(question.question_id)}"
                data-result="correct" style="color:var(--green)">答对</button>
            </div>
            <div class="meta" id="sp-hint-${esc(question.question_id)}"></div>
          </div>`).join("")}`;
      paperBox.querySelectorAll("button[data-hint]").forEach(btn=>{
        btn.onclick = async ()=>{
          try{
            const data = await F.action("exam.hint", {course: paper.course_slug,
              question_id: btn.dataset.hint, level: Number(btn.dataset.level)});
            const target = document.getElementById("sp-hint-" + CSS.escape(btn.dataset.hint));
            target.textContent = `提示 ${data.level}/3：${data.hint || "（空）"}`;
            F.renderMath(target);
          }catch(err){ F.toast(err.message); }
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

  F.registerTab("exam", function(panel){
    if(!panel.querySelector("#sp-exam-course")) skeleton(panel);
    load(panel);
  });
})();
