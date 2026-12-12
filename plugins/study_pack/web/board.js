/* Study Pack · 看板：知识砖热力图、检索、掌握度标记。 */
(function(){
  const F = window.FolioForge;
  let BOARD = {bricks: [], courses: [], heatmap: []};
  let filter = {q: "", kind: ""};

  function esc(value){ return F.esc(value); }
  function badge(cls, text){ return F.badge(cls, text); }

  function skeleton(panel){
    panel.innerHTML = `
      <div class="card">
        <div class="card-hd"><h2>知识砖热力图</h2>
          <span class="sub">按讲次统计红 / 黄 / 绿 / 未评</span>
          <div class="actions" style="margin-left:auto">
            <button class="btn small" id="sp-board-rebuild">生成知识砖</button>
          </div></div>
        <div id="sp-heatmap"><div class="empty">加载中…</div></div>
      </div>
      <div class="card">
        <div class="card-hd"><h2>砖块列表</h2></div>
        <div class="toolbar">
          <input type="search" id="sp-board-search" placeholder="搜索标题 / 考点 / brick_id">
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
      renderList(panel);
    };
    panel.querySelector("#sp-board-kind").onchange = ()=>{
      filter.kind = panel.querySelector("#sp-board-kind").value;
      renderList(panel);
    };
    panel.querySelector("#sp-board-rebuild").onclick = async ()=>{
      const slug = (BOARD.courses[0] && BOARD.courses[0].slug) ||
        (F.spaces()[0] && F.spaces()[0].slug);
      if(!slug){ F.toast("请先在「空间与资料」新建空间"); return; }
      try{
        await F.action("bricks.build", {course: slug});
        F.toast("知识砖已生成");
        await load(panel);
      }catch(err){ F.toast(err.message); }
    };
  }

  function renderHeat(panel){
    const box = panel.querySelector("#sp-heatmap");
    if(!(BOARD.courses || []).length){
      box.innerHTML = `<div class="empty">还没有空间。先到「空间与资料」新建空间或加载演示数据。
        <div class="empty-actions">${F.emptyButton("spaces","去空间")}</div></div>`;
      F.bindEmptyActions(box); return;
    }
    if(!(BOARD.heatmap || []).length){
      box.innerHTML = `<div class="empty">这些空间还没有知识砖。把讲义放进空间或打开 Note Studio 生成笔记，然后点「生成知识砖」。
        <div class="empty-actions">${F.emptyButton("spaces","去导入资料")}</div></div>`;
      F.bindEmptyActions(box); return;
    }
    box.innerHTML = BOARD.heatmap.map(row=>`
      <div class="heat-row"><div class="heat-label" title="${esc(row.title)}">
        ${esc(row.date)} · ${esc(row.title)}</div>
        ${["red","yellow","green","unrated"].map(key=>`
          <div class="heat-cell ${key==='yellow'?'amber':key}" title="${key}">
            ${row.counts[key]||0}</div>`).join("")}
      </div>`).join("");
  }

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

  function renderList(panel){
    const box = panel.querySelector("#sp-board-list");
    const bricks = (BOARD.bricks || []).filter(brick=>{
      if(filter.kind && brick.kind !== filter.kind) return false;
      if(!filter.q) return true;
      return [brick.title, brick.brick_id, brick.section,
        (brick.kp_hints||[]).join(" ")]
        .join(" ").toLowerCase().includes(filter.q);
    });
    box.innerHTML = bricks.map((brick, index)=>{
      const kb = F.KIND_BADGE[brick.kind] || ["slate", brick.kind_label || "砖块"];
      return `<div class="item"><div class="title">${esc(brick.title)}
        ${badge(F.STATUS_CLS(brick.status), F.fmtStatus(brick.status))} ${badge(kb[0],kb[1])}</div>
        <div class="meta">${esc(brick.course_name)} · ${esc(brick.lecture_stem)} ·
          ${esc(brick.section || "")} · ${esc(brick.brick_id)}</div>
        <div class="actions">
          <button class="btn small" data-open="${index}">展开</button>
          <button class="btn small" data-lecture="${esc(brick.course)}|${esc(brick.lecture_stem)}">笔记预览</button>
        </div></div>`;
    }).join("") || `<div class="empty">${(BOARD.bricks||[]).length
      ? "没有匹配砖块" : "还没有知识砖。先导入资料，或点「生成知识砖」。"}</div>`;
    box.querySelectorAll("button[data-open]").forEach(btn=>{
      btn.onclick = ()=>openBrick(panel, bricks[Number(btn.dataset.open)]);
    });
    box.querySelectorAll("button[data-lecture]").forEach(btn=>{
      btn.onclick = ()=>F.openLecture(btn.dataset.lecture);
    });
  }

  function openBrick(panel, brick){
    if(!brick) return;
    const kb = F.KIND_BADGE[brick.kind] || ["slate", brick.kind_label || "砖块"];
    F.openDrawer(brick.title, `
      <div class="meta">${esc(brick.course_name)} · ${esc(brick.lecture_stem)} ·
        ${esc(brick.section || "")} · ${esc(brick.brick_id)} ${badge(kb[0],kb[1])}</div>
      <div class="actions">${markButtons(brick.course, brick.brick_id)}</div>
      <div class="md" id="sp-brick-body"></div>
      <div class="actions"><button class="btn small" id="sp-brick-lecture">笔记预览</button></div>`);
    const body = document.getElementById("sp-brick-body");
    body.innerHTML = F.mdToHtml(brick.body_md || "（无正文）");
    F.renderMath(body);
    bindMarks(document.getElementById("drawer-body"), ()=>load(panel));
    const lectureBtn = document.getElementById("sp-brick-lecture");
    if(lectureBtn){
      lectureBtn.onclick = ()=>F.openLecture(brick.course + "|" + brick.lecture_stem);
    }
  }

  async function load(panel){
    try{
      BOARD = await F.api("/api/board");
      renderHeat(panel);
      renderList(panel);
    }catch(err){
      const box = panel.querySelector("#sp-board-list");
      if(box) box.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
    }
  }

  function render(panel){
    skeleton(panel);
    load(panel);
  }

  F.registerTab("board", render);
})();
