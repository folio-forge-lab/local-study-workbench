/* Study Pack · 复习：今日冲刺 + 到期 / 薄弱砖块。 */
(function(){
  const F = window.FolioForge;
  let SPRINT = {courses: []};
  let RECALL = {due: [], upcoming: []};

  function esc(value){ return F.esc(value); }
  function badge(cls, text){ return F.badge(cls, text); }

  function markButtons(course, brickId){
    return `<div class="actions">
      <button class="btn small" data-mark="red" data-course="${esc(course)}"
        data-brick="${esc(brickId)}" style="color:var(--red)">红</button>
      <button class="btn small" data-mark="yellow" data-course="${esc(course)}"
        data-brick="${esc(brickId)}" style="color:var(--amber)">黄</button>
      <button class="btn small" data-mark="green" data-course="${esc(course)}"
        data-brick="${esc(brickId)}" style="color:var(--green)">绿</button>
    </div>`;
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

  function skeleton(panel){
    panel.innerHTML = `
      <div class="card">
        <div class="card-hd"><h2>今日冲刺</h2><span class="badge blue">优先红 / 黄</span>
          <div class="actions" style="margin-left:auto">
            <button class="btn small" id="sp-sprint-build">生成知识砖</button>
          </div></div>
        <div id="sp-sprint"><div class="empty">加载中…</div></div>
      </div>
      <div class="card">
        <div class="card-hd"><h2>复习队列</h2><span class="badge">到期优先</span></div>
        <div id="sp-recall"><div class="empty">加载中…</div></div>
      </div>`;
    panel.querySelector("#sp-sprint-build").onclick = async ()=>{
      const slug = (SPRINT.courses[0] && SPRINT.courses[0].slug) ||
        (F.spaces()[0] && F.spaces()[0].slug);
      if(!slug){ F.toast("请先在「空间与资料」新建空间"); return; }
      try{
        await F.action("bricks.build", {course: slug});
        F.toast("知识砖已生成");
        await load(panel);
      }catch(err){ F.toast(err.message); }
    };
  }

  function renderSprint(panel){
    const box = panel.querySelector("#sp-sprint");
    const hasCourses = (SPRINT.courses || []).length > 0;
    box.innerHTML = SPRINT.courses.map(course=>`
      <div class="space-block"><h3>${esc(course.name)}</h3>
        <div class="meta">红 ${course.counts.red||0} · 黄 ${course.counts.yellow||0} ·
          绿 ${course.counts.green||0} · 未评 ${course.counts.unrated||0}</div>
        ${(course.items || []).length ? course.items.map(item=>`
          <div class="item"><div class="title">${esc(item.title)}</div>
            <div class="meta">${esc(item.brick_id)} · ${esc(item.kind_label)} ·
              ${badge(F.STATUS_CLS(item.status), F.fmtStatus(item.status))}</div>
            ${markButtons(course.slug, item.brick_id)}</div>`).join("")
          : `<div class="empty">${esc(course.warning || "今天没有到期砖块")}</div>`}
      </div>`).join("") || `<div class="empty">还没有知识砖。先到「空间与资料」导入讲义，或打开 Note Studio 生成笔记。
        <div class="empty-actions">${F.emptyButton("spaces","去导入资料", true)}</div></div>`;
    bindMarks(box, ()=>load(panel));
    F.bindEmptyActions(box);
  }

  function renderRecall(panel){
    const box = panel.querySelector("#sp-recall");
    const row = item => `<div class="item"><div class="title">${esc(item.title)}</div>
      <div class="meta">${esc(item.course_name || item.course)} · ${esc(item.brick_id)} ·
        ${badge(F.STATUS_CLS(item.status), F.fmtStatus(item.status))}
        ${item.due_at ? " · 到期 " + esc(item.due_at) : ""}
        ${item.wrong_count ? " · 错 " + item.wrong_count : ""}</div>
      ${markButtons(item.course, item.brick_id)}</div>`;
    box.innerHTML = `<h3>到期 / 薄弱（${(RECALL.due||[]).length}）</h3>
      ${(RECALL.due||[]).map(row).join("") || `<div class="empty">没有到期砖块</div>`}
      <h3>未来 7 天（${(RECALL.upcoming||[]).length}）</h3>
      ${(RECALL.upcoming||[]).map(row).join("") || `<div class="empty">暂无排期</div>`}`;
    bindMarks(box, ()=>load(panel));
  }

  async function load(panel){
    try{
      const [sprint, recall] = await Promise.all([
        F.api("/api/sprint"), F.api("/api/recall")]);
      SPRINT = sprint; RECALL = recall;
      renderSprint(panel);
      renderRecall(panel);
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
